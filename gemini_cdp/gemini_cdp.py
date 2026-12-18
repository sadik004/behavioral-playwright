"""Zero-token Web Gemini CDP/Profile CLI bridge for e:\\Metass.

Attaches to a running Chrome CDP session (via .cortexa_cdp_hub.json or --cdp-url)
and reuses the existing Gemini chat tab visibly on screen, falling back to
E:\\aci-gate\\src\\aci_gate\\gemini_web_bridge.py (CortexaGeminiWebBridge) when no
CDP daemon is active.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from pathlib import Path
from typing import Any

ACI_GATE_SRC = Path(r"E:\aci-gate\src")
if ACI_GATE_SRC.is_dir() and str(ACI_GATE_SRC) not in sys.path:
    sys.path.insert(0, str(ACI_GATE_SRC))

from aci_gate.gemini_web_bridge import (  # noqa: E402
    DEFAULT_CHROME_PROFILE_DIR,
    DEFAULT_GEMINI_WEB_URL,
    CortexaGeminiWebBridge,
    bootstrap_login,
)


LOCKED_GEMINI_CHAT_ID = "a13311bb78b6b797"
LOCKED_GEMINI_CHAT_URL = f"https://gemini.google.com/app/{LOCKED_GEMINI_CHAT_ID}"


def _configure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def _read_prompt(args: argparse.Namespace) -> str:
    if args.prompt_file is not None:
        return args.prompt_file.read_text(encoding="utf-8").strip()
    if args.prompt:
        return args.prompt.strip()
    raise SystemExit("Provide --prompt or --prompt-file.")


def _is_cdp_alive(cdp_url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{cdp_url}/json/version", timeout=1.0) as resp:
            return resp.status == 200
    except Exception:
        return False


def _discover_cdp_url(profile_dir: Path, explicit_cdp: str | None) -> str | None:
    if explicit_cdp:
        return explicit_cdp.strip().rstrip("/")
    hub_file = profile_dir / ".cortexa_cdp_hub.json"
    if not hub_file.is_file():
        return None
    try:
        data = json.loads(hub_file.read_text(encoding="utf-8"))
        url = str(data.get("cdp_url", "")).strip().rstrip("/")
        if url and _is_cdp_alive(url):
            return url
        return None
    except Exception:
        return None


def _extract_chat_id(url: str) -> str | None:
    m = re.search(r"/app/([a-zA-Z0-9_-]+)", url)
    return m.group(1) if m else None


def _pick_gemini_page(context: Any, target_url: str, timeout_ms: int) -> Any:
    pages = list(context.pages)
    chat_id = _extract_chat_id(target_url)
    if chat_id:
        for pg in pages:
            if chat_id in (pg.url or ""):
                return pg
    for pg in pages:
        if "gemini.google.com" in (pg.url or ""):
            pg.goto(target_url, wait_until="domcontentloaded", timeout=timeout_ms)
            return pg
    pg = pages[0] if pages else context.new_page()
    pg.goto(target_url, wait_until="domcontentloaded", timeout=timeout_ms)
    return pg


def _chat_turn_over_cdp(
    cdp_url: str,
    target_url: str,
    prompt_text: str,
    timeout_ms: int,
) -> str:
    from playwright.sync_api import sync_playwright

    pw = sync_playwright().start()
    browser = None
    try:
        browser = pw.chromium.connect_over_cdp(cdp_url)
        context = browser.contexts[0] if browser.contexts else browser.new_context()
        page = _pick_gemini_page(context, target_url, timeout_ms)
        page.bring_to_front()

        prompt_box = page.locator(
            "[role='textbox'], rich-textarea div[contenteditable='true'], div[contenteditable='true']"
        ).first
        prompt_box.wait_for(state="visible", timeout=timeout_ms)

        response_locator = page.locator("model-response, [data-testid='model-response'], #response")
        try:
            response_locator.first.wait_for(state="attached", timeout=3_000)
        except Exception:
            pass
        prev_count = response_locator.count()
        prev_last_text = (
            (response_locator.nth(prev_count - 1).inner_text() or "").strip()
            if prev_count > 0
            else ""
        )

        prompt_box.click()
        prompt_box.fill(prompt_text)

        send_btn = page.locator(
            "button[aria-label*='Send' i]:not([disabled]), button[data-testid='send-button']:not([disabled]), #sendBtn"
        ).first
        if send_btn.count() > 0 and send_btn.is_visible():
            send_btn.click()
        else:
            prompt_box.press("Enter")

        page.wait_for_function(
            """([prevCount, prevLastText]) => {
                const stopBtn = document.querySelector("button[aria-label*='Stop' i], [data-testid='stop-generating']");
                if (stopBtn && stopBtn.offsetParent !== null) return false;
                const nodes = document.querySelectorAll("model-response, [data-testid='model-response'], #response");
                if (nodes.length === 0) return false;
                const last = nodes[nodes.length - 1];
                const txt = (last.innerText || "").trim();
                if (!txt || txt.toLowerCase().includes("gemini is typing")) return false;
                return nodes.length > prevCount || txt !== prevLastText;
            }""",
            arg=[prev_count, prev_last_text],
            timeout=timeout_ms,
        )

        page.evaluate("() => { window.__cdpLastResp = null; window.__cdpStableSince = null; }")
        page.wait_for_function(
            """() => {
                const stopBtn = document.querySelector("button[aria-label*='Stop' i], [data-testid='stop-generating']");
                if (stopBtn && stopBtn.offsetParent !== null) return false;
                const nodes = document.querySelectorAll("model-response, [data-testid='model-response'], #response");
                const txt = nodes.length > 0 ? ((nodes[nodes.length - 1].innerText || "").trim()) : "";
                const now = performance.now();
                if (window.__cdpLastResp !== txt) {
                    window.__cdpLastResp = txt;
                    window.__cdpStableSince = now;
                    return false;
                }
                return txt.length > 0 && (now - (window.__cdpStableSince || now)) >= 1200;
            }""",
            timeout=timeout_ms,
        )

        count_now = response_locator.count()
        if count_now > 0:
            return (response_locator.nth(count_now - 1).inner_text() or "").strip()
        return (page.locator("body").inner_text() or "").strip()
    finally:
        if browser is not None:
            browser.close()
        pw.stop()


def main() -> int:
    _configure_utf8_stdio()
    parser = argparse.ArgumentParser(
        description="Send prompts to Web Gemini via CDP or CortexaGeminiWebBridge (zero LLM screenshot tokens)."
    )
    parser.add_argument("--prompt", type=str, default="", help="Prompt text to send to Web Gemini.")
    parser.add_argument("--prompt-file", type=Path, default=None, help="UTF-8 file containing prompt text.")
    parser.add_argument("--url", type=str, default=LOCKED_GEMINI_CHAT_URL, help="Target Gemini Web URL (locked to permanent chat).")
    parser.add_argument("--cdp-url", type=str, default=None, help="Optional explicit Chrome CDP URL (e.g. http://127.0.0.1:9224).")
    parser.add_argument(
        "--profile-dir",
        type=Path,
        default=DEFAULT_CHROME_PROFILE_DIR,
        help="Dedicated Chrome profile directory.",
    )
    parser.add_argument("--timeout-ms", type=int, default=90_000, help="Response timeout in milliseconds.")
    parser.add_argument("--headless", action="store_true", help="Run Chrome headlessly (fallback mode only).")
    parser.add_argument("--health", action="store_true", help="Print bridge health status and exit.")
    parser.add_argument("--login", action="store_true", help="Open Chrome for manual Google login.")
    args = parser.parse_args()

    if LOCKED_GEMINI_CHAT_ID not in (args.url or ""):
        raise SystemExit(
            f"Blocked: Gemini chat is permanently locked to {LOCKED_GEMINI_CHAT_URL}. Refusing URL: {args.url}"
        )

    if args.login:
        bootstrap_login(chrome_profile_dir=args.profile_dir, target_url=args.url)
        return 0

    if args.health:
        with CortexaGeminiWebBridge(
            repo_root=Path(r"e:\Metass"),
            chrome_profile_dir=args.profile_dir,
            target_url=args.url,
            headless=args.headless,
            response_timeout_ms=args.timeout_ms,
            use_system_chrome=True,
        ) as bridge:
            health = bridge.health_check()
            print(f"backend={health.backend} ok={health.ok} detail={health.detail}")
            return 0 if health.ok else 1

    prompt_text = _read_prompt(args)
    cdp_url = _discover_cdp_url(args.profile_dir, args.cdp_url)
    if cdp_url:
        reply = _chat_turn_over_cdp(cdp_url, args.url, prompt_text, args.timeout_ms)
        print(reply)
        return 0

    with CortexaGeminiWebBridge(
        repo_root=Path(r"e:\Metass"),
        chrome_profile_dir=args.profile_dir,
        target_url=args.url,
        headless=args.headless,
        response_timeout_ms=args.timeout_ms,
        use_system_chrome=True,
    ) as bridge:
        reply = bridge.chat_turn(prompt_text)
        print(reply)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
