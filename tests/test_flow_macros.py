"""Workflow memory: parameterised flow macros with outcome admission and drift."""
from __future__ import annotations

import asyncio

import pytest

from backend.agent import plan_library
from backend.modules import flow_macros
from backend.modules.flow_macros import (
    FlowMacroLibrary,
    clean_steps,
    normalize_goal,
    normalize_origin,
    parameterize_steps,
    render_steps,
)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def macro_env(tmp_path, monkeypatch):
    monkeypatch.setenv("JAMBU_FLOW_MACRO_PATH", str(tmp_path / "macros.json"))
    flow_macros.reset_flow_macro_library()
    yield tmp_path / "macros.json"
    flow_macros.reset_flow_macro_library()


def sample_steps():
    return [
        {"action": "navigate", "url": "https://example.com/login"},
        {"action": "type", "target": "Email", "value": "alice@example.com"},
        {"action": "type", "target": "Password", "value": "s3cret-pass"},
        {"action": "click", "target": "Sign in", "approve": True,
         "approval_token": "tok-123"},
        {"action": "assert_visible", "target": "Dashboard"},
    ]


class TestNormalization:
    def test_origin_drops_path_and_default_port(self):
        assert normalize_origin("HTTPS://Example.COM:443/login?x=1") == "https://example.com"
        assert normalize_origin("http://localhost:3000/app") == "http://localhost:3000"

    def test_origin_rejects_non_http_and_empty(self):
        with pytest.raises(ValueError):
            normalize_origin("")
        with pytest.raises(ValueError):
            normalize_origin("file:///tmp/page.html")

    def test_goal_signature_is_stable(self):
        assert normalize_goal("  Test LOGIN, with a valid user!! ") == (
            "test login with a valid user"
        )


class TestParameterization:
    def test_inputs_become_placeholders_and_approvals_are_stripped(self):
        cleaned = clean_steps(sample_steps())
        templated = parameterize_steps(
            cleaned,
            {"email": "alice@example.com", "password": "s3cret-pass"},
        )
        assert templated[1]["value"] == "{{email}}"
        assert templated[2]["value"] == "{{password}}"
        assert templated[3] == {"action": "click", "target": "Sign in"}
        assert "approve" not in templated[3]
        assert "approval_token" not in templated[3]
        assert "s3cret-pass" not in str(templated)

    def test_action_name_is_never_rewritten(self):
        steps = [{"action": "click", "target": "Submit"}]
        templated = parameterize_steps(steps, {"click": "click"})
        assert templated[0]["action"] == "click"

    def test_session_refs_dropped_when_a_target_exists(self):
        cleaned = clean_steps([{
            "action": "click", "ref": "@e9", "target": "Sign in",
        }])
        assert cleaned[0] == {"action": "click", "target": "Sign in"}

    def test_render_reports_missing_and_does_not_reexpand(self):
        steps = [{"action": "type", "target": "Email", "value": "{{email}}"},
                 {"action": "assert_text", "value": "{{message}}"}]
        rendered, missing = render_steps(steps, {"email": "{{message}}"})
        assert rendered[0]["value"] == "{{message}}"
        assert missing == ["message"]


