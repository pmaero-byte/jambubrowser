"""Signed actor authentication for mandate RBAC (token lifecycle + routes)."""
from __future__ import annotations

import pytest

from backend.core import database
from backend.core import mandate_actor_auth as auth


def test_actor_auth_mode_secret_and_token_lifecycle(tmp_path, monkeypatch):
    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_AUTH", "signed")
    assert auth.actor_auth_mode() == "signed"
    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_AUTH", "bogus")
    assert auth.actor_auth_mode() == "signed"
    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_AUTH", "asserted")
    assert auth.actor_auth_mode() == "asserted"

    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_AUTH", "signed")
    monkeypatch.delenv("JAMBU_MANDATE_ACTOR_SECRET", raising=False)
    monkeypatch.delenv("JAMBU_MANDATE_ACTOR_SECRET_FILE", raising=False)
    with pytest.raises(auth.ActorAuthError) as exc:
        auth.actor_secret()
    assert exc.value.reason == "mandate_actor_unavailable"
    status = auth.actor_auth_status()
    assert status["mode"] == "signed"
    assert status["secret_configured"] is False
    assert status["header"] == "X-Jambu-Actor-Token"

    secret_file = tmp_path / "actor.secret"
    secret_file.write_text("file-secret\n", encoding="utf-8")
    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_SECRET_FILE", str(secret_file))
    assert auth.actor_secret() == "file-secret"
    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_SECRET", "env-secret")
    assert auth.actor_secret() == "env-secret"
    assert auth.actor_auth_status()["secret_configured"] is True

    issued = auth.issue_actor_token(
        "env-secret", "Alice@Example.com", ttl_seconds=60, now=1000.0,
    )
    assert issued["email"] == "alice@example.com"
    assert issued["ttl_seconds"] == 60
    assert issued["issued_at"] == 1000 and issued["expires_at"] == 1060
    assert issued["token"].startswith("v1.")
    assert issued["header"] == "X-Jambu-Actor-Token"
    payload = auth.verify_actor_token(
        issued["token"], "env-secret", now=1059.0,
    )
    assert payload["sub"] == "alice@example.com"
    assert payload["aud"] == auth.AUDIENCE

    with pytest.raises(auth.ActorAuthError) as exc:
        auth.verify_actor_token(issued["token"], "env-secret", now=1060.0)
    assert exc.value.reason == "mandate_actor_token_expired"
    tampered = issued["token"][:-1] + (
        "0" if issued["token"][-1] != "0" else "1"
    )
    with pytest.raises(auth.ActorAuthError) as exc:
        auth.verify_actor_token(tampered, "env-secret", now=1001.0)
    assert exc.value.reason == "mandate_actor_token_invalid"
    with pytest.raises(auth.ActorAuthError) as exc:
        auth.verify_actor_token(issued["token"], "wrong-secret", now=1001.0)
    assert exc.value.reason == "mandate_actor_token_invalid"
    with pytest.raises(auth.ActorAuthError) as exc:
        auth.verify_actor_token("not-a-token", "env-secret", now=1001.0)
    assert exc.value.reason == "mandate_actor_token_invalid"
    with pytest.raises(auth.ActorAuthError) as exc:
        auth.issue_actor_token("env-secret", "bad email")
    assert exc.value.reason == "mandate_actor_invalid"

    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_AUTH", "asserted")
    assert auth.resolve_actor(
        actor="Alice@Example.com", actor_token="",
    ) == "alice@example.com"
    assert auth.resolve_actor(actor="", actor_token="") is None

    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_AUTH", "signed")
    with pytest.raises(auth.ActorAuthError) as exc:
        auth.resolve_actor(actor="alice@example.com", actor_token="")
    assert exc.value.reason == "mandate_actor_token_required"
    assert auth.resolve_actor(
        actor="ignored@example.com", actor_token=issued["token"], now=1001.0,
    ) == "alice@example.com"

    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_TTL", "999999")
    assert auth.actor_ttl_seconds() == auth.MAX_ACTOR_TTL
    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_TTL", "0")
    assert auth.actor_ttl_seconds() == 1


