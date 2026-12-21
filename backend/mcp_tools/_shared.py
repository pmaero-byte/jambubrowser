"""The one place an MCP tool talks to the Jambubrowser engine.

Every tool reaches the engine through ``_shared.call_engine`` *by attribute*,
not by ``from ... import call_engine``. That is deliberate: it keeps a single
patch point for tests and for anyone embedding the server, the way
``mcp_server._call_engine`` used to be one. A from-import would bind the
function at import time and every test would have to patch each tool module
separately.

The error contract matters as much as the transport: direct tool calls never
raise and return a rendered failure string (``ToolFailure``, a ``str`` subclass
with ``code``/``retryable``/``hint`` metadata). On the FastMCP server every
registered tool is guarded so that same failure becomes a real MCP tool
execution error: ``isError: true`` plus ``_meta["io.jambubrowser/error"] =
{code, message, retryable, hint}``. Agents can branch on failure instead of
parsing prose, while legacy string callers keep working.

Auth: when ``JAMBU_API_KEY`` is set in the MCP server's environment, every
engine call carries it as ``Authorization: Bearer …``. That is what lets
the guarded web-data routes (``/v1/web/extract`` et al.) work through MCP
when the engine runs with ``JAMBU_WEBDATA_AUTH=required`` or is reached
from a non-loopback peer; with it unset, calls rely on the loopback
exemption of the default ``auto`` mode, exactly as before. Read at call
time, not import time, so tests can patch the env.
"""
from __future__ import annotations

import functools
import logging
import os
import re
from typing import Any, Optional

import httpx

from backend.core.socks import make_async_client

log = logging.getLogger("jambu.mcp_tools")

# Engine URL is overridable via JAMBU_ENGINE_URL (useful for tests that spawn
# the engine on a free port). Default matches the conventional dev port.
ENGINE_URL = os.environ.get("JAMBU_ENGINE_URL", "http://localhost:8001")
DEFAULT_TIMEOUT = 60.0


# ---------------------------------------------------------------------------
# Typed tool failures
# ---------------------------------------------------------------------------
#
# Direct unit calls still receive a string (``ToolFailure`` subclasses ``str``
# so existing ``startswith``/``in`` assertions and never-raise callers keep
# working). When a tool is registered on the FastMCP server, ``guard_tool``
# turns that marker into an exception so the MCP result carries
# ``isError: true`` -- agents can branch on failure instead of parsing prose.

ERROR_META_KEY = "io.jambubrowser/error"

_KNOWN_CODES = (
    "approval_required", "approval_invalid", "approval_expired",
    "approval_replayed", "approval_mismatch", "approval_unavailable",
    "blocked_domain", "blocked_protocol", "unsafe_url", "egress_policy",
    "unknown_ref", "stale_ref", "invalid_target", "invalid_step",
    "invalid_action", "target_required", "human_takeover",
    "upload_path_denied", "session_limit", "not_found",
    "mandate_not_found", "mandate_revoked", "mandate_expired",
    "mandate_capability", "mandate_origin", "mandate_limit",
    "mandate_rbac_required", "mandate_rbac_forbidden",
    "mandate_actor_token_expired", "invalid_observation",
    "unsupported_action", "invalid_argument", "timeout",
    "engine_unavailable", "rate_limited", "engine_error", "forbidden",
)

