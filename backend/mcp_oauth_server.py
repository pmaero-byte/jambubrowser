"""Built-in OAuth 2.1 authorization server for local/single-operator MCP.

This completes the OAuth surface advertised by ``/.well-known/oauth-authorization-server``
and ``/.well-known/oauth-protected-resource``:

* ``GET/POST /oauth/authorize`` — PKCE-required (S256) authorization-code flow
  with an HTML consent form (POST ``decision=approve|deny``). Set
  ``JAMBU_OAUTH_AUTO_APPROVE=1`` for explicit local automation.
* ``POST /oauth/token`` — ``authorization_code`` (PKCE verifier, RFC 8707
  ``resource`` audience), ``refresh_token`` (rotation), ``client_credentials``.
* ``POST /oauth/revoke`` — revokes access-token JTIs or refresh tokens.
* ``GET /oauth/jwks.json`` — public signing key(s) for RS256 access tokens.

Clients resolve from ``JAMBU_OAUTH_CLIENTS`` (JSON map of pre-registered
clients) or Client ID Metadata Documents (HTTPS client_id URL, CIMD).
Authorization codes, refresh tokens and revocation entries are stored in
SQLite (``JAMBU_OAUTH_DB`` / task DB / engine DB path) so they survive worker
restarts. Access tokens are JWTs signed with RS256 (built-in ephemeral key, or
``JAMBU_MCP_OAUTH_SIGNING_KEY`` PEM) or HS256 when ``JAMBU_MCP_OAUTH_SECRET``
is configured; the resource-server validator accepts the same keys and two
servers in one process validate them out of the box.

This is a single-operator/local authorization server (default subject
``local-user``, no multi-tenant login UI). Multi-user deployments should set
``JAMBU_MCP_ISSUER`` to a full external authorization server; the MCP server
then advertises that issuer's metadata.
"""
from __future__ import annotations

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
)

_MEM_CONN: Optional[sqlite3.Connection] = None
_DB_LOCK = threading.RLock()
_KEY_CACHE: dict[str, tuple[Any, str, list[dict[str, Any]]]] = {}
_KEY_LOCK = threading.Lock()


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
    """Clear codes/refresh/revocation rows (tests and in-process resets)."""
    try:
        with _connect() as conn:
            conn.execute("DELETE FROM oauth_codes")
            conn.execute("DELETE FROM oauth_refresh_tokens")
            conn.execute("DELETE FROM oauth_revoked_tokens")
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


def _key_bundle() -> tuple[Any, str, list[dict[str, Any]]]:
    import jwt as pyjwt
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    raw = (os.environ.get("JAMBU_MCP_OAUTH_SIGNING_KEY") or "").strip()
    cache_key = raw or "__ephemeral__"
    cached = _KEY_CACHE.get(cache_key)
    if cached is not None:
        return cached
    with _KEY_LOCK:
        cached = _KEY_CACHE.get(cache_key)
        if cached is not None:
            return cached
        if raw:
            private_key = serialization.load_pem_private_key(
                _pem_from_env(raw), password=None,
            )
        else:
            private_key = rsa.generate_private_key(
                public_exponent=65537, key_size=2048,
            )
        public_key = private_key.public_key()
        der = public_key.public_bytes(
            encoding=serialization.Encoding.DER,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        kid = "jambu-" + hashlib.sha256(der).hexdigest()[:16]
        jwk = json.loads(pyjwt.algorithms.RSAAlgorithm.to_jwk(public_key))
        jwk.update({"kid": kid, "alg": "RS256", "use": "sig"})
        bundle = (private_key, kid, [jwk])
        _KEY_CACHE[cache_key] = bundle
        return bundle


def builtin_jwks() -> list[dict[str, Any]]:
    """Public JWK set for the built-in signing key (used by JWKS endpoint)."""
    return _key_bundle()[2]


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
        private_key, kid, _jwks = _key_bundle()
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
# Endpoints
# ---------------------------------------------------------------------------

async def authorize(request: Request) -> Response:
    """Authorization endpoint: GET renders consent; POST approves/denies."""
    try:
        params = await _request_params(request)
    except OAuthServerError as exc:
        return _oauth_error_response(exc.error, exc.description, exc.status_code)

    issuer = _request_issuer(request)
    client_id = params.get("client_id", "").strip()
    redirect_uri = params.get("redirect_uri", "").strip()
    state = params.get("state", "")
    decision = params.get("decision", "").strip().lower()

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

    if decision == "deny" or (
        request.method == "POST" and decision in ("", "deny", "cancel")
    ):
        return _error_redirect("access_denied", "user denied the request")

    auto_approve = (os.environ.get("JAMBU_OAUTH_AUTO_APPROVE") or "").lower()
    approved = decision == "approve" or auto_approve in ("1", "true", "yes")
    if not approved:
        hidden = {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "scope": " ".join(scopes),
            "resource": resource,
            "state": state,
        }
        fields = "".join(
            f'<input type="hidden" name="{html.escape(k)}" '
            f'value="{html.escape(v)}">'
            for k, v in hidden.items()
        )
        client_name = html.escape(client.get("client_name") or client_id)
        page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>Authorize {client_name}</title>
<style>
body {{ font: 14px/1.5 system-ui, sans-serif; max-width: 34rem; margin: 3rem auto; padding: 0 1rem; }}
code {{ background: color-mix(in srgb, currentColor 10%, transparent); padding: 1px 4px; border-radius: 4px; }}
form {{ display: inline-block; margin-right: .75rem; }}
button {{ padding: .5rem 1rem; border-radius: 6px; cursor: pointer; }}
</style></head><body>
<h1>Authorize {client_name}</h1>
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

    code = secrets.token_urlsafe(32)
    now = time.time()
    subject = (os.environ.get("JAMBU_OAUTH_SUBJECT") or "local-user").strip()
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
    return _redirect(redirect_uri, query)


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
