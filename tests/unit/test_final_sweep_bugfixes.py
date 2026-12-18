import asyncio
import csv
import inspect
import sqlite3
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


# ---------------------------------------------------------------------------
# Batch A: behavioral_evasion_suite (Bugs 1-18)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_bug_01_unified_quantum_facade_kinematics_methods():
    from behavioral_evasion_suite.unified_quantum_facade import BiometricKinematicsDomain

    dom = BiometricKinematicsDomain()
    assert callable(getattr(dom, "human_click_coords", None))
    assert callable(getattr(dom, "human_click", None))
    assert callable(getattr(dom, "human_type", None))

    page = MagicMock()
    page.mouse = MagicMock()
    page.mouse.move = AsyncMock()
    page.mouse.click = AsyncMock()
    page.mouse.down = AsyncMock()
    page.mouse.up = AsyncMock()
    await dom.human_click_coords(page, (120.0, 240.0))
    page.mouse.move.assert_awaited()

    # Verify BiometricKinematicsDomain.human_type respects 'duration' and 'delay' in seconds
    page.click = AsyncMock()
    page.locator = MagicMock(return_value=MagicMock(bounding_box=AsyncMock(return_value={"x": 10, "y": 10, "width": 50, "height": 20})))
    page.keyboard = MagicMock()
    page.keyboard.type = AsyncMock()
    page.keyboard.press = AsyncMock()
    plan = [
        {"action": "type", "key": "a", "delay": 0.05},
        {"action": "pause", "duration": 0.42},
        {"action": "type", "key": "b", "delay": 0.09},
    ]
    sleeps = []

    async def fake_sleep(s):
        sleeps.append(round(s, 4))

    with patch.object(dom.keystroke, "generate_human_keystroke_plan", return_value=plan):
        with patch("behavioral_evasion_suite.unified_quantum_facade.asyncio.sleep", side_effect=fake_sleep):
            await dom.human_type(page, "#input", "ab", min_delay_ms=35.0, max_delay_ms=120.0)
    assert sleeps == [0.05, 0.42, 0.09]


@pytest.mark.asyncio
async def test_bug_02_03_stealth_page_scroll_and_cognitive_pause():
    from behavioral_evasion_suite.stealth_browser import StealthConfig, StealthPage
    from behavioral_evasion_suite.unified_quantum_facade import UnifiedQuantumFacade

    raw_page = MagicMock()
    raw_page.evaluate = AsyncMock(return_value=100.0)
    raw_page.mouse = MagicMock()
    raw_page.mouse.wheel = AsyncMock()

    facade = UnifiedQuantumFacade()
    sp = StealthPage(raw_page, facade, StealthConfig())
    await sp.human_scroll(300.0, duration_s=0.15)
    raw_page.evaluate.assert_awaited()

    with patch("behavioral_evasion_suite.stealth_browser.cognitive_reading_pause", new=AsyncMock()) as mock_pause:
        await sp.cognitive_pause(min_seconds=0.2, max_seconds=0.4)
        mock_pause.assert_awaited_once_with(min_ms=200.0, max_ms=400.0)


@pytest.mark.asyncio
async def test_bug_04_stealth_browser_close_independent_cleanup():
    from behavioral_evasion_suite.stealth_browser import StealthBrowser

    sb = StealthBrowser()
    mock_ctx = MagicMock()
    mock_ctx.close = AsyncMock(side_effect=RuntimeError("context close fail"))
    mock_browser = MagicMock()
    mock_browser.close = AsyncMock()
    mock_pw = MagicMock()
    mock_pw.stop = AsyncMock()

    sb._context = mock_ctx
    sb._browser = mock_browser
    sb._pw = mock_pw

    await sb.close()
    mock_browser.close.assert_awaited_once()
    mock_pw.stop.assert_awaited_once()
    assert sb._context is None
    assert sb._browser is None
    assert sb._pw is None

    # StealthBrowser.start() closes resources on startup exception
    sb2 = StealthBrowser()
    fail_browser = MagicMock()
    fail_browser.new_context = AsyncMock(side_effect=RuntimeError("ctx boom"))
    fail_browser.close = AsyncMock()
    fail_pw = MagicMock()
    fail_pw.chromium = MagicMock()
    fail_pw.chromium.launch = AsyncMock(return_value=fail_browser)
    fail_pw.stop = AsyncMock()
    fake_pw_cm = MagicMock()
    fake_pw_cm.start = AsyncMock(return_value=fail_pw)
    with patch("behavioral_evasion_suite.stealth_browser.async_playwright", return_value=fake_pw_cm):
        with pytest.raises(RuntimeError, match="ctx boom"):
            await sb2.start()
    fail_browser.close.assert_awaited_once()
    fail_pw.stop.assert_awaited_once()


