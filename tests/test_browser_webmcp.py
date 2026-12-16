"""Tests for WebMCP page-declared tool discovery/execution."""
from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


class TestWebMcpNormalization:
    def test_tool_normalization_bounds_and_validation(self):
        from backend.modules.browser_webmcp import (
            normalize_webmcp_result,
            normalize_webmcp_tools,
        )

        raw = [
            {
                "name": "lookup_code",
                "description": "d" * 900,
                "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}}},
                "annotations": {
                    "readOnly": True, "consequential": False,
                    "untrustedContent": "yes-not-bool", "extra": True,
                },
            },
            {"name": "bad name with spaces", "description": "dropped"},
            {"name": "x" * 129, "description": "too long name"},
            {"name": "big_schema", "inputSchema": {"type": "object", "x": "y" * 9000}},
            {"name": "lookup_code", "description": "duplicate in same frame"},
        ]
        tools = normalize_webmcp_tools(raw, frame_url="http://x/", frame_index=0)
        names = [t["name"] for t in tools]
        assert names == ["big_schema", "lookup_code"]
        lookup = next(t for t in tools if t["name"] == "lookup_code")
        assert len(lookup["description"]) == 501 and lookup["description"].endswith("…")
        assert lookup["annotations"] == {"readOnly": True, "consequential": False}
        assert lookup["untrusted"] is True and lookup["frame"] == 0
        big = next(t for t in tools if t["name"] == "big_schema")
        assert big["inputSchema"] is None

        res = normalize_webmcp_result({
            "content": [{"type": "text", "text": "CODE-1"}], "isError": False,
        })
        assert res["content"][0]["text"] == "CODE-1"
        scalar = normalize_webmcp_result("plain result")
        assert scalar["value"] == "plain result"
        assert scalar["content"][0]["text"] == "plain result"

    def test_name_argument_validation(self):
        from backend.modules.browser_webmcp import (
            validate_webmcp_arguments,
            validate_webmcp_name,
        )

        assert validate_webmcp_name("lookup_code")[0] is True
        assert validate_webmcp_name("a" * 128)[0] is True
        assert validate_webmcp_name("")[0] is False
        assert validate_webmcp_name("a" * 129)[0] is False
        assert validate_webmcp_name("bad/name")[0] is False
        assert validate_webmcp_name("ok.name-1")[0] is True
        assert validate_webmcp_arguments({"q": "x"})[0] is True
        assert validate_webmcp_arguments(["not", "dict"])[0] is False
        assert validate_webmcp_arguments({"blob": "x" * 40000})[0] is False


class _FakeWebMcpPage:
    def __init__(self, tools=None, result=None, executable=True):
        self._tools = tools or []
        self._result = result if result is not None else {
            "content": [{"type": "text", "text": "ok bob@example.com"}],
        }
        self.calls = []
        self.network_policy = None
        if not executable:
            # Adapter without WebMCP methods (older/custom adapter).
            self.webmcp_tools = None
            self.webmcp_call = None

    async def webmcp_tools(self, *, timeout_ms=3000):
        return {"supported": True, "tools": list(self._tools),
                "errors": [], "count": len(self._tools)}

    async def webmcp_call(self, name, arguments, *, timeout_ms=10000):
        self.calls.append((name, arguments))
        return {"name": name, "frame": 0, "frame_url": "http://x.test/",
                "result": self._result}


