"""WORM-compatible immutable receipt ledger files (directory or S3 Object Lock).

Two storage backends are supported (``JAMBU_RECEIPTS_WORM_BACKEND=dir|s3``;
auto-detected from configured env when unset):

* ``dir`` — ``JAMBU_RECEIPTS_WORM_DIR`` on a local/WORM-mounted filesystem.
  Records are created exclusively (``O_CREAT|O_EXCL``) with mode 0444; an
  existing file is never overwritten and conflicting content raises
  ``WormError``.
* ``s3`` — ``JAMBU_RECEIPTS_WORM_S3_BUCKET`` with optional prefix/endpoint,
  credentials chain, KMS SSE and Object Lock mode/retention. Objects are
  written once after a head/get existence check with ``ObjectLockMode`` +
  ``ObjectLockRetainUntilDate`` + ``ChecksumSHA256``; identical re-seal is
  idempotent, conflicting content raises ``WormError``.

Every record is a canonical ``jambu.receipts.worm.v1`` envelope carrying
``payload_sha256`` of the canonical payload. SQLite retention/deletion never
removes WORM records. ``JAMBU_RECEIPTS_WORM_REQUIRED=1`` makes a failed WORM
write fail closed (archive/attempt row rolled back) instead of best-effort.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import stat
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

log = logging.getLogger("jambu.receipts_worm")

WORM_SCHEMA = "jambu.receipts.worm.v1"
_RECORD_DIRS = {
    "archive": "archives",
    "webhook_attempt": "attempts",
}
_OBJECT_LOCK_MODES = ("GOVERNANCE", "COMPLIANCE")


class WormError(RuntimeError):
    """A WORM record could not be written/verified or content conflicted."""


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


def worm_dir() -> Optional[Path]:
    """Return the configured filesystem WORM directory, or None when unset."""
    raw = (os.environ.get("JAMBU_RECEIPTS_WORM_DIR") or "").strip()
    return Path(raw).expanduser() if raw else None


def worm_backend() -> Optional[str]:
    """Resolve ``dir`` / ``s3`` / None (disabled) WORM backend."""
    raw = (os.environ.get("JAMBU_RECEIPTS_WORM_BACKEND") or "").strip().lower()
    if raw:
        if raw in ("dir", "filesystem", "fs"):
            return "dir"
        if raw in ("s3", "object-lock", "object_lock"):
            return "s3"
        raise WormError(f"unsupported JAMBU_RECEIPTS_WORM_BACKEND: {raw!r}")
    if (os.environ.get("JAMBU_RECEIPTS_WORM_S3_BUCKET") or "").strip():
        return "s3"
    if (os.environ.get("JAMBU_RECEIPTS_WORM_DIR") or "").strip():
        return "dir"
    return None


def worm_required() -> bool:
    return _truthy(os.environ.get("JAMBU_RECEIPTS_WORM_REQUIRED"))


def _canonical_bytes(value: Any) -> bytes:
    return (
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        + "\n"
    ).encode("utf-8")


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _build_envelope(
    record_type: str, record_id: str, archive_id: Optional[int],
    payload: dict[str, Any], created_at: Optional[float],
) -> tuple[dict[str, Any], bytes, str]:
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
    return envelope, content, payload_hash


# ---------------------------------------------------------------------------
# Filesystem backend
# ---------------------------------------------------------------------------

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


def _write_dir_record(
    root: Path, record_type: str, record_id: str, archive_id: Optional[int],
    envelope: dict[str, Any], content: bytes, payload_hash: str,
) -> dict[str, Any]:
    path = _record_path(root, record_type, str(record_id))
    written = _write_immutable(path, content)
    return {
        "record_type": record_type,
        "record_id": str(record_id),
        "archive_id": envelope["archive_id"],
        "backend": "dir",
        "path": str(path),
        "key": None,
        "payload_sha256": payload_hash,
        "file_sha256": _sha256_hex(content),
        "created": bool(written["created"]),
        "immutable": True,
    }


# ---------------------------------------------------------------------------
# S3 / Object Lock backend
# ---------------------------------------------------------------------------

def s3_worm_config() -> dict[str, Any]:
    """Validate/resolve S3 Object-Lock WORM settings from env."""
    bucket = (os.environ.get("JAMBU_RECEIPTS_WORM_S3_BUCKET") or "").strip()
    if not bucket:
        raise WormError(
            "JAMBU_RECEIPTS_WORM_S3_BUCKET is required for the s3 WORM backend",
        )
    prefix = (os.environ.get("JAMBU_RECEIPTS_WORM_S3_PREFIX") or "jambubrowser/receipts").strip()
    prefix = prefix.strip("/")
    mode = (os.environ.get("JAMBU_RECEIPTS_WORM_S3_OBJECT_LOCK_MODE") or "GOVERNANCE").strip().upper()
    if mode not in _OBJECT_LOCK_MODES:
        raise WormError(
            f"JAMBU_RECEIPTS_WORM_S3_OBJECT_LOCK_MODE must be one of "
            f"{', '.join(_OBJECT_LOCK_MODES)}, got {mode!r}",
        )
    retention_days = _env_int(
        "JAMBU_RECEIPTS_WORM_S3_RETENTION_DAYS", 365, 1, 36500,
    )
    access_key = (os.environ.get("JAMBU_RECEIPTS_WORM_S3_ACCESS_KEY_ID") or "").strip()
    secret_key = (os.environ.get("JAMBU_RECEIPTS_WORM_S3_SECRET_ACCESS_KEY") or "").strip()
    if bool(access_key) != bool(secret_key):
        raise WormError(
            "JAMBU_RECEIPTS_WORM_S3_ACCESS_KEY_ID and "
            "JAMBU_RECEIPTS_WORM_S3_SECRET_ACCESS_KEY must be set together",
        )
    return {
        "bucket": bucket,
        "prefix": prefix,
        "region": (os.environ.get("JAMBU_RECEIPTS_WORM_S3_REGION") or "us-east-1").strip(),
        "endpoint_url": (os.environ.get("JAMBU_RECEIPTS_WORM_S3_ENDPOINT_URL") or "").strip() or None,
        "access_key_id": access_key or None,
        "secret_access_key": secret_key or None,
        "use_ssl": _truthy(os.environ.get("JAMBU_RECEIPTS_WORM_S3_USE_SSL", "1")),
        "object_lock_mode": mode,
        "retention_days": retention_days,
        "kms_key_id": (os.environ.get("JAMBU_RECEIPTS_WORM_S3_KMS_KEY_ID") or "").strip() or None,
        "sse": (os.environ.get("JAMBU_RECEIPTS_WORM_S3_SSE") or "").strip() or None,
    }


def _make_s3_client(config: dict[str, Any]):
    """Create a boto3 S3 client (monkeypatched in tests)."""
    try:
        import boto3
    except ImportError as exc:
        raise WormError(
            "boto3 is required for the S3 WORM adapter (install jambu[kms] or boto3)",
        ) from exc
    kwargs: dict[str, Any] = {
        "region_name": config["region"],
        "use_ssl": bool(config["use_ssl"]),
    }
    if config.get("endpoint_url"):
        kwargs["endpoint_url"] = config["endpoint_url"]
    if config.get("access_key_id"):
        kwargs["aws_access_key_id"] = config["access_key_id"]
        kwargs["aws_secret_access_key"] = config["secret_access_key"]
    return boto3.client("s3", **kwargs)


def _s3_key(config: dict[str, Any], record_type: str, record_id: str) -> str:
    subdir = _RECORD_DIRS.get(record_type)
    if subdir is None:
        raise WormError(f"unsupported WORM record type: {record_type!r}")
    prefix = config["prefix"]
    base = f"{prefix}/" if prefix else ""
    return f"{base}{subdir}/{record_id}.json"


def _s3_not_found(exc: Exception) -> bool:
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        code = str((response.get("Error") or {}).get("Code") or "")
        status = str((response.get("ResponseMetadata") or {}).get("HTTPStatusCode") or "")
        if code in ("404", "NoSuchKey", "NotFound") or status == "404":
            return True
    return False


def _s3_get_object(client: Any, bucket: str, key: str) -> Optional[bytes]:
    try:
        response = client.get_object(Bucket=bucket, Key=key)
    except Exception as exc:
        if _s3_not_found(exc):
            return None
        raise WormError(f"S3 get_object failed for {key}: {exc}") from exc
    body = (response or {}).get("Body")
    try:
        if hasattr(body, "read"):
            data = body.read()
        else:
            data = bytes(body or b"")
    except Exception as exc:
        raise WormError(f"S3 get_object body read failed for {key}: {exc}") from exc
    return data if isinstance(data, bytes) else bytes(data or b"")


def _s3_put_immutable(
    client: Any, config: dict[str, Any], key: str, content: bytes,
) -> dict[str, Any]:
    existing = _s3_get_object(client, config["bucket"], key)
    if existing is not None:
        if existing != content:
            raise WormError(
                f"immutable S3 WORM object already exists with different content: {key}"
            )
        return {"created": False, "retain_until": None}
    retain_until = datetime.now(timezone.utc) + timedelta(
        days=int(config["retention_days"]),
    )
    kwargs: dict[str, Any] = {
        "Bucket": config["bucket"],
        "Key": key,
        "Body": content,
        "ContentType": "application/json",
        "ObjectLockMode": config["object_lock_mode"],
        "ObjectLockRetainUntilDate": retain_until,
        "ChecksumSHA256": base64.b64encode(
            hashlib.sha256(content).digest()
        ).decode("ascii"),
        "Metadata": {
            "jambu-worm-schema": WORM_SCHEMA,
            "jambu-worm-sha256": _sha256_hex(content),
        },
    }
    if config.get("kms_key_id"):
        kwargs["ServerSideEncryption"] = "aws:kms"
        kwargs["SSEKMSKeyId"] = config["kms_key_id"]
    elif config.get("sse"):
        kwargs["ServerSideEncryption"] = config["sse"]
    try:
        client.put_object(**kwargs)
    except Exception as exc:
        raise WormError(f"S3 put_object failed for {key}: {exc}") from exc
    return {"created": True, "retain_until": retain_until.isoformat()}


def _write_s3_record(
    config: dict[str, Any], record_type: str, record_id: str,
    envelope: dict[str, Any], content: bytes, payload_hash: str,
) -> dict[str, Any]:
    client = _make_s3_client(config)
    key = _s3_key(config, record_type, record_id)
    written = _s3_put_immutable(client, config, key, content)
    return {
        "record_type": record_type,
        "record_id": str(record_id),
        "archive_id": envelope["archive_id"],
        "backend": "s3",
        "bucket": config["bucket"],
        "key": key,
        "uri": f"s3://{config['bucket']}/{key}",
        "path": None,
        "payload_sha256": payload_hash,
        "file_sha256": _sha256_hex(content),
        "created": bool(written["created"]),
        "immutable": True,
        "object_lock_mode": config["object_lock_mode"],
        "object_lock_retain_until": written["retain_until"],
        "kms_key_id": config.get("kms_key_id"),
    }


# ---------------------------------------------------------------------------
# Record writing / policy hooks
# ---------------------------------------------------------------------------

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


def _write_record(
    record_type: str, record_id: str, archive_id: Optional[int],
    payload: dict[str, Any], *, created_at: Optional[float] = None,
    root: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    envelope, content, payload_hash = _build_envelope(
        record_type, record_id, archive_id, payload, created_at,
    )
    if root is not None:
        return _write_dir_record(
            root, record_type, record_id, archive_id, envelope, content,
            payload_hash,
        )
    backend = worm_backend()
    if backend is None:
        return None
    if backend == "dir":
        directory = worm_dir()
        if directory is None:
            raise WormError(
                "JAMBU_RECEIPTS_WORM_DIR is required for the dir WORM backend",
            )
        return _write_dir_record(
            directory, record_type, record_id, archive_id, envelope, content,
            payload_hash,
        )
    config = s3_worm_config()
    return _write_s3_record(
        config, record_type, record_id, envelope, content, payload_hash,
    )


def export_archive_with_policy(archive: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Write archive WORM record honoring ``WORM_REQUIRED`` (raise on required)."""
    try:
        if worm_backend() is None:
            return None
        return write_archive_record(archive)
    except WormError:
        if worm_required():
            raise
        log.warning("WORM archive export failed (best-effort)", exc_info=True)
        return None


