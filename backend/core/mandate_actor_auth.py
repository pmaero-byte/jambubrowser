"""Signed actor tokens for mandate RBAC (replaces trusted plain header).

Default mode is ``signed``: ``JAMBU_MANDATE_ACTOR_AUTH=signed`` requires an
HMAC-SHA256 signed actor token (``X-Jambu-Actor-Token`` header or
``actor_token`` body field) issued by the admin-key-protected
``POST /browser/mandates/actor-tokens`` endpoint (or
``issue_actor_token``). The token payload binds the actor email (``sub``),
audience ``jambu-mandate-actor``, issued-at and expiry.

``JAMBU_MANDATE_ACTOR_AUTH=asserted`` is the explicit trusted-local opt-out:
the plain ``X-Jambu-Actor`` / ``actor`` email is accepted. Unknown mode values
fail closed to ``signed``. HMAC secret comes from
``JAMBU_MANDATE_ACTOR_SECRET`` or ``JAMBU_MANDATE_ACTOR_SECRET_FILE``.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from typing import Any, Optional

TOKEN_VERSION = "v1"
AUDIENCE = "jambu-mandate-actor"
DEFAULT_ACTOR_TTL = 900
MAX_ACTOR_TTL = 86400


class ActorAuthError(RuntimeError):
    """Actor token missing, malformed, expired, tampered or unavailable."""

    def __init__(self, reason: str, message: str):
        self.reason = reason
        self.message = message
        super().__init__(message)


def actor_auth_mode() -> str:
    """Resolve actor auth mode: ``signed`` (default) or ``asserted``."""
    raw = (os.environ.get("JAMBU_MANDATE_ACTOR_AUTH") or "").strip().lower()
    if raw in ("signed", "asserted"):
        return raw
    return "signed"


def normalize_actor_email(raw: Any) -> str:
    text = str(raw or "").strip().lower()
    if not text or len(text) > 120 or any(ch.isspace() for ch in text):
        raise ActorAuthError(
            "mandate_actor_invalid", f"invalid actor email: {raw!r}",
        )
    return text


def actor_secret() -> str:
    """Return the actor-token HMAC secret or raise fail-closed error."""
    raw = (os.environ.get("JAMBU_MANDATE_ACTOR_SECRET") or "").strip()
    if raw:
        return raw
    path = (os.environ.get("JAMBU_MANDATE_ACTOR_SECRET_FILE") or "").strip()
    if not path:
        raise ActorAuthError(
            "mandate_actor_unavailable",
            "JAMBU_MANDATE_ACTOR_SECRET (or _FILE) is required in signed "
            "actor-auth mode; set JAMBU_MANDATE_ACTOR_AUTH=asserted only for "
            "trusted local use",
        )
    try:
        with open(path, "r", encoding="utf-8") as handle:
            secret = handle.read().strip()
    except OSError as exc:
        raise ActorAuthError(
            "mandate_actor_unavailable",
            f"cannot read JAMBU_MANDATE_ACTOR_SECRET_FILE: {exc}",
        ) from exc
    if not secret:
        raise ActorAuthError(
            "mandate_actor_unavailable",
            "JAMBU_MANDATE_ACTOR_SECRET_FILE is empty",
        )
    return secret


def actor_ttl_seconds(requested: Any = None) -> int:
    """Resolve/clamp actor token TTL (seconds)."""
    raw = requested if requested is not None else os.environ.get(
        "JAMBU_MANDATE_ACTOR_TTL"
    )
    try:
        ttl = int(raw) if raw not in (None, "") else DEFAULT_ACTOR_TTL
    except (TypeError, ValueError):
        ttl = DEFAULT_ACTOR_TTL
    return max(1, min(ttl, MAX_ACTOR_TTL))


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _canonical_json(payload: dict[str, Any]) -> bytes:
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode("utf-8")


def _sign(secret: str, signing_input: str) -> str:
    return hmac.new(
        secret.encode("utf-8"), signing_input.encode("utf-8"), hashlib.sha256,
    ).hexdigest()


def issue_actor_token(
    secret: str, email: str, *, ttl_seconds: Any = None,
    now: Optional[float] = None,
) -> dict[str, Any]:
    """Mint a signed actor token bound to *email* and return metadata."""
    if not secret:
        raise ActorAuthError("mandate_actor_unavailable", "actor token secret is empty")
    actor = normalize_actor_email(email)
    ttl = actor_ttl_seconds(ttl_seconds)
    stamp = int(time.time() if now is None else float(now))
    payload = {
        "aud": AUDIENCE,
        "sub": actor,
        "iat": stamp,
        "exp": stamp + ttl,
    }
    body = f"{TOKEN_VERSION}.{_b64encode(_canonical_json(payload))}"
    signature = _sign(secret, body)
    return {
        "token": f"{body}.{signature}",
        "email": actor,
        "sub": actor,
        "audience": AUDIENCE,
        "issued_at": stamp,
        "expires_at": stamp + ttl,
        "ttl_seconds": ttl,
        "mode": "signed",
        "header": "X-Jambu-Actor-Token",
    }


def verify_actor_token(
    token: str, secret: Optional[str] = None, *,
    now: Optional[float] = None,
) -> dict[str, Any]:
    """Verify a signed actor token and return its payload."""
    raw = str(token or "").strip()
    if not raw:
        raise ActorAuthError(
            "mandate_actor_token_required", "an actor token is required",
        )
    key = secret if secret is not None else actor_secret()
    if not key:
        raise ActorAuthError("mandate_actor_unavailable", "actor token secret is empty")
    parts = raw.split(".")
    if len(parts) != 3 or parts[0] != TOKEN_VERSION:
        raise ActorAuthError(
            "mandate_actor_token_invalid", "malformed actor token",
        )
    signing_input = f"{parts[0]}.{parts[1]}"
    expected = _sign(key, signing_input)
    if not hmac.compare_digest(parts[2], expected):
        raise ActorAuthError(
            "mandate_actor_token_invalid", "actor token signature is invalid",
        )
    try:
        payload = json.loads(_b64decode(parts[1]).decode("utf-8"))
    except Exception as exc:  # malformed base64/json
        raise ActorAuthError(
            "mandate_actor_token_invalid", "actor token payload is malformed",
        ) from exc
    if not isinstance(payload, dict):
        raise ActorAuthError(
            "mandate_actor_token_invalid", "actor token payload is not an object",
        )
    if payload.get("aud") != AUDIENCE:
        raise ActorAuthError(
            "mandate_actor_token_invalid", "actor token audience mismatch",
        )
    try:
        actor = normalize_actor_email(payload.get("sub"))
    except ActorAuthError as exc:
        raise ActorAuthError(
            "mandate_actor_token_invalid", "actor token subject is invalid",
        ) from exc
    try:
        exp = float(payload.get("exp") or 0)
        iat = float(payload.get("iat") or 0)
    except (TypeError, ValueError) as exc:
        raise ActorAuthError(
            "mandate_actor_token_invalid", "actor token timestamps are invalid",
        ) from exc
    stamp = time.time() if now is None else float(now)
    if exp <= stamp:
        raise ActorAuthError(
            "mandate_actor_token_expired", "actor token has expired",
        )
    if iat > stamp + 60:
        raise ActorAuthError(
            "mandate_actor_token_invalid", "actor token issued-at is in the future",
        )
    return {**payload, "sub": actor}


def resolve_actor(
    *, actor: Optional[str] = None, actor_token: Optional[str] = None,
    mode: Optional[str] = None, now: Optional[float] = None,
) -> Optional[str]:
    """Resolve the authenticated actor email for the active auth mode."""
    resolved_mode = mode or actor_auth_mode()
    if resolved_mode == "asserted":
        return str(actor or "").strip().lower() or None
    token = str(actor_token or "").strip()
    if not token:
        raise ActorAuthError(
            "mandate_actor_token_required",
            "a signed actor token (X-Jambu-Actor-Token / actor_token) is "
            "required in signed actor-auth mode",
        )
    payload = verify_actor_token(token, actor_secret(), now=now)
    return str(payload["sub"]).lower()


def actor_auth_status() -> dict[str, Any]:
    """Non-secret actor-auth status for UI/operator discovery."""
    mode = actor_auth_mode()
    configured = True
    error = None
    try:
        actor_secret()
    except ActorAuthError as exc:
        configured = False
        error = exc.message
    return {
        "mode": mode,
        "secret_configured": configured,
        "error": error,
        "default_ttl_seconds": DEFAULT_ACTOR_TTL,
        "max_ttl_seconds": MAX_ACTOR_TTL,
        "header": "X-Jambu-Actor-Token",
        "asserted_header": "X-Jambu-Actor",
        "audience": AUDIENCE,
    }
