"""Tests for select/press/check/uncheck/hover primitives through act + browser_task.

Covers dispatch, ref-identity revalidation, risk/approval gates, receipts and
captured-step redaction on catalog refs and selector dispatch, plus browser_task
action forwarding.
"""

from __future__ import annotations

import asyncio

import pytest

from backend.modules.browser_agent import BrowserAgentSession
from backend.modules.browser_agent_errors import SessionRefused


def run(coro):
    return asyncio.run(coro)


class RichFakePage:
    def __init__(self):
        self.url = "https://example.com/form"
        self.calls: list[tuple] = []
        self.live: dict | None = None

    async def goto(self, url: str) -> None:
        self.url = url

    async def current_url(self) -> str:
        return self.url

    async def snapshot(self) -> dict:
        return {
            "url": self.url, "title": "Form", "text": "Form page",
            "elements": [
                {"ref": "@e1", "tag": "select", "role": "", "type": "select-one",
                 "name": "Plan", "href": "", "value": ""},
                {"ref": "@e2", "tag": "input", "role": "", "type": "checkbox",
                 "name": "Accept terms", "href": "", "value": ""},
                {"ref": "@e3", "tag": "button", "role": "", "type": "button",
                 "name": "Continue", "href": "", "value": ""},
                {"ref": "@e4", "tag": "input", "role": "", "type": "search",
                 "name": "Search products", "href": "", "value": ""},
            ],
        }

    async def describe_ref(self, ref: str):
        if self.live is not None:
            return self.live
        mapping = {
            "@e1": {"tag": "select", "role": "", "name": "Plan"},
            "@e2": {"tag": "input", "role": "", "name": "Accept terms"},
            "@e3": {"tag": "button", "role": "", "name": "Continue"},
            "@e4": {"tag": "input", "role": "", "name": "Search products"},
        }
        return mapping.get(ref)

    async def select_option(self, ref, value, *, timeout_ms=10000):
        self.calls.append(("select_option", ref, value, timeout_ms))

    async def press(self, ref, key, *, timeout_ms=10000):
        self.calls.append(("press", ref, key, timeout_ms))

    async def check(self, ref, checked=True, *, timeout_ms=10000):
        self.calls.append(("check", ref, checked, timeout_ms))

    async def hover(self, ref, *, timeout_ms=10000):
        self.calls.append(("hover", ref, timeout_ms))

    async def select_selector(self, selector, value, *, timeout_ms=10000):
        self.calls.append(("select_selector", selector, value, timeout_ms))

    async def press_selector(self, selector, key, *, timeout_ms=10000):
        self.calls.append(("press_selector", selector, key, timeout_ms))

    async def check_selector(self, selector, checked=True, *, timeout_ms=10000):
        self.calls.append(("check_selector", selector, checked, timeout_ms))

    async def hover_selector(self, selector, *, timeout_ms=10000):
        self.calls.append(("hover_selector", selector, timeout_ms))

    async def click_selector(self, selector, *, timeout_ms=10000):
        self.calls.append(("click_selector", selector, timeout_ms))

    async def fill_selector(self, selector, text, *, timeout_ms=10000):
        self.calls.append(("fill_selector", selector, text, timeout_ms))


def session(require_approval: bool = False, page: RichFakePage | None = None):
    page = page or RichFakePage()
    s = BrowserAgentSession(
        "bs-primitives", page, allow_domains=["example.com"],
        require_approval=require_approval, scrub_pii=True,
    )
    run(s.snapshot())  # populate catalog + last_url
    s.recording = True  # capture action recordings for assertions
    return s, page


