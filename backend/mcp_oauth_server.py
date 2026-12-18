"""Built-in OAuth 2.1 authorization server for local/single-host MCP.

This completes the OAuth surface advertised by ``/.well-known/oauth-authorization-server``
and ``/.well-known/oauth-protected-resource``:

* ``GET/POST /oauth/authorize`` — PKCE-required (S256) authorization-code flow
  with an HTML login/consent form (POST ``action=login`` then
  ``decision=approve|deny``). Set ``JAMBU_OAUTH_AUTO_APPROVE=1`` for explicit
  local automation (login still applies when user accounts exist).
* ``POST /oauth/token`` — ``authorization_code`` (PKCE verifier, RFC 8707
  ``resource`` audience), ``refresh_token`` (rotation), ``client_credentials``.
* ``POST /oauth/revoke`` — revokes access-token JTIs or refresh tokens.
* ``GET /oauth/jwks.json`` — public signing key(s), including rotated keys in
  their grace window.

Clients resolve from ``JAMBU_OAUTH_CLIENTS`` (JSON map of pre-registered
clients) or Client ID Metadata Documents (HTTPS client_id URL, CIMD).
Authorization codes, refresh tokens, revocation entries and users are stored in
SQLite (``JAMBU_OAUTH_DB`` / task DB / engine DB path) so they survive worker
restarts. Access tokens are JWTs signed with RS256 using a persistent key in
SQLite (or a pinned ``JAMBU_MCP_OAUTH_SIGNING_KEY`` PEM) — or HS256 when
``JAMBU_MCP_OAUTH_SECRET`` is configured; the resource-server validator accepts
the same keys and two servers in one process validate them out of the box.

**Users/identity:** with no accounts configured the server keeps the legacy
single-operator subject (``JAMBU_OAUTH_SUBJECT`` / ``local-user``). Creating
any user (via ``JAMBU_OAUTH_USERS`` bootstrap JSON or the CLI) switches
authorization to signed HttpOnly session-cookie login with PBKDF2-HMAC-SHA256
password hashes; tokens carry the authenticated username as ``sub``.
**Key rotation:** ``rotate_signing_key()`` / ``python -m
backend.mcp_oauth_server rotate-key`` retires the current key with a grace
window (default 7 days) while new tokens use the new key; optional lazy
rotation via ``JAMBU_OAUTH_KEY_ROTATE_DAYS``. Multi-tenant deployments can
still delegate to an external issuer via ``JAMBU_MCP_ISSUER``.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import hmac
import html
import json
import logging
import math
import os
import re
import secrets
import smtplib
import sqlite3
import ssl
import sys
import threading
import time
from contextlib import contextmanager
from email.message import EmailMessage
from typing import Any, Optional, Sequence
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from backend.core.captcha import (
    CaptchaError,
    captcha_from_env,
    captcha_status,
    parse_captcha_policy_from_env,
    render_captcha,
    verify_captcha,
)
from backend.core.edge_auth import (
    EdgeAuthError,
    edge_auth_from_env,
    edge_context_from_headers,
)
from backend.core.fido_mds import (
    MDS3_DEFAULT_URL,
    Mds3Client,
    MdsError,
    enforce_mds_policy,
    normalize_aaguid,
    parse_attestation_types,
)
from backend.core.key_provider import (
    KeyProviderError,
    get_key_provider,
    reset_key_provider_cache,
    unwrap_secret,
    wrap_secret,
)
from backend.core.redis_rate_limit import (
    RedisRateLimitBackend,
    RedisRateLimitError,
)
from backend.mcp_oauth import (
    canonical_resource_uri,
    issuer_for_base,
    request_base_url,
    supported_scopes,
    validate_resource_indicator,
)
from backend.mcp_webauthn import (
    WebAuthnError,
    b64url_encode,
    client_data_challenge,
    extract_registration_aaguid,
    parse_pem_certificates,
)
from backend.mcp_webauthn import (
    credential_id as webauthn_credential_id,
)
from backend.mcp_webauthn import parse_crls as parse_attestation_crls
from backend.mcp_webauthn import (
    parse_ocsp_responses as parse_attestation_ocsp,
)
from backend.mcp_webauthn import (
    verify_authentication as verify_webauthn_authentication,
)
from backend.mcp_webauthn import (
    verify_registration as verify_webauthn_registration,
)

log = logging.getLogger("jambu.mcp.oauth_server")

_PKCE_VERIFIER_RE = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")
_DEFAULT_AUTH_CODE_TTL = 120
_DEFAULT_ACCESS_TTL = 3600
_DEFAULT_REFRESH_TTL = 30 * 24 * 3600

_SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS oauth_codes (
        code_hash TEXT PRIMARY KEY,
        client_id TEXT NOT NULL,
        redirect_uri TEXT NOT NULL,
        code_challenge TEXT NOT NULL,
        scope TEXT NOT NULL,
        resource TEXT NOT NULL,
        subject TEXT NOT NULL,
        issued_at REAL NOT NULL,
        expires_at REAL NOT NULL,
        used INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS oauth_refresh_tokens (
        token_hash TEXT PRIMARY KEY,
        client_id TEXT NOT NULL,
        subject TEXT NOT NULL,
        scope TEXT NOT NULL,
        resource TEXT NOT NULL,
        issued_at REAL NOT NULL,
        expires_at REAL NOT NULL,
        used INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS oauth_revoked_tokens (
        jti TEXT PRIMARY KEY,
        expires_at REAL NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS oauth_signing_keys (
        kid TEXT PRIMARY KEY,
        private_pem TEXT NOT NULL,
        public_jwk TEXT NOT NULL,
        created_at REAL NOT NULL,
        retired_at REAL,
        not_after REAL,
        active INTEGER NOT NULL DEFAULT 0,
        provider TEXT NOT NULL DEFAULT 'local'
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_oauth_signing_keys_active
    ON oauth_signing_keys(active) WHERE active = 1
    """,
    """
    CREATE TABLE IF NOT EXISTS oauth_users (
        username TEXT PRIMARY KEY,
        password_hash TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'user',
        disabled INTEGER NOT NULL DEFAULT 0,
        created_at REAL NOT NULL,
        last_login REAL,
        totp_secret TEXT,
        totp_confirmed_at REAL,
        totp_last_step INTEGER,
        oidc_issuer TEXT,
        oidc_subject TEXT,
        email TEXT,
        session_epoch INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS oauth_oidc_states (
        state_hash TEXT PRIMARY KEY,
        verifier TEXT NOT NULL,
        params_json TEXT NOT NULL,
        nonce TEXT NOT NULL,
        created_at REAL NOT NULL,
        expires_at REAL NOT NULL,
        used INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS oauth_mfa_challenges (
        token_hash TEXT PRIMARY KEY,
        username TEXT NOT NULL,
        params_json TEXT NOT NULL,
        created_at REAL NOT NULL,
        expires_at REAL NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0,
        used INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS oauth_recovery_codes (
        username TEXT NOT NULL,
        code_hash TEXT NOT NULL,
        created_at REAL NOT NULL,
        used INTEGER NOT NULL DEFAULT 0,
        used_at REAL,
        PRIMARY KEY (username, code_hash)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS oauth_login_throttle (
        username TEXT PRIMARY KEY,
        failed_count INTEGER NOT NULL DEFAULT 0,
        window_started_at REAL,
        locked_until REAL,
        updated_at REAL NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS oauth_signup_tokens (
        token_hash TEXT PRIMARY KEY,
        username TEXT NOT NULL,
        email TEXT NOT NULL,
        password_hash TEXT NOT NULL,
        created_at REAL NOT NULL,
        expires_at REAL NOT NULL,
        used INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS oauth_password_reset_tokens (
        token_hash TEXT PRIMARY KEY,
        username TEXT NOT NULL,
        created_at REAL NOT NULL,
        expires_at REAL NOT NULL,
        used INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS oauth_webauthn_credentials (
        credential_id TEXT PRIMARY KEY,
        username TEXT NOT NULL,
        public_key TEXT NOT NULL,
        algorithm INTEGER NOT NULL,
        sign_count INTEGER NOT NULL DEFAULT 0,
        aaguid TEXT,
        transports TEXT,
        name TEXT,
        created_at REAL NOT NULL,
        last_used_at REAL,
        backup_eligible INTEGER NOT NULL DEFAULT 0,
        backup_state INTEGER NOT NULL DEFAULT 0,
        attestation_format TEXT,
        attestation_chain_trusted INTEGER NOT NULL DEFAULT 0,
        attestation_revocation_policy TEXT,
        attestation_revocation_checked INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_oauth_webauthn_credentials_user
    ON oauth_webauthn_credentials(username)
    """,
    """
    CREATE TABLE IF NOT EXISTS oauth_webauthn_challenges (
        challenge_hash TEXT PRIMARY KEY,
        username TEXT NOT NULL,
        purpose TEXT NOT NULL,
        created_at REAL NOT NULL,
        expires_at REAL NOT NULL,
        meta_json TEXT NOT NULL DEFAULT '{}',
        used INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS oauth_ip_throttle (
        scope TEXT NOT NULL,
        ip TEXT NOT NULL,
        attempt_count INTEGER NOT NULL DEFAULT 0,
        window_started_at REAL NOT NULL,
        blocked_until REAL,
        updated_at REAL NOT NULL,
        PRIMARY KEY (scope, ip)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS oauth_email_change_tokens (
        token_hash TEXT PRIMARY KEY,
        username TEXT NOT NULL,
        new_email TEXT NOT NULL,
        created_at REAL NOT NULL,
        expires_at REAL NOT NULL,
        used INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS oauth_captcha_replay (
        token_hash TEXT PRIMARY KEY,
        expires_at REAL NOT NULL
    )
    """,
)

_MEM_CONN: Optional[sqlite3.Connection] = None
_DB_LOCK = threading.RLock()
_KEY_CACHE: dict[str, tuple[Any, str, list[dict[str, Any]]]] = {}
_KEY_LOCK = threading.Lock()
_DB_ACTIVE_CACHE: dict[str, tuple[str, str, str]] = {}
_BOOTSTRAP_CACHE: set[tuple[str, str]] = set()
_OIDC_CACHE: dict[tuple[str, ...], tuple[float, dict[str, Any]]] = {}
_OIDC_LOCK = threading.Lock()
_PBKDF2_ITERATIONS = 120_000
_USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@-]{0,63}$")
SESSION_COOKIE = "jambu_oauth_session"


class OAuthServerError(Exception):
    """OAuth protocol error rendered as an RFC 6749 JSON response."""

    def __init__(
        self, error: str, description: str,
        status_code: int = 400, headers: Optional[dict[str, str]] = None,
    ) -> None:
        super().__init__(description)
        self.error = error
        self.description = description
        self.status_code = status_code
        self.headers = dict(headers or {})


# ---------------------------------------------------------------------------
# Durable storage
# ---------------------------------------------------------------------------

def _db_path() -> str:
    return (
        (os.environ.get("JAMBU_OAUTH_DB") or "").strip()
        or (os.environ.get("JAMBU_MCP_TASK_DB") or "").strip()
        or (os.environ.get("JAMBU_DB_PATH") or "").strip()
        or "rag_data.db"
    )


def _ensure_oauth_schema(conn: sqlite3.Connection) -> None:
    for statement in _SCHEMA:
        conn.execute(statement)
    columns = {
        str(row[1]) for row in conn.execute("PRAGMA table_info(oauth_users)").fetchall()
    }
    migrations = (
        ("oidc_issuer", "TEXT"),
        ("oidc_subject", "TEXT"),
        ("totp_secret", "TEXT"),
        ("totp_confirmed_at", "REAL"),
        ("totp_last_step", "INTEGER"),
        ("email", "TEXT"),
        ("session_epoch", "INTEGER NOT NULL DEFAULT 0"),
    )
    for column, sql_type in migrations:
        if column not in columns:
            try:
                conn.execute(
                    f"ALTER TABLE oauth_users ADD COLUMN {column} {sql_type}"
                )
            except sqlite3.OperationalError as exc:
                if "duplicate column" not in str(exc).lower():
                    raise
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_oauth_users_oidc "
        "ON oauth_users(oidc_issuer, oidc_subject) "
        "WHERE oidc_subject IS NOT NULL"
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_oauth_users_email "
        "ON oauth_users(lower(email)) WHERE email IS NOT NULL"
    )
    signing_columns = {
        str(row[1])
        for row in conn.execute("PRAGMA table_info(oauth_signing_keys)").fetchall()
    }
    if "provider" not in signing_columns:
        try:
            conn.execute(
                "ALTER TABLE oauth_signing_keys ADD COLUMN provider TEXT "
                "NOT NULL DEFAULT 'local'"
            )
        except sqlite3.OperationalError as exc:
            if "duplicate column" not in str(exc).lower():
                raise
    webauthn_columns = {
        str(row[1])
        for row in conn.execute(
            "PRAGMA table_info(oauth_webauthn_credentials)"
        ).fetchall()
    }
    webauthn_migrations = (
        ("attestation_format", "TEXT"),
        ("attestation_chain_trusted", "INTEGER NOT NULL DEFAULT 0"),
        ("attestation_revocation_policy", "TEXT"),
        ("attestation_revocation_checked", "INTEGER NOT NULL DEFAULT 0"),
    )
    for column, sql_type in webauthn_migrations:
        if column not in webauthn_columns:
            try:
                conn.execute(
                    "ALTER TABLE oauth_webauthn_credentials "
                    f"ADD COLUMN {column} {sql_type}"
                )
            except sqlite3.OperationalError as exc:
                if "duplicate column" not in str(exc).lower():
                    raise


