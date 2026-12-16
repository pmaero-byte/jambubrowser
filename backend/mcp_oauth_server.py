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
import base64
import hashlib
import hmac
import html
import json
import logging
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
from contextlib import contextmanager
from typing import Any, Optional
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from backend.mcp_oauth import (
    canonical_resource_uri,
    issuer_for_base,
    request_base_url,
    supported_scopes,
    validate_resource_indicator,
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
        active INTEGER NOT NULL DEFAULT 0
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
        last_login REAL
    )
    """,
)

_MEM_CONN: Optional[sqlite3.Connection] = None
_DB_LOCK = threading.RLock()
_KEY_CACHE: dict[str, tuple[Any, str, list[dict[str, Any]]]] = {}
_KEY_LOCK = threading.Lock()
_BOOTSTRAP_CACHE: set[tuple[str, str]] = set()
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


@contextmanager
def _connect():
    global _MEM_CONN
    path = _db_path()
    if path == ":memory:":
        with _DB_LOCK:
            if _MEM_CONN is None:
                conn = sqlite3.connect(":memory:", check_same_thread=False)
                conn.row_factory = sqlite3.Row
                for statement in _SCHEMA:
                    conn.execute(statement)
                conn.commit()
                _MEM_CONN = conn
            for statement in _SCHEMA:
                _MEM_CONN.execute(statement)
            try:
                yield _MEM_CONN
                _MEM_CONN.commit()
            finally:
                pass
        return
    conn = sqlite3.connect(path, timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        for statement in _SCHEMA:
            conn.execute(statement)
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
        _BOOTSTRAP_CACHE.clear()
        _KEY_CACHE.clear()
    except Exception:  # noqa: BLE001 - reset best-effort
        log.debug("OAuth store reset failed", exc_info=True)


def _hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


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


def _serialize_private_key(private_key) -> str:
    from cryptography.hazmat.primitives import serialization

    return private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")


def _deserialize_private_key(pem: str):
    from cryptography.hazmat.primitives import serialization

    return serialization.load_pem_private_key(pem.encode("ascii"), password=None)


def _generate_signing_key_row(now: float) -> tuple[str, str, str]:
    from cryptography.hazmat.primitives.asymmetric import rsa

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    kid, jwk = _jwk_for_private_key(private_key)
    return kid, _serialize_private_key(private_key), json.dumps(jwk, separators=(",", ":"))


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
    new_kid, private_pem, public_jwk = _generate_signing_key_row(now)
    conn.execute(
        "INSERT INTO oauth_signing_keys "
        "(kid, private_pem, public_jwk, created_at, retired_at, not_after, active) "
        "VALUES (?, ?, ?, ?, NULL, NULL, 1)",
        (new_kid, private_pem, public_jwk, now),
    )
    _prune_signing_keys(conn, now)
    return {
        "new_kid": new_kid,
        "active_kid": new_kid,
        "retired_kids": old_kids,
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
        "SELECT kid, private_pem FROM oauth_signing_keys "
        "WHERE active = 1 ORDER BY created_at DESC LIMIT 1"
    ).fetchone()
    if row is not None:
        return row
    new_kid, private_pem, public_jwk = _generate_signing_key_row(now)
    try:
        conn.execute(
            "INSERT INTO oauth_signing_keys "
            "(kid, private_pem, public_jwk, created_at, retired_at, not_after, active) "
            "VALUES (?, ?, ?, ?, NULL, NULL, 1)",
            (new_kid, private_pem, public_jwk, now),
        )
    except sqlite3.IntegrityError:
        conn.rollback()
        row = conn.execute(
            "SELECT kid, private_pem FROM oauth_signing_keys "
            "WHERE active = 1 ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        if row is not None:
            return row
        raise
    return conn.execute(
        "SELECT kid, private_pem FROM oauth_signing_keys WHERE kid = ?",
        (new_kid,),
    ).fetchone()


def _active_rsa_signing_key() -> tuple[Any, str]:
    env = _env_signing_key_bundle()
    if env is not None:
        return env[0], env[1]
    with _KEY_LOCK:
        with _connect() as conn:
            row = _ensure_active_signing_key(conn, time.time())
            return _deserialize_private_key(row["private_pem"]), str(row["kid"])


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


def _issue_access_token(
    *, subject: str, client_id: str, scopes: list[str],
    resource: str, issuer: str,
) -> tuple[str, int, int]:
    import jwt as pyjwt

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
        private_key, kid = _active_rsa_signing_key()
        token = pyjwt.encode(
            claims, private_key, algorithm="RS256", headers={"kid": kid},
        )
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
            "UPDATE oauth_users SET password_hash = ? WHERE username = ?",
            (_hash_password(password), username),
        )
        return cur.rowcount > 0


def disable_user(username: str, disabled: bool = True) -> bool:
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE oauth_users SET disabled = ? WHERE username = ?",
            (1 if disabled else 0, username),
        )
        return cur.rowcount > 0


def delete_user(username: str) -> bool:
    with _connect() as conn:
        cur = conn.execute("DELETE FROM oauth_users WHERE username = ?", (username,))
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


def verify_user_password(username: str, password: str) -> Optional[dict[str, Any]]:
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
        if not _verify_password(password, str(row["password_hash"])):
            return None
        now = time.time()
        conn.execute(
            "UPDATE oauth_users SET last_login = ? WHERE username = ?",
            (now, username),
        )
        row = conn.execute(
            "SELECT * FROM oauth_users WHERE username = ?", (username,),
        ).fetchone()
    return _public_user(row)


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
    return user_count() > 0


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


def sign_session(username: str, *, now: Optional[float] = None) -> str:
    now_val = time.time() if now is None else float(now)
    payload = {
        "sub": username,
        "iat": int(now_val),
        "exp": int(now_val) + _session_ttl(),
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
    user = get_user(str(payload.get("sub") or ""))
    if user is None or user["disabled"]:
        return None
    return user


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
input[type=text], input[type=password] { width: 100%; padding: .5rem; margin: .25rem 0 1rem; box-sizing: border-box; }
.error { color: #b00020; }
.subject { opacity: .75; }
"""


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
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>Sign in · {html.escape(client_name)}</title>
<style>{_PAGE_STYLE}</style></head><body>
<h1>Sign in to authorize {html.escape(client_name)}</h1>
{err}
<form method="post" action="/oauth/authorize">
{fields}
<input type="hidden" name="action" value="login">
<label for="oauth-username">Username</label>
<input id="oauth-username" type="text" name="username" autocomplete="username" required>
<label for="oauth-password">Password</label>
<input id="oauth-password" type="password" name="password" autocomplete="current-password" required>
<button type="submit">Sign in</button>
</form>
</body></html>"""
    return HTMLResponse(
        page, status_code=401 if error else 200,
        headers={"Cache-Control": "no-store"},
    )


def _consent_page(
    *, client_name: str, scopes: list[str], subject: str, fields: str,
) -> HTMLResponse:
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>Authorize {html.escape(client_name)}</title>
<style>{_PAGE_STYLE}</style></head><body>
<h1>Authorize {html.escape(client_name)}</h1>
<p class="subject">Signed in as <strong>{html.escape(subject)}</strong></p>
<p><code>{html.escape(client_name)}</code> requests MCP access with scopes
<code>{html.escape(" ".join(scopes))}</code>.</p>
<form method="post" action="/oauth/authorize">{fields}
<input type="hidden" name="decision" value="approve">
<button type="submit">Approve</button></form>
<form method="post" action="/oauth/authorize">{fields}
<input type="hidden" name="decision" value="deny">
<button type="submit">Deny</button></form>
</body></html>"""
    return HTMLResponse(page, headers={"Cache-Control": "no-store"})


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
            candidate = verify_user_password(
                params.get("username", "").strip(),
                params.get("password", ""),
            )
            if candidate is None:
                return _login_page(
                    params=params, client_name=client_name, challenge=challenge,
                    scopes=scopes, resource=resource,
                    error="Invalid username or password",
                )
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


