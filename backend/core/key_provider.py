"""Pluggable key and secret provider abstraction for built-in OAuth storage.

Providers supply RS256 signing-key operations (without exposing private keys
to the OAuth server for KMS/HSM plugins) and authenticated encryption for
at-rest secrets (TOTP secrets, WebAuthn credential material). Built-ins:

* ``local`` (default) — generates RSA keys locally, stores PEM in SQLite, and
  encrypts secrets with AES-256-GCM when ``JAMBU_OAUTH_MASTER_KEY`` (32-byte
  base64/hex) or ``JAMBU_OAUTH_MASTER_KEY_FILE`` is configured. Without a
  master key secrets remain legacy plaintext for backwards compatibility.
* ``command`` — runs ``JAMBU_OAUTH_KEY_PROVIDER_COMMAND`` per operation over
  stdin/stdout JSON (see protocol below), suitable for wrapping a KMS/HSM CLI.
* ``module:attr`` — imports a Python class/factory from ``JAMBU_OAUTH_KEY_PROVIDER``
  returning an object implementing the ``KeyProvider`` methods.

Command protocol (one JSON request on stdin, one JSON object on stdout):
  {"op":"create_signing_key"} -> {"kid","key_ref","public_jwk"}
  {"op":"sign_rs256","kid","key_ref","signing_input":b64url}
      -> {"signature":b64url}
  {"op":"encrypt","context","plaintext":b64url} -> {"ciphertext":"..."}
  {"op":"decrypt","context","ciphertext":"..."} -> {"plaintext":b64url}
"""
from __future__ import annotations

import base64
import hashlib
import importlib
import json
import os
import shlex
import subprocess
import threading
from abc import ABC, abstractmethod
from typing import Any, Optional

import jwt as pyjwt
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ENVELOPE_PREFIX = "kp1:"


class KeyProviderError(RuntimeError):
    """Raised when a key/secret provider is misconfigured or fails."""


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64url_decode(value: str) -> bytes:
    if not isinstance(value, str):
        raise KeyProviderError("expected base64url string")
    try:
        return base64.urlsafe_b64decode(
            (value + "=" * (-len(value) % 4)).encode("ascii")
        )
    except Exception as exc:  # noqa: BLE001 - malformed plugin output
        raise KeyProviderError("invalid base64url value") from exc


def wrap_secret(provider_name: str, token: str) -> str:
    """Wrap opaque provider ciphertext with its provider tag."""
    return f"{ENVELOPE_PREFIX}{provider_name}:{token}"


def unwrap_secret(value: str) -> tuple[Optional[str], str]:
    """Split an envelope into (provider_name, ciphertext) or (None, legacy)."""
    if not isinstance(value, str) or not value.startswith(ENVELOPE_PREFIX):
        return None, value
    rest = value[len(ENVELOPE_PREFIX):]
    name, sep, token = rest.partition(":")
    if not sep or not name or not token:
        raise KeyProviderError("malformed secret envelope")
    return name, token


def _rsa_pair_to_parts(private_key: rsa.RSAPrivateKey) -> tuple[str, dict[str, Any]]:
    public_key = private_key.public_key()
    der = public_key.public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    kid = "jambu-" + hashlib.sha256(der).hexdigest()[:16]
    jwk = json.loads(pyjwt.algorithms.RSAAlgorithm.to_jwk(public_key))
    jwk.update({"kid": kid, "alg": "RS256", "use": "sig"})
    return kid, jwk


class KeyProvider(ABC):
    """Interface implemented by local and external key/secret providers."""

    name: str = "provider"
    kind: str = "abstract"
    encrypts_secrets: bool = True

    @abstractmethod
    def create_rsa_signing_key(self) -> tuple[str, str, dict[str, Any]]:
        """Return ``(kid, key_ref, public_jwk)`` for a new RS256 key."""

    @abstractmethod
    def sign_rs256(
        self, *, key_ref: str, kid: str, signing_input: bytes,
    ) -> bytes:
        """Return an RSASSA-PKCS1-v1_5 SHA-256 signature over *signing_input*."""

    @abstractmethod
    def encrypt_secret(self, plaintext: str, *, context: str) -> str:
        """Encrypt *plaintext* bound to *context* and return opaque ciphertext."""

    @abstractmethod
    def decrypt_secret(self, ciphertext: str, *, context: str) -> str:
        """Decrypt opaque *ciphertext* bound to *context*."""

    def reencrypt_secret(self, ciphertext: str, *, context: str) -> str:
        """Decrypt with current/previous key material and re-encrypt with current."""
        plaintext = self.decrypt_secret(ciphertext, context=context)
        return self.encrypt_secret(plaintext, context=context)

    def status(self) -> dict[str, Any]:
        """Return non-secret status details for /oauth status/CLI."""
        return {
            "name": self.name,
            "kind": self.kind,
            "secret_encryption": bool(self.encrypts_secrets),
        }


