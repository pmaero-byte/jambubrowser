"""WebAuthn/passkey verification and built-in OAuth passkey flow tests."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import time
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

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
        "JAMBU_OAUTH_EMAIL_BACKEND", "JAMBU_OAUTH_EMAIL_LINK_BASE",
        "JAMBU_OAUTH_WEBAUTHN_CHALLENGE_TTL",
        "JAMBU_OAUTH_WEBAUTHN_REQUIRE_UV", "JAMBU_OAUTH_WEBAUTHN_RP_ID",
        "JAMBU_OAUTH_WEBAUTHN_ORIGIN", "JAMBU_OAUTH_WEBAUTHN_RP_NAME",
    ):
        monkeypatch.delenv(key, raising=False)
    db = tmp_path / "webauthn.db"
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


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _cbor_head(major: int, value: int) -> bytes:
    prefix = major << 5
    if value < 24:
        return bytes([prefix | value])
    if value < 256:
        return bytes([prefix | 24, value])
    if value < 65536:
        return bytes([prefix | 25]) + value.to_bytes(2, "big")
    if value < 2 ** 32:
        return bytes([prefix | 26]) + value.to_bytes(4, "big")
    return bytes([prefix | 27]) + value.to_bytes(8, "big")


def _cbor_encode(value) -> bytes:
    if value is None:
        return b"\xf6"
    if isinstance(value, bool):
        return b"\xf5" if value else b"\xf4"
    if isinstance(value, int):
        if value >= 0:
            return _cbor_head(0, value)
        return _cbor_head(1, -1 - value)
    if isinstance(value, (bytes, bytearray)):
        raw = bytes(value)
        return _cbor_head(2, len(raw)) + raw
    if isinstance(value, str):
        raw = value.encode("utf-8")
        return _cbor_head(3, len(raw)) + raw
    if isinstance(value, (list, tuple)):
        return _cbor_head(4, len(value)) + b"".join(
            _cbor_encode(item) for item in value
        )
    if isinstance(value, dict):
        return _cbor_head(5, len(value)) + b"".join(
            _cbor_encode(key) + _cbor_encode(item)
            for key, item in value.items()
        )
    raise TypeError(f"unsupported CBOR value: {type(value)!r}")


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


def _password_login(client, params, username, password):
    return client.post("/oauth/authorize", data={
        **params, "action": "login", "username": username,
        "password": password,
    }, follow_redirects=False)


def _register_passkey(
    client, username, password, auth, name="Laptop passkey",
):
    from backend.mcp_oauth_server import create_user

    create_user(username, password)
    verifier, params = _params()
    login = _password_login(client, params, username, password)
    assert login.status_code == 200 and "Signed in as" in login.text
    begin = client.post("/oauth/webauthn/register/begin", json={}).json()
    credential = auth.registration_credential(begin["challenge"])
    finish = client.post("/oauth/webauthn/register/finish", json={
        "credential": credential, "name": name,
    })
    return verifier, params, finish


class SoftwareAuthenticator:
    """Minimal ES256 passkey authenticator used by tests."""

    def __init__(
        self, *, origin: str = "http://testserver",
        rp_id: str = "testserver", uv: bool = True,
    ):
        self.private_key = ec.generate_private_key(ec.SECP256R1())
        self.credential_id = os.urandom(16)
        self.origin = origin
        self.rp_id = rp_id
        self.uv = uv
        self.sign_count = 0

    @property
    def credential_id_b64(self) -> str:
        return _b64url(self.credential_id)

    def _cose_key(self) -> dict:
        numbers = self.private_key.public_key().public_numbers()
        return {
            1: 2, 3: -7, -1: 1,
            -2: numbers.x.to_bytes(32, "big"),
            -3: numbers.y.to_bytes(32, "big"),
        }

    def registration_credential(
        self, challenge: str, *, fmt: str = "none",
        uv: bool | None = None, origin: str | None = None,
        rp_id: str | None = None, flags: int | None = None,
        sign_count: int = 0, bad_attestation_sig: bool = False,
    ) -> dict:
        use_uv = self.uv if uv is None else uv
        client_data = {
            "type": "webauthn.create",
            "challenge": challenge,
            "origin": origin or self.origin,
            "crossOrigin": False,
        }
        client_raw = json.dumps(
            client_data, separators=(",", ":"),
        ).encode("utf-8")
        rp_hash = hashlib.sha256(
            (rp_id or self.rp_id).encode("utf-8")
        ).digest()
        flag_byte = flags if flags is not None else (
            0x40 | 0x01 | (0x04 if use_uv else 0)
        )
        attested = (
            b"\x00" * 16
            + len(self.credential_id).to_bytes(2, "big")
            + self.credential_id
            + _cbor_encode(self._cose_key())
        )
        auth_data = (
            rp_hash + bytes([flag_byte])
            + int(sign_count).to_bytes(4, "big") + attested
        )
        if fmt == "none":
            att_stmt = {}
        elif fmt == "packed":
            signature = self.private_key.sign(
                auth_data + hashlib.sha256(client_raw).digest(),
                ec.ECDSA(hashes.SHA256()),
            )
            if bad_attestation_sig:
                signature = signature[:-1] + bytes([signature[-1] ^ 1])
            att_stmt = {"alg": -7, "sig": signature}
        else:
            att_stmt = {"custom": b"unverified-attestation"}
        attestation = _cbor_encode({
            "fmt": fmt, "attStmt": att_stmt, "authData": auth_data,
        })
        return {
            "id": self.credential_id_b64,
            "rawId": self.credential_id_b64,
            "type": "public-key",
            "response": {
                "clientDataJSON": _b64url(client_raw),
                "attestationObject": _b64url(attestation),
                "transports": ["internal", "hybrid"],
            },
            "clientExtensionResults": {},
        }

    def assertion_credential(
        self, challenge: str, *, counter: int | None = None,
        uv: bool | None = None, origin: str | None = None,
        rp_id: str | None = None, flags: int | None = None,
        key=None, credential_id_value: bytes | None = None,
        bad_signature: bool = False,
    ) -> dict:
        if counter is None:
            self.sign_count += 1
            counter = self.sign_count
        use_uv = self.uv if uv is None else uv
        client_data = {
            "type": "webauthn.get",
            "challenge": challenge,
            "origin": origin or self.origin,
            "crossOrigin": False,
        }
        client_raw = json.dumps(
            client_data, separators=(",", ":"),
        ).encode("utf-8")
        rp_hash = hashlib.sha256(
            (rp_id or self.rp_id).encode("utf-8")
        ).digest()
        flag_byte = flags if flags is not None else (
            0x01 | (0x04 if use_uv else 0)
        )
        auth_data = (
            rp_hash + bytes([flag_byte])
            + int(counter).to_bytes(4, "big")
        )
        signature = (key or self.private_key).sign(
            auth_data + hashlib.sha256(client_raw).digest(),
            ec.ECDSA(hashes.SHA256()),
        )
        if bad_signature:
            signature = signature[:-1] + bytes([signature[-1] ^ 1])
        cid_bytes = (
            self.credential_id if credential_id_value is None
            else credential_id_value
        )
        cid = _b64url(cid_bytes)
        return {
            "id": cid,
            "rawId": cid,
            "type": "public-key",
            "response": {
                "clientDataJSON": _b64url(client_raw),
                "authenticatorData": _b64url(auth_data),
                "signature": _b64url(signature),
                "userHandle": _b64url(b"alice"),
            },
            "clientExtensionResults": {},
        }


class TestWebAuthnVerification:
    def test_registration_and_assertion_unit_verification(self):
        from backend.mcp_webauthn import (
            WebAuthnError,
            cbor_decode,
            verify_authentication,
            verify_registration,
        )

        auth = SoftwareAuthenticator()
        reg = auth.registration_credential("challenge-1")
        result = verify_registration(
            reg, expected_challenge="challenge-1",
            expected_origin="http://testserver", rp_id="testserver",
        )
        assert result["credential_id"] == auth.credential_id_b64
        assert result["algorithm"] == -7 and result["sign_count"] == 0
        assert result["attestation_format"] == "none"
        assert result["attestation_verified"] is False
        assert result["user_verified"] is True
        assert result["public_key"][1] == 2
        assert result["public_key_cbor"]

        packed = auth.registration_credential("challenge-2", fmt="packed")
        packed_result = verify_registration(
            packed, expected_challenge="challenge-2",
            expected_origin="http://testserver", rp_id="testserver",
        )
        assert packed_result["attestation_format"] == "packed"
        assert packed_result["attestation_verified"] is True
        bad_packed = auth.registration_credential(
            "challenge-2", fmt="packed", bad_attestation_sig=True,
        )
        with pytest.raises(WebAuthnError, match="signature"):
            verify_registration(
                bad_packed, expected_challenge="challenge-2",
                expected_origin="http://testserver", rp_id="testserver",
            )
        other_fmt = auth.registration_credential("challenge-3", fmt="apple")
        assert verify_registration(
            other_fmt, expected_challenge="challenge-3",
            expected_origin="http://testserver", rp_id="testserver",
        )["attestation_verified"] is False

        for kwargs in (
            {"expected_challenge": "wrong"},
            {"expected_origin": "https://evil.example"},
            {"rp_id": "other.example"},
        ):
            call = {
                "expected_challenge": "challenge-1",
                "expected_origin": "http://testserver",
                "rp_id": "testserver",
            }
            call.update(kwargs)
            with pytest.raises(WebAuthnError):
                verify_registration(reg, **call)
        no_uv = auth.registration_credential("challenge-4", flags=0x41)
        with pytest.raises(WebAuthnError, match="user verification"):
            verify_registration(
                no_uv, expected_challenge="challenge-4",
                expected_origin="http://testserver", rp_id="testserver",
            )
        no_uv_result = verify_registration(
            no_uv, expected_challenge="challenge-4",
            expected_origin="http://testserver", rp_id="testserver",
            require_user_verification=False,
        )
        assert no_uv_result["user_verified"] is False
        no_up = auth.registration_credential("challenge-5", flags=0x44)
        with pytest.raises(WebAuthnError, match="user presence"):
            verify_registration(
                no_up, expected_challenge="challenge-5",
                expected_origin="http://testserver", rp_id="testserver",
                require_user_verification=False,
            )
        mismatched = json.loads(json.dumps(reg))
        other_id = _b64url(os.urandom(16))
        mismatched["id"] = mismatched["rawId"] = other_id
        with pytest.raises(WebAuthnError, match="credentialId"):
            verify_registration(
                mismatched, expected_challenge="challenge-1",
                expected_origin="http://testserver", rp_id="testserver",
            )

        assertion = auth.assertion_credential("challenge-6", counter=1)
        verified = verify_authentication(
            assertion, stored_public_key=result["public_key_cbor"],
            expected_challenge="challenge-6",
            expected_origin="http://testserver", rp_id="testserver",
            stored_sign_count=0,
        )
        assert verified["sign_count"] == 1 and verified["user_verified"] is True
        for kwargs in (
            {"expected_challenge": "wrong"},
            {"expected_origin": "https://evil.example"},
            {"rp_id": "other.example"},
            {"stored_sign_count": 2},
        ):
            call = {
                "stored_public_key": result["public_key_cbor"],
                "expected_challenge": "challenge-6",
                "expected_origin": "http://testserver",
                "rp_id": "testserver", "stored_sign_count": 0,
            }
            call.update(kwargs)
            with pytest.raises(WebAuthnError):
                verify_authentication(assertion, **call)
        wrong_key = ec.generate_private_key(ec.SECP256R1())
        bad_sig = auth.assertion_credential(
            "challenge-6", counter=1, key=wrong_key,
        )
        with pytest.raises(WebAuthnError, match="signature"):
            verify_authentication(
                bad_sig, stored_public_key=result["public_key_cbor"],
                expected_challenge="challenge-6",
                expected_origin="http://testserver", rp_id="testserver",
            )
        no_uv_assert = auth.assertion_credential(
            "challenge-7", counter=1, flags=0x01,
        )
        with pytest.raises(WebAuthnError, match="user verification"):
            verify_authentication(
                no_uv_assert, stored_public_key=result["public_key_cbor"],
                expected_challenge="challenge-7",
                expected_origin="http://testserver", rp_id="testserver",
            )
        zero_count = auth.assertion_credential("challenge-8", counter=0)
        assert verify_authentication(
            zero_count, stored_public_key=result["public_key_cbor"],
            expected_challenge="challenge-8",
            expected_origin="http://testserver", rp_id="testserver",
            stored_sign_count=0,
        )["sign_count"] == 0
        wrong_cred_id = auth.assertion_credential(
            "challenge-6", counter=1,
            credential_id_value=os.urandom(16),
        )
        assert wrong_cred_id["id"] != assertion["id"]
        from backend.mcp_webauthn import b64url_decode

        for malformed_value in ("!!!", "a", "abcd$"):
            with pytest.raises(WebAuthnError):
                b64url_decode(malformed_value)

        assert cbor_decode(_cbor_encode({"a": [1, -2, b"x", True]})) == {
            "a": [1, -2, b"x", True],
        }
        for malformed in (b"\xff", b"\x01\x02", b"\x18"):
            with pytest.raises(WebAuthnError):
                cbor_decode(malformed)


class TestPasskeyOAuthFlow:
    def test_register_login_consent_token_and_pages(self, client, oauth_env):
        from backend.mcp_oauth_server import (
            create_user,
            passkey_credential_count,
        )

        create_user("alice", "alice-password-1")
        verifier, params = _params()
        login = _password_login(
            client, params, "alice", "alice-password-1",
        )
        assert login.status_code == 200 and "Signed in as" in login.text
        assert "jambu_oauth_session=" in login.headers.get("set-cookie", "")

        page = client.get("/oauth/passkeys")
        assert page.status_code == 200
        assert "Passkeys for alice" in page.text
        assert "No passkeys registered yet" in page.text
        assert "/oauth/webauthn/register/begin" in page.text
        assert "navigator.credentials.create" in page.text

        begin = client.post("/oauth/webauthn/register/begin", json={})
        assert begin.status_code == 200, begin.text
        options = begin.json()
        assert options["rp"]["id"] == "testserver"
        assert options["rp"]["name"] == "Jambubrowser"
        assert options["user"]["name"] == "alice"
        assert options["user"]["id"] == _b64url(b"alice")
        assert {"type": "public-key", "alg": -7} in options["pubKeyCredParams"]
        assert options["authenticatorSelection"]["userVerification"] == "required"
        assert options["excludeCredentials"] == []
        with sqlite3.connect(oauth_env) as conn:
            row = conn.execute(
                "SELECT challenge_hash, username, purpose "
                "FROM oauth_webauthn_challenges"
            ).fetchone()
        assert row[1] == "alice" and row[2] == "register"
        assert options["challenge"] not in row[0]

        auth = SoftwareAuthenticator()
        credential = auth.registration_credential(options["challenge"])
        finish = client.post("/oauth/webauthn/register/finish", json={
            "credential": credential, "name": "Laptop passkey",
        })
        assert finish.status_code == 200, finish.text
        record = finish.json()
        assert record["verified"] is True
        assert record["credential_id"] == auth.credential_id_b64
        assert record["name"] == "Laptop passkey"
        assert record["attestation_format"] == "none"
        assert passkey_credential_count() == 1
        assert passkey_credential_count("alice") == 1
        with sqlite3.connect(oauth_env) as conn:
            stored_pk = conn.execute(
                "SELECT public_key FROM oauth_webauthn_credentials "
                "WHERE credential_id = ?",
                (auth.credential_id_b64,),
            ).fetchone()[0]
        assert stored_pk and credential["rawId"] not in stored_pk

        listed = client.get("/oauth/webauthn/credentials").json()
        assert listed["username"] == "alice"
        assert len(listed["credentials"]) == 1
        assert listed["credentials"][0]["credential_id"] == auth.credential_id_b64
        assert "public_key" not in listed["credentials"][0]
        page2 = client.get("/oauth/passkeys").text
        assert "Laptop passkey" in page2

        begin2 = client.post("/oauth/webauthn/register/begin", json={}).json()
        assert begin2["excludeCredentials"][0]["id"] == auth.credential_id_b64
        duplicate = client.post("/oauth/webauthn/register/finish", json={
            "credential": auth.registration_credential(begin2["challenge"]),
            "name": "Duplicate",
        })
        assert duplicate.status_code == 409
        assert duplicate.json()["error"] == "credential_exists"

    def test_passkey_login_oauth_flow_and_pages(self, client, oauth_env):
        from backend.mcp_oauth import validate_jwt_access_token
        from backend.mcp_oauth_server import passkey_credential_count

        auth = SoftwareAuthenticator()
        verifier, params, finish = _register_passkey(
            client, "alice", "alice-password-1", auth,
        )
        assert finish.status_code == 200
        assert passkey_credential_count() == 1

        # Passwordless login: clear session, begin + finish with assertion.
        client.cookies.clear()
        login_begin = client.post("/oauth/webauthn/login/begin", json={
            "username": "alice", **params,
        })
        assert login_begin.status_code == 200, login_begin.text
        login_options = login_begin.json()
        assert login_options["rpId"] == "testserver"
        assert login_options["userVerification"] == "required"
        assert [c["id"] for c in login_options["allowCredentials"]] == [
            auth.credential_id_b64,
        ]
        assertion = auth.assertion_credential(
            login_options["challenge"], counter=1,
        )
        login_finish = client.post(
            "/oauth/webauthn/login/finish", json={"credential": assertion},
        )
        assert login_finish.status_code == 200, login_finish.text
        login_body = login_finish.json()
        assert login_body["verified"] is True
        assert login_body["username"] == "alice"
        assert login_body["sign_count"] == 1 and login_body["user_verified"] is True
        assert login_body["redirect"].startswith("/oauth/authorize?")
        assert "jambu_oauth_session=" in login_finish.headers.get("set-cookie", "")
        resumed = parse_qs(urlsplit(login_body["redirect"]).query)
        assert resumed["client_id"] == ["local-agent"]
        assert resumed["state"] == ["state-1"]
        with sqlite3.connect(oauth_env) as conn:
            row = conn.execute(
                "SELECT sign_count, last_used_at FROM oauth_webauthn_credentials "
                "WHERE credential_id = ?",
                (auth.credential_id_b64,),
            ).fetchone()
        assert row[0] == 1 and row[1] is not None

        consent = client.get(login_body["redirect"])
        assert consent.status_code == 200
        assert "Signed in as" in consent.text and "alice" in consent.text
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
        meta = {
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientCapabilities": {},
        }
        mcp = client.post("/mcp/", json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/list",
            "params": {"_meta": meta},
        }, headers={
            "Authorization": f"Bearer {token_res.json()['access_token']}",
            "MCP-Protocol-Version": "2026-07-28",
            "Mcp-Method": "tools/list",
        })
        assert mcp.status_code == 200

        # Login page now offers passkey sign-in with auth params preserved.
        client.cookies.clear()
        form = client.get("/oauth/authorize", params=params)
        assert form.status_code == 200 and 'id="passkey-link"' in form.text
        assert "/oauth/passkey?" in form.text
        passkey_page = client.get("/oauth/passkey", params=params)
        assert passkey_page.status_code == 200
        assert "Sign in with a passkey" in passkey_page.text
        assert "/oauth/webauthn/login/begin" in passkey_page.text
        assert "navigator.credentials.get" in passkey_page.text

        # A second login with incremented counter also works.
        begin_again = client.post("/oauth/webauthn/login/begin", json={
            "username": "alice",
        }).json()
        second = auth.assertion_credential(
            begin_again["challenge"], counter=2,
        )
        second_finish = client.post(
            "/oauth/webauthn/login/finish", json={"credential": second},
        )
        assert second_finish.status_code == 200
        assert second_finish.json()["sign_count"] == 2
        assert second_finish.json()["redirect"] is None

    def test_registration_requires_session_and_enrollment_errors(
        self, client, monkeypatch,
    ):
        from backend.mcp_oauth_server import (
            create_user,
            provision_oidc_user,
            remove_passkey_credential,
        )

        assert client.post("/oauth/webauthn/register/begin", json={}).status_code == 401
        assert client.post(
            "/oauth/webauthn/register/finish", json={"credential": {}},
        ).status_code == 401
        assert client.get("/oauth/webauthn/credentials").status_code == 401
        assert client.get("/oauth/passkeys").status_code == 401
        assert client.delete("/oauth/webauthn/credentials/nope").status_code == 401

        create_user("alice", "alice-password-1")
        _, params = _params()
        assert _password_login(
            client, params, "alice", "alice-password-1",
        ).status_code == 200

        # Missing user-verification flag fails registration and consumes challenge.
        begin = client.post("/oauth/webauthn/register/begin", json={}).json()
        no_uv = SoftwareAuthenticator(uv=False).registration_credential(
            begin["challenge"],
        )
        bad = client.post(
            "/oauth/webauthn/register/finish", json={"credential": no_uv},
        )
        assert bad.status_code == 400
        assert "user verification" in bad.json()["error_description"]
        replay = client.post("/oauth/webauthn/register/finish", json={
            "credential": SoftwareAuthenticator().registration_credential(
                begin["challenge"],
            ),
        })
        assert replay.status_code == 400

        # Tampered attestation / expired challenge fail with clean errors.
        client.post("/oauth/webauthn/register/begin", json={}).json()
        broken = {
            "id": _b64url(os.urandom(16)),
            "rawId": _b64url(os.urandom(16)),
            "type": "public-key",
            "response": {
                "clientDataJSON": _b64url(b"not-json"),
                "attestationObject": _b64url(b"bad"),
            },
        }
        assert client.post(
            "/oauth/webauthn/register/finish", json={"credential": broken},
        ).status_code == 400
        assert remove_passkey_credential("alice", "missing") is False

        provision_oidc_user("https://idp.example", {
            "sub": "sso-1", "preferred_username": "federated",
        })
        from backend.mcp_oauth_server import begin_passkey_registration

        with pytest.raises(ValueError, match="OIDC provider"):
            begin_passkey_registration("federated", rp_id="testserver")

    def test_passkey_lockout_replay_disable_and_cli_admin(
        self, client, monkeypatch, oauth_env,
    ):
        from backend.mcp_oauth_server import (
            auth_server_status,
            create_user,
            login_lockout_remaining,
            unlock_user,
        )

        create_user("alice", "alice-password-1")
        monkeypatch.setenv("JAMBU_OAUTH_LOGIN_MAX_ATTEMPTS", "2")
        _, params = _params()
        assert _password_login(
            client, params, "alice", "alice-password-1",
        ).status_code == 200
        register_begin = client.post(
            "/oauth/webauthn/register/begin", json={},
        ).json()
        auth = SoftwareAuthenticator()
        reg = client.post("/oauth/webauthn/register/finish", json={
            "credential": auth.registration_credential(
                register_begin["challenge"],
            ),
            "name": "Key One",
        })
        assert reg.status_code == 200
        assert auth_server_status()["passkey_credentials"] == 1
        client.cookies.clear()

        # Unknown username is non-enumerating at begin, fails at finish.
        unknown = client.post("/oauth/webauthn/login/begin", json={
            "username": "nobody",
        }).json()
        assert unknown["allowCredentials"] == []
        unknown_finish = client.post("/oauth/webauthn/login/finish", json={
            "credential": auth.assertion_credential(
                unknown["challenge"], counter=1,
            ),
        })
        assert unknown_finish.status_code == 401
        assert "jambu_oauth_session=" not in unknown_finish.headers.get(
            "set-cookie", "",
        )

        # Challenge expiry.
        expired_begin = client.post("/oauth/webauthn/login/begin", json={
            "username": "alice",
        }).json()
        with sqlite3.connect(oauth_env) as conn:
            conn.execute(
                "UPDATE oauth_webauthn_challenges SET expires_at = ?",
                (time.time() - 1,),
            )
        expired = client.post("/oauth/webauthn/login/finish", json={
            "credential": auth.assertion_credential(
                expired_begin["challenge"], counter=1,
            ),
        })
        assert expired.status_code == 401 and "challenge" in expired.json()[
            "error_description"
        ]

        # Wrong origin consumes challenge and records a failed login.
        wrong_begin = client.post("/oauth/webauthn/login/begin", json={
            "username": "alice",
        }).json()
        wrong = client.post("/oauth/webauthn/login/finish", json={
            "credential": auth.assertion_credential(
                wrong_begin["challenge"], counter=1,
                origin="https://evil.example",
            ),
        })
        assert wrong.status_code == 401
        assert login_lockout_remaining("alice") == 0
        with sqlite3.connect(oauth_env) as conn:
            assert conn.execute(
                "SELECT failed_count FROM oauth_login_throttle "
                "WHERE username = 'alice'"
            ).fetchone()[0] == 1

        # Second failure reaches the per-account lockout threshold.
        second_begin = client.post("/oauth/webauthn/login/begin", json={
            "username": "alice",
        }).json()
        bad_key = ec.generate_private_key(ec.SECP256R1())
        second = client.post("/oauth/webauthn/login/finish", json={
            "credential": auth.assertion_credential(
                second_begin["challenge"], counter=1, key=bad_key,
            ),
        })
        assert second.status_code == 401
        assert "Too many failed attempts" in second.json()["error_description"]
        assert login_lockout_remaining("alice") > 0

        # Valid passkey is rejected while locked, then works after unlock.
        locked_begin = client.post("/oauth/webauthn/login/begin", json={
            "username": "alice", **params,
        }).json()
        locked_finish = client.post("/oauth/webauthn/login/finish", json={
            "credential": auth.assertion_credential(
                locked_begin["challenge"], counter=1,
            ),
        })
        assert locked_finish.status_code == 401
        assert "Too many failed attempts" in locked_finish.json()[
            "error_description"
        ]
        assert unlock_user("alice") is True
        ok_begin = client.post("/oauth/webauthn/login/begin", json={
            "username": "alice", **params,
        }).json()
        ok_ass = auth.assertion_credential(ok_begin["challenge"], counter=1)
        ok = client.post(
            "/oauth/webauthn/login/finish", json={"credential": ok_ass},
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["verified"] is True
        assert ok.json()["redirect"].startswith("/oauth/authorize?")
        # Replaying the consumed assertion challenge is rejected.
        replay = client.post(
            "/oauth/webauthn/login/finish", json={"credential": ok_ass},
        )
        assert replay.status_code == 401

    def test_passkey_disable_delete_cli_and_status(
        self, client, oauth_env,
    ):
        from backend.mcp_oauth_server import (
            auth_server_status,
            disable_user,
            passkey_credential_count,
        )

        auth = SoftwareAuthenticator()
        _, params, registered = _register_passkey(
            client, "alice", "alice-password-1", auth, name="Key One",
        )
        assert registered.status_code == 200
        cid = registered.json()["credential_id"]
        assert auth_server_status()["passkey_credentials"] == 1

        # Disabled user cannot perform passkey authentication.
        assert disable_user("alice") is True
        disabled_begin = client.post("/oauth/webauthn/login/begin", json={
            "username": "alice",
        }).json()
        assert disabled_begin["allowCredentials"] == []
        disabled_finish = client.post(
            "/oauth/webauthn/login/finish",
            json={
                "credential": auth.assertion_credential(
                    disabled_begin["challenge"], counter=1,
                ),
            },
        )
        assert disabled_finish.status_code == 401
        disable_user("alice", False)

        # CLI list/remove and DELETE endpoint (password session still active).
        env = {**os.environ, "JAMBU_OAUTH_DB": str(oauth_env)}
        base = [sys.executable, "-m", "backend.mcp_oauth_server"]
        listed = subprocess.run(
            [*base, "user", "passkey", "list", "--username", "alice"],
            capture_output=True, text=True, timeout=30, env=env,
        )
        assert listed.returncode == 0, listed.stderr
        parsed = json.loads(listed.stdout)
        assert parsed["credentials"][0]["credential_id"] == cid
        assert "public_key" not in listed.stdout
        deleted = client.delete(f"/oauth/webauthn/credentials/{cid}")
        assert deleted.status_code == 200
        assert deleted.json()["removed"] is True
        assert client.delete(
            f"/oauth/webauthn/credentials/{cid}",
        ).status_code == 404
        assert passkey_credential_count() == 0
        assert auth_server_status()["passkey_credentials"] == 0
        missing_remove = subprocess.run(
            [*base, "user", "passkey", "remove", "--username", "alice",
             f"--credential-id={cid}"],
            capture_output=True, text=True, timeout=30, env=env,
        )
        assert missing_remove.returncode == 0
        assert json.loads(missing_remove.stdout)["removed"] is False
