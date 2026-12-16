"""Upstream OIDC federation tests with a local mock identity provider."""
from __future__ import annotations

import base64
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import jwt as pyjwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

RESOURCE = "http://testserver/mcp"
ISSUER = "http://testserver/oauth"
REDIRECT = "http://localhost:8765/callback"
CALLBACK = "http://127.0.0.1:8000/oauth/callback"
OIDC_CLIENT_ID = "jambu-as"
OIDC_CLIENT_SECRET = "as-client-secret"


class _IdPHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # noqa: A003 - quiet test server
        pass

    def _send_json(self, status: int, body: dict) -> None:
        raw = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):  # noqa: N802 - stdlib handler API
        idp = self.server.idp
        path = urlsplit(self.path).path
        if path == "/.well-known/openid-configuration":
            idp.discovery_requests += 1
            self._send_json(200, {
                "issuer": idp.discovery_issuer,
                "authorization_endpoint": idp.issuer + "/authorize",
                "token_endpoint": idp.issuer + "/token",
                "jwks_uri": idp.issuer + "/jwks",
            })
            return
        if path == "/jwks":
            self._send_json(200, {"keys": [idp.jwk]})
            return
        self._send_json(404, {"error": "not_found"})

    def do_POST(self):  # noqa: N802 - stdlib handler API
        idp = self.server.idp
        if urlsplit(self.path).path != "/token":
            self._send_json(404, {"error": "not_found"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length).decode("utf-8")
        form = {k: v[0] for k, v in parse_qs(body, keep_blank_values=True).items()}
        auth = self.headers.get("Authorization") or ""
        idp.token_requests.append({"form": form, "authorization": auth})

        client_id = form.get("client_id")
        client_secret = form.get("client_secret")
        if auth.startswith("Basic "):
            try:
                decoded = base64.b64decode(auth.split(" ", 1)[1]).decode("utf-8")
                client_id, client_secret = decoded.split(":", 1)
            except Exception:  # noqa: BLE001 - malformed test header
                self._send_json(401, {"error": "invalid_client"})
                return
        if client_id != OIDC_CLIENT_ID or client_secret != OIDC_CLIENT_SECRET:
            self._send_json(401, {"error": "invalid_client"})
            return
        if form.get("grant_type") != "authorization_code":
            self._send_json(400, {"error": "unsupported_grant_type"})
            return
        record = idp.codes.pop(form.get("code", ""), None)
        if record is None:
            self._send_json(400, {"error": "invalid_grant"})
            return
        if form.get("redirect_uri") != record["redirect_uri"]:
            self._send_json(400, {"error": "invalid_grant"})
            return
        from backend.mcp_oauth_server import pkce_challenge

        verifier = form.get("code_verifier", "")
        if not verifier or pkce_challenge(verifier) != record["code_challenge"]:
            self._send_json(400, {"error": "invalid_grant"})
            return
        now = int(time.time())
        claims = {
            "iss": idp.issuer,
            "aud": record["client_id"],
            "sub": record["subject"],
            "iat": now,
            "exp": now + 300,
            "nonce": (
                record["token_nonce"]
                if record["token_nonce"] is not None
                else record["nonce"]
            ),
        }
        if record.get("preferred_username") is not None:
            claims["preferred_username"] = record["preferred_username"]
        if record.get("email") is not None:
            claims["email"] = record["email"]
        id_token = pyjwt.encode(
            claims, idp.private_key, algorithm="RS256",
            headers={"kid": idp.kid, "typ": "JWT"},
        )
        self._send_json(200, {
            "access_token": "upstream-access",
            "token_type": "Bearer",
            "expires_in": 300,
            "id_token": id_token,
        })


class MockIdP:
    """Minimal OIDC provider: discovery, JWKS, PKCE token endpoint."""

    def __init__(self) -> None:
        self.private_key = rsa.generate_private_key(
            public_exponent=65537, key_size=2048,
        )
        self.kid = "idp-key-1"
        self.jwk = json.loads(
            pyjwt.algorithms.RSAAlgorithm.to_jwk(self.private_key.public_key())
        )
        self.jwk.update({"kid": self.kid, "alg": "RS256", "use": "sig"})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _IdPHandler)
        self.server.idp = self  # type: ignore[attr-defined]
        self.port = self.server.server_address[1]
        self.issuer = f"http://127.0.0.1:{self.port}"
        self.discovery_issuer = self.issuer
        self.discovery_requests = 0
        self.codes: dict[str, dict] = {}
        self.token_requests: list[dict] = []
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True,
        )
        self.thread.start()

    def issue_code(
        self,
        *,
        nonce: str,
        code_challenge: str,
        redirect_uri: str,
        client_id: str = OIDC_CLIENT_ID,
        subject: str = "sso-subject-1",
        preferred_username: str | None = "alice_sso",
        email: str | None = "alice@example.com",
        token_nonce: str | None = None,
    ) -> str:
        code = f"idp-code-{len(self.codes) + len(self.token_requests) + 1}-" + str(
            time.time_ns()
        )
        self.codes[code] = {
            "nonce": nonce,
            "token_nonce": token_nonce,
            "code_challenge": code_challenge,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "subject": subject,
            "preferred_username": preferred_username,
            "email": email,
        }
        return code

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