class TestWebMcpSessionRails:
    def _session(self, page, *, require_approval=False):
        from backend.modules.browser_agent import BrowserAgentSession

        return BrowserAgentSession(
            "w1", page, allow_domains=["x.test"],
            require_approval=require_approval, scrub_pii=True,
        )

    def test_list_and_call_scrub_and_receipt(self):
        tool = {
            "name": "lookup_code", "description": "Look up bob@example.com",
            "inputSchema": {"type": "object"}, "annotations": {},
            "frame_url": "http://x.test/", "untrusted": True,
        }
        page = _FakeWebMcpPage(tools=[tool])
        session = self._session(page)
        listed = asyncio.run(session.webmcp_tools())
        assert listed["supported"] is True and listed["count"] == 1
        assert "bob@example.com" not in listed["tools"][0]["description"]
        assert session.steps[-1].action == "webmcp_list"

        out = asyncio.run(session.webmcp_call("lookup_code", {"q": "x"}))
        assert out["outcome"] == "ok" and out["name"] == "lookup_code"
        assert out["untrusted"] is True
        assert "bob@example.com" not in json.dumps(out["result"])
        assert page.calls == [("lookup_code", {"q": "x"})]
        last = session.steps[-1]
        assert last.action == "webmcp_call" and last.outcome == "ok"
        assert "bob@example.com" not in last.detail

    def test_approval_gates_and_unknown_tool(self):
        from backend.modules.browser_agent_errors import SessionRefused

        tool = {
            "name": "delete_all", "description": "deletes",
            "inputSchema": None,
            "annotations": {"consequential": True},
            "frame_url": "http://x.test/", "untrusted": True,
        }
        page = _FakeWebMcpPage(tools=[tool])
        session = self._session(page, require_approval=False)
        with pytest.raises(SessionRefused) as exc:
            asyncio.run(session.webmcp_call("delete_all", {}))
        assert exc.value.reason == "approval_required"
        assert page.calls == []
        assert session.steps[-1].outcome == "blocked"

        out = asyncio.run(session.webmcp_call(
            "delete_all", {}, approve=True,
        ))
        assert out["outcome"] == "ok"
        assert page.calls == [("delete_all", {})]

        # Session-wide approval gate applies even to non-consequential tools.
        plain = dict(tool, name="read_only", annotations={"readOnly": True})
        page2 = _FakeWebMcpPage(tools=[plain])
        session2 = self._session(page2, require_approval=True)
        with pytest.raises(SessionRefused) as gate:
            asyncio.run(session2.webmcp_call("read_only", {}))
        assert gate.value.reason == "approval_required"

        # Unknown tool / invalid names / invalid arguments are explicit refusals.
        with pytest.raises(SessionRefused) as unknown:
            asyncio.run(session.webmcp_call("missing", {}))
        assert unknown.value.reason == "unknown_tool"
        with pytest.raises(SessionRefused) as badname:
            asyncio.run(session.webmcp_call("bad name", {}))
        assert badname.value.reason == "invalid_tool_name"
        with pytest.raises(SessionRefused) as badargs:
            asyncio.run(session.webmcp_call("delete_all", ["not", "dict"]))
        assert badargs.value.reason == "invalid_arguments"

    def test_adapter_without_webmcp_degrades_cleanly(self):

        session = self._session(_FakeWebMcpPage(executable=False))
        listed = asyncio.run(session.webmcp_tools())
        assert listed == {
            "supported": False, "count": 0, "tools": [], "errors": [],
        }


