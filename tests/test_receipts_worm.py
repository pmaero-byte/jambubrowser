"""WORM-compatible immutable receipt ledger files: seal, verify, retention."""
from __future__ import annotations

import json
import os
import stat

import pytest

from backend.core import (
    browser_mandates,  # noqa: F401 - ensures schema helpers load
    database,
)
from backend.core import receipts_archive as archive
from backend.core import receipts_webhook as rw
from backend.core import receipts_worm as worm


def _receipts() -> dict:
    return {
        "session_id": "bs-worm",
        "count": 1,
        "steps": [{
            "seq": 1, "ts": 1700000000.0, "action": "navigate",
            "outcome": "ok", "url": "https://example.com/", "ref": None,
            "detail": "", "prev_hash": None, "step_hash": "a" * 64,
        }],
        "chain_valid": True, "verified_from_genesis": True,
        "chain_genesis": "a" * 64, "chain_head": "a" * 64,
        "merkle_root": "a" * 64,
    }


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "worm.db"))
    return tmp_path


def test_worm_archive_and_attempt_records_are_immutable_and_survive_delete(
    tmp_path, monkeypatch, isolated_db,
):
    root = tmp_path / "worm"
    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_DIR", str(root))
    monkeypatch.delenv("JAMBU_RECEIPTS_WORM_REQUIRED", raising=False)

    disabled = worm.verify_worm_ledger(root / "missing")
    assert disabled["enabled"] is True and disabled["records"] == 0
    assert disabled["verified"] is True

    meta = archive.archive_receipts("bs-worm", _receipts())
    aid = meta["id"]
    archive_path = root / "archives" / f"archive-{aid}.json"
    assert archive_path.is_file()
    assert stat.S_IMODE(archive_path.stat().st_mode) & 0o222 == 0
    verified = worm.verify_worm_file(archive_path)
    assert verified["ok"] is True
    assert verified["record_type"] == "archive"
    assert verified["record_id"] == f"archive-{aid}"
    assert verified["archive_id"] == aid
    assert verified["readonly"] is True
    stored = json.loads(archive_path.read_text(encoding="utf-8"))
    assert stored["schema"] == worm.WORM_SCHEMA
    assert stored["payload"]["receipts"]["steps"][0]["action"] == "navigate"

    # Re-sealing identical content is idempotent; changed content is refused.
    again = worm.write_archive_record(archive.get_receipt_archive(aid))
    assert again is not None and again["created"] is False
    changed = archive.get_receipt_archive(aid)
    changed["step_count"] = 99
    with pytest.raises(worm.WormError, match="different content"):
        worm.write_archive_record(changed)

    attempt = rw.record_webhook_attempt(
        aid, status="failed", http_status=500, error="boom",
        worker_id="worker-x", duration_ms=17,
    )
    attempt_path = root / "attempts" / f"attempt-{attempt['id']}.json"
    assert attempt_path.is_file()
    attempt_meta = worm.verify_worm_file(attempt_path)
    assert attempt_meta["ok"] is True
    assert attempt_meta["record_type"] == "webhook_attempt"
    assert attempt_meta["archive_id"] == aid

    status = worm.worm_status()
    assert status["enabled"] is True and status["ready"] is True
    assert status["required"] is False
    assert status["records"] == 2
    assert status["archives"] == 1 and status["attempts"] == 1
    assert status["valid"] == 2 and status["invalid"] == 0
    assert status["writable_files"] == 0
    assert status["verified"] is True

    listed = worm.list_worm_records("archive", limit=10)
    assert len(listed) == 1 and listed[0]["record_id"] == f"archive-{aid}"
    assert len(worm.list_worm_records("webhook_attempt", limit=10)) == 1
    assert worm.list_worm_records("bogus") == []

    # Deleting SQLite retention rows never removes immutable WORM records.
    assert archive.delete_receipt_archive(aid) is True
    assert archive.get_receipt_archive(aid) is None
    assert archive_path.is_file() and attempt_path.is_file()
    after = worm.worm_status()
    assert after["records"] == 2 and after["verified"] is True

    # Tampering with a WORM file is detected by verification.
    os.chmod(attempt_path, 0o644)
    attempt_path.write_text("{\"tampered\": true}\n", encoding="utf-8")
    tampered = worm.verify_worm_file(attempt_path)
    assert tampered["ok"] is False
    assert "schema" in tampered["error"]
    bad = worm.worm_status()
    assert bad["verified"] is False and bad["invalid"] == 1
    assert bad["errors"] and bad["errors"][0]["filename"] == attempt_path.name


