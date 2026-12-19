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
