"""
Remote MCP server — Streamable HTTP transport with token auth.

`backend/mcp_server.py` is the stdio server (Claude Desktop / Cursor local
install). This module exposes the same tool surface over **Streamable
HTTP** (the 2026 MCP transport; SSE is deprecated) so remote clients and
hosted agents can connect without installing anything:

- ``POST /mcp/``            — MCP Streamable HTTP endpoint (auth required)
- ``GET  /health``          — liveness (public)
- ``GET  /.well-known/mcp-server-card.json`` — Server Card (public)

Auth is **Bearer token or X-API-Key**: either the static
``JAMBU_MCP_TOKEN`` (dev/single-user) or any active engine API key from
the ``api_keys`` table (``jambu_…``, created via ``POST /api-keys/create``).
Remote MCP servers are scanned for missing auth in the wild — this one
refuses to serve tools without a token.

Not browser-facing: no CORS headers are emitted, and the card advertises
that. Deploy behind HTTPS (reverse proxy) for non-localhost use.

Standalone:

    python -m uvicorn backend.mcp_http:app --host 127.0.0.1 --port 8765

Mounted in the engine at ``/mcp`` (single port, existing middleware stack).
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from typing import Any, Optional

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from backend.mcp_oauth import (
    authenticate_token,
    authorization_server_metadata,
    bearer_challenge,
    canonical_resource_uri,
    issuer_for_base,
    protected_resource_metadata,
    protected_resource_metadata_url,
    supported_scopes,
)
from backend.mcp_oauth_server import authorize as oauth_authorize
from backend.mcp_oauth_server import change_email as oauth_change_email
from backend.mcp_oauth_server import forgot_password as oauth_forgot_password
from backend.mcp_oauth_server import jwks as oauth_jwks
from backend.mcp_oauth_server import logout as oauth_logout
from backend.mcp_oauth_server import oidc_callback as oauth_oidc_callback
from backend.mcp_oauth_server import oidc_start as oauth_oidc_start
from backend.mcp_oauth_server import passkey_page as oauth_passkey_page
from backend.mcp_oauth_server import passkeys_page as oauth_passkeys_page
from backend.mcp_oauth_server import resend_verification as oauth_resend_verification
from backend.mcp_oauth_server import reset_password as oauth_reset_password
from backend.mcp_oauth_server import revoke as oauth_revoke
from backend.mcp_oauth_server import signup as oauth_signup
from backend.mcp_oauth_server import token as oauth_token
from backend.mcp_oauth_server import verify_change_email as oauth_verify_change_email
from backend.mcp_oauth_server import verify_email as oauth_verify_email
from backend.mcp_oauth_server import webauthn_credential_delete as oauth_webauthn_credential_delete
from backend.mcp_oauth_server import webauthn_credentials as oauth_webauthn_credentials
from backend.mcp_oauth_server import webauthn_login_begin as oauth_webauthn_login_begin
from backend.mcp_oauth_server import webauthn_login_finish as oauth_webauthn_login_finish
from backend.mcp_oauth_server import webauthn_register_begin as oauth_webauthn_register_begin
from backend.mcp_oauth_server import webauthn_register_finish as oauth_webauthn_register_finish

log = logging.getLogger("jambu.mcp.http")

# Paths served without auth (no data, no tools).
PUBLIC_PATHS = {
    "/health",
    "/.well-known/mcp-server-card.json",
    "/server-card.json",
}

DEFAULT_DESCRIPTION = (
    "Audit web apps, drive a real browser, run mesh compute — 60 MCP tools."
)


# ---------------------------------------------------------------------------
# Tool profile
# ---------------------------------------------------------------------------

def active_profile() -> str:
    """``JAMBU_MCP_PROFILE`` = core (default) | full | curated | developer.

    ``core`` is the 12-tool minimum surface for agents (the safe default).
    ``curated`` drops ``execute_tool`` from the full surface; ``full`` exposes
    all 60 tools for operator workflows that explicitly opt in; ``developer``
    is the 8-tool flow-authoring/execution surface. Unknown values fail
    closed to ``core``.
    """
    profile = (os.environ.get("JAMBU_MCP_PROFILE") or "core").strip().lower()
    if profile in ("full", "curated", "core", "developer"):
        return profile
    return "core"


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

def _static_token() -> str:
    return (os.environ.get("JAMBU_MCP_TOKEN") or "").strip()


def check_token(token: Optional[str]) -> bool:
    """True for the static MCP token, an active API key, or a valid
    audience-bound OAuth JWT access token."""
    return authenticate_token(token) is not None


def _extract_token(scope: dict) -> Optional[str]:
    headers = {
        key.decode("latin-1").lower(): value.decode("latin-1")
        for key, value in scope.get("headers", [])
    }
    auth = headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return headers.get("x-api-key") or None


def _request_base(scope: dict) -> str:
    headers = {
        key.decode("latin-1").lower(): value.decode("latin-1")
        for key, value in scope.get("headers", [])
    }
    env_base = (os.environ.get("JAMBU_MCP_PUBLIC_URL") or "").strip().rstrip("/")
    if env_base:
        return env_base
    host = (headers.get("x-forwarded-host") or headers.get("host") or "").split(",")[0].strip()
    proto = (headers.get("x-forwarded-proto") or scope.get("scheme") or "http").split(",")[0].strip()
    if host:
        return f"{proto}://{host}"
    return "http://127.0.0.1:8001"


def _unauthorized(scope: Optional[dict] = None, *, invalid: bool = False) -> JSONResponse:
    base = _request_base(scope) if scope else None
    challenge = bearer_challenge(
        resource_metadata_url=protected_resource_metadata_url(base),
        scope=" ".join(supported_scopes()),
        error="invalid_token" if invalid else None,
        error_description="Invalid or expired bearer token" if invalid else None,
    )
    return JSONResponse(
        {
            "error": "unauthorized",
            "detail": (
                "Remote MCP requires a token: send 'Authorization: Bearer <key>' "
                "(engine API key from POST /api-keys/create, JAMBU_MCP_TOKEN, "
                "or an OAuth access token)."
            ),
        },
        status_code=401,
        headers={"WWW-Authenticate": challenge},
    )


class McpAuthMiddleware:
    """Raw ASGI auth gate (MCP streams responses — no body buffering)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path", "/")
        if (
            path in PUBLIC_PATHS
            or path.startswith("/.well-known/")
            or path.startswith("/oauth/")
        ):
            return await self.app(scope, receive, send)
        token = _extract_token(scope)
        auth = authenticate_token(
            token, expected_issuer=issuer_for_base(_request_base(scope)),
        )
        if auth is None:
            return await _unauthorized(scope, invalid=bool(token))(scope, receive, send)
        scope["jambu_mcp_auth"] = auth
        # Record provenance: a remote MCP client may request data operations,
        # but it is a data-only surface and can never author an agent
        # instruction. Downstream tool handlers can read this from the scope.
        from backend.core.ingress import Source, authorize_ingress

        client = scope.get("client")
        scope["jambu_ingress"] = authorize_ingress(
            Source.MCP,
            client_host=client[0] if client else None,
            authenticated=True,
        )
        await self.app(scope, receive, send)