def test_bug_05_stealthify_cognitive_pause_signature():
    src = Path("behavioral_evasion_suite/stealthify.py").read_text(encoding="utf-8")
    assert "cognitive_reading_pause(min_ms=600.0, max_ms=1200.0)" in src


@pytest.mark.asyncio
async def test_bug_06_07_08_mcp_server_audit_extract_and_open_cleanup():
    import behavioral_evasion_suite.mcp_server as bes_mcp

    src = inspect.getsource(bes_mcp)
    assert "stealth_open_page" in src
    assert "close_session" in src
    assert "target_selector" in src
    assert "finally:" in src

    # Verify run_security_audit_on_page closes temp session if auditor init raises
    fake_sess = MagicMock()
    fake_sess.session_id = "tmp-audit-sess"
    fake_sess.page = MagicMock()
    fake_sess.page.goto = AsyncMock()
    fake_sess.page.title = AsyncMock(return_value="Example")
    with patch.object(bes_mcp.session_manager, "create_session", new=AsyncMock(return_value=fake_sess)):
        with patch.object(bes_mcp.session_manager, "get_session", return_value=fake_sess):
            with patch.object(bes_mcp.session_manager, "close_session", new=AsyncMock()) as mock_close:
                with patch("behavioral_evasion_suite.unified_security_auditor_v5.UnifiedSecurityAuditorV5", side_effect=RuntimeError("auditor init fail")):
                    res = await bes_mcp.handle_tool_call("run_security_audit_on_page", {"target_url": "https://example.com"})
                    assert "error" in res
                    mock_close.assert_awaited_once_with("tmp-audit-sess")


def test_bug_09_10_hybrid_router_and_swarm_cleanup():
    import behavioral_evasion_suite.hybrid_router as hr
    import behavioral_evasion_suite.swarm_orchestrator as so

    hr_src = inspect.getsource(hr.SmartAcquisitionRouter)
    assert "finally:" in hr_src

    so_src = inspect.getsource(so)
    assert "ctx = None" in so_src and "finally:" in so_src


@pytest.mark.asyncio
async def test_bug_11_stealth_session_human_type_selector_order():
    from behavioral_evasion_suite.stealth_session import human_type

    page = MagicMock()
    seen_selectors = []

    async def fake_type(sel, text, delay=50, timeout=1500):
        seen_selectors.append(sel)
        if sel == "#my-input":
            return
        raise TimeoutError("not found")

    page.type = fake_type
    await human_type(page, "#my-input", "hi")
    assert seen_selectors[0] == "#my-input"


@pytest.mark.asyncio
async def test_bug_12_quality_sentinel_check_honeypots_edge_cases():
    from behavioral_evasion_suite.quality_sentinel import QualitySentinel

    qs = QualitySentinel()
    assert qs.check_honeypots({"boundingBox": None}) is True
    assert qs.check_honeypots(
        {
            "boundingBox": {"x": 0, "y": 0, "width": 100, "height": 20},
            "style": {"display": "block", "visibility": "visible", "opacity": "", "width": "", "height": ""},
        }
    ) is False