class TestActCatalogPrimitives:
    def test_select_dispatches_by_ref_and_records_step(self):
        s, page = session()
        out = run(s.act("select", "@e1", value="Team", timeout=1500))
        assert out["outcome"] == "ok"
        assert page.calls == [("select_option", "@e1", "Team", 1500)]
        assert s.steps[-1].action == "select" and s.steps[-1].outcome == "ok"
        assert "Team" in s.steps[-1].detail
        assert s.recorded_steps[-1] == {
            "action": "select", "target": "Plan", "ref": "@e1", "value": "Team"}

    def test_select_accepts_text_fallback_and_redacts_pii(self):
        s, page = session()
        run(s.act("select", "@e1", text="bob@example.com"))
        assert page.calls[0][2] == "bob@example.com"
        assert "bob@example.com" not in s.steps[-1].detail
        assert s.recorded_steps[-1]["value"] == "[REDACTED_EMAIL]"

    def test_select_rejects_wrong_target_and_empty_value(self):
        s, page = session()
        with pytest.raises(SessionRefused) as e:
            run(s.act("select", "@e3", value="Team"))  # button
        assert e.value.reason == "invalid_target"
        with pytest.raises(SessionRefused) as e:
            run(s.act("select", "@e1", value="  "))
        assert e.value.reason == "invalid_step"
        assert page.calls == []
        assert [st.outcome for st in s.steps if st.action == "select"] == ["blocked", "blocked"]

    def test_select_risk_checks_option_value(self):
        s, page = session()
        with pytest.raises(SessionRefused) as e:
            run(s.act("select", "@e1", value="Delete workspace"))
        assert e.value.reason == "approval_required"
        assert page.calls == []
        run(s.act("select", "@e1", value="Delete workspace", approve=True))
        assert page.calls[-1][0] == "select_option"

    def test_select_respects_session_approval(self):
        s, page = session(require_approval=True)
        with pytest.raises(SessionRefused) as e:
            run(s.act("select", "@e1", value="Team"))
        assert e.value.reason == "approval_required"
        run(s.act("select", "@e1", value="Team", approve=True))
        assert page.calls[-1][0] == "select_option"

    def test_select_revalidates_live_identity(self):
        s, page = session()
        page.live = {"tag": "select", "role": "", "name": "Other select"}
        with pytest.raises(SessionRefused) as e:
            run(s.act("select", "@e1", value="Team"))
        assert e.value.reason == "stale_ref"
        assert page.calls == []
        assert s.steps[-1].outcome == "blocked"

    def test_press_defaults_to_enter_and_honours_key(self):
        s, page = session()
        run(s.act("press", "@e4"))
        assert page.calls[-1][:3] == ("press", "@e4", "Enter")
        run(s.act("press", "@e4", key="Tab", timeout=900))
        assert page.calls[-1] == ("press", "@e4", "Tab", 900)
        assert s.recorded_steps[-1] == {
            "action": "press", "target": "Search products", "ref": "@e4", "key": "Tab"}

    def test_press_risky_key_gated(self):
        s, page = session()
        with pytest.raises(SessionRefused) as e:
            run(s.act("press", "@e4", key="Delete"))
        assert e.value.reason == "approval_required"
        assert page.calls == []

    def test_check_uncheck_and_hover(self):
        s, page = session(require_approval=True)
        with pytest.raises(SessionRefused) as e:
            run(s.act("check", "@e2"))
        assert e.value.reason == "approval_required"
        run(s.act("check", "@e2", approve=True))
        run(s.act("uncheck", "@e2", approve=True))
        assert page.calls[-2][:3] == ("check", "@e2", True)
        assert page.calls[-1][:3] == ("check", "@e2", False)
        assert s.recorded_steps[-2]["action"] == "check"
        assert s.recorded_steps[-1]["action"] == "uncheck"

        # Hover is non-mutating and exempt from the session approval gate.
        run(s.act("hover", "@e3"))
        assert page.calls[-1][:2] == ("hover", "@e3")
        assert s.steps[-1].action == "hover"

    def test_check_rejects_non_toggle(self):
        s, page = session()
        with pytest.raises(SessionRefused) as e:
            run(s.act("check", "@e3"))
        assert e.value.reason == "invalid_target"
        assert page.calls == []


class TestActSelectorPrimitives:
    @pytest.mark.parametrize("action,kwargs,expected", [
        ("select", {"value": "Team"}, ("select_selector", "select#plan", "Team")),
        ("press", {"key": "Enter"}, ("press_selector", "select#plan", "Enter")),
        ("check", {}, ("check_selector", "select#plan", True)),
        ("uncheck", {}, ("check_selector", "select#plan", False)),
        ("hover", {}, ("hover_selector", "select#plan")),
    ])
    def test_selector_verbs_require_approval_and_dispatch(self, action, kwargs, expected):
        s, page = session()
        with pytest.raises(SessionRefused) as e:
            run(s.act(action, "", selector="select#plan", **kwargs))
        assert e.value.reason == "approval_required"
        assert page.calls == []
        out = run(s.act(action, "", selector="select#plan", approve=True, **kwargs))
        assert out["outcome"] == "ok"
        assert page.calls[-1][:len(expected)] == expected
        assert s.recorded_steps[-1]["action"] == action
        assert s.recorded_steps[-1]["selector"] == "select#plan"

    def test_selector_select_redacts_capture_and_requires_value(self):
        s, page = session()
        with pytest.raises(SessionRefused) as e:
            run(s.act("select", "", selector="#plan", approve=True))
        assert e.value.reason == "invalid_step"
        run(s.act("select", "", selector="#plan", value="bob@example.com", approve=True))
        assert s.recorded_steps[-1]["value"] == "[REDACTED_EMAIL]"
        assert "bob@example.com" not in (s.steps[-1].detail or "")