# ---------------------------------------------------------------------------
# FastMCP app
# ---------------------------------------------------------------------------

def _configured_mcp():
    """The shared FastMCP instance with the remote transport settings."""
    from backend.mcp_server import mcp

    mcp.settings.streamable_http_path = "/"
    # Stateless requests scale horizontally and need no session store; the
    # 2026 roadmap explicitly targets stateless transport.
    mcp.settings.stateless_http = True
    mcp.settings.json_response = False
    return mcp


def mcp_asgi_app():
    """Authed Streamable-HTTP MCP app (endpoint at ``/``).

    Requests carrying MCP 2026-07-28 metadata/headers/new methods are handled
    by ``McpProtocol2026``; legacy requests fall through to FastMCP's
    Streamable HTTP session manager unchanged.
    """
    from backend.mcp_protocol import McpProtocol2026

    legacy = _configured_mcp().streamable_http_app()
    return McpAuthMiddleware(McpProtocol2026(legacy))


def current_session_manager():
    """The FastMCP session manager, materialized if it doesn't exist yet.

    ``streamable_http_app()`` is what creates the manager lazily; the engine
    lifespan must call this rather than reading the property (which raises
    before the app has been built).
    """
    mcp = _configured_mcp()
    mcp.streamable_http_app()
    return mcp.session_manager