class LocalKeyProvider(KeyProvider):
    """Local RSA key generation plus optional AES-256-GCM secret encryption."""

    name = "local"
    kind = "local"

    @staticmethod
    def _decode_master_key(raw: str, *, label: str = "master key") -> bytes:
        text = raw.strip()
        try:
            if len(text) == 64 and all(c in "0123456789abcdefABCDEF" for c in text):
                key = bytes.fromhex(text)
            else:
                key = _b64url_decode(text)
        except KeyProviderError as exc:
            raise KeyProviderError(
                f"{label} must be 32-byte base64/base64url or 64-char hex"
            ) from exc
        if len(key) != 32:
            raise KeyProviderError(f"{label} must decode to exactly 32 bytes")
        return key

    def _master_key(self) -> Optional[bytes]:
        raw = (os.environ.get("JAMBU_OAUTH_MASTER_KEY") or "").strip()
        if raw:
            return self._decode_master_key(raw)
        path = (os.environ.get("JAMBU_OAUTH_MASTER_KEY_FILE") or "").strip()
        if not path:
            return None
        try:
            with open(path, "r", encoding="utf-8") as handle:
                content = handle.read().strip()
        except OSError as exc:
            raise KeyProviderError(f"cannot read master key file: {exc}") from exc
        return self._decode_master_key(content)

    def _previous_master_key(self) -> Optional[bytes]:
        raw = (os.environ.get("JAMBU_OAUTH_MASTER_KEY_PREVIOUS") or "").strip()
        if raw:
            return self._decode_master_key(raw, label="previous master key")
        path = (
            os.environ.get("JAMBU_OAUTH_MASTER_KEY_PREVIOUS_FILE") or ""
        ).strip()
        if not path:
            return None
        try:
            with open(path, "r", encoding="utf-8") as handle:
                content = handle.read().strip()
        except OSError as exc:
            raise KeyProviderError(
                f"cannot read previous master key file: {exc}"
            ) from exc
        return self._decode_master_key(content, label="previous master key")

    @property
    def encrypts_secrets(self) -> bool:
        return self._master_key() is not None

    def encrypt_secret(self, plaintext: str, *, context: str) -> str:
        """Encrypt with AES-256-GCM using the configured master key."""
        key = self._master_key()
        if key is None:
            raise KeyProviderError("local master key is not configured")
        nonce = os.urandom(12)
        ciphertext = AESGCM(key).encrypt(
            nonce, plaintext.encode("utf-8"), context.encode("utf-8"),
        )
        return _b64url_encode(nonce + ciphertext)

    def decrypt_secret(self, ciphertext: str, *, context: str) -> str:
        """Decrypt AES-256-GCM ciphertext bound to the context.

        Tries the current master key first and, if configured, the previous
        master key (for staged master-key rotation). New encryptions always use
        the current key.
        """
        current = self._master_key()
        if current is None:
            raise KeyProviderError("local master key is not configured")
        try:
            raw = _b64url_decode(ciphertext)
            if len(raw) < 12 + 16:
                raise ValueError("ciphertext too short")
        except Exception as exc:  # noqa: BLE001 - malformed token
            raise KeyProviderError("secret decryption failed") from exc
        keys: list[tuple[str, bytes]] = [("current", current)]
        previous = self._previous_master_key()
        if previous is not None:
            keys.append(("previous", previous))
        last_exc: Exception | None = None
        for _label, key in keys:
            try:
                plain = AESGCM(key).decrypt(
                    raw[:12], raw[12:], context.encode("utf-8"),
                )
                return plain.decode("utf-8")
            except Exception as exc:  # noqa: BLE001 - try next key
                last_exc = exc
        raise KeyProviderError("secret decryption failed") from last_exc

    def create_rsa_signing_key(self) -> tuple[str, str, dict[str, Any]]:
        """Generate an RSA key, returning kid, stored key ref and public JWK."""
        private_key = rsa.generate_private_key(
            public_exponent=65537, key_size=2048,
        )
        kid, jwk = _rsa_pair_to_parts(private_key)
        pem = private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode("ascii")
        if self.encrypts_secrets:
            token = self.encrypt_secret(pem, context=f"oauth-signing-key:{kid}")
            key_ref = wrap_secret(self.name, token)
        else:
            key_ref = pem
        return kid, key_ref, jwk

    def sign_rs256(
        self, *, key_ref: str, kid: str, signing_input: bytes,
    ) -> bytes:
        """Sign a JWT signing input with the local RSA key."""
        provider_name, token = unwrap_secret(key_ref)
        if provider_name is None:
            pem = key_ref
        elif provider_name != self.name:
            raise KeyProviderError(
                f"signing key belongs to provider {provider_name!r}, not local"
            )
        else:
            pem = self.decrypt_secret(token, context=f"oauth-signing-key:{kid}")
        try:
            private_key = serialization.load_pem_private_key(
                pem.encode("ascii"), password=None,
            )
        except Exception as exc:  # noqa: BLE001 - malformed key material
            raise KeyProviderError("signing key material is invalid") from exc
        if not isinstance(private_key, rsa.RSAPrivateKey):
            raise KeyProviderError("signing key is not an RSA private key")
        return private_key.sign(
            signing_input, padding.PKCS1v15(), hashes.SHA256(),
        )

    def status(self) -> dict[str, Any]:
        """Return non-secret local provider status."""
        enabled = self.encrypts_secrets
        return {
            "name": self.name,
            "kind": self.kind,
            "secret_encryption": enabled,
            "master_key_configured": enabled,
            "previous_master_key_configured": bool(
                (os.environ.get("JAMBU_OAUTH_MASTER_KEY_PREVIOUS") or "").strip()
                or (os.environ.get("JAMBU_OAUTH_MASTER_KEY_PREVIOUS_FILE") or "").strip()
            ),
        }