class _TaskSession:
    id = "bs-task"
    last_url = "https://example.com/"

    def __init__(self):
        self.calls: list[dict] = []
        self.catalog = {"@e1": {"name": "Plan"}}

    async def navigate(self, url):
        self.last_url = url

    async def snapshot(self):
        return {
            "url": self.last_url, "title": "Example", "text": "Form page",
            "elements": [
                {"ref": "@e1", "tag": "select", "role": "", "name": "Plan",
                 "value": "", "type": "select-one"},
                {"ref": "@e2", "tag": "input", "role": "", "name": "Accept terms",
                 "value": "", "type": "checkbox"},
                {"ref": "@e3", "tag": "button", "role": "", "name": "Continue",
                 "value": "", "type": "button"},
            ],
        }

    async def act(self, action, ref, **kwargs):
        self.calls.append({"action": action, "ref": ref, **kwargs})


class _Service:
    def __init__(self, session):
        self.session = session
        self.closed = []

    async def open(self, **kwargs):
        return self.session

    async def close(self, session_id):
        self.closed.append(session_id)


class _Replies:
    def __init__(self, replies):
        self.replies = list(replies)
        self.i = 0

    async def chat(self, *args, **kwargs):
        reply = self.replies[min(self.i, len(self.replies) - 1)]
        self.i += 1
        return type("Resp", (), {"content": reply})()


class TestBrowserTaskVerbForwarding:
    def test_select_press_check_hover_forwarded(self, monkeypatch):
        import backend.llm as llm_mod
        import backend.modules.browser_agent as agent_mod
        from backend.agent.builtin_tools import _BROWSER_TASK_PROMPT, browser_task

        session = _TaskSession()
        service = _Service(session)
        replies = [
            '{"action": "select", "ref": "@e1", "value": "Team", "reason": "pick"}',
            '{"action": "press", "ref": "@e3", "key": "Enter", "reason": "go"}',
            '{"action": "check", "ref": "@e2", "reason": "accept"}',
            '{"action": "uncheck", "ref": "@e2", "reason": "undo"}',
            '{"action": "hover", "ref": "@e3", "reason": "peek"}',
            '{"action": "done", "answer": "done"}',
        ]
        monkeypatch.setattr(agent_mod, "get_browser_agent_service", lambda: service)
        monkeypatch.setattr(llm_mod, "get_default", lambda: _Replies(replies))
        result = run(browser_task("https://example.com/", "finish the form"))
        assert result["status"] == "done" and result["answer"] == "done"
        assert session.calls[0] == {
            "action": "select", "ref": "@e1", "value": "Team"}
        assert session.calls[1] == {
            "action": "press", "ref": "@e3", "key": "Enter"}
        assert session.calls[2] == {"action": "check", "ref": "@e2"}
        assert session.calls[3] == {"action": "uncheck", "ref": "@e2"}
        assert session.calls[4] == {"action": "hover", "ref": "@e3"}
        # Prompt advertises the expanded catalog verbs.
        for verb in ("select", "press", "check", "uncheck", "hover"):
            assert f'"action": "{verb}"' in _BROWSER_TASK_PROMPT


class TestRestAndMcpForwarding:
    def test_act_request_accepts_value_and_key(self):
        from backend.routes.browser_sessions import ActRequest
        req = ActRequest(action="select", ref="@e1", value="Team")
        assert req.value == "Team" and req.key == ""
        req2 = ActRequest(action="press", ref="@e2", key="Enter")
        assert req2.key == "Enter"

    def test_mcp_browser_session_act_forwards_value_and_key(self, monkeypatch):
        from backend.mcp_tools import _shared
        from backend.mcp_tools.browser_sessions import browser_session_act
        calls = []

        async def fake(method, path, json_data=None, timeout=60.0):
            calls.append({"method": method, "path": path, "json": json_data})
            return {"outcome": "ok", "url": "https://example.com/",
                    "step": {"seq": 1}}

        monkeypatch.setattr(_shared, "call_engine", fake)
        out = run(browser_session_act("bs-1", "select", "@e1", value="Team"))
        assert out.startswith("ok —")
        assert calls[-1]["json"]["value"] == "Team"
        run(browser_session_act("bs-1", "press", "@e2", key="Tab"))
        assert calls[-1]["json"]["key"] == "Tab"
        # Defaults omitted when empty (keeps the wire payload unchanged).
        run(browser_session_act("bs-1", "click", "@e3"))
        assert "value" not in calls[-1]["json"] and "key" not in calls[-1]["json"]