class LazyMcpMount:
    """ASGI mount that always serves the current session manager's app.

    The MCP SDK allows one ``run()`` per session-manager instance and tests
    (or in-process restarts) reset it; a mount holding a stale app would
    otherwise 500 after a reset.
    """

    def __init__(self):
        self._app = None
        self._manager = None

    async def __call__(self, scope, receive, send):
        from backend.mcp_server import mcp

        if self._app is None or self._manager is not mcp._session_manager:
            self._app = mcp_asgi_app()
            self._manager = mcp._session_manager
        await self._app(scope, receive, send)


def reset_session_manager() -> None:
    """Drop the cached session manager so a new ``run()`` is allowed.

    The MCP SDK's ``StreamableHTTPSessionManager`` can only be run once per
    instance. That is fine for a process serving one app, but tests (and
    in-process restarts) create several apps in one process — calling this
    between lifespans makes each one start with a fresh manager.
    """
    from backend.mcp_server import mcp

    mcp._session_manager = None  # noqa: SLF001 — SDK has no public reset
    try:
        from backend.mcp_protocol import reset_protocol_state

        reset_protocol_state()
    except Exception:  # pragma: no cover
        log.debug("MCP protocol state reset failed", exc_info=True)
    try:
        from backend.mcp_oauth_server import reset_oauth_store

        reset_oauth_store()
    except Exception:  # pragma: no cover
        log.debug("OAuth store reset failed", exc_info=True)
    try:
        from backend.mcp_oauth_server import (
            _BOOTSTRAP_CACHE,
            _DB_ACTIVE_CACHE,
            _KEY_CACHE,
            _OIDC_CACHE,
        )

        _BOOTSTRAP_CACHE.clear()
        _KEY_CACHE.clear()
        _DB_ACTIVE_CACHE.clear()
        _OIDC_CACHE.clear()
    except Exception:  # pragma: no cover
        log.debug("OAuth cache clear failed", exc_info=True)


# ---------------------------------------------------------------------------
# Server card + health
# ---------------------------------------------------------------------------

def mcp_public_url() -> str:
    base = (os.environ.get("JAMBU_MCP_PUBLIC_URL") or "").strip().rstrip("/")
    return f"{base}/mcp/" if base else "http://127.0.0.1:8001/mcp/"


def server_card() -> dict:
    """MCP Server Card (the 2026 discovery format) — public, no secrets."""
    from backend import __version__
    from backend.mcp_server import mcp

    try:
        tools = sorted(t.name for t in mcp._tool_manager.list_tools())
    except Exception:
        tools = []
    profile = active_profile()
    from backend.mcp_protocol import server_capabilities

    metadata_url = protected_resource_metadata_url()
    oauth_meta = protected_resource_metadata()
    from backend.mcp_tool_policy import SERVER_INSTRUCTIONS

    return {
        "name": "io.github.pmaero-byte/jambubrowser",
        "title": "Jambubrowser",
        "description": DEFAULT_DESCRIPTION[:100],
        "version": __version__,
        "websiteUrl": "https://github.com/pmaero-byte/jambubrowser",
        "protocolVersion": "2026-07-28",
        "protocolVersions": ["2026-07-28", "2025-11-25"],
        "transports": [
            {"type": "streamable-http", "url": mcp_public_url()},
            {"type": "stdio", "command": "python -m backend.mcp_server"},
        ],
        "authentication": {
            "type": "bearer",
            "header": "Authorization: Bearer <api-key>",
            "alternate": "X-API-Key: <api-key>",
            "key_source": "POST /api-keys/create or JAMBU_MCP_TOKEN",
            "oauth": {
                "protected_resource_metadata": metadata_url,
                "resource": canonical_resource_uri(),
                "authorization_servers": oauth_meta["authorization_servers"],
                "scopes_supported": supported_scopes(),
                "client_id_metadata_document_supported": True,
                "authorization_response_iss_parameter_supported": True,
            },
        },
        "instructions": SERVER_INSTRUCTIONS[:500],
        "capabilities": server_capabilities(),
        "profiles": {
            "active": profile,
            "available": ["full", "curated", "core", "developer"],
            "curated_note": "curated excludes execute_tool (arbitrary execution)",
            "core_note": "core is the 12-tool external-agent surface",
        },
        "tools": {"count": len(tools), "names": tools},
    }


async def health(_request):
    return JSONResponse({"status": "ok", "transport": "streamable-http"})


async def card(_request):
    return JSONResponse(server_card())