_HINTS = {
    "approval_required": (
        "Request operator approval (POST /browser/sessions/{id}/approvals) "
        "and retry with approval_token, or answer the MCP elicitation."
    ),
    "approval_invalid": "Request a fresh signed operator approval token and retry.",
    "approval_expired": "Request a fresh signed operator approval token and retry.",
    "approval_replayed": "Request a fresh signed operator approval token; tokens are one-time.",
    "approval_mismatch": "Request a token bound to this exact action and retry.",
    "approval_unavailable": "Check approval-mode configuration, then retry.",
    "blocked_domain": (
        "Use browser_session_navigate to a URL inside the session allowlist, "
        "or open a new session listing the host in allow_domains."
    ),
    "blocked_protocol": "Use an http(s) URL; other schemes are refused.",
    "unsafe_url": "Use a safe http(s) URL inside the allowlist.",
    "egress_policy": (
        "Check the session network_mode/egress policy and allow_private; "
        "local/offline modes (or allow_private=true) reach loopback/private "
        "targets when configured."
    ),
    "unknown_ref": (
        "Call browser_session_snapshot again; refs are only valid for the "
        "snapshot that issued them."
    ),
    "stale_ref": (
        "Call browser_session_snapshot again; the page changed since the "
        "ref was issued."
    ),
    "human_takeover": "Wait for the operator to release human takeover, then retry.",
    "session_limit": "Close an existing session with browser_session_close, then retry.",
    "not_found": "Verify the session/certificate id; it may have expired or been closed.",
    "invalid_observation": "Pass only supported observe options (query/roles/fields/match/text/max_tokens).",
    "invalid_step": "Fix the step object; see browser_test_flow's documented actions.",
    "invalid_action": "Use a supported action from the tool documentation.",
    "invalid_target": "Use a unique target/ref or provide an explicit selector.",
    "target_required": "Provide ref, target or selector for this action.",
    "upload_path_denied": "Place upload files inside JAMBU_UPLOAD_ROOTS.",
    "timeout": "Inspect state with browser_session_snapshot/telemetry before retrying.",
    "engine_unavailable": "Start the engine with: python engine.py, then retry.",
    "rate_limited": "Wait for the rate limit to reset before retrying.",
    "invalid_argument": "Check the tool arguments and retry.",
    "unsupported_action": "This browser context does not support the requested primitive.",
    "engine_error": "Check engine health/logs for details before retrying.",
    "forbidden": "This token/key lacks permission for the requested engine operation.",
}

_RETRYABLE_CODES = frozenset({
    "timeout", "engine_unavailable", "rate_limited",
})

_RETRYABLE_STATUSES = frozenset({408, 425, 429, 502, 503, 504})



class ToolFailure(str):
    """A rendered failure string carrying machine-readable error metadata."""

    def __new__(
        cls,
        text: str,
        *,
        code: str = "engine_error",
        retryable: bool = False,
        hint: str = "",
    ) -> "ToolFailure":
        obj = super().__new__(cls, text)
        obj.code = str(code or "engine_error")
        obj.retryable = bool(retryable)
        obj.hint = str(hint or _HINTS.get(obj.code, ""))
        return obj

    def metadata(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": str(self),
            "retryable": self.retryable,
            "hint": self.hint,
        }


class McpToolFailure(Exception):
    """Internal signal raised by a guarded FastMCP tool on ToolFailure."""

    def __init__(self, failure: ToolFailure) -> None:
        super().__init__(str(failure))
        self.failure = failure
        self.code = failure.code
        self.retryable = failure.retryable
        self.hint = failure.hint

    def metadata(self) -> dict[str, Any]:
        return self.failure.metadata()


_REASON_RE = re.compile(
    r"""['"]reason['"]\s*:\s*['"]([A-Za-z0-9_.-]+)['"]"""
)


def parse_error_code(detail: Any, status: Optional[int] = None) -> str:
    """Extract a stable reason code from an engine error detail/string."""
    text = str(detail or "")
    match = _REASON_RE.search(text)
    if match:
        return match.group(1)
    for code in _KNOWN_CODES:
        if code in text:
            return code
    lower = text.lower()
    if "timed out" in lower or "timeout" in lower:
        return "timeout"
    if "engine is not running" in lower:
        return "engine_unavailable"
    if status in (400, 422):
        return "invalid_argument"
    if status in (401, 403):
        return "forbidden"
    if status == 404:
        return "not_found"
    if status == 429:
        return "rate_limited"
    if status in (502, 503, 504):
        return "engine_unavailable"
    return "engine_error"


def failure(
    message: str,
    *,
    code: str = "invalid_argument",
    retryable: bool = False,
    hint: str = "",
) -> ToolFailure:
    """Build a typed failure with a human message and stable code."""
    return ToolFailure(
        message,
        code=code,
        retryable=retryable,
        hint=hint or _HINTS.get(code, ""),
    )


def engine_failure(label: str, result: dict, *, hint: str = "") -> ToolFailure:
    """Render ``label: detail`` for an engine result carrying ``error``."""
    detail = result.get("error") if isinstance(result, dict) else result
    detail = str(detail or "engine error")
    status = result.get("error_status") if isinstance(result, dict) else None
    code = (
        (result.get("error_code") if isinstance(result, dict) else None)
        or parse_error_code(detail, status)
    )
    retryable = bool(result.get("retryable")) if isinstance(result, dict) else False
    if not retryable:
        retryable = code in _RETRYABLE_CODES or status in _RETRYABLE_STATUSES
    return ToolFailure(
        f"{label}: {detail}",
        code=code,
        retryable=retryable,
        hint=hint or _HINTS.get(code, ""),
    )


