"""Signed, one-time operator approval tokens for browser sessions."""
from __future__ import annotations

import asyncio

import pytest
from starlette.requests import Request

from backend.core.approval import (
    ApprovalError,
    act_operation,
    approval_secret,
    canonical_digest,
    issue_approval_token,
    signed_approvals_required,
    step_operation,
    verify_approval_token,
)
from backend.modules.browser_agent import BrowserAgentSession, SessionRefused

SECRET = "approval-test-secret"
ADMIN_KEY = "admin-test-key"


def run(coro):
    return asyncio.run(coro)


class _Page:
    def __init__(self):
        self.url = "https://example.com/"
        self.elements = [
            {"ref": "@e1", "tag": "button", "role": "", "type": "",
             "name": "Delete account", "href": ""},
            {"ref": "@e2", "tag": "input", "role": "", "type": "email",
             "name": "Email", "href": ""},
        ]
        self.clicks: list[str] = []
        self.typed: list[tuple[str, str]] = []
        self.evals: list[str] = []

    async def goto(self, url):
        self.url = url

    async def snapshot(self):
        return {"url": self.url, "title": "Test", "elements": self.elements,
                "text": "test page"}

    async def click(self, ref, **kwargs):
        self.clicks.append(ref)

    async def type_text(self, ref, text, **kwargs):
        self.typed.append((ref, text))

    async def eval_js(self, script):
        self.evals.append(script)
        return "result"

    async def current_url(self):
        return self.url


@pytest.fixture(autouse=True)
def approval_env(monkeypatch):
    monkeypatch.setenv("JAMBU_BROWSER_REQUIRE_SIGNED_APPROVALS", "1")
    monkeypatch.setenv("JAMBU_BROWSER_APPROVAL_SECRET", SECRET)
    monkeypatch.setenv("JAMBU_ADMIN_API_KEY", ADMIN_KEY)
    monkeypatch.delenv("JAMBU_BROWSER_APPROVAL_SECRET_FILE", raising=False)
    monkeypatch.delenv("JAMBU_BROWSER_APPROVAL_TTL", raising=False)
    yield
    monkeypatch.delenv("JAMBU_BROWSER_REQUIRE_SIGNED_APPROVALS", raising=False)


def make_session(page=None, **kwargs):
    page = page or _Page()
    defaults = dict(allow_domains=["example.com"], require_approval=True)
    defaults.update(kwargs)
    session = BrowserAgentSession("bs-approval", page, **defaults)
    run(session._read_state())
    return session, page


def issue(session, action="click", **fields):
    operation = act_operation(
        page_url=session.last_url, action=action, **fields,
    )
    return issue_approval_token(
        SECRET, session_id=session.id, operation=operation,
    )