def auth_server_status() -> dict[str, Any]:
    env_pinned = _env_signing_key_bundle() is not None
    jwks_keys = builtin_jwks()
    return {
        "db_path": _db_path(),
        "signing_algorithm": _signing_algorithm(),
        "signing_key_pinned_by_env": env_pinned,
        "jwks_kids": [str(k.get("kid")) for k in jwks_keys],
        "users": list_users(),
        "user_count": user_count(),
        "login_required": login_required(),
        "auto_approve": (os.environ.get("JAMBU_OAUTH_AUTO_APPROVE") or "").strip(),
        "key_rotate_days": _float_env("JAMBU_OAUTH_KEY_ROTATE_DAYS", 0.0),
        "key_grace_seconds": _key_grace_seconds(),
        "issuer_configured": bool(
            (os.environ.get("JAMBU_MCP_ISSUER")
             or os.environ.get("JAMBU_MCP_AUTH_SERVER") or "").strip()
        ),
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.mcp_oauth_server",
        description="Built-in OAuth 2.1 authorization server admin CLI",
    )
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("status", help="print key/user/client status JSON")
    rot = sub.add_parser("rotate-key", help="rotate the RS256 signing key")
    rot.add_argument("--grace-seconds", type=float, default=None)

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
    user_sub.add_parser("list", help="list users without password hashes")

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
    if args.cmd == "user":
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
                print(json.dumps({"username": args.username,
                                  "changed": changed}))
                return 0
            if args.user_cmd == "delete":
                changed = delete_user(args.username)
                print(json.dumps({"username": args.username,
                                  "deleted": changed}))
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
                print(json.dumps({"username": args.username,
                                  "changed": changed}))
                return 0
            if args.user_cmd == "list":
                print(json.dumps(list_users(), indent=2, sort_keys=True))
                return 0
        except ValueError as exc:
            print(f"user command failed: {exc}", file=sys.stderr)
            return 2
    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
