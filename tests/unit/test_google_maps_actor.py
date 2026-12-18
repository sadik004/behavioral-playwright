"""Offline unit tests for GoogleMapsActor XHR decoder, parser, dedup, and enrichment."""

from __future__ import annotations

import json
import pytest

from behavioral_playwright.integrations.google_maps import (
    compute_canonical_id,
    decode_tbm_map,
    detect_tech_stack,
    extract_cid_from_ftid,
    extract_emails_from_html,
    is_aggregator_domain,
    normalize_domain,
    parse_tbm_map_places,
)


def _build_mock_tbm_payload() -> list:
    place = [None] * 204
    place[78] = "ChIJ1234567890"
    place[10] = "0x8644b4eb0b01986f:0x6b241d4769ed491e"
    place[11] = "Austin GHL Dental"
    place[13] = ["Dentist", "Cosmetic dentist"]
    place[4] = [None, None, None, None, None, None, None, 4.9, 943]
    place[7] = ["https://austinghldental.com"]
    place[178] = [["+1 512-555-0199"]]
    place[39] = "1700 S 1st St, Austin, TX 78704"
    place[9] = [None, None, 30.2482229, -97.7559705]
    place[203] = [[["Monday", ["9 AM–5 PM"]]]]

    row = [None] * 15
    row[14] = place
    return [["dentist in austin tx", [None, row]]]


def test_decode_tbm_map_handles_anti_xssi_and_outer_d() -> None:
    inner = _build_mock_tbm_payload()
    wrapped = json.dumps({"d": ")]}'\n" + json.dumps(inner)})
    raw = ")]}'\n" + wrapped + '/*""*/'
    decoded = decode_tbm_map(raw)
    assert isinstance(decoded, list)
    assert decoded[0][0] == "dentist in austin tx"


def test_parse_tbm_map_places_extracts_all_fields() -> None:
    payload = _build_mock_tbm_payload()
    places = parse_tbm_map_places(payload)
    assert len(places) == 1
    pl = places[0]
    assert pl.canonical_id == "ChIJ1234567890"
    assert pl.place_id == "ChIJ1234567890"
    assert pl.cid == str(0x6B241D4769ED491E)
    assert pl.name == "Austin GHL Dental"
    assert pl.rating == 4.9
    assert pl.review_count == 943
    assert pl.website == "https://austinghldental.com"
    assert pl.phone == "+1 512-555-0199"
    assert pl.lat == pytest.approx(30.2482229)


def test_canonical_id_priority_and_cid_conversion() -> None:
    assert extract_cid_from_ftid("0x1:0x10") == "16"
    assert compute_canonical_id("ChIJabc", "16", "Test", 30.0, -97.0) == "ChIJabc"
    assert compute_canonical_id(None, "16", "Test", 30.0, -97.0) == "cid:16"
    geo = compute_canonical_id(None, None, "Test Clinic", 30.12345, -97.54321)
    assert geo.startswith("geo:")
    assert len(geo) == 20


def test_email_and_tech_stack_detection_filters_noise() -> None:
    html = """
    <html><head>
    <script src="https://widgets.leadconnectorhq.com/loader.js"></script>
    <link rel="stylesheet" href="/wp-content/themes/dental/style.css">
    </head><body>
    <img src="hero@2x.png">
    <a href="mailto:hello@austinghldental.com">Email</a>
    <span>noreply@austinghldental.com errors@sentry.io</span>
    <chat-widget location-id="abc123"></chat-widget>
    </body></html>
    """
    emails = extract_emails_from_html(html, "austinghldental.com")
    assert emails == ["hello@austinghldental.com"]

    stack = detect_tech_stack(html, {"x-powered-by": "PHP"})
    names = {s.name for s in stack}
    assert "GoHighLevel" in names
    assert "WordPress" in names


def test_aggregator_domain_filter() -> None:
    assert normalize_domain("https://www.facebook.com/mybiz") == "facebook.com"
    assert is_aggregator_domain("facebook.com") is True
    assert is_aggregator_domain("austinghldental.com") is False