@pytest.fixture
def idp():
    server = MockIdP()
    yield server
    server.close()


@pytest.fixture
def oauth_env(monkeypatch, tmp_path, idp):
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
        "JAMBU_OAUTH_OIDC_CLIENT_SECRET", "JAMBU_OAUTH_OIDC_SCOPES",
        "JAMBU_OAUTH_OIDC_REDIRECT_URI",
        "JAMBU_OAUTH_OIDC_AUTHORIZATION_ENDPOINT",
        "JAMBU_OAUTH_OIDC_TOKEN_ENDPOINT", "JAMBU_OAUTH_OIDC_JWKS_URI",
        "JAMBU_OAUTH_OIDC_TOKEN_AUTH_METHOD",
        "JAMBU_OAUTH_OIDC_ALLOWED_DOMAINS", "JAMBU_OAUTH_OIDC_ROLE",
        "JAMBU_OAUTH_OIDC_LABEL", "JAMBU_OAUTH_OIDC_HTTP_TIMEOUT",
        "JAMBU_OAUTH_OIDC_STATE_TTL",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("JAMBU_OAUTH_DB", str(tmp_path / "oidc-oauth.db"))
    monkeypatch.setenv("JAMBU_OAUTH_CLIENTS", json.dumps({
        "local-agent": {
            "redirect_uris": [REDIRECT],
            "scopes": ["mcp:read", "mcp:tools"],
            "client_name": "Local Agent",
        },
    }))
    monkeypatch.setenv("JAMBU_OAUTH_OIDC_ISSUER", idp.issuer)
    monkeypatch.setenv("JAMBU_OAUTH_OIDC_CLIENT_ID", OIDC_CLIENT_ID)
    monkeypatch.setenv("JAMBU_OAUTH_OIDC_CLIENT_SECRET", OIDC_CLIENT_SECRET)
    monkeypatch.setenv("JAMBU_OAUTH_OIDC_REDIRECT_URI", CALLBACK)
    from backend.mcp_http import reset_session_manager

    reset_session_manager()
    yield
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


def _flat_query(location: str) -> dict[str, str]:
    parsed = parse_qs(urlsplit(location).query, keep_blank_values=True)
    return {k: v[0] if v else "" for k, v in parsed.items()}


def _start_sso(client, idp, params) -> dict[str, str]:
    res = client.get(
        "/oauth/oidc/start", params=params, follow_redirects=False,
    )
    assert res.status_code == 302, res.text
    location = res.headers["location"]
    assert location.startswith(idp.issuer + "/authorize?")
    return _flat_query(location)


def _complete_sso(client, idp, params, **issue_kwargs):
    start = _start_sso(client, idp, params)
    code = idp.issue_code(
        nonce=start["nonce"],
        code_challenge=start["code_challenge"],
        redirect_uri=start["redirect_uri"],
        **issue_kwargs,
    )
    return client.get(
        "/oauth/oidc/callback",
        params={"code": code, "state": start["state"]},
        follow_redirects=False,
    ), start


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


