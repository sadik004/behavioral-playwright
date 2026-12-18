"""Reusable CDP helper for opening/inspecting non-Gemini URLs in the active Chrome CDP hub."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Optional

from playwright.sync_api import sync_playwright

DEFAULT_HUB_JSON = Path(r"E:\aci-gate\chrome-profile\.cortexa_cdp_hub.json")
DEFAULT_CDP_URL = "http://127.0.0.1:9224"


def resolve_cdp_url(explicit_url: Optional[str] = None) -> str:
    if explicit_url:
        return explicit_url
    if DEFAULT_HUB_JSON.is_file():
        try:
            data = json.loads(DEFAULT_HUB_JSON.read_text(encoding="utf-8"))
            for key in ("cdp_url", "browser_url", "endpoint", "ws_endpoint"):
                if data.get(key):
                    return str(data[key])
            if data.get("port"):
                return f"http://127.0.0.1:{data['port']}"
        except Exception:
            pass
    return DEFAULT_CDP_URL


def open_url(url: str, cdp_url: Optional[str] = None) -> dict:
    endpoint = resolve_cdp_url(cdp_url)
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(endpoint)
        context = browser.contexts[0] if browser.contexts else browser.new_context()
        page = context.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        page.bring_to_front()
        title = page.title()
        cur_url = page.url
        snippet = page.evaluate("() => document.body ? document.body.innerText.slice(0, 500) : ''")
        return {
            "cdp_endpoint": endpoint,
            "final_url": cur_url,
            "title": title,
            "snippet": snippet,
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="Open a URL in the active Chrome CDP hub.")
    parser.add_argument("--url", required=True, help="Target URL to open in a new tab")
    parser.add_argument("--cdp-url", default=None, help="Optional explicit CDP URL")
    args = parser.parse_args()
    result = open_url(args.url, cdp_url=args.cdp_url)
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
