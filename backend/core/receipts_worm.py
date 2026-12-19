"""WORM-compatible immutable receipt ledger files.

When ``JAMBU_RECEIPTS_WORM_DIR`` is configured (a local directory on a
WORM/object-lock mount or an append-only filesystem), archive snapshots and
webhook delivery attempts are exported as write-once JSON records:

* exclusive create (``O_CREAT | O_EXCL``) with mode 0444, so an existing file
  is never overwritten; conflicting content raises ``WormError``
* every record carries ``payload_sha256`` of the canonical payload; the
  verifier recomputes it and reports invalid files
* SQLite retention/deletion never removes WORM records, giving independent
  immutable retention/export from the operational database
* ``JAMBU_RECEIPTS_WORM_REQUIRED=1`` makes a failed WORM write fail closed
  (archive/attempt row is rolled back) instead of best-effort logging.

Layout: ``<dir>/archives/archive-<id>.json`` and
``<dir>/attempts/attempt-<id>.json``.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import stat
import time
from pathlib import Path
from typing import Any, Optional

log = logging.getLogger("jambu.receipts_worm")

WORM_SCHEMA = "jambu.receipts.worm.v1"
_RECORD_DIRS = {
    "archive": "archives",
    "webhook_attempt": "attempts",
}


class WormError(RuntimeError):
    """A WORM record could not be written/verified or content conflicted."""


def _truthy(raw: Optional[str]) -> bool:
    return (raw or "").strip().lower() in ("1", "true", "yes", "on")


def worm_dir() -> Optional[Path]:
    """Return the configured WORM directory, or None when disabled."""
    raw = (os.environ.get("JAMBU_RECEIPTS_WORM_DIR") or "").strip()
    return Path(raw).expanduser() if raw else None


def worm_required() -> bool:
    return _truthy(os.environ.get("JAMBU_RECEIPTS_WORM_REQUIRED"))


def _canonical_bytes(value: Any) -> bytes:
    return (
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        + "\n"
    ).encode("utf-8")


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_immutable(path: Path, content: bytes) -> dict[str, Any]:
    """Create *path* once with content; idempotent for identical bytes."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise WormError(f"cannot create WORM directory: {exc}") from exc
    try:
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o444)
    except FileExistsError as exc:
        try:
            existing = path.read_bytes()
        except OSError as read_exc:
            raise WormError(f"cannot read existing WORM record: {read_exc}") from read_exc
        if existing != content:
            raise WormError(
                f"immutable WORM record already exists with different content: {path.name}"
            ) from exc
        return {"created": False, "path": path}
    except OSError as exc:
        raise WormError(f"cannot create immutable WORM record: {exc}") from exc

    write_error: Optional[OSError] = None
    try:
        view = memoryview(content)
        offset = 0
        while offset < len(content):
            written = os.write(fd, view[offset:])
            if written <= 0:
                raise OSError("short write to WORM record")
            offset += written
        os.fsync(fd)
    except OSError as exc:
        write_error = exc
    finally:
        try:
            os.close(fd)
        except OSError:
            log.debug("closing WORM file descriptor failed", exc_info=True)
    if write_error is not None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            log.warning("could not remove partial WORM record %s", path, exc_info=True)
        raise WormError(f"cannot write WORM record: {write_error}") from write_error
    try:
        os.chmod(path, 0o444)
    except OSError:
        log.warning("could not chmod WORM record read-only %s", path, exc_info=True)
    return {"created": True, "path": path}


def _record_path(root: Path, record_type: str, record_id: str) -> Path:
    subdir = _RECORD_DIRS.get(record_type)
    if subdir is None:
        raise WormError(f"unsupported WORM record type: {record_type!r}")
    return root / subdir / f"{record_id}.json"


