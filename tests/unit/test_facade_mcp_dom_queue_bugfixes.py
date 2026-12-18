"""Regression tests for 9 runtime bugs across mcp/tools, facade, dom, and task_queue."""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

import pytest

from behavioral_playwright.exceptions import ProviderUnavailableError
from behavioral_playwright.extraction.dom import DOMExtractor
from behavioral_playwright.facade import BP, _FallbackNamespace
from behavioral_playwright.mcp.tools import McpToolDispatcher
from behavioral_playwright.storage.task_queue import PostgresTaskQueue


@pytest.mark.asyncio
async def test_mcp_scrape_page_and_snapshot_extract_non_empty_text() -> None:
    sample_html = "<html><body><h1>Hello World</h1><p>Real body text</p></body></html>"

    class _FakeApiResp:
        status_code = 200
        text = sample_html
        headers = {"content-type": "text/html"}

    class _FakeApi:
        async def get(self, url: str) -> _FakeApiResp:
            return _FakeApiResp()

    class _FakePage:
        url = "https://example.com"
        raw_page = None

        async def goto(self, url: str) -> None:
            self.url = url

        async def get_html(self) -> str:
            return sample_html

        async def evaluate(self, script: str) -> str:
            return sample_html

        async def get_title(self) -> str:
            return "Hello"

    class _FakeBP:
        def __init__(self) -> None:
            self.page = _FakePage()
            self.api = _FakeApi()

        async def boot(self) -> None:
            return None

        async def goto(self, url: str) -> None:
            await self.page.goto(url)

        async def close(self) -> None:
            return None

    dispatcher = McpToolDispatcher()
    dispatcher._bp = _FakeBP()  # type: ignore[assignment]

    scrape_raw = await dispatcher.execute_tool("scrape_page", {"url": "https://example.com"})
    scrape_res = json.loads(scrape_raw) if isinstance(scrape_raw, str) else scrape_raw
    assert scrape_res.get("text")
    assert "Hello World" in scrape_res["text"]

    snap_raw = await dispatcher.execute_tool("stealth_get_snapshot", {"url": "https://example.com"})
    snap_res = json.loads(snap_raw) if isinstance(snap_raw, str) else snap_raw
    assert snap_res.get("text")
    assert "Hello World" in snap_res["text"]


@pytest.mark.asyncio
async def test_mcp_extract_metadata_does_not_close_persistent_session() -> None:
    class _FakeMining:
        async def extract_next_data(self) -> Dict[str, Any]:
            return {"props": {"ok": True}}

        async def extract_nuxt_data(self) -> Dict[str, Any]:
            return {}

        async def extract_json_ld(self) -> List[Dict[str, Any]]:
            return [{"@type": "WebPage"}]

        async def extract_open_graph(self) -> Dict[str, Any]:
            return {"og:title": "Test"}

    class _FakePage:
        url = "https://example.com/meta"

    class _TrackingBP:
        def __init__(self) -> None:
            self.page = _FakePage()
            self.mining = _FakeMining()
            self.close_calls = 0

        async def __aenter__(self) -> "_TrackingBP":
            return self

        async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
            await self.close()

        async def boot(self) -> None:
            return None

        async def goto(self, url: str) -> None:
            self.page.url = url

        async def close(self) -> None:
            self.close_calls += 1

    dispatcher = McpToolDispatcher()
    tracking_bp = _TrackingBP()
    dispatcher._bp = tracking_bp  # type: ignore[assignment]

    raw = await dispatcher.execute_tool("extract_metadata", {"url": "https://example.com/meta"})
    res = json.loads(raw) if isinstance(raw, str) else raw
    assert res["status"] == "success"
    assert res["next_data"] == {"props": {"ok": True}}
    assert tracking_bp.close_calls == 0


