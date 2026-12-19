"""Tests for the MCP 2026-07-28 protocol revision layer.

Covers stateless discovery, per-request ``_meta`` + Streamable HTTP headers,
resultType, structured output/tool errors, MRTR with signed requestState,
the ``io.modelcontextprotocol/tasks`` extension, resources/subscriptions,
and the OAuth 2.1 resource-server binding (RFC 9728/8707/9207/CIMD).
"""
from __future__ import annotations

import asyncio
import base64
import json
import time
from typing import Annotated

import pytest
from pydantic import Field

VERSION = "2026-07-28"


async def _probe_header_tool(
    region: Annotated[str, Field(
        description="region", json_schema_extra={"x-mcp-header": "Region"},
    )],
    note: str | None = None,
) -> str:
    """Probe x-mcp-header parameter mirroring."""
    return f"{region}:{note}"


@pytest.fixture(autouse=True)
def fresh_protocol_state(monkeypatch):
    monkeypatch.setenv("JAMBU_MCP_TOKEN", "tok")
    monkeypatch.delenv("JAMBU_MCP_PUBLIC_URL", raising=False)
    monkeypatch.delenv("JAMBU_MCP_RESOURCE_URI", raising=False)
    monkeypatch.delenv("JAMBU_MCP_ISSUER", raising=False)
    monkeypatch.delenv("JAMBU_MCP_AUTH_SERVER", raising=False)
    monkeypatch.delenv("JAMBU_MCP_OAUTH_SECRET", raising=False)
    monkeypatch.delenv("JAMBU_MCP_OAUTH_JWKS", raising=False)
    monkeypatch.delenv("JAMBU_MCP_OAUTH_JWKS_FILE", raising=False)
    monkeypatch.delenv("JAMBU_MCP_OAUTH_JWKS_URI", raising=False)
    monkeypatch.delenv("JAMBU_MCP_TASK_TOOLS", raising=False)
    monkeypatch.delenv("JAMBU_MCP_TASK_DB", raising=False)
    from backend.mcp_http import reset_session_manager

    reset_session_manager()
    yield
    reset_session_manager()


def _meta(caps=None, client="pytest", version=VERSION):
    data = {
        "io.modelcontextprotocol/clientInfo": {"name": client, "version": "1.0"},
        "io.modelcontextprotocol/clientCapabilities": caps or {},
    }
    if version is not None:
        data["io.modelcontextprotocol/protocolVersion"] = version
    return data


def _client():
    from starlette.testclient import TestClient

    from backend.mcp_http import build_app

    return TestClient(build_app())


def _rpc(
    client,
    method,
    params=None,
    *,
    caps=None,
    meta=None,
    version=VERSION,
    headers=None,
    name=None,
    req_id=1,
    token="tok",
):
    params = dict(params or {})
    body_meta = meta if meta is not None else _meta(caps=caps, version=version)
    params["_meta"] = body_meta
    h = {"Authorization": f"Bearer {token}"}
    if version is not None:
        h["MCP-Protocol-Version"] = version
    h["Mcp-Method"] = method
    body_name = name
    if body_name is None:
        if method == "tools/call" or method == "prompts/get":
            body_name = params.get("name")
        elif method == "resources/read":
            body_name = params.get("uri")
    if body_name is not None:
        h["Mcp-Name"] = body_name
    h.update(headers or {})
    return client.post(
        "/mcp/",
        json={"jsonrpc": "2.0", "id": req_id, "method": method, "params": params},
        headers=h,
    )


# ---------------------------------------------------------------------------
# Discovery + stateless lifecycle
# ---------------------------------------------------------------------------

class TestDiscoveryAndStateless:
    def test_server_discover_result(self):
        with _client() as c:
            r = _rpc(c, "server/discover")
        assert r.status_code == 200
        body = r.json()
        result = body["result"]
        assert result["resultType"] == "complete"
        assert result["supportedVersions"] == [VERSION]
        caps = result["capabilities"]
        assert "tools" in caps and "resources" in caps
        assert caps["extensions"]["io.modelcontextprotocol/tasks"] == {}
        assert caps["extensions"]["io.modelcontextprotocol/ui"] == {}
        assert caps["resources"]["subscribe"] is True
        # Deprecated surfaces are not advertised as new capabilities.
        for deprecated in ("logging", "roots", "sampling"):
            assert deprecated not in caps
        assert result["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "Jambubrowser"
        assert result["ttlMs"] > 0 and result["cacheScope"] == "public"
        instructions = result.get("instructions", "")
        assert "tools/list" in instructions
        assert "browser_session_open" in instructions

    def test_direct_request_without_initialize(self):
        with _client() as c:
            r = _rpc(c, "tools/list")
        assert r.status_code == 200
        assert r.json()["result"]["resultType"] == "complete"
        assert "mcp-session-id" not in {k.lower() for k in r.headers}

    def test_initialize_removed_in_2026_mode(self):
        with _client() as c:
            r = _rpc(c, "initialize", params={
                "protocolVersion": VERSION, "capabilities": {},
                "clientInfo": {"name": "x", "version": "1"},
            })
        assert r.status_code == 404
        assert r.json()["error"]["code"] == -32601

    def test_removed_methods_are_not_found(self):
        with _client() as c:
            for method in ("ping", "logging/setLevel", "resources/subscribe",
                           "tasks/list", "tasks/result", "roots/list"):
                r = _rpc(c, method)
                assert r.status_code == 404, method
                assert r.json()["error"]["code"] == -32601, method

    def test_get_mcp_rejected_for_2026(self):
        with _client() as c:
            r = c.get(
                "/mcp/",
                headers={
                    "Authorization": "Bearer tok",
                    "MCP-Protocol-Version": VERSION,
                    "Mcp-Method": "server/discover",
                },
            )
        assert r.status_code == 405
        assert r.headers.get("allow") == "POST"

    def test_legacy_initialize_still_served(self):
        from starlette.testclient import TestClient

        from backend.mcp_http import build_app

        with TestClient(build_app(), base_url="http://localhost:8001") as c:
            r = c.post(
                "/mcp/",
                json={
                    "jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-06-18", "capabilities": {},
                        "clientInfo": {"name": "legacy", "version": "1"},
                    },
                },
                headers={"Authorization": "Bearer tok",
                         "Accept": "application/json, text/event-stream"},
            )
        assert r.status_code == 200
        assert "Jambubrowser" in r.text


