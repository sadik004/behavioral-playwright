"""YouTube Advanced Technical Video Finder (no-browser ytInitialData scraper).

Discovers deep technical tutorials (e.g., GoHighLevel Voice Agents, API v2,
webhooks, custom actions) by fanning out targeted queries, filtering out
beginner/clickbait fluff and Shorts, and ranking by technical depth signals.
"""

from __future__ import annotations

import asyncio
import json
import random
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import quote_plus

from pydantic import BaseModel, Field

from behavioral_playwright.config.settings import RetryConfig
from behavioral_playwright.logging import get_logger
from behavioral_playwright.providers.network import CurlCffiProvider
from behavioral_playwright.resilience.idempotency import OperationType
from behavioral_playwright.resilience.retry import RetryPolicy

logger = get_logger("integrations.youtube")

YOUTUBE_SEARCH_URL = "https://www.youtube.com/results"

DEFAULT_TECH_SIGNALS: Tuple[str, ...] = (
    "api",
    "webhook",
    "webhooks",
    "custom action",
    "custom actions",
    "custom code",
    "function calling",
    "tool call",
    "knowledge base",
    "rag",
    "mcp",
    "vapi",
    "retell",
    "elevenlabs",
    "twilio",
    "sip",
    "n8n",
    "make.com",
    "json",
    "oauth",
    "prompt",
    "latency",
    "inbound",
    "outbound",
    "workflow",
    "workflows",
    "calendar",
    "booking",
    "transfer",
    "conversation ai",
    "voice ai",
    "voice agent",
    "voice agents",
    "custom value",
    "custom values",
    "custom field",
    "snapshot",
    "saas",
    "architecture",
    "integration",
)

DEFAULT_NOISE_SIGNALS: Tuple[str, ...] = (
    "for beginners",
    "beginner",
    "make money",
    "10k/month",
    "$10k",
    "smma",
    "get rich",
    "passive income",
    "side hustle",
    "free course for beginners",
    "no experience",
    "dropshipping",
    "affiliate",
)

GHL_VOICE_AGENT_QUERIES: Tuple[str, ...] = (
    "GoHighLevel Voice AI advanced setup",
    "GoHighLevel Voice Agent custom actions webhook",
    "GoHighLevel Voice AI API integration",
    "GHL Voice AI knowledge base prompt engineering",
    "GoHighLevel Voice Agent appointment booking workflow",
    "GoHighLevel Voice AI outbound calls",
    "GoHighLevel Vapi Retell integration webhook",
    "GoHighLevel Voice AI call transfer custom values",
    "GoHighLevel Voice AI n8n make.com",
    "GoHighLevel Voice AI MCP server",
    "GoHighLevel Conversation AI Voice AI advanced",
    "GHL Voice Agent latency troubleshooting Twilio",
)


class YouTubeVideoResult(BaseModel):
    """Validated metadata and technical relevance score for a YouTube video."""

    video_id: str
    title: str
    url: str
    channel_name: str = ""
    channel_url: Optional[str] = None
    duration_text: Optional[str] = None
    duration_seconds: Optional[int] = None
    views_text: Optional[str] = None
    views_count: Optional[int] = None
    published_text: Optional[str] = None
    published_age_days: Optional[int] = None
    description_snippet: str = ""
    matched_queries: List[str] = Field(default_factory=list)
    matched_tech_signals: List[str] = Field(default_factory=list)
    matched_noise_signals: List[str] = Field(default_factory=list)
    depth_score: float = 0.0
    is_short: bool = False


class YouTubeSearchReport(BaseModel):
    """Aggregated, ranked YouTube technical search report."""

    topic: str
    generated_at: str
    queries_executed: List[str] = Field(default_factory=list)
    total_raw_candidates: int = 0
    total_filtered_results: int = 0
    warnings: List[str] = Field(default_factory=list)
    videos: List[YouTubeVideoResult] = Field(default_factory=list)


def _extract_runs_text(obj: Any) -> str:
    """Safely extracts plain text from YouTube simpleText or runs structures."""
    if not isinstance(obj, dict):
        return ""
    if "simpleText" in obj and isinstance(obj["simpleText"], str):
        return obj["simpleText"].strip()
    runs = obj.get("runs")
    if isinstance(runs, list):
        return "".join(
            part.get("text", "") for part in runs if isinstance(part, dict)
        ).strip()
    return ""


def parse_duration_to_seconds(text: Optional[str]) -> Optional[int]:
    """Parses 'MM:SS' or 'HH:MM:SS' into total seconds; returns None if unparseable."""
    if not text:
        return None
    cleaned = text.strip().upper()
    if cleaned in {"SHORTS", "LIVE", "PREMIERE", "UPCOMING"}:
        return None
    parts = cleaned.split(":")
    if not (2 <= len(parts) <= 3):
        return None
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return None
    if len(nums) == 2:
        return nums[0] * 60 + nums[1]
    return nums[0] * 3600 + nums[1] * 60 + nums[2]


