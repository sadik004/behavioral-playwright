"""
Master Pipeline Runner for AdTech & MarTech Intelligence Suite.
Runs all 5 features sequentially or individually:
  1. Meta Ads & Competitor Spy
  2. Deep CAPI & GTM Defect Auditor
  3. Google Consent Mode v2 Validator
  4. Humanized Checkout Funnel Verifier
  5. Executive Pitch & One-Click Fix Generator
"""

from __future__ import annotations

import argparse
import asyncio
from decimal import Decimal
import os
import sys

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from behavioral_playwright.integrations.meta_ad_spy import MetaAdLibrarySpyClient
from behavioral_playwright.integrations.pitch_fix_generator import DeepExecutivePitchAndFixClient

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


async def main() -> None:
    parser = argparse.ArgumentParser(description="Master AdTech Intelligence Pipeline")
    parser.add_argument("--query", help="Keyword/location to spy competitors (e.g. 'Mohammadpur', 'Real Estate')")
    parser.add_argument("--url", help="Target website URL to audit and pitch")
    parser.add_argument("--country", default="BD", help="Country code (BD, US, GB, etc.)")
    parser.add_argument("--budget", type=float, default=100000, help="Monthly ad spend budget")
    parser.add_argument("--currency", default="BDT", help="Currency code")

    args = parser.parse_args()

    print("=" * 80)
    print("  ADTECH & MARTECH 5-PILLAR CLIENT ACQUISITION SUITE")
    print("=" * 80)

    # Pillar 1: Spy
    if args.query:
        print(f"\n[>>>] Running Pillar #1: Meta Ad Spy for '{args.query}' in {args.country}...")
        spy_client = MetaAdLibrarySpyClient()
        report = await spy_client.spy_ads(query=args.query, country=args.country, max_cards=10)
        print(f"[+] Total Ads Found: {len(report.ads)}")
        print(f"[+] Clean Landing Pages Found: {len(report.clean_landing_pages)}")
        for url in report.clean_landing_pages[:5]:
            print(f"    - {url}")

        if not args.url and report.clean_landing_pages:
            args.url = report.clean_landing_pages[0]
            print(f"[*] Auto-selected target URL for audit: {args.url}")

    # Pillars 2-5: Audit and Pitch
    if args.url:
        print(f"\n[>>>] Running Pillars #2-#5: Full Audit & Pitch Generation for {args.url}...")
        pitch_client = DeepExecutivePitchAndFixClient()
        exec_report = await pitch_client.generate_executive_audit(
            target_website=args.url,
            monthly_budget=Decimal(str(args.budget)),
            currency=args.currency,
        )

        print("\n" + "=" * 80)
        print("  EXECUTIVE SUMMARY")
        print("=" * 80)
        print(f"Target URL     : {exec_report.target_website}")
        print(f"Audit Grade    : {exec_report.overall_audit_grade}")
        print(f"Monthly Bleed  : {exec_report.financial_bleed.currency} {exec_report.financial_bleed.estimated_monthly_waste:,.2f} ({exec_report.financial_bleed.waste_percentage:.1f}%)")
        print("\nReady-to-Send Outreach:")
        print(f"Email Subject  : {exec_report.client_closing_pitches.email_subject}")
        print("\nWhatsApp Pitch (Bangla):")
        print(exec_report.client_closing_pitches.whatsapp_bangla)
    elif not args.query:
        print("[!] Please provide --query (to spy ads) or --url (to audit a specific store).")


if __name__ == "__main__":
    asyncio.run(main())

