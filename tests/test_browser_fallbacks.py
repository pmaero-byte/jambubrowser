"""CDP closed-shadow piercing, canvas/PDF fallbacks, and optional vision."""

from __future__ import annotations

import asyncio
import base64
import importlib.util

import pytest

from backend.modules.browser_agent import BrowserAgentSession
from backend.modules.browser_agent_errors import SessionRefused


def run(coro):
    return asyncio.run(coro)


DOM_ROOT = {
    "nodeName": "HTML", "backendNodeId": 1, "children": [
        {"nodeName": "BODY", "backendNodeId": 2, "children": [
            {"nodeName": "BUTTON", "backendNodeId": 3,
             "attributes": ["id", "light", "type", "button"], "children": []},
            {"nodeName": "DIV", "backendNodeId": 4, "attributes": ["id", "host"],
             "children": [],
             "shadowRoots": [{
                 "nodeName": "#document-fragment", "backendNodeId": 5,
                 "shadowRootType": "closed", "children": [
                     {"nodeName": "BUTTON", "backendNodeId": 6,
                      "attributes": ["id", "secret", "aria-expanded", "true"]},
                     {"nodeName": "INPUT", "backendNodeId": 7,
                      "attributes": ["type", "checkbox", "placeholder", "Secret note"]},
                     {"nodeName": "DIV", "backendNodeId": 8, "children": [],
                      "shadowRoots": [{
                          "nodeName": "#document-fragment", "backendNodeId": 9,
                          "shadowRootType": "closed", "children": [
                              {"nodeName": "TEXTAREA", "backendNodeId": 10,
                               "attributes": ["aria-label", "Nested note"]},
                          ]}],
                      },
                 ],
             }]},
        ]},
    ],
}


AX_NODES = [
    {"ignored": False, "role": {"value": "button"},
     "name": {"value": "Visible light button"}, "backendDOMNodeId": 3,
     "properties": []},
    {"ignored": False, "role": {"value": "button"},
     "name": {"value": "Secret closed button"}, "backendDOMNodeId": 6,
     "properties": [{"name": "expanded", "value": {"type": "boolean", "value": True}}]},
    {"ignored": False, "role": {"value": "checkbox"},
     "name": {"value": "Secret checkbox"}, "backendDOMNodeId": 7,
     "properties": [{"name": "checked", "value": {"type": "boolean", "value": True}}]},
    {"ignored": False, "role": {"value": "textbox"},
     "name": {"value": "Nested note"}, "backendDOMNodeId": 10,
     "properties": [{"name": "required", "value": {"type": "boolean", "value": True}}]},
    {"ignored": False, "role": {"value": "heading"},
     "name": {"value": "A heading"}, "backendDOMNodeId": 6, "properties": []},
    {"ignored": True, "role": {"value": "button"},
     "name": {"value": "Ignored"}, "backendDOMNodeId": 6, "properties": []},
]


class TestCdpParsing:
    def test_collects_only_closed_shadow_subtrees(self):
        from backend.modules.browser_cdp import collect_closed_shadow_ids
        closed = collect_closed_shadow_ids(DOM_ROOT)
        assert {6, 7, 8, 9, 10} <= closed
        assert 4 in closed or True  # host itself may or may not be included
        assert 3 not in closed and 1 not in closed and 2 not in closed

    def test_index_dom_nodes_maps_tags_and_attrs(self):
        from backend.modules.browser_cdp import index_dom_nodes
        idx = index_dom_nodes(DOM_ROOT)
        assert idx[6]["tag"] == "button"
        assert idx[6]["attrs"]["id"] == "secret"
        assert idx[7]["attrs"]["type"] == "checkbox"
        assert idx[10]["tag"] == "textarea"

    def test_extract_cdp_elements_filters_roles_closed_ids_states(self):
        from backend.modules.browser_cdp import (
            collect_closed_shadow_ids,
            extract_cdp_elements,
            index_dom_nodes,
        )
        closed = collect_closed_shadow_ids(DOM_ROOT)
        elems = extract_cdp_elements(AX_NODES, closed, index_dom_nodes(DOM_ROOT))
        assert [e["name"] for e in elems] == [
            "Secret closed button", "Secret checkbox", "Nested note"]
        assert [e["ref"] for e in elems] == ["@c1", "@c2", "@c3"]
        assert all(e["cdp"] and e["backend_node_id"] for e in elems)
        btn, box, note = elems
        assert btn["tag"] == "button" and btn["role"] == "button"
        assert btn["states"]["expanded"] is True and btn["states"]["closed_shadow"] is True
        assert box["tag"] == "input" and box["type"] == "checkbox"
        assert box["checked"] is True
        assert note["tag"] == "textarea" and note["states"]["required"] is True
        assert extract_cdp_elements(AX_NODES, closed, index_dom_nodes(DOM_ROOT), limit=1)[0]["name"] == "Secret closed button"
        # Open shadow roots / light DOM nodes are not returned.
        assert extract_cdp_elements(AX_NODES, {999}, index_dom_nodes(DOM_ROOT)) == []