@contextmanager
def _connect():
    global _MEM_CONN
    path = _db_path()
    if path == ":memory:":
        with _DB_LOCK:
            if _MEM_CONN is None:
                conn = sqlite3.connect(":memory:", check_same_thread=False)
                conn.row_factory = sqlite3.Row
                _ensure_oauth_schema(conn)
                conn.commit()
                _MEM_CONN = conn
            _ensure_oauth_schema(_MEM_CONN)
            try:
                yield _MEM_CONN
                _MEM_CONN.commit()
            finally:
                pass
        return
    conn = sqlite3.connect(path, timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        _ensure_oauth_schema(conn)
        yield conn
        conn.commit()
    finally:
        conn.close()


def reset_oauth_store() -> None:
    """Clear codes/tokens/users/keys (tests and in-process resets)."""
    try:
        with _connect() as conn:
            conn.execute("DELETE FROM oauth_codes")
            conn.execute("DELETE FROM oauth_refresh_tokens")
            conn.execute("DELETE FROM oauth_revoked_tokens")
            conn.execute("DELETE FROM oauth_signing_keys")
            conn.execute("DELETE FROM oauth_users")
            conn.execute("DELETE FROM oauth_oidc_states")
            conn.execute("DELETE FROM oauth_mfa_challenges")
            conn.execute("DELETE FROM oauth_recovery_codes")
            conn.execute("DELETE FROM oauth_login_throttle")
            conn.execute("DELETE FROM oauth_signup_tokens")
            conn.execute("DELETE FROM oauth_password_reset_tokens")
            conn.execute("DELETE FROM oauth_webauthn_credentials")
            conn.execute("DELETE FROM oauth_webauthn_challenges")
            conn.execute("DELETE FROM oauth_ip_throttle")
            conn.execute("DELETE FROM oauth_email_change_tokens")
            conn.execute("DELETE FROM oauth_captcha_replay")
        _BOOTSTRAP_CACHE.clear()
        _KEY_CACHE.clear()
        _DB_ACTIVE_CACHE.clear()
        _OIDC_CACHE.clear()
        reset_key_provider_cache()
        reset_rate_limit_state()
    except Exception:  # noqa: BLE001 - reset best-effort
        log.debug("OAuth store reset failed", exc_info=True)


def _hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _protect_secret(plaintext: str, *, context: str) -> str:
    """Encrypt a stored secret through the configured key/secret provider."""
    provider = get_key_provider()
    if not getattr(provider, "encrypts_secrets", True):
        return plaintext
    token = provider.encrypt_secret(plaintext, context=context)
    if not isinstance(token, str) or not token:
        raise KeyProviderError("key provider returned empty ciphertext")
    return wrap_secret(str(provider.name), token)


def _unprotect_secret(stored: str, *, context: str) -> str:
    """Decrypt a stored secret; unprefixed values are legacy plaintext."""
    name, token = unwrap_secret(stored)
    if name is None:
        return stored
    provider = get_key_provider()
    if str(provider.name) != name:
        raise KeyProviderError(
            f"secret was encrypted by provider {name!r}, active provider is "
            f"{provider.name!r}"
        )
    return str(provider.decrypt_secret(token, context=context))


def _reencrypt_stored_secret(
    stored: str, *, context: str, provider: Any,
) -> str:
    if not getattr(provider, "encrypts_secrets", True):
        raise KeyProviderError("active key provider does not encrypt secrets")
    name, token = unwrap_secret(stored)
    if name is None:
        new_token = provider.encrypt_secret(stored, context=context)
        if not isinstance(new_token, str) or not new_token:
            raise KeyProviderError("key provider returned empty ciphertext")
        return wrap_secret(str(provider.name), new_token)
    if name != str(provider.name):
        raise KeyProviderError(
            f"secret belongs to provider {name!r}, active provider is "
            f"{provider.name!r}"
        )
    reencrypt = getattr(provider, "reencrypt_secret", None)
    if callable(reencrypt):
        new_token = reencrypt(token, context=context)
    else:
        plaintext = provider.decrypt_secret(token, context=context)
        new_token = provider.encrypt_secret(plaintext, context=context)
    if not isinstance(new_token, str) or not new_token:
        raise KeyProviderError("key provider returned empty ciphertext")
    return wrap_secret(str(provider.name), str(new_token))


def reencrypt_oauth_secrets(*, dry_run: bool = False) -> dict[str, Any]:
    """Re-encrypt TOTP/passkey/signing-key secrets with the current local key.

    With ``JAMBU_OAUTH_MASTER_KEY_PREVIOUS`` (or previous file) set alongside
    the new current master key, existing ciphertext is decrypted with the old
    key and rewritten with the new key. Legacy plaintext rows are encrypted.
    Signing keys created by non-local providers are left untouched.
    """
    provider = get_key_provider()
    if getattr(provider, "kind", "") != "local":
        raise KeyProviderError(
            "master-key re-encryption requires the local key provider"
        )
    if not getattr(provider, "encrypts_secrets", True):
        raise KeyProviderError(
            "configure current JAMBU_OAUTH_MASTER_KEY before re-encrypting"
        )
    counts = {
        "totp_secrets": 0,
        "webauthn_credentials": 0,
        "signing_keys": 0,
    }
    with _connect() as conn:
        totp_rows = conn.execute(
            "SELECT username, totp_secret FROM oauth_users "
            "WHERE totp_secret IS NOT NULL"
        ).fetchall()
        for row in totp_rows:
            value = str(row["totp_secret"])
            context = f"totp:{row['username']}"
            try:
                new_value = _reencrypt_stored_secret(
                    value, context=context, provider=provider,
                )
            except KeyProviderError as exc:
                raise KeyProviderError(
                    f"could not re-encrypt TOTP secret for {row['username']}: {exc}"
                ) from exc
            if new_value != value:
                counts["totp_secrets"] += 1
                if not dry_run:
                    conn.execute(
                        "UPDATE oauth_users SET totp_secret = ? "
                        "WHERE username = ?",
                        (new_value, row["username"]),
                    )
        webauthn_rows = conn.execute(
            "SELECT credential_id, username, public_key "
            "FROM oauth_webauthn_credentials"
        ).fetchall()
        for row in webauthn_rows:
            value = str(row["public_key"])
            context = f"webauthn:{row['username']}:{row['credential_id']}"
            try:
                new_value = _reencrypt_stored_secret(
                    value, context=context, provider=provider,
                )
            except KeyProviderError as exc:
                raise KeyProviderError(
                    "could not re-encrypt WebAuthn credential "
                    f"{row['credential_id']}: {exc}"
                ) from exc
            if new_value != value:
                counts["webauthn_credentials"] += 1
                if not dry_run:
                    conn.execute(
                        "UPDATE oauth_webauthn_credentials SET public_key = ? "
                        "WHERE credential_id = ?",
                        (new_value, row["credential_id"]),
                    )
        signing_rows = conn.execute(
            "SELECT kid, private_pem FROM oauth_signing_keys "
            "WHERE provider = 'local'"
        ).fetchall()
        for row in signing_rows:
            value = str(row["private_pem"])
            context = f"oauth-signing-key:{row['kid']}"
            try:
                new_value = _reencrypt_stored_secret(
                    value, context=context, provider=provider,
                )
            except KeyProviderError as exc:
                raise KeyProviderError(
                    f"could not re-encrypt signing key {row['kid']}: {exc}"
                ) from exc
            if new_value != value:
                counts["signing_keys"] += 1
                if not dry_run:
                    conn.execute(
                        "UPDATE oauth_signing_keys SET private_pem = ? "
                        "WHERE kid = ?",
                        (new_value, row["kid"]),
                    )
    if not dry_run:
        _DB_ACTIVE_CACHE.clear()
        _KEY_CACHE.clear()
    counts["changed"] = (
        counts["totp_secrets"]
        + counts["webauthn_credentials"]
        + counts["signing_keys"]
    )
    counts["dry_run"] = bool(dry_run)
    counts["provider"] = str(provider.name)
    return counts


def is_token_revoked(jti: str) -> bool:
    """True when *jti* is in the durable revocation list and unexpired."""
    if not jti:
        return False
    try:
        with _connect() as conn:
            row = conn.execute(
                "SELECT expires_at FROM oauth_revoked_tokens WHERE jti = ?",
                (jti,),
            ).fetchone()
        return bool(row and float(row["expires_at"]) > time.time())
    except Exception:  # noqa: BLE001 - validation must not crash on DB errors
        log.debug("revocation lookup failed", exc_info=True)
        return False


# ---------------------------------------------------------------------------
# Signing keys / JWKS
# ---------------------------------------------------------------------------

def _pem_from_env(raw: str) -> bytes:
    text = raw.strip()
    if "\\n" in text and "\n" not in text:
        text = text.replace("\\n", "\n")
    return text.encode("utf-8")


def _jwk_for_private_key(private_key) -> tuple[str, dict[str, Any]]:
    import jwt as pyjwt
    from cryptography.hazmat.primitives import serialization

    public_key = private_key.public_key()
    der = public_key.public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    kid = "jambu-" + hashlib.sha256(der).hexdigest()[:16]
    jwk = json.loads(pyjwt.algorithms.RSAAlgorithm.to_jwk(public_key))
    jwk.update({"kid": kid, "alg": "RS256", "use": "sig"})
    return kid, jwk


def _env_signing_key_bundle() -> Optional[tuple[Any, str, list[dict[str, Any]]]]:
    """Pinned PEM override via JAMBU_MCP_OAUTH_SIGNING_KEY (no rotation)."""
    from cryptography.hazmat.primitives import serialization

    raw = (os.environ.get("JAMBU_MCP_OAUTH_SIGNING_KEY") or "").strip()
    if not raw:
        return None
    cache_key = "env:" + raw
    cached = _KEY_CACHE.get(cache_key)
    if cached is not None:
        return cached
    with _KEY_LOCK:
        cached = _KEY_CACHE.get(cache_key)
        if cached is not None:
            return cached
        private_key = serialization.load_pem_private_key(
            _pem_from_env(raw), password=None,
        )
        kid, jwk = _jwk_for_private_key(private_key)
        bundle = (private_key, kid, [jwk])
        _KEY_CACHE[cache_key] = bundle
        return bundle


def _generate_signing_key_row(now: float) -> tuple[str, str, str, str]:
    provider = get_key_provider()
    created = provider.create_rsa_signing_key()
    if not isinstance(created, tuple) or len(created) != 3:
        raise KeyProviderError("key provider returned invalid signing key tuple")
    kid, key_ref, jwk = created
    if not isinstance(kid, str) or not kid.strip():
        raise KeyProviderError("key provider returned invalid kid")
    if not isinstance(key_ref, str) or not key_ref:
        raise KeyProviderError("key provider returned empty key reference")
    if not isinstance(jwk, dict):
        raise KeyProviderError("key provider returned invalid public JWK")
    jwk = dict(jwk)
    jwk.setdefault("kid", kid)
    jwk.setdefault("alg", "RS256")
    jwk.setdefault("use", "sig")
    if str(jwk.get("kid")) != kid:
        raise KeyProviderError("key provider public JWK kid mismatch")
    return (
        kid, key_ref, json.dumps(jwk, separators=(",", ":")),
        str(provider.name),
    )


def _key_grace_seconds(grace_seconds: Optional[float] = None) -> float:
    if grace_seconds is not None:
        return max(0.0, float(grace_seconds))
    env_seconds = (os.environ.get("JAMBU_OAUTH_KEY_GRACE_SECONDS") or "").strip()
    if env_seconds:
        try:
            return max(0.0, float(env_seconds))
        except ValueError:
            pass
    try:
        days = float((os.environ.get("JAMBU_OAUTH_KEY_GRACE_DAYS") or "7").strip())
    except ValueError:
        days = 7.0
    return max(0.0, days * 86400.0)


def _prune_signing_keys(conn: sqlite3.Connection, now: float) -> None:
    expired = conn.execute(
        "SELECT kid FROM oauth_signing_keys "
        "WHERE active = 0 AND not_after IS NOT NULL AND not_after <= ? LIMIT 1",
        (now,),
    ).fetchone()
    if expired is not None:
        conn.execute(
            "DELETE FROM oauth_signing_keys "
            "WHERE active = 0 AND not_after IS NOT NULL AND not_after <= ?",
            (now,),
        )


def _rotate_signing_key_locked(
    conn: sqlite3.Connection, now: float, grace_seconds: float,
) -> dict[str, Any]:
    old_rows = conn.execute(
        "SELECT kid FROM oauth_signing_keys WHERE active = 1"
    ).fetchall()
    old_kids = [str(r["kid"]) for r in old_rows]
    if old_kids:
        conn.execute(
            "UPDATE oauth_signing_keys SET active = 0, retired_at = ?, "
            "not_after = ? WHERE active = 1",
            (now, now + grace_seconds),
        )
    new_kid, key_ref, public_jwk, provider_name = _generate_signing_key_row(now)
    conn.execute(
        "INSERT INTO oauth_signing_keys "
        "(kid, private_pem, public_jwk, provider, created_at, retired_at, "
        "not_after, active) VALUES (?, ?, ?, ?, ?, NULL, NULL, 1)",
        (new_kid, key_ref, public_jwk, provider_name, now),
    )
    _prune_signing_keys(conn, now)
    return {
        "new_kid": new_kid,
        "active_kid": new_kid,
        "retired_kids": old_kids,
        "provider": provider_name,
        "grace_seconds": grace_seconds,
    }


def _maybe_auto_rotate_signing_keys(conn: sqlite3.Connection, now: float) -> None:
    try:
        days = float((os.environ.get("JAMBU_OAUTH_KEY_ROTATE_DAYS") or "0").strip())
    except ValueError:
        days = 0.0
    if days <= 0:
        return
    row = conn.execute(
        "SELECT created_at FROM oauth_signing_keys WHERE active = 1"
    ).fetchone()
    if row is not None and now - float(row["created_at"]) >= days * 86400.0:
        _rotate_signing_key_locked(conn, now, _key_grace_seconds())


def _ensure_active_signing_key(conn: sqlite3.Connection, now: float) -> sqlite3.Row:
    _prune_signing_keys(conn, now)
    _maybe_auto_rotate_signing_keys(conn, now)
    row = conn.execute(
        "SELECT kid, private_pem, provider FROM oauth_signing_keys "
        "WHERE active = 1 ORDER BY created_at DESC LIMIT 1"
    ).fetchone()
    if row is not None:
        return row
    new_kid, key_ref, public_jwk, provider_name = _generate_signing_key_row(now)
    try:
        conn.execute(
            "INSERT INTO oauth_signing_keys "
            "(kid, private_pem, public_jwk, provider, created_at, retired_at, "
            "not_after, active) VALUES (?, ?, ?, ?, ?, NULL, NULL, 1)",
            (new_kid, key_ref, public_jwk, provider_name, now),
        )
    except sqlite3.IntegrityError:
        conn.rollback()
        row = conn.execute(
            "SELECT kid, private_pem, provider FROM oauth_signing_keys "
            "WHERE active = 1 ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        if row is not None:
            return row
        raise
    return conn.execute(
        "SELECT kid, private_pem, provider FROM oauth_signing_keys WHERE kid = ?",
        (new_kid,),
    ).fetchone()


def _active_rsa_signing_material() -> tuple[str, str, str]:
    path = _db_path()
    with _connect() as conn:
        row = conn.execute(
            "SELECT kid, private_pem, provider FROM oauth_signing_keys "
            "WHERE active = 1 ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
    if row is None:
        with _KEY_LOCK:
            with _connect() as conn:
                row = _ensure_active_signing_key(conn, time.time())
    kid = str(row["kid"])
    key_ref = str(row["private_pem"])
    provider_name = str(row["provider"] or "local")
    cached = _DB_ACTIVE_CACHE.get(path)
    if cached is not None and cached[0] == kid and cached[1] == key_ref:
        return kid, key_ref, provider_name
    with _KEY_LOCK:
        _DB_ACTIVE_CACHE[path] = (kid, key_ref, provider_name)
    return kid, key_ref, provider_name


def prepare_signing_key() -> None:
    """Ensure an active SQLite signing key and apply rotation/pruning.

    Called outside request write transactions so token issuance can read the
    active key without opening a second writer on the same SQLite database.
    """
    if _signing_algorithm() != "RS256":
        return
    if _env_signing_key_bundle() is not None:
        return
    with _KEY_LOCK:
        with _connect() as conn:
            _ensure_active_signing_key(conn, time.time())


def rotate_signing_key(grace_seconds: Optional[float] = None) -> dict[str, Any]:
    """Retire the active RS256 key and issue a fresh one (grace keeps old kid)."""
    if _env_signing_key_bundle() is not None:
        raise OAuthServerError(
            "invalid_request",
            "JAMBU_MCP_OAUTH_SIGNING_KEY pins the key; unset it to rotate",
        )
    grace = _key_grace_seconds(grace_seconds)
    with _KEY_LOCK:
        with _connect() as conn:
            return _rotate_signing_key_locked(conn, time.time(), grace)


def builtin_jwks() -> list[dict[str, Any]]:
    """Public JWK set: active key plus retired keys still inside grace."""
    env = _env_signing_key_bundle()
    if env is not None:
        return env[2]
    now = time.time()
    with _KEY_LOCK:
        with _connect() as conn:
            _ensure_active_signing_key(conn, now)
            rows = conn.execute(
                "SELECT public_jwk FROM oauth_signing_keys "
                "WHERE active = 1 OR (not_after IS NOT NULL AND not_after > ?) "
                "ORDER BY active DESC, created_at DESC",
                (now,),
            ).fetchall()
    return [json.loads(str(row["public_jwk"])) for row in rows]


def _signing_algorithm() -> str:
    secret = (os.environ.get("JAMBU_MCP_OAUTH_SECRET") or "").strip()
    return "HS256" if secret else "RS256"


# ---------------------------------------------------------------------------
# OAuth helpers / client registry
# ---------------------------------------------------------------------------

def _int_env(name: str, default: int) -> int:
    try:
        value = int((os.environ.get(name) or "").strip())
        return value if value > 0 else default
    except ValueError:
        return default


def _float_env(name: str, default: float) -> float:
    try:
        return float((os.environ.get(name) or "").strip())
    except ValueError:
        return default


def _auth_code_ttl() -> int:
    return _int_env("JAMBU_OAUTH_CODE_TTL", _DEFAULT_AUTH_CODE_TTL)


def _access_ttl() -> int:
    return _int_env("JAMBU_OAUTH_ACCESS_TTL", _DEFAULT_ACCESS_TTL)


def _refresh_ttl() -> int:
    return _int_env("JAMBU_OAUTH_REFRESH_TTL", _DEFAULT_REFRESH_TTL)


def pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _valid_redirect_uri(uri: str) -> bool:
    if not isinstance(uri, str) or not uri or "#" in uri:
        return False
    parts = urlsplit(uri)
    if not parts.scheme or parts.scheme.lower() in ("javascript", "data", "file"):
        return False
    return bool(parts.netloc or parts.scheme.lower() not in ("http", "https"))


def _normalize_client(client_id: str, data: dict[str, Any]) -> dict[str, Any]:
    redirects = [u for u in (data.get("redirect_uris") or [])
                 if _valid_redirect_uri(u)]
    scopes = [s for s in (data.get("scopes") or data.get("scope") or [])
              if isinstance(s, str) and s.strip()]
    secret = data.get("client_secret")
    secret = str(secret) if secret else None
    method = data.get("token_endpoint_auth_method")
    if not method:
        method = "client_secret_basic" if secret else "none"
    return {
        "client_id": client_id,
        "client_name": str(data.get("client_name") or client_id),
        "redirect_uris": redirects,
        "scopes": scopes or supported_scopes(),
        "client_secret": secret,
        "token_endpoint_auth_method": str(method),
        "grant_types": list(data.get("grant_types")
                            or ["authorization_code", "refresh_token"]),
    }


def _registered_clients() -> dict[str, dict[str, Any]]:
    raw = (os.environ.get("JAMBU_OAUTH_CLIENTS") or "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        log.warning("JAMBU_OAUTH_CLIENTS is not valid JSON")
        return {}
    if not isinstance(data, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for client_id, entry in data.items():
        if isinstance(entry, dict):
            out[str(client_id)] = _normalize_client(str(client_id), entry)
    return out


def _is_cimd_url(client_id: str) -> bool:
    parts = urlsplit(client_id or "")
    if parts.scheme == "https" and parts.netloc:
        return True
    allow_local = (os.environ.get("JAMBU_OAUTH_ALLOW_LOCAL_CIMD") or "").lower()
    return bool(
        allow_local in ("1", "true", "yes")
        and parts.scheme == "http"
        and parts.hostname in ("127.0.0.1", "localhost")
    )


async def _fetch_client_document(client_id: str) -> dict[str, Any]:
    """Fetch a Client ID Metadata Document (overridable in unit tests)."""
    from backend.core.socks import make_async_client

    async with make_async_client(timeout=5.0, follow_redirects=False) as http:
        response = await http.get(
            client_id, headers={"Accept": "application/json"},
        )
    if response.status_code != 200:
        raise OAuthServerError(
            "invalid_client",
            f"client metadata document returned HTTP {response.status_code}",
        )
    if len(response.content) > 64 * 1024:
        raise OAuthServerError(
            "invalid_client", "client metadata document is too large",
        )
    try:
        doc = response.json()
    except Exception as exc:  # noqa: BLE001 - malformed remote JSON
        raise OAuthServerError(
            "invalid_client", "client metadata document is not JSON",
        ) from exc
    if not isinstance(doc, dict):
        raise OAuthServerError(
            "invalid_client", "client metadata document must be an object",
        )
    return doc


def _validate_cimd_document(client_id: str, doc: dict[str, Any]) -> dict[str, Any]:
    if doc.get("client_id") != client_id:
        raise OAuthServerError(
            "invalid_client", "client metadata client_id does not match URL",
        )
    redirects = doc.get("redirect_uris")
    if not isinstance(redirects, list) or not redirects:
        raise OAuthServerError(
            "invalid_client", "client metadata requires redirect_uris",
        )
    method = doc.get("token_endpoint_auth_method") or "none"
    if method != "none":
        raise OAuthServerError(
            "invalid_client", "CIMD clients must use token_endpoint_auth_method=none",
        )
    grants = doc.get("grant_types")
    if grants is not None and "authorization_code" not in grants:
        raise OAuthServerError(
            "invalid_client", "CIMD client must support authorization_code",
        )
    response_types = doc.get("response_types")
    if response_types is not None and "code" not in response_types:
        raise OAuthServerError(
            "invalid_client", "CIMD client must support response_type=code",
        )
    normalized = _normalize_client(client_id, {
        **doc, "token_endpoint_auth_method": "none", "client_secret": None,
        "grant_types": ["authorization_code", "refresh_token"],
    })
    if not normalized["redirect_uris"]:
        raise OAuthServerError(
            "invalid_client", "client metadata has no valid redirect_uris",
        )
    return normalized


async def resolve_client(client_id: str) -> Optional[dict[str, Any]]:
    if not isinstance(client_id, str) or not client_id:
        return None
    registered = _registered_clients()
    if client_id in registered:
        return registered[client_id]
    if _is_cimd_url(client_id):
        try:
            doc = await _fetch_client_document(client_id)
        except OAuthServerError:
            raise
        except Exception as exc:  # noqa: BLE001 - network/egress failure
            raise OAuthServerError(
                "invalid_client", f"could not fetch client metadata: {exc}",
            ) from exc
        return _validate_cimd_document(client_id, doc)
    return None


# ---------------------------------------------------------------------------
# Request/response helpers
# ---------------------------------------------------------------------------

def _request_issuer(request: Request) -> str:
    return issuer_for_base(request_base_url(request.scope))


def _oauth_error_response(
    error: str, description: str, status_code: int = 400,
    headers: Optional[dict[str, str]] = None,
) -> JSONResponse:
    body = {"error": error, "error_description": description}
    merged = {"Cache-Control": "no-store", "Pragma": "no-cache"}
    merged.update(headers or {})
    return JSONResponse(body, status_code=status_code, headers=merged)


def _accepts_html(request: Request) -> bool:
    return "text/html" in (request.headers.get("accept") or "").lower()


async def _request_params(request: Request) -> dict[str, str]:
    if request.method == "GET":
        return {k: v for k, v in request.query_params.multi_items()}
    body = await request.body()
    try:
        raw = parse_qs(body.decode("utf-8", "replace"), keep_blank_values=True)
    except Exception:  # noqa: BLE001 - malformed form body
        raise OAuthServerError("invalid_request", "malformed form body")
    return {k: values[0] if values else "" for k, values in raw.items()}


def _redirect(uri: str, params: dict[str, str]) -> RedirectResponse:
    sep = "&" if "?" in uri else "?"
    return RedirectResponse(f"{uri}{sep}{urlencode(params)}", status_code=302)


def _parse_scope(raw: str, allowed: list[str] | set[str]) -> list[str]:
    requested = [part for part in (raw or "").split() if part]
    if not requested:
        return sorted(set(allowed))
    if len(set(requested)) != len(requested):
        raise OAuthServerError("invalid_scope", "duplicate scope values")
    allowed_set = set(allowed)
    unknown = [s for s in requested if s not in allowed_set]
    if unknown:
        raise OAuthServerError(
            "invalid_scope", f"scope not allowed: {' '.join(unknown)}",
        )
    return requested


def _resource_param(raw: str) -> str:
    ok, message = validate_resource_indicator(
        raw, expected=canonical_resource_uri(),
    )
    if not ok or not raw:
        raise OAuthServerError(
            "invalid_target", message or "resource parameter is required",
        )
    return canonical_resource_uri()


def _basic_auth(header: str) -> tuple[Optional[str], Optional[str]]:
    if not header or not header.lower().startswith("basic "):
        return None, None
    token = header[6:].strip()
    try:
        decoded = base64.b64decode(token, validate=True).decode("utf-8")
    except Exception:  # noqa: BLE001 - malformed Basic header
        return None, None
    if ":" not in decoded:
        return None, None
    client_id, secret = decoded.split(":", 1)
    return unquote(client_id), unquote(secret)


def _client_credentials(
    request: Request, params: dict[str, str], client: dict[str, Any],
) -> None:
    """Authenticate the client per its registered auth method."""
    basic_id, basic_secret = _basic_auth(request.headers.get("authorization", ""))
    form_id = params.get("client_id")
    form_secret = params.get("client_secret")
    supplied_id = basic_id or form_id
    if not supplied_id or supplied_id != client["client_id"]:
        raise OAuthServerError(
            "invalid_client", "client_id does not match credentials",
            status_code=401,
            headers={"WWW-Authenticate": 'Basic realm="jambu-oauth"'},
        )
    expected_secret = client.get("client_secret")
    method = client.get("token_endpoint_auth_method") or "none"
    if expected_secret:
        supplied_secret = basic_secret if basic_id is not None else form_secret
        if not supplied_secret or not hmac.compare_digest(
            str(supplied_secret), str(expected_secret),
        ):
            raise OAuthServerError(
                "invalid_client", "client authentication failed",
                status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="jambu-oauth"'},
            )
    elif method != "none":
        raise OAuthServerError(
            "invalid_client",
            f"client is configured for {method} but has no secret",
            status_code=401,
        )


def _jwt_b64url_json(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=False).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _mint_rs256_jwt(
    claims: dict[str, Any], *, kid: str, signer,
) -> str:
    header = {"alg": "RS256", "typ": "JWT", "kid": kid}
    signing_input = (
        f"{_jwt_b64url_json(header)}.{_jwt_b64url_json(claims)}"
    ).encode("ascii")
    signature = signer(signing_input)
    if not isinstance(signature, (bytes, bytearray)) or not signature:
        raise KeyProviderError("key provider returned an empty signature")
    sig_b64 = base64.urlsafe_b64encode(bytes(signature)).decode("ascii").rstrip("=")
    return f"{signing_input.decode('ascii')}.{sig_b64}"


def _issue_access_token(
    *, subject: str, client_id: str, scopes: list[str],
    resource: str, issuer: str,
) -> tuple[str, int, int]:
    from backend.mcp_oauth import mint_jwt_hs256

    ttl = _access_ttl()
    now = int(time.time())
    jti = secrets.token_urlsafe(18)
    claims = {
        "iss": issuer,
        "sub": subject,
        "aud": resource,
        "client_id": client_id,
        "scope": " ".join(scopes),
        "iat": now,
        "exp": now + ttl,
        "jti": jti,
        "token_use": "access",
    }
    if _signing_algorithm() == "HS256":
        secret = (os.environ.get("JAMBU_MCP_OAUTH_SECRET") or "").strip()
        token = mint_jwt_hs256(claims, secret)
    else:
        env = _env_signing_key_bundle()
        if env is not None:
            from cryptography.hazmat.primitives import hashes
            from cryptography.hazmat.primitives.asymmetric import padding

            private_key, kid, _ = env

            def signer(data: bytes) -> bytes:
                return private_key.sign(
                    data, padding.PKCS1v15(), hashes.SHA256(),
                )
        else:
            kid, key_ref, provider_name = _active_rsa_signing_material()
            provider = get_key_provider()
            if str(provider.name) != provider_name:
                raise KeyProviderError(
                    f"active signing key belongs to provider {provider_name!r}, "
                    f"configured provider is {provider.name!r}; rotate signing key"
                )

            def signer(data: bytes) -> bytes:
                return provider.sign_rs256(
                    key_ref=key_ref, kid=kid, signing_input=data,
                )

        token = _mint_rs256_jwt(claims, kid=kid, signer=signer)
    return token, jti, ttl


def _store_refresh_token(
    *, client_id: str, subject: str, scopes: list[str],
    resource: str, conn: sqlite3.Connection,
) -> str:
    raw = secrets.token_urlsafe(40)
    now = time.time()
    conn.execute(
        "INSERT INTO oauth_refresh_tokens "
        "(token_hash, client_id, subject, scope, resource, issued_at, expires_at, used) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, 0)",
        (
            _hash_token(raw), client_id, subject, " ".join(scopes),
            resource, now, now + _refresh_ttl(),
        ),
    )
    return raw


def _issue_token_response(
    *, client_id: str, subject: str, scopes: list[str],
    resource: str, issuer: str, conn: sqlite3.Connection,
    include_refresh: bool,
) -> dict[str, Any]:
    access_token, _jti, ttl = _issue_access_token(
        subject=subject, client_id=client_id, scopes=scopes,
        resource=resource, issuer=issuer,
    )
    body: dict[str, Any] = {
        "access_token": access_token,
        "token_type": "Bearer",
        "expires_in": ttl,
        "scope": " ".join(scopes),
    }
    if include_refresh:
        body["refresh_token"] = _store_refresh_token(
            client_id=client_id, subject=subject, scopes=scopes,
            resource=resource, conn=conn,
        )
    return body


# ---------------------------------------------------------------------------
# Users / password hashing / login sessions
# ---------------------------------------------------------------------------

def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS,
    )
    return "pbkdf2_sha256${}${}${}".format(
        _PBKDF2_ITERATIONS,
        base64.urlsafe_b64encode(salt).decode("ascii").rstrip("="),
        base64.urlsafe_b64encode(digest).decode("ascii").rstrip("="),
    )


def _verify_password(password: str, encoded: str) -> bool:
    try:
        scheme, iterations_s, salt_s, digest_s = encoded.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iterations_s)
        if iterations < 10_000 or iterations > 2_000_000:
            return False
        salt = base64.urlsafe_b64decode(salt_s + "=" * (-len(salt_s) % 4))
        expected = base64.urlsafe_b64decode(digest_s + "=" * (-len(digest_s) % 4))
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt, iterations,
        )
        return hmac.compare_digest(actual, expected)
    except Exception:  # noqa: BLE001 - malformed stored hash
        return False


def _validate_new_password(password: str) -> None:
    if not isinstance(password, str) or len(password) < 8:
        raise ValueError("password must be at least 8 characters")
    if len(password) > 512:
        raise ValueError("password is too long")


def _public_user(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "username": str(row["username"]),
        "role": str(row["role"]),
        "disabled": bool(row["disabled"]),
        "created_at": float(row["created_at"]),
        "last_login": float(row["last_login"]) if row["last_login"] is not None else None,
        "federated": bool(row["oidc_subject"]),
        "oidc_issuer": str(row["oidc_issuer"]) if row["oidc_issuer"] else None,
        "email": str(row["email"]) if row["email"] else None,
        "mfa_enabled": bool(row["totp_secret"] and row["totp_confirmed_at"]),
        "mfa_pending": bool(row["totp_secret"] and not row["totp_confirmed_at"]),
    }


def create_user(username: str, password: str, role: str = "user") -> dict[str, Any]:
    """Create a local OAuth account (password stored as PBKDF2-HMAC-SHA256)."""
    if not isinstance(username, str) or not _USERNAME_RE.match(username):
        raise ValueError("username must be 1-64 chars: letters, digits, '_', '.', '@', '-'")
    _validate_new_password(password)
    clean_role = (role or "user").strip().lower()
    if not re.match(r"^[a-z0-9_-]{1,24}$", clean_role):
        raise ValueError("role must be a short slug")
    now = time.time()
    with _connect() as conn:
        existing = conn.execute(
            "SELECT username FROM oauth_users WHERE username = ?", (username,),
        ).fetchone()
        if existing is not None:
            raise ValueError(f"user already exists: {username}")
        conn.execute(
            "INSERT INTO oauth_users (username, password_hash, role, disabled, created_at) "
            "VALUES (?, ?, ?, 0, ?)",
            (username, _hash_password(password), clean_role, now),
        )
        row = conn.execute(
            "SELECT * FROM oauth_users WHERE username = ?", (username,),
        ).fetchone()
    return _public_user(row)


def set_user_password(username: str, password: str) -> bool:
    _validate_new_password(password)
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE oauth_users SET password_hash = ?, "
            "session_epoch = COALESCE(session_epoch, 0) + 1 WHERE username = ?",
            (_hash_password(password), username),
        )
        if cur.rowcount:
            for table in (
                "oauth_mfa_challenges", "oauth_recovery_codes",
                "oauth_login_throttle", "oauth_password_reset_tokens",
                "oauth_webauthn_challenges", "oauth_email_change_tokens",
            ):
                conn.execute(
                    f"DELETE FROM {table} WHERE username = ?", (username,),
                )
        return cur.rowcount > 0


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _normalize_email(email: str) -> str:
    if not isinstance(email, str):
        raise ValueError("email is required")
    clean = email.strip().lower()
    if not clean or len(clean) > 254 or not _EMAIL_RE.match(clean):
        raise ValueError("invalid email address")
    return clean


def set_user_email(username: str, email: str) -> bool:
    """Set a verified contact email on an existing local account."""
    clean = _normalize_email(email)
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM oauth_users WHERE username = ?", (username,),
        ).fetchone()
        if row is None:
            raise ValueError(f"unknown user: {username}")
        if row["oidc_subject"]:
            raise ValueError("federated users manage email at their identity provider")
        taken = conn.execute(
            "SELECT username FROM oauth_users WHERE lower(email) = ? AND username != ?",
            (clean, username),
        ).fetchone()
        if taken is not None:
            raise ValueError("email address is already registered")
        cur = conn.execute(
            "UPDATE oauth_users SET email = ? WHERE username = ?",
            (clean, username),
        )
        return cur.rowcount > 0


def disable_user(username: str, disabled: bool = True) -> bool:
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE oauth_users SET disabled = ? WHERE username = ?",
            (1 if disabled else 0, username),
        )
        if disabled and cur.rowcount:
            for table in (
                "oauth_mfa_challenges", "oauth_login_throttle",
                "oauth_password_reset_tokens", "oauth_webauthn_challenges",
                "oauth_email_change_tokens",
            ):
                conn.execute(
                    f"DELETE FROM {table} WHERE username = ?", (username,),
                )
        return cur.rowcount > 0


def delete_user(username: str) -> bool:
    with _connect() as conn:
        for table in (
            "oauth_mfa_challenges", "oauth_recovery_codes",
            "oauth_login_throttle", "oauth_signup_tokens",
            "oauth_password_reset_tokens", "oauth_webauthn_credentials",
            "oauth_webauthn_challenges", "oauth_email_change_tokens",
        ):
            conn.execute(f"DELETE FROM {table} WHERE username = ?", (username,))
        cur = conn.execute("DELETE FROM oauth_users WHERE username = ?", (username,))
        return cur.rowcount > 0


def unlock_user(username: str) -> bool:
    """Clear failed-attempt/lockout state for *username*."""
    with _connect() as conn:
        cur = conn.execute(
            "DELETE FROM oauth_login_throttle WHERE username = ?", (username,),
        )
        return cur.rowcount > 0


def list_users() -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM oauth_users ORDER BY username"
        ).fetchall()
    return [_public_user(r) for r in rows]


def user_count() -> int:
    with _connect() as conn:
        row = conn.execute("SELECT COUNT(*) AS n FROM oauth_users").fetchone()
    return int(row["n"]) if row else 0


def get_user(username: str) -> Optional[dict[str, Any]]:
    if not username:
        return None
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM oauth_users WHERE username = ?", (username,),
        ).fetchone()
    return _public_user(row) if row is not None else None


def _login_max_attempts() -> int:
    return max(1, _int_env("JAMBU_OAUTH_LOGIN_MAX_ATTEMPTS", 5))


def _login_window_seconds() -> int:
    return max(1, _int_env("JAMBU_OAUTH_LOGIN_WINDOW_SECONDS", 300))


def _login_lockout_seconds() -> int:
    return max(1, _int_env("JAMBU_OAUTH_LOGIN_LOCKOUT_SECONDS", 900))


def _login_lock_until(conn: sqlite3.Connection, username: str, now: float) -> float:
    row = conn.execute(
        "SELECT locked_until FROM oauth_login_throttle WHERE username = ?",
        (username,),
    ).fetchone()
    if row is None or row["locked_until"] is None:
        return 0.0
    locked_until = float(row["locked_until"])
    return locked_until if locked_until > now else 0.0


def login_lockout_remaining(username: str, *, now: Optional[float] = None) -> int:
    """Seconds remaining in an account lockout (0 when not locked)."""
    if not isinstance(username, str) or not username:
        return 0
    now_val = time.time() if now is None else float(now)
    with _connect() as conn:
        remaining = _login_lock_until(conn, username, now_val) - now_val
    return max(0, int(math.ceil(remaining))) if remaining > 0 else 0


def _record_login_failure(conn: sqlite3.Connection, username: str, now: float) -> float:
    max_attempts = _login_max_attempts()
    window = _login_window_seconds()
    lockout = _login_lockout_seconds()
    row = conn.execute(
        "SELECT failed_count, window_started_at, locked_until "
        "FROM oauth_login_throttle WHERE username = ?",
        (username,),
    ).fetchone()
    count = 1
    window_start = now
    if row is not None:
        prev_window = row["window_started_at"]
        prev_lock = row["locked_until"]
        window_expired = (
            prev_window is not None and now - float(prev_window) > window
        )
        lock_expired = prev_lock is not None and float(prev_lock) <= now
        if not window_expired and not lock_expired:
            count = int(row["failed_count"] or 0) + 1
            window_start = (
                float(prev_window) if prev_window is not None else now
            )
    locked_until = now + lockout if count >= max_attempts else None
    conn.execute(
        "INSERT INTO oauth_login_throttle "
        "(username, failed_count, window_started_at, locked_until, updated_at) "
        "VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(username) DO UPDATE SET failed_count = excluded.failed_count, "
        "window_started_at = excluded.window_started_at, "
        "locked_until = excluded.locked_until, updated_at = excluded.updated_at",
        (username, count, window_start, locked_until, now),
    )
    return float(locked_until) if locked_until is not None else 0.0


def _clear_login_failures(conn: sqlite3.Connection, username: str) -> None:
    conn.execute(
        "DELETE FROM oauth_login_throttle WHERE username = ?", (username,),
    )


def verify_user_password(
    username: str, password: str, *, update_last_login: bool = True,
) -> Optional[dict[str, Any]]:
    if not isinstance(username, str) or not isinstance(password, str):
        return None
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM oauth_users WHERE username = ?", (username,),
        ).fetchone()
        if row is None or row["disabled"]:
            # Perform a comparable hash even for unknown/disabled users.
            _verify_password(password, _DUMMY_PASSWORD_HASH)
            return None
        now = time.time()
        if _login_lock_until(conn, username, now) > 0:
            _verify_password(password, _DUMMY_PASSWORD_HASH)
            return None
        if not _verify_password(password, str(row["password_hash"])):
            if not row["oidc_subject"]:
                _record_login_failure(conn, username, now)
            return None
        if update_last_login:
            conn.execute(
                "UPDATE oauth_users SET last_login = ? WHERE username = ?",
                (now, username),
            )
            _clear_login_failures(conn, username)
            row = conn.execute(
                "SELECT * FROM oauth_users WHERE username = ?", (username,),
            ).fetchone()
    return _public_user(row)


def _mark_last_login(username: str) -> None:
    with _connect() as conn:
        conn.execute(
            "UPDATE oauth_users SET last_login = ? WHERE username = ?",
            (time.time(), username),
        )
        _clear_login_failures(conn, username)


# ---------------------------------------------------------------------------
# TOTP multi-factor authentication (RFC 6238, SHA1, 30 s, 6 digits)
# ---------------------------------------------------------------------------

def _totp_window() -> int:
    return max(0, min(5, _int_env("JAMBU_OAUTH_TOTP_WINDOW", 1)))


def _mfa_challenge_ttl() -> int:
    return _int_env("JAMBU_OAUTH_MFA_CHALLENGE_TTL", 300)


def _mfa_max_attempts() -> int:
    return _int_env("JAMBU_OAUTH_MFA_MAX_ATTEMPTS", 5)


def _totp_encode_secret(raw: bytes) -> str:
    return base64.b32encode(raw).decode("ascii").rstrip("=")


def _totp_decode_secret(secret: str) -> bytes:
    text = str(secret or "").strip().replace(" ", "").upper()
    text += "=" * (-len(text) % 8)
    return base64.b32decode(text, casefold=True)


