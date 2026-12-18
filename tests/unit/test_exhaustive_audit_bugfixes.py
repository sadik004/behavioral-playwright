"""Exhaustive regression tests covering all 57 verified bugfixes across 6 batches."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import subprocess
import sys
import time
from decimal import Decimal
from typing import Any, Dict, List, Optional, get_type_hints

import pytest


# =============================================================================
# BATCH 1: API, Proxy, and Security (Bugs 1-8)
# =============================================================================


def test_batch1_api_cache_memory_and_proxy_pool_sticky() -> None:
    from behavioral_playwright.api.client import ApiRequestCache, ApiResponse
    from behavioral_playwright.proxy.pool import ProxyNode, ProxyPool

    # Bug 1: ApiRequestCache(":memory:") persists across multiple operations
    cache = ApiRequestCache(default_ttl_seconds=60.0, db_path=":memory:")
    try:
        resp = ApiResponse(status_code=200, headers={"ETag": '"v1"'}, body=b"ok", elapsed_ms=1.0)
        cache.set("GET:https://example.com", resp, ttl=60.0)
        got = cache.get("GET:https://example.com")
        assert got is not None and got.text == "ok"
        cache.clear()
        assert cache.get("GET:https://example.com") is None
    finally:
        cache.close()

    # Bug 2: ProxyPool sticky session pruning & tag filter
    n1 = ProxyNode(host="127.0.0.1", port=8001, tags={"us"})
    n2 = ProxyNode(host="127.0.0.1", port=8002, tags={"eu"})
    pool = ProxyPool(nodes=[n1, n2])
    picked1 = pool.get_proxy(session_id="s1", sticky_ttl_seconds=60.0, tag="us")
    assert picked1 is n1
    picked_eu = pool.get_proxy(session_id="s1", sticky_ttl_seconds=60.0, tag="eu")
    assert picked_eu is n2
    # Expired sticky entries are pruned
    pool._sticky_sessions["expired_sid"] = (n1, time.time() - 10.0)
    pool.get_proxy(session_id="s2")
    assert "expired_sid" not in pool._sticky_sessions


@pytest.mark.asyncio
async def test_batch1_oob_listener_interactsh_and_buffering(monkeypatch: Any) -> None:
    from behavioral_playwright.security.oob_listener import (
        CRYPTOGRAPHY_AVAILABLE,
        InteractshOOBProvider,
        MasterOOBClient,
        OOBInteractionDTO,
    )

    # Bug 3: PEM encoding + null data + AES-CFB decryption
    if CRYPTOGRAPHY_AVAILABLE:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding, rsa
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        provider = InteractshOOBProvider(server_url="https://oast.example")
        # Fake httpx client
        captured_reg: Dict[str, Any] = {}

        class _FakeResp:
            def __init__(self, status_code: int, payload: Dict[str, Any]) -> None:
                self.status_code = status_code
                self._payload = payload
                self.text = json.dumps(payload)

            def json(self) -> Dict[str, Any]:
                return self._payload

        aes_key = b"0123456789abcdef0123456789abcdef"
        iv = b"1234567890abcdef"
        sample_json = json.dumps(
            {
                "protocol": "http",
                "unique-id": "m1.corr",
                "remote-address": "1.2.3.4",
                "raw-request": "GET /m1 HTTP/1.1",
            }
        ).encode("utf-8")

        class _FakeHttpxClient:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

            async def __aenter__(self) -> "_FakeHttpxClient":
                return self

            async def __aexit__(self, *args: Any) -> None:
                return None

            async def post(self, url: str, json: Dict[str, Any], headers: Dict[str, str]) -> _FakeResp:
                captured_reg.update(json)
                return _FakeResp(200, {"domain": "oast.example"})

            async def get(self, url: str, headers: Dict[str, str]) -> _FakeResp:
                if "null_data" in url:
                    return _FakeResp(200, {"data": None})
                pub = serialization.load_pem_public_key(base64.b64decode(captured_reg["public-key"]))
                enc_key = pub.encrypt(  # type: ignore[union-attr]
                    aes_key,
                    padding.OAEP(
                        mgf=padding.MGF1(algorithm=hashes.SHA256()),
                        algorithm=hashes.SHA256(),
                        label=None,
                    ),
                )
                encryptor = Cipher(algorithms.AES(aes_key), modes.CFB(iv)).encryptor()
                ct = encryptor.update(sample_json) + encryptor.finalize()
                return _FakeResp(
                    200,
                    {
                        "aes_key": base64.b64encode(enc_key).decode("ascii"),
                        "data": [base64.b64encode(iv + ct).decode("ascii")],
                    },
                )

        import httpx
        monkeypatch.setattr(httpx, "AsyncClient", _FakeHttpxClient)

        assert await provider.register() is True
        pem_text = base64.b64decode(captured_reg["public-key"]).decode("ascii")
        assert "-----BEGIN PUBLIC KEY-----" in pem_text

        events = await provider.poll_interactions()
        assert len(events) == 1
        assert events[0].unique_id == "m1.corr"

        provider.correlation_id = "null_data"
        assert await provider.poll_interactions() == []

    # Bug 4: MasterOOBClient buffers unmatched events for concurrent markers
    class _MultiProvider:
        base_domain = "oast.local"

        def __init__(self) -> None:
            self.calls = 0

        async def register(self) -> bool:
            return True

        def generate_payload(self, marker: Optional[str] = None) -> str:
            return f"{marker}.oast.local"

        async def poll_interactions(self) -> List[OOBInteractionDTO]:
            self.calls += 1
            if self.calls == 1:
                return [
                    OOBInteractionDTO("http", "marker_b", "1.1.1.1", "GET /b"),
                    OOBInteractionDTO("http", "marker_a", "1.1.1.1", "GET /a"),
                ]
            return []

        async def close(self) -> None:
            return None

    client = MasterOOBClient(provider=_MultiProvider())
    ev_a = await client.wait_for_interaction("marker_a", timeout_seconds=1.0, poll_interval=0.01)
    ev_b = await client.wait_for_interaction("marker_b", timeout_seconds=0.2, poll_interval=0.01)
    assert ev_a is not None and ev_a.unique_id == "marker_a"
    assert ev_b is not None and ev_b.unique_id == "marker_b"
    await client.close()


@pytest.mark.asyncio
async def test_batch1_graphql_and_web_security_auditor() -> None:
    from behavioral_playwright.security.graphql_auditor import (
        GraphQLQueryComplexityAuditor,
        MasterGraphQLDeepLogicEngine,
    )
    from behavioral_playwright.security.web_security_auditor import (
        DOM_SINK_HOOK_SCRIPT,
        DualContextAuditor,
    )

    # Bug 5: # inside GraphQL string literal does not break depth calculation
    q = 'query { user(color: "#ff0000") { profile { id } } }'
    assert GraphQLQueryComplexityAuditor.compute_query_depth(q) == 3

    # Bug 6: MasterGraphQLDeepLogicEngine.run_audit forwards context
    engine = MasterGraphQLDeepLogicEngine("https://api.example/graphql")
    seen_ctx: List[Any] = []

    async def _fake_full(context: Any = None) -> Dict[str, Any]:
        seen_ctx.append(context)
        return {"findings": []}

    engine.run_full_graphql_audit = _fake_full  # type: ignore[method-assign]
    ctx_obj = object()
    await engine.run_audit(context=ctx_obj)
    assert seen_ctx == [ctx_obj]

    # Bug 7: DOM_SINK_HOOK_SCRIPT hooks Element.prototype & preserves getter
    assert "Element.prototype" in DOM_SINK_HOOK_SCRIPT
    assert "get: descriptor.get" in DOM_SINK_HOOK_SCRIPT

    # Bug 8: DualContextAuditor case-insensitive header override
    sent_headers: List[Dict[str, str]] = []

    class _FakeResp:
        status = 403

        async def text(self) -> str:
            return "forbidden"

    class _FakeReq:
        async def fetch(self, url: str, method: str, headers: Dict[str, str], data: Any) -> _FakeResp:
            sent_headers.append(headers)
            return _FakeResp()

    class _FakeCtxB:
        request = _FakeReq()

    auditor = DualContextAuditor(context_b=_FakeCtxB())
    auditor.user_b_auth_headers = {"Authorization": "Bearer USER_B"}
    auditor.captured_requests.append(
        {
            "url": "https://app.example/api",
            "method": "GET",
            "headers": {"authorization": "Bearer USER_A", "x-other": "1"},
            "post_data": None,
        }
    )
    await auditor.audit_captured_requests()
    assert len(sent_headers) == 1
    assert "authorization" not in sent_headers[0]
    assert sent_headers[0]["Authorization"] == "Bearer USER_B"


# =============================================================================
# BATCH 2: Crawling and Resilience (Bugs 9-19)
# =============================================================================


@pytest.mark.asyncio
async def test_batch2_crawling_resilience_pagination_bandit() -> None:
    from behavioral_playwright.crawling.bandit_proxy_rotator import BanditProxyRotator
    from behavioral_playwright.crawling.frontier import PriorityCrawlFrontier
    from behavioral_playwright.crawling.models import CrawlRequest, CrawlerTier
    from behavioral_playwright.crawling.pagination import UniversalPaginationEngine
    from behavioral_playwright.crawling.service import CrawlingService, TieredCrawlerService
    from behavioral_playwright.resilience.circuit_breaker import CircuitBreaker, CircuitBreakerConfig, CircuitState
    from behavioral_playwright.resilience.recovery import RecoveryManager

    # Bug 9: Case-insensitive Cloudflare title detection
    tiered = TieredCrawlerService()
    assert tiered.detect_challenge(200, {}, "<title>Just a moment...</title>") == "cloudflare_js_challenge"
    assert tiered.detect_challenge(200, {}, "<h1>Attention Required!</h1>") == "cloudflare_js_challenge"

    # Bug 10 & 11: fetch_with_escalation options forwarding & max_tier ceiling when initial_tier > max_tier
    async def _t3(req: CrawlRequest) -> tuple[int, Dict[str, str], str]:
        return 403, {}, "blocked"

    tiered2 = TieredCrawlerService(tier3_fetcher=_t3)
    res_esc = await tiered2.fetch_with_escalation(
        "https://example.com",
        options={
            "initial_tier": CrawlerTier.BROWSER_HEADLESS,
            "max_tier": CrawlerTier.HTTP_FAST,
        },
    )
    assert res_esc["tier"] == 3  # stopped immediately without escalating to tier 4

    # Bug 12: _execute_tier1 closes HTTPError cleanly
    import urllib.error

    class _FakeHttpErr(urllib.error.HTTPError):
        def __init__(self) -> None:
            self.code = 429
            self.headers = None
            self.fp = None
            self.closed = False

        def close(self) -> None:
            self.closed = True

    err_obj = _FakeHttpErr()

    class _FakeOpener:
        def open(self, req: Any, timeout: float = 10.0) -> Any:
            raise err_obj

    tiered2._http_opener = _FakeOpener()
    code, hdrs, txt = await tiered2._execute_tier1(CrawlRequest(url="https://example.com"))
    assert code == 429 and hdrs == {} and txt == ""
    assert err_obj.closed is True

    # Bug 13: CrawlingService.crawl_recursive(":memory:") & blacklisted seed URL
    svc = CrawlingService(domain_blacklist=["blocked.example"])

    async def _fake_scrape(u: str, opts: Any) -> Dict[str, Any]:
        return {"html": "<html><body>ok</body></html>"}

    visited_blocked = await svc.crawl_recursive("https://blocked.example/start", db_path=":memory:", scrape_fn=_fake_scrape)
    assert visited_blocked == []
    visited_ok = await svc.crawl_recursive("https://ok.example/start", max_depth=1, db_path=":memory:", scrape_fn=_fake_scrape)
    assert visited_ok == ["https://ok.example/start"]

    # Bug 14: PriorityCrawlFrontier(db_path=":memory:") works cleanly
    frontier = PriorityCrawlFrontier(db_path=":memory:")
    assert frontier.push("https://example.com/a", depth=0) is True
    assert frontier.pop().url == "https://example.com/a"
    frontier.close()

    # Bug 15 & 16: UniversalPaginationEngine whitespace class & trailing query params
    pag = UniversalPaginationEngine()
    plan_btn = pag.detect("https://shop.example/p", '<button class="   ">Load More</button>')
    assert plan_btn.strategy == "LOAD_MORE_BUTTON"
    assert ":has-text('Load More')" in (plan_btn.button_selector or "")

    plan_next = pag.detect(
        "https://shop.example/items?page=1&sort=price",
        '<a href="/items?page=2&sort=price#top">Next</a>',
    )
    assert plan_next.strategy == "URL_NEXT"
    assert "page=2" in (plan_next.next_url or "")
    assert "sort=price" in (plan_next.next_url or "")

    # Bug 17: BanditProxyRotator get_type_hints works cleanly
    hints = get_type_hints(BanditProxyRotator.export_state)
    assert "return" in hints

    # Bug 18: CircuitBreaker.record_failure checks self.state (HALF_OPEN -> OPEN)
    now = [100.0]
    cb = CircuitBreaker(CircuitBreakerConfig(failure_threshold=1, recovery_timeout=10.0), clock_fn=lambda: now[0])
    cb.record_failure()
    assert cb.state == CircuitState.OPEN
    now[0] = 115.0
    assert cb.state == CircuitState.HALF_OPEN
    cb.record_failure()
    assert cb.state == CircuitState.OPEN

    # Bug 19: RecoveryManager does not skip first recovery when clock_fn() < 0.50
    class _FakePage:
        def is_closed(self) -> bool:
            return False

        async def close(self) -> None:
            return None

        async def evaluate(self, script: str) -> Any:
            return 2 if "1 + 1" in script else {"sum": 4, "ready": "complete"}

    class _FakeProv:
        async def new_page(self) -> _FakePage:
            return _FakePage()

    class _FakeSess:
        raw_page = _FakePage()
        provider = _FakeProv()

    rm = RecoveryManager(clock_fn=lambda: 0.1)
    assert await rm.execute_recovery(_FakeSess(), RuntimeError("Target closed"), restore_url=False) is True


# =============================================================================
# BATCH 3: Evasion and Kinematics (Bugs 20-29)
# =============================================================================


@pytest.mark.asyncio
async def test_batch3_evasion_and_kinematics() -> None:
    import numpy as np

    from behavioral_playwright.evasion.canvas_shield import CanvasWebGLShaderSpoofer
    from behavioral_playwright.evasion.cdp_shield import CDPEvasionShield
    from behavioral_playwright.evasion.media_devices import VirtualHardwareSynthesizer
    from behavioral_playwright.evasion.v8_shield import V8BytecodeShield
    from behavioral_playwright.kinematics.biomechanics import (
        SaccadicMouseEngine,
        generate_newton_wheel_scroll,
    )
    from behavioral_playwright.kinematics.kernel_input_bridge import OSKernelInputEventBridge
    from behavioral_playwright.kinematics.keystrokes import KeystrokeCadenceEngine
    from behavioral_playwright.kinematics.memory_pid import ResolvedChromiumMemoryPIDController
    from behavioral_playwright.kinematics.validator import BiometricDistributionValidator

    # Bug 20: CDPEvasionShield valid escaped \\n
    cdp_js = CDPEvasionShield(page=None).get_stealth_js()
    assert "stack.split('\\n')" in cdp_js
    assert ".join('\\n')" in cdp_js

    # Bug 21: CanvasWebGLShaderSpoofer separate WebGL2 wrapper
    canvas_js = CanvasWebGLShaderSpoofer().get_canvas_shader_spoofer_script()
    assert "webgl2Handler" in canvas_js
    assert "origGetParameter2" in canvas_js

    # Bug 22: VirtualHardwareSynthesizer Object.defineProperties + typeof MediaDeviceInfo
    media_js = VirtualHardwareSynthesizer().get_synthesized_devices_js()
    assert "typeof MediaDeviceInfo !== 'undefined'" in media_js
    assert "Object.defineProperties" in media_js

    # Bug 23: V8BytecodeShield formats filtered frames when origPrepareStackTrace absent
    v8_js = V8BytecodeShield().get_v8_masking_script()
    assert "filtered.map" in v8_js

    # Bug 24 & 25: steps=0 and duration_s=0.0 do not raise ZeroDivisionError
    pts = SaccadicMouseEngine(seed=42).generate_bezier_trajectory((0.0, 0.0), (100.0, 100.0), steps=0)
    assert len(pts) >= 1
    scroll_evs = generate_newton_wheel_scroll(delta_y=500.0, steps=5, duration_s=0.0, seed=42)
    assert len(scroll_evs) == 5

    # Bug 26: Unseeded KeystrokeCadenceEngine produces variance across calls
    ke = KeystrokeCadenceEngine()
    s1 = ke.generate_typing_sequence("hello")
    s2 = ke.generate_typing_sequence("hello")
    assert [e["timestamp_ms"] for e in s1] != [e["timestamp_ms"] for e in s2]

    # Bug 27: memory_pid dt=0 and cdp.detach()
    pid = ResolvedChromiumMemoryPIDController(target_mb=100.0)
    pid.compute_correction(120.0, dt=1.0)
    corr = pid.compute_correction(130.0, dt=0.0)
    assert corr["derivative"] == 0.0

    detached = []

    class _FakeCDP:
        async def send(self, method: str) -> None:
            return None

        async def detach(self) -> None:
            detached.append(True)

    class _FakeCtx:
        async def new_cdp_session(self, page: Any) -> _FakeCDP:
            return _FakeCDP()

    class _FakeRaw:
        context = _FakeCtx()

    await pid.reclaim(_FakeRaw())
    assert detached == [True]

    # Bug 28: serialize_linux_input_event single timestamp
    packed = OSKernelInputEventBridge().serialize_linux_input_event(1, 30, 1)
    assert len(packed) > 0

    # Bug 29: BiometricDistributionValidator accepts NumPy array baselines
    val = BiometricDistributionValidator()
    res = val.validate_keystroke_cadence(
        [{"event": "keydown", "key": "a", "timestamp_ms": 100.0}, {"event": "keyup", "key": "a", "timestamp_ms": 180.0}],
        human_dwell_baseline=np.array([80.0, 90.0, 85.0]),
        human_flight_baseline=np.array([120.0, 130.0, 125.0]),
    )
    assert "overall_decision" in res


# =============================================================================
# BATCH 4: Mining, Orchestration, Automation, and Providers (Bugs 30-39)
# =============================================================================


@pytest.mark.asyncio
async def test_batch4_mining_orchestration_scroll_providers() -> None:
    import urllib.error

    from behavioral_playwright.automation.scroll import ScrollController
    from behavioral_playwright.exceptions import ApprovalRequiredError, OrchestrationError as CanonicalOrchError
    from behavioral_playwright.mining.aio_auditor import AIOAuditor
    from behavioral_playwright.mining.rendering_drift import CSRRenderingDriftAuditor
    from behavioral_playwright.orchestration.exceptions import OrchestrationError as LocalOrchError
    from behavioral_playwright.orchestration.models import ActionType, WorkflowDefinition, WorkflowStep
    from behavioral_playwright.orchestration.orchestrator import WorkflowOrchestrator
    from behavioral_playwright.orchestration.planner import DeterministicPlanner
    from behavioral_playwright.orchestration.policies import ApprovalManager
    from behavioral_playwright.providers.network import CurlCffiProvider

    # Bug 30 & 31: AIOAuditor & CSRRenderingDriftAuditor valid Pydantic DTOs
    aio_res = await AIOAuditor("example.com").audit_query("best scraper")
    assert aio_res.has_aio_card is True
    aio_html = AIOAuditor("example.com").audit_html("<html></html>", query="")
    assert aio_html.query == "example.com"

    drift = CSRRenderingDriftAuditor().compare_snapshots("https://a.example", "<p>hi</p>", "<p>hi world extra</p>")
    assert drift.seo_indexation_risk in ("LOW", "MEDIUM", "HIGH", "CRITICAL")

    # Bug 32, 33, 34: ApprovalManager(set()), workflow.require_approval_for, recovery loop
    mgr = ApprovalManager(require_approval_for=set())
    assert mgr.require_approval_for == set()

    orch = WorkflowOrchestrator(approval_manager=ApprovalManager(require_approval_for=set()))
    wf = WorkflowDefinition.create(
        session_id="s1",
        steps=[WorkflowStep.create(action="goto", action_type=ActionType.NAVIGATION, require_verification=False)],
        require_approval_for={ActionType.NAVIGATION},
        require_verification=False,
    )
    with pytest.raises(ApprovalRequiredError):
        await orch.execute_workflow(wf, session=object())

    # Bug 35: DeterministicPlanner escapes regex characters in URL
    steps = await DeterministicPlanner().plan("scrape", {"url": "https://a.example/item?id=1&x=[2]"})
    assert r"\?" in steps[0].postconditions[0].params["pattern"]

    # Bug 36: Canonical OrchestrationError class identity
    assert LocalOrchError is CanonicalOrchError

    # Bug 37: ScrollController.to_element passes selector as argument
    eval_calls: List[tuple] = []

    class _FakeScrollPage:
        async def evaluate(self, script: str, arg: Any = None) -> None:
            eval_calls.append((script, arg))

    await ScrollController(_FakeScrollPage()).to_element("input[name='email']")
    assert eval_calls[0][1] == "input[name='email']"

    # Bug 39: CurlCffiProvider._sync_urllib_fetch catches HTTPError on SSL retry
    import ssl
    import urllib.request

    provider = CurlCffiProvider()
    call_n = [0]

    class _FakeHttpErr2(urllib.error.HTTPError):
        def __init__(self) -> None:
            self.code = 404
            self.headers = {"x-err": "1"}
            self.fp = True  # type: ignore[assignment]

        def read(self) -> bytes:
            return b"not found"

        def close(self) -> None:
            return None

    class _FakeOpener2:
        def open(self, req: Any, timeout: float = 10.0) -> Any:
            call_n[0] += 1
            if call_n[0] == 1:
                raise ssl.SSLError("ssl fail")
            raise _FakeHttpErr2()

    orig_build = urllib.request.build_opener
    urllib.request.build_opener = lambda *a, **kw: _FakeOpener2()  # type: ignore[assignment]
    try:
        res = provider._sync_urllib_fetch("https://example.com", "GET", {}, {}, None, 5.0)
        assert res["status"] == 404
        assert res["body"] == "not found"
    finally:
        urllib.request.build_opener = orig_build


# =============================================================================
# BATCH 5 & 6: Veil, Core, Verification, Blueprints, Integrations, Mapping, Observability (Bugs 40-57)
# =============================================================================


@pytest.mark.asyncio
async def test_batch5_and_batch6_veil_core_verification_blueprints_mapping_metrics(tmp_path: Any) -> None:
    import logging

    from behavioral_playwright.blueprints.firecrawl import FirecrawlReplacementBlueprint
    from behavioral_playwright.blueprints.quant_itch import QuantPiTAndITCHBlueprint
    from behavioral_playwright.core.itch_binary import ItchBinaryParser
    from behavioral_playwright.core.quant_engine import (
        BasePersistencePipeline,
        ContextRotator,
        EDGARPiTAligner,
        PITQuantEngine,
        QualitySentinel,
    )
    from behavioral_playwright.mapping.schema_mapper import PageSchemaMapper
    from behavioral_playwright.observability.metrics import ObservabilityMetrics
    from behavioral_playwright.verification.rendering_auditor import CSRRenderingDriftAuditor as VerifDrift
    from behavioral_playwright.verification.verifier import StateVerifier

    # Bug 40: python -m veil --help
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.abspath("src")
    proc = subprocess.run([sys.executable, "-m", "veil", "--help"], capture_output=True, text=True, env=env, timeout=15)
    assert proc.returncode == 0
    assert "usage:" in proc.stdout.lower() or "behavioral" in proc.stdout.lower()

    # Bug 41: ItchBinaryParser.parse_message handles 'P' trade directly
    import struct
    ts_bytes = (1000).to_bytes(6, "big")
    trade_body = b"P" + struct.pack(">HH", 1, 2) + ts_bytes + struct.pack(">Q", 99) + b"B" + struct.pack(">I", 10) + b"AAPL    " + struct.pack(">I", 1500000) + struct.pack(">Q", 77)
    parser = ItchBinaryParser()
    msg = parser.parse_message(trade_body)
    assert msg["type"] == "P"
    assert len(parser.trades) == 1

    # Bug 42: ContextRotator handles list pages property and detaches CDP
    detached = []

    class _FakeCDP:
        async def send(self, m: str) -> None:
            return None

        async def detach(self) -> None:
            detached.append(True)

    class _FakePg:
        def __init__(self, ctx: Any) -> None:
            self.context = ctx

    class _FakeCtx:
        def __init__(self) -> None:
            self.pages = [_FakePg(self)]

        async def new_cdp_session(self, p: Any) -> _FakeCDP:
            return _FakeCDP()

        async def close(self) -> None:
            return None

    class _FakeBr:
        async def new_context(self) -> _FakeCtx:
            return _FakeCtx()

    rotator = ContextRotator(_FakeBr(), recycle_threshold=1)
    rotator.current_context = _FakeCtx()
    await rotator.get_healthy_context()
    assert detached == [True]

    # Bug 43: QualitySentinel handles None boundingBox/style
    qs = QualitySentinel()
    assert qs.check_honeypots({"boundingBox": None, "style": None}) is True

    # Bug 44: EDGARPiTAligner fallback keys and ValueError
    aligner = EDGARPiTAligner()
    aligned = aligner.align_filing_metadata({"cik": "1", "period_end_ts": 100, "acceptance_ts": 200})
    assert aligned["event_timestamp"] == 100 and aligned["knowledge_timestamp"] == 200
    with pytest.raises(ValueError):
        aligner.align_filing_metadata({"cik": "1"})

    # Bug 45: PITQuantEngine empty list
    empty_df = PITQuantEngine().generate_quant_ready_feed([], "2026-01-01")
    assert empty_df.empty

    # Bug 46: BasePersistencePipeline restores buffer on OSError
    pipe = BasePersistencePipeline(str(tmp_path / "nonexistent_dir" / "out.ndjson"))
    pipe.buffer.append({"a": 1})
    with pytest.raises(OSError):
        await pipe.flush()
    assert pipe.buffer == [{"a": 1}]

    # Bug 47: Root logger not clobbered on quant_engine reload
    import importlib
    import behavioral_playwright.core.quant_engine as qe_mod

    sentinel_handler = logging.NullHandler()
    logging.getLogger().addHandler(sentinel_handler)
    try:
        importlib.reload(qe_mod)
        assert sentinel_handler in logging.getLogger().handlers
    finally:
        logging.getLogger().removeHandler(sentinel_handler)

    # Bug 49: StateVerifier checks expected_text even if expected_url failed
    class _FakeLoc:
        async def wait_for(self, **kwargs: Any) -> None:
            return None

        async def inner_text(self) -> str:
            return "Actual Text"

    class _FakeRawV:
        def locator(self, sel: str) -> _FakeLoc:
            return _FakeLoc()

    class _FakePageV:
        raw_page = _FakeRawV()

        async def get_url(self) -> str:
            return "https://wrong.example"

        async def get_title(self) -> str:
            return "Title"

    ver = await StateVerifier(_FakePageV()).verify(expected_url="https://right.example", expected_element_selector="#x", expected_text="Missing Text")
    assert any("Missing Text" in issue for issue in ver["issues"])

    # Bug 50: VerifDrift.audit_url_drift guards closed page.content()
    class _ClosedPage:
        async def goto(self, *a: Any, **kw: Any) -> None:
            raise RuntimeError("closed")

        async def content(self) -> str:
            raise RuntimeError("target closed")

    vd = VerifDrift()

    async def _fake_static(u: str, timeout: float = 15.0) -> str:
        return "<html></html>"

    vd.fetch_static_html = _fake_static  # type: ignore[method-assign]
    dr = await vd.audit_url_drift("https://example.com", page=_ClosedPage())
    assert dr.url == "https://example.com"

    # Bug 51: QuantPiTAndITCHBlueprint.align_financial_filing
    qb = QuantPiTAndITCHBlueprint()
    qres = qb.align_financial_filing("AAPL", "0000320193", 100, 200)
    assert qres["event_timestamp"] == 100

    # Bug 52: FirecrawlReplacementBlueprint.crawl multi-page without "html" in formats
    fc = FirecrawlReplacementBlueprint()

    async def _fake_fc_scrape(u: str, formats: Optional[List[str]] = None) -> Dict[str, Any]:
        if u.endswith("/p1"):
            return {"data": {"markdown": "P1", "html": '<a href="https://fc.example/p2">P2</a>'}}
        return {"data": {"markdown": "P2", "html": "<p>End</p>"}}

    fc.scrape = _fake_fc_scrape  # type: ignore[method-assign]
    crawled = await fc.crawl("https://fc.example/p1", limit=3, formats=["markdown"])
    assert crawled["total_pages"] == 2
    assert "html" not in crawled["data"][0]

    # Bug 55 & 56: PageSchemaMapper PEP 604 Decimal | None & alt capture
    mapper = PageSchemaMapper()
    assert mapper._coerce_type("$12.50", Decimal | None) == Decimal("12.50")

    # Bug 57: ObservabilityMetrics(":memory:") persists across calls
    obs = ObservabilityMetrics()
    try:
        obs.log_execution("https://obs.example", "op1", 25.0, db_path=":memory:")
        assert obs.get_average_duration("op1", db_path=":memory:") == 25.0
        assert obs.get_error_rate("op1", db_path=":memory:") == 0.0
    finally:
        obs.close()


@pytest.mark.asyncio
async def test_followup_regressions_and_missing_coverage(tmp_path: Any, caplog: Any) -> None:
    import logging
    import struct
    import types

    from behavioral_playwright.core.itch_binary import ItchBinaryParser
    from behavioral_playwright.core.quant_engine import VMASTDeobfuscator
    from behavioral_playwright.crawling.frontier import PriorityCrawlFrontier
    from behavioral_playwright.crawling.service import CrawlingService
    from behavioral_playwright.exceptions import ExecutionError
    from behavioral_playwright.integrations.pitch_fix_generator import DeepExecutivePitchAndFixClient
    from behavioral_playwright.integrations.reddit import RedditAutomationClient
    from behavioral_playwright.kinematics.biomechanics import generate_newton_wheel_scroll
    from behavioral_playwright.mapping.schema_mapper import PageSchemaMapper
    from behavioral_playwright.observability.metrics import ObservabilityMetrics
    from behavioral_playwright.orchestration.models import ActionType, WorkflowDefinition, WorkflowStep
    from behavioral_playwright.orchestration.orchestrator import WorkflowOrchestrator
    from behavioral_playwright.providers.browser import PatchrightProvider, PlaywrightProvider
    from behavioral_playwright.storage.task_queue import SQLiteTaskQueue

    # 1. ItchBinaryParser: 'A' and 'U' do NOT append to trades/bars; 'P' does
    ts_bytes = (1000).to_bytes(6, "big")
    add_msg = b"A" + struct.pack(">HH", 1, 2) + ts_bytes + struct.pack(">Q", 101) + b"B" + struct.pack(">I", 50) + b"AAPL    " + struct.pack(">I", 1500000)
    rep_msg = b"U" + struct.pack(">HH", 1, 2) + ts_bytes + struct.pack(">QQ", 101, 102) + struct.pack(">I", 60) + struct.pack(">I", 1510000)
    trd_msg = b"P" + struct.pack(">HH", 1, 2) + ts_bytes + struct.pack(">Q", 201) + b"B" + struct.pack(">I", 10) + b"AAPL    " + struct.pack(">I", 1500000) + struct.pack(">Q", 77)
    parser = ItchBinaryParser()
    assert parser.parse_message(add_msg)["type"] == "A"
    assert parser.trades == [] and parser.dollar_bars == []
    assert parser.parse_message(rep_msg)["type"] == "U"
    assert parser.trades == [] and parser.dollar_bars == []
    assert parser.parse_message(trd_msg)["type"] == "P"
    assert len(parser.trades) == 1 and parser._bar_acc["volume"] == 10

    # 2. CrawlingService: init_crawl_session -> crawl_recursive -> save_crawl_state (no schema mismatch)
    crawl_db = str(tmp_path / "crawl_schema.db")
    svc = CrawlingService()
    svc.init_crawl_session(crawl_db)

    async def _fake_scrape(u: str, opts: Any) -> Dict[str, Any]:
        return {"html": "<html><body>ok</body></html>"}

    visited = await svc.crawl_recursive("https://schema.example/start", max_depth=1, db_path=crawl_db, scrape_fn=_fake_scrape)
    assert visited == ["https://schema.example/start"]
    svc.save_crawl_state(crawl_db, "https://schema.example/extra", status="pending", depth=1)

    # 3. PriorityCrawlFrontier(task_queue=SQLiteTaskQueue(db_path=":memory:"))
    tq = SQLiteTaskQueue(db_path=":memory:")
    fr = PriorityCrawlFrontier(task_queue=tq)
    assert fr.push("https://memq.example/1", depth=0) is True
    popped = fr.pop()
    assert popped is not None and popped.url == "https://memq.example/1"
    fr.close()

    # 4. generate_newton_wheel_scroll negative duration_s=-200.0
    evs = generate_newton_wheel_scroll(delta_y=300.0, steps=10, duration_s=-200.0, seed=1)
    assert len(evs) == 10

    # 5. ObservabilityMetrics: get_session_replays restores row_factory & init_metrics_db(force=True) resets DB
    obs = ObservabilityMetrics()
    try:
        obs.save_session_replay_state("s1", 2, db_path=":memory:")
        orig_rf = obs._memory_conn.row_factory  # type: ignore[union-attr]
        replays = obs.get_session_replays(db_path=":memory:")
        assert len(replays) == 1
        assert obs._memory_conn.row_factory is orig_rf  # type: ignore[union-attr]
        obs.init_metrics_db(":memory:", force=True)
        assert obs.get_session_replays(db_path=":memory:") == []
    finally:
        obs.close()

    # 6. Bug 32: WorkflowOrchestrator 2nd recoverable failure raises ExecutionError (not StateTransitionError)
    class _FailingExecutor:
        async def execute_step(self, step: Any, session: Any, state: Any) -> Any:
            raise ExecutionError("Target closed")

    orch = WorkflowOrchestrator(executor=_FailingExecutor())
    wf = WorkflowDefinition.create(
        session_id="s-rec",
        steps=[WorkflowStep.create(action="click", action_type=ActionType.DOM_INTERACTION, require_verification=False)],
        max_recovery_budget=5,
        require_verification=False,
    )
    with pytest.raises(ExecutionError, match="Target closed"):
        await orch.execute_workflow(wf, session=object())

    # 7. Bug 38: PlaywrightProvider & PatchrightProvider _close() calls pw.stop() even if browser.close() raises
    for prov_cls, mod_name in ((PlaywrightProvider, "playwright.sync_api"), (PatchrightProvider, "patchright.sync_api")):
        stopped = []

        class _ErrBrowser:
            def close(self) -> None:
                raise RuntimeError("browser close boom")

        class _FakePW:
            class _Chromium:
                def launch(self, **kw: Any) -> _ErrBrowser:
                    return _ErrBrowser()

            chromium = _Chromium()

            def stop(self) -> None:
                stopped.append(True)

        fake_mod = types.ModuleType(mod_name)
        fake_mod.sync_playwright = lambda: type("_Ctx", (), {"start": staticmethod(lambda: _FakePW())})()  # type: ignore[attr-defined]
        parent_mod = types.ModuleType(mod_name.split(".")[0])
        orig_parent = sys.modules.get(mod_name.split(".")[0])
        orig_mod = sys.modules.get(mod_name)
        sys.modules[mod_name.split(".")[0]] = parent_mod
        sys.modules[mod_name] = fake_mod
        try:
            p = prov_cls()
            p.is_available = lambda: True  # type: ignore[method-assign]
            sess = p.launch()
            with pytest.raises(RuntimeError, match="browser close boom"):
                sess.close()
            assert stopped == [True]
        finally:
            if orig_mod is not None:
                sys.modules[mod_name] = orig_mod
            else:
                sys.modules.pop(mod_name, None)
            if orig_parent is not None:
                sys.modules[mod_name.split(".")[0]] = orig_parent
            else:
                sys.modules.pop(mod_name.split(".")[0], None)

    # 8. Bug 48: VMASTDeobfuscator logs interpolated function call and resolved string
    deobf = VMASTDeobfuscator()
    with caplog.at_level(logging.INFO):
        out_js = deobf.deobfuscate_obfuscated_tag("var _0x1a=['hello','world']; var _0x2b=function(_0x3c){return _0x1a[_0x3c];}; _0x2b(0x0);")
    assert '"hello"' in out_js
    assert "_0x2b(0x0)' -> 'hello'" in caplog.text
    assert "' + arg_str + '" not in caplog.text

    # 9. Bug 53: DeepExecutivePitchAndFixClient closes all 3 clients even if one raises
    closed_clients: List[str] = []

    class _FakeCapi:
        async def audit_website(self, u: str) -> Any:
            raise RuntimeError("capi fail")

        async def close(self) -> None:
            closed_clients.append("capi")

    class _FakeConsent:
        async def audit_website(self, u: str) -> Any:
            return None

        async def close(self) -> None:
            closed_clients.append("consent")

    class _FakeFunnel:
        async def verify_funnel(self, u: str) -> Any:
            return None

        async def close(self) -> None:
            closed_clients.append("funnel")

    import behavioral_playwright.integrations.capi_gtm_auditor as m_capi
    import behavioral_playwright.integrations.consent_mode_auditor as m_con
    import behavioral_playwright.integrations.checkout_funnel_verifier as m_fun

    orig_capi = m_capi.DeepCapiGtmAuditorClient
    orig_con = m_con.DeepConsentModeAuditorClient
    orig_fun = m_fun.DeepCheckoutFunnelVerifierClient
    m_capi.DeepCapiGtmAuditorClient = _FakeCapi  # type: ignore[misc]
    m_con.DeepConsentModeAuditorClient = _FakeConsent  # type: ignore[misc]
    m_fun.DeepCheckoutFunnelVerifierClient = _FakeFunnel  # type: ignore[misc]
    try:
        with pytest.raises(RuntimeError, match="capi fail"):
            await DeepExecutivePitchAndFixClient().generate_executive_audit("https://shop.example")
        assert closed_clients == ["capi", "consent", "funnel"]
    finally:
        m_capi.DeepCapiGtmAuditorClient = orig_capi  # type: ignore[misc]
        m_con.DeepConsentModeAuditorClient = orig_con  # type: ignore[misc]
        m_fun.DeepCheckoutFunnelVerifierClient = orig_fun  # type: ignore[misc]

    # 10. Bug 54: RedditAutomationClient.mine_hiring_leads offloads _fetch_subreddit_json via asyncio.to_thread
    rc = RedditAutomationClient()
    offloaded_threads: List[int] = []

    def _blocking_fetch(sub: str, limit: int = 25) -> List[Dict[str, Any]]:
        import threading
        offloaded_threads.append(threading.get_ident())
        return [{"id": "1", "title": "Need python playwright scraper", "selftext": "$500", "author": "u1", "url": "https://reddit.com/1"}]

    import threading
    main_tid = threading.get_ident()
    rc._fetch_subreddit_json = _blocking_fetch  # type: ignore[method-assign]
    leads = await rc.mine_hiring_leads(subreddits=["forhire"], keywords=["playwright"], limit_per_sub=1)
    assert len(leads) == 1
    assert offloaded_threads and offloaded_threads[0] != main_tid

    # 11. Bug 56: PageSchemaMapper._extract_dom_evidence captures alt and scores img >= 0.65
    mapper = PageSchemaMapper()
    import inspect
    dom_src = inspect.getsource(PageSchemaMapper._extract_dom_evidence)
    assert "el.getAttribute('alt')" in dom_src
    cands = mapper._find_dom_candidates(
        "image",
        str,
        [{"tag": "img", "alt": "Product Image", "src": "https://img.example/a.jpg", "text": "", "id": "", "className": "", "itemprop": "", "testid": "", "name": "", "ariaLabel": "", "role": "", "selector": "img"}],
    )
    assert cands and cands[0].confidence >= 0.65
