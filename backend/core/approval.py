"""Signed, one-time operator approval tokens for browser actions.

The boolean ``approve=true`` flag is convenient for local development but a
model that can call the engine can also set it. When an operator enables
``JAMBU_BROWSER_REQUIRE_SIGNED_APPROVALS=1``, risky actions need a token
issued out-of-band by the admin-protected approval endpoint instead.

A token is ``v1.<base64url(payload)>.<hex-hmac-sha256>``. The payload binds:

* the browser session id (``sid``);
* the canonical SHA-256 digest of the exact operation (``op``), including
  current page URL for direct actions or the full step for flow tokens;
* issued-at/expiry seconds (short-lived, bounded);
* a random one-time ``jti`` consumed by the session.

The HMAC secret comes from ``JAMBU_BROWSER_APPROVAL_SECRET`` or
``JAMBU_BROWSER_APPROVAL_SECRET_FILE`` (never returned in errors/status).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Any, Optional

DEFAULT_APPROVAL_TTL = 300
MAX_APPROVAL_TTL = 3600
TOKEN_VERSION = "v1"


class ApprovalError(RuntimeError):
    """A token was malformed, tampered, expired, mismatched or unavailable."""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


def _truthy(raw: Optional[str]) -> bool:
    return (raw or "").strip().lower() in ("1", "true", "yes", "on")


def approval_mode() -> str:
    """Resolve the browser approval boundary: ``signed`` (default) or ``boolean``.

    ``signed`` requires admin-issued one-time tokens and ignores model-supplied
    ``approve=true``. ``boolean`` is the trusted local-dev opt-out (or legacy
    ``JAMBU_BROWSER_REQUIRE_SIGNED_APPROVALS=0``). Unknown values fail closed
    to ``signed``.
    """
    mode = (os.environ.get("JAMBU_BROWSER_APPROVAL_MODE") or "").strip().lower()
    if mode in ("signed", "boolean"):
        return mode
    legacy = (os.environ.get("JAMBU_BROWSER_REQUIRE_SIGNED_APPROVALS") or "").strip().lower()
    if legacy:
        return "signed" if legacy in ("1", "true", "yes", "on") else "boolean"
    return "signed"


def signed_approvals_required() -> bool:
    """Whether operator tokens are mandatory instead of ``approve=true``."""
    return approval_mode() == "signed"


def approval_secret() -> Optional[str]:
    """Return the approval HMAC secret from env/file, or None if unset."""
    raw = (os.environ.get("JAMBU_BROWSER_APPROVAL_SECRET") or "").strip()
    if raw:
        return raw
    path = (os.environ.get("JAMBU_BROWSER_APPROVAL_SECRET_FILE") or "").strip()
    if not path:
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            secret = handle.read().strip()
    except OSError as exc:
        raise ApprovalError(
            "approval_unavailable",
            f"cannot read JAMBU_BROWSER_APPROVAL_SECRET_FILE: {exc}",
        ) from exc
    if not secret:
        raise ApprovalError(
            "approval_unavailable",
            "JAMBU_BROWSER_APPROVAL_SECRET_FILE is empty",
        )
    return secret


def approval_ttl_seconds(requested: Any = None) -> int:
    """Resolve/clamp the token lifetime from an argument or env."""
    raw = requested if requested is not None else os.environ.get(
        "JAMBU_BROWSER_APPROVAL_TTL"
    )
    try:
        ttl = int(raw) if raw not in (None, "") else DEFAULT_APPROVAL_TTL
    except (TypeError, ValueError):
        ttl = DEFAULT_APPROVAL_TTL
    return max(1, min(ttl, MAX_APPROVAL_TTL))


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _files(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value]
    return [str(value)]


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {
            str(key): _jsonable(item)
            for key, item in sorted(value.items())
            if item is not None
        }
    return str(value)


def canonical_digest(operation: Any) -> str:
    """Stable SHA-256 hex digest of an operation object."""
    encoded = json.dumps(
        operation, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False, default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def act_operation(
    *, page_url: str, action: str, ref: str = "", selector: str = "",
    text: str = "", value: str = "", key: str = "", files: Any = None,
    dialog: Any = None, tab: str = "", url: str = "",
    extra: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Canonical operation for one direct ``act`` call."""
    dialog_norm: Any
    if dialog is None or dialog == "":
        dialog_norm = ""
    elif isinstance(dialog, str):
        dialog_norm = dialog
    else:
        dialog_norm = _jsonable(dialog)
    return {
        "kind": "act",
        "page": _text(page_url),
        "action": _text(action).strip().lower(),
        "ref": _text(ref),
        "selector": _text(selector),
        "text": _text(text),
        "value": _text(value),
        "key": _text(key),
        "files": _files(files),
        "dialog": dialog_norm,
        "tab": _text(tab),
        "url": _text(url),
        "extra": _jsonable(extra or {}),
    }


