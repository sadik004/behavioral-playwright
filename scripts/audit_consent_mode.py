#!/usr/bin/env python3
"""CLI runner for Feature #3: Google Consent Mode v2 & Privacy Leak Validator.

Usage:
    python scripts/audit_consent_mode.py https://royaldinebd.com
    python scripts/audit_consent_mode.py https://shajgoj.com --json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

# Ensure src/ and root are in sys.path
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

# Ensure UTF-8 on Windows terminal
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from behavioral_playwright.integrations.consent_mode_auditor import DeepConsentModeAuditorClient


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Feature #3: Google Consent Mode v2 & Privacy Leak Validator"
    )
    parser.add_argument("url", type=str, help="Target website URL to audit")
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output raw JSON format for pipeline integrations",
    )
    return parser.parse_args()


async def main() -> int:
    args = parse_args()
    auditor = DeepConsentModeAuditorClient()

    try:
        report = await auditor.audit_website(target_url=args.url)

        if args.json:
            print(report.model_dump_json(indent=2))
            return 0

        cm = report.consent_mode_v2
        print("=" * 75)
        print("  FEATURE #3: GOOGLE CONSENT MODE V2 & PRIVACY AUDITOR")
        print(f"  Target: '{report.target_url}'")
        print("=" * 75)
        print(f"[+] STATUS            : {cm.status}")
        print(f"[+] DETECTED CMP      : {cm.detected_cmp_banner}")
        print(f"[+] &GCS= FOUND       : {cm.gcs_parameter_found}")
        print(f"[+] &GCD= FOUND       : {cm.gcd_parameter_found or 'None'}")
        print("-" * 75)
        print("CONSENT SIGNALS:")
        print(f"  * ad_storage          : {cm.ad_storage}")
        print(f"  * analytics_storage   : {cm.analytics_storage}")
        print(f"  * ad_user_data (v2)   : {cm.ad_user_data}")
        print(f"  * ad_personalization  : {cm.ad_personalization}")
        print("-" * 75)
        print(f"[!] Defect Diagnosis  : {cm.defect_diagnosis}")
        print(f"[!] Loss Estimate     : {report.business_loss_estimate}")
        print(f"[!] Recommended Fix   : {report.recommended_fix}")
        print("=" * 75)

        if report.warnings:
            print("\n[!] Warnings / Diagnostics:")
            for warn in report.warnings:
                print(f"    * {warn}")

        return 0
    finally:
        await auditor.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
