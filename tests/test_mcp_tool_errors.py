"""Typed MCP tool errors: isError, stable codes, hints and Direct never-raise."""
from __future__ import annotations

import asyncio

import httpx
import pytest

from backend.mcp_tools import _shared
from backend.mcp_tools._shared import (
    ERROR_META_KEY,
    McpToolFailure,
    ToolFailure,
    engine_http_error,
    failure,
    guard_tool,
    parse_error_code,
)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def fresh_protocol_env(monkeypatch):
    monkeypatch.setenv("JAMBU_MCP_TOKEN", "tok")
    monkeypatch.delenv("JAMBU_MCP_PUBLIC_URL", raising=False)
    monkeypatch.delenv("JAMBU_MCP_RESOURCE_URI", raising=False)
    from backend.mcp_http import reset_session_manager

    reset_session_manager()
    yield
    reset_session_manager()


class TestEngineErrorMetadata:
    def test_http_refusal_dict_becomes_code_message_and_hint(self):
        out = engine_http_error(
            403,
            {"detail": {
                "reason": "approval_required",
                "message": "element looks irreversible (delete)",
            }},
        )
        assert out["error_code"] == "approval_required"
        assert out["error_status"] == 403
        assert "approval_required" in out["error"]
        assert "element looks irreversible" in out["error"]
        assert "retryable" not in out

        typed = _shared.engine_failure("Action refused/failed", out)
        assert isinstance(typed, str) and isinstance(typed, ToolFailure)
        assert typed.code == "approval_required"
        assert typed.retryable is False
        assert "operator approval" in typed.hint

    def test_http_503_is_retryable_and_string_detail_preserved(self):
        out = engine_http_error(503, {"detail": "backend overloaded"})
        assert out["error"] == "Engine HTTP 503: backend overloaded"
        assert out["error_code"] == "engine_unavailable"
        assert out["retryable"] is True

        typed = _shared.engine_failure("Call failed", out)
        assert typed.retryable is True
        assert "engine.py" in typed.hint

    def test_legacy_python_repr_reason_is_parsed(self):
        detail = (
            "Engine HTTP 403: {'reason': 'blocked_domain', "
            "'message': 'outside allowlist'}"
        )
        assert parse_error_code(detail, 403) == "blocked_domain"
        result = {"error": detail, "error_code": "blocked_domain"}
        typed = _shared.engine_failure("Snapshot failed", result)
        assert typed.code == "blocked_domain"
        assert "allowlist" in typed.hint

    def test_timeout_and_missing_engine_are_retryable(self, monkeypatch):
        class TimeoutClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def get(self, *a, **k):
                raise httpx.ReadTimeout("slow")

        monkeypatch.setattr(_shared, "make_async_client",
                            lambda **kw: TimeoutClient())
        out = run(_shared.call_engine("GET", "/health", timeout=1.5))
        assert out["error_code"] == "timeout"
        assert out["retryable"] is True
        typed = _shared.engine_failure("Health failed", out)
        assert typed.code == "timeout" and typed.retryable is True

        class ConnectClient(TimeoutClient):
            async def get(self, *a, **k):
                raise httpx.ConnectError("refused")

        monkeypatch.setattr(_shared, "make_async_client",
                            lambda **kw: ConnectClient())
        out2 = run(_shared.call_engine("GET", "/health"))
        assert out2["error_code"] == "engine_unavailable"
        assert out2["retryable"] is True

    def test_unsupported_method_is_typed_without_network(self):
        out = run(_shared.call_engine("PATCH", "/health"))
        assert out["error_code"] == "invalid_argument"
        assert "Unsupported method" in out["error"]


class TestDirectToolFailures:
    def test_direct_tool_returns_typed_string_and_never_raises(self, monkeypatch):
        from backend.mcp_tools.browser_sessions import browser_session_navigate

        async def fake(method, path, json_data=None, timeout=60.0):
            return {
                "error": "Engine HTTP 403: blocked_domain: outside allowlist",
                "error_code": "blocked_domain",
                "error_status": 403,
            }

        monkeypatch.setattr(_shared, "call_engine", fake)
        out = run(browser_session_navigate("bs-1", "https://evil.test/"))
        assert isinstance(out, str) and isinstance(out, ToolFailure)
        assert out.startswith("Navigate refused/failed: Engine HTTP 403")
        assert out.code == "blocked_domain"
        assert out.retryable is False
        assert "allow_domains" in out.hint

    def test_validation_failure_has_invalid_argument_code(self):
        from backend.mcp_tools.browser_sessions import browser_session_navigate

        out = run(browser_session_navigate("bs-1", "  "))
        assert isinstance(out, ToolFailure)
        assert out == "url is required."
        assert out.code == "invalid_argument"
        assert out.hint