@pytest.mark.asyncio
async def test_bug_13_context_rotator_has_lock():
    from behavioral_evasion_suite.context_rotator import ContextRotator

    mock_browser = MagicMock()
    new_ctx = MagicMock()
    new_ctx.close = AsyncMock()
    new_ctx.pages = []
    mock_browser.new_context = AsyncMock(return_value=new_ctx)

    cr = ContextRotator(browser=mock_browser, recycle_threshold=10)
    assert isinstance(cr._lock, asyncio.Lock)
    assert callable(getattr(cr, "_get_healthy_context_locked", None))

    ctxs = await asyncio.gather(*[cr.get_healthy_context() for _ in range(5)])
    assert all(c is new_ctx for c in ctxs)
    assert mock_browser.new_context.await_count == 1

    # Failed new_context after closing old context leaves current_context as None
    cr.request_count = 10
    mock_browser.new_context = AsyncMock(side_effect=RuntimeError("new_context boom"))
    with pytest.raises(RuntimeError, match="new_context boom"):
        await cr.get_healthy_context()
    assert cr.current_context is None


@pytest.mark.asyncio
async def test_bug_14_persistence_pipeline_restores_buffer_on_failure(tmp_path):
    from behavioral_evasion_suite.persistence_pipeline import PersistencePipeline

    out_file = tmp_path / "out.jsonl"
    pipe = PersistencePipeline(output_path=str(out_file))
    assert isinstance(pipe._flush_lock, asyncio.Lock)
    pipe.buffer = [{"a": 1}, {"b": 2}]

    with patch("builtins.open", side_effect=OSError("disk full")):
        with pytest.raises(OSError):
            await pipe.flush()

    assert pipe.buffer == [{"a": 1}, {"b": 2}]


def test_bug_15_mouse_physics_clamps_steps():
    from behavioral_evasion_suite.mouse_physics import BiomechanicalMousePhysics

    eng = BiomechanicalMousePhysics()
    traj = eng.generate_trajectory((0.0, 0.0), (100.0, 100.0), steps=0)
    assert len(traj) >= 1


def test_bug_16_keystroke_engine_typo_uses_wrong_char_keycode():
    import behavioral_evasion_suite.keystroke_engine as ke

    src = inspect.getsource(ke.CognitiveKeystrokeEngine)
    assert "_resolve_keycode(wrong_char)" in src


def test_bug_17_persistent_session_manager_cleanup_on_error():
    import behavioral_evasion_suite.unified_quantum_facade as uqf

    src = inspect.getsource(uqf.PersistentSessionManager.create_session)
    assert "except Exception:" in src


def test_bug_18_circuit_breaker_prunes_old_failures():
    from behavioral_evasion_suite.circuit_breaker import StatusGranularCircuitBreaker

    cb = StatusGranularCircuitBreaker()
    cb.failures = [(0.0, "old")]
    cb.register_failure("ip_ban_429_403")
    assert all(ts > 0.0 for ts, _ in cb.failures)


# ---------------------------------------------------------------------------
# Batch B: config, storage, models, __init__ (Bugs 19-27)
# ---------------------------------------------------------------------------


def test_bug_19_sqlite_task_queue_in_memory_shared_connection():
    from behavioral_playwright.storage.task_queue import SQLiteTaskQueue

    q = SQLiteTaskQueue(":memory:")
    q.init_queue()
    q.push_task("https://example.com", "GET")
    item = q.pop_task()
    assert item is not None and item["url"] == "https://example.com"

    # Verify rollback inside BEGIN IMMEDIATE leaves in_transaction False
    q.push_task("https://example.com/2", "GET")
    orig_acquire = q._acquire_conn

    class FailOnSelectConn:
        def __init__(self, real):
            self._real = real

        def execute(self, sql, *args, **kwargs):
            if "SELECT id, url" in sql:
                raise RuntimeError("boom after BEGIN IMMEDIATE")
            return self._real.execute(sql, *args, **kwargs)

        def __getattr__(self, name):
            return getattr(self._real, name)

    with patch.object(q, "_acquire_conn", side_effect=lambda **kw: FailOnSelectConn(orig_acquire(**kw))):
        with pytest.raises(RuntimeError, match="boom after BEGIN IMMEDIATE"):
            q.pop_task()
    assert q._mem_conn.in_transaction is False
    q.close()


