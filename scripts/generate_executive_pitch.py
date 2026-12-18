"""
CLI Utility for Feature #5: Automated Executive Pitch & One-Click Fix Generator.
Combines CAPI, Consent Mode v2, and Funnel Verification into an executive deliverable.

Usage:
    python scripts/generate_executive_pitch.py https://shajgoj.com --monthly-budget 100000 --currency BDT
    python scripts/generate_executive_pitch.py https://example.com --monthly-budget 5000 --currency USD
"""

from __future__ import annotations

import argparse
import asyncio
from decimal import Decimal
import json
import os
import sys

# Ensure src/ is on sys.path
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from behavioral_playwright.integrations.pitch_fix_generator import DeepExecutivePitchAndFixClient

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


async def main() -> None:
    parser = argparse.ArgumentParser(description="Executive Pitch & One-Click Fix Generator CLI")
    parser.add_argument("url", help="Target website or e-commerce store URL to audit")
    parser.add_argument("--monthly-budget", type=float, default=100000, help="Monthly ad spend budget (default: 100,000)")
    parser.add_argument("--currency", default="BDT", help="Currency symbol/code (default: BDT)")
    parser.add_argument("--json", action="store_true", help="Output raw JSON format")

    args = parser.parse_args()

    print("=" * 80)
    print("  FEATURE #5: EXECUTIVE AUDIT PITCH & ONE-CLICK FIX GENERATOR")
    print(f"  Target: {args.url}")
    print(f"  Estimated Spend: {args.currency} {args.monthly_budget:,.2f} / month")
    print("=" * 80)

    client = DeepExecutivePitchAndFixClient()
    budget = Decimal(str(args.monthly_budget))

    try:
        report = await client.generate_executive_audit(
            target_website=args.url,
            monthly_budget=budget,
            currency=args.currency,
        )

        if args.json:
            print(json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False))
            return

        print("\n" + "=" * 80)
        print("  1. FINANCIAL BLEED & AUDIT GRADE")
        print("=" * 80)
        print(f"[*] Overall Grade   : {report.overall_audit_grade}")
        print(f"[*] Ad Spend Waste  : {report.financial_bleed.waste_percentage:.1f}%")
        print(f"[*] Monthly Bleed   : {report.financial_bleed.currency} {report.financial_bleed.estimated_monthly_waste:,.2f}")
        print(f"[*] Bleed Reasons   :")
        for r in report.financial_bleed.bleed_breakdown:
            print(f"    - {r}")

        print("\n" + "=" * 80)
        print("  2. MULTI-CHANNEL CLIENT CLOSING PITCHES")
        print("=" * 80)
        print("\n[A] EMAIL PITCH:")
        print(f"Subject: {report.client_closing_pitches.email_subject}")
        print("-" * 50)
        print(report.client_closing_pitches.email_body)

        print("\n[B] WHATSAPP CLOSING PITCH (BANGLA):")
        print("-" * 50)
        print(report.client_closing_pitches.whatsapp_bangla)

        print("\n[C] LINKEDIN FOUNDER/CMO DM (ENGLISH):")
        print("-" * 50)
        print(report.client_closing_pitches.linkedin_english)

        print("\n" + "=" * 80)
        print("  3. ONE-CLICK TURNKEY FIX BUNDLE")
        print("=" * 80)
        print("\n[A] Google Consent Mode v2 Default Head Script:")
        print(report.one_click_fix_bundle.consent_mode_v2_snippet)
        print("\n[B] Meta Pixel EventID Deduplication Helper:")
        print(report.one_click_fix_bundle.meta_event_id_dedup_script)

    except Exception as exc:
        print(f"\n[!] Executive Pitch generation failed: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())