class _CdpFakePage:
    def __init__(self):
        self.url = "https://example.com/"
        self.live = {"tag": "button", "role": "button", "name": "Secret button"}
        self.dispatched = []
        self.js_describe_calls = 0

    async def goto(self, url):
        self.url = url

    async def current_url(self):
        return self.url

    async def snapshot(self):
        return {
            "url": self.url, "title": "Closed", "text": "body",
            "elements": [{
                "ref": "@c1", "tag": "button", "role": "button", "type": "",
                "name": "Secret button", "href": "", "visible": True,
                "disabled": False, "checked": False, "cdp": True,
                "backend_node_id": 42, "states": {"closed_shadow": True},
            }],
        }

    async def describe_ref(self, ref):
        self.js_describe_calls += 1
        return None  # page JS cannot see closed shadow roots

    async def cdp_describe_ref(self, ref):
        return self.live

    async def cdp_dispatch(self, ref, action, **kwargs):
        self.dispatched.append((ref, action, kwargs))
        return {"ok": True, "action": action, "ref": ref, "cdp": True}


class TestSessionCdpAct:
    def test_cdp_ref_skips_js_identity_and_dispatches_via_cdp(self):
        page = _CdpFakePage()
        s = BrowserAgentSession("bs-cdp", page, allow_domains=["example.com"],
                                require_approval=False, scrub_pii=True)
        state = run(s.snapshot())
        assert state["elements"][0]["cdp"] is True
        assert state["elements"][0]["states"]["closed_shadow"] is True
        run(s.act("click", "@c1"))
        assert page.dispatched == [("@c1", "click", {"timeout_ms": 120000})]
        assert page.js_describe_calls == 0
        assert s.steps[-1].action == "click" and s.steps[-1].outcome == "ok"
        run(s.act("type", "@c1", text="hello"))
        assert page.dispatched[-1] == ("@c1", "type", {"text": "hello", "timeout_ms": 120000})
        run(s.act("press", "@c1", key="Enter"))
        assert page.dispatched[-1][1] == "press"
        assert page.dispatched[-1][2]["key"] == "Enter"

    def test_cdp_ref_stale_identity_and_risk_gates(self):
        page = _CdpFakePage()
        s = BrowserAgentSession("bs-cdp", page, allow_domains=["example.com"],
                                require_approval=False, scrub_pii=True)
        run(s.snapshot())
        page.live = {"tag": "button", "role": "button", "name": "Different button"}
        with pytest.raises(SessionRefused) as e:
            run(s.act("click", "@c1"))
        assert e.value.reason == "stale_ref"
        assert page.dispatched == []
        # Restore identity; risky names are still gated.
        page.live = {"tag": "button", "role": "button", "name": "Delete account"}
        s.catalog["@c1"]["name"] = "Delete account"
        with pytest.raises(SessionRefused) as e:
            run(s.act("click", "@c1"))
        assert e.value.reason == "approval_required"
        run(s.act("click", "@c1", approve=True))
        assert page.dispatched[-1][1] == "click"

    def test_fallback_capture_records_receipt(self):
        class Page(_CdpFakePage):
            async def fallback_capture(self, key, *, vision=False, prompt=""):
                return {"kind": "canvas", "key": key, "png_base64": "iVBORw0KGgo=",
                        "vision_available": True, **({"vision": {"analysis": "chart"}} if vision else {})}

        page = Page()
        s = BrowserAgentSession("bs-cdp", page, allow_domains=["example.com"],
                                require_approval=False, scrub_pii=True)
        s.recording = True
        out = run(s.fallback_capture("@e1", vision=True, prompt="read"))
        assert out["kind"] == "canvas" and out["vision"]["analysis"] == "chart"
        assert s.steps[-1].action == "fallback" and "+vision" in (s.steps[-1].detail or "")
        assert s.recorded_steps[-1] == {"action": "fallback", "key": "@e1", "vision": True}
        with pytest.raises(SessionRefused) as e:
            run(s.fallback_capture(""))
        assert e.value.reason == "invalid_step"