def test_bug_20_21_postgres_lock_and_redis_fail_missing():
    import threading
    from behavioral_playwright.storage.task_queue import PostgresTaskQueue, RedisTaskQueue

    pg = PostgresTaskQueue("postgresql://localhost/test")
    assert hasattr(pg._pool_lock, "acquire") and hasattr(pg._pool_lock, "release")

    fake_pool = MagicMock()
    fake_pool.getconn = MagicMock(return_value="conn")
    with patch("behavioral_playwright.storage.task_queue.psycopg2_pool") as mock_pg_pool:
        mock_pg_pool.ThreadedConnectionPool = MagicMock(return_value=fake_pool)
        results = []
        threads = [threading.Thread(target=lambda: results.append(pg._get_connection())) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert mock_pg_pool.ThreadedConnectionPool.call_count == 1
        assert len(results) == 6

    rq = RedisTaskQueue("redis://localhost:6379/0")
    fake_client = MagicMock()
    fake_client.hgetall = MagicMock(return_value={})
    fake_client.hset = MagicMock()
    fake_client.zadd = MagicMock()
    rq._client = fake_client
    rq.fail_task("missing-id", max_retries=3)
    fake_client.hset.assert_not_called()
    fake_client.zadd.assert_not_called()


def test_bug_22_23_csv_and_sqlite_exporters_union_keys_and_safe_identifiers(tmp_path):
    from behavioral_playwright.storage.exporters import CSVExporter, SQLiteExporter

    records = [
        {"name": "A", "meta": {"x": 1}},
        {"name": "B", "extra_col": Path("foo/bar")},
    ]
    csv_path = tmp_path / "export.csv"
    CSVExporter().export(records, str(csv_path))
    with open(csv_path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 2
    assert set(rows[0].keys()) == {"name", "meta", "extra_col"}

    db_path = tmp_path / "export.db"
    SQLiteExporter().export(records, str(db_path), table_name='my"table')
    conn = sqlite3.connect(str(db_path))
    count = conn.execute('SELECT COUNT(*) FROM "my""table"').fetchone()[0]
    conn.close()
    assert count == 2


def test_bug_24_browser_config_extra_options():
    from behavioral_playwright.config.settings import BrowserConfig

    cfg = BrowserConfig(extra_options={"channel": "chrome"})
    assert cfg.extra_options["channel"] == "chrome"


def test_bug_25_package_init_survives_missing_evasion_suite():
    import behavioral_playwright

    src = inspect.getsource(behavioral_playwright)
    assert "except ImportError:" in src


def test_bug_26_27_csr_drift_report_unified_and_paa_node_empty_url():
    from behavioral_playwright.models.results import CSRDriftReport as ResultsCSR
    from behavioral_playwright.models.seo_dtos import CSRDriftReport as SeoCSR, PAANode

    assert ResultsCSR is SeoCSR
    node = PAANode(question="What?", source_url="   ")
    assert node.source_url == ""


# ---------------------------------------------------------------------------
# Batch C: extraction & handoff (Bugs 28-35)
# ---------------------------------------------------------------------------


def test_bug_28_dom_extract_cards_none_schema_guard():
    import behavioral_playwright.extraction.dom as dom_mod

    src = inspect.getsource(dom_mod.DOMExtractor.extract_cards)
    assert "args.schema || {}" in src
    assert "schema or {}" in src


def test_bug_29_block_tree_pruner_skips_display_none():
    from behavioral_playwright.extraction.block_tree_pruner import _BlockTreeBuilder

    builder = _BlockTreeBuilder()
    builder.feed('<div><span style="display: none">secret</span><p>visible content here</p></div>')
    text_all = " ".join(b.text for b in builder.blocks)
    assert "secret" not in text_all
    assert "visible content here" in text_all


def test_bug_30_31_markdown_void_tags_in_skip_and_boilerplate_flush():
    from behavioral_playwright.extraction.markdown import _DistillerHTMLParser

    p = _DistillerHTMLParser()
    p.feed("<script><br></script><p>Real paragraph content after script.</p>")
    assert "Real paragraph content after script." in " ".join(p.raw_blocks)

    p2 = _DistillerHTMLParser()
    p2._boilerplate_depth = 1
    p2._cur_buf = ["Some footer boilerplate text"]
    p2._flush_block()
    assert len(p2.raw_blocks) == 1
    assert len(p2.fit_blocks) == 0


def test_bug_32_auto_schema_void_tags_and_mismatched_endtag():
    from behavioral_playwright.extraction.auto_schema import _FlatDOMParser

    p = _FlatDOMParser()
    p.feed("<div><br><span>hello</span></div>")
    assert p._stack == []

    p2 = _FlatDOMParser()
    p2.feed("<div><b>text</div>")
    assert p2._stack == []


def test_bug_33_34_rag_chunker_heading_isolation_and_csv_append_header(tmp_path):
    from behavioral_playwright.extraction.rag_chunker_exporter import (
        HierarchicalRAGChunker,
        StreamingCorpusExporter,
    )

    chunker = HierarchicalRAGChunker(max_tokens=100, overlap_tokens=10)
    md = "# Intro\n\nAlpha beta gamma delta.\n\n# Next Section\n\nEpsilon zeta."
    chunks = chunker.chunk_markdown("https://example.com", md)
    assert len(chunks) == 2
    assert "delta" not in chunks[1].content

    csv_file = tmp_path / "corpus.csv"
    jsonl_file = tmp_path / "corpus.jsonl"
    from dataclasses import asdict
    exp1 = StreamingCorpusExporter(jsonl_path=str(jsonl_file), csv_path=str(csv_file))
    exp1.append_record(asdict(chunks[0]))
    exp2 = StreamingCorpusExporter(jsonl_path=str(jsonl_file), csv_path=str(csv_file))
    assert exp2._csv_header_written is True
    exp2.append_record(asdict(chunks[1]))

    with open(csv_file, encoding="utf-8") as f:
        lines = [line.strip() for line in f if line.strip()]
    assert len(lines) == 3  # 1 header + 2 rows


@pytest.mark.asyncio
async def test_bug_35_session_handoff_strict_origin_match():
    from behavioral_playwright.handoff.session_handoff import SessionHandoff

    page = MagicMock()
    page.raw_page = MagicMock()
    page.raw_page.evaluate = AsyncMock()
    sh = SessionHandoff(page=page)
    await sh._inject_local_storage(
        [{"origin": "https://example.com", "localStorage": [{"name": "tok", "value": "123"}]}],
        "https://example.com.evil.test/login",
    )
    page.raw_page.evaluate.assert_not_awaited()


# ---------------------------------------------------------------------------
# Batch D: mcp/server, browser/playwright_provider, browser/pool (Bugs 36-40)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_bug_36_mcp_server_is_error_checks_truthiness():
    from behavioral_playwright.mcp.server import McpServer

    srv = McpServer()
    srv.dispatcher = MagicMock()

    srv.dispatcher.execute_tool = AsyncMock(return_value={"error": None, "ok": True})
    resp_ok = await srv.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "t"}})
    assert resp_ok["result"]["isError"] is False

    srv.dispatcher.execute_tool = AsyncMock(return_value={"error": "failed"})
    resp_err = await srv.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "t"}})
    assert resp_err["result"]["isError"] is True


