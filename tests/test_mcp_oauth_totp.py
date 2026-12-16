"""TOTP MFA tests for the built-in OAuth authorization server."""
from __future__ import annotations

import base64
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from urllib.parse import parse_qs, urlsplit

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
        "JAMBU_OAUTH_TOTP_CODE",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("JAMBU_OAUTH_DB", str(tmp_path / "totp-oauth.db"))
    monkeypatch.setenv("JAMBU_OAUTH_CLIENTS", json.dumps({
        "local-agent": {
            "redirect_uris": [REDIRECT],
            "scopes": ["mcp:read", "mcp:tools"],
            "client_name": "Local Agent",
        },
    }))
    from backend.mcp_http import reset_session_manager

    reset_session_manager()
    yield tmp_path / "totp-oauth.db"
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


def _mfa_token(response) -> str:
    match = re.search(r'name="mfa_token" value="([^"]+)"', response.text)
    assert match is not None, response.text
    return match.group(1)


def _confirm_and_get_secret(username: str, *, at: float) -> str:
    from backend.mcp_oauth_server import (
        _totp_code,
        confirm_totp,
        enroll_totp,
    )

    enroll = enroll_totp(username)
    confirm_totp(username, _totp_code(enroll["secret"], at=at), at=at)
    return enroll["secret"]


def _start_mfa(client, params):

    res = client.post("/oauth/authorize", data={
        **params, "action": "login", "username": "alice",
        "password": "alice-password-1",
    }, follow_redirects=False)
    assert res.status_code == 200, res.text
    assert "Two-factor verification" in res.text
    assert "jambu_oauth_session=" not in res.headers.get("set-cookie", "")
    return _mfa_token(res)