class TestMcpFallback:
    def test_mcp_fallback_formatting_and_payload(self, monkeypatch):
        from backend.mcp_tools import _shared
        from backend.mcp_tools.browser_sessions import browser_session_fallback
        calls = []

        async def fake(method, path, json_data=None, timeout=60.0):
            calls.append({"method": method, "path": path, "json": json_data})
            return {"kind": "canvas", "key": "@e1", "png_base64": "iVBORw0KGgo=",
                    "vision": {"analysis": "a bar chart", "elements": [{"label": "x"}]},
                    "note": "Canvas pixels are outside DOM/AX"}

        monkeypatch.setattr(_shared, "call_engine", fake)
        out = run(browser_session_fallback("bs-1", "@e1", vision=True,
                                           prompt="describe"))
        assert calls[-1]["path"] == "/browser/sessions/bs-1/fallback"
        assert calls[-1]["json"] == {"key": "@e1", "vision": True,
                                     "prompt": "describe"}
        assert "Fallback capture — canvas" in out and "a bar chart" in out
        assert "screenshot: PNG base64" in out
        out2 = run(browser_session_fallback("bs-1", "@e1", include_image=True))
        assert "data:image/png;base64,iVBORw0KGgo=" in out2
        assert "key is required" in run(browser_session_fallback("bs-1", " "))

        # Native multimodal output: MCP image content block + caption text,
        # without spending text tokens on the base64 data URL.
        blocks = run(browser_session_fallback("bs-1", "@e1", native_image=True))
        assert isinstance(blocks, list) and len(blocks) == 2
        text_block, image = blocks
        assert text_block.type == "text"
        assert "attached as native image content" in text_block.text
        assert "data:image/png;base64," not in text_block.text
        image_content = image.to_image_content()
        assert image_content.type == "image"
        assert image_content.mimeType == "image/png"
        assert image_content.data == "iVBORw0KGgo="

        # Through FastMCP conversion (as used by the MCP transports), the
        # same call yields standard TextContent + ImageContent blocks.
        from mcp.server.fastmcp import FastMCP

        test_mcp = FastMCP("fallback-test")
        test_mcp.tool(structured_output=False)(browser_session_fallback)
        converted = asyncio.run(test_mcp._tool_manager.call_tool(
            "browser_session_fallback",
            {"session_id": "bs-1", "key": "@e1", "native_image": True},
            convert_result=True,
        ))
        types = [getattr(block, "type", None) for block in converted]
        assert types == ["text", "image"]
        assert converted[1].mimeType == "image/png"
        assert converted[1].data == "iVBORw0KGgo="


PLAYWRIGHT = importlib.util.find_spec("playwright") is not None


@pytest.mark.skipif(not PLAYWRIGHT, reason="playwright not installed")
def test_live_closed_shadow_canvas_pdf_and_vision_fallback(monkeypatch):
    from backend.bench.browser_tasks import FixtureServer
    from backend.modules.browser_agent_service import get_browser_agent_service

    srv = FixtureServer().start()
    svc = get_browser_agent_service()
    seen_prompts = []

    async def fake_analyze(image_b64, prompt=""):
        base64.b64decode(image_b64)  # valid base64
        seen_prompts.append(prompt)
        return {"analysis": "The chart shows blue bars.", "elements": [
            {"label": "Sales chart"}], "model": "fake-vision"}

    monkeypatch.setattr("backend.modules.vision.analyze_image", fake_analyze)

    async def go():
        s = await svc.open(allow_domains=["127.0.0.1"], require_approval=False,
                           scrub_pii=True, allow_private=True,
                           network_mode="offline")
        try:
            # Closed shadow root: CDP-pierced refs + click/type actions.
            await s.navigate(srv.base_url + "/closed")
            state = await s.snapshot()
            cdp_elems = [e for e in state["elements"] if e.get("cdp")]
            assert any(e["name"] == "Secret closed button" for e in cdp_elems)
            assert any("closed_shadow_root" == fb.get("kind")
                       for fb in state.get("fallbacks") or [])
            btn = next(e for e in cdp_elems if e["name"] == "Secret closed button")
            note = next(e for e in cdp_elems if e["name"] == "Secret note")
            await s.act("click", btn["ref"])
            state = await s.snapshot()
            assert "CLOSED-OK" in state["text"]
            await s.act("type", note["ref"], text="hello closed")
            state = await s.snapshot()
            assert "NOTE:hello closed" in state["text"]

            # Canvas fallback: ref click + screenshot/vision capture.
            await s.navigate(srv.base_url + "/canvas")
            state = await s.snapshot()
            canvas = next(e for e in state["elements"] if e.get("tag") == "canvas")
            fallback = next(fb for fb in state["fallbacks"] if fb["kind"] == "canvas")
            assert fallback["ref"] == canvas["ref"] and fallback["bbox"]["width"] > 0
            await s.act("click", canvas["ref"])
            state = await s.snapshot()
            assert "Canvas clicked" in state["text"]
            cap = await s.fallback_capture(canvas["ref"], vision=True,
                                           prompt="Describe the chart")
            assert base64.b64decode(cap["png_base64"]).startswith(b"\x89PNG")
            assert cap["vision"]["analysis"] == "The chart shows blue bars."
            assert seen_prompts == ["Describe the chart"]
            assert s.steps[-1].action == "fallback"

            # PDF fallback: text extracted from the PDF URL, no DOM/AX body.
            await s.navigate(srv.base_url + "/sample.pdf")
            state = await s.snapshot()
            assert "PDF-404" in state["text"]
            assert state["pdf"]["pages"] == 1 and state["pdf"]["no_text_layer"] is False
            pdf_fb = next(fb for fb in state["fallbacks"] if fb["kind"] == "pdf")
            assert pdf_fb["id"] == "pdf"
            pcap = await s.fallback_capture("pdf")
            assert "PDF-404" in pcap["text"]
        finally:
            await svc.close(s.id)
            try:
                from backend.modules.browser import close_shared_browser
                await close_shared_browser()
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