class TestGovernance:
    def test_candidate_promotes_only_after_two_successes(self, tmp_path):
        lib = FlowMacroLibrary(str(tmp_path / "m.json"))
        first = lib.observe("https://example.com/app", "test login", sample_steps(),
                            {"email": "alice@example.com"})
        assert first["status"] == "candidate"
        assert first["uses"] == 1 and first["successes"] == 1
        assert lib.match("https://example.com/app", "test login") is None

        second = lib.observe("https://example.com/app", "test login", sample_steps(),
                             {"email": "alice@example.com"})
        assert second["status"] == "admitted"
        assert second["uses"] == 2 and second["successes"] == 2
        hit = lib.match("https://example.com/app", "test login")
        assert hit is not None and hit["id"] == second["id"]
        assert hit["steps"][1]["value"] == "{{email}}"

    def test_origin_isolation_and_fuzzy_match(self, tmp_path):
        lib = FlowMacroLibrary(str(tmp_path / "m.json"))
        for _ in range(2):
            lib.observe("https://example.com", "test login with a valid user",
                        sample_steps())
        assert lib.match("https://other.example.com",
                         "test login with a valid user") is None
        fuzzy = lib.match("https://example.com", "login with a valid user")
        assert fuzzy is not None
        assert lib.match("https://example.com", "generate a logo") is None

    def test_consecutive_failures_retire_an_admitted_macro(self, tmp_path):
        lib = FlowMacroLibrary(str(tmp_path / "m.json"))
        for _ in range(2):
            lib.observe("https://example.com", "test login", sample_steps())
        macro = lib.match("https://example.com", "test login")
        assert macro["status"] == "admitted"

        first_fail = lib.record_outcome(macro["id"], False)
        assert first_fail["status"] == "admitted"
        assert first_fail["consecutive_failures"] == 1
        second_fail = lib.record_outcome(macro["id"], False)
        assert second_fail["status"] == "retired"
        assert lib.match("https://example.com", "test login") is None
        # A success does not silently revive a retired macro.
        revived = lib.record_outcome(macro["id"], True)
        assert revived["status"] == "retired"

    def test_true_step_change_bumps_version_and_resets_to_candidate(self, tmp_path):
        lib = FlowMacroLibrary(str(tmp_path / "m.json"))
        for _ in range(2):
            lib.observe("https://example.com", "test login", sample_steps())
        admitted = lib.match("https://example.com", "test login")
        assert admitted["version"] == 1

        changed = lib.observe(
            "https://example.com", "test login",
            [{"action": "navigate", "url": "https://example.com/other"}],
        )
        assert changed["version"] == 2
        assert changed["status"] == "candidate"
        assert changed["uses"] == 1 and changed["successes"] == 1
        assert lib.match("https://example.com", "test login") is None

    def test_bounded_per_origin_set_evicts_weakest(self, tmp_path):
        lib = FlowMacroLibrary(str(tmp_path / "m.json"), max_per_origin=2,
                               max_entries=10)
        steps = [{"action": "navigate", "url": "https://example.com/"}]
        lib.observe("https://example.com", "goal one", steps)
        lib.observe("https://example.com", "goal two", steps)
        # A failed first entry becomes weakest and is evicted by the third.
        lib.observe("https://example.com", "goal one", steps, success=False)
        lib.observe("https://example.com", "goal three", steps)
        assert len(lib) == 2
        goals = {entry["goal_key"] for entry in lib.list(origin="https://example.com")}
        assert "goal one" not in goals
        assert "goal three" in goals

    def test_persistence_roundtrip_and_corrupt_file(self, tmp_path):
        path = tmp_path / "m.json"
        lib = FlowMacroLibrary(str(path))
        for _ in range(2):
            lib.observe("https://example.com", "test login", sample_steps())
        reloaded = FlowMacroLibrary(str(path))
        hit = reloaded.match("https://example.com", "test login")
        assert hit is not None and hit["status"] == "admitted"

        bad = tmp_path / "bad.json"
        bad.write_text("{ not json", encoding="utf-8")
        assert len(FlowMacroLibrary(str(bad))) == 0

    def test_delete_and_clear(self, tmp_path):
        lib = FlowMacroLibrary(str(tmp_path / "m.json"))
        entry = lib.observe("https://example.com", "one",
                            [{"action": "navigate", "url": "https://example.com/"}])
        assert lib.remove(entry["id"]) is True
        assert lib.remove(entry["id"]) is False
        lib.observe("https://example.com", "two",
                    [{"action": "navigate", "url": "https://example.com/"}])
        assert lib.clear() == 1
        assert len(lib) == 0


