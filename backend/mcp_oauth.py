"""OAuth 2.1 resource-server binding for the remote MCP endpoint.

Implements the pieces of the MCP 2026-07-28 authorization profile that a
resource server owns:

* RFC 9728 OAuth 2.0 Protected Resource Metadata (``protected_resource_metadata``)
  served at ``/.well-known/oauth-protected-resource`` (and the path-insertion
  variant ``/.well-known/oauth-protected-resource/mcp``).
* RFC 8414 / OIDC authorization server metadata, advertising PKCE (S256),
  RFC 9207 issuer identification in authorization responses, and Client ID
  Metadata Document (CIMD) support.
* RFC 8707 Resource Indicators: a signed JWT access token must carry an
  ``aud`` matching this server's canonical resource URI. Opaque static tokens
  and engine API keys keep working unchanged (they predate OAuth and are
  unrestricted).
* RFC 9207 ``iss`` validation for authorization responses
  (``validate_authorization_response``).
* Scope-based step-up: JWTs with limited scopes get ``403 insufficient_scope``
  with a ``WWW-Authenticate`` challenge naming the missing scope, so a client
  can re-authorize with the union of its existing and challenged scopes.

Environment:
  JAMBU_MCP_PUBLIC_URL   base URL of the deployment (e.g. https://mcp.example.com)
  JAMBU_MCP_RESOURCE_URI canonical MCP resource URI (default <base>/mcp)
  JAMBU_MCP_ISSUER       authorization server issuer identifier
  JAMBU_MCP_OAUTH_SECRET HMAC secret for HS256 JWT access tokens
  JAMBU_MCP_OAUTH_JWKS   inline JWKS JSON for RS/PS/ES/EdDSA access tokens
  JAMBU_MCP_OAUTH_JWKS_FILE  path to a JWKS JSON document
  JAMBU_MCP_OAUTH_JWKS_URI   remote JWKS URL (cached for 5 minutes)
  JAMBU_MCP_SCOPES       comma-separated scopes_supported override
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import time
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

log = logging.getLogger("jambu.mcp.oauth")

DEFAULT_BASE_URL = "http://127.0.0.1:8001"
DEFAULT_SCOPES = ("mcp:read", "mcp:tools", "mcp:execute")
READ_SCOPE = "mcp:read"
TOOLS_SCOPE = "mcp:tools"
EXECUTE_SCOPE = "mcp:execute"

READ_METHODS = {
    "server/discover",
    "tools/list",
    "resources/list",
    "resources/templates/list",
    "resources/read",
    "prompts/list",
    "prompts/get",
    "subscriptions/listen",
}
TOOL_METHODS = {
    "tools/call",
    "tasks/get",
    "tasks/update",
    "tasks/cancel",
}


class OAuthError(ValueError):
    """Invalid OAuth token, resource indicator or authorization response."""


@dataclass(frozen=True)
class AuthContext:
    """Who authenticated and with what authority.

    ``scopes is None`` means unrestricted (static token / engine API key).
    """

    principal: str
    token_kind: str
    scopes: Optional[frozenset[str]] = None
    claims: dict[str, Any] = field(default_factory=dict)

    def has_scope(self, scope: str) -> bool:
        return self.scopes is None or scope in self.scopes

    def has_scopes(self, required: set[str]) -> bool:
        return self.scopes is None or required <= self.scopes


# ---------------------------------------------------------------------------
# Endpoint / metadata helpers
# ---------------------------------------------------------------------------

def public_base_url() -> str:
    base = (os.environ.get("JAMBU_MCP_PUBLIC_URL") or "").strip().rstrip("/")
    return base or DEFAULT_BASE_URL


def public_mcp_url() -> str:
    return f"{public_base_url()}/mcp/"


def canonical_resource_uri() -> str:
    override = (os.environ.get("JAMBU_MCP_RESOURCE_URI") or "").strip()
    if override:
        return override.rstrip("/")
    return f"{public_base_url()}/mcp"


def accepted_resource_uris() -> set[str]:
    canonical = canonical_resource_uri()
    return {canonical, canonical + "/"}


def issuer_for_base(request_base: Optional[str] = None) -> str:
    """Issuer identifier for a request origin (env override wins)."""
    explicit = (
        os.environ.get("JAMBU_MCP_ISSUER")
        or os.environ.get("JAMBU_MCP_AUTH_SERVER")
        or ""
    ).strip().rstrip("/")
    if explicit:
        return explicit
    base = (
        (os.environ.get("JAMBU_MCP_PUBLIC_URL") or "").strip().rstrip("/")
        or (request_base or "").strip().rstrip("/")
        or DEFAULT_BASE_URL
    )
    parsed = base.split("://", 1)
    if len(parsed) == 2:
        host = parsed[1].split("/", 1)[0]
        return f"{parsed[0]}://{host}/oauth"
    return f"{DEFAULT_BASE_URL}/oauth"


def issuer() -> str:
    return issuer_for_base(None)


def protected_resource_metadata_url(request_base: Optional[str] = None) -> str:
    """Canonical URL of this server's RFC 9728 metadata document."""
    env_base = (os.environ.get("JAMBU_MCP_PUBLIC_URL") or "").strip().rstrip("/")
    base = env_base or (request_base or "").strip().rstrip("/") or DEFAULT_BASE_URL
    return f"{base}/.well-known/oauth-protected-resource"