class TestTotpAlgorithmAndEnrollment:
    def test_rfc6238_sha1_vectors_and_enrollment_lifecycle(self):
        from backend.mcp_oauth_server import (
            _match_totp_step,
            _totp_code,
            confirm_totp,
            create_user,
            disable_totp,
            enroll_totp,
            get_user,
            totp_status,
        )

        secret = base64.b32encode(b"12345678901234567890").decode().rstrip("=")
        vectors = {
            59: "94287082",
            1111111109: "07081804",
            1111111111: "14050471",
            1234567890: "89005924",
            2000000000: "69279037",
            20000000000: "65353130",
        }
        for at, expected in vectors.items():
            assert _totp_code(secret, at=at, digits=8) == expected
        assert _totp_code(secret, at=59) == "287082"
        assert _match_totp_step(secret, "287082", 59) == 1
        assert _match_totp_step(secret, "not-a-code", 59) is None

        create_user("alice", "alice-password-1")
        status = totp_status("alice")
        assert status["exists"] and not status["mfa_enabled"]
        assert not status["mfa_pending"]

        enroll = enroll_totp("alice")
        assert enroll["confirmed"] is False and enroll["mfa_enabled"] is False
        assert len(enroll["secret"]) == 32
        uri = enroll["provisioning_uri"]
        assert uri.startswith("otpauth://totp/Jambubrowser:alice?")
        assert f"secret={enroll['secret']}" in uri
        assert "issuer=Jambubrowser" in uri and "digits=6" in uri
        assert "period=30" in uri and "algorithm=SHA1" in uri
        assert totp_status("alice")["mfa_pending"] is True
        assert get_user("alice")["mfa_enabled"] is False
        assert "secret" not in json.dumps(totp_status("alice"))

        with pytest.raises(ValueError, match="invalid authenticator code"):
            confirm_totp("alice", "000000", at=100.0)
        confirm = confirm_totp(
            "alice", _totp_code(enroll["secret"], at=100.0), at=100.0,
        )
        assert confirm == {
            "username": "alice", "confirmed": True, "mfa_enabled": True,
        }
        assert get_user("alice")["mfa_enabled"] is True
        assert totp_status("alice")["mfa_enabled"] is True
        assert totp_status("alice")["mfa_pending"] is False

        with pytest.raises(ValueError, match="already enabled"):
            enroll_totp("alice")
        with pytest.raises(ValueError, match="already confirmed"):
            confirm_totp(
                "alice", _totp_code(enroll["secret"], at=100.0), at=100.0,
            )
        assert disable_totp("alice") is True
        assert disable_totp("alice") is False
        assert get_user("alice")["mfa_enabled"] is False
        assert totp_status("alice")["mfa_enabled"] is False
        assert totp_status("nobody")["exists"] is False

        from backend.mcp_oauth_server import provision_oidc_user

        provision_oidc_user("https://idp.example", {
            "sub": "federated-sub", "preferred_username": "federated",
        })
        with pytest.raises(ValueError, match="OIDC provider"):
            enroll_totp("federated")
        with pytest.raises(ValueError, match="unknown user"):
            enroll_totp("missing")

    def test_schema_migration_adds_totp_columns(
        self, oauth_env, monkeypatch, tmp_path,
    ):
        db = tmp_path / "legacy-oauth.db"
        monkeypatch.setenv("JAMBU_OAUTH_DB", str(db))
        with sqlite3.connect(db) as conn:
            conn.execute(
                "CREATE TABLE oauth_users ("
                "username TEXT PRIMARY KEY, password_hash TEXT NOT NULL, "
                "role TEXT NOT NULL DEFAULT 'user', "
                "disabled INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, "
                "last_login REAL)"
            )
            conn.execute(
                "INSERT INTO oauth_users (username, password_hash, role, disabled, "
                "created_at) VALUES ('legacy', 'external_oidc', 'user', 0, ?)",
                (time.time(),),
            )
            conn.commit()
        from backend.mcp_oauth_server import get_user

        legacy = get_user("legacy")
        assert legacy is not None and legacy["username"] == "legacy"
        assert legacy["mfa_enabled"] is False and legacy["mfa_pending"] is False
        with sqlite3.connect(db) as conn:
            columns = {
                row[1] for row in conn.execute("PRAGMA table_info(oauth_users)")
            }
        assert {"totp_secret", "totp_confirmed_at", "totp_last_step"} <= columns

    def test_cli_totp_enroll_confirm_status_disable(self, oauth_env, tmp_path):
        from backend.mcp_oauth_server import _totp_code, create_user

        create_user("bob", "bob-password-2")
        env = {
            **os.environ,
            "JAMBU_OAUTH_DB": str(oauth_env),
            "JAMBU_OAUTH_TOTP_ISSUER": "Jambu Test",
        }
        base = [sys.executable, "-m", "backend.mcp_oauth_server"]

        enrolled = subprocess.run(
            [*base, "user", "totp", "enroll", "--username", "bob"],
            capture_output=True, text=True, timeout=30, env=env,
        )
        assert enrolled.returncode == 0, enrolled.stderr
        data = json.loads(enrolled.stdout)
        assert data["username"] == "bob" and data["confirmed"] is False
        assert "Jambu%20Test:bob" in data["provisioning_uri"]

        code = _totp_code(data["secret"], at=time.time())
        confirmed = subprocess.run(
            [*base, "user", "totp", "confirm", "--username", "bob",
             "--code", code],
            capture_output=True, text=True, timeout=30, env=env,
        )
        assert confirmed.returncode == 0, confirmed.stderr
        assert json.loads(confirmed.stdout)["mfa_enabled"] is True

        listed = subprocess.run(
            [*base, "user", "list"], capture_output=True, text=True,
            timeout=30, env=env,
        )
        assert '"mfa_enabled": true' in listed.stdout
        assert data["secret"] not in listed.stdout
        status = subprocess.run(
            [*base, "user", "totp", "status", "--username", "bob"],
            capture_output=True, text=True, timeout=30, env=env,
        )
        assert status.returncode == 0, status.stderr
        assert json.loads(status.stdout)["mfa_enabled"] is True
        assert data["secret"] not in status.stdout
        disabled = subprocess.run(
            [*base, "user", "totp", "disable", "--username", "bob"],
            capture_output=True, text=True, timeout=30, env=env,
        )
        assert json.loads(disabled.stdout)["changed"] is True

        bad = subprocess.run(
            [*base, "user", "totp", "enroll", "--username", "missing"],
            capture_output=True, text=True, timeout=30, env=env,
        )
        assert bad.returncode == 2 and "unknown user" in bad.stderr


