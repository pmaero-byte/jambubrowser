"""Receipts archive + SIEM export tests (NDJSON / CEF / JSON)."""
from __future__ import annotations

import json

import pytest

from backend.core import receipts_archive as archive


def _receipts() -> dict:
    return {
        "session_id": "bs-archive",
        "count": 2,
        "steps": [
            {"seq": 1, "ts": 1700000000.5, "action": "navigate",
             "outcome": "ok", "url": "https://example.com/", "ref": None,
             "detail": "", "prev_hash": None, "step_hash": "a" * 64},
            {"seq": 2, "ts": 1700000001.25, "action": "click|odd",
             "outcome": "blocked", "url": "https://example.com/x",
             "ref": "@e1", "detail": "approval required key=value",
             "prev_hash": "a" * 64, "step_hash": "b" * 64},
        ],
        "chain_valid": True,
        "verified_from_genesis": True,
        "chain_genesis": "a" * 64,
        "chain_head": "b" * 64,
        "merkle_root": "c" * 64,
    }


def test_siem_export_ndjson_json_and_cef():
    receipts = _receipts()
    nd = archive.format_siem_export(receipts, "bs-archive", "ndjson")
    lines = [json.loads(line) for line in nd.splitlines()]
    assert len(lines) == 2
    assert lines[0]["event_type"] == "browser.receipt"
    assert lines[1]["action"] == "click|odd"
    assert lines[1]["outcome"] == "blocked"
    assert lines[1]["merkle_root"] == "c" * 64
    assert lines[1]["step_hash"] == "b" * 64
    assert nd.endswith("\n")

    js = json.loads(archive.format_siem_export(receipts, "bs-archive", "json"))
    assert js["schema"] == "jambu.browser.receipts.v1"
    assert js["chain_valid"] is True and js["count"] == 2
    assert [e["seq"] for e in js["events"]] == [1, 2]

    cef = archive.format_siem_export(receipts, "bs-archive", "cef")
    cef_lines = cef.splitlines()
    assert len(cef_lines) == 2
    assert cef_lines[0].startswith("CEF:0|Jambubrowser|BrowserRuntime|3.4.0|navigate|ok|1|")
    assert "click\\|odd|blocked|5|" in cef_lines[1]
    assert "key\\=value" in cef_lines[1]
    assert "cs1Label=StepHash cs1=" + "b" * 64 in cef_lines[1]
    assert "rt=1700000000500" in cef_lines[0]

    empty = archive.format_siem_export(
        {"steps": [], "chain_valid": True}, "bs-empty", "ndjson",
    )
    event = json.loads(empty)
    assert event["event_type"] == "browser.chain_summary"
    assert event["seq"] == 0

    assert archive.export_media_type("ndjson") == "application/x-ndjson"
    assert archive.export_extension("cef") == "cef"
    with pytest.raises(ValueError, match="unsupported export format"):
        archive.format_siem_export(receipts, "bs-archive", "xml")


def test_archive_crud_and_metadata():
    session_id = "bs-archive-crud"
    saved = archive.archive_receipts(session_id, _receipts(), evidence_bundle_id=99)
    assert saved["session_id"] == session_id
    assert saved["step_count"] == 2
    assert saved["chain_valid"] is True
    assert saved["chain_head"] == "b" * 64
    assert saved["evidence_bundle_id"] == 99
    aid = saved["id"]

    listed = archive.list_receipt_archives(session_id=session_id)
    assert any(row["id"] == aid for row in listed)
    full = archive.get_receipt_archive(aid)
    assert full is not None
    assert full["receipts"]["steps"][1]["action"] == "click|odd"

    assert archive.delete_receipt_archive(aid) is True
    assert archive.get_receipt_archive(aid) is None
    assert archive.delete_receipt_archive(aid) is False


