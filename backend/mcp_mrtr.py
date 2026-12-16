"""Multi Round-Trip Requests (MRTR) helpers for MCP 2026-07-28.

In 2026-07-28 servers no longer send server-initiated requests. Instead, a
tool/resource/prompt handler can raise :class:`McpInputRequired`; the protocol
layer returns an ``InputRequiredResult`` (``resultType: "input_required"``)
carrying ``inputRequests`` and an integrity-protected ``requestState``. The
client retries the original request with ``inputResponses`` and echoes
``requestState``.

The state token is HMAC-SHA256 signed and bound to the authenticated
principal, the RPC method, a digest of the request parameters and a short
expiry, so it cannot be replayed across users or requests.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator, Optional

# Context set by the protocol dispatcher while executing a handler.
_INPUT_RESPONSES: ContextVar[Optional[dict[str, Any]]] = ContextVar(
    "jambu_mcp_input_responses", default=None,
)
_STATE_PAYLOAD: ContextVar[Optional[dict[str, Any]]] = ContextVar(
    "jambu_mcp_state_payload", default=None,
)
_MRTR_ENABLED: ContextVar[bool] = ContextVar("jambu_mcp_mrtr_enabled", default=False)
_CLIENT_CAPS: ContextVar[dict[str, Any]] = ContextVar(
    "jambu_mcp_client_caps", default={},
)

DEFAULT_STATE_TTL_MS = 15 * 60 * 1000


class McpInputRequired(Exception):
    """Raised by a handler to request client input via MRTR."""

    def __init__(
        self,
        input_requests: dict[str, Any],
        state_data: Optional[dict[str, Any]] = None,
        message: str = "Additional input required",
    ) -> None:
        super().__init__(message)
        self.input_requests = input_requests
        self.state_data = state_data


def mrtr_enabled() -> bool:
    return _MRTR_ENABLED.get()


def current_input_responses() -> Optional[dict[str, Any]]:
    return _INPUT_RESPONSES.get()


def current_state_payload() -> Optional[dict[str, Any]]:
    return _STATE_PAYLOAD.get()


def current_client_capabilities() -> dict[str, Any]:
    return _CLIENT_CAPS.get() or {}


def client_supports_elicitation(capabilities: Optional[dict[str, Any]] = None) -> bool:
    caps = capabilities if capabilities is not None else current_client_capabilities()
    elicitation = caps.get("elicitation") if isinstance(caps, dict) else None
    if elicitation is None:
        return False
    # Any object (including {}) declares form elicitation support.
    return isinstance(elicitation, dict)


def approval_from_responses(
    input_responses: Optional[dict[str, Any]],
    state_payload: Optional[dict[str, Any]] = None,
    key: str = "approve_action",
) -> bool:
    """Interpret an elicitation response for the standard approval prompt.

    ``state_payload`` is deliberately NOT treated as approval: ``requestState``
    only proves the retry belongs to the original request. The client must
    still supply an explicit ``inputResponses`` approval, so echoing state
    alone cannot bypass the gate.
    """
    _ = state_payload
    if not input_responses:
        return False
    response = input_responses.get(key)
    if not isinstance(response, dict):
        return False
    action = str(response.get("action") or "").lower()
    if action and action != "accept":
        return False
    content = response.get("content")
    if isinstance(content, dict):
        value = content.get("approve")
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.strip().lower() in ("true", "yes", "1", "approve")
    if isinstance(response.get("approve"), bool):
        return bool(response["approve"])
    return False


@contextmanager
def mrtr_context(
    *,
    enabled: bool = True,
    input_responses: Optional[dict[str, Any]] = None,
    state_payload: Optional[dict[str, Any]] = None,
    client_capabilities: Optional[dict[str, Any]] = None,
) -> Iterator[None]:
    tokens = [
        _MRTR_ENABLED.set(bool(enabled)),
        _INPUT_RESPONSES.set(input_responses),
        _STATE_PAYLOAD.set(state_payload),
        _CLIENT_CAPS.set(client_capabilities or {}),
    ]
    try:
        yield
    finally:
        _CLIENT_CAPS.reset(tokens[3])
        _STATE_PAYLOAD.reset(tokens[2])
        _INPUT_RESPONSES.reset(tokens[1])
        _MRTR_ENABLED.reset(tokens[0])


# ---------------------------------------------------------------------------
# Integrity-protected requestState
# ---------------------------------------------------------------------------

def _state_key() -> bytes:
    raw = (
        os.environ.get("JAMBU_MCP_STATE_KEY")
        or os.environ.get("JAMBU_MCP_OAUTH_SECRET")
        or os.environ.get("JAMBU_MCP_TOKEN")
        or "jambubrowser-mcp-request-state-dev-key"
    )
    return hashlib.sha256(raw.encode("utf-8")).digest()


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def params_digest(params: dict[str, Any]) -> str:
    """Digest salient request params, excluding MRTR retry fields and _meta."""
    salient = {
        key: value for key, value in (params or {}).items()
        if key not in ("_meta", "inputResponses", "requestState")
    }
    blob = json.dumps(
        salient, sort_keys=True, separators=(",", ":"), default=str,
    ).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def encode_request_state(
    payload: dict[str, Any],
    *,
    method: str,
    digest: str,
    principal: str,
    ttl_ms: int = DEFAULT_STATE_TTL_MS,
) -> str:
    body = {
        "v": 1,
        "exp": int(time.time() * 1000) + int(ttl_ms),
        "principal": principal,
        "method": method,
        "digest": digest,
        "data": payload or {},
    }
    encoded = _b64url_encode(
        json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    )
    sig = hmac.new(_state_key(), encoded.encode("ascii"), hashlib.sha256).hexdigest()
    return f"v1.{encoded}.{sig}"


def decode_request_state(
    token: str,
    *,
    method: str,
    digest: str,
    principal: str,
    now_ms: Optional[int] = None,
) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """Verify and unpack a requestState token. Returns (payload, error)."""
    if not isinstance(token, str) or not token.startswith("v1."):
        return None, "malformed requestState"
    parts = token.split(".")
    if len(parts) != 3:
        return None, "malformed requestState"
    _, encoded, sig = parts
    expected = hmac.new(
        _state_key(), encoded.encode("ascii"), hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected, sig):
        return None, "requestState integrity check failed"
    try:
        body = json.loads(_b64url_decode(encoded))
    except Exception:  # noqa: BLE001
        return None, "malformed requestState payload"
    if not isinstance(body, dict) or body.get("v") != 1:
        return None, "unsupported requestState"
    current_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    try:
        exp = int(body.get("exp", 0))
    except (TypeError, ValueError):
        return None, "malformed requestState expiry"
    if exp <= current_ms:
        return None, "requestState expired"
    if body.get("principal") != principal:
        return None, "requestState belongs to a different principal"
    if body.get("method") != method:
        return None, "requestState does not match the request method"
    if body.get("digest") != digest:
        return None, "requestState does not match the request parameters"
    data = body.get("data")
    return (data if isinstance(data, dict) else {}), None
