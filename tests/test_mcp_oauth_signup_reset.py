"""Self-signup verification and password-reset tests for built-in OAuth."""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import sqlite3
import ssl
import subprocess
import sys
import time
from urllib.parse import parse_qs, unquote, urlsplit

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
        "JAMBU_OAUTH_KEY_ROTATE_DAYS", "JAMBU_OAUTH_KEY_GRACE_SECONDS",
        "JAMBU_OAUTH_SESSION_SECRET",
        "JAMBU_OAUTH_OIDC_ISSUER", "JAMBU_OAUTH_OIDC_CLIENT_ID",
        "JAMBU_OAUTH_OIDC_CLIENT_SECRET", "JAMBU_OAUTH_OIDC_REDIRECT_URI",
        "JAMBU_OAUTH_TOTP_ISSUER", "JAMBU_OAUTH_TOTP_WINDOW",
        "JAMBU_OAUTH_MFA_CHALLENGE_TTL", "JAMBU_OAUTH_MFA_MAX_ATTEMPTS",
        "JAMBU_OAUTH_TOTP_CODE", "JAMBU_OAUTH_RECOVERY_CODE_COUNT",
        "JAMBU_OAUTH_LOGIN_MAX_ATTEMPTS", "JAMBU_OAUTH_LOGIN_WINDOW_SECONDS",
        "JAMBU_OAUTH_LOGIN_LOCKOUT_SECONDS",
        "JAMBU_OAUTH_SIGNUP_ENABLED", "JAMBU_OAUTH_PASSWORD_RESET_ENABLED",
        "JAMBU_OAUTH_EMAIL_BACKEND", "JAMBU_OAUTH_SMTP_HOST",
        "JAMBU_OAUTH_SMTP_PORT", "JAMBU_OAUTH_SMTP_USER",
        "JAMBU_OAUTH_SMTP_PASSWORD", "JAMBU_OAUTH_SMTP_FROM",
        "JAMBU_OAUTH_SMTP_STARTTLS", "JAMBU_OAUTH_SMTP_TIMEOUT",
        "JAMBU_OAUTH_EMAIL_LINK_BASE", "JAMBU_OAUTH_VERIFY_TTL",
        "JAMBU_OAUTH_RESET_TTL",
    ):
        monkeypatch.delenv(key, raising=False)
    db = tmp_path / "signup-reset.db"
    monkeypatch.setenv("JAMBU_OAUTH_DB", str(db))
    monkeypatch.setenv("JAMBU_OAUTH_CLIENTS", json.dumps({
        "local-agent": {
            "redirect_uris": [REDIRECT],
            "scopes": ["mcp:read", "mcp:tools"],
            "client_name": "Local Agent",
        },
    }))
    from backend.mcp_http import reset_session_manager

    reset_session_manager()
    yield db
    reset_session_manager()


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
    pattern = rf"/oauth/{kind}\?token=([A-Za-z0-9_\-%]+)"
    return [unquote(token) for token in re.findall(pattern, caplog.text)]


def _enable_email_and_flows(monkeypatch):
    monkeypatch.setenv("JAMBU_OAUTH_SIGNUP_ENABLED", "1")
    monkeypatch.setenv("JAMBU_OAUTH_PASSWORD_RESET_ENABLED", "1")
    monkeypatch.setenv("JAMBU_OAUTH_EMAIL_BACKEND", "console")