def test_retention_and_max_row_rotation(tmp_path, monkeypatch):
    import sqlite3
    import time

    from backend.core import database

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "archive-retention.db"))
    db_path = str(tmp_path / "archive-retention.db")
    session_id = "bs-retention"
    now = time.time()
    ids = []
    for offset in range(4):
        meta = archive.archive_receipts(session_id, _receipts())
        ids.append(meta["id"])
        stamp = now - offset * 86400 - (60 if offset >= 2 else 0)
        with sqlite3.connect(db_path) as conn:
            conn.execute(
                "UPDATE browser_receipt_archives SET created_at = ? WHERE id = ?",
                (stamp, meta["id"]),
            )
            conn.commit()
    monkeypatch.setenv("JAMBU_RECEIPTS_ARCHIVE_RETENTION_DAYS", "2")
    monkeypatch.setenv("JAMBU_RECEIPTS_ARCHIVE_MAX_ROWS", "10")
    pruned = archive.prune_receipt_archives(now=now)
    assert pruned["removed_expired"] >= 2  # rows 2 and 3 days old expire
    remaining = archive.list_receipt_archives(limit=200, session_id=session_id)
    assert len(remaining) == 2
    # Max-row rotation keeps only the newest rows.
    monkeypatch.setenv("JAMBU_RECEIPTS_ARCHIVE_RETENTION_DAYS", "0")
    monkeypatch.setenv("JAMBU_RECEIPTS_ARCHIVE_MAX_ROWS", "1")
    rotated = archive.prune_receipt_archives(now=now)
    assert rotated["removed_over_limit"] >= 1
    assert len(archive.list_receipt_archives(limit=200, session_id=session_id)) == 1


class _Hook:
    status = 200
    requests: list[dict] = []


def _start_webhook_server():
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("content-length", "0") or 0)
            body = self.rfile.read(length).decode("utf-8")
            _Hook.requests.append({
                "path": self.path, "body": body,
                "headers": {k.lower(): v for k, v in self.headers.items()},
            })
            status = _Hook.status
            payload = json.dumps({"received": status < 300}).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, fmt, *args):  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/hook"


def test_signed_webhook_push_delivery_retry_and_failures(tmp_path, monkeypatch):
    import asyncio
    import json

    from backend.core import database
    from backend.core.receipts_webhook import (
        WebhookConfigError,
        push_archive_webhook,
        sign_webhook_body,
        webhook_config,
    )

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "archive-webhook.db"))
    server, url = _start_webhook_server()
    _Hook.requests = []
    _Hook.status = 200
    try:
        monkeypatch.setenv("JAMBU_RECEIPTS_WEBHOOK_URL", url)
        monkeypatch.setenv("JAMBU_RECEIPTS_WEBHOOK_SECRET", "hook-secret")
        monkeypatch.setenv("JAMBU_RECEIPTS_WEBHOOK_ALLOW_HTTP", "1")
        monkeypatch.delenv("JAMBU_RECEIPTS_WEBHOOK_SECRET_FILE", raising=False)
        cfg = webhook_config()
        assert cfg is not None and cfg["url"] == url
        assert cfg["timeout"] == 10.0

        meta = archive.archive_receipts("bs-webhook", _receipts())
        aid = meta["id"]
        result = asyncio.run(push_archive_webhook(aid))
        assert result["delivered"] is True and result["http_status"] == 200
        assert len(_Hook.requests) == 1
        request = _Hook.requests[0]
        assert request["headers"]["x-jambu-event"] == "browser.receipts.archived"
        assert request["headers"]["x-jambu-archive-id"] == str(aid)
        ts = request["headers"]["x-jambu-timestamp"]
        expected_sig = sign_webhook_body("hook-secret", ts, request["body"])
        assert request["headers"]["x-jambu-signature"] == f"sha256={expected_sig}"
        envelope = json.loads(request["body"])
        assert envelope["schema"] == "jambu.receipts.webhook.v1"
        assert envelope["archive"]["id"] == aid
        assert len(envelope["events"]) == 2

        stored = archive.get_receipt_archive(aid)
        assert stored is not None
        assert stored["webhook_status"] == "delivered"
        assert stored["webhook_attempts"] == 1
        assert stored["webhook_signature"] == expected_sig
        assert stored["webhook_delivered_at"] is not None

        # Cached delivery does not resend unless forced.
        cached = asyncio.run(push_archive_webhook(aid))
        assert cached["cached"] is True and len(_Hook.requests) == 1
        forced = asyncio.run(push_archive_webhook(aid, force=True))
        assert forced["delivered"] is True and len(_Hook.requests) == 2
        assert archive.get_receipt_archive(aid)["webhook_attempts"] == 2

        _Hook.status = 500
        failed = asyncio.run(push_archive_webhook(aid, force=True))
        assert failed["delivered"] is False and failed["http_status"] == 500
        stored = archive.get_receipt_archive(aid)
        assert stored["webhook_status"] == "failed"
        assert "HTTP 500" in stored["webhook_error"]

        # Configuration/security failures are explicit, not silent downgrades.
        monkeypatch.delenv("JAMBU_RECEIPTS_WEBHOOK_SECRET", raising=False)
        with pytest.raises(WebhookConfigError, match="SECRET"):
            webhook_config()
        monkeypatch.setenv("JAMBU_RECEIPTS_WEBHOOK_SECRET", "hook-secret")
        monkeypatch.setenv("JAMBU_RECEIPTS_WEBHOOK_ALLOW_HTTP", "0")
        with pytest.raises(WebhookConfigError, match="https"):
            webhook_config()
        monkeypatch.setenv("JAMBU_RECEIPTS_WEBHOOK_ALLOW_HTTP", "1")
        monkeypatch.setenv("JAMBU_RECEIPTS_WEBHOOK_URL", "http://user:pw@127.0.0.1/hook")
        with pytest.raises(WebhookConfigError, match="credentials"):
            webhook_config()
        monkeypatch.delenv("JAMBU_RECEIPTS_WEBHOOK_URL", raising=False)
        assert webhook_config() is None
        skipped = asyncio.run(push_archive_webhook(aid))
        assert skipped["skipped"] is True

        # A missing secret file is a config error too.
        secret_file = tmp_path / "hook.secret"
        secret_file.write_text("file-secret\n", encoding="utf-8")
        monkeypatch.setenv("JAMBU_RECEIPTS_WEBHOOK_URL", url)
        monkeypatch.delenv("JAMBU_RECEIPTS_WEBHOOK_SECRET", raising=False)
        monkeypatch.setenv("JAMBU_RECEIPTS_WEBHOOK_SECRET_FILE", str(secret_file))
        assert webhook_config()["secret"] == "file-secret"
        monkeypatch.setenv("JAMBU_RECEIPTS_WEBHOOK_SECRET_FILE", str(tmp_path / "missing"))
        with pytest.raises(WebhookConfigError, match="secret file"):
            webhook_config()

        from backend.core.receipts_webhook import maybe_push_archive

        monkeypatch.setenv("JAMBU_RECEIPTS_WEBHOOK_URL", "ftp://bad.example/hook")
        pushed = asyncio.run(maybe_push_archive(meta))
        assert pushed is not None and pushed["delivered"] is False
        assert archive.get_receipt_archive(aid)["webhook_attempts"] >= 4
    finally:
        server.shutdown()
        server.server_close()