# ---------------------------------------------------------------------------
# Per-request _meta + Streamable HTTP headers
# ---------------------------------------------------------------------------

class TestMetaAndHeaders:
    def test_unsupported_protocol_version(self):
        with _client() as c:
            r = _rpc(c, "server/discover", version="2025-11-25")
        assert r.status_code == 400
        err = r.json()["error"]
        assert err["code"] == -32022
        assert err["data"] == {"supported": [VERSION], "requested": "2025-11-25"}

    def test_missing_protocol_version_in_meta(self):
        with _client() as c:
            r = _rpc(c, "tools/list", meta=_meta(version=None))
        assert r.status_code == 400
        assert r.json()["error"]["code"] == -32022

    def test_header_body_version_mismatch(self):
        with _client() as c:
            params = {"_meta": _meta()}
            r = c.post(
                "/mcp/",
                json={"jsonrpc": "2.0", "id": 1, "method": "server/discover",
                      "params": params},
                headers={
                    "Authorization": "Bearer tok",
                    "MCP-Protocol-Version": "2024-01-01",
                    "Mcp-Method": "server/discover",
                },
            )
        assert r.status_code == 400
        assert r.json()["error"]["code"] == -32020

    def test_missing_required_headers(self):
        with _client() as c:
            base = {
                "Authorization": "Bearer tok",
                "MCP-Protocol-Version": VERSION,
                "Mcp-Method": "tools/list",
            }
            body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list",
                    "params": {"_meta": _meta()}}
            for drop in ("MCP-Protocol-Version", "Mcp-Method"):
                headers = {k: v for k, v in base.items() if k != drop}
                r = c.post("/mcp/", json=body, headers=headers)
                assert r.status_code == 400, drop
                assert r.json()["error"]["code"] == -32020, drop
            wrong = dict(base, **{"Mcp-Method": "tools/call"})
            r = c.post("/mcp/", json=body, headers=wrong)
            assert r.status_code == 400
            assert r.json()["error"]["code"] == -32020

    def test_mcp_name_required_and_matches(self):
        with _client() as c:
            body = {
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"_meta": _meta(), "name": "check_engine_health",
                           "arguments": {}},
            }
            base = {
                "Authorization": "Bearer tok",
                "MCP-Protocol-Version": VERSION,
                "Mcp-Method": "tools/call",
            }
            missing = c.post("/mcp/", json=body, headers=base)
            assert missing.status_code == 400
            assert missing.json()["error"]["code"] == -32020
            wrong = c.post("/mcp/", json=body, headers=dict(base, **{"Mcp-Name": "nope"}))
            assert wrong.status_code == 400 and wrong.json()["error"]["code"] == -32020

            encoded = "=?base64?" + base64.b64encode(
                b"check_engine_health").decode() + "?="
            ok = c.post("/mcp/", json=body,
                        headers=dict(base, **{"Mcp-Name": encoded}))
            assert ok.status_code == 200
            assert ok.json()["result"]["resultType"] == "complete"

    def test_mcp_param_header_annotation(self):
        from backend.mcp_server import mcp

        mcp._tool_manager.add_tool(_probe_header_tool, name="probe_header_tool")
        try:
            with _client() as c:
                params = {
                    "name": "probe_header_tool",
                    "arguments": {"region": "us-west1", "note": None},
                }
                no_header = _rpc(c, "tools/call", params=params)
                assert no_header.status_code == 400
                assert no_header.json()["error"]["code"] == -32020

                mismatch = _rpc(c, "tools/call", params=params,
                                headers={"Mcp-Param-Region": "eu-west1"})
                assert mismatch.status_code == 400
                assert mismatch.json()["error"]["code"] == -32020

                # Null/absent annotated argument must NOT be sent as a header.
                unexpected = _rpc(
                    c, "tools/call",
                    params={"name": "probe_header_tool",
                            "arguments": {"note": None}},
                    headers={"Mcp-Param-Region": "us-west1"},
                )
                assert unexpected.status_code == 400

                ok = _rpc(c, "tools/call", params=params,
                          headers={"Mcp-Param-Region": "us-west1"})
                assert ok.status_code == 200
                assert ok.json()["result"]["structuredContent"]["result"] == "us-west1:None"

                # Base64 sentinel for a padded/non-plain value.
                padded_params = {
                    "name": "probe_header_tool",
                    "arguments": {"region": " padded "},
                }
                encoded = "=?base64?" + base64.b64encode(
                    b" padded ").decode() + "?="
                ok2 = _rpc(c, "tools/call", params=padded_params,
                           headers={"Mcp-Param-Region": encoded})
                assert ok2.status_code == 200
        finally:
            mcp.remove_tool("probe_header_tool")

    def test_invalid_base64_header_rejected(self):
        with _client() as c:
            r = _rpc(c, "tools/call", params={
                "name": "check_engine_health", "arguments": {},
            }, name="=?base64?!!!?=")
        assert r.status_code == 400
        assert r.json()["error"]["code"] == -32020


# ---------------------------------------------------------------------------
# Tools: ordering, caching, structured output, tool execution errors
# ---------------------------------------------------------------------------

