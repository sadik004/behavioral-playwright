"""Regression tests for 5 runtime and resource bugfixes."""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

import pytest

from behavioral_playwright.browser.playwright_provider import PlaywrightProvider
from behavioral_playwright.browser.pool import BrowserPoolManager
from behavioral_playwright.config.settings import AutomationConfig, BrowserConfig, CircuitBreakerConfig
from behavioral_playwright.crawling.service import CrawlingService
from behavioral_playwright.crawling.world_class_engine import WorldClassCrawlerEngine
from behavioral_playwright.handoff.session_handoff import SessionHandoff
from behavioral_playwright.resilience.circuit_breaker import CircuitBreaker, CircuitState
from behavioral_playwright.resilience.recovery import RecoveryManager


@pytest.mark.asyncio
async def test_session_handoff_no_arg_and_tier4_fallback() -> None:
    handoff = SessionHandoff()
    assert handoff.page is None

    ticket = handoff.create_handoff_ticket(url="https://example.com/gated", reason="tier_exhausted")
    assert ticket["url"] == "https://example.com/gated"
    assert ticket["handoff_status"] == "PENDING_HUMAN_OPERATOR"

    with pytest.raises(RuntimeError, match="active PageSession"):
        await handoff.export()

    with pytest.raises(RuntimeError, match="active PageSession"):
        await handoff.restore({"cookies": []})

    class _ExhaustedTieredCrawler:
        async def fetch_with_escalation(self, url: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
            return {"html": "", "tier": 3, "status": "failed"}

    # When tiered_crawler is None and Tier 1-3 fail/unavailable, Tier 4 SessionHandoff() must succeed
    import sys
    import types

    service = CrawlingService()

    # Force Tier 1/2-3 to fail cleanly without external network calls
    fake_net = types.ModuleType("behavioral_playwright.providers.network")

    class _UnavailableCurl:
        def is_available(self) -> bool:
            return False

    fake_net.CurlCffiProvider = _UnavailableCurl  # type: ignore[attr-defined]
    orig_net = sys.modules.get("behavioral_playwright.providers.network")
    sys.modules["behavioral_playwright.providers.network"] = fake_net

    # Also make TieredCrawlerService.crawl raise so it reaches Tier 4 deterministically
    import behavioral_playwright.crawling.service as svc_mod

    orig_tiered = svc_mod.TieredCrawlerService

    class _FailingTiered:
        async def crawl(self, *args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("tiers 2-3 exhausted")

    svc_mod.TieredCrawlerService = _FailingTiered  # type: ignore[misc]
    try:
        res = await service.escalate_and_fetch("https://protected.example/checkout")
        assert res["status"] == "handoff_required"
        assert res["tier"] == 4
        assert res["handoff_ready"] is True
        assert isinstance(res["ticket"], dict)
        assert res["ticket"]["url"] == "https://protected.example/checkout"
        assert res["ticket"]["handoff_status"] == "PENDING_HUMAN_OPERATOR"
    finally:
        svc_mod.TieredCrawlerService = orig_tiered
        if orig_net is not None:
            sys.modules["behavioral_playwright.providers.network"] = orig_net
        else:
            sys.modules.pop("behavioral_playwright.providers.network", None)


@pytest.mark.asyncio
async def test_playwright_provider_goto_returns_response_and_new_context() -> None:
    class _FakeResponse:
        status = 429
        headers = {"retry-after": "5"}

    class _FakeRawPage:
        async def goto(self, url: str, wait_until: str = "domcontentloaded", timeout: int = 30000) -> Any:
            return _FakeResponse()

    class _FakeContext:
        def __init__(self, kwargs: Dict[str, Any]) -> None:
            self.kwargs = kwargs
            self.routes: List[Any] = []
            self.closed = False

        async def route(self, pattern: str, handler: Any) -> None:
            self.routes.append((pattern, handler))

        async def close(self) -> None:
            self.closed = True

    class _FakeBrowser:
        def __init__(self) -> None:
            self.created: List[_FakeContext] = []

        def is_connected(self) -> bool:
            return True

        async def new_context(self, **kwargs: Any) -> _FakeContext:
            ctx = _FakeContext(kwargs)
            self.created.append(ctx)
            return ctx

    provider = PlaywrightProvider(BrowserConfig())
    provider._current_page = _FakeRawPage()  # type: ignore[assignment]
    resp = await provider.goto("https://example.com")
    assert getattr(resp, "status", None) == 429
    assert getattr(resp, "headers", {}).get("retry-after") == "5"

    fake_browser = _FakeBrowser()
    provider._browser = fake_browser  # type: ignore[assignment]
    provider._context = _FakeContext({"persistent": True})  # type: ignore[assignment]

    async with provider.ephemeral_context(proxy={"server": "http://p1:8080"}) as ctx:
        assert ctx is not provider._context
        assert ctx.kwargs["proxy"] == {"server": "http://p1:8080"}  # type: ignore[attr-defined]
        assert ctx.closed is False  # type: ignore[attr-defined]
    assert len(fake_browser.created) == 1
    assert fake_browser.created[0].closed is True


@pytest.mark.asyncio
async def test_recovery_manager_closes_old_page_and_resets_breaker_only_on_verified_success() -> None:
    class _FakePage:
        def __init__(self, alive: bool = True) -> None:
            self.alive = alive
            self.closed = False

        def is_closed(self) -> bool:
            return self.closed

        async def close(self) -> None:
            self.closed = True

        async def evaluate(self, script: str) -> Any:
            if not self.alive:
                raise RuntimeError("page dead")
            if "1 + 1" in script:
                return 2
            if "2 + 2" in script:
                return {"sum": 4, "ready": "complete"}
            return "complete"

    class _FakeProvider:
        def __init__(self, next_pages: List[Any]) -> None:
            self._pages = list(next_pages)

        async def new_page(self) -> Any:
            nxt = self._pages.pop(0)
            if isinstance(nxt, BaseException):
                raise nxt
            return nxt

    class _FakeSession:
        def __init__(self, raw_page: Any, provider: Any, cb: CircuitBreaker) -> None:
            self.raw_page = raw_page
            self.provider = provider
            self.circuit_breaker = cb
            self.config = AutomationConfig()

    # Case 1: Successful recovery closes old_raw_page and resets breaker to CLOSED
    old_page = _FakePage(alive=True)
    new_page = _FakePage(alive=True)
    cb1 = CircuitBreaker(CircuitBreakerConfig(failure_threshold=1, recovery_timeout=60.0))
    cb1.record_failure()
    assert cb1.state == CircuitState.OPEN

    session1 = _FakeSession(old_page, _FakeProvider([new_page]), cb1)
    rm1 = RecoveryManager(session_id="rec-ok")
    ok = await rm1.execute_recovery(session1, RuntimeError("Target closed"), restore_url=False)
    assert ok is True
    assert old_page.closed is True
    assert session1.raw_page is new_page
    assert cb1.state == CircuitState.CLOSED

    # Case 2: Failed recovery leaves circuit breaker OPEN
    cb2 = CircuitBreaker(CircuitBreakerConfig(failure_threshold=1, recovery_timeout=60.0))
    cb2.record_failure()
    assert cb2.state == CircuitState.OPEN

    session2 = _FakeSession(
        _FakePage(alive=True),
        _FakeProvider([RuntimeError("browser crashed"), RuntimeError("browser crashed")]),
        cb2,
    )
    rm2 = RecoveryManager(session_id="rec-fail")
    failed = await rm2.execute_recovery(session2, RuntimeError("Target closed"), restore_url=False, max_attempts=2)
    assert failed is False
    assert cb2.state == CircuitState.OPEN


@pytest.mark.asyncio
async def test_browser_pool_active_contexts_no_underflow_on_new_context_error() -> None:
    class _FakeCtx:
        async def route(self, pattern: str, handler: Any) -> None:
            return None

        async def close(self) -> None:
            return None

    class _FlakyBrowser:
        def __init__(self) -> None:
            self.calls = 0

        def is_connected(self) -> bool:
            return True

        async def new_context(self, **kwargs: Any) -> _FakeCtx:
            self.calls += 1
            if self.calls == 2:
                raise RuntimeError("new_context boom")
            return _FakeCtx()

    pool = BrowserPoolManager(BrowserConfig(), max_concurrent_pages=4)
    pool._browser = _FlakyBrowser()  # type: ignore[assignment]
    pool._semaphore = asyncio.Semaphore(4)
    pool._initialized = True

    async with pool.get_context():
        assert pool.active_contexts == 1
        with pytest.raises(RuntimeError, match="new_context boom"):
            async with pool.get_context():
                pass
        assert pool.active_contexts == 1

    assert pool.active_contexts == 0


@pytest.mark.asyncio
async def test_world_class_engine_lowercase_etag_and_last_modified(tmp_path: Any) -> None:
    db_file = tmp_path / "wc_delta.db"
    engine = WorldClassCrawlerEngine(delta_db_path=db_file)
    try:
        async def _fake_raw_fetch(
            url: str,
            headers: Optional[Dict[str, str]] = None,
            proxy: Optional[str] = None,
        ) -> Dict[str, Any]:
            return {
                "status": 200,
                "body": "<html><body><main><h1>Title</h1><p>Valid body content with enough text for distillation and delta verification.</p></main></body></html>",
                "headers": {
                    "etag": '"v1"',
                    "last-modified": "Wed, 21 Oct 2026 07:28:00 GMT",
                },
            }

        engine._raw_http_fetch = _fake_raw_fetch  # type: ignore[method-assign]
        target_url = "https://example.com/article"
        res = await engine.scrape_url(target_url)
        assert res["status"] == 200

        cond_headers = engine.delta_store.get_conditional_headers(target_url)
        assert cond_headers.get("If-None-Match") == '"v1"'
        assert cond_headers.get("If-Modified-Since") == "Wed, 21 Oct 2026 07:28:00 GMT"
    finally:
        if hasattr(engine.delta_store, "close"):
            engine.delta_store.close()
