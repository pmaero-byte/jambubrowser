"""Complete receipt-chain verification tests (browser sessions + evidence)."""
from __future__ import annotations

import asyncio
import copy
import json
import subprocess
import sys
from pathlib import Path

from backend.core.receipt_chain import (
    compute_step_hash,
    verify_receipt_chain,
)
from backend.modules.browser_agent import BrowserAgentSession

REPO_ROOT = Path(__file__).resolve().parents[1]
VERIFIER = REPO_ROOT / "scripts" / "verify_evidence_bundle.py"


class _Page:
    def __init__(self):
        self.url = "https://example.com/"

    async def current_url(self):
        return self.url


def _run(coro):
    return asyncio.run(coro)


def _session() -> BrowserAgentSession:
    return BrowserAgentSession("bs-chain", _Page(), allow_domains=["example.com"])


def _run_verifier(path: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(VERIFIER), str(path)],
        capture_output=True, text=True, cwd=str(REPO_ROOT),
    )


def test_receipt_chain_valid_and_rejects_tampering():
    session = _session()
    session._record("navigate", "ok", url="https://example.com/")
    session._record("click", "ok", ref="@e1")
    session._record("type", "blocked", ref="@e2", detail="approval required")
    view = session.receipts()
    assert view["count"] == 3
    assert view["chain_valid"] is True
    assert view["verified_from_genesis"] is True
    assert view["chain_genesis"] == view["steps"][0]["step_hash"]
    assert view["chain_head"] == view["steps"][-1]["step_hash"]
    assert verify_receipt_chain(view["steps"])["valid"] is True

    # Each mutation breaks a specific chain property.
    changed = copy.deepcopy(view["steps"])
    changed[1]["detail"] = "tampered"
    verdict = verify_receipt_chain(changed)
    assert verdict["valid"] is False and verdict["broken_at"] == 1

    dropped = copy.deepcopy(view["steps"][1:])
    verdict = verify_receipt_chain(dropped)
    assert verdict["valid"] is False and verdict["broken_at"] == 0

    broken_link = copy.deepcopy(view["steps"])
    broken_link[2]["prev_hash"] = "0" * 64
    verdict = verify_receipt_chain(broken_link)
    assert verdict["valid"] is False and verdict["broken_at"] == 2

    bad_seq = copy.deepcopy(view["steps"])
    bad_seq[2]["seq"] = 4
    assert verify_receipt_chain(bad_seq)["valid"] is False

    assert verify_receipt_chain(view["steps"], expected_count=2)["valid"] is False
    assert verify_receipt_chain(
        view["steps"], expected_head="0" * 64,
    )["valid"] is False
    assert verify_receipt_chain(
        view["steps"], expected_merkle_root="0" * 64,
    )["valid"] is False
    assert verify_receipt_chain("not-a-list")["valid"] is False


def test_empty_chain_is_valid():
    verdict = verify_receipt_chain([])
    assert verdict["valid"] is True
    assert verdict["count"] == 0 and verdict["chain_head"] is None
    assert verdict["merkle_root"] is None


def test_receipts_keep_genesis_beyond_old_200_step_cap():
    session = _session()
    for index in range(260):
        session._record("ping", "ok", detail=f"step {index}")
    view = session.receipts()
    assert view["count"] == 260
    assert [s["seq"] for s in view["steps"]] == list(range(1, 261))
    assert view["steps"][0]["prev_hash"] is None
    assert view["steps"][0]["step_hash"] == view["chain_genesis"]
    assert view["chain_valid"] is True
    assert view["verified_from_genesis"] is True
    assert view["steps"][-1]["step_hash"] == view["chain_head"]
    # Recompute one step independently to pin the hash contract.
    payload = {k: view["steps"][0][k] for k in (
        "seq", "ts", "action", "outcome", "url", "ref", "detail", "prev_hash",
    )}
    assert view["steps"][0]["step_hash"] == compute_step_hash(payload)


def test_browser_session_bundle_verifies_chain_and_rejects_forged_signed_chain(
    monkeypatch, tmp_path,
):
    monkeypatch.setenv("JAMBU_EVIDENCE_KEY", "22" * 32)
    session = _session()
    session._record("navigate", "ok", url="https://example.com/")
    session._record("click", "ok", ref="@e1")
    from backend.decentralized.evidence import build_bundle, verify_bundle

    bundle = build_bundle(
        "browser_session",
        {"session_id": session.id, "steps": 2},
        session.receipts(),
    )
    result = verify_bundle(bundle)
    assert result["valid"] is True, result
    assert result["checks"]["receipt_chain"] is True

    good = tmp_path / "session.json"
    good.write_text(json.dumps(bundle), encoding="utf-8")
    proc = _run_verifier(good)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "receipt_chain" in proc.stdout and "VALID" in proc.stdout

    # A producer with the signing key that re-signs a truncated/inconsistent
    # chain must still fail the independent chain replay.
    forged_payload = copy.deepcopy(session.receipts())
    forged_payload["steps"] = forged_payload["steps"][-1:]
    forged = build_bundle(
        "browser_session",
        {"session_id": session.id, "steps": 1},
        forged_payload,
    )
    server_verdict = verify_bundle(forged)
    assert server_verdict["valid"] is False
    assert server_verdict["checks"]["signature"] is True
    assert server_verdict["checks"]["receipt_chain"] is False

    bad = tmp_path / "forged.json"
    bad.write_text(json.dumps(forged), encoding="utf-8")
    proc = _run_verifier(bad)
    assert proc.returncode == 1
    assert "[FAIL] receipt_chain" in proc.stdout
    assert "INVALID" in proc.stdout

    # Also reject a step whose hash was altered even if count/head are removed.
    tampered_payload = copy.deepcopy(session.receipts())
    tampered_payload["steps"][0]["outcome"] = "forged"
    tampered = build_bundle(
        "browser_session",
        {"session_id": session.id, "steps": 2},
        tampered_payload,
    )
    assert verify_bundle(tampered)["valid"] is False
    bad2 = tmp_path / "tampered.json"
    bad2.write_text(json.dumps(tampered), encoding="utf-8")
    assert _run_verifier(bad2).returncode == 1


