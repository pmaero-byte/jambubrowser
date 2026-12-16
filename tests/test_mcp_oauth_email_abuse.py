"""Per-IP throttling, email templates, resend and change-email tests."""
from __future__ import annotations

import base64
import json
import logging
import os
import sqlite3
import time
from urllib.parse import unquote

import pytest

RESOURCE = "http://testserver/mcp"
ISSUER = "http://testserver/oauth"
REDIRECT = "http://localhost:8765/callback"


@pytest.fixture(autouse=True)
def oauth_env(monkeypatch, tmp_path):
    monkeypatch.setenv("JAMBU_MCP_TOKEN", "static-token")
    monkeypatch.setenv("JAMBU_MCP_PUBLIC_URL", "http://testserver")
    for key in (
        "JAMBU_MCP_ISSUER", "JAMBU_MCP_AUTH_SERVER", "JAMBU_MCP_RESOURCE_URI",
        "JAMBU_MCP_OAUTH_SECRET", "JAMBU_MCP_OAUTH_JWKS",
        "JAMBU_MCP_OAUTH_JWKS_FILE", "JAMBU_MCP_OAUTH_JWKS_URI",
        "JAMBU_MCP_OAUTH_SIGNING_KEY", "JAMBU_OAUTH_AUTO_APPROVE",
        "JAMBU_OAUTH_USERS", "JAMBU_OAUTH_REQUIRE_LOGIN",
        "JAMBU_OAUTH_SESSION_SECRET",
        "JAMBU_OAUTH_OIDC_ISSUER", "JAMBU_OAUTH_OIDC_CLIENT_ID",
        "JAMBU_OAUTH_OIDC_CLIENT_SECRET", "JAMBU_OAUTH_OIDC_REDIRECT_URI",
        "JAMBU_OAUTH_SIGNUP_ENABLED", "JAMBU_OAUTH_PASSWORD_RESET_ENABLED",
        "JAMBU_OAUTH_EMAIL_BACKEND", "JAMBU_OAUTH_SMTP_HOST",
        "JAMBU_OAUTH_SMTP_PORT", "JAMBU_OAUTH_SMTP_USER",
        "JAMBU_OAUTH_SMTP_PASSWORD", "JAMBU_OAUTH_SMTP_FROM",
        "JAMBU_OAUTH_SMTP_STARTTLS", "JAMBU_OAUTH_SMTP_TIMEOUT",
        "JAMBU_OAUTH_EMAIL_LINK_BASE", "JAMBU_OAUTH_VERIFY_TTL",
        "JAMBU_OAUTH_RESET_TTL", "JAMBU_OAUTH_EMAIL_CHANGE_TTL",
        "JAMBU_OAUTH_EMAIL_TEMPLATES", "JAMBU_OAUTH_EMAIL_TEMPLATES_DIR",
        "JAMBU_OAUTH_TRUST_FORWARDED_FOR",
        "JAMBU_OAUTH_SIGNUP_RATE_LIMIT", "JAMBU_OAUTH_SIGNUP_RATE_WINDOW",
        "JAMBU_OAUTH_RESET_RATE_LIMIT", "JAMBU_OAUTH_RESET_RATE_WINDOW",
        "JAMBU_OAUTH_EMAIL_CHANGE_RATE_LIMIT",
        "JAMBU_OAUTH_EMAIL_CHANGE_RATE_WINDOW",
        "JAMBU_OAUTH_MASTER_KEY", "JAMBU_OAUTH_MASTER_KEY_FILE",
        "JAMBU_OAUTH_KEY_PROVIDER", "JAMBU_OAUTH_KEY_PROVIDER_COMMAND",
    ):
        monkeypatch.delenv(key, raising=False)
    db = tmp_path / "email-abuse.db"
    monkeypatch.setenv("JAMBU_OAUTH_DB", str(db))
    monkeypatch.setenv("JAMBU_OAUTH_CLIENTS", json.dumps({
        "local-agent": {
            "redirect_uris": [REDIRECT],
            "scopes": ["mcp:read", "mcp:tools"],
            "client_name": "Local Agent",
        },
    }))
    from backend.core.key_provider import reset_key_provider_cache
    from backend.mcp_http import reset_session_manager

    reset_key_provider_cache()
    reset_session_manager()
    yield db
    reset_session_manager()
    reset_key_provider_cache()


