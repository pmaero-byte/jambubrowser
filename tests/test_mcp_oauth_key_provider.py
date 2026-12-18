"""Tests for pluggable OAuth key/secret providers and KMS plugin interface."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shlex
import sqlite3
import subprocess
import sys
import time

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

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
        "JAMBU_OAUTH_WEBAUTHN_CHALLENGE_TTL",
        "JAMBU_OAUTH_WEBAUTHN_REQUIRE_UV", "JAMBU_OAUTH_WEBAUTHN_RP_ID",
        "JAMBU_OAUTH_WEBAUTHN_ORIGIN", "JAMBU_OAUTH_WEBAUTHN_RP_NAME",
        "JAMBU_OAUTH_WEBAUTHN_MDS_POLICY",
        "JAMBU_OAUTH_WEBAUTHN_MDS_URL",
        "JAMBU_OAUTH_WEBAUTHN_MDS_TOC_FILE",
        "JAMBU_OAUTH_WEBAUTHN_MDS_STATEMENTS_DIR",
        "JAMBU_OAUTH_WEBAUTHN_MDS_ROOTS_FILE",
        "JAMBU_OAUTH_WEBAUTHN_MDS_CACHE_FILE",
        "JAMBU_OAUTH_WEBAUTHN_MDS_TIMEOUT",
        "JAMBU_OAUTH_WEBAUTHN_MDS_ALLOWED_AAGUIDS",
        "JAMBU_OAUTH_WEBAUTHN_MDS_ALLOWED_ATTESTATION_TYPES",
        "JAMBU_OAUTH_KEY_PROVIDER", "JAMBU_OAUTH_KEY_PROVIDER_COMMAND",
        "JAMBU_OAUTH_KEY_PROVIDER_NAME", "JAMBU_OAUTH_KEY_PROVIDER_TIMEOUT",
        "JAMBU_OAUTH_KEY_PROVIDER_AWS_KMS_REGION",
        "JAMBU_OAUTH_KEY_PROVIDER_AWS_KMS_ENDPOINT_URL",
        "JAMBU_OAUTH_KEY_PROVIDER_AWS_KMS_KEY_ID",
        "JAMBU_OAUTH_MASTER_KEY", "JAMBU_OAUTH_MASTER_KEY_FILE",
        "JAMBU_OAUTH_MASTER_KEY_PREVIOUS",
        "JAMBU_OAUTH_MASTER_KEY_PREVIOUS_FILE",
    ):
        monkeypatch.delenv(key, raising=False)
    db = tmp_path / "key-provider.db"
    monkeypatch.setenv("JAMBU_OAUTH_DB", str(db))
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
    from backend.core.key_provider import reset_key_provider_cache
    from backend.mcp_http import reset_session_manager

    reset_key_provider_cache()
    reset_session_manager()
    yield db
    reset_session_manager()
    reset_key_provider_cache()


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
        return (
            _cbor_head(0, value) if value >= 0
            else _cbor_head(1, -1 - value)
        )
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
    raise TypeError(type(value))


class _TestPasskey:
    """Small ES256 authenticator for direct server registration/assertion tests."""

    def __init__(self, rp_id="testserver", origin="http://testserver"):
        self.private_key = ec.generate_private_key(ec.SECP256R1())
        self.credential_id = os.urandom(16)
        self.rp_id = rp_id
        self.origin = origin

    @property
    def cid(self) -> str:
        return _b64url(self.credential_id)

    def registration(self, challenge: str) -> dict:
        client_raw = json.dumps({
            "type": "webauthn.create", "challenge": challenge,
            "origin": self.origin, "crossOrigin": False,
        }, separators=(",", ":")).encode("utf-8")
        numbers = self.private_key.public_key().public_numbers()
        cose = _cbor_encode({
            1: 2, 3: -7, -1: 1,
            -2: numbers.x.to_bytes(32, "big"),
            -3: numbers.y.to_bytes(32, "big"),
        })
        auth_data = (
            hashlib.sha256(self.rp_id.encode("utf-8")).digest()
            + bytes([0x45]) + (0).to_bytes(4, "big")
            + b"\x00" * 16 + len(self.credential_id).to_bytes(2, "big")
            + self.credential_id + cose
        )
        attestation = _cbor_encode({
            "fmt": "none", "attStmt": {}, "authData": auth_data,
        })
        return {
            "id": self.cid, "rawId": self.cid, "type": "public-key",
            "response": {
                "clientDataJSON": _b64url(client_raw),
                "attestationObject": _b64url(attestation),
            },
            "clientExtensionResults": {},
        }

    def assertion(self, challenge: str, counter: int = 1) -> dict:
        client_raw = json.dumps({
            "type": "webauthn.get", "challenge": challenge,
            "origin": self.origin, "crossOrigin": False,
        }, separators=(",", ":")).encode("utf-8")
        auth_data = (
            hashlib.sha256(self.rp_id.encode("utf-8")).digest()
            + bytes([0x05]) + counter.to_bytes(4, "big")
        )
        signature = self.private_key.sign(
            auth_data + hashlib.sha256(client_raw).digest(),
            ec.ECDSA(hashes.SHA256()),
        )
        return {
            "id": self.cid, "rawId": self.cid, "type": "public-key",
            "response": {
                "clientDataJSON": _b64url(client_raw),
                "authenticatorData": _b64url(auth_data),
                "signature": _b64url(signature),
            },
            "clientExtensionResults": {},
        }


def _master_key_b64() -> str:
    return _b64url(os.urandom(32))


def _register_and_login_passkey(
    oauth_env, *, create: bool = True,
) -> tuple[str, _TestPasskey]:
    from backend.mcp_oauth_server import (
        begin_passkey_authentication,
        begin_passkey_registration,
        create_user,
        finish_passkey_authentication,
        finish_passkey_registration,
    )

    if create:
        create_user("alice", "alice-password-1")
    auth = _TestPasskey()
    begin = begin_passkey_registration("alice", rp_id="testserver")
    finish_passkey_registration(
        "alice", auth.registration(begin["challenge"]),
        origin="http://testserver", rp_id="testserver", name="Key",
    )
    login = begin_passkey_authentication("alice", rp_id="testserver")
    result = finish_passkey_authentication(
        auth.assertion(login["challenge"], counter=1),
        origin="http://testserver", rp_id="testserver",
    )
    assert result["user"]["username"] == "alice"
    with sqlite3.connect(oauth_env) as conn:
        stored = conn.execute(
            "SELECT public_key FROM oauth_webauthn_credentials "
            "WHERE credential_id = ?",
            (auth.cid,),
        ).fetchone()[0]
    return str(stored), auth


FAKE_KMS_SCRIPT = r"""
import base64, hashlib, json, os, sys
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import jwt as pyjwt