class TestTools2026:
    def test_tools_list_sorted_cacheable_and_output_schema(self):
        with _client() as c:
            r = _rpc(c, "tools/list")
        result = r.json()["result"]
        names = [t["name"] for t in result["tools"]]
        assert names == sorted(names)
        assert len(names) == 60
        assert result["ttlMs"] > 0 and result["cacheScope"] == "public"
        assert all("inputSchema" in t for t in result["tools"])
        health = next(t for t in result["tools"] if t["name"] == "check_engine_health")
        assert health["outputSchema"]["type"] == "object"
        act = next(t for t in result["tools"] if t["name"] == "browser_session_act")
        ui_meta = act["_meta"]["ui"]
        assert ui_meta["resourceUri"] == "ui://jambubrowser/tool-view"
        assert ui_meta["visibility"] == ["model", "app"]

    def test_tools_have_titles_and_2026_annotations(self):
        with _client() as c:
            r = _rpc(c, "tools/list")
        tools = {t["name"]: t for t in r.json()["result"]["tools"]}
        snapshot = tools["browser_session_snapshot"]
        assert snapshot["title"] == "Browser Session: Observe Snapshot"
        assert snapshot["annotations"] == {
            "title": "Browser Session: Observe Snapshot",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        }
        act = tools["browser_session_act"]
        assert act["annotations"]["readOnlyHint"] is False
        assert act["annotations"]["destructiveHint"] is True
        assert act["annotations"]["idempotentHint"] is False
        assert act["annotations"]["openWorldHint"] is True
        health = tools["check_engine_health"]
        assert health["annotations"]["readOnlyHint"] is True
        assert health["annotations"]["openWorldHint"] is False
        receipts = tools["browser_session_receipts"]
        assert receipts["annotations"]["readOnlyHint"] is True
        assert receipts["annotations"]["openWorldHint"] is False
        execute = tools["execute_tool"]
        assert execute["annotations"]["destructiveHint"] is True
        for name, tool in tools.items():
            assert tool.get("title"), f"{name} title missing"
            ann = tool.get("annotations") or {}
            for key in ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"):
                assert isinstance(ann.get(key), bool), (name, key, ann)

    def test_structured_content_on_call(self):
        with _client() as c:
            r = _rpc(c, "tools/call", params={
                "name": "check_engine_health", "arguments": {},
            })
        assert r.status_code == 200
        result = r.json()["result"]
        assert result["resultType"] == "complete"
        assert result["isError"] is False
        assert "result" in result["structuredContent"]
        assert result["content"][0]["type"] == "text"
        assert "Engine" in result["content"][0]["text"]

    def test_native_image_fallback_content_over_2026_protocol(self, monkeypatch):
        from backend.mcp_tools import _shared

        async def fake_call_engine(method, path, json_data=None, timeout=60.0):
            assert method == "POST"
            assert path == "/browser/sessions/bs-img/fallback"
            return {
                "kind": "canvas", "key": "@e1",
                "png_base64": "iVBORw0KGgo=", "vision_available": True,
            }

        monkeypatch.setattr(_shared, "call_engine", fake_call_engine)
        with _client() as c:
            r = _rpc(c, "tools/call", params={
                "name": "browser_session_fallback",
                "arguments": {
                    "session_id": "bs-img", "key": "@e1",
                    "native_image": True,
                },
            })
        assert r.status_code == 200
        result = r.json()["result"]
        assert result["resultType"] == "complete"
        assert result["isError"] is False
        blocks = result["content"]
        assert [block["type"] for block in blocks] == ["text", "image"]
        assert "attached as native image content" in blocks[0]["text"]
        assert "data:image/png;base64," not in blocks[0]["text"]
        assert blocks[1]["mimeType"] == "image/png"
        assert blocks[1]["data"] == "iVBORw0KGgo="

    def test_input_validation_is_tool_execution_error(self):
        with _client() as c:
            r = _rpc(c, "tools/call", params={
                "name": "browser_export_playwright",
                "arguments": {"steps": [{"action": "click"}]},
            })
        assert r.status_code == 200
        body = r.json()
        assert "error" not in body
        result = body["result"]
        assert result["resultType"] == "complete"
        assert result["isError"] is True
        assert result["content"][0]["text"]
        assert "structuredContent" not in result

    def test_unknown_tool_and_bad_arguments_are_rpc_errors(self):
        with _client() as c:
            unknown = _rpc(c, "tools/call", params={
                "name": "does_not_exist", "arguments": {},
            })
            assert unknown.status_code == 200
            assert unknown.json()["error"]["code"] == -32602
            bad_args = _rpc(c, "tools/call", params={
                "name": "check_engine_health", "arguments": ["nope"],
            })
            assert bad_args.json()["error"]["code"] == -32602


# ---------------------------------------------------------------------------
# MRTR
# ---------------------------------------------------------------------------