def supported_scopes() -> list[str]:
    raw = (os.environ.get("JAMBU_MCP_SCOPES") or "").strip()
    if raw:
        return [s.strip() for s in raw.split(",") if s.strip()]
    return list(DEFAULT_SCOPES)


def protected_resource_metadata(request_base: Optional[str] = None) -> dict[str, Any]:
    """RFC 9728 protected resource metadata (public, no secrets)."""
    env_base = (os.environ.get("JAMBU_MCP_PUBLIC_URL") or "").strip().rstrip("/")
    base = env_base or (request_base or "").strip().rstrip("/") or DEFAULT_BASE_URL
    resource = (os.environ.get("JAMBU_MCP_RESOURCE_URI") or "").strip().rstrip("/")
    if not resource:
        resource = f"{base}/mcp"
    as_issuer = issuer_for_base(base)
    return {
        "resource": resource,
        "authorization_servers": [as_issuer],
        "scopes_supported": supported_scopes(),
        "bearer_methods_supported": ["header"],
        "resource_name": "Jambubrowser MCP",
        "resource_documentation": "https://github.com/pmaero-byte/jambubrowser",
    }


def authorization_server_metadata(request_base: Optional[str] = None) -> dict[str, Any]:
    """RFC 8414 metadata for the built-in/companion authorization server.

    Standalone/local deployments serve the built-in OAuth 2.1 authorization
    server endpoints under ``/oauth/*``; point JAMBU_MCP_ISSUER at an external
    authorization server to delegate instead. Advertises PKCE S256, RFC 9207
    ``iss``, CIMD, refresh tokens, client credentials and JWKS.
    """
    as_issuer = issuer_for_base(request_base)
    jwks_uri = (
        (os.environ.get("JAMBU_MCP_OAUTH_JWKS_URI") or "").strip()
        or f"{as_issuer}/jwks.json"
    )
    return {
        "issuer": as_issuer,
        "authorization_endpoint": f"{as_issuer}/authorize",
        "token_endpoint": f"{as_issuer}/token",
        "revocation_endpoint": f"{as_issuer}/revoke",
        "jwks_uri": jwks_uri,
        "response_types_supported": ["code"],
        "response_modes_supported": ["query"],
        "grant_types_supported": [
            "authorization_code", "refresh_token", "client_credentials",
        ],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": [
            "none", "client_secret_basic", "client_secret_post",
        ],
        "revocation_endpoint_auth_methods_supported": [
            "none", "client_secret_basic", "client_secret_post",
        ],
        "scopes_supported": supported_scopes(),
        "authorization_response_iss_parameter_supported": True,
        "client_id_metadata_document_supported": True,
    }


def request_base_url(scope: Mapping[str, Any]) -> str:
    """Best-effort scheme://host[:port] for constructing discovery URLs."""
    headers = {}
    for key, value in scope.get("headers", []):
        headers[key.decode("latin-1").lower()] = value.decode("latin-1")
    host = headers.get("x-forwarded-host") or headers.get("host") or ""
    proto = headers.get("x-forwarded-proto") or "http"
    if host:
        return f"{proto.split(',')[0].strip()}://{host.split(',')[0].strip()}"
    env = (os.environ.get("JAMBU_MCP_PUBLIC_URL") or "").strip().rstrip("/")
    return env or DEFAULT_BASE_URL


def bearer_challenge(
    *,
    resource_metadata_url: Optional[str] = None,
    scope: Optional[str] = None,
    error: Optional[str] = None,
    error_description: Optional[str] = None,
    realm: str = "jambubrowser-mcp",
) -> str:
    parts = [f'realm="{realm}"']
    if error:
        parts.append(f'error="{error}"')
    if error_description:
        safe = error_description.replace('"', "'")[:160]
        parts.append(f'error_description="{safe}"')
    if resource_metadata_url:
        parts.append(f'resource_metadata="{resource_metadata_url}"')
    if scope:
        parts.append(f'scope="{scope}"')
    return "Bearer " + ", ".join(parts)