state_path = os.environ["FAKE_KMS_STATE"]
secret = os.environ["FAKE_KMS_SECRET"].encode("utf-8")

def b64d(text):
    return base64.urlsafe_b64decode((text + "=" * (-len(text) % 4)).encode())

def b64e(raw):
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")

def load():
    if os.path.exists(state_path):
        with open(state_path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    return {"keys": {}}

def save(state):
    with open(state_path, "w", encoding="utf-8") as handle:
        json.dump(state, handle)

request = json.loads(sys.stdin.read())
op = request["op"]
state = load()
if op == "create_signing_key":
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = private.public_key()
    der = public.public_bytes(
        serialization.Encoding.DER,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    kid = "kms-" + hashlib.sha256(der).hexdigest()[:16]
    jwk = json.loads(pyjwt.algorithms.RSAAlgorithm.to_jwk(public))
    jwk.update({"kid": kid, "alg": "RS256", "use": "sig"})
    pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("ascii")
    state["keys"][kid] = pem
    save(state)
    print(json.dumps({
        "kid": kid, "key_ref": "kms:" + kid, "public_jwk": jwk,
    }))
elif op == "sign_rs256":
    kid = request["kid"]
    assert request["key_ref"] == "kms:" + kid
    pem = state["keys"][kid]
    private = serialization.load_pem_private_key(pem.encode("ascii"), None)
    signature = private.sign(
        b64d(request["signing_input"]),
        padding.PKCS1v15(), hashes.SHA256(),
    )
    print(json.dumps({"signature": b64e(signature)}))
elif op == "encrypt":
    key = hashlib.sha256(secret).digest()
    nonce = os.urandom(12)
    ciphertext = AESGCM(key).encrypt(
        nonce, b64d(request["plaintext"]), request["context"].encode("utf-8"),
    )
    print(json.dumps({"ciphertext": b64e(nonce + ciphertext)}))
elif op == "decrypt":
    key = hashlib.sha256(secret).digest()
    raw = b64d(request["ciphertext"])
    plaintext = AESGCM(key).decrypt(
        raw[:12], raw[12:], request["context"].encode("utf-8"),
    )
    print(json.dumps({"plaintext": b64e(plaintext)}))
else:
    raise SystemExit("unknown op: " + str(op))
"""


class FakeAwsKmsClientError(RuntimeError):
    def __init__(self, code="AccessDeniedException", message="Access denied"):
        super().__init__(message)
        self.response = {"Error": {"Code": code, "Message": message}}


class FakeAwsKmsClient:
    """In-memory stand-in for boto3 KMS client operations used by provider."""

    def __init__(
        self,
        symmetric_key_id="arn:aws:kms:us-test-1:123456789012:key/symmetric",
    ):
        self.symmetric_key_id = symmetric_key_id
        self.keys = {}
        self.calls = []
        self.fail_operation = None
        self.public_key_override = None
        self.create_key_response_override = None
        self.sign_response_override = None
        self.encrypt_response_override = None
        self.decrypt_response_override = None
        self._secret = hashlib.sha256(b"fake-aws-kms-secret").digest()

    def _maybe_fail(self, operation):
        if self.fail_operation == operation:
            raise FakeAwsKmsClientError()

    def create_key(self, **kwargs):
        self._maybe_fail("create_key")
        self.calls.append(("create_key", kwargs))
        if self.create_key_response_override is not None:
            return self.create_key_response_override
        private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        key_id = (
            "arn:aws:kms:us-test-1:123456789012:key/"
            f"{len(self.keys) + 1:08d}"
        )
        self.keys[key_id] = private
        return {"KeyMetadata": {
            "Arn": key_id, "KeyId": key_id.rsplit("/", 1)[-1],
            "KeySpec": kwargs.get("KeySpec"),
            "KeyUsage": kwargs.get("KeyUsage"),
        }}

    def get_public_key(self, **kwargs):
        self._maybe_fail("get_public_key")
        self.calls.append(("get_public_key", kwargs))
        if self.public_key_override is not None:
            return self.public_key_override
        key = self.keys[kwargs["KeyId"]]
        der = key.public_key().public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        return {"PublicKey": der, "KeySpec": "RSA_2048"}

    def sign(self, **kwargs):
        self._maybe_fail("sign")
        self.calls.append(("sign", kwargs))
        if self.sign_response_override is not None:
            return self.sign_response_override
        if (
            kwargs.get("MessageType") != "RAW"
            or kwargs.get("SigningAlgorithm")
            != "RSASSA_PKCS1_V1_5_SHA_256"
        ):
            raise ValueError("unexpected sign parameters")
        key = self.keys[kwargs["KeyId"]]
        signature = key.sign(
            kwargs["Message"], padding.PKCS1v15(), hashes.SHA256(),
        )
        return {"Signature": signature, "KeyId": kwargs["KeyId"]}

    def encrypt(self, **kwargs):
        self._maybe_fail("encrypt")
        self.calls.append(("encrypt", kwargs))
        if self.encrypt_response_override is not None:
            return self.encrypt_response_override
        if kwargs.get("KeyId") != self.symmetric_key_id:
            raise FakeAwsKmsClientError("NotFoundException", "wrong key")
        nonce = os.urandom(12)
        context = json.dumps(
            kwargs.get("EncryptionContext") or {}, sort_keys=True,
        ).encode("utf-8")
        ciphertext = AESGCM(self._secret).encrypt(
            nonce, kwargs["Plaintext"], context,
        )
        return {
            "CiphertextBlob": b"fake-kms:" + nonce + ciphertext,
            "KeyId": kwargs["KeyId"],
        }

    def decrypt(self, **kwargs):
        self._maybe_fail("decrypt")
        self.calls.append(("decrypt", kwargs))
        if self.decrypt_response_override is not None:
            return self.decrypt_response_override
        if kwargs.get("KeyId") != self.symmetric_key_id:
            raise FakeAwsKmsClientError("NotFoundException", "wrong key")
        blob = kwargs.get("CiphertextBlob") or b""
        prefix = b"fake-kms:"
        if not blob.startswith(prefix):
            raise FakeAwsKmsClientError("InvalidCiphertextException")
        raw = blob[len(prefix):]
        if len(raw) < 12 + 16:
            raise FakeAwsKmsClientError("InvalidCiphertextException")
        nonce, ciphertext = raw[:12], raw[12:]
        context = json.dumps(
            kwargs.get("EncryptionContext") or {}, sort_keys=True,
        ).encode("utf-8")
        try:
            plaintext = AESGCM(self._secret).decrypt(
                nonce, ciphertext, context,
            )
        except Exception as exc:  # noqa: BLE001 - tampered/context mismatch
            raise FakeAwsKmsClientError(
                "InvalidCiphertextException", "decrypt failed",
            ) from exc
        return {"Plaintext": plaintext, "KeyId": kwargs["KeyId"]}


class TestLocalKeyProvider:
    def test_local_encryption_and_rsa_signing(self, monkeypatch, tmp_path):
        from backend.core import key_provider as kp

        monkeypatch.delenv("JAMBU_OAUTH_MASTER_KEY", raising=False)
        monkeypatch.delenv("JAMBU_OAUTH_MASTER_KEY_FILE", raising=False)
        local = kp.LocalKeyProvider()
        assert local.encrypts_secrets is False
        assert local.status()["secret_encryption"] is False
        with pytest.raises(kp.KeyProviderError, match="not configured"):
            local.encrypt_secret("x", context="ctx")

        key = os.urandom(32)
        monkeypatch.setenv("JAMBU_OAUTH_MASTER_KEY", _b64url(key))
        assert local.encrypts_secrets is True
        token1 = local.encrypt_secret("secret-value", context="ctx:1")
        token2 = local.encrypt_secret("secret-value", context="ctx:1")
        assert token1 != token2
        assert local.decrypt_secret(token1, context="ctx:1") == "secret-value"
        with pytest.raises(kp.KeyProviderError, match="decryption failed"):
            local.decrypt_secret(token1, context="ctx:2")
        with pytest.raises(kp.KeyProviderError):
            local.decrypt_secret("not-valid", context="ctx:1")

        key_file = tmp_path / "master.key"
        key_file.write_text(key.hex(), encoding="utf-8")
        monkeypatch.delenv("JAMBU_OAUTH_MASTER_KEY")
        monkeypatch.setenv("JAMBU_OAUTH_MASTER_KEY_FILE", str(key_file))
        assert local.decrypt_secret(token1, context="ctx:1") == "secret-value"
        bad_file = tmp_path / "bad.key"
        bad_file.write_text("too-short", encoding="utf-8")
        monkeypatch.setenv("JAMBU_OAUTH_MASTER_KEY_FILE", str(bad_file))
        with pytest.raises(kp.KeyProviderError, match="32-byte|32 bytes"):
            local.encrypt_secret("x", context="ctx")

        monkeypatch.setenv("JAMBU_OAUTH_MASTER_KEY", _b64url(key))
        kid, key_ref, jwk = local.create_rsa_signing_key()
        assert kid.startswith("jambu-") and jwk["kid"] == kid
        assert jwk["kty"] == "RSA" and jwk["alg"] == "RS256"
        assert key_ref.startswith("kp1:local:")
        assert "BEGIN PRIVATE KEY" not in key_ref
        signature = local.sign_rs256(
            key_ref=key_ref, kid=kid, signing_input=b"payload",
        )
        public = pyjwt_rsa_public(jwk)
        public.verify(
            signature, b"payload", padding.PKCS1v15(), hashes.SHA256(),
        )
        with pytest.raises(kp.KeyProviderError, match="belongs to provider"):
            local.sign_rs256(
                key_ref=kp.wrap_secret("other", "token"),
                kid=kid, signing_input=b"payload",
            )
        envelope = kp.wrap_secret("local", token1)
        assert kp.unwrap_secret(envelope) == ("local", token1)
        assert kp.unwrap_secret("plain") == (None, "plain")
        with pytest.raises(kp.KeyProviderError, match="malformed"):
            kp.unwrap_secret("kp1:broken")

    def test_master_key_encrypts_totp_passkey_and_signing_at_rest(
        self, client, oauth_env, monkeypatch,
    ):
        from backend.core.key_provider import reset_key_provider_cache
        from backend.mcp_oauth import validate_jwt_access_token
        from backend.mcp_oauth_server import (
            _issue_access_token,
            _totp_code,
            auth_server_status,
            begin_passkey_authentication,
            begin_passkey_registration,
            confirm_totp,
            create_user,
            enroll_totp,
            finish_passkey_authentication,
            finish_passkey_registration,
        )

        monkeypatch.setenv("JAMBU_OAUTH_MASTER_KEY", _master_key_b64())
        reset_key_provider_cache()
        create_user("alice", "alice-password-1")
        enroll = enroll_totp("alice")
        secret = enroll["secret"]
        confirm_totp("alice", _totp_code(secret, at=time.time()), at=time.time())
        with sqlite3.connect(oauth_env) as conn:
            stored_totp = conn.execute(
                "SELECT totp_secret FROM oauth_users WHERE username = 'alice'"
            ).fetchone()[0]
        assert stored_totp.startswith("kp1:local:")
        assert secret not in stored_totp

        auth = _TestPasskey()
        begin = begin_passkey_registration("alice", rp_id="testserver")
        finish_passkey_registration(
            "alice", auth.registration(begin["challenge"]),
            origin="http://testserver", rp_id="testserver", name="Key",
        )
        with sqlite3.connect(oauth_env) as conn:
            stored_pk = conn.execute(
                "SELECT public_key FROM oauth_webauthn_credentials"
            ).fetchone()[0]
        assert stored_pk.startswith("kp1:local:")
        login = begin_passkey_authentication("alice", rp_id="testserver")
        result = finish_passkey_authentication(
            auth.assertion(login["challenge"], counter=1),
            origin="http://testserver", rp_id="testserver",
        )
        assert result["user"]["username"] == "alice"

        token, _jti, _ttl = _issue_access_token(
            subject="alice", client_id="local-agent",
            scopes=["mcp:read"], resource=RESOURCE, issuer=ISSUER,
        )
        claims = validate_jwt_access_token(token, expected_issuer=ISSUER)
        assert claims["sub"] == "alice"
        with sqlite3.connect(oauth_env) as conn:
            row = conn.execute(
                "SELECT provider, private_pem FROM oauth_signing_keys "
                "WHERE active = 1"
            ).fetchone()
        assert row[0] == "local"
        assert row[1].startswith("kp1:local:")
        assert "BEGIN PRIVATE KEY" not in row[1]
        status = auth_server_status()
        assert status["key_provider"]["name"] == "local"
        assert status["key_provider"]["secret_encryption"] is True

        # CLI status reports provider metadata without secrets.
        env = {
            **os.environ, "JAMBU_OAUTH_DB": str(oauth_env),
            "JAMBU_OAUTH_MASTER_KEY": _master_key_b64(),
        }
        cli = subprocess.run(
            [sys.executable, "-m", "backend.mcp_oauth_server", "status"],
            capture_output=True, text=True, timeout=30, env=env,
        )
        assert cli.returncode == 0, cli.stderr
        parsed = json.loads(cli.stdout)
        assert parsed["key_provider"]["kind"] == "local"
        assert parsed["key_provider"]["secret_encryption"] is True

    def test_legacy_plaintext_data_still_readable_after_enabling_master_key(
        self, client, oauth_env, monkeypatch,
    ):
        from backend.core.key_provider import reset_key_provider_cache
        from backend.mcp_oauth import validate_jwt_access_token
        from backend.mcp_oauth_server import (
            _issue_access_token,
            _totp_code,
            begin_passkey_authentication,
            begin_passkey_registration,
            confirm_totp,
            create_user,
            enroll_totp,
            finish_passkey_authentication,
            finish_passkey_registration,
        )

        create_user("alice", "alice-password-1")
        create_user("bob", "bob-password-2")
        plain_totp = enroll_totp("bob")
        token_plain, _, _ = _issue_access_token(
            subject="alice", client_id="local-agent",
            scopes=["mcp:read"], resource=RESOURCE, issuer=ISSUER,
        )
        auth = _TestPasskey()
        begin = begin_passkey_registration("alice", rp_id="testserver")
        finish_passkey_registration(
            "alice", auth.registration(begin["challenge"]),
            origin="http://testserver", rp_id="testserver", name="Legacy Key",
        )
        with sqlite3.connect(oauth_env) as conn:
            assert conn.execute(
                "SELECT totp_secret FROM oauth_users WHERE username = 'bob'"
            ).fetchone()[0] == plain_totp["secret"]
            assert not conn.execute(
                "SELECT private_pem FROM oauth_signing_keys WHERE active = 1"
            ).fetchone()[0].startswith("kp1:")
            assert not conn.execute(
                "SELECT public_key FROM oauth_webauthn_credentials"
            ).fetchone()[0].startswith("kp1:")

        monkeypatch.setenv("JAMBU_OAUTH_MASTER_KEY", _master_key_b64())
        reset_key_provider_cache()
        confirm_totp(
            "bob", _totp_code(plain_totp["secret"], at=time.time()),
            at=time.time(),
        )
        assert validate_jwt_access_token(
            token_plain, expected_issuer=ISSUER,
        )["sub"] == "alice"
        token_new, _, _ = _issue_access_token(
            subject="alice", client_id="local-agent",
            scopes=["mcp:read"], resource=RESOURCE, issuer=ISSUER,
        )
        assert validate_jwt_access_token(
            token_new, expected_issuer=ISSUER,
        )["sub"] == "alice"
        login = begin_passkey_authentication("alice", rp_id="testserver")
        result = finish_passkey_authentication(
            auth.assertion(login["challenge"], counter=1),
            origin="http://testserver", rp_id="testserver",
        )
        assert result["user"]["username"] == "alice"

    def test_master_key_rotation_reencrypt_tooling(
        self, client, oauth_env, monkeypatch,
    ):
        from backend.core.key_provider import (
            KeyProviderError,
            reset_key_provider_cache,
        )
        from backend.mcp_oauth import validate_jwt_access_token
        from backend.mcp_oauth_server import (
            _issue_access_token,
            _totp_code,
            _unprotect_secret,
            auth_server_status,
            begin_passkey_authentication,
            confirm_totp,
            create_user,
            enroll_totp,
            finish_passkey_authentication,
            reencrypt_oauth_secrets,
        )

        old_key = _master_key_b64()
        new_key = _master_key_b64()
        monkeypatch.setenv("JAMBU_OAUTH_MASTER_KEY", old_key)
        reset_key_provider_cache()
        create_user("alice", "alice-password-1")
        enroll = enroll_totp("alice")
        confirm_totp(
            "alice", _totp_code(enroll["secret"], at=time.time()),
            at=time.time(),
        )
        _stored_pk, auth = _register_and_login_passkey(oauth_env, create=False)
        token_old, _, _ = _issue_access_token(
            subject="alice", client_id="local-agent",
            scopes=["mcp:read"], resource=RESOURCE, issuer=ISSUER,
        )
        assert validate_jwt_access_token(
            token_old, expected_issuer=ISSUER,
        )["sub"] == "alice"
        with sqlite3.connect(oauth_env) as conn:
            snapshot = {
                "totp": conn.execute(
                    "SELECT totp_secret FROM oauth_users WHERE username='alice'"
                ).fetchone()[0],
                "webauthn": conn.execute(
                    "SELECT public_key FROM oauth_webauthn_credentials"
                ).fetchone()[0],
                "signing": conn.execute(
                    "SELECT private_pem FROM oauth_signing_keys WHERE active=1"
                ).fetchone()[0],
            }
        for value in snapshot.values():
            assert value.startswith("kp1:local:")
        assert (
            auth_server_status()["key_provider"]["previous_master_key_configured"]
            is False
        )

        monkeypatch.setenv("JAMBU_OAUTH_MASTER_KEY", new_key)
        monkeypatch.setenv("JAMBU_OAUTH_MASTER_KEY_PREVIOUS", old_key)
        reset_key_provider_cache()
        status = auth_server_status()["key_provider"]
        assert status["previous_master_key_configured"] is True
        assert status["secret_encryption"] is True
        dry = reencrypt_oauth_secrets(dry_run=True)
        assert dry == {
            "totp_secrets": 1, "webauthn_credentials": 1,
            "signing_keys": 1, "changed": 3, "dry_run": True,
            "provider": "local",
        }
        with sqlite3.connect(oauth_env) as conn:
            assert conn.execute(
                "SELECT totp_secret FROM oauth_users WHERE username='alice'"
            ).fetchone()[0] == snapshot["totp"]
            assert conn.execute(
                "SELECT public_key FROM oauth_webauthn_credentials"
            ).fetchone()[0] == snapshot["webauthn"]
            assert conn.execute(
                "SELECT private_pem FROM oauth_signing_keys WHERE active=1"
            ).fetchone()[0] == snapshot["signing"]

        env = {
            **os.environ,
            "JAMBU_OAUTH_DB": str(oauth_env),
            "JAMBU_OAUTH_MASTER_KEY": new_key,
            "JAMBU_OAUTH_MASTER_KEY_PREVIOUS": old_key,
            "JAMBU_OAUTH_KEY_PROVIDER": "local",
        }
        cli = subprocess.run(
            [sys.executable, "-m", "backend.mcp_oauth_server",
             "reencrypt-secrets", "--dry-run"],
            capture_output=True, text=True, timeout=30, env=env,
        )
        assert cli.returncode == 0, cli.stderr
        assert json.loads(cli.stdout)["changed"] == 3

        result = reencrypt_oauth_secrets()
        assert result["changed"] == 3 and result["dry_run"] is False
        with sqlite3.connect(oauth_env) as conn:
            rotated = {
                "totp": conn.execute(
                    "SELECT totp_secret FROM oauth_users WHERE username='alice'"
                ).fetchone()[0],
                "webauthn": conn.execute(
                    "SELECT public_key FROM oauth_webauthn_credentials"
                ).fetchone()[0],
                "signing": conn.execute(
                    "SELECT private_pem FROM oauth_signing_keys WHERE active=1"
                ).fetchone()[0],
            }
        for name, value in rotated.items():
            assert value.startswith("kp1:local:")
            assert value != snapshot[name]

        monkeypatch.delenv("JAMBU_OAUTH_MASTER_KEY_PREVIOUS")
        reset_key_provider_cache()
        assert _unprotect_secret(
            rotated["totp"], context="totp:alice",
        ) == enroll["secret"]
        login = begin_passkey_authentication("alice", rp_id="testserver")
        finish = finish_passkey_authentication(
            auth.assertion(login["challenge"], counter=2),
            origin="http://testserver", rp_id="testserver",
        )
        assert finish["user"]["username"] == "alice"
        token_new, _, _ = _issue_access_token(
            subject="alice", client_id="local-agent",
            scopes=["mcp:read"], resource=RESOURCE, issuer=ISSUER,
        )
        assert validate_jwt_access_token(
            token_new, expected_issuer=ISSUER,
        )["sub"] == "alice"

        monkeypatch.setenv("JAMBU_OAUTH_MASTER_KEY", old_key)
        reset_key_provider_cache()
        with pytest.raises(KeyProviderError):
            _unprotect_secret(rotated["totp"], context="totp:alice")

        monkeypatch.setenv("JAMBU_OAUTH_MASTER_KEY", new_key)
        monkeypatch.delenv("JAMBU_OAUTH_MASTER_KEY")
        reset_key_provider_cache()
        with pytest.raises(KeyProviderError, match="configure current"):
            reencrypt_oauth_secrets()
        monkeypatch.setenv("JAMBU_OAUTH_MASTER_KEY", new_key)
        monkeypatch.setenv("JAMBU_OAUTH_KEY_PROVIDER", "command")
        monkeypatch.setenv("JAMBU_OAUTH_KEY_PROVIDER_COMMAND", "true")
        reset_key_provider_cache()
        with pytest.raises(KeyProviderError, match="requires the local"):
            reencrypt_oauth_secrets()


def pyjwt_rsa_public(jwk: dict):
    import jwt as pyjwt

    return pyjwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(jwk))


class TestExternalKeyProviders:
    def test_command_kms_plugin_end_to_end(
        self, client, oauth_env, monkeypatch, tmp_path,
    ):
        from backend.core.key_provider import reset_key_provider_cache
        from backend.mcp_oauth import validate_jwt_access_token
        from backend.mcp_oauth_server import (
            _totp_code,
            auth_server_status,
            confirm_totp,
            create_user,
            enroll_totp,
            rotate_signing_key,
        )

        script = tmp_path / "fake_kms.py"
        script.write_text(FAKE_KMS_SCRIPT, encoding="utf-8")
        state_file = tmp_path / "fake_kms_state.json"
        monkeypatch.setenv("JAMBU_OAUTH_KEY_PROVIDER", "command")
        monkeypatch.setenv(
            "JAMBU_OAUTH_KEY_PROVIDER_COMMAND",
            shlex.join([sys.executable, str(script)]),
        )
        monkeypatch.setenv("JAMBU_OAUTH_KEY_PROVIDER_NAME", "fake-kms")
        monkeypatch.setenv("FAKE_KMS_STATE", str(state_file))
        monkeypatch.setenv("FAKE_KMS_SECRET", "fake-kms-secret-material")
        reset_key_provider_cache()

        create_user("alice", "alice-password-1")
        enroll = enroll_totp("alice")
        confirm_totp(
            "alice", _totp_code(enroll["secret"], at=time.time()),
            at=time.time(),
        )
        with sqlite3.connect(oauth_env) as conn:
            stored_totp = conn.execute(
                "SELECT totp_secret FROM oauth_users WHERE username = 'alice'"
            ).fetchone()[0]
        assert stored_totp.startswith("kp1:fake-kms:")
        assert enroll["secret"] not in stored_totp
        stored_pk, _ = _register_and_login_passkey(oauth_env, create=False)
        assert stored_pk.startswith("kp1:fake-kms:")

        token_res = client.post("/oauth/token", data={
            "grant_type": "client_credentials",
            "client_id": "confidential-agent",
            "client_secret": "top-secret",
            "scope": "mcp:read mcp:tools",
            "resource": RESOURCE,
        })
        assert token_res.status_code == 200, token_res.text
        token1 = token_res.json()["access_token"]
        assert validate_jwt_access_token(
            token1, expected_issuer=ISSUER,
        )["client_id"] == "confidential-agent"
        with sqlite3.connect(oauth_env) as conn:
            row = conn.execute(
                "SELECT provider, private_pem FROM oauth_signing_keys "
                "WHERE active = 1"
            ).fetchone()
        assert row[0] == "fake-kms"
        assert row[1].startswith("kms:")
        assert "BEGIN PRIVATE KEY" not in row[1]
        state = json.loads(state_file.read_text(encoding="utf-8"))
        assert state["keys"]
        assert "BEGIN PRIVATE KEY" in next(iter(state["keys"].values()))

        status = auth_server_status()
        assert status["key_provider"]["kind"] == "command"
        assert status["key_provider"]["name"] == "fake-kms"
        assert status["key_provider"]["secret_encryption"] is True
        rotated = rotate_signing_key(grace_seconds=3600)
        assert rotated["provider"] == "fake-kms"
        assert rotated["new_kid"].startswith("kms-")
        assert rotated["new_kid"] != row[1].split(":", 1)[1]
        jwks = client.get("/oauth/jwks.json").json()["keys"]
        assert {key["kid"] for key in jwks} >= {
            rotated["new_kid"], row[1].split(":", 1)[1],
        }
        token2_res = client.post("/oauth/token", data={
            "grant_type": "client_credentials",
            "client_id": "confidential-agent",
            "client_secret": "top-secret",
            "scope": "mcp:read",
            "resource": RESOURCE,
        })
        assert token2_res.status_code == 200, token2_res.text
        token2 = token2_res.json()["access_token"]
        assert validate_jwt_access_token(
            token1, expected_issuer=ISSUER,
        )["client_id"] == "confidential-agent"
        assert validate_jwt_access_token(
            token2, expected_issuer=ISSUER,
        )["client_id"] == "confidential-agent"

    def test_aws_kms_provider_create_sign_encrypt_and_errors(
        self, monkeypatch,
    ):
        import types

        from backend.core import key_provider as kp

        fake = FakeAwsKmsClient()
        provider = kp.AwsKmsKeyProvider(
            client=fake, region="us-test-1",
            endpoint_url="https://kms.test",
            encryption_key_id=fake.symmetric_key_id,
        )
        assert provider.name == "aws-kms" and provider.kind == "aws-kms"
        assert provider.encrypts_secrets is True
        assert provider.status() == {
            "name": "aws-kms", "kind": "aws-kms",
            "secret_encryption": True, "region": "us-test-1",
            "endpoint_configured": True,
            "encryption_key_configured": True, "timeout": 15.0,
        }
        kid, key_ref, jwk = provider.create_rsa_signing_key()
        assert kid.startswith("jambu-") and jwk["kid"] == kid
        assert jwk["kty"] == "RSA" and jwk["alg"] == "RS256"
        assert jwk["use"] == "sig"
        assert key_ref.startswith("arn:aws:kms:") and key_ref in fake.keys
        assert "PRIVATE" not in key_ref
        signing_input = b"eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJhbGljZSJ9"
        signature = provider.sign_rs256(
            key_ref=key_ref, kid=kid, signing_input=signing_input,
        )
        pyjwt_rsa_public(jwk).verify(
            signature, signing_input, padding.PKCS1v15(), hashes.SHA256(),
        )
        create_call = next(
            kwargs for op, kwargs in fake.calls if op == "create_key"
        )
        assert create_call["KeySpec"] == "RSA_2048"
        assert create_call["KeyUsage"] == "SIGN_VERIFY"
        sign_call = next(
            kwargs for op, kwargs in fake.calls if op == "sign"
        )
        assert sign_call["MessageType"] == "RAW"
        assert sign_call["SigningAlgorithm"] == "RSASSA_PKCS1_V1_5_SHA_256"

        token1 = provider.encrypt_secret("totp-secret", context="totp:alice")
        token2 = provider.encrypt_secret("totp-secret", context="totp:alice")
        assert token1 != token2
        assert provider.decrypt_secret(token1, context="totp:alice") == (
            "totp-secret"
        )
        encrypt_call = next(
            kwargs for op, kwargs in fake.calls if op == "encrypt"
        )
        assert encrypt_call["KeyId"] == fake.symmetric_key_id
        assert encrypt_call["EncryptionContext"] == {
            "jambu-context": "totp:alice",
        }
        with pytest.raises(kp.KeyProviderError, match="decrypt failed"):
            provider.decrypt_secret(token1, context="totp:bob")
        with pytest.raises(kp.KeyProviderError, match="invalid AWS KMS ciphertext"):
            provider.decrypt_secret("é", context="x")
        with pytest.raises(kp.KeyProviderError, match="exceeds 4096"):
            provider.encrypt_secret("x" * 4097, context="x")

        no_enc = kp.AwsKmsKeyProvider(client=fake)
        assert no_enc.encrypts_secrets is False
        assert no_enc.status()["encryption_key_configured"] is False
        with pytest.raises(kp.KeyProviderError, match="AWS_KMS_KEY_ID"):
            no_enc.encrypt_secret("x", context="x")
        with pytest.raises(kp.KeyProviderError, match="AWS_KMS_KEY_ID"):
            no_enc.decrypt_secret(token1, context="totp:alice")

        fake.fail_operation = "sign"
        with pytest.raises(
            kp.KeyProviderError,
            match="AWS KMS sign failed: AccessDeniedException",
        ):
            provider.sign_rs256(
                key_ref=key_ref, kid=kid, signing_input=b"payload",
            )
        fake.fail_operation = None
        with pytest.raises(kp.KeyProviderError, match="reference is empty"):
            provider.sign_rs256(key_ref="", kid=kid, signing_input=b"x")
        with pytest.raises(kp.KeyProviderError, match="must be bytes"):
            provider.sign_rs256(
                key_ref=key_ref, kid=kid, signing_input="not-bytes",  # type: ignore[arg-type]
            )
        with pytest.raises(kp.KeyProviderError, match="plaintext must be"):
            provider.encrypt_secret(b"bytes", context="x")  # type: ignore[arg-type]

        # Malformed/invalid KMS responses are rejected cleanly.
        bad = FakeAwsKmsClient()
        bad.create_key_response_override = {"KeyMetadata": {}}
        with pytest.raises(kp.KeyProviderError, match="missing key id"):
            kp.AwsKmsKeyProvider(client=bad).create_rsa_signing_key()
        bad = FakeAwsKmsClient()
        bad.create_key_response_override = ["not", "dict"]
        with pytest.raises(kp.KeyProviderError, match="invalid response"):
            kp.AwsKmsKeyProvider(client=bad).create_rsa_signing_key()
        bad = FakeAwsKmsClient()
        bad.create_key_response_override = {"KeyMetadata": {
            "Arn": "arn:aws:kms:test:1:key/x", "KeySpec": "ECC_NIST_P256",
        }}
        with pytest.raises(kp.KeyProviderError, match="unsupported key spec"):
            kp.AwsKmsKeyProvider(client=bad).create_rsa_signing_key()
        bad = FakeAwsKmsClient()
        bad.public_key_override = {}
        with pytest.raises(kp.KeyProviderError, match="missing PublicKey"):
            kp.AwsKmsKeyProvider(client=bad).create_rsa_signing_key()
        bad = FakeAwsKmsClient()
        bad.public_key_override = {"PublicKey": b"bad-der"}
        with pytest.raises(kp.KeyProviderError, match="invalid public key"):
            kp.AwsKmsKeyProvider(client=bad).create_rsa_signing_key()
        ec_spki = ec.generate_private_key(ec.SECP256R1()).public_key(
        ).public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        bad = FakeAwsKmsClient()
        bad.public_key_override = {"PublicKey": ec_spki}
        with pytest.raises(kp.KeyProviderError, match="not an RSA key"):
            kp.AwsKmsKeyProvider(client=bad).create_rsa_signing_key()
        bad = FakeAwsKmsClient()
        bad.sign_response_override = {"Signature": b""}
        with pytest.raises(kp.KeyProviderError, match="empty signature"):
            kp.AwsKmsKeyProvider(client=bad).sign_rs256(
                key_ref="arn:key", kid="kid", signing_input=b"x",
            )
        bad = FakeAwsKmsClient()
        bad.encrypt_response_override = {}
        with pytest.raises(kp.KeyProviderError, match="missing CiphertextBlob"):
            kp.AwsKmsKeyProvider(
                client=bad, encryption_key_id=fake.symmetric_key_id,
            ).encrypt_secret("x", context="x")
        bad = FakeAwsKmsClient()
        bad.decrypt_response_override = {}
        with pytest.raises(kp.KeyProviderError, match="missing Plaintext"):
            kp.AwsKmsKeyProvider(
                client=bad, encryption_key_id=fake.symmetric_key_id,
            ).decrypt_secret(token1, context="totp:alice")
        bad = FakeAwsKmsClient()
        bad.decrypt_response_override = {"Plaintext": b"\xff"}
        with pytest.raises(kp.KeyProviderError, match="not UTF-8"):
            kp.AwsKmsKeyProvider(
                client=bad, encryption_key_id=fake.symmetric_key_id,
            ).decrypt_secret(token1, context="totp:alice")
        with pytest.raises(kp.KeyProviderError, match="missing operation"):
            kp.AwsKmsKeyProvider(client=object()).sign_rs256(
                key_ref="arn:key", kid="kid", signing_input=b"x",
            )

        # Optional boto3 client factory configuration, missing dependency and
        # client construction errors.
        seen = {}
        fake_boto3 = types.ModuleType("boto3")

        def fake_client(service, **kwargs):
            seen["service"] = service
            seen["kwargs"] = kwargs
            return fake

        fake_boto3.client = fake_client
        botocore_mod = types.ModuleType("botocore")
        config_mod = types.ModuleType("botocore.config")

        class FakeConfig:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

        config_mod.Config = FakeConfig
        botocore_mod.config = config_mod
        botocore_mod.config = config_mod
        monkeypatch.setitem(sys.modules, "boto3", fake_boto3)
        monkeypatch.setitem(sys.modules, "botocore", botocore_mod)
        monkeypatch.setitem(sys.modules, "botocore.config", config_mod)
        created = kp._create_aws_kms_client(
            region_name="us-east-1", endpoint_url="https://kms.example",
            timeout=5.0,
        )
        assert created is fake and seen["service"] == "kms"
        assert seen["kwargs"]["region_name"] == "us-east-1"
        assert seen["kwargs"]["endpoint_url"] == "https://kms.example"
        assert seen["kwargs"]["config"].kwargs == {
            "connect_timeout": 5.0, "read_timeout": 5.0,
            "retries": {"max_attempts": 1},
        }

        def boom_client(service, **kwargs):
            raise RuntimeError("client boom")

        fake_boto3.client = boom_client
        with pytest.raises(
            kp.KeyProviderError, match="cannot create AWS KMS client",
        ):
            kp._create_aws_kms_client()
        with monkeypatch.context() as mp:
            mp.setitem(sys.modules, "boto3", None)
            mp.setitem(sys.modules, "botocore", None)
            mp.setitem(sys.modules, "botocore.config", None)
            with pytest.raises(kp.KeyProviderError, match="boto3"):
                kp._create_aws_kms_client()

    def test_aws_kms_provider_end_to_end(
        self, client, oauth_env, monkeypatch,
    ):
        from backend.core import key_provider as kp
        from backend.mcp_oauth import validate_jwt_access_token
        from backend.mcp_oauth_server import (
            _totp_code,
            auth_server_status,
            confirm_totp,
            create_user,
            enroll_totp,
            rotate_signing_key,
        )

        fake = FakeAwsKmsClient(
            symmetric_key_id="arn:aws:kms:us-test-1:123456789012:key/sym",
        )
        factory_calls = []

        def fake_factory(**kwargs):
            factory_calls.append(kwargs)
            return fake

        monkeypatch.setattr(kp, "_create_aws_kms_client", fake_factory)
        monkeypatch.setenv("JAMBU_OAUTH_KEY_PROVIDER", "aws-kms")
        monkeypatch.setenv(
            "JAMBU_OAUTH_KEY_PROVIDER_AWS_KMS_REGION", "us-test-1",
        )
        monkeypatch.setenv(
            "JAMBU_OAUTH_KEY_PROVIDER_AWS_KMS_ENDPOINT_URL",
            "https://kms.example.test",
        )
        monkeypatch.setenv(
            "JAMBU_OAUTH_KEY_PROVIDER_AWS_KMS_KEY_ID", fake.symmetric_key_id,
        )
        monkeypatch.setenv("JAMBU_OAUTH_KEY_PROVIDER_TIMEOUT", "7")
        kp.reset_key_provider_cache()

        create_user("alice", "alice-password-1")
        enroll = enroll_totp("alice")
        confirm_totp(
            "alice", _totp_code(enroll["secret"], at=time.time()),
            at=time.time(),
        )
        with sqlite3.connect(oauth_env) as conn:
            stored_totp = conn.execute(
                "SELECT totp_secret FROM oauth_users WHERE username = 'alice'"
            ).fetchone()[0]
        assert stored_totp.startswith("kp1:aws-kms:")
        assert enroll["secret"] not in stored_totp
        stored_pk, _ = _register_and_login_passkey(oauth_env, create=False)
        assert stored_pk.startswith("kp1:aws-kms:")
        assert any(op == "encrypt" for op, _kw in fake.calls)

        token_res = client.post("/oauth/token", data={
            "grant_type": "client_credentials",
            "client_id": "confidential-agent",
            "client_secret": "top-secret",
            "scope": "mcp:read mcp:tools",
            "resource": RESOURCE,
        })
        assert token_res.status_code == 200, token_res.text
        token1 = token_res.json()["access_token"]
        assert validate_jwt_access_token(
            token1, expected_issuer=ISSUER,
        )["client_id"] == "confidential-agent"
        with sqlite3.connect(oauth_env) as conn:
            row = conn.execute(
                "SELECT kid, provider, private_pem FROM oauth_signing_keys "
                "WHERE active = 1"
            ).fetchone()
        old_kid, provider_name, key_ref = row
        assert provider_name == "aws-kms"
        assert key_ref.startswith("arn:aws:kms:us-test-1:")
        assert key_ref in fake.keys
        assert "BEGIN PRIVATE KEY" not in key_ref
        assert any(op == "sign" and kw["KeyId"] == key_ref for op, kw in fake.calls)

        status = auth_server_status()["key_provider"]
        assert status["name"] == "aws-kms" and status["kind"] == "aws-kms"
        assert status["secret_encryption"] is True
        assert status["region"] == "us-test-1"
        assert status["endpoint_configured"] is True
        assert status["encryption_key_configured"] is True
        assert status["timeout"] == 7.0
        assert factory_calls == [{
            "region_name": "us-test-1",
            "endpoint_url": "https://kms.example.test",
            "timeout": 7.0,
        }]

        rotated = rotate_signing_key(grace_seconds=3600)
        assert rotated["provider"] == "aws-kms"
        assert rotated["new_kid"].startswith("jambu-")
        assert rotated["new_kid"] != old_kid
        jwks = client.get("/oauth/jwks.json").json()["keys"]
        assert {key["kid"] for key in jwks} >= {
            old_kid, rotated["new_kid"],
        }
        token2_res = client.post("/oauth/token", data={
            "grant_type": "client_credentials",
            "client_id": "confidential-agent",
            "client_secret": "top-secret",
            "scope": "mcp:read",
            "resource": RESOURCE,
        })
        assert token2_res.status_code == 200, token2_res.text
        token2 = token2_res.json()["access_token"]
        assert validate_jwt_access_token(
            token1, expected_issuer=ISSUER,
        )["client_id"] == "confidential-agent"
        assert validate_jwt_access_token(
            token2, expected_issuer=ISSUER,
        )["client_id"] == "confidential-agent"

        # CLI status reports AWS KMS metadata without requiring boto3/network.
        env = {
            **os.environ, "JAMBU_OAUTH_DB": str(oauth_env),
            "JAMBU_OAUTH_KEY_PROVIDER": "aws-kms",
            "JAMBU_OAUTH_KEY_PROVIDER_AWS_KMS_REGION": "us-test-1",
            "JAMBU_OAUTH_KEY_PROVIDER_AWS_KMS_KEY_ID": fake.symmetric_key_id,
        }
        cli = subprocess.run(
            [sys.executable, "-m", "backend.mcp_oauth_server", "status"],
            capture_output=True, text=True, timeout=30, env=env,
        )
        assert cli.returncode == 0, cli.stderr
        parsed = json.loads(cli.stdout)
        assert parsed["key_provider"]["kind"] == "aws-kms"
        assert parsed["key_provider"]["secret_encryption"] is True
        assert parsed["key_provider"]["region"] == "us-test-1"

    def test_module_plugin_loader_and_invalid_configuration(
        self, monkeypatch, tmp_path,
    ):
        from backend.core import key_provider as kp

        plugin = tmp_path / "my_kms_plugin.py"
        plugin.write_text(
            "from backend.core.key_provider import LocalKeyProvider\n"
            "class Provider(LocalKeyProvider):\n"
            "    name = 'module-kms'\n"
            "    kind = 'module'\n",
            encoding="utf-8",
        )
        monkeypatch.syspath_prepend(str(tmp_path))
        monkeypatch.setenv("JAMBU_OAUTH_KEY_PROVIDER", "my_kms_plugin:Provider")
        kp.reset_key_provider_cache()
        provider = kp.get_key_provider()
        assert provider.name == "module-kms" and provider.kind == "module"
        assert provider.status()["name"] == "module-kms"

        monkeypatch.setenv("JAMBU_OAUTH_KEY_PROVIDER", "does_not_exist:Thing")
        kp.reset_key_provider_cache()
        with pytest.raises(kp.KeyProviderError, match="cannot import"):
            kp.get_key_provider()
        monkeypatch.setenv("JAMBU_OAUTH_KEY_PROVIDER", "my_kms_plugin:Provider")
        kp.reset_key_provider_cache()
        monkeypatch.setenv("JAMBU_OAUTH_KEY_PROVIDER", "command")
        monkeypatch.delenv("JAMBU_OAUTH_KEY_PROVIDER_COMMAND", raising=False)
        kp.reset_key_provider_cache()
        with pytest.raises(kp.KeyProviderError, match="requires"):
            kp.get_key_provider()
        monkeypatch.setenv("JAMBU_OAUTH_KEY_PROVIDER", "mystery")
        kp.reset_key_provider_cache()
        with pytest.raises(kp.KeyProviderError, match="unknown key provider"):
            kp.get_key_provider()
        kp.reset_key_provider_cache()
