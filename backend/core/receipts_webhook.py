"""Signed webhook push connector for archived browser receipts.

When ``JAMBU_RECEIPTS_WEBHOOK_URL`` is configured, archive snapshots are
POSTed as a canonical JSON envelope to a SIEM/automation receiver. Requests
are signed with HMAC-SHA256 over ``"<unix-timestamp>." + body`` using
``JAMBU_RECEIPTS_WEBHOOK_SECRET`` (or ``_FILE``); the signature is sent in
``X-Jambu-Signature: sha256=<hex>`` with ``X-Jambu-Timestamp`` so receivers
can verify both integrity and freshness. HTTPS is required unless
``JAMBU_RECEIPTS_WEBHOOK_ALLOW_HTTP=1`` is set for a local receiver.

Delivery attempts/status are persisted on the archive row. Failed attempts
also create/update one durable retry job per archive in
``browser_receipt_webhook_jobs`` with exponential backoff; once attempts reach
``JAMBU_RECEIPTS_WEBHOOK_MAX_ATTEMPTS`` the job moves to ``dead_letter`` for
operator inspection/requeue. The engine runs a background sweep loop (or an
operator can call ``POST /browser/receipts/webhook/process``).
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import time
import uuid
from typing import Any, Optional
from urllib.parse import urlparse

from backend.core.receipts_archive import (
    get_receipt_archive,
    receipt_events,
    record_webhook_delivery,
)

log = logging.getLogger("jambu.receipts_webhook")

MAX_WEBHOOK_BODY_BYTES = 2 * 1024 * 1024
DEFAULT_WEBHOOK_TIMEOUT = 10.0
DEFAULT_MAX_ATTEMPTS = 6
DEFAULT_RETRY_BASE_SECONDS = 30.0
DEFAULT_RETRY_MAX_SECONDS = 3600.0
DEFAULT_RETRY_INTERVAL_SECONDS = 30.0
DEFAULT_LEASE_SECONDS = 120.0
JOB_STATUSES = ("queued", "retrying", "dead_letter", "delivered")
ATTEMPT_STATUSES = ("delivered", "failed")


class WebhookConfigError(RuntimeError):
    """Invalid/missing webhook configuration."""


def _truthy(raw: Optional[str]) -> bool:
    return (raw or "").strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int, low: int, high: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(low, min(value, high))


def _env_float(name: str, default: float, low: float, high: float) -> float:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return max(low, min(value, high))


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


def webhook_retry_policy() -> dict[str, Any]:
    """Resolve retry/worker settings from env (safe clamped defaults)."""
    base = _env_float(
        "JAMBU_RECEIPTS_WEBHOOK_RETRY_BASE_SECONDS",
        DEFAULT_RETRY_BASE_SECONDS, 1.0, 86400.0,
    )
    max_delay = _env_float(
        "JAMBU_RECEIPTS_WEBHOOK_RETRY_MAX_SECONDS",
        DEFAULT_RETRY_MAX_SECONDS, base, 86400.0,
    )
    return {
        "max_attempts": _env_int(
            "JAMBU_RECEIPTS_WEBHOOK_MAX_ATTEMPTS", DEFAULT_MAX_ATTEMPTS, 1, 50,
        ),
        "base_delay_seconds": base,
        "max_delay_seconds": max_delay,
        "interval_seconds": _env_float(
            "JAMBU_RECEIPTS_WEBHOOK_RETRY_INTERVAL",
            DEFAULT_RETRY_INTERVAL_SECONDS, 1.0, 3600.0,
        ),
        "worker_enabled": _truthy(
            os.environ.get("JAMBU_RECEIPTS_WEBHOOK_WORKER", "1")
        ),
        "worker_id": (
            (os.environ.get("JAMBU_RECEIPTS_WEBHOOK_WORKER_ID") or "").strip()
            or f"worker-{os.getpid()}"
        ),
        "lease_seconds": _env_float(
            "JAMBU_RECEIPTS_WEBHOOK_LEASE_SECONDS",
            DEFAULT_LEASE_SECONDS, 1.0, 3600.0,
        ),
    }


def sign_webhook_body(secret: str, timestamp: str, body: str) -> str:
    """Return hex HMAC-SHA256 over ``timestamp + "." + body``."""
    signing_input = f"{timestamp}.".encode() + body.encode("utf-8")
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


# ---------------------------------------------------------------------------
# Durable retry queue / dead-letter ledger
# ---------------------------------------------------------------------------

def _job_meta(row: Any) -> dict[str, Any]:
    record = dict(row)
    return {
        "id": record.get("id"),
        "archive_id": record.get("archive_id"),
        "status": record.get("status") or "queued",
        "attempts": int(record.get("attempts") or 0),
        "max_attempts": int(record.get("max_attempts") or DEFAULT_MAX_ATTEMPTS),
        "next_attempt_at": record.get("next_attempt_at"),
        "last_http_status": record.get("last_http_status"),
        "last_error": record.get("last_error"),
        "last_signature": record.get("last_signature"),
        "created_at": record.get("created_at"),
        "updated_at": record.get("updated_at"),
        "delivered_at": record.get("delivered_at"),
        "lease_owner": record.get("lease_owner"),
        "lease_expires_at": record.get("lease_expires_at"),
    }


def _job_row(job_id: int) -> Optional[dict[str, Any]]:
    from backend.core.database import get_db

    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM browser_receipt_webhook_jobs WHERE id = ?",
            (int(job_id),),
        ).fetchone()
    return _job_meta(row) if row is not None else None


def get_webhook_job(job_id: int) -> Optional[dict[str, Any]]:
    """Fetch one webhook retry job by id."""
    return _job_row(int(job_id))


def list_webhook_jobs(
    status: str = "", limit: int = 100, archive_id: Optional[int] = None,
) -> list[dict[str, Any]]:
    """List webhook retry jobs newest-first (bounded 1..200)."""
    from backend.core.database import get_db

    bounded = max(1, min(int(limit or 100), 200))
    clauses: list[str] = []
    args: list[Any] = []
    status_l = (status or "").strip().lower()
    if status_l:
        if status_l not in JOB_STATUSES:
            return []
        clauses.append("status = ?")
        args.append(status_l)
    if archive_id is not None:
        clauses.append("archive_id = ?")
        args.append(int(archive_id))
    query = "SELECT * FROM browser_receipt_webhook_jobs"
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY id DESC LIMIT ?"
    args.append(bounded)
    with get_db() as conn:
        rows = conn.execute(query, args).fetchall()
    return [_job_meta(row) for row in rows]


def webhook_queue_stats() -> dict[str, Any]:
    """Count jobs per status plus totals for dashboards/health checks."""
    from backend.core.database import get_db

    counts = {name: 0 for name in JOB_STATUSES}
    with get_db() as conn:
        rows = conn.execute(
            "SELECT status, COUNT(*) AS n FROM browser_receipt_webhook_jobs "
            "GROUP BY status"
        ).fetchall()
    for row in rows:
        status = str(row["status"] or "")
        if status in counts:
            counts[status] = int(row["n"] or 0)
    with get_db() as conn:
        leased_row = conn.execute(
            "SELECT COUNT(*) AS n FROM browser_receipt_webhook_jobs "
            "WHERE lease_owner IS NOT NULL AND lease_expires_at > ?",
            (time.time(),),
        ).fetchone()
    leased = int(leased_row["n"] or 0) if leased_row is not None else 0
    open_jobs = counts["queued"] + counts["retrying"]
    return {
        **counts,
        "leased": leased,
        "open": open_jobs,
        "total": sum(counts.values()),
    }



# ---------------------------------------------------------------------------
# Per-attempt webhook delivery audit history
# ---------------------------------------------------------------------------

def _attempt_meta(row: Any) -> dict[str, Any]:
    record = dict(row)
    return {
        "id": record.get("id"),
        "job_id": record.get("job_id"),
        "archive_id": record.get("archive_id"),
        "attempt_no": int(record.get("attempt_no") or 0),
        "status": record.get("status") or "failed",
        "http_status": record.get("http_status"),
        "error": record.get("error"),
        "signature": record.get("signature"),
        "duration_ms": record.get("duration_ms"),
        "worker_id": record.get("worker_id"),
        "started_at": record.get("started_at"),
        "finished_at": record.get("finished_at"),
        "created_at": record.get("created_at"),
    }


def record_webhook_attempt(
    archive_id: int, *, job_id: Optional[int] = None, status: str,
    http_status: Optional[int] = None, error: Optional[str] = None,
    signature: Optional[str] = None, duration_ms: Optional[int] = None,
    worker_id: Optional[str] = None, started_at: Optional[float] = None,
    finished_at: Optional[float] = None,
) -> dict[str, Any]:
    """Append one delivery-attempt audit row for an archive snapshot."""
    from backend.core.database import get_db

    now = time.time()
    started = float(started_at) if started_at is not None else now
    finished = float(finished_at) if finished_at is not None else now
    if duration_ms is None:
        duration = max(0, int(round((finished - started) * 1000)))
    else:
        duration = max(0, int(duration_ms))
    state = str(status or "failed")[:24]
    with get_db() as conn:
        row = conn.execute(
            "SELECT COALESCE(MAX(attempt_no), 0) AS n "
            "FROM browser_receipt_webhook_attempts WHERE archive_id = ?",
            (int(archive_id),),
        ).fetchone()
        attempt_no = int(row["n"] or 0) + 1 if row is not None else 1
        cur = conn.execute(
            "INSERT INTO browser_receipt_webhook_attempts "
            "(job_id, archive_id, attempt_no, status, http_status, error, "
            " signature, duration_ms, worker_id, started_at, finished_at, "
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                int(job_id) if job_id is not None else None,
                int(archive_id), attempt_no, state,
                int(http_status) if http_status is not None else None,
                (str(error)[:300] if error else None),
                signature, duration,
                (str(worker_id)[:120] if worker_id else None),
                started, finished, now,
            ),
        )
        conn.commit()
        att_id = int(cur.lastrowid)
        stored = conn.execute(
            "SELECT * FROM browser_receipt_webhook_attempts WHERE id = ?",
            (att_id,),
        ).fetchone()
    meta = _attempt_meta(stored) if stored is not None else {
        "id": att_id, "archive_id": int(archive_id), "job_id": job_id,
        "attempt_no": attempt_no, "status": state,
    }
    from backend.core.receipts_worm import WormError, export_attempt_with_policy

    try:
        export_attempt_with_policy(meta)
    except WormError:
        with get_db() as conn:
            conn.execute(
                "DELETE FROM browser_receipt_webhook_attempts WHERE id = ?",
                (att_id,),
            )
            conn.commit()
        raise
    return meta


def list_webhook_attempts(
    archive_id: Optional[int] = None, job_id: Optional[int] = None,
    status: str = "", limit: int = 100,
) -> list[dict[str, Any]]:
    """List webhook delivery attempts newest-first (bounded 1..200)."""
    from backend.core.database import get_db

    bounded = max(1, min(int(limit or 100), 200))
    clauses: list[str] = []
    args: list[Any] = []
    if archive_id is not None:
        clauses.append("archive_id = ?")
        args.append(int(archive_id))
    if job_id is not None:
        clauses.append("job_id = ?")
        args.append(int(job_id))
    status_l = (status or "").strip().lower()
    if status_l:
        if status_l not in ATTEMPT_STATUSES:
            return []
        clauses.append("status = ?")
        args.append(status_l)
    query = "SELECT * FROM browser_receipt_webhook_attempts"
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY id DESC LIMIT ?"
    args.append(bounded)
    with get_db() as conn:
        rows = conn.execute(query, args).fetchall()
    return [_attempt_meta(row) for row in rows]


def webhook_attempt_stats() -> dict[str, Any]:
    """Count webhook delivery attempts by outcome."""
    from backend.core.database import get_db

    counts = {name: 0 for name in ATTEMPT_STATUSES}
    with get_db() as conn:
        rows = conn.execute(
            "SELECT status, COUNT(*) AS n FROM browser_receipt_webhook_attempts "
            "GROUP BY status"
        ).fetchall()
    for row in rows:
        state = str(row["status"] or "")
        if state in counts:
            counts[state] = int(row["n"] or 0)
    return {**counts, "total": sum(counts.values())}


def _latest_job_id_for_archive(archive_id: int) -> Optional[int]:
    from backend.core.database import get_db

    with get_db() as conn:
        row = conn.execute(
            "SELECT id FROM browser_receipt_webhook_jobs "
            "WHERE archive_id = ? ORDER BY id DESC LIMIT 1",
            (int(archive_id),),
        ).fetchone()
    return int(row["id"]) if row is not None else None


def release_webhook_job_lease(job_id: int, *, now: Optional[float] = None) -> None:
    """Release a claimed lease without changing status/attempt metadata."""
    from backend.core.database import get_db

    stamp = time.time() if now is None else float(now)
    with get_db() as conn:
        conn.execute(
            "UPDATE browser_receipt_webhook_jobs SET lease_owner = NULL,"
            " lease_expires_at = NULL, updated_at = ? WHERE id = ?",
            (stamp, int(job_id)),
        )
        conn.commit()


def claim_due_webhook_jobs(
    *, owner: str = "worker", now: Optional[float] = None, limit: int = 20,
    lease_seconds: Optional[float] = None,
) -> list[dict[str, Any]]:
    """Atomically lease due retry jobs to *owner* for one sweep.

    The lease token is ``<owner>:<random>``; rows with an unexpired lease are
    skipped, so crashed workers become claimable again after
    ``JAMBU_RECEIPTS_WEBHOOK_LEASE_SECONDS`` (default 120 s).
    """
    from backend.core.database import get_db

    policy = webhook_retry_policy()
    stamp = time.time() if now is None else float(now)
    bounded = max(1, min(int(limit or 20), 200))
    if lease_seconds is None:
        lease = float(policy["lease_seconds"])
    else:
        lease = max(1.0, min(float(lease_seconds), 3600.0))
    base_owner = str(owner or policy["worker_id"]).strip()[:120] or "worker"
    token = f"{base_owner}:{uuid.uuid4().hex[:12]}"
    with get_db() as conn:
        rows = conn.execute(
            "SELECT id FROM browser_receipt_webhook_jobs "
            "WHERE status IN ('queued', 'retrying') AND next_attempt_at <= ? "
            "AND (lease_expires_at IS NULL OR lease_expires_at <= ?) "
            "ORDER BY next_attempt_at ASC, id ASC LIMIT ?",
            (stamp, stamp, bounded),
        ).fetchall()
        ids = [int(row["id"]) for row in rows]
        if not ids:
            return []
        placeholders = ",".join("?" for _ in ids)
        conn.execute(
            f"UPDATE browser_receipt_webhook_jobs SET lease_owner = ?,"
            f" lease_expires_at = ?, updated_at = ? WHERE id IN ({placeholders})"
            " AND status IN ('queued', 'retrying')"
            " AND (lease_expires_at IS NULL OR lease_expires_at <= ?)",
            (token, stamp + lease, stamp, *ids, stamp),
        )
        conn.commit()
        claimed = conn.execute(
            "SELECT * FROM browser_receipt_webhook_jobs "
            "WHERE lease_owner = ? AND status IN ('queued', 'retrying') "
            "ORDER BY next_attempt_at ASC, id ASC",
            (token,),
        ).fetchall()
    return [_job_meta(row) for row in claimed]


def schedule_webhook_retry(
    archive_id: int, *, error: Optional[str] = None,
    http_status: Optional[int] = None, now: Optional[float] = None,
    dead_letter: bool = False,
) -> dict[str, Any]:
    """Create/update the open retry job for an archive after a failed push.

    Reuses the latest queued/retrying job for the archive so a burst of
    attempts does not fork duplicate deliveries; increments attempts and sets
    exponential ``next_attempt_at`` until ``max_attempts`` then dead_letters.
    """
    from backend.core.database import get_db

    policy = webhook_retry_policy()
    stamp = time.time() if now is None else float(now)
    message = (str(error)[:300] if error else None)
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM browser_receipt_webhook_jobs "
            "WHERE archive_id = ? AND status IN ('queued', 'retrying') "
            "ORDER BY id DESC LIMIT 1",
            (int(archive_id),),
        ).fetchone()
        if row is not None:
            job_id = int(row["id"])
            attempts = int(row["attempts"] or 0) + 1
            max_attempts = int(row["max_attempts"] or policy["max_attempts"])
        else:
            max_attempts = int(policy["max_attempts"])
            attempts = 1
            cur = conn.execute(
                "INSERT INTO browser_receipt_webhook_jobs "
                "(archive_id, status, attempts, max_attempts, next_attempt_at, "
                " last_http_status, last_error, created_at, updated_at) "
                "VALUES (?, 'retrying', ?, ?, ?, ?, ?, ?, ?)",
                (
                    int(archive_id), attempts, max_attempts, stamp,
                    int(http_status) if http_status is not None else None,
                    message, stamp, stamp,
                ),
            )
            job_id = int(cur.lastrowid)
        exhausted = bool(dead_letter) or attempts >= max_attempts
        if exhausted:
            status = "dead_letter"
            next_attempt_at = stamp
        else:
            status = "retrying"
            delay = policy["base_delay_seconds"] * (2 ** max(0, attempts - 1))
            next_attempt_at = stamp + min(delay, policy["max_delay_seconds"])
        conn.execute(
            "UPDATE browser_receipt_webhook_jobs SET status = ?, attempts = ?,"
            " max_attempts = ?, next_attempt_at = ?, last_http_status = ?,"
            " last_error = ?, updated_at = ?, lease_owner = NULL,"
            " lease_expires_at = NULL WHERE id = ?",
            (
                status, attempts, max_attempts, next_attempt_at,
                int(http_status) if http_status is not None else None,
                message, stamp, job_id,
            ),
        )
        conn.commit()
    job = _job_row(job_id)
    return job if job is not None else {
        "id": job_id, "archive_id": int(archive_id), "status": status,
        "attempts": attempts, "max_attempts": max_attempts,
        "next_attempt_at": next_attempt_at, "last_error": message,
    }


def mark_webhook_job_delivered(
    archive_id: int, *, signature: Optional[str] = None,
    now: Optional[float] = None,
) -> int:
    """Mark all non-delivered jobs for an archive as delivered."""
    from backend.core.database import get_db

    stamp = time.time() if now is None else float(now)
    with get_db() as conn:
        cur = conn.execute(
            "UPDATE browser_receipt_webhook_jobs SET status = 'delivered',"
            " delivered_at = ?, updated_at = ?, last_signature = ?,"
            " last_error = NULL, lease_owner = NULL, lease_expires_at = NULL"
            " WHERE archive_id = ? AND status != 'delivered'",
            (stamp, stamp, signature, int(archive_id)),
        )
        conn.commit()
        return max(0, cur.rowcount)


def reset_webhook_job(
    job_id: int, *, now: Optional[float] = None,
) -> Optional[dict[str, Any]]:
    """Reset a job (including dead-letter/delivered) for a fresh retry cycle."""
    from backend.core.database import get_db

    stamp = time.time() if now is None else float(now)
    with get_db() as conn:
        cur = conn.execute(
            "UPDATE browser_receipt_webhook_jobs SET status = 'retrying',"
            " attempts = 0, next_attempt_at = ?, last_error = NULL,"
            " delivered_at = NULL, lease_owner = NULL, lease_expires_at = NULL,"
            " updated_at = ? WHERE id = ?",
            (stamp, stamp, int(job_id)),
        )
        conn.commit()
        if cur.rowcount == 0:
            return None
    return _job_row(int(job_id))


def delete_webhook_job(job_id: int) -> bool:
    """Delete one webhook retry job; False when it did not exist."""
    from backend.core.database import get_db

    with get_db() as conn:
        cur = conn.execute(
            "DELETE FROM browser_receipt_webhook_jobs WHERE id = ?",
            (int(job_id),),
        )
        conn.commit()
        return cur.rowcount > 0


def _dead_letter_job(job_id: int, error: str, now: float) -> None:
    from backend.core.database import get_db

    with get_db() as conn:
        conn.execute(
            "UPDATE browser_receipt_webhook_jobs SET status = 'dead_letter',"
            " last_error = ?, updated_at = ?, lease_owner = NULL,"
            " lease_expires_at = NULL WHERE id = ?",
            (str(error)[:300], now, int(job_id)),
        )
        conn.commit()


async def push_archive_webhook(
    archive_id: int, *, force: bool = False,
    worker_id: Optional[str] = None,
) -> dict[str, Any]:
    """POST one archive snapshot to the configured signed webhook.

    Never raises for transport/HTTP failures: returns a result dict, records
    ``delivered``/``failed`` status + attempt count on the archive, appends a
    per-attempt audit row and creates/updates the durable retry job on
    failure. Raises ``LookupError`` for an unknown archive and
    ``WebhookConfigError`` for invalid/missing configuration when URL set.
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

    started_at = time.time()
    envelope = build_webhook_envelope(archive)
    body = js_dumps(envelope)
    if len(body.encode("utf-8")) > MAX_WEBHOOK_BODY_BYTES:
        error = f"webhook payload exceeds {MAX_WEBHOOK_BODY_BYTES} bytes"
        record_webhook_delivery(archive_id, status="failed", error=error)
        job = schedule_webhook_retry(
            archive_id, error=error, dead_letter=True,
        )
        attempt = record_webhook_attempt(
            archive_id, job_id=job.get("id"), status="failed", error=error,
            started_at=started_at, finished_at=time.time(), worker_id=worker_id,
        )
        return {
            "archive_id": archive_id, "delivered": False, "status": "failed",
            "error": error, "job": job, "attempt": attempt,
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
        job = schedule_webhook_retry(archive_id, error=error)
        attempt = record_webhook_attempt(
            archive_id, job_id=job.get("id"), status="failed", error=error,
            started_at=started_at, finished_at=time.time(), worker_id=worker_id,
        )
        return {
            "archive_id": archive_id, "delivered": False, "status": "failed",
            "error": error, "job": job, "attempt": attempt,
        }
    if 200 <= response.status_code < 300:
        delivered_at = time.time()
        job_id = _latest_job_id_for_archive(archive_id)
        record_webhook_delivery(
            archive_id, status="delivered", signature=signature,
            delivered_at=delivered_at,
        )
        mark_webhook_job_delivered(
            archive_id, signature=signature, now=delivered_at,
        )
        attempt = record_webhook_attempt(
            archive_id, job_id=job_id, status="delivered",
            http_status=response.status_code, signature=signature,
            started_at=started_at, finished_at=delivered_at,
            worker_id=worker_id,
        )
        return {
            "archive_id": archive_id, "delivered": True, "status": "delivered",
            "http_status": response.status_code, "signature": signature,
            "delivered_at": delivered_at, "attempt": attempt,
        }
    error = f"HTTP {response.status_code}: {response.text[:180]}"
    record_webhook_delivery(archive_id, status="failed", error=error)
    job = schedule_webhook_retry(
        archive_id, error=error, http_status=response.status_code,
    )
    attempt = record_webhook_attempt(
        archive_id, job_id=job.get("id"), status="failed",
        http_status=response.status_code, error=error,
        started_at=started_at, finished_at=time.time(), worker_id=worker_id,
    )
    return {
        "archive_id": archive_id, "delivered": False, "status": "failed",
        "http_status": response.status_code, "error": error, "job": job,
        "attempt": attempt,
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


async def process_due_webhook_jobs(
    *, now: Optional[float] = None, limit: int = 20,
    worker_id: Optional[str] = None, lease_seconds: Optional[float] = None,
) -> dict[str, Any]:
    """Lease and deliver due retry jobs; return a sweep summary."""
    policy = webhook_retry_policy()
    stamp = time.time() if now is None else float(now)
    worker = (
        (worker_id or "").strip()
        or (os.environ.get("JAMBU_RECEIPTS_WEBHOOK_WORKER_ID") or "").strip()
        or policy["worker_id"]
    )
    summary: dict[str, Any] = {
        "processed": 0, "delivered": 0, "failed": 0, "dead_lettered": 0,
        "configured": False, "worker_enabled": policy["worker_enabled"],
        "worker": worker, "claimed": 0,
    }
    try:
        config = webhook_config()
    except WebhookConfigError as exc:
        summary["config_error"] = str(exc)
        return summary
    if config is None:
        return summary
    summary["configured"] = True
    bounded = max(1, min(int(limit or 20), 200))
    jobs = claim_due_webhook_jobs(
        owner=worker, now=stamp, limit=bounded, lease_seconds=lease_seconds,
    )
    summary["claimed"] = len(jobs)
    for job in jobs:
        job_id = int(job["id"])
        archive_id = int(job["archive_id"])
        try:
            if get_receipt_archive(archive_id) is None:
                _dead_letter_job(job_id, "receipt archive no longer exists", stamp)
                summary["processed"] += 1
                summary["failed"] += 1
                summary["dead_lettered"] += 1
                continue
            try:
                result = await push_archive_webhook(
                    archive_id, force=True, worker_id=worker,
                )
            except LookupError:
                _dead_letter_job(job_id, "receipt archive no longer exists", stamp)
                summary["processed"] += 1
                summary["failed"] += 1
                summary["dead_lettered"] += 1
                continue
            except Exception as exc:
                error = f"{type(exc).__name__}: {str(exc)[:220]}"
                updated = schedule_webhook_retry(
                    archive_id, error=error, now=stamp,
                )
                summary["processed"] += 1
                summary["failed"] += 1
                if updated.get("status") == "dead_letter":
                    summary["dead_lettered"] += 1
                continue
            summary["processed"] += 1
            if result.get("delivered"):
                summary["delivered"] += 1
            else:
                summary["failed"] += 1
                current = get_webhook_job(job_id)
                if current is not None and current.get("status") == "dead_letter":
                    summary["dead_lettered"] += 1
        finally:
            release_webhook_job_lease(job_id, now=stamp)
    summary["queue"] = webhook_queue_stats()
    summary["attempts"] = webhook_attempt_stats()
    return summary


async def run_webhook_retry_loop(interval: Optional[float] = None) -> None:
    """Background sweep loop registered by the engine lifespan."""
    while True:
        policy = webhook_retry_policy()
        if interval is None and not policy["worker_enabled"]:
            return
        delay = float(interval) if interval is not None else policy["interval_seconds"]
        await asyncio.sleep(max(0.1, delay))
        try:
            summary = await process_due_webhook_jobs()
            if summary.get("processed"):
                log.info(
                    "receipts webhook retry sweep by %s: %s",
                    summary.get("worker"), summary,
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            log.warning("receipts webhook retry sweep failed", exc_info=True)