def parse_views_count(text: Optional[str]) -> Optional[int]:
    """Parses '1.2K views', '34,567 views', '1.5M views' into an integer."""
    if not text:
        return None
    lowered = text.lower().strip()
    if "no views" in lowered:
        return 0
    match = re.search(r"([\d,.]+)\s*([kmb])?", lowered)
    if not match:
        return None
    num_str = match.group(1).replace(",", "")
    suffix = match.group(2)
    try:
        val = float(num_str)
    except ValueError:
        return None
    multipliers = {"k": 1_000, "m": 1_000_000, "b": 1_000_000_000}
    if suffix in multipliers:
        val *= multipliers[suffix]
    return int(val)


def parse_published_age_days(text: Optional[str]) -> Optional[int]:
    """Approximates age in days from strings like 'Streamed 3 months ago'."""
    if not text:
        return None
    lowered = text.lower().strip()
    match = re.search(r"(\d+)\s+(second|minute|hour|day|week|month|year)s?\s+ago", lowered)
    if not match:
        return None
    qty = int(match.group(1))
    unit = match.group(2)
    unit_days = {
        "second": 0,
        "minute": 0,
        "hour": 0,
        "day": 1,
        "week": 7,
        "month": 30,
        "year": 365,
    }
    return qty * unit_days[unit]


def extract_yt_initial_data(html: str) -> Dict[str, Any]:
    """Extracts ytInitialData JSON object from YouTube HTML without fragile regexes."""
    markers = (
        "var ytInitialData = ",
        'window["ytInitialData"] = ',
        "ytInitialData = ",
    )
    decoder = json.JSONDecoder()
    for marker in markers:
        idx = html.find(marker)
        if idx == -1:
            continue
        start = html.find("{", idx + len(marker))
        if start == -1:
            continue
        data, _ = decoder.raw_decode(html, start)
        if isinstance(data, dict):
            return data
    raise ValueError("ytInitialData JSON payload not found in HTML response")


def _walk_video_renderers(node: Any) -> Iterable[Dict[str, Any]]:
    """Iteratively yields all videoRenderer dicts in ytInitialData in document order."""
    stack: List[Any] = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            if "videoRenderer" in current and isinstance(current["videoRenderer"], dict):
                yield current["videoRenderer"]
            else:
                stack.extend(reversed(list(current.values())))
        elif isinstance(current, list):
            stack.extend(reversed(current))


def extract_videos_from_initial_data(
    data: Dict[str, Any],
    query: str,
) -> List[YouTubeVideoResult]:
    """Parses videoRenderer nodes from ytInitialData into validated Pydantic models."""
    results: List[YouTubeVideoResult] = []
    seen_ids: set[str] = set()

    for vr in _walk_video_renderers(data):
        video_id = vr.get("videoId")
        if not isinstance(video_id, str) or not video_id or video_id in seen_ids:
            continue
        seen_ids.add(video_id)

        title = _extract_runs_text(vr.get("title"))
        if not title:
            continue

        channel_name = _extract_runs_text(vr.get("ownerText")) or _extract_runs_text(
            vr.get("longBylineText")
        )
        channel_url: Optional[str] = None
        owner_runs = vr.get("ownerText", {}).get("runs")
        if isinstance(owner_runs, list) and owner_runs:
            nav = owner_runs[0].get("navigationEndpoint", {})
            canonical = nav.get("browseEndpoint", {}).get("canonicalBaseUrl")
            if isinstance(canonical, str) and canonical:
                channel_url = f"https://www.youtube.com{canonical}"

        duration_text = _extract_runs_text(vr.get("lengthText")) or None
        duration_seconds = parse_duration_to_seconds(duration_text)

        # Check navigation endpoint for /shorts/
        web_url = (
            vr.get("navigationEndpoint", {})
            .get("commandMetadata", {})
            .get("webCommandMetadata", {})
            .get("url", "")
        )
        is_short = (
            "/shorts/" in str(web_url)
            or (duration_text or "").strip().upper() == "SHORTS"
            or (duration_seconds is not None and duration_seconds <= 60)
        )

        views_text = _extract_runs_text(vr.get("viewCountText")) or None
        views_count = parse_views_count(views_text)
        published_text = _extract_runs_text(vr.get("publishedTimeText")) or None
        published_age_days = parse_published_age_days(published_text)

        desc_parts: List[str] = []
        snippets = vr.get("detailedMetadataSnippets")
        if isinstance(snippets, list):
            for snip in snippets:
                if isinstance(snip, dict):
                    txt = _extract_runs_text(snip.get("snippetText"))
                    if txt:
                        desc_parts.append(txt)
        if not desc_parts:
            fallback_desc = _extract_runs_text(vr.get("descriptionSnippet"))
            if fallback_desc:
                desc_parts.append(fallback_desc)

        results.append(
            YouTubeVideoResult(
                video_id=video_id,
                title=title,
                url=f"https://www.youtube.com/watch?v={video_id}",
                channel_name=channel_name,
                channel_url=channel_url,
                duration_text=duration_text,
                duration_seconds=duration_seconds,
                views_text=views_text,
                views_count=views_count,
                published_text=published_text,
                published_age_days=published_age_days,
                description_snippet=" ".join(desc_parts),
                matched_queries=[query],
                is_short=is_short,
            )
        )

    return results


