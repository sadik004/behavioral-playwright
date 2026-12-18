"""
Cryptographically Locked TDD Test Suite for Feature #5: Automated Executive Pitch & One-Click Fix Generator.
DO NOT MODIFY THIS FILE. SHA-256 integrity is enforced via scripts/harness_locker.py.
"""

from __future__ import annotations

from decimal import Decimal
import json
from unittest.mock import AsyncMock, patch
import pytest

from behavioral_playwright.integrations.pitch_fix_generator import (
    DeepExecutivePitchAndFixClient,
    calculate_financial_ad_bleed,
    generate_client_pitches,
    generate_one_click_fix_bundle,
)
from behavioral_playwright.mcp.tools import McpToolDispatcher, get_mcp_tools
from behavioral_playwright.models.capi_gtm_dtos import (
    CapiGtmAuditMetricsDTO,
    CapiGtmAuditReportDTO,
)
from behavioral_playwright.models.checkout_funnel_dtos import (
    CheckoutFunnelAuditReportDTO,
    FunnelStageResultDTO,
    FunnelStagesReportDTO,
)
from behavioral_playwright.models.consent_mode_dtos import (
    ConsentModeAuditReportDTO,
    ConsentModeV2DetailsDTO,
)
from behavioral_playwright.models.pitch_fix_dtos import (
    ExecutiveAuditReportDTO,
    FinancialBleedDTO,
    OneClickFixBundleDTO,
    OutreachPitchesDTO,
)


def test_calculate_financial_ad_bleed_shajgoj_scenario() -> None:
    """Verify exact financial bleed calculation using strict Decimal(18, 4) arithmetic."""
    monthly_budget = Decimal("100000.0000")  # BDT 100,000

    # Shajgoj scenario: CAPI missing (+25%), eventID missing (+10%), Consent Mode v2 failed (+15%), ATC broken/warning (+7.5%)
    # Total bleed rate = 57.5% -> Bleed = 57,500.0000 BDT
    bleed = calculate_financial_ad_bleed(
        monthly_budget=monthly_budget,
        currency="BDT",
        server_side_capi_active=False,
        event_dedup_ready=False,
        consent_mode_status="FAILED",
        funnel_checkout_status="CRITICAL_FAILED",
        funnel_atc_status="WARNING",
    )

    assert isinstance(bleed, FinancialBleedDTO)
    assert bleed.currency == "BDT"
    assert bleed.monthly_budget == Decimal("100000.0000")
    assert bleed.waste_percentage == Decimal("57.5000")
    assert bleed.estimated_monthly_waste == Decimal("57500.0000")
    assert len(bleed.bleed_breakdown) >= 3


def test_generate_client_pitches_shajgoj_scenario() -> None:
    """Verify multi-channel pitch generation including real pixel ID, GTM ID, and exact BDT payload."""
    pitches = generate_client_pitches(
        target_website="https://shajgoj.com",
        pixel_id="2234055726665791",
        gtm_id="GTM-PRVX93Q",
        estimated_waste_str="BDT 57,500",
        waste_percentage_str="57.5%",
        payload_value_str="BDT 299.0000",
        gcd_code="13l3l3l3l1l1",
    )

    assert isinstance(pitches, OutreachPitchesDTO)
    # Email Pitch
    assert "2234055726665791" in pitches.email_subject
    assert "57.5%" in pitches.email_subject or "57,500" in pitches.email_subject
    assert "GTM-PRVX93Q" in pitches.email_body
    assert "shajgoj.com" in pitches.email_body

    # WhatsApp Bangla Pitch
    assert "2234055726665791" in pitches.whatsapp_bangla
    assert "GTM-PRVX93Q" in pitches.whatsapp_bangla
    assert "BDT 299.0000" in pitches.whatsapp_bangla
    assert "Server-Side CAPI" in pitches.whatsapp_bangla

    # LinkedIn English Pitch
    assert "shajgoj.com" in pitches.linkedin_english
    assert "2234055726665791" in pitches.linkedin_english
    assert "13l3l3l3l1l1" in pitches.linkedin_english


def test_generate_one_click_fix_bundle() -> None:
    """Verify code generation of GTM JSON container, Consent Mode v2 snippet, and Meta CAPI deduplication script."""
    bundle = generate_one_click_fix_bundle(
        pixel_id="2234055726665791",
        gtm_id="GTM-PRVX93Q",
    )

    assert isinstance(bundle, OneClickFixBundleDTO)

    # 1. Consent Mode v2 script
    assert "gtag('consent', 'default'" in bundle.consent_mode_v2_snippet
    assert "'ad_user_data': 'denied'" in bundle.consent_mode_v2_snippet
    assert "'ad_personalization': 'denied'" in bundle.consent_mode_v2_snippet

    # 2. Meta EventID deduplication script
    assert "2234055726665791" in bundle.meta_event_id_dedup_script
    assert "eventID" in bundle.meta_event_id_dedup_script
    assert "crypto.randomUUID" in bundle.meta_event_id_dedup_script or "Date.now()" in bundle.meta_event_id_dedup_script

    # 3. GTM Recipe JSON
    gtm_dict = json.loads(bundle.gtm_container_json)
    assert gtm_dict["exportFormatVersion"] == 2
    assert "GTM-PRVX93Q" in bundle.gtm_container_json


