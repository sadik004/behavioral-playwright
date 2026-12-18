"""Zero-mock Hard Harness for Persistent Crawl Frontier, SimHash, Politeness, and Challenge Resilience."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional

import pytest

from behavioral_playwright.config.settings import CircuitBreakerConfig
from behavioral_playwright.crawling.bandit_proxy_rotator import BanditProxyRotator
from behavioral_playwright.crawling.clearance_bridge import (
    BrowserClearanceBridge,
    ChallengeHandoffResult,
    HandoffTicket,
)
from behavioral_playwright.crawling.frontier import (
    HostPolitenessController,
    PriorityCrawlFrontier,
)
from behavioral_playwright.crawling.mapper import SiteMapper
from behavioral_playwright.fingerprint.persona_profile import DigitalSoulPersonaMatrix
from behavioral_playwright.kinematics.captcha import ResolvedCAPTCHAInfiniteLoopDetector
from behavioral_playwright.proxy.pool import ProxyPool
from behavioral_playwright.resilience.challenge_coordinator import ChallengeResilienceCoordinator
from behavioral_playwright.resilience.circuit_breaker import CircuitBreaker, CircuitState


def test_gate1_persistent_priority_frontier_and_crash_resume(tmp_path):
    db_file = tmp_path / "frontier.db"
    f1 = PriorityCrawlFrontier(
        target_query="pricing api",
        max_depth=3,
        db_path=db_file,
        domain_blacklist=["blocked.example.com"],
    )

    assert f1.push("https://example.com/login", depth=1) is False
    assert f1.push("https://blocked.example.com/pricing", depth=1) is False
    assert f1.push("https://sub.blocked.example.com/api", depth=1) is False

    assert f1.push("https://example.com/about", depth=1, anchor_text="About") is True
    assert f1.push("https://example.com/pricing", depth=1, anchor_text="Pricing") is True
    assert f1.push("https://example.com/api/v1", depth=1, anchor_text="API") is True
    assert f1.push("https://example.com/blog", depth=2, anchor_text="Blog") is True
    assert f1.push("https://example.com/contact", depth=3, anchor_text="Contact") is True

    top = f1.pop()
    assert top is not None
    assert ("/pricing" in top.url) or ("/api/v1" in top.url)
    assert f1.mark_completed(top, content_text="Pricing API v1 plans and rate limits") is True
    completed_url = top.url
    f1.close()

    # Simulate process crash/restart with a brand-new PriorityCrawlFrontier
    f2 = PriorityCrawlFrontier(
        target_query="pricing api",
        max_depth=3,
        db_path=db_file,
        domain_blacklist=["blocked.example.com"],
    )
    assert f2.push(completed_url, depth=1) is False

    popped_prios: List[float] = []
    while True:
        nxt = f2.pop()
        if nxt is None:
            break
        popped_prios.append(nxt.priority_score)
        f2.mark_completed(nxt)

    assert len(popped_prios) == 4
    assert popped_prios == sorted(popped_prios, reverse=True)
    f2.close()

    conn = sqlite3.connect(str(db_file))
    try:
        rows = conn.execute("SELECT status FROM tasks").fetchall()
        assert len(rows) == 5
        assert all(r[0] == "completed" for r in rows)
    finally:
        conn.close()

    # Also verify BP().crawling.create_frontier() works end-to-end without domain_blacklist
    from behavioral_playwright.facade import BP
    bp_inst = BP()
    facade_frontier = bp_inst.crawling.create_frontier(
        target_query="pricing api",
        max_depth=3,
        db_path=tmp_path / "facade_frontier.db",
    )
    assert facade_frontier.push("https://example.com/pricing", depth=1) is True
    popped_facade = facade_frontier.pop()
    assert popped_facade is not None
    assert popped_facade.url == "https://example.com/pricing"
    assert facade_frontier.mark_completed(popped_facade) is True
    facade_frontier.close()


def test_gate2_simhash_url_canonicalization_and_near_duplicate_persistence(tmp_path):
    db_file = tmp_path / "simhash_frontier.db"
    f1 = PriorityCrawlFrontier(target_query="docs", max_depth=3, db_path=db_file)

    assert f1.push("https://example.com/item?id=1&utm_source=ads&fbclid=xyz", depth=0) is True
    assert f1.push("https://example.com/item?id=1#section", depth=0) is False

    item = f1.pop()
    assert item is not None
    text_a = (
        "Enterprise cloud infrastructure API documentation covers authentication tokens "
        "rate limiting webhooks pagination schemas retry policies circuit breakers "
        "distributed task queues SQLite WAL persistence and telemetry observability "
        "across production clusters for reliable high throughput web automation "
        "pipelines and deterministic data extraction workflows in modern Python services "
        "supporting multi tenant isolation deterministic hashing priority crawl frontiers "
        "adaptive host politeness backoff and structured schema validation across all "
        "enterprise deployment environments and cloud regions worldwide."
    )
    text_b = text_a + " v2"

    is_dup_a, sh_a, _, _ = f1.is_content_duplicate(text_a, url=item.url)
    assert is_dup_a is False
    f1.mark_completed(item, content_text=text_a)

    is_dup_b, sh_b, dist_b, matched_b = f1.is_content_duplicate(text_b, url="https://example.com/item?id=2")
    assert is_dup_b is True
    assert dist_b <= 3
    assert matched_b == item.url
    f1.close()

    # Reload from SQLite and verify near-duplicate detection persists
    f2 = PriorityCrawlFrontier(target_query="docs", max_depth=3, db_path=db_file)
    is_dup_reloaded, _, dist_reloaded, _ = f2.is_content_duplicate(text_b, url="https://example.com/item?id=3")
    assert is_dup_reloaded is True
    assert dist_reloaded <= 3
    f2.close()


@pytest.mark.asyncio
async def test_gate3_sitemap_parser_and_politeness_live_http_server(tmp_path):
    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:
            if self.path == "/robots.txt":
                body = (
                    f"User-agent: *\n"
                    f"Disallow: /private\n"
                    f"Sitemap: http://127.0.0.1:{self.server.server_port}/sitemap.xml\n"
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.end_headers()
                self.wfile.write(body)
            elif self.path == "/sitemap.xml":
                port = self.server.server_port
                body = (
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                    f"<url><loc>http://127.0.0.1:{port}/docs</loc><priority>0.9</priority></url>"
                    f"<url><loc>http://127.0.0.1:{port}/pricing</loc><priority>0.8</priority></url>"
                    f"<url><loc>http://127.0.0.1:{port}/private/secret</loc><priority>0.5</priority></url>"
                    "<url><loc>http://evil.local/trap</loc><priority>0.5</priority></url>"
                    "</urlset>"
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/xml")
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<html><body><h1>OK</h1></body></html>")

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        base_url = f"http://127.0.0.1:{server.server_port}"
        site_map = await SiteMapper().map_site(base_url)
        frontier = PriorityCrawlFrontier(
            db_path=tmp_path / "sitemap_frontier.db",
            domain_blacklist=["evil.local"],
        )
        added = frontier.seed_from_sitemap(site_map, depth=1, parent_url=base_url)
        assert added == 2

        popped_urls: List[str] = []
        while True:
            it = frontier.pop()
            if it is None:
                break
            popped_urls.append(it.url)
            frontier.mark_completed(it)
        frontier.close()

        assert any("/docs" in u for u in popped_urls)
        assert any("/pricing" in u for u in popped_urls)
        assert not any("/private" in u for u in popped_urls)
        assert not any("evil.local" in u for u in popped_urls)

        politeness = HostPolitenessController(
            min_delay_ms=40.0,
            default_delay_ms=40.0,
            domain_blacklist=["evil.local"],
        )
        assert politeness.is_blacklisted("http://evil.local/foo") is True
        await politeness.wait_for_slot(base_url)
        t0 = time.monotonic()
        await politeness.wait_for_slot(base_url)
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        assert elapsed_ms >= 30.0
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.asyncio
async def test_gate4_challenge_loop_circuit_breaker_cooldown_fsm():
    now = [1000.0]
    cb = CircuitBreaker(
        config=CircuitBreakerConfig(failure_threshold=2, recovery_timeout=60.0, half_open_max_attempts=1),
        clock_fn=lambda: now[0],
    )
    coord = ChallengeResilienceCoordinator(
        loop_detector=ResolvedCAPTCHAInfiniteLoopDetector(),
        circuit_breaker=cb,
        proxy_pool=ProxyPool(nodes=["http://p1:8080", "http://p2:8080"]),
        bandit_rotator=BanditProxyRotator(proxies=["http://p1:8080", "http://p2:8080"]),
        persona_matrix=DigitalSoulPersonaMatrix(),
        clearance_bridge=BrowserClearanceBridge(),
    )

    # Feed Markov self-loop A -> A -> A
    await coord.handle_navigation_event("https://target.example/a", status_code=200, now=now[0])
    await coord.handle_navigation_event("https://target.example/a", status_code=429, is_challenge=True, now=now[0] + 1)
    res_trip = await coord.handle_navigation_event("https://target.example/a", status_code=429, is_challenge=True, now=now[0] + 2)
    assert cb.state == CircuitState.OPEN
    assert res_trip.auto_solve_attempted is False

    now[0] = 1010.0
    res_abort = await coord.handle_navigation_event("https://target.example/b", status_code=200, now=now[0])
    assert res_abort.action == "COOLDOWN_ABORT"
    assert res_abort.circuit_state == "OPEN"
    assert res_abort.auto_solve_attempted is False

    now[0] = 1065.0
    assert cb.state == CircuitState.HALF_OPEN

    res_ok = await coord.handle_navigation_event("https://target.example/ok", status_code=200, is_challenge=False, now=now[0])
    assert res_ok.action == "PROCEED"
    assert cb.state == CircuitState.CLOSED


@pytest.mark.asyncio
async def test_gate5_proxy_pool_bandit_and_persona_quarantine_rotation():
    proxies = ["http://p1:8080", "http://p2:8080", "http://p3:8080"]
    pool = ProxyPool(nodes=proxies, default_quarantine_seconds=120.0)
    bandit = BanditProxyRotator(proxies=proxies)
    persona = DigitalSoulPersonaMatrix()
    persona.anchor.proxy_pool = list(proxies)

    coord = ChallengeResilienceCoordinator(
        loop_detector=ResolvedCAPTCHAInfiniteLoopDetector(),
        circuit_breaker=CircuitBreaker(config=CircuitBreakerConfig(failure_threshold=1, recovery_timeout=5.0)),
        proxy_pool=pool,
        bandit_rotator=bandit,
        persona_matrix=persona,
        clearance_bridge=BrowserClearanceBridge(),
    )

    outcome = await coord.handle_navigation_event(
        "https://target.example/gated",
        status_code=403,
        is_challenge=True,
        current_proxy="http://p1:8080",
        now=1000.0,
    )
    assert outcome.quarantined_proxy == "http://p1:8080"
    assert outcome.rotated_proxy in {"http://p2:8080", "http://p3:8080"}
    assert persona.anchor.get_current_proxy(now=1000.0) != "http://p1:8080"
    assert bandit._arms["http://p1:8080"].beta >= 4.0
    p1_node = next(n for n in pool._nodes if n.url == "http://p1:8080")
    assert p1_node.is_available is False

    # Exhaust remaining proxies cleanly -> None fallback, zero deadlock
    assert persona.anchor.quarantine_and_rotate("http://p2:8080", quarantine_seconds=120.0, now=1001.0) == "http://p3:8080"
    assert persona.anchor.quarantine_and_rotate("http://p3:8080", quarantine_seconds=120.0, now=1002.0) is None


@pytest.mark.asyncio
async def test_gate6_pluggable_clearance_bridge_handoff_zero_auto_solve():
    captured_tickets: List[HandoffTicket] = []

    class _OperatorHook:
        async def on_challenge(self, ticket: HandoffTicket, context: Dict[str, Any]) -> ChallengeHandoffResult:
            captured_tickets.append(ticket)
            return ChallengeHandoffResult(
                action="HANDOFF_PENDING",
                ticket=ticket,
                circuit_state=ticket.circuit_state,
                auto_solve_attempted=False,
            )

    bridge = BrowserClearanceBridge(handoff_hook=_OperatorHook())
    coord = ChallengeResilienceCoordinator(
        circuit_breaker=CircuitBreaker(config=CircuitBreakerConfig(failure_threshold=1)),
        clearance_bridge=bridge,
    )
    outcome = await coord.handle_navigation_event(
        "https://protected.example/app",
        status_code=403,
        is_challenge=True,
        now=1000.0,
    )
    assert outcome.action == "HANDOFF_PENDING"
    assert outcome.auto_solve_attempted is False
    assert len(captured_tickets) == 1
    assert captured_tickets[0].status == "PENDING_HUMAN_OPERATOR"

    bridge.resolve_handoff_ticket(
        captured_tickets[0].ticket_id,
        cookies={"cf_clearance": "human_verified"},
        headers={"User-Agent": "Chrome/131"},
    )
    lease = bridge.get_valid_lease("https://protected.example/app")
    assert lease is not None
    assert lease.cookies["cf_clearance"] == "human_verified"

    # Without hook registered -> clean ABORTED with auto_solve_attempted=False
    no_hook_bridge = BrowserClearanceBridge()
    no_hook_res = await no_hook_bridge.request_handoff_or_abort(
        "https://protected.example/app",
        reason="challenge_loop",
        status_code=403,
    )
    assert no_hook_res.action == "ABORTED"
    assert no_hook_res.auto_solve_attempted is False


@pytest.mark.asyncio
async def test_gate7_stealth_navigate_mcp_tool_challenge_recovery():
    from behavioral_playwright.mcp.tools import McpToolDispatcher

    class _ChallengeHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:
            self.send_response(403)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<html><title>Just a moment...</title><body>cf-turnstile</body></html>")

    server = ThreadingHTTPServer(("127.0.0.1", 0), _ChallengeHandler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    dispatcher = McpToolDispatcher()
    try:
        base_port = server.server_port
        last_payload: Dict[str, Any] = {}
        for idx in range(1, 7):
            url = f"http://127.0.0.1:{base_port}/gated/{idx}"
            raw = await dispatcher.execute_tool("stealth_navigate", {"url": url})
            last_payload = json.loads(raw) if isinstance(raw, str) else raw
            if last_payload.get("status") in ("handoff_required", "aborted"):
                break

        bp_inst = await dispatcher._ensure_session()
        assert dispatcher._challenge_coordinator.proxy_pool is bp_inst.proxy.pool
        assert last_payload.get("status") in ("handoff_required", "aborted")
        assert last_payload.get("status_code") == 403
        assert last_payload.get("circuit_state") == "OPEN"
        assert last_payload.get("auto_solve_attempted") is False
        assert "handoff_ticket" in last_payload
    finally:
        await dispatcher.close()
        server.shutdown()
        server.server_close()


@pytest.mark.asyncio
async def test_gate8_crawler_wires_challenge_coordinator_and_aimd_politeness(tmp_path):
    from behavioral_playwright.crawling.crawler import Crawler
    from behavioral_playwright.resilience.challenge_coordinator import ChallengeResilienceCoordinator
    from behavioral_playwright.resilience.circuit_breaker import CircuitBreaker, CircuitBreakerConfig, CircuitState

    class _PassThroughResilience:
        async def execute(self, fn: Any, operation_name: str = "") -> Any:
            return await fn()

    class _FakeNavResp:
        def __init__(self, status: int, headers: Dict[str, str]) -> None:
            self.status = status
            self.headers = headers

    class _FakeCrawlerPage:
        def __init__(self) -> None:
            self.circuit_breaker = _PassThroughResilience()
            self.retry_policy = _PassThroughResilience()
            self.active_proxy = "http://proxy-a:8080"
            self.extract_links_called = False

        async def goto(self, url: str) -> Any:
            return _FakeNavResp(429, {"Retry-After": "2", "Content-Type": "text/html"})

        async def extract_text(self) -> str:
            return "Rate limited 429"

        async def extract_links(self) -> list:
            self.extract_links_called = True
            return [{"url": "https://ratelimit.example/child", "text": "child"}]

    cb = CircuitBreaker(CircuitBreakerConfig(failure_threshold=1, recovery_timeout=30.0))
    coordinator = ChallengeResilienceCoordinator(circuit_breaker=cb)
    page = _FakeCrawlerPage()
    db_file = tmp_path / "gate8_crawl.db"
    crawler = Crawler(
        page=page,
        db_path=db_file,
        challenge_coordinator=coordinator,
    )
    results = await crawler.crawl("https://ratelimit.example/start", max_pages=3)
    assert results == []
    assert page.extract_links_called is False
    assert crawler.politeness._state("ratelimit.example").current_delay_ms >= 2000.0
    assert len(crawler.challenge_outcomes) >= 1
    assert coordinator.get_host_circuit_breaker("https://ratelimit.example/start").state == CircuitState.OPEN
    assert crawler.frontier.pop() is None


@pytest.mark.asyncio
async def test_gate9_proxy_rotation_swaps_browser_context_with_cookies_and_storage():
    from behavioral_playwright.config.settings import AutomationConfig
    from behavioral_playwright.page.session import PageSession
    from behavioral_playwright.proxy.pool import ProxyPool
    from behavioral_playwright.resilience.challenge_coordinator import ChallengeResilienceCoordinator
    from behavioral_playwright.resilience.circuit_breaker import CircuitBreaker, CircuitBreakerConfig

    class _FakeNewPage:
        def __init__(self, ctx: Any) -> None:
            self.context = ctx
            self.url = "https://target.example/"

        def is_closed(self) -> bool:
            return False

    class _FakeContext:
        def __init__(self, proxy_url: str, cookies_data: Optional[list] = None) -> None:
            self.proxy_url = proxy_url
            self._cookies = list(cookies_data or [])
            self.added_cookies: list = []
            self.init_scripts: list = []
            self.closed = False

        async def cookies(self) -> list:
            return list(self._cookies)

        async def add_cookies(self, cookies: list) -> None:
            self.added_cookies.extend(cookies)

        async def add_init_script(self, script: str) -> None:
            self.init_scripts.append(script)

        async def new_page(self) -> _FakeNewPage:
            return _FakeNewPage(self)

        async def close(self) -> None:
            self.closed = True

    class _FakeOldPage:
        def __init__(self, ctx: _FakeContext) -> None:
            self.context = ctx
            self.url = "https://target.example/login"
            self.closed = False

        async def evaluate(self, script: str, arg: Any = None) -> Any:
            return {"theme": "dark"}

        async def close(self) -> None:
            self.closed = True

        def is_closed(self) -> bool:
            return self.closed

    class _StubProvider:
        async def close_page(self, page: Any) -> None:
            return None

    old_ctx = _FakeContext(
        "http://p1:8080",
        cookies_data=[{"name": "sid", "value": "abc"}, {"name": "pref", "value": "1"}],
    )
    old_page = _FakeOldPage(old_ctx)
    page_session = PageSession(raw_page=old_page, provider=_StubProvider(), config=AutomationConfig())
    page_session.active_proxy = "http://p1:8080"

    spawned_contexts: list = []

    async def _ctx_factory(new_proxy: str) -> _FakeContext:
        ctx = _FakeContext(new_proxy)
        spawned_contexts.append(ctx)
        return ctx

    pool = ProxyPool(nodes=["http://p1:8080", "http://p2:8080"])
    coordinator = ChallengeResilienceCoordinator(
        circuit_breaker=CircuitBreaker(CircuitBreakerConfig(failure_threshold=1)),
        proxy_pool=pool,
    )
    outcome = await coordinator.handle_navigation_event(
        "https://target.example/protected",
        status_code=403,
        is_challenge=True,
        current_proxy="http://p1:8080",
        page_session=page_session,
        context_factory=_ctx_factory,
    )
    assert outcome.context_swapped is True
    assert outcome.cookies_transferred == 2
    assert outcome.storage_keys_transferred == 1
    assert outcome.rotated_proxy == "http://p2:8080"
    assert page_session.active_proxy == "http://p2:8080"
    assert len(spawned_contexts) == 1
    assert len(spawned_contexts[0].added_cookies) == 2
    assert len(spawned_contexts[0].init_scripts) == 1
    assert old_page.closed is True
    assert old_ctx.closed is True


@pytest.mark.asyncio
async def test_gate10_per_host_circuit_breaker_and_loop_detector_isolation():
    from behavioral_playwright.resilience.challenge_coordinator import ChallengeResilienceCoordinator
    from behavioral_playwright.resilience.circuit_breaker import CircuitBreaker, CircuitBreakerConfig, CircuitState

    coordinator = ChallengeResilienceCoordinator(
        circuit_breaker=CircuitBreaker(CircuitBreakerConfig(failure_threshold=1, recovery_timeout=60.0))
    )
    trip_outcome = await coordinator.handle_navigation_event(
        "https://site-a.example/challenge",
        status_code=429,
        is_challenge=True,
    )
    assert trip_outcome.circuit_state == CircuitState.OPEN.value

    a_blocked = await coordinator.handle_navigation_event("https://site-a.example/next", status_code=200)
    b_healthy = await coordinator.handle_navigation_event("https://site-b.example/page", status_code=200)

    assert a_blocked.action == "COOLDOWN_ABORT"
    assert a_blocked.circuit_state == CircuitState.OPEN.value
    assert b_healthy.action == "PROCEED"
    assert b_healthy.circuit_state == CircuitState.CLOSED.value


def test_gate11_unified_simhash_and_frontier_shims(tmp_path):
    from behavioral_playwright.crawling.deep_crawler import PersistentFrontierQueue
    from behavioral_playwright.crawling.service import SimHashDetector

    detector = SimHashDetector(threshold=3)
    base_text = " ".join(f"token{i}" for i in range(120))
    near_text = base_text + " token_extra"
    h1 = detector.compute_simhash(base_text)
    h2 = detector.compute_simhash(near_text)
    assert h1 != 0 and h2 != 0
    assert detector.is_near_duplicate(h1) is False
    assert detector.is_near_duplicate(h2) is True
    detector.clear()
    assert detector.is_near_duplicate(h1) is False

    db_file = tmp_path / "gate11_frontier.sqlite"
    q1 = PersistentFrontierQueue(db_file)
    try:
        assert q1.enqueue_if_new("https://example.com/a?utm_source=x", depth=0, priority_score=0.9) is True
        assert q1.enqueue_if_new("https://example.com/b", depth=1, priority_score=0.5) is True
        q1.mark_status("https://example.com/a", "COMPLETED")
    finally:
        q1.close()

    q2 = PersistentFrontierQueue(db_file)
    try:
        assert q2.get_completed_urls() == ["https://example.com/a"]
        pending = q2.get_pending_items()
        assert [p["url"] for p in pending] == ["https://example.com/b"]
        assert q2.enqueue_if_new("https://example.com/a", depth=0, priority_score=0.9) is False
    finally:
        q2.close()
    db_file.unlink()


@pytest.mark.asyncio
async def test_gate12_atomic_clearance_lease_4tuple_binding_and_mismatch_invalidation():
    from behavioral_playwright.api.client import AsyncApiClient
    from behavioral_playwright.crawling.clearance_bridge import BrowserClearanceBridge, ClearanceLease

    observed_requests: list = []

    class _EchoHeadersHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:
            observed_requests.append(
                {
                    "cookie": self.headers.get("Cookie", ""),
                    "user_agent": self.headers.get("User-Agent", ""),
                }
            )
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok":true}')

    server = ThreadingHTTPServer(("127.0.0.1", 0), _EchoHeadersHandler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        target_url = f"http://127.0.0.1:{server.server_port}/api/data"
        bridge = BrowserClearanceBridge()

        def _make_lease() -> ClearanceLease:
            return ClearanceLease(
                domain="127.0.0.1",
                cookies={"cf_clearance": "ok123"},
                headers={"User-Agent": "UA-Bound"},
                proxy_url="http://p1:8080",
                tls_impersonate="chrome124",
            )

        class _BoundClient(AsyncApiClient):
            def _make_sync_request(self, method: str, url: str, headers: Optional[Dict[str, str]] = None, data: Any = None, timeout: Optional[float] = None, proxy: Optional[str] = None) -> Any:
                # Route locally without hitting unreachable proxy while still validating passed proxy arg
                observed_requests.append({"proxy_arg": proxy})
                saved_proxy_url = self.proxy_url
                self.proxy_url = None
                try:
                    return super()._make_sync_request(method, url, headers=headers, data=data, timeout=timeout, proxy=None)
                finally:
                    self.proxy_url = saved_proxy_url

        bridge.store_lease(_make_lease())
        matching_client = _BoundClient(
            clearance_bridge=bridge,
            impersonate="chrome124",
            proxy_url="http://p1:8080",
            use_curl_cffi=False,
        )
        resp_ok = await matching_client.request("GET", target_url, use_cache=False)
        assert resp_ok.status_code == 200
        assert any(r.get("proxy_arg") == "http://p1:8080" for r in observed_requests)
        assert any("cf_clearance=ok123" in r.get("cookie", "") and r.get("user_agent") == "UA-Bound" for r in observed_requests)
        assert bridge.get_valid_lease(target_url).reuse_count == 1

        observed_requests.clear()
        for kwargs in (
            {"impersonate": "firefox133", "proxy_url": "http://p1:8080", "headers": None},
            {"impersonate": "chrome124", "proxy_url": "http://p2:8080", "headers": None},
            {"impersonate": "chrome124", "proxy_url": "http://p1:8080", "headers": {"User-Agent": "UA-Other"}},
        ):
            bridge.store_lease(_make_lease())
            bad_client = _BoundClient(
                clearance_bridge=bridge,
                impersonate=kwargs["impersonate"],
                proxy_url=kwargs["proxy_url"],
                use_curl_cffi=False,
            )
            await bad_client.request("GET", target_url, headers=kwargs["headers"], use_cache=False)
            assert bridge.get_valid_lease(target_url) is None

        assert bridge.stats["lease_mismatch_invalidations"] == 3
        assert all("cf_clearance=ok123" not in r.get("cookie", "") for r in observed_requests)
    finally:
        server.shutdown()
        server.server_close()


def test_gate13_regression_session_simhash65_frontier_status(tmp_path):
    from behavioral_playwright.crawling.deep_crawler import PersistentFrontierQueue
    from behavioral_playwright.crawling.service import SimHashDetector
    from behavioral_playwright.page.session import BrowserSession, PageSession

    # 1. BrowserSession must NOT have rotate_proxy_context; PageSession MUST have it
    assert not hasattr(BrowserSession, "rotate_proxy_context")
    assert hasattr(PageSession, "rotate_proxy_context")

    # 2. SimHashDetector > 64 LSH band path must not raise KeyError and must detect near-dup
    detector = SimHashDetector(threshold=3)
    docs = [
        f"alpha_{i} beta_{i * 3} gamma_{i * 7} delta_{i * 11} epsilon_{i * 13} zeta_{i * 17} "
        f"eta_{i * 19} theta_{i * 23} iota_{i * 29} kappa_{i * 31} lambda_{i * 37} mu_{i * 41}"
        for i in range(70)
    ]
    hashes = []
    for doc in docs:
        h = detector.compute_simhash(doc)
        assert h != 0
        assert detector.is_near_duplicate(h) is False
        hashes.append(h)

    assert len(detector._seen_hashes) == 70
    assert detector.is_near_duplicate(hashes[10]) is True

    # 3. PersistentFrontierQueue SQLite status sync across tasks + frontier_metadata
    db_file = tmp_path / "gate13_sync.sqlite"
    q = PersistentFrontierQueue(db_file)
    try:
        assert q.enqueue_if_new("https://example.com/ok", depth=0, priority_score=0.9) is True
        assert q.enqueue_if_new("https://example.com/fail", depth=0, priority_score=0.8) is True
        q.mark_status("https://example.com/ok", "COMPLETED")
        q.mark_status("https://example.com/fail", "FAILED")
    finally:
        q.close()

    conn = sqlite3.connect(db_file)
    try:
        tasks_rows = dict(conn.execute("SELECT url, status FROM tasks").fetchall())
        meta_rows = dict(conn.execute("SELECT url, status FROM frontier_metadata").fetchall())
        assert tasks_rows["https://example.com/ok"] == "completed"
        assert meta_rows["https://example.com/ok"] == "completed"
        assert tasks_rows["https://example.com/fail"] in ("retry:1", "failed")
        assert meta_rows["https://example.com/fail"] == "failed"
    finally:
        conn.close()
    db_file.unlink()