class TestTotpLoginFlow:
    def test_password_then_totp_consent_session_and_access_token(self, client):
        from backend.mcp_oauth import validate_jwt_access_token
        from backend.mcp_oauth_server import _totp_code, create_user

        create_user("alice", "alice-password-1")
        now = time.time()
        secret = _confirm_and_get_secret("alice", at=now - 30)
        verifier, params = _params()

        token1 = _start_mfa(client, params)
        bad_code = f"{(int(_totp_code(secret, at=now)) + 1) % 1_000_000:06d}"
        denied = client.post("/oauth/authorize", data={
            **params, "action": "login", "mfa_token": token1,
            "otp": bad_code,
        }, follow_redirects=False)
        assert denied.status_code == 401
        assert "Invalid authenticator code" in denied.text
        assert "jambu_oauth_session=" not in denied.headers.get("set-cookie", "")
        assert _mfa_token(denied) == token1

        valid_code = _totp_code(secret, at=time.time())
        verified = client.post("/oauth/authorize", data={
            **params, "action": "login", "mfa_token": token1,
            "otp": valid_code,
        }, follow_redirects=False)
        assert verified.status_code == 200, verified.text
        assert "Signed in as" in verified.text and "alice" in verified.text
        cookie = verified.headers.get("set-cookie", "")
        assert "jambu_oauth_session=" in cookie and "httponly" in cookie.lower()

        approve = client.post(
            "/oauth/authorize",
            data={**params, "decision": "approve"},
            follow_redirects=False,
        )
        assert approve.status_code == 302, approve.text
        query = parse_qs(urlsplit(approve.headers["location"]).query)
        assert query["state"] == ["state-1"] and query["iss"] == [ISSUER]
        token_res = client.post("/oauth/token", data={
            "grant_type": "authorization_code",
            "client_id": "local-agent",
            "code": query["code"][0],
            "redirect_uri": REDIRECT,
            "code_verifier": verifier,
            "resource": RESOURCE,
        })
        assert token_res.status_code == 200, token_res.text
        body = token_res.json()
        claims = validate_jwt_access_token(
            body["access_token"], expected_issuer=ISSUER,
        )
        assert claims["sub"] == "alice"
        meta = {
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientCapabilities": {},
        }
        mcp = client.post("/mcp/", json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/list",
            "params": {"_meta": meta},
        }, headers={
            "Authorization": f"Bearer {body['access_token']}",
            "MCP-Protocol-Version": "2026-07-28",
            "Mcp-Method": "tools/list",
        })
        assert mcp.status_code == 200

        # Reusing an already-consumed TOTP step requires a new password login
        # and is rejected even with a fresh challenge.
        client.cookies.clear()
        token2 = _start_mfa(client, params)
        replay = client.post("/oauth/authorize", data={
            **params, "action": "login", "mfa_token": token2,
            "otp": _totp_code(secret, at=now),
        }, follow_redirects=False)
        assert replay.status_code == 401
        assert "Invalid authenticator code" in replay.text
        assert "jambu_oauth_session=" not in replay.headers.get("set-cookie", "")

    def test_challenge_binding_expiry_attempts_and_disabled_user(
        self, client, monkeypatch, oauth_env,
    ):
        from backend.mcp_oauth_server import (
            _totp_code,
            create_user,
            disable_user,
            set_user_password,
        )

        create_user("alice", "alice-password-1")
        now = time.time()
        secret = _confirm_and_get_secret("alice", at=now - 30)
        _, params = _params()

        # Tampered client state binding is rejected and consumes the challenge.
        token = _start_mfa(client, params)
        wrong_state = {**params, "state": "evil-state"}
        tampered = client.post("/oauth/authorize", data={
            **wrong_state, "action": "login", "mfa_token": token,
            "otp": _totp_code(secret, at=time.time()),
        }, follow_redirects=False)
        assert tampered.status_code == 401
        assert "Sign-in expired" in tampered.text
        assert "jambu_oauth_session=" not in tampered.headers.get("set-cookie", "")
        reused = client.post("/oauth/authorize", data={
            **params, "action": "login", "mfa_token": token,
            "otp": _totp_code(secret, at=time.time()),
        }, follow_redirects=False)
        assert reused.status_code == 401
        assert "Sign-in expired" in reused.text

        # Expired challenge cannot verify even with a valid code.
        expired_token = _start_mfa(client, params)
        with sqlite3.connect(oauth_env) as conn:
            conn.execute(
                "UPDATE oauth_mfa_challenges SET expires_at = ?",
                (time.time() - 5,),
            )
        expired = client.post("/oauth/authorize", data={
            **params, "action": "login", "mfa_token": expired_token,
            "otp": _totp_code(secret, at=time.time()),
        }, follow_redirects=False)
        assert expired.status_code == 401
        assert "expired" in expired.text.lower()

        # Attempt limit exhausts and invalidates the challenge.
        monkeypatch.setenv("JAMBU_OAUTH_MFA_MAX_ATTEMPTS", "2")
        limit_token = _start_mfa(client, params)
        good = _totp_code(secret, at=time.time())
        bad = f"{(int(good) + 1) % 1_000_000:06d}"
        for attempt in range(2):
            res = client.post("/oauth/authorize", data={
                **params, "action": "login", "mfa_token": limit_token,
                "otp": bad,
            }, follow_redirects=False)
            assert res.status_code == 401
        assert "Too many invalid codes" in res.text
        after_limit = client.post("/oauth/authorize", data={
            **params, "action": "login", "mfa_token": limit_token,
            "otp": good,
        }, follow_redirects=False)
        assert after_limit.status_code == 401
        assert "expired" in after_limit.text.lower()

        # Password change clears pending challenges; disabling blocks auth.
        change_token = _start_mfa(client, params)
        assert set_user_password("alice", "alice-password-new") is True
        stale = client.post("/oauth/authorize", data={
            **params, "action": "login", "mfa_token": change_token,
            "otp": good,
        }, follow_redirects=False)
        assert stale.status_code == 401
        assert "expired" in stale.text.lower()

        disable_token = client.post("/oauth/authorize", data={
            **params, "action": "login", "username": "alice",
            "password": "alice-password-new",
        }, follow_redirects=False)
        token_after_change = _mfa_token(disable_token)
        assert disable_user("alice") is True
        blocked = client.post("/oauth/authorize", data={
            **params, "action": "login", "mfa_token": token_after_change,
            "otp": good,
        }, follow_redirects=False)
        assert blocked.status_code == 401
        assert "expired" in blocked.text.lower()
        direct = client.post("/oauth/authorize", data={
            **params, "action": "login", "username": "alice",
            "password": "alice-password-new",
        }, follow_redirects=False)
        assert direct.status_code == 401
        assert "Invalid username or password" in direct.text

    def test_auto_approve_still_requires_totp_first(self, client, monkeypatch):
        from backend.mcp_oauth import validate_jwt_access_token
        from backend.mcp_oauth_server import _totp_code, create_user

        create_user("alice", "alice-password-1")
        now = time.time()
        secret = _confirm_and_get_secret("alice", at=now - 30)
        monkeypatch.setenv("JAMBU_OAUTH_AUTO_APPROVE", "1")
        verifier, params = _params()

        login = client.post("/oauth/authorize", data={
            **params, "action": "login", "username": "alice",
            "password": "alice-password-1",
        }, follow_redirects=False)
        assert login.status_code == 200
        assert "Two-factor verification" in login.text
        assert "jambu_oauth_session=" not in login.headers.get("set-cookie", "")
        token = _mfa_token(login)

        verify = client.post("/oauth/authorize", data={
            **params, "action": "login", "mfa_token": token,
            "otp": _totp_code(secret, at=time.time()),
        }, follow_redirects=False)
        assert verify.status_code == 302, verify.text
        assert "jambu_oauth_session=" in verify.headers.get("set-cookie", "")
        query = parse_qs(urlsplit(verify.headers["location"]).query)
        assert "code" in query and query["state"] == ["state-1"]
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
