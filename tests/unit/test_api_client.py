"""Unit tests for optimized API client, connection pooling, and caching."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict
from unittest.mock import MagicMock, patch

import pytest
from behavioral_playwright import BP
from behavioral_playwright.api import CURL_CFFI_AVAILABLE
from behavioral_playwright.api.client import ApiRequestCache, ApiResponse, AsyncApiClient
from behavioral_playwright.config.settings import AuthConfig, CircuitBreakerConfig
from behavioral_playwright.exceptions import CircuitBreakerError
from behavioral_playwright.proxy.models import ProxyProtocol
from behavioral_playwright.proxy.pool import ProxyPool
from behavioral_playwright.resilience.circuit_breaker import CircuitBreaker, CircuitState


class _EchoHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return None

    def _handle(self, method: str) -> None:
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw_body = self.rfile.read(length) if length > 0 else b""
        if self.path == "/status/500":
            self.send_response(500)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"error": "server_error"}')
            return

        payload: Dict[str, Any] = {
            "method": method,
            "path": self.path,
            "headers": {k.lower(): v for k, v in self.headers.items()},
            "body": raw_body.decode("utf-8", errors="replace"),
        }
        encoded = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_GET(self) -> None:
        self._handle("GET")

    def do_POST(self) -> None:
        self._handle("POST")

    def do_PUT(self) -> None:
        self._handle("PUT")

    def do_DELETE(self) -> None:
        self._handle("DELETE")


@pytest.fixture()
def local_http_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _EchoHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_api_cache():
    cache = ApiRequestCache(default_ttl_seconds=10.0)
    sample_resp = ApiResponse(
        status_code=200,
        headers={"content-type": "application/json"},
        body=b'{"status": "ok"}',
        elapsed_ms=12.5,
    )

    cache.set("GET:https://api.example.com", sample_resp)
    cached = cache.get("GET:https://api.example.com")
    assert cached is not None
    assert cached.status_code == 200
    assert cached.cached is True
    assert cached.json() == {"status": "ok"}

    # Miss check
    assert cache.get("GET:https://other.com") is None


@pytest.mark.asyncio
async def test_async_api_client_and_facade():
    bp = BP()
    assert hasattr(bp, "api")

    # Offline/Double test via custom response cache
    client = AsyncApiClient(cache_ttl=60.0)
    fake_resp = ApiResponse(
        status_code=200,
        headers={"content-type": "application/json"},
        body=b'{"user": "alice", "id": 100}',
        elapsed_ms=5.0,
    )
    client.cache.set("GET:https://api.example.com/user/100", fake_resp)

    res = await client.get("https://api.example.com/user/100")
    assert res.status_code == 200
    assert res.cached is True
    assert res.json()["user"] == "alice"



@pytest.mark.asyncio
async def test_curl_cffi_live_methods_and_session_pooling(local_http_server: str) -> None:
    assert CURL_CFFI_AVAILABLE is True
    async with AsyncApiClient(impersonate="chrome124", max_concurrency=10) as client:
        r_get = await client.get(f"{local_http_server}/items", headers={"X-Test": "1"}, use_cache=False)
        session_first = client._session
        assert session_first is not None
        assert r_get.status_code == 200
        assert r_get.engine == "curl_cffi"
        assert r_get.impersonate == "chrome124"
        assert r_get.json()["method"] == "GET"
        assert r_get.json()["headers"]["x-test"] == "1"

        r_post = await client.post(f"{local_http_server}/items", data={"name": "alpha"})
        assert client._session is session_first
        assert r_post.status_code == 200
        assert r_post.engine == "curl_cffi"
        assert json.loads(r_post.json()["body"]) == {"name": "alpha"}

        r_put = await client.put(f"{local_http_server}/items/1", data={"name": "beta"})
        assert client._session is session_first
        assert r_put.status_code == 200
        assert r_put.json()["method"] == "PUT"
        assert json.loads(r_put.json()["body"]) == {"name": "beta"}

        r_del = await client.delete(f"{local_http_server}/items/1")
        assert client._session is session_first
        assert r_del.status_code == 200
        assert r_del.json()["method"] == "DELETE"

        batch = await client.batch_request([
            {"method": "GET", "url": f"{local_http_server}/b1", "use_cache": False},
            {"method": "POST", "url": f"{local_http_server}/b2", "data": {"ok": True}},
        ])
        assert len(batch) == 2
        assert client._session is session_first

    assert client._session is None


@pytest.mark.asyncio
async def test_curl_cffi_tls_ja4_spoofer_wiring(local_http_server: str) -> None:
    client = AsyncApiClient(impersonate="chrome124", max_concurrency=7)
    try:
        assert client.tls_spoofer is not None
        assert client.tls_spoofer.impersonate_profile == "chrome124"
        with patch.object(client.tls_spoofer, "get_session", wraps=client.tls_spoofer.get_session) as spy_get:
            resp = await client.get(f"{local_http_server}/spoofer", use_cache=False)
            assert resp.status_code == 200
            spy_get.assert_called_once_with(max_clients=7)
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_curl_cffi_auth_headers_and_cache_isolation(local_http_server: str) -> None:
    c1 = AsyncApiClient(auth_config=AuthConfig(bearer_token="tok-a", custom_headers={"X-Org": "A"}))
    c2 = AsyncApiClient(auth_config=AuthConfig(bearer_token="tok-b", custom_headers={"X-Org": "B"}))
    try:
        caller_hdrs = {"X-Req": "abc"}
        r1 = await c1.get(f"{local_http_server}/me", headers=caller_hdrs)
        assert r1.status_code == 200
        assert r1.engine == "curl_cffi"
        assert r1.cached is False
        assert r1.json()["headers"]["authorization"] == "Bearer tok-a"
        assert r1.json()["headers"]["x-org"] == "A"
        assert r1.json()["headers"]["x-req"] == "abc"
        assert "Authorization" not in caller_hdrs

        r1_cached = await c1.get(f"{local_http_server}/me")
        assert r1_cached.cached is True
        assert r1_cached.engine == "curl_cffi"

        r2 = await c2.get(f"{local_http_server}/me")
        assert r2.cached is False
        assert r2.json()["headers"]["authorization"] == "Bearer tok-b"
    finally:
        await c1.close()
        await c2.close()


@pytest.mark.asyncio
async def test_curl_cffi_proxy_pool_health_tracking(local_http_server: str) -> None:
    pool = ProxyPool()
    node = pool.add_proxy(host="10.0.0.2", port=8080, protocol=ProxyProtocol.HTTP)
    client = AsyncApiClient(proxy_pool=pool)

    mock_session = MagicMock()

    async def fake_ok(*args: Any, **kwargs: Any) -> Any:
        res = MagicMock()
        res.status_code = 200
        res.headers = {"content-type": "application/json"}
        res.content = b'{"ok": true}'
        return res

    async def fake_500(*args: Any, **kwargs: Any) -> Any:
        res = MagicMock()
        res.status_code = 500
        res.headers = {"content-type": "application/json"}
        res.content = b'{"err": true}'
        return res

    async def fake_exc(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("proxy tunnel failed")

    client._session = mock_session
    import asyncio
    client._session_loop = asyncio.get_running_loop()

    mock_session.request = fake_ok
    r_ok = await client.get(f"{local_http_server}/ok", use_cache=False)
    assert r_ok.status_code == 200
    assert node.total_requests == 1
    assert node.failed_requests == 0

    mock_session.request = fake_500
    r_500 = await client.get(f"{local_http_server}/status/500", use_cache=False)
    assert r_500.status_code == 500
    assert node.failed_requests == 1

    # Clear quarantine so the same node is selected for the transport-exception check
    node.quarantine_until_epoch = 0.0
    mock_session.request = fake_exc
    with pytest.raises(RuntimeError, match="proxy tunnel failed"):
        await client.get(f"{local_http_server}/boom", use_cache=False)
    assert node.failed_requests == 2


@pytest.mark.asyncio
async def test_curl_cffi_circuit_breaker_protection() -> None:
    cb = CircuitBreaker(CircuitBreakerConfig(failure_threshold=2, recovery_timeout=60.0))
    client = AsyncApiClient(circuit_breaker=cb)

    mock_session = MagicMock()

    async def failing_request(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("upstream down")

    import asyncio
    mock_session.request = failing_request
    client._session = mock_session
    client._session_loop = asyncio.get_running_loop()

    with pytest.raises(RuntimeError):
        await client.get("http://127.0.0.1:1/fail", use_cache=False)
    with pytest.raises(RuntimeError):
        await client.get("http://127.0.0.1:1/fail", use_cache=False)
    assert cb.state == CircuitState.OPEN

    with pytest.raises(CircuitBreakerError, match="CircuitBreaker is OPEN"):
        await client.get("http://127.0.0.1:1/fail", use_cache=False)


@pytest.mark.asyncio
async def test_curl_cffi_fallback_to_urllib_and_strict_mode(local_http_server: str) -> None:
    with patch("behavioral_playwright.api.client.CURL_CFFI_AVAILABLE", False):
        fallback_client = AsyncApiClient(fallback_to_urllib=True)
        resp = await fallback_client.get(f"{local_http_server}/fallback", use_cache=False)
        assert resp.status_code == 200
        assert resp.engine == "urllib"
        assert resp.impersonate is None

        strict_client = AsyncApiClient(fallback_to_urllib=False)
        with pytest.raises(RuntimeError, match="curl_cffi is not available"):
            await strict_client.get(f"{local_http_server}/strict", use_cache=False)


@pytest.mark.asyncio
async def test_bp_close_closes_api_client(local_http_server: str) -> None:
    bp = BP()
    resp = await bp.api.get(f"{local_http_server}/bp-close", use_cache=False)
    assert resp.status_code == 200
    assert bp.api.client._session is not None
    await bp.close()
    assert bp.api.client._session is None


@pytest.fixture()
def etag_http_server():
    import sqlite3 as _sqlite3  # noqa: F401
    state: Dict[str, Any] = {
        "etag": '"v1"',
        "body": {"version": 1, "items": ["a", "b"]},
        "hits": 0,
        "if_none_match": [],
    }

    class _ETagHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return None

        def do_GET(self) -> None:
            state["hits"] += 1
            inm = self.headers.get("If-None-Match")
            state["if_none_match"].append(inm)
            if inm is not None and inm.strip() == state["etag"]:
                self.send_response(304)
                self.send_header("ETag", state["etag"])
                self.send_header("X-Revalidated-By", "etag-server")
                self.end_headers()
                return

            encoded = json.dumps(state["body"]).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("ETag", state["etag"])
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _ETagHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}", state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


@pytest.mark.asyncio
async def test_sqlite_cache_cross_session_persistence(etag_http_server: Any, tmp_path: Any) -> None:
    base_url, state = etag_http_server
    db_file = tmp_path / "api_cache.db"

    async with AsyncApiClient(cache_ttl=60.0, cache_db_path=str(db_file)) as c1:
        r1 = await c1.get(f"{base_url}/resource")
        assert r1.status_code == 200
        assert r1.cached is False
        assert r1.json()["version"] == 1
        assert state["hits"] == 1

    async with AsyncApiClient(cache_ttl=60.0, cache_db_path=str(db_file)) as c2:
        r2 = await c2.get(f"{base_url}/resource")
        assert r2.status_code == 200
        assert r2.cached is True
        assert r2.revalidated is False
        assert r2.json()["version"] == 1
        assert state["hits"] == 1

    db_file.unlink()
    assert not db_file.exists()


@pytest.mark.asyncio
async def test_sqlite_cache_auth_isolation_and_deterministic_fingerprint(
    etag_http_server: Any,
    tmp_path: Any,
) -> None:
    import sqlite3
    base_url, state = etag_http_server
    db_file = tmp_path / "auth_cache.db"

    auth_a = AuthConfig(bearer_token="tok-a")
    auth_b = AuthConfig(bearer_token="tok-b")

    async with AsyncApiClient(auth_config=auth_a, cache_ttl=60.0, cache_db_path=str(db_file)) as ca:
        ra = await ca.get(f"{base_url}/tenant")
        assert ra.cached is False
        assert state["hits"] == 1

    async with AsyncApiClient(auth_config=auth_b, cache_ttl=60.0, cache_db_path=str(db_file)) as cb:
        rb = await cb.get(f"{base_url}/tenant")
        assert rb.cached is False
        assert state["hits"] == 2

    async with AsyncApiClient(auth_config=auth_a, cache_ttl=60.0, cache_db_path=str(db_file)) as ca2:
        ra2 = await ca2.get(f"{base_url}/tenant")
        assert ra2.cached is True
        assert state["hits"] == 2

    conn = sqlite3.connect(str(db_file))
    try:
        fps = [r[0] for r in conn.execute("SELECT DISTINCT auth_fingerprint FROM api_cache").fetchall()]
        assert len(fps) == 2
        assert all(bool(fp) for fp in fps)
    finally:
        conn.close()


@pytest.mark.asyncio
async def test_etag_if_none_match_304_revalidation_curl_cffi(etag_http_server: Any) -> None:
    import asyncio
    base_url, state = etag_http_server
    async with AsyncApiClient(cache_ttl=0.05) as client:
        caller_hdrs = {"X-Trace": "t1"}
        r1 = await client.get(f"{base_url}/etag-item", headers=caller_hdrs)
        assert r1.status_code == 200
        assert r1.cached is False
        assert r1.revalidated is False
        assert r1.engine == "curl_cffi"

        await asyncio.sleep(0.08)

        r2 = await client.get(f"{base_url}/etag-item", headers=caller_hdrs, cache_ttl=30.0)
        assert r2.status_code == 200
        assert r2.cached is True
        assert r2.revalidated is True
        assert r2.engine == "curl_cffi"
        assert r2.json() == {"version": 1, "items": ["a", "b"]}
        assert state["if_none_match"][-1] == '"v1"'
        assert "If-None-Match" not in caller_hdrs
        assert state["hits"] == 2

        r3 = await client.get(f"{base_url}/etag-item", headers=caller_hdrs)
        assert r3.cached is True
        assert state["hits"] == 2


@pytest.mark.asyncio
async def test_etag_changed_returns_200_and_updates_cache(etag_http_server: Any) -> None:
    import asyncio
    base_url, state = etag_http_server
    async with AsyncApiClient(cache_ttl=0.05) as client:
        r1 = await client.get(f"{base_url}/mutating")
        assert r1.json()["version"] == 1

        await asyncio.sleep(0.08)
        state["etag"] = '"v2"'
        state["body"] = {"version": 2, "items": ["c"]}

        r2 = await client.get(f"{base_url}/mutating", cache_ttl=30.0)
        assert r2.status_code == 200
        assert r2.cached is False
        assert r2.revalidated is False
        assert r2.json() == {"version": 2, "items": ["c"]}
        assert state["if_none_match"][-1] == '"v1"'


@pytest.mark.asyncio
async def test_etag_304_revalidation_across_sessions_sqlite(
    etag_http_server: Any,
    tmp_path: Any,
) -> None:
    import asyncio
    base_url, state = etag_http_server
    db_file = tmp_path / "etag_cross_session.db"

    async with AsyncApiClient(cache_ttl=0.05, cache_db_path=str(db_file)) as c1:
        r1 = await c1.get(f"{base_url}/persisted-etag")
        assert r1.status_code == 200
        assert state["hits"] == 1

    await asyncio.sleep(0.08)

    async with AsyncApiClient(cache_ttl=30.0, cache_db_path=str(db_file)) as c2:
        r2 = await c2.get(f"{base_url}/persisted-etag")
        assert r2.status_code == 200
        assert r2.cached is True
        assert r2.revalidated is True
        assert r2.json()["version"] == 1
        assert state["if_none_match"][-1] == '"v1"'
        assert state["hits"] == 2


@pytest.mark.asyncio
async def test_etag_304_revalidation_urllib_fallback(etag_http_server: Any) -> None:
    import asyncio
    base_url, state = etag_http_server
    async with AsyncApiClient(cache_ttl=0.05, use_curl_cffi=False) as client:
        r1 = await client.get(f"{base_url}/urllib-etag")
        assert r1.status_code == 200
        assert r1.engine == "urllib"

        await asyncio.sleep(0.08)

        r2 = await client.get(f"{base_url}/urllib-etag", cache_ttl=30.0)
        assert r2.status_code == 200
        assert r2.cached is True
        assert r2.revalidated is True
        assert r2.engine == "urllib"
        assert r2.json() == {"version": 1, "items": ["a", "b"]}
        assert state["if_none_match"][-1] == '"v1"'
