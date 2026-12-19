"""Signed webhook push connector for archived browser receipts.

When ``JAMBU_RECEIPTS_WEBHOOK_URL`` is configured, archive snapshots are
POSTed as a canonical JSON envelope to a SIEM/automation receiver. Requests
are signed with HMAC-SHA256 over ``"<unix-timestamp>." + body`` using
``JAMBU_RECEIPTS_WEBHOOK_SECRET`` (or ``_FILE``); the signature is sent in
``X-Jambu-Signature: sha256=<hex>`` with ``X-Jambu-Timestamp`` so receivers
can verify both integrity and freshness. HTTPS is required unless
``JAMBU_RECEIPTS_WEBHOOK_ALLOW_HTTP=1`` is set for a local receiver; delivery
attempts/status are persisted on the archive row for retry/status calls.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import time
from typing import Any, Optional
from urllib.parse import urlparse

from backend.core.receipts_archive import (
    get_receipt_archive,
    receipt_events,
    record_webhook_delivery,
)

MAX_WEBHOOK_BODY_BYTES = 2 * 1024 * 1024
DEFAULT_WEBHOOK_TIMEOUT = 10.0


class WebhookConfigError(RuntimeError):
    """Invalid/missing webhook configuration."""


def _truthy(raw: Optional[str]) -> bool:
    return (raw or "").strip().lower() in ("1", "true", "yes", "on")


def webhook_config() -> Optional[dict[str, Any]]:
    """Return validated webhook config, or None when no URL is configured."""
    url = (os.environ.get("JAMBU_RECEIPTS_WEBHOOK_URL") or "").strip()
    if not url:
        return None
    if len(url) > 2048:
        raise WebhookConfigError("JAMBU_RECEIPTS_WEBHOOK_URL is too long")
    try:
        parsed = urlparse(url)
    except ValueError as exc:
        raise WebhookConfigError(f"invalid webhook URL: {exc}") from exc
    scheme = (parsed.scheme or "").lower()
    allow_http = _truthy(os.environ.get("JAMBU_RECEIPTS_WEBHOOK_ALLOW_HTTP"))
    if scheme != "https" and not (scheme == "http" and allow_http):
        raise WebhookConfigError(
            "JAMBU_RECEIPTS_WEBHOOK_URL must use https:// "
            "(set JAMBU_RECEIPTS_WEBHOOK_ALLOW_HTTP=1 for a local HTTP receiver)"
        )
    if not parsed.hostname or parsed.username or parsed.password:
        raise WebhookConfigError("webhook URL must have a host and no credentials")
    secret = (os.environ.get("JAMBU_RECEIPTS_WEBHOOK_SECRET") or "").strip()
    if not secret:
        secret_file = (os.environ.get("JAMBU_RECEIPTS_WEBHOOK_SECRET_FILE") or "").strip()
        if secret_file:
            try:
                with open(secret_file, "r", encoding="utf-8") as handle:
                    secret = handle.read().strip()
            except OSError as exc:
                raise WebhookConfigError(f"cannot read webhook secret file: {exc}") from exc
            if not secret:
                raise WebhookConfigError("JAMBU_RECEIPTS_WEBHOOK_SECRET_FILE is empty")
    if not secret:
        raise WebhookConfigError(
            "JAMBU_RECEIPTS_WEBHOOK_SECRET (or _FILE) is required when "
            "JAMBU_RECEIPTS_WEBHOOK_URL is set"
        )
    raw_timeout = (os.environ.get("JAMBU_RECEIPTS_WEBHOOK_TIMEOUT") or "").strip()
    try:
        timeout = float(raw_timeout) if raw_timeout else DEFAULT_WEBHOOK_TIMEOUT
    except ValueError as exc:
        raise WebhookConfigError("JAMBU_RECEIPTS_WEBHOOK_TIMEOUT must be numeric") from exc
    timeout = max(0.5, min(timeout, 30.0))
    return {"url": url, "secret": secret, "timeout": timeout}


def sign_webhook_body(secret: str, timestamp: str, body: str) -> str:
    """Return hex HMAC-SHA256 over ``timestamp + "." + body``."""
    signing_input = f"{timestamp}.".encode("utf-8") + body.encode("utf-8")
    return hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).hexdigest()


def build_webhook_envelope(archive: dict[str, Any]) -> dict[str, Any]:
    """Canonical webhook payload for one archived receipt snapshot."""
    receipts = archive.get("receipts") if isinstance(archive.get("receipts"), dict) else {}
    session_id = str(archive.get("session_id") or "")
    archive_meta = {
        key: archive.get(key)
        for key in (
            "id", "session_id", "created_at", "step_count", "chain_valid",
            "chain_genesis", "chain_head", "merkle_root", "evidence_bundle_id",
            "anchored", "anchor_signature", "anchor_cluster",
            "anchor_transport", "anchored_at",
        )
    }
    return {
        "schema": "jambu.receipts.webhook.v1",
        "event": "browser.receipts.archived",
        "sent_at": time.time(),
        "archive": archive_meta,
        "events": receipt_events(receipts, session_id),
    }


async def push_archive_webhook(
    archive_id: int, *, force: bool = False,
) -> dict[str, Any]:
    """POST one archive snapshot to the configured signed webhook.

    Never raises for transport/HTTP failures: returns a result dict and
    records ``delivered``/``failed`` status + attempt count on the archive.
    Raises ``LookupError`` for an unknown archive and ``WebhookConfigError``
    for invalid/missing configuration when a URL is set.
    """
    archive = get_receipt_archive(archive_id)
    if archive is None:
        raise LookupError(f"receipt archive not found: {archive_id}")
    config = webhook_config()
    if config is None:
        return {
            "archive_id": archive_id, "delivered": False, "skipped": True,
            "reason": "JAMBU_RECEIPTS_WEBHOOK_URL is not configured",
        }
    if (
        archive.get("webhook_status") == "delivered"
        and not force
        and archive.get("webhook_delivered_at")
    ):
        return {
            "archive_id": archive_id, "delivered": True, "cached": True,
            "status": "delivered",
            "attempts": archive.get("webhook_attempts", 0),
            "signature": archive.get("webhook_signature"),
            "delivered_at": archive.get("webhook_delivered_at"),
        }

    from backend.decentralized.meshpay.jsjson import js_dumps

    envelope = build_webhook_envelope(archive)
    body = js_dumps(envelope)
    if len(body.encode("utf-8")) > MAX_WEBHOOK_BODY_BYTES:
        error = f"webhook payload exceeds {MAX_WEBHOOK_BODY_BYTES} bytes"
        record_webhook_delivery(archive_id, status="failed", error=error)
        return {
            "archive_id": archive_id, "delivered": False, "status": "failed",
            "error": error,
        }
    timestamp = str(int(time.time()))
    signature = sign_webhook_body(config["secret"], timestamp, body)
    headers = {
        "Content-Type": "application/json",
        "X-Jambu-Event": "browser.receipts.archived",
        "X-Jambu-Archive-Id": str(archive_id),
        "X-Jambu-Timestamp": timestamp,
        "X-Jambu-Signature": f"sha256={signature}",
    }
    from backend.core.socks import make_async_client

    try:
        async with make_async_client(
            timeout=config["timeout"], follow_redirects=False,
        ) as client:
            response = await client.post(
                config["url"], content=body.encode("utf-8"), headers=headers,
            )
    except Exception as exc:  # network/egress/transport failure
        error = f"{type(exc).__name__}: {str(exc)[:220]}"
        record_webhook_delivery(archive_id, status="failed", error=error)
        return {
            "archive_id": archive_id, "delivered": False, "status": "failed",
            "error": error,
        }
    if 200 <= response.status_code < 300:
        delivered_at = time.time()
        record_webhook_delivery(
            archive_id, status="delivered", signature=signature,
            delivered_at=delivered_at,
        )
        return {
            "archive_id": archive_id, "delivered": True, "status": "delivered",
            "http_status": response.status_code, "signature": signature,
            "delivered_at": delivered_at,
        }
    error = f"HTTP {response.status_code}: {response.text[:180]}"
    record_webhook_delivery(archive_id, status="failed", error=error)
    return {
        "archive_id": archive_id, "delivered": False, "status": "failed",
        "http_status": response.status_code, "error": error,
    }


async def maybe_push_archive(archive_meta: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Best-effort push after archiving; returns None if not configured/failed."""
    url = (os.environ.get("JAMBU_RECEIPTS_WEBHOOK_URL") or "").strip()
    if not url:
        return None
    archive_id = archive_meta.get("id")
    if not isinstance(archive_id, int):
        return None
    try:
        return await push_archive_webhook(archive_id)
    except WebhookConfigError as exc:
        record_webhook_delivery(archive_id, status="failed", error=str(exc))
        return {
            "archive_id": archive_id, "delivered": False, "status": "failed",
            "error": str(exc),
        }