def test_worm_required_rolls_back_archive_and_attempt_on_write_failure(
    isolated_db, tmp_path, monkeypatch,
):
    blocked = tmp_path / "not-a-directory"
    blocked.write_text("file", encoding="utf-8")
    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_DIR", str(blocked))
    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_REQUIRED", "1")

    with pytest.raises(worm.WormError, match="WORM directory"):
        archive.archive_receipts("bs-worm-fail", _receipts())
    assert archive.list_receipt_archives(session_id="bs-worm-fail") == []

    # Create an archive without WORM, then make the attempt WORM export fail;
    # the attempt row must roll back when WORM is required.
    monkeypatch.delenv("JAMBU_RECEIPTS_WORM_DIR", raising=False)
    meta = archive.archive_receipts("bs-worm-attempt-fail", _receipts())
    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_DIR", str(blocked))
    with pytest.raises(worm.WormError):
        rw.record_webhook_attempt(meta["id"], status="failed", error="boom")
    assert rw.list_webhook_attempts(archive_id=meta["id"]) == []

    # Best-effort (default) still allows the archive when WORM fails.
    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_REQUIRED", "0")
    meta2 = archive.archive_receipts("bs-worm-best-effort", _receipts())
    assert archive.get_receipt_archive(meta2["id"]) is not None


def test_worm_routes_status_records_explicit_seal_and_unconfigured(
    isolated_db, tmp_path, monkeypatch,
):
    from fastapi.testclient import TestClient

    from backend.engine import app

    monkeypatch.delenv("JAMBU_RECEIPTS_WORM_DIR", raising=False)
    meta = archive.archive_receipts("bs-worm-route", _receipts())
    aid = meta["id"]
    assert not (tmp_path / "worm").exists()

    root = tmp_path / "worm"
    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_DIR", str(root))
    with TestClient(app) as client:
        status = client.get("/browser/receipts/worm/status")
        assert status.status_code == 200
        assert status.json()["enabled"] is True
        assert status.json()["records"] == 0

        sealed = client.post(f"/browser/receipts/worm/archives/{aid}")
        assert sealed.status_code == 200, sealed.text
        record = sealed.json()["record"]
        assert record["record_type"] == "archive"
        assert record["record_id"] == f"archive-{aid}"
        assert sealed.json()["status"]["records"] == 1
        assert sealed.json()["status"]["verified"] is True

        # Re-sealing is idempotent.
        again = client.post(f"/browser/receipts/worm/archives/{aid}")
        assert again.status_code == 200
        assert again.json()["record"]["created"] is False
        assert client.post("/browser/receipts/worm/archives/999999").status_code == 404

        records = client.get(
            "/browser/receipts/worm/records", params={"record_type": "archive"},
        )
        assert records.status_code == 200
        assert records.json()["count"] == 1
        assert records.json()["records"][0]["ok"] is True
        assert client.get(
            "/browser/receipts/worm/records", params={"record_type": "bogus"},
        ).status_code == 422
        assert client.get(
            "/browser/receipts/worm/records", params={"limit": 0},
        ).status_code == 422

        # Let the archive row expire/delete; WORM copy is retained.
        assert client.delete(f"/browser/receipts/archives/{aid}").status_code == 200
        after_delete = client.get("/browser/receipts/worm/status").json()
        assert after_delete["records"] == 1 and after_delete["verified"] is True

    # Unconfigured WORM reports disabled and refuses explicit seal with 409.
    monkeypatch.delenv("JAMBU_RECEIPTS_WORM_DIR", raising=False)
    meta2 = archive.archive_receipts("bs-worm-unconfigured", _receipts())
    with TestClient(app) as client:
        status = client.get("/browser/receipts/worm/status")
        assert status.json()["enabled"] is False
        refused = client.post(f"/browser/receipts/worm/archives/{meta2['id']}")
        assert refused.status_code == 409
        assert refused.json()["detail"]["reason"] == "worm_not_configured"
        assert client.get("/browser/receipts/worm/records").json()["count"] == 0
