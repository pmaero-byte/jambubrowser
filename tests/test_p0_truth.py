"""P0 truth/availability regressions: compact budget, full gap renderer, soft failures."""

from __future__ import annotations

import asyncio

from backend.agent.tools import ToolRegistry
from backend.llm import Usage
from backend.mcp_tools.browser_sessions import _render_full
from backend.modules.browser_debug import compact_observation


def run(coro):
    return asyncio.run(coro)


class TestCompactBudget:
    def test_long_url_with_tiny_budget_terminates_and_reports_omission(self):
        state = {
            "url": "http://127.0.0.1:3000/" + "a" * 300,
            "title": "A page with a long URL",
            "elements": [
                {"ref": "@e1", "tag": "button", "role": "button",
                 "name": "Save", "value": ""},
            ],
            "text": "hello world",
        }
        view = compact_observation(state, max_tokens=1, query="save")
        assert view["rows"] == []
        assert view["shown"] == 0
        assert view["truncated"] is True
        assert "rows" in view["omitted"]

    def test_normal_budget_keeps_rows(self):
        state = {
            "url": "http://127.0.0.1:3000/",
            "title": "Short",
            "elements": [
                {"ref": "@e1", "tag": "button", "role": "button",
                 "name": "Save", "value": ""},
            ],
            "text": "",
        }
        view = compact_observation(state, max_tokens=200)
        assert view["shown"] == 1
        assert view["rows"]


class TestFullGapRenderer:
    def test_full_snapshot_with_security_keeps_catalog_and_report(self):
        result = {
            "title": "Local app",
            "url": "http://127.0.0.1:3000/",
            "count": 2,
            "elements": [
                {"ref": "@e1", "tag": "button", "role": "button", "name": "Save"},
                {"ref": "@e2", "tag": "input", "role": "textbox", "name": "Email"},
            ],
            "text": "Welcome",
            "security": {
                "grade": "C", "score": 72,
                "counts": {"high": 2, "low": 1},
                "gaps": [{"id": "csp.missing", "severity": "high",
                          "title": "No Content-Security-Policy"}],
            },
        }
        rendered = _render_full(result)
        assert "@e1" in rendered
        assert "@e2" in rendered
        assert "Security gaps: C" in rendered
        assert "No Content-Security-Policy" in rendered


class TestSoftFailures:
    def test_blocked_status_is_not_a_successful_tool_result(self):
        registry = ToolRegistry()

        async def blocked():
            return {"status": "blocked", "reason": "egress_offline"}

        registry.register("probe", blocked)
        result = run(registry.execute("probe"))
        assert result.success is False
        assert "blocked" in (result.error or "")

    def test_error_field_is_not_a_successful_tool_result(self):
        registry = ToolRegistry()

        async def broken():
            return {"error": "navigation failed"}

        registry.register("probe", broken)
        result = run(registry.execute("probe"))
        assert result.success is False
        assert "navigation failed" in (result.error or "")

    def test_usage_is_propagated_to_metadata(self):
        registry = ToolRegistry()

        async def billed():
            return {
                "ok": True,
                "usage": {"prompt_tokens": 11, "completion_tokens": 7,
                          "total_tokens": 18, "cost_usd": 0.001},
            }

        registry.register("billed", billed)
        result = run(registry.execute("billed"))
        assert result.success is True
        assert result.metadata["usage"]["total_tokens"] == 18


class TestBudgets:
    def test_planner_tokens_can_exhaust_the_run_budget(self, monkeypatch):
        import backend.agent.loop as loop_mod
        from backend.agent.loop import Agent
        from backend.agent.plan import Plan, PlanStep

        async def probe():
            return {"ok": True}

        registry = ToolRegistry()
        registry.register("probe", probe)
        agent = Agent(tool_registry=registry, auto_register_builtins=False,
                      max_steps=2, max_tokens=1)

        async def fake_decompose(query, available_tools=None, user_context=None,
                                 max_steps=None, prompt_template=None):
            plan = Plan(steps=[PlanStep(index=0, description="probe",
                                        tool="probe")])
            plan.usage = Usage(prompt_tokens=50, completion_tokens=50,
                               total_tokens=100)
            return plan

        async def fake_verify(query, step, result, remaining, prompt_template=None):
            from backend.agent.verifier import StepVerdict
            return StepVerdict(advanced=True, confidence=1.0)

        class Synth:
            async def chat(self, *args, **kwargs):
                return type("Response", (), {
                    "content": "stopped by budget",
                    "usage": Usage(total_tokens=1),
                })()

        monkeypatch.setattr(loop_mod, "decompose_goal", fake_decompose)
        monkeypatch.setattr(loop_mod, "verify_step", fake_verify)
        monkeypatch.setattr(loop_mod, "get_default", lambda: Synth())

        async def collect():
            return [event async for event in agent.run("probe", run_id="R")]

        events = run(collect())
        assert "tool_called" not in [e.type.value for e in events]
        assert any("max_tokens" in str(e.data) for e in events if e.type.value == "log")