def export_attempt_with_policy(attempt: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Write attempt WORM record honoring ``WORM_REQUIRED`` (raise on required)."""
    try:
        if worm_backend() is None:
            return None
        return write_attempt_record(attempt)
    except WormError:
        if worm_required():
            raise
        log.warning("WORM attempt export failed (best-effort)", exc_info=True)
        return None


# ---------------------------------------------------------------------------
# Verification / listing / status
# ---------------------------------------------------------------------------

def _verify_record_bytes(raw: bytes) -> dict[str, Any]:
    try:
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
        return {
            "ok": True,
            "error": None,
            "record_type": record_type,
            "record_id": record_id,
            "archive_id": record.get("archive_id"),
            "created_at": record.get("created_at"),
            "payload_sha256": expected,
            "file_sha256": _sha256_hex(raw),
            "size": len(raw),
        }
    except Exception as exc:  # malformed record is reported, never raised on read
        return {
            "ok": False,
            "error": f"{type(exc).__name__}: {str(exc)[:200]}",
        }


def verify_worm_file(path: Path) -> dict[str, Any]:
    """Verify one filesystem WORM JSON file's schema and payload hash."""
    base: dict[str, Any] = {
        "backend": "dir", "path": str(path), "filename": path.name,
    }
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return {**base, "ok": False, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
    result = _verify_record_bytes(raw)
    if result.get("ok"):
        mode = stat.S_IMODE(path.stat().st_mode)
        result["readonly"] = not bool(mode & 0o222)
    return {**base, **result}


def verify_worm_object(
    client: Any, bucket: str, key: str,
) -> dict[str, Any]:
    """Verify one S3 WORM JSON object's schema and payload hash."""
    base: dict[str, Any] = {
        "backend": "s3",
        "bucket": bucket,
        "key": key,
        "path": f"s3://{bucket}/{key}",
        "filename": key.rsplit("/", 1)[-1],
    }
    try:
        raw = _s3_get_object(client, bucket, key)
    except WormError as exc:
        return {**base, "ok": False, "error": str(exc)[:300]}
    if raw is None:
        return {**base, "ok": False, "error": "NoSuchKey"}
    result = _verify_record_bytes(raw)
    result["readonly"] = True  # Object Lock retention protects the object
    return {**base, **result}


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


def _summarize_results(results: list[dict[str, Any]]) -> dict[str, Any]:
    archives = attempts = valid = invalid = writable = 0
    errors: list[dict[str, Any]] = []
    for result in results:
        if result.get("ok"):
            valid += 1
            if result.get("record_type") == "archive":
                archives += 1
            elif result.get("record_type") == "webhook_attempt":
                attempts += 1
            if result.get("backend") == "dir" and not result.get("readonly"):
                writable += 1
        else:
            invalid += 1
            if len(errors) < 20:
                errors.append({
                    "filename": result.get("filename"),
                    "key": result.get("key"),
                    "error": result.get("error"),
                })
    return {
        "records": len(results),
        "archives": archives,
        "attempts": attempts,
        "valid": valid,
        "invalid": invalid,
        "writable_files": writable,
        "verified": invalid == 0,
        "errors": errors,
    }


def _verify_ledger_dir(root: Optional[Path]) -> dict[str, Any]:
    if root is None:
        return {
            "enabled": False, "backend": None, "records": 0, "archives": 0,
            "attempts": 0, "valid": 0, "invalid": 0, "writable_files": 0,
            "verified": True, "errors": [],
        }
    files = _iter_record_files(root)
    summary = _summarize_results([verify_worm_file(path) for path in files])
    return {"enabled": True, "backend": "dir", **summary}


def _s3_list_keys(
    client: Any, bucket: str, prefix: str,
) -> list[str]:
    keys: list[str] = []
    token: Optional[str] = None
    while True:
        kwargs: dict[str, Any] = {"Bucket": bucket, "Prefix": prefix}
        if token:
            kwargs["ContinuationToken"] = token
        try:
            response = client.list_objects_v2(**kwargs)
        except Exception as exc:
            raise WormError(
                f"S3 list_objects_v2 failed for prefix {prefix!r}: {exc}"
            ) from exc
        for item in (response or {}).get("Contents") or []:
            key = item.get("Key")
            if isinstance(key, str) and key.endswith(".json"):
                keys.append(key)
        if not (response or {}).get("IsTruncated"):
            break
        token = (response or {}).get("NextContinuationToken")
        if not token:
            break
    return keys


def _s3_prefix(config: dict[str, Any], record_type: str) -> str:
    prefix = config["prefix"]
    base = f"{prefix}/" if prefix else ""
    return f"{base}{_RECORD_DIRS[record_type]}/"


def _verify_ledger_s3(config: dict[str, Any]) -> dict[str, Any]:
    client = _make_s3_client(config)
    bucket = config["bucket"]
    keys: list[str] = []
    for record_type in _RECORD_DIRS:
        keys.extend(
            _s3_list_keys(client, bucket, _s3_prefix(config, record_type))
        )
    summary = _summarize_results(
        [verify_worm_object(client, bucket, key) for key in keys]
    )
    return {"enabled": True, "backend": "s3", **summary}


def verify_worm_ledger(root: Optional[Path] = None) -> dict[str, Any]:
    """Verify every WORM record and return counts/errors.

    Passing *root* forces the filesystem backend (used by tests/tools);
    otherwise the configured backend (``dir``/``s3``/None) is dispatched.
    """
    if root is not None:
        return _verify_ledger_dir(root)
    backend = worm_backend()
    if backend is None:
        return _verify_ledger_dir(None)
    if backend == "dir":
        directory = worm_dir()
        if directory is None:
            raise WormError(
                "JAMBU_RECEIPTS_WORM_DIR is required for the dir WORM backend",
            )
        return _verify_ledger_dir(directory)
    return _verify_ledger_s3(s3_worm_config())


def _disabled_status() -> dict[str, Any]:
    return {
        "enabled": False,
        "backend": None,
        "required": worm_required(),
        "ready": False,
        "records": 0,
        "archives": 0,
        "attempts": 0,
        "valid": 0,
        "invalid": 0,
        "writable_files": 0,
        "verified": True,
        "errors": [],
        "dir": None,
    }


def worm_status() -> dict[str, Any]:
    """Operator-facing WORM config + verification summary (no secrets)."""
    try:
        backend = worm_backend()
    except WormError as exc:
        return {**_disabled_status(), "verified": False, "error": str(exc)}
    if backend is None:
        return _disabled_status()
    if backend == "dir":
        directory = worm_dir()
        if directory is None:
            return {**_disabled_status(), "verified": False,
                    "error": "JAMBU_RECEIPTS_WORM_DIR is required"}
        try:
            ledger = _verify_ledger_dir(directory)
        except WormError as exc:
            ledger = {**_disabled_status(), "enabled": True, "backend": "dir",
                      "verified": False, "error": str(exc)}
        return {
            **ledger,
            "required": worm_required(),
            "dir": str(directory),
            "ready": directory.is_dir(),
        }
    try:
        config = s3_worm_config()
    except WormError as exc:
        return {
            **_disabled_status(), "enabled": True, "backend": "s3",
            "verified": False, "error": str(exc),
        }
    try:
        ledger = _verify_ledger_s3(config)
    except WormError as exc:
        ledger = {**_disabled_status(), "enabled": True, "backend": "s3",
                  "verified": False, "error": str(exc)}
    return {
        **ledger,
        "required": worm_required(),
        "dir": None,
        "ready": True,
        "bucket": config["bucket"],
        "prefix": config["prefix"],
        "object_lock_mode": config["object_lock_mode"],
        "retention_days": config["retention_days"],
    }


def _list_dir_records(
    base: Path, kind: str, bounded: int, verify: bool,
) -> list[dict[str, Any]]:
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
            out.append({"backend": "dir", "path": str(path), "filename": path.name})
    return out


def _list_s3_records(
    config: dict[str, Any], kind: str, bounded: int, verify: bool,
) -> list[dict[str, Any]]:
    client = _make_s3_client(config)
    bucket = config["bucket"]
    dirs = [kind] if kind else list(_RECORD_DIRS)
    keys: list[str] = []
    for record_kind in dirs:
        keys.extend(
            _s3_list_keys(client, bucket, _s3_prefix(config, record_kind))
        )
    keys.sort(reverse=True)
    out: list[dict[str, Any]] = []
    for key in keys[:bounded]:
        if verify:
            out.append(verify_worm_object(client, bucket, key))
        else:
            out.append({
                "backend": "s3", "bucket": bucket, "key": key,
                "filename": key.rsplit("/", 1)[-1],
                "path": f"s3://{bucket}/{key}",
            })
    return out


def list_worm_records(
    record_type: str = "", limit: int = 100, *, verify: bool = True,
    root: Optional[Path] = None,
) -> list[dict[str, Any]]:
    """List WORM record files/objects (bounded 1..200)."""
    bounded = max(1, min(int(limit or 100), 200))
    kind = (record_type or "").strip().lower()
    if kind and kind not in _RECORD_DIRS:
        return []
    if root is not None:
        return _list_dir_records(root, kind, bounded, verify)
    backend = worm_backend()
    if backend is None:
        return []
    if backend == "dir":
        directory = worm_dir()
        if directory is None:
            raise WormError(
                "JAMBU_RECEIPTS_WORM_DIR is required for the dir WORM backend",
            )
        return _list_dir_records(directory, kind, bounded, verify)
    return _list_s3_records(s3_worm_config(), kind, bounded, verify)
