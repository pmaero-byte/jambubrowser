"""MCP resources exposed by Jambubrowser.

These are read-only, low-token resources served over both the legacy
(2025-11-25) FastMCP surface and the 2026-07-28 stateless surface:

* ``jambu://mcp/server-card``      — the public Server Card JSON
* ``jambu://mcp/tools``            — sorted tool catalog (names + descriptions)
* ``jambu://mcp/tools/{name}``     — one tool's full definition/schema
* ``jambu://mcp/health``           — server/transport version health JSON
* ``jambu://mcp/protocol``         — supported protocol versions and capabilities

All are metadata only: no user data, no secrets, safe to cache ``public``.
"""
from __future__ import annotations

import json
from typing import Any

PUBLIC_RESOURCE_URIS = {
    "jambu://mcp/server-card",
    "jambu://mcp/tools",
    "jambu://mcp/health",
    "jambu://mcp/protocol",
    "ui://jambubrowser/tool-view",
}
PUBLIC_RESOURCE_PREFIXES = ("jambu://mcp/tools/", "ui://jambubrowser/")
UI_RESOURCE_URI = "ui://jambubrowser/tool-view"
UI_MIME_TYPE = "text/html;profile=mcp-app"
UI_TOOL_NAMES = (
    "browser_session_act",
    "browser_session_act_batch",
    "browser_session_snapshot",
    "browser_session_webmcp",
    "browser_task",
)

# Self-contained MCP Apps HTML view (no external resources, restrictive CSP).
# Implements the MCP Apps postMessage JSON-RPC lifecycle and renders tool
# input/result notifications using textContent only (no HTML injection).
_TOOL_VIEW_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Jambubrowser Tool View</title>
<style>
  :root { color-scheme: light dark; }
  body { margin: 0; padding: 12px; font: 13px/1.45 ui-monospace, SFMono-Regular, Menlo, monospace; }
  h1 { font-size: 14px; margin: 0 0 8px; font-family: system-ui, sans-serif; }
  #status { opacity: .75; margin: 0 0 8px; }
  section { margin: 0 0 10px; }
  h2 { font-size: 11px; text-transform: uppercase; letter-spacing: .06em; opacity: .65; margin: 0 0 4px; }
  pre { margin: 0; padding: 8px; border: 1px solid color-mix(in srgb, currentColor 22%, transparent); border-radius: 6px; overflow: auto; white-space: pre-wrap; word-break: break-word; }
