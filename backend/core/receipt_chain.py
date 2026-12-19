"""Pure verification of browser-session receipt hash chains.

A browser session records each action as a ``Step`` whose ``step_hash`` is
the SHA-256 of the MeshPay JS-canonical serialization of
``(seq, ts, action, outcome, url, ref, detail, prev_hash)``. This module
recomputes that chain from ``seq`` 1 (genesis ``prev_hash=None``) and, when
provided, checks the expected count, chain head and Merkle root.

It imports only pure helpers, so both the evidence service and tests can use
it without creating a session or touching a database.
"""
from __future__ import annotations

import hashlib
from typing import Any, Mapping, Optional

from backend.decentralized.meshpay import js_dumps, merkle_root

STEP_HASH_FIELDS = (
    "seq", "ts", "action", "outcome", "url", "ref", "detail", "prev_hash",
)

_UNSET: Any = object()


def step_payload(step: Mapping[str, Any]) -> dict[str, Any]:
    """Return the exact fields covered by ``step_hash``."""
    return {key: step.get(key) for key in STEP_HASH_FIELDS}


def compute_step_hash(step: Mapping[str, Any]) -> str:
    """SHA-256 hex of the canonical payload for one step."""
    return hashlib.sha256(
        js_dumps(step_payload(step)).encode("utf-8")
    ).hexdigest()


def verify_receipt_chain(
    steps: Any,
    *,
    expected_head: Any = _UNSET,
    expected_merkle_root: Any = _UNSET,
    expected_count: Any = _UNSET,
) -> dict[str, Any]:
    """Walk a step list from genesis and verify every hash/link plus anchors.

    Returns a machine-readable verdict::

        {
          "valid": bool, "count": int, "checked": int,
          "genesis_hash": str | None, "chain_head": str | None,
          "merkle_root": str | None, "broken_at": int | None,
          "reason": str | None,
          "checks": {"steps": bool, "seq": bool, "prev_hash": bool,
                     "step_hash": bool, "count": bool, "chain_head": bool,
                     "merkle_root": bool},
        }
    """
    checks: dict[str, bool] = {
        "steps": isinstance(steps, (list, tuple)),
        "seq": True,
        "prev_hash": True,
        "step_hash": True,
        "count": True,
        "chain_head": True,
        "merkle_root": True,
    }
    verdict: dict[str, Any] = {
        "valid": False,
        "count": 0,
        "checked": 0,
        "genesis_hash": None,
        "chain_head": None,
        "merkle_root": None,
        "broken_at": None,
        "reason": None,
        "checks": checks,
    }
    if not checks["steps"]:
        verdict["reason"] = "steps is not a list"
        return verdict
    sequence = list(steps)
    verdict["count"] = len(sequence)
    if expected_count is not _UNSET and expected_count != len(sequence):
        checks["count"] = False
        verdict["reason"] = (
            f"count mismatch: expected {expected_count!r}, got {len(sequence)}"
        )

    hashes: list[str] = []
    prev_hash: Optional[str] = None
    for index, raw in enumerate(sequence):
        if not isinstance(raw, Mapping):
            verdict["broken_at"] = index
            verdict["reason"] = f"step {index} is not an object"
            checks["step_hash"] = False
            break
        seq = raw.get("seq")
        if isinstance(seq, bool) or seq != index + 1:
            checks["seq"] = False
            verdict["broken_at"] = index
            verdict["reason"] = (
                f"step {index} seq is {seq!r}, expected {index + 1}"
            )
            break
        if raw.get("prev_hash") != prev_hash:
            checks["prev_hash"] = False
            verdict["broken_at"] = index
            verdict["reason"] = (
                f"step {index} prev_hash does not link to the previous step"
            )
            break
        try:
            expected_hash = compute_step_hash(raw)
        except Exception as exc:  # malformed values in a presented chain
            checks["step_hash"] = False
            verdict["broken_at"] = index
            verdict["reason"] = f"step {index} cannot be hashed: {exc}"
            break
        if raw.get("step_hash") != expected_hash:
            checks["step_hash"] = False
            verdict["broken_at"] = index
            verdict["reason"] = f"step {index} step_hash mismatch"
            break
        hashes.append(expected_hash)
        prev_hash = expected_hash
        verdict["checked"] += 1

    if not hashes and not sequence:
        checks["seq"] = checks["prev_hash"] = checks["step_hash"] = True
    verdict["genesis_hash"] = hashes[0] if hashes else None
    verdict["chain_head"] = hashes[-1] if hashes else None
    if checks["steps"] and all(
        checks[name] for name in ("seq", "prev_hash", "step_hash")
    ):
        try:
            root = merkle_root(hashes)
        except Exception as exc:
            checks["merkle_root"] = False
            verdict["reason"] = f"merkle_root failed: {exc}"
            root = None
        verdict["merkle_root"] = root
        if expected_head is not _UNSET and expected_head != verdict["chain_head"]:
            checks["chain_head"] = False
            if verdict["reason"] is None:
                verdict["reason"] = "chain_head mismatch"
        if (
            expected_merkle_root is not _UNSET
            and expected_merkle_root != verdict["merkle_root"]
        ):
            checks["merkle_root"] = False
            if verdict["reason"] is None:
                verdict["reason"] = "merkle_root mismatch"

    verdict["valid"] = all(checks.values()) and verdict["checked"] == len(sequence)
    if not verdict["valid"] and verdict["reason"] is None:
        verdict["reason"] = next(
            (name for name, ok in checks.items() if not ok), "invalid"
        )
    return verdict


def verify_receipts_view(receipts: Mapping[str, Any]) -> dict[str, Any]:
    """Verify the ``steps`` and anchors in a ``session.receipts()`` dict."""
    steps = receipts.get("steps") if isinstance(receipts, Mapping) else None
    kwargs: dict[str, Any] = {}
    if isinstance(receipts, Mapping):
        if "chain_head" in receipts:
            kwargs["expected_head"] = receipts["chain_head"]
        if "merkle_root" in receipts:
            kwargs["expected_merkle_root"] = receipts["merkle_root"]
        if "count" in receipts:
            kwargs["expected_count"] = receipts["count"]
    return verify_receipt_chain(steps, **kwargs)
