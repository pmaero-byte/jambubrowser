"""Recovery-code and per-account login-throttling tests for built-in OAuth."""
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
RECOVERY_RE = re.compile(r"^[A-Z2-7]{4}(?:-[A-Z2-7]{4}){3}$")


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
    ):
        monkeypatch.delenv(key, raising=False)
    db = tmp_path / "recovery-throttle.db"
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


def _mfa_token(response) -> str:
    match = re.search(r'name="mfa_token" value="([^"]+)"', response.text)
    assert match is not None, response.text
    return match.group(1)


def _enable_totp(username: str, *, at: float | None = None) -> str:
    from backend.mcp_oauth_server import _totp_code, confirm_totp, enroll_totp

    when = time.time() - 30 if at is None else at
    enroll = enroll_totp(username)
    confirm_totp(username, _totp_code(enroll["secret"], at=when), at=when)
    return enroll["secret"]


def _password_login(
    client, params, *, username, password,
):
    return client.post("/oauth/authorize", data={
        **params, "action": "login", "username": username,
        "password": password,
    }, follow_redirects=False)


def _submit_otp(client, params, token, code):
    return client.post("/oauth/authorize", data={
        **params, "action": "login", "mfa_token": token, "otp": code,
    }, follow_redirects=False)


class TestRecoveryCodes:
    def test_hashed_single_use_regenerable_lifecycle(self, oauth_env):
        from backend.mcp_oauth_server import (
            clear_recovery_codes,
            create_user,
            disable_totp,
            enroll_totp,
            generate_recovery_codes,
            provision_oidc_user,
            recovery_code_status,
            totp_status,
            verify_and_consume_recovery_code,
        )

        create_user("alice", "alice-password-1")
        with pytest.raises(ValueError, match="enable TOTP"):
            generate_recovery_codes("alice")
        secret = _enable_totp("alice")
        assert secret

        generated = generate_recovery_codes("alice")
        codes = generated["codes"]
        assert generated["count"] == 8 and generated["remaining"] == 8
        assert len(codes) == 8 and len(set(codes)) == 8
        for code in codes:
            assert RECOVERY_RE.match(code)
        status = recovery_code_status("alice")
        assert status["total"] == 8 and status["remaining"] == 8
        assert status["used"] == 0 and status["created_at"] is not None

        with sqlite3.connect(oauth_env) as conn:
            rows = conn.execute(
                "SELECT code_hash FROM oauth_recovery_codes WHERE username = 'alice'"
            ).fetchall()
        assert len(rows) == 8
        for (stored,) in rows:
            assert stored.startswith("sha256$")
            for code in codes:
                assert code not in stored and code.replace("-", "") not in stored
        assert len({stored for (stored,) in rows}) == 8

        assert verify_and_consume_recovery_code("alice", codes[0].lower()) is True
        assert verify_and_consume_recovery_code("alice", codes[0]) is False
        status = recovery_code_status("alice")
        assert status["remaining"] == 7 and status["used"] == 1
        assert status["last_used_at"] is not None
        spaced = " ".join(chunk for chunk in codes[1].lower().split("-"))
        assert verify_and_consume_recovery_code("alice", spaced) is True
        assert recovery_code_status("alice")["remaining"] == 6
        assert totp_status("alice")["recovery_codes_remaining"] == 6
        assert "secret" not in json.dumps(totp_status("alice"))
        assert verify_and_consume_recovery_code("alice", "AAAA-BBBB-CCCC-DDDD") is False
        assert verify_and_consume_recovery_code("alice", "not-a-code") is False

        regenerated = generate_recovery_codes("alice", count=4)
        assert regenerated["count"] == 4 and len(regenerated["codes"]) == 4
        assert recovery_code_status("alice") == {
            "username": "alice", "exists": True, "total": 4, "remaining": 4,
            "used": 0, "created_at": regen_created(oauth_env),
            "last_used_at": None,
        }
        assert verify_and_consume_recovery_code("alice", codes[2]) is False
        assert verify_and_consume_recovery_code(
            "alice", regenerated["codes"][0],
        ) is True
        assert recovery_code_status("alice")["remaining"] == 3

        assert clear_recovery_codes("alice") == 4
        assert recovery_code_status("alice")["total"] == 0
        assert verify_and_consume_recovery_code(
            "alice", regenerated["codes"][1],
        ) is False
        assert generate_recovery_codes("alice", count=2)
        assert disable_totp("alice") is True
        assert recovery_code_status("alice")["total"] == 0

        with pytest.raises(ValueError, match="between 1 and 20"):
            generate_recovery_codes("alice", count=0)
        with pytest.raises(ValueError, match="unknown user"):
            generate_recovery_codes("missing")
        create_user("bob", "bob-password-2")
        with pytest.raises(ValueError, match="enable TOTP"):
            generate_recovery_codes("bob")
        provision_oidc_user("https://idp.example", {
            "sub": "sso-1", "preferred_username": "federated",
        })
        with pytest.raises(ValueError, match="OIDC provider"):
            generate_recovery_codes("federated")
        assert enroll_totp("bob")["confirmed"] is False

        # Password changes invalidate existing recovery codes.
        create_user("carol", "carol-password-3")
        _enable_totp("carol")
        old = generate_recovery_codes("carol", count=2)["codes"]
        from backend.mcp_oauth_server import set_user_password

        assert set_user_password("carol", "carol-password-new") is True
        assert recovery_code_status("carol")["total"] == 0
        assert verify_and_consume_recovery_code("carol", old[0]) is False

    def test_recovery_code_login_flow_and_single_use(self, client, oauth_env):
        from backend.mcp_oauth import validate_jwt_access_token
        from backend.mcp_oauth_server import (
            create_user,
            generate_recovery_codes,
            recovery_code_status,
        )

        create_user("alice", "alice-password-1")
        _enable_totp("alice")
        codes = generate_recovery_codes("alice", count=2)["codes"]
        verifier, params = _params()

        login = _password_login(
            client, params, username="alice", password="alice-password-1",
        )
        token = _mfa_token(login)
        verified = _submit_otp(client, params, token, codes[0].lower())
        assert verified.status_code == 200, verified.text
        assert "Signed in as" in verified.text and "alice" in verified.text
        cookie = verified.headers.get("set-cookie", "")
        assert "jambu_oauth_session=" in cookie and "httponly" in cookie.lower()
        assert recovery_code_status("alice")["remaining"] == 1

        approve = client.post(
            "/oauth/authorize",
            data={**params, "decision": "approve"},
            follow_redirects=False,
        )
        assert approve.status_code == 302, approve.text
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

        # Reusing the consumed recovery code fails with no session cookie.
        client.cookies.clear()
        login2 = _password_login(
            client, params, username="alice", password="alice-password-1",
        )
        token2 = _mfa_token(login2)
        reused = _submit_otp(client, params, token2, codes[0])
        assert reused.status_code == 401
        assert "Invalid authenticator code" in reused.text
        assert "jambu_oauth_session=" not in reused.headers.get("set-cookie", "")
        second = _submit_otp(client, params, token2, codes[1])
        assert second.status_code == 200
        assert "jambu_oauth_session=" in second.headers.get("set-cookie", "")
        assert recovery_code_status("alice")["remaining"] == 0

    def test_recovery_cli_generate_status_clear_and_unlock(self, oauth_env):
        from backend.mcp_oauth_server import create_user

        create_user("carol", "carol-password-3")
        _enable_totp("carol")
        env = {**os.environ, "JAMBU_OAUTH_DB": str(oauth_env)}
        base = [sys.executable, "-m", "backend.mcp_oauth_server"]
        generated = subprocess.run(
            [*base, "user", "recovery", "generate", "--username", "carol",
             "--count", "3"],
            capture_output=True, text=True, timeout=30, env=env,
        )
        assert generated.returncode == 0, generated.stderr
        output = json.loads(generated.stdout)
        assert output["count"] == 3 and len(output["codes"]) == 3
        assert all(RECOVERY_RE.match(code) for code in output["codes"])

        status = subprocess.run(
            [*base, "user", "recovery", "status", "--username", "carol"],
            capture_output=True, text=True, timeout=30, env=env,
        )
        assert status.returncode == 0, status.stderr
        parsed = json.loads(status.stdout)
        assert parsed["remaining"] == 3
        for code in output["codes"]:
            assert code not in status.stdout
            assert code not in generated.stderr
        listed = subprocess.run(
            [*base, "user", "list"], capture_output=True, text=True,
            timeout=30, env=env,
        )
        for code in output["codes"]:
            assert code not in listed.stdout

        with sqlite3.connect(oauth_env) as conn:
            conn.execute(
                "INSERT INTO oauth_login_throttle (username, failed_count, "
                "window_started_at, locked_until, updated_at) "
                "VALUES ('carol', 5, ?, ?, ?)",
                (time.time(), time.time() + 600, time.time()),
            )
            conn.commit()
        unlocked = subprocess.run(
            [*base, "user", "unlock", "--username", "carol"],
            capture_output=True, text=True, timeout=30, env=env,
        )
        assert unlocked.returncode == 0, unlocked.stderr
        assert json.loads(unlocked.stdout)["changed"] is True
        with sqlite3.connect(oauth_env) as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM oauth_login_throttle WHERE username = 'carol'"
            ).fetchone()[0]
        assert count == 0

        cleared = subprocess.run(
            [*base, "user", "recovery", "clear", "--username", "carol"],
            capture_output=True, text=True, timeout=30, env=env,
        )
        assert cleared.returncode == 0, cleared.stderr
        assert json.loads(cleared.stdout)["removed"] == 3
        missing = subprocess.run(
            [*base, "user", "recovery"], capture_output=True, text=True,
            timeout=30, env=env,
        )
        assert missing.returncode == 2


