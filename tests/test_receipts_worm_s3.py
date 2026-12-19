"""S3/Object-Lock WORM adapter tests with a fake S3 client."""
from __future__ import annotations

import base64
import hashlib
import json
import sys
from datetime import datetime, timezone

import pytest

from backend.core import database
from backend.core import receipts_archive as archive
from backend.core import receipts_webhook as rw
from backend.core import receipts_worm as worm


def _receipts() -> dict:
    return {
        "session_id": "bs-s3-worm",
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


class FakeClientError(Exception):
    def __init__(self, code: str, status: int = 404):
        self.response = {
            "Error": {"Code": code},
            "ResponseMetadata": {"HTTPStatusCode": status},
        }
        super().__init__(code)


class FakeBody:
    def __init__(self, data: bytes):
        self.data = data

    def read(self) -> bytes:
        return self.data


class FakeS3:
    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.put_calls: list[dict] = []
        self.list_calls: list[dict] = []

    def get_object(self, Bucket: str, Key: str):
        assert Bucket == "my-worm-bucket"
        if Key not in self.objects:
            raise FakeClientError("NoSuchKey")
        return {"Body": FakeBody(self.objects[Key])}

    def put_object(self, **kwargs):
        self.put_calls.append(kwargs)
        self.objects[kwargs["Key"]] = kwargs["Body"]
        return {"ETag": "etag"}

    def list_objects_v2(self, Bucket: str, Prefix: str = "", ContinuationToken=None):
        assert Bucket == "my-worm-bucket"
        self.list_calls.append({"Prefix": Prefix, "ContinuationToken": ContinuationToken})
        keys = sorted(k for k in self.objects if k.startswith(Prefix))
        return {"Contents": [{"Key": k} for k in keys], "IsTruncated": False}


@pytest.fixture
def s3_env(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "s3worm.db"))
    monkeypatch.delenv("JAMBU_RECEIPTS_WORM_DIR", raising=False)
    monkeypatch.delenv("JAMBU_RECEIPTS_WORM_REQUIRED", raising=False)
    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_BACKEND", "s3")
    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_S3_BUCKET", "my-worm-bucket")
    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_S3_PREFIX", "jambu/receipts/")
    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_S3_REGION", "us-west-2")
    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_S3_ENDPOINT_URL", "https://s3.example.test")
    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_S3_ACCESS_KEY_ID", "AKIA-TEST")
    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_S3_SECRET_ACCESS_KEY", "secret-test")
    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_S3_OBJECT_LOCK_MODE", "COMPLIANCE")
    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_S3_RETENTION_DAYS", "30")
    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_S3_KMS_KEY_ID", "arn:aws:kms:test")
    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_S3_USE_SSL", "1")
    fake = FakeS3()
    configs: list[dict] = []

    def fake_make_client(config):
        configs.append(config)
        return fake

    monkeypatch.setattr(worm, "_make_s3_client", fake_make_client)
    return fake, configs


