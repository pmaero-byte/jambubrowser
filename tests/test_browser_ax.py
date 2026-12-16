"""Computed accessibility-tree snapshots (ARIA roles/states/labels/structure)."""

from __future__ import annotations

import asyncio
import importlib.util

import pytest


def run(coro):
    return asyncio.run(coro)


SAMPLE_RAW = [
    {
        "role": "navigation", "name": "Primary",
        "children": [{"role": "link", "name": "Home", "url": "/"}],
    },
    {
        "role": "main",
        "children": [
            {"role": "heading", "name": "Title", "level": 1},
            "Some text",
            {"role": "textbox", "name": "Email address", "required": True,
             "placeholder": "you@example.com"},
            {"role": "checkbox", "name": "Accept terms", "checked": True},
            {"role": "button", "name": "Filters", "expanded": True,
             "box": {"x": 1, "y": 2, "width": 30, "height": 40}},
            {"role": "combobox", "name": "Plan", "children": [
                {"role": "option", "name": "Basic"},
                {"role": "option", "name": "Team", "selected": True},
            ]},
        ],
    },
]


class TestAxNormalisation:
    def test_normalises_roles_states_text_structure(self):
        from backend.modules.browser_ax import normalize_aria_snapshot
        ax = normalize_aria_snapshot(SAMPLE_RAW)
        assert ax["source"] == "playwright.aria_snapshot_json"
        assert ax["nodes"] == 11 and ax["interactive"] == 7
        assert "heading" in ax["roles"] and "option" in ax["roles"]
        main = ax["tree"][1]
        heading = main["children"][0]
        assert heading == {
            "role": "heading", "name": "Title", "states": {"level": 1}}
        assert main["children"][1] == {"role": "text", "text": "Some text"}
        textbox = main["children"][2]
        assert textbox["role"] == "textbox"
        assert textbox["name"] == "Email address"
        assert textbox["states"] == {"required": True,
                                     "placeholder": "you@example.com"}
        button = main["children"][4]
        assert button["states"]["expanded"] is True
        assert button["states"]["box"] == {"x": 1, "y": 2, "width": 30, "height": 40}
        assert "- main\n" in ax["text"]
        assert '  - heading "Title" [level=1]' in ax["text"]
        assert 'textbox "Email address" [placeholder=you@example.com, required]' in ax["text"]
        assert 'checkbox "Accept terms" [checked]' in ax["text"]
        assert 'button "Filters" [expanded]' in ax["text"]
        assert 'option "Team" [selected]' in ax["text"]
        assert "- text: Some text" in ax["text"]

    def test_limits_node_count_and_text_size(self):
        from backend.modules.browser_ax import normalize_aria_snapshot
        raw = [{"role": "list", "children": [
            {"role": "listitem", "name": f"Item {i}"} for i in range(50)
        ]}]
        small = normalize_aria_snapshot(raw, max_nodes=10)
        assert small["truncated"] is True and small["nodes"] == 10
        assert small["interactive"] == 0
        large = normalize_aria_snapshot(SAMPLE_RAW, max_chars=40)
        assert large["text_truncated"] is True
        assert "\n" in large["text"]
        assert large["text"].endswith("[ax tree truncated]") or "truncated" in large["text"]

    def test_catalog_fallback_builds_ax_shaped_tree(self):
        from backend.modules.browser_ax import build_catalog_ax
        ax = build_catalog_ax([
            {"ref": "@e1", "tag": "a", "role": "", "name": "Home",
             "href": "https://example.com/"},
            {"ref": "@e2", "tag": "input", "role": "", "type": "checkbox",
             "name": "Accept", "checked": True, "states": {"expanded": True}},
            {"ref": "@e3", "tag": "input", "role": "", "type": "email",
             "name": "Email"},
        ])
        assert ax["source"] == "catalog-fallback"
        roles = [n["role"] for n in ax["tree"]]
        assert roles == ["link", "checkbox", "textbox"]
        assert ax["tree"][0]["states"]["url"].endswith("example.com/")
        assert ax["tree"][1]["states"]["checked"] is True
        assert ax["tree"][1]["states"]["expanded"] is True
        assert ax["interactive"] == 3

    def test_scrub_ax_hides_pii_everywhere(self):
        from backend.modules.browser_ax import normalize_aria_snapshot, scrub_ax
        from backend.modules.web_extract import scrub_pii
        raw = [{"role": "main", "children": [
            {"role": "text", "name": "bob@example.com"},
            {"role": "textbox", "name": "Email", "text": "call +44 20 7946 0958"},
        ]}]
        ax = normalize_aria_snapshot(raw)
        clean = scrub_ax(ax, lambda s: scrub_pii(s)[0])
        blob = str(clean)
        assert "bob@example.com" not in blob
        assert "7946" not in blob
        assert "[REDACTED:email]" in clean["text"]