@pytest.fixture
def client(oauth_env):
    from starlette.testclient import TestClient

    from backend.mcp_http import build_app

    with TestClient(build_app()) as c:
        yield c


def _pkce():
    verifier = base64.urlsafe_b64encode(os.urandom(32)).rstrip(b"=").decode()
    from backend.mcp_oauth_server import pkce_challenge

    return verifier, pkce_challenge(verifier)


def _params():
    verifier, challenge = _pkce()
    return verifier, {
        "response_type": "code",
        "client_id": "local-agent",
        "redirect_uri": REDIRECT,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "scope": "mcp:read mcp:tools",
        "state": "state-1",
        "resource": RESOURCE,
    }


def _links(caplog, kind: str) -> list[str]:
    import re

    pattern = rf"/oauth/{kind}\?token=([A-Za-z0-9_\-%]+)"
    return [unquote(token) for token in re.findall(pattern, caplog.text)]


def _enable_flows(monkeypatch):
    monkeypatch.setenv("JAMBU_OAUTH_SIGNUP_ENABLED", "1")
    monkeypatch.setenv("JAMBU_OAUTH_PASSWORD_RESET_ENABLED", "1")
    monkeypatch.setenv("JAMBU_OAUTH_EMAIL_BACKEND", "console")


def _password_login(client, params, username, password):
    return client.post("/oauth/authorize", data={
        **params, "action": "login", "username": username,
        "password": password,
    }, follow_redirects=False)