</style>
</head>
<body>
<h1>Jambubrowser live tool view</h1>
<p id="status">Connecting to host…</p>
<section><h2>Tool input</h2><pre id="input">(waiting for tool input)</pre></section>
<section><h2>Tool result</h2><pre id="result">(waiting for tool result)</pre></section>
<script>
(function () {
  "use strict";
  var nextId = 1;
  var pending = {};
  var statusEl = document.getElementById("status");
  var inputEl = document.getElementById("input");
  var resultEl = document.getElementById("result");

  function send(message) {
    window.parent.postMessage(message, "*");
  }
  function request(method, params) {
    var id = nextId++;
    return new Promise(function (resolve, reject) {
      pending[id] = { resolve: resolve, reject: reject };
      send({ jsonrpc: "2.0", id: id, method: method, params: params || {} });
    });
  }
  function notify(method, params) {
    send({ jsonrpc: "2.0", method: method, params: params || {} });
  }
  function render(el, value) {
    if (value === undefined) { return; }
    try { el.textContent = JSON.stringify(value, null, 2); }
    catch (e) { el.textContent = String(value); }
  }

  window.addEventListener("message", function (event) {
    var data = event.data;
    if (!data || data.jsonrpc !== "2.0") { return; }
    if (Object.prototype.hasOwnProperty.call(data, "id") && pending[data.id]) {
      var p = pending[data.id];
      delete pending[data.id];
      if (data.error) { p.reject(data.error); } else { p.resolve(data.result); }
      return;
    }
    if (data.method === "ping") {
      if (data.id !== undefined) {
        send({ jsonrpc: "2.0", id: data.id, result: {} });
      }
      return;
    }
    if (data.method === "ui/notifications/tool-input") {
      var params = data.params || {};
      render(inputEl, params.arguments !== undefined ? params.arguments : params);
      statusEl.textContent = "Tool input received";
      return;
    }
    if (data.method === "ui/notifications/tool-result") {
      var result = data.params || {};
      render(resultEl, result.structuredContent !== undefined ? result.structuredContent : result);
      statusEl.textContent = result.isError ? "Tool reported an error" : "Tool result received";
      return;
    }
    if (data.method === "ui/notifications/host-context-changed") {
      var ctx = data.params || {};
      if (ctx.displayMode) { statusEl.textContent = "Connected (" + ctx.displayMode + ")"; }
    }
  });

  request("ui/initialize", {
    protocolVersion: "2026-01-26",
    appCapabilities: { availableDisplayModes: ["inline", "fullscreen"] },
    appInfo: { name: "Jambubrowser Tool View", version: "1.0.0" }
  }).then(function () {
    notify("ui/notifications/initialized", {});
    statusEl.textContent = "Connected to host";
  }).catch(function () {
    statusEl.textContent = "Host did not answer ui/initialize";
  });

  if (typeof ResizeObserver !== "undefined") {
    var observer = new ResizeObserver(function () {
      notify("ui/notifications/size-changed", {
        width: document.documentElement.scrollWidth,
        height: document.documentElement.scrollHeight
      });
    });
    observer.observe(document.body);
  }
})();
</script>
</body>
</html>
"""


def resource_cache_meta(uri: str) -> tuple[int, str]:
    """Return ``(ttlMs, cacheScope)`` for a resource URI."""
    if uri in PUBLIC_RESOURCE_URIS or uri.startswith(PUBLIC_RESOURCE_PREFIXES):
        return 60_000, "public"
    return 15_000, "private"


def attach_tool_ui(mcp: Any) -> None:
    """Associate interactive tools with the MCP Apps UI resource."""
    for name in UI_TOOL_NAMES:
        tool = mcp._tool_manager.get_tool(name)
        if tool is None:
            continue
        meta = dict(tool.meta or {})
        ui = dict(meta.get("ui") or {}) if isinstance(meta.get("ui"), dict) else {}
        ui.setdefault("resourceUri", UI_RESOURCE_URI)
        ui.setdefault("visibility", ["model", "app"])
        meta["ui"] = ui
        tool.meta = meta


def _tool_definition(tool: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "name": tool.name,
        "description": tool.description or "",
        "inputSchema": tool.parameters,
    }
    if getattr(tool, "title", None):
        data["title"] = tool.title
    schema = getattr(tool, "output_schema", None)
    if schema:
        data["outputSchema"] = schema
    annotations = getattr(tool, "annotations", None)
    if annotations is not None:
        if hasattr(annotations, "model_dump"):
            data["annotations"] = annotations.model_dump(
                mode="json", exclude_none=True, by_alias=True,
            )
        else:
            data["annotations"] = annotations
    meta = getattr(tool, "meta", None)
    if meta:
        data["_meta"] = meta
    return data


def tool_catalog(mcp: Any) -> dict[str, Any]:
    tools = sorted(mcp._tool_manager.list_tools(), key=lambda t: t.name)
    entries = []
    for tool in tools:
        description = (tool.description or "").strip().splitlines()
        entries.append({
            "name": tool.name,
            "title": getattr(tool, "title", None) or tool.name,
            "summary": description[0][:200] if description else "",
        })
    return {"count": len(entries), "tools": entries}


def _server_card_json() -> str:
    from backend.mcp_http import server_card

    return json.dumps(server_card(), indent=1, sort_keys=True)


def _health_json() -> str:
    from backend import __version__
    from backend.mcp_http import active_profile

    return json.dumps({
        "status": "ok",
        "service": "jambubrowser-mcp",
        "version": __version__,
        "profile": active_profile(),
        "transport": "streamable-http",
        "protocolVersions": ["2026-07-28", "2025-11-25"],
    }, indent=1, sort_keys=True)


def _protocol_json() -> str:
    return json.dumps({
        "supportedVersions": ["2026-07-28"],
        "legacyHandshakeVersions": ["2025-11-25"],
        "capabilities": {
            "tools": {"listChanged": False},
            "resources": {"subscribe": True, "listChanged": False},
            "prompts": {"listChanged": False},
            "extensions": {
                "io.modelcontextprotocol/tasks": {},
                "io.modelcontextprotocol/ui": {},
            },
        },
        "uiResource": "ui://jambubrowser/tool-view",
        "discovery": "server/discover",
        "mrtr": True,
        "tasksExtension": "io.modelcontextprotocol/tasks",
        "oauth": {
            "protectedResourceMetadata": "/.well-known/oauth-protected-resource",
            "authorizationServerMetadata": "/.well-known/oauth-authorization-server",
            "resourceIndicators": "RFC 8707",
            "issuerIdentification": "RFC 9207",
            "clientIdMetadataDocuments": True,
        },
    }, indent=1, sort_keys=True)


def register(mcp: Any) -> None:
    """Register all MCP resources/templates with a FastMCP server."""
    @mcp.resource(
        "jambu://mcp/server-card",
        name="server-card",
        title="MCP Server Card",
        description="The public Jambubrowser MCP Server Card.",
        mime_type="application/json",
    )
    def resource_server_card() -> str:
        return _server_card_json()

    @mcp.resource(
        "jambu://mcp/tools",
        name="tool-catalog",
        title="MCP Tool Catalog",
        description="Sorted catalog of every registered MCP tool.",
        mime_type="application/json",
    )
    def resource_tool_catalog() -> str:
        return json.dumps(tool_catalog(mcp), indent=1, sort_keys=True)

    @mcp.resource(
        "jambu://mcp/tools/{name}",
        name="tool-definition",
        title="MCP Tool Definition",
        description="Full definition and JSON schemas for one MCP tool.",
        mime_type="application/json",
    )
    def resource_tool_definition(name: str) -> str:
        tool = mcp._tool_manager.get_tool(name)
        if tool is None:
            raise ValueError(f"Unknown tool: {name}")
        return json.dumps(_tool_definition(tool), indent=1, sort_keys=True)

    @mcp.resource(
        "jambu://mcp/health",
        name="health",
        title="MCP Server Health",
        description="Server/transport version and active tool profile.",
        mime_type="application/json",
    )
    def resource_health() -> str:
        return _health_json()

    @mcp.resource(
        "jambu://mcp/protocol",
        name="protocol",
        title="MCP Protocol Surface",
        description="Supported protocol versions, capabilities and OAuth metadata URLs.",
        mime_type="application/json",
    )
    def resource_protocol() -> str:
        return _protocol_json()

    @mcp.resource(
        UI_RESOURCE_URI,
        name="tool-view",
        title="Live Tool View (MCP App)",
        description=(
            "Interactive MCP Apps HTML view rendering tool input, result and "
            "approval state via sandboxed postMessage JSON-RPC."
        ),
        mime_type=UI_MIME_TYPE,
        meta={
            "ui": {
                "csp": {
                    "connectDomains": [],
                    "resourceDomains": [],
                    "frameDomains": [],
                    "baseUriDomains": [],
                },
                "permissions": {},
                "prefersBorder": True,
            },
        },
    )
    def resource_tool_view() -> str:
        return _TOOL_VIEW_HTML

    attach_tool_ui(mcp)