def test_signed_actor_routes_member_management_and_session_open(
    tmp_path, monkeypatch,
):
    from fastapi.testclient import TestClient

    from backend.engine import app

    monkeypatch.setattr(
        database, "DB_PATH", str(tmp_path / "signed-actor-mandates.db"),
    )
    monkeypatch.setenv("JAMBU_ADMIN_API_KEY", "actor-admin")
    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_AUTH", "signed")
    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_SECRET", "actor-secret")
    admin = {"X-Admin-Api-Key": "actor-admin"}

    with TestClient(app) as client:
        status = client.get("/browser/mandates/actor-auth/status")
        assert status.status_code == 200
        assert status.json()["mode"] == "signed"
        assert status.json()["secret_configured"] is True
        assert status.json()["header"] == "X-Jambu-Actor-Token"

        missing_admin = client.post(
            "/browser/mandates/actor-tokens",
            json={"email": "alice@example.com"},
        )
        assert missing_admin.status_code == 403
        bad_ttl = client.post(
            "/browser/mandates/actor-tokens",
            headers=admin,
            json={"email": "alice@example.com", "ttl_seconds": 0},
        )
        assert bad_ttl.status_code == 422
        bad_email = client.post(
            "/browser/mandates/actor-tokens",
            headers=admin,
            json={"email": "bad email"},
        )
        assert bad_email.status_code == 422

        def mint(email: str) -> str:
            res = client.post(
                "/browser/mandates/actor-tokens",
                headers=admin,
                json={"email": email, "ttl_seconds": 600},
            )
            assert res.status_code == 200, res.text
            body = res.json()
            assert body["email"] == email
            assert body["mode"] == "signed"
            return body["token"]

        alice_tok = mint("alice@example.com")
        bob_tok = mint("bob@example.com")
        carol_tok = mint("carol@example.com")

        created = client.post(
            "/browser/mandates",
            headers=admin,
            json={
                "name": "Signed RBAC",
                "origins": ["example.com"],
                "capabilities": ["navigate"],
                "max_actions": 4,
                "created_by": "alice@example.com",
                "members": [
                    {"email": "bob@example.com", "role": "operator"},
                    {"email": "carol@example.com", "role": "viewer"},
                ],
            },
        )
        assert created.status_code == 200, created.text
        mid = created.json()["id"]

        # Plain asserted header is ignored in signed mode -> token required.
        plain = client.post(
            f"/browser/mandates/{mid}/members",
            headers={"X-Jambu-Actor": "alice@example.com"},
            json={"email": "dave@example.com", "role": "manager"},
        )
        assert plain.status_code == 401
        assert plain.json()["detail"]["reason"] == "mandate_actor_token_required"

        # Operator token resolves but lacks manage permission.
        bob_add = client.post(
            f"/browser/mandates/{mid}/members",
            headers={"X-Jambu-Actor-Token": bob_tok},
            json={"email": "dave@example.com", "role": "manager"},
        )
        assert bob_add.status_code == 403
        assert bob_add.json()["detail"]["reason"] == "mandate_rbac_forbidden"

        # Owner signed token manages without an admin key.
        owner_add = client.post(
            f"/browser/mandates/{mid}/members",
            headers={"X-Jambu-Actor-Token": alice_tok},
            json={"email": "dave@example.com", "role": "manager"},
        )
        assert owner_add.status_code == 200, owner_add.text
        assert owner_add.json()["member"]["role"] == "manager"
        assert owner_add.json()["member"]["added_by"] == "alice@example.com"

        tampered = alice_tok[:-1] + ("0" if alice_tok[-1] != "0" else "1")
        bad_sig = client.post(
            f"/browser/mandates/{mid}/members",
            headers={"X-Jambu-Actor-Token": tampered},
            json={"email": "eve@example.com", "role": "viewer"},
        )
        assert bad_sig.status_code == 401
        assert bad_sig.json()["detail"]["reason"] == "mandate_actor_token_invalid"

        # Admin key remains break-glass without any actor token.
        break_glass = client.post(
            f"/browser/mandates/{mid}/members",
            headers=admin,
            json={"email": "frank@example.com", "role": "operator"},
        )
        assert break_glass.status_code == 200

        # Session open: signed mode requires token; plain actor field rejected.
        no_token = client.post(
            "/browser/sessions",
            json={"allow_domains": ["example.com"], "mandate_id": mid},
        )
        assert no_token.status_code == 401
        assert no_token.json()["detail"]["reason"] == "mandate_actor_token_required"
        plain_actor = client.post(
            "/browser/sessions",
            json={
                "allow_domains": ["example.com"], "mandate_id": mid,
                "actor": "alice@example.com",
            },
        )
        assert plain_actor.status_code == 401
        assert plain_actor.json()["detail"]["reason"] == "mandate_actor_token_required"

        viewer_open = client.post(
            "/browser/sessions",
            json={
                "allow_domains": ["example.com"], "mandate_id": mid,
                "actor_token": carol_tok,
            },
        )
        assert viewer_open.status_code == 403
        assert viewer_open.json()["detail"]["reason"] == "mandate_rbac_forbidden"

        # Bob's operator token authenticates; it then hits the origin gate
        # before any browser launch, proving token resolution succeeded.
        bob_origin = client.post(
            "/browser/sessions",
            headers={"X-Jambu-Actor-Token": bob_tok},
            json={"allow_domains": ["other.com"], "mandate_id": mid},
        )
        assert bob_origin.status_code == 403
        assert bob_origin.json()["detail"]["reason"] == "mandate_origin"

        # Remove bob then retry his token -> membership revoked.
        removed = client.delete(
            f"/browser/mandates/{mid}/members/bob@example.com",
            headers={"X-Jambu-Actor-Token": alice_tok},
        )
        assert removed.status_code == 200
        bob_removed = client.post(
            "/browser/sessions",
            json={
                "allow_domains": ["example.com"], "mandate_id": mid,
                "actor_token": bob_tok,
            },
        )
        assert bob_removed.status_code == 403
        assert bob_removed.json()["detail"]["reason"] == "mandate_rbac_forbidden"

        revoked = client.post(
            f"/browser/mandates/{mid}/revoke",
            headers={"X-Jambu-Actor-Token": alice_tok},
        )
        assert revoked.status_code == 200
        assert revoked.json()["status"] == "revoked"

        # Secret missing -> token issuance fails closed with 503.
        monkeypatch.delenv("JAMBU_MANDATE_ACTOR_SECRET", raising=False)
        unavailable = client.post(
            "/browser/mandates/actor-tokens",
            headers=admin,
            json={"email": "alice@example.com"},
        )
        assert unavailable.status_code == 503
        assert unavailable.json()["detail"]["reason"] == "mandate_actor_unavailable"