@pytest.mark.asyncio
async def test_bug_37_38_playwright_provider_mkdtemp_and_independent_close(tmp_path):
    from behavioral_playwright.browser.playwright_provider import PlaywrightProvider

    prov = PlaywrightProvider()
    temp_dir = tmp_path / "bpw_profile_test"
    temp_dir.mkdir()
    mock_ctx = MagicMock()
    mock_ctx.close = AsyncMock(side_effect=RuntimeError("ctx err"))
    mock_browser = MagicMock()
    mock_browser.close = AsyncMock()
    mock_pw = MagicMock()
    mock_pw.stop = AsyncMock()

    prov._temp_dir = str(temp_dir)
    prov._context = mock_ctx
    prov._browser = mock_browser
    prov._playwright = mock_pw

    await prov.close()
    mock_browser.close.assert_awaited_once()
    mock_pw.stop.assert_awaited_once()
    assert not temp_dir.exists()
    assert prov._temp_dir is None

    src = inspect.getsource(PlaywrightProvider.launch)
    assert "tempfile.mkdtemp" in src

    # Concurrent launch() calls with frozen time.time() produce distinct _temp_dir
    def make_fake_pw():
        fake_ctx = MagicMock()
        fake_ctx.pages = [MagicMock()]
        fake_ctx.add_init_script = AsyncMock()
        fake_ctx.route = AsyncMock()
        fake_pw = MagicMock()
        fake_pw.chromium = MagicMock()
        fake_pw.chromium.launch_persistent_context = AsyncMock(return_value=fake_ctx)
        fake_pw.stop = AsyncMock()
        cm = MagicMock()
        cm.start = AsyncMock(return_value=fake_pw)
        return cm

    p1, p2 = PlaywrightProvider(), PlaywrightProvider()
    try:
        with patch("behavioral_playwright.browser.playwright_provider.time.time", return_value=1700000000.0):
            with patch("behavioral_playwright.browser.playwright_provider.async_playwright", side_effect=[make_fake_pw(), make_fake_pw()]):
                with patch("behavioral_playwright.evasion.cdp_shield.CDPEvasionShield.apply", new=AsyncMock()):
                    await asyncio.gather(p1.launch(), p2.launch())
        assert p1._temp_dir and p2._temp_dir
        assert p1._temp_dir != p2._temp_dir
    finally:
        await p1.close()
        await p2.close()