def _match_signals(haystack_lower: str, signals: Sequence[str]) -> List[str]:
    """Matches signal phrases using word boundaries for short tokens."""
    matched: List[str] = []
    for sig in signals:
        s = sig.lower().strip()
        if not s:
            continue
        if len(s) <= 4 and s.isalpha():
            if re.search(rf"\b{re.escape(s)}\b", haystack_lower):
                matched.append(sig)
        elif s in haystack_lower:
            matched.append(sig)
    return matched


def score_and_filter_videos(
    candidates: Sequence[YouTubeVideoResult],
    *,
    min_duration_seconds: int = 360,
    max_age_days: Optional[int] = 730,
    tech_signals: Sequence[str] = DEFAULT_TECH_SIGNALS,
    noise_signals: Sequence[str] = DEFAULT_NOISE_SIGNALS,
    required_context_terms: Sequence[str] = ("gohighlevel", "ghl", "highlevel", "high level"),
    exclude_noise_dominant: bool = True,
) -> List[YouTubeVideoResult]:
    """Deduplicates, filters fluff/Shorts/stale videos, and ranks by technical depth."""
    by_id: Dict[str, YouTubeVideoResult] = {}
    for item in candidates:
        existing = by_id.get(item.video_id)
        if existing is None:
            by_id[item.video_id] = item.model_copy(deep=True)
        else:
            for q in item.matched_queries:
                if q not in existing.matched_queries:
                    existing.matched_queries.append(q)
            if len(item.description_snippet) > len(existing.description_snippet):
                existing.description_snippet = item.description_snippet

    scored: List[YouTubeVideoResult] = []
    for video in by_id.values():
        if video.is_short:
            continue
        if video.duration_seconds is not None and video.duration_seconds < min_duration_seconds:
            continue
        if (
            max_age_days is not None
            and video.published_age_days is not None
            and video.published_age_days > max_age_days
        ):
            continue

        haystack = f"{video.title} {video.description_snippet}".lower()
        if required_context_terms and not any(t.lower() in haystack for t in required_context_terms):
            continue

        tech_hits = _match_signals(haystack, tech_signals)
        noise_hits = _match_signals(haystack, noise_signals)

        if exclude_noise_dominant and len(noise_hits) >= 2 and len(tech_hits) <= len(noise_hits):
            continue

        # Depth score: technical signals + multi-query consensus + duration bonus - noise penalty
        score = len(tech_hits) * 3.0 + (len(video.matched_queries) - 1) * 4.0
        if video.duration_seconds is not None:
            # Reward 10-45 min tutorials; slight cap so 4-hour livestreams don't auto-win
            score += min(video.duration_seconds / 600.0, 3.0)
        if video.published_age_days is not None and video.published_age_days <= 365:
            score += 2.0
        score -= len(noise_hits) * 4.0

        video.matched_tech_signals = tech_hits
        video.matched_noise_signals = noise_hits
        video.depth_score = round(score, 2)

        if tech_hits or len(video.matched_queries) >= 2:
            scored.append(video)

    scored.sort(
        key=lambda v: (
            v.depth_score,
            len(v.matched_queries),
            v.duration_seconds or 0,
        ),
        reverse=True,
    )
    return scored