def _ed25519_pair():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    private = Ed25519PrivateKey.generate()
    public = private.public_key()
    priv_hex = private.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
        serialization.NoEncryption(),
    ).hex()
    pub_hex = public.public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw,
    ).hex()
    return private, public, priv_hex, pub_hex


def test_ed25519_per_user_actor_tokens_and_route_mint(tmp_path, monkeypatch):
    import json

    import jwt

    _, _, alice_priv, alice_pub = _ed25519_pair()
    _, _, bob_priv, bob_pub = _ed25519_pair()
    attacker_private, _, _, _ = _ed25519_pair()
    registry = {"keys": [
        {"email": "alice@example.com", "kid": "alice-1",
         "public_key": alice_pub, "private_key": alice_priv},
        {"email": "bob@example.com", "kid": "bob-1",
         "public_key": bob_pub, "private_key": bob_priv},
        {"email": "carol@example.com", "kid": "carol-1",
         "public_key": bob_pub},
    ]}
    keys_file = tmp_path / "actor-keys.json"
    keys_file.write_text(json.dumps(registry), encoding="utf-8")
    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_AUTH", "ed25519")
    monkeypatch.delenv("JAMBU_MANDATE_ACTOR_KEYS_JSON", raising=False)
    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_KEYS_FILE", str(keys_file))
    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_ISSUER", "https://local.test")

    assert auth.actor_auth_mode() == "ed25519"
    status = auth.actor_auth_status()
    assert status["mode"] == "ed25519" and status["configured"] is True
    assert status["key_count"] == 3 and status["mintable_count"] == 2
    assert status["algorithms"] == ["EdDSA"]

    issued = auth.issue_actor_token_for_mode(
        "Alice@Example.com", ttl_seconds=60, now=1000.0,
    )
    assert issued["mode"] == "ed25519"
    assert issued["algorithm"] == "EdDSA" and issued["kid"] == "alice-1"
    assert issued["issuer"] == "https://local.test"
    assert issued["email"] == "alice@example.com"
    assert issued["expires_at"] == 1060
    assert len(issued["token"].split(".")) == 3

    claims = auth.resolve_actor_claims(
        actor_token=issued["token"], now=1059.0,
    )
    assert claims["actor"] == "alice@example.com"
    assert claims["exp"] == 1060 and claims["mode"] == "ed25519"
    assert claims["algorithm"] == "EdDSA" and claims["kid"] == "alice-1"
    assert claims["issuer"] == "https://local.test"
    with pytest.raises(auth.ActorAuthError) as exc:
        auth.resolve_actor_claims(actor_token=issued["token"], now=1060.0)
    assert exc.value.reason == "mandate_actor_token_expired"

    # Tampered signature and wrong-user key are rejected.
    tampered = issued["token"][:-1] + (
        "A" if issued["token"][-1] != "A" else "B"
    )
    with pytest.raises(auth.ActorAuthError) as exc:
        auth.resolve_actor_claims(actor_token=tampered, now=1001.0)
    assert exc.value.reason == "mandate_actor_token_invalid"
    forged = jwt.encode(
        {"aud": auth.AUDIENCE, "sub": "alice@example.com",
         "iat": 1000, "exp": 1060},
        attacker_private, algorithm="EdDSA", headers={"kid": "alice-1"},
    )
    with pytest.raises(auth.ActorAuthError) as exc:
        auth.resolve_actor_claims(actor_token=forged, now=1001.0)
    assert exc.value.reason == "mandate_actor_token_invalid"
    with pytest.raises(auth.ActorAuthError) as exc:
        auth.issue_actor_token_for_mode("carol@example.com")
    assert exc.value.reason == "mandate_actor_unavailable"
    with pytest.raises(auth.ActorAuthError) as exc:
        auth.issue_actor_token_for_mode("nobody@example.com")
    assert exc.value.reason == "mandate_actor_key_not_found"

    # Route mint + per-member use with the Ed25519 token (no admin key).
    from fastapi.testclient import TestClient

    from backend.core import database
    from backend.engine import app

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "ed25519-routes.db"))
    monkeypatch.setenv("JAMBU_ADMIN_API_KEY", "ed-admin")
    admin = {"X-Admin-Api-Key": "ed-admin"}
    with TestClient(app) as client:
        api_status = client.get("/browser/mandates/actor-auth/status")
        assert api_status.status_code == 200
        assert api_status.json()["mode"] == "ed25519"
        assert api_status.json()["configured"] is True
        minted = client.post(
            "/browser/mandates/actor-tokens", headers=admin,
            json={"email": "alice@example.com", "ttl_seconds": 60},
        )
        assert minted.status_code == 200, minted.text
        assert minted.json()["mode"] == "ed25519"
        token = minted.json()["token"]
        missing = client.post(
            "/browser/mandates/actor-tokens", headers=admin,
            json={"email": "nobody@example.com"},
        )
        assert missing.status_code == 422
        assert missing.json()["detail"]["reason"] == "mandate_actor_key_not_found"
        created = client.post(
            "/browser/mandates", headers=admin,
            json={
                "name": "Ed25519 RBAC", "origins": ["example.com"],
                "capabilities": ["navigate"], "created_by": "alice@example.com",
            },
        )
        assert created.status_code == 200
        mid = created.json()["id"]
        revoked = client.post(
            f"/browser/mandates/{mid}/revoke",
            headers={"X-Jambu-Actor-Token": token},
        )
        assert revoked.status_code == 200, revoked.text
        assert revoked.json()["status"] == "revoked"