class TestMRTR:
    def _patch_engine(self, monkeypatch):
        from backend.mcp_tools import _shared

        calls = []

        async def fake_call_engine(method, path, json_data=None, timeout=60.0):
            calls.append(dict(json_data or {}))
            if path.endswith("/act"):
                if not (json_data or {}).get("approve"):
                    return {
                        "error": (
                            "Engine HTTP 403: {'reason': 'approval_required', "
                            "'message': 'element looks irreversible (delete)'}"
                        ),
                    }
                return {"outcome": "clicked", "url": "http://x/", "step": {"seq": 1}}
            return {}

        monkeypatch.setattr(_shared, "call_engine", fake_call_engine)
        return calls

    def test_input_required_then_retry_with_state(self, monkeypatch):
        calls = self._patch_engine(monkeypatch)
        caps = {"elicitation": {}}
        params = {
            "name": "browser_session_act",
            "arguments": {
                "session_id": "s1", "action": "click", "ref": "@e1",
                "approve": False,
            },
        }
        with _client() as c:
            first = _rpc(c, "tools/call", params=params, caps=caps)
            assert first.status_code == 200
            result = first.json()["result"]
            assert result["resultType"] == "input_required"
            assert result["inputRequests"]["approve_action"]["method"] == "elicitation/create"
            schema = result["inputRequests"]["approve_action"]["params"]["requestedSchema"]
            assert schema["properties"]["approve"]["type"] == "boolean"
            state = result["requestState"]
            assert state and state.startswith("v1.")

            retry = _rpc(c, "tools/call", params={
                **params,
                "inputResponses": {
                    "approve_action": {"action": "accept",
                                       "content": {"approve": True}},
                },
                "requestState": state,
            }, caps=caps, req_id=2)
            assert retry.status_code == 200
            second = retry.json()["result"]
            assert second["resultType"] == "complete"
            assert second["isError"] is False
        assert [call.get("approve") for call in calls if "action" in call] == [False, True]

    def test_tampered_request_state_rejected(self, monkeypatch):
        self._patch_engine(monkeypatch)
        caps = {"elicitation": {}}
        params = {
            "name": "browser_session_act",
            "arguments": {"session_id": "s1", "action": "click", "ref": "@e1"},
        }
        with _client() as c:
            first = _rpc(c, "tools/call", params=params, caps=caps)
            state = first.json()["result"]["requestState"]
            tampered = state[:-4] + ("aaaa" if not state.endswith("aaaa") else "bbbb")
            bad = _rpc(c, "tools/call", params={
                **params,
                "inputResponses": {"approve_action": {
                    "action": "accept", "content": {"approve": True}}},
                "requestState": tampered,
            }, caps=caps)
            assert bad.status_code == 200
            assert bad.json()["error"]["code"] == -32602

            # Reusing valid state on a different request must fail (digest bind).
            different = dict(params)
            different["arguments"] = {**params["arguments"], "ref": "@e2"}
            reused = _rpc(c, "tools/call", params={
                **different,
                "inputResponses": {"approve_action": {
                    "action": "accept", "content": {"approve": True}}},
                "requestState": state,
            }, caps=caps)
            assert reused.json()["error"]["code"] == -32602

    def test_state_alone_does_not_approve(self, monkeypatch):
        calls = self._patch_engine(monkeypatch)
        caps = {"elicitation": {}}
        params = {
            "name": "browser_session_act",
            "arguments": {"session_id": "s1", "action": "click", "ref": "@e1"},
        }
        with _client() as c:
            first = _rpc(c, "tools/call", params=params, caps=caps)
            state = first.json()["result"]["requestState"]
            retried = _rpc(c, "tools/call", params={
                **params, "requestState": state,
            }, caps=caps, req_id=2)
            assert retried.status_code == 200
            assert retried.json()["result"]["resultType"] == "input_required"
        assert all(not call.get("approve") for call in calls if "action" in call)

    def test_client_without_elicitation_capability_gets_tool_error(self, monkeypatch):
        self._patch_engine(monkeypatch)
        with _client() as c:
            r = _rpc(c, "tools/call", params={
                "name": "browser_session_act",
                "arguments": {"session_id": "s1", "action": "click", "ref": "@e1"},
            }, caps={})
        result = r.json()["result"]
        assert result["resultType"] == "complete"
        assert result["isError"] is True
        assert "elicitation" in result["content"][0]["text"].lower()


# ---------------------------------------------------------------------------
# Tasks extension
# ---------------------------------------------------------------------------

