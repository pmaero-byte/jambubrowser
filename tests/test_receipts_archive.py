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
