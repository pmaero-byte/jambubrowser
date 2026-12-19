"""Snapshot generation/ref versioning fences stale refs before dispatch."""
from __future__ import annotations

import asyncio

import pytest

from backend.modules.browser_agent import BrowserAgentSession, SessionRefused
from backend.modules.browser_debug import compact_observation


def run(coro):
    return asyncio.run(coro)


class FakePage:
    def __init__(self, elements=None):
        self.url = "https://example.com/"
        self.elements = list(elements or [])
        self.clicks: list[str] = []
        self.gotos: list[str] = []

    async def goto(self, url: str) -> None:
        self.gotos.append(url)
        self.url = url

    async def snapshot(self) -> dict:
        return {"url": self.url, "title": "Fake", "elements": self.elements, "text": ""}

    async def current_url(self) -> str:
        return self.url

    async def click(self, ref: str) -> None:
        self.clicks.append(ref)
        target = next((e for e in self.elements if e.get("ref") == ref), None)
        if target and str(target.get("href") or "").startswith("http"):
            self.url = target["href"]


ELEMENTS = [
    {"ref": "@e1", "tag": "a", "role": "", "type": "", "name": "Home",
     "href": "https://example.com/next"},
    {"ref": "@e2", "tag": "button", "role": "", "type": "", "name": "Save",
     "href": ""},
    {"ref": "@e3", "tag": "button", "role": "", "type": "", "name": "Delete account",
     "href": ""},
]


def make_session(elements=None, **kwargs):
    page = FakePage(list(ELEMENTS if elements is None else elements))
    session = BrowserAgentSession(
        "bs-generation", page, allow_domains=["example.com"],
        require_approval=True, **kwargs,
    )
    return session, page


class TestGenerationBasics:
    def test_each_snapshot_advances_generation_and_act_echoes_it(self):
        session, page = make_session()
        assert session.generation == 0
        assert session.info()["generation"] == 0

        first = run(session.snapshot())
        assert first["generation"] == 1
        second = run(session.snapshot())
        assert second["generation"] == 2
        assert session.info()["generation"] == 2

        out = run(session.act("click", "@e2", approve=True, generation=2))
        assert out["generation"] == 2
        assert page.clicks == ["@e2"]

        compact = run(session.snapshot(compact=True))
        assert compact["generation"] == 3

    def test_compact_observation_preserves_generation(self):
        session, _ = make_session()
        state = run(session.snapshot())
        view = compact_observation(state)
        assert view["generation"] == state["generation"] == 1
        assert "generation 1" in __import__(
            "backend.mcp_tools.browser_sessions", fromlist=["_render_compact"],
        )._render_compact(view)

    def test_stale_generation_is_refused_even_when_ref_exists(self):
        """After a new snapshot reuses @e1, an old-generation caller must fail."""
        session, page = make_session()
        run(session.snapshot())                 # generation 1
        run(session.snapshot())                 # generation 2; @e1 re-issued
        with pytest.raises(SessionRefused) as exc:
            run(session.act("click", "@e2", approve=True, generation=1))
        assert exc.value.reason == "stale_ref"
        assert "generation 1" in exc.value.detail
        assert "2" in exc.value.detail
        assert page.clicks == []
        assert session.steps[-1].outcome == "blocked"

        ok = run(session.act("click", "@e2", approve=True, generation=2))
        assert ok["outcome"] == "ok"
        assert ok["generation"] == 2

    def test_legacy_omitted_generation_still_uses_live_identity_check(self):
        session, page = make_session()
        run(session.snapshot())
        out = run(session.act("click", "@e2", approve=True))
        assert out["outcome"] == "ok"
        assert page.clicks == ["@e2"]

    def test_stale_check_precedes_approval_gate(self):
        session, page = make_session()
        run(session.snapshot())                 # generation 1
        # @e3 is a risky "Delete account" button. A stale-generation call must
        # fail as stale_ref without asking for approval or opening a pending
        # approval descriptor.
        with pytest.raises(SessionRefused) as exc:
            run(session.act("click", "@e3", generation=0))
        assert exc.value.reason == "stale_ref"
        assert session.pending_approval is None
        assert page.clicks == []

        # At the current generation the normal approval rail still applies.
        with pytest.raises(SessionRefused) as exc2:
            run(session.act("click", "@e3", generation=1))
        assert exc2.value.reason == "approval_required"
        assert session.pending_approval is not None


