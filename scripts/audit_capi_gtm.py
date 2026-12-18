"""
CLI Utility for Feature #2: Deep CAPI & GTM Defect Auditor.
Powered by Behavioral Playwright (Level 5 Quantum Stealth).

Usage:
    python scripts/audit_capi_gtm.py https://royaldinebd.com
    python scripts/audit_capi_gtm.py https://example.com --json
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

from behavioral_playwright.integrations.capi_gtm_auditor import DeepCapiGtmAuditorClient

# Ensure UTF-8 on Windows terminal
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


async def main() -> None:
    parser = argparse.ArgumentParser(description="Deep CAPI & GTM Defect Auditor CLI")
    parser.add_argument("url", help="Target website URL to audit (e.g. 'https://royaldinebd.com')")
    parser.add_argument("--json", action="store_true", help="Output raw JSON format")

    args = parser.parse_args()

    print("=" * 75)
    print("  FEATURE #2: DEEP CAPI & GTM DEFECT AUDITOR")
    print(f"  Target: '{args.url}'")
    print("=" * 75)

    client = DeepCapiGtmAuditorClient()
    try:
        report = await client.audit_website(target_website=args.url)

        if args.json:
            print(json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False))
            return

        res = report.audit_results
        print(f"\n[+] TARGET WEBSITE : {report.target_website}")
        print(f"[+] HEALTH SCORE   : {res.tracking_health_score}")
        print("-" * 75)
        print("AUDIT RESULTS:")
        print(f"  * Meta Pixel Installed    : {res.has_meta_pixel} (ID: {res.pixel_id or 'None'})")
        print(f"  * GTM Container Installed : {res.has_gtm} (ID: {res.gtm_id or 'None'})")
        print(f"  * Server-Side CAPI Active : {res.server_side_capi_active}")
        print(f"  * Event Deduplication Ready: {res.event_deduplication_ready}")
        print(f"  * Events Detected         : {', '.join(res.events_fired) or 'None'}")
        if res.events_missing_event_id:
            print(f"  * Events Missing eventID  : {', '.join(res.events_missing_event_id)}")

        print("\n" + "=" * 75)
        if report.critical_leaks_found:
            print("CRITICAL TRACKING LEAKS FOUND:")
            for leak in report.critical_leaks_found:
                print(f"  {leak}")
        else:
            print("STATUS: Clean! No critical CAPI or deduplication leaks detected.")
        print("=" * 75)

        if report.warnings:
            print("\n[!] Warnings / Diagnostics:")
            for w in report.warnings:
                print(f"    * {w}")

    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(main())

