"""
Cryptographically Locked TDD Test Suite for Feature #3: Google Consent Mode v2 & Privacy Leak Validator.
DO NOT MODIFY THIS FILE. SHA-256 integrity is enforced via scripts/harness_locker.py.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from behavioral_playwright.integrations.consent_mode_auditor import (
    DeepConsentModeAuditorClient,
    classify_cmp_banner,
    decode_gcd_parameter,
    decode_gcs_parameter,
    evaluate_consent_mode_v2,
    extract_google_consent_params_from_url,
)
from behavioral_playwright.mcp.tools import McpToolDispatcher, get_mcp_tools
from behavioral_playwright.models.consent_mode_dtos import (
    ConsentModeAuditReportDTO,
    ConsentModeV2DetailsDTO,
)


def test_decode_gcs_parameter() -> None:
    """Verify &gcs= query parameter decoding per Google Consent Mode specification."""
    res_none = decode_gcs_parameter(None)
    assert res_none["gcs_code"] == "NONE (Missing Consent Signals)"
    assert res_none["ad_storage"] == "NOT_SET"
    assert res_none["analytics_storage"] == "NOT_SET"

    # G100: No consent (both denied)
    res_100 = decode_gcs_parameter("G100")
    assert res_100["gcs_code"] == "G100"
    assert res_100["ad_storage"] == "DENIED"
    assert res_100["analytics_storage"] == "DENIED"

    # G110: Analytics allowed, ads blocked
    res_110 = decode_gcs_parameter("G110")
    assert res_110["gcs_code"] == "G110"
    assert res_110["ad_storage"] == "DENIED"
    assert res_110["analytics_storage"] == "GRANTED"

    # G101: Ads allowed, analytics blocked
    res_101 = decode_gcs_parameter("G101")
    assert res_101["gcs_code"] == "G101"
    assert res_101["ad_storage"] == "GRANTED"
    assert res_101["analytics_storage"] == "DENIED"

    # G111: Full consent active (both granted)
    res_111 = decode_gcs_parameter("G111")
    assert res_111["gcs_code"] == "G111"
    assert res_111["ad_storage"] == "GRANTED"
    assert res_111["analytics_storage"] == "GRANTED"

    res_invalid = decode_gcs_parameter("INVALID")
    assert res_invalid["gcs_code"] == "NONE (Missing Consent Signals)"
    assert res_invalid["ad_storage"] == "NOT_SET"


def test_decode_gcd_parameter() -> None:
    """Verify &gcd= (Google Consent Density) v2 parameter extraction."""
    res_none = decode_gcd_parameter(None)
    assert res_none["has_v2_signals"] is False
    assert res_none["ad_user_data"] == "NOT_SET"
    assert res_none["ad_personalization"] == "NOT_SET"

    # GCD string with v2 granted states ('r'/'t'/'v' = granted, 'p'/'q'/'u' = denied, 'l' = not set)
    res_granted = decode_gcd_parameter("13r3r3r3r5")
    assert res_granted["has_v2_signals"] is True
    assert res_granted["ad_storage"] == "GRANTED"
    assert res_granted["analytics_storage"] == "GRANTED"
    assert res_granted["ad_user_data"] == "GRANTED"
    assert res_granted["ad_personalization"] == "GRANTED"

    # GCD string with v2 denied states ('p' or 'q')
    res_denied = decode_gcd_parameter("13p3p3p3p5")
    assert res_denied["has_v2_signals"] is True
    assert res_denied["ad_user_data"] == "DENIED"
    assert res_denied["ad_personalization"] == "DENIED"

    # GCD string where v2 signals are unset ('l')
    res_unset_v2 = decode_gcd_parameter("13r3r3l3l5")
    assert res_unset_v2["has_v2_signals"] is False
    assert res_unset_v2["ad_user_data"] == "NOT_SET"
    assert res_unset_v2["ad_personalization"] == "NOT_SET"


def test_extract_google_consent_params_from_url() -> None:
    """Verify extraction of &gcs= and &gcd= from Google Analytics and Google Ads network pings."""
    ga4_url = (
        "https://www.google-analytics.com/g/collect?v=2&tid=G-123456"
        "&gcs=G111&gcd=13r3r3r3r5&dl=https%3A%2F%2Froyaldinebd.com"
    )
    parsed = extract_google_consent_params_from_url(ga4_url)
    assert parsed is not None
    assert parsed["gcs"] == "G111"
    assert parsed["gcd"] == "13r3r3r3r5"

    # Non-Google URL returns None
    assert extract_google_consent_params_from_url("https://royaldinebd.com/app.js") is None


def test_classify_cmp_banner_signatures() -> None:
    """Verify CMP banner classification from DOM elements and script tokens."""
    assert classify_cmp_banner(["#onetrust-banner-sdk", "ot-sdk-container"]) == "OneTrust (Certified CMP)"
    assert classify_cmp_banner(["#CybotCookiebotDialog"]) == "Cookiebot (Certified CMP)"
    assert classify_cmp_banner(["cmplz-cookiebanner"]) == "Complianz (Certified CMP)"
    assert classify_cmp_banner(["#usercentrics-root"]) == "Usercentrics (Certified CMP)"
    assert classify_cmp_banner(["cookie-consent-modal", "accept-cookies-btn"]) == "Custom Uncertified Banner"
    assert classify_cmp_banner([]) == "None (No Cookie Banner Found)"


def test_evaluate_consent_mode_v2_scenarios() -> None:
    """Verify deterministic compliance diagnosis, loss estimate, and recommended fix."""
    # Scenario 1: Royal Dine failing scenario (Custom Uncertified Banner, no GCS, no v2 signals)
    report_fail = evaluate_consent_mode_v2(
        target_url="https://royaldinebd.com",
        ics_entries={},
        datalayer_consent_pushes=[],
        gcs_values=[],
        gcd_values=[],
        dom_banner_tokens=["cookie-banner-custom"],
        banner_clicked=False,
        post_click_gcd=None,
    )
    assert isinstance(report_fail, ConsentModeAuditReportDTO)
    assert report_fail.target_url == "https://royaldinebd.com"
    assert report_fail.consent_mode_v2.status == "FAILED"
    assert report_fail.consent_mode_v2.gcs_parameter_found == "NONE (Missing Consent Signals)"
    assert report_fail.consent_mode_v2.ad_user_data == "NOT_SET"
    assert report_fail.consent_mode_v2.ad_personalization == "NOT_SET"
    assert report_fail.consent_mode_v2.detected_cmp_banner == "Custom Uncertified Banner"
    assert "does NOT send Consent Mode v2 signals" in report_fail.consent_mode_v2.defect_diagnosis
    assert "30-40%" in report_fail.business_loss_estimate
    assert "Consent Mode v2" in report_fail.recommended_fix

    # Scenario 2: Full Consent Mode v2 Active & Compliant
    report_pass = evaluate_consent_mode_v2(
        target_url="https://compliant-shop.com",
        ics_entries={
            "ad_storage": "granted",
            "analytics_storage": "granted",
            "ad_user_data": "granted",
            "ad_personalization": "granted",
        },
        datalayer_consent_pushes=["default", "update"],
        gcs_values=["G100", "G111"],
        gcd_values=["13p3p3p3p5", "13r3r3r3r5"],
        dom_banner_tokens=["#CybotCookiebotDialog"],
        banner_clicked=True,
        post_click_gcd="13r3r3r3r5",
    )
    assert report_pass.consent_mode_v2.status == "PASSED"
    assert report_pass.consent_mode_v2.gcs_parameter_found == "G111"
    assert report_pass.consent_mode_v2.ad_user_data == "GRANTED"
    assert report_pass.consent_mode_v2.ad_personalization == "GRANTED"
    assert report_pass.consent_mode_v2.detected_cmp_banner == "Cookiebot (Certified CMP)"
    assert "0%" in report_pass.business_loss_estimate


@pytest.mark.asyncio
async def test_deep_consent_mode_auditor_royal_dine_scenario() -> None:
    """Verify full Playwright lifecycle including memory inspection, network interception, and banner click."""
    mock_pool = MagicMock()
    mock_page = AsyncMock()
    captured_handlers = {}

    def _on_event(event_name, callback):
        captured_handlers[event_name] = callback

    mock_page.on = MagicMock(side_effect=_on_event)

    async def _fake_goto(url, **kwargs):
        req_handler = captured_handlers.get("request")
        if req_handler:
            # Fire a GA4 request WITHOUT &gcs= or &gcd=
            req1 = MagicMock()
            req1.url = "https://www.google-analytics.com/g/collect?v=2&tid=G-999999&en=page_view"
            req_handler(req1)

    mock_page.goto = AsyncMock(side_effect=_fake_goto)
    mock_page.evaluate = AsyncMock(
        return_value={
            "ics_entries": {},
            "datalayer_consent_pushes": [],
            "dom_banner_tokens": ["custom-cookie-banner"],
            "accept_button_selector": None,
        }
    )

    @asynccontextmanager
    async def _mock_get_page(allow_media=False, allow_trackers=True):
        yield mock_page

    mock_pool.get_page = _mock_get_page
    mock_pool.is_initialized = True

    auditor = DeepConsentModeAuditorClient(pool=mock_pool)
    report = await auditor.audit_website("https://royaldinebd.com")

    assert isinstance(report, ConsentModeAuditReportDTO)
    assert report.target_url == "https://royaldinebd.com"
    assert report.consent_mode_v2.status == "FAILED"
    assert report.consent_mode_v2.gcs_parameter_found == "NONE (Missing Consent Signals)"
    assert report.consent_mode_v2.ad_user_data == "NOT_SET"
    assert report.consent_mode_v2.ad_personalization == "NOT_SET"
    assert report.consent_mode_v2.detected_cmp_banner == "Custom Uncertified Banner"
    assert "30-40%" in report.business_loss_estimate


@pytest.mark.asyncio
async def test_mcp_dispatcher_audit_consent_mode_tool() -> None:
    """Verify MCP registration and dispatch for audit_consent_mode."""
    tools = get_mcp_tools()
    tool_names = [t["name"] for t in tools]
    assert "audit_consent_mode" in tool_names

    dispatcher = McpToolDispatcher()
    err_res = await dispatcher.execute_tool("audit_consent_mode", {})
    assert "error" in err_res

    with patch(
        "behavioral_playwright.integrations.consent_mode_auditor.DeepConsentModeAuditorClient.audit_website"
    ) as mock_audit:
        mock_audit.return_value = ConsentModeAuditReportDTO(
            target_url="https://royaldinebd.com",
            consent_mode_v2=ConsentModeV2DetailsDTO(
                status="FAILED",
                gcs_parameter_found="NONE (Missing Consent Signals)",
                gcd_parameter_found=None,
                ad_storage="NOT_SET",
                analytics_storage="NOT_SET",
                ad_user_data="NOT_SET",
                ad_personalization="NOT_SET",
                detected_cmp_banner="Custom Uncertified Banner",
                banner_interaction_simulated=False,
                defect_diagnosis=(
                    "Site has a visual cookie banner, but it does NOT send Consent Mode v2 signals "
                    "to GTM and Google Ads tags."
                ),
            ),
            business_loss_estimate="Estimated 30-40% retargeting audience drop on Google Ads.",
            recommended_fix=(
                "Deploy GTM Consent Mode v2 template with default denied states and update trigger "
                "on consent_update."
            ),
        )

        res = await dispatcher.execute_tool("audit_consent_mode", {"url": "https://royaldinebd.com"})
        assert res["status"] == "success"
        assert res["report"]["target_url"] == "https://royaldinebd.com"
        assert res["report"]["consent_mode_v2"]["status"] == "FAILED"