async def oauth_protected_resource(request: Request):
    base = f"{request.url.scheme}://{request.url.netloc}"
    return JSONResponse(protected_resource_metadata(base))


async def oauth_authorization_server(request: Request):
    base = f"{request.url.scheme}://{request.url.netloc}"
    return JSONResponse(authorization_server_metadata(base))


@asynccontextmanager
async def _lifespan(_app):
    """Run the MCP session manager for the standalone deployment.

    Starlette does not run lifespans of mounted sub-apps, so the root app
    owns it. (The engine mount does the same thing in its own lifespan.)
    """
    async with _configured_mcp().session_manager.run():
        yield


def build_app() -> Starlette:
    """Standalone root app: card + health + authed MCP at ``/mcp``."""
    return Starlette(
        routes=[
            Route("/health", health),
            Route("/.well-known/mcp-server-card.json", card),
            Route("/server-card.json", card),
            Route("/.well-known/oauth-protected-resource", oauth_protected_resource),
            Route("/.well-known/oauth-protected-resource/mcp", oauth_protected_resource),
            Route("/.well-known/oauth-protected-resource/mcp/", oauth_protected_resource),
            Route("/.well-known/oauth-authorization-server", oauth_authorization_server),
            Route("/.well-known/openid-configuration", oauth_authorization_server),
            Route("/oauth/authorize", oauth_authorize, methods=["GET", "POST"]),
            Route("/oauth/signup", oauth_signup, methods=["GET", "POST"]),
            Route("/oauth/resend", oauth_resend_verification, methods=["GET", "POST"]),
            Route("/oauth/verify", oauth_verify_email, methods=["GET"]),
            Route("/oauth/forgot", oauth_forgot_password, methods=["GET", "POST"]),
            Route("/oauth/reset", oauth_reset_password, methods=["GET", "POST"]),
            Route("/oauth/change-email", oauth_change_email, methods=["GET", "POST"]),
            Route("/oauth/change-email/verify", oauth_verify_change_email, methods=["GET"]),
            Route("/oauth/passkey", oauth_passkey_page, methods=["GET"]),
            Route("/oauth/passkeys", oauth_passkeys_page, methods=["GET"]),
            Route("/oauth/webauthn/register/begin", oauth_webauthn_register_begin, methods=["POST"]),
            Route("/oauth/webauthn/register/finish", oauth_webauthn_register_finish, methods=["POST"]),
            Route("/oauth/webauthn/credentials", oauth_webauthn_credentials, methods=["GET"]),
            Route("/oauth/webauthn/credentials/{credential_id}", oauth_webauthn_credential_delete, methods=["DELETE"]),
            Route("/oauth/webauthn/login/begin", oauth_webauthn_login_begin, methods=["POST"]),
            Route("/oauth/webauthn/login/finish", oauth_webauthn_login_finish, methods=["POST"]),
            Route("/oauth/oidc/start", oauth_oidc_start, methods=["GET", "POST"]),
            Route("/oauth/oidc/callback", oauth_oidc_callback, methods=["GET"]),
            Route("/oauth/token", oauth_token, methods=["POST"]),
            Route("/oauth/revoke", oauth_revoke, methods=["POST"]),
            Route("/oauth/logout", oauth_logout, methods=["POST"]),
            Route("/oauth/jwks.json", oauth_jwks, methods=["GET"]),
            Mount("/mcp", app=mcp_asgi_app()),
        ],
        middleware=[Middleware(McpAuthMiddleware)],
        lifespan=_lifespan,
    )