class TestIpRateLimiting:
    def test_signup_and_reset_per_ip_limits_and_window_reset(
        self, client, monkeypatch, oauth_env, caplog,
    ):
        _enable_flows(monkeypatch)
        caplog.set_level(logging.INFO, logger="jambu.mcp.oauth_server")
        monkeypatch.setenv("JAMBU_OAUTH_TRUST_FORWARDED_FOR", "1")
        monkeypatch.setenv("JAMBU_OAUTH_SIGNUP_RATE_LIMIT", "2")
        monkeypatch.setenv("JAMBU_OAUTH_SIGNUP_RATE_WINDOW", "300")
        monkeypatch.setenv("JAMBU_OAUTH_RESET_RATE_LIMIT", "2")
        monkeypatch.setenv("JAMBU_OAUTH_RESET_RATE_WINDOW", "300")
        ip1 = {"X-Forwarded-For": "203.0.113.10"}
        ip2 = {"X-Forwarded-For": "203.0.113.11"}

        for _ in range(4):
            assert client.get("/oauth/signup", headers=ip1).status_code == 200
        bad = {
            "username": "alice", "email": "alice@example.com",
            "password": "alice-password-1", "password_confirm": "different",
        }
        assert client.post("/oauth/signup", data=bad, headers=ip1).status_code == 400
        assert client.post("/oauth/signup", data=bad, headers=ip1).status_code == 400
        caplog.clear()
        blocked = client.post("/oauth/signup", data={
            **bad, "password_confirm": "alice-password-1",
        }, headers=ip1)
        assert blocked.status_code == 429
        assert "Too many requests" in blocked.text
        assert int(blocked.headers["Retry-After"]) >= 1
        assert _links(caplog, "verify") == []
        with sqlite3.connect(oauth_env) as conn:
            row = conn.execute(
                "SELECT attempt_count, blocked_until FROM oauth_ip_throttle "
                "WHERE scope = 'signup' AND ip = ?",
                ("203.0.113.10",),
            ).fetchone()
        assert row[0] == 3 and row[1] is not None

        ok_other = client.post("/oauth/signup", data={
            "username": "bob", "email": "bob@example.com",
            "password": "bob-password-2", "password_confirm": "bob-password-2",
        }, headers=ip2)
        assert ok_other.status_code == 200 and _links(caplog, "verify")
        with sqlite3.connect(oauth_env) as conn:
            conn.execute(
                "UPDATE oauth_ip_throttle SET window_started_at = ?, "
                "blocked_until = ? WHERE scope = 'signup' AND ip = ?",
                (time.time() - 999, time.time() - 1, "203.0.113.10"),
            )
        caplog.clear()
        after_window = client.post("/oauth/signup", data={
            "username": "carol", "email": "carol@example.com",
            "password": "carol-password-3", "password_confirm": "carol-password-3",
        }, headers=ip1)
        assert after_window.status_code == 200 and _links(caplog, "verify")

        for _ in range(2):
            res = client.post("/oauth/forgot", data={"identifier": "nobody"},
                              headers=ip1)
            assert res.status_code == 200
        caplog.clear()
        limited = client.post("/oauth/forgot", data={"identifier": "nobody"},
                              headers=ip1)
        assert limited.status_code == 429
        assert int(limited.headers["Retry-After"]) >= 1
        assert "Too many requests" in limited.text
        assert client.get("/oauth/forgot", headers=ip1).status_code == 200
        assert client.post("/oauth/forgot", data={"identifier": "nobody"},
                           headers=ip2).status_code == 200
        with sqlite3.connect(oauth_env) as conn:
            conn.execute(
                "UPDATE oauth_ip_throttle SET window_started_at = ?, "
                "blocked_until = ? WHERE scope = 'reset' AND ip = ?",
                (time.time() - 999, time.time() - 1, "203.0.113.10"),
            )
        assert client.post("/oauth/forgot", data={"identifier": "nobody"},
                           headers=ip1).status_code == 200

        # Password-reset confirmation POSTs share the reset IP budget.
        reset_ip = {"X-Forwarded-For": "203.0.113.12"}
        first = client.post("/oauth/reset", data={
            "token": "bogus", "password": "new-password-1",
            "password_confirm": "new-password-1",
        }, headers=reset_ip)
        second = client.post("/oauth/reset", data={
            "token": "bogus", "password": "new-password-1",
            "password_confirm": "new-password-1",
        }, headers=reset_ip)
        third = client.post("/oauth/reset", data={
            "token": "bogus", "password": "new-password-1",
            "password_confirm": "new-password-1",
        }, headers=reset_ip)
        assert [first.status_code, second.status_code, third.status_code] == [
            400, 400, 429,
        ]

    def test_forwarded_for_ignored_unless_trusted(self, client, monkeypatch):
        _enable_flows(monkeypatch)
        monkeypatch.setenv("JAMBU_OAUTH_SIGNUP_RATE_LIMIT", "1")
        bad = {
            "username": "a", "email": "a@example.com",
            "password": "password-1", "password_confirm": "different",
        }
        first = client.post("/oauth/signup", data=bad, headers={
            "X-Forwarded-For": "198.51.100.1",
        })
        second = client.post("/oauth/signup", data=bad, headers={
            "X-Forwarded-For": "198.51.100.2",
        })
        assert first.status_code == 400 and second.status_code == 429
        with sqlite3.connect(os.environ["JAMBU_OAUTH_DB"]) as conn:
            ips = [row[0] for row in conn.execute(
                "SELECT ip FROM oauth_ip_throttle WHERE scope = 'signup'"
            ).fetchall()]
        assert ips == ["testclient"]