class TestGenerationInvalidation:
    def test_navigate_fences_old_refs_and_next_snapshot_issues_new_generation(self):
        session, _page = make_session()
        run(session.snapshot())                 # generation 1
        nav = run(session.navigate("https://example.com/next"))
        assert nav["generation"] == 2
        assert session.catalog == {}

        with pytest.raises(SessionRefused) as exc:
            run(session.act("click", "@e2", approve=True))
        assert exc.value.reason == "unknown_ref"
        with pytest.raises(SessionRefused) as stale:
            run(session.act("click", "@e2", approve=True, generation=1))
        assert stale.value.reason == "stale_ref"

        fresh = run(session.snapshot())
        assert fresh["generation"] == 3
        ok = run(session.act("click", "@e2", approve=True, generation=3))
        assert ok["generation"] == 3

    def test_click_navigation_advances_generation_and_invalidates_catalog(self):
        session, page = make_session()
        run(session.snapshot())                 # generation 1
        out = run(session.act("click", "@e1", approve=True, generation=1))
        assert page.url == "https://example.com/next"
        assert out["generation"] == 2
        assert session.catalog == {}
        with pytest.raises(SessionRefused) as exc:
            run(session.act("click", "@e2", approve=True, generation=1))
        assert exc.value.reason == "stale_ref"

    def test_batch_generation_guard_and_echo(self):
        session, page = make_session()
        run(session.snapshot())                 # generation 1
        out = run(session.act_many(
            [{"action": "click", "ref": "@e2"}],
            approve=True, generation=1,
        ))
        assert out["ok"] is True
        assert out["generation"] == 1
        assert page.clicks == ["@e2"]

        run(session.snapshot())                 # generation 2
        with pytest.raises(SessionRefused) as exc:
            run(session.act_many(
                [{"action": "click", "ref": "@e2"}],
                approve=True, generation=1,
            ))
        assert exc.value.reason == "stale_ref"
        assert page.clicks == ["@e2"]           # no act ran
        assert session.steps[-1].action == "act_batch"
        assert session.steps[-1].outcome == "blocked"

        ok = run(session.act_many(
            [{"action": "click", "ref": "@e2"}],
            approve=True, generation=2,
        ))
        assert ok["ok"] is True and ok["generation"] == 2
        assert page.clicks == ["@e2", "@e2"]