def card_routes():
    """Routes to include in the engine (FastAPI router)."""
    from fastapi import APIRouter

    router = APIRouter(tags=["mcp-remote"])

    @router.get("/.well-known/mcp-server-card.json")
    async def _card() -> dict[str, Any]:
        return server_card()

    @router.get("/.well-known/oauth-protected-resource")
    async def _oauth_resource(request: Request) -> dict[str, Any]:
        base = f"{request.url.scheme}://{request.url.netloc}"
        return protected_resource_metadata(base)

    @router.get("/.well-known/oauth-protected-resource/mcp")
    @router.get("/.well-known/oauth-protected-resource/mcp/")
    async def _oauth_resource_mcp(request: Request) -> dict[str, Any]:
        base = f"{request.url.scheme}://{request.url.netloc}"
        return protected_resource_metadata(base)

    @router.get("/.well-known/oauth-authorization-server")
    @router.get("/.well-known/openid-configuration")
    async def _oauth_as(request: Request) -> dict[str, Any]:
        base = f"{request.url.scheme}://{request.url.netloc}"
        return authorization_server_metadata(base)

    @router.get("/oauth/authorize")
    async def _oauth_authorize_get(request: Request):
        return await oauth_authorize(request)

    @router.post("/oauth/authorize")
    async def _oauth_authorize_post(request: Request):
        return await oauth_authorize(request)

    @router.get("/oauth/signup")
    async def _oauth_signup_get(request: Request):
        return await oauth_signup(request)

    @router.post("/oauth/signup")
    async def _oauth_signup_post(request: Request):
        return await oauth_signup(request)

    @router.get("/oauth/resend")
    async def _oauth_resend_get(request: Request):
        return await oauth_resend_verification(request)

    @router.post("/oauth/resend")
    async def _oauth_resend_post(request: Request):
        return await oauth_resend_verification(request)

    @router.get("/oauth/verify")
    async def _oauth_verify(request: Request):
        return await oauth_verify_email(request)

    @router.get("/oauth/forgot")
    async def _oauth_forgot_get(request: Request):
        return await oauth_forgot_password(request)

    @router.post("/oauth/forgot")
    async def _oauth_forgot_post(request: Request):
        return await oauth_forgot_password(request)

    @router.get("/oauth/reset")
    async def _oauth_reset_get(request: Request):
        return await oauth_reset_password(request)

    @router.post("/oauth/reset")
    async def _oauth_reset_post(request: Request):
        return await oauth_reset_password(request)

    @router.get("/oauth/change-email")
    async def _oauth_change_email_get(request: Request):
        return await oauth_change_email(request)

    @router.post("/oauth/change-email")
    async def _oauth_change_email_post(request: Request):
        return await oauth_change_email(request)

    @router.get("/oauth/change-email/verify")
    async def _oauth_change_email_verify(request: Request):
        return await oauth_verify_change_email(request)

    @router.get("/oauth/passkey")
    async def _oauth_passkey_page(request: Request):
        return await oauth_passkey_page(request)

    @router.get("/oauth/passkeys")
    async def _oauth_passkeys_page(request: Request):
        return await oauth_passkeys_page(request)

    @router.post("/oauth/webauthn/register/begin")
    async def _oauth_webauthn_register_begin(request: Request):
        return await oauth_webauthn_register_begin(request)

    @router.post("/oauth/webauthn/register/finish")
    async def _oauth_webauthn_register_finish(request: Request):
        return await oauth_webauthn_register_finish(request)

    @router.get("/oauth/webauthn/credentials")
    async def _oauth_webauthn_credentials(request: Request):
        return await oauth_webauthn_credentials(request)

    @router.delete("/oauth/webauthn/credentials/{credential_id}")
    async def _oauth_webauthn_credential_delete(request: Request):
        return await oauth_webauthn_credential_delete(request)

    @router.post("/oauth/webauthn/login/begin")
    async def _oauth_webauthn_login_begin(request: Request):
        return await oauth_webauthn_login_begin(request)

    @router.post("/oauth/webauthn/login/finish")
    async def _oauth_webauthn_login_finish(request: Request):
        return await oauth_webauthn_login_finish(request)

    @router.post("/oauth/token")
    async def _oauth_token(request: Request):
        return await oauth_token(request)

    @router.post("/oauth/revoke")
    async def _oauth_revoke(request: Request):
        return await oauth_revoke(request)

    @router.post("/oauth/logout")
    async def _oauth_logout(request: Request):
        return await oauth_logout(request)

    @router.get("/oauth/jwks.json")
    async def _oauth_jwks(request: Request):
        return await oauth_jwks(request)

    @router.get("/oauth/oidc/start")
    async def _oauth_oidc_start(request: Request):
        return await oauth_oidc_start(request)

    @router.post("/oauth/oidc/start")
    async def _oauth_oidc_start_post(request: Request):
        return await oauth_oidc_start(request)

    @router.get("/oauth/oidc/callback")
    async def _oauth_oidc_callback(request: Request):
        return await oauth_oidc_callback(request)

    return router


# Note: the standalone `app` is built lazily on import so tests that patch
# env (token/profile) before importing get the right configuration.
app = build_app()
