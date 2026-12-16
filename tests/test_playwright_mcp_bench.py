"""Unit tests for the Playwright MCP vs Jambubrowser benchmark harness."""
from __future__ import annotations

import asyncio
import os
import shutil

import pytest

PW_SNAPSHOT = """
### Page
- Page URL: http://127.0.0.1:1/login
### Snapshot r1
```yaml
- generic [active] [ref=e1]:
  - heading "Sign in" [level=1] [ref=e2]
  - textbox "Email" [ref=f1e5]:
    - /placeholder: Email address
  - textbox "Password" [ref=f1e7]
  - button "Sign in" [ref=f1e8]
```
"""

JAMBU_SNAPSHOT = """
# Sign in — http://127.0.0.1:1/login

- `@e1` input Email
- `@e2` input Password
- `@e3` button Sign in
"""


def test_snapshot_ref_parsers():
    from backend.bench.playwright_mcp import jambu_find_ref, pw_find_ref

    assert pw_find_ref(PW_SNAPSHOT, "textbox", "email") == "f1e5"
    assert pw_find_ref(PW_SNAPSHOT, "textbox", "password") == "f1e7"
    assert pw_find_ref(PW_SNAPSHOT, "button", "sign in") == "f1e8"
    assert pw_find_ref(PW_SNAPSHOT, "button", "missing") is None
    assert jambu_find_ref(JAMBU_SNAPSHOT, "input", "email") == "@e1"
    assert jambu_find_ref(JAMBU_SNAPSHOT, "input", "password") == "@e2"
    assert jambu_find_ref(JAMBU_SNAPSHOT, "button", "sign in") == "@e3"
    assert jambu_find_ref(JAMBU_SNAPSHOT, "button", "missing") is None


class _FakeResult:
    def __init__(self, text, is_error=False):
        self.content = [type("Block", (), {"text": text})()]
        self.isError = is_error


class _FakeSession:
    def __init__(self, text_by_tool):
        self.text_by_tool = text_by_tool
        self.calls = []

    async def call_tool(self, tool, args):
        self.calls.append((tool, args))
        return _FakeResult(self.text_by_tool.get(tool, "ok"))


def test_scripted_policies_emit_same_call_shape():
    from backend.bench.playwright_mcp import (
        TASKS,
        BenchTask,
        Recorder,
        _run_jambu_task,
        _run_playwright_task,
    )

    login = next(t for t in TASKS if t.id == "login_form")
    pw_session = _FakeSession({
        "browser_snapshot": PW_SNAPSHOT,
    })
    pw_rec = Recorder(pw_session)
    asyncio.run(_run_playwright_task(pw_rec, login, "http://x.test"))
    assert [c[0] for c in pw_session.calls] == [
        "browser_navigate", "browser_snapshot", "browser_type",
        "browser_type", "browser_click", "browser_snapshot",
    ]
    assert pw_session.calls[2][1]["target"] == "f1e5"

    jambu_session = _FakeSession({
        "browser_session_snapshot": JAMBU_SNAPSHOT,
    })
    jambu_rec = Recorder(jambu_session)
    asyncio.run(_run_jambu_task(
        jambu_rec, login, "http://x.test", "sid-1",
    ))
    assert [c[0] for c in jambu_session.calls] == [
        "browser_session_navigate", "browser_session_snapshot",
        "browser_session_act", "browser_session_act",
        "browser_session_act", "browser_session_snapshot",
    ]
    assert jambu_session.calls[2][1]["ref"] == "@e1"
    assert len(pw_rec.calls) == len(jambu_rec.calls) == 6
    _ = BenchTask


def test_summary_and_report_math():
    from backend.bench.playwright_mcp import format_report, summarize

    rows = [
        {"task": "a", "system": "playwright_mcp", "success": True,
         "calls": 2, "tokens": 200, "snapshot_tokens": 100,
         "wall_ms": 100.0},
        {"task": "a", "system": "jambubrowser", "success": True,
         "calls": 2, "tokens": 100, "snapshot_tokens": 80,
         "wall_ms": 50.0},
        {"task": "b", "system": "playwright_mcp", "success": False,
         "calls": 3, "tokens": 300, "snapshot_tokens": 200,
         "wall_ms": 200.0},
        {"task": "b", "system": "jambubrowser", "success": True,
         "calls": 3, "tokens": 250, "snapshot_tokens": 150,
         "wall_ms": 75.0},
    ]
    summary = summarize(rows)
    assert summary["playwright_mcp"]["passed"] == 1
    assert summary["playwright_mcp"]["tokens"] == 500
    assert summary["jambubrowser"]["tokens"] == 350
    ratios = summary["ratios_jambu_over_playwright"]
    assert ratios["tokens"] == 0.7
    assert ratios["snapshot_tokens"] == round(230 / 300, 3)
    assert ratios["calls"] == 1.0
    assert ratios["wall_ms_total"] == round(125 / 300, 3)

    report = {
        "rows": rows, "summary": summary,
        "setup": {
            "jambu_engine_start_ms": 1.0, "playwright_mcp_init_ms": 2.0,
            "jambubrowser_mcp_init_ms": 3.0,
            "jambubrowser_open_warmup": {"tokens": 10},
        },
    }
    out = format_report(report)
    assert "Playwright MCP vs Jambubrowser" in out
    assert "playwright_mcp" in out and "jambubrowser" in out
    assert "tokens=0.7" in out


@pytest.mark.skipif(
    os.environ.get("JAMBU_PLAYWRIGHT_MCP_BENCH") != "1"
    or not shutil.which("npx"),
    reason="set JAMBU_PLAYWRIGHT_MCP_BENCH=1 to run external Playwright MCP bench",
)
def test_live_playwright_mcp_comparison_smoke():
    from backend.bench.playwright_mcp import TASKS, run_comparison

    report = asyncio.run(run_comparison(tasks=TASKS[:1]))
    assert report["summary"]["playwright_mcp"]["passed"] == 1
    assert report["summary"]["jambubrowser"]["passed"] == 1