def _totp_code(
    secret: str, *, at: float, digits: int = 6, period: int = 30,
) -> str:
    key = _totp_decode_secret(secret)
    counter = int(at // period)
    digest = hmac.new(
        key, counter.to_bytes(8, "big"), hashlib.sha1,
    ).digest()
    offset = digest[-1] & 0x0F
    value = (
        int.from_bytes(digest[offset:offset + 4], "big") & 0x7FFFFFFF
    ) % (10 ** digits)
    return str(value).zfill(digits)


def _match_totp_step(secret: str, code: str, at: float) -> Optional[int]:
    raw = str(code or "").strip().replace(" ", "").replace("-", "")
    if not re.match(r"^\d{6}$", raw):
        return None
    try:
        current = int(at // 30)
        window = _totp_window()
        for step in range(current - window, current + window + 1):
            expected = _totp_code(secret, at=step * 30)
            if hmac.compare_digest(raw, expected):
                return step
    except Exception:  # noqa: BLE001 - malformed secret/input
        return None
    return None


def enroll_totp(username: str) -> dict[str, Any]:
    """Generate a pending TOTP secret and otpauth URI for *username*."""
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM oauth_users WHERE username = ?", (username,),
        ).fetchone()
        if row is None:
            raise ValueError(f"unknown user: {username}")
        if row["disabled"]:
            raise ValueError("user is disabled")
        if row["oidc_subject"]:
            raise ValueError("federated users authenticate via their OIDC provider")
        if row["totp_confirmed_at"]:
            raise ValueError("TOTP is already enabled; disable it first")
        secret = _totp_encode_secret(secrets.token_bytes(20))
        protected_secret = _protect_secret(secret, context=f"totp:{username}")
        conn.execute(
            "UPDATE oauth_users SET totp_secret = ?, totp_confirmed_at = NULL, "
            "totp_last_step = NULL WHERE username = ?",
            (protected_secret, username),
        )
        conn.execute(
            "DELETE FROM oauth_mfa_challenges WHERE username = ?", (username,),
        )
        conn.execute(
            "DELETE FROM oauth_recovery_codes WHERE username = ?", (username,),
        )
    issuer = (os.environ.get("JAMBU_OAUTH_TOTP_ISSUER") or "Jambubrowser").strip()
    issuer = issuer or "Jambubrowser"
    label = f"{quote(issuer, safe='')}:{quote(username, safe='')}"
    uri = (
        f"otpauth://totp/{label}?secret={secret}"
        f"&issuer={quote(issuer, safe='')}"
        "&algorithm=SHA1&digits=6&period=30"
    )
    return {
        "username": username,
        "secret": secret,
        "provisioning_uri": uri,
        "confirmed": False,
        "mfa_enabled": False,
    }


def confirm_totp(
    username: str, code: str, *, at: Optional[float] = None,
) -> dict[str, Any]:
    """Confirm a pending TOTP secret with a valid code (one-time step)."""
    now = time.time() if at is None else float(at)
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM oauth_users WHERE username = ?", (username,),
        ).fetchone()
        if row is None:
            raise ValueError(f"unknown user: {username}")
        if row["disabled"]:
            raise ValueError("user is disabled")
        stored_secret = row["totp_secret"]
        if not stored_secret:
            raise ValueError("no pending TOTP enrollment")
        if row["totp_confirmed_at"]:
            raise ValueError("TOTP is already confirmed")
        secret = _unprotect_secret(
            str(stored_secret), context=f"totp:{username}",
        )
        step = _match_totp_step(secret, code, now)
        if step is None:
            raise ValueError("invalid authenticator code")
        conn.execute(
            "UPDATE oauth_users SET totp_confirmed_at = ?, totp_last_step = ? "
            "WHERE username = ?",
            (now, step, username),
        )
    return {"username": username, "confirmed": True, "mfa_enabled": True}


def disable_totp(username: str) -> bool:
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE oauth_users SET totp_secret = NULL, totp_confirmed_at = NULL, "
            "totp_last_step = NULL WHERE username = ? "
            "AND (totp_secret IS NOT NULL OR totp_confirmed_at IS NOT NULL)",
            (username,),
        )
        conn.execute(
            "DELETE FROM oauth_mfa_challenges WHERE username = ?", (username,),
        )
        conn.execute(
            "DELETE FROM oauth_recovery_codes WHERE username = ?", (username,),
        )
        return cur.rowcount > 0


def totp_status(username: str) -> dict[str, Any]:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM oauth_users WHERE username = ?", (username,),
        ).fetchone()
        if row is None:
            recovery_remaining = 0
        else:
            recovery_remaining = int(conn.execute(
                "SELECT COUNT(*) AS n FROM oauth_recovery_codes "
                "WHERE username = ? AND used = 0",
                (username,),
            ).fetchone()["n"])
    if row is None:
        return {
            "username": username, "exists": False,
            "mfa_enabled": False, "mfa_pending": False,
            "recovery_codes_remaining": 0,
        }
    return {
        "username": username,
        "exists": True,
        "mfa_enabled": bool(row["totp_secret"] and row["totp_confirmed_at"]),
        "mfa_pending": bool(row["totp_secret"] and not row["totp_confirmed_at"]),
        "confirmed_at": (
            float(row["totp_confirmed_at"])
            if row["totp_confirmed_at"] is not None else None
        ),
        "recovery_codes_remaining": recovery_remaining,
    }


# ---------------------------------------------------------------------------
# TOTP recovery/backup codes (hashed, single-use, regenerable)
# ---------------------------------------------------------------------------

def _normalize_recovery_code(raw: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(raw or "").upper())


def _hash_recovery_code(normalized: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.sha256(salt + normalized.encode("ascii")).digest()
    salt_s = base64.urlsafe_b64encode(salt).decode("ascii").rstrip("=")
    digest_s = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return f"sha256${salt_s}${digest_s}"


def _verify_recovery_hash(normalized: str, encoded: str) -> bool:
    try:
        scheme, salt_s, digest_s = str(encoded).split("$", 2)
        if scheme != "sha256":
            return False
        salt = base64.urlsafe_b64decode(salt_s + "=" * (-len(salt_s) % 4))
        expected = base64.urlsafe_b64decode(
            digest_s + "=" * (-len(digest_s) % 4)
        )
        actual = hashlib.sha256(salt + normalized.encode("ascii")).digest()
        return hmac.compare_digest(actual, expected)
    except Exception:  # noqa: BLE001 - malformed stored hash/input
        return False


def generate_recovery_codes(
    username: str, *, count: Optional[int] = None,
) -> dict[str, Any]:
    """Regenerate hashed single-use recovery codes (plaintext shown once)."""
    if count is None:
        count = max(
            1, min(20, _int_env("JAMBU_OAUTH_RECOVERY_CODE_COUNT", 8)),
        )
    else:
        count = int(count)
        if count < 1 or count > 20:
            raise ValueError("count must be between 1 and 20")
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM oauth_users WHERE username = ?", (username,),
        ).fetchone()
        if row is None:
            raise ValueError(f"unknown user: {username}")
        if row["disabled"]:
            raise ValueError("user is disabled")
        if row["oidc_subject"]:
            raise ValueError("federated users authenticate via their OIDC provider")
        if not (row["totp_secret"] and row["totp_confirmed_at"]):
            raise ValueError("enable TOTP before generating recovery codes")
        normalized_codes: set[str] = set()
        while len(normalized_codes) < count:
            raw = secrets.token_bytes(10)
            code = base64.b32encode(raw).decode("ascii").rstrip("=")
            normalized_codes.add(code.upper())
        now = time.time()
        conn.execute(
            "DELETE FROM oauth_recovery_codes WHERE username = ?", (username,),
        )
        display_codes = []
        for normalized in sorted(normalized_codes):
            conn.execute(
                "INSERT INTO oauth_recovery_codes "
                "(username, code_hash, created_at, used) VALUES (?, ?, ?, 0)",
                (username, _hash_recovery_code(normalized), now),
            )
            display_codes.append(
                "-".join(
                    normalized[i:i + 4]
                    for i in range(0, len(normalized), 4)
                ),
            )
    return {
        "username": username,
        "count": count,
        "codes": display_codes,
        "remaining": count,
    }


def recovery_code_status(username: str) -> dict[str, Any]:
    with _connect() as conn:
        user = conn.execute(
            "SELECT username FROM oauth_users WHERE username = ?", (username,),
        ).fetchone()
        if user is None:
            return {
                "username": username, "exists": False, "total": 0,
                "remaining": 0, "used": 0, "created_at": None,
                "last_used_at": None,
            }
        row = conn.execute(
            "SELECT COUNT(*) AS total, "
            "COALESCE(SUM(CASE WHEN used = 0 THEN 1 ELSE 0 END), 0) AS remaining, "
            "MIN(created_at) AS created_at, MAX(used_at) AS last_used_at "
            "FROM oauth_recovery_codes WHERE username = ?",
            (username,),
        ).fetchone()
    total = int(row["total"] or 0)
    remaining = int(row["remaining"] or 0)
    return {
        "username": username,
        "exists": True,
        "total": total,
        "remaining": remaining,
        "used": total - remaining,
        "created_at": (
            float(row["created_at"]) if row["created_at"] is not None else None
        ),
        "last_used_at": (
            float(row["last_used_at"])
            if row["last_used_at"] is not None else None
        ),
    }


def clear_recovery_codes(username: str) -> int:
    with _connect() as conn:
        cur = conn.execute(
            "DELETE FROM oauth_recovery_codes WHERE username = ?", (username,),
        )
        return int(cur.rowcount)


def _consume_recovery_code(
    conn: sqlite3.Connection, username: str, raw_code: str, now: float,
) -> bool:
    normalized = _normalize_recovery_code(raw_code)
    if not re.match(r"^[A-Z2-7]{16}$", normalized):
        return False
    rows = conn.execute(
        "SELECT code_hash FROM oauth_recovery_codes "
        "WHERE username = ? AND used = 0",
        (username,),
    ).fetchall()
    matched: Optional[str] = None
    for row in rows:
        encoded = str(row["code_hash"])
        if _verify_recovery_hash(normalized, encoded):
            matched = encoded
    if matched is None:
        return False
    updated = conn.execute(
        "UPDATE oauth_recovery_codes SET used = 1, used_at = ? "
        "WHERE username = ? AND code_hash = ? AND used = 0",
        (now, username, matched),
    )
    return updated.rowcount == 1


def verify_and_consume_recovery_code(
    username: str, code: str, *, at: Optional[float] = None,
) -> bool:
    """Consume one recovery code for *username*; True only once."""
    now = time.time() if at is None else float(at)
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM oauth_users WHERE username = ?", (username,),
        ).fetchone()
        if (
            row is None or row["disabled"]
            or not (row["totp_secret"] and row["totp_confirmed_at"])
        ):
            return False
        return _consume_recovery_code(conn, username, code, now)


def _canonical_auth_params(
    params: dict[str, str], *, client_id: str, redirect_uri: str,
    challenge: str, scopes: list[str], resource: str,
) -> dict[str, str]:
    return {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "scope": " ".join(scopes),
        "resource": resource,
        "state": params.get("state", ""),
    }


def _create_mfa_challenge(
    conn: sqlite3.Connection, username: str, canonical: dict[str, str],
    now: float,
) -> str:
    token = secrets.token_urlsafe(32)
    conn.execute(
        "DELETE FROM oauth_mfa_challenges WHERE expires_at <= ? OR used = 1",
        (now,),
    )
    conn.execute(
        "INSERT INTO oauth_mfa_challenges "
        "(token_hash, username, params_json, created_at, expires_at, attempts, used) "
        "VALUES (?, ?, ?, ?, ?, 0, 0)",
        (
            _hash_token(token), username,
            json.dumps(canonical, separators=(",", ":")),
            now, now + _mfa_challenge_ttl(),
        ),
    )
    return token


def _verify_totp_for_user(
    conn: sqlite3.Connection, row: sqlite3.Row, code: str, now: float,
) -> bool:
    stored_secret = row["totp_secret"]
    if not stored_secret or not row["totp_confirmed_at"]:
        return False
    secret = _unprotect_secret(
        str(stored_secret), context=f"totp:{row['username']}",
    )
    step = _match_totp_step(secret, code, now)
    if step is None:
        return False
    last_step = row["totp_last_step"]
    if last_step is not None and step <= int(last_step):
        return False
    updated = conn.execute(
        "UPDATE oauth_users SET totp_last_step = ? WHERE username = ? "
        "AND (totp_last_step IS NULL OR totp_last_step < ?)",
        (step, row["username"], step),
    )
    return updated.rowcount == 1


def _verify_second_factor_for_user(
    conn: sqlite3.Connection, row: sqlite3.Row, code: str, now: float,
) -> bool:
    if _verify_totp_for_user(conn, row, code, now):
        return True
    normalized = _normalize_recovery_code(code)
    if re.match(r"^[A-Z2-7]{16}$", normalized):
        if _consume_recovery_code(conn, str(row["username"]), normalized, now):
            log.warning(
                "OAuth user %s authenticated with a recovery code",
                row["username"],
            )
            return True
    return False


def _consume_mfa_challenge(
    token: str, otp: str, canonical: dict[str, str], now: float,
) -> tuple[Optional[dict[str, Any]], str, bool]:
    """Verify TOTP or a recovery code against a pending challenge.

    Returns ``(user, error, retryable)``. Success consumes the challenge and
    updates last_login; wrong codes count toward both the challenge attempt cap
    and the per-account login lockout.
    """
    token_hash = _hash_token(token)
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM oauth_mfa_challenges WHERE token_hash = ?",
            (token_hash,),
        ).fetchone()
        if (
            row is None or row["used"]
            or float(row["expires_at"]) <= now
            or int(row["attempts"]) >= _mfa_max_attempts()
        ):
            return None, "Sign-in expired or too many attempts; sign in again", False
        try:
            stored = json.loads(str(row["params_json"]))
        except json.JSONDecodeError:
            stored = None
        if stored != canonical:
            conn.execute(
                "UPDATE oauth_mfa_challenges SET used = 1 WHERE token_hash = ?",
                (token_hash,),
            )
            return None, "Sign-in expired; sign in again", False
        user = conn.execute(
            "SELECT * FROM oauth_users WHERE username = ?", (row["username"],),
        ).fetchone()
        if user is None or user["disabled"]:
            conn.execute(
                "UPDATE oauth_mfa_challenges SET used = 1 WHERE token_hash = ?",
                (token_hash,),
            )
            return None, "Invalid username or password", False
        if _login_lock_until(conn, str(user["username"]), now) > 0:
            conn.execute(
                "UPDATE oauth_mfa_challenges SET used = 1 WHERE token_hash = ?",
                (token_hash,),
            )
            return None, "Too many failed attempts; try again later", False
        if _verify_second_factor_for_user(conn, user, otp, now):
            updated = conn.execute(
                "UPDATE oauth_mfa_challenges SET used = 1 "
                "WHERE token_hash = ? AND used = 0",
                (token_hash,),
            )
            if updated.rowcount != 1:
                return None, "Sign-in expired; sign in again", False
            conn.execute(
                "UPDATE oauth_users SET last_login = ? WHERE username = ?",
                (now, user["username"]),
            )
            _clear_login_failures(conn, str(user["username"]))
            user = conn.execute(
                "SELECT * FROM oauth_users WHERE username = ?", (user["username"],),
            ).fetchone()
            return _public_user(user), "", False
        locked_until = _record_login_failure(conn, str(user["username"]), now)
        locked = locked_until > now
        attempts = int(row["attempts"]) + 1
        exhausted = locked or attempts >= _mfa_max_attempts()
        conn.execute(
            "UPDATE oauth_mfa_challenges SET attempts = ?, used = ? "
            "WHERE token_hash = ?",
            (attempts, 1 if exhausted else 0, token_hash),
        )
        if locked:
            return None, "Too many failed attempts; try again later", False
        if exhausted:
            return None, "Too many invalid codes; sign in again", False
        return None, "Invalid authenticator code", True


def sync_bootstrap_users() -> None:
    """Create users from JAMBU_OAUTH_USERS JSON (existing users unchanged).

    Format: ``{"alice": "password", "bob": {"password": "...", "role": "admin"}}``
    """
    raw = (os.environ.get("JAMBU_OAUTH_USERS") or "").strip()
    if not raw:
        return
    cache_key = (_db_path(), raw)
    if cache_key in _BOOTSTRAP_CACHE:
        return
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        log.warning("JAMBU_OAUTH_USERS is not valid JSON")
        _BOOTSTRAP_CACHE.add(cache_key)
        return
    if not isinstance(data, dict):
        _BOOTSTRAP_CACHE.add(cache_key)
        return
    for username, entry in data.items():
        if isinstance(entry, str):
            password, role = entry, "user"
        elif isinstance(entry, dict):
            password = entry.get("password")
            role = entry.get("role") or "user"
        else:
            continue
        if not isinstance(password, str):
            continue
        try:
            create_user(str(username), password, str(role))
        except ValueError as exc:
            message = str(exc)
            if "already exists" not in message:
                log.warning("bootstrap user %s skipped: %s", username, message)
    _BOOTSTRAP_CACHE.add(cache_key)


def login_required() -> bool:
    sync_bootstrap_users()
    if (os.environ.get("JAMBU_OAUTH_REQUIRE_LOGIN") or "").lower() in (
        "1", "true", "yes", "on",
    ):
        return True
    return user_count() > 0 or oidc_config() is not None or signup_enabled()


def _session_secret_bytes() -> bytes:
    raw = (
        (os.environ.get("JAMBU_OAUTH_SESSION_SECRET") or "").strip()
        or (os.environ.get("JAMBU_MCP_STATE_KEY") or "").strip()
        or (os.environ.get("JAMBU_MCP_OAUTH_SECRET") or "").strip()
        or (os.environ.get("JAMBU_MCP_TOKEN") or "").strip()
        or "jambubrowser-oauth-session-dev-key"
    )
    return hashlib.sha256(raw.encode("utf-8")).digest()


def _session_ttl() -> int:
    return _int_env("JAMBU_OAUTH_SESSION_TTL", 8 * 3600)


def _session_epoch(username: str) -> int:
    if not username:
        return 0
    with _connect() as conn:
        row = conn.execute(
            "SELECT session_epoch FROM oauth_users WHERE username = ?",
            (username,),
        ).fetchone()
    return int(row["session_epoch"] or 0) if row is not None else 0


def sign_session(username: str, *, now: Optional[float] = None) -> str:
    now_val = time.time() if now is None else float(now)
    payload = {
        "sub": username,
        "iat": int(now_val),
        "exp": int(now_val) + _session_ttl(),
        "ep": _session_epoch(username),
    }
    encoded = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":")).encode("utf-8")
    ).decode("ascii").rstrip("=")
    sig = hmac.new(
        _session_secret_bytes(), encoded.encode("ascii"), hashlib.sha256,
    ).hexdigest()
    return f"{encoded}.{sig}"


def verify_session(token: Optional[str], *, now: Optional[float] = None) -> Optional[dict[str, Any]]:
    if not token or "." not in token:
        return None
    encoded, sig = token.rsplit(".", 1)
    expected = hmac.new(
        _session_secret_bytes(), encoded.encode("ascii"), hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected, sig):
        return None
    try:
        payload = json.loads(
            base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode("utf-8")
        )
    except Exception:  # noqa: BLE001 - malformed cookie payload
        return None
    if not isinstance(payload, dict):
        return None
    now_val = time.time() if now is None else float(now)
    try:
        exp = int(payload.get("exp") or 0)
    except (TypeError, ValueError):
        return None
    if exp <= now_val:
        return None
    sub = str(payload.get("sub") or "")
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM oauth_users WHERE username = ?", (sub,),
        ).fetchone()
    if row is None or row["disabled"]:
        return None
    token_epoch = int(payload.get("ep") or 0)
    user_epoch = int(row["session_epoch"] or 0)
    if token_epoch != user_epoch:
        return None
    return _public_user(row)


def _session_user(request: Request) -> Optional[dict[str, Any]]:
    return verify_session(request.cookies.get(SESSION_COOKIE))


def _is_secure_request(request: Request) -> bool:
    proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip()
    return request.url.scheme == "https" or proto == "https"


def _set_session_cookie(response: Response, username: str, request: Request) -> None:
    response.set_cookie(
        SESSION_COOKIE, sign_session(username), max_age=_session_ttl(),
        path="/oauth", httponly=True, samesite="lax",
        secure=_is_secure_request(request),
    )


_DUMMY_PASSWORD_HASH = _hash_password("dummy-password-for-timing")


# ---------------------------------------------------------------------------
# Email delivery, self-signup verification and password reset
# ---------------------------------------------------------------------------

def _truthy_env(name: str) -> bool:
    return (os.environ.get(name) or "").strip().lower() in (
        "1", "true", "yes", "on",
    )


def signup_enabled() -> bool:
    return _truthy_env("JAMBU_OAUTH_SIGNUP_ENABLED")


def password_reset_enabled() -> bool:
    return _truthy_env("JAMBU_OAUTH_PASSWORD_RESET_ENABLED")


def _verify_ttl() -> int:
    return _int_env("JAMBU_OAUTH_VERIFY_TTL", 24 * 3600)


def _reset_ttl() -> int:
    return _int_env("JAMBU_OAUTH_RESET_TTL", 1800)


def _email_backend() -> str:
    raw = (os.environ.get("JAMBU_OAUTH_EMAIL_BACKEND") or "").strip().lower()
    if raw in ("console", "log"):
        return "console"
    if raw == "smtp":
        return "smtp" if (os.environ.get("JAMBU_OAUTH_SMTP_HOST") or "").strip() else "unconfigured"
    if (os.environ.get("JAMBU_OAUTH_SMTP_HOST") or "").strip():
        return "smtp"
    return "unconfigured"


def _email_link_base(request: Request) -> str:
    explicit = (os.environ.get("JAMBU_OAUTH_EMAIL_LINK_BASE") or "").strip()
    if explicit:
        return explicit.rstrip("/")
    return request_base_url(request.scope).rstrip("/")


_DEFAULT_EMAIL_TEMPLATES: dict[str, dict[str, str]] = {
    "verify": {
        "subject": "Verify your Jambubrowser account",
        "body": (
            "Verify your Jambubrowser account by opening:\n\n"
            "{link}\n\nThis link expires in {hours} hour(s)."
        ),
    },
    "reset": {
        "subject": "Reset your Jambubrowser password",
        "body": (
            "Reset your Jambubrowser password by opening:\n\n"
            "{link}\n\nThis link expires in {minutes} minute(s). "
            "If you did not request this, ignore this email."
        ),
    },
    "change_email": {
        "subject": "Confirm your new Jambubrowser email",
        "body": (
            "Confirm the email change for {username} by opening:\n\n"
            "{link}\n\nThis link expires in {minutes} minute(s)."
        ),
    },
}


def _email_template_overrides(kind: str) -> dict[str, str]:
    overrides: dict[str, str] = {}
    raw = (os.environ.get("JAMBU_OAUTH_EMAIL_TEMPLATES") or "").strip()
    if raw:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            log.warning("JAMBU_OAUTH_EMAIL_TEMPLATES is not valid JSON")
            parsed = None
        if isinstance(parsed, dict):
            entry = parsed.get(kind)
            if isinstance(entry, dict):
                for field in ("subject", "body"):
                    if isinstance(entry.get(field), str):
                        overrides[field] = entry[field]
    directory = (os.environ.get("JAMBU_OAUTH_EMAIL_TEMPLATES_DIR") or "").strip()
    if directory:
        for field in ("subject", "body"):
            path = os.path.join(directory, f"{kind}_{field}.txt")
            if os.path.isfile(path):
                try:
                    with open(path, "r", encoding="utf-8") as handle:
                        overrides[field] = handle.read().rstrip("\n")
                except OSError as exc:
                    log.warning("cannot read email template %s: %s", path, exc)
    return overrides


def _render_email_template(
    kind: str, fields: dict[str, Any],
) -> tuple[str, str]:
    defaults = _DEFAULT_EMAIL_TEMPLATES[kind]
    overrides = _email_template_overrides(kind)
    values = dict(fields)
    if "hours" in values:
        values.setdefault("expires_hours", values["hours"])
    if "minutes" in values:
        values.setdefault("expires_minutes", values["minutes"])
    values.setdefault("app_name", "Jambubrowser")
    try:
        subject = overrides.get("subject", defaults["subject"]).format(**values)
        body = overrides.get("body", defaults["body"]).format(**values)
        return subject, body
    except Exception as exc:  # noqa: BLE001 - invalid custom template
        log.warning(
            "OAuth email template %s is invalid (%s); using defaults",
            kind, exc,
        )
        return (
            defaults["subject"].format(**values),
            defaults["body"].format(**values),
        )


def _render_and_deliver_email(
    kind: str, to_address: str, fields: dict[str, Any],
) -> None:
    subject, body = _render_email_template(kind, fields)
    _deliver_email(to_address, subject, body)


def _base_email_fields(
    *, username: str, email: str, link: str, minutes: int = 0,
    hours: int = 0,
) -> dict[str, Any]:
    return {
        "username": username,
        "email": email,
        "link": link,
        "hours": hours,
        "minutes": minutes,
        "expires_hours": hours,
        "expires_minutes": minutes,
        "issuer": _webauthn_rp_name(),
        "app_name": "Jambubrowser",
    }


def _edge_request_state(
    request: Request,
) -> tuple[Optional[dict[str, Any]], Optional[dict[str, Any]]]:
    try:
        settings = edge_auth_from_env()
    except EdgeAuthError as exc:
        log.debug(
            "OAuth edge header signing configuration invalid: %s",
            str(exc)[:200],
        )
        return None, None
    if settings is None:
        return None, None
    context = edge_context_from_headers(
        request.headers,
        method=request.method,
        path=request.url.path,
        secret=settings["secret"],
        client_ip_header=settings["client_ip_header"],
        timestamp_header=settings["timestamp_header"],
        signature_header=settings["signature_header"],
        captcha_header=settings["captcha_header"],
        max_skew=settings["max_skew"],
    )
    return settings, context


def _client_ip(request: Request) -> str:
    _edge_settings, edge_context = _edge_request_state(request)
    if edge_context is not None:
        return str(edge_context["client_ip"])[:64]
    if _truthy_env("JAMBU_OAUTH_TRUST_FORWARDED_FOR"):
        forwarded = (request.headers.get("x-forwarded-for") or "").split(",")[0]
        if forwarded.strip():
            return forwarded.strip()[:64]
    client = request.client
    host = getattr(client, "host", None) if client is not None else None
    return str(host or "unknown")[:64]


def _ip_rate_config(scope: str) -> tuple[int, int]:
    if scope in ("signup", "resend"):
        return (
            max(1, _int_env("JAMBU_OAUTH_SIGNUP_RATE_LIMIT", 10)),
            max(1, _int_env("JAMBU_OAUTH_SIGNUP_RATE_WINDOW", 300)),
        )
    if scope == "reset":
        return (
            max(1, _int_env("JAMBU_OAUTH_RESET_RATE_LIMIT", 10)),
            max(1, _int_env("JAMBU_OAUTH_RESET_RATE_WINDOW", 300)),
        )
    if scope == "passkey_login":
        return (
            max(1, _int_env("JAMBU_OAUTH_PASSKEY_RATE_LIMIT", 30)),
            max(1, _int_env("JAMBU_OAUTH_PASSKEY_RATE_WINDOW", 300)),
        )
    return (
        max(1, _int_env("JAMBU_OAUTH_EMAIL_CHANGE_RATE_LIMIT", 5)),
        max(1, _int_env("JAMBU_OAUTH_EMAIL_CHANGE_RATE_WINDOW", 300)),
    )


def _check_ip_rate_limit_sqlite(
    scope: str, ip: str, *, now: Optional[float] = None,
) -> tuple[bool, int]:
    """Record an attempt for (scope, ip) in SQLite; return (allowed, retry)."""
    now_val = time.time() if now is None else float(now)
    max_attempts, window = _ip_rate_config(scope)
    with _connect() as conn:
        conn.execute(
            "DELETE FROM oauth_ip_throttle WHERE scope = ? "
            "AND window_started_at + ? <= ? "
            "AND (blocked_until IS NULL OR blocked_until <= ?)",
            (scope, window, now_val, now_val),
        )
        row = conn.execute(
            "SELECT * FROM oauth_ip_throttle WHERE scope = ? AND ip = ?",
            (scope, ip),
        ).fetchone()
        if row is not None and row["blocked_until"] is not None:
            blocked_until = float(row["blocked_until"])
            if blocked_until > now_val:
                return False, max(1, int(math.ceil(blocked_until - now_val)))
        window_expired = (
            row is None
            or now_val - float(row["window_started_at"]) > window
            or (
                row["blocked_until"] is not None
                and float(row["blocked_until"]) <= now_val
            )
        )
        if window_expired:
            count = 1
            window_start = now_val
        else:
            count = int(row["attempt_count"]) + 1
            window_start = float(row["window_started_at"])
        blocked_until = None
        if count > max_attempts:
            blocked_until = max(now_val + 1.0, window_start + window)
            retry_after = max(1, int(math.ceil(blocked_until - now_val)))
        else:
            retry_after = 0
        conn.execute(
            "INSERT INTO oauth_ip_throttle "
            "(scope, ip, attempt_count, window_started_at, blocked_until, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(scope, ip) DO UPDATE SET "
            "attempt_count = excluded.attempt_count, "
            "window_started_at = excluded.window_started_at, "
            "blocked_until = excluded.blocked_until, "
            "updated_at = excluded.updated_at",
            (scope, ip, count, window_start, blocked_until, now_val),
        )
    return blocked_until is None, retry_after