def webmcp_operation(
    *, page_url: str, name: str, arguments: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Canonical operation for one WebMCP page-tool call."""
    return {
        "kind": "webmcp",
        "page": _text(page_url),
        "name": _text(name),
        "arguments": _jsonable(arguments or {}),
    }


def step_operation(step: Any) -> dict[str, Any]:
    """Canonical operation for one declarative flow-step approval."""
    if not isinstance(step, dict):
        return {"kind": "step", "step": _jsonable(step)}
    clean = {
        str(key): _jsonable(value)
        for key, value in step.items()
        if key not in ("approval_token", "approve") and value is not None
    }
    return {"kind": "step", "step": clean}


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64url_decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode((text + padding).encode("ascii"))


def _sign(secret: str, signing_input: str) -> str:
    return hmac.new(
        secret.encode("utf-8"), signing_input.encode("ascii"), hashlib.sha256,
    ).hexdigest()


def issue_approval_token(
    secret: str, *, session_id: str, operation: Any,
    ttl_seconds: Any = None, now: Optional[float] = None,
) -> dict[str, Any]:
    """Sign a short-lived one-time token for *operation* in *session_id*."""
    if not secret:
        raise ApprovalError(
            "approval_unavailable",
            "approval token signing is disabled: set "
            "JAMBU_BROWSER_APPROVAL_SECRET or JAMBU_BROWSER_APPROVAL_SECRET_FILE",
        )
    now_val = int(time.time() if now is None else now)
    ttl = approval_ttl_seconds(ttl_seconds)
    digest = canonical_digest(operation)
    payload = {
        "v": 1,
        "sid": str(session_id),
        "op": digest,
        "iat": now_val,
        "exp": now_val + ttl,
        "jti": secrets.token_hex(8),
    }
    body = _b64url_encode(json.dumps(
        payload, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8"))
    signing_input = f"{TOKEN_VERSION}.{body}"
    token = f"{signing_input}.{_sign(secret, signing_input)}"
    return {
        "token": token,
        "token_type": "browser_approval",
        "session_id": str(session_id),
        "digest": digest,
        "jti": payload["jti"],
        "issued_at": payload["iat"],
        "expires_at": payload["exp"],
        "ttl_seconds": ttl,
    }


def verify_approval_token(
    token: str, secret: Optional[str], *, session_id: str, operation: Any,
    now: Optional[float] = None,
) -> dict[str, Any]:
    """Verify signature/expiry/binding and return the decoded payload."""
    if not secret:
        raise ApprovalError(
            "approval_unavailable",
            "signed approval mode is enabled but no approval secret is configured",
        )
    if not isinstance(token, str) or not token.strip():
        raise ApprovalError("approval_invalid", "approval token is empty")
    parts = token.strip().split(".")
    if len(parts) != 3 or parts[0] != TOKEN_VERSION:
        raise ApprovalError("approval_invalid", "malformed approval token")
    signing_input = f"{parts[0]}.{parts[1]}"
    expected_sig = _sign(secret, signing_input)
    if not hmac.compare_digest(expected_sig, parts[2]):
        raise ApprovalError("approval_invalid", "approval token signature is invalid")
    try:
        payload = json.loads(_b64url_decode(parts[1]).decode("utf-8"))
    except Exception as exc:
        raise ApprovalError(
            "approval_invalid", f"approval token payload is malformed: {exc}"
        ) from exc
    if not isinstance(payload, dict) or payload.get("v") != 1:
        raise ApprovalError("approval_invalid", "unsupported approval token payload")
    now_val = int(time.time() if now is None else now)
    exp = payload.get("exp")
    iat = payload.get("iat")
    if isinstance(exp, bool) or not isinstance(exp, int):
        raise ApprovalError("approval_invalid", "approval token has no valid expiry")
    if isinstance(iat, bool) or not isinstance(iat, int):
        raise ApprovalError("approval_invalid", "approval token has no valid iat")
    if now_val > exp:
        raise ApprovalError("approval_expired", "approval token has expired")
    if iat > now_val + 60:
        raise ApprovalError("approval_invalid", "approval token is issued in the future")
    if not isinstance(payload.get("jti"), str) or not payload["jti"]:
        raise ApprovalError("approval_invalid", "approval token has no jti")
    if payload.get("sid") != str(session_id):
        raise ApprovalError(
            "approval_mismatch", "approval token is bound to a different session"
        )
    expected_op = canonical_digest(operation)
    if payload.get("op") != expected_op:
        raise ApprovalError(
            "approval_mismatch",
            "approval token does not match this action/target/page",
        )
    return payload