class _AxFakePage:
    def __init__(self, with_ax=True):
        self.with_ax = with_ax
        self.url = "https://example.com/"
        if with_ax:
            self.accessibility_snapshot = self._ax

    async def _ax(self, **kwargs):
        return {
            "source": "playwright.aria_snapshot_json",
            "tree": [{"role": "main", "children": [
                {"role": "heading", "name": "Hello", "states": {"level": 1}},
                {"role": "textbox", "name": "Email bob@example.com",
                 "states": {"required": True}},
                {"role": "button", "name": "Go", "states": {"expanded": True}},
            ]}],
            "text": '- main:\n  - heading "Hello" [level=1]\n'
                    '  - textbox "Email bob@example.com" [required]\n'
                    '  - button "Go" [expanded]',
            "nodes": 4, "interactive": 2,
            "roles": ["button", "heading", "main", "textbox"],
            "truncated": False, "text_truncated": False,
        }

    async def goto(self, url):
        self.url = url

    async def current_url(self):
        return self.url

    async def snapshot(self):
        return {
            "url": self.url, "title": "Hello", "text": "body",
            "elements": [
                {"ref": "@e1", "tag": "button", "role": "button",
                 "name": "Go", "href": "", "states": {"expanded": True}},
                {"ref": "@e2", "tag": "div", "role": "menuitem",
                 "name": "Export bob@example.com", "href": "",
                 "states": {"selected": True}},
            ],
        }


class TestSessionAxSnapshot:
    def test_snapshot_includes_computed_ax_and_scrubs_pii(self):
        from backend.modules.browser_agent import BrowserAgentSession
        s = BrowserAgentSession("bs-ax", _AxFakePage(True), allow_domains=["example.com"],
                                require_approval=False, scrub_pii=True)
        state = run(s.snapshot())
        ax = state["ax"]
        assert ax["source"] == "playwright.aria_snapshot_json"
        assert ax["nodes"] == 4 and ax["interactive"] == 2
        assert state["ax_tree"] == ax["text"]
        blob = str(state)
        assert "bob@example.com" not in blob
        assert "[REDACTED_EMAIL]" in ax["text"]
        # ARIA states on catalog elements survive and are scrubbed.
        assert state["elements"][0]["states"] == {"expanded": True}
        assert state["elements"][1]["role"] == "menuitem"
        assert state["elements"][1]["states"] == {"selected": True}

    def test_catalog_fallback_when_adapter_has_no_ax(self):
        from backend.modules.browser_agent import BrowserAgentSession
        s = BrowserAgentSession("bs-ax", _AxFakePage(False), allow_domains=["example.com"],
                                require_approval=False, scrub_pii=True)
        state = run(s.snapshot())
        assert state["ax"]["source"] == "catalog-fallback"
        assert "button" in state["ax"]["roles"] and "menuitem" in state["ax"]["roles"]
        assert 'button "Go"' in state["ax_tree"]

    def test_mcp_full_render_includes_computed_ax_and_states(self):
        from backend.mcp_tools.browser_sessions import _render_full
        text = _render_full({
            "title": "T", "url": "https://example.com/", "count": 1,
            "elements": [{"ref": "@e1", "tag": "button", "name": "Go",
                          "states": {"expanded": True}}],
            "text": "body",
            "ax": {"source": "playwright.aria_snapshot_json", "nodes": 2,
                   "interactive": 1,
                   "text": '- main:\n  - button "Go" [expanded]'},
        })
        assert "Computed accessibility tree" in text
        assert 'button "Go" [expanded]' in text
        assert "expanded=True" in text


@pytest.mark.skipif(importlib.util.find_spec("playwright") is None,
                    reason="playwright not installed")
def test_live_computed_ax_and_aria_roles_states(tmp_path):
    from backend.bench.browser_tasks import FixtureServer
    from backend.modules.browser_agent_service import get_browser_agent_service

    srv = FixtureServer().start()
    svc = get_browser_agent_service()

    async def go():
        s = await svc.open(allow_domains=["127.0.0.1"], require_approval=False,
                           scrub_pii=True, allow_private=True,
                           network_mode="offline")
        try:
            await s.navigate(srv.base_url + "/aria")
            state = await s.snapshot()
            ax = state["ax"]
            assert ax["source"] == "playwright.aria_snapshot_json"
            assert ax["nodes"] > 10
            text = ax["text"]
            assert 'heading "Accessible Page" [level=1]' in text
            assert 'textbox "Email address"' in text and "required" in text
            assert 'checkbox "Accept terms" [checked]' in text
            assert 'button "Filters" [expanded]' in text
            assert 'dialog "Cookie consent"' in text
            assert 'combobox "Plan"' in text and 'option "Team" [selected]' in text
            assert 'slider "Volume"' in text
            assert "Saved successfully" in text
            assert "Hidden from AX tree" not in text
            assert "bob@example.com" not in str(state)
            # Catalog now includes ARIA widgets beyond the old five-tag set
            # and carries computed states.
            elems = state["elements"]
            roles = {e.get("role") for e in elems}
            assert "menuitem" in roles
            assert any(e.get("tag") == "summary" for e in elems)
            assert any("contenteditable" in str(e.get("states") or {})
                       or e.get("states", {}).get("editable") for e in elems)
            checkbox = next(e for e in elems if e.get("tag") == "input"
                            and e.get("type") == "checkbox")
            assert checkbox["states"]["checked"] is True
            filters = next(e for e in elems if e.get("name") == "Filters")
            assert filters["states"]["expanded"] is True
        finally:
            await svc.close(s.id)
            try:
                from backend.modules.browser import close_shared_browser as _close
                await _close()
            except Exception:
                pass
            srv.stop()

    try:
        run(go())
    except Exception as exc:
        if any(m in str(exc).lower() for m in (
                "executable doesn't exist", "playwright", "browser")):
            pytest.skip(f"Chromium not installed: {exc}")
        raise
