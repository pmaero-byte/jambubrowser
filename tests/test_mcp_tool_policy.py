"""MCP tool titles, ToolAnnotations and server instructions."""
from __future__ import annotations

from backend.mcp_tool_policy import (
    SERVER_INSTRUCTIONS,
    TOOL_POLICY,
    apply_tool_policy,
    tool_policy,
)


def test_policy_covers_every_registered_tool_with_valid_annotations():
    from backend.mcp_server import mcp

    tools = {tool.name: tool for tool in mcp._tool_manager.list_tools()}
    assert len(tools) == 60
    assert set(tools) == set(TOOL_POLICY)
    for name, tool in tools.items():
        assert tool.title, f"{name} has no title"
        title, read_only, destructive, idempotent, open_world = TOOL_POLICY[name]
        assert tool.title == title
        annotation = tool.annotations
        assert annotation is not None, f"{name} has no annotations"
        assert annotation.readOnlyHint is read_only
        assert annotation.destructiveHint is destructive
        assert annotation.idempotentHint is idempotent
        assert annotation.openWorldHint is open_world


def test_unknown_tool_defaults_to_conservative_mutation_hints():
    policy = tool_policy("future_destructive_tool")
    assert policy == {
        "title": "Future Destructive Tool",
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": False,
        "openWorldHint": True,
        "known": False,
    }


def test_apply_tool_policy_sets_titles_and_annotations_on_fake_registry():
    class FakeTool:
        name = "future_destructive_tool"
        title = None
        annotations = None

    tool = FakeTool()

    class Manager:
        def list_tools(self):
            return [tool]

    class FakeMCP:
        _tool_manager = Manager()

    assert apply_tool_policy(FakeMCP()) == 1
    assert tool.title == "Future Destructive Tool"
    assert tool.annotations.readOnlyHint is False
    assert tool.annotations.destructiveHint is True
    assert tool.annotations.idempotentHint is False
    assert tool.annotations.openWorldHint is True


def test_server_instructions_cover_workflow_and_catalog():
    assert "tools/list" in SERVER_INSTRUCTIONS
    assert "browser_session_open" in SERVER_INSTRUCTIONS
    assert "approval_required" in SERVER_INSTRUCTIONS
    assert "untrusted" in SERVER_INSTRUCTIONS