class TestEmailTemplatesAndFlows:
    def test_custom_templates_resend_and_fallback(
        self, client, monkeypatch, oauth_env, caplog, tmp_path,
    ):
        _enable_flows(monkeypatch)
        caplog.set_level(logging.INFO, logger="jambu.mcp.oauth_server")
        monkeypatch.setenv("JAMBU_OAUTH_EMAIL_TEMPLATES", json.dumps({
            "verify": {
                "subject": "Custom Verify {username}",
                "body": (
                    "Hi {username} open {link} exp={expires_hours}h "
                    "app={app_name}"
                ),
            },
            "reset": {
                "subject": "Custom Reset {email}",
                "body": "Reset {link} exp={expires_minutes}m",
            },
        }))
        payload = {
            "username": "alice", "email": "alice@example.com",
            "password": "alice-password-1",
            "password_confirm": "alice-password-1",
        }
        signup = client.post("/oauth/signup", data=payload)
        assert signup.status_code == 200
        assert '<a href="/oauth/resend">' in signup.text
        assert "Custom Verify alice" in caplog.text
        assert "Hi alice open http://testserver/oauth/verify?token=" in caplog.text
        assert "exp=24h app=Jambubrowser" in caplog.text
        token1 = _links(caplog, "verify")[-1]

        assert client.get("/oauth/resend").status_code == 200
        templates_dir = tmp_path / "templates"
        templates_dir.mkdir()
        (templates_dir / "verify_subject.txt").write_text(
            "Dir Verify {username}", encoding="utf-8",
        )
        (templates_dir / "verify_body.txt").write_text(
            "Dir body {link} minutes={expires_minutes}", encoding="utf-8",
        )
        monkeypatch.setenv("JAMBU_OAUTH_EMAIL_TEMPLATES_DIR", str(templates_dir))
        caplog.clear()
        resent = client.post("/oauth/resend", data={
            "identifier": "ALICE@example.com",
        })
        assert resent.status_code == 200
        assert "If a pending signup matches" in resent.text
        assert "Dir Verify alice" in caplog.text
        assert "Dir body http://testserver/oauth/verify?token=" in caplog.text
        assert "minutes=1440" in caplog.text
        token2 = _links(caplog, "verify")[-1]
        assert token2 != token1
        assert client.get("/oauth/verify", params={"token": token1}).status_code == 400
        assert client.get("/oauth/verify", params={"token": token2}).status_code == 200

        caplog.clear()
        unknown = client.post("/oauth/resend", data={"identifier": "nobody"})
        assert unknown.status_code == 200
        assert "If a pending signup matches" in unknown.text
        assert _links(caplog, "verify") == []
        verified_again = client.post(
            "/oauth/resend", data={"identifier": "alice"},
        )
        assert verified_again.status_code == 200
        assert _links(caplog, "verify") == []

        from backend.mcp_oauth_server import set_user_email

        assert set_user_email("alice", "alice@example.com") is True
        monkeypatch.delenv("JAMBU_OAUTH_EMAIL_TEMPLATES_DIR")
        caplog.clear()
        forgot = client.post("/oauth/forgot", data={"identifier": "alice"})
        assert forgot.status_code == 200
        assert "Custom Reset alice@example.com" in caplog.text
        assert "Reset http://testserver/oauth/reset?token=" in caplog.text
        assert "exp=30m" in caplog.text
        assert _links(caplog, "reset")

        monkeypatch.setenv("JAMBU_OAUTH_EMAIL_TEMPLATES", json.dumps({
            "verify": {
                "subject": "Broken {missing}", "body": "Broken {missing}",
            },
        }))
        caplog.clear()
        fallback = client.post("/oauth/signup", data={
            "username": "bob", "email": "bob@example.com",
            "password": "bob-password-2", "password_confirm": "bob-password-2",
        })
        assert fallback.status_code == 200
        assert "Verify your Jambubrowser account" in caplog.text
        assert "using defaults" in caplog.text
        assert _links(caplog, "verify")

    def test_change_email_flow_errors_expiry_and_rate_limit(
        self, client, monkeypatch, oauth_env, caplog,
    ):
        from backend.mcp_oauth_server import (
            create_user,
            disable_user,
            provision_oidc_user,
            request_email_change,
            set_user_email,
        )

        _enable_flows(monkeypatch)
        caplog.set_level(logging.INFO, logger="jambu.mcp.oauth_server")
        monkeypatch.setenv("JAMBU_OAUTH_TRUST_FORWARDED_FOR", "1")
        monkeypatch.setenv("JAMBU_OAUTH_EMAIL_CHANGE_RATE_LIMIT", "2")
        create_user("alice", "alice-password-1")
        create_user("bob", "bob-password-2")
        set_user_email("alice", "old@example.com")
        set_user_email("bob", "bob@example.com")

        assert client.get("/oauth/change-email").status_code == 401
        assert client.post(
            "/oauth/change-email", data={"new_email": "x@example.com"},
        ).status_code == 401
        _, params = _params()
        login = _password_login(
            client, params, "alice", "alice-password-1",
        )
        assert login.status_code == 200 and "Signed in as" in login.text
        passkeys_page = client.get("/oauth/passkeys")
        assert passkeys_page.status_code == 200
        assert "/oauth/change-email" in passkeys_page.text
        form = client.get("/oauth/change-email")
        assert form.status_code == 200
        assert "old@example.com" in form.text and 'name="new_email"' in form.text

        ip1 = {"X-Forwarded-For": "198.51.100.20"}
        ip2 = {"X-Forwarded-For": "198.51.100.21"}
        invalid = client.post(
            "/oauth/change-email", data={"new_email": "bad-email"}, headers=ip1,
        )
        assert invalid.status_code == 400 and "invalid email" in invalid.text
        duplicate = client.post("/oauth/change-email", data={
            "new_email": "bob@example.com",
        }, headers=ip1)
        assert duplicate.status_code == 409 and "already registered" in duplicate.text
        caplog.clear()
        limited = client.post("/oauth/change-email", data={
            "new_email": "new@example.com",
        }, headers=ip1)
        assert limited.status_code == 429
        assert int(limited.headers["Retry-After"]) >= 1
        assert _links(caplog, "change-email/verify") == []

        accepted = client.post("/oauth/change-email", data={
            "new_email": "New@Example.com",
        }, headers=ip2)
        assert accepted.status_code == 200
        assert "Check your new email" in accepted.text
        assert "Confirm your new Jambubrowser email" in caplog.text
        token = _links(caplog, "change-email/verify")[-1]
        with sqlite3.connect(oauth_env) as conn:
            stored_hash = conn.execute(
                "SELECT token_hash FROM oauth_email_change_tokens"
            ).fetchone()[0]
        assert token not in stored_hash
        assert client.get("/oauth/change-email").text.find("old@example.com") >= 0

        verified = client.get(
            "/oauth/change-email/verify", params={"token": token},
        )
        assert verified.status_code == 200
        assert "Email updated" in verified.text
        assert "new@example.com" in verified.text
        with sqlite3.connect(oauth_env) as conn:
            assert conn.execute(
                "SELECT email FROM oauth_users WHERE username = 'alice'"
            ).fetchone()[0] == "new@example.com"
        assert client.get(
            "/oauth/change-email/verify", params={"token": token},
        ).status_code == 400

        unchanged = client.post("/oauth/change-email", data={
            "new_email": "new@example.com",
        }, headers={"X-Forwarded-For": "198.51.100.22"})
        assert unchanged.status_code == 400
        assert "unchanged" in unchanged.text

        import backend.mcp_oauth_server as oauth_server

        original_deliver = oauth_server._render_and_deliver_email
        monkeypatch.setattr(
            oauth_server, "_render_and_deliver_email",
            lambda *a, **k: (_ for _ in ()).throw(RuntimeError("smtp down")),
        )
        failed = client.post("/oauth/change-email", data={
            "new_email": "third@example.com",
        }, headers={"X-Forwarded-For": "198.51.100.23"})
        assert failed.status_code == 503
        assert "Email delivery failed" in failed.text
        with sqlite3.connect(oauth_env) as conn:
            assert conn.execute(
                "SELECT COUNT(*) FROM oauth_email_change_tokens "
                "WHERE username = 'alice'"
            ).fetchone()[0] == 0
        monkeypatch.setattr(
            oauth_server, "_render_and_deliver_email", original_deliver,
        )

        pending = request_email_change("alice", "fourth@example.com")
        with sqlite3.connect(oauth_env) as conn:
            conn.execute(
                "UPDATE oauth_email_change_tokens SET expires_at = ?",
                (time.time() - 1,),
            )
        assert client.get(
            "/oauth/change-email/verify", params={"token": pending["token"]},
        ).status_code == 400

        provision_oidc_user("https://idp.example", {
            "sub": "sso-1", "preferred_username": "federated",
        })
        with pytest.raises(ValueError, match="identity provider"):
            request_email_change("federated", "fed@example.com")
        disable_user("alice")
        with pytest.raises(ValueError, match="disabled"):
            request_email_change("alice", "fifth@example.com")