class TestMacroRoutes:
    @pytest.fixture()
    def client(self, macro_env, monkeypatch):
        from fastapi.testclient import TestClient

        from backend.engine import app
        from backend.modules import browser_agent

        class FakeService:
            def __init__(self):
                self.reports = []
                self.calls = []

            async def run_test(self, **kwargs):
                self.calls.append(kwargs)
                return self.reports.pop(0)

        service = FakeService()
        monkeypatch.setattr(browser_agent, "get_browser_agent_service",
                            lambda: service)
        with TestClient(app) as c:
            c.fake_service = service
            yield c

    def _observe(self, client, times=2, success=True):
        out = None
        for _ in range(times):
            resp = client.post("/browser/macros/observe", json={
                "url": "https://example.com/login",
                "goal": "test login",
                "steps": sample_steps(),
                "inputs": {"email": "alice@example.com",
                           "password": "s3cret-pass"},
                "success": success,
            })
            assert resp.status_code == 200, resp.text
            out = resp.json()
        return out

    def test_observe_promote_list_get_delete(self, client):
        first = self._observe(client, times=1)
        assert first["macro"]["status"] == "candidate"
        assert "s3cret-pass" not in str(client.get(
            f"/browser/macros/{first['macro']['id']}").json())
        second = self._observe(client, times=1)
        assert second["macro"]["status"] == "admitted"
        macro_id = second["macro"]["id"]

        listing = client.get("/browser/macros", params={
            "origin": "https://example.com/login",
            "status": "admitted",
        }).json()
        assert listing["count"] == 1
        assert listing["macros"][0]["id"] == macro_id
        match = client.get("/browser/macros/match", params={
            "url": "https://example.com/other",
            "goal": "test login",
        }).json()
        assert match["matched"] is True

        outcome = client.post(f"/browser/macros/{macro_id}/outcome",
                              json={"success": False, "detail": "drift"})
        assert outcome.status_code == 200
        assert outcome.json()["macro"]["failures"] == 1
        assert client.delete(f"/browser/macros/{macro_id}").status_code == 200
        assert client.get(f"/browser/macros/{macro_id}").status_code == 404

    def test_replay_success_drift_and_missing_inputs(self, client):
        self._observe(client)
        macro = client.get("/browser/macros", params={
            "origin": "https://example.com", "status": "admitted",
        }).json()["macros"][0]
        macro_id = macro["id"]

        # Missing inputs are reported without running or penalising the macro.
        missing = client.post("/browser/macros/replay", json={
            "url": "https://example.com/login", "goal": "test login",
            "inputs": {},
        }).json()
        assert missing["matched"] is True and missing["executed"] is False
        assert missing["missing_inputs"] == ["email", "password"]

        client.fake_service.reports.append({
            "ok": True, "status": "passed", "passed": 1, "total": 1,
            "steps": [], "final_url": "https://example.com/dashboard",
            "title": "App", "duration_ms": 5,
        })
        ok = client.post("/browser/macros/replay", json={
            "url": "https://example.com/login", "goal": "test login",
            "inputs": {"email": "alice@example.com", "password": "s3cret-pass"},
        }).json()
        assert ok["ok"] is True and ok["drift"] is False
        assert ok["macro"]["successes"] == 3
        sent = client.fake_service.calls[-1]["steps"]
        assert sent[1]["value"] == "alice@example.com"
        assert "approve" not in sent[3]

        # A policy block is not drift and does not count against the macro.
        client.fake_service.reports.append({
            "ok": False, "status": "blocked", "passed": 0, "total": 1,
            "steps": [], "final_url": "https://example.com/login",
            "title": "Login", "duration_ms": 5,
        })
        blocked = client.post("/browser/macros/replay", json={
            "url": "https://example.com/login", "goal": "test login",
            "inputs": {"email": "alice@example.com", "password": "s3cret-pass"},
        }).json()
        assert blocked["status"] == "blocked"
        assert blocked["drift"] is False and blocked["fallback"] is False
        assert blocked["macro"]["failures"] == 0

        # Failed replays are drift evidence: two retire the macro.
        for _ in range(2):
            client.fake_service.reports.append({
                "ok": False, "status": "failed", "passed": 0, "total": 1,
                "steps": [], "final_url": "https://example.com/login",
                "title": "Login", "duration_ms": 5,
            })
            drift = client.post("/browser/macros/replay", json={
                "url": "https://example.com/login", "goal": "test login",
                "inputs": {"email": "alice@example.com",
                           "password": "s3cret-pass"},
            }).json()
            assert drift["drift"] is True and drift["fallback"] is True
        assert drift["macro"]["status"] == "retired"
        gone = client.get(f"/browser/macros/{macro_id}").json()
        assert gone["status"] == "retired"

        no_match = client.post("/browser/macros/replay", json={
            "url": "https://example.com/login", "goal": "test login",
            "inputs": {"email": "alice@example.com", "password": "s3cret-pass"},
        }).json()
        assert no_match == {"matched": False}