@pytest.mark.asyncio
async def test_bug_39_40_browser_pool_shutdown_and_get_context_race():
    from behavioral_playwright.browser.pool import BrowserPoolManager, BrowserProviderError

    pool = BrowserPoolManager()
    mock_browser = MagicMock()
    mock_browser.close = AsyncMock(side_effect=RuntimeError("browser close err"))
    mock_pw = MagicMock()
    mock_pw.stop = AsyncMock()

    pool._browser = mock_browser
    pool._playwright = mock_pw
    pool._initialized = True

    await pool.shutdown()
    mock_pw.stop.assert_awaited_once()
    assert pool._browser is None
    assert pool._initialized is False

    # Re-init after disconnect stops old _playwright and preserves existing _semaphore
    old_browser = MagicMock()
    old_browser.is_connected = MagicMock(return_value=False)
    old_browser.close = AsyncMock()
    old_pw = MagicMock()
    old_pw.stop = AsyncMock()
    orig_sem = asyncio.Semaphore(2)
    pool._browser = old_browser
    pool._playwright = old_pw
    pool._semaphore = orig_sem
    pool._initialized = True

    new_browser = MagicMock()
    new_browser.is_connected = MagicMock(return_value=True)
    new_pw = MagicMock()
    new_pw.chromium = MagicMock()
    new_pw.chromium.launch = AsyncMock(return_value=new_browser)
    new_cm = MagicMock()
    new_cm.start = AsyncMock(return_value=new_pw)
    with patch("behavioral_playwright.browser.pool.async_playwright", return_value=new_cm):
        await pool.initialize()
    old_pw.stop.assert_awaited_once()
    assert pool._semaphore is orig_sem

    # Simulate shutdown setting BOTH _browser=None and _semaphore=None while awaiting acquire()
    pool._initialized = True
    pool._browser = MagicMock()
    pool._browser.is_connected = MagicMock(return_value=True)
    sem = asyncio.Semaphore(1)
    orig_acquire = sem.acquire

    async def acquire_then_shutdown():
        await orig_acquire()
        pool._browser = None
        pool._semaphore = None

    sem.acquire = acquire_then_shutdown
    pool._semaphore = sem
    with pytest.raises(BrowserProviderError):
        async with pool.get_context():
            pass
    assert sem._value == 1