class TestSignupFlow:
    def test_signup_and_reset_disabled_by_default(self, client, caplog):
        from backend.mcp_oauth_server import auth_server_status, create_user

        create_user("existing", "existing-password")
        assert client.get("/oauth/signup").status_code == 404
        assert client.post("/oauth/signup", data={
            "username": "x", "email": "x@example.com", "password": "password1",
            "password_confirm": "password1",
        }).status_code == 404
        assert client.get("/oauth/forgot").status_code == 404
        assert client.post("/oauth/forgot", data={"identifier": "existing"}).status_code == 404
        assert client.get("/oauth/reset", params={"token": "x"}).status_code == 404
        _, params = _params()
        login_page = client.get("/oauth/authorize", params=params)
        assert login_page.status_code == 200
        assert "signup-link" not in login_page.text
        assert "forgot-link" not in login_page.text
        status = auth_server_status()
        assert status["signup_enabled"] is False
        assert status["password_reset_enabled"] is False
        assert status["email_backend"] == "unconfigured"
        assert "token=" not in caplog.text

    def test_signup_form_validation_unconfigured_backend_and_links(
        self, client, monkeypatch, oauth_env, caplog,
    ):
        from backend.mcp_oauth_server import create_user

        create_user("existing", "existing-password")
        monkeypatch.setenv("JAMBU_OAUTH_SIGNUP_ENABLED", "1")
        monkeypatch.setenv("JAMBU_OAUTH_PASSWORD_RESET_ENABLED", "1")
        _, params = _params()
        login_page = client.get("/oauth/authorize", params=params)
        assert 'id="signup-link"' in login_page.text
        assert 'id="forgot-link"' in login_page.text
        assert 'href="/oauth/signup"' in login_page.text
        assert 'href="/oauth/forgot"' in login_page.text

        form = client.get("/oauth/signup")
        assert form.status_code == 200
        assert 'name="username"' in form.text and 'name="password_confirm"' in form.text

        mismatch = client.post("/oauth/signup", data={
            "username": "alice", "email": "alice@example.com",
            "password": "alice-password-1", "password_confirm": "different",
        })
        assert mismatch.status_code == 400
        assert "Passwords do not match" in mismatch.text
        bad_email = client.post("/oauth/signup", data={
            "username": "alice", "email": "not-an-email",
            "password": "alice-password-1",
            "password_confirm": "alice-password-1",
        })
        assert bad_email.status_code == 400 and "invalid email" in bad_email.text
        bad_user = client.post("/oauth/signup", data={
            "username": "bad user!", "email": "alice@example.com",
            "password": "alice-password-1",
            "password_confirm": "alice-password-1",
        })
        assert bad_user.status_code == 400 and "username" in bad_user.text
        bad_pass = client.post("/oauth/signup", data={
            "username": "alice", "email": "alice@example.com",
            "password": "short", "password_confirm": "short",
        })
        assert bad_pass.status_code == 400 and "at least 8" in bad_pass.text

        unconfigured = client.post("/oauth/signup", data={
            "username": "alice", "email": "alice@example.com",
            "password": "alice-password-1",
            "password_confirm": "alice-password-1",
        })
        assert unconfigured.status_code == 503
        assert "not configured" in unconfigured.text
        with sqlite3.connect(oauth_env) as conn:
            assert conn.execute(
                "SELECT COUNT(*) FROM oauth_signup_tokens"
            ).fetchone()[0] == 0
        assert "token=" not in caplog.text

        monkeypatch.setenv("JAMBU_OAUTH_EMAIL_BACKEND", "console")
        caplog.clear()
        monkeypatch.setattr(
            "backend.mcp_oauth_server._deliver_email",
            lambda *a, **k: (_ for _ in ()).throw(RuntimeError("smtp down")),
        )
        failed = client.post("/oauth/signup", data={
            "username": "alice", "email": "alice@example.com",
            "password": "alice-password-1",
            "password_confirm": "alice-password-1",
        })
        assert failed.status_code == 503 and "Email delivery failed" in failed.text
        with sqlite3.connect(oauth_env) as conn:
            assert conn.execute(
                "SELECT COUNT(*) FROM oauth_signup_tokens"
            ).fetchone()[0] == 0

    def test_signup_verify_resend_duplicates_expiry_and_login(
        self, client, monkeypatch, oauth_env, caplog,
    ):
        from backend.mcp_oauth import validate_jwt_access_token
        from backend.mcp_oauth_server import user_count

        _enable_email_and_flows(monkeypatch)
        monkeypatch.setenv("JAMBU_OAUTH_EMAIL_LINK_BASE", "https://auth.example.com")
        caplog.set_level(logging.INFO, logger="jambu.mcp.oauth_server")
        payload = {
            "username": "alice", "email": "Alice@Example.com",
            "password": "alice-password-1",
            "password_confirm": "alice-password-1",
        }
        first = client.post("/oauth/signup", data=payload)
        assert first.status_code == 200, first.text
        assert "Check your email" in first.text
        assert "alice@example.com" in first.text
        links1 = _links(caplog, "verify")
        assert len(links1) == 1
        assert "https://auth.example.com/oauth/verify?token=" in caplog.text
        token1 = links1[0]
        assert user_count() == 0
        with sqlite3.connect(oauth_env) as conn:
            rows = conn.execute(
                "SELECT token_hash, password_hash, email FROM oauth_signup_tokens"
            ).fetchall()
        assert len(rows) == 1
        token_hash, password_hash, stored_email = rows[0]
        assert token1 not in token_hash and token1 not in first.text
        assert password_hash.startswith("pbkdf2_sha256$")
        assert "alice-password-1" not in password_hash
        assert stored_email == "alice@example.com"

        # Requesting signup again before verification rotates the token.
        caplog.clear()
        second = client.post("/oauth/signup", data=payload)
        assert second.status_code == 200
        token2 = _links(caplog, "verify")[-1]
        assert token2 != token1
        stale = client.get("/oauth/verify", params={"token": token1})
        assert stale.status_code == 400
        assert "invalid or expired" in stale.text

        verified = client.get("/oauth/verify", params={"token": token2})
        assert verified.status_code == 200
        assert "Email verified" in verified.text and "alice" in verified.text
        assert user_count() == 1
        reused = client.get("/oauth/verify", params={"token": token2})
        assert reused.status_code == 400
        duplicate = client.post("/oauth/signup", data=payload)
        assert duplicate.status_code == 409
        assert "already registered" in duplicate.text
        duplicate_email = client.post("/oauth/signup", data={
            **payload, "username": "alice2",
        })
        assert duplicate_email.status_code == 409

        # Verified signup account can complete the full OAuth login flow.
        verifier, params = _params()
        login = client.post("/oauth/authorize", data={
            **params, "action": "login", "username": "alice",
            "password": "alice-password-1",
        }, follow_redirects=False)
        assert login.status_code == 200
        assert "Signed in as" in login.text and "alice" in login.text
        cookie = login.headers.get("set-cookie", "")
        assert "jambu_oauth_session=" in cookie
        approve = client.post(
            "/oauth/authorize",
            data={**params, "decision": "approve"},
            follow_redirects=False,
        )
        assert approve.status_code == 302
        query = parse_qs(urlsplit(approve.headers["location"]).query)
        token_res = client.post("/oauth/token", data={
            "grant_type": "authorization_code",
            "client_id": "local-agent",
            "code": query["code"][0],
            "redirect_uri": REDIRECT,
            "code_verifier": verifier,
            "resource": RESOURCE,
        })
        assert token_res.status_code == 200, token_res.text
        claims = validate_jwt_access_token(
            token_res.json()["access_token"], expected_issuer=ISSUER,
        )
        assert claims["sub"] == "alice"

        # Expired pending signup tokens fail verification.
        from backend.mcp_oauth_server import register_signup

        pending = register_signup("dave", "dave@example.com", "dave-password-1")
        with sqlite3.connect(oauth_env) as conn:
            conn.execute(
                "UPDATE oauth_signup_tokens SET expires_at = ? "
                "WHERE username = 'dave'",
                (time.time() - 1,),
            )
        expired = client.get("/oauth/verify", params={"token": pending["token"]})
        assert expired.status_code == 400 and "invalid or expired" in expired.text

        # A pending username colliding with a different email is rejected.
        register_signup("erin", "erin@example.com", "erin-password-1")
        collision = client.post("/oauth/signup", data={
            "username": "erin", "email": "other@example.com",
            "password": "erin-password-1",
            "password_confirm": "erin-password-1",
        })
        assert collision.status_code == 409
        assert "awaiting verification" in collision.text

    def test_smtp_delivery_backend(self, monkeypatch):
        from backend.mcp_oauth_server import _deliver_email

        instances = []

        class FakeSMTP:
            def __init__(self, host, port, timeout=None):
                self.host, self.port, self.timeout = host, port, timeout
                self.calls = []
                self.message = None
                instances.append(self)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def ehlo(self):
                self.calls.append("ehlo")

            def starttls(self, context=None):
                self.calls.append(("starttls", isinstance(context, ssl.SSLContext)))
                return 220, b"ok"

            def login(self, user, password):
                self.calls.append(("login", user, password))

            def send_message(self, message):
                self.message = message
                self.calls.append("send_message")
                return {}

        monkeypatch.setattr("backend.mcp_oauth_server.smtplib.SMTP", FakeSMTP)
        monkeypatch.setenv("JAMBU_OAUTH_EMAIL_BACKEND", "smtp")
        monkeypatch.setenv("JAMBU_OAUTH_SMTP_HOST", "smtp.example.com")
        monkeypatch.setenv("JAMBU_OAUTH_SMTP_PORT", "2525")
        monkeypatch.setenv("JAMBU_OAUTH_SMTP_USER", "mailer")
        monkeypatch.setenv("JAMBU_OAUTH_SMTP_PASSWORD", "smtp-secret")
        monkeypatch.setenv("JAMBU_OAUTH_SMTP_FROM", "auth@example.com")
        monkeypatch.setenv("JAMBU_OAUTH_SMTP_TIMEOUT", "3.5")
        _deliver_email("user@example.com", "Hello", "Body link")
        assert len(instances) == 1
        smtp = instances[0]
        assert smtp.host == "smtp.example.com" and smtp.port == 2525
        assert smtp.timeout == 3.5
        assert smtp.calls == [
            "ehlo", ("starttls", True), "ehlo",
            ("login", "mailer", "smtp-secret"), "send_message",
        ]
        assert smtp.message["To"] == "user@example.com"
        assert smtp.message["From"] == "auth@example.com"
        assert smtp.message["Subject"] == "Hello"
        assert "Body link" in smtp.message.get_content()

        monkeypatch.setenv("JAMBU_OAUTH_SMTP_STARTTLS", "0")
        _deliver_email("user@example.com", "Hello2", "Body2")
        assert "starttls" not in [str(c) for c in instances[-1].calls]
        assert "ehlo" not in instances[-1].calls