def test_webhook_retry_queue_backoff_dead_letter_and_delivery(tmp_path, monkeypatch):
    import asyncio

    from backend.core import database
    from backend.core import receipts_webhook as rw

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "archive-queue.db"))
    server, url = _start_webhook_server()
    _Hook.requests = []
    _Hook.status = 503
    try:
        monkeypatch.setenv("JAMBU_RECEIPTS_WEBHOOK_URL", url)
        monkeypatch.setenv("JAMBU_RECEIPTS_WEBHOOK_SECRET", "hook-secret")
        monkeypatch.setenv("JAMBU_RECEIPTS_WEBHOOK_ALLOW_HTTP", "1")
        monkeypatch.setenv("JAMBU_RECEIPTS_WEBHOOK_RETRY_BASE_SECONDS", "10")
        monkeypatch.setenv("JAMBU_RECEIPTS_WEBHOOK_RETRY_MAX_SECONDS", "25")
        monkeypatch.setenv("JAMBU_RECEIPTS_WEBHOOK_MAX_ATTEMPTS", "3")
        policy = rw.webhook_retry_policy()
        assert policy["max_attempts"] == 3
        assert policy["base_delay_seconds"] == 10.0
        assert policy["max_delay_seconds"] == 25.0

        meta = archive.archive_receipts("bs-queue", _receipts())
        aid = meta["id"]
        t0 = 1_700_000_000.0
        monkeypatch.setattr(rw.time, "time", lambda: t0)
        failed = asyncio.run(rw.push_archive_webhook(aid))
        assert failed["delivered"] is False and failed["http_status"] == 503
        job = failed["job"]
        assert job["status"] == "retrying" and job["attempts"] == 1
        assert job["next_attempt_at"] == t0 + 10
        assert job["last_http_status"] == 503
        assert "HTTP 503" in job["last_error"]
        stats = rw.webhook_queue_stats()
        assert stats["retrying"] == 1 and stats["open"] == 1

        # Not due yet: processor does nothing.
        early = asyncio.run(rw.process_due_webhook_jobs(now=t0 + 9))
        assert early["processed"] == 0 and early["configured"] is True

        # Due and receiver recovered: delivers, marks archive + job delivered.
        _Hook.status = 200
        due = asyncio.run(rw.process_due_webhook_jobs(now=t0 + 10))
        assert due["processed"] == 1 and due["delivered"] == 1
        assert archive.get_receipt_archive(aid)["webhook_status"] == "delivered"
        stored_job = rw.get_webhook_job(job["id"])
        assert stored_job["status"] == "delivered"
        assert stored_job["delivered_at"] is not None
        assert stored_job["last_signature"]

        # Failures back off exponentially and then dead-letter at max_attempts.
        meta2 = archive.archive_receipts("bs-queue-2", _receipts())
        aid2 = meta2["id"]
        _Hook.status = 500
        first = asyncio.run(rw.push_archive_webhook(aid2))
        assert first["job"]["next_attempt_at"] == t0 + 10
        second = asyncio.run(rw.push_archive_webhook(aid2, force=True))
        assert second["job"]["attempts"] == 2
        assert second["job"]["next_attempt_at"] == t0 + 20  # capped backoff 20
        third = asyncio.run(rw.push_archive_webhook(aid2, force=True))
        assert third["job"]["status"] == "dead_letter"
        assert third["job"]["attempts"] == 3
        stats = rw.webhook_queue_stats()
        assert stats["dead_letter"] == 1 and stats["delivered"] == 1
        assert rw.list_webhook_jobs(status="dead_letter")[0]["id"] == third["job"]["id"]
        assert rw.list_webhook_jobs(status="bogus") == []

        # Dead-letter jobs are not picked up by the automatic sweep.
        skipped = asyncio.run(rw.process_due_webhook_jobs(now=t0 + 10_000))
        assert skipped["processed"] == 0

        # Operator requeue resets attempts then delivers.
        reset = rw.reset_webhook_job(third["job"]["id"], now=t0 + 100)
        assert reset["status"] == "retrying" and reset["attempts"] == 0
        _Hook.status = 200
        requeued = asyncio.run(rw.process_due_webhook_jobs(now=t0 + 100))
        assert requeued["processed"] == 1 and requeued["delivered"] == 1
        assert rw.get_webhook_job(third["job"]["id"])["status"] == "delivered"

        # Deleting an archive removes its jobs; unknown jobs return None/False.
        archive.delete_receipt_archive(aid2)
        assert rw.get_webhook_job(third["job"]["id"]) is None
        assert rw.reset_webhook_job(999_999) is None
        assert rw.delete_webhook_job(999_999) is False

        # Worker disabled returns immediately (no polling leak in tests).
        monkeypatch.setenv("JAMBU_RECEIPTS_WEBHOOK_WORKER", "0")
        assert rw.webhook_retry_policy()["worker_enabled"] is False
        asyncio.run(asyncio.wait_for(rw.run_webhook_retry_loop(), timeout=1.0))
    finally:
        server.shutdown()
        server.server_close()


