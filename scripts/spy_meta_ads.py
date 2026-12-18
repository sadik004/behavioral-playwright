"""
CLI Utility for Feature #1: Meta Ads & Landing Page Spy.
Powered by Behavioral Playwright (Level 5 Quantum Stealth).

Usage:
    python scripts/spy_meta_ads.py "Mohammadpur" --country BD --limit 10
    python scripts/spy_meta_ads.py "Leather Bags" --country BD
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

# Ensure src/ is on sys.path when running as a standalone script
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from behavioral_playwright.integrations.meta_ad_spy import MetaAdLibrarySpyClient

# Ensure UTF-8 on Windows terminal
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


async def main() -> None:
    parser = argparse.ArgumentParser(description="Meta Ads & Landing Page Spy CLI")
    parser.add_argument("query", help="Keyword or geographic area to search (e.g. 'Mohammadpur', 'Restaurant')")
    parser.add_argument("--country", default="BD", help="2-letter ISO country code (default: BD)")
    parser.add_argument("--limit", type=int, default=15, help="Maximum ad cards to inspect (default: 15)")
    parser.add_argument("--scrolls", type=int, default=3, help="Number of lazy-load scroll steps (default: 3)")
    parser.add_argument("--json", action="store_true", help="Output raw JSON format")

    args = parser.parse_args()

    print("=" * 75)
    print("  FEATURE #1: META ADS & LANDING PAGE SPY")
    print(f"  Target: '{args.query}' | Country: {args.country} | Max: {args.limit}")
    print("=" * 75)

    client = MetaAdLibrarySpyClient()
    try:
        report = await client.spy_ads(
            query=args.query,
            country=args.country,
            max_ads=args.limit,
            scroll_steps=args.scrolls,
        )

        if args.json:
            print(json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False))
            return

        print(f"\n[+] Total Ad Cards Discovered : {report.total_cards_scanned}")
        print(f"[+] Clean Website Landing Pages: {len(report.external_landing_pages)}\n")

        if not report.ads:
            print("[-] No active advertisements found for this query.")
            if report.warnings:
                print("\n[!] Warnings:")
                for w in report.warnings:
                    print(f"    * {w}")
            return

        for idx, ad in enumerate(report.ads, 1):
            print(f"[{idx:02d}] Company: {ad.company_name}")
            print(f"     ID     : {ad.ad_id} | Status: {'Active' if ad.is_active else 'Inactive'} | Running: {ad.days_running} days")
            print(f"     Type   : {ad.destination_type}")
            if ad.offer_hook:
                print(f"     Hook   : {ad.offer_hook[:120]}...")
            if ad.clean_landing_page:
                print(f"     URL    : {ad.clean_landing_page}")
            print("-" * 75)

        print("\n[+] DEDUPLICATED LANDING PAGES (Ready for Feature #2 CAPI & GTM Audit):")
        for lp in report.external_landing_pages:
            print(f"    -> {lp}")

    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(main())