class TestPasswordResetFlow:
    def test_forgot_and_reset_password_invalidates_session_and_token(
        self, client, monkeypatch, oauth_env, caplog,
    ):
        from backend.mcp_oauth_server import (
            create_user,
            set_user_email,
            user_count,
            verify_session,
        )

        _enable_email_and_flows(monkeypatch)
        caplog.set_level(logging.INFO, logger="jambu.mcp.oauth_server")
        create_user("alice", "alice-password-1")
        assert set_user_email("alice", "alice@example.com") is True
        _, params = _params()
        login = client.post("/oauth/authorize", data={
            **params, "action": "login", "username": "alice",
            "password": "alice-password-1",
        }, follow_redirects=False)
        assert login.status_code == 200 and "Signed in as" in login.text
        cookie = login.headers["set-cookie"].split("jambu_oauth_session=", 1)[1]
        old_session = unquote(cookie.split(";", 1)[0])
        assert verify_session(old_session) is not None

        form = client.get("/oauth/forgot")
        assert form.status_code == 200 and 'name="identifier"' in form.text
        caplog.clear()
        requested = client.post("/oauth/forgot", data={"identifier": "alice"})
        assert requested.status_code == 200
        assert "If an account matches" in requested.text
        tokens = _links(caplog, "reset")
        assert len(tokens) == 1
        reset_token = tokens[0]
        with sqlite3.connect(oauth_env) as conn:
            stored = conn.execute(
                "SELECT token_hash FROM oauth_password_reset_tokens "
                "WHERE username = 'alice'"
            ).fetchone()[0]
        assert reset_token not in stored

        caplog.clear()
        unknown = client.post("/oauth/forgot", data={"identifier": "nobody"})
        assert unknown.status_code == 200 and "If an account matches" in unknown.text
        assert _links(caplog, "reset") == []

        reset_form = client.get("/oauth/reset", params={"token": reset_token})
        assert reset_form.status_code == 200
        assert 'name="password_confirm"' in reset_form.text
        assert client.get("/oauth/reset", params={"token": "bad-token"}).status_code == 400

        mismatch = client.post("/oauth/reset", data={
            "token": reset_token, "password": "new-password-1",
            "password_confirm": "different-password",
        })
        assert mismatch.status_code == 400 and "Passwords do not match" in mismatch.text
        assert client.get("/oauth/reset", params={"token": reset_token}).status_code == 200
        weak = client.post("/oauth/reset", data={
            "token": reset_token, "password": "short",
            "password_confirm": "short",
        })
        assert weak.status_code == 400 and "at least 8" in weak.text
        assert client.get("/oauth/reset", params={"token": reset_token}).status_code == 200

        updated = client.post("/oauth/reset", data={
            "token": reset_token, "password": "alice-password-new",
            "password_confirm": "alice-password-new",
        })
        assert updated.status_code == 200 and "Password updated" in updated.text
        assert verify_session(old_session) is None
        assert client.get("/oauth/reset", params={"token": reset_token}).status_code == 400
        repeat = client.post("/oauth/reset", data={
            "token": reset_token, "password": "another-password-2",
            "password_confirm": "another-password-2",
        })
        assert repeat.status_code == 400

        client.cookies.clear()
        old_login = client.post("/oauth/authorize", data={
            **params, "action": "login", "username": "alice",
            "password": "alice-password-1",
        }, follow_redirects=False)
        assert old_login.status_code == 401
        new_login = client.post("/oauth/authorize", data={
            **params, "action": "login", "username": "alice",
            "password": "alice-password-new",
        }, follow_redirects=False)
        assert new_login.status_code == 200 and "Signed in as" in new_login.text
        assert "jambu_oauth_session=" in new_login.headers.get("set-cookie", "")
        assert user_count() == 1

        # Expired reset token and disabled account reset tokens are rejected.
        from backend.mcp_oauth_server import create_password_reset, disable_user

        expired = create_password_reset("alice")
        assert expired is not None
        with sqlite3.connect(oauth_env) as conn:
            conn.execute(
                "UPDATE oauth_password_reset_tokens SET expires_at = ? "
                "WHERE username = 'alice'",
                (time.time() - 1,),
            )
        assert client.get(
            "/oauth/reset", params={"token": expired["token"]},
        ).status_code == 400
        disabled_token = create_password_reset("alice")
        assert disabled_token is not None
        assert disable_user("alice") is True
        assert client.get(
            "/oauth/reset", params={"token": disabled_token["token"]},
        ).status_code == 400

        # Forgot-password for disabled/unknown/federated users is generic and silent.
        from backend.mcp_oauth_server import provision_oidc_user

        provision_oidc_user("https://idp.example", {
            "sub": "sso-1", "preferred_username": "federated",
            "email": "fed@example.com",
        })
        caplog.clear()
        for identifier in ("nobody", "alice", "federated"):
            res = client.post("/oauth/forgot", data={"identifier": identifier})
            assert res.status_code == 200
            assert "If an account matches" in res.text
        assert _links(caplog, "reset") == []

    def test_reset_clears_recovery_codes_throttle_and_sessions(
        self, client, monkeypatch, oauth_env, caplog,
    ):
        from backend.mcp_oauth_server import (
            _totp_code,
            confirm_totp,
            create_user,
            enroll_totp,
            generate_recovery_codes,
            login_lockout_remaining,
            recovery_code_status,
            set_user_email,
            sign_session,
            totp_status,
            verify_session,
            verify_user_password,
        )

        _enable_email_and_flows(monkeypatch)
        caplog.set_level(logging.INFO, logger="jambu.mcp.oauth_server")
        create_user("bob", "bob-password-2")
        enroll = enroll_totp("bob")
        confirm_totp("bob", _totp_code(enroll["secret"], at=time.time()), at=time.time())
        assert len(generate_recovery_codes("bob")["codes"]) == 8
        set_user_email("bob", "bob@example.com")
        old_session = sign_session("bob")
        assert verify_session(old_session) is not None
        for _ in range(5):
            assert verify_user_password("bob", "wrong-password") is None
        assert login_lockout_remaining("bob") > 0

        caplog.clear()
        res = client.post("/oauth/forgot", data={"identifier": "BOB@EXAMPLE.COM"})
        assert res.status_code == 200
        token = _links(caplog, "reset")[-1]
        updated = client.post("/oauth/reset", data={
            "token": token, "password": "bob-password-new",
            "password_confirm": "bob-password-new",
        })
        assert updated.status_code == 200
        assert recovery_code_status("bob")["total"] == 0
        assert totp_status("bob")["mfa_enabled"] is True
        assert login_lockout_remaining("bob") == 0
        assert verify_session(old_session) is None
        assert verify_session(sign_session("bob")) is not None
        assert verify_user_password("bob", "bob-password-2") is None
        assert verify_user_password("bob", "bob-password-new") is not None

        # Admin password change also bumps session epoch / invalidates cookies.
        cookie = sign_session("bob")
        assert verify_session(cookie) is not None
        from backend.mcp_oauth_server import set_user_password

        assert set_user_password("bob", "bob-password-third") is True
        assert verify_session(cookie) is None
        assert verify_session(sign_session("bob")) is not None

        # Unconfigured email backend returns 503 for signup/reset requests.
        monkeypatch.delenv("JAMBU_OAUTH_EMAIL_BACKEND")
        caplog.clear()
        not_configured = client.post("/oauth/forgot", data={"identifier": "bob"})
        assert not_configured.status_code == 503
        assert "not configured" in not_configured.text
        assert _links(caplog, "reset") == []

    def test_admin_set_email_cli_and_status(self, oauth_env, monkeypatch):
        from backend.mcp_oauth_server import auth_server_status, create_user, get_user

        create_user("alice", "alice-password-1")
        create_user("bob", "bob-password-2")
        env = {**os.environ, "JAMBU_OAUTH_DB": str(oauth_env)}
        base = [sys.executable, "-m", "backend.mcp_oauth_server"]
        set_email = subprocess.run(
            [*base, "user", "set-email", "--username", "alice",
             "--email", "Alice@Example.com"],
            capture_output=True, text=True, timeout=30, env=env,
        )
        assert set_email.returncode == 0, set_email.stderr
        assert json.loads(set_email.stdout)["changed"] is True
        assert get_user("alice")["email"] == "alice@example.com"
        duplicate = subprocess.run(
            [*base, "user", "set-email", "--username", "bob",
             "--email", "alice@example.com"],
            capture_output=True, text=True, timeout=30, env=env,
        )
        assert duplicate.returncode == 2 and "already registered" in duplicate.stderr
        invalid = subprocess.run(
            [*base, "user", "set-email", "--username", "bob",
             "--email", "bad-email"],
            capture_output=True, text=True, timeout=30, env=env,
        )
        assert invalid.returncode == 2 and "invalid email" in invalid.stderr
        unknown = subprocess.run(
            [*base, "user", "set-email", "--username", "nobody",
             "--email", "nobody@example.com"],
            capture_output=True, text=True, timeout=30, env=env,
        )
        assert unknown.returncode == 2 and "unknown user" in unknown.stderr
        listed = subprocess.run(
            [*base, "user", "list"], capture_output=True, text=True,
            timeout=30, env=env,
        )
        assert '"email": "alice@example.com"' in listed.stdout

        monkeypatch.setenv("JAMBU_OAUTH_SIGNUP_ENABLED", "1")
        monkeypatch.setenv("JAMBU_OAUTH_PASSWORD_RESET_ENABLED", "1")
        status = auth_server_status()
        assert status["signup_enabled"] is True
        assert status["password_reset_enabled"] is True
        assert status["email_backend"] == "unconfigured"