# ---------------------------------------------------------------------------
# RFC 8707 resource indicators
# ---------------------------------------------------------------------------

def validate_resource_indicator(
    resource: str, expected: Optional[str] = None,
) -> tuple[bool, str]:
    """Validate an RFC 8707 ``resource`` parameter value.

    Must be an absolute URI with a scheme and no fragment. Scheme/host case
    may differ (RFC 8707 guidance); path comparison is exact, with trailing
    slash tolerated only as the canonical variant.
    """
    if not isinstance(resource, str) or not resource.strip():
        return False, "resource must be a non-empty URI"
    resource = resource.strip()
    if "#" in resource:
        return False, "resource must not contain a fragment"
    if "://" not in resource:
        return False, "resource must be an absolute URI with a scheme"
    scheme, rest = resource.split("://", 1)
    if not scheme or not rest or rest.startswith("/"):
        return False, "resource must include a host"
    host = rest.split("/", 1)[0]
    if not host:
        return False, "resource must include a host"
    if not any(ch.isalpha() for ch in scheme):
        return False, "resource scheme must be alphabetic"
    if expected is not None:
        target = expected.strip().rstrip("/")
        candidate = resource.rstrip("/")
        c_scheme, c_rest = candidate.split("://", 1)
        t_scheme, t_rest = target.split("://", 1)
        c_host, _, c_path = c_rest.partition("/")
        t_host, _, t_path = t_rest.partition("/")
        if c_scheme.lower() != t_scheme.lower() or c_host.lower() != t_host.lower():
            return False, "resource does not match this server's canonical URI"
        if c_path.rstrip("/") != t_path.rstrip("/"):
            return False, "resource does not match this server's canonical URI"
    return True, "ok"


# ---------------------------------------------------------------------------
# JWT access tokens (HS256) + opaque credentials
# ---------------------------------------------------------------------------

def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    pad = "=" * (-len(segment) % 4)
    try:
        return base64.urlsafe_b64decode(segment + pad)
    except Exception as exc:  # noqa: BLE001 - malformed token segment
        raise OAuthError("invalid base64 in token") from exc


def _oauth_secret() -> str:
    return (os.environ.get("JAMBU_MCP_OAUTH_SECRET") or "").strip()


def looks_like_jwt(token: str) -> bool:
    return token.count(".") == 2


def mint_jwt_hs256(payload: dict[str, Any], secret: Optional[str] = None) -> str:
    """Sign a compact HS256 JWT. Used by tests and local tooling."""
    key = (secret if secret is not None else _oauth_secret()).encode("utf-8")
    if not key:
        raise OAuthError("JAMBU_MCP_OAUTH_SECRET is not configured")
    header = {"alg": "HS256", "typ": "JWT"}
    h = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{h}.{p}".encode("ascii")
    sig = hmac.new(key, signing_input, hashlib.sha256).digest()
    return f"{h}.{p}.{_b64url_encode(sig)}"


def parse_scopes(value: Any) -> frozenset[str]:
    if value is None:
        return frozenset()
    if isinstance(value, str):
        return frozenset(part for part in value.split() if part)
    if isinstance(value, (list, tuple, set)):
        return frozenset(str(part) for part in value if str(part).strip())
    return frozenset()


_JWKS_URI_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
JWKS_CACHE_TTL_SECONDS = 300.0
ASYMMETRIC_ALGS = {
    "RS256", "RS384", "RS512",
    "PS256", "PS384", "PS512",
    "ES256", "ES384", "ES512",
    "EdDSA",
}


def _parse_jwks(raw: str | dict[str, Any]) -> list[dict[str, Any]]:
    data = raw
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise OAuthError("invalid JWKS JSON") from exc
    if isinstance(data, dict):
        keys = data.get("keys")
    elif isinstance(data, list):
        keys = data
    else:
        keys = None
    if not isinstance(keys, list):
        raise OAuthError("JWKS must contain a keys array")
    return [key for key in keys if isinstance(key, dict)]


