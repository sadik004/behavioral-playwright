#!/usr/bin/env python3
"""CLI runner for Feature #4: Checkout Funnel & Live Event-ID Verifier.

Usage:
    python scripts/verify_checkout_funnel.py https://artisanleatherbd.com
    python scripts/verify_checkout_funnel.py https://shajgoj.com --json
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

from behavioral_playwright.integrations.checkout_funnel_verifier import DeepCheckoutFunnelVerifierClient


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Feature #4: Checkout Funnel & Live Event-ID Verifier"
    )
    parser.add_argument("url", type=str, help="Target e-commerce store or product URL to verify")
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output raw JSON format for automated pipelines",
    )
    return parser.parse_args()


async def main() -> int:
    args = parse_args()
    client = DeepCheckoutFunnelVerifierClient()

    try:
        report = await client.verify_funnel(target_url=args.url)

        if args.json:
            print(report.model_dump_json(indent=2))
            return 0

        ftr = report.funnel_test_report
        print("=" * 75)
        print("  FEATURE #4: CHECKOUT FUNNEL & LIVE EVENT-ID VERIFIER")
        print(f"  Target: '{report.target_url}'")
        print("=" * 75)

        # 1. ViewContent
        print(f"[1] ViewContent Stage  : {ftr.view_content.status} (Fired: {ftr.view_content.fired})")
        if ftr.view_content.event_id:
            print(f"    * eventID          : {ftr.view_content.event_id}")
        if ftr.view_content.defect:
            print(f"    * Defect           : ❌ {ftr.view_content.defect}")

        # 2. AddToCart
        print(f"[2] AddToCart Stage    : {ftr.add_to_cart.status} (Fired: {ftr.add_to_cart.fired})")
        print(f"    * eventID Present  : {ftr.add_to_cart.event_id_present}")
        if ftr.add_to_cart.event_id:
            print(f"    * eventID          : {ftr.add_to_cart.event_id}")
        if ftr.add_to_cart.payload_value:
            print(f"    * Payload Value    : {ftr.add_to_cart.payload_value}")
        if ftr.add_to_cart.defect:
            print(f"    * Defect           : ⚠️ {ftr.add_to_cart.defect}")

        # 3. Checkout Page
        print(f"[3] Checkout Stage     : {ftr.checkout_page.status} (Fired: {ftr.checkout_page.fired})")
        if ftr.checkout_page.error_log:
            print(f"    * Error Log        : 💥 {ftr.checkout_page.error_log}")
        if ftr.checkout_page.defect:
            print(f"    * Defect           : ❌ {ftr.checkout_page.defect}")

        print("-" * 75)
        print(f"[🎯 VERDICT] {report.verdict}")
        print("=" * 75)

        if report.console_errors:
            print("\n[!] Captured Console & Runtime Errors:")
            for err in report.console_errors:
                print(f"    * {err}")

        if report.warnings:
            print("\n[!] Warnings / Diagnostics:")
            for warn in report.warnings:
                print(f"    * {warn}")

        return 0
    finally:
        await client.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