def test_mcp_receipts_render_chain_status_and_full_option(monkeypatch):
    from backend.mcp_tools import _shared
    from backend.mcp_tools.browser_sessions import browser_session_receipts

    steps = [
        {"seq": i, "action": "click", "outcome": "ok", "ref": "@e1",
         "detail": f"step {i}"}
        for i in range(1, 13)
    ]
    view = {
        "count": 12, "steps": steps, "chain_valid": True,
        "verified_from_genesis": True, "chain_genesis": "a" * 64,
        "chain_head": "b" * 64, "merkle_root": "c" * 64,
    }

    async def fake_call(*args, **kwargs):
        return view

    monkeypatch.setattr(_shared, "call_engine", fake_call)
    short = _run(browser_session_receipts("bs-1"))
    assert "VALID from genesis" in short
    assert "showing last 10 of 12" in short
    assert "#2 " not in short and "#12 " in short
    full = _run(browser_session_receipts("bs-1", full=True))
    assert "#1 " in full and "#12 " in full
    assert "showing last 10" not in full


def test_mcp_receipts_reports_invalid_chain(monkeypatch):
    from backend.mcp_tools import _shared
    from backend.mcp_tools.browser_sessions import browser_session_receipts

    async def fake_call(*args, **kwargs):
        return {"count": 0, "steps": [], "chain_valid": False,
                "verified_from_genesis": False, "chain_genesis": None,
                "chain_head": None, "merkle_root": None}

    monkeypatch.setattr(_shared, "call_engine", fake_call)
    out = _run(browser_session_receipts("bs-1"))
    assert "INVALID from genesis" in out


def test_mcp_evidence_tool_signs_verifies_and_renders_bundle(monkeypatch):
    from backend.core.receipt_chain import verify_receipt_chain
    from backend.decentralized.evidence import build_bundle
    from backend.mcp_tools import _shared
    from backend.mcp_tools.browser_sessions import browser_session_evidence

    monkeypatch.setenv("JAMBU_EVIDENCE_KEY", "33" * 32)
    session = _session()
    session._record("navigate", "ok", url="https://example.com/")
    session._record("click", "ok", ref="@e1")
    receipt_log = session.receipts()
    assert verify_receipt_chain(receipt_log["steps"])["valid"] is True
    bundle = build_bundle(
        "browser_session",
        {"session_id": session.id, "steps": 2,
         "allow_domains": session.allow_domains,
         "merkle_root": receipt_log["merkle_root"],
         "chain_head": receipt_log["chain_head"],
         "chain_genesis": receipt_log["chain_genesis"],
         "verified_from_genesis": True},
        receipt_log,
    )
    bundle["id"] = 42

    calls = []

    async def fake_call(method, path, data=None, timeout=None):
        calls.append((method, path, data))
        return bundle

    monkeypatch.setattr(_shared, "call_engine", fake_call)
    short = _run(browser_session_evidence("bs-chain"))
    assert calls == [("POST", "/browser/sessions/bs-chain/evidence", {})]
    assert "id=42" in short
    assert "chain verified from genesis: True" in short
    assert "verification: VALID" in short
    assert "include_payload=true" in short
    full = _run(browser_session_evidence("bs-chain", include_payload=True))
    assert '"kind": "browser_session"' in full
    assert "include_payload=true" not in full

    async def fake_anchor(method, path, data=None, timeout=None):
        calls.append((method, path, data))
        if path.endswith("/evidence"):
            return bundle
        return {
            "bundle_id": 42,
            "payload_hash": bundle["payload_hash"],
            "signature": "mock:anchor-sig",
            "cluster": "mock",
            "transport": "mock",
            "explorer_url": "",
            "anchored": True,
            "bundle": {**bundle, "anchored": True,
                       "anchor_signature": "mock:anchor-sig"},
        }

    calls.clear()
    monkeypatch.setattr(_shared, "call_engine", fake_anchor)
    anchored = _run(browser_session_evidence("bs-chain", anchor=True))
    assert calls[-1][1] == "/browser/sessions/bs-chain/evidence/anchor"
    assert "anchor: transport=mock cluster=mock" in anchored
    assert "offline mock anchor" in anchored