class TestApprovalTokensModule:
    def test_issue_verify_roundtrip_and_bindings(self):
        op = {"kind": "act", "action": "click", "ref": "@e1"}
        issued = issue_approval_token(
            SECRET, session_id="bs-1", operation=op, ttl_seconds=60,
            now=1_700_000_000,
        )
        assert issued["token"].startswith("v1.")
        payload = verify_approval_token(
            issued["token"], SECRET, session_id="bs-1", operation=op,
            now=1_700_000_010,
        )
        assert payload["sid"] == "bs-1"
        assert payload["op"] == canonical_digest(op)
        assert payload["exp"] == 1_700_000_060

        with pytest.raises(ApprovalError) as exc:
            verify_approval_token(
                issued["token"], "wrong-secret", session_id="bs-1",
                operation=op, now=1_700_000_010,
            )
        assert exc.value.code == "approval_invalid"

        with pytest.raises(ApprovalError) as exc:
            verify_approval_token(
                issued["token"], SECRET, session_id="bs-2",
                operation=op, now=1_700_000_010,
            )
        assert exc.value.code == "approval_mismatch"

        with pytest.raises(ApprovalError) as exc:
            verify_approval_token(
                issued["token"], SECRET, session_id="bs-1",
                operation={**op, "ref": "@e2"}, now=1_700_000_010,
            )
        assert exc.value.code == "approval_mismatch"

        with pytest.raises(ApprovalError) as exc:
            verify_approval_token(
                issued["token"], SECRET, session_id="bs-1", operation=op,
                now=1_700_000_061,
            )
        assert exc.value.code == "approval_expired"

        with pytest.raises(ApprovalError) as exc:
            verify_approval_token(
                "v1.notbase64.sig", SECRET, session_id="bs-1", operation=op,
            )
        assert exc.value.code == "approval_invalid"

        with pytest.raises(ApprovalError) as exc:
            issue_approval_token("", session_id="bs-1", operation=op)
        assert exc.value.code == "approval_unavailable"

        with pytest.raises(ApprovalError) as exc:
            verify_approval_token(None, None, session_id="bs-1", operation=op)
        assert exc.value.code == "approval_unavailable"

    def test_secret_file_ttl_clamp_and_future_iat(self, tmp_path, monkeypatch):
        secret_file = tmp_path / "approval.secret"
        secret_file.write_text(SECRET + "\n", encoding="utf-8")
        monkeypatch.delenv("JAMBU_BROWSER_APPROVAL_SECRET", raising=False)
        monkeypatch.setenv("JAMBU_BROWSER_APPROVAL_SECRET_FILE", str(secret_file))
        assert approval_secret() == SECRET
        monkeypatch.setenv("JAMBU_BROWSER_APPROVAL_SECRET_FILE", str(tmp_path / "missing"))
        with pytest.raises(ApprovalError) as exc:
            approval_secret()
        assert exc.value.code == "approval_unavailable"

        monkeypatch.setenv("JAMBU_BROWSER_APPROVAL_TTL", "999999")
        issued = issue_approval_token(
            SECRET, session_id="bs-1", operation={"x": 1},
            now=1_700_000_000,
        )
        assert issued["ttl_seconds"] == 3600
        assert issued["expires_at"] == 1_700_003_600
        monkeypatch.setenv("JAMBU_BROWSER_APPROVAL_TTL", "0")
        assert issue_approval_token(
            SECRET, session_id="bs-1", operation={"x": 1},
        )["ttl_seconds"] == 1

        future = issue_approval_token(
            SECRET, session_id="bs-1", operation={"x": 1},
            now=1_700_000_000,
        )
        with pytest.raises(ApprovalError) as exc:
            verify_approval_token(
                future["token"], SECRET, session_id="bs-1",
                operation={"x": 1}, now=1_699_999_000,
            )
        assert exc.value.code == "approval_invalid"

    def test_signed_mode_env_and_step_operation_digest(self):
        assert signed_approvals_required() is True
        step = {"action": "click", "ref": "@e1", "approval_token": "ignored",
                "approve": True}
        other = {"action": "click", "ref": "@e1", "approve": False}
        assert step_operation(step) == step_operation(other)
        assert step_operation(step) != step_operation(
            {"action": "click", "ref": "@e2"}
        )