def test_webhook_attempt_history_and_leased_queue_claim(tmp_path, monkeypatch):
    import asyncio

    from backend.core import database
    from backend.core import receipts_webhook as rw

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "archive-attempts.db"))
    server, url = _start_webhook_server()
    _Hook.requests = []
    _Hook.status = 500
    try:
        monkeypatch.setenv("JAMBU_RECEIPTS_WEBHOOK_URL", url)
        monkeypatch.setenv("JAMBU_RECEIPTS_WEBHOOK_SECRET", "hook-secret")
        monkeypatch.setenv("JAMBU_RECEIPTS_WEBHOOK_ALLOW_HTTP", "1")
        monkeypatch.setenv("JAMBU_RECEIPTS_WEBHOOK_RETRY_BASE_SECONDS", "10")
        monkeypatch.setenv("JAMBU_RECEIPTS_WEBHOOK_RETRY_MAX_SECONDS", "25")
        monkeypatch.setenv("JAMBU_RECEIPTS_WEBHOOK_MAX_ATTEMPTS", "3")
        monkeypatch.setenv("JAMBU_RECEIPTS_WEBHOOK_LEASE_SECONDS", "30")
        policy = rw.webhook_retry_policy()
        assert policy["lease_seconds"] == 30.0
        assert policy["worker_id"].startswith("worker-")

        meta = archive.archive_receipts("bs-attempts", _receipts())
        aid = meta["id"]
        t0 = 1_700_000_000.0
        monkeypatch.setattr(rw.time, "time", lambda: t0 + 0.25)

        failed = asyncio.run(rw.push_archive_webhook(aid))
        job = failed["job"]
        attempt = failed["attempt"]
        assert attempt["attempt_no"] == 1
        assert attempt["status"] == "failed"
        assert attempt["http_status"] == 500
        assert "HTTP 500" in attempt["error"]
        assert attempt["job_id"] == job["id"]
        assert attempt["duration_ms"] >= 0
        assert job["next_attempt_at"] == t0 + 0.25 + 10
        assert job["lease_owner"] is None

        history = rw.list_webhook_attempts(archive_id=aid)
        assert len(history) == 1 and history[0]["id"] == attempt["id"]
        assert rw.list_webhook_attempts(archive_id=aid, job_id=job["id"])[0]["id"] == attempt["id"]
        assert rw.list_webhook_attempts(archive_id=aid, status="failed")[0]["id"] == attempt["id"]
        assert rw.list_webhook_attempts(archive_id=aid, status="bogus") == []
        assert rw.webhook_attempt_stats() == {"delivered": 0, "failed": 1, "total": 1}

        # Not due yet -> no claim.
        assert rw.claim_due_webhook_jobs(owner="worker-a", now=t0, limit=5) == []
        due_at = job["next_attempt_at"]
        claimed = rw.claim_due_webhook_jobs(owner="worker-a", now=due_at, limit=5)
        assert len(claimed) == 1
        assert claimed[0]["id"] == job["id"]
        assert claimed[0]["lease_owner"].startswith("worker-a:")
        assert claimed[0]["lease_expires_at"] == due_at + 30
        assert rw.webhook_queue_stats()["leased"] == 1
        # Another worker cannot claim while the lease is active.
        assert rw.claim_due_webhook_jobs(owner="worker-b", now=due_at + 5, limit=5) == []
        # After expiry another worker can reclaim; release clears the lease.
        reclaimed = rw.claim_due_webhook_jobs(
            owner="worker-b", now=due_at + 31, limit=5,
        )
        assert len(reclaimed) == 1
        assert reclaimed[0]["lease_owner"].startswith("worker-b:")
        rw.release_webhook_job_lease(job["id"], now=due_at + 32)
        released = rw.get_webhook_job(job["id"])
        assert released["lease_owner"] is None
        assert released["lease_expires_at"] is None

        # Worker sweep delivers, records attempt with worker_id, clears lease.
        _Hook.status = 200
        sweep_at = due_at + 33
        summary = asyncio.run(rw.process_due_webhook_jobs(
            now=sweep_at, worker_id="worker-c", lease_seconds=30,
        ))
        assert summary["claimed"] == 1
        assert summary["processed"] == 1
        assert summary["delivered"] == 1
        assert summary["worker"] == "worker-c"
        assert summary["attempts"]["delivered"] == 1
        assert summary["attempts"]["failed"] == 1

        latest = rw.list_webhook_attempts(archive_id=aid)
        assert len(latest) == 2
        assert latest[0]["attempt_no"] == 2
        assert latest[0]["status"] == "delivered"
        assert latest[0]["http_status"] == 200
        assert latest[0]["worker_id"] == "worker-c"
        assert latest[0]["job_id"] == job["id"]
        assert latest[0]["signature"]
        assert latest[1]["attempt_no"] == 1 and latest[1]["status"] == "failed"
        done = rw.get_webhook_job(job["id"])
        assert done["status"] == "delivered"
        assert done["lease_owner"] is None and done["lease_expires_at"] is None

        # Deleting the archive removes its delivery audit history too.
        archive.delete_receipt_archive(aid)
        assert rw.list_webhook_attempts(archive_id=aid) == []
        assert rw.webhook_attempt_stats() == {"delivered": 0, "failed": 0, "total": 0}
    finally:
        server.shutdown()
        server.server_close()