class TestTasksExtension:
    TASK_CAPS = {
        "extensions": {"io.modelcontextprotocol/tasks": {}},
        "elicitation": {},
    }

    def test_task_created_and_polled(self, monkeypatch):
        monkeypatch.setenv("JAMBU_MCP_TASK_TOOLS", "check_engine_health")
        from backend.mcp_tools import _shared

        async def fake_call_engine(method, path, json_data=None, timeout=60.0):
            await asyncio.sleep(0.05)
            return {"status": "ok", "message": "healthy"}

        monkeypatch.setattr(_shared, "call_engine", fake_call_engine)
        with _client() as c:
            created = _rpc(c, "tools/call", params={
                "name": "check_engine_health", "arguments": {},
            }, caps=self.TASK_CAPS)
            assert created.status_code == 200
            result = created.json()["result"]
            assert result["resultType"] == "task"
            task_id = result["taskId"]
            assert task_id.startswith("tsk_")
            assert result["status"] in ("working", "completed")
            assert result["createdAt"] and result["lastUpdatedAt"]
            assert result["ttlMs"] > 0 and result["pollIntervalMs"] > 0

            final = None
            for i in range(60):
                polled = _rpc(c, "tasks/get", params={"taskId": task_id}, req_id=10 + i)
                assert polled.status_code == 200
                payload = polled.json()["result"]
                assert payload["resultType"] == "complete"
                if payload["status"] == "completed":
                    final = payload
                    break
                time.sleep(0.02)
            assert final is not None, "task did not complete"
            assert final["result"]["resultType"] == "complete"
            assert "healthy" in final["result"]["content"][0]["text"]
            assert final["result"]["isError"] is False

            # tasks/list was removed from the extension.
            gone = _rpc(c, "tasks/list")
            assert gone.status_code == 404 and gone.json()["error"]["code"] == -32601
            unknown = _rpc(c, "tasks/get", params={"taskId": "tsk_missing"})
            assert unknown.json()["error"]["code"] == -32602

    def test_task_without_extension_capability_runs_synchronously(self, monkeypatch):
        monkeypatch.setenv("JAMBU_MCP_TASK_TOOLS", "check_engine_health")
        from backend.mcp_tools import _shared

        async def fake_call_engine(method, path, json_data=None, timeout=60.0):
            return {"status": "ok", "message": "sync"}

        monkeypatch.setattr(_shared, "call_engine", fake_call_engine)
        with _client() as c:
            res = _rpc(c, "tools/call", params={
                "name": "check_engine_health", "arguments": {},
            }, caps={})
        result = res.json()["result"]
        assert result["resultType"] == "complete"
        assert result["isError"] is False

    def test_task_mrtr_update_and_cancel(self, monkeypatch):
        monkeypatch.setenv("JAMBU_MCP_TASK_TOOLS", "browser_session_act")
        from backend.mcp_tools import _shared

        calls = []
        mode = {"slow": False}

        async def fake_call_engine(method, path, json_data=None, timeout=60.0):
            if mode["slow"]:
                await asyncio.Event().wait()
            calls.append(dict(json_data or {}))
            if not (json_data or {}).get("approve"):
                return {
                    "error": (
                        "Engine HTTP 403: {'reason': 'approval_required', "
                        "'message': 'element looks irreversible'}"
                    ),
                }
            return {"outcome": "clicked", "url": "http://x/", "step": {"seq": 2}}

        monkeypatch.setattr(_shared, "call_engine", fake_call_engine)
        params = {
            "name": "browser_session_act",
            "arguments": {"session_id": "s1", "action": "click", "ref": "@e1"},
        }
        with _client() as c:
            created = _rpc(c, "tools/call", params=params, caps=self.TASK_CAPS)
            task_id = created.json()["result"]["taskId"]
            waiting = None
            for i in range(60):
                payload = _rpc(c, "tasks/get", params={"taskId": task_id},
                               req_id=20 + i).json()["result"]
                if payload["status"] == "input_required":
                    waiting = payload
                    break
                time.sleep(0.02)
            assert waiting is not None
            assert "approve_action" in waiting["inputRequests"]

            ack = _rpc(c, "tasks/update", params={
                "taskId": task_id,
                "inputResponses": {
                    "approve_action": {"action": "accept",
                                       "content": {"approve": True}},
                },
            })
            assert ack.json()["result"]["resultType"] == "complete"

            final = None
            for i in range(60):
                payload = _rpc(c, "tasks/get", params={"taskId": task_id},
                               req_id=80 + i).json()["result"]
                if payload["status"] == "completed":
                    final = payload
                    break
                time.sleep(0.02)
            assert final is not None
            assert final["result"]["isError"] is False
            assert [x.get("approve") for x in calls if "action" in x] == [False, True]

            # Cancellation path
            mode["slow"] = True
            slow = _rpc(c, "tools/call", params=params, caps=self.TASK_CAPS,
                        req_id=200)
            slow_id = slow.json()["result"]["taskId"]
            cancelled = _rpc(c, "tasks/cancel", params={"taskId": slow_id})
            assert cancelled.json()["result"]["resultType"] == "complete"
            after = _rpc(c, "tasks/get", params={"taskId": slow_id}).json()["result"]
            assert after["status"] == "cancelled"

    def test_completed_task_survives_restart(self, tmp_path, monkeypatch):
        db = tmp_path / "tasks.db"
        monkeypatch.setenv("JAMBU_MCP_TASK_DB", str(db))
        monkeypatch.setenv("JAMBU_MCP_TASK_TOOLS", "check_engine_health")
        from backend import mcp_protocol as mp
        from backend.mcp_tools import _shared

        async def fake_call_engine(method, path, json_data=None, timeout=60.0):
            await asyncio.sleep(0.02)
            return {"status": "ok", "message": "durable"}

        monkeypatch.setattr(_shared, "call_engine", fake_call_engine)
        with _client() as c:
            created = _rpc(c, "tools/call", params={
                "name": "check_engine_health", "arguments": {},
            }, caps=self.TASK_CAPS)
            task_id = created.json()["result"]["taskId"]
            done = None
            for i in range(60):
                payload = _rpc(c, "tasks/get", params={"taskId": task_id},
                               req_id=300 + i).json()["result"]
                if payload["status"] == "completed":
                    done = payload
                    break
                time.sleep(0.02)
            assert done is not None
            assert "durable" in done["result"]["content"][0]["text"]

            # Simulate a process restart: fresh TaskStore reading the same DB,
            # empty in-memory map. tasks/get must resolve from persistence.
            restarted = mp.TaskStore(str(db))
            assert restarted._tasks == {}  # noqa: SLF001
            monkeypatch.setattr(mp, "TASKS", restarted)
            got = _rpc(c, "tasks/get", params={"taskId": task_id}).json()["result"]
            assert got["status"] == "completed"
            assert got["result"]["resultType"] == "complete"
            assert "durable" in got["result"]["content"][0]["text"]

    def test_input_required_task_resumes_after_restart(
        self, tmp_path, monkeypatch,
    ):
        db = tmp_path / "tasks.db"
        monkeypatch.setenv("JAMBU_MCP_TASK_DB", str(db))
        monkeypatch.setenv("JAMBU_MCP_TASK_TOOLS", "browser_session_act")
        from backend import mcp_protocol as mp
        from backend.mcp_tools import _shared

        calls = []

        async def fake_call_engine(method, path, json_data=None, timeout=60.0):
            calls.append(dict(json_data or {}))
            if not (json_data or {}).get("approve"):
                return {
                    "error": (
                        "Engine HTTP 403: {'reason': 'approval_required', "
                        "'message': 'element looks irreversible'}"
                    ),
                }
            return {"outcome": "clicked", "url": "http://x/", "step": {"seq": 1}}

        monkeypatch.setattr(_shared, "call_engine", fake_call_engine)
        params = {
            "name": "browser_session_act",
            "arguments": {"session_id": "s1", "action": "click", "ref": "@e1"},
        }
        with _client() as c:
            created = _rpc(c, "tools/call", params=params, caps=self.TASK_CAPS)
            task_id = created.json()["result"]["taskId"]
            waiting = None
            for i in range(60):
                payload = _rpc(c, "tasks/get", params={"taskId": task_id},
                               req_id=400 + i).json()["result"]
                if payload["status"] == "input_required":
                    waiting = payload
                    break
                time.sleep(0.02)
            assert waiting is not None
            assert "approve_action" in waiting["inputRequests"]

            # Restart store (same DB), then resume with tasks/update.
            restarted = mp.TaskStore(str(db))
            monkeypatch.setattr(mp, "TASKS", restarted)
            loaded = _rpc(c, "tasks/get", params={"taskId": task_id}).json()["result"]
            assert loaded["status"] == "input_required"
            assert "approve_action" in loaded["inputRequests"]
            ack = _rpc(c, "tasks/update", params={
                "taskId": task_id,
                "inputResponses": {
                    "approve_action": {"action": "accept",
                                       "content": {"approve": True}},
                },
            })
            assert ack.json()["result"]["resultType"] == "complete"
            final = None
            for i in range(60):
                payload = _rpc(c, "tasks/get", params={"taskId": task_id},
                               req_id=500 + i).json()["result"]
                if payload["status"] == "completed":
                    final = payload
                    break
                time.sleep(0.02)
            assert final is not None
            assert final["result"]["isError"] is False
        assert [call.get("approve") for call in calls if "action" in call] == [False, True]

    def test_working_task_marked_failed_on_restart(self, tmp_path):
        from backend.mcp_protocol import TaskRecord, TaskStore

        db = tmp_path / "tasks.db"
        store = TaskStore(str(db))
        record = TaskRecord(
            task_id="tsk_interrupted", tool="check_engine_health",
            arguments={}, params={}, meta={}, auth=None, store=store,
            status="working",
        )
        store.persist(record)
        restarted = TaskStore(str(db))
        loaded = restarted.get("tsk_interrupted")
        assert loaded is not None
        assert loaded.status == "failed"
        assert loaded.error["code"] == -32603
        assert "restart" in loaded.error["message"].lower()
        assert loaded.status_message == "Task interrupted by server restart"

    def test_notification_events_are_durable_across_stores(self, tmp_path, monkeypatch):
        from backend import mcp_protocol as mp

        db = tmp_path / "tasks.db"
        monkeypatch.setenv("JAMBU_MCP_TASK_DB", str(db))
        publisher = mp.TaskStore(str(db))
        reader = mp.TaskStore(str(db))
        start = reader.latest_event_id()
        monkeypatch.setattr(mp, "TASKS", publisher)
        ev1 = mp.publish_resource_updated("jambu://mcp/health")
        ev2 = mp.publish_tools_list_changed()
        assert ev1 and ev2 and ev2 > ev1 > start
        events = reader.events_after(start)
        assert [(method, params) for _id, method, params in events] == [
            ("notifications/resources/updated", {"uri": "jambu://mcp/health"}),
            ("notifications/tools/list_changed", {}),
        ]
        hub = mp.SubscriptionHub()
        assert hub.matches({"resourceSubscriptions": ["jambu://mcp/health"]},
                           events[0][1], events[0][2])
        assert hub.matches({"toolsListChanged": True}, events[1][1], events[1][2])
        assert not hub.matches({"toolsListChanged": True}, events[0][1], events[0][2])
        message = hub.format_notification("sub-9", events[0][1], events[0][2])
        assert message["params"]["_meta"]["io.modelcontextprotocol/subscriptionId"] == "sub-9"