class CommandKeyProvider(KeyProvider):
    """JSON-over-stdin/stdout external provider for KMS/HSM CLI wrappers."""

    kind = "command"
    encrypts_secrets = True

    def __init__(self, command: list[str], *, name: Optional[str] = None):
        if not command:
            raise KeyProviderError("key provider command is empty")
        self.command = list(command)
        self.name = (
            (name or os.environ.get("JAMBU_OAUTH_KEY_PROVIDER_NAME") or "command")
            .strip()
        ) or "command"
        try:
            self.timeout = max(
                1.0,
                float((os.environ.get("JAMBU_OAUTH_KEY_PROVIDER_TIMEOUT") or "15").strip()),
            )
        except ValueError:
            self.timeout = 15.0

    def _call(self, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            proc = subprocess.run(
                self.command, input=json.dumps(payload), capture_output=True,
                text=True, timeout=self.timeout, check=False,
            )
        except Exception as exc:  # noqa: BLE001 - exec/timeout failure
            raise KeyProviderError(f"key provider command failed: {exc}") from exc
        if proc.returncode != 0:
            detail = (proc.stderr or "").strip()[:300]
            raise KeyProviderError(
                f"key provider command exited {proc.returncode}: {detail}"
            )
        if len(proc.stdout) > 1024 * 1024:
            raise KeyProviderError("key provider response too large")
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            raise KeyProviderError("key provider returned invalid JSON") from exc
        if not isinstance(data, dict):
            raise KeyProviderError("key provider response must be an object")
        return data

    def create_rsa_signing_key(self) -> tuple[str, str, dict[str, Any]]:
        """Ask the external command to create a signing key."""
        data = self._call({"op": "create_signing_key"})
        kid = data.get("kid")
        key_ref = data.get("key_ref")
        jwk = data.get("public_jwk")
        if not isinstance(kid, str) or not kid:
            raise KeyProviderError("key provider missing kid")
        if not isinstance(key_ref, str) or not key_ref:
            raise KeyProviderError("key provider missing key_ref")
        if not isinstance(jwk, dict):
            raise KeyProviderError("key provider missing public_jwk")
        return kid, key_ref, jwk

    def sign_rs256(
        self, *, key_ref: str, kid: str, signing_input: bytes,
    ) -> bytes:
        """Request an RS256 signature from the external command."""
        data = self._call({
            "op": "sign_rs256", "kid": kid, "key_ref": key_ref,
            "signing_input": _b64url_encode(signing_input),
        })
        signature = data.get("signature")
        if not isinstance(signature, str):
            raise KeyProviderError("key provider missing signature")
        return _b64url_decode(signature)

    def encrypt_secret(self, plaintext: str, *, context: str) -> str:
        """Request secret encryption from the external command."""
        data = self._call({
            "op": "encrypt", "context": context,
            "plaintext": _b64url_encode(plaintext.encode("utf-8")),
        })
        ciphertext = data.get("ciphertext")
        if not isinstance(ciphertext, str) or not ciphertext:
            raise KeyProviderError("key provider missing ciphertext")
        return ciphertext

    def decrypt_secret(self, ciphertext: str, *, context: str) -> str:
        """Request secret decryption from the external command."""
        data = self._call({
            "op": "decrypt", "context": context, "ciphertext": ciphertext,
        })
        plaintext = data.get("plaintext")
        if not isinstance(plaintext, str):
            raise KeyProviderError("key provider missing plaintext")
        try:
            return _b64url_decode(plaintext).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise KeyProviderError("key provider plaintext is not UTF-8") from exc

    def status(self) -> dict[str, Any]:
        """Return non-secret command provider status."""
        return {
            "name": self.name,
            "kind": self.kind,
            "secret_encryption": True,
            "command_configured": True,
            "timeout": self.timeout,
        }


_PROVIDER_LOCK = threading.Lock()
_PROVIDER_CACHE: dict[str, KeyProvider] = {}


def _provider_config_key() -> str:
    return "|".join(
        (os.environ.get(name) or "").strip()
        for name in (
            "JAMBU_OAUTH_KEY_PROVIDER",
            "JAMBU_OAUTH_KEY_PROVIDER_COMMAND",
            "JAMBU_OAUTH_KEY_PROVIDER_NAME",
            "JAMBU_OAUTH_KEY_PROVIDER_TIMEOUT",
        )
    )


def validate_key_provider(provider: Any) -> KeyProvider:
    """Validate duck-typed provider objects returned by plugins."""
    if provider is None:
        raise KeyProviderError("key provider is None")
    for method in (
        "create_rsa_signing_key", "sign_rs256", "encrypt_secret",
        "decrypt_secret",
    ):
        if not callable(getattr(provider, method, None)):
            raise KeyProviderError(
                f"key provider missing required method: {method}"
            )
    if not isinstance(getattr(provider, "name", None), str) or not provider.name:
        raise KeyProviderError("key provider must define a non-empty name")
    return provider


def _provider_from_module(spec: str) -> KeyProvider:
    module_name, sep, attr = spec.partition(":")
    if not sep or not module_name or not attr:
        raise KeyProviderError(
            "key provider must be 'local', 'command', or 'module:attr'"
        )
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:  # noqa: BLE001 - import failure
        raise KeyProviderError(f"cannot import key provider module: {exc}") from exc
    obj = getattr(module, attr, None)
    if obj is None:
        raise KeyProviderError(f"key provider attribute not found: {attr}")
    try:
        provider = obj() if callable(obj) else obj
    except Exception as exc:  # noqa: BLE001 - factory failure
        raise KeyProviderError(f"key provider factory failed: {exc}") from exc
    return validate_key_provider(provider)


def _create_provider() -> KeyProvider:
    raw = (os.environ.get("JAMBU_OAUTH_KEY_PROVIDER") or "local").strip()
    lowered = raw.lower()
    if not raw or lowered == "local":
        return LocalKeyProvider()
    if lowered == "command":
        command_raw = (os.environ.get("JAMBU_OAUTH_KEY_PROVIDER_COMMAND") or "").strip()
        if not command_raw:
            raise KeyProviderError(
                "JAMBU_OAUTH_KEY_PROVIDER=command requires "
                "JAMBU_OAUTH_KEY_PROVIDER_COMMAND"
            )
        return CommandKeyProvider(shlex.split(command_raw))
    if ":" in raw:
        return _provider_from_module(raw)
    raise KeyProviderError(
        f"unknown key provider {raw!r}; use 'local', 'command', or 'module:attr'"
    )


def get_key_provider() -> KeyProvider:
    """Return the configured (cached) key/secret provider."""
    config_key = _provider_config_key()
    with _PROVIDER_LOCK:
        cached = _PROVIDER_CACHE.get(config_key)
        if cached is not None:
            return cached
        provider = validate_key_provider(_create_provider())
        _PROVIDER_CACHE[config_key] = provider
        return provider


def reset_key_provider_cache() -> None:
    """Clear cached provider instances (tests and reloads)."""
    with _PROVIDER_LOCK:
        _PROVIDER_CACHE.clear()