class TestSignedApprovalSession:
    def test_boolean_approve_disabled_and_token_allows_once(self):
        session, page = make_session()
        with pytest.raises(SessionRefused) as exc:
            run(session.act("click", "@e1", approve=True))
        assert exc.value.reason == "approval_required"
        assert "signed operator approval token" in exc.value.detail
        assert page.clicks == []
        assert session.receipts()["steps"][-1]["outcome"] == "blocked"

        issued = issue(session, "click", ref="@e1")
        ok = run(session.act("click", "@e1", approval_token=issued["token"]))
        assert ok["outcome"] == "ok"
        assert page.clicks == ["@e1"]

        with pytest.raises(SessionRefused) as exc:
            run(session.act("click", "@e1", approval_token=issued["token"]))
        assert exc.value.reason == "approval_replayed"
        assert page.clicks == ["@e1"]

        wrong_target = issue(session, "click", ref="@e2")
        with pytest.raises(SessionRefused) as exc:
            run(session.act("click", "@e1", approval_token=wrong_target["token"]))
        assert exc.value.reason == "approval_mismatch"

        # A token issued for the page before navigation no longer matches.
        stale = issue(session, "click", ref="@e1")
        page.url = "https://example.com/next"
        session.last_url = page.url
        with pytest.raises(SessionRefused) as exc:
            run(session.act("click", "@e1", approval_token=stale["token"]))
        assert exc.value.reason == "approval_mismatch"

    def test_missing_token_for_required_actions_is_blocked_for_all_acts(self):
        session, page = make_session()
        with pytest.raises(SessionRefused) as exc:
            run(session.act("type", "@e2", text="x@example.com", approve=True))
        assert exc.value.reason == "approval_required"
        assert page.typed == []
        with pytest.raises(SessionRefused) as exc:
            run(session.act("type", "@e2", text="x@example.com"))
        assert exc.value.reason == "approval_required"
        issued = issue(session, "type", ref="@e2", text="x@example.com")
        run(session.act(
            "type", "@e2", text="x@example.com",
            approval_token=issued["token"],
        ))
        assert page.typed == [("@e2", "x@example.com")]

    def test_selector_upload_webmcp_and_flow_boolean_are_disabled(self):
        session, page = make_session()
        with pytest.raises(SessionRefused) as exc:
            run(session.act_selector("click", "#submit", approve=True))
        assert exc.value.reason == "approval_required"
        with pytest.raises(SessionRefused) as exc:
            run(session.upload_files("@e1", ["/etc/hosts"], approve=True))
        assert exc.value.reason == "approval_required"

        report = run(session.run_flow([
            {"action": "click", "ref": "@e1", "approve": True},
        ]))
        assert report["ok"] is False
        assert report["steps"][0]["reason"] == "approval_required"
        assert page.clicks == []

    def test_flow_step_token_preapproves_whole_step_and_is_one_time(self):
        page = _Page()
        session = BrowserAgentSession(
            "bs-approval", page, allow_domains=["example.com"],
            require_approval=True,
        )
        run(session._read_state())
        step = {"action": "click", "ref": "@e1"}
        issued = issue_approval_token(
            SECRET, session_id=session.id, operation=step_operation(step),
        )
        report = run(session.run_flow([
            {**step, "approval_token": issued["token"]},
        ]))
        assert report["ok"] is True
        assert page.clicks == ["@e1"]

        replay = run(session.run_flow([
            {**step, "approval_token": issued["token"]},
        ]))
        assert replay["ok"] is False
        assert replay["steps"][0]["reason"] == "approval_replayed"

        eval_step = {"action": "evaluate", "script": "document.title"}
        eval_token = issue_approval_token(
            SECRET, session_id=session.id,
            operation=step_operation(eval_step),
        )
        eval_report = run(session.run_flow([
            {**eval_step, "approval_token": eval_token["token"]},
        ]))
        assert eval_report["ok"] is True
        assert page.evals == ["document.title"]

    def test_act_many_honours_tokens_and_ignores_top_level_approve(self):
        session, page = make_session()
        blocked = run(session.act_many(
            [{"action": "click", "ref": "@e1"}], approve=True,
        ))
        assert blocked["ok"] is False
        assert blocked["results"][0]["reason"] == "approval_required"

        token = issue(session, "click", ref="@e1")["token"]
        ok = run(session.act_many([
            {"action": "click", "ref": "@e1", "approval_token": token},
        ]))
        assert ok["ok"] is True
        assert page.clicks == ["@e1"]


