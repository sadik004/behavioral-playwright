"""
Cryptographically Locked TDD Test Suite for Feature #4: Checkout Funnel & Live Event-ID Verifier.
DO NOT MODIFY THIS FILE. SHA-256 integrity is enforced via scripts/harness_locker.py.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from behavioral_playwright.integrations.checkout_funnel_verifier import (
    DeepCheckoutFunnelVerifierClient,
    evaluate_funnel_stages,
    parse_tracking_beacon_url,
)
from behavioral_playwright.mcp.tools import McpToolDispatcher, get_mcp_tools
from behavioral_playwright.models.checkout_funnel_dtos import (
    CapturedBeaconEventDTO,
    CheckoutFunnelAuditReportDTO,
    FunnelStageResultDTO,
    FunnelStagesReportDTO,
)


def test_parse_tracking_beacon_url_meta_and_ga4() -> None:
    """Verify extraction of event_name, event_id, Decimal value, and currency from Meta & GA4 beacons."""
    # 1. Meta Pixel AddToCart WITH value & currency, WITHOUT eventID
    meta_atc_no_eid = (
        "https://www.facebook.com/tr/?id=19823487192&ev=AddToCart"
        "&cd%5Bvalue%5D=4500.00&cd%5Bcurrency%5D=BDT"
    )
    b1 = parse_tracking_beacon_url(meta_atc_no_eid)
    assert b1 is not None
    assert b1.platform == "Meta Pixel"
    assert b1.event_name == "AddToCart"
    assert b1.event_id is None
    assert b1.value == Decimal("4500.0000")
    assert b1.currency == "BDT"

    # 2. Meta Pixel InitiateCheckout WITH eventID (eid)
    meta_ic_with_eid = (
        "https://www.facebook.com/tr/?id=19823487192&ev=InitiateCheckout"
        "&eid=EVT_CHK_881&cd[value]=4500&cd[currency]=BDT"
    )
    b2 = parse_tracking_beacon_url(meta_ic_with_eid)
    assert b2 is not None
    assert b2.platform == "Meta Pixel"
    assert b2.event_name == "InitiateCheckout"
    assert b2.event_id == "EVT_CHK_881"
    assert b2.value == Decimal("4500.0000")
    assert b2.currency == "BDT"

    # 3. GA4 add_to_cart beacon
    ga4_atc = (
        "https://www.google-analytics.com/g/collect?v=2&tid=G-12345"
        "&en=add_to_cart&ep.event_id=GA_EVT_99&epn.value=1250.50&cu=USD"
    )
    b3 = parse_tracking_beacon_url(ga4_atc)
    assert b3 is not None
    assert b3.platform == "GA4"
    assert b3.event_name == "add_to_cart"
    assert b3.event_id == "GA_EVT_99"
    assert b3.value == Decimal("1250.5000")
    assert b3.currency == "USD"

    # 4. Non-tracking URL returns None
    assert parse_tracking_beacon_url("https://artisanleatherbd.com/static/theme.css") is None


def test_evaluate_funnel_stages_artisan_leather_scenario() -> None:
    """Verify exact Artisan Leather BD scenario: ViewContent PASSED, AddToCart WARNING (no eventID), Checkout CRITICAL_FAILED (JS crash)."""
    beacons = [
        CapturedBeaconEventDTO(
            platform="Meta Pixel",
            event_name="ViewContent",
            event_id="VC_101",
            value=Decimal("4500.0000"),
            raw_value_str="4500",
            currency="BDT",
            raw_url="https://www.facebook.com/tr/?id=111&ev=ViewContent&eid=VC_101",
        ),
        CapturedBeaconEventDTO(
            platform="Meta Pixel",
            event_name="AddToCart",
            event_id=None,
            value=Decimal("4500.0000"),
            raw_value_str="4500",
            currency="BDT",
            raw_url="https://www.facebook.com/tr/?id=111&ev=AddToCart&cd[value]=4500&cd[currency]=BDT",
        ),
    ]
    console_errors = [
        "Uncaught TypeError: window.fbq is not a function at checkout.js:142"
    ]

    report = evaluate_funnel_stages(
        target_url="https://artisanleatherbd.com",
        captured_beacons=beacons,
        console_errors=console_errors,
        add_to_cart_clicked=True,
        checkout_navigated=True,
    )

    assert isinstance(report, CheckoutFunnelAuditReportDTO)
    assert report.target_url == "https://artisanleatherbd.com"

    # Stage 1: ViewContent
    assert report.funnel_test_report.view_content.status == "PASSED"
    assert report.funnel_test_report.view_content.fired is True

    # Stage 2: AddToCart
    assert report.funnel_test_report.add_to_cart.status == "WARNING"
    assert report.funnel_test_report.add_to_cart.fired is True
    assert report.funnel_test_report.add_to_cart.event_id_present is False
    assert "4500" in (report.funnel_test_report.add_to_cart.payload_value or "")
    assert "Missing eventID" in (report.funnel_test_report.add_to_cart.defect or "")

    # Stage 3: Checkout Page
    assert report.funnel_test_report.checkout_page.status == "CRITICAL_FAILED"
    assert report.funnel_test_report.checkout_page.fired is False
    assert (
        report.funnel_test_report.checkout_page.error_log
        == "Uncaught TypeError: window.fbq is not a function at checkout.js:142"
    )
    assert "Checkout page crashes" in (report.funnel_test_report.checkout_page.defect or "")
    assert "fatal JavaScript conflict" in report.verdict


def test_evaluate_funnel_stages_healthy_scenario() -> None:
    """Verify full PASSED scenario when all 3 stages fire with valid eventID and positive Decimal value."""
    beacons = [
        CapturedBeaconEventDTO(
            platform="Meta Pixel",
            event_name="ViewContent",
            event_id="VC_1",
            value=Decimal("1200.0000"),
            raw_value_str="1200",
            currency="BDT",
            raw_url="https://www.facebook.com/tr/?id=111&ev=ViewContent&eid=VC_1",
        ),
        CapturedBeaconEventDTO(
            platform="Meta Pixel",
            event_name="AddToCart",
            event_id="ATC_2",
            value=Decimal("1200.0000"),
            raw_value_str="1200",
            currency="BDT",
            raw_url="https://www.facebook.com/tr/?id=111&ev=AddToCart&eid=ATC_2&cd[value]=1200&cd[currency]=BDT",
        ),
        CapturedBeaconEventDTO(
            platform="Meta Pixel",
            event_name="InitiateCheckout",
            event_id="IC_3",
            value=Decimal("1200.0000"),
            raw_value_str="1200",
            currency="BDT",
            raw_url="https://www.facebook.com/tr/?id=111&ev=InitiateCheckout&eid=IC_3&cd[value]=1200&cd[currency]=BDT",
        ),
    ]

    report = evaluate_funnel_stages(
        target_url="https://healthy-store.com",
        captured_beacons=beacons,
        console_errors=[],
        add_to_cart_clicked=True,
        checkout_navigated=True,
    )
    assert report.funnel_test_report.view_content.status == "PASSED"
    assert report.funnel_test_report.add_to_cart.status == "PASSED"
    assert report.funnel_test_report.add_to_cart.event_id_present is True
    assert report.funnel_test_report.checkout_page.status == "PASSED"
    assert "healthy" in report.verdict.lower()


@pytest.mark.asyncio
async def test_deep_checkout_funnel_verifier_client_mock() -> None:
    """Verify end-to-end Playwright simulation with network interception, button click, and console error capture."""
    mock_pool = MagicMock()
    mock_page = AsyncMock()
    captured_handlers = {}

    def _on_event(event_name, callback):
        captured_handlers[event_name] = callback

    mock_page.on = MagicMock(side_effect=_on_event)

    async def _fake_goto(url, **kwargs):
        req_handler = captured_handlers.get("request")
        if req_handler:
            req_vc = MagicMock()
            req_vc.url = "https://www.facebook.com/tr/?id=111&ev=ViewContent&eid=VC_01"
            req_handler(req_vc)

    async def _fake_click(selector, **kwargs):
        req_handler = captured_handlers.get("request")
        err_handler = captured_handlers.get("pageerror")
        if "add" in selector.lower() or "cart" in selector.lower() or "order" in selector.lower():
            if req_handler:
                req_atc = MagicMock()
                req_atc.url = (
                    "https://www.facebook.com/tr/?id=111&ev=AddToCart"
                    "&cd[value]=4500&cd[currency]=BDT"
                )
                req_handler(req_atc)
        elif "checkout" in selector.lower():
            if err_handler:
                err_handler(Exception("Uncaught TypeError: window.fbq is not a function at checkout.js:142"))

    mock_page.goto = AsyncMock(side_effect=_fake_goto)
    mock_page.click = AsyncMock(side_effect=_fake_click)
    mock_page.wait_for_load_state = AsyncMock()
    mock_page.evaluate = AsyncMock(
        return_value={
            "product_link": None,
            "add_to_cart_selector": "button.add-to-cart",
            "checkout_selector": "a.checkout-btn",
        }
    )

    @asynccontextmanager
    async def _mock_get_page(allow_media=False, allow_trackers=True):
        yield mock_page

    mock_pool.get_page = _mock_get_page
    mock_pool.is_initialized = True

    verifier = DeepCheckoutFunnelVerifierClient(pool=mock_pool)
    report = await verifier.verify_funnel("https://artisanleatherbd.com")

    assert isinstance(report, CheckoutFunnelAuditReportDTO)
    assert report.target_url == "https://artisanleatherbd.com"
    assert report.funnel_test_report.view_content.status == "PASSED"
    assert report.funnel_test_report.add_to_cart.status == "WARNING"
    assert report.funnel_test_report.add_to_cart.event_id_present is False
    assert report.funnel_test_report.checkout_page.status == "CRITICAL_FAILED"
    assert "window.fbq is not a function" in (report.funnel_test_report.checkout_page.error_log or "")


@pytest.mark.asyncio
async def test_mcp_dispatcher_verify_checkout_funnel_tool() -> None:
    """Verify MCP registration and execution dispatch for verify_checkout_funnel."""
    tools = get_mcp_tools()
    tool_names = [t["name"] for t in tools]
    assert "verify_checkout_funnel" in tool_names

    dispatcher = McpToolDispatcher()
    err_res = await dispatcher.execute_tool("verify_checkout_funnel", {})
    assert "error" in err_res

    with patch(
        "behavioral_playwright.integrations.checkout_funnel_verifier.DeepCheckoutFunnelVerifierClient.verify_funnel"
    ) as mock_verify:
        mock_verify.return_value = CheckoutFunnelAuditReportDTO(
            target_url="https://artisanleatherbd.com",
            funnel_test_report=FunnelStagesReportDTO(
                view_content=FunnelStageResultDTO(status="PASSED", fired=True),
                add_to_cart=FunnelStageResultDTO(
                    status="WARNING",
                    fired=True,
                    event_id_present=False,
                    payload_value="BDT 4500.0000",
                    defect="Missing eventID! Browser and Server events cannot be deduplicated.",
                ),
                checkout_page=FunnelStageResultDTO(
                    status="CRITICAL_FAILED",
                    fired=False,
                    error_log="Uncaught TypeError: window.fbq is not a function at checkout.js:142",
                    defect="Checkout page crashes before sending data to Meta Ads Manager!",
                ),
            ),
            verdict="Client's checkout page has a fatal JavaScript conflict. 100% of final sales are blind to Meta algorithm.",
        )

        res = await dispatcher.execute_tool("verify_checkout_funnel", {"url": "https://artisanleatherbd.com"})
        assert res["status"] == "success"
        assert res["report"]["target_url"] == "https://artisanleatherbd.com"
        assert res["report"]["funnel_test_report"]["checkout_page"]["status"] == "CRITICAL_FAILED"
