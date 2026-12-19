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