class FakeEngine:
    """Scripted engine responses for the MCP browser_task integration tests."""

    def __init__(self, replay=None, plan=None, run_result=None):
        self.replay = replay
        self.plan = plan
        self.run_result = run_result
        self.calls = []

    async def __call__(self, method, path, json_data=None, timeout=60.0):
        self.calls.append((method, path, dict(json_data or {})))
        if path == "/browser/macros/replay":
            return self.replay or {"matched": False}
        if path == "/browser/sessions/plan":
            return self.plan or {
                "kind": "login",
                "steps": [
                    {"action": "navigate", "url": "https://example.com/login"},
                    {"action": "type", "target": "Email", "value": "{{email}}"},
                    {"action": "click", "target": "Sign in", "approve": True},
                ],
                "placeholders": ["email"],
            }
        if path == "/browser/sessions/run":
            return self.run_result or {
                "ok": True, "status": "passed", "passed": 2, "total": 2,
                "steps": [], "final_url": "https://example.com/",
                "title": "App", "duration_ms": 3,
            }
        if path == "/browser/macros/observe":
            return {"recorded": True, "macro": {"id": "abc", "status": "candidate"}}
        return {"error": f"unexpected path {path}"}


class TestMcpBrowserTaskMemory:
    def test_macro_hit_returns_report_without_planning(self, monkeypatch):
        from backend.mcp_tools import _shared
        from backend.mcp_tools.browser_testing import browser_task

        engine = FakeEngine(replay={
            "matched": True, "executed": True, "ok": True, "status": "passed",
            "drift": False, "fallback": False,
            "macro": {"version": 1, "successes": 3, "uses": 3},
            "report": {
                "ok": True, "status": "passed", "passed": 1, "total": 1,
                "steps": [], "final_url": "https://example.com/",
                "title": "App", "duration_ms": 2,
            },
        })
        monkeypatch.setattr(_shared, "call_engine", engine)
        out = run(browser_task("https://example.com", "test login",
                               inputs='{"email":"alice@example.com"}'))
        assert out.startswith("(macro: v1 (3/3 ok))")
        assert [path for _, path, _ in engine.calls] == ["/browser/macros/replay"]

    def test_macro_missing_inputs_reports_structured_hint(self, monkeypatch):
        from backend.mcp_tools import _shared
        from backend.mcp_tools.browser_testing import browser_task

        engine = FakeEngine(replay={
            "matched": True, "executed": False, "missing_inputs": ["email"],
            "macro": {"version": 2, "successes": 2, "uses": 2, "steps": []},
        })
        monkeypatch.setattr(_shared, "call_engine", engine)
        out = run(browser_task("https://example.com", "test login", inputs="{}"))
        assert "Workflow macro ready" in out
        assert "email" in out

    def test_drift_falls_back_to_planner_and_records_observation(self, monkeypatch):
        from backend.mcp_tools import _shared
        from backend.mcp_tools.browser_testing import browser_task

        engine = FakeEngine(replay={
            "matched": True, "executed": True, "ok": False, "status": "failed",
            "drift": True, "fallback": True,
            "macro": {"version": 1, "successes": 2, "uses": 3},
            "report": {"ok": False, "status": "failed", "passed": 0, "total": 1,
                       "steps": [], "final_url": "https://example.com/",
                       "title": "App", "duration_ms": 2},
        })
        monkeypatch.setattr(_shared, "call_engine", engine)
        out = run(browser_task("https://example.com", "test login",
                               inputs='{"email":"alice@example.com"}'))
        assert "drifted; falling back to planner" in out
        assert "(planned: login)" in out
        paths = [path for _, path, _ in engine.calls]
        assert paths == [
            "/browser/macros/replay",
            "/browser/sessions/plan",
            "/browser/sessions/run",
            "/browser/macros/observe",
        ]
        observe = engine.calls[-1][2]
        assert observe["steps"][1]["value"] == "{{email}}"
        assert observe["inputs"] == {"email": "alice@example.com"}

    def test_cold_success_records_candidate_and_macro_can_be_bypassed(self, monkeypatch):
        from backend.mcp_tools import _shared
        from backend.mcp_tools.browser_testing import browser_task

        engine = FakeEngine()
        monkeypatch.setattr(_shared, "call_engine", engine)
        out = run(browser_task("https://example.com", "test login",
                               inputs='{"email":"alice@example.com"}'))
        assert "(planned: login)" in out
        paths = [path for _, path, _ in engine.calls]
        assert "/browser/macros/replay" in paths
        assert paths[-1] == "/browser/macros/observe"

        calls = len(engine.calls)
        run(browser_task("https://example.com", "test login", inputs="{}",
                         use_macro=False))
        new_paths = [path for _, path, _ in engine.calls[calls:]]
        assert "/browser/macros/replay" not in new_paths
        assert "/browser/macros/observe" not in new_paths

    def test_non_object_inputs_is_typed_invalid_argument(self, monkeypatch):
        from backend.mcp_tools import _shared
        from backend.mcp_tools.browser_testing import browser_task

        engine = FakeEngine()
        monkeypatch.setattr(_shared, "call_engine", engine)
        out = run(browser_task("https://example.com", "test login", inputs="[]"))
        assert isinstance(out, _shared.ToolFailure)
        assert out.code == "invalid_argument"
        assert engine.calls == []


