"""
Cryptographically Locked TDD Test Suite for Feature #2: Deep CAPI & GTM Defect Auditor.
DO NOT MODIFY THIS FILE. SHA-256 integrity is enforced via scripts/harness_locker.py.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from behavioral_playwright.integrations.capi_gtm_auditor import (
    DeepCapiGtmAuditorClient,
    calculate_tracking_health,
    extract_gtm_id_from_url,
    extract_pixel_and_event_from_url,
    is_server_side_capi_endpoint,
)
from behavioral_playwright.mcp.tools import McpToolDispatcher
from behavioral_playwright.models.capi_gtm_dtos import (
    CapiGtmAuditMetricsDTO,
    CapiGtmAuditReportDTO,
)


def test_extract_pixel_and_event_from_url():
    # Standard Meta Pixel beacon without eventID
    beacon_no_eid = (
        "https://www.facebook.com/tr/?id=19823487192&ev=PageView"
        "&dl=https%3A%2F%2Froyaldinebd.com%2F&it=1700000000"
    )
    parsed = extract_pixel_and_event_from_url(beacon_no_eid)
    assert parsed is not None
    assert parsed["pixel_id"] == "19823487192"
    assert parsed["event_name"] == "PageView"
    assert parsed["event_id"] is None

    # Meta Pixel beacon WITH eventID (eid parameter)
    beacon_with_eid = (
        "https://www.facebook.com/tr/?id=19823487192&ev=Purchase"
        "&eid=ORDER_99812&cd[value]=1500&cd[currency]=BDT"
    )
    parsed_eid = extract_pixel_and_event_from_url(beacon_with_eid)
    assert parsed_eid is not None
    assert parsed_eid["pixel_id"] == "19823487192"
    assert parsed_eid["event_name"] == "Purchase"
    assert parsed_eid["event_id"] == "ORDER_99812"

    # Non-pixel URL must return None
    assert extract_pixel_and_event_from_url("https://royaldinebd.com/assets/app.js") is None


def test_extract_gtm_id_from_url():
    gtm_url = "https://www.googletagmanager.com/gtm.js?id=GTM-58AB99&l=dataLayer"
    assert extract_gtm_id_from_url(gtm_url) == "GTM-58AB99"

    # Non-GTM URL returns None
    assert extract_gtm_id_from_url("https://www.google-analytics.com/g/collect?v=2") is None


def test_is_server_side_capi_endpoint():
    target = "https://royaldinebd.com"

    # First-party subdomain sGTM / CAPI proxy
    assert is_server_side_capi_endpoint("https://sgtm.royaldinebd.com/g/collect?v=2", target) is True
    assert is_server_side_capi_endpoint("https://capig.royaldinebd.com/events", target) is True
    assert is_server_side_capi_endpoint("https://royaldinebd.com/sub/capi/events", target) is True

    # Stape.io gateway
    assert is_server_side_capi_endpoint("https://gtm.stape.io/g/collect", target) is True

    # Standard client-side facebook.com/tr is NOT server-side CAPI
    assert is_server_side_capi_endpoint("https://www.facebook.com/tr/?id=123&ev=PageView", target) is False


def test_calculate_tracking_health_exact_formula():
    # Case 1: Pixel=True (+35), GTM=True (+20), CAPI=False (0), Dedup=False (0) -> 55/100 (POOR)
    score, label = calculate_tracking_health(
        has_meta_pixel=True,
        has_gtm=True,
        server_side_capi_active=False,
        event_deduplication_ready=False,
    )
    assert score == 55
    assert label == "55/100 (POOR)"

    # Case 2: All 4 active -> 100/100 (EXCELLENT)
    score_full, label_full = calculate_tracking_health(
        has_meta_pixel=True,
        has_gtm=True,
        server_side_capi_active=True,
        event_deduplication_ready=True,
    )
    assert score_full == 100
    assert label_full == "100/100 (EXCELLENT)"

    # Case 3: Nothing active -> 0/100 (CRITICAL)
    score_zero, label_zero = calculate_tracking_health(
        has_meta_pixel=False,
        has_gtm=False,
        server_side_capi_active=False,
        event_deduplication_ready=False,
    )
    assert score_zero == 0
    assert label_zero == "0/100 (CRITICAL)"


@pytest.mark.asyncio
async def test_deep_capi_gtm_auditor_royal_dine_scenario():
    """Verifies exact canonical scenario: Pixel + GTM present, CAPI + eventID missing -> 55/100 (POOR)."""
    mock_pool = MagicMock()
    mock_page = AsyncMock()
    captured_handlers = {}

    def _on_event(event_name, callback):
        captured_handlers[event_name] = callback

    mock_page.on = MagicMock(side_effect=_on_event)

    async def _fake_goto(url, **kwargs):
        # Simulate browser firing GTM and Meta Pixel requests without eventID or CAPI
        req_handler = captured_handlers.get("request")
        if req_handler:
            req1 = MagicMock()
            req1.url = "https://www.googletagmanager.com/gtm.js?id=GTM-58AB99"
            req_handler(req1)

            req2 = MagicMock()
            req2.url = "https://www.facebook.com/tr/?id=19823487192&ev=PageView"
            req_handler(req2)

    mock_page.goto = AsyncMock(side_effect=_fake_goto)
    mock_page.evaluate = AsyncMock(
        return_value={
            "dom_pixel_ids": ["19823487192"],
            "dom_gtm_ids": ["GTM-58AB99"],
            "datalayer_events": ["gtm.js", "PageView"],
            "has_capi_cookie_marker": False,
        }
    )

    @asynccontextmanager
    async def _mock_get_page(allow_media=False, allow_trackers=True):
        yield mock_page

    mock_pool.get_page = _mock_get_page
    mock_pool.is_initialized = True

    auditor = DeepCapiGtmAuditorClient(pool=mock_pool)
    report = await auditor.audit_website("https://royaldinebd.com")

    assert isinstance(report, CapiGtmAuditReportDTO)
    assert report.target_website == "https://royaldinebd.com"
    assert report.audit_results.has_meta_pixel is True
    assert report.audit_results.pixel_id == "19823487192"
    assert report.audit_results.has_gtm is True
    assert report.audit_results.gtm_id == "GTM-58AB99"
    assert report.audit_results.server_side_capi_active is False
    assert report.audit_results.event_deduplication_ready is False
    assert report.audit_results.tracking_health_score == "55/100 (POOR)"
    assert len(report.critical_leaks_found) == 2
    assert any("Server-Side CAPI Missing" in leak for leak in report.critical_leaks_found)
    assert any("Missing eventID" in leak for leak in report.critical_leaks_found)


@pytest.mark.asyncio
async def test_mcp_dispatcher_audit_capi_gtm_tool():
    dispatcher = McpToolDispatcher()

    err_res = await dispatcher.execute_tool("audit_capi_gtm", {})
    assert "error" in err_res

    with patch("behavioral_playwright.integrations.capi_gtm_auditor.DeepCapiGtmAuditorClient.audit_website") as mock_audit:
        mock_audit.return_value = CapiGtmAuditReportDTO(
            target_website="https://royaldinebd.com",
            audit_results=CapiGtmAuditMetricsDTO(
                has_meta_pixel=True,
                pixel_id="19823487192",
                has_gtm=True,
                gtm_id="GTM-58AB99",
                server_side_capi_active=False,
                event_deduplication_ready=False,
                tracking_health_score="55/100 (POOR)",
                numeric_health_score=55,
            ),
            critical_leaks_found=[
                "❌ Server-Side CAPI Missing: Losing ~30% purchase data on Safari/iOS devices.",
                "❌ Missing eventID: Browser and server events will duplicate inside Ads Manager.",
            ],
        )

        res = await dispatcher.execute_tool("audit_capi_gtm", {"url": "https://royaldinebd.com"})
        assert res["status"] == "success"
        assert res["report"]["target_website"] == "https://royaldinebd.com"
        assert res["report"]["audit_results"]["tracking_health_score"] == "55/100 (POOR)"