@pytest.mark.asyncio
async def test_bp_extract_cards_with_schema_and_ai_heal_and_rate_limit() -> None:
    bp = BP()

    class _FakePage:
        def __init__(self) -> None:
            self.cards_calls: List[Dict[str, Any]] = []
            self.resolve_calls: List[str] = []

        async def extract_cards(
            self,
            item_selector: str,
            schema: Optional[Dict[str, str]] = None,
            container_selector: Optional[str] = None,
        ) -> List[Dict[str, Any]]:
            self.cards_calls.append(
                {
                    "item_selector": item_selector,
                    "schema": schema,
                    "container_selector": container_selector,
                }
            )
            return [{"title": "Card 1"}]

        async def resolve(self, target: str) -> Dict[str, Any]:
            self.resolve_calls.append(target)
            return {"selector": target, "strategy": "css"}

    fake_page = _FakePage()
    bp.page = fake_page  # type: ignore[assignment]

    cards = await bp.extract(target="cards", schema={"title": "h2"})
    assert cards == [{"title": "Card 1"}]
    assert len(fake_page.cards_calls) == 1
    assert fake_page.cards_calls[0]["schema"] == {"title": "h2"}

    healed = await bp.ai.heal("#submit")
    assert fake_page.resolve_calls == ["#submit"]
    assert healed["selector"] == "#submit"

    bp.web.set_rate_limit(15)
    assert bp.web._crawler.rate_limit_rpm == 15
    assert bp.web._crawler.limiter.rpm == 15

    fb = _FallbackNamespace()
    await fb.close()
    with pytest.raises(ProviderUnavailableError):
        _ = fb.some_method


@pytest.mark.asyncio
async def test_dom_extractor_extract_cards_dispatch() -> None:
    html = """
    <html><body>
      <div class="card"><h2>Alpha</h2><span>$10</span></div>
      <div class="card"><h2>Beta</h2><span>$20</span></div>
    </body></html>
    """
    extractor = DOMExtractor()
    cards = await extractor.extract(
        html,
        selector=".card",
        extract_type="cards",
        schema={"title": "h2", "price": "span"},
    )
    assert len(cards) == 2
    assert cards[0]["title"] == "Alpha"
    assert cards[1]["price"] == "$20"

    # Also works when schema is omitted
    empty_cards = await extractor.extract(html, selector=".card", extract_type="cards")
    assert isinstance(empty_cards, list)


def test_postgres_task_queue_rolls_back_on_error() -> None:
    class _FailingCursor:
        def __enter__(self) -> "_FailingCursor":
            return self

        def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
            return None

        def execute(self, sql: str, params: Any = None) -> None:
            raise RuntimeError("sql error")

    class _FakeConn:
        def __init__(self) -> None:
            self.rollback_calls = 0
            self.commit_calls = 0

        def cursor(self) -> _FailingCursor:
            return _FailingCursor()

        def rollback(self) -> None:
            self.rollback_calls += 1

        def commit(self) -> None:
            self.commit_calls += 1

    class _FakePool:
        def __init__(self, conn: _FakeConn) -> None:
            self.conn = conn
            self.putconn_calls = 0

        def getconn(self) -> _FakeConn:
            return self.conn

        def putconn(self, conn: _FakeConn) -> None:
            if conn is self.conn:
                self.putconn_calls += 1

    conn = _FakeConn()
    pool = _FakePool(conn)
    queue = PostgresTaskQueue(dsn="postgresql://user:pass@localhost:5432/db")
    queue._pool = pool

    operations = [
        lambda: queue.init_queue(),
        lambda: queue.push_task("https://example.com", "crawl"),
        lambda: queue.pop_task(),
        lambda: queue.complete_task(1),
        lambda: queue.fail_task(1),
        lambda: queue.heartbeat_task(1),
        lambda: queue.reclaim_expired_leases(),
    ]
    for op in operations:
        with pytest.raises(RuntimeError, match="sql error"):
            op()

    assert conn.rollback_calls == len(operations)
    assert pool.putconn_calls == len(operations)
    assert conn.commit_calls == 0