def regen_created(db) -> float:
    with sqlite3.connect(db) as conn:
        return float(conn.execute(
            "SELECT MIN(created_at) FROM oauth_recovery_codes "
            "WHERE username = 'alice'"
        ).fetchone()[0])


class TestLoginThrottling:
    def test_password_lockout_isolation_expiry_and_window_reset(
        self, client, monkeypatch, oauth_env,
    ):
        from backend.mcp_oauth_server import (
            create_user,
            locked_account_count,
            login_lockout_remaining,
            set_user_password,
        )

        monkeypatch.setenv("JAMBU_OAUTH_LOGIN_MAX_ATTEMPTS", "3")
        monkeypatch.setenv("JAMBU_OAUTH_LOGIN_WINDOW_SECONDS", "300")
        monkeypatch.setenv("JAMBU_OAUTH_LOGIN_LOCKOUT_SECONDS", "600")
        create_user("alice", "alice-password-1")
        create_user("bob", "bob-password-2")
        _, params = _params()

        for _ in range(2):
            res = _password_login(
                client, params, username="alice", password="wrong-password",
            )
            assert res.status_code == 401
            assert "Invalid username or password" in res.text
            assert "jambu_oauth_session=" not in res.headers.get("set-cookie", "")
        assert login_lockout_remaining("alice") == 0
        with sqlite3.connect(oauth_env) as conn:
            row = conn.execute(
                "SELECT failed_count FROM oauth_login_throttle "
                "WHERE username = 'alice'"
            ).fetchone()
        assert row == (2,)

        triggered = _password_login(
            client, params, username="alice", password="wrong-password",
        )
        assert triggered.status_code == 401
        assert "Too many failed attempts" in triggered.text
        remaining = login_lockout_remaining("alice")
        assert 500 <= remaining <= 600
        assert locked_account_count() == 1

        blocked = _password_login(
            client, params, username="alice", password="alice-password-1",
        )
        assert blocked.status_code == 401
        assert "Too many failed attempts" in blocked.text
        assert "jambu_oauth_session=" not in blocked.headers.get("set-cookie", "")

        # Per-account isolation: bob can still authenticate while alice is locked.
        bob = _password_login(
            client, params, username="bob", password="bob-password-2",
        )
        assert bob.status_code == 200
        assert "Signed in as" in bob.text and "bob" in bob.text
        assert "jambu_oauth_session=" in bob.headers.get("set-cookie", "")
        client.cookies.clear()

        # Lock expiry allows login; a successful login clears throttle state.
        with sqlite3.connect(oauth_env) as conn:
            conn.execute(
                "UPDATE oauth_login_throttle SET locked_until = ? "
                "WHERE username = 'alice'",
                (time.time() - 1,),
            )
            conn.commit()
        assert login_lockout_remaining("alice") == 0
        unlocked = _password_login(
            client, params, username="alice", password="alice-password-1",
        )
        assert unlocked.status_code == 200
        assert "Signed in as" in unlocked.text
        with sqlite3.connect(oauth_env) as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM oauth_login_throttle "
                "WHERE username = 'alice'"
            ).fetchone()[0]
        assert count == 0

        # Window expiry resets the failure count instead of accumulating.
        client.cookies.clear()
        for _ in range(2):
            _password_login(
                client, params, username="alice", password="wrong-password",
            )
        with sqlite3.connect(oauth_env) as conn:
            conn.execute(
                "UPDATE oauth_login_throttle SET window_started_at = ? "
                "WHERE username = 'alice'",
                (time.time() - 301,),
            )
            conn.commit()
        res = _password_login(
            client, params, username="alice", password="wrong-password",
        )
        assert "Invalid username or password" in res.text
        assert login_lockout_remaining("alice") == 0
        with sqlite3.connect(oauth_env) as conn:
            row = conn.execute(
                "SELECT failed_count FROM oauth_login_throttle "
                "WHERE username = 'alice'"
            ).fetchone()
        assert row == (1,)

        # Admin password reset also clears lockout/recovery state.
        for _ in range(3):
            _password_login(
                client, params, username="alice", password="wrong-password",
            )
        assert login_lockout_remaining("alice") > 0
        assert set_user_password("alice", "alice-password-new") is True
        assert login_lockout_remaining("alice") == 0
        assert _password_login(
            client, params, username="alice", password="alice-password-new",
        ).status_code == 200

    def test_mfa_failures_lock_account_and_block_challenges(
        self, client, monkeypatch, oauth_env,
    ):
        from backend.mcp_oauth_server import (
            _totp_code,
            create_user,
            login_lockout_remaining,
            unlock_user,
        )

        monkeypatch.setenv("JAMBU_OAUTH_LOGIN_MAX_ATTEMPTS", "2")
        monkeypatch.setenv("JAMBU_OAUTH_LOGIN_LOCKOUT_SECONDS", "600")
        create_user("alice", "alice-password-1")
        secret = _enable_totp("alice", at=time.time() - 30)
        _, params = _params()

        login1 = _password_login(
            client, params, username="alice", password="alice-password-1",
        )
        token1 = _mfa_token(login1)
        good = _totp_code(secret, at=time.time())
        bad = f"{(int(good) + 1) % 1_000_000:06d}"
        first = _submit_otp(client, params, token1, bad)
        assert first.status_code == 401
        assert "Invalid authenticator code" in first.text
        assert login_lockout_remaining("alice") == 0

        login2 = _password_login(
            client, params, username="alice", password="alice-password-1",
        )
        token2 = _mfa_token(login2)
        second = _submit_otp(client, params, token2, bad)
        assert second.status_code == 401
        assert "Too many failed attempts" in second.text
        assert login_lockout_remaining("alice") > 0
        assert "jambu_oauth_session=" not in second.headers.get("set-cookie", "")

        # A challenge issued before lockout is rejected while locked.
        blocked_challenge = _submit_otp(
            client, params, token1, _totp_code(secret, at=time.time()),
        )
        assert blocked_challenge.status_code == 401
        assert "Too many failed attempts" in blocked_challenge.text
        assert "jambu_oauth_session=" not in blocked_challenge.headers.get(
            "set-cookie", "",
        )
        blocked_password = _password_login(
            client, params, username="alice", password="alice-password-1",
        )
        assert blocked_password.status_code == 401
        assert "Too many failed attempts" in blocked_password.text

        assert unlock_user("alice") is True
        assert unlock_user("alice") is False
        assert login_lockout_remaining("alice") == 0
        login3 = _password_login(
            client, params, username="alice", password="alice-password-1",
        )
        token3 = _mfa_token(login3)
        success = _submit_otp(
            client, params, token3, _totp_code(secret, at=time.time()),
        )
        assert success.status_code == 200
        assert "Signed in as" in success.text and "alice" in success.text
        assert "jambu_oauth_session=" in success.headers.get("set-cookie", "")
        with sqlite3.connect(oauth_env) as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM oauth_login_throttle WHERE username = 'alice'"
            ).fetchone()[0]
        assert count == 0
