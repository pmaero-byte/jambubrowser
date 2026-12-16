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
}
PUBLIC_RESOURCE_PREFIXES = ("jambu://mcp/tools/",)


def resource_cache_meta(uri: str) -> tuple[int, str]:
    """Return ``(ttlMs, cacheScope)`` for a resource URI."""
    if uri in PUBLIC_RESOURCE_URIS or uri.startswith(PUBLIC_RESOURCE_PREFIXES):
        return 60_000, "public"
    return 15_000, "private"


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
            "extensions": {"io.modelcontextprotocol/tasks": {}},
        },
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