_RATE_LIMIT_STATE_LOCK = threading.Lock()
_RATE_LIMIT_FALLBACK_COUNT = 0
_RATE_LIMIT_LAST_ERROR: Optional[str] = None


def reset_rate_limit_state() -> None:
    """Clear Redis fallback counters and last error (tests/store resets)."""
    global _RATE_LIMIT_FALLBACK_COUNT, _RATE_LIMIT_LAST_ERROR
    with _RATE_LIMIT_STATE_LOCK:
        _RATE_LIMIT_FALLBACK_COUNT = 0
        _RATE_LIMIT_LAST_ERROR = None


def _rate_limit_backend_name() -> str:
    raw = (os.environ.get("JAMBU_OAUTH_RATE_LIMIT_BACKEND") or "").strip()
    return raw.lower() or "sqlite"


def _record_rate_limit_fallback(exc: Exception) -> None:
    global _RATE_LIMIT_FALLBACK_COUNT, _RATE_LIMIT_LAST_ERROR
    message = str(exc)[:200]
    with _RATE_LIMIT_STATE_LOCK:
        _RATE_LIMIT_FALLBACK_COUNT += 1
        _RATE_LIMIT_LAST_ERROR = message
    log.warning(
        "OAuth IP rate-limit Redis backend unavailable; falling back to "
        "SQLite: %s", message,
    )


def _rate_limit_status() -> dict[str, Any]:
    """Return non-secret rate-limit backend configuration/degradation state."""
    backend_name = _rate_limit_backend_name()
    with _RATE_LIMIT_STATE_LOCK:
        count = _RATE_LIMIT_FALLBACK_COUNT
        last_error = _RATE_LIMIT_LAST_ERROR
    status: dict[str, Any] = {
        "backend": backend_name,
        "sqlite_fallback": True,
        "fallback_count": count,
        "last_fallback_error": last_error,
    }
    if backend_name in ("sqlite", "local"):
        status["backend"] = "sqlite"
        return status
    if backend_name in ("redis", "redis-compatible"):
        status["backend"] = "redis"
        status["url_configured"] = bool(
            (os.environ.get("JAMBU_OAUTH_REDIS_URL") or "").strip()
        )
        try:
            status.update(RedisRateLimitBackend.from_env().describe())
        except RedisRateLimitError as exc:
            status["error"] = str(exc)
        return status
    status["error"] = (
        "JAMBU_OAUTH_RATE_LIMIT_BACKEND must be sqlite or redis"
    )
    return status


def _check_ip_rate_limit(
    scope: str, ip: str, *, now: Optional[float] = None,
) -> tuple[bool, int]:
    """Record an attempt for (scope, ip) in Redis or SQLite fallback.

    Redis-compatible failures and invalid backend configuration are recorded
    in status and transparently fall back to SQLite so throttling never fails
    open when the distributed store is unavailable.
    """
    backend_name = _rate_limit_backend_name()
    if backend_name in ("sqlite", "local"):
        return _check_ip_rate_limit_sqlite(scope, ip, now=now)
    if backend_name in ("redis", "redis-compatible"):
        try:
            backend = RedisRateLimitBackend.from_env()
            max_attempts, window = _ip_rate_config(scope)
            return backend.check(scope, ip, max_attempts, window)
        except RedisRateLimitError as exc:
            _record_rate_limit_fallback(exc)
            return _check_ip_rate_limit_sqlite(scope, ip, now=now)
    exc = RedisRateLimitError(
        f"unsupported JAMBU_OAUTH_RATE_LIMIT_BACKEND: {backend_name!r}"
    )
    _record_rate_limit_fallback(exc)
    return _check_ip_rate_limit_sqlite(scope, ip, now=now)


_CAPTCHA_SCOPES = {
    "login", "signup", "resend", "reset", "change_email", "consent",
}
_DEFAULT_CAPTCHA_SCOPES = (
    "login", "signup", "resend", "reset", "change_email",
)


def _captcha_settings() -> Optional[dict[str, Any]]:
    """Resolve CAPTCHA verifier, protected scopes, policy and replay config."""
    raw = (os.environ.get("JAMBU_OAUTH_CAPTCHA_PROVIDER") or "").strip()
    lowered = raw.lower()
    if not raw or lowered in ("off", "none"):
        return None
    try:
        verifier = captcha_from_env()
        policy = parse_captcha_policy_from_env()
    except CaptchaError as exc:
        raise ValueError(str(exc)) from exc
    if verifier is None:
        return None
    raw_scopes = (
        os.environ.get("JAMBU_OAUTH_CAPTCHA_SCOPES") or ""
    ).strip()
    scopes: set[str] = set()
    if raw_scopes:
        for part in raw_scopes.split(","):
            token = part.strip().lower()
            if not token:
                continue
            if token not in _CAPTCHA_SCOPES:
                raise ValueError(f"unknown CAPTCHA scope: {token!r}")
            scopes.add(token)
    if not scopes:
        scopes = set(_DEFAULT_CAPTCHA_SCOPES)
    token_field = getattr(verifier, "response_field", "captcha_token")
    if not isinstance(token_field, str) or not token_field.strip():
        token_field = "captcha_token"
    replay_raw = os.environ.get("JAMBU_OAUTH_CAPTCHA_REPLAY_PROTECTION")
    if replay_raw is None or not replay_raw.strip():
        replay_protection = True
    else:
        replay_protection = (
            replay_raw.strip().lower() not in ("0", "false", "no", "off")
        )
    replay_backend = (
        (os.environ.get("JAMBU_OAUTH_CAPTCHA_REPLAY_BACKEND") or "sqlite")
        .strip().lower() or "sqlite"
    )
    if replay_backend not in ("sqlite", "redis"):
        raise ValueError(
            "JAMBU_OAUTH_CAPTCHA_REPLAY_BACKEND must be sqlite or redis"
        )
    raw_ttl = (
        os.environ.get("JAMBU_OAUTH_CAPTCHA_REPLAY_TTL") or "300"
    ).strip()
    try:
        replay_ttl = int(raw_ttl)
    except ValueError as exc:
        raise ValueError(
            "JAMBU_OAUTH_CAPTCHA_REPLAY_TTL must be an integer"
        ) from exc
    if not 1 <= replay_ttl <= 86400:
        raise ValueError(
            "JAMBU_OAUTH_CAPTCHA_REPLAY_TTL must be between 1 and 86400"
        )
    return {
        "provider": lowered,
        "scopes": scopes,
        "verifier": verifier,
        "token_field": token_field.strip(),
        "policy": policy,
        "replay_protection": replay_protection,
        "replay_backend": replay_backend,
        "replay_ttl": replay_ttl,
    }


def _captcha_client_config(scope: str) -> tuple[bool, str]:
    """Return (required, token_field) for a CAPTCHA-protected flow scope."""
    try:
        settings = _captcha_settings()
    except ValueError as exc:
        log.warning("OAuth CAPTCHA configuration invalid: %s", str(exc)[:200])
        return True, "captcha_token"
    if settings is None or scope not in settings["scopes"]:
        return False, "captcha_token"
    return True, str(settings["token_field"])


def _captcha_scope_required(scope: str) -> bool:
    return _captcha_client_config(scope)[0]


def _edge_auth_status() -> dict[str, Any]:
    configured = bool(
        (os.environ.get("JAMBU_OAUTH_EDGE_HMAC_SECRET") or "").strip()
        or (os.environ.get("JAMBU_OAUTH_EDGE_HMAC_SECRET_FILE") or "").strip()
    )
    try:
        settings = edge_auth_from_env()
    except EdgeAuthError as exc:
        return {"enabled": configured, "error": str(exc)}
    if settings is None:
        return {"enabled": False}
    return {
        "enabled": True,
        "secret_configured": True,
        "client_ip_header": settings["client_ip_header"],
        "timestamp_header": settings["timestamp_header"],
        "signature_header": settings["signature_header"],
        "captcha_header": settings["captcha_header"],
        "max_skew": settings["max_skew"],
        "captcha_bypass": settings["captcha_bypass"],
    }


def _captcha_status() -> dict[str, Any]:
    """Return non-secret CAPTCHA configuration/status for OAuth status output."""
    raw = (os.environ.get("JAMBU_OAUTH_CAPTCHA_PROVIDER") or "").strip()
    lowered = raw.lower() or "off"
    if lowered in ("off", "none"):
        return {"provider": "off", "enabled": False, "scopes": []}
    status: dict[str, Any] = {"provider": lowered, "enabled": True}
    try:
        settings = _captcha_settings()
    except ValueError as exc:
        status["error"] = str(exc)
        return status
    if settings is None:
        status["enabled"] = False
        status["scopes"] = []
        return status
    status["scopes"] = sorted(settings["scopes"])
    status["token_field"] = settings["token_field"]
    status["replay_protection"] = settings["replay_protection"]
    status["replay_backend"] = settings["replay_backend"]
    status["replay_ttl"] = settings["replay_ttl"]
    status["expected_hostnames"] = list(
        settings["policy"]["expected_hostnames"]
    )
    status["expected_action"] = settings["policy"]["expected_action"]
    status["min_score"] = settings["policy"]["min_score"]
    try:
        metadata = captcha_status(settings["verifier"])
    except CaptchaError as exc:
        status["error"] = str(exc)
        return status
    for key, value in metadata.items():
        if key not in ("scopes", "enabled"):
            status[key] = value
    return status


def _captcha_form_html(scope: str) -> str:
    """Render the configured CAPTCHA widget HTML for a protected form scope."""
    try:
        settings = _captcha_settings()
    except ValueError as exc:
        log.warning("OAuth CAPTCHA configuration invalid: %s", str(exc)[:200])
        return (
            '<p class="error" role="alert">'
            "CAPTCHA verification is currently unavailable.</p>"
        )
    if settings is None or scope not in settings["scopes"]:
        return ""
    try:
        return render_captcha(settings["verifier"])
    except CaptchaError as exc:
        log.warning("OAuth CAPTCHA widget unavailable: %s", str(exc)[:200])
        return (
            '<p class="error" role="alert">'
            "CAPTCHA verification is currently unavailable.</p>"
        )


def _claim_captcha_replay(token: str, settings: dict[str, Any]) -> bool:
    """Atomically record successful CAPTCHA token use; False on replay/error."""
    if not settings.get("replay_protection"):
        return True
    token_hash = _hash_token(token)
    ttl = int(settings["replay_ttl"])
    if settings.get("replay_backend") == "redis":
        try:
            backend = RedisRateLimitBackend.from_env()
            key = f"{backend.prefix}captcha:{token_hash}"
            return backend.claim_once(key, ttl)
        except RedisRateLimitError as exc:
            log.warning(
                "OAuth CAPTCHA replay Redis backend unavailable; falling back "
                "to SQLite: %s", str(exc)[:200],
            )
    try:
        now = time.time()
        with _connect() as conn:
            conn.execute(
                "DELETE FROM oauth_captcha_replay WHERE expires_at <= ?",
                (now,),
            )
            cursor = conn.execute(
                "INSERT OR IGNORE INTO oauth_captcha_replay "
                "(token_hash, expires_at) VALUES (?, ?)",
                (token_hash, now + ttl),
            )
            return cursor.rowcount == 1
    except sqlite3.Error as exc:
        raise CaptchaError(
            f"CAPTCHA replay store unavailable: {str(exc)[:120]}"
        ) from exc


def _captcha_error_page(message: str, status_code: int) -> HTMLResponse:
    return _account_page(
        "CAPTCHA verification failed",
        f'<p class="error" role="alert">{html.escape(message)}</p>',
        status_code=status_code,
    )


def _captcha_failure_response(
    message: str, status_code: int, *, json_mode: bool,
    error: str,
) -> Response:
    if json_mode:
        return JSONResponse(
            {"error": error, "error_description": message},
            status_code=status_code,
            headers={"Cache-Control": "no-store"},
        )
    return _captcha_error_page(message, status_code)


def _captcha_fail(
    message: str, status_code: int, *, json_mode: bool, error: str,
) -> Response:
    return _captcha_failure_response(
        message, status_code, json_mode=json_mode, error=error,
    )


async def _enforce_captcha(
    request: Request, scope: str, params: dict[str, Any], *,
    json_mode: bool = False,
) -> Optional[Response]:
    """Verify CAPTCHA token when enabled for *scope*; return error or None."""
    try:
        settings = _captcha_settings()
    except ValueError as exc:
        log.warning("OAuth CAPTCHA configuration invalid: %s", str(exc)[:200])
        return _captcha_failure_response(
            "CAPTCHA verification is unavailable. Please try again later.", 503,
            json_mode=json_mode, error="captcha_unavailable",
        )
    if settings is None or scope not in settings["scopes"]:
        return None
    edge_settings, edge_context = _edge_request_state(request)
    if (
        edge_settings is not None
        and edge_settings.get("captcha_bypass")
        and edge_context is not None
        and edge_context.get("captcha_verified")
    ):
        return None
    token_field = str(settings["token_field"])
    candidates = (
        params.get(token_field),
        params.get("captcha_token"),
        request.headers.get("x-captcha-token"),
        request.headers.get(token_field),
    )
    token = ""
    for candidate in candidates:
        if isinstance(candidate, str) and candidate.strip():
            token = candidate.strip()
            break
    if not token:
        return _captcha_failure_response(
            "CAPTCHA verification required.", 403,
            json_mode=json_mode, error="captcha_required",
        )
    try:
        allowed = await asyncio.to_thread(
            verify_captcha, settings["verifier"], token,
            remote_ip=_client_ip(request), scope=scope,
            policy=settings["policy"],
        )
        if not allowed:
            return _captcha_failure_response(
                "CAPTCHA verification failed.", 403,
                json_mode=json_mode, error="captcha_failed",
            )
        fresh = await asyncio.to_thread(
            _claim_captcha_replay, token, settings,
        )
    except (CaptchaError, RedisRateLimitError) as exc:
        log.warning(
            "OAuth CAPTCHA verification unavailable: %s", str(exc)[:200],
        )
        return _captcha_failure_response(
            "CAPTCHA verification is unavailable. Please try again later.", 503,
            json_mode=json_mode, error="captcha_unavailable",
        )
    if not fresh:
        return _captcha_failure_response(
            "CAPTCHA verification failed.", 403,
            json_mode=json_mode, error="captcha_failed",
        )
    return None


def _rate_limited_page(retry_after: int) -> HTMLResponse:
    response = _account_page(
        "Too many requests",
        "<p>Too many requests from this address. Please try again later.</p>",
        status_code=429,
    )
    response.headers["Retry-After"] = str(max(1, int(retry_after)))
    return response


def _rate_limited_json_response(
    retry_after: int, message: str = "Too many requests. Please try again later.",
) -> JSONResponse:
    return JSONResponse(
        {"error": "rate_limited", "error_description": message},
        status_code=429,
        headers={
            "Retry-After": str(max(1, int(retry_after))),
            "Cache-Control": "no-store",
        },
    )


def _deliver_email(to_address: str, subject: str, body: str) -> None:
    """Send an email via the configured console or SMTP backend."""
    backend = _email_backend()
    if backend == "console":
        log.info("OAuth email to %s: %s\n%s", to_address, subject, body)
        return
    if backend != "smtp":
        raise RuntimeError("email delivery is not configured")
    host = (os.environ.get("JAMBU_OAUTH_SMTP_HOST") or "").strip()
    if not host:
        raise RuntimeError("SMTP host is not configured")
    port = _int_env("JAMBU_OAUTH_SMTP_PORT", 587)
    timeout = _float_env("JAMBU_OAUTH_SMTP_TIMEOUT", 10.0)
    user = (os.environ.get("JAMBU_OAUTH_SMTP_USER") or "").strip()
    password = (os.environ.get("JAMBU_OAUTH_SMTP_PASSWORD") or "").strip()
    sender = (
        (os.environ.get("JAMBU_OAUTH_SMTP_FROM") or "").strip()
        or user or "no-reply@localhost"
    )
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = sender
    message["To"] = to_address
    message.set_content(body)
    try:
        with smtplib.SMTP(host, port, timeout=timeout) as client:
            starttls = (
                os.environ.get("JAMBU_OAUTH_SMTP_STARTTLS") or "1"
            ).strip().lower()
            if starttls not in ("0", "false", "no", "off"):
                client.ehlo()
                client.starttls(context=ssl.create_default_context())
                client.ehlo()
            if user:
                client.login(user, password)
            client.send_message(message)
    except Exception as exc:  # noqa: BLE001 - surface delivery failure
        raise RuntimeError(f"email delivery failed: {exc}") from exc


def register_signup(username: str, email: str, password: str) -> dict[str, Any]:
    """Create a pending verified-email signup and return its plaintext token."""
    if not isinstance(username, str) or not _USERNAME_RE.match(username):
        raise ValueError(
            "username must be 1-64 chars: letters, digits, '_', '.', '@', '-'"
        )
    clean_email = _normalize_email(email)
    _validate_new_password(password)
    now = time.time()
    token = secrets.token_urlsafe(32)
    with _connect() as conn:
        existing = conn.execute(
            "SELECT username FROM oauth_users WHERE username = ? "
            "OR lower(email) = ?",
            (username, clean_email),
        ).fetchone()
        if existing is not None:
            raise ValueError("username or email is already registered")
        conn.execute(
            "DELETE FROM oauth_signup_tokens WHERE expires_at <= ? OR used = 1",
            (now,),
        )
        pending = conn.execute(
            "SELECT username, email FROM oauth_signup_tokens "
            "WHERE username = ? OR lower(email) = ?",
            (username, clean_email),
        ).fetchall()
        for row in pending:
            if row["username"] != username or str(row["email"]).lower() != clean_email:
                raise ValueError("username or email is awaiting verification")
        conn.execute(
            "DELETE FROM oauth_signup_tokens WHERE username = ? OR lower(email) = ?",
            (username, clean_email),
        )
        conn.execute(
            "INSERT INTO oauth_signup_tokens "
            "(token_hash, username, email, password_hash, created_at, expires_at, used) "
            "VALUES (?, ?, ?, ?, ?, ?, 0)",
            (
                _hash_token(token), username, clean_email,
                _hash_password(password), now, now + _verify_ttl(),
            ),
        )
    return {
        "username": username,
        "email": clean_email,
        "token": token,
        "expires_at": now + _verify_ttl(),
    }


