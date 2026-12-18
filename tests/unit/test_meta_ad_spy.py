"""
Unit & Integration Test Suite for Feature #1: Meta Ads & Landing Page Spy.
Tests URL generation, redirect unquoting, ad lifecycle calculations,
O(1) deduplication, and MCP tool execution.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import date
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from behavioral_playwright.integrations.meta_ad_spy import (
    MetaAdLibrarySpyClient,
    build_ad_library_url,
    calculate_days_running,
    unpack_facebook_redirect,
)
from behavioral_playwright.mcp.tools import McpToolDispatcher
from behavioral_playwright.models.meta_ad_spy_dtos import MetaAdSpyReportDTO


def test_build_ad_library_url_validation():
    # Empty query must raise ValueError
    with pytest.raises(ValueError, match="cannot be empty"):
        build_ad_library_url("")

    with pytest.raises(ValueError, match="cannot be empty"):
        build_ad_library_url("   ")

    # Proper normalization and query encoding
    url = build_ad_library_url("Mohammadpur Dhaka", country="bd")
    assert "country=BD" in url
    assert "q=Mohammadpur%20Dhaka" in url
    assert "active_status=all" in url

    # Custom country
    us_url = build_ad_library_url("Leather Jacket", country="us")
    assert "country=US" in us_url
    assert "q=Leather%20Jacket" in us_url


def test_unpack_facebook_redirect_standard():
    raw_l_php = (
        "https://l.facebook.com/l.php?"
        "u=https%3A%2F%2Fartisanleatherbd.com%2Fcollections%2Fbags%3Fcollection%3Dwinter%26fbclid%3DIwAR12345"
        "&h=AT1xyz987"
    )
    clean_url, dest_type = unpack_facebook_redirect(raw_l_php)

    assert dest_type == "WEBSITE"
    # fbclid and h must be stripped, while business param 'collection=winter' is preserved
    assert "fbclid" not in clean_url
    assert "h=" not in clean_url
    assert clean_url == "https://artisanleatherbd.com/collections/bags?collection=winter"


def test_unpack_facebook_redirect_classifications():
    # WhatsApp
    wa_url, wa_type = unpack_facebook_redirect("https://l.facebook.com/l.php?u=https%3A%2F%2Fwa.me%2F8801700000000&h=abc")
    assert wa_type == "WHATSAPP"
    assert "wa.me" in wa_url

    # Messenger
    msg_url, msg_type = unpack_facebook_redirect("https://m.me/mybrandpage?fbclid=abc")
    assert msg_type == "MESSENGER"
    assert "m.me/mybrandpage" in msg_url

    # Social Page
    fb_url, fb_type = unpack_facebook_redirect("https://www.facebook.com/mybrand")
    assert fb_type == "SOCIAL"

    # None / Empty
    empty_url, empty_type = unpack_facebook_redirect("")
    assert empty_url is None
    assert empty_type == "NONE"


def test_calculate_days_running_accuracy():
    fixed_today = date(2026, 11, 8)

    # 14 days prior
    assert calculate_days_running("Started running on 25 Oct 2026", reference_date=fixed_today) == 14
    assert calculate_days_running("Oct 25, 2026", reference_date=fixed_today) == 14
    assert calculate_days_running("25 Oct 2026", reference_date=fixed_today) == 14

    # 7 days prior
    assert calculate_days_running("2026-11-01", reference_date=fixed_today) == 7

    # Today
    assert calculate_days_running("2026-11-08", reference_date=fixed_today) == 0

    # Future date (must clamp to 0)
    assert calculate_days_running("2026-11-20", reference_date=fixed_today) == 0

    # Empty / Unparseable
    assert calculate_days_running("", reference_date=fixed_today) == 0
    assert calculate_days_running("Unknown Date", reference_date=fixed_today) == 0


@pytest.mark.asyncio
async def test_meta_ad_spy_client_mock_browser():
    mock_pool = MagicMock()
    mock_page = AsyncMock()

    # Mock evaluate to return cards with duplicate ad_ids and varying links
    mock_page.evaluate.return_value = [
        {
            "ad_id": "1001",
            "company_name": "Artisan Leather BD",
            "started_running_on": "Started running on 25 Oct 2026",
            "is_active": True,
            "offer_hook": "Flat 30% Off Genuine Bags",
            "raw_outbound_url": "https://l.facebook.com/l.php?u=https%3A%2F%2Fartisanleatherbd.com%2Fbags%3Ffbclid%3D123&h=xyz",
        },
        # Duplicate of 1001 (must be deduplicated in O(1))
        {
            "ad_id": "1001",
            "company_name": "Artisan Leather BD",
            "started_running_on": "25 Oct 2026",
            "is_active": True,
            "offer_hook": "Duplicate Card",
            "raw_outbound_url": "https://artisanleatherbd.com/bags",
        },
        # WhatsApp Ad
        {
            "ad_id": "1002",
            "company_name": "Gulshan Diner",
            "started_running_on": "01 Nov 2026",
            "is_active": True,
            "offer_hook": "Order via WhatsApp",
            "raw_outbound_url": "https://wa.me/8801711111111",
        },
        # Second website ad
        {
            "ad_id": "1003",
            "company_name": "Mohammadpur Fashion",
            "started_running_on": "05 Nov 2026",
            "is_active": True,
            "offer_hook": "Winter Collection Live",
            "raw_outbound_url": "https://mohammadpurfashion.com/sale",
        },
    ]

    @asynccontextmanager
    async def _mock_get_page(allow_media=False):
        yield mock_page

    mock_pool.get_page = _mock_get_page
    mock_pool.is_initialized = True

    client = MetaAdLibrarySpyClient(pool=mock_pool)
    report = await client.spy_ads(query="Mohammadpur", country="BD", max_ads=10)

    assert isinstance(report, MetaAdSpyReportDTO)
    assert report.query == "Mohammadpur"
    assert report.country == "BD"
    # 4 raw cards scanned, 1 duplicate -> 4 scanned, 3 unique ads returned
    assert report.total_cards_scanned == 4
    assert len(report.ads) == 3

    # Check deduplication on ad_id "1001"
    ad_ids = [a.ad_id for a in report.ads]
    assert ad_ids == ["1001", "1002", "1003"]

    # Verify first ad unpacked URL and days running
    ad_1 = report.ads[0]
    assert ad_1.company_name == "Artisan Leather BD"
    assert ad_1.destination_type == "WEBSITE"
    assert ad_1.clean_landing_page == "https://artisanleatherbd.com/bags"

    # Verify WhatsApp ad
    ad_2 = report.ads[1]
    assert ad_2.destination_type == "WHATSAPP"

    # Verify external landing pages list (only websites, deduplicated)
    assert len(report.external_landing_pages) == 2
    assert "https://artisanleatherbd.com/bags" in report.external_landing_pages
    assert "https://mohammadpurfashion.com/sale" in report.external_landing_pages


@pytest.mark.asyncio
async def test_meta_ad_spy_warnings_audit_trail_on_timeout():
    mock_pool = MagicMock()
    mock_page = AsyncMock()
    mock_page.wait_for_load_state.side_effect = TimeoutError("networkidle timed out after 3000ms")
    mock_page.evaluate.return_value = []

    @asynccontextmanager
    async def _mock_get_page(allow_media=False):
        yield mock_page

    mock_pool.get_page = _mock_get_page
    mock_pool.is_initialized = True

    client = MetaAdLibrarySpyClient(pool=mock_pool)
    report = await client.spy_ads(query="Dhaka", country="BD", scroll_steps=2)

    assert len(report.warnings) == 2
    assert "Scroll step 1 networkidle timeout" in report.warnings[0]


@pytest.mark.asyncio
async def test_mcp_dispatcher_meta_spy_tool():
    dispatcher = McpToolDispatcher()

    # Test error handling when query is missing
    err_res = await dispatcher.execute_tool("meta_spy_ads", {})
    assert "error" in err_res
    assert "Missing required argument 'query'" in err_res["error"]

    # Mock MetaAdLibrarySpyClient.spy_ads
    with patch("behavioral_playwright.integrations.meta_ad_spy.MetaAdLibrarySpyClient.spy_ads") as mock_spy:
        mock_report = MetaAdSpyReportDTO(
            query="Mohammadpur",
            country="BD",
            library_search_url="https://facebook.com/ads/library/?q=Mohammadpur",
            total_cards_scanned=1,
            ads=[],
            external_landing_pages=["https://example.com"],
            warnings=[],
        )
        mock_spy.return_value = mock_report

        res = await dispatcher.execute_tool("meta_spy_ads", {
            "query": "Mohammadpur",
            "country": "BD",
            "max_ads": 5,
        })

        assert res["status"] == "success"
        assert "report" in res
        assert res["report"]["query"] == "Mohammadpur"
        assert res["report"]["external_landing_pages"] == ["https://example.com"]