class TestApprovalEndpoint:
    def _request(self, key=ADMIN_KEY):
        return Request({
            "type": "http",
            "method": "POST",
            "path": "/browser/sessions/bs-approval/approvals",
            "headers": [(b"x-admin-api-key", key.encode("utf-8"))],
            "query_string": b"",
        })

    def test_endpoint_issues_act_and_step_tokens_and_fails_closed(self, monkeypatch):
        import backend.routes.browser_sessions as routes

        session, page = make_session()
        monkeypatch.setattr(routes, "_get", lambda sid: session)
        issued = run(routes.issue_session_approval(
            session.id,
            routes.ApprovalIssueRequest(action="click", ref="@e1"),
            self._request(),
        ))
        assert issued["kind"] == "act" and issued["page"] == page.url
        out = run(session.act("click", "@e1", approval_token=issued["token"]))
        assert out["outcome"] == "ok"
        assert page.clicks == ["@e1"]

        step = {"action": "click", "ref": "@e1"}
        step_issued = run(routes.issue_session_approval(
            session.id,
            routes.ApprovalIssueRequest(kind="step", step=step),
            self._request(),
        ))
        assert step_issued["kind"] == "step"

        with pytest.raises(Exception) as exc:
            run(routes.issue_session_approval(
                session.id,
                routes.ApprovalIssueRequest(action="click", ref="@e1"),
                self._request(key="wrong"),
            ))
        assert getattr(exc.value, "status_code", None) == 403

        monkeypatch.delenv("JAMBU_ADMIN_API_KEY", raising=False)
        with pytest.raises(Exception) as exc:
            run(routes.issue_session_approval(
                session.id,
                routes.ApprovalIssueRequest(action="click", ref="@e1"),
                self._request(),
            ))
        assert getattr(exc.value, "status_code", None) == 403

        monkeypatch.setenv("JAMBU_ADMIN_API_KEY", ADMIN_KEY)
        monkeypatch.delenv("JAMBU_BROWSER_APPROVAL_SECRET", raising=False)
        with pytest.raises(Exception) as exc:
            run(routes.issue_session_approval(
                session.id,
                routes.ApprovalIssueRequest(action="click", ref="@e1"),
                self._request(),
            ))
        assert getattr(exc.value, "status_code", None) == 503

    def test_mcp_act_forwards_approval_token(self, monkeypatch):
        from backend.mcp_tools import _shared
        from backend.mcp_tools.browser_sessions import browser_session_act

        calls = []

        async def fake_call(*args, **kwargs):
            calls.append((args, kwargs))
            return {"outcome": "ok", "url": "https://example.com/"}

        monkeypatch.setattr(_shared, "call_engine", fake_call)
        out = run(browser_session_act(
            "bs-1", "click", ref="@e1", approval_token="v1.token.sig",
        ))
        assert "ok" in out
        payload = calls[0][0][2]
        assert payload["approval_token"] == "v1.token.sig"


class TestOperatorPolicy:
    def test_operator_domain_policy_and_force_flags(self, monkeypatch):
        from backend.modules.browser_agent_service import (
            enforce_operator_policy,
            operator_policy_domains,
        )

        monkeypatch.delenv("JAMBU_BROWSER_ALLOWED_DOMAINS", raising=False)
        monkeypatch.delenv("JAMBU_BROWSER_FORCE_APPROVAL", raising=False)
        monkeypatch.delenv("JAMBU_BROWSER_FORCE_SCRUB_PII", raising=False)
        assert operator_policy_domains() == []
        domains, approval, scrub = enforce_operator_policy(
            ["Example.COM"], False, False,
        )
        assert domains == ["example.com"]
        assert approval is False and scrub is False

        monkeypatch.setenv(
            "JAMBU_BROWSER_ALLOWED_DOMAINS", "example.com, internal.test",
        )
        assert operator_policy_domains() == ["example.com", "internal.test"]
        domains, _, _ = enforce_operator_policy(
            ["sub.example.com", "internal.test"], True, None,
        )
        assert domains == ["sub.example.com", "internal.test"]
        with pytest.raises(SessionRefused) as exc:
            enforce_operator_policy(["evil.example"], True, True)
        assert exc.value.reason == "blocked_domain"
        with pytest.raises(SessionRefused) as exc:
            enforce_operator_policy(["*"], True, True)
        assert exc.value.reason == "blocked_domain"

        monkeypatch.setenv("JAMBU_BROWSER_FORCE_APPROVAL", "1")
        monkeypatch.setenv("JAMBU_BROWSER_FORCE_SCRUB_PII", "1")
        _, approval, scrub = enforce_operator_policy(
            ["example.com"], False, False,
        )
        assert approval is True and scrub is True