def verify_signup_token(token: str) -> dict[str, Any]:
    """Consume a signup verification token and create the verified account."""
    raw = str(token or "").strip()
    if not raw:
        raise ValueError("verification link is invalid or expired")
    token_hash = _hash_token(raw)
    now = time.time()
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM oauth_signup_tokens WHERE token_hash = ? AND used = 0 "
            "AND expires_at > ?",
            (token_hash, now),
        ).fetchone()
        if row is None:
            raise ValueError("verification link is invalid or expired")
        taken = conn.execute(
            "SELECT username FROM oauth_users WHERE username = ? "
            "OR lower(email) = ?",
            (row["username"], str(row["email"]).lower()),
        ).fetchone()
        if taken is not None:
            conn.execute(
                "UPDATE oauth_signup_tokens SET used = 1 WHERE token_hash = ?",
                (token_hash,),
            )
            raise ValueError("username or email is already registered")
        updated = conn.execute(
            "UPDATE oauth_signup_tokens SET used = 1 "
            "WHERE token_hash = ? AND used = 0",
            (token_hash,),
        )
        if updated.rowcount != 1:
            raise ValueError("verification link is invalid or expired")
        try:
            conn.execute(
                "INSERT INTO oauth_users "
                "(username, password_hash, role, disabled, created_at, email, "
                "session_epoch) VALUES (?, ?, 'user', 0, ?, ?, 0)",
                (
                    row["username"], row["password_hash"], now,
                    str(row["email"]),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError("username or email is already registered") from exc
        user = conn.execute(
            "SELECT * FROM oauth_users WHERE username = ?", (row["username"],),
        ).fetchone()
    return _public_user(user)


def create_password_reset(identifier: str) -> Optional[dict[str, Any]]:
    """Create a single-use reset token for a matching local email account."""
    raw = str(identifier or "").strip()
    if not raw:
        return None
    now = time.time()
    token = secrets.token_urlsafe(32)
    with _connect() as conn:
        if "@" in raw:
            row = conn.execute(
                "SELECT * FROM oauth_users WHERE lower(email) = ?",
                (raw.lower(),),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM oauth_users WHERE username = ?", (raw,),
            ).fetchone()
        if (
            row is None or row["disabled"] or row["oidc_subject"]
            or not row["email"]
        ):
            return None
        conn.execute(
            "DELETE FROM oauth_password_reset_tokens "
            "WHERE username = ? OR expires_at <= ? OR used = 1",
            (row["username"], now),
        )
        conn.execute(
            "INSERT INTO oauth_password_reset_tokens "
            "(token_hash, username, created_at, expires_at, used) "
            "VALUES (?, ?, ?, ?, 0)",
            (_hash_token(token), row["username"], now, now + _reset_ttl()),
        )
        email = str(row["email"])
        username = str(row["username"])
    return {
        "username": username,
        "email": email,
        "token": token,
        "expires_at": now + _reset_ttl(),
    }


def validate_password_reset_token(token: str) -> Optional[dict[str, Any]]:
    raw = str(token or "").strip()
    if not raw:
        return None
    now = time.time()
    with _connect() as conn:
        row = conn.execute(
            "SELECT t.username, u.email, u.disabled, u.oidc_subject "
            "FROM oauth_password_reset_tokens t "
            "JOIN oauth_users u ON u.username = t.username "
            "WHERE t.token_hash = ? AND t.used = 0 AND t.expires_at > ?",
            (_hash_token(raw), now),
        ).fetchone()
    if row is None or row["disabled"] or row["oidc_subject"]:
        return None
    return {"username": str(row["username"]), "email": str(row["email"] or "")}


def consume_password_reset(token: str, password: str) -> dict[str, Any]:
    """Consume a reset token, update password, clear MFA extras and sessions."""
    _validate_new_password(password)
    raw = str(token or "").strip()
    if not raw:
        raise ValueError("reset link is invalid or expired")
    token_hash = _hash_token(raw)
    now = time.time()
    with _connect() as conn:
        row = conn.execute(
            "SELECT t.username, u.disabled, u.oidc_subject "
            "FROM oauth_password_reset_tokens t "
            "JOIN oauth_users u ON u.username = t.username "
            "WHERE t.token_hash = ? AND t.used = 0 AND t.expires_at > ?",
            (token_hash, now),
        ).fetchone()
        if row is None or row["disabled"] or row["oidc_subject"]:
            raise ValueError("reset link is invalid or expired")
        updated = conn.execute(
            "UPDATE oauth_password_reset_tokens SET used = 1 "
            "WHERE token_hash = ? AND used = 0",
            (token_hash,),
        )
        if updated.rowcount != 1:
            raise ValueError("reset link is invalid or expired")
        conn.execute(
            "UPDATE oauth_users SET password_hash = ?, "
            "session_epoch = COALESCE(session_epoch, 0) + 1 WHERE username = ?",
            (_hash_password(password), row["username"]),
        )
        for table in (
            "oauth_mfa_challenges", "oauth_recovery_codes",
            "oauth_login_throttle", "oauth_password_reset_tokens",
            "oauth_webauthn_challenges", "oauth_email_change_tokens",
        ):
            conn.execute(
                f"DELETE FROM {table} WHERE username = ?", (row["username"],),
            )
        user = conn.execute(
            "SELECT * FROM oauth_users WHERE username = ?", (row["username"],),
        ).fetchone()
    return _public_user(user)


def resend_signup_verification(identifier: str) -> Optional[dict[str, Any]]:
    """Rotate a pending signup token and return its new plaintext token."""
    raw = str(identifier or "").strip()
    if not raw:
        return None
    now = time.time()
    with _connect() as conn:
        if "@" in raw:
            row = conn.execute(
                "SELECT * FROM oauth_signup_tokens "
                "WHERE lower(email) = ? AND used = 0 "
                "ORDER BY created_at DESC LIMIT 1",
                (raw.lower(),),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM oauth_signup_tokens "
                "WHERE username = ? AND used = 0 "
                "ORDER BY created_at DESC LIMIT 1",
                (raw,),
            ).fetchone()
        if row is None:
            return None
        existing = conn.execute(
            "SELECT username FROM oauth_users WHERE username = ? "
            "OR lower(email) = ?",
            (row["username"], str(row["email"]).lower()),
        ).fetchone()
        if existing is not None:
            return None
        token = secrets.token_urlsafe(32)
        conn.execute(
            "DELETE FROM oauth_signup_tokens WHERE username = ? "
            "OR lower(email) = ?",
            (row["username"], str(row["email"]).lower()),
        )
        conn.execute(
            "INSERT INTO oauth_signup_tokens "
            "(token_hash, username, email, password_hash, created_at, expires_at, used) "
            "VALUES (?, ?, ?, ?, ?, ?, 0)",
            (
                _hash_token(token), row["username"], str(row["email"]),
                row["password_hash"], now, now + _verify_ttl(),
            ),
        )
    return {
        "username": str(row["username"]),
        "email": str(row["email"]),
        "token": token,
        "expires_at": now + _verify_ttl(),
    }


def _email_change_ttl() -> int:
    return _int_env("JAMBU_OAUTH_EMAIL_CHANGE_TTL", 3600)


def request_email_change(username: str, new_email: str) -> dict[str, Any]:
    """Create a single-use token to confirm a new email for a local user."""
    clean = _normalize_email(new_email)
    now = time.time()
    token = secrets.token_urlsafe(32)
    with _connect() as conn:
        user = conn.execute(
            "SELECT * FROM oauth_users WHERE username = ?", (username,),
        ).fetchone()
        if user is None:
            raise ValueError(f"unknown user: {username}")
        if user["disabled"]:
            raise ValueError("user is disabled")
        if user["oidc_subject"]:
            raise ValueError("federated users manage email at their identity provider")
        if user["email"] and str(user["email"]).lower() == clean:
            raise ValueError("email address is unchanged")
        taken = conn.execute(
            "SELECT username FROM oauth_users WHERE lower(email) = ? "
            "AND username != ?",
            (clean, username),
        ).fetchone()
        if taken is not None:
            raise ValueError("email address is already registered")
        conn.execute(
            "DELETE FROM oauth_email_change_tokens WHERE username = ? "
            "OR expires_at <= ? OR used = 1",
            (username, now),
        )
        conn.execute(
            "INSERT INTO oauth_email_change_tokens "
            "(token_hash, username, new_email, created_at, expires_at, used) "
            "VALUES (?, ?, ?, ?, ?, 0)",
            (
                _hash_token(token), username, clean, now,
                now + _email_change_ttl(),
            ),
        )
        old_email = str(user["email"]) if user["email"] else ""
    return {
        "username": username,
        "old_email": old_email,
        "email": clean,
        "token": token,
        "expires_at": now + _email_change_ttl(),
    }


def confirm_email_change(
    token: str, *, at: Optional[float] = None,
) -> dict[str, Any]:
    """Consume an email-change token and update the user's verified email."""
    raw = str(token or "").strip()
    if not raw:
        raise ValueError("email change link is invalid or expired")
    now = time.time() if at is None else float(at)
    token_hash = _hash_token(raw)
    with _connect() as conn:
        row = conn.execute(
            "SELECT t.username, t.new_email, u.disabled, u.oidc_subject "
            "FROM oauth_email_change_tokens t "
            "JOIN oauth_users u ON u.username = t.username "
            "WHERE t.token_hash = ? AND t.used = 0 AND t.expires_at > ?",
            (token_hash, now),
        ).fetchone()
        if row is None or row["disabled"] or row["oidc_subject"]:
            raise ValueError("email change link is invalid or expired")
        taken = conn.execute(
            "SELECT username FROM oauth_users WHERE lower(email) = ? "
            "AND username != ?",
            (str(row["new_email"]).lower(), row["username"]),
        ).fetchone()
        if taken is not None:
            raise ValueError("email address is already registered")
        updated = conn.execute(
            "UPDATE oauth_email_change_tokens SET used = 1 "
            "WHERE token_hash = ? AND used = 0",
            (token_hash,),
        )
        if updated.rowcount != 1:
            raise ValueError("email change link is invalid or expired")
        conn.execute(
            "UPDATE oauth_users SET email = ? WHERE username = ?",
            (str(row["new_email"]), row["username"]),
        )
        conn.execute(
            "DELETE FROM oauth_email_change_tokens WHERE username = ?",
            (row["username"],),
        )
        user = conn.execute(
            "SELECT * FROM oauth_users WHERE username = ?", (row["username"],),
        ).fetchone()
    return _public_user(user)


# ---------------------------------------------------------------------------
# WebAuthn / passkeys (registration, authentication, credential admin)
# ---------------------------------------------------------------------------

_WEBAUTHN_OAUTH_KEYS = (
    "response_type", "client_id", "redirect_uri", "code_challenge",
    "code_challenge_method", "scope", "resource", "state",
)
_WEBAUTHN_PUBKEY_ALGS = (-7, -257, -35, -36, -8)


def _webauthn_ttl() -> int:
    return _int_env("JAMBU_OAUTH_WEBAUTHN_CHALLENGE_TTL", 300)


def _webauthn_require_uv() -> bool:
    raw = (os.environ.get("JAMBU_OAUTH_WEBAUTHN_REQUIRE_UV") or "").strip().lower()
    return raw not in ("0", "false", "no", "off")


def _webauthn_attestation_settings(
    *, extra_roots: Optional[Sequence[Any]] = None,
    allow_empty_roots: bool = False,
) -> dict[str, Any]:
    policy = (
        os.environ.get("JAMBU_OAUTH_WEBAUTHN_ATTESTATION_POLICY") or "none"
    ).strip().lower()
    if policy not in ("none", "if-present", "required"):
        raise ValueError(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_POLICY must be "
            "none, if-present or required"
        )
    roots: list[bytes] = []
    roots_file = (
        os.environ.get("JAMBU_OAUTH_WEBAUTHN_ATTESTATION_ROOTS_FILE") or ""
    ).strip()
    if roots_file:
        try:
            with open(roots_file, "rb") as handle:
                pem_data = handle.read()
        except OSError as exc:
            raise ValueError(
                f"cannot read attestation roots file: {exc}"
            ) from exc
        try:
            roots = parse_pem_certificates(pem_data)
        except WebAuthnError as exc:
            raise ValueError(str(exc)) from exc
        if not roots:
            raise ValueError("attestation roots file contains no certificates")
    for extra in extra_roots or []:
        raw_root = extra.encode("utf-8") if isinstance(extra, str) else bytes(extra)
        if raw_root not in roots:
            roots.append(raw_root)
    if policy == "required" and not roots and not allow_empty_roots:
        raise ValueError(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_POLICY=required requires "
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_ROOTS_FILE"
        )
    formats = [
        part.strip().lower()
        for part in (
            os.environ.get("JAMBU_OAUTH_WEBAUTHN_ATTESTATION_FORMATS") or ""
        ).split(",")
        if part.strip()
    ]
    aaguids = [
        part.strip().lower().replace("-", "")
        for part in (
            os.environ.get("JAMBU_OAUTH_WEBAUTHN_ATTESTATION_AAGUIDS") or ""
        ).split(",")
        if part.strip()
    ]
    revocation_policy = (
        os.environ.get(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_REVOCATION_POLICY"
        ) or "off"
    ).strip().lower()
    if revocation_policy not in ("off", "if-present", "required"):
        raise ValueError(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_REVOCATION_POLICY must be "
            "off, if-present or required"
        )
    crls: list[bytes] = []
    crls_file = (
        os.environ.get("JAMBU_OAUTH_WEBAUTHN_ATTESTATION_CRLS_FILE") or ""
    ).strip()
    if crls_file:
        try:
            with open(crls_file, "rb") as handle:
                crl_data = handle.read()
        except OSError as exc:
            raise ValueError(
                f"cannot read attestation CRLs file: {exc}"
            ) from exc
        try:
            crls = parse_attestation_crls(crl_data)
        except WebAuthnError as exc:
            raise ValueError(str(exc)) from exc
        if not crls:
            raise ValueError("attestation CRLs file contains no CRLs")
    ocsp_responses: list[bytes] = []
    ocsp_file = (
        os.environ.get("JAMBU_OAUTH_WEBAUTHN_ATTESTATION_OCSP_FILE") or ""
    ).strip()
    if ocsp_file:
        try:
            with open(ocsp_file, "rb") as handle:
                ocsp_data = handle.read()
        except OSError as exc:
            raise ValueError(
                f"cannot read attestation OCSP file: {exc}"
            ) from exc
        try:
            ocsp_responses = parse_attestation_ocsp(ocsp_data)
        except WebAuthnError as exc:
            raise ValueError(str(exc)) from exc
        if not ocsp_responses:
            raise ValueError("attestation OCSP file contains no responses")
    if revocation_policy != "off":
        if policy == "none":
            raise ValueError(
                "attestation revocation policy requires attestation policy "
                "if-present or required"
            )
        if revocation_policy == "required" and policy != "required":
            raise ValueError(
                "attestation revocation policy required requires "
                "attestation policy required"
            )
        if not roots and not allow_empty_roots:
            raise ValueError(
                "attestation revocation checking requires "
                "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_ROOTS_FILE"
            )
        if not crls and not ocsp_responses:
            raise ValueError(
                "attestation revocation checking requires "
                "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_CRLS_FILE or "
                "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_OCSP_FILE"
            )
    return {
        "attestation_policy": policy,
        "attestation_roots": roots,
        "allowed_formats": formats or None,
        "allowed_aaguids": aaguids or None,
        "attestation_crls": crls,
        "attestation_ocsp": ocsp_responses,
        "revocation_policy": revocation_policy,
    }


def _webauthn_mds_settings() -> dict[str, Any]:
    """Parse MDS3 policy, roots, offline/online sources and allowlists."""
    policy = (
        os.environ.get("JAMBU_OAUTH_WEBAUTHN_MDS_POLICY") or "off"
    ).strip().lower() or "off"
    if policy not in ("off", "if-present", "required"):
        raise ValueError(
            "JAMBU_OAUTH_WEBAUTHN_MDS_POLICY must be off, if-present or required"
        )
    if policy == "off":
        return {"policy": "off"}
    roots_file = (
        os.environ.get("JAMBU_OAUTH_WEBAUTHN_MDS_ROOTS_FILE") or ""
    ).strip()
    if not roots_file:
        raise ValueError(
            "JAMBU_OAUTH_WEBAUTHN_MDS_POLICY requires "
            "JAMBU_OAUTH_WEBAUTHN_MDS_ROOTS_FILE"
        )
    try:
        with open(roots_file, "rb") as handle:
            roots_data = handle.read()
    except OSError as exc:
        raise ValueError(f"cannot read MDS roots file: {exc}") from exc
    try:
        roots = parse_pem_certificates(roots_data)
    except WebAuthnError as exc:
        raise ValueError(str(exc)) from exc
    if not roots:
        raise ValueError("MDS roots file contains no certificates")
    try:
        timeout = float(
            (os.environ.get("JAMBU_OAUTH_WEBAUTHN_MDS_TIMEOUT") or "5").strip()
        )
    except ValueError as exc:
        raise ValueError(
            "JAMBU_OAUTH_WEBAUTHN_MDS_TIMEOUT must be numeric"
        ) from exc
    if not 0.5 <= timeout <= 30.0:
        raise ValueError(
            "JAMBU_OAUTH_WEBAUTHN_MDS_TIMEOUT must be between 0.5 and 30 seconds"
        )
    toc_file = (
        os.environ.get("JAMBU_OAUTH_WEBAUTHN_MDS_TOC_FILE") or ""
    ).strip() or None
    statements_dir = (
        os.environ.get("JAMBU_OAUTH_WEBAUTHN_MDS_STATEMENTS_DIR") or ""
    ).strip() or None
    toc_url = (
        os.environ.get("JAMBU_OAUTH_WEBAUTHN_MDS_URL") or ""
    ).strip() or MDS3_DEFAULT_URL
    cache_file = (
        os.environ.get("JAMBU_OAUTH_WEBAUTHN_MDS_CACHE_FILE") or ""
    ).strip()
    if not cache_file:
        db_path = _db_path()
        cache_file = None if db_path == ":memory:" else f"{db_path}.mds-cache.json"
    allowed_aaguids: list[str] = []
    raw_allowed = (
        os.environ.get("JAMBU_OAUTH_WEBAUTHN_MDS_ALLOWED_AAGUIDS") or ""
    )
    try:
        for part in raw_allowed.split(","):
            if part.strip():
                allowed_aaguids.append(normalize_aaguid(part))
    except MdsError as exc:
        raise ValueError(
            f"JAMBU_OAUTH_WEBAUTHN_MDS_ALLOWED_AAGUIDS: {exc}"
        ) from exc
    try:
        allowed_types = parse_attestation_types(
            os.environ.get("JAMBU_OAUTH_WEBAUTHN_MDS_ALLOWED_ATTESTATION_TYPES")
            or ""
        )
    except MdsError as exc:
        raise ValueError(
            f"JAMBU_OAUTH_WEBAUTHN_MDS_ALLOWED_ATTESTATION_TYPES: {exc}"
        ) from exc
    return {
        "policy": policy,
        "roots": roots,
        "toc_url": toc_url,
        "toc_file": toc_file,
        "statements_dir": statements_dir,
        "cache_path": cache_file,
        "timeout": timeout,
        "allowed_aaguids": sorted(set(allowed_aaguids)),
        "allowed_attestation_types": sorted(set(allowed_types)),
        "roots_configured": len(roots),
        "toc_file_configured": bool(toc_file),
        "statements_dir_configured": bool(statements_dir),
    }


def _webauthn_mds_status() -> dict[str, Any]:
    """Return non-secret MDS3 configuration/status for OAuth status output."""
    policy = (
        os.environ.get("JAMBU_OAUTH_WEBAUTHN_MDS_POLICY") or "off"
    ).strip().lower() or "off"
    status: dict[str, Any] = {"policy": policy}
    if policy == "off":
        return status
    try:
        settings = _webauthn_mds_settings()
    except (ValueError, MdsError) as exc:
        status["error"] = str(exc)
        return status
    status.update({
        "roots_configured": settings["roots_configured"],
        "toc_file_configured": settings["toc_file_configured"],
        "statements_dir_configured": settings["statements_dir_configured"],
        "toc_url": None if settings["toc_file"] else settings["toc_url"],
        "cache_file": settings["cache_path"],
        "timeout": settings["timeout"],
        "allowed_aaguids": settings["allowed_aaguids"],
        "allowed_attestation_types": settings["allowed_attestation_types"],
    })
    return status


def _enforce_webauthn_mds(
    aaguid: str, *, settings: Optional[dict[str, Any]] = None,
) -> Optional[dict[str, Any]]:
    """Resolve MDS3 metadata and enforce allowed-authenticator policy."""
    config = settings if settings is not None else _webauthn_mds_settings()
    if config["policy"] == "off":
        return None
    try:
        client = Mds3Client(
            config["roots"],
            toc_url=config["toc_url"],
            toc_file=config["toc_file"],
            statements_dir=config["statements_dir"],
            cache_path=config["cache_path"],
            timeout=config["timeout"],
        )
        return enforce_mds_policy(
            aaguid,
            policy=config["policy"],
            client=client,
            allowed_aaguids=config["allowed_aaguids"],
            allowed_attestation_types=config["allowed_attestation_types"],
        )
    except MdsError as exc:
        raise ValueError(str(exc)) from exc


def _webauthn_rp_name() -> str:
    return (os.environ.get("JAMBU_OAUTH_WEBAUTHN_RP_NAME") or "Jambubrowser").strip()


def _webauthn_rp_id(request: Request) -> str:
    explicit = (os.environ.get("JAMBU_OAUTH_WEBAUTHN_RP_ID") or "").strip()
    if explicit:
        return explicit
    host = urlsplit(_email_link_base(request)).hostname
    return host or "localhost"


def _webauthn_origin(request: Request) -> str:
    explicit = (os.environ.get("JAMBU_OAUTH_WEBAUTHN_ORIGIN") or "").strip()
    if explicit:
        return explicit.rstrip("/")
    parts = urlsplit(_email_link_base(request))
    scheme = parts.scheme or "http"
    netloc = parts.netloc or parts.hostname or "localhost"
    return f"{scheme}://{netloc}"


def _parse_credential_transports(raw: Any) -> list[str]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return []
    if not isinstance(raw, list):
        return []
    return [str(item)[:32] for item in raw if isinstance(item, str)][:8]


def _passkey_public_record(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "credential_id": str(row["credential_id"]),
        "username": str(row["username"]),
        "name": row["name"],
        "algorithm": int(row["algorithm"]),
        "sign_count": int(row["sign_count"] or 0),
        "aaguid": row["aaguid"],
        "transports": _parse_credential_transports(row["transports"]),
        "created_at": float(row["created_at"]),
        "last_used_at": (
            float(row["last_used_at"])
            if row["last_used_at"] is not None else None
        ),
        "backup_eligible": bool(row["backup_eligible"]),
        "backup_state": bool(row["backup_state"]),
        "attestation_format": row["attestation_format"],
        "attestation_chain_trusted": bool(row["attestation_chain_trusted"]),
        "attestation_revocation_policy": row["attestation_revocation_policy"],
        "attestation_revocation_checked": bool(
            row["attestation_revocation_checked"]
        ),
    }


def passkey_credential_count(username: Optional[str] = None) -> int:
    with _connect() as conn:
        if username is None:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM oauth_webauthn_credentials"
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM oauth_webauthn_credentials "
                "WHERE username = ?",
                (username,),
            ).fetchone()
    return int(row["n"]) if row else 0


def list_passkey_credentials(username: str) -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM oauth_webauthn_credentials WHERE username = ? "
            "ORDER BY created_at ASC",
            (username,),
        ).fetchall()
    return [_passkey_public_record(row) for row in rows]


def remove_passkey_credential(username: str, credential_id: str) -> bool:
    with _connect() as conn:
        cur = conn.execute(
            "DELETE FROM oauth_webauthn_credentials "
            "WHERE username = ? AND credential_id = ?",
            (username, credential_id),
        )
        return cur.rowcount > 0


def _create_webauthn_challenge(
    conn: sqlite3.Connection, username: str, purpose: str,
    meta: dict[str, Any], now: float,
) -> str:
    challenge = b64url_encode(secrets.token_bytes(32))
    conn.execute(
        "DELETE FROM oauth_webauthn_challenges WHERE expires_at <= ? OR used = 1",
        (now,),
    )
    conn.execute(
        "INSERT INTO oauth_webauthn_challenges "
        "(challenge_hash, username, purpose, created_at, expires_at, meta_json, used) "
        "VALUES (?, ?, ?, ?, ?, ?, 0)",
        (
            _hash_token(challenge), username, purpose, now,
            now + _webauthn_ttl(), json.dumps(meta, separators=(",", ":")),
        ),
    )
    return challenge


def begin_passkey_registration(
    username: str, *, rp_id: str, rp_name: Optional[str] = None,
) -> dict[str, Any]:
    """Create registration options/challenge for an authenticated local user."""
    now = time.time()
    with _connect() as conn:
        user = conn.execute(
            "SELECT * FROM oauth_users WHERE username = ?", (username,),
        ).fetchone()
        if user is None or user["disabled"]:
            raise ValueError("account is not eligible for passkeys")
        if user["oidc_subject"]:
            raise ValueError("federated users authenticate via their OIDC provider")
        challenge = _create_webauthn_challenge(conn, username, "register", {}, now)
        rows = conn.execute(
            "SELECT * FROM oauth_webauthn_credentials WHERE username = ?",
            (username,),
        ).fetchall()
    mds_policy_raw = (
        os.environ.get("JAMBU_OAUTH_WEBAUTHN_MDS_POLICY") or "off"
    ).strip().lower() or "off"
    try:
        settings = _webauthn_attestation_settings(
            allow_empty_roots=(mds_policy_raw != "off"),
        )
    except ValueError as exc:
        raise ValueError(str(exc)) from exc
    policy = settings["attestation_policy"]
    exclude = [
        {
            "type": "public-key",
            "id": str(row["credential_id"]),
            "transports": _parse_credential_transports(row["transports"]),
        }
        for row in rows
    ]
    return {
        "challenge": challenge,
        "rp": {"id": rp_id, "name": rp_name or _webauthn_rp_name()},
        "user": {
            "id": b64url_encode(username.encode("utf-8")),
            "name": username,
            "displayName": username,
        },
        "pubKeyCredParams": [
            {"type": "public-key", "alg": alg} for alg in _WEBAUTHN_PUBKEY_ALGS
        ],
        "timeout": _webauthn_ttl() * 1000,
        "attestation": "none" if policy == "none" else "direct",
        "authenticatorSelection": {
            "residentKey": "preferred",
            "userVerification": (
                "required" if _webauthn_require_uv() else "preferred"
            ),
        },
        "excludeCredentials": exclude,
    }