def test_s3_object_lock_archive_attempt_verify_routes_and_retention(s3_env):
    fake, configs = s3_env
    before = datetime.now(timezone.utc)
    meta = archive.archive_receipts("bs-s3-worm", _receipts())
    aid = meta["id"]

    assert len(fake.put_calls) == 1
    put = fake.put_calls[0]
    key = f"jambu/receipts/archives/archive-{aid}.json"
    assert put["Bucket"] == "my-worm-bucket"
    assert put["Key"] == key
    assert put["ContentType"] == "application/json"
    assert put["ObjectLockMode"] == "COMPLIANCE"
    retain = put["ObjectLockRetainUntilDate"]
    assert isinstance(retain, datetime) and retain.tzinfo is not None
    delta_days = (retain - before).total_seconds() / 86400
    assert 29.9 <= delta_days <= 31.0
    assert put["ChecksumSHA256"] == base64.b64encode(
        hashlib.sha256(put["Body"]).digest()
    ).decode("ascii")
    assert put["ServerSideEncryption"] == "aws:kms"
    assert put["SSEKMSKeyId"] == "arn:aws:kms:test"
    assert put["Metadata"]["jambu-worm-schema"] == worm.WORM_SCHEMA
    assert configs[0]["bucket"] == "my-worm-bucket"
    assert configs[0]["region"] == "us-west-2"
    assert configs[0]["endpoint_url"] == "https://s3.example.test"
    assert configs[0]["access_key_id"] == "AKIA-TEST"
    assert configs[0]["secret_access_key"] == "secret-test"
    assert configs[0]["use_ssl"] is True
    envelope = json.loads(put["Body"].decode("utf-8"))
    assert envelope["schema"] == worm.WORM_SCHEMA
    assert envelope["record_type"] == "archive"
    assert envelope["payload"]["receipts"]["steps"][0]["action"] == "navigate"

    # Idempotent identical re-seal; conflicting content is refused.
    again = worm.write_archive_record(archive.get_receipt_archive(aid))
    assert again is not None and again["created"] is False
    assert again["backend"] == "s3"
    assert len(fake.put_calls) == 1
    changed = archive.get_receipt_archive(aid)
    changed["step_count"] = 99
    with pytest.raises(worm.WormError, match="different content"):
        worm.write_archive_record(changed)

    attempt = rw.record_webhook_attempt(
        aid, status="failed", http_status=500, error="receiver down",
        worker_id="worker-s3",
    )
    attempt_key = f"jambu/receipts/attempts/attempt-{attempt['id']}.json"
    assert attempt_key in fake.objects
    assert len(fake.put_calls) == 2
    assert fake.put_calls[1]["ObjectLockMode"] == "COMPLIANCE"

    status = worm.worm_status()
    assert status["enabled"] is True and status["backend"] == "s3"
    assert status["ready"] is True and status["verified"] is True
    assert status["records"] == 2
    assert status["archives"] == 1 and status["attempts"] == 1
    assert status["bucket"] == "my-worm-bucket"
    assert status["prefix"] == "jambu/receipts"
    assert status["object_lock_mode"] == "COMPLIANCE"
    assert status["retention_days"] == 30
    assert status["invalid"] == 0 and status["errors"] == []

    listed = worm.list_worm_records("archive", limit=10)
    assert len(listed) == 1
    assert listed[0]["ok"] is True and listed[0]["backend"] == "s3"
    assert listed[0]["key"] == key
    assert listed[0]["path"] == f"s3://my-worm-bucket/{key}"
    assert listed[0]["record_id"] == f"archive-{aid}"

    # HTTP status/records/explicit seal routes work through the S3 backend.
    from fastapi.testclient import TestClient

    from backend.engine import app

    with TestClient(app) as client:
        api_status = client.get("/browser/receipts/worm/status")
        assert api_status.status_code == 200
        assert api_status.json()["backend"] == "s3"
        assert api_status.json()["records"] == 2
        api_records = client.get(
            "/browser/receipts/worm/records", params={"record_type": "archive"},
        )
        assert api_records.status_code == 200
        assert api_records.json()["enabled"] is True
        assert api_records.json()["count"] == 1
        sealed = client.post(f"/browser/receipts/worm/archives/{aid}")
        assert sealed.status_code == 200
        assert sealed.json()["record"]["backend"] == "s3"
        assert sealed.json()["record"]["created"] is False

    # SQLite delete leaves S3 WORM objects intact; tamper is detected.
    assert archive.delete_receipt_archive(aid) is True
    assert key in fake.objects and attempt_key in fake.objects
    assert worm.worm_status()["verified"] is True
    fake.objects[attempt_key] = b'{"tampered": true}\n'
    tampered = worm.worm_status()
    assert tampered["verified"] is False and tampered["invalid"] == 1
    assert tampered["errors"][0]["filename"] == f"attempt-{attempt['id']}.json"


def test_s3_worm_required_rollback_and_config_errors(s3_env, monkeypatch):
    fake, _ = s3_env

    def failing_put(**kwargs):
        raise RuntimeError("object lock bucket unavailable")

    monkeypatch.setattr(fake, "put_object", failing_put)
    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_REQUIRED", "1")
    with pytest.raises(worm.WormError, match="put_object failed"):
        archive.archive_receipts("bs-s3-fail", _receipts())
    assert archive.list_receipt_archives(session_id="bs-s3-fail") == []

    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_S3_OBJECT_LOCK_MODE", "BAD")
    with pytest.raises(worm.WormError, match="OBJECT_LOCK_MODE"):
        worm.s3_worm_config()
    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_S3_OBJECT_LOCK_MODE", "GOVERNANCE")
    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_S3_BUCKET", "")
    with pytest.raises(worm.WormError, match="S3_BUCKET"):
        worm.s3_worm_config()
    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_S3_BUCKET", "my-worm-bucket")
    monkeypatch.delenv("JAMBU_RECEIPTS_WORM_S3_SECRET_ACCESS_KEY", raising=False)
    with pytest.raises(worm.WormError, match="set together"):
        worm.s3_worm_config()
    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_S3_SECRET_ACCESS_KEY", "secret-test")




def test_make_s3_client_requires_boto3(monkeypatch):

    monkeypatch.setitem(sys.modules, "boto3", None)
    with pytest.raises(worm.WormError, match="boto3 is required"):
        worm._make_s3_client({
            "region": "us-east-1", "use_ssl": True,
            "endpoint_url": None, "access_key_id": None,
            "secret_access_key": None,
        })
