"""Multi-user login/session and persistent signing-key rotation tests."""
from __future__ import annotations

import base64
import json
import os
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
def oauth_env(monkeypatch):
    monkeypatch.setenv("JAMBU_MCP_TOKEN", "static-token")
    monkeypatch.setenv("JAMBU_MCP_PUBLIC_URL", "http://testserver")
    for key in (
        "JAMBU_MCP_ISSUER", "JAMBU_MCP_AUTH_SERVER", "JAMBU_MCP_RESOURCE_URI",
        "JAMBU_MCP_OAUTH_SECRET", "JAMBU_MCP_OAUTH_JWKS",
        "JAMBU_MCP_OAUTH_JWKS_FILE", "JAMBU_MCP_OAUTH_JWKS_URI",
        "JAMBU_MCP_OAUTH_SIGNING_KEY", "JAMBU_OAUTH_AUTO_APPROVE",
        "JAMBU_OAUTH_USERS", "JAMBU_OAUTH_REQUIRE_LOGIN", "JAMBU_OAUTH_DB",
        "JAMBU_OAUTH_KEY_ROTATE_DAYS", "JAMBU_OAUTH_KEY_GRACE_SECONDS",
        "JAMBU_OAUTH_SESSION_SECRET",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("JAMBU_OAUTH_CLIENTS", json.dumps({
        "local-agent": {
            "redirect_uris": [REDIRECT],
            "scopes": ["mcp:read", "mcp:tools"],
            "client_name": "Local Agent",
        },
        "confidential-agent": {
            "redirect_uris": [REDIRECT],
            "scopes": ["mcp:read", "mcp:tools"],
            "client_secret": "top-secret",
        },
    }))
    from backend.mcp_http import reset_session_manager

    reset_session_manager()
    yield
    reset_session_manager()


@pytest.fixture
def client():
    from starlette.testclient import TestClient

    from backend.mcp_http import build_app

    with TestClient(build_app()) as c:
        yield c


def _pkce():
    verifier = base64.urlsafe_b64encode(os.urandom(32)).rstrip(b"=").decode()
    from backend.mcp_oauth_server import pkce_challenge

    return verifier, pkce_challenge(verifier)


def _params(client_id="local-agent"):
    verifier, challenge = _pkce()
    return verifier, {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": REDIRECT,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "scope": "mcp:read mcp:tools",
        "state": "state-1",
        "resource": RESOURCE,
    }


def _approve(client, params):
    res = client.post(
        "/oauth/authorize",
        data={**params, "decision": "approve"},
        follow_redirects=False,
    )
    assert res.status_code == 302, res.text
    return parse_qs(urlsplit(res.headers["location"]).query)


def _exchange(client, params, verifier, code):
    res = client.post("/oauth/token", data={
        "grant_type": "authorization_code",
        "client_id": params["client_id"],
        "code": code,
        "redirect_uri": params["redirect_uri"],
        "code_verifier": verifier,
        "resource": RESOURCE,
    })
    assert res.status_code == 200, res.text
    return res.json()


def _mcp_list(client, token):
    meta = {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    return client.post("/mcp/", json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/list",
        "params": {"_meta": meta},
    }, headers={
        "Authorization": f"Bearer {token}",
        "MCP-Protocol-Version": "2026-07-28",
        "Mcp-Method": "tools/list",
    })


class TestMultiUserLogin:
    def test_login_consent_subject_and_cookie_security(self, client):
        from backend.mcp_oauth import validate_jwt_access_token
        from backend.mcp_oauth_server import create_user

        create_user("alice", "alice-password-1")
        create_user("bob", "bob-password-2")
        verifier, params = _params()

        form = client.get("/oauth/authorize", params=params)
        assert form.status_code == 200
        assert "Sign in to authorize" in form.text
        assert "oauth-username" in form.text and "oauth-password" in form.text
        assert "decision" not in form.text

        bad = client.post("/oauth/authorize", data={
            **params, "action": "login", "username": "alice",
            "password": "wrong-password",
        }, follow_redirects=False)
        assert bad.status_code == 401
        assert "Invalid username or password" in bad.text
        assert "jambu_oauth_session" not in bad.headers.get("set-cookie", "")

        login = client.post("/oauth/authorize", data={
            **params, "action": "login", "username": "alice",
            "password": "alice-password-1",
        }, follow_redirects=False)
        assert login.status_code == 200
        assert "Signed in as" in login.text and "alice" in login.text
        cookie = login.headers.get("set-cookie", "")
        assert "jambu_oauth_session=" in cookie
        assert "httponly" in cookie.lower() and "samesite=lax" in cookie.lower()
        assert "path=/oauth" in cookie.lower()

        query = _approve(client, params)
        assert query["state"] == ["state-1"] and query["iss"] == [ISSUER]
        body = _exchange(client, params, verifier, query["code"][0])
        claims = validate_jwt_access_token(
            body["access_token"], expected_issuer=ISSUER,
        )
        assert claims["sub"] == "alice"
        assert _mcp_list(client, body["access_token"]).status_code == 200

        # A second user gets an independent identity/session.
        client.cookies.clear()
        v2, p2 = _params()
        r = client.post("/oauth/authorize", data={
            **p2, "action": "login", "username": "bob",
            "password": "bob-password-2",
        }, follow_redirects=False)
        assert r.status_code == 200 and "bob" in r.text
        q2 = _approve(client, p2)
        body2 = _exchange(client, p2, v2, q2["code"][0])
        assert validate_jwt_access_token(
            body2["access_token"], expected_issuer=ISSUER,
        )["sub"] == "bob"

    def test_logout_disabled_user_and_cookie_tamper(self, client):
        from backend.mcp_oauth_server import (
            SESSION_COOKIE,
            create_user,
            disable_user,
            sign_session,
            verify_session,
        )

        create_user("carol", "carol-password-3")
        verifier, params = _params()
        client.post("/oauth/authorize", data={
            **params, "action": "login", "username": "carol",
            "password": "carol-password-3",
        })
        assert client.get("/oauth/authorize", params=params).status_code == 200
        assert "Signed in as" in client.get("/oauth/authorize", params=params).text

        # Tampered / expired cookies are rejected.
        assert verify_session(sign_session("carol") + "tamper") is None
        assert verify_session(sign_session("carol", now=time.time() - 1e6)) is None

        out = client.post("/oauth/logout")
        assert out.status_code == 200
        assert client.get("/oauth/authorize", params=params).status_code == 200
        assert "Sign in to authorize" in client.get(
            "/oauth/authorize", params=params,
        ).text

        # Disabling a user invalidates an existing signed cookie.
        client.cookies.set(SESSION_COOKIE, sign_session("carol"))
        assert "Signed in as" in client.get(
            "/oauth/authorize", params=params,
        ).text
        disable_user("carol")
        assert verify_session(sign_session("carol")) is None
        assert "Sign in to authorize" in client.get(
            "/oauth/authorize", params=params,
        ).text
        failed = client.post("/oauth/authorize", data={
            **params, "action": "login", "username": "carol",
            "password": "carol-password-3",
        }, follow_redirects=False)
        assert failed.status_code == 401

    def test_auto_approve_still_requires_login_then_issues_code(
        self, client, monkeypatch,
    ):
        from backend.mcp_oauth_server import create_user

        create_user("dana", "dana-password-4")
        monkeypatch.setenv("JAMBU_OAUTH_AUTO_APPROVE", "1")
        verifier, params = _params()
        # No session: login page, not a redirect.
        first = client.get("/oauth/authorize", params=params, follow_redirects=False)
        assert first.status_code == 200 and "Sign in to authorize" in first.text
        login = client.post("/oauth/authorize", data={
            **params, "action": "login", "username": "dana",
            "password": "dana-password-4",
        }, follow_redirects=False)
        assert login.status_code == 302, login.text
        query = parse_qs(urlsplit(login.headers["location"]).query)
        assert "code" in query and query["iss"] == [ISSUER]
        token = _exchange(client, params, verifier, query["code"][0])
        from backend.mcp_oauth import validate_jwt_access_token

        assert validate_jwt_access_token(
            token["access_token"], expected_issuer=ISSUER,
        )["sub"] == "dana"

    def test_bootstrap_users_env_creates_accounts(self, client, monkeypatch):
        from backend.mcp_oauth_server import list_users

        monkeypatch.setenv("JAMBU_OAUTH_USERS", json.dumps({
            "eve": "eve-password-5",
            "frank": {"password": "frank-password-6", "role": "admin"},
        }))
        verifier, params = _params()
        form = client.get("/oauth/authorize", params=params)
        assert form.status_code == 200 and "Sign in to authorize" in form.text
        users = {u["username"]: u for u in list_users()}
        assert users["eve"]["role"] == "user"
        assert users["frank"]["role"] == "admin"
        assert "password_hash" not in users["frank"]
        client.post("/oauth/authorize", data={
            **params, "action": "login", "username": "frank",
            "password": "frank-password-6",
        })
        query = _approve(client, params)
        token = _exchange(client, params, verifier, query["code"][0])
        from backend.mcp_oauth import validate_jwt_access_token

        assert validate_jwt_access_token(
            token["access_token"], expected_issuer=ISSUER,
        )["sub"] == "frank"


class TestSigningKeyPersistenceRotation:
    def test_keys_persist_rotate_and_prune(self, tmp_path, monkeypatch):
        import jwt as pyjwt

        from backend import mcp_oauth_server as server
        from backend.mcp_oauth import OAuthError, validate_jwt_access_token

        db = tmp_path / "oauth.db"
        monkeypatch.setenv("JAMBU_OAUTH_DB", str(db))
        from starlette.testclient import TestClient

        from backend.mcp_http import build_app

        with TestClient(build_app()) as client:
            jwks1 = client.get("/oauth/jwks.json").json()["keys"]
            assert len(jwks1) == 1
            kid1 = jwks1[0]["kid"]

            def token():
                res = client.post("/oauth/token", data={
                    "grant_type": "client_credentials",
                    "client_id": "confidential-agent",
                    "client_secret": "top-secret",
                    "scope": "mcp:read mcp:tools",
                    "resource": RESOURCE,
                })
                assert res.status_code == 200, res.text
                raw = res.json()["access_token"]
                header = pyjwt.get_unverified_header(raw)
                return raw, header["kid"]

            token1, hkid1 = token()
            assert hkid1 == kid1

            # Simulate restart: drop in-memory caches; key is reloaded from DB.
            server._KEY_CACHE.clear()
            server._DB_ACTIVE_CACHE.clear()
            jwks_restart = client.get("/oauth/jwks.json").json()["keys"]
            assert [k["kid"] for k in jwks_restart] == [kid1]
            token2, hkid2 = token()
            assert hkid2 == kid1
            assert validate_jwt_access_token(
                token1, expected_issuer=ISSUER,
            )["client_id"] == "confidential-agent"
            assert validate_jwt_access_token(
                token2, expected_issuer=ISSUER,
            )["client_id"] == "confidential-agent"

            # Rotate: new tokens use the new kid, old kid stays in JWKS grace.
            rotated = server.rotate_signing_key(grace_seconds=3600)
            kid2 = rotated["new_kid"]
            assert kid2 != kid1 and rotated["retired_kids"] == [kid1]
            jwks2 = client.get("/oauth/jwks.json").json()["keys"]
            assert {k["kid"] for k in jwks2} == {kid1, kid2}
            token3, hkid3 = token()
            assert hkid3 == kid2
            assert validate_jwt_access_token(
                token1, expected_issuer=ISSUER,
            )["client_id"] == "confidential-agent"
            assert validate_jwt_access_token(
                token3, expected_issuer=ISSUER,
            )["client_id"] == "confidential-agent"

            # Expire the old key's grace window: pruned from JWKS, old token rejected.
            with sqlite3.connect(db) as conn:
                conn.execute(
                    "UPDATE oauth_signing_keys SET not_after = ? WHERE active = 0",
                    (time.time() - 1,),
                )
            jwks3 = client.get("/oauth/jwks.json").json()["keys"]
            assert [k["kid"] for k in jwks3] == [kid2]
            with pytest.raises(OAuthError):
                validate_jwt_access_token(token1, expected_issuer=ISSUER)
            assert validate_jwt_access_token(
                token3, expected_issuer=ISSUER,
            )["client_id"] == "confidential-agent"

    def test_auto_rotation_days_and_pinned_env_key(self, tmp_path, monkeypatch):
        from backend import mcp_oauth_server as server

        monkeypatch.setenv("JAMBU_OAUTH_DB", str(tmp_path / "oauth.db"))
        monkeypatch.setenv("JAMBU_OAUTH_KEY_ROTATE_DAYS", "1")
        monkeypatch.setenv("JAMBU_OAUTH_KEY_GRACE_SECONDS", "60")
        first = server.builtin_jwks()
        assert len(first) == 1
        kid1 = first[0]["kid"]
        with sqlite3.connect(str(tmp_path / "oauth.db")) as conn:
            conn.execute(
                "UPDATE oauth_signing_keys SET created_at = ? WHERE active = 1",
                (time.time() - 2 * 86400,),
            )
        rotated = server.builtin_jwks()
        assert len(rotated) == 2
        active = [k for k in rotated if k["kid"] != kid1]
        assert len(active) == 1

        # Pinned env PEM disables rotation with a clear error.
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode("ascii")
        monkeypatch.setenv("JAMBU_MCP_OAUTH_SIGNING_KEY", pem)
        with pytest.raises(server.OAuthServerError):
            server.rotate_signing_key()

    def test_cli_status_rotate_and_user_admin(self, tmp_path):
        env = {
            **os.environ,
            "JAMBU_OAUTH_DB": str(tmp_path / "cli-oauth.db"),
            "JAMBU_OAUTH_NEW_PASSWORD": "cli-password-7",
        }
        base = [sys.executable, "-m", "backend.mcp_oauth_server"]
        status = subprocess.run(
            [*base, "status"], capture_output=True, text=True, timeout=30, env=env,
        )
        assert status.returncode == 0, status.stderr
        before = json.loads(status.stdout)
        assert len(before["jwks_kids"]) == 1

        rotate = subprocess.run(
            [*base, "rotate-key", "--grace-seconds", "0"],
            capture_output=True, text=True, timeout=30, env=env,
        )
        assert rotate.returncode == 0, rotate.stderr
        rot = json.loads(rotate.stdout)
        assert rot["new_kid"] != before["jwks_kids"][0]

        add = subprocess.run(
            [*base, "user", "add", "--username", "grace", "--password-env",
             "JAMBU_OAUTH_NEW_PASSWORD"],
            capture_output=True, text=True, timeout=30, env=env,
        )
        assert add.returncode == 0, add.stderr
        assert json.loads(add.stdout)["username"] == "grace"
        listed = subprocess.run(
            [*base, "user", "list"], capture_output=True, text=True,
            timeout=30, env=env,
        )
        assert "grace" in listed.stdout and "password_hash" not in listed.stdout
        disabled = subprocess.run(
            [*base, "user", "disable", "--username", "grace"],
            capture_output=True, text=True, timeout=30, env=env,
        )
        assert json.loads(disabled.stdout)["changed"] is True