def finish_passkey_registration(
    username: str, credential: Any, *, origin: str, rp_id: str,
    name: str = "Passkey",
) -> dict[str, Any]:
    """Consume registration challenge, verify attestation and store credential."""
    try:
        if not isinstance(credential, dict):
            raise WebAuthnError("credential must be an object")
        challenge = client_data_challenge(credential)
        cid = webauthn_credential_id(credential)
    except WebAuthnError as exc:
        raise ValueError(str(exc)) from exc
    now = time.time()
    challenge_hash = _hash_token(challenge)
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM oauth_webauthn_challenges "
            "WHERE challenge_hash = ? AND purpose = 'register' "
            "AND username = ? AND used = 0 AND expires_at > ?",
            (challenge_hash, username, now),
        ).fetchone()
        if row is None:
            raise ValueError("passkey challenge is invalid or expired")
        updated = conn.execute(
            "UPDATE oauth_webauthn_challenges SET used = 1 "
            "WHERE challenge_hash = ? AND used = 0",
            (challenge_hash,),
        )
        if updated.rowcount != 1:
            raise ValueError("passkey challenge is invalid or expired")
        user = conn.execute(
            "SELECT * FROM oauth_users WHERE username = ?", (username,),
        ).fetchone()
        if user is None or user["disabled"]:
            raise ValueError("account is not eligible for passkeys")
        if user["oidc_subject"]:
            raise ValueError("federated users authenticate via their OIDC provider")
    try:
        mds_settings = _webauthn_mds_settings()
        mds_record = None
        if mds_settings["policy"] != "off":
            lookup_aaguid = extract_registration_aaguid(
                credential, rp_id=rp_id,
            )
            mds_record = _enforce_webauthn_mds(
                lookup_aaguid, settings=mds_settings,
            )
        mds_roots = list(
            (mds_record or {}).get("attestation_root_certificates_der") or []
        )
        settings = _webauthn_attestation_settings(
            extra_roots=mds_roots,
            allow_empty_roots=(mds_settings["policy"] != "off"),
        )
        result = verify_webauthn_registration(
            credential, expected_challenge=challenge, expected_origin=origin,
            rp_id=rp_id, require_user_verification=_webauthn_require_uv(),
            require_user_presence=True, **settings,
        )
        if mds_record is not None and normalize_aaguid(
            str(result.get("aaguid") or "")
        ) != mds_record["aaguid"]:
            raise ValueError("attestation AAGUID mismatch after MDS lookup")
    except (WebAuthnError, ValueError, MdsError) as exc:
        raise ValueError(str(exc)) from exc
    if result["credential_id"] != cid:
        raise ValueError("credential id mismatch")
    response = credential.get("response") if isinstance(credential, dict) else None
    transports = None
    if isinstance(response, dict):
        transports = response.get("transports")
    clean_name = str(name or "").strip()[:64] or "Passkey"
    now = time.time()
    with _connect() as conn:
        existing = conn.execute(
            "SELECT credential_id FROM oauth_webauthn_credentials "
            "WHERE credential_id = ?",
            (cid,),
        ).fetchone()
        if existing is not None:
            raise ValueError("passkey already registered")
        try:
            conn.execute(
                "INSERT INTO oauth_webauthn_credentials "
                "(credential_id, username, public_key, algorithm, sign_count, "
                "aaguid, transports, name, created_at, last_used_at, "
                "backup_eligible, backup_state, attestation_format, "
                "attestation_chain_trusted, attestation_revocation_policy, "
                "attestation_revocation_checked) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?)",
                (
                    cid, username,
                    _protect_secret(
                        result["public_key_cbor"],
                        context=f"webauthn:{username}:{cid}",
                    ),
                    result["algorithm"], result["sign_count"],
                    result["aaguid"], json.dumps(transports or []),
                    clean_name, now, int(result["backup_eligible"]),
                    int(result["backup_state"]), result["attestation_format"],
                    int(bool(result.get("attestation_chain_trusted"))),
                    result.get("attestation_revocation_policy", "off"),
                    int(bool(result.get("attestation_revocation_checked"))),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError("passkey already registered") from exc
        stored = conn.execute(
            "SELECT * FROM oauth_webauthn_credentials WHERE credential_id = ?",
            (cid,),
        ).fetchone()
    record = _passkey_public_record(stored)
    record["attestation_format"] = result["attestation_format"]
    record["attestation_verified"] = result["attestation_verified"]
    record["attestation_chain_trusted"] = bool(
        result.get("attestation_chain_trusted")
    )
    record["attestation_policy"] = result.get("attestation_policy", "none")
    record["attestation_revocation_policy"] = result.get(
        "attestation_revocation_policy", "off"
    )
    record["attestation_revocation_checked"] = bool(
        result.get("attestation_revocation_checked")
    )
    return record


def begin_passkey_authentication(
    username: Optional[str], *, rp_id: str,
    oauth_params: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Create assertion options; no username starts a discoverable flow."""
    clean_username = str(username or "").strip()
    discoverable = not clean_username
    now = time.time()
    challenge = b64url_encode(secrets.token_bytes(32))
    allow: list[dict[str, Any]] = []
    meta = {
        key: str(oauth_params[key])
        for key in _WEBAUTHN_OAUTH_KEYS
        if isinstance(oauth_params, dict)
        and oauth_params.get(key) is not None
        and str(oauth_params.get(key)).strip()
    }
    with _connect() as conn:
        if discoverable:
            challenge = _create_webauthn_challenge(
                conn, "", "authenticate", meta, now,
            )
        else:
            user = conn.execute(
                "SELECT * FROM oauth_users WHERE username = ?",
                (clean_username,),
            ).fetchone()
            if (
                user is not None and not user["disabled"]
                and not user["oidc_subject"]
            ):
                creds = conn.execute(
                    "SELECT * FROM oauth_webauthn_credentials WHERE username = ? "
                    "ORDER BY created_at ASC",
                    (clean_username,),
                ).fetchall()
                if creds:
                    challenge = _create_webauthn_challenge(
                        conn, clean_username, "authenticate", meta, now,
                    )
                    allow = [
                        {
                            "type": "public-key",
                            "id": str(row["credential_id"]),
                            "transports": _parse_credential_transports(
                                row["transports"]
                            ),
                        }
                        for row in creds
                    ]
    return {
        "challenge": challenge,
        "rpId": rp_id,
        "timeout": _webauthn_ttl() * 1000,
        "userVerification": (
            "required" if _webauthn_require_uv() else "preferred"
        ),
        "allowCredentials": allow,
        "discoverable": discoverable,
    }


def finish_passkey_authentication(
    credential: Any, *, origin: str, rp_id: str,
) -> dict[str, Any]:
    """Verify a passkey assertion, update counters/login state and clear lockout."""
    try:
        if not isinstance(credential, dict):
            raise WebAuthnError("credential must be an object")
        challenge = client_data_challenge(credential)
        cid = webauthn_credential_id(credential)
    except WebAuthnError as exc:
        raise ValueError("Invalid passkey credentials") from exc
    now = time.time()
    challenge_hash = _hash_token(challenge)
    username = ""
    discoverable = False
    meta: dict[str, Any] = {}
    credential_row = None
    failure: Optional[str] = None
    locked = False
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM oauth_webauthn_challenges "
            "WHERE challenge_hash = ? AND purpose = 'authenticate'",
            (challenge_hash,),
        ).fetchone()
        if row is None or row["used"] or float(row["expires_at"]) <= now:
            raise ValueError("passkey challenge is invalid or expired")
        conn.execute(
            "UPDATE oauth_webauthn_challenges SET used = 1 "
            "WHERE challenge_hash = ? AND used = 0",
            (challenge_hash,),
        )
        username = str(row["username"])
        discoverable = username == ""
        try:
            parsed_meta = json.loads(str(row["meta_json"] or "{}"))
            meta = parsed_meta if isinstance(parsed_meta, dict) else {}
        except json.JSONDecodeError:
            meta = {}
        if discoverable:
            credential_row = conn.execute(
                "SELECT * FROM oauth_webauthn_credentials "
                "WHERE credential_id = ?",
                (cid,),
            ).fetchone()
            if credential_row is None:
                failure = "Invalid passkey credentials"
            else:
                username = str(credential_row["username"])
                user = conn.execute(
                    "SELECT * FROM oauth_users WHERE username = ?", (username,),
                ).fetchone()
                if user is None or user["disabled"] or user["oidc_subject"]:
                    failure = "Invalid passkey credentials"
                elif _login_lock_until(conn, username, now) > 0:
                    locked = True
        else:
            user = conn.execute(
                "SELECT * FROM oauth_users WHERE username = ?", (username,),
            ).fetchone()
            if user is None or user["disabled"] or user["oidc_subject"]:
                failure = "Invalid passkey credentials"
            elif _login_lock_until(conn, username, now) > 0:
                locked = True
            else:
                credential_row = conn.execute(
                    "SELECT * FROM oauth_webauthn_credentials "
                    "WHERE credential_id = ? AND username = ?",
                    (cid, username),
                ).fetchone()
                if credential_row is None:
                    _record_login_failure(conn, username, now)
                    failure = "Invalid passkey credentials"
    if locked:
        raise ValueError("Too many failed attempts; try again later")
    if failure is not None:
        raise ValueError(failure)
    try:
        stored_public_key = _unprotect_secret(
            str(credential_row["public_key"]),
            context=f"webauthn:{username}:{cid}",
        )
        result = verify_webauthn_authentication(
            credential, stored_public_key=stored_public_key,
            expected_challenge=challenge, expected_origin=origin, rp_id=rp_id,
            stored_sign_count=int(credential_row["sign_count"] or 0),
            require_user_verification=_webauthn_require_uv(),
            require_user_presence=True,
            expected_user_handle=b64url_encode(username.encode("utf-8")),
            require_user_handle=discoverable,
        )
    except WebAuthnError as exc:
        locked_until = 0.0
        with _connect() as conn:
            locked_until = _record_login_failure(conn, username, time.time())
        message = (
            "Too many failed attempts; try again later"
            if locked_until > time.time()
            else "Invalid passkey credentials"
        )
        raise ValueError(message) from exc
    now = time.time()
    with _connect() as conn:
        updated = conn.execute(
            "UPDATE oauth_webauthn_credentials SET sign_count = ?, "
            "last_used_at = ?, backup_eligible = ?, backup_state = ? "
            "WHERE credential_id = ? AND username = ?",
            (
                int(result["sign_count"]), now,
                int(result["backup_eligible"]), int(result["backup_state"]),
                cid, username,
            ),
        )
        if updated.rowcount != 1:
            raise ValueError("Invalid passkey credentials")
        conn.execute(
            "UPDATE oauth_users SET last_login = ? WHERE username = ?",
            (now, username),
        )
        _clear_login_failures(conn, username)
        user_row = conn.execute(
            "SELECT * FROM oauth_users WHERE username = ?", (username,),
        ).fetchone()
    return {
        "user": _public_user(user_row),
        "credential_id": cid,
        "oauth_params": meta,
        "user_verified": result["user_verified"],
        "sign_count": result["sign_count"],
        "discoverable": discoverable,
    }


# ---------------------------------------------------------------------------
# Upstream OIDC federation (login delegation)
# ---------------------------------------------------------------------------

def oidc_config() -> Optional[dict[str, Any]]:
    """OIDC federation config from env, or ``None`` when unconfigured."""
    issuer = (os.environ.get("JAMBU_OAUTH_OIDC_ISSUER") or "").strip().rstrip("/")
    client_id = (os.environ.get("JAMBU_OAUTH_OIDC_CLIENT_ID") or "").strip()
    if not issuer or not client_id:
        return None
    return {
        "issuer": issuer,
        "client_id": client_id,
        "client_secret": (os.environ.get("JAMBU_OAUTH_OIDC_CLIENT_SECRET") or "").strip(),
        "scopes": (
            (os.environ.get("JAMBU_OAUTH_OIDC_SCOPES") or "openid profile email").strip()
        ),
        "callback_uri": (os.environ.get("JAMBU_OAUTH_OIDC_REDIRECT_URI") or "").strip(),
        "authorization_endpoint": (
            os.environ.get("JAMBU_OAUTH_OIDC_AUTHORIZATION_ENDPOINT") or ""
        ).strip(),
        "token_endpoint": (os.environ.get("JAMBU_OAUTH_OIDC_TOKEN_ENDPOINT") or "").strip(),
        "jwks_uri": (os.environ.get("JAMBU_OAUTH_OIDC_JWKS_URI") or "").strip(),
        "token_auth_method": (
            os.environ.get("JAMBU_OAUTH_OIDC_TOKEN_AUTH_METHOD") or "client_secret_post"
        ).strip().lower(),
        "allowed_domains": [
            d.strip().lower()
            for d in (os.environ.get("JAMBU_OAUTH_OIDC_ALLOWED_DOMAINS") or "").split(",")
            if d.strip()
        ],
        "role": (os.environ.get("JAMBU_OAUTH_OIDC_ROLE") or "user").strip().lower(),
        "label": (os.environ.get("JAMBU_OAUTH_OIDC_LABEL") or "Sign in with SSO").strip(),
    }


def _validate_oidc_url(url: str, label: str) -> str:
    parts = urlsplit(url or "")
    if not parts.scheme or not parts.netloc:
        raise OAuthServerError("server_error", f"OIDC {label} is not an absolute URL", 502)
    if parts.scheme == "https":
        return url
    if parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost", "::1"):
        return url
    raise OAuthServerError(
        "server_error", f"OIDC {label} must use HTTPS", 502,
    )


def _oidc_timeout() -> float:
    return max(1.0, _float_env("JAMBU_OAUTH_OIDC_HTTP_TIMEOUT", 5.0))


def _oidc_state_ttl() -> int:
    return _int_env("JAMBU_OAUTH_OIDC_STATE_TTL", 600)


async def _oidc_fetch_json(url: str, label: str) -> dict[str, Any]:
    from backend.core.socks import make_async_client

    _validate_oidc_url(url, label)
    try:
        async with make_async_client(
            timeout=_oidc_timeout(), follow_redirects=False,
        ) as client:
            reply = await client.get(url, headers={"Accept": "application/json"})
    except Exception as exc:  # noqa: BLE001 - network/egress failure
        raise OAuthServerError(
            "server_error", f"OIDC {label} fetch failed: {exc}", 502,
        ) from exc
    if reply.status_code != 200:
        raise OAuthServerError(
            "server_error",
            f"OIDC {label} returned HTTP {reply.status_code}", 502,
        )
    if len(reply.content) > 128 * 1024:
        raise OAuthServerError("server_error", f"OIDC {label} response too large", 502)
    try:
        data = reply.json()
    except Exception as exc:  # noqa: BLE001 - invalid JSON
        raise OAuthServerError("server_error", f"OIDC {label} is not JSON", 502) from exc
    if not isinstance(data, dict):
        raise OAuthServerError("server_error", f"OIDC {label} must be a JSON object", 502)
    return data


async def oidc_metadata(config: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """OIDC discovery metadata (cached 5 minutes), with env overrides."""
    cfg = config or oidc_config()
    if cfg is None:
        raise OAuthServerError("invalid_request", "OIDC federation is not configured")
    _validate_oidc_url(cfg["issuer"], "issuer")
    cache_key = (
        "meta", cfg["issuer"], cfg["authorization_endpoint"],
        cfg["token_endpoint"], cfg["jwks_uri"],
    )
    now = time.time()
    with _OIDC_LOCK:
        cached = _OIDC_CACHE.get(cache_key)
    if cached is not None and now - cached[0] < 300:
        return dict(cached[1])
    if (
        cfg["authorization_endpoint"] and cfg["token_endpoint"]
        and cfg["jwks_uri"]
    ):
        meta = {
            "issuer": cfg["issuer"],
            "authorization_endpoint": cfg["authorization_endpoint"],
            "token_endpoint": cfg["token_endpoint"],
            "jwks_uri": cfg["jwks_uri"],
        }
    else:
        discovery_url = cfg["issuer"] + "/.well-known/openid-configuration"
        doc = await _oidc_fetch_json(discovery_url, "discovery")
        if str(doc.get("issuer") or "").rstrip("/") != cfg["issuer"]:
            raise OAuthServerError(
                "server_error", "OIDC discovery issuer mismatch", 502,
            )
        meta = {
            "issuer": cfg["issuer"],
            "authorization_endpoint": str(doc.get("authorization_endpoint") or ""),
            "token_endpoint": str(doc.get("token_endpoint") or ""),
            "jwks_uri": str(doc.get("jwks_uri") or ""),
        }
    for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        if cfg.get(key):
            meta[key] = cfg[key]
        _validate_oidc_url(meta[key], key)
    with _OIDC_LOCK:
        _OIDC_CACHE[cache_key] = (now, dict(meta))
    return meta


async def oidc_jwks(config: dict[str, Any], metadata: dict[str, Any]) -> list[dict[str, Any]]:
    uri = metadata["jwks_uri"]
    cache_key = ("jwks", uri)
    now = time.time()
    with _OIDC_LOCK:
        cached = _OIDC_CACHE.get(cache_key)
    if cached is not None and now - cached[0] < 300:
        return list(cached[1].get("keys") or [])
    doc = await _oidc_fetch_json(uri, "jwks")
    keys = doc.get("keys")
    if not isinstance(keys, list) or not keys:
        raise OAuthServerError("server_error", "OIDC JWKS has no keys", 502)
    with _OIDC_LOCK:
        _OIDC_CACHE[cache_key] = (now, {"keys": keys})
    return [k for k in keys if isinstance(k, dict)]


def _select_oidc_jwk(header: dict[str, Any], alg: str, jwks: list[dict[str, Any]]) -> dict[str, Any]:
    if alg.startswith(("RS", "PS")):
        kty = "RSA"
    elif alg.startswith("ES"):
        kty = "EC"
    elif alg == "EdDSA":
        kty = "OKP"
    else:
        raise OAuthServerError("invalid_grant", f"unsupported ID token alg: {alg}")
    candidates = [
        key for key in jwks
        if key.get("kty") == kty
        and key.get("use") in (None, "sig")
        and (key.get("alg") is None or key.get("alg") == alg)
    ]
    kid = header.get("kid")
    if kid is not None:
        candidates = [k for k in candidates if k.get("kid") == kid]
    if not candidates:
        raise OAuthServerError("invalid_grant", "no matching JWK for ID token", 400)
    if len(candidates) > 1:
        exact = [k for k in candidates if k.get("alg") == alg]
        candidates = exact if len(exact) == 1 else candidates
    return candidates[0]


async def validate_oidc_id_token(
    id_token: str, config: dict[str, Any], metadata: dict[str, Any],
    expected_nonce: str,
) -> dict[str, Any]:
    import jwt as pyjwt

    try:
        header = pyjwt.get_unverified_header(id_token)
    except Exception as exc:  # noqa: BLE001 - malformed token
        raise OAuthServerError("invalid_grant", "malformed ID token", 400) from exc
    alg = str(header.get("alg") or "")
    if alg not in {
        "RS256", "RS384", "RS512", "PS256", "PS384", "PS512",
        "ES256", "ES384", "ES512", "EdDSA",
    }:
        raise OAuthServerError("invalid_grant", f"unsupported ID token alg: {alg}", 400)
    jwks = await oidc_jwks(config, metadata)
    jwk = _select_oidc_jwk(header, alg, jwks)
    try:
        key = pyjwt.PyJWK(jwk, algorithm=alg).key
        claims = pyjwt.decode(
            id_token, key, algorithms=[alg],
            audience=config["client_id"], issuer=config["issuer"],
            options={
                "require": ["exp", "iat", "sub", "aud", "iss"],
                "leeway": 60,
            },
        )
    except Exception as exc:  # noqa: BLE001 - signature/claims failure
        raise OAuthServerError(
            "invalid_grant", f"ID token validation failed: {exc}", 400,
        ) from exc
    if not isinstance(claims, dict):
        raise OAuthServerError("invalid_grant", "malformed ID token claims", 400)
    token_nonce = str(claims.get("nonce") or "")
    if not hmac.compare_digest(
        token_nonce.encode("utf-8"), expected_nonce.encode("utf-8"),
    ):
        raise OAuthServerError("invalid_grant", "ID token nonce mismatch", 400)
    domains = config.get("allowed_domains") or []
    if domains:
        email = str(claims.get("email") or "").strip().lower()
        domain = email.rsplit("@", 1)[1] if "@" in email else ""
        if domain not in domains:
            raise OAuthServerError(
                "access_denied", "OIDC account email domain is not allowed", 403,
            )
    return claims


def _oidc_username_candidate(issuer: str, claims: dict[str, Any]) -> str:
    for raw in (claims.get("preferred_username"), claims.get("email")):
        text = str(raw or "").strip().lower().replace(" ", "-")
        clean = re.sub(r"[^A-Za-z0-9_.@-]", "-", text).strip("-")
        if clean and _USERNAME_RE.match(clean[:64]):
            return clean[:64]
    return "oidc-" + hashlib.sha256(
        f"{issuer}\0{claims.get('sub', '')}".encode("utf-8")
    ).hexdigest()[:16]


def provision_oidc_user(
    issuer: str, claims: dict[str, Any], *, role: str = "user",
) -> dict[str, Any]:
    """Find/create the local account linked to an upstream (iss, sub)."""
    subject = str(claims.get("sub") or "").strip()
    if not subject:
        raise OAuthServerError("invalid_grant", "ID token is missing sub", 400)
    now = time.time()
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM oauth_users WHERE oidc_issuer = ? AND oidc_subject = ?",
            (issuer, subject),
        ).fetchone()
        if row is not None:
            if row["disabled"]:
                raise OAuthServerError("access_denied", "user is disabled", 403)
            conn.execute(
                "UPDATE oauth_users SET last_login = ? WHERE username = ?",
                (now, row["username"]),
            )
            row = conn.execute(
                "SELECT * FROM oauth_users WHERE username = ?", (row["username"],),
            ).fetchone()
            return _public_user(row)
        base = _oidc_username_candidate(issuer, claims)
        candidate = base
        suffix = hashlib.sha256(f"{issuer}\0{subject}".encode("utf-8")).hexdigest()[:8]
        if conn.execute(
            "SELECT username FROM oauth_users WHERE username = ?", (candidate,),
        ).fetchone():
            candidate = f"{base[:54]}-{suffix}"
        counter = 1
        while conn.execute(
            "SELECT username FROM oauth_users WHERE username = ?", (candidate,),
        ).fetchone():
            candidate = f"{base[:50]}-{suffix}-{counter}"
            counter += 1
        clean_role = role if re.match(r"^[a-z0-9_-]{1,24}$", role or "") else "user"
        conn.execute(
            "INSERT INTO oauth_users "
            "(username, password_hash, role, disabled, created_at, last_login, "
            "oidc_issuer, oidc_subject) VALUES (?, ?, ?, 0, ?, ?, ?, ?)",
            (
                candidate, "external_oidc", clean_role, now, now,
                issuer, subject,
            ),
        )
        row = conn.execute(
            "SELECT * FROM oauth_users WHERE username = ?", (candidate,),
        ).fetchone()
    return _public_user(row)


def _oidc_callback_uri(request: Request, config: dict[str, Any]) -> str:
    callback = config.get("callback_uri") or (
        request_base_url(request.scope).rstrip("/") + "/oauth/callback"
    )
    return _validate_oidc_url(callback, "redirect_uri")


def _oidc_captcha_page(
    params: dict[str, str], config: dict[str, Any],
) -> HTMLResponse:
    keys = (
        "response_type", "client_id", "redirect_uri", "code_challenge",
        "code_challenge_method", "scope", "resource", "state",
    )
    hidden = "".join(
        f'<input type="hidden" name="{key}" '
        f'value="{html.escape(str(params.get(key, "")), quote=True)}">'
        for key in keys if str(params.get(key, "")) != ""
    )
    label = html.escape(str(config.get("label") or "your identity provider"))
    body = (
        f"<p>Complete the CAPTCHA to continue signing in with {label}.</p>"
        f'<form method="post" action="/oauth/oidc/start">{hidden}'
        f'{_captcha_form_html("login")}'
        '<button type="submit">Continue</button></form>'
    )
    return _account_page("Verify sign-in", body)


async def oidc_start(request: Request) -> Response:
    """Start upstream OIDC login: store transaction state and redirect to IdP."""
    config = oidc_config()
    if config is None:
        return _oauth_error_response(
            "invalid_request", "OIDC federation is not configured",
        )
    try:
        params = await _request_params(request)
    except OAuthServerError as exc:
        return _oauth_error_response(exc.error, exc.description, exc.status_code)
    issuer = _request_issuer(request)
    client_id = params.get("client_id", "").strip()
    redirect_uri = params.get("redirect_uri", "").strip()
    state = params.get("state", "")
    try:
        client = await resolve_client(client_id) if client_id else None
    except OAuthServerError as exc:
        return _oauth_error_response(exc.error, exc.description, exc.status_code)
    if client is None:
        return _oauth_error_response("invalid_client", "unknown client_id")
    if not redirect_uri or redirect_uri not in client["redirect_uris"]:
        return _oauth_error_response(
            "invalid_request", "redirect_uri is not registered for this client",
        )

    def _error_redirect(error: str, description: str) -> RedirectResponse:
        query = {"error": error, "error_description": description, "iss": issuer}
        if state:
            query["state"] = state
        return _redirect(redirect_uri, query)

    try:
        if params.get("response_type") != "code":
            raise OAuthServerError("unsupported_response_type", "response_type must be code")
        challenge = params.get("code_challenge", "").strip()
        method = params.get("code_challenge_method", "").strip()
        if not challenge or method != "S256":
            raise OAuthServerError(
                "invalid_request",
                "PKCE code_challenge with code_challenge_method=S256 is required",
            )
        scopes = _parse_scope(params.get("scope", ""), client["scopes"])
        resource = _resource_param(params.get("resource", "").strip())
    except OAuthServerError as exc:
        return _error_redirect(exc.error, exc.description)

    if _captcha_scope_required("login"):
        if request.method == "GET":
            return _oidc_captcha_page(params, config)
        captcha_response = await _enforce_captcha(
            request, "login", params,
        )
        if captcha_response is not None:
            return captcha_response

    try:
        metadata = await oidc_metadata(config)
    except OAuthServerError as exc:
        return _oauth_error_response(exc.error, exc.description, exc.status_code)

    verifier = secrets.token_urlsafe(48)
    nonce = secrets.token_urlsafe(24)
    oidc_state = secrets.token_urlsafe(32)
    now = time.time()
    stored_params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "scope": " ".join(scopes),
        "resource": resource,
        "state": state,
    }
    with _connect() as conn:
        conn.execute(
            "INSERT INTO oauth_oidc_states "
            "(state_hash, verifier, params_json, nonce, created_at, expires_at, used) "
            "VALUES (?, ?, ?, ?, ?, ?, 0)",
            (
                _hash_token(oidc_state), verifier,
                json.dumps(stored_params, separators=(",", ":")), nonce,
                now, now + _oidc_state_ttl(),
            ),
        )
    try:
        callback = _oidc_callback_uri(request, config)
    except OAuthServerError as exc:
        return _oauth_error_response(exc.error, exc.description, exc.status_code)
    query = {
        "response_type": "code",
        "client_id": config["client_id"],
        "redirect_uri": callback,
        "scope": config["scopes"],
        "state": oidc_state,
        "nonce": nonce,
        "code_challenge": pkce_challenge(verifier),
        "code_challenge_method": "S256",
    }
    endpoint = metadata["authorization_endpoint"]
    sep = "&" if "?" in endpoint else "?"
    return RedirectResponse(endpoint + sep + urlencode(query), status_code=302)


async def oidc_callback(request: Request) -> Response:
    """Complete upstream OIDC login, validate ID token, set session, return to consent."""
    config = oidc_config()
    if config is None:
        return _oauth_error_response(
            "invalid_request", "OIDC federation is not configured",
        )
    try:
        params = await _request_params(request)
    except OAuthServerError as exc:
        return _oauth_error_response(exc.error, exc.description, exc.status_code)
    oidc_state = params.get("state", "").strip()
    if not oidc_state:
        return _oauth_error_response("invalid_request", "missing OIDC state")
    state_hash = _hash_token(oidc_state)
    now = time.time()
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM oauth_oidc_states WHERE state_hash = ?", (state_hash,),
        ).fetchone()
        if row is None or row["used"] or float(row["expires_at"]) <= now:
            return _oauth_error_response(
                "invalid_request", "OIDC login state is invalid or expired",
            )
        updated = conn.execute(
            "UPDATE oauth_oidc_states SET used = 1 WHERE state_hash = ? AND used = 0",
            (state_hash,),
        )
        if updated.rowcount != 1:
            return _oauth_error_response(
                "invalid_request", "OIDC login state already used",
            )
    try:
        original = json.loads(str(row["params_json"]))
    except json.JSONDecodeError:
        return _oauth_error_response("server_error", "stored OAuth params corrupt", 500)
    redirect_uri = str(original.get("redirect_uri") or "")
    original_state = str(original.get("state") or "")
    issuer = _request_issuer(request)

    def _error_redirect(error: str, description: str) -> Response:
        if not redirect_uri:
            return _oauth_error_response(error, description)
        query = {"error": error, "error_description": description, "iss": issuer}
        if original_state:
            query["state"] = original_state
        return _redirect(redirect_uri, query)

    idp_error = params.get("error", "").strip()
    if idp_error:
        return _error_redirect(
            "access_denied" if idp_error == "access_denied" else "invalid_request",
            f"upstream identity provider error: {idp_error}",
        )
    code = params.get("code", "").strip()
    if not code:
        return _oauth_error_response("invalid_request", "missing authorization code")
    try:
        user = await _oidc_exchange(config, code, request, row)
    except OAuthServerError as exc:
        if exc.error == "access_denied":
            return _error_redirect("access_denied", exc.description)
        return _oauth_error_response(exc.error, exc.description, exc.status_code)
    query = {k: str(v) for k, v in original.items() if str(v) != ""}
    resp = RedirectResponse(
        "/oauth/authorize?" + urlencode(query), status_code=302,
    )
    _set_session_cookie(resp, user["username"], request)
    return resp


async def _oidc_exchange(
    config: dict[str, Any], code: str, request: Request, state_row: sqlite3.Row,
) -> dict[str, Any]:
    """Exchange upstream code, validate ID token and provision the local user."""
    from backend.core.socks import make_async_client

    metadata = await oidc_metadata(config)
    callback_uri = _oidc_callback_uri(request, config)
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": callback_uri,
        "client_id": config["client_id"],
        "code_verifier": str(state_row["verifier"]),
    }
    headers = {"Accept": "application/json"}
    secret = config.get("client_secret") or ""
    if secret:
        if config["token_auth_method"] in ("basic", "client_secret_basic"):
            pair = base64.b64encode(
                f"{config['client_id']}:{secret}".encode("utf-8")
            ).decode("ascii")
            headers["Authorization"] = f"Basic {pair}"
        else:
            form["client_secret"] = secret
    try:
        async with make_async_client(
            timeout=_oidc_timeout(), follow_redirects=False,
        ) as client:
            reply = await client.post(
                metadata["token_endpoint"], data=form, headers=headers,
            )
    except Exception as exc:  # noqa: BLE001 - network/egress failure
        raise OAuthServerError(
            "server_error", f"OIDC token exchange failed: {exc}", 502,
        ) from exc
    if reply.status_code != 200:
        log.warning("OIDC token exchange failed: HTTP %s", reply.status_code)
        raise OAuthServerError("server_error", "OIDC token exchange failed", 502)
    try:
        token_body = reply.json()
    except Exception as exc:  # noqa: BLE001 - invalid JSON
        raise OAuthServerError("server_error", "OIDC token response invalid", 502) from exc
    if not isinstance(token_body, dict):
        raise OAuthServerError("server_error", "OIDC token response invalid", 502)
    id_token = str(token_body.get("id_token") or "")
    if not id_token:
        raise OAuthServerError("server_error", "OIDC response missing id_token", 502)
    claims = await validate_oidc_id_token(
        id_token, config, metadata, str(state_row["nonce"]),
    )
    return provision_oidc_user(
        config["issuer"], claims, role=config.get("role") or "user",
    )


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

def _auth_hidden_fields(params: dict[str, str], *, challenge: str,
                        scopes: list[str], resource: str) -> str:
    hidden = {
        "response_type": "code",
        "client_id": params.get("client_id", ""),
        "redirect_uri": params.get("redirect_uri", ""),
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "scope": " ".join(scopes),
        "resource": resource,
        "state": params.get("state", ""),
    }
    return "".join(
        f'<input type="hidden" name="{html.escape(k)}" '
        f'value="{html.escape(v)}">'
        for k, v in hidden.items()
    )


_PAGE_STYLE = """
body { font: 14px/1.5 system-ui, sans-serif; max-width: 34rem; margin: 3rem auto; padding: 0 1rem; }
code { background: color-mix(in srgb, currentColor 10%, transparent); padding: 1px 4px; border-radius: 4px; }
form { display: inline-block; margin-right: .75rem; }
button { padding: .5rem 1rem; border-radius: 6px; cursor: pointer; }
input[type=text], input[type=password], input[type=email] { width: 100%; padding: .5rem; margin: .25rem 0 1rem; box-sizing: border-box; }
.error { color: #b00020; }
.subject { opacity: .75; }
"""


def _sso_link(params: dict[str, str], challenge: str,
               scopes: list[str], resource: str) -> str:
    config = oidc_config()
    if config is None:
        return ""
    query = urlencode({
        "response_type": params.get("response_type", "code"),
        "client_id": params.get("client_id", ""),
        "redirect_uri": params.get("redirect_uri", ""),
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "scope": " ".join(scopes),
        "resource": resource,
        "state": params.get("state", ""),
    })
    return (
        f'<p><a id="sso-login" href="/oauth/oidc/start?'
        f'{html.escape(query, quote=True)}">{html.escape(config["label"])}</a></p>'
    )


def _passkey_login_link(
    params: dict[str, str], challenge: str, scopes: list[str], resource: str,
) -> str:
    if passkey_credential_count() == 0:
        return ""
    query = urlencode({
        "response_type": "code",
        "client_id": params.get("client_id", ""),
        "redirect_uri": params.get("redirect_uri", ""),
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "scope": " ".join(scopes),
        "resource": resource,
        "state": params.get("state", ""),
    })
    return (
        f'<p><a id="passkey-link" href="/oauth/passkey?'
        f'{html.escape(query, quote=True)}">Sign in with a passkey</a></p>'
    )


def _login_page(
    *, params: dict[str, str], client_name: str, challenge: str,
    scopes: list[str], resource: str, error: str = "",
) -> HTMLResponse:
    fields = _auth_hidden_fields(
        params, challenge=challenge, scopes=scopes, resource=resource,
    )
    err = (
        f'<p class="error" role="alert">{html.escape(error)}</p>' if error else ""
    )
    sso = _sso_link(params, challenge, scopes, resource)
    passkey = _passkey_login_link(params, challenge, scopes, resource)
    local_form = ""
    if oidc_config() is None or user_count() > 0:
        local_form = f"""<form method="post" action="/oauth/authorize">
{fields}
<input type="hidden" name="action" value="login">
<label for="oauth-username">Username</label>
<input id="oauth-username" type="text" name="username" autocomplete="username" required>
<label for="oauth-password">Password</label>
<input id="oauth-password" type="password" name="password" autocomplete="current-password" required>
{_captcha_form_html("login")}
<button type="submit">Sign in</button>
</form>"""
    account_links = ""
    links = []
    if signup_enabled():
        links.append('<a id="signup-link" href="/oauth/signup">Create account</a>')
        links.append(
            '<a id="resend-link" href="/oauth/resend">Resend verification</a>'
        )
    if password_reset_enabled():
        links.append(
            '<a id="forgot-link" href="/oauth/forgot">Forgot password?</a>'
        )
    if links:
        account_links = '<p class="subject">' + " · ".join(links) + "</p>"
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>Sign in · {html.escape(client_name)}</title>
<style>{_PAGE_STYLE}</style></head><body>
<h1>Sign in to authorize {html.escape(client_name)}</h1>
{err}
{sso}
{passkey}
{local_form}
{account_links}
</body></html>"""
    return HTMLResponse(
        page, status_code=401 if error else 200,
        headers={"Cache-Control": "no-store"},
    )


def _mfa_page(
    *, params: dict[str, str], client_name: str, challenge: str,
    scopes: list[str], resource: str, mfa_token: str, subject: str,
    error: str = "",
) -> HTMLResponse:
    fields = _auth_hidden_fields(
        params, challenge=challenge, scopes=scopes, resource=resource,
    )
    err = (
        f'<p class="error" role="alert">{html.escape(error)}</p>' if error else ""
    )
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>Verify sign-in · {html.escape(client_name)}</title>
<style>{_PAGE_STYLE}</style></head><body>
<h1>Two-factor verification</h1>
<p class="subject">Signing in as <strong>{html.escape(subject)}</strong></p>
<p>Enter the 6-digit code from your authenticator app or a recovery code
to authorize {html.escape(client_name)}.</p>
{err}
<form method="post" action="/oauth/authorize">
{fields}
<input type="hidden" name="action" value="login">
<input type="hidden" name="mfa_token" value="{html.escape(mfa_token, quote=True)}">
<label for="oauth-otp">Authenticator or recovery code</label>
<input id="oauth-otp" type="text" name="otp"
 autocomplete="one-time-code" maxlength="32" required autofocus>
{_captcha_form_html("login")}
<button type="submit">Verify</button>
</form>
</body></html>"""
    return HTMLResponse(
        page, status_code=401 if error else 200,
        headers={"Cache-Control": "no-store"},
    )


def _consent_page(
    *, client_name: str, scopes: list[str], subject: str, fields: str,
) -> HTMLResponse:
    captcha_html = _captcha_form_html("consent")
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>Authorize {html.escape(client_name)}</title>
<style>{_PAGE_STYLE}</style></head><body>
<h1>Authorize {html.escape(client_name)}</h1>
<p class="subject">Signed in as <strong>{html.escape(subject)}</strong></p>
<p><code>{html.escape(client_name)}</code> requests MCP access with scopes
<code>{html.escape(" ".join(scopes))}</code>.</p>
<form method="post" action="/oauth/authorize">{fields}
{captcha_html}
<input type="hidden" name="decision" value="approve">
<button type="submit">Approve</button></form>
<form method="post" action="/oauth/authorize">{fields}
{captcha_html}
<input type="hidden" name="decision" value="deny">
<button type="submit">Deny</button></form>
</body></html>"""
    return HTMLResponse(page, headers={"Cache-Control": "no-store"})


def _handle_login_post(
    request: Request,
    *,
    params: dict[str, str],
    client_id: str,
    redirect_uri: str,
    challenge: str,
    scopes: list[str],
    resource: str,
    client_name: str,
) -> tuple[Optional[dict[str, Any]], Optional[Response]]:
    """Process password or TOTP/recovery verification POST.

    Returns ``(user, early_response)``.
    """
    canonical = _canonical_auth_params(
        params, client_id=client_id, redirect_uri=redirect_uri,
        challenge=challenge, scopes=scopes, resource=resource,
    )
    mfa_token = params.get("mfa_token", "").strip()
    if mfa_token:
        candidate, mfa_error, retry = _consume_mfa_challenge(
            mfa_token, params.get("otp", ""), canonical, time.time(),
        )
        if candidate is None:
            if retry:
                return None, _mfa_page(
                    params=params, client_name=client_name,
                    challenge=challenge, scopes=scopes, resource=resource,
                    mfa_token=mfa_token, subject="", error=mfa_error,
                )
            return None, _login_page(
                params=params, client_name=client_name,
                challenge=challenge, scopes=scopes, resource=resource,
                error=mfa_error,
            )
        return candidate, None
    username = params.get("username", "").strip()
    remaining = login_lockout_remaining(username)
    if remaining > 0:
        return None, _login_page(
            params=params, client_name=client_name,
            challenge=challenge, scopes=scopes, resource=resource,
            error=f"Too many failed attempts; try again in {remaining} seconds",
        )
    candidate = verify_user_password(
        username,
        params.get("password", ""),
        update_last_login=False,
    )
    if candidate is None:
        remaining = login_lockout_remaining(username)
        error = (
            f"Too many failed attempts; try again in {remaining} seconds"
            if remaining > 0 else "Invalid username or password"
        )
        return None, _login_page(
            params=params, client_name=client_name,
            challenge=challenge, scopes=scopes, resource=resource,
            error=error,
        )
    if candidate.get("mfa_enabled"):
        with _connect() as conn:
            token = _create_mfa_challenge(
                conn, str(candidate["username"]), canonical, time.time(),
            )
        return None, _mfa_page(
            params=params, client_name=client_name,
            challenge=challenge, scopes=scopes, resource=resource,
            mfa_token=token, subject=str(candidate["username"]),
        )
    _mark_last_login(str(candidate["username"]))
    return candidate, None


async def authorize(request: Request) -> Response:
    """Authorization endpoint: login (when users exist), then consent."""
    try:
        params = await _request_params(request)
    except OAuthServerError as exc:
        return _oauth_error_response(exc.error, exc.description, exc.status_code)

    issuer = _request_issuer(request)
    client_id = params.get("client_id", "").strip()
    redirect_uri = params.get("redirect_uri", "").strip()
    state = params.get("state", "")
    decision = params.get("decision", "").strip().lower()
    action = params.get("action", "").strip().lower()

    try:
        client = await resolve_client(client_id) if client_id else None
    except OAuthServerError as exc:
        return _oauth_error_response(exc.error, exc.description, exc.status_code)
    if client is None:
        return _oauth_error_response(
            "invalid_client", "unknown client_id",
        )
    if not redirect_uri or redirect_uri not in client["redirect_uris"]:
        return _oauth_error_response(
            "invalid_request", "redirect_uri is not registered for this client",
        )

    def _error_redirect(error: str, description: str) -> RedirectResponse:
        query = {
            "error": error,
            "error_description": description,
            "iss": issuer,
        }
        if state:
            query["state"] = state
        return _redirect(redirect_uri, query)

    try:
        if params.get("response_type") != "code":
            raise OAuthServerError(
                "unsupported_response_type", "response_type must be code",
            )
        challenge = params.get("code_challenge", "").strip()
        method = params.get("code_challenge_method", "").strip()
        if not challenge or method != "S256":
            raise OAuthServerError(
                "invalid_request",
                "PKCE code_challenge with code_challenge_method=S256 is required",
            )
        scopes = _parse_scope(params.get("scope", ""), client["scopes"])
        resource_raw = params.get("resource", "").strip()
        if not resource_raw:
            raise OAuthServerError(
                "invalid_target", "resource parameter is required (RFC 8707)",
            )
        resource = _resource_param(resource_raw)
    except OAuthServerError as exc:
        return _error_redirect(exc.error, exc.description)

    client_name = str(client.get("client_name") or client_id)
    subject = ""
    logged_in_now = False
    if login_required():
        user = _session_user(request)
        if request.method == "POST" and action == "login":
            captcha_response = await _enforce_captcha(
                request, "login", params,
            )
            if captcha_response is not None:
                return captcha_response
            candidate, early_response = _handle_login_post(
                request, params=params, client_id=client_id,
                redirect_uri=redirect_uri, challenge=challenge,
                scopes=scopes, resource=resource, client_name=client_name,
            )
            if early_response is not None:
                return early_response
            user = candidate
            logged_in_now = True
        if user is None:
            return _login_page(
                params=params, client_name=client_name, challenge=challenge,
                scopes=scopes, resource=resource,
                error=(
                    "Sign in to continue"
                    if request.method == "POST" and decision else ""
                ),
            )
        subject = str(user["username"])
    else:
        subject = (os.environ.get("JAMBU_OAUTH_SUBJECT") or "local-user").strip()

    if (
        request.method == "POST" and action != "login"
        and decision in ("approve", "deny", "cancel")
    ):
        captcha_response = await _enforce_captcha(
            request, "consent", params,
        )
        if captcha_response is not None:
            return captcha_response

    if decision == "deny" or (
        request.method == "POST" and action != "login"
        and decision in ("", "deny", "cancel")
    ):
        resp = _error_redirect("access_denied", "user denied the request")
        if logged_in_now:
            _set_session_cookie(resp, subject, request)
        return resp

    auto_approve = (os.environ.get("JAMBU_OAUTH_AUTO_APPROVE") or "").lower()
    approved = decision == "approve" or auto_approve in ("1", "true", "yes")
    if not approved:
        fields = _auth_hidden_fields(
            params, challenge=challenge, scopes=scopes, resource=resource,
        )
        resp: Response = _consent_page(
            client_name=client_name, scopes=scopes, subject=subject,
            fields=fields,
        )
        if logged_in_now:
            _set_session_cookie(resp, subject, request)
        return resp

    code = secrets.token_urlsafe(32)
    now = time.time()
    with _connect() as conn:
        conn.execute(
            "INSERT INTO oauth_codes "
            "(code_hash, client_id, redirect_uri, code_challenge, scope, resource, "
            "subject, issued_at, expires_at, used) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)",
            (
                _hash_token(code), client_id, redirect_uri, challenge,
                " ".join(scopes), resource, subject, now, now + _auth_code_ttl(),
            ),
        )
    query = {"code": code, "iss": issuer}
    if state:
        query["state"] = state
    resp = _redirect(redirect_uri, query)
    if logged_in_now:
        _set_session_cookie(resp, subject, request)
    return resp


def _account_page(title: str, body_html: str, *, status_code: int = 200) -> HTMLResponse:
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>{html.escape(title)}</title>
<style>{_PAGE_STYLE}</style></head><body>
<h1>{html.escape(title)}</h1>
{body_html}
</body></html>"""
    return HTMLResponse(
        page, status_code=status_code, headers={"Cache-Control": "no-store"},
    )


def _signup_page(
    *, error: str = "", username: str = "", email: str = "",
    status_code: int = 200,
) -> HTMLResponse:
    err = (
        f'<p class="error" role="alert">{html.escape(error)}</p>' if error else ""
    )
    body = f"""{err}
<form method="post" action="/oauth/signup">
<label for="signup-username">Username</label>
<input id="signup-username" type="text" name="username"
 value="{html.escape(username, quote=True)}" autocomplete="username" required>
<label for="signup-email">Email</label>
<input id="signup-email" type="email" name="email"
 value="{html.escape(email, quote=True)}" autocomplete="email" required>
<label for="signup-password">Password</label>
<input id="signup-password" type="password" name="password"
 autocomplete="new-password" required>
<label for="signup-confirm">Confirm password</label>
<input id="signup-confirm" type="password" name="password_confirm"
 autocomplete="new-password" required>
{_captcha_form_html("signup")}
<button type="submit">Create account</button>
</form>
<p class="subject">Already have an account? Sign in from your MCP client.
<a href="/oauth/resend">Resend verification email</a></p>"""
    return _account_page("Create account", body, status_code=status_code)


def _forgot_page(
    *, error: str = "", identifier: str = "", status_code: int = 200,
) -> HTMLResponse:
    err = (
        f'<p class="error" role="alert">{html.escape(error)}</p>' if error else ""
    )
    body = f"""{err}
<form method="post" action="/oauth/forgot">
<label for="forgot-identifier">Username or email</label>
<input id="forgot-identifier" type="text" name="identifier"
 value="{html.escape(identifier, quote=True)}" autocomplete="username" required>
{_captcha_form_html("reset")}
<button type="submit">Send reset link</button>
</form>"""
    return _account_page("Reset password", body, status_code=status_code)


def _reset_page(
    token: str, *, error: str = "", status_code: int = 200,
) -> HTMLResponse:
    err = (
        f'<p class="error" role="alert">{html.escape(error)}</p>' if error else ""
    )
    body = f"""{err}
<form method="post" action="/oauth/reset">
<input type="hidden" name="token" value="{html.escape(token, quote=True)}">
<label for="reset-password">New password</label>
<input id="reset-password" type="password" name="password"
 autocomplete="new-password" required>
<label for="reset-confirm">Confirm new password</label>
<input id="reset-confirm" type="password" name="password_confirm"
 autocomplete="new-password" required>
{_captcha_form_html("reset")}
<button type="submit">Update password</button>
</form>"""
    return _account_page("Choose a new password", body, status_code=status_code)


def _invalid_reset_page(status_code: int = 400) -> HTMLResponse:
    return _account_page(
        "Reset link invalid",
        '<p class="error" role="alert">Reset link is invalid or expired.</p>',
        status_code=status_code,
    )


def _resend_page(
    *, error: str = "", identifier: str = "", status_code: int = 200,
) -> HTMLResponse:
    err = (
        f'<p class="error" role="alert">{html.escape(error)}</p>' if error else ""
    )
    body = f"""{err}
<form method="post" action="/oauth/resend">
<label for="resend-identifier">Username or email</label>
<input id="resend-identifier" type="text" name="identifier"
 value="{html.escape(identifier, quote=True)}" autocomplete="username" required>
{_captcha_form_html("resend")}
<button type="submit">Resend verification email</button>
</form>"""
    return _account_page("Resend verification", body, status_code=status_code)


def _change_email_page(
    user: dict[str, Any], *, new_email: str = "", error: str = "",
    status_code: int = 200,
) -> HTMLResponse:
    err = (
        f'<p class="error" role="alert">{html.escape(error)}</p>' if error else ""
    )
    current = str(user.get("email") or "not set")
    body = f"""{err}
<p class="subject">Current email: <strong>{html.escape(current)}</strong></p>
<form method="post" action="/oauth/change-email">
<label for="change-email-new">New email</label>
<input id="change-email-new" type="email" name="new_email"
 value="{html.escape(new_email, quote=True)}" autocomplete="email" required>
{_captcha_form_html("change_email")}
<button type="submit">Send confirmation link</button>
</form>"""
    return _account_page("Change email", body, status_code=status_code)


async def signup(request: Request) -> Response:
    """Local self-signup (GET form, POST creates pending verified-email account)."""
    if not signup_enabled():
        return _account_page(
            "Signup disabled", "<p>Self-signup is disabled.</p>", status_code=404,
        )
    if request.method == "GET":
        return _signup_page()
    allowed, retry_after = _check_ip_rate_limit(
        "signup", _client_ip(request),
    )
    if not allowed:
        return _rate_limited_page(retry_after)
    try:
        params = await _request_params(request)
    except OAuthServerError as exc:
        return _signup_page(error=exc.description, status_code=400)
    captcha_response = await _enforce_captcha(request, "signup", params)
    if captcha_response is not None:
        return captcha_response
    username = params.get("username", "").strip()
    email = params.get("email", "").strip()
    password = params.get("password", "")
    if password != params.get("password_confirm", ""):
        return _signup_page(
            error="Passwords do not match", username=username, email=email,
            status_code=400,
        )
    try:
        if not isinstance(username, str) or not _USERNAME_RE.match(username):
            raise ValueError(
                "username must be 1-64 chars: letters, digits, '_', '.', '@', '-'"
            )
        _normalize_email(email)
        _validate_new_password(password)
    except ValueError as exc:
        return _signup_page(
            error=str(exc), username=username, email=email, status_code=400,
        )
    if _email_backend() == "unconfigured":
        return _account_page(
            "Email unavailable", "<p>Email delivery is not configured.</p>",
            status_code=503,
        )
    try:
        pending = register_signup(username, email, password)
    except ValueError as exc:
        message = str(exc)
        status_code = (
            409 if ("already registered" in message or "awaiting" in message)
            else 400
        )
        return _signup_page(
            error=message, username=username, email=email,
            status_code=status_code,
        )
    link = (
        _email_link_base(request)
        + "/oauth/verify?token=" + quote(pending["token"], safe="")
    )
    hours = max(1, _verify_ttl() // 3600)
    fields = _base_email_fields(
        username=pending["username"], email=pending["email"], link=link,
        hours=hours, minutes=max(1, _verify_ttl() // 60),
    )
    try:
        await asyncio.to_thread(
            _render_and_deliver_email, "verify", pending["email"], fields,
        )
    except RuntimeError as exc:
        with _connect() as conn:
            conn.execute(
                "DELETE FROM oauth_signup_tokens WHERE token_hash = ?",
                (_hash_token(pending["token"]),),
            )
        log.warning("Signup email delivery failed: %s", exc)
        return _account_page(
            "Email unavailable",
            "<p>Email delivery failed; please try again later.</p>",
            status_code=503,
        )
    return _account_page(
        "Check your email",
        "<p>We sent a verification link to "
        f"<strong>{html.escape(pending['email'])}</strong>. "
        f"It expires in {hours} hour(s).</p>"
        '<p class="subject"><a href="/oauth/resend">Resend verification '
        "email</a></p>",
    )


async def verify_email(request: Request) -> Response:
    """Verify a signup token and activate the account."""
    token = request.query_params.get("token", "").strip()
    try:
        user = verify_signup_token(token)
    except ValueError as exc:
        return _account_page(
            "Verification failed",
            f'<p class="error" role="alert">{html.escape(str(exc))}</p>',
            status_code=400,
        )
    return _account_page(
        "Email verified",
        f"<p>Email verified for <strong>{html.escape(user['username'])}</strong>. "
        "You can now sign in from your MCP client.</p>",
    )


async def forgot_password(request: Request) -> Response:
    """Password-reset request endpoint (generic response, emailed token)."""
    if not password_reset_enabled():
        return _account_page(
            "Password reset disabled", "<p>Password reset is disabled.</p>",
            status_code=404,
        )
    if request.method == "GET":
        return _forgot_page()
    allowed, retry_after = _check_ip_rate_limit("reset", _client_ip(request))
    if not allowed:
        return _rate_limited_page(retry_after)
    try:
        params = await _request_params(request)
    except OAuthServerError as exc:
        return _forgot_page(error=exc.description, status_code=400)
    captcha_response = await _enforce_captcha(request, "reset", params)
    if captcha_response is not None:
        return captcha_response
    identifier = params.get("identifier", "").strip()
    if _email_backend() == "unconfigured":
        return _account_page(
            "Email unavailable", "<p>Email delivery is not configured.</p>",
            status_code=503,
        )
    reset = create_password_reset(identifier)
    generic = _account_page(
        "Check your email",
        "<p>If an account matches that username or email, a password reset "
        "link has been sent.</p>",
    )
    if reset is None:
        return generic
    minutes = max(1, _reset_ttl() // 60)
    link = (
        _email_link_base(request)
        + "/oauth/reset?token=" + quote(reset["token"], safe="")
    )
    fields = _base_email_fields(
        username=reset["username"], email=reset["email"], link=link,
        minutes=minutes, hours=max(1, _reset_ttl() // 3600),
    )
    try:
        await asyncio.to_thread(
            _render_and_deliver_email, "reset", reset["email"], fields,
        )
    except RuntimeError as exc:
        with _connect() as conn:
            conn.execute(
                "DELETE FROM oauth_password_reset_tokens WHERE token_hash = ?",
                (_hash_token(reset["token"]),),
            )
        log.warning("Password reset email delivery failed: %s", exc)
        return _account_page(
            "Email unavailable",
            "<p>Email delivery failed; please try again later.</p>",
            status_code=503,
        )
    return generic


async def reset_password(request: Request) -> Response:
    """Render/consume a single-use password-reset token."""
    if not password_reset_enabled():
        return _account_page(
            "Password reset disabled", "<p>Password reset is disabled.</p>",
            status_code=404,
        )
    if request.method == "GET":
        token = request.query_params.get("token", "").strip()
        if validate_password_reset_token(token) is None:
            return _invalid_reset_page()
        return _reset_page(token)
    allowed, retry_after = _check_ip_rate_limit("reset", _client_ip(request))
    if not allowed:
        return _rate_limited_page(retry_after)
    try:
        params = await _request_params(request)
    except OAuthServerError as exc:
        return _account_page(
            "Choose a new password",
            f'<p class="error" role="alert">{html.escape(exc.description)}</p>',
            status_code=400,
        )
    captcha_response = await _enforce_captcha(request, "reset", params)
    if captcha_response is not None:
        return captcha_response
    token = params.get("token", "").strip()
    if validate_password_reset_token(token) is None:
        return _invalid_reset_page()
    password = params.get("password", "")
    if password != params.get("password_confirm", ""):
        return _reset_page(
            token, error="Passwords do not match", status_code=400,
        )
    try:
        consume_password_reset(token, password)
    except ValueError as exc:
        if validate_password_reset_token(token) is None:
            return _invalid_reset_page()
        return _reset_page(token, error=str(exc), status_code=400)
    return _account_page(
        "Password updated",
        "<p>Your password has been updated and existing sessions were signed "
        "out. You can now sign in with your new password.</p>",
    )


async def resend_verification(request: Request) -> Response:
    """Resend a signup verification email (generic, per-IP throttled)."""
    if not signup_enabled():
        return _account_page(
            "Signup disabled", "<p>Self-signup is disabled.</p>", status_code=404,
        )
    if request.method == "GET":
        return _resend_page()
    allowed, retry_after = _check_ip_rate_limit(
        "resend", _client_ip(request),
    )
    if not allowed:
        return _rate_limited_page(retry_after)
    if _email_backend() == "unconfigured":
        return _account_page(
            "Email unavailable", "<p>Email delivery is not configured.</p>",
            status_code=503,
        )
    try:
        params = await _request_params(request)
    except OAuthServerError as exc:
        return _resend_page(error=exc.description, status_code=400)
    captcha_response = await _enforce_captcha(request, "resend", params)
    if captcha_response is not None:
        return captcha_response
    identifier = params.get("identifier", "").strip()
    generic = _account_page(
        "Check your email",
        "<p>If a pending signup matches that username or email, a new "
        "verification link has been sent.</p>",
    )
    pending = resend_signup_verification(identifier)
    if pending is None:
        return generic
    link = (
        _email_link_base(request)
        + "/oauth/verify?token=" + quote(pending["token"], safe="")
    )
    hours = max(1, _verify_ttl() // 3600)
    fields = _base_email_fields(
        username=pending["username"], email=pending["email"], link=link,
        hours=hours, minutes=max(1, _verify_ttl() // 60),
    )
    try:
        await asyncio.to_thread(
            _render_and_deliver_email, "verify", pending["email"], fields,
        )
    except RuntimeError as exc:
        with _connect() as conn:
            conn.execute(
                "DELETE FROM oauth_signup_tokens WHERE token_hash = ?",
                (_hash_token(pending["token"]),),
            )
        log.warning("Verification resend delivery failed: %s", exc)
        return _account_page(
            "Email unavailable",
            "<p>Email delivery failed; please try again later.</p>",
            status_code=503,
        )
    return generic


async def change_email(request: Request) -> Response:
    """Authenticated email-change request; confirmation is emailed to new address."""
    user = _session_user(request)
    if user is None:
        return _account_page(
            "Sign in required",
            "<p>Sign in first to change your account email.</p>",
            status_code=401,
        )
    if request.method == "GET":
        return _change_email_page(user)
    allowed, retry_after = _check_ip_rate_limit(
        "change_email", _client_ip(request),
    )
    if not allowed:
        return _rate_limited_page(retry_after)
    if _email_backend() == "unconfigured":
        return _account_page(
            "Email unavailable", "<p>Email delivery is not configured.</p>",
            status_code=503,
        )
    try:
        params = await _request_params(request)
    except OAuthServerError as exc:
        return _change_email_page(user, error=exc.description, status_code=400)
    captcha_response = await _enforce_captcha(
        request, "change_email", params,
    )
    if captcha_response is not None:
        return captcha_response
    new_email = params.get("new_email", "").strip()
    username = str(user["username"])
    try:
        pending = request_email_change(username, new_email)
    except ValueError as exc:
        message = str(exc)
        status_code = 409 if "already registered" in message else 400
        return _change_email_page(
            user, new_email=new_email, error=message, status_code=status_code,
        )
    minutes = max(1, _email_change_ttl() // 60)
    link = (
        _email_link_base(request)
        + "/oauth/change-email/verify?token=" + quote(pending["token"], safe="")
    )
    fields = _base_email_fields(
        username=username, email=pending["email"], link=link, minutes=minutes,
        hours=max(1, _email_change_ttl() // 3600),
    )
    try:
        await asyncio.to_thread(
            _render_and_deliver_email, "change_email", pending["email"], fields,
        )
    except RuntimeError as exc:
        with _connect() as conn:
            conn.execute(
                "DELETE FROM oauth_email_change_tokens WHERE token_hash = ?",
                (_hash_token(pending["token"]),),
            )
        log.warning("Change-email delivery failed: %s", exc)
        return _account_page(
            "Email unavailable",
            "<p>Email delivery failed; please try again later.</p>",
            status_code=503,
        )
    return _account_page(
        "Check your new email",
        "<p>We sent a confirmation link to "
        f"<strong>{html.escape(pending['email'])}</strong>. Your email changes "
        "only after you open the link.</p>",
    )


async def verify_change_email(request: Request) -> Response:
    """Consume an email-change confirmation token and update the account email."""
    token = request.query_params.get("token", "").strip()
    try:
        user = confirm_email_change(token)
    except ValueError as exc:
        return _account_page(
            "Email change failed",
            f'<p class="error" role="alert">{html.escape(str(exc))}</p>',
            status_code=400,
        )
    return _account_page(
        "Email updated",
        f"<p>Email updated to <strong>{html.escape(str(user.get('email') or ''))}"
        "</strong>.</p>",
    )


def _json_for_script(value: Any) -> str:
    return (
        json.dumps(value, separators=(",", ":"))
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )


def _passkey_login_page(oauth_params: dict[str, str]) -> str:
    config = _json_for_script(oauth_params)
    captcha_required, captcha_token_field = _captcha_client_config("login")
    captcha_html = _captcha_form_html("login")
    captcha_config = _json_for_script({
        "required": captcha_required, "tokenField": captcha_token_field,
    })
    return (
        f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>Sign in with a passkey</title>
<style>{_PAGE_STYLE}</style></head><body>
<h1>Sign in with a passkey</h1>
<p id="passkey-status" class="subject">Enter your username, or choose a
discoverable passkey without typing a username.</p>
<form id="passkey-form">
<label for="passkey-username">Username</label>
<input id="passkey-username" type="text" name="username"
 autocomplete="username webauthn" autofocus>
{captcha_html}
<button type="submit">Use passkey</button>
</form>
<button type="button" id="passkey-discoverable">Use a passkey (no username)</button>
<p class="subject"><a href="/oauth/authorize">Sign in another way</a></p>
<script>
const oauthParams = """
        + config
        + """;
const captchaConfig = """
        + captcha_config
        + """;
function getCaptchaToken() {
  const names = [captchaConfig.tokenField, "captcha_token",
    "cf-turnstile-response", "h-captcha-response", "g-recaptcha-response"];
  for (const name of names) {
    if (!name) { continue; }
    const elements = document.getElementsByName(name);
    for (const element of elements) {
      if (element && typeof element.value === "string" && element.value.trim()) {
        return element.value.trim();
      }
    }
  }
  return "";
}
function b64urlToBytes(value) {
  let s = value.replace(/-/g, '+').replace(/_/g, '/');
  while (s.length % 4) { s += '='; }
  const bin = atob(s);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) { bytes[i] = bin.charCodeAt(i); }
  return bytes;
}
function bytesToB64url(buffer) {
  const bytes = buffer instanceof Uint8Array ? buffer : new Uint8Array(buffer);
  let binary = '';
  for (const b of bytes) { binary += String.fromCharCode(b); }
  return btoa(binary).replace(/\\+/g, '-').replace(/\\//g, '_').replace(/=+$/, '');
}
let conditionalAbort = null;
async function startPasskeyLogin(username, opts) {
  const options = opts || {};
  const statusEl = document.getElementById('passkey-status');
  if (options.conditional) {
    if (conditionalAbort) { conditionalAbort.abort(); }
    conditionalAbort = new AbortController();
  } else if (conditionalAbort) {
    conditionalAbort.abort();
    conditionalAbort = null;
  }
  try {
    if (!window.PublicKeyCredential || !navigator.credentials) {
      statusEl.textContent = 'Passkeys are not supported in this browser.';
      return;
    }
    if (captchaConfig.required && !getCaptchaToken()) {
      statusEl.textContent = 'Complete the CAPTCHA first.';
      return;
    }
    if (!options.silent) { statusEl.textContent = 'Waiting for passkey...'; }
    const payload = Object.assign({}, oauthParams);
    if (username) { payload.username = username; }
    const captchaToken = getCaptchaToken();
    if (captchaToken) { payload.captcha_token = captchaToken; }
    const beginRes = await fetch('/oauth/webauthn/login/begin', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(payload)
    });
    const begin = await beginRes.json();
    if (!beginRes.ok) { throw new Error(begin.error_description || 'Could not start passkey sign-in'); }
    const publicKey = {
      challenge: b64urlToBytes(begin.challenge),
      rpId: begin.rpId,
      timeout: begin.timeout,
      userVerification: begin.userVerification,
      allowCredentials: (begin.allowCredentials || []).map((c) => ({
        type: c.type, id: b64urlToBytes(c.id), transports: c.transports
      }))
    };
    const getOptions = {publicKey: publicKey};
    if (options.mediation) { getOptions.mediation = options.mediation; }
    if (options.conditional) { getOptions.signal = conditionalAbort.signal; }
    const assertion = await navigator.credentials.get(getOptions);
    const response = assertion.response;
    const credential = {
      id: assertion.id, rawId: bytesToB64url(assertion.rawId), type: assertion.type,
      response: {
        clientDataJSON: bytesToB64url(response.clientDataJSON),
        authenticatorData: bytesToB64url(response.authenticatorData),
        signature: bytesToB64url(response.signature),
        userHandle: response.userHandle ? bytesToB64url(response.userHandle) : null
      },
      clientExtensionResults: assertion.getClientExtensionResults ? assertion.getClientExtensionResults() : {}
    };
    const finishRes = await fetch('/oauth/webauthn/login/finish', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({credential: credential})
    });
    const result = await finishRes.json();
    if (!finishRes.ok) { throw new Error(result.error_description || 'Passkey sign-in failed'); }
    window.location = result.redirect || '/';
  } catch (err) {
    if (!options.silent) { statusEl.textContent = err.message; }
  }
}
document.getElementById('passkey-form').addEventListener('submit', (event) => {
  event.preventDefault();
  startPasskeyLogin(document.getElementById('passkey-username').value.trim(), {});
});
document.getElementById('passkey-discoverable').addEventListener('click', () => {
  startPasskeyLogin('', {});
});
async function startConditionalPasskey() {
  if (captchaConfig.required) { return; }
  if (!window.PublicKeyCredential || !PublicKeyCredential.isConditionalMediationAvailable) { return; }
  try {
    if (await PublicKeyCredential.isConditionalMediationAvailable()) {
      await startPasskeyLogin('', {
        mediation: 'conditional', silent: true, conditional: true
      });
    }
  } catch (err) {
    // Conditional autofill is best-effort; manual buttons remain available.
  }
}
startConditionalPasskey();
</script>
</body></html>"""
    )


def _passkeys_account_page(username: str, credentials: list[dict[str, Any]]) -> str:
    rows = ""
    for cred in credentials:
        created = time.strftime(
            "%Y-%m-%d %H:%M UTC", time.gmtime(cred["created_at"]),
        )
        last = (
            time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(cred["last_used_at"]))
            if cred["last_used_at"] else "never"
        )
        rows += (
            "<li><strong>{}</strong> — credential <code>{}</code>, "
            "added {}, last used {}</li>"
        ).format(
            html.escape(str(cred["name"] or "Passkey")),
            html.escape(str(cred["credential_id"])[:20]) + "…",
            html.escape(created), html.escape(last),
        )
    if not rows:
        rows = "<li>No passkeys registered yet.</li>"
    page = (
        f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>Passkeys · {html.escape(username)}</title>
<style>{_PAGE_STYLE}</style></head><body>
<h1>Passkeys for {html.escape(username)}</h1>
<ul id="passkey-list">{rows}</ul>
<p id="passkey-status" class="subject">Add a passkey to sign in without a
password (user verification is required).</p>
<form id="passkey-form">
<label for="passkey-name">Passkey name</label>
<input id="passkey-name" type="text" name="name" value="My passkey" maxlength="64">
<button type="submit">Add a passkey</button>
</form>
<p class="subject"><a href="/oauth/forgot">Reset password</a> ·
<a href="/oauth/change-email">Change email</a></p>
"""
        + """<script>
function b64urlToBytes(value) {
  let s = value.replace(/-/g, '+').replace(/_/g, '/');
  while (s.length % 4) { s += '='; }
  const bin = atob(s);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) { bytes[i] = bin.charCodeAt(i); }
  return bytes;
}
function bytesToB64url(buffer) {
  const bytes = buffer instanceof Uint8Array ? buffer : new Uint8Array(buffer);
  let binary = '';
  for (const b of bytes) { binary += String.fromCharCode(b); }
  return btoa(binary).replace(/\\+/g, '-').replace(/\\//g, '_').replace(/=+$/, '');
}
document.getElementById('passkey-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const statusEl = document.getElementById('passkey-status');
  const nameInput = document.getElementById('passkey-name');
  try {
    statusEl.textContent = 'Waiting for authenticator...';
    const beginRes = await fetch('/oauth/webauthn/register/begin', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({})
    });
    const options = await beginRes.json();
    if (!beginRes.ok) { throw new Error(options.error_description || 'Could not start registration'); }
    const publicKey = {
      challenge: b64urlToBytes(options.challenge),
      rp: options.rp,
      user: {
        id: b64urlToBytes(options.user.id),
        name: options.user.name,
        displayName: options.user.displayName
      },
      pubKeyCredParams: options.pubKeyCredParams,
      timeout: options.timeout,
      attestation: options.attestation,
      authenticatorSelection: options.authenticatorSelection,
      excludeCredentials: (options.excludeCredentials || []).map((c) => ({
        type: c.type, id: b64urlToBytes(c.id), transports: c.transports
      }))
    };
    const credential = await navigator.credentials.create({publicKey: publicKey});
    const response = credential.response;
    const finishRes = await fetch('/oauth/webauthn/register/finish', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        name: nameInput.value,
        credential: {
          id: credential.id, rawId: bytesToB64url(credential.rawId), type: credential.type,
          response: {
            clientDataJSON: bytesToB64url(response.clientDataJSON),
            attestationObject: bytesToB64url(response.attestationObject),
            transports: response.getTransports ? response.getTransports() : []
          },
          clientExtensionResults: credential.getClientExtensionResults ? credential.getClientExtensionResults() : {}
        }
      })
    });
    const result = await finishRes.json();
    if (!finishRes.ok) { throw new Error(result.error_description || 'Registration failed'); }
    window.location.reload();
  } catch (err) {
    statusEl.textContent = err.message;
  }
});
</script>
</body></html>"""
    )
    return page


async def _payload_params(request: Request) -> dict[str, Any]:
    content_type = (request.headers.get("content-type") or "").lower()
    if "application/json" in content_type:
        body = await request.body()
        if not body:
            return {}
        try:
            data = json.loads(body.decode("utf-8"))
        except Exception as exc:  # noqa: BLE001 - malformed JSON
            raise OAuthServerError("invalid_request", "malformed JSON body") from exc
        if not isinstance(data, dict):
            raise OAuthServerError("invalid_request", "JSON body must be an object")
        return data
    return dict(await _request_params(request))


def _webauthn_error_response(
    error: str, description: str, status_code: int = 400,
) -> JSONResponse:
    return JSONResponse(
        {"error": error, "error_description": description},
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
    )


async def webauthn_register_begin(request: Request) -> Response:
    user = _session_user(request)
    if user is None:
        return _webauthn_error_response("unauthorized", "Sign in required", 401)
    try:
        options = begin_passkey_registration(
            str(user["username"]), rp_id=_webauthn_rp_id(request),
            rp_name=_webauthn_rp_name(),
        )
    except ValueError as exc:
        message = str(exc)
        status_code = (
            403 if ("OIDC provider" in message or "not eligible" in message)
            else 400
        )
        return _webauthn_error_response("invalid_request", message, status_code)
    return JSONResponse(options, headers={"Cache-Control": "no-store"})


async def webauthn_register_finish(request: Request) -> Response:
    user = _session_user(request)
    if user is None:
        return _webauthn_error_response("unauthorized", "Sign in required", 401)
    try:
        payload = await _payload_params(request)
    except OAuthServerError as exc:
        return _webauthn_error_response(exc.error, exc.description, exc.status_code)
    try:
        record = finish_passkey_registration(
            str(user["username"]), payload.get("credential"),
            origin=_webauthn_origin(request), rp_id=_webauthn_rp_id(request),
            name=str(payload.get("name") or "Passkey"),
        )
    except ValueError as exc:
        message = str(exc)
        if "already registered" in message:
            return _webauthn_error_response(
                "credential_exists", message, 409,
            )
        status_code = (
            403 if ("OIDC provider" in message or "not eligible" in message)
            else 400
        )
        return _webauthn_error_response(
            "invalid_request", message, status_code,
        )
    return JSONResponse(
        {"verified": True, **record}, headers={"Cache-Control": "no-store"},
    )


async def webauthn_credentials(request: Request) -> Response:
    user = _session_user(request)
    if user is None:
        return _webauthn_error_response("unauthorized", "Sign in required", 401)
    username = str(user["username"])
    return JSONResponse(
        {
            "username": username,
            "credentials": list_passkey_credentials(username),
        },
        headers={"Cache-Control": "no-store"},
    )


async def webauthn_credential_delete(request: Request) -> Response:
    user = _session_user(request)
    if user is None:
        return _webauthn_error_response("unauthorized", "Sign in required", 401)
    cid = str(request.path_params.get("credential_id") or "")
    removed = remove_passkey_credential(str(user["username"]), cid)
    if not removed:
        return _webauthn_error_response("not_found", "passkey not found", 404)
    return JSONResponse(
        {"removed": True, "credential_id": cid},
        headers={"Cache-Control": "no-store"},
    )


async def webauthn_login_begin(request: Request) -> Response:
    allowed, retry_after = _check_ip_rate_limit(
        "passkey_login", _client_ip(request),
    )
    if not allowed:
        return _rate_limited_json_response(retry_after)
    try:
        payload = await _payload_params(request)
    except OAuthServerError as exc:
        return _webauthn_error_response(exc.error, exc.description, exc.status_code)
    captcha_response = await _enforce_captcha(
        request, "login", payload, json_mode=True,
    )
    if captcha_response is not None:
        return captcha_response
    raw_username = payload.get("username")
    username = (
        str(raw_username).strip() if raw_username is not None else ""
    )
    oauth_params = {
        key: payload.get(key)
        for key in _WEBAUTHN_OAUTH_KEYS
        if payload.get(key) is not None
    }
    try:
        options = begin_passkey_authentication(
            username, rp_id=_webauthn_rp_id(request),
            oauth_params=oauth_params,
        )
    except ValueError as exc:
        return _webauthn_error_response("invalid_request", str(exc), 400)
    return JSONResponse(options, headers={"Cache-Control": "no-store"})


async def webauthn_login_finish(request: Request) -> Response:
    allowed, retry_after = _check_ip_rate_limit(
        "passkey_login", _client_ip(request),
    )
    if not allowed:
        return _rate_limited_json_response(retry_after)
    try:
        payload = await _payload_params(request)
    except OAuthServerError as exc:
        return _webauthn_error_response(exc.error, exc.description, exc.status_code)
    # CAPTCHA is enforced at login/begin, the only way to issue a challenge.
    try:
        result = finish_passkey_authentication(
            payload.get("credential"), origin=_webauthn_origin(request),
            rp_id=_webauthn_rp_id(request),
        )
    except ValueError as exc:
        return _webauthn_error_response("invalid_credential", str(exc), 401)
    meta = result.get("oauth_params") or {}
    redirect = None
    if meta:
        query = {
            key: str(meta[key]) for key in _WEBAUTHN_OAUTH_KEYS
            if key in meta and str(meta[key]) != ""
        }
        if query:
            redirect = "/oauth/authorize?" + urlencode(query)
    username = str(result["user"]["username"])
    response = JSONResponse(
        {
            "verified": True,
            "username": username,
            "credential_id": result["credential_id"],
            "user_verified": result["user_verified"],
            "sign_count": result["sign_count"],
            "discoverable": result.get("discoverable", False),
            "redirect": redirect,
        },
        headers={"Cache-Control": "no-store"},
    )
    _set_session_cookie(response, username, request)
    return response


async def passkey_page(request: Request) -> Response:
    oauth_params = {
        key: request.query_params.get(key, "")
        for key in _WEBAUTHN_OAUTH_KEYS
        if request.query_params.get(key, "").strip()
    }
    return HTMLResponse(
        _passkey_login_page(oauth_params), headers={"Cache-Control": "no-store"},
    )


async def passkeys_page(request: Request) -> Response:
    user = _session_user(request)
    if user is None:
        return _account_page(
            "Sign in required",
            "<p>Sign in with your password first to manage passkeys.</p>",
            status_code=401,
        )
    username = str(user["username"])
    return HTMLResponse(
        _passkeys_account_page(username, list_passkey_credentials(username)),
        headers={"Cache-Control": "no-store"},
    )


async def token(request: Request) -> Response:
    """Token endpoint: authorization_code, refresh_token, client_credentials."""
    try:
        params = await _request_params(request)
        issuer = _request_issuer(request)
        grant_type = params.get("grant_type", "").strip()
        basic_id, _basic_secret = _basic_auth(
            request.headers.get("authorization", ""),
        )
        client_id = basic_id or params.get("client_id", "").strip()
        if not client_id:
            raise OAuthServerError(
                "invalid_client", "client_id is required",
                status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="jambu-oauth"'},
            )
        client = await resolve_client(client_id)
        if client is None:
            raise OAuthServerError(
                "invalid_client", "unknown client",
                status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="jambu-oauth"'},
            )
        _client_credentials(request, params, client)
        if grant_type not in (
            "authorization_code", "refresh_token", "client_credentials",
        ):
            raise OAuthServerError(
                "unsupported_grant_type", f"unsupported grant_type: {grant_type!r}",
            )
        prepare_signing_key()
        if grant_type == "authorization_code":
            body = _exchange_authorization_code(
                params, client, issuer=issuer,
            )
        elif grant_type == "refresh_token":
            body = _exchange_refresh_token(params, client, issuer=issuer)
        else:
            body = _exchange_client_credentials(params, client, issuer=issuer)
        return JSONResponse(
            body,
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )
    except KeyProviderError as exc:
        return _oauth_error_response("server_error", str(exc), 500)
    except OAuthServerError as exc:
        return _oauth_error_response(
            exc.error, exc.description, exc.status_code, exc.headers,
        )


def _exchange_authorization_code(    params: dict[str, str], client: dict[str, Any], *, issuer: str,
) -> dict[str, Any]:
    code = params.get("code", "").strip()
    redirect_uri = params.get("redirect_uri", "").strip()
    verifier = params.get("code_verifier", "").strip()
    resource_raw = params.get("resource", "").strip()
    if not code or not redirect_uri or not verifier:
        raise OAuthServerError(
            "invalid_request",
            "code, redirect_uri and code_verifier are required",
        )
    if not _PKCE_VERIFIER_RE.match(verifier):
        raise OAuthServerError(
            "invalid_grant", "code_verifier is malformed",
        )
    resource = _resource_param(resource_raw)
    code_hash = _hash_token(code)
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM oauth_codes WHERE code_hash = ?", (code_hash,),
        ).fetchone()
        if row is None or row["used"] or float(row["expires_at"]) <= time.time():
            raise OAuthServerError("invalid_grant", "authorization code is invalid or expired")
        if row["client_id"] != client["client_id"]:
            raise OAuthServerError("invalid_grant", "code was issued to another client")
        if row["redirect_uri"] != redirect_uri:
            raise OAuthServerError("invalid_grant", "redirect_uri mismatch")
        if not hmac.compare_digest(pkce_challenge(verifier), row["code_challenge"]):
            raise OAuthServerError("invalid_grant", "PKCE verification failed")
        if row["resource"] != resource:
            raise OAuthServerError("invalid_target", "resource mismatch")
        updated = conn.execute(
            "UPDATE oauth_codes SET used = 1 WHERE code_hash = ? AND used = 0",
            (code_hash,),
        )
        if updated.rowcount != 1:
            raise OAuthServerError("invalid_grant", "authorization code already used")
        scopes = row["scope"].split()
        return _issue_token_response(
            client_id=client["client_id"], subject=row["subject"],
            scopes=scopes, resource=resource, issuer=issuer, conn=conn,
            include_refresh=True,
        )


def _exchange_refresh_token(
    params: dict[str, str], client: dict[str, Any], *, issuer: str,
) -> dict[str, Any]:
    raw = params.get("refresh_token", "").strip()
    if not raw:
        raise OAuthServerError("invalid_request", "refresh_token is required")
    token_hash = _hash_token(raw)
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM oauth_refresh_tokens WHERE token_hash = ?",
            (token_hash,),
        ).fetchone()
        if row is None or row["used"] or float(row["expires_at"]) <= time.time():
            raise OAuthServerError("invalid_grant", "refresh token is invalid or expired")
        if row["client_id"] != client["client_id"]:
            raise OAuthServerError("invalid_grant", "refresh token belongs to another client")
        resource_raw = params.get("resource", "").strip()
        resource = (
            _resource_param(resource_raw) if resource_raw else row["resource"]
        )
        if resource != row["resource"]:
            raise OAuthServerError("invalid_target", "resource mismatch")
        original_scopes = row["scope"].split()
        requested = params.get("scope", "").strip()
        if requested:
            scopes = _parse_scope(requested, original_scopes)
        else:
            scopes = original_scopes
        updated = conn.execute(
            "UPDATE oauth_refresh_tokens SET used = 1 "
            "WHERE token_hash = ? AND used = 0",
            (token_hash,),
        )
        if updated.rowcount != 1:
            raise OAuthServerError("invalid_grant", "refresh token already used")
        return _issue_token_response(
            client_id=client["client_id"], subject=row["subject"],
            scopes=scopes, resource=resource, issuer=issuer, conn=conn,
            include_refresh=True,
        )


def _exchange_client_credentials(
    params: dict[str, str], client: dict[str, Any], *, issuer: str,
) -> dict[str, Any]:
    if not client.get("client_secret") or (
        client.get("token_endpoint_auth_method") == "none"
    ):
        raise OAuthServerError(
            "unauthorized_client",
            "client_credentials requires a confidential client",
        )
    scopes = _parse_scope(params.get("scope", ""), client["scopes"])
    resource_raw = params.get("resource", "").strip()
    if not resource_raw:
        raise OAuthServerError(
            "invalid_target", "resource parameter is required (RFC 8707)",
        )
    resource = _resource_param(resource_raw)
    with _connect() as conn:
        return _issue_token_response(
            client_id=client["client_id"], subject=client["client_id"],
            scopes=scopes, resource=resource, issuer=issuer, conn=conn,
            include_refresh=False,
        )


async def revoke(request: Request) -> Response:
    """RFC 7009 token revocation (always 200 for well-formed requests)."""
    try:
        params = await _request_params(request)
    except OAuthServerError as exc:
        return _oauth_error_response(exc.error, exc.description, exc.status_code)
    raw = params.get("token", "").strip()
    if not raw:
        return Response(status_code=200)
    if raw.count(".") == 2:
        try:
            payload_part = raw.split(".")[1]
            pad = "=" * (-len(payload_part) % 4)
            claims = json.loads(
                base64.urlsafe_b64decode(payload_part + pad).decode("utf-8")
            )
            jti = str(claims.get("jti") or "")
            exp = float(claims.get("exp") or (time.time() + _access_ttl()))
            if jti:
                with _connect() as conn:
                    conn.execute(
                        "INSERT OR REPLACE INTO oauth_revoked_tokens (jti, expires_at) "
                        "VALUES (?, ?)",
                        (jti, exp),
                    )
                return Response(status_code=200)
        except Exception:  # noqa: BLE001 - malformed token still returns 200
            log.debug("revoke could not parse JWT", exc_info=True)
    try:
        with _connect() as conn:
            conn.execute(
                "UPDATE oauth_refresh_tokens SET used = 1 WHERE token_hash = ?",
                (_hash_token(raw),),
            )
    except Exception:  # noqa: BLE001 - revocation endpoint stays opaque
        log.debug("refresh token revocation failed", exc_info=True)
    return Response(status_code=200)


async def jwks(_request: Request) -> Response:
    return JSONResponse(
        {"keys": builtin_jwks()},
        headers={"Cache-Control": "public, max-age=300"},
    )


async def logout(request: Request) -> Response:
    """Clear the OAuth session cookie (POST /oauth/logout)."""
    response = Response(status_code=200, headers={"Cache-Control": "no-store"})
    response.delete_cookie(SESSION_COOKIE, path="/oauth")
    return response


def locked_account_count(*, now: Optional[float] = None) -> int:
    now_val = time.time() if now is None else float(now)
    with _connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM oauth_login_throttle "
            "WHERE locked_until IS NOT NULL AND locked_until > ?",
            (now_val,),
        ).fetchone()
    return int(row["n"]) if row else 0


def auth_server_status() -> dict[str, Any]:
    env_pinned = _env_signing_key_bundle() is not None
    jwks_keys = builtin_jwks()
    oidc = oidc_config()
    oidc_status: dict[str, Any] = {"configured": oidc is not None}
    if oidc is not None:
        oidc_status.update({
            "issuer": oidc["issuer"],
            "client_id": oidc["client_id"],
            "scopes": oidc["scopes"],
            "allowed_domains": oidc["allowed_domains"],
            "token_auth_method": oidc["token_auth_method"],
            "label": oidc["label"],
        })
    try:
        provider_status = get_key_provider().status()
    except KeyProviderError as exc:
        provider_status = {"error": str(exc)}
    mds_policy_raw = (
        os.environ.get("JAMBU_OAUTH_WEBAUTHN_MDS_POLICY") or "off"
    ).strip().lower() or "off"
    try:
        att = _webauthn_attestation_settings(
            allow_empty_roots=(mds_policy_raw != "off"),
        )
        webauthn_attestation: dict[str, Any] = {
            "policy": att["attestation_policy"],
            "roots_configured": len(att["attestation_roots"]),
            "allowed_formats": att["allowed_formats"] or [],
            "allowed_aaguids": att["allowed_aaguids"] or [],
            "revocation_policy": att["revocation_policy"],
            "crls_configured": len(att["attestation_crls"]),
            "ocsp_responses_configured": len(att["attestation_ocsp"]),
        }
    except ValueError as exc:
        webauthn_attestation = {"error": str(exc)}
    users = list_users()
    return {
        "db_path": _db_path(),
        "signing_algorithm": _signing_algorithm(),
        "signing_key_pinned_by_env": env_pinned,
        "key_provider": provider_status,
        "webauthn_attestation": webauthn_attestation,
        "webauthn_mds": _webauthn_mds_status(),
        "captcha": _captcha_status(),
        "edge_headers": _edge_auth_status(),
        "jwks_kids": [str(k.get("kid")) for k in jwks_keys],
        "users": users,
        "user_count": len(users),
        "mfa_user_count": sum(1 for u in users if u.get("mfa_enabled")),
        "passkey_credentials": passkey_credential_count(),
        "locked_accounts": locked_account_count(),
        "login_required": login_required(),
        "signup_enabled": signup_enabled(),
        "password_reset_enabled": password_reset_enabled(),
        "rate_limit_backend": _rate_limit_status(),
        "email_backend": _email_backend(),
        "oidc": oidc_status,
        "auto_approve": (os.environ.get("JAMBU_OAUTH_AUTO_APPROVE") or "").strip(),
        "key_rotate_days": _float_env("JAMBU_OAUTH_KEY_ROTATE_DAYS", 0.0),
        "key_grace_seconds": _key_grace_seconds(),
        "issuer_configured": bool(
            (os.environ.get("JAMBU_MCP_ISSUER")
             or os.environ.get("JAMBU_MCP_AUTH_SERVER") or "").strip()
        ),
    }


def _run_totp_command(args) -> int:
    if not args.totp_cmd:
        print(
            "usage: user totp {enroll,confirm,disable,status} --username USER",
            file=sys.stderr,
        )
        return 2
    if args.totp_cmd == "enroll":
        print(json.dumps(enroll_totp(args.username), indent=2, sort_keys=True))
        return 0
    if args.totp_cmd == "confirm":
        code = args.code
        if not code:
            var = args.code_env or "JAMBU_OAUTH_TOTP_CODE"
            code = os.environ.get(var, "")
        if not code:
            import getpass
            code = getpass.getpass("Authenticator code: ")
        print(json.dumps(
            confirm_totp(args.username, code), indent=2, sort_keys=True,
        ))
        return 0
    if args.totp_cmd == "disable":
        changed = disable_totp(args.username)
        print(json.dumps({"username": args.username, "changed": changed}))
        return 0
    print(json.dumps(totp_status(args.username), indent=2, sort_keys=True))
    return 0


def _run_recovery_command(args) -> int:
    if not args.recovery_cmd:
        print(
            "usage: user recovery {generate,status,clear} --username USER",
            file=sys.stderr,
        )
        return 2
    if args.recovery_cmd == "generate":
        print(json.dumps(
            generate_recovery_codes(args.username, count=args.count),
            indent=2, sort_keys=True,
        ))
        return 0
    if args.recovery_cmd == "status":
        print(json.dumps(
            recovery_code_status(args.username), indent=2, sort_keys=True,
        ))
        return 0
    removed = clear_recovery_codes(args.username)
    print(json.dumps({"username": args.username, "removed": removed}))
    return 0


def _run_passkey_command(args) -> int:
    if not args.passkey_cmd:
        print(
            "usage: user passkey {list,remove} --username USER",
            file=sys.stderr,
        )
        return 2
    if args.passkey_cmd == "list":
        print(json.dumps(
            {
                "username": args.username,
                "credentials": list_passkey_credentials(args.username),
            },
            indent=2, sort_keys=True,
        ))
        return 0
    removed = remove_passkey_credential(args.username, args.credential_id)
    print(json.dumps({
        "username": args.username,
        "credential_id": args.credential_id,
        "removed": removed,
    }))
    return 0


def _run_user_command(args) -> int:
    try:
        if args.user_cmd == "add":
            password = args.password
            if not password:
                var = args.password_env or "JAMBU_OAUTH_NEW_PASSWORD"
                password = os.environ.get(var, "")
            if not password:
                import getpass
                password = getpass.getpass("Password: ")
            print(json.dumps(
                create_user(args.username, password, role=args.role),
                indent=2, sort_keys=True,
            ))
            return 0
        if args.user_cmd in ("disable", "enable"):
            changed = disable_user(args.username, args.user_cmd == "disable")
            print(json.dumps({"username": args.username, "changed": changed}))
            return 0
        if args.user_cmd == "delete":
            changed = delete_user(args.username)
            print(json.dumps({"username": args.username, "deleted": changed}))
            return 0
        if args.user_cmd == "set-password":
            password = args.password
            if not password:
                var = args.password_env or "JAMBU_OAUTH_NEW_PASSWORD"
                password = os.environ.get(var, "")
            if not password:
                import getpass
                password = getpass.getpass("New password: ")
            changed = set_user_password(args.username, password)
            print(json.dumps({"username": args.username, "changed": changed}))
            return 0
        if args.user_cmd == "set-email":
            changed = set_user_email(args.username, args.email)
            print(json.dumps({"username": args.username, "changed": changed}))
            return 0
        if args.user_cmd == "list":
            print(json.dumps(list_users(), indent=2, sort_keys=True))
            return 0
        if args.user_cmd == "recovery":
            return _run_recovery_command(args)
        if args.user_cmd == "unlock":
            changed = unlock_user(args.username)
            print(json.dumps({"username": args.username, "changed": changed}))
            return 0
        if args.user_cmd == "passkey":
            return _run_passkey_command(args)
        if args.user_cmd == "totp":
            return _run_totp_command(args)
    except ValueError as exc:
        print(f"user command failed: {exc}", file=sys.stderr)
        return 2
    return 2


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.mcp_oauth_server",
        description="Built-in OAuth 2.1 authorization server admin CLI",
    )
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("status", help="print key/user/client status JSON")
    rot = sub.add_parser("rotate-key", help="rotate the RS256 signing key")
    rot.add_argument("--grace-seconds", type=float, default=None)
    reenc = sub.add_parser(
        "reencrypt-secrets",
        help="re-encrypt stored secrets with current local master key",
    )
    reenc.add_argument("--dry-run", action="store_true")

    user_p = sub.add_parser("user", help="manage local OAuth users")
    user_sub = user_p.add_subparsers(dest="user_cmd")
    add_p = user_sub.add_parser("add", help="create a user")
    add_p.add_argument("--username", required=True)
    add_p.add_argument("--password", default="")
    add_p.add_argument("--password-env", default="")
    add_p.add_argument("--role", default="user")
    for name in ("disable", "enable", "delete"):
        p = user_sub.add_parser(name)
        p.add_argument("--username", required=True)
    pass_p = user_sub.add_parser("set-password")
    pass_p.add_argument("--username", required=True)
    pass_p.add_argument("--password", default="")
    pass_p.add_argument("--password-env", default="")
    email_p = user_sub.add_parser(
        "set-email", help="set a verified contact email for password reset",
    )
    email_p.add_argument("--username", required=True)
    email_p.add_argument("--email", required=True)
    user_sub.add_parser("list", help="list users without password hashes")
    totp_p = user_sub.add_parser("totp", help="manage TOTP MFA")
    totp_sub = totp_p.add_subparsers(dest="totp_cmd")
    totp_enroll = totp_sub.add_parser(
        "enroll", help="generate a pending TOTP secret + otpauth URI",
    )
    totp_enroll.add_argument("--username", required=True)
    totp_confirm = totp_sub.add_parser(
        "confirm", help="confirm pending TOTP with a valid 6-digit code",
    )
    totp_confirm.add_argument("--username", required=True)
    totp_confirm.add_argument("--code", default="")
    totp_confirm.add_argument("--code-env", default="")
    totp_disable = totp_sub.add_parser("disable", help="disable TOTP for a user")
    totp_disable.add_argument("--username", required=True)
    totp_stat = totp_sub.add_parser("status", help="print TOTP status for a user")
    totp_stat.add_argument("--username", required=True)
    rec_p = user_sub.add_parser(
        "recovery", help="manage hashed single-use TOTP recovery codes",
    )
    rec_sub = rec_p.add_subparsers(dest="recovery_cmd")
    rec_gen = rec_sub.add_parser(
        "generate", help="generate/replace recovery codes (printed once)",
    )
    rec_gen.add_argument("--username", required=True)
    rec_gen.add_argument("--count", type=int, default=None)
    rec_stat = rec_sub.add_parser("status", help="print recovery-code counts")
    rec_stat.add_argument("--username", required=True)
    rec_clear = rec_sub.add_parser("clear", help="remove all recovery codes")
    rec_clear.add_argument("--username", required=True)
    unlock_p = user_sub.add_parser(
        "unlock", help="clear failed-login count and account lockout",
    )
    unlock_p.add_argument("--username", required=True)
    passkey_p = user_sub.add_parser("passkey", help="manage WebAuthn passkeys")
    passkey_sub = passkey_p.add_subparsers(dest="passkey_cmd")
    passkey_list = passkey_sub.add_parser("list", help="list passkeys for a user")
    passkey_list.add_argument("--username", required=True)
    passkey_remove = passkey_sub.add_parser("remove", help="remove a passkey")
    passkey_remove.add_argument("--username", required=True)
    passkey_remove.add_argument("--credential-id", required=True)

    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.cmd == "status":
        print(json.dumps(auth_server_status(), indent=2, sort_keys=True))
        return 0
    if args.cmd == "rotate-key":
        try:
            result = rotate_signing_key(grace_seconds=args.grace_seconds)
        except OAuthServerError as exc:
            print(f"rotate-key failed: {exc.description}", file=sys.stderr)
            return 2
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    if args.cmd == "reencrypt-secrets":
        try:
            result = reencrypt_oauth_secrets(dry_run=args.dry_run)
        except KeyProviderError as exc:
            sys.stderr.write(f"reencrypt-secrets failed: {exc}\n")
            return 2
        sys.stdout.write(json.dumps(result, indent=2, sort_keys=True) + "\n")
        return 0
    if args.cmd == "user":
        return _run_user_command(args)
    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
