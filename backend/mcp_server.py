"""MCP server for Jambubrowser — 60 tools over the engine API.

This module is the *registry*: it builds the FastMCP server, hands it to every
tool family in `backend/mcp_tools/`, applies the configured tool profile, and
runs. The tools themselves live in the family modules, one per domain, because
60 tools plus their renderers did not fit in a file anyone could read.

Tool profiles (``JAMBU_MCP_PROFILE``):
- ``core`` (default) — the 12-tool minimum surface for external agents:
  open/snapshot/act/act_batch/navigate/receipts/evidence/close + browser_task,
  test_flow/test_plan and health.
- ``full`` — every tool, opt-in for operator workflows that need the complete
  research/mesh/browser surface.
- ``curated`` — drops arbitrary-execution tools (``execute_tool``).
- ``developer`` — only the high-level browser-testing verbs, so an agent
  choosing among tools pays the smallest possible selection cost.

Every tool is registered through ``JambuFastMCP``, which wraps it with the
typed-failure guard from ``mcp_tools._shared``: engine/validation failures
return MCP tool execution errors (``isError: true``) with a stable error code,
retryable flag and hint in ``_meta["io.jambubrowser/error"]``.
"""
from __future__ import annotations

import logging
import os

from mcp.server.fastmcp import FastMCP

from backend import __version__
from backend.mcp_resources import register as register_resources
from backend.mcp_tool_policy import SERVER_INSTRUCTIONS
from backend.mcp_tools import register_all
from backend.mcp_tools._shared import guard_tool

log = logging.getLogger("jambu.mcp_server")


class JambuFastMCP(FastMCP):
    """FastMCP with Jambubrowser's typed tool-failure guard on every tool."""

    def add_tool(self, fn, name=None, title=None, description=None,
                 annotations=None, icons=None, meta=None,
                 structured_output=None):
        return super().add_tool(
            guard_tool(fn), name=name, title=title, description=description,
            annotations=annotations, icons=icons, meta=meta,
            structured_output=structured_output,
        )


mcp = JambuFastMCP(
    f"Jambubrowser Sovereign Engine v{__version__}",
    instructions=SERVER_INSTRUCTIONS,
)

register_all(mcp)
register_resources(mcp)

# `curated` removes arbitrary execution (execute_tool) — it is the default for
# the remote transport, where an agent must not be able to run host code.
CURATED_EXCLUDES = ("execute_tool",)

DEVELOPER_TOOLS = {
    "browser_task",
    "browser_test_flow",
    "browser_test_plan",
    "browser_test_matrix",
    "browser_session_run",
    "browser_export_playwright",
    "browser_import_playwright",
    "check_engine_health",
}

CORE_TOOLS = {
    "browser_session_open",
    "browser_session_snapshot",
    "browser_session_act",
    "browser_session_act_batch",
    "browser_session_navigate",
    "browser_session_receipts",
    "browser_session_evidence",
    "browser_session_close",
    "browser_task",
    "browser_test_flow",
    "browser_test_plan",
    "check_engine_health",
}


def _remove_non_profile(keep: set[str]) -> list[str]:
    """Remove every registered tool whose name is not in *keep*."""
    try:
        names = [t.name for t in mcp._tool_manager.list_tools()]
    except Exception:
        names = list(keep)
    removed = []
    for name in names:
        if name in keep:
            continue
        try:
            mcp.remove_tool(name)
            removed.append(name)
        except Exception:
            log.debug(f"mcp tool {name} already absent from the registry",
                      exc_info=True)
    return removed


def apply_tool_profile(profile: str) -> list[str]:
    """Remove non-profile tools from the live registry. Returns removals."""
    if profile == "curated":
        removed = []
        for name in CURATED_EXCLUDES:
            try:
                mcp.remove_tool(name)
                removed.append(name)
            except Exception:  # tool already absent
                log.debug(f"mcp tool {name} already absent from the registry",
                                      exc_info=True)
        return removed
    if profile == "developer":
        return _remove_non_profile(DEVELOPER_TOOLS)
    if profile == "core":
        return _remove_non_profile(CORE_TOOLS)
    return []


apply_tool_profile(os.environ.get("JAMBU_MCP_PROFILE", "core"))


if __name__ == "__main__":
    mcp.run()