def test_jwks_idp_actor_tokens_file_url_cache_and_route_status(
    tmp_path, monkeypatch,
):
    import json
    import time

    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
    jwk.update({"kid": "idp-1", "use": "sig", "alg": "RS256"})
    jwks_doc = {"keys": [jwk]}
    jwks_file = tmp_path / "jwks.json"
    jwks_file.write_text(json.dumps(jwks_doc), encoding="utf-8")

    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_AUTH", "jwks")
    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_JWKS_FILE", str(jwks_file))
    monkeypatch.delenv("JAMBU_MANDATE_ACTOR_JWKS_JSON", raising=False)
    monkeypatch.delenv("JAMBU_MANDATE_ACTOR_JWKS_URL", raising=False)
    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_JWKS_ISSUER", "https://idp.example.test")
    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_JWKS_AUDIENCE", auth.AUDIENCE)

    status = auth.actor_auth_status()
    assert status["mode"] == "jwks" and status["configured"] is True
    assert status["jwks_key_count"] == 1
    assert status["algorithms"] == ["RS256", "ES256", "EdDSA"]
    assert status["issuer"] == "https://idp.example.test"
    assert status["audience"] == auth.AUDIENCE

    def idp_token(*, sub="alice@example.com", iss="https://idp.example.test",
                  aud=auth.AUDIENCE, exp=1060, kid="idp-1"):
        return jwt.encode(
            {"sub": sub, "aud": aud, "iss": iss, "iat": 1000, "exp": exp,
             "jti": "idp-token-1"},
            private_key, algorithm="RS256", headers={"kid": kid},
        )

    token = idp_token()
    claims = auth.resolve_actor_claims(actor_token=token, now=1059.0)
    assert claims["actor"] == "alice@example.com"
    assert claims["exp"] == 1060 and claims["mode"] == "jwks"
    assert claims["algorithm"] == "RS256" and claims["kid"] == "idp-1"
    assert claims["issuer"] == "https://idp.example.test"
    assert claims["jti"] == "idp-token-1"

    with pytest.raises(auth.ActorAuthError) as exc:
        auth.resolve_actor_claims(actor_token=token, now=1060.0)
    assert exc.value.reason == "mandate_actor_token_expired"
    for bad in (
        idp_token(iss="https://evil-idp.example"),
        idp_token(aud="some-other-audience"),
        idp_token(kid="unknown-kid"),
        idp_token(sub="bad email"),
    ):
        with pytest.raises(auth.ActorAuthError) as exc:
            auth.resolve_actor_claims(actor_token=bad, now=1001.0)
        assert exc.value.reason == "mandate_actor_token_invalid"

    # Tokens are IdP-issued in jwks mode; local mint fails closed.
    with pytest.raises(auth.ActorAuthError) as exc:
        auth.issue_actor_token_for_mode("alice@example.com")
    assert exc.value.reason == "mandate_actor_unavailable"
    assert "IdP/JWKS" in exc.value.message

    # URL JWKS source uses cache and refreshes after expiry.
    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_JWKS_FILE", "")
    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_JWKS_JSON", "")
    url = "https://idp.example.test/.well-known/jwks.json"
    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_JWKS_URL", url)
    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_JWKS_CACHE_SECONDS", "60")
    auth._JWKS_CACHE.clear()
    calls: list[str] = []

    def fake_fetch(target):
        calls.append(target)
        return jwks_doc

    monkeypatch.setattr(auth, "_fetch_jwks_url", fake_fetch)
    resolved = auth.resolve_actor_claims(actor_token=token, now=1001.0)
    assert resolved["actor"] == "alice@example.com"
    auth.resolve_actor_claims(actor_token=token, now=1002.0)
    assert calls == [url]
    auth._JWKS_CACHE[url] = (time.time() - 1, jwks_doc)
    auth.resolve_actor_claims(actor_token=token, now=1003.0)
    assert len(calls) == 2

    # Route status in jwks mode; mint endpoint refuses (IdP-issued).
    from fastapi.testclient import TestClient

    from backend.core import database
    from backend.engine import app

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "jwks-routes.db"))
    monkeypatch.setenv("JAMBU_ADMIN_API_KEY", "jwks-admin")
    with TestClient(app) as client:
        api_status = client.get("/browser/mandates/actor-auth/status")
        assert api_status.status_code == 200
        body = api_status.json()
        assert body["mode"] == "jwks" and body["configured"] is True
        assert body["jwks_key_count"] == 1
        refused = client.post(
            "/browser/mandates/actor-tokens",
            headers={"X-Admin-Api-Key": "jwks-admin"},
            json={"email": "alice@example.com"},
        )
        assert refused.status_code == 503
        assert refused.json()["detail"]["reason"] == "mandate_actor_unavailable"