def _write_record(
    record_type: str, record_id: str, archive_id: Optional[int],
    payload: dict[str, Any], *, created_at: Optional[float] = None,
    root: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    base = root if root is not None else worm_dir()
    if base is None:
        return None
    payload_hash = _sha256_hex(_canonical_bytes(payload).rstrip(b"\n"))
    envelope = {
        "schema": WORM_SCHEMA,
        "record_type": record_type,
        "record_id": str(record_id),
        "archive_id": int(archive_id) if archive_id is not None else None,
        "created_at": float(created_at if created_at is not None else time.time()),
        "payload_sha256": payload_hash,
        "payload": payload,
    }
    content = _canonical_bytes(envelope)
    path = _record_path(base, record_type, str(record_id))
    written = _write_immutable(path, content)
    return {
        "record_type": record_type,
        "record_id": str(record_id),
        "archive_id": envelope["archive_id"],
        "path": str(path),
        "payload_sha256": payload_hash,
        "file_sha256": _sha256_hex(content),
        "created": bool(written["created"]),
        "immutable": True,
    }


def write_archive_record(
    archive: dict[str, Any], *, root: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    """Write one archive snapshot as an immutable WORM record."""
    archive_id = archive.get("id")
    if not isinstance(archive_id, int):
        raise WormError("archive record requires an integer id")
    payload = dict(archive)
    return _write_record(
        "archive", f"archive-{archive_id}", archive_id, payload,
        created_at=archive.get("created_at"), root=root,
    )


def write_attempt_record(
    attempt: dict[str, Any], *, root: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    """Write one webhook delivery attempt as an immutable WORM record."""
    attempt_id = attempt.get("id")
    if not isinstance(attempt_id, int):
        raise WormError("attempt record requires an integer id")
    payload = dict(attempt)
    return _write_record(
        "webhook_attempt", f"attempt-{attempt_id}", attempt.get("archive_id"),
        payload, created_at=attempt.get("created_at"), root=root,
    )


def export_archive_with_policy(archive: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Write archive WORM record honoring ``WORM_REQUIRED`` (raise on required)."""
    root = worm_dir()
    if root is None:
        return None
    try:
        return write_archive_record(archive, root=root)
    except WormError:
        if worm_required():
            raise
        log.warning("WORM archive export failed (best-effort)", exc_info=True)
        return None


def export_attempt_with_policy(attempt: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Write attempt WORM record honoring ``WORM_REQUIRED`` (raise on required)."""
    root = worm_dir()
    if root is None:
        return None
    try:
        return write_attempt_record(attempt, root=root)
    except WormError:
        if worm_required():
            raise
        log.warning("WORM attempt export failed (best-effort)", exc_info=True)
        return None


def verify_worm_file(path: Path) -> dict[str, Any]:
    """Verify one WORM JSON file's schema and payload hash."""
    base: dict[str, Any] = {"path": str(path), "filename": path.name}
    try:
        raw = path.read_bytes()
        record = json.loads(raw.decode("utf-8"))
        if not isinstance(record, dict):
            raise ValueError("record is not a JSON object")
        schema = record.get("schema")
        record_type = record.get("record_type")
        record_id = record.get("record_id")
        payload = record.get("payload")
        if schema != WORM_SCHEMA:
            raise ValueError(f"unexpected schema: {schema!r}")
        if record_type not in _RECORD_DIRS:
            raise ValueError(f"unexpected record_type: {record_type!r}")
        if not isinstance(record_id, str) or not record_id:
            raise ValueError("missing record_id")
        if not isinstance(payload, dict):
            raise ValueError("payload is not an object")
        expected = _sha256_hex(_canonical_bytes(payload).rstrip(b"\n"))
        if expected != record.get("payload_sha256"):
            raise ValueError("payload_sha256 mismatch")
        mode = stat.S_IMODE(path.stat().st_mode)
        return {
            **base,
            "ok": True,
            "error": None,
            "record_type": record_type,
            "record_id": record_id,
            "archive_id": record.get("archive_id"),
            "created_at": record.get("created_at"),
            "payload_sha256": expected,
            "file_sha256": _sha256_hex(raw),
            "size": len(raw),
            "readonly": not bool(mode & 0o222),
        }
    except Exception as exc:  # malformed record is reported, never raised on read
        return {
            **base,
            "ok": False,
            "error": f"{type(exc).__name__}: {str(exc)[:200]}",
        }


def _iter_record_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for subdir in _RECORD_DIRS.values():
        directory = root / subdir
        if not directory.is_dir():
            continue
        try:
            files.extend(
                path for path in directory.iterdir()
                if path.is_file() and path.name.endswith(".json")
            )
        except OSError:
            log.debug("could not list WORM directory %s", directory, exc_info=True)
    return files


def verify_worm_ledger(root: Optional[Path] = None) -> dict[str, Any]:
    """Verify every WORM record under *root* and return counts/errors."""
    base = root if root is not None else worm_dir()
    if base is None:
        return {
            "enabled": False,
            "records": 0,
            "archives": 0,
            "attempts": 0,
            "valid": 0,
            "invalid": 0,
            "writable_files": 0,
            "verified": True,
            "errors": [],
        }
    files = _iter_record_files(base)
    archives = attempts = valid = invalid = writable = 0
    errors: list[dict[str, Any]] = []
    for path in files:
        result = verify_worm_file(path)
        if result.get("ok"):
            valid += 1
            if result.get("record_type") == "archive":
                archives += 1
            elif result.get("record_type") == "webhook_attempt":
                attempts += 1
            if not result.get("readonly"):
                writable += 1
        else:
            invalid += 1
            if len(errors) < 20:
                errors.append({"filename": path.name, "error": result.get("error")})
    return {
        "enabled": True,
        "records": len(files),
        "archives": archives,
        "attempts": attempts,
        "valid": valid,
        "invalid": invalid,
        "writable_files": writable,
        "verified": invalid == 0,
        "errors": errors,
    }


def worm_status() -> dict[str, Any]:
    """Operator-facing WORM config + verification summary (no secrets)."""
    root = worm_dir()
    status = verify_worm_ledger(root)
    return {
        **status,
        "required": worm_required(),
        "dir": str(root) if root is not None else None,
        "ready": bool(root is not None and root.is_dir()),
    }


def list_worm_records(
    record_type: str = "", limit: int = 100, *, verify: bool = True,
    root: Optional[Path] = None,
) -> list[dict[str, Any]]:
    """List WORM record files (newest filename order, bounded 1..200)."""
    base = root if root is not None else worm_dir()
    if base is None:
        return []
    bounded = max(1, min(int(limit or 100), 200))
    kind = (record_type or "").strip().lower()
    if kind and kind not in _RECORD_DIRS:
        return []
    dirs = [kind] if kind else list(_RECORD_DIRS)
    files: list[Path] = []
    for record_kind in dirs:
        directory = base / _RECORD_DIRS[record_kind]
        if not directory.is_dir():
            continue
        try:
            files.extend(
                path for path in directory.iterdir()
                if path.is_file() and path.name.endswith(".json")
            )
        except OSError:
            log.debug("could not list WORM directory %s", directory, exc_info=True)
    files.sort(key=lambda p: (p.stat().st_mtime, p.name), reverse=True)
    out: list[dict[str, Any]] = []
    for path in files[:bounded]:
        if verify:
            out.append(verify_worm_file(path))
        else:
            out.append({"path": str(path), "filename": path.name})
    return out
