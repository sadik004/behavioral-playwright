"""Unit tests for gemini_notebooklm/cdp.py."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "gemini_notebooklm"))

import cdp  # noqa: E402


def test_resolve_cdp_url_reads_hub_json(tmp_path: Path) -> None:
    hub = tmp_path / "hub.json"
    hub.write_text(json.dumps({"port": 9333}), encoding="utf-8")
    assert cdp.resolve_cdp_url(None, hub_json=hub) == "http://127.0.0.1:9333"
    assert cdp.resolve_cdp_url("http://127.0.0.1:9999", hub_json=hub) == "http://127.0.0.1:9999"


def test_read_text_arg_supports_inline_and_file(tmp_path: Path) -> None:
    assert cdp.read_text_arg(inline="  hello  ") == "hello"
    f = tmp_path / "prompt.txt"
    f.write_text("from file\n", encoding="utf-8")
    assert cdp.read_text_arg(file_path=str(f)) == "from file"
    with pytest.raises(ValueError):
        cdp.read_text_arg()


def test_cli_list_and_ask_parser() -> None:
    parser = cdp.build_parser()
    args_list = parser.parse_args(["list"])
    assert args_list.command == "list"

    args_ask = parser.parse_args(["--notebook-url", "https://notebooklm.google.com/notebook/abc", "ask", "--prompt", "hi", "--out", "result/out.md"])
    assert args_ask.command == "ask"
    assert args_ask.prompt == "hi"
    assert args_ask.out == "result/out.md"


def test_cmd_list_filters_notebooklm_tabs() -> None:
    pg_nb = MagicMock()
    pg_nb.url = "https://notebooklm.google.com/notebook/123"
    pg_nb.title.return_value = "GHL Research"

    pg_other = MagicMock()
    pg_other.url = "https://gemini.google.com/app/a13311bb78b6b797"
    pg_other.title.return_value = "Gemini"

    ctx = MagicMock()
    ctx.pages = [pg_nb, pg_other]
    browser = MagicMock()
    browser.contexts = [ctx]

    pw_cm = MagicMock()
    pw_cm.__enter__.return_value.chromium.connect_over_cdp.return_value = browser

    with patch.object(cdp, "sync_playwright", return_value=pw_cm):
        res = cdp.cmd_list("http://127.0.0.1:9224")

    assert res["count"] == 1
    assert res["tabs"][0]["title"] == "GHL Research"