# ---------------------------------------------------------------------------
# Resources + subscriptions
# ---------------------------------------------------------------------------

class TestResourcesAndSubscriptions:
    def test_resources_list_templates_read(self):
        with _client() as c:
            listed = _rpc(c, "resources/list").json()["result"]
            uris = [r["uri"] for r in listed["resources"]]
            assert uris == sorted(uris)
            assert "jambu://mcp/health" in uris
            assert "jambu://mcp/tools" in uris
            assert "ui://jambubrowser/tool-view" in uris
            assert listed["ttlMs"] > 0 and listed["cacheScope"] == "public"
            ui_def = next(r for r in listed["resources"]
                          if r["uri"] == "ui://jambubrowser/tool-view")
            assert ui_def["mimeType"] == "text/html;profile=mcp-app"
            assert "ui" in ui_def["_meta"]

            templates = _rpc(c, "resources/templates/list").json()["result"]
            tpl = templates["resourceTemplates"]
            assert any(t["uriTemplate"] == "jambu://mcp/tools/{name}" for t in tpl)
            assert templates["ttlMs"] > 0 and templates["cacheScope"] == "public"

            read = _rpc(c, "resources/read", params={"uri": "jambu://mcp/tools"})
            result = read.json()["result"]
            assert result["resultType"] == "complete"
            assert result["ttlMs"] > 0 and result["cacheScope"] == "public"
            catalog = json.loads(result["contents"][0]["text"])
            assert catalog["count"] == 60

            one = _rpc(c, "resources/read", params={
                "uri": "jambu://mcp/tools/check_engine_health",
            })
            assert one.status_code == 200
            definition = json.loads(one.json()["result"]["contents"][0]["text"])
            assert definition["name"] == "check_engine_health"
            assert definition["outputSchema"]["type"] == "object"

            ui_read = _rpc(c, "resources/read", params={
                "uri": "ui://jambubrowser/tool-view",
            })
            assert ui_read.status_code == 200
            ui_result = ui_read.json()["result"]
            ui_item = ui_result["contents"][0]
            assert ui_item["mimeType"] == "text/html;profile=mcp-app"
            assert ui_item["text"].startswith("<!DOCTYPE html>")
            assert "ui/initialize" in ui_item["text"]
            assert "postMessage" in ui_item["text"]
            assert ui_result["cacheScope"] == "public"
            assert ui_item["_meta"]["ui"]["csp"]["connectDomains"] == []
            assert ui_item["_meta"]["ui"]["prefersBorder"] is True

            missing = _rpc(c, "resources/read", params={"uri": "jambu://nope"})
            assert missing.status_code == 200
            err = missing.json()["error"]
            assert err["code"] == -32602
            assert "contents" not in missing.json()

            # Mcp-Name must match the resource URI.
            wrong_name = _rpc(c, "resources/read", params={"uri": "jambu://mcp/health"},
                              name="jambu://other")
            assert wrong_name.status_code == 400
            assert wrong_name.json()["error"]["code"] == -32020

    def test_subscription_hub_filtering(self):
        from backend.mcp_protocol import SubscriptionHub

        hub = SubscriptionHub()
        a = hub.subscribe(1, {"toolsListChanged": True,
                              "resourceSubscriptions": ["jambu://mcp/health"]})
        b = hub.subscribe(2, {"resourceSubscriptions": ["jambu://other"]})
        sent = hub.publish("notifications/tools/list_changed", {})
        assert sent == 1 and a.queue.qsize() == 1 and b.queue.qsize() == 0
        assert a.queue.get_nowait()["params"]["_meta"][
            "io.modelcontextprotocol/subscriptionId"] == 1
        assert hub.publish("notifications/resources/updated",
                           {"uri": "jambu://mcp/health"}) == 1
        assert b.queue.qsize() == 0
        hub.unsubscribe(a)
        assert hub.publish("notifications/tools/list_changed", {}) == 0

    def test_subscriptions_listen_sse_ack(self):
        with _client() as c:
            body = {
                "jsonrpc": "2.0", "id": "listen-1",
                "method": "subscriptions/listen",
                "params": {
                    "_meta": _meta(),
                    "notifications": {
                        "toolsListChanged": True,
                        "promptsListChanged": True,
                        "resourceSubscriptions": ["jambu://mcp/health"],
                    },
                },
            }
            headers = {
                "Authorization": "Bearer tok",
                "MCP-Protocol-Version": VERSION,
                "Mcp-Method": "subscriptions/listen",
            }
            with c.stream("POST", "/mcp/", json=body, headers=headers) as resp:
                assert resp.status_code == 200
                assert resp.headers["content-type"].startswith("text/event-stream")
                ack = None
                for line in resp.iter_lines():
                    if line.startswith("data: "):
                        ack = json.loads(line[len("data: "):])
                        break
                assert ack is not None
                assert ack["method"] == "notifications/subscriptions/acknowledged"
                assert ack["params"]["_meta"][
                    "io.modelcontextprotocol/subscriptionId"] == "listen-1"
                acked = ack["params"]["notifications"]
                assert acked["toolsListChanged"] is True
                assert acked["resourceSubscriptions"] == ["jambu://mcp/health"]
                # promptsListChanged is not advertised/acknowledged.
                assert "promptsListChanged" not in acked