class YouTubeSearchClient:
    """Resilient YouTube search client backed by CurlCffiProvider and RetryPolicy."""

    def __init__(
        self,
        network_provider: Optional[CurlCffiProvider] = None,
        retry_policy: Optional[RetryPolicy] = None,
        max_concurrency: int = 3,
    ) -> None:
        self._network = network_provider or CurlCffiProvider(fallback=True)
        self._retry = retry_policy or RetryPolicy(
            config=RetryConfig(max_attempts=3, base_delay_s=1.5, max_delay_s=12.0)
        )
        self._semaphore = asyncio.Semaphore(max_concurrency)

    async def search_query(
        self,
        query: str,
        *,
        sp_filter: Optional[str] = None,
    ) -> Tuple[List[YouTubeVideoResult], Optional[str]]:
        """Fetches and parses a single YouTube search query."""
        url = f"{YOUTUBE_SEARCH_URL}?search_query={quote_plus(query)}"
        if sp_filter:
            url = f"{url}&sp={quote_plus(sp_filter)}"

        headers = {
            "Accept-Language": "en-US,en;q=0.9",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }

        async def _do_fetch() -> Dict[str, Any]:
            resp = await self._network.fetch(url, headers=headers, timeout_s=20.0)
            status = int(resp.get("status", 0))
            if status in (429, 500, 502, 503, 504):
                raise RuntimeError(f"HTTP {status} from YouTube for query={query!r}")
            return resp

        async with self._semaphore:
            # Small polite jitter to avoid burst rate-limiting
            await asyncio.sleep(random.uniform(0.25, 0.75))
            try:
                resp = await self._retry.execute(
                    _do_fetch,
                    operation_name=f"youtube_search:{query}",
                    operation_type=OperationType.READ,
                    timeout_budget_s=45.0,
                )
            except Exception as exc:
                return [], f"Query '{query}' failed: {exc}"

        body = resp.get("body", "")
        if not isinstance(body, str) or not body:
            return [], f"Query '{query}' returned empty body"

        if "consent.youtube.com" in body and "ytInitialData" not in body:
            return [], f"Query '{query}' hit YouTube consent wall"

        try:
            initial_data = extract_yt_initial_data(body)
        except Exception as exc:
            return [], f"Query '{query}' failed ytInitialData parse: {exc}"

        videos = extract_videos_from_initial_data(initial_data, query=query)
        return videos, None

    async def discover_advanced_videos(
        self,
        topic: str,
        queries: Sequence[str],
        *,
        min_duration_seconds: int = 360,
        max_age_days: Optional[int] = 730,
        required_context_terms: Sequence[str] = ("gohighlevel", "ghl", "highlevel", "high level"),
        top_n: int = 40,
    ) -> YouTubeSearchReport:
        """Fans out multiple technical queries, deduplicates, filters, and ranks."""
        tasks = [self.search_query(q) for q in queries]
        results = await asyncio.gather(*tasks)

        all_candidates: List[YouTubeVideoResult] = []
        warnings: List[str] = []
        for videos, warn in results:
            all_candidates.extend(videos)
            if warn:
                warnings.append(warn)

        filtered = score_and_filter_videos(
            all_candidates,
            min_duration_seconds=min_duration_seconds,
            max_age_days=max_age_days,
            required_context_terms=required_context_terms,
        )

        return YouTubeSearchReport(
            topic=topic,
            generated_at=datetime.now(timezone.utc).isoformat(),
            queries_executed=list(queries),
            total_raw_candidates=len(all_candidates),
            total_filtered_results=len(filtered),
            warnings=warnings,
            videos=filtered[:top_n],
        )


def render_report_markdown(report: YouTubeSearchReport) -> str:
    """Formats a YouTubeSearchReport into a clean Markdown study list."""
    lines: List[str] = [
        f"# YouTube Advanced Video Discovery: {report.topic}",
        "",
        f"- **Generated (UTC)**: `{report.generated_at}`",
        f"- **Queries Executed**: {len(report.queries_executed)}",
        f"- **Raw Candidates**: {report.total_raw_candidates}",
        f"- **Filtered Technical Results**: {report.total_filtered_results}",
        f"- **Shown Top**: {len(report.videos)}",
        "",
    ]
    if report.warnings:
        lines.append("## Warnings")
        for w in report.warnings:
            lines.append(f"- {w}")
        lines.append("")

    lines.extend(
        [
            "## Ranked Technical Videos",
            "",
            "| # | Score | Duration | Published | Views | Channel | Title & Link | Tech Signals |",
            "|---:|---:|---:|---|---:|---|---|---|",
        ]
    )

    for idx, v in enumerate(report.videos, 1):
        safe_title = v.title.replace("|", "\\|")
        safe_channel = (v.channel_name or "-").replace("|", "\\|")
        signals = ", ".join(v.matched_tech_signals[:6]) or "-"
        dur = v.duration_text or "-"
        pub = v.published_text or "-"
        views = v.views_text or "-"
        lines.append(
            f"| {idx} | {v.depth_score:.1f} | {dur} | {pub} | {views} | {safe_channel} | [{safe_title}]({v.url}) | `{signals}` |"
        )

    lines.extend(["", "## Queries Used", ""])
    for q in report.queries_executed:
        lines.append(f"- `{q}`")

    return "\n".join(lines) + "\n"


def save_report(report: YouTubeSearchReport, out_prefix: Path) -> Tuple[Path, Path]:
    """Saves both Markdown and JSON reports under out_prefix."""
    out_prefix.parent.mkdir(parents=True, exist_ok=True)
    md_path = out_prefix.with_suffix(".md")
    json_path = out_prefix.with_suffix(".json")
    md_path.write_text(render_report_markdown(report), encoding="utf-8")
    json_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    return md_path, json_path
