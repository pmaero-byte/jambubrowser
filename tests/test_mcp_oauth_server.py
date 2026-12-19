"""Built-in OAuth 2.1 authorization server tests (PKCE, refresh, revocation)."""
from __future__ import annotations

import base64
import json
import os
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
            "scopes": ["mcp:read", "mcp:tools", "mcp:execute"],
            "client_secret": "top-secret",
        },
    }))
    monkeypatch.setenv("JAMBU_OAUTH_SUBJECT", "test-user")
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


def _authorize_params(client_id="local-agent", **overrides):
    verifier, challenge = _pkce()
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": REDIRECT,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "scope": "mcp:read mcp:tools",
        "state": "state-1",
        "resource": RESOURCE,
    }
    params.update(overrides)
    return verifier, params


def _approved_code(client, params):
    res = client.post(
        "/oauth/authorize",
        data={**params, "decision": "approve"},
        follow_redirects=False,
    )
    assert res.status_code == 302, res.text
    query = parse_qs(urlsplit(res.headers["location"]).query)
    return query, res


def _mcp_request(client, token, method="tools/list", params=None, name=None):
    meta = {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    body_params = {"_meta": meta}
    body_params.update(params or {})
    headers = {
        "Authorization": f"Bearer {token}",
        "MCP-Protocol-Version": "2026-07-28",
        "Mcp-Method": method,
    }
    if name:
        headers["Mcp-Name"] = name
    return client.post(
        "/mcp/",
        json={"jsonrpc": "2.0", "id": 1, "method": method,
              "params": body_params},
        headers=headers,
    )


class TestPkceAndMetadata:
    def test_pkce_s256_rfc7636_vector(self):
        from backend.mcp_oauth_server import pkce_challenge

        assert pkce_challenge(
            "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
        ) == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"

    def test_metadata_advertises_builtin_as_endpoints(self, client):
        meta = client.get("/.well-known/oauth-authorization-server").json()
        assert meta["issuer"] == ISSUER
        assert meta["authorization_endpoint"] == f"{ISSUER}/authorize"
        assert meta["token_endpoint"] == f"{ISSUER}/token"
        assert meta["revocation_endpoint"] == f"{ISSUER}/revoke"
        assert meta["jwks_uri"] == f"{ISSUER}/jwks.json"
        assert "client_credentials" in meta["grant_types_supported"]
        assert "refresh_token" in meta["grant_types_supported"]
        assert "client_secret_basic" in meta["token_endpoint_auth_methods_supported"]
        assert meta["client_id_metadata_document_supported"] is True

    def test_jwks_endpoint_exposes_public_rsa_key(self, client):
        res = client.get("/oauth/jwks.json")
        assert res.status_code == 200
        keys = res.json()["keys"]
        assert len(keys) == 1
        key = keys[0]
        assert key["kty"] == "RSA" and key["alg"] == "RS256"
        assert key["use"] == "sig" and key["kid"]
        assert "d" not in key and "p" not in key and "q" not in key


class TestAuthorizationCodeFlow:
    def test_consent_to_token_to_mcp_call_then_refresh_and_revoke(self, client):
        verifier, params = _authorize_params()

        # GET renders a consent page; nothing is issued before POST approval.
        consent = client.get("/oauth/authorize", params=params)
        assert consent.status_code == 200
        assert "text/html" in consent.headers["content-type"]
        assert "Local Agent" in consent.text
        assert "mcp:read mcp:tools" in consent.text
        assert "Approve" in consent.text

        query, approved = _approved_code(client, params)
        assert query["state"] == ["state-1"]
        assert query["iss"] == [ISSUER]
        code = query["code"][0]
        from backend.mcp_oauth import validate_authorization_response

        validate_authorization_response(
            {"code": code, "state": "state-1", "iss": ISSUER},
            expected_issuer=ISSUER,
        )

        token_res = client.post("/oauth/token", data={
            "grant_type": "authorization_code",
            "client_id": "local-agent",
            "code": code,
            "redirect_uri": REDIRECT,
            "code_verifier": verifier,
            "resource": RESOURCE,
        })
        assert token_res.status_code == 200, token_res.text
        assert token_res.headers["cache-control"] == "no-store"
        body = token_res.json()
        assert body["token_type"] == "Bearer"
        assert body["expires_in"] > 0
        assert body["scope"] == "mcp:read mcp:tools"
        access = body["access_token"]
        refresh = body["refresh_token"]

        from backend.mcp_oauth import OAuthError, validate_jwt_access_token

        claims = validate_jwt_access_token(access, expected_issuer=ISSUER)
        assert claims["sub"] == "test-user"
        assert claims["aud"] == RESOURCE
        assert claims["client_id"] == "local-agent"
        assert claims["scope"] == "mcp:read mcp:tools"

        # OAuth access token works as MCP bearer credential (2026-07-28).
        listed = _mcp_request(client, access)
        assert listed.status_code == 200
        assert len(listed.json()["result"]["tools"]) == 60
        called = _mcp_request(
            client, access, method="tools/call",
            params={"name": "check_engine_health", "arguments": {}},
            name="check_engine_health",
        )
        assert called.status_code == 200
        assert called.json()["result"]["resultType"] == "complete"

        # Authorization code is single-use.
        replay = client.post("/oauth/token", data={
            "grant_type": "authorization_code",
            "client_id": "local-agent",
            "code": code,
            "redirect_uri": REDIRECT,
            "code_verifier": verifier,
            "resource": RESOURCE,
        })
        assert replay.status_code == 400
        assert replay.json()["error"] == "invalid_grant"

        # Refresh rotates; old refresh cannot be replayed.
        refreshed = client.post("/oauth/token", data={
            "grant_type": "refresh_token",
            "client_id": "local-agent",
            "refresh_token": refresh,
            "resource": RESOURCE,
        })
        assert refreshed.status_code == 200, refreshed.text
        new_body = refreshed.json()
        assert new_body["refresh_token"] != refresh
        assert new_body["access_token"] != access
        old_refresh = client.post("/oauth/token", data={
            "grant_type": "refresh_token",
            "client_id": "local-agent",
            "refresh_token": refresh,
        })
        assert old_refresh.status_code == 400
        assert old_refresh.json()["error"] == "invalid_grant"

        # Revoking the new access token immediately invalidates it.
        new_access = new_body["access_token"]
        revoke = client.post("/oauth/revoke", data={"token": new_access})
        assert revoke.status_code == 200
        with pytest.raises(OAuthError):
            validate_jwt_access_token(new_access, expected_issuer=ISSUER)
        assert _mcp_request(client, new_access).status_code == 401

        # Revoking the new refresh token invalidates refresh too.
        revoke_r = client.post(
            "/oauth/revoke", data={"token": new_body["refresh_token"]},
        )
        assert revoke_r.status_code == 200
        after = client.post("/oauth/token", data={
            "grant_type": "refresh_token",
            "client_id": "local-agent",
            "refresh_token": new_body["refresh_token"],
        })
        assert after.status_code == 400
        assert after.json()["error"] == "invalid_grant"

    def test_authorization_errors_redirect_with_iss_and_state(self, client):
        _verifier, params = _authorize_params()
        deny = client.post(
            "/oauth/authorize", data={**params, "decision": "deny"},
            follow_redirects=False,
        )
        assert deny.status_code == 302
        q = parse_qs(urlsplit(deny.headers["location"]).query)
        assert q["error"] == ["access_denied"]
        assert q["state"] == ["state-1"]
        assert q["iss"] == [ISSUER]

        no_pkce = dict(params)
        no_pkce.pop("code_challenge")
        res = client.get(
            "/oauth/authorize", params=no_pkce, follow_redirects=False,
        )
        assert res.status_code == 302
        q = parse_qs(urlsplit(res.headers["location"]).query)
        assert q["error"] == ["invalid_request"]
        assert q["iss"] == [ISSUER]

        bad_resource = dict(params, resource="https://other.test/mcp")
        res = client.get(
            "/oauth/authorize", params=bad_resource, follow_redirects=False,
        )
        assert res.status_code == 302
        q = parse_qs(urlsplit(res.headers["location"]).query)
        assert q["error"] == ["invalid_target"]

        bad_scope = dict(params, scope="mcp:admin")
        res = client.get(
            "/oauth/authorize", params=bad_scope, follow_redirects=False,
        )
        assert res.status_code == 302
        q = parse_qs(urlsplit(res.headers["location"]).query)
        assert q["error"] == ["invalid_scope"]

        unknown = dict(params, client_id="nobody")
        res = client.get("/oauth/authorize", params=unknown)
        assert res.status_code == 400
        assert res.json()["error"] == "invalid_client"

        bad_redirect = dict(params, redirect_uri="http://evil.test/cb")
        res = client.get("/oauth/authorize", params=bad_redirect)
        assert res.status_code == 400
        assert res.json()["error"] == "invalid_request"

    def test_token_exchange_verifies_pkce_redirect_and_resource(self, client):
        verifier, params = _authorize_params()
        query, _ = _approved_code(client, params)
        code = query["code"][0]
        base = {
            "grant_type": "authorization_code",
            "client_id": "local-agent",
            "code": code,
            "redirect_uri": REDIRECT,
            "code_verifier": verifier,
            "resource": RESOURCE,
        }
        wrong_resource = client.post(
            "/oauth/token", data={**base, "resource": "https://other.test/mcp"},
        )
        assert wrong_resource.status_code == 400
        assert wrong_resource.json()["error"] == "invalid_target"

        bad_verifier = client.post("/oauth/token", data={
            **base, "code_verifier": "x" * 43,
        })
        assert bad_verifier.status_code == 400
        assert bad_verifier.json()["error"] == "invalid_grant"

        bad_redirect = client.post(
            "/oauth/token", data={**base, "redirect_uri": "http://localhost:8765/other"},
        )
        assert bad_redirect.status_code == 400
        assert bad_redirect.json()["error"] == "invalid_grant"

        # The code is still usable once with the correct proof.
        ok = client.post("/oauth/token", data=base)
        assert ok.status_code == 200

    def test_auto_approve_mode_skips_consent_page(self, client, monkeypatch):
        monkeypatch.setenv("JAMBU_OAUTH_AUTO_APPROVE", "1")
        verifier, params = _authorize_params()
        res = client.get(
            "/oauth/authorize", params=params, follow_redirects=False,
        )
        assert res.status_code == 302
        query = parse_qs(urlsplit(res.headers["location"]).query)
        assert "code" in query
        token = client.post("/oauth/token", data={
            "grant_type": "authorization_code",
            "client_id": "local-agent",
            "code": query["code"][0],
            "redirect_uri": REDIRECT,
            "code_verifier": verifier,
            "resource": RESOURCE,
        })
        assert token.status_code == 200


class TestClientCredentialsAndCimd:
    def test_client_credentials_with_basic_auth_and_wrong_secret(self, client):
        basic = base64.b64encode(
            b"confidential-agent:top-secret").decode()
        res = client.post(
            "/oauth/token",
            data={
                "grant_type": "client_credentials",
                "scope": "mcp:read mcp:tools",
                "resource": RESOURCE,
            },
            headers={"Authorization": f"Basic {basic}"},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert "refresh_token" not in body
        from backend.mcp_oauth import validate_jwt_access_token

        claims = validate_jwt_access_token(
            body["access_token"], expected_issuer=ISSUER,
        )
        assert claims["sub"] == "confidential-agent"
        assert claims["scope"] == "mcp:read mcp:tools"
        assert _mcp_request(client, body["access_token"]).status_code == 200

        wrong = base64.b64encode(
            b"confidential-agent:wrong").decode()
        bad = client.post(
            "/oauth/token",
            data={"grant_type": "client_credentials", "resource": RESOURCE},
            headers={"Authorization": f"Basic {wrong}"},
        )
        assert bad.status_code == 401
        assert bad.json()["error"] == "invalid_client"

        public = client.post("/oauth/token", data={
            "grant_type": "client_credentials",
            "client_id": "local-agent",
            "scope": "mcp:read",
            "resource": RESOURCE,
        })
        assert public.status_code == 400
        assert public.json()["error"] == "unauthorized_client"

    def test_hs256_signing_when_oauth_secret_configured(self, client, monkeypatch):
        monkeypatch.setenv("JAMBU_MCP_OAUTH_SECRET", "shared-hs-secret")
        res = client.post("/oauth/token", data={
            "grant_type": "client_credentials",
            "client_id": "confidential-agent",
            "client_secret": "top-secret",
            "scope": "mcp:read mcp:tools",
            "resource": RESOURCE,
        })
        assert res.status_code == 200, res.text
        token = res.json()["access_token"]
        header = json.loads(base64.urlsafe_b64decode(
            token.split(".")[0] + "==").decode())
        assert header["alg"] == "HS256"
        from backend.mcp_oauth import validate_jwt_access_token

        claims = validate_jwt_access_token(token, expected_issuer=ISSUER)
        assert claims["scope"] == "mcp:read mcp:tools"
        assert _mcp_request(client, token).status_code == 200

    def test_cimd_client_document_resolution(self, client, monkeypatch):
        client_url = "https://client.example/meta.json"
        doc = {
            "client_id": client_url,
            "client_name": "CIMD Client",
            "redirect_uris": ["https://client.example/callback"],
            "token_endpoint_auth_method": "none",
            "grant_types": ["authorization_code"],
            "response_types": ["code"],
        }
        from backend import mcp_oauth_server as server

        async def _fake_fetch(url):
            assert url == client_url
            return dict(doc)

        monkeypatch.setattr(server, "_fetch_client_document", _fake_fetch)
        monkeypatch.setenv("JAMBU_OAUTH_CLIENTS", "{}")
        verifier, params = _authorize_params(
            client_id=client_url,
            redirect_uri="https://client.example/callback",
        )
        consent = client.get("/oauth/authorize", params=params)
        assert consent.status_code == 200
        assert "CIMD Client" in consent.text
        query, _ = _approved_code(client, params)
        token = client.post("/oauth/token", data={
            "grant_type": "authorization_code",
            "client_id": client_url,
            "code": query["code"][0],
            "redirect_uri": "https://client.example/callback",
            "code_verifier": verifier,
            "resource": RESOURCE,
        })
        assert token.status_code == 200, token.text
        from backend.mcp_oauth import validate_jwt_access_token

        claims = validate_jwt_access_token(
            token.json()["access_token"], expected_issuer=ISSUER,
        )
        assert claims["client_id"] == client_url

        # CIMD metadata with mismatched client_id is rejected.
        doc["client_id"] = "https://evil.example/meta.json"
        bad = client.get("/oauth/authorize", params=params)
        assert bad.status_code == 400
        assert bad.json()["error"] == "invalid_client"

    def test_engine_router_exposes_builtin_oauth_endpoints(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from backend.mcp_http import card_routes

        app = FastAPI()
        app.include_router(card_routes())
        c = TestClient(app)
        assert c.get("/oauth/jwks.json").status_code == 200
        meta = c.get("/.well-known/oauth-authorization-server").json()
        assert meta["token_endpoint"].endswith("/oauth/token")
        # GET authorize with missing client fails JSON (route is registered).
        res = c.get("/oauth/authorize")
        assert res.status_code == 400
        assert res.json()["error"] == "invalid_client"