def _load_jwks() -> list[dict[str, Any]]:
    inline = (os.environ.get("JAMBU_MCP_OAUTH_JWKS") or "").strip()
    if inline:
        return _parse_jwks(inline)
    path = (os.environ.get("JAMBU_MCP_OAUTH_JWKS_FILE") or "").strip()
    if path:
        try:
            with open(path, "r", encoding="utf-8") as handle:
                return _parse_jwks(handle.read())
        except OSError as exc:
            raise OAuthError(f"cannot read JWKS file: {exc}") from exc
    uri = (os.environ.get("JAMBU_MCP_OAUTH_JWKS_URI") or "").strip()
    if uri:
        now = time.time()
        cached = _JWKS_URI_CACHE.get(uri)
        if cached and now - cached[0] < JWKS_CACHE_TTL_SECONDS:
            return cached[1]
        try:
            with urllib.request.urlopen(uri, timeout=5.0) as resp:
                raw = resp.read().decode("utf-8")
        except Exception as exc:  # noqa: BLE001
            if cached:
                return cached[1]
            raise OAuthError(f"cannot fetch JWKS URI: {exc}") from exc
        keys = _parse_jwks(raw)
        _JWKS_URI_CACHE[uri] = (now, keys)
        return keys
    # No external JWKS configured: validate tokens minted by the built-in
    # authorization server using its in-process signing key.
    try:
        from backend.mcp_oauth_server import builtin_jwks

        return builtin_jwks()
    except Exception:  # noqa: BLE001 - optional module/key unavailable
        log.debug("built-in JWKS fallback unavailable", exc_info=True)
    raise OAuthError("OAuth JWKS is not configured for asymmetric tokens")


def _select_jwk(
    header: Mapping[str, Any], alg: str, jwks: list[dict[str, Any]],
) -> dict[str, Any]:
    if alg.startswith(("RS", "PS")):
        expected_kty = "RSA"
    elif alg.startswith("ES"):
        expected_kty = "EC"
    elif alg == "EdDSA":
        expected_kty = "OKP"
    else:
        raise OAuthError(f"unsupported JWT alg: {alg}")
    candidates = []
    for key in jwks:
        if key.get("use") not in (None, "sig"):
            continue
        if key.get("kty") != expected_kty:
            continue
        key_alg = key.get("alg")
        if key_alg is not None and key_alg != alg:
            continue
        candidates.append(key)
    kid = header.get("kid")
    if kid is not None:
        candidates = [key for key in candidates if key.get("kid") == kid]
    if not candidates:
        raise OAuthError("no matching JWK for token")
    if len(candidates) > 1:
        exact = [key for key in candidates if key.get("alg") == alg]
        if len(exact) == 1:
            return exact[0]
        raise OAuthError("ambiguous JWK selection (missing kid)")
    return candidates[0]


def _verify_jwt_bytes(token: str) -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        header_b64, payload_b64, _sig_b64 = token.split(".")
    except ValueError as exc:
        raise OAuthError("malformed JWT") from exc
    try:
        header = json.loads(_b64url_decode(header_b64))
        claims = json.loads(_b64url_decode(payload_b64))
    except (ValueError, json.JSONDecodeError) as exc:
        raise OAuthError("malformed JWT payload") from exc
    if not isinstance(header, dict):
        raise OAuthError("malformed JWT header")
    if not isinstance(claims, dict):
        raise OAuthError("malformed JWT claims")
    alg = header.get("alg")
    if not isinstance(alg, str) or alg == "none":
        raise OAuthError("unsupported JWT alg (unsigned tokens rejected)")

    if alg == "HS256":
        secret = _oauth_secret()
        if not secret:
            raise OAuthError("OAuth JWT validation is not configured")
        try:
            sig_b64 = token.split(".")[2]
            expected_sig = hmac.new(
                secret.encode("utf-8"),
                f"{header_b64}.{payload_b64}".encode("ascii"),
                hashlib.sha256,
            ).digest()
            actual_sig = _b64url_decode(sig_b64)
        except OAuthError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise OAuthError("malformed JWT signature") from exc
        if not hmac.compare_digest(expected_sig, actual_sig):
            raise OAuthError("invalid token signature")
        return header, claims

    if alg not in ASYMMETRIC_ALGS:
        raise OAuthError(f"unsupported JWT alg: {alg}")
    try:
        import jwt as pyjwt
    except ImportError as exc:  # pragma: no cover - dependency check
        raise OAuthError("PyJWT is required for asymmetric OAuth tokens") from exc
    jwk = _select_jwk(header, alg, _load_jwks())
    try:
        key = pyjwt.PyJWK(jwk, algorithm=alg).key
        verified = pyjwt.decode(
            token, key, algorithms=[alg],
            options={
                "verify_signature": True,
                "verify_exp": False,
                "verify_nbf": False,
                "verify_aud": False,
                "verify_iss": False,
                "require": [],
            },
        )
    except Exception as exc:  # noqa: BLE001
        raise OAuthError("invalid token signature") from exc
    if not isinstance(verified, dict):
        raise OAuthError("malformed JWT claims")
    return header, verified


