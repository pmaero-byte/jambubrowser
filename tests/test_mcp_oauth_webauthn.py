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
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509 import ocsp
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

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
        "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_POLICY",
        "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_ROOTS_FILE",
        "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_FORMATS",
        "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_AAGUIDS",
        "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_REVOCATION_POLICY",
        "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_CRLS_FILE",
        "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_OCSP_FILE",
        "JAMBU_OAUTH_WEBAUTHN_MDS_POLICY",
        "JAMBU_OAUTH_WEBAUTHN_MDS_URL",
        "JAMBU_OAUTH_WEBAUTHN_MDS_TOC_FILE",
        "JAMBU_OAUTH_WEBAUTHN_MDS_STATEMENTS_DIR",
        "JAMBU_OAUTH_WEBAUTHN_MDS_ROOTS_FILE",
        "JAMBU_OAUTH_WEBAUTHN_MDS_CACHE_FILE",
        "JAMBU_OAUTH_WEBAUTHN_MDS_TIMEOUT",
        "JAMBU_OAUTH_WEBAUTHN_MDS_ALLOWED_AAGUIDS",
        "JAMBU_OAUTH_WEBAUTHN_MDS_ALLOWED_ATTESTATION_TYPES",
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


def _make_cert(
    common_name: str, *, issuer_key=None, issuer_name=None,
    is_ca: bool = False, not_before: datetime | None = None,
    not_after: datetime | None = None, key=None,
    path_length: int | None = None, key_cert_sign: bool | None = None,
    serial_number: int | None = None, ocsp_signing: bool = False,
):
    private_key = key or ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    now = datetime.now(timezone.utc)
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer_name or subject)
        .public_key(private_key.public_key())
        .serial_number(
            serial_number if serial_number is not None
            else x509.random_serial_number()
        )
        .not_valid_before(not_before or (now - timedelta(minutes=5)))
        .not_valid_after(not_after or (now + timedelta(days=30)))
        .add_extension(
            x509.BasicConstraints(ca=is_ca, path_length=path_length),
            critical=True,
        )
    )
    if key_cert_sign is not None:
        builder = builder.add_extension(
            x509.KeyUsage(
                digital_signature=False, content_commitment=False,
                key_encipherment=False, data_encipherment=False,
                key_agreement=False, key_cert_sign=key_cert_sign,
                crl_sign=False, encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
    if ocsp_signing:
        builder = builder.add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.OCSP_SIGNING]),
            critical=False,
        )
    cert = builder.sign(issuer_key or private_key, hashes.SHA256())
    return (
        private_key, cert,
        cert.public_bytes(serialization.Encoding.DER),
        cert.public_bytes(serialization.Encoding.PEM),
    )


def _make_crl(
    issuer_key, issuer_cert, *, revoked_serials=(), last_update=None,
    next_update=None, signer_key=None, issuer_name=None,
):
    now = datetime.now(timezone.utc)
    builder = (
        x509.CertificateRevocationListBuilder()
        .issuer_name(issuer_name or issuer_cert.subject)
        .last_update(last_update or (now - timedelta(minutes=5)))
        .next_update(next_update or (now + timedelta(days=1)))
    )
    for serial in revoked_serials:
        revoked = (
            x509.RevokedCertificateBuilder()
            .serial_number(serial)
            .revocation_date(now)
            .build()
        )
        builder = builder.add_revoked_certificate(revoked)
    crl = builder.sign(signer_key or issuer_key, hashes.SHA256())
    return (
        crl,
        crl.public_bytes(serialization.Encoding.DER),
        crl.public_bytes(serialization.Encoding.PEM),
    )


def _make_ocsp_response(
    cert, issuer, *, status=ocsp.OCSPCertStatus.GOOD,
    hash_algorithm=None, this_update=None, next_update=None,
    revocation_time=None, revocation_reason=None,
    signer_key=None, responder_encoding=ocsp.OCSPResponderEncoding.NAME,
    responder_cert=None, include_certs=None, sign_hash_algorithm=None,
):
    now = datetime.now(timezone.utc)
    builder = ocsp.OCSPResponseBuilder().add_response(
        cert=cert, issuer=issuer, algorithm=hash_algorithm or hashes.SHA1(),
        cert_status=status,
        this_update=(
            this_update if this_update is not None
            else now - timedelta(minutes=5)
        ),
        next_update=(
            next_update if next_update is not None
            else now + timedelta(days=1)
        ),
        revocation_time=revocation_time,
        revocation_reason=revocation_reason,
    )
    builder = builder.responder_id(
        responder_encoding, responder_cert or issuer,
    )
    if include_certs:
        builder = builder.certificates(list(include_certs))
    response = builder.sign(
        signer_key, sign_hash_algorithm or hashes.SHA256(),
    )
    der = response.public_bytes(serialization.Encoding.DER)
    pem = (
        b"-----BEGIN OCSP RESPONSE-----\n"
        + base64.encodebytes(der)
        + b"-----END OCSP RESPONSE-----\n"
    )
    return response, der, pem


