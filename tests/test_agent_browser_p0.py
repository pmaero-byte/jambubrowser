"""Regression tests for the first agent-browser P0 tranche.

Each test pins a failure that made the browser unsafe or unusable as an
agent tool:

* the engine's own HTTP surface must be unreachable from a page or an
  ``api`` step, even when the session allows private addresses;
* a credential-reveal endpoint is disabled unless the operator opts in;
* assertion failures must not echo the observed value back to the model;
* typed text must not land in the receipt chain;
* a ref whose live identity changed must fail ``stale_ref`` rather than
  dispatch onto the new element;
* MCP session close must be able to issue ``DELETE``;
* a replanned step must actually execute.

Run with ``pytest tests/test_agent_browser_p0.py``.
"""

from __future__ import annotations

import asyncio

import pytest

from backend.agent.builtin_tools import browser_task
from backend.agent.loop import Agent
from backend.agent.plan import Plan, PlanStep
from backend.agent.tools import ToolRegistry
from backend.agent.verifier import StepVerdict
from backend.modules.browser_agent import BrowserAgentSession
from backend.modules.browser_agent_errors import SessionRefused
from backend.modules.browser_assertions import evaluate_assert
from backend.modules.browser_debug import NetworkPolicy


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------------------
# Engine-origin denylist
# ---------------------------------------------------------------------------

class TestEngineOriginDenylist:
    def test_engine_urls_are_recognised_across_loopback_spellings(self):
        from backend.core.security import is_engine_url

        assert is_engine_url("http://127.0.0.1:8001/vault/credential/full?url=x")
        assert is_engine_url("http://localhost:8001/mcp/")
        assert is_engine_url("http://[::1]:8001/browser/sessions")

    def test_ordinary_local_ports_are_not_engine_origins(self):
        from backend.core.security import is_engine_url

        assert not is_engine_url("http://127.0.0.1:3000/")
        assert not is_engine_url("http://localhost:5173/")
        assert not is_engine_url("https://example.com/")

    def test_configured_public_engine_host_is_blocked(self, monkeypatch):
        from backend.core.security import is_engine_url

        monkeypatch.setenv("JAMBU_ENGINE_URL", "https://jambu.example.com")
        assert is_engine_url("https://jambu.example.com/mcp/")

    def test_dns_alias_to_loopback_on_an_engine_port_is_blocked(self, monkeypatch):
        import socket

        import backend.core.security as security

        monkeypatch.setattr(
            security.socket, "getaddrinfo",
            lambda *a, **k: [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "",
                 ("127.0.0.1", 8001)),
            ],
        )
        assert security.is_engine_url("http://engine-alias.example:8001/")

    def test_network_policy_blocks_engine_origin_even_with_private_allowed(self):
        policy = NetworkPolicy(["127.0.0.1"], allow_private=True)
        decision = policy.decide(
            "http://127.0.0.1:8001/vault/credential/full?url=https://example.com"
        )
        assert decision.allowed is False
        assert decision.reason == "engine_origin"

    def test_session_navigation_to_engine_is_refused(self):
        class Page:
            url = "about:blank"

            async def goto(self, url):
                self.url = url

            async def snapshot(self):
                return {"url": self.url, "title": "", "elements": [], "text": ""}

            async def current_url(self):
                return self.url

        session = BrowserAgentSession(
            "bs-test", Page(), allow_domains=["127.0.0.1"], allow_private=True,
            require_approval=True,
        )
        with pytest.raises(SessionRefused) as exc:
            run(session.navigate("http://127.0.0.1:8001/vault/credential/full"))
        assert exc.value.reason == "blocked_domain"


# ---------------------------------------------------------------------------
# Credential reveal is opt-in
# ---------------------------------------------------------------------------