def guard_tool(fn):
    """Wrap an async/sync MCP tool so ``ToolFailure`` becomes an MCP error."""
    if getattr(fn, "__jambu_guarded__", False):
        return fn

    if getattr(fn, "__name__", "") and not callable(fn):
        return fn

    import inspect

    if inspect.iscoroutinefunction(fn):
        @functools.wraps(fn)
        async def async_wrapper(*args, **kwargs):
            out = await fn(*args, **kwargs)
            if isinstance(out, ToolFailure):
                raise McpToolFailure(out)
            return out

        async_wrapper.__jambu_guarded__ = True
        return async_wrapper

    @functools.wraps(fn)
    def sync_wrapper(*args, **kwargs):
        out = fn(*args, **kwargs)
        if isinstance(out, ToolFailure):
            raise McpToolFailure(out)
        return out

    sync_wrapper.__jambu_guarded__ = True
    return sync_wrapper


def engine_http_error(status: int, body: Any, raw_text: str = "") -> dict:
    """Build the engine error dict from a non-200 HTTP response."""
    detail: Any = None
    reason = ""
    message = ""
    if isinstance(body, dict):
        detail = body.get("detail")
        if detail is None:
            detail = body.get("error")
        if isinstance(detail, dict):
            reason = str(detail.get("reason") or detail.get("code") or "")
            message = str(
                detail.get("message") or detail.get("detail") or reason or detail
            )
        elif detail is not None:
            message = str(detail)
        elif body.get("message") or body.get("reason"):
            reason = str(body.get("reason") or "")
            message = str(body.get("message") or reason)
    elif body is not None:
        message = str(body)
    if not message and raw_text:
        message = raw_text.strip()[:300]
    code = reason or parse_error_code(message, status)
    human = f"Engine HTTP {status}: "
    if reason and message and reason not in message:
        human += f"{reason}: {message}"
    else:
        human += message or "no detail"
    result: dict[str, Any] = {
        "error": human,
        "error_code": code,
        "error_status": status,
    }
    if code in _RETRYABLE_CODES or status in _RETRYABLE_STATUSES:
        result["retryable"] = True
    return result


async def call_engine(
    method: str,
    path: str,
    json_data: dict = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict:
    """Call the engine API and return its JSON, or a typed ``{"error": ...}``."""
    api_key = (os.environ.get("JAMBU_API_KEY") or "").strip()
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else None
    async with make_async_client(headers=headers) as client:
        try:
            if method == "GET":
                resp = await client.get(
                    f"{ENGINE_URL}{path}",
                    params=json_data,
                    timeout=timeout,
                )
            elif method == "POST":
                resp = await client.post(
                    f"{ENGINE_URL}{path}",
                    json=json_data or {},
                    timeout=timeout,
                )
            elif method == "DELETE":
                resp = await client.delete(
                    f"{ENGINE_URL}{path}",
                    timeout=timeout,
                )
            else:
                return {
                    "error": f"Unsupported method: {method}",
                    "error_code": "invalid_argument",
                }

            if resp.status_code == 200:
                return resp.json()
            # Surface the engine's own error detail (e.g. DCM's missing-runtime
            # explanation from /dcm/infer, or a browser refusal's
            # reason/message dict) as both human text and stable metadata.
            body: Any = None
            raw_text = ""
            try:
                body = resp.json()
            except Exception:
                # A non-JSON error body (an HTML 502 from a proxy, say) leaves
                # us with the status code alone — which the caller reports.
                log.debug("engine error body was not JSON", exc_info=True)
                try:
                    raw_text = str(getattr(resp, "text", "") or "")
                except Exception:
                    raw_text = ""
            if body is not None or raw_text:
                return engine_http_error(resp.status_code, body, raw_text)
            return {
                "error": f"Engine returned status {resp.status_code}",
                "error_code": parse_error_code("", resp.status_code),
                "error_status": resp.status_code,
            }
        except httpx.TimeoutException:
            return {
                "error": f"Request timed out after {timeout}s",
                "error_code": "timeout",
                "retryable": True,
            }
        except httpx.ConnectError:
            return {
                "error": "Engine is not running. Start it with: python engine.py",
                "error_code": "engine_unavailable",
                "retryable": True,
            }
        except Exception as e:
            return {
                "error": str(e),
                "error_code": parse_error_code(str(e)),
            }
