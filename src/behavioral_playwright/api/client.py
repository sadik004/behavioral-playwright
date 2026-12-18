"""High-performance API client with connection pooling, caching, and proxy integration."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple, TypeVar, Union

from behavioral_playwright.config.settings import AuthConfig

logger = logging.getLogger(__name__)

try:
    from curl_cffi.requests import AsyncSession as CurlAsyncSession
    CURL_CFFI_AVAILABLE = True
except ImportError:
    CurlAsyncSession = None  # type: ignore[assignment]
    CURL_CFFI_AVAILABLE = False

try:
    from behavioral_evasion_suite.tls_ja4_spoofer import TLSJA4Spoofer
except ImportError:
    TLSJA4Spoofer = None  # type: ignore[assignment]


@dataclass
class ApiResponse:
    status_code: int
    headers: Dict[str, str]
    body: bytes
    elapsed_ms: float
    cached: bool = False
    engine: str = "urllib"
    impersonate: Optional[str] = None
    revalidated: bool = False

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.text)


_T = TypeVar("_T")


def _extract_etag(headers: Dict[str, str]) -> Optional[str]:
    """Case-insensitive lookup for the ETag header."""
    for k, v in headers.items():
        if k.lower() == "etag":
            stripped = str(v).strip()
            return stripped if stripped else None
    return None


def _merge_headers_case_insensitive(
    base: Dict[str, str],
    updates: Dict[str, str],
) -> Dict[str, str]:
    """Merges header updates case-insensitively without duplicate casing."""
    merged = dict(base)
    lower_to_key = {k.lower(): k for k in merged}
    for k, v in updates.items():
        lk = k.lower()
        existing_key = lower_to_key.get(lk)
        if existing_key is not None and existing_key != k:
            del merged[existing_key]
        merged[k] = v
        lower_to_key[lk] = k
    return merged


def _compute_auth_fingerprint(auth_config: Optional[AuthConfig]) -> str:
    """Deterministic cross-process SHA-256 fingerprint for AuthConfig isolation."""
    if not auth_config:
        return ""
    auth_hdrs = auth_config.get_headers()
    if not auth_hdrs:
        return ""
    canonical = json.dumps(sorted(auth_hdrs.items()), separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()[:16]


class ApiRequestCache:
    """In-memory TTL request cache with optional SQLite WAL disk persistence and ETag revalidation."""

    def __init__(
        self,
        default_ttl_seconds: float = 60.0,
        db_path: Optional[str] = None,
    ) -> None:
        self.default_ttl = default_ttl_seconds
        self._lock = threading.Lock()
        self._cache: Dict[str, Tuple[ApiResponse, float, Optional[str], str]] = {}

        self.db_path: Optional[str] = None
        self._mem_conn: Optional[sqlite3.Connection] = None
        if db_path is not None:
            clean_path = db_path[len("sqlite:///"):] if db_path.startswith("sqlite:///") else db_path
            if clean_path != ":memory:":
                parent = os.path.dirname(os.path.abspath(clean_path))
                if parent:
                    os.makedirs(parent, exist_ok=True)
            self.db_path = clean_path
            if self.db_path == ":memory:":
                self._mem_conn = self._connect()
            self._init_db()

    def _connect(self) -> sqlite3.Connection:
        assert self.db_path is not None
        conn = sqlite3.connect(self.db_path, timeout=30.0, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=30000;")
        return conn

    def _run_db_op(self, op: Callable[[sqlite3.Connection], _T]) -> _T:
        if self._mem_conn is not None:
            result = op(self._mem_conn)
            self._mem_conn.commit()
            return result
        last_exc: Optional[sqlite3.OperationalError] = None
        for attempt in range(5):
            conn = self._connect()
            try:
                result = op(conn)
                conn.commit()
                return result
            except sqlite3.OperationalError as exc:
                last_exc = exc
                if "locked" in str(exc).lower() and attempt < 4:
                    time.sleep(0.02 * (attempt + 1))
                    continue
                raise
            finally:
                conn.close()
        assert last_exc is not None
        raise last_exc

    def _init_db(self) -> None:
        def _op(conn: sqlite3.Connection) -> None:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS api_cache (
                    cache_key TEXT PRIMARY KEY,
                    auth_fingerprint TEXT NOT NULL DEFAULT '',
                    status_code INTEGER NOT NULL,
                    headers_json TEXT NOT NULL,
                    body BLOB NOT NULL,
                    etag TEXT,
                    engine TEXT NOT NULL DEFAULT 'urllib',
                    impersonate TEXT,
                    expires_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_api_cache_auth_fp ON api_cache(auth_fingerprint)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_api_cache_expires ON api_cache(expires_at)"
            )

        self._run_db_op(_op)

    def _row_to_tuple(
        self,
        row: Tuple[Any, ...],
    ) -> Tuple[ApiResponse, float, Optional[str], str]:
        status_code, headers_json, body, etag, engine, impersonate, expires_at, auth_fp = row
        headers = json.loads(headers_json) if headers_json else {}
        resp = ApiResponse(
            status_code=int(status_code),
            headers=headers,
            body=bytes(body) if body is not None else b"",
            elapsed_ms=0.0,
            cached=True,
            engine=str(engine or "urllib"),
            impersonate=impersonate,
            revalidated=False,
        )
        return resp, float(expires_at), etag, str(auth_fp or "")

    def get(self, key: str, auth_fingerprint: str = "") -> Optional[ApiResponse]:
        now = time.time()
        with self._lock:
            entry = self._cache.get(key)
            if entry is not None:
                resp, expires_at, etag, stored_fp = entry
                if stored_fp != auth_fingerprint:
                    return None
                if now < expires_at:
                    return ApiResponse(
                        status_code=resp.status_code,
                        headers=dict(resp.headers),
                        body=resp.body,
                        elapsed_ms=0.0,
                        cached=True,
                        engine=resp.engine,
                        impersonate=resp.impersonate,
                        revalidated=False,
                    )
                if not etag:
                    del self._cache[key]
                    if self.db_path is not None:
                        self._run_db_op(
                            lambda conn: conn.execute(
                                "DELETE FROM api_cache WHERE cache_key = ? AND auth_fingerprint = ?",
                                (key, auth_fingerprint),
                            )
                        )
                return None

            if self.db_path is not None:
                row = self._run_db_op(
                    lambda conn: conn.execute(
                        """
                        SELECT status_code, headers_json, body, etag, engine, impersonate, expires_at, auth_fingerprint
                        FROM api_cache
                        WHERE cache_key = ? AND auth_fingerprint = ?
                        """,
                        (key, auth_fingerprint),
                    ).fetchone()
                )
                if row is None:
                    return None
                resp, expires_at, etag, stored_fp = self._row_to_tuple(row)
                if now < expires_at:
                    self._cache[key] = (resp, expires_at, etag, stored_fp)
                    return ApiResponse(
                        status_code=resp.status_code,
                        headers=dict(resp.headers),
                        body=resp.body,
                        elapsed_ms=0.0,
                        cached=True,
                        engine=resp.engine,
                        impersonate=resp.impersonate,
                        revalidated=False,
                    )
                if etag:
                    self._cache[key] = (resp, expires_at, etag, stored_fp)
                    return None
                self._run_db_op(
                    lambda conn: conn.execute(
                        "DELETE FROM api_cache WHERE cache_key = ? AND auth_fingerprint = ?",
                        (key, auth_fingerprint),
                    )
                )
        return None

    def get_stale(self, key: str, auth_fingerprint: str = "") -> Optional[Tuple[ApiResponse, str]]:
        with self._lock:
            entry = self._cache.get(key)
            if entry is not None:
                resp, _, etag, stored_fp = entry
                if stored_fp == auth_fingerprint and etag:
                    return resp, etag
                return None

            if self.db_path is not None:
                row = self._run_db_op(
                    lambda conn: conn.execute(
                        """
                        SELECT status_code, headers_json, body, etag, engine, impersonate, expires_at, auth_fingerprint
                        FROM api_cache
                        WHERE cache_key = ? AND auth_fingerprint = ?
                        """,
                        (key, auth_fingerprint),
                    ).fetchone()
                )
                if row is not None:
                    resp, expires_at, etag, stored_fp = self._row_to_tuple(row)
                    if stored_fp == auth_fingerprint and etag:
                        self._cache[key] = (resp, expires_at, etag, stored_fp)
                        return resp, etag
        return None

    def set(
        self,
        key: str,
        response: ApiResponse,
        ttl: Optional[float] = None,
        auth_fingerprint: str = "",
    ) -> None:
        now = time.time()
        exp = now + (ttl if ttl is not None else self.default_ttl)
        etag = _extract_etag(response.headers)
        with self._lock:
            self._cache[key] = (response, exp, etag, auth_fingerprint)
            if self.db_path is not None:
                headers_json = json.dumps(dict(response.headers))
                body_bytes = bytes(response.body)
                self._run_db_op(
                    lambda conn: conn.execute(
                        """
                        INSERT OR REPLACE INTO api_cache (
                            cache_key, auth_fingerprint, status_code, headers_json,
                            body, etag, engine, impersonate, expires_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            key,
                            auth_fingerprint,
                            int(response.status_code),
                            headers_json,
                            body_bytes,
                            etag,
                            response.engine,
                            response.impersonate,
                            exp,
                            now,
                        ),
                    )
                )

    def refresh(
        self,
        key: str,
        new_headers: Dict[str, str],
        ttl: Optional[float] = None,
        auth_fingerprint: str = "",
        engine: Optional[str] = None,
        impersonate: Optional[str] = None,
    ) -> Optional[ApiResponse]:
        now = time.time()
        exp = now + (ttl if ttl is not None else self.default_ttl)
        with self._lock:
            old_resp: Optional[ApiResponse] = None
            old_etag: Optional[str] = None
            entry = self._cache.get(key)
            if entry is not None:
                if entry[3] != auth_fingerprint:
                    return None
                old_resp = entry[0]
                old_etag = entry[2]
            elif self.db_path is not None:
                row = self._run_db_op(
                    lambda conn: conn.execute(
                        """
                        SELECT status_code, headers_json, body, etag, engine, impersonate, expires_at, auth_fingerprint
                        FROM api_cache
                        WHERE cache_key = ? AND auth_fingerprint = ?
                        """,
                        (key, auth_fingerprint),
                    ).fetchone()
                )
                if row is not None:
                    old_resp, _, old_etag, _ = self._row_to_tuple(row)

            if old_resp is None:
                return None

            merged_headers = _merge_headers_case_insensitive(old_resp.headers, new_headers)
            new_etag = _extract_etag(merged_headers) or old_etag
            eff_engine = engine or old_resp.engine
            eff_impersonate = impersonate if impersonate is not None else old_resp.impersonate

            refreshed = ApiResponse(
                status_code=old_resp.status_code,
                headers=merged_headers,
                body=old_resp.body,
                elapsed_ms=0.0,
                cached=True,
                engine=eff_engine,
                impersonate=eff_impersonate,
                revalidated=True,
            )
            self._cache[key] = (refreshed, exp, new_etag, auth_fingerprint)

            if self.db_path is not None:
                headers_json = json.dumps(merged_headers)
                self._run_db_op(
                    lambda conn: conn.execute(
                        """
                        UPDATE api_cache
                        SET headers_json = ?, etag = ?, engine = ?, impersonate = ?, expires_at = ?, updated_at = ?
                        WHERE cache_key = ? AND auth_fingerprint = ?
                        """,
                        (
                            headers_json,
                            new_etag,
                            eff_engine,
                            eff_impersonate,
                            exp,
                            now,
                            key,
                            auth_fingerprint,
                        ),
                    )
                )
            return refreshed

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()
            if self.db_path is not None:
                self._run_db_op(lambda conn: conn.execute("DELETE FROM api_cache"))

    def close(self) -> None:
        with self._lock:
            if self._mem_conn is not None:
                try:
                    self._mem_conn.close()
                finally:
                    self._mem_conn = None
        if self.db_path is not None and self.db_path != ":memory:" and os.path.exists(self.db_path):
            conn = self._connect()
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                conn.commit()
            except sqlite3.OperationalError as exc:
                logger.debug("SQLite WAL checkpoint skipped during close: %s", exc)
            finally:
                conn.close()