@pytest.mark.asyncio
async def test_deep_executive_pitch_client_orchestration() -> None:
    """Verify Master Orchestrator aggregating Features #2, #3, and #4 into a complete executive report."""
    mock_capi_report = CapiGtmAuditReportDTO(
        target_website="https://shajgoj.com",
        audit_results=CapiGtmAuditMetricsDTO(
            has_meta_pixel=True,
            pixel_id="2234055726665791",
            has_gtm=True,
            gtm_id="GTM-PRVX93Q",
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

    mock_consent_report = ConsentModeAuditReportDTO(
        target_url="https://shajgoj.com",
        consent_mode_v2=ConsentModeV2DetailsDTO(
            status="FAILED",
            gcs_parameter_found="NONE (Missing Consent Signals)",
            gcd_parameter_found="13l3l3l3l1l1",
            ad_storage="NOT_SET",
            analytics_storage="NOT_SET",
            ad_user_data="NOT_SET",
            ad_personalization="NOT_SET",
            detected_cmp_banner="None (No Cookie Banner Found)",
            defect_diagnosis="No Google Consent Mode v2 signals (&gcs / &gcd) or CMP banner detected on website.",
        ),
        business_loss_estimate="Estimated 30-40% retargeting audience drop on Google Ads.",
        recommended_fix="Deploy GTM Consent Mode v2 template with default denied states and update trigger on consent_update.",
    )

    mock_funnel_report = CheckoutFunnelAuditReportDTO(
        target_url="https://shajgoj.com",
        funnel_test_report=FunnelStagesReportDTO(
            view_content=FunnelStageResultDTO(status="PASSED", fired=True),
            add_to_cart=FunnelStageResultDTO(
                status="WARNING",
                fired=True,
                event_id_present=False,
                payload_value="BDT 299.0000",
                defect="Missing eventID! Browser and Server events cannot be deduplicated.",
            ),
            checkout_page=FunnelStageResultDTO(
                status="CRITICAL_FAILED",
                fired=False,
                defect="No InitiateCheckout beacon fired on checkout stage.",
            ),
        ),
        verdict="Funnel fires AddToCart without eventID deduplication; Server CAPI will cause duplicate conversion counts.",
    )

    with patch("behavioral_playwright.integrations.capi_gtm_auditor.DeepCapiGtmAuditorClient.audit_website", new_callable=AsyncMock) as m_capi, \
         patch("behavioral_playwright.integrations.consent_mode_auditor.DeepConsentModeAuditorClient.audit_website", new_callable=AsyncMock) as m_consent, \
         patch("behavioral_playwright.integrations.checkout_funnel_verifier.DeepCheckoutFunnelVerifierClient.verify_funnel", new_callable=AsyncMock) as m_funnel:

        m_capi.return_value = mock_capi_report
        m_consent.return_value = mock_consent_report
        m_funnel.return_value = mock_funnel_report

        client = DeepExecutivePitchAndFixClient()
        report = await client.generate_executive_audit(
            target_website="https://shajgoj.com",
            monthly_budget=Decimal("100000.0000"),
            currency="BDT",
        )

        assert isinstance(report, ExecutiveAuditReportDTO)
        assert report.target_website == "https://shajgoj.com"
        assert report.overall_audit_grade in ("D (CRITICAL REVENUE BLEED)", "F (TOTAL TRACKING COLLAPSE)")
        assert report.financial_bleed.estimated_monthly_waste > Decimal("0.0000")
        assert "2234055726665791" in report.client_closing_pitches.email_subject
        assert "2234055726665791" in report.one_click_fix_bundle.meta_event_id_dedup_script


@pytest.mark.asyncio
async def test_mcp_dispatcher_generate_executive_pitch_tool() -> None:
    """Verify MCP registration and tool execution for generate_executive_pitch."""
    tools = get_mcp_tools()
    tool_names = [t["name"] for t in tools]
    assert "generate_executive_pitch" in tool_names

    dispatcher = McpToolDispatcher()
    err_res = await dispatcher.execute_tool("generate_executive_pitch", {})
    assert "error" in err_res

    with patch("behavioral_playwright.integrations.pitch_fix_generator.DeepExecutivePitchAndFixClient.generate_executive_audit") as mock_audit:
        mock_audit.return_value = ExecutiveAuditReportDTO(
            target_website="https://shajgoj.com",
            overall_audit_grade="D (CRITICAL REVENUE BLEED)",
            financial_bleed=FinancialBleedDTO(
                currency="BDT",
                monthly_budget=Decimal("100000.0000"),
                waste_percentage=Decimal("57.5000"),
                estimated_monthly_waste=Decimal("57500.0000"),
                bleed_breakdown=["Missing Server CAPI: 25%"],
            ),
            client_closing_pitches=OutreachPitchesDTO(
                email_subject="Test Pitch",
                email_body="Body",
                whatsapp_bangla="WA",
                linkedin_english="LI",
            ),
            one_click_fix_bundle=OneClickFixBundleDTO(
                consent_mode_v2_snippet="<script></script>",
                meta_event_id_dedup_script="<script></script>",
                gtm_container_json="{}",
            ),
        )

        res = await dispatcher.execute_tool("generate_executive_pitch", {"url": "https://shajgoj.com", "monthly_budget": 100000})
        assert res["status"] == "success"
        assert res["report"]["target_website"] == "https://shajgoj.com"
        assert res["report"]["overall_audit_grade"] == "D (CRITICAL REVENUE BLEED)"