class TestCredentialRevealGate:
    def _client(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from backend.routes.vault import router

        app = FastAPI()
        app.include_router(router)
        return TestClient(app)

    def test_reveal_is_disabled_by_default(self, monkeypatch):
        monkeypatch.delenv("JAMBU_VAULT_REVEAL_TOKEN", raising=False)
        monkeypatch.delenv("JAMBU_ALLOW_CREDENTIAL_REVEAL", raising=False)
        resp = self._client().get(
            "/vault/credential/full", params={"url": "https://example.com"}
        )
        assert resp.status_code == 403
        assert "disabled" in resp.json()["detail"].lower()

    def test_reveal_requires_the_configured_token(self, monkeypatch):
        monkeypatch.setenv("JAMBU_VAULT_REVEAL_TOKEN", "reveal-me")
        client = self._client()
        assert client.get(
            "/vault/credential/full", params={"url": "https://example.com"}
        ).status_code == 403
        assert client.get(
            "/vault/credential/full",
            params={"url": "https://example.com"},
            headers={"X-Jambu-Vault-Token": "wrong"},
        ).status_code == 403


# ---------------------------------------------------------------------------
# Assertion messages must not leak the observed value
# ---------------------------------------------------------------------------

class _ApiSession:
    def __init__(self, payload):
        self._last_api = {"json": payload, "status": 200}


class TestAssertionRedaction:
    def test_json_mismatch_reports_a_fingerprint_not_the_value(self):
        session = _ApiSession({"password": "hunter2"})
        ok, detail = run(evaluate_assert(
            session, {"action": "assert_json", "path": "password",
                      "expected": "not-it"}, {},
        ))
        assert ok is False
        assert "hunter2" not in detail
        assert "sha256:" in detail

    def test_json_match_does_not_echo_the_value_either(self):
        session = _ApiSession({"password": "hunter2"})
        ok, detail = run(evaluate_assert(
            session, {"action": "assert_json", "path": "password",
                      "expected": "hunter2"}, {},
        ))
        assert ok is True
        assert "hunter2" not in detail


# ---------------------------------------------------------------------------
# Ref identity and receipt redaction
# ---------------------------------------------------------------------------

class _Page:
    def __init__(self, elements):
        self.url = "https://example.com/"
        self.elements = elements
        self.text = ""
        self.clicks: list[str] = []
        self.typed: list[tuple[str, str]] = []
        self.live: dict | None = None

    async def goto(self, url):
        self.url = url

    async def snapshot(self):
        return {"url": self.url, "title": "Fake", "elements": self.elements,
                "text": self.text}

    async def click(self, ref):
        self.clicks.append(ref)

    async def type_text(self, ref, text):
        self.typed.append((ref, text))

    async def current_url(self):
        return self.url

    async def describe_ref(self, ref):
        if ref == "@e1" and self.live is not None:
            return self.live
        for element in self.elements:
            if element["ref"] == ref:
                return {
                    "tag": element["tag"],
                    "role": element.get("role", ""),
                    "name": element.get("name", ""),
                }
        return None


ELEMENTS = [
    {"ref": "@e1", "tag": "button", "role": "", "type": "", "name": "Home",
     "href": ""},
    {"ref": "@e2", "tag": "input", "role": "", "type": "password",
     "name": "Password", "href": ""},
]


class TestRefIdentity:
    def test_changed_identity_fails_stale_ref(self):
        page = _Page(list(ELEMENTS))
        page.live = {"tag": "button", "role": "", "name": "Delete account"}
        session = BrowserAgentSession(
            "bs-test", page, allow_domains=["example.com"],
            require_approval=True,
        )
        run(session.snapshot())
        with pytest.raises(SessionRefused) as exc:
            run(session.act("click", "@e1", approve=True))
        assert exc.value.reason == "stale_ref"
        assert page.clicks == []

    def test_matching_identity_dispatches(self):
        page = _Page(list(ELEMENTS))
        page.live = {"tag": "button", "role": "", "name": "Home"}
        session = BrowserAgentSession(
            "bs-test", page, allow_domains=["example.com"],
            require_approval=True,
        )
        run(session.snapshot())
        run(session.act("click", "@e1", approve=True))
        assert page.clicks == ["@e1"]

    def test_typed_text_is_not_written_to_the_receipt_chain(self):
        page = _Page(list(ELEMENTS))
        session = BrowserAgentSession(
            "bs-test", page, allow_domains=["example.com"],
            require_approval=False,
        )
        run(session.snapshot())
        run(session.act("type", "@e2", text="hunter2"))
        blob = str(session.receipts())
        assert "hunter2" not in blob
        assert "redacted" in blob


# ---------------------------------------------------------------------------
# MCP close can issue DELETE
# ---------------------------------------------------------------------------

class TestSharedDelete:
    def test_call_engine_dispatches_delete(self, monkeypatch):
        import backend.mcp_tools._shared as shared

        class Response:
            status_code = 200

            def json(self):
                return {"closed": True}

        class Client:
            def __init__(self, *a, **k):
                self.method = None

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def delete(self, url, timeout=None):
                self.method = ("DELETE", url)
                return Response()

        monkeypatch.setattr(shared.httpx, "AsyncClient", Client)
        assert run(shared.call_engine("DELETE", "/browser/sessions/bs-1")) == {
            "closed": True,
        }


# ---------------------------------------------------------------------------
# A replanned step must actually run
# ---------------------------------------------------------------------------

class TestReplanExecution:
    def test_replanned_step_executes_instead_of_being_skipped(self, monkeypatch):
        import backend.agent.loop as loop_mod

        calls: list[str] = []

        async def first():
            raise RuntimeError("boom")

        async def recovered():
            calls.append("recovered")
            return {"url": "https://example.com/recovered"}

        registry = ToolRegistry()
        registry.register("first", first)
        registry.register("recovered", recovered)
        agent = Agent(tool_registry=registry, auto_register_builtins=False)

        async def fake_decompose(query, available_tools=None, user_context=None,
                                 max_steps=None, prompt_template=None):
            return Plan(steps=[
                PlanStep(index=0, description="first attempt", tool="first"),
            ])

        async def fake_replan(query, step, evidence, available_tools=None,
                              max_steps=None, prompt_template=None):
            return Plan(steps=[
                PlanStep(index=0, description="recovery step", tool="recovered"),
            ])

        async def fake_verify(query, step, result, remaining, prompt_template=None):
            return StepVerdict(advanced=True, confidence=1.0, feedback="ok")

        monkeypatch.setattr(loop_mod, "decompose_goal", fake_decompose)
        monkeypatch.setattr(loop_mod, "replan", fake_replan)
        monkeypatch.setattr(loop_mod, "verify_step", fake_verify)

        async def collect():
            return [event async for event in agent.run("recover", run_id="R")]

        events = run(collect())
        assert calls == ["recovered"]
        assert [e.type.value for e in events][-1] == "run_completed"


# ---------------------------------------------------------------------------
# The native agent's observation-driven browser tool
# ---------------------------------------------------------------------------

class _TaskSession:
    id = "bs-task"
    last_url = "https://example.com/"

    def __init__(self, *, refuse: bool = False):
        self.refuse = refuse
        self.clicks: list[tuple[str, str, str]] = []
        self.catalog = {"@e1": {"name": "Sign in"}}

    async def navigate(self, url):
        self.last_url = url

    async def snapshot(self):
        return {
            "url": self.last_url, "title": "Example",
            "elements": [
                {"ref": "@e1", "tag": "button", "role": "button",
                 "name": "Sign in", "value": ""},
            ],
            "text": "Welcome to Example",
        }

    async def act(self, action, ref, text=""):
        if self.refuse:
            raise SessionRefused("approval_required", "element looks irreversible")
        self.clicks.append((action, ref, text))


class _TaskService:
    def __init__(self, session):
        self.session = session
        self.closed: list[str] = []

    async def open(self, **kwargs):
        return self.session

    async def close(self, session_id):
        self.closed.append(session_id)


class _FakeLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    async def chat(self, *args, **kwargs):
        reply = self.replies[min(self.calls, len(self.replies) - 1)]
        self.calls += 1
        return type("Response", (), {"content": reply})()


class TestBrowserTaskTool:
    def _wire(self, monkeypatch, session, replies):
        import backend.llm as llm_mod
        import backend.modules.browser_agent as agent_mod

        service = _TaskService(session)
        monkeypatch.setattr(
            agent_mod, "get_browser_agent_service", lambda: service,
        )
        monkeypatch.setattr(llm_mod, "get_default", lambda: _FakeLLM(replies))
        return service

    def test_observes_then_dispatches_one_action_at_a_time(self, monkeypatch):
        session = _TaskSession()
        service = self._wire(monkeypatch, session, [
            '{"action": "click", "ref": "@e1", "reason": "open sign-in"}',
            '{"action": "done", "answer": "Signed in"}',
        ])
        result = run(browser_task("https://example.com/", "sign in"))
        assert result["status"] == "done"
        assert result["answer"] == "Signed in"
        assert session.clicks == [("click", "@e1", "")]
        assert service.closed == ["bs-task"]

    def test_risky_action_stops_for_approval_instead_of_self_approving(self, monkeypatch):
        session = _TaskSession(refuse=True)
        self._wire(monkeypatch, session, [
            '{"action": "click", "ref": "@e1", "reason": "sign in"}',
        ])
        result = run(browser_task("https://example.com/", "sign in"))
        assert result["status"] == "needs_approval"
        assert result["target"] == "Sign in"
        assert session.clicks == []


class TestBrowsingAnswer:
    def test_browsing_evidence_overrides_a_plan_time_final_answer(self, monkeypatch):
        import backend.agent.loop as loop_mod

        async def browser_probe():
            return {"status": "done", "answer": "the page says 42"}

        async def plan_time_answer(text=""):
            return {"text": "I guessed 7 before looking", "is_final": True}

        registry = ToolRegistry()
        registry.register("browser_task", browser_probe)
        registry.register("final_answer", plan_time_answer)
        agent = Agent(tool_registry=registry, auto_register_builtins=False)

        async def fake_decompose(query, available_tools=None, user_context=None,
                                 max_steps=None, prompt_template=None):
            return Plan(steps=[
                PlanStep(index=0, description="look at the page", tool="browser_task"),
                PlanStep(index=1, description="answer", tool="final_answer",
                         args={"text": "I guessed 7 before looking"}),
            ])

        async def fake_verify(query, step, result, remaining, prompt_template=None):
            return StepVerdict(advanced=True, confidence=1.0, feedback="ok")

        class SynthLLM:
            async def chat(self, *args, **kwargs):
                return type("Response", (), {
                    "content": "The live page says 42.",
                    "usage": type("Usage", (), {
                        "prompt_tokens": 1, "completion_tokens": 1,
                        "total_tokens": 2, "cost_usd": 0.0,
                    })(),
                })()

        monkeypatch.setattr(loop_mod, "decompose_goal", fake_decompose)
        monkeypatch.setattr(loop_mod, "verify_step", fake_verify)
        monkeypatch.setattr(loop_mod, "get_default", lambda: SynthLLM())
        monkeypatch.setenv("JAMBU_QUARANTINE_OBSERVATIONS", "0")

        async def collect():
            return [event async for event in agent.run("what is it", run_id="R")]

        run(collect())
        assert agent._run_history[-1].answer == "The live page says 42."