class TestMcpGeneration:
    def test_snapshot_renderers_show_generation(self, monkeypatch):
        from backend.mcp_tools import _shared
        from backend.mcp_tools.browser_sessions import browser_session_snapshot

        async def fake(method, path, json_data=None, timeout=60.0):
            assert path == "/browser/sessions/bs-1/snapshot"
            if (json_data or {}).get("compact"):
                return {
                    "url": "https://example.com/", "title": "Page",
                    "generation": 4, "columns": ["ref", "name"],
                    "rows": [["@e1", "Home"]], "total": 1, "matched": 1,
                    "shown": 1, "hidden_omitted": 0, "tokens_estimate": 5,
                }
            return {
                "url": "https://example.com/", "title": "Page",
                "generation": 4, "count": 1,
                "elements": [{"ref": "@e1", "tag": "a", "name": "Home"}],
                "text": "",
            }

        monkeypatch.setattr(_shared, "call_engine", fake)
        full = run(browser_session_snapshot("bs-1"))
        compact = run(browser_session_snapshot("bs-1", compact=True))
        assert "generation 4" in full
        assert "generation 4" in compact

    def test_act_forwards_generation_and_reports_result_generation(self, monkeypatch):
        from backend.mcp_tools import _shared
        from backend.mcp_tools.browser_sessions import browser_session_act

        payloads = []

        async def fake(method, path, json_data=None, timeout=60.0):
            payloads.append(dict(json_data or {}))
            if (json_data or {}).get("generation") == 7:
                return {
                    "error": "Engine HTTP 403: stale_ref: ref belongs to snapshot "
                             "generation 7, current is 8 — call browser_session_snapshot again",
                    "error_code": "stale_ref", "error_status": 403,
                }
            return {"outcome": "ok", "url": "https://example.com/",
                    "generation": 8, "step": {"seq": 1}}

        monkeypatch.setattr(_shared, "call_engine", fake)
        out = run(browser_session_act("bs-1", "click", "@e1", approve=True,
                                      generation=8))
        assert payloads[-1]["generation"] == 8
        assert "generation 8" in out

        # Omitted/zero generation preserves the legacy wire payload.
        run(browser_session_act("bs-1", "click", "@e1", approve=True))
        assert "generation" not in payloads[-1]

        stale = run(browser_session_act("bs-1", "click", "@e1", approve=True,
                                        generation=7))
        assert isinstance(stale, _shared.ToolFailure)
        assert stale.code == "stale_ref"
        assert stale.retryable is False
        assert "snapshot" in stale.hint

    def test_batch_and_navigate_forward_and_render_generation(self, monkeypatch):
        from backend.mcp_tools import _shared
        from backend.mcp_tools.browser_sessions import (
            browser_session_act_batch,
            browser_session_navigate,
        )

        payloads = []

        async def fake(method, path, json_data=None, timeout=60.0):
            payloads.append(dict(json_data or {}))
            if path.endswith("/act_batch"):
                return {
                    "ok": True, "passed": 1, "count": 1,
                    "url": "https://example.com/", "generation": 6,
                    "results": [{"i": 0, "action": "click", "ok": True,
                                 "detail": "clicked"}],
                }
            return {"url": "https://example.com/next", "generation": 7,
                    "step": {"seq": 2}}

        monkeypatch.setattr(_shared, "call_engine", fake)
        batch = run(browser_session_act_batch(
            "bs-1", '[{"action":"click","ref":"@e1"}]', approve=True,
            generation=6,
        ))
        assert payloads[-1]["generation"] == 6
        assert "generation 6" in batch

        nav = run(browser_session_navigate("bs-1", "https://example.com/next"))
        assert "generation 7" in nav


class TestGenerationRoutes:
    @pytest.fixture
    def client(self, monkeypatch):
        from fastapi.testclient import TestClient

        from backend.engine import app
        from backend.modules import browser_agent

        browser_agent.reset_browser_agent_service()
        with TestClient(app) as c:
            yield c
        browser_agent.reset_browser_agent_service()

    def _install(self, monkeypatch):
        from backend.modules import browser_agent

        session, page = make_session()
        browser_agent.get_browser_agent_service()._sessions[session.id] = session
        return session, page

    def test_http_act_and_batch_reject_stale_generation(self, client, monkeypatch):
        session, page = self._install(monkeypatch)
        sid = session.id
        snap1 = client.get(f"/browser/sessions/{sid}/snapshot")
        assert snap1.status_code == 200
        assert snap1.json()["generation"] == 1
        snap2 = client.get(f"/browser/sessions/{sid}/snapshot")
        assert snap2.json()["generation"] == 2

        stale = client.post(f"/browser/sessions/{sid}/act", json={
            "action": "click", "ref": "@e2", "approve": True, "generation": 1,
        })
        assert stale.status_code == 403
        assert stale.json()["detail"]["reason"] == "stale_ref"
        assert page.clicks == []

        ok = client.post(f"/browser/sessions/{sid}/act", json={
            "action": "click", "ref": "@e2", "approve": True, "generation": 2,
        })
        assert ok.status_code == 200
        assert ok.json()["generation"] == 2
        assert page.clicks == ["@e2"]

        stale_batch = client.post(f"/browser/sessions/{sid}/act_batch", json={
            "actions": [{"action": "click", "ref": "@e2"}],
            "approve": True, "generation": 1,
        })
        assert stale_batch.status_code == 403
        assert stale_batch.json()["detail"]["reason"] == "stale_ref"
        assert page.clicks == ["@e2"]

        batch = client.post(f"/browser/sessions/{sid}/act_batch", json={
            "actions": [{"action": "click", "ref": "@e2"}],
            "approve": True, "generation": 2,
        })
        assert batch.status_code == 200
        assert batch.json()["generation"] == 2
        assert page.clicks == ["@e2", "@e2"]
