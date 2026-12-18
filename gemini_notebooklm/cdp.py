"""Full-featured Chrome CDP controller for Google NotebookLM (notebooklm.google.com).

Attaches to the active Chrome CDP hub (e.g. http://127.0.0.1:9224 via .cortexa_cdp_hub.json)
without touching the locked Web Gemini tab, and supports:
- list / open: discover or open NotebookLM tabs
- inspect: dump visible buttons, sources, and inputs for DOM verification
- add-url / add-text / add-file: ingest URLs, pasted text, or local files into a notebook
- ask: send a prompt (--prompt / --prompt-file / --stdin) and wait for a stable reply
- studio: trigger Studio/Overview actions (audio, study-guide, briefing, faq, timeline, mind-map)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from playwright.sync_api import Page, sync_playwright

NOTEBOOKLM_HOME = "https://notebooklm.google.com/"
DEFAULT_HUB_JSON = Path(r"E:\aci-gate\chrome-profile\.cortexa_cdp_hub.json")
DEFAULT_CDP_URL = "http://127.0.0.1:9224"

STUDIO_LABEL_MAP: Dict[str, List[str]] = {
    "audio": ["Audio Overview", "Generate", "Audio"],
    "study-guide": ["Study Guide", "Study guide"],
    "briefing": ["Briefing Doc", "Briefing doc"],
    "faq": ["FAQ"],
    "timeline": ["Timeline"],
    "mind-map": ["Mind Map", "Mind map"],
}


def resolve_cdp_url(explicit_url: Optional[str] = None, hub_json: Path = DEFAULT_HUB_JSON) -> str:
    """Resolve the Chrome CDP endpoint from explicit override or hub JSON."""
    if explicit_url:
        return explicit_url
    if hub_json.is_file():
        try:
            data = json.loads(hub_json.read_text(encoding="utf-8"))
            for key in ("cdp_url", "browser_url", "endpoint", "ws_endpoint"):
                if data.get(key):
                    return str(data[key])
            if data.get("port"):
                return f"http://127.0.0.1:{data['port']}"
        except Exception:
            pass
    return DEFAULT_CDP_URL


def read_text_arg(
    inline: Optional[str] = None,
    file_path: Optional[str] = None,
    use_stdin: bool = False,
) -> str:
    """Read text input from inline string, file path, or stdin."""
    if use_stdin:
        return sys.stdin.read().strip()
    if file_path:
        return Path(file_path).read_text(encoding="utf-8").strip()
    if inline is not None:
        return inline.strip()
    raise ValueError("Must provide --prompt/--text, --prompt-file/--text-file, or --stdin.")


def _find_notebooklm_pages(browser: Any) -> List[Page]:
    pages: List[Page] = []
    for ctx in browser.contexts:
        for pg in ctx.pages:
            url = pg.url or ""
            if "notebooklm.google.com" in url or "notebook.google.com" in url:
                pages.append(pg)
    return pages


def _get_or_open_page(browser: Any, notebook_url: Optional[str] = None, timeout_ms: int = 30000) -> Page:
    target = notebook_url or NOTEBOOKLM_HOME
    existing = _find_notebooklm_pages(browser)
    if notebook_url:
        for pg in existing:
            if notebook_url in (pg.url or ""):
                pg.bring_to_front()
                return pg
    elif existing:
        pg = existing[0]
        pg.bring_to_front()
        return pg

    ctx = browser.contexts[0] if browser.contexts else browser.new_context()
    pg = ctx.new_page()
    pg.goto(target, wait_until="domcontentloaded", timeout=timeout_ms)
    pg.bring_to_front()
    return pg


def _click_first_visible(page: Page, selectors: List[str], timeout_ms: int = 8000) -> Optional[str]:
    for sel in selectors:
        locs = page.locator(sel)
        try:
            count = locs.count()
            for idx in range(count):
                loc = locs.nth(idx)
                if loc.is_visible():
                    loc.click(timeout=timeout_ms)
                    return sel
        except Exception:
            continue
    return None


def _open_add_source_modal(page: Page) -> None:
    clicked = _click_first_visible(
        page,
        [
            "button:has-text('Add sources')",
            "button:has-text('Add source')",
            "button[aria-label*='Add source' i]",
            "button:has-text('Sources') >> .. >> button:has-text('Add')",
            "button:has-text('Discover sources')",
        ],
    )
    if not clicked:
        raise RuntimeError(
            "Could not find 'Add source' button on NotebookLM page. "
            "Run 'inspect' first to verify you are inside an open notebook."
        )


def cmd_list(cdp_url: str) -> Dict[str, Any]:
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(cdp_url)
        tabs = [{"title": pg.title(), "url": pg.url} for pg in _find_notebooklm_pages(browser)]
        return {"cdp_url": cdp_url, "count": len(tabs), "tabs": tabs}


def cmd_open(cdp_url: str, notebook_url: Optional[str], timeout_ms: int) -> Dict[str, Any]:
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(cdp_url)
        pg = _get_or_open_page(browser, notebook_url=notebook_url, timeout_ms=timeout_ms)
        return {"status": "opened", "title": pg.title(), "url": pg.url}


def cmd_inspect(cdp_url: str, notebook_url: Optional[str], timeout_ms: int) -> Dict[str, Any]:
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(cdp_url)
        pg = _get_or_open_page(browser, notebook_url=notebook_url, timeout_ms=timeout_ms)
        dom_info = pg.evaluate(
            """() => {
                const buttons = Array.from(document.querySelectorAll('button, [role="button"]'))
                    .map(el => (el.innerText || el.getAttribute('aria-label') || '').trim())
                    .filter(Boolean);
                const inputs = Array.from(document.querySelectorAll('textarea, input, [contenteditable="true"]'))
                    .map(el => ({
                        tag: el.tagName,
                        type: el.getAttribute('type') || '',
                        placeholder: el.getAttribute('placeholder') || el.getAttribute('aria-label') || ''
                    }));
                return {
                    title: document.title,
                    url: location.href,
                    buttons: Array.from(new Set(buttons)).slice(0, 40),
                    inputs: inputs.slice(0, 15)
                };
            }"""
        )
        return dom_info


def cmd_add_url(cdp_url: str, source_url: str, notebook_url: Optional[str], timeout_ms: int) -> Dict[str, Any]:
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(cdp_url)
        pg = _get_or_open_page(browser, notebook_url=notebook_url, timeout_ms=timeout_ms)
        _open_add_source_modal(pg)

        is_youtube = "youtube.com" in source_url.lower() or "youtu.be" in source_url.lower()
        chip_selectors = (
            ["button:has-text('YouTube')", "[role='button']:has-text('YouTube')"]
            if is_youtube
            else ["button:has-text('Website')", "button:has-text('Link')", "[role='button']:has-text('Website')"]
        )
        _click_first_visible(pg, chip_selectors)

        inp = pg.locator(
            "input[type='url'], input[placeholder*='URL' i], input[placeholder*='Paste' i], textarea[placeholder*='URL' i]"
        ).first
        inp.wait_for(state="visible", timeout=8000)
        inp.fill(source_url)
        _click_first_visible(pg, ["button:has-text('Insert')", "button:has-text('Add')", "button[type='submit']"])
        return {"status": "submitted_url", "source_url": source_url, "notebook_url": pg.url}


def cmd_add_text(
    cdp_url: str,
    text: str,
    title: Optional[str],
    notebook_url: Optional[str],
    timeout_ms: int,
) -> Dict[str, Any]:
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(cdp_url)
        pg = _get_or_open_page(browser, notebook_url=notebook_url, timeout_ms=timeout_ms)
        _open_add_source_modal(pg)
        _click_first_visible(
            pg,
            ["button:has-text('Copied text')", "[role='button']:has-text('Copied text')", "button:has-text('Paste text')"],
        )

        if title:
            title_inp = pg.locator("input[placeholder*='title' i], input[aria-label*='title' i]").first
            if title_inp.count() > 0 and title_inp.is_visible():
                title_inp.fill(title)

        box = pg.locator("textarea").last
        box.wait_for(state="visible", timeout=8000)
        box.fill(text)
        _click_first_visible(pg, ["button:has-text('Insert')", "button:has-text('Add')", "button[type='submit']"])
        return {"status": "submitted_text", "chars": len(text), "title": title or "", "notebook_url": pg.url}


def cmd_add_file(cdp_url: str, file_path: str, notebook_url: Optional[str], timeout_ms: int) -> Dict[str, Any]:
    resolved = Path(file_path)
    if not resolved.is_file():
        raise FileNotFoundError(f"Source file not found: {resolved}")

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(cdp_url)
        pg = _get_or_open_page(browser, notebook_url=notebook_url, timeout_ms=timeout_ms)
        _open_add_source_modal(pg)

        file_input = pg.locator("input[type='file']").first
        file_input.wait_for(state="attached", timeout=8000)
        file_input.set_input_files(str(resolved.resolve()))
        return {"status": "uploaded_file", "file": str(resolved.resolve()), "notebook_url": pg.url}


def cmd_ask(
    cdp_url: str,
    prompt: str,
    notebook_url: Optional[str],
    timeout_ms: int,
    out_path: Optional[str] = None,
) -> Dict[str, Any]:
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(cdp_url)
        pg = _get_or_open_page(browser, notebook_url=notebook_url, timeout_ms=timeout_ms)

        chat_box = pg.locator(
            "textarea[placeholder*='Ask a question' i], textarea[placeholder*='create something' i], "
            "textarea[placeholder*='Start typing' i], textarea[aria-label*='chat' i]"
        ).first
        chat_box.wait_for(state="visible", timeout=10000)

        prev_state = pg.evaluate(
            """() => {
                const msgs = Array.from(document.querySelectorAll(
                    'labs-tailwind-doc-viewer, .to-user-container .message-text-content'
                ));
                return {
                    count: msgs.length,
                    lastText: msgs.length ? msgs[msgs.length - 1].innerText.trim() : ''
                };
            }"""
        )

        chat_box.fill(prompt)
        chat_box.press("Enter")

        pg.wait_for_function(
            """([prevCount, prevLastText]) => {
                const msgs = Array.from(document.querySelectorAll(
                    'labs-tailwind-doc-viewer, .to-user-container .message-text-content'
                ));
                if (!msgs.length) return false;
                const latest = (msgs[msgs.length - 1].innerText || '').trim();
                const changed = msgs.length > prevCount || (latest && latest !== prevLastText);
                if (!changed) return false;
                const stopBtn = document.querySelector("button[aria-label*='Stop' i]");
                if (stopBtn && stopBtn.offsetParent !== null) return false;
                return latest.length > 0;
            }""",
            arg=[prev_state["count"], prev_state["lastText"]],
            timeout=timeout_ms,
        )

        # Wait until response text stops growing across two checks
        pg.wait_for_function(
            """() => {
                const msgs = Array.from(document.querySelectorAll(
                    'labs-tailwind-doc-viewer, .to-user-container .message-text-content'
                ));
                const txt = msgs.length ? (msgs[msgs.length - 1].innerText || '').trim() : '';
                if (window.__nb_last === txt && txt.length > 0) return true;
                window.__nb_last = txt;
                return false;
            }""",
            polling=750,
            timeout=timeout_ms,
        )

        answer = pg.evaluate(
            """() => {
                const msgs = Array.from(document.querySelectorAll(
                    'labs-tailwind-doc-viewer, .to-user-container .message-text-content'
                ));
                return msgs.length ? msgs[msgs.length - 1].innerText.trim() : '';
            }"""
        )

        if out_path:
            dest = Path(out_path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(answer, encoding="utf-8")

        return {"status": "answered", "notebook_url": pg.url, "answer": answer, "saved_to": out_path or ""}


def cmd_studio(cdp_url: str, action: str, notebook_url: Optional[str], timeout_ms: int) -> Dict[str, Any]:
    labels = STUDIO_LABEL_MAP.get(action, [action])
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(cdp_url)
        pg = _get_or_open_page(browser, notebook_url=notebook_url, timeout_ms=timeout_ms)
        selectors = [f"button:has-text('{lbl}')" for lbl in labels] + [
            f"[role='button']:has-text('{lbl}')" for lbl in labels
        ]
        clicked = _click_first_visible(pg, selectors, timeout_ms=8000)
        if not clicked:
            raise RuntimeError(
                f"Studio action '{action}' button not visible. Run 'inspect' to see current UI labels."
            )
        return {"status": "triggered", "action": action, "selector": clicked, "notebook_url": pg.url}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="NotebookLM Chrome CDP automation CLI")
    parser.add_argument("--cdp-url", default=None, help="Explicit CDP URL (default: auto-discover or 127.0.0.1:9224)")
    parser.add_argument("--notebook-url", default=None, help="Specific NotebookLM notebook URL")
    parser.add_argument("--timeout-ms", type=int, default=90000, help="Operation timeout in milliseconds")

    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="List open NotebookLM tabs")
    sub.add_parser("open", help="Open or focus NotebookLM tab")
    sub.add_parser("inspect", help="Inspect visible buttons and inputs on active NotebookLM tab")

    p_url = sub.add_parser("add-url", help="Add a Website or YouTube URL source")
    p_url.add_argument("--url", required=True, help="Source URL to ingest")

    p_text = sub.add_parser("add-text", help="Add copied text as a notebook source")
    p_text.add_argument("--title", default=None, help="Optional source title")
    p_text.add_argument("--text", default=None, help="Inline text content")
    p_text.add_argument("--text-file", default=None, help="Read source text from local file")
    p_text.add_argument("--stdin", action="store_true", help="Read source text from stdin")

    p_file = sub.add_parser("add-file", help="Upload a local file (PDF/MD/TXT/CSV) as a source")
    p_file.add_argument("--file", required=True, help="Path to local file")

    p_ask = sub.add_parser("ask", help="Send a prompt to NotebookLM chat and wait for answer")
    p_ask.add_argument("--prompt", default=None, help="Inline prompt")
    p_ask.add_argument("--prompt-file", default=None, help="Read prompt from local file")
    p_ask.add_argument("--stdin", action="store_true", help="Read prompt from stdin")
    p_ask.add_argument("--out", default=None, help="Optional output file path to save the answer")

    p_studio = sub.add_parser("studio", help="Trigger a Studio/Overview action")
    p_studio.add_argument(
        "--action",
        required=True,
        choices=sorted(STUDIO_LABEL_MAP.keys()),
        help="Studio generator action to click",
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cdp_url = resolve_cdp_url(args.cdp_url)

    if args.command == "list":
        out = cmd_list(cdp_url)
    elif args.command == "open":
        out = cmd_open(cdp_url, args.notebook_url, args.timeout_ms)
    elif args.command == "inspect":
        out = cmd_inspect(cdp_url, args.notebook_url, args.timeout_ms)
    elif args.command == "add-url":
        out = cmd_add_url(cdp_url, args.url, args.notebook_url, args.timeout_ms)
    elif args.command == "add-text":
        txt = read_text_arg(inline=args.text, file_path=args.text_file, use_stdin=args.stdin)
        out = cmd_add_text(cdp_url, txt, args.title, args.notebook_url, args.timeout_ms)
    elif args.command == "add-file":
        out = cmd_add_file(cdp_url, args.file, args.notebook_url, args.timeout_ms)
    elif args.command == "ask":
        prompt = read_text_arg(inline=args.prompt, file_path=args.prompt_file, use_stdin=args.stdin)
        out = cmd_ask(cdp_url, prompt, args.notebook_url, args.timeout_ms, out_path=args.out)
    elif args.command == "studio":
        out = cmd_studio(cdp_url, args.action, args.notebook_url, args.timeout_ms)
    else:
        parser.error(f"Unknown command: {args.command}")
        return 2

    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
