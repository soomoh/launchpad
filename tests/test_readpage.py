"""readpage tests: the pure parts only (no browser, no network).

Catastrophic failure modes pinned here:
- local file read: a file:// or other non-web URL reaches Chromium
- proxy credentials dropped: Chromium gets a proxy URL with the login inside,
  which it ignores, so every request through the sandbox proxy fails
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import re
from pathlib import Path

import pytest

# bin/readpage has no .py suffix (it runs by name from PATH), so load it by path.
SCRIPT = Path(__file__).resolve().parents[1] / "bin" / "readpage"
_loader = importlib.machinery.SourceFileLoader("readpage", str(SCRIPT))
readpage = importlib.util.module_from_spec(importlib.util.spec_from_loader("readpage", _loader))
_loader.exec_module(readpage)


def test_script_is_executable():
    assert os.access(SCRIPT, os.X_OK), "chmod +x bin/readpage, or it can't run from PATH"


def test_install_hint_names_the_pinned_playwright():
    # A different version would download a browser the script can't use.
    pin = re.search(r'"playwright==([\d.]+)"', SCRIPT.read_text()).group(1)
    assert f"playwright@{pin} " in readpage.INSTALL_HINT


@pytest.mark.parametrize(
    "raw",
    [
        "file:///etc/passwd",
        "FILE:///home/user/.ssh/id_rsa",
        "javascript:alert(1)",
        "data:text/html,<p>hi</p>",
        "chrome://settings",
        "ftp://example.com/x",
        "example.com",
        "https://",
        "",
    ],
)
def test_page_url_refuses_non_web(raw):
    assert readpage.page_url(raw) is None


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("https://example.com/jobs?x=1", "https://example.com/jobs?x=1"),
        ("  http://example.com  ", "http://example.com"),
        ("HTTPS://Example.com/a", "https://Example.com/a"),
    ],
)
def test_page_url_accepts_web(raw, expected):
    assert readpage.page_url(raw) == expected


def test_main_refuses_file_url_before_any_browser(capsys):
    assert readpage.main(["file:///etc/passwd"]) == 2
    assert "expected an http(s) URL" in capsys.readouterr().err


def test_proxy_credentials_are_split_out():
    env = {"HTTPS_PROXY": "http://user%40x:p%3Ass@127.0.0.1:3128"}
    assert readpage.browser_proxy(env) == {
        "server": "http://127.0.0.1:3128",
        "username": "user@x",
        "password": "p:ss",
    }


@pytest.mark.parametrize(
    "env, expected",
    [
        ({}, None),
        ({"https_proxy": "http://127.0.0.1:3128"}, {"server": "http://127.0.0.1:3128"}),
        ({"HTTPS_PROXY": "not a url"}, None),
    ],
)
def test_proxy_without_credentials(env, expected):
    assert readpage.browser_proxy(env) == expected