# ---------------------------------------------------------------------------
# OAuth 2.1 binding
# ---------------------------------------------------------------------------

class TestOAuthBinding:
    def test_well_known_public_metadata(self):
        with _client() as c:
            for path in (
                "/.well-known/oauth-protected-resource",
                "/.well-known/oauth-protected-resource/mcp",
            ):
                r = c.get(path)
                assert r.status_code == 200, path
                meta = r.json()
                assert meta["resource"].endswith("/mcp")
                assert meta["authorization_servers"]
                assert "mcp:read" in meta["scopes_supported"]
                assert meta["bearer_methods_supported"] == ["header"]
            as_meta = c.get("/.well-known/oauth-authorization-server")
            assert as_meta.status_code == 200
            data = as_meta.json()
            assert data["issuer"].endswith("/oauth")
            assert data["code_challenge_methods_supported"] == ["S256"]
            assert data["authorization_response_iss_parameter_supported"] is True
            assert data["client_id_metadata_document_supported"] is True

    def test_401_challenge_has_resource_metadata_and_scope(self, monkeypatch):
        monkeypatch.setenv("JAMBU_MCP_PUBLIC_URL", "https://mcp.example.test")
        with _client() as c:
            missing = c.post("/mcp/", json={"jsonrpc": "2.0", "id": 1,
                                            "method": "server/discover", "params": {}})
            assert missing.status_code == 401
            challenge = missing.headers["www-authenticate"]
            assert "Bearer" in challenge
            assert 'resource_metadata="https://mcp.example.test/.well-known/oauth-protected-resource"' in challenge
            assert "scope=" in challenge
            invalid = c.post(
                "/mcp/",
                json={"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {}},
                headers={"Authorization": "Bearer nope"},
            )
            assert invalid.status_code == 401
            assert 'error="invalid_token"' in invalid.headers["www-authenticate"]

    def test_resource_indicator_validation(self):
        from backend.mcp_oauth import validate_resource_indicator

        assert validate_resource_indicator("https://mcp.test/mcp")[0]
        assert validate_resource_indicator(
            "HTTPS://MCP.TEST/mcp/", expected="https://mcp.test/mcp")[0]
        assert not validate_resource_indicator("mcp.test/mcp")[0]
        assert not validate_resource_indicator("https://mcp.test/mcp#frag")[0]
        assert not validate_resource_indicator(
            "https://other.test/mcp", expected="https://mcp.test/mcp")[0]

    def test_rfc9207_issuer_validation(self):
        from backend.mcp_oauth import OAuthError, validate_authorization_response

        ok = validate_authorization_response(
            {"code": "c", "iss": "https://auth.test"}, expected_issuer="https://auth.test")
        assert ok["code"] == "c"
        with pytest.raises(OAuthError):
            validate_authorization_response(
                {"code": "c", "iss": "https://evil.test"},
                expected_issuer="https://auth.test")
        with pytest.raises(OAuthError):
            validate_authorization_response(
                {"code": "c"}, expected_issuer="https://auth.test",
                iss_parameter_supported=True)
        assert validate_authorization_response(
            {"code": "c"}, expected_issuer="https://auth.test",
            iss_parameter_supported=False)["code"] == "c"

    def _jwt(self, secret, **claims):
        from backend.mcp_oauth import mint_jwt_hs256

        payload = {
            "sub": "user-1",
            "aud": "https://mcp.test/mcp",
            "iss": "https://auth.test",
            "scope": "mcp:read mcp:tools",
            "exp": int(time.time()) + 300,
        }
        payload.update(claims)
        return mint_jwt_hs256(payload, secret)

    def test_jwt_audience_issuer_expiry_and_scopes(self, monkeypatch):
        monkeypatch.setenv("JAMBU_MCP_PUBLIC_URL", "https://mcp.test")
        monkeypatch.setenv("JAMBU_MCP_ISSUER", "https://auth.test")
        monkeypatch.setenv("JAMBU_MCP_OAUTH_SECRET", "test-secret")
        token = self._jwt("test-secret")
        with _client() as c:
            ok = _rpc(c, "tools/list", token=token)
            assert ok.status_code == 200
            assert len(ok.json()["result"]["tools"]) == 60

            call = _rpc(c, "tools/call", params={
                "name": "check_engine_health", "arguments": {},
            }, token=token)
            assert call.status_code == 200
            assert call.json()["result"]["resultType"] == "complete"

            # Wrong audience (RFC 8707) rejected at auth gate.
            wrong_aud = self._jwt("test-secret", aud="https://other.test/mcp")
            assert _rpc(c, "tools/list", token=wrong_aud).status_code == 401
            # Wrong issuer rejected.
            wrong_iss = self._jwt("test-secret", iss="https://evil.test")
            assert _rpc(c, "tools/list", token=wrong_iss).status_code == 401
            # Expired rejected.
            expired = self._jwt("test-secret", exp=int(time.time()) - 10)
            assert _rpc(c, "tools/list", token=expired).status_code == 401
            # Wrong signature rejected.
            forged = self._jwt("other-secret")
            assert _rpc(c, "tools/list", token=forged).status_code == 401

            # Scope step-up: read-only token can list but not call tools.
            readonly = self._jwt("test-secret", scope="mcp:read")
            assert _rpc(c, "tools/list", token=readonly).status_code == 200
            denied = _rpc(c, "tools/call", params={
                "name": "check_engine_health", "arguments": {},
            }, token=readonly)
            assert denied.status_code == 403
            assert denied.json()["error"] == "insufficient_scope"
            assert "mcp:tools" in denied.json()["missing_scopes"]
            wa = denied.headers["www-authenticate"]
            assert 'error="insufficient_scope"' in wa
            assert 'scope="mcp:tools"' in wa
            assert "resource_metadata=" in wa

    def test_jwks_rs256_and_es256_access_tokens(self, monkeypatch):
        import jwt as pyjwt
        from cryptography.hazmat.primitives.asymmetric import ec, rsa

        monkeypatch.setenv("JAMBU_MCP_PUBLIC_URL", "https://mcp.test")
        monkeypatch.setenv("JAMBU_MCP_ISSUER", "https://auth.test")
        claims = {
            "sub": "user-rsa",
            "aud": "https://mcp.test/mcp",
            "iss": "https://auth.test",
            "scope": "mcp:read mcp:tools",
            "exp": int(time.time()) + 300,
        }
        rsa_private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        rsa_jwk = json.loads(pyjwt.algorithms.RSAAlgorithm.to_jwk(
            rsa_private.public_key()))
        rsa_jwk.update({"kid": "rsa-1", "alg": "RS256", "use": "sig"})
        ec_private = ec.generate_private_key(ec.SECP256R1())
        ec_jwk = json.loads(pyjwt.algorithms.ECAlgorithm.to_jwk(
            ec_private.public_key()))
        ec_jwk.update({"kid": "ec-1", "alg": "ES256", "use": "sig"})
        monkeypatch.setenv("JAMBU_MCP_OAUTH_JWKS", json.dumps({
            "keys": [rsa_jwk, ec_jwk],
        }))
        rsa_token = pyjwt.encode(
            claims, rsa_private, algorithm="RS256", headers={"kid": "rsa-1"},
        )
        ec_token = pyjwt.encode(
            {**claims, "sub": "user-ec"}, ec_private, algorithm="ES256",
            headers={"kid": "ec-1"},
        )
        wrong_kid = pyjwt.encode(
            claims, rsa_private, algorithm="RS256", headers={"kid": "missing"},
        )
        other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        wrong_sig = pyjwt.encode(
            claims, other_key, algorithm="RS256", headers={"kid": "rsa-1"},
        )
        with _client() as c:
            assert _rpc(c, "tools/list", token=rsa_token).status_code == 200
            assert _rpc(c, "tools/list", token=ec_token).status_code == 200
            assert _rpc(c, "tools/list", token=wrong_kid).status_code == 401
            assert _rpc(c, "tools/list", token=wrong_sig).status_code == 401
            meta = c.get("/.well-known/oauth-authorization-server").json()
            assert meta["jwks_uri"].endswith("/jwks.json")

    def test_jwks_file_and_uri_sources(self, tmp_path, monkeypatch):
        import jwt as pyjwt
        from cryptography.hazmat.primitives.asymmetric import rsa

        from backend.mcp_oauth import (
            OAuthError,
            authenticate_token,
            validate_jwt_access_token,
        )

        monkeypatch.setenv("JAMBU_MCP_PUBLIC_URL", "https://mcp.test")
        monkeypatch.setenv("JAMBU_MCP_ISSUER", "https://auth.test")
        private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = json.loads(pyjwt.algorithms.RSAAlgorithm.to_jwk(private.public_key()))
        jwk.update({"kid": "file-1", "alg": "RS256", "use": "sig"})
        jwks_file = tmp_path / "jwks.json"
        jwks_file.write_text(json.dumps({"keys": [jwk]}))
        token = pyjwt.encode(
            {"sub": "file-user", "aud": "https://mcp.test/mcp",
             "iss": "https://auth.test", "exp": int(time.time()) + 300},
            private, algorithm="RS256", headers={"kid": "file-1"},
        )
        monkeypatch.setenv("JAMBU_MCP_OAUTH_JWKS_FILE", str(jwks_file))
        assert authenticate_token(token) is not None
        claims = validate_jwt_access_token(token)
        assert claims["sub"] == "file-user"
        # Missing/unknown alg rejected.
        with pytest.raises(OAuthError):
            validate_jwt_access_token(token[:-6] + "AAAAAA")
        monkeypatch.delenv("JAMBU_MCP_OAUTH_JWKS_FILE")
        with pytest.raises(OAuthError):
            validate_jwt_access_token(token)

    def test_engine_router_exposes_oauth_metadata(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from backend.mcp_http import card_routes

        app = FastAPI()
        app.include_router(card_routes())
        c = TestClient(app)
        assert c.get("/.well-known/mcp-server-card.json").status_code == 200
        assert c.get("/.well-known/oauth-protected-resource").status_code == 200
        assert c.get("/.well-known/oauth-protected-resource/mcp").status_code == 200
        assert c.get("/.well-known/oauth-authorization-server").status_code == 200
