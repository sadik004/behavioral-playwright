"""Unit tests for YouTube Advanced Technical Video Finder."""

from __future__ import annotations

import json

import pytest

from behavioral_playwright.integrations.youtube import (
    YouTubeVideoResult,
    extract_videos_from_initial_data,
    extract_yt_initial_data,
    parse_duration_to_seconds,
    parse_published_age_days,
    parse_views_count,
    score_and_filter_videos,
)


def test_parse_duration_to_seconds() -> None:
    assert parse_duration_to_seconds("12:34") == 754
    assert parse_duration_to_seconds("1:02:03") == 3723
    assert parse_duration_to_seconds("SHORTS") is None
    assert parse_duration_to_seconds("LIVE") is None
    assert parse_duration_to_seconds(None) is None


def test_parse_views_count() -> None:
    assert parse_views_count("1.2K views") == 1200
    assert parse_views_count("34,567 views") == 34567
    assert parse_views_count("1.5M views") == 1_500_000
    assert parse_views_count("No views") == 0
    assert parse_views_count(None) is None


def test_parse_published_age_days() -> None:
    assert parse_published_age_days("2 days ago") == 2
    assert parse_published_age_days("Streamed 3 months ago") == 90
    assert parse_published_age_days("1 year ago") == 365
    assert parse_published_age_days(None) is None


def test_extract_yt_initial_data_and_videos() -> None:
    payload = {
        "contents": {
            "twoColumnSearchResultsRenderer": {
                "primaryContents": {
                    "sectionListRenderer": {
                        "contents": [
                            {
                                "itemSectionRenderer": {
                                    "contents": [
                                        {
                                            "videoRenderer": {
                                                "videoId": "abc123xyz",
                                                "title": {
                                                    "runs": [
                                                        {
                                                            "text": "GoHighLevel Voice AI Custom Actions & Webhook Tutorial"
                                                        }
                                                    ]
                                                },
                                                "ownerText": {
                                                    "runs": [
                                                        {
                                                            "text": "Tech Agency Lab",
                                                            "navigationEndpoint": {
                                                                "browseEndpoint": {
                                                                    "canonicalBaseUrl": "/@techagencylab"
                                                                }
                                                            },
                                                        }
                                                    ]
                                                },
                                                "lengthText": {"simpleText": "18:45"},
                                                "viewCountText": {"simpleText": "2.4K views"},
                                                "publishedTimeText": {"simpleText": "4 months ago"},
                                                "detailedMetadataSnippets": [
                                                    {
                                                        "snippetText": {
                                                            "runs": [
                                                                {
                                                                    "text": "Deep dive into GHL Voice AI custom webhook, JSON payload, and calendar booking."
                                                                }
                                                            ]
                                                        }
                                                    }
                                                ],
                                            }
                                        },
                                        {
                                            "videoRenderer": {
                                                "videoId": "short999",
                                                "title": {"runs": [{"text": "GHL Voice AI Quick Tip"}]},
                                                "ownerText": {"runs": [{"text": "Short Creator"}]},
                                                "lengthText": {"simpleText": "0:45"},
                                                "viewCountText": {"simpleText": "50K views"},
                                                "publishedTimeText": {"simpleText": "1 month ago"},
                                            }
                                        },
                                    ]
                                }
                            }
                        ]
                    }
                }
            }
        }
    }
    html = f"<html><script>var ytInitialData = {json.dumps(payload)};</script></html>"
    extracted = extract_yt_initial_data(html)
    videos = extract_videos_from_initial_data(extracted, query="GoHighLevel Voice AI webhook")

    assert len(videos) == 2
    assert videos[0].video_id == "abc123xyz"
    assert videos[0].duration_seconds == 1125
    assert videos[0].channel_url == "https://www.youtube.com/@techagencylab"
    assert videos[0].is_short is False
    assert videos[1].video_id == "short999"
    assert videos[1].is_short is True


def test_extract_yt_initial_data_missing_raises() -> None:
    with pytest.raises(ValueError):
        extract_yt_initial_data("<html><body>No payload</body></html>")


def test_score_and_filter_videos_ranks_tech_and_removes_fluff() -> None:
    candidates = [
        YouTubeVideoResult(
            video_id="v_tech",
            title="GoHighLevel Voice AI Custom Action Webhook + API Integration",
            url="https://www.youtube.com/watch?v=v_tech",
            channel_name="Builder",
            duration_text="22:10",
            duration_seconds=1330,
            published_text="2 months ago",
            published_age_days=60,
            description_snippet="Configure custom webhook, JSON, and appointment booking.",
            matched_queries=["q1"],
        ),
        YouTubeVideoResult(
            video_id="v_tech",
            title="GoHighLevel Voice AI Custom Action Webhook + API Integration",
            url="https://www.youtube.com/watch?v=v_tech",
            channel_name="Builder",
            duration_text="22:10",
            duration_seconds=1330,
            published_text="2 months ago",
            published_age_days=60,
            description_snippet="Configure custom webhook, JSON, and appointment booking.",
            matched_queries=["q2"],
        ),
        YouTubeVideoResult(
            video_id="v_fluff",
            title="GoHighLevel Voice AI for Beginners - Make Money SMMA $10k/month",
            url="https://www.youtube.com/watch?v=v_fluff",
            channel_name="Hype",
            duration_text="14:00",
            duration_seconds=840,
            published_text="1 month ago",
            published_age_days=30,
            description_snippet="No experience needed for beginners.",
            matched_queries=["q1"],
        ),
        YouTubeVideoResult(
            video_id="v_short",
            title="GHL Voice AI API",
            url="https://www.youtube.com/watch?v=v_short",
            duration_text="0:55",
            duration_seconds=55,
            is_short=True,
            matched_queries=["q1"],
        ),
        YouTubeVideoResult(
            video_id="v_old",
            title="GoHighLevel Voice AI API Setup",
            url="https://www.youtube.com/watch?v=v_old",
            duration_text="15:00",
            duration_seconds=900,
            published_text="3 years ago",
            published_age_days=1095,
            matched_queries=["q1"],
        ),
    ]

    ranked = score_and_filter_videos(candidates, min_duration_seconds=360, max_age_days=730)
    assert len(ranked) == 1
    assert ranked[0].video_id == "v_tech"
    assert ranked[0].matched_queries == ["q1", "q2"]
    assert "webhook" in ranked[0].matched_tech_signals
    assert ranked[0].depth_score > 10.0