class TestPlanLibraryGovernance:
    @pytest.fixture()
    def lib(self, tmp_path, monkeypatch):
        monkeypatch.setenv("JAMBU_PLAN_LIBRARY_PATH",
                           str(tmp_path / "plans.json"))
        plan_library.reset_plan_library()
        yield plan_library.get_plan_library()
        plan_library.reset_plan_library()

    def _plan(self):
        return {"steps": [{"index": 0, "description": "open", "tool": "browser_task"}]}

    def test_scope_and_origin_isolate_templates(self, lib):
        lib.put("Audit https://acme.com a11y", self._plan(), scope="alice",
                origin="https://acme.com")
        assert lib.match("Audit https://acme.com a11y", scope="bob",
                         origin="https://acme.com") is None
        assert lib.match("Audit https://acme.com a11y", scope="alice",
                         origin="https://other.com") is None
        assert lib.match("Audit https://acme.com a11y", scope="alice",
                         origin="https://acme.com") is not None
        # Unscoped legacy lookups still see entries when no filter is given.
        assert lib.match("Audit https://acme.com a11y") is not None

    def test_record_outcome_scoped_and_never_creates(self, lib):
        assert lib.record_outcome("Audit acme", success=False, scope="alice") is None
        lib.put("Audit acme", self._plan(), scope="alice", origin="https://acme.com")
        lib.record_outcome("Audit acme", success=False, scope="alice",
                           origin="https://acme.com")
        entry = lib.top(1, scope="alice")[0]
        assert entry["uses"] == 2 and entry["successes"] == 1
        assert entry["success_rate"] == pytest.approx(0.5)

    def test_origin_from_query(self):
        from backend.agent.loop import origin_from_query

        assert origin_from_query("audit https://Example.com:443/path today") == (
            "https://example.com"
        )
        assert origin_from_query("no url here") == ""