def test_persistent_ed25519_key_provisioning_and_route(tmp_path, monkeypatch):
    import json
    import stat

    keys_file = tmp_path / "shared-actor-keys.json"
    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_AUTH", "ed25519")
    monkeypatch.delenv("JAMBU_MANDATE_ACTOR_KEYS_JSON", raising=False)
    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_KEYS_FILE", str(keys_file))

    first = auth.provision_ed25519_actor_key("Alice@Example.com")
    assert first["created"] is True
    assert first["email"] == "alice@example.com"
    assert first["kid"] == "alice@example.com-ed25519"
    assert len(bytes.fromhex(first["public_key"])) == 32
    assert keys_file.is_file()
    assert stat.S_IMODE(keys_file.stat().st_mode) == 0o600
    stored = json.loads(keys_file.read_text(encoding="utf-8"))
    assert len(stored["keys"]) == 1
    assert stored["keys"][0]["email"] == "alice@example.com"
    assert len(bytes.fromhex(stored["keys"][0]["private_key"])) == 32

    # Idempotent across calls/processes reading the shared file.
    second = auth.provision_ed25519_actor_key("alice@example.com")
    assert second["created"] is False
    assert second["public_key"] == first["public_key"]
    bob = auth.provision_ed25519_actor_key(
        "bob@example.com", kid="bob-custom",
    )
    assert bob["created"] is True and bob["kid"] == "bob-custom"
    stored = json.loads(keys_file.read_text(encoding="utf-8"))
    assert {k["email"] for k in stored["keys"]} == {
        "alice@example.com", "bob@example.com",
    }
    with pytest.raises(auth.ActorAuthError) as exc:
        auth.provision_ed25519_actor_key("carol@example.com", kid="bob-custom")
    assert exc.value.reason == "mandate_actor_invalid"

    # Tokens minted against the persisted file verify immediately.
    issued = auth.issue_actor_token_for_mode("alice@example.com", ttl_seconds=60)
    claims = auth.resolve_actor_claims(actor_token=issued["token"])
    assert claims["actor"] == "alice@example.com"
    status = auth.actor_auth_status()
    assert status["key_count"] == 2 and status["mintable_count"] == 2
    assert status["keys_file"] == str(keys_file)

    # No file path configured -> fail closed for persistent provisioning.
    monkeypatch.delenv("JAMBU_MANDATE_ACTOR_KEYS_FILE", raising=False)
    monkeypatch.delenv("JAMBU_MANDATE_ACTOR_KEYS_JSON", raising=False)
    with pytest.raises(auth.ActorAuthError) as exc:
        auth.provision_ed25519_actor_key("dave@example.com")
    assert exc.value.reason == "mandate_actor_unavailable"

    # Admin-protected route provisions keys and returns no private material.
    from fastapi.testclient import TestClient

    from backend.core import database
    from backend.engine import app

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "key-prov.db"))
    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_KEYS_FILE", str(keys_file))
    monkeypatch.setenv("JAMBU_ADMIN_API_KEY", "key-admin")
    admin = {"X-Admin-Api-Key": "key-admin"}
    with TestClient(app) as client:
        denied = client.post(
            "/browser/mandates/actor-keys",
            json={"email": "dave@example.com"},
        )
        assert denied.status_code == 403
        provisioned = client.post(
            "/browser/mandates/actor-keys",
            headers=admin,
            json={"email": "Dave@Example.com"},
        )
        assert provisioned.status_code == 200, provisioned.text
        body = provisioned.json()
        assert body["created"] is True
        assert body["email"] == "dave@example.com"
        assert "private_key" not in body
        again = client.post(
            "/browser/mandates/actor-keys",
            headers=admin,
            json={"email": "dave@example.com"},
        )
        assert again.status_code == 200
        assert again.json()["created"] is False
        # Switching mode makes key provisioning fail closed with 409.
        monkeypatch.setenv("JAMBU_MANDATE_ACTOR_AUTH", "signed")
        mismatch = client.post(
            "/browser/mandates/actor-keys",
            headers=admin,
            json={"email": "eve@example.com"},
        )
        assert mismatch.status_code == 409
        assert mismatch.json()["detail"]["reason"] == "mandate_actor_mode_mismatch"


