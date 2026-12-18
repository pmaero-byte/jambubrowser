"""Optional HMAC-signed edge/CDN header authentication for OAuth controls.

Edges/CDNs can sign client IP and optional edge-verified CAPTCHA state with a
shared HMAC-SHA256 secret. Verification returns no context unless all required
headers are present, the timestamp is within the allowed skew, and the
signature matches the canonical method/path-bound string.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import time
from typing import Any, Optional

DEFAULT_EDGE_CLIENT_IP_HEADER = "X-Jambu-Edge-Client-IP"
DEFAULT_EDGE_TIMESTAMP_HEADER = "X-Jambu-Edge-Timestamp"
DEFAULT_EDGE_SIGNATURE_HEADER = "X-Jambu-Edge-Signature"
DEFAULT_EDGE_CAPTCHA_HEADER = "X-Jambu-Edge-Captcha-Verified"
DEFAULT_EDGE_MAX_SKEW = 300
MAX_EDGE_MAX_SKEW = 3600
_HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_HEX_SIGNATURE_RE = re.compile(r"^[0-9a-f]{64}$")


class EdgeAuthError(RuntimeError):
    """Raised when edge header-signing configuration is invalid."""


def _truthy_env(name: str) -> bool:
    return (os.environ.get(name) or "").strip().lower() in (
        "1", "true", "yes", "on",
    )


def compute_edge_signature(
    secret: str, timestamp: str, client_ip: str, method: str, path: str,
    captcha_verified: str = "",
) -> str:
    """Return lowercase hex HMAC-SHA256 over canonical edge request fields.

    Canonical string (newline-joined, each field stripped except path):
    ``timestamp\\nclient_ip\\nMETHOD\\npath\\ncaptcha_header_value``.
    """
    canonical = "\n".join((
        str(timestamp).strip(),
        str(client_ip).strip(),
        str(method).strip().upper(),
        str(path),
        str(captcha_verified).strip(),
    ))
    return hmac.new(
        str(secret).encode("utf-8"), canonical.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _header_value(headers: Any, name: str) -> Optional[str]:
    value = None
    getter = getattr(headers, "get", None)
    if callable(getter):
        try:
            value = getter(name)
        except Exception:  # noqa: BLE001 - arbitrary header mapping
            value = None
    if value is not None:
        return str(value)
    items = getattr(headers, "items", None)
    if callable(items):
        try:
            for key, item in items():
                if str(key).lower() == str(name).lower():
                    return str(item)
        except Exception:  # noqa: BLE001 - arbitrary header mapping
            return None
    return None


def edge_context_from_headers(
    headers: Any, *, method: str, path: str, secret: str,
    client_ip_header: str = DEFAULT_EDGE_CLIENT_IP_HEADER,
    timestamp_header: str = DEFAULT_EDGE_TIMESTAMP_HEADER,
    signature_header: str = DEFAULT_EDGE_SIGNATURE_HEADER,
    captcha_header: str = DEFAULT_EDGE_CAPTCHA_HEADER,
    max_skew: int = DEFAULT_EDGE_MAX_SKEW,
    now: Optional[float] = None,
) -> Optional[dict[str, Any]]:
    """Verify signed edge headers and return context, or None if invalid."""
    if not isinstance(secret, str) or not secret:
        return None
    raw_timestamp = _header_value(headers, timestamp_header)
    raw_client_ip = _header_value(headers, client_ip_header)
    raw_signature = _header_value(headers, signature_header)
    if raw_timestamp is None or raw_client_ip is None or raw_signature is None:
        return None
    timestamp_text = raw_timestamp.strip()
    client_ip = raw_client_ip.strip()
    signature = raw_signature.strip().lower()
    if not timestamp_text.isdigit() or not client_ip or len(client_ip) > 64:
        return None
    if any(ord(ch) < 32 or ch.isspace() for ch in client_ip):
        return None
    captcha_text = (_header_value(headers, captcha_header) or "").strip()
    if len(captcha_text) > 32 or any(ord(ch) < 32 for ch in captcha_text):
        return None
    if not _HEX_SIGNATURE_RE.match(signature):
        return None
    timestamp = int(timestamp_text)
    now_val = time.time() if now is None else float(now)
    if abs(now_val - timestamp) > float(max_skew):
        return None
    expected = compute_edge_signature(
        secret, timestamp_text, client_ip, method, path, captcha_text,
    )
    if not hmac.compare_digest(expected, signature):
        return None
    return {
        "client_ip": client_ip,
        "timestamp": timestamp,
        "captcha_value": captcha_text,
        "captcha_verified": captcha_text.lower() in ("1", "true", "yes", "on"),
    }


def _header_env(name: str, default: str) -> str:
    value = (os.environ.get(name) or default).strip()
    if not _HEADER_NAME_RE.match(value):
        raise EdgeAuthError(f"{name} is not a valid HTTP header name")
    return value


def edge_auth_from_env() -> Optional[dict[str, Any]]:
    """Load HMAC edge header config from JAMBU_OAUTH_EDGE_* or return None."""
    secret = (os.environ.get("JAMBU_OAUTH_EDGE_HMAC_SECRET") or "").strip()
    secret_file = (
        os.environ.get("JAMBU_OAUTH_EDGE_HMAC_SECRET_FILE") or ""
    ).strip()
    if not secret and secret_file:
        try:
            with open(secret_file, "r", encoding="utf-8") as handle:
                secret = handle.read().strip()
        except OSError as exc:
            raise EdgeAuthError(
                f"cannot read edge HMAC secret file: {exc}"
            ) from exc
        if not secret:
            raise EdgeAuthError("JAMBU_OAUTH_EDGE_HMAC_SECRET_FILE is empty")
    if not secret:
        return None
    max_skew_text = (
        os.environ.get("JAMBU_OAUTH_EDGE_MAX_SKEW")
        or str(DEFAULT_EDGE_MAX_SKEW)
    ).strip()
    try:
        max_skew = int(max_skew_text)
    except ValueError as exc:
        raise EdgeAuthError("JAMBU_OAUTH_EDGE_MAX_SKEW must be an integer") from exc
    if not 1 <= max_skew <= MAX_EDGE_MAX_SKEW:
        raise EdgeAuthError(
            f"JAMBU_OAUTH_EDGE_MAX_SKEW must be between 1 and {MAX_EDGE_MAX_SKEW}"
        )
    return {
        "secret": secret,
        "client_ip_header": _header_env(
            "JAMBU_OAUTH_EDGE_CLIENT_IP_HEADER", DEFAULT_EDGE_CLIENT_IP_HEADER,
        ),
        "timestamp_header": _header_env(
            "JAMBU_OAUTH_EDGE_TIMESTAMP_HEADER", DEFAULT_EDGE_TIMESTAMP_HEADER,
        ),
        "signature_header": _header_env(
            "JAMBU_OAUTH_EDGE_SIGNATURE_HEADER", DEFAULT_EDGE_SIGNATURE_HEADER,
        ),
        "captcha_header": _header_env(
            "JAMBU_OAUTH_EDGE_CAPTCHA_HEADER", DEFAULT_EDGE_CAPTCHA_HEADER,
        ),
        "max_skew": max_skew,
        "captcha_bypass": _truthy_env("JAMBU_OAUTH_EDGE_CAPTCHA_BYPASS"),
    }
