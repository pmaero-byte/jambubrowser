"""Append-only browser receipt archives and SIEM export formats.

Receipts live in a session's memory while it is open. Archiving snapshots the
full chain (steps + chain metadata) into SQLite so it survives session close
and can be exported to a SIEM as NDJSON, CEF or a compact JSON document.
Archives are never rewritten; each row is an immutable snapshot with an
optional link to the signed evidence bundle created from the same state.
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Optional

FORMATS = ("ndjson", "cef", "json")
_MEDIA_TYPES = {
    "ndjson": "application/x-ndjson",
    "cef": "text/plain; charset=utf-8",
    "json": "application/json",
}
_EXTENSIONS = {"ndjson": "ndjson", "cef": "cef", "json": "json"}


def _meta(row: Any) -> dict[str, Any]:
    record = dict(row)
    return {
        "id": record.get("id"),
        "session_id": record.get("session_id"),
        "created_at": record.get("created_at"),
        "step_count": record.get("step_count", 0),
        "chain_valid": bool(record.get("chain_valid")),
        "chain_genesis": record.get("chain_genesis"),
        "chain_head": record.get("chain_head"),
        "merkle_root": record.get("merkle_root"),
        "evidence_bundle_id": record.get("evidence_bundle_id"),
        "anchored": bool(record.get("anchor_signature")),
        "anchor_signature": record.get("anchor_signature"),
        "anchor_cluster": record.get("anchor_cluster"),
        "anchor_transport": record.get("anchor_transport"),
        "anchored_at": record.get("anchored_at"),
        "webhook_status": record.get("webhook_status") or "",
        "webhook_attempts": int(record.get("webhook_attempts") or 0),
        "webhook_error": record.get("webhook_error"),
        "webhook_delivered_at": record.get("webhook_delivered_at"),
        "webhook_signature": record.get("webhook_signature"),
    }


def archive_receipts(
    session_id: str, receipts: dict[str, Any],
    evidence_bundle_id: Optional[int] = None,
) -> dict[str, Any]:
    """Persist an immutable receipts snapshot and return its metadata."""
    from backend.core.database import get_db

    if not isinstance(receipts, dict):
        raise ValueError("receipts must be an object")
    steps = receipts.get("steps") or []
    payload_json = json.dumps(receipts, separators=(",", ":"), ensure_ascii=False)
    now = time.time()
    with get_db() as conn:
        cur = conn.execute(
            "INSERT INTO browser_receipt_archives "
            "(session_id, created_at, step_count, chain_valid, chain_genesis, "
            " chain_head, merkle_root, payload_json, evidence_bundle_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                str(session_id), now, len(steps),
                1 if receipts.get("chain_valid") else 0,
                receipts.get("chain_genesis"), receipts.get("chain_head"),
                receipts.get("merkle_root"), payload_json, evidence_bundle_id,
            ),
        )
        conn.commit()
        archive_id = cur.lastrowid
    prune_receipt_archives()
    row = _archive_row(archive_id)
    meta = _meta(row) if row is not None else {
        "id": archive_id, "session_id": session_id,
    }
    from backend.core.receipts_worm import WormError, export_archive_with_policy

    try:
        export_archive_with_policy({**meta, "receipts": receipts})
    except WormError:
        delete_receipt_archive(archive_id)
        raise
    return meta


def _env_int(name: str, default: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def prune_receipt_archives(now: Optional[float] = None) -> dict[str, Any]:
    """Apply retention (days) and max-row rotation to archived snapshots.

    Env: ``JAMBU_RECEIPTS_ARCHIVE_RETENTION_DAYS`` (default 90, 0 disables
    age expiry), ``JAMBU_RECEIPTS_ARCHIVE_MAX_ROWS`` (default 10000, 0
    disables count rotation). Always keeps the newest rows and returns counts.
    """
    from backend.core.database import get_db

    days = max(0, _env_int("JAMBU_RECEIPTS_ARCHIVE_RETENTION_DAYS", 90))
    max_rows = max(0, _env_int("JAMBU_RECEIPTS_ARCHIVE_MAX_ROWS", 10000))
    cutoff = (time.time() if now is None else float(now)) - days * 86400
    removed_expired = 0
    removed_over = 0
    removed_orphan_jobs = 0
    removed_expired_jobs = 0
    removed_orphan_attempts = 0
    with get_db() as conn:
        if days > 0:
            cur = conn.execute(
                "DELETE FROM browser_receipt_archives WHERE created_at < ?",
                (cutoff,),
            )
            removed_expired = max(0, cur.rowcount)
        if max_rows > 0:
            cur = conn.execute(
                "DELETE FROM browser_receipt_archives WHERE id NOT IN ("
                " SELECT id FROM browser_receipt_archives"
                " ORDER BY created_at DESC, id DESC LIMIT ?)",
                (max_rows,),
            )
            removed_over = max(0, cur.rowcount)
        cur = conn.execute(
            "DELETE FROM browser_receipt_webhook_jobs WHERE archive_id NOT IN ("
            " SELECT id FROM browser_receipt_archives)"
        )
        removed_orphan_jobs = max(0, cur.rowcount)
        cur = conn.execute(
            "DELETE FROM browser_receipt_webhook_attempts WHERE archive_id NOT IN ("
            " SELECT id FROM browser_receipt_archives)"
        )
        removed_orphan_attempts = max(0, cur.rowcount)
        if days > 0:
            cur = conn.execute(
                "DELETE FROM browser_receipt_webhook_jobs WHERE status IN"
                " ('delivered', 'dead_letter') AND updated_at < ?",
                (cutoff,),
            )
            removed_expired_jobs = max(0, cur.rowcount)
        conn.commit()
    return {
        "removed_expired": removed_expired,
        "removed_over_limit": removed_over,
        "removed": removed_expired + removed_over,
        "removed_orphan_jobs": removed_orphan_jobs,
        "removed_expired_jobs": removed_expired_jobs,
        "removed_orphan_attempts": removed_orphan_attempts,
        "retention_days": days,
        "max_rows": max_rows,
    }


def record_webhook_delivery(
    archive_id: int, *, status: str, error: Optional[str] = None,
    signature: Optional[str] = None, delivered_at: Optional[float] = None,
) -> None:
    """Record one webhook push attempt/result on an archive row."""
    from backend.core.database import get_db

    with get_db() as conn:
        conn.execute(
            "UPDATE browser_receipt_archives SET webhook_status = ?,"
            " webhook_attempts = COALESCE(webhook_attempts, 0) + 1,"
            " webhook_error = ?, webhook_delivered_at = ?,"
            " webhook_signature = ? WHERE id = ?",
            (
                str(status)[:32], (str(error)[:300] if error else None),
                delivered_at, signature, int(archive_id),
            ),
        )
        conn.commit()


def _archive_query() -> str:
    return (
        "SELECT a.*, e.anchor_signature, e.anchor_cluster, e.anchor_transport, "
        "e.anchored_at FROM browser_receipt_archives a "
        "LEFT JOIN evidence_bundles e ON e.id = a.evidence_bundle_id "
    )


def _archive_row(archive_id: int):
    from backend.core.database import get_db

    with get_db() as conn:
        return conn.execute(
            _archive_query() + "WHERE a.id = ?", (int(archive_id),),
        ).fetchone()


def get_receipt_archive(archive_id: int) -> Optional[dict[str, Any]]:
    """Return archive metadata plus the decoded receipts snapshot."""
    row = _archive_row(archive_id)
    if row is None:
        return None
    out = _meta(row)
    try:
        out["receipts"] = json.loads(dict(row).get("payload_json") or "{}")
    except ValueError:
        out["receipts"] = {}
    return out


def list_receipt_archives(
    limit: int = 50, session_id: str = "",
) -> list[dict[str, Any]]:
    """List archive metadata newest-first (bounded 1..200)."""
    from backend.core.database import get_db

    bounded = max(1, min(int(limit or 50), 200))
    query = _archive_query()
    args: list[Any] = []
    if session_id:
        query += "WHERE a.session_id = ? "
        args.append(session_id)
    query += "ORDER BY a.created_at DESC, a.id DESC LIMIT ?"
    args.append(bounded)
    with get_db() as conn:
        rows = conn.execute(query, args).fetchall()
    return [_meta(row) for row in rows]


def delete_receipt_archive(archive_id: int) -> bool:
    """Delete one archive row and its webhook jobs; False when absent."""
    from backend.core.database import get_db

    with get_db() as conn:
        cur = conn.execute(
            "DELETE FROM browser_receipt_archives WHERE id = ?",
            (int(archive_id),),
        )
        conn.execute(
            "DELETE FROM browser_receipt_webhook_jobs WHERE archive_id = ?",
            (int(archive_id),),
        )
        conn.execute(
            "DELETE FROM browser_receipt_webhook_attempts WHERE archive_id = ?",
            (int(archive_id),),
        )
        conn.commit()
        return cur.rowcount > 0


def _cef_header(value: Any) -> str:
    text = str(value if value is not None else "")
    return (
        text.replace("\\", "\\\\")
        .replace("|", "\\|")
        .replace("\r", " ")
        .replace("\n", " ")
    )


def _cef_ext(value: Any) -> str:
    text = str(value if value is not None else "")
    return (
        text.replace("\\", "\\\\")
        .replace("=", "\\=")
        .replace("\r", " ")
        .replace("\n", " ")
    )


def receipt_events(receipts: dict[str, Any], session_id: str) -> list[dict[str, Any]]:
    steps = receipts.get("steps") if isinstance(receipts, dict) else None
    steps = steps if isinstance(steps, list) else []
    common = {
        "schema": "jambu.browser.receipt.v1",
        "session_id": str(session_id),
        "chain_valid": bool(receipts.get("chain_valid")),
        "verified_from_genesis": bool(receipts.get("verified_from_genesis")),
        "chain_genesis": receipts.get("chain_genesis"),
        "chain_head": receipts.get("chain_head"),
        "merkle_root": receipts.get("merkle_root"),
        "count": len(steps),
    }
    events: list[dict[str, Any]] = []
    for step in steps:
        if not isinstance(step, dict):
            continue
        events.append({
            **common,
            "event_type": "browser.receipt",
            "seq": step.get("seq"),
            "ts": step.get("ts"),
            "action": step.get("action"),
            "outcome": step.get("outcome"),
            "url": step.get("url"),
            "ref": step.get("ref"),
            "detail": step.get("detail"),
            "step_hash": step.get("step_hash"),
            "prev_hash": step.get("prev_hash"),
        })
    if not events:
        events.append({
            **common,
            "event_type": "browser.chain_summary",
            "seq": 0,
            "ts": receipts.get("created_at") if isinstance(receipts, dict) else None,
            "action": "chain_summary",
            "outcome": "ok" if receipts.get("chain_valid") else "failed",
            "url": "",
            "ref": None,
            "detail": f"{len(steps)} receipt step(s)",
            "step_hash": receipts.get("chain_head"),
            "prev_hash": None,
        })
    return events


def format_siem_export(
    receipts: dict[str, Any], session_id: str, fmt: str = "ndjson",
) -> str:
    """Render receipts as NDJSON, CEF or a JSON document for SIEM ingestion."""
    fmt_l = (fmt or "ndjson").strip().lower()
    if fmt_l not in FORMATS:
        raise ValueError(f"unsupported export format {fmt!r}; use {', '.join(FORMATS)}")
    events = receipt_events(receipts, session_id)
    if fmt_l == "json":
        return json.dumps(
            {
                "schema": "jambu.browser.receipts.v1",
                "session_id": str(session_id),
                "count": len(events),
                "chain_valid": bool(receipts.get("chain_valid")),
                "chain_genesis": receipts.get("chain_genesis"),
                "chain_head": receipts.get("chain_head"),
                "merkle_root": receipts.get("merkle_root"),
                "events": events,
            },
            indent=2, ensure_ascii=False,
        )
    if fmt_l == "ndjson":
        return "".join(
            json.dumps(event, separators=(",", ":"), ensure_ascii=False) + "\n"
            for event in events
        )
    lines = []
    for event in events:
        severity = 1
        outcome = str(event.get("outcome") or "")
        if outcome in ("blocked", "reverted"):
            severity = 5
        elif outcome in ("failed", "error"):
            severity = 8
        ts = event.get("ts")
        rt_ms = int(float(ts) * 1000) if isinstance(ts, (int, float)) else 0
        header = (
            f"CEF:0|Jambubrowser|BrowserRuntime|3.4.0|"
            f"{_cef_header(event.get('action'))}|{_cef_header(outcome)}|{severity}|"
        )
        ext = (
            f"rt={rt_ms} suser={_cef_ext(event.get('session_id'))} "
            f"act={_cef_ext(event.get('action'))} outcome={_cef_ext(outcome)} "
            f"cs1Label=StepHash cs1={_cef_ext(event.get('step_hash'))} "
            f"cs2Label=PrevHash cs2={_cef_ext(event.get('prev_hash'))} "
            f"cs3Label=MerkleRoot cs3={_cef_ext(event.get('merkle_root'))} "
            f"cs4Label=ChainHead cs4={_cef_ext(event.get('chain_head'))} "
            f"cs5Label=Url cs5={_cef_ext(event.get('url'))} "
            f"cs6Label=Ref cs6={_cef_ext(event.get('ref'))} "
            f"msg={_cef_ext(event.get('detail'))}"
        )
        lines.append(header + ext)
    return "\n".join(lines) + ("\n" if lines else "")


def export_media_type(fmt: str) -> str:
    """Media type for a validated export format."""
    return _MEDIA_TYPES.get((fmt or "ndjson").strip().lower(), "text/plain")


def export_extension(fmt: str) -> str:
    """Filename extension for a validated export format."""
    return _EXTENSIONS.get((fmt or "ndjson").strip().lower(), "txt")