class TestWebMcpMcpWrapperAndRoutes:
    def test_mcp_tool_lists_and_calls(self, monkeypatch):
        from backend.mcp_tools import _shared
        from backend.mcp_tools.browser_sessions import browser_session_webmcp

        calls = []

        async def fake_engine(method, path, json_data=None, timeout=60.0):
            calls.append((method, path, json_data))
            if path.endswith("/webmcp"):
                return {
                    "supported": True, "count": 1,
                    "tools": [{
                        "name": "lookup_code", "description": "Look up code",
                        "inputSchema": {"type": "object",
                                        "properties": {"q": {"type": "string"}}},
                        "annotations": {"readOnly": True}, "frame_url": "http://x/",
                    }],
                    "errors": [],
                }
            return {
                "outcome": "ok", "name": "lookup_code",
                "frame_url": "http://x/",
                "result": {"content": [{"type": "text", "text": "CODE-1"}]},
                "untrusted": True,
            }

        monkeypatch.setattr(_shared, "call_engine", fake_engine)
        listed = asyncio.run(browser_session_webmcp("s1"))
        assert "1 page tool(s)" in listed and "`lookup_code`" in listed
        assert "readOnly" in listed and "Look up code" in listed
        called = asyncio.run(browser_session_webmcp(
            "s1", action="call", name="lookup_code",
            arguments='{"q": "x"}', approve=True,
        ))
        assert "WebMCP `lookup_code` — ok" in called and "CODE-1" in called
        assert calls[-1][1] == "/browser/sessions/s1/webmcp/call"
        assert calls[-1][2] == {
            "name": "lookup_code", "arguments": {"q": "x"}, "approve": True,
        }
        assert "not valid JSON" in asyncio.run(browser_session_webmcp(
            "s1", action="call", name="lookup_code", arguments="{bad",
        ))
        assert "action must be" in asyncio.run(browser_session_webmcp(
            "s1", action="other",
        ))

    def test_engine_registers_webmcp_routes(self):
        from backend.engine import app

        paths = set(app.openapi()["paths"].keys())
        assert "/browser/sessions/{session_id}/webmcp" in paths
        assert "/browser/sessions/{session_id}/webmcp/call" in paths


def _webmcp_html() -> str:
    return """<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>WebMCP Fixture</title></head><body><h1>WebMCP Fixture</h1>
<script>
(function () {
  if (!document.modelContext || !document.modelContext.registerTool) return;
  var ac = new AbortController();
  document.modelContext.registerTool({
    name: "lookup_code",
    description: "Look up a code in the page registry",
    inputSchema: {type: "object", properties: {query: {type: "string"}}, required: ["query"]},
    annotations: {readOnlyHint: true},
    execute: async function (args) {
      return {content: [{type: "text", text: "WEBMCP-CODE:" + ((args && args.query) || "")}]};
    }
  }, {signal: ac.signal});
})();
</script></body></html>"""


class _WebMcpHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body = _webmcp_html().encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):  # noqa: A002
        return


def test_live_chromium_webmcp_discovery_and_call():
    from backend.modules.browser import close_shared_browser
    from backend.modules.browser_agent import (
        reset_browser_agent_service,
    )
    from backend.modules.browser_agent_errors import SessionRefused
    from backend.modules.browser_agent_service import get_browser_agent_service

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _WebMcpHandler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    reset_browser_agent_service()
    svc = get_browser_agent_service()

    async def go():
        session = await svc.open(
            allow_domains=["127.0.0.1"], require_approval=False,
            allow_private=True, scrub_pii=True, network_mode="offline",
            privacy_level="standard",
        )
        try:
            await session.navigate(url)
            listed = await session.webmcp_tools()
            assert listed["supported"] is True, listed
            names = [t["name"] for t in listed["tools"]]
            assert "lookup_code" in names
            tool = next(t for t in listed["tools"] if t["name"] == "lookup_code")
            assert tool["untrusted"] is True
            assert "readOnly" in tool["annotations"]
            out = await session.webmcp_call(
                "lookup_code", {"query": "ALPHA"},
            )
            assert out["outcome"] == "ok"
            text = json.dumps(out["result"])
            assert "WEBMCP-CODE:ALPHA" in text
            with pytest.raises(SessionRefused) as exc:
                await session.webmcp_call("missing_tool", {})
            assert exc.value.reason == "unknown_tool"
        finally:
            try:
                await svc.close(session.id)
            except Exception:  # noqa: BLE001 - cleanup best-effort
                pass
            await close_shared_browser()
            reset_browser_agent_service()

    try:
        try:
            asyncio.run(go())
        except Exception as exc:  # browser binary missing in some environments
            msg = str(exc).lower()
            if any(m in msg for m in (
                    "executable doesn't exist", "playwright", "browser")):
                pytest.skip(f"Chromium unavailable: {exc}")
            raise
    finally:
        srv.shutdown()
        srv.server_close()