class TestOIDCFederation:
    def test_sso_login_provisions_user_and_issues_mcp_token(self, client, idp):
        from backend.mcp_oauth import validate_jwt_access_token
        from backend.mcp_oauth_server import list_users

        verifier, params = _params()
        form = client.get("/oauth/authorize", params=params)
        assert form.status_code == 200
        assert "Sign in with SSO" in form.text
        assert "/oauth/oidc/start?" in form.text
        # SSO-only deployment hides the local password form until accounts exist.
        assert "oauth-password" not in form.text

        start = _start_sso(client, idp, params)
        assert start["client_id"] == OIDC_CLIENT_ID
        assert start["redirect_uri"] == CALLBACK
        assert start["response_type"] == "code"
        assert start["scope"] == "openid profile email"
        assert start["code_challenge_method"] == "S256"
        assert start["nonce"] and start["state"]

        code = idp.issue_code(
            nonce=start["nonce"],
            code_challenge=start["code_challenge"],
            redirect_uri=start["redirect_uri"],
        )
        callback = client.get(
            "/oauth/oidc/callback",
            params={"code": code, "state": start["state"]},
            follow_redirects=False,
        )
        assert callback.status_code == 302, callback.text
        location = callback.headers["location"]
        assert location.startswith("/oauth/authorize?")
        resumed = _flat_query(location)
        assert resumed["client_id"] == "local-agent"
        assert resumed["code_challenge"] == params["code_challenge"]
        assert resumed["state"] == "state-1"
        assert resumed["resource"] == RESOURCE
        cookie = callback.headers.get("set-cookie", "")
        assert "jambu_oauth_session=" in cookie
        assert "httponly" in cookie.lower() and "path=/oauth" in cookie.lower()

        # Upstream token exchange verified PKCE and client credentials.
        token_req = idp.token_requests[-1]
        assert token_req["form"]["grant_type"] == "authorization_code"
        assert token_req["form"]["client_secret"] == OIDC_CLIENT_SECRET
        assert token_req["form"]["redirect_uri"] == CALLBACK
        assert token_req["form"]["code_verifier"]

        consent = client.get("/oauth/authorize", params=params)
        assert consent.status_code == 200
        assert "Signed in as" in consent.text and "alice_sso" in consent.text

        approve = client.post(
            "/oauth/authorize",
            data={**params, "decision": "approve"},
            follow_redirects=False,
        )
        assert approve.status_code == 302, approve.text
        issued = _flat_query(approve.headers["location"])
        assert issued["state"] == "state-1"
        body = _exchange(client, params, verifier, issued["code"])
        claims = validate_jwt_access_token(body["access_token"], expected_issuer=ISSUER)
        assert claims["sub"] == "alice_sso"
        assert _mcp_list(client, body["access_token"]).status_code == 200

        users = list_users()
        assert len(users) == 1
        assert users[0]["username"] == "alice_sso"
        assert users[0]["federated"] is True
        assert users[0]["oidc_issuer"] == idp.issuer
        assert users[0]["role"] == "user"
        assert "password_hash" not in users[0]

        # Federated accounts cannot log in with a local password.
        client.cookies.clear()
        local_attempt = client.post("/oauth/authorize", data={
            **params, "action": "login", "username": "alice_sso",
            "password": "external_oidc",
        }, follow_redirects=False)
        assert local_attempt.status_code == 401
        assert "Invalid username or password" in local_attempt.text

        # Repeat SSO login maps the same upstream subject to the same account.
        second, _start = _complete_sso(client, idp, params)
        assert second.status_code == 302
        assert len(list_users()) == 1
        assert list_users()[0]["username"] == "alice_sso"
        # Discovery/JWKS are cached across flows.
        assert idp.discovery_requests == 1

    def test_state_replay_nonce_mismatch_and_idp_error(self, client, idp, oauth_env, tmp_path):
        from backend.mcp_oauth_server import user_count

        verifier, params = _params()
        # Wrong nonce: token validation fails, no session/user created.
        bad_nonce, start = _complete_sso(
            client, idp, params, token_nonce="wrong-nonce",
        )
        assert bad_nonce.status_code == 400
        assert bad_nonce.json()["error"] == "invalid_grant"
        assert "nonce" in bad_nonce.json()["error_description"]
        assert "jambu_oauth_session=" not in bad_nonce.headers.get("set-cookie", "")
        assert user_count() == 0

        # The transaction state was consumed by the first callback.
        replay = client.get(
            "/oauth/oidc/callback",
            params={"code": "whatever", "state": start["state"]},
            follow_redirects=False,
        )
        assert replay.status_code == 400
        assert replay.json()["error"] == "invalid_request"
        assert "invalid or expired" in replay.json()["error_description"]

        # Unknown state is rejected before any upstream call.
        unknown = client.get(
            "/oauth/oidc/callback",
            params={"code": "x", "state": "never-issued"},
            follow_redirects=False,
        )
        assert unknown.status_code == 400
        assert "invalid or expired" in unknown.json()["error_description"]

        # Expired state row is rejected too.
        params2 = _params()[1]
        start2 = _start_sso(client, idp, params2)
        db = tmp_path / "oidc-oauth.db"
        with sqlite3.connect(db) as conn:
            conn.execute("UPDATE oauth_oidc_states SET expires_at = ?", (time.time() - 5,))
        expired = client.get(
            "/oauth/oidc/callback",
            params={"code": "x", "state": start2["state"]},
            follow_redirects=False,
        )
        assert expired.status_code == 400

        # Upstream error redirects back to the client with original state.
        start3 = _start_sso(client, idp, params)
        idp_err = client.get(
            "/oauth/oidc/callback",
            params={"error": "access_denied", "state": start3["state"]},
            follow_redirects=False,
        )
        assert idp_err.status_code == 302
        location = idp_err.headers["location"]
        assert location.startswith(REDIRECT)
        query = _flat_query(location)
        assert query["error"] == "access_denied"
        assert query["state"] == "state-1"
        assert query["iss"] == ISSUER

        # Upstream token endpoint failure surfaces as 502.
        start4 = _start_sso(client, idp, params)
        token_fail = client.get(
            "/oauth/oidc/callback",
            params={"code": "unknown-upstream-code", "state": start4["state"]},
            follow_redirects=False,
        )
        assert token_fail.status_code == 502
        assert token_fail.json()["error"] == "server_error"

    def test_allowed_domains_and_disabled_federated_user(
        self, client, idp, monkeypatch,
    ):
        from backend.mcp_oauth_server import disable_user, get_user, user_count

        monkeypatch.setenv("JAMBU_OAUTH_OIDC_ALLOWED_DOMAINS", "example.com")
        verifier, params = _params()

        denied, _ = _complete_sso(
            client, idp, params,
            subject="sso-sub-other", preferred_username="bob",
            email="bob@other.org",
        )
        assert denied.status_code == 302
        query = _flat_query(denied.headers["location"])
        assert query["error"] == "access_denied"
        assert query["state"] == "state-1"
        assert user_count() == 0

        allowed, _ = _complete_sso(client, idp, params)
        assert allowed.status_code == 302
        assert allowed.headers["location"].startswith("/oauth/authorize?")
        alice = get_user("alice_sso")
        assert alice is not None and alice["federated"] is True

        assert disable_user("alice_sso") is True
        client.cookies.clear()
        blocked, _ = _complete_sso(client, idp, params)
        assert blocked.status_code == 302
        assert _flat_query(blocked.headers["location"])["error"] == "access_denied"
        assert "jambu_oauth_session=" not in blocked.headers.get("set-cookie", "")
        # Disabled account cannot reuse the old consent page/session either.
        assert "Sign in" in client.get("/oauth/authorize", params=params).text

    def test_client_secret_basic_token_auth(self, client, idp, monkeypatch):
        from backend.mcp_oauth_server import list_users

        monkeypatch.setenv(
            "JAMBU_OAUTH_OIDC_TOKEN_AUTH_METHOD", "client_secret_basic",
        )
        params = _params()[1]
        callback, _ = _complete_sso(client, idp, params)
        assert callback.status_code == 302
        assert "jambu_oauth_session=" in callback.headers.get("set-cookie", "")
        request = idp.token_requests[-1]
        assert request["authorization"].startswith("Basic ")
        assert "client_secret" not in request["form"]
        assert [u["username"] for u in list_users()] == ["alice_sso"]

    def test_discovery_mismatch_url_policy_and_status_cli(self, client, idp):
        from backend import mcp_oauth_server as server
        from backend.mcp_http import card_routes
        from backend.mcp_oauth_server import auth_server_status

        # URL policy requires HTTPS except loopback hosts.
        with pytest.raises(server.OAuthServerError):
            server._validate_oidc_url("http://idp.example.com", "issuer")
        assert server._validate_oidc_url(
            "https://idp.example.com", "issuer",
        ) == "https://idp.example.com"
        assert server._validate_oidc_url(
            "http://127.0.0.1:1234", "issuer",
        ) == "http://127.0.0.1:1234"

        # Discovery issuer mismatch is rejected and surfaced as 502.
        idp.discovery_issuer = "http://127.0.0.1:1/not-this-idp"
        server._OIDC_CACHE.clear()
        params = _params()[1]
        bad = client.get("/oauth/oidc/start", params=params, follow_redirects=False)
        assert bad.status_code == 502
        assert "issuer mismatch" in bad.json()["error_description"]
        idp.discovery_issuer = idp.issuer
        server._OIDC_CACHE.clear()
        ok = client.get("/oauth/oidc/start", params=params, follow_redirects=False)
        assert ok.status_code == 302

        paths = {getattr(r, "path", "") for r in card_routes().routes}
        assert "/oauth/oidc/start" in paths and "/oauth/oidc/callback" in paths
        status = auth_server_status()
        assert status["oidc"]["configured"] is True
        assert status["oidc"]["issuer"] == idp.issuer
        assert "client_secret" not in status["oidc"]
        assert status["login_required"] is True

        env = {**os.environ, "JAMBU_OAUTH_DB": os.environ["JAMBU_OAUTH_DB"]}
        cli = subprocess.run(
            [sys.executable, "-m", "backend.mcp_oauth_server", "status"],
            capture_output=True, text=True, timeout=30, env=env,
        )
        assert cli.returncode == 0, cli.stderr
        parsed = json.loads(cli.stdout)
        assert parsed["oidc"]["configured"] is True
        assert parsed["oidc"]["issuer"] == idp.issuer
        assert OIDC_CLIENT_SECRET not in cli.stdout