class SoftwareAuthenticator:
    """Minimal ES256 passkey authenticator used by tests."""

    def __init__(
        self, *, origin: str = "http://testserver",
        rp_id: str = "testserver", uv: bool = True,
        aaguid: bytes | None = None,
    ):
        self.private_key = ec.generate_private_key(ec.SECP256R1())
        self.credential_id = os.urandom(16)
        self.origin = origin
        self.rp_id = rp_id
        self.uv = uv
        self.sign_count = 0
        self.aaguid = aaguid if aaguid is not None else b"\x00" * 16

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
        attestation_key=None, x5c_chain: list[bytes] | None = None,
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
            self.aaguid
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
            signing_key = attestation_key or self.private_key
            signature = signing_key.sign(
                auth_data + hashlib.sha256(client_raw).digest(),
                ec.ECDSA(hashes.SHA256()),
            )
            if bad_attestation_sig:
                signature = signature[:-1] + bytes([signature[-1] ^ 1])
            att_stmt = {"alg": -7, "sig": signature}
            if x5c_chain:
                att_stmt["x5c"] = list(x5c_chain)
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
        user_handle: bytes | None = b"alice",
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
                "userHandle": _b64url(user_handle) if user_handle is not None else None,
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


    def test_assertion_user_handle_binding(self):
        from backend.mcp_webauthn import (
            WebAuthnError,
            verify_authentication,
            verify_registration,
        )

        auth = SoftwareAuthenticator()
        reg = auth.registration_credential("ch-uh")
        result = verify_registration(
            reg, expected_challenge="ch-uh",
            expected_origin="http://testserver", rp_id="testserver",
        )
        assertion = auth.assertion_credential(
            "ch-uh", counter=1, user_handle=b"alice",
        )
        verified = verify_authentication(
            assertion, stored_public_key=result["public_key_cbor"],
            expected_challenge="ch-uh", expected_origin="http://testserver",
            rp_id="testserver", expected_user_handle=_b64url(b"alice"),
            require_user_handle=True,
        )
        assert verified["sign_count"] == 1
        with pytest.raises(WebAuthnError, match="userHandle mismatch"):
            verify_authentication(
                auth.assertion_credential(
                    "ch-uh", counter=1, user_handle=b"bob",
                ),
                stored_public_key=result["public_key_cbor"],
                expected_challenge="ch-uh",
                expected_origin="http://testserver", rp_id="testserver",
                expected_user_handle=_b64url(b"alice"),
                require_user_handle=True,
            )
        with pytest.raises(WebAuthnError, match="userHandle is required"):
            verify_authentication(
                auth.assertion_credential(
                    "ch-uh", counter=1, user_handle=None,
                ),
                stored_public_key=result["public_key_cbor"],
                expected_challenge="ch-uh",
                expected_origin="http://testserver", rp_id="testserver",
                expected_user_handle=_b64url(b"alice"),
                require_user_handle=True,
            )

    def test_attestation_trust_chain_policy_and_allowlists(self):
        from backend.mcp_webauthn import (
            WebAuthnError,
            parse_pem_certificates,
            verify_registration,
        )

        root_key, root_cert, root_der, root_pem = _make_cert(
            "Test Root", is_ca=True,
        )
        _, _, other_der, _ = _make_cert("Other Root", is_ca=True)
        inter_key, inter_cert, inter_der, _ = _make_cert(
            "Intermediate", issuer_key=root_key,
            issuer_name=root_cert.subject, is_ca=True,
        )
        leaf_key, _leaf_cert, leaf_der, _ = _make_cert(
            "Leaf", issuer_key=inter_key, issuer_name=inter_cert.subject,
        )
        assert parse_pem_certificates(root_pem) == [root_der]
        assert parse_pem_certificates(b"no certs") == []
        with pytest.raises(WebAuthnError, match="invalid PEM"):
            parse_pem_certificates(
                b"-----BEGIN CERTIFICATE-----\nnotbase64\n"
                b"-----END CERTIFICATE-----"
            )
        auth = SoftwareAuthenticator()
        cred = auth.registration_credential(
            "c-trust", fmt="packed", x5c_chain=[leaf_der, inter_der],
            attestation_key=leaf_key,
        )
        base = {
            "expected_challenge": "c-trust",
            "expected_origin": "http://testserver", "rp_id": "testserver",
        }
        checked = verify_registration(
            cred, attestation_policy="if-present",
            attestation_roots=[root_pem], **base,
        )
        assert checked["attestation_verified"] is True
        assert checked["attestation_chain_trusted"] is True
        assert checked["attestation_policy"] == "if-present"
        required = verify_registration(
            cred, attestation_policy="required",
            attestation_roots=[root_der], **base,
        )
        assert required["attestation_chain_trusted"] is True
        with pytest.raises(WebAuthnError, match="not trusted"):
            verify_registration(
                cred, attestation_policy="if-present",
                attestation_roots=[other_der], **base,
            )
        with pytest.raises(WebAuthnError, match="no trusted attestation roots"):
            verify_registration(
                cred, attestation_policy="if-present",
                attestation_roots=[], **base,
            )
        with pytest.raises(WebAuthnError, match="not trusted"):
            verify_registration(
                cred, attestation_policy="required",
                attestation_roots=[other_der], **base,
            )
        with pytest.raises(WebAuthnError, match="invalid attestation policy"):
            verify_registration(cred, attestation_policy="bogus", **base)

        none_cred = auth.registration_credential("c-none", fmt="none")
        with pytest.raises(WebAuthnError, match="trusted attestation required"):
            verify_registration(
                none_cred, attestation_policy="required",
                attestation_roots=[root_der],
                expected_challenge="c-none",
                expected_origin="http://testserver", rp_id="testserver",
            )
        none_ok = verify_registration(
            none_cred, attestation_policy="if-present",
            attestation_roots=[root_der],
            expected_challenge="c-none",
            expected_origin="http://testserver", rp_id="testserver",
        )
        assert none_ok["attestation_chain_trusted"] is False
        self_packed = auth.registration_credential("c-self", fmt="packed")
        with pytest.raises(WebAuthnError, match="self-attestation"):
            verify_registration(
                self_packed, attestation_policy="required",
                attestation_roots=[root_der],
                expected_challenge="c-self",
                expected_origin="http://testserver", rp_id="testserver",
            )
        assert verify_registration(
            self_packed, attestation_policy="if-present",
            attestation_roots=[root_der],
            expected_challenge="c-self",
            expected_origin="http://testserver", rp_id="testserver",
        )["attestation_chain_trusted"] is False
        other_fmt = auth.registration_credential("c-apple", fmt="apple")
        with pytest.raises(
            WebAuthnError, match="not supported for trust",
        ):
            verify_registration(
                other_fmt, attestation_policy="required",
                attestation_roots=[root_der],
                expected_challenge="c-apple",
                expected_origin="http://testserver", rp_id="testserver",
            )

        now = datetime.now(timezone.utc)
        expired_key, _, expired_der, _ = _make_cert(
            "Expired Leaf", issuer_key=inter_key,
            issuer_name=inter_cert.subject,
            not_before=now - timedelta(days=3),
            not_after=now - timedelta(days=1),
        )
        expired = auth.registration_credential(
            "c-exp", fmt="packed", x5c_chain=[expired_der, inter_der],
            attestation_key=expired_key,
        )
        with pytest.raises(WebAuthnError, match="expired"):
            verify_registration(
                expired, attestation_policy="if-present",
                attestation_roots=[root_der],
                expected_challenge="c-exp",
                expected_origin="http://testserver", rp_id="testserver",
            )
        missing_chain = auth.registration_credential(
            "c-missing", fmt="packed", x5c_chain=[leaf_der],
            attestation_key=leaf_key,
        )
        with pytest.raises(WebAuthnError, match="not trusted"):
            verify_registration(
                missing_chain, attestation_policy="if-present",
                attestation_roots=[root_der],
                expected_challenge="c-missing",
                expected_origin="http://testserver", rp_id="testserver",
            )
        assert verify_registration(
            missing_chain, attestation_policy="if-present",
            attestation_roots=[inter_der],
            expected_challenge="c-missing",
            expected_origin="http://testserver", rp_id="testserver",
        )["attestation_chain_trusted"] is True

        aaguid = bytes(range(16))
        aaguid_auth = SoftwareAuthenticator(aaguid=aaguid)
        aaguid_cred = aaguid_auth.registration_credential("c-aaguid")
        aaguid_base = {
            "expected_challenge": "c-aaguid",
            "expected_origin": "http://testserver", "rp_id": "testserver",
        }
        checked_aaguid = verify_registration(
            aaguid_cred, allowed_aaguids=[aaguid.hex()], **aaguid_base,
        )
        assert checked_aaguid["aaguid"] == aaguid.hex()
        with pytest.raises(WebAuthnError, match="AAGUID not allowed"):
            verify_registration(
                aaguid_cred, allowed_aaguids=["ff" * 16], **aaguid_base,
            )
        with pytest.raises(WebAuthnError, match="format not allowed"):
            verify_registration(
                aaguid_cred, allowed_formats=["packed"], **aaguid_base,
            )
        assert verify_registration(
            aaguid_cred, allowed_formats=["none"], **aaguid_base,
        )["attestation_format"] == "none"

        # CA basic constraints, keyCertSign, path length and issuer names.
        non_ca_key, non_ca_cert, non_ca_der, _ = _make_cert(
            "Non-CA", issuer_key=root_key, issuer_name=root_cert.subject,
            is_ca=False,
        )
        non_ca_leaf_key, _, non_ca_leaf_der, _ = _make_cert(
            "NonCA Leaf", issuer_key=non_ca_key,
            issuer_name=non_ca_cert.subject,
        )
        non_ca_cred = auth.registration_credential(
            "c-nonca", fmt="packed", x5c_chain=[non_ca_leaf_der, non_ca_der],
            attestation_key=non_ca_leaf_key,
        )
        with pytest.raises(WebAuthnError, match="not a CA"):
            verify_registration(
                non_ca_cred, attestation_policy="if-present",
                attestation_roots=[root_der],
                expected_challenge="c-nonca",
                expected_origin="http://testserver", rp_id="testserver",
            )
        mid_key, mid_cert, mid_der, _ = _make_cert(
            "Pathlen0", issuer_key=root_key, issuer_name=root_cert.subject,
            is_ca=True, path_length=0,
        )
        sub_key, sub_cert, sub_der, _ = _make_cert(
            "Sub CA", issuer_key=mid_key, issuer_name=mid_cert.subject,
            is_ca=True,
        )
        pl_leaf_key, _, pl_leaf_der, _ = _make_cert(
            "Path Leaf", issuer_key=sub_key, issuer_name=sub_cert.subject,
        )
        pl_cred = auth.registration_credential(
            "c-pathlen", fmt="packed",
            x5c_chain=[pl_leaf_der, sub_der, mid_der],
            attestation_key=pl_leaf_key,
        )
        with pytest.raises(WebAuthnError, match="path length"):
            verify_registration(
                pl_cred, attestation_policy="if-present",
                attestation_roots=[root_der],
                expected_challenge="c-pathlen",
                expected_origin="http://testserver", rp_id="testserver",
            )
        noks_key, noks_cert, noks_der, _ = _make_cert(
            "No KeyCertSign", issuer_key=root_key,
            issuer_name=root_cert.subject, is_ca=True, key_cert_sign=False,
        )
        noks_leaf_key, _, noks_leaf_der, _ = _make_cert(
            "NoKS Leaf", issuer_key=noks_key, issuer_name=noks_cert.subject,
        )
        noks_cred = auth.registration_credential(
            "c-noks", fmt="packed", x5c_chain=[noks_leaf_der, noks_der],
            attestation_key=noks_leaf_key,
        )
        with pytest.raises(WebAuthnError, match="keyCertSign"):
            verify_registration(
                noks_cred, attestation_policy="if-present",
                attestation_roots=[root_der],
                expected_challenge="c-noks",
                expected_origin="http://testserver", rp_id="testserver",
            )
        wrong_issuer_key, _, wrong_issuer_der, _ = _make_cert(
            "Wrong Issuer", issuer_key=inter_key,
            issuer_name=root_cert.subject,
        )
        wrong_issuer = auth.registration_credential(
            "c-issuer", fmt="packed",
            x5c_chain=[wrong_issuer_der, inter_der],
            attestation_key=wrong_issuer_key,
        )
        with pytest.raises(WebAuthnError, match="issuer/subject"):
            verify_registration(
                wrong_issuer, attestation_policy="if-present",
                attestation_roots=[root_der],
                expected_challenge="c-issuer",
                expected_origin="http://testserver", rp_id="testserver",
            )

    def test_attestation_crl_revocation_policy(self):
        from backend.mcp_webauthn import (
            WebAuthnError,
            parse_crls,
            verify_registration,
        )

        root_key, root_cert, root_der, root_pem = _make_cert(
            "Root CA", is_ca=True,
        )
        inter_key, inter_cert, inter_der, inter_pem = _make_cert(
            "Inter CA", issuer_key=root_key,
            issuer_name=root_cert.subject, is_ca=True,
        )
        leaf_key, leaf_cert, leaf_der, leaf_pem = _make_cert(
            "Leaf", issuer_key=inter_key, issuer_name=inter_cert.subject,
        )
        root_crl, root_crl_der, root_crl_pem = _make_crl(root_key, root_cert)
        inter_crl, inter_crl_der, inter_crl_pem = _make_crl(
            inter_key, inter_cert,
        )
        assert parse_crls(root_crl_pem + inter_crl_pem) == [
            root_crl_der, inter_crl_der,
        ]
        assert parse_crls(inter_crl_der) == [inter_crl_der]
        assert parse_crls(b"") == []
        with pytest.raises(WebAuthnError, match="invalid PEM"):
            parse_crls(
                b"-----BEGIN X509 CRL-----\nbad\n-----END X509 CRL-----"
            )
        with pytest.raises(WebAuthnError, match="invalid DER"):
            parse_crls(b"not-a-crl")

        auth = SoftwareAuthenticator()
        cred = auth.registration_credential(
            "c-rev", fmt="packed", x5c_chain=[leaf_der, inter_der],
            attestation_key=leaf_key,
        )
        base = {
            "expected_challenge": "c-rev",
            "expected_origin": "http://testserver", "rp_id": "testserver",
        }
        both_pem = root_crl_pem + inter_crl_pem
        result = verify_registration(
            cred, attestation_policy="required",
            attestation_roots=[root_pem], attestation_crls=[both_pem],
            revocation_policy="required", **base,
        )
        assert result["attestation_chain_trusted"] is True
        assert result["attestation_revocation_policy"] == "required"
        assert result["attestation_revocation_checked"] is True

        # Revoked leaf or intermediate certificates are rejected even when
        # CRL coverage is optional or the CRL is stale.
        revoked_leaf = _make_crl(
            inter_key, inter_cert, revoked_serials=[leaf_cert.serial_number],
        )[2]
        with pytest.raises(WebAuthnError, match="revoked"):
            verify_registration(
                cred, attestation_policy="required",
                attestation_roots=[root_der],
                attestation_crls=[root_crl_der, revoked_leaf],
                revocation_policy="required", **base,
            )
        revoked_inter = _make_crl(
            root_key, root_cert, revoked_serials=[inter_cert.serial_number],
        )[2]
        with pytest.raises(WebAuthnError, match="revoked"):
            verify_registration(
                cred, attestation_policy="if-present",
                attestation_roots=[root_der],
                attestation_crls=[revoked_inter + inter_crl_pem],
                revocation_policy="if-present", **base,
            )
        now = datetime.now(timezone.utc)
        stale_revoking = _make_crl(
            inter_key, inter_cert, revoked_serials=[leaf_cert.serial_number],
            last_update=now - timedelta(days=3),
            next_update=now - timedelta(days=1),
        )[2]
        with pytest.raises(WebAuthnError, match="revoked"):
            verify_registration(
                cred, attestation_policy="required",
                attestation_roots=[root_der],
                attestation_crls=[root_crl_der, stale_revoking],
                revocation_policy="if-present", **base,
            )

        # Required policy needs fresh, validly signed CRL coverage per issuer.
        with pytest.raises(WebAuthnError, match="revocation status unavailable"):
            verify_registration(
                cred, attestation_policy="required",
                attestation_roots=[root_der],
                attestation_crls=[root_crl_pem],
                revocation_policy="required", **base,
            )
        stale_inter = _make_crl(
            inter_key, inter_cert, last_update=now - timedelta(days=3),
            next_update=now - timedelta(days=1),
        )[2]
        with pytest.raises(WebAuthnError, match="revocation status unavailable"):
            verify_registration(
                cred, attestation_policy="required",
                attestation_roots=[root_der],
                attestation_crls=[root_crl_pem, stale_inter],
                revocation_policy="required", **base,
            )
        future_inter = _make_crl(
            inter_key, inter_cert, last_update=now + timedelta(days=1),
            next_update=now + timedelta(days=2),
        )[2]
        with pytest.raises(WebAuthnError, match="revocation status unavailable"):
            verify_registration(
                cred, attestation_policy="required",
                attestation_roots=[root_der],
                attestation_crls=[root_crl_pem, future_inter],
                revocation_policy="required", **base,
            )
        other_key = ec.generate_private_key(ec.SECP256R1())
        bad_sig_inter = _make_crl(
            inter_key, inter_cert, signer_key=other_key,
        )[2]
        with pytest.raises(WebAuthnError, match="revocation status unavailable"):
            verify_registration(
                cred, attestation_policy="required",
                attestation_roots=[root_der],
                attestation_crls=[root_crl_pem, bad_sig_inter],
                revocation_policy="required", **base,
            )
        wrong_issuer = _make_crl(
            inter_key, inter_cert, issuer_name=root_cert.subject,
        )[2]
        with pytest.raises(WebAuthnError, match="revocation status unavailable"):
            verify_registration(
                cred, attestation_policy="required",
                attestation_roots=[root_der],
                attestation_crls=[root_crl_pem, wrong_issuer],
                revocation_policy="required", **base,
            )

        # Optional coverage accepts a trusted chain when only one issuer CRL
        # is supplied, while still reporting that revocation was checked.
        optional = verify_registration(
            cred, attestation_policy="required",
            attestation_roots=[root_der],
            attestation_crls=[root_crl_der],
            revocation_policy="if-present", **base,
        )
        assert optional["attestation_revocation_policy"] == "if-present"
        assert optional["attestation_revocation_checked"] is True

        with pytest.raises(WebAuthnError, match="invalid attestation revocation"):
            verify_registration(
                cred, attestation_policy="required",
                attestation_roots=[root_der], revocation_policy="bogus", **base,
            )
        with pytest.raises(WebAuthnError, match="requires attestation_policy"):
            verify_registration(
                cred, attestation_policy="none",
                attestation_roots=[root_der],
                attestation_crls=[both_pem], revocation_policy="if-present",
                **base,
            )
        with pytest.raises(WebAuthnError, match="policy required requires"):
            verify_registration(
                cred, attestation_policy="if-present",
                attestation_roots=[root_der],
                attestation_crls=[both_pem], revocation_policy="required",
                **base,
            )
        with pytest.raises(WebAuthnError, match="requires attestation_roots"):
            verify_registration(
                cred, attestation_policy="required",
                attestation_crls=[both_pem], revocation_policy="if-present",
                **base,
            )
        with pytest.raises(WebAuthnError, match="requires CRLs"):
            verify_registration(
                cred, attestation_policy="required",
                attestation_roots=[root_der], revocation_policy="if-present",
                **base,
            )
        with pytest.raises(WebAuthnError, match="invalid certificate revocation"):
            verify_registration(
                cred, attestation_policy="required",
                attestation_roots=[root_der], attestation_crls=[b"junk"],
                revocation_policy="required", **base,
            )

    def test_attestation_ocsp_revocation_policy(self):
        from backend.mcp_webauthn import (
            WebAuthnError,
            parse_ocsp_responses,
            verify_registration,
        )

        root_key, root_cert, root_der, root_pem = _make_cert(
            "Root CA", is_ca=True,
        )
        inter_key, inter_cert, inter_der, _ = _make_cert(
            "Inter CA", issuer_key=root_key,
            issuer_name=root_cert.subject, is_ca=True,
        )
        leaf_key, leaf_cert, leaf_der, _ = _make_cert(
            "Leaf", issuer_key=inter_key, issuer_name=inter_cert.subject,
        )
        _, root_ocsp_der, root_ocsp_pem = _make_ocsp_response(
            inter_cert, root_cert, signer_key=root_key,
        )
        _, leaf_ocsp_der, leaf_ocsp_pem = _make_ocsp_response(
            leaf_cert, inter_cert, signer_key=inter_key,
        )
        assert parse_ocsp_responses(
            root_ocsp_pem + leaf_ocsp_pem,
        ) == [root_ocsp_der, leaf_ocsp_der]
        assert parse_ocsp_responses(leaf_ocsp_der) == [leaf_ocsp_der]
        assert parse_ocsp_responses(b"") == []
        with pytest.raises(WebAuthnError, match="invalid PEM OCSP"):
            parse_ocsp_responses(
                b"-----BEGIN OCSP RESPONSE-----\nbad\n"
                b"-----END OCSP RESPONSE-----"
            )
        with pytest.raises(WebAuthnError, match="invalid DER OCSP"):
            parse_ocsp_responses(b"not-ocsp")

        auth = SoftwareAuthenticator()
        cred = auth.registration_credential(
            "c-ocsp", fmt="packed", x5c_chain=[leaf_der, inter_der],
            attestation_key=leaf_key,
        )
        base = {
            "expected_challenge": "c-ocsp",
            "expected_origin": "http://testserver", "rp_id": "testserver",
        }
        both_pem = root_ocsp_pem + leaf_ocsp_pem
        result = verify_registration(
            cred, attestation_policy="required",
            attestation_roots=[root_pem], attestation_ocsp=[both_pem],
            revocation_policy="required", **base,
        )
        assert result["attestation_chain_trusted"] is True
        assert result["attestation_revocation_policy"] == "required"
        assert result["attestation_revocation_checked"] is True

        # CRL coverage for one link plus OCSP coverage for the leaf link.
        _root_crl, _, root_crl_pem = _make_crl(root_key, root_cert)
        combined = verify_registration(
            cred, attestation_policy="required",
            attestation_roots=[root_der], attestation_crls=[root_crl_pem],
            attestation_ocsp=[leaf_ocsp_pem], revocation_policy="required",
            **base,
        )
        assert combined["attestation_revocation_checked"] is True

        # Delegated responder cert (HASH ResponderID) included in response.
        delegated_key, delegated_cert, _, _ = _make_cert(
            "OCSP Responder", issuer_key=inter_key,
            issuer_name=inter_cert.subject, ocsp_signing=True,
        )
        delegated = _make_ocsp_response(
            leaf_cert, inter_cert, signer_key=delegated_key,
            responder_encoding=ocsp.OCSPResponderEncoding.HASH,
            responder_cert=delegated_cert, include_certs=[delegated_cert],
        )[2]
        verified_delegated = verify_registration(
            cred, attestation_policy="required",
            attestation_roots=[root_der],
            attestation_ocsp=[root_ocsp_pem + delegated],
            revocation_policy="required", **base,
        )
        assert verified_delegated["attestation_revocation_checked"] is True

        # Unauthorized/incomplete responder responses do not cover the leaf.
        now = datetime.now(timezone.utc)
        no_eku_key, no_eku_cert, _, _ = _make_cert(
            "No EKU Responder", issuer_key=inter_key,
            issuer_name=inter_cert.subject,
        )
        no_eku = _make_ocsp_response(
            leaf_cert, inter_cert, signer_key=no_eku_key,
            responder_encoding=ocsp.OCSPResponderEncoding.HASH,
            responder_cert=no_eku_cert, include_certs=[no_eku_cert],
        )[2]
        wrong_issuer_key, wrong_issuer_cert, _, _ = _make_cert(
            "Wrong Issuer Responder", issuer_key=root_key,
            issuer_name=root_cert.subject, ocsp_signing=True,
        )
        wrong_issuer = _make_ocsp_response(
            leaf_cert, inter_cert, signer_key=wrong_issuer_key,
            responder_encoding=ocsp.OCSPResponderEncoding.HASH,
            responder_cert=wrong_issuer_cert,
            include_certs=[wrong_issuer_cert],
        )[2]
        expired_key, expired_cert, _, _ = _make_cert(
            "Expired Responder", issuer_key=inter_key,
            issuer_name=inter_cert.subject, ocsp_signing=True,
            not_before=now - timedelta(days=3),
            not_after=now - timedelta(days=1),
        )
        expired = _make_ocsp_response(
            leaf_cert, inter_cert, signer_key=expired_key,
            responder_encoding=ocsp.OCSPResponderEncoding.HASH,
            responder_cert=expired_cert, include_certs=[expired_cert],
        )[2]
        no_include = _make_ocsp_response(
            leaf_cert, inter_cert, signer_key=delegated_key,
            responder_encoding=ocsp.OCSPResponderEncoding.HASH,
            responder_cert=delegated_cert,
        )[2]
        tampered = bytearray(leaf_ocsp_der)
        tampered[-1] ^= 0x01
        bad_signature = bytes(tampered)
        assert parse_ocsp_responses(bad_signature) == [bad_signature]
        other_ca_key, other_ca_cert, _, _ = _make_cert(
            "Other CA", is_ca=True,
        )
        _, other_leaf_cert, _, _ = _make_cert(
            "Other Leaf", issuer_key=other_ca_key,
            issuer_name=other_ca_cert.subject,
            serial_number=leaf_cert.serial_number,
        )
        cert_id_mismatch = _make_ocsp_response(
            other_leaf_cert, other_ca_cert, signer_key=inter_key,
            responder_cert=inter_cert,
        )[2]
        for bad_pem in (
            no_eku, wrong_issuer, expired, no_include, bad_signature,
            cert_id_mismatch,
        ):
            with pytest.raises(
                WebAuthnError, match="revocation status unavailable",
            ):
                verify_registration(
                    cred, attestation_policy="required",
                    attestation_roots=[root_der],
                    attestation_ocsp=[root_ocsp_pem + bad_pem],
                    revocation_policy="required", **base,
                )

        # Revoked responses are rejected even under optional coverage or stale.
        revoked = _make_ocsp_response(
            leaf_cert, inter_cert, status=ocsp.OCSPCertStatus.REVOKED,
            revocation_time=now - timedelta(hours=1),
            revocation_reason=x509.ReasonFlags.key_compromise,
            signer_key=inter_key,
        )[2]
        for policy in ("if-present", "required"):
            with pytest.raises(WebAuthnError, match="revoked"):
                verify_registration(
                    cred, attestation_policy=policy,
                    attestation_roots=[root_der],
                    attestation_ocsp=[root_ocsp_pem + revoked],
                    revocation_policy=policy, **base,
                )
        stale_revoked = _make_ocsp_response(
            leaf_cert, inter_cert, status=ocsp.OCSPCertStatus.REVOKED,
            this_update=now - timedelta(days=3),
            next_update=now - timedelta(days=1),
            revocation_time=now - timedelta(days=2),
            signer_key=inter_key,
        )[2]
        with pytest.raises(WebAuthnError, match="revoked"):
            verify_registration(
                cred, attestation_policy="if-present",
                attestation_roots=[root_der],
                attestation_ocsp=[root_ocsp_pem + stale_revoked],
                revocation_policy="if-present", **base,
            )

        # Unknown/stale/future GOOD responses are not coverage; optional
        # policy ignores them while required fails closed.
        unknown = _make_ocsp_response(
            leaf_cert, inter_cert, status=ocsp.OCSPCertStatus.UNKNOWN,
            signer_key=inter_key,
        )[2]
        stale_good = _make_ocsp_response(
            leaf_cert, inter_cert, signer_key=inter_key,
            this_update=now - timedelta(days=3),
            next_update=now - timedelta(days=1),
        )[2]
        future_good = _make_ocsp_response(
            leaf_cert, inter_cert, signer_key=inter_key,
            this_update=now + timedelta(days=1),
            next_update=now + timedelta(days=2),
        )[2]
        for bad_pem in (unknown, stale_good, future_good):
            with pytest.raises(
                WebAuthnError, match="revocation status unavailable",
            ):
                verify_registration(
                    cred, attestation_policy="required",
                    attestation_roots=[root_der],
                    attestation_ocsp=[root_ocsp_pem + bad_pem],
                    revocation_policy="required", **base,
                )
        unsuccessful = ocsp.OCSPResponseBuilder.build_unsuccessful(
            ocsp.OCSPResponseStatus.TRY_LATER,
        ).public_bytes(serialization.Encoding.DER)
        assert parse_ocsp_responses(unsuccessful) == [unsuccessful]
        with pytest.raises(WebAuthnError, match="revocation status unavailable"):
            verify_registration(
                cred, attestation_policy="required",
                attestation_roots=[root_der],
                attestation_ocsp=[root_ocsp_pem, unsuccessful],
                revocation_policy="required", **base,
            )
        optional = verify_registration(
            cred, attestation_policy="if-present",
            attestation_roots=[root_der],
            attestation_ocsp=[root_ocsp_pem + unknown],
            revocation_policy="if-present", **base,
        )
        assert optional["attestation_revocation_policy"] == "if-present"
        assert optional["attestation_revocation_checked"] is True

        with pytest.raises(WebAuthnError, match="invalid OCSP response"):
            verify_registration(
                cred, attestation_policy="required",
                attestation_roots=[root_der], attestation_ocsp=[b"junk"],
                revocation_policy="required", **base,
            )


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

    def test_discoverable_passkey_login_user_handle_binding(
        self, client, oauth_env,
    ):
        from backend.mcp_oauth_server import login_lockout_remaining

        auth = SoftwareAuthenticator()
        _verifier, params, finish = _register_passkey(
            client, "alice", "alice-password-1", auth,
        )
        assert finish.status_code == 200
        client.cookies.clear()

        begin = client.post("/oauth/webauthn/login/begin", json={})
        assert begin.status_code == 200, begin.text
        options = begin.json()
        assert options["discoverable"] is True
        assert options["allowCredentials"] == []
        assert options["userVerification"] == "required"

        # Missing userHandle is rejected for discoverable assertions.
        missing_uh = client.post("/oauth/webauthn/login/finish", json={
            "credential": auth.assertion_credential(
                options["challenge"], counter=1, user_handle=None,
            ),
        })
        assert missing_uh.status_code == 401
        assert "Invalid passkey credentials" in missing_uh.json()[
            "error_description"
        ]
        assert "jambu_oauth_session=" not in missing_uh.headers.get(
            "set-cookie", "",
        )

        # Mismatched userHandle fails and counts toward lockout.
        begin_wrong = client.post(
            "/oauth/webauthn/login/begin", json=dict(params),
        ).json()
        assert begin_wrong["discoverable"] is True
        wrong_handle = client.post("/oauth/webauthn/login/finish", json={
            "credential": auth.assertion_credential(
                begin_wrong["challenge"], counter=1, user_handle=b"bob",
            ),
        })
        assert wrong_handle.status_code == 401
        assert "Invalid passkey credentials" in wrong_handle.json()[
            "error_description"
        ]
        with sqlite3.connect(oauth_env) as conn:
            failed = conn.execute(
                "SELECT failed_count FROM oauth_login_throttle "
                "WHERE username = 'alice'",
            ).fetchone()
        assert failed[0] == 2

        # Unknown credential id in a discoverable challenge fails generically.
        unknown_auth = SoftwareAuthenticator()
        begin_unknown = client.post(
            "/oauth/webauthn/login/begin", json={},
        ).json()
        unknown = client.post("/oauth/webauthn/login/finish", json={
            "credential": unknown_auth.assertion_credential(
                begin_unknown["challenge"], counter=1,
            ),
        })
        assert unknown.status_code == 401
        assert "Invalid passkey credentials" in unknown.json()[
            "error_description"
        ]

        # Valid discoverable login resolves the user and resumes OAuth params.
        begin_ok = client.post(
            "/oauth/webauthn/login/begin", json=dict(params),
        ).json()
        assert begin_ok["discoverable"] is True
        assert begin_ok["allowCredentials"] == []
        ok_finish = client.post("/oauth/webauthn/login/finish", json={
            "credential": auth.assertion_credential(
                begin_ok["challenge"], counter=1,
            ),
        })
        assert ok_finish.status_code == 200, ok_finish.text
        body = ok_finish.json()
        assert body["verified"] is True
        assert body["username"] == "alice"
        assert body["discoverable"] is True
        assert body["sign_count"] == 1
        assert body["redirect"].startswith("/oauth/authorize?")
        resumed = parse_qs(urlsplit(body["redirect"]).query)
        assert resumed["client_id"] == ["local-agent"]
        assert resumed["state"] == ["state-1"]
        assert "jambu_oauth_session=" in ok_finish.headers.get(
            "set-cookie", "",
        )
        assert login_lockout_remaining("alice") == 0

    def test_attestation_policy_env_enforcement(
        self, client, oauth_env, monkeypatch, tmp_path,
    ):
        from backend.mcp_oauth_server import (
            auth_server_status,
            create_user,
            list_passkey_credentials,
        )

        root_key, root_cert, root_der, root_pem = _make_cert(
            "Root CA", is_ca=True,
        )
        inter_key, inter_cert, inter_der, _ = _make_cert(
            "Inter CA", issuer_key=root_key,
            issuer_name=root_cert.subject, is_ca=True,
        )
        leaf_key, _, leaf_der, _ = _make_cert(
            "Leaf", issuer_key=inter_key, issuer_name=inter_cert.subject,
        )
        other_key, other_cert, other_der, _ = _make_cert(
            "Other Root", is_ca=True,
        )
        other_leaf_key, _, other_leaf_der, _ = _make_cert(
            "Other Leaf", issuer_key=other_key,
            issuer_name=other_cert.subject,
        )
        roots_file = tmp_path / "roots.pem"
        roots_file.write_bytes(root_pem)
        create_user("alice", "alice-password-1")
        _, params = _params()
        assert _password_login(
            client, params, "alice", "alice-password-1",
        ).status_code == 200

        aaguid = bytes(range(16))
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_POLICY", "required",
        )
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_ROOTS_FILE", str(roots_file),
        )
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_FORMATS", "packed",
        )
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_AAGUIDS", aaguid.hex(),
        )
        status = auth_server_status()["webauthn_attestation"]
        assert status == {
            "policy": "required", "roots_configured": 1,
            "allowed_formats": ["packed"],
            "allowed_aaguids": [aaguid.hex()],
            "revocation_policy": "off", "crls_configured": 0,
            "ocsp_responses_configured": 0,
        }

        auth = SoftwareAuthenticator(aaguid=aaguid)
        begin = client.post("/oauth/webauthn/register/begin", json={})
        assert begin.status_code == 200, begin.text
        options = begin.json()
        assert options["attestation"] == "direct"
        good = client.post("/oauth/webauthn/register/finish", json={
            "credential": auth.registration_credential(
                options["challenge"], fmt="packed",
                x5c_chain=[leaf_der, inter_der],
                attestation_key=leaf_key,
            ),
            "name": "Attested key",
        })
        assert good.status_code == 200, good.text
        good_body = good.json()
        assert good_body["attestation_format"] == "packed"
        assert good_body["attestation_chain_trusted"] is True
        stored = list_passkey_credentials("alice")
        assert stored[0]["attestation_format"] == "packed"
        assert stored[0]["attestation_chain_trusted"] is True

        # Required policy rejects untrusted chains, none attestation and
        # allowlist mismatches; each attempt consumes its challenge.
        untrusted_auth = SoftwareAuthenticator(aaguid=aaguid)
        begin_untrusted = client.post(
            "/oauth/webauthn/register/begin", json={},
        ).json()
        untrusted = client.post("/oauth/webauthn/register/finish", json={
            "credential": untrusted_auth.registration_credential(
                begin_untrusted["challenge"], fmt="packed",
                x5c_chain=[other_leaf_der, other_der],
                attestation_key=other_leaf_key,
            ),
        })
        assert untrusted.status_code == 400
        assert "not trusted" in untrusted.json()["error_description"]

        monkeypatch.delenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_FORMATS", raising=False,
        )
        none_auth = SoftwareAuthenticator(aaguid=aaguid)
        begin_none = client.post(
            "/oauth/webauthn/register/begin", json={},
        ).json()
        none_finish = client.post("/oauth/webauthn/register/finish", json={
            "credential": none_auth.registration_credential(
                begin_none["challenge"], fmt="none",
            ),
        })
        assert none_finish.status_code == 400
        assert "trusted attestation required" in none_finish.json()[
            "error_description"
        ]
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_FORMATS", "packed",
        )

        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_FORMATS", "apple",
        )
        fmt_auth = SoftwareAuthenticator(aaguid=aaguid)
        begin_fmt = client.post(
            "/oauth/webauthn/register/begin", json={},
        ).json()
        bad_fmt = client.post("/oauth/webauthn/register/finish", json={
            "credential": fmt_auth.registration_credential(
                begin_fmt["challenge"], fmt="packed",
                x5c_chain=[leaf_der, inter_der], attestation_key=leaf_key,
            ),
        })
        assert bad_fmt.status_code == 400
        assert "format not allowed" in bad_fmt.json()["error_description"]

        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_FORMATS", "packed",
        )
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_AAGUIDS", "ff" * 16,
        )
        aaguid_auth = SoftwareAuthenticator(aaguid=aaguid)
        begin_aaguid = client.post(
            "/oauth/webauthn/register/begin", json={},
        ).json()
        bad_aaguid = client.post("/oauth/webauthn/register/finish", json={
            "credential": aaguid_auth.registration_credential(
                begin_aaguid["challenge"], fmt="packed",
                x5c_chain=[leaf_der, inter_der], attestation_key=leaf_key,
            ),
        })
        assert bad_aaguid.status_code == 400
        assert "AAGUID not allowed" in bad_aaguid.json()["error_description"]

        # if-present allows none/self attestation but validates x5c when sent.
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_POLICY", "if-present",
        )
        monkeypatch.delenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_FORMATS", raising=False,
        )
        monkeypatch.delenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_AAGUIDS", raising=False,
        )
        ip_auth = SoftwareAuthenticator(aaguid=aaguid)
        begin_ip = client.post("/oauth/webauthn/register/begin", json={})
        assert begin_ip.json()["attestation"] == "direct"
        ip_none = client.post("/oauth/webauthn/register/finish", json={
            "credential": ip_auth.registration_credential(
                begin_ip.json()["challenge"], fmt="none",
            ),
        })
        assert ip_none.status_code == 200, ip_none.text
        assert ip_none.json()["attestation_chain_trusted"] is False

        # Misconfigured policy/roots fail closed on begin and in status.
        monkeypatch.delenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_ROOTS_FILE",
        )
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_POLICY", "required",
        )
        assert "error" in auth_server_status()["webauthn_attestation"]
        no_roots = client.post("/oauth/webauthn/register/begin", json={})
        assert no_roots.status_code == 400
        assert "requires" in no_roots.json()["error_description"]
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_POLICY", "bogus",
        )
        assert "error" in auth_server_status()["webauthn_attestation"]
        bad_policy = client.post("/oauth/webauthn/register/begin", json={})
        assert bad_policy.status_code == 400
        assert "must be" in bad_policy.json()["error_description"]

    def test_attestation_revocation_env_enforcement(
        self, client, oauth_env, monkeypatch, tmp_path,
    ):
        from backend.mcp_oauth_server import (
            auth_server_status,
            create_user,
            list_passkey_credentials,
            passkey_credential_count,
        )

        root_key, root_cert, _root_der, root_pem = _make_cert(
            "Root CA", is_ca=True,
        )
        inter_key, inter_cert, inter_der, _ = _make_cert(
            "Inter CA", issuer_key=root_key,
            issuer_name=root_cert.subject, is_ca=True,
        )
        leaf_key, leaf_cert, leaf_der, _ = _make_cert(
            "Leaf", issuer_key=inter_key,
            issuer_name=inter_cert.subject,
        )
        _root_crl, _, root_crl_pem = _make_crl(root_key, root_cert)
        _inter_crl, _, inter_crl_pem = _make_crl(inter_key, inter_cert)
        _revoked_crl, _, revoked_crl_pem = _make_crl(
            inter_key, inter_cert, revoked_serials=[leaf_cert.serial_number],
        )
        roots_file = tmp_path / "roots.pem"
        roots_file.write_bytes(root_pem)
        crls_file = tmp_path / "crls.pem"
        crls_file.write_bytes(root_crl_pem + inter_crl_pem)
        create_user("alice", "alice-password-1")
        _, params = _params()
        assert _password_login(
            client, params, "alice", "alice-password-1",
        ).status_code == 200

        aaguid = bytes(range(16))
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_POLICY", "required",
        )
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_ROOTS_FILE", str(roots_file),
        )
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_FORMATS", "packed",
        )
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_AAGUIDS", aaguid.hex(),
        )
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_REVOCATION_POLICY", "required",
        )
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_CRLS_FILE", str(crls_file),
        )
        status = auth_server_status()["webauthn_attestation"]
        assert status["revocation_policy"] == "required"
        assert status["crls_configured"] == 2

        auth = SoftwareAuthenticator(aaguid=aaguid)
        begin = client.post("/oauth/webauthn/register/begin", json={})
        assert begin.status_code == 200, begin.text
        good = client.post("/oauth/webauthn/register/finish", json={
            "credential": auth.registration_credential(
                begin.json()["challenge"], fmt="packed",
                x5c_chain=[leaf_der, inter_der], attestation_key=leaf_key,
            ),
            "name": "Unrevoked key",
        })
        assert good.status_code == 200, good.text
        good_body = good.json()
        assert good_body["attestation_revocation_policy"] == "required"
        assert good_body["attestation_revocation_checked"] is True
        stored = list_passkey_credentials("alice")
        assert stored[0]["attestation_revocation_policy"] == "required"
        assert stored[0]["attestation_revocation_checked"] is True

        # Revoked leaf serial is rejected and nothing is stored.
        crls_file.write_bytes(root_crl_pem + revoked_crl_pem)
        revoked_auth = SoftwareAuthenticator(aaguid=aaguid)
        begin_revoked = client.post(
            "/oauth/webauthn/register/begin", json={},
        ).json()
        revoked = client.post("/oauth/webauthn/register/finish", json={
            "credential": revoked_auth.registration_credential(
                begin_revoked["challenge"], fmt="packed",
                x5c_chain=[leaf_der, inter_der], attestation_key=leaf_key,
            ),
        })
        assert revoked.status_code == 400
        assert "revoked" in revoked.json()["error_description"]
        assert passkey_credential_count("alice") == 1

        # Required coverage fails when the leaf issuer CRL is missing.
        crls_file.write_bytes(root_crl_pem)
        missing_auth = SoftwareAuthenticator(aaguid=aaguid)
        begin_missing = client.post(
            "/oauth/webauthn/register/begin", json={},
        ).json()
        missing = client.post("/oauth/webauthn/register/finish", json={
            "credential": missing_auth.registration_credential(
                begin_missing["challenge"], fmt="packed",
                x5c_chain=[leaf_der, inter_der], attestation_key=leaf_key,
            ),
        })
        assert missing.status_code == 400
        assert "revocation status unavailable" in missing.json()[
            "error_description"
        ]

        # Optional revocation coverage accepts the trusted chain.
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_POLICY", "if-present",
        )
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_REVOCATION_POLICY",
            "if-present",
        )
        optional_auth = SoftwareAuthenticator(aaguid=aaguid)
        begin_optional = client.post(
            "/oauth/webauthn/register/begin", json={},
        ).json()
        optional = client.post("/oauth/webauthn/register/finish", json={
            "credential": optional_auth.registration_credential(
                begin_optional["challenge"], fmt="packed",
                x5c_chain=[leaf_der, inter_der], attestation_key=leaf_key,
            ),
        })
        assert optional.status_code == 200, optional.text
        assert optional.json()["attestation_revocation_policy"] == "if-present"
        assert optional.json()["attestation_revocation_checked"] is True

        # Misconfigured values and policy combinations fail closed.
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_REVOCATION_POLICY", "bogus",
        )
        assert "error" in auth_server_status()["webauthn_attestation"]
        bad = client.post("/oauth/webauthn/register/begin", json={})
        assert bad.status_code == 400
        assert "must be" in bad.json()["error_description"]

        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_REVOCATION_POLICY", "required",
        )
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_POLICY", "if-present",
        )
        assert "error" in auth_server_status()["webauthn_attestation"]
        mismatch = client.post("/oauth/webauthn/register/begin", json={})
        assert mismatch.status_code == 400
        assert "requires attestation policy required" in mismatch.json()[
            "error_description"
        ]

        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_POLICY", "required",
        )
        monkeypatch.delenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_CRLS_FILE",
        )
        assert "error" in auth_server_status()["webauthn_attestation"]
        no_crls = client.post("/oauth/webauthn/register/begin", json={})
        assert no_crls.status_code == 400
        assert "requires" in no_crls.json()["error_description"]

    def test_attestation_ocsp_env_enforcement(
        self, client, oauth_env, monkeypatch, tmp_path,
    ):
        from backend.mcp_oauth_server import (
            auth_server_status,
            create_user,
            list_passkey_credentials,
            passkey_credential_count,
        )

        root_key, root_cert, _root_der, root_pem = _make_cert(
            "Root CA", is_ca=True,
        )
        inter_key, inter_cert, inter_der, _ = _make_cert(
            "Inter CA", issuer_key=root_key,
            issuer_name=root_cert.subject, is_ca=True,
        )
        leaf_key, leaf_cert, leaf_der, _ = _make_cert(
            "Leaf", issuer_key=inter_key,
            issuer_name=inter_cert.subject,
        )
        delegated_key, delegated_cert, _, _ = _make_cert(
            "OCSP Responder", issuer_key=inter_key,
            issuer_name=inter_cert.subject, ocsp_signing=True,
        )
        _, _, root_ocsp_pem = _make_ocsp_response(
            inter_cert, root_cert, signer_key=root_key,
        )
        _, _, leaf_good_pem = _make_ocsp_response(
            leaf_cert, inter_cert, signer_key=delegated_key,
            responder_encoding=ocsp.OCSPResponderEncoding.HASH,
            responder_cert=delegated_cert, include_certs=[delegated_cert],
        )
        now = datetime.now(timezone.utc)
        _, _, leaf_revoked_pem = _make_ocsp_response(
            leaf_cert, inter_cert, status=ocsp.OCSPCertStatus.REVOKED,
            revocation_time=now - timedelta(hours=1),
            revocation_reason=x509.ReasonFlags.key_compromise,
            signer_key=inter_key,
        )
        roots_file = tmp_path / "roots.pem"
        roots_file.write_bytes(root_pem)
        ocsp_file = tmp_path / "ocsp.pem"
        ocsp_file.write_bytes(root_ocsp_pem + leaf_good_pem)
        create_user("alice", "alice-password-1")
        _, params = _params()
        assert _password_login(
            client, params, "alice", "alice-password-1",
        ).status_code == 200

        aaguid = bytes(range(16))
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_POLICY", "required",
        )
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_ROOTS_FILE", str(roots_file),
        )
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_FORMATS", "packed",
        )
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_AAGUIDS", aaguid.hex(),
        )
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_REVOCATION_POLICY", "required",
        )
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_OCSP_FILE", str(ocsp_file),
        )
        status = auth_server_status()["webauthn_attestation"]
        assert status["revocation_policy"] == "required"
        assert status["crls_configured"] == 0
        assert status["ocsp_responses_configured"] == 2

        auth = SoftwareAuthenticator(aaguid=aaguid)
        begin = client.post("/oauth/webauthn/register/begin", json={})
        assert begin.status_code == 200, begin.text
        good = client.post("/oauth/webauthn/register/finish", json={
            "credential": auth.registration_credential(
                begin.json()["challenge"], fmt="packed",
                x5c_chain=[leaf_der, inter_der], attestation_key=leaf_key,
            ),
            "name": "OCSP verified key",
        })
        assert good.status_code == 200, good.text
        good_body = good.json()
        assert good_body["attestation_revocation_policy"] == "required"
        assert good_body["attestation_revocation_checked"] is True
        stored = list_passkey_credentials("alice")
        assert stored[0]["attestation_revocation_policy"] == "required"
        assert stored[0]["attestation_revocation_checked"] is True
        assert passkey_credential_count("alice") == 1

        # Revoked OCSP response rejects registration and stores nothing.
        ocsp_file.write_bytes(root_ocsp_pem + leaf_revoked_pem)
        revoked_auth = SoftwareAuthenticator(aaguid=aaguid)
        begin_revoked = client.post(
            "/oauth/webauthn/register/begin", json={},
        ).json()
        revoked = client.post("/oauth/webauthn/register/finish", json={
            "credential": revoked_auth.registration_credential(
                begin_revoked["challenge"], fmt="packed",
                x5c_chain=[leaf_der, inter_der], attestation_key=leaf_key,
            ),
        })
        assert revoked.status_code == 400
        assert "revoked" in revoked.json()["error_description"]
        assert passkey_credential_count("alice") == 1

        # Missing leaf-response coverage fails closed under required policy.
        ocsp_file.write_bytes(root_ocsp_pem)
        missing_auth = SoftwareAuthenticator(aaguid=aaguid)
        begin_missing = client.post(
            "/oauth/webauthn/register/begin", json={},
        ).json()
        missing = client.post("/oauth/webauthn/register/finish", json={
            "credential": missing_auth.registration_credential(
                begin_missing["challenge"], fmt="packed",
                x5c_chain=[leaf_der, inter_der], attestation_key=leaf_key,
            ),
        })
        assert missing.status_code == 400
        assert "revocation status unavailable" in missing.json()[
            "error_description"
        ]

        # Malformed OCSP bundle fails closed in status and begin/finish.
        ocsp_file.write_bytes(
            b"-----BEGIN OCSP RESPONSE-----\n@@@\n"
            b"-----END OCSP RESPONSE-----\n"
        )
        assert "error" in auth_server_status()["webauthn_attestation"]
        malformed = client.post("/oauth/webauthn/register/begin", json={})
        assert malformed.status_code == 400
        assert "invalid" in malformed.json()["error_description"]

        # Removing the only revocation source fails configuration closed.
        ocsp_file.write_bytes(root_ocsp_pem + leaf_good_pem)
        monkeypatch.delenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_OCSP_FILE",
        )
        assert "error" in auth_server_status()["webauthn_attestation"]
        no_source = client.post("/oauth/webauthn/register/begin", json={})
        assert no_source.status_code == 400
        assert "requires" in no_source.json()["error_description"]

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