def test_persistent_jwks_cache_file_shared_between_calls(tmp_path, monkeypatch):
    import json
    import stat
    import time

    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
    jwk.update({"kid": "idp-cache-1", "use": "sig", "alg": "RS256"})
    jwks_doc = {"keys": [jwk]}
    cache_file = tmp_path / "jwks-cache.json"
    url = "https://idp.example.test/jwks.json"
    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_AUTH", "jwks")
    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_JWKS_URL", url)
    monkeypatch.delenv("JAMBU_MANDATE_ACTOR_JWKS_FILE", raising=False)
    monkeypatch.delenv("JAMBU_MANDATE_ACTOR_JWKS_JSON", raising=False)
    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_JWKS_CACHE_FILE", str(cache_file))
    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_JWKS_CACHE_SECONDS", "300")
    auth._JWKS_CACHE.clear()
    calls: list[str] = []

    def fake_fetch(target):
        calls.append(target)
        return jwks_doc

    monkeypatch.setattr(auth, "_fetch_jwks_url", fake_fetch)
    now = int(time.time())
    token = jwt.encode(
        {"sub": "alice@example.com", "aud": auth.AUDIENCE,
         "iat": now, "exp": now + 3600},
        private_key, algorithm="RS256", headers={"kid": "idp-cache-1"},
    )
    first = auth.resolve_actor_claims(actor_token=token)
    assert first["actor"] == "alice@example.com"
    assert calls == [url]
    assert cache_file.is_file()
    assert stat.S_IMODE(cache_file.stat().st_mode) == 0o600
    stored = json.loads(cache_file.read_text(encoding="utf-8"))
    assert url in stored and stored[url]["jwks"]["keys"][0]["kid"] == "idp-cache-1"
    assert stored[url]["expires_at"] > 0

    # Simulate a second process: clear in-memory cache and make network fail;
    # the persistent file cache must still verify the token.
    auth._JWKS_CACHE.clear()

    def fail_fetch(target):
        raise AssertionError(f"network fetch should not happen: {target}")

    monkeypatch.setattr(auth, "_fetch_jwks_url", fail_fetch)
    second = auth.resolve_actor_claims(actor_token=token)
    assert second["actor"] == "alice@example.com"

    # Expiring the file cache forces a refetch and rewrites the cache file.
    stored[url]["expires_at"] = 1.0
    cache_file.write_text(json.dumps(stored), encoding="utf-8")
    auth._JWKS_CACHE.clear()
    monkeypatch.setattr(auth, "_fetch_jwks_url", fake_fetch)
    third = auth.resolve_actor_claims(actor_token=token)
    assert third["actor"] == "alice@example.com"
    assert len(calls) == 2
    status = auth.actor_auth_status()
    assert status["jwks_cache_file"] == str(cache_file)