class AsyncApiClient:
    """Optimized async API client with connection pooling, caching, proxy, bounded concurrency, and circuit breaker."""

    def __init__(
        self,
        default_timeout: float = 15.0,
        cache_ttl: float = 60.0,
        proxy_url: Optional[str] = None,
        proxy_pool: Optional[Any] = None,
        circuit_breaker: Optional[Any] = None,
        auth_config: Optional[AuthConfig] = None,
        max_concurrency: int = 25,
        impersonate: str = "chrome124",
        use_curl_cffi: bool = True,
        fallback_to_urllib: bool = True,
        tls_spoofer: Optional[Any] = None,
        cache_db_path: Optional[str] = None,
        clearance_bridge: Optional[Any] = None,
    ) -> None:
        self.default_timeout = default_timeout
        self.cache = ApiRequestCache(default_ttl_seconds=cache_ttl, db_path=cache_db_path)
        self.proxy_url = proxy_url
        self.proxy_pool = proxy_pool
        self.circuit_breaker = circuit_breaker
        self.clearance_bridge = clearance_bridge
        self.auth_config = auth_config or AuthConfig()
        self.max_concurrency = max(1, max_concurrency)
        self.semaphore = asyncio.Semaphore(self.max_concurrency)
        self.impersonate = impersonate
        self.use_curl_cffi = use_curl_cffi
        self.fallback_to_urllib = fallback_to_urllib
        if tls_spoofer is not None:
            self.tls_spoofer = tls_spoofer
        elif TLSJA4Spoofer is not None:
            self.tls_spoofer = TLSJA4Spoofer(impersonate_profile=impersonate)
        else:
            self.tls_spoofer = None
        self._session: Optional[Any] = None
        self._session_loop: Optional[asyncio.AbstractEventLoop] = None
        self._session_lock: Optional[asyncio.Lock] = None
        self._lock_loop: Optional[asyncio.AbstractEventLoop] = None

    async def _get_session(self) -> Any:
        current_loop = asyncio.get_running_loop()
        if self._session is not None and self._session_loop is current_loop:
            return self._session

        if self._session_lock is None or self._lock_loop is not current_loop:
            self._session_lock = asyncio.Lock()
            self._lock_loop = current_loop

        async with self._session_lock:
            if self._session is not None and self._session_loop is current_loop:
                return self._session
            if self._session is not None and self._session_loop is not current_loop:
                self._session = None
                self._session_loop = None

            if self.tls_spoofer is not None and CURL_CFFI_AVAILABLE:
                try:
                    session = self.tls_spoofer.get_session(max_clients=self.max_concurrency)
                except TypeError:
                    session = self.tls_spoofer.get_session()
            elif CurlAsyncSession is not None:
                session = CurlAsyncSession(
                    impersonate=self.impersonate,
                    max_clients=self.max_concurrency,
                )
            else:
                raise RuntimeError("curl_cffi AsyncSession is not available")

            self._session = session
            self._session_loop = current_loop
            return session

    async def close(self) -> None:
        if self._session is not None:
            try:
                await self._session.close()
            except Exception as exc:
                logger.debug("Failed to close curl_cffi session: %s", exc)
            finally:
                self._session = None
                self._session_loop = None
        self.cache.close()

    async def __aenter__(self) -> "AsyncApiClient":
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        await self.close()

    def _prepare_request(
        self,
        headers: Optional[Dict[str, str]] = None,
        data: Optional[Union[Dict[str, Any], bytes, str]] = None,
        proxy: Optional[str] = None,
        include_default_ua: bool = True,
    ) -> Tuple[Dict[str, str], Optional[bytes], Optional[str], Any]:
        req_headers: Dict[str, str] = {
            "Accept": "application/json, text/plain, */*",
        }
        if include_default_ua:
            req_headers["User-Agent"] = "BehavioralPlaywright-ApiClient/10.0"

        # Merge resolved auth headers without mutating caller dictionaries
        auth_hdrs = self.auth_config.get_headers()
        req_headers.update(auth_hdrs)
        if headers:
            req_headers.update(headers)

        body_bytes: Optional[bytes] = None
        if data is not None:
            if isinstance(data, dict):
                body_bytes = json.dumps(data).encode("utf-8")
                req_headers.setdefault("Content-Type", "application/json")
            elif isinstance(data, str):
                body_bytes = data.encode("utf-8")
            else:
                body_bytes = data

        # Resolve proxy (explicit > instance default > proxy_pool)
        eff_proxy = proxy or self.proxy_url
        selected_proxy_node = None
        if not eff_proxy and self.proxy_pool is not None:
            selected_proxy_node = self.proxy_pool.get_proxy()
            if selected_proxy_node:
                eff_proxy = selected_proxy_node.url

        return req_headers, body_bytes, eff_proxy, selected_proxy_node

    async def _make_curl_cffi_request(
        self,
        method: str,
        url: str,
        headers: Optional[Dict[str, str]] = None,
        data: Optional[Union[Dict[str, Any], bytes, str]] = None,
        timeout: Optional[float] = None,
        proxy: Optional[str] = None,
    ) -> ApiResponse:
        req_headers, body_bytes, eff_proxy, selected_proxy_node = self._prepare_request(
            headers=headers,
            data=data,
            proxy=proxy,
            include_default_ua=False,
        )
        effective_timeout = timeout or self.default_timeout
        session = await self._get_session()

        req_kwargs: Dict[str, Any] = {
            "headers": req_headers,
            "timeout": effective_timeout,
        }
        if body_bytes is not None:
            req_kwargs["data"] = body_bytes
        if eff_proxy:
            req_kwargs["proxies"] = {"http": eff_proxy, "https": eff_proxy}

        start = time.perf_counter()
        try:
            resp = await session.request(method.upper(), url, **req_kwargs)
            elapsed = (time.perf_counter() - start) * 1000.0
            status_code = int(resp.status_code)

            if selected_proxy_node and self.proxy_pool is not None:
                if status_code >= 500:
                    self.proxy_pool.report_failure(selected_proxy_node)
                else:
                    self.proxy_pool.report_success(selected_proxy_node, latency_ms=elapsed)

            return ApiResponse(
                status_code=status_code,
                headers=dict(resp.headers),
                body=resp.content,
                elapsed_ms=elapsed,
                cached=False,
                engine="curl_cffi",
                impersonate=self.impersonate,
            )
        except Exception as exc:
            if selected_proxy_node and self.proxy_pool is not None:
                self.proxy_pool.report_failure(selected_proxy_node)
            raise exc

    def _make_sync_request(
        self,
        method: str,
        url: str,
        headers: Optional[Dict[str, str]] = None,
        data: Optional[Union[Dict[str, Any], bytes, str]] = None,
        timeout: Optional[float] = None,
        proxy: Optional[str] = None,
    ) -> ApiResponse:
        req_headers, body_bytes, eff_proxy, selected_proxy_node = self._prepare_request(
            headers=headers,
            data=data,
            proxy=proxy,
            include_default_ua=True,
        )

        req = urllib.request.Request(url, data=body_bytes, headers=req_headers, method=method.upper())
        effective_timeout = timeout or self.default_timeout

        handlers = []
        if eff_proxy:
            handlers.append(urllib.request.ProxyHandler({"http": eff_proxy, "https": eff_proxy}))
        opener = urllib.request.build_opener(*handlers) if handlers else urllib.request.build_opener()

        start = time.perf_counter()
        try:
            with opener.open(req, timeout=effective_timeout) as resp:
                raw_body = resp.read()
                elapsed = (time.perf_counter() - start) * 1000.0
                resp_headers = dict(resp.headers)
                if selected_proxy_node and self.proxy_pool is not None:
                    self.proxy_pool.report_success(selected_proxy_node, latency_ms=elapsed)

                return ApiResponse(
                    status_code=resp.status,
                    headers=resp_headers,
                    body=raw_body,
                    elapsed_ms=elapsed,
                    cached=False,
                )

        except urllib.error.HTTPError as exc:
            elapsed = (time.perf_counter() - start) * 1000.0
            if selected_proxy_node and self.proxy_pool is not None:
                if exc.code >= 500:
                    self.proxy_pool.report_failure(selected_proxy_node)
                else:
                    self.proxy_pool.report_success(selected_proxy_node, latency_ms=elapsed)

            return ApiResponse(
                status_code=exc.code,
                headers=dict(exc.headers),
                body=exc.read(),
                elapsed_ms=elapsed,
                cached=False,
            )
        except Exception as exc:
            if selected_proxy_node and self.proxy_pool is not None:
                self.proxy_pool.report_failure(selected_proxy_node)
            raise exc

    async def request(
        self,
        method: str,
        url: str,
        headers: Optional[Dict[str, str]] = None,
        data: Optional[Union[Dict[str, Any], bytes, str]] = None,
        timeout: Optional[float] = None,
        cache_ttl: Optional[float] = None,
        use_cache: bool = True,
        proxy: Optional[str] = None,
    ) -> ApiResponse:
        method_upper = method.upper()

        auth_fp = _compute_auth_fingerprint(self.auth_config)
        cache_key = (
            (f"{method_upper}:{url}:auth={auth_fp}" if auth_fp else f"{method_upper}:{url}")
            if (use_cache and method_upper == "GET")
            else None
        )

        if cache_key:
            cached_resp = self.cache.get(cache_key, auth_fingerprint=auth_fp)
            if cached_resp:
                return cached_resp

        stale_entry = self.cache.get_stale(cache_key, auth_fingerprint=auth_fp) if cache_key else None
        effective_headers = dict(headers) if headers else None
        if stale_entry is not None:
            effective_headers = dict(effective_headers) if effective_headers else {}
            if not any(k.lower() == "if-none-match" for k in effective_headers):
                effective_headers["If-None-Match"] = stale_entry[1]

        bound_lease: Optional[Any] = None
        effective_proxy = proxy
        if self.clearance_bridge is not None:
            caller_ua: Optional[str] = None
            if effective_headers:
                for hk, hv in effective_headers.items():
                    if hk.lower() == "user-agent":
                        caller_ua = str(hv).strip()
                        break
            check_proxy = proxy or self.proxy_url
            bound_lease = self.clearance_bridge.get_bound_lease(
                url,
                user_agent=caller_ua,
                tls_impersonate=self.impersonate,
                proxy_url=check_proxy,
                invalidate_on_mismatch=True,
            )
            if bound_lease is not None:
                effective_headers = bound_lease.build_request_headers(effective_headers)
                if bound_lease.proxy_url:
                    effective_proxy = bound_lease.proxy_url

        async def _execute_fetch() -> ApiResponse:
            if self.use_curl_cffi and CURL_CFFI_AVAILABLE:
                return await self._make_curl_cffi_request(
                    method=method,
                    url=url,
                    headers=effective_headers,
                    data=data,
                    timeout=timeout,
                    proxy=effective_proxy,
                )

            if self.use_curl_cffi and not CURL_CFFI_AVAILABLE:
                if not self.fallback_to_urllib:
                    raise RuntimeError("curl_cffi is not available and fallback_to_urllib=False")
                logger.debug("curl_cffi unavailable; falling back to urllib.request threadpool.")

            loop = asyncio.get_running_loop()
            fetch_resp: ApiResponse = await loop.run_in_executor(
                None,
                lambda: self._make_sync_request(
                    method=method,
                    url=url,
                    headers=effective_headers,
                    data=data,
                    timeout=timeout,
                    proxy=effective_proxy,
                ),
            )
            return fetch_resp

        async with self.semaphore:
            if self.circuit_breaker is not None:
                resp = await self.circuit_breaker.execute(_execute_fetch, operation_name=f"api_{method_upper}")
            else:
                resp = await _execute_fetch()

        if self.clearance_bridge is not None and bound_lease is not None:
            if self.clearance_bridge.is_challenge_response(resp.status_code, resp.headers, resp.text):
                self.clearance_bridge.invalidate_lease(url)
            else:
                bound_lease.reuse_count += 1

        if cache_key and stale_entry is not None and resp.status_code == 304:
            refreshed = self.cache.refresh(
                cache_key,
                new_headers=resp.headers,
                ttl=cache_ttl,
                auth_fingerprint=auth_fp,
                engine=resp.engine,
                impersonate=resp.impersonate,
            )
            if refreshed is not None:
                refreshed.elapsed_ms = resp.elapsed_ms
                return refreshed

        if cache_key and 200 <= resp.status_code < 400 and resp.status_code != 304:
            self.cache.set(cache_key, resp, ttl=cache_ttl, auth_fingerprint=auth_fp)

        return resp

    async def batch_request(
        self,
        requests: List[Dict[str, Any]],
    ) -> List[ApiResponse]:
        """Executes concurrent batch API requests bounded by client max_concurrency semaphore."""
        tasks = [
            self.request(
                method=r.get("method", "GET"),
                url=r["url"],
                headers=r.get("headers"),
                data=r.get("data"),
                timeout=r.get("timeout"),
                cache_ttl=r.get("cache_ttl"),
                use_cache=r.get("use_cache", True),
                proxy=r.get("proxy"),
            )
            for r in requests
        ]
        return list(await asyncio.gather(*tasks))

    async def get(self, url: str, **kwargs: Any) -> ApiResponse:
        return await self.request("GET", url, **kwargs)

    async def post(self, url: str, data: Optional[Any] = None, **kwargs: Any) -> ApiResponse:
        return await self.request("POST", url, data=data, **kwargs)

    async def put(self, url: str, data: Optional[Any] = None, **kwargs: Any) -> ApiResponse:
        return await self.request("PUT", url, data=data, **kwargs)

    async def delete(self, url: str, **kwargs: Any) -> ApiResponse:
        return await self.request("DELETE", url, **kwargs)
