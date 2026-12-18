"""CLI for discovering advanced technical YouTube videos without beginner fluff.

Usage:
    python scripts/find_youtube_videos.py
    python scripts/find_youtube_videos.py --topic "GHL Voice Agents" --min-minutes 8 --top 30
    python scripts/find_youtube_videos.py --query "GoHighLevel API v2 OAuth" --query "GHL custom webhook"
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import List

from behavioral_playwright.integrations.youtube import (
    GHL_VOICE_AGENT_QUERIES,
    YouTubeSearchClient,
    save_report,
)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Discover advanced technical YouTube videos with fluff/Shorts filtering."
    )
    parser.add_argument(
        "--topic",
        default="GoHighLevel (GHL) Advanced Voice Agents",
        help="Report topic title.",
    )
    parser.add_argument(
        "--query",
        action="append",
        dest="queries",
        default=[],
        help="Custom search query (repeatable). Defaults to GHL Voice Agent technical queries.",
    )
    parser.add_argument(
        "--min-minutes",
        type=int,
        default=6,
        help="Minimum video duration in minutes (default: 6).",
    )
    parser.add_argument(
        "--max-years",
        type=float,
        default=2.0,
        help="Maximum video age in years; set 0 to disable age filter (default: 2.0).",
    )
    parser.add_argument(
        "--top",
        type=int,
        default=30,
        help="Number of top-ranked videos to keep (default: 30).",
    )
    parser.add_argument(
        "--out-prefix",
        default="result/ghl_voice_agents_youtube",
        help="Output file prefix without extension (default: result/ghl_voice_agents_youtube).",
    )
    return parser.parse_args()


async def main() -> int:
    args = parse_args()
    queries: List[str] = args.queries if args.queries else list(GHL_VOICE_AGENT_QUERIES)
    max_age_days = int(args.max_years * 365) if args.max_years and args.max_years > 0 else None

    client = YouTubeSearchClient()
    report = await client.discover_advanced_videos(
        topic=args.topic,
        queries=queries,
        min_duration_seconds=args.min_minutes * 60,
        max_age_days=max_age_days,
        top_n=args.top,
    )

    md_path, json_path = save_report(report, Path(args.out_prefix))

    print(f"[+] Topic: {report.topic}")
    print(f"[+] Queries: {len(report.queries_executed)} | Raw: {report.total_raw_candidates} | Filtered: {report.total_filtered_results}")
    if report.warnings:
        print(f"[!] Warnings ({len(report.warnings)}):")
        for w in report.warnings:
            print(f"    - {w}")

    print(f"\n[+] Top {len(report.videos)} Technical Videos:")
    for idx, v in enumerate(report.videos[:15], 1):
        print(
            f"  {idx:2d}. [{v.depth_score:4.1f}] ({v.duration_text or '?'} | {v.published_text or '?'}) "
            f"{v.title} — {v.channel_name}"
        )
        print(f"      {v.url}")
        if v.matched_tech_signals:
            print(f"      Signals: {', '.join(v.matched_tech_signals[:6])}")

    print(f"\n[+] Saved Markdown: {md_path}")
    print(f"[+] Saved JSON:     {json_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
