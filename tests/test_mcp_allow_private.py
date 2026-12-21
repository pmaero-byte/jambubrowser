"""MCP allow_private forwarding + typed blocked-navigation refusals.

Regression coverage for the live-local finding: opening a localhost session
through MCP primitives (no ``allow_private``) made ``navigate`` die with an
unhandled ``ERR_BLOCKED_BY_CLIENT`` 500. MCP open now forwards
``allow_private``, and a policy-aborted ``goto`` raises typed
``egress_policy`` instead.
"""
from __future__ import annotations

import asyncio

import pytest

from backend.modules.browser_agent import BrowserAgentSession
from backend.modules.browser_agent_errors import SessionRefused


def run(coro):
    return asyncio.run(coro)


class BlockedPage:
    def __init__(self, error=None):
        self.url = "about:blank"
        self.error = error or Exception(
            "Page.goto: net::ERR_BLOCKED_BY_CLIENT at http://127.0.0.1:8765/"
        )

    async def goto(self, url: str) -> None:
        raise self.error

    async def current_url(self) -> str:
        return self.url

    async def snapshot(self) -> dict:
        return {"url": self.url, "title": "", "elements": [], "text": ""}


def make_session(page=None):
    # allow_private=True passes the pre-navigation safety gate so the test
    # reaches page.goto(), where the request-level policy aborts it — the
    # live failure mode this regression covers.
    return BrowserAgentSession(
        "bs-blocked-nav", page or BlockedPage(),
        allow_domains=["127.0.0.1"], require_approval=False,
        allow_private=True,
    )


class TestBlockedNavigation:
    def test_blocked_client_error_becomes_typed_egress_policy(self):
        session = make_session()
        with pytest.raises(SessionRefused) as excinfo:
            run(session.navigate("http://127.0.0.1:8765/"))
        assert excinfo.value.reason == "egress_policy"
        assert "allow_private" in excinfo.value.detail
        # Recorded as a policy block, not a harness failure.
        assert session.steps[-1].action == "navigate"
        assert session.steps[-1].outcome == "blocked"
        assert "ERR_BLOCKED_BY_CLIENT" in (session.steps[-1].detail or "")

    def test_other_goto_errors_still_propagate(self):
        page = BlockedPage(Exception("net::ERR_CONNECTION_REFUSED"))
        session = make_session(page)
        with pytest.raises(Exception) as excinfo:
            run(session.navigate("http://127.0.0.1:8765/"))
        assert not isinstance(excinfo.value, SessionRefused)
        assert session.steps[-1].outcome == "failed"

    def test_egress_policy_is_classified_blocked(self):
        from backend.modules.browser_flow import (
            FLOW_BLOCKED_REASONS,
            classify_step_failure,
        )

        assert "egress_policy" in FLOW_BLOCKED_REASONS
        assert classify_step_failure("egress_policy") == "blocked"


class TestMcpAllowPrivateForwarding:
    def test_open_forwards_allow_private_only_when_true(self, monkeypatch):
        from backend.mcp_tools import _shared
        from backend.mcp_tools.browser_sessions import browser_session_open

        payloads = []

        async def fake(method, path, json_data=None, timeout=60.0):
            payloads.append((method, path, dict(json_data or {})))
            return {
                "session_id": "bs-1", "allow_domains": ["127.0.0.1"],
                "require_approval": True,
            }

        monkeypatch.setattr(_shared, "call_engine", fake)

        out = run(browser_session_open(
            "127.0.0.1", network_mode="online", allow_private=True,
        ))
        assert "Session bs-1 open" in out
        assert payloads[-1][2]["allow_private"] is True
        assert payloads[-1][2]["network_mode"] == "online"

        # Default preserves the legacy wire payload.
        run(browser_session_open("127.0.0.1", network_mode="online"))
        assert "allow_private" not in payloads[-1][2]

    def test_open_tool_schema_exposes_allow_private(self):
        import inspect

        from backend.mcp_tools.browser_sessions import browser_session_open

        params = inspect.signature(browser_session_open).parameters
        assert "allow_private" in params
        assert params["allow_private"].default is False