class TestGuardedMcpCalls:
    def test_guard_preserves_direct_call_and_marks_mcp_error(self):
        calls = []

        async def tool(x: str = "") -> str:
            calls.append(x)
            return failure("bad input", code="invalid_argument")

        direct = run(tool("now"))
        assert isinstance(direct, str)
        assert direct == "bad input"
        assert calls == ["now"]

        guarded = guard_tool(tool)
        with pytest.raises(McpToolFailure) as raw_exc:
            run(guarded("now"))
        assert raw_exc.value.code == "invalid_argument"

        from mcp.server.fastmcp import FastMCP
        from mcp.server.fastmcp.exceptions import ToolError

        mcp = FastMCP("guard-test")
        mcp.tool()(guarded)
        with pytest.raises(ToolError) as exc:
            run(mcp._tool_manager.call_tool("tool", {}, context=mcp.get_context()))
        cause = exc.value.__cause__
        assert isinstance(cause, McpToolFailure)
        assert cause.code == "invalid_argument"
        assert cause.retryable is False

    def test_success_is_not_wrapped(self):
        async def ok() -> str:
            return "fine"

        from mcp.server.fastmcp import FastMCP

        mcp = FastMCP("ok-test")
        mcp.tool()(guard_tool(ok))
        out = run(mcp._tool_manager.call_tool(
            "ok", {}, context=mcp.get_context(), convert_result=True,
        ))
        assert out is not None

    def test_protocol_wire_returns_is_error_and_error_meta(self, monkeypatch):
        from tests.test_mcp_2026 import _client, _rpc

        async def fake(method, path, json_data=None, timeout=60.0):
            assert path == "/browser/sessions/bs-1/navigate"
            return {
                "error": "Engine HTTP 403: blocked_domain: outside allowlist",
                "error_code": "blocked_domain",
                "error_status": 403,
            }

        monkeypatch.setattr(_shared, "call_engine", fake)
        with _client() as c:
            r = _rpc(c, "tools/call", params={
                "name": "browser_session_navigate",
                "arguments": {"session_id": "bs-1", "url": "https://evil.test/"},
            })
        assert r.status_code == 200
        result = r.json()["result"]
        assert result["resultType"] == "complete"
        assert result["isError"] is True
        assert "structuredContent" not in result
        text = result["content"][0]["text"]
        assert text.startswith("Navigate refused/failed:")
        assert "Hint:" in text and "allow_domains" in text
        err = result["_meta"][ERROR_META_KEY]
        assert err["code"] == "blocked_domain"
        assert err["retryable"] is False
        assert "allow_domains" in err["hint"]
        assert err["message"].startswith("Navigate refused/failed:")

    def test_protocol_wire_validation_failure_is_typed(self):
        from tests.test_mcp_2026 import _client, _rpc

        with _client() as c:
            r = _rpc(c, "tools/call", params={
                "name": "browser_session_navigate",
                "arguments": {"session_id": "bs-1", "url": ""},
            })
        result = r.json()["result"]
        assert result["isError"] is True
        assert result["content"][0]["text"].startswith("url is required.")
        assert result["_meta"][ERROR_META_KEY]["code"] == "invalid_argument"

    def test_protocol_approval_flow_still_uses_elicitation(self, monkeypatch):
        """A plain approval_required refusal must still trigger MRTR, not isError."""
        from tests.test_mcp_2026 import _client, _rpc

        async def fake(method, path, json_data=None, timeout=60.0):
            return {"error": "Engine HTTP 403: {'reason': 'approval_required', "
                             "'message': 'element looks irreversible'}"}

        monkeypatch.setattr(_shared, "call_engine", fake)
        with _client() as c:
            r = _rpc(c, "tools/call", params={
                "name": "browser_session_act",
                "arguments": {
                    "session_id": "bs-1", "action": "click", "ref": "@e1",
                },
            }, caps={"elicitation": {}})
        result = r.json()["result"]
        assert result["resultType"] == "input_required"
        assert "approve_action" in result["inputRequests"]