def validate_jwt_access_token(
    token: str, *, now: Optional[float] = None,
    expected_resource: Optional[str] = None,
    expected_issuer: Optional[str] = None,
) -> dict[str, Any]:
    """Verify a signed JWT (HS256 or JWKS-backed asymmetric) and enforce
    RFC 8707 audience binding."""
    _header, claims = _verify_jwt_bytes(token)
    now_ts = time.time() if now is None else now
    exp = claims.get("exp")
    if exp is not None:
        try:
            if float(exp) <= now_ts:
                raise OAuthError("token expired")
        except (TypeError, ValueError) as exc:
            raise OAuthError("invalid exp claim") from exc
    nbf = claims.get("nbf")
    if nbf is not None:
        try:
            if float(nbf) > now_ts:
                raise OAuthError("token not yet valid")
        except (TypeError, ValueError) as exc:
            raise OAuthError("invalid nbf claim") from exc

    aud = claims.get("aud")
    audiences = [aud] if isinstance(aud, str) else list(aud) if isinstance(aud, (list, tuple)) else []
    accepted = (
        {expected_resource.rstrip("/"), expected_resource.rstrip("/") + "/"}
        if expected_resource else accepted_resource_uris()
    )
    if not audiences or not any(str(a) in accepted for a in audiences):
        raise OAuthError("token audience does not match this MCP resource (RFC 8707)")

    iss = claims.get("iss")
    if iss is not None:
        target_issuer = expected_issuer if expected_issuer is not None else issuer()
        if str(iss) != target_issuer:
            raise OAuthError("token issuer does not match expected authorization server")
    jti = claims.get("jti")
    if isinstance(jti, str) and jti:
        try:
            from backend.mcp_oauth_server import is_token_revoked

            if is_token_revoked(jti):
                raise OAuthError("token revoked")
        except OAuthError:
            raise
        except Exception:  # noqa: BLE001 - revocation store unavailable
            log.debug("OAuth revocation lookup unavailable", exc_info=True)
    return claims


def validate_authorization_response(
    params: Mapping[str, Any], *, expected_issuer: str,
    iss_parameter_supported: bool = True,
) -> dict[str, Any]:
    """Apply RFC 9207 §2.4 validation to an authorization response.

    Compares ``iss`` by exact string (no case folding, default-port elision,
    trailing-slash removal or percent-decoding normalization). If the AS
    advertises ``authorization_response_iss_parameter_supported``, a missing
    ``iss`` is rejected. A present ``iss`` is always checked.
    """
    response = dict(params)
    iss = response.get("iss")
    if iss is None:
        if iss_parameter_supported:
            raise OAuthError("authorization response is missing iss (RFC 9207)")
        return response
    if not isinstance(iss, str) or iss != expected_issuer:
        raise OAuthError("authorization response iss mismatch (RFC 9207)")
    return response


# ---------------------------------------------------------------------------
# Token authentication
# ---------------------------------------------------------------------------

def authenticate_token(
    token: Optional[str], *, expected_issuer: Optional[str] = None,
) -> Optional[AuthContext]:
    """Authenticate a bearer credential.

    Order: static ``JAMBU_MCP_TOKEN``; JWT access token (HS256 or JWKS-backed
    asymmetric); engine API key. Returns ``None`` for invalid credentials.
    """
    if not token:
        return None
    static = (os.environ.get("JAMBU_MCP_TOKEN") or "").strip()
    if static and hmac.compare_digest(token, static):
        return AuthContext(principal="static-token", token_kind="static", scopes=None)
    if looks_like_jwt(token):
        try:
            claims = validate_jwt_access_token(
                token, expected_issuer=expected_issuer,
            )
        except OAuthError:
            return None
        subject = str(claims.get("sub") or "oauth-client")
        scopes = parse_scopes(claims.get("scope", claims.get("scp")))
        return AuthContext(
            principal=subject, token_kind="oauth", scopes=scopes, claims=claims,
        )
    try:
        from backend.core.api_keys import validate_api_key

        key = validate_api_key(token)
        if key is None:
            return None
        return AuthContext(
            principal=f"api-key:{key.id}", token_kind="api_key", scopes=None,
        )
    except Exception:  # noqa: BLE001 - DB unavailable -> invalid credential
        return None


def required_scopes_for(method: str, params: Mapping[str, Any]) -> set[str]:
    """Scopes required for a 2026-07-28 JSON-RPC request."""
    if method in READ_METHODS:
        return {READ_SCOPE}
    if method in TOOL_METHODS:
        required = {TOOLS_SCOPE}
        if method == "tools/call" and str(params.get("name") or "") == "execute_tool":
            required.add(EXECUTE_SCOPE)
        return required
    return set()
