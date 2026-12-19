"""Env-gated live-service integration tests for Redis, AWS KMS and CAPTCHA.

Each test skips unless its live environment variables are provided (see
.github/workflows/live-services.yml for expected secrets/variables). These
tests exercise real production clients/endpoints instead of local fakes.
"""
from __future__ import annotations

import json
import os
import uuid
import warnings

import pytest


def test_live_redis_rate_limiting_and_replay():
    """Exercise Redis RESP2 throttling and replay claims against live Redis."""
    url = (os.environ.get("JAMBU_LIVE_REDIS_URL") or "").strip()
    if not url:
        pytest.skip("set JAMBU_LIVE_REDIS_URL to a live Redis-compatible URL")
    from backend.core.redis_rate_limit import RedisRateLimitBackend

    prefix = f"jambu-live-test:{uuid.uuid4().hex}:"
    first = RedisRateLimitBackend(url=url, prefix=prefix, timeout=5.0)
    second = RedisRateLimitBackend(url=url, prefix=prefix, timeout=5.0)
    scope = f"live-{uuid.uuid4().hex}"
    ip = f"203.0.113.{uuid.uuid4().int % 200 + 1}"
    assert first.check(scope, ip, 2, 30) == (True, 0)
    assert second.check(scope, ip, 2, 30) == (True, 0)
    allowed, retry = first.check(scope, ip, 2, 30)
    assert allowed is False and 1 <= retry <= 30
    claim_key = f"{prefix}captcha:live"
    assert first.claim_once(claim_key, 30) is True
    assert second.claim_once(claim_key, 30) is False


def test_live_aws_kms_signing_and_secret_roundtrip(monkeypatch):
    """Create/sign with RSA KMS key and encrypt/decrypt with symmetric CMK."""
    symmetric_key_id = (
        os.environ.get("JAMBU_LIVE_AWS_KMS_KEY_ID") or ""
    ).strip()
    if not symmetric_key_id:
        pytest.skip("set JAMBU_LIVE_AWS_KMS_KEY_ID to a symmetric AWS KMS CMK")
    try:
        import boto3  # noqa: F401 - require optional dependency for live lane
    except ImportError:
        pytest.skip("install optional boto3 package to run live AWS KMS tests")
    import pyjwt
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding

    from backend.core import key_provider as kp

    region = (
        os.environ.get("JAMBU_LIVE_AWS_KMS_REGION")
        or os.environ.get("AWS_REGION")
        or os.environ.get("AWS_DEFAULT_REGION") or ""
    ).strip()
    endpoint = (
        os.environ.get("JAMBU_LIVE_AWS_KMS_ENDPOINT_URL")
        or os.environ.get("AWS_ENDPOINT_URL") or ""
    ).strip()
    timeout = (os.environ.get("JAMBU_LIVE_AWS_KMS_TIMEOUT") or "10").strip()
    monkeypatch.setenv("JAMBU_OAUTH_KEY_PROVIDER", "aws-kms")
    monkeypatch.setenv(
        "JAMBU_OAUTH_KEY_PROVIDER_AWS_KMS_KEY_ID", symmetric_key_id,
    )
    monkeypatch.setenv("JAMBU_OAUTH_KEY_PROVIDER_TIMEOUT", timeout)
    if region:
        monkeypatch.setenv(
            "JAMBU_OAUTH_KEY_PROVIDER_AWS_KMS_REGION", region,
        )
    if endpoint:
        monkeypatch.setenv(
            "JAMBU_OAUTH_KEY_PROVIDER_AWS_KMS_ENDPOINT_URL", endpoint,
        )
    kp.reset_key_provider_cache()
    provider = kp.AwsKmsKeyProvider()
    key_ref = None
    try:
        kid, key_ref, jwk = provider.create_rsa_signing_key()
        assert kid.startswith("jambu-") and jwk["kid"] == kid
        assert key_ref.startswith("arn:")
        payload = b"jambu-live-kms-signing-test"
        signature = provider.sign_rs256(
            key_ref=key_ref, kid=kid, signing_input=payload,
        )
        public_key = pyjwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(jwk))
        public_key.verify(
            signature, payload, padding.PKCS1v15(), hashes.SHA256(),
        )
        token1 = provider.encrypt_secret(
            "live-secret-value", context="live:test",
        )
        token2 = provider.encrypt_secret(
            "live-secret-value", context="live:test",
        )
        assert token1 != token2
        assert provider.decrypt_secret(
            token1, context="live:test",
        ) == "live-secret-value"
        with pytest.raises(kp.KeyProviderError, match="AWS KMS decrypt failed"):
            provider.decrypt_secret(token1, context="live:wrong-context")
    finally:
        if key_ref and os.environ.get("JAMBU_LIVE_AWS_KMS_KEEP_KEYS") != "1":
            try:
                provider._get_client().schedule_key_deletion(
                    KeyId=key_ref, PendingWindowInDays=7,
                )
            except Exception as exc:  # noqa: BLE001 - cleanup best effort
                warnings.warn(
                    f"could not schedule deletion for AWS KMS key "
                    f"{key_ref}: {exc}", RuntimeWarning,
                )
        kp.reset_key_provider_cache()


def test_live_captcha_siteverify_endpoint(monkeypatch):
    """Exercise built-in HTTP CAPTCHA siteverify against a live provider."""
    provider_name = (
        os.environ.get("JAMBU_LIVE_CAPTCHA_PROVIDER") or ""
    ).strip()
    site_key = (os.environ.get("JAMBU_LIVE_CAPTCHA_SITE_KEY") or "").strip()
    secret = (os.environ.get("JAMBU_LIVE_CAPTCHA_SECRET") or "").strip()
    if not (provider_name and site_key and secret):
        pytest.skip(
            "set JAMBU_LIVE_CAPTCHA_PROVIDER/SITE_KEY/SECRET for live "
            "CAPTCHA siteverify"
        )
    from backend.core import captcha as cap

    monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_PROVIDER", provider_name)
    monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_SITE_KEY", site_key)
    monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_SECRET", secret)
    monkeypatch.setenv(
        "JAMBU_OAUTH_CAPTCHA_TIMEOUT",
        (os.environ.get("JAMBU_LIVE_CAPTCHA_TIMEOUT") or "10").strip(),
    )
    verify_url = (
        os.environ.get("JAMBU_LIVE_CAPTCHA_VERIFY_URL") or ""
    ).strip()
    if verify_url:
        monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_VERIFY_URL", verify_url)
    if (
        verify_url.startswith("http://")
        or os.environ.get("JAMBU_LIVE_CAPTCHA_ALLOW_HTTP") == "1"
    ):
        monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_ALLOW_HTTP", "1")
    for live_name, oauth_name in (
        (
            "JAMBU_LIVE_CAPTCHA_EXPECTED_HOSTNAME",
            "JAMBU_OAUTH_CAPTCHA_EXPECTED_HOSTNAME",
        ),
        (
            "JAMBU_LIVE_CAPTCHA_EXPECTED_ACTION",
            "JAMBU_OAUTH_CAPTCHA_EXPECTED_ACTION",
        ),
        (
            "JAMBU_LIVE_CAPTCHA_MIN_SCORE",
            "JAMBU_OAUTH_CAPTCHA_MIN_SCORE",
        ),
    ):
        value = (os.environ.get(live_name) or "").strip()
        if value:
            monkeypatch.setenv(oauth_name, value)
    verifier = cap.captcha_from_env()
    assert verifier is not None
    widget = cap.render_captcha(verifier)
    assert "data-sitekey=" in widget
    assert cap.verify_captcha(
        verifier, "jambu-live-invalid-captcha-token",
    ) is False
    valid_token = (
        os.environ.get("JAMBU_LIVE_CAPTCHA_VALID_TOKEN") or ""
    ).strip()
    if valid_token:
        assert cap.verify_captcha(verifier, valid_token) is True


def test_live_jwks_idp_verification(monkeypatch, tmp_path):
    """Fetch a real OIDC/JWKS document, verify cache persistence and token."""
    url = (os.environ.get("JAMBU_LIVE_JWKS_URL") or "").strip()
    if not url:
        pytest.skip("set JAMBU_LIVE_JWKS_URL to a live OIDC/JWKS endpoint")
    from backend.core import mandate_actor_auth as auth

    issuer = (os.environ.get("JAMBU_LIVE_JWKS_ISSUER") or "").strip()
    audience = (os.environ.get("JAMBU_LIVE_JWKS_AUDIENCE") or "").strip()
    algorithms = (os.environ.get("JAMBU_LIVE_JWKS_ALGORITHMS") or "").strip()
    token = (os.environ.get("JAMBU_LIVE_ACTOR_TOKEN") or "").strip()
    cache_file = tmp_path / "live-jwks-cache.json"
    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_AUTH", "jwks")
    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_JWKS_URL", url)
    monkeypatch.setenv("JAMBU_MANDATE_ACTOR_JWKS_CACHE_FILE", str(cache_file))
    monkeypatch.delenv("JAMBU_MANDATE_ACTOR_JWKS_FILE", raising=False)
    monkeypatch.delenv("JAMBU_MANDATE_ACTOR_JWKS_JSON", raising=False)
    if issuer:
        monkeypatch.setenv("JAMBU_MANDATE_ACTOR_JWKS_ISSUER", issuer)
    if audience:
        monkeypatch.setenv("JAMBU_MANDATE_ACTOR_JWKS_AUDIENCE", audience)
    else:
        monkeypatch.delenv("JAMBU_MANDATE_ACTOR_JWKS_AUDIENCE", raising=False)
    if algorithms:
        monkeypatch.setenv("JAMBU_MANDATE_ACTOR_JWKS_ALGORITHMS", algorithms)
    auth._JWKS_CACHE.clear()
    document = auth.load_jwks()
    assert isinstance(document.get("keys"), list) and document["keys"]
    assert any(isinstance(k, dict) and k.get("kty") for k in document["keys"])
    assert cache_file.is_file()
    cached = json.loads(cache_file.read_text(encoding="utf-8"))
    assert url in cached and cached[url]["jwks"]["keys"]
    assert cached[url]["expires_at"] > 0
    if hasattr(os, "stat"):
        assert os.stat(cache_file).st_mode & 0o077 == 0

    # Simulate a fresh process: clear memory cache and forbid network; the
    # persistent file cache must satisfy the next load.
    auth._JWKS_CACHE.clear()

    def fail_fetch(target):
        raise AssertionError(f"expected persistent cache hit for {target}")

    monkeypatch.setattr(auth, "_fetch_jwks_url", fail_fetch)
    assert auth.load_jwks()["keys"] == document["keys"]

    if token:
        claims = auth.resolve_actor_claims(actor_token=token)
        assert claims["mode"] == "jwks"
        assert claims["actor"]


def test_live_s3_object_lock_worm(tmp_path, monkeypatch):
    """Write immutable archive/attempt records to a real S3 Object-Lock bucket."""
    bucket = (os.environ.get("JAMBU_LIVE_S3_WORM_BUCKET") or "").strip()
    if not bucket:
        pytest.skip("set JAMBU_LIVE_S3_WORM_BUCKET to an Object-Lock-enabled S3 bucket")
    try:
        import boto3
    except ImportError:
        pytest.skip("install optional boto3 package to run live S3 WORM tests")
    from backend.core import database
    from backend.core import receipts_archive as archive
    from backend.core import receipts_webhook as rw
    from backend.core import receipts_worm as worm

    base_prefix = (os.environ.get("JAMBU_LIVE_S3_WORM_PREFIX") or "jambu-live-worm").strip()
    prefix = f"{base_prefix.strip('/')}/run-{uuid.uuid4().hex[:12]}"
    region = (
        os.environ.get("JAMBU_LIVE_S3_WORM_REGION")
        or os.environ.get("AWS_REGION")
        or os.environ.get("AWS_DEFAULT_REGION") or ""
    ).strip()
    endpoint = (
        os.environ.get("JAMBU_LIVE_S3_WORM_ENDPOINT_URL")
        or os.environ.get("AWS_ENDPOINT_URL") or ""
    ).strip()
    mode = (
        os.environ.get("JAMBU_LIVE_S3_WORM_OBJECT_LOCK_MODE") or "GOVERNANCE"
    ).strip().upper()
    retention_days = (
        os.environ.get("JAMBU_LIVE_S3_WORM_RETENTION_DAYS") or "1"
    ).strip()
    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_BACKEND", "s3")
    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_S3_BUCKET", bucket)
    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_S3_PREFIX", prefix)
    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_S3_OBJECT_LOCK_MODE", mode)
    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_S3_RETENTION_DAYS", retention_days)
    monkeypatch.setenv("JAMBU_RECEIPTS_WORM_REQUIRED", "1")
    if region:
        monkeypatch.setenv("JAMBU_RECEIPTS_WORM_S3_REGION", region)
    else:
        monkeypatch.delenv("JAMBU_RECEIPTS_WORM_S3_REGION", raising=False)
    if endpoint:
        monkeypatch.setenv("JAMBU_RECEIPTS_WORM_S3_ENDPOINT_URL", endpoint)
    else:
        monkeypatch.delenv("JAMBU_RECEIPTS_WORM_S3_ENDPOINT_URL", raising=False)
    monkeypatch.delenv("JAMBU_RECEIPTS_WORM_S3_ACCESS_KEY_ID", raising=False)
    monkeypatch.delenv("JAMBU_RECEIPTS_WORM_S3_SECRET_ACCESS_KEY", raising=False)
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "live-s3-worm.db"))

    receipts = {
        "session_id": "bs-live-s3-worm", "count": 1,
        "steps": [{
            "seq": 1, "ts": 1700000000.0, "action": "navigate",
            "outcome": "ok", "url": "https://example.com/", "ref": None,
            "detail": "", "prev_hash": None, "step_hash": "a" * 64,
        }],
        "chain_valid": True, "verified_from_genesis": True,
        "chain_genesis": "a" * 64, "chain_head": "a" * 64,
        "merkle_root": "a" * 64,
    }
    meta = archive.archive_receipts("bs-live-s3-worm", receipts)
    aid = meta["id"]
    attempt = rw.record_webhook_attempt(
        aid, status="failed", http_status=500, error="live lane check",
        worker_id="live-s3-test",
    )
    archive_key = f"{prefix}/archives/archive-{aid}.json"
    attempt_key = f"{prefix}/attempts/attempt-{attempt['id']}.json"
    client_kwargs = {}
    if region:
        client_kwargs["region_name"] = region
    if endpoint:
        client_kwargs["endpoint_url"] = endpoint
    client = boto3.client("s3", **client_kwargs)
    head = client.head_object(
        Bucket=bucket, Key=archive_key, ChecksumMode="ENABLED",
    )
    assert head.get("ObjectLockMode") == mode
    retain_until = head.get("ObjectLockRetainUntilDate")
    assert retain_until is not None
    assert head.get("Metadata", {}).get("jambu-worm-schema") == worm.WORM_SCHEMA
    assert head.get("ContentLength", 0) > 0
    verified_archive = worm.verify_worm_object(client, bucket, archive_key)
    assert verified_archive["ok"] is True
    assert verified_archive["record_type"] == "archive"
    verified_attempt = worm.verify_worm_object(client, bucket, attempt_key)
    assert verified_attempt["ok"] is True
    assert verified_attempt["record_type"] == "webhook_attempt"

    status = worm.worm_status()
    assert status["enabled"] is True and status["backend"] == "s3"
    assert status["verified"] is True and status["invalid"] == 0
    assert status["archives"] >= 1 and status["attempts"] >= 1
    assert status["bucket"] == bucket and status["object_lock_mode"] == mode

    # Identical re-seal is idempotent; conflicting content is refused.
    again = worm.write_archive_record(archive.get_receipt_archive(aid))
    assert again is not None and again["created"] is False
    changed = archive.get_receipt_archive(aid)
    changed["step_count"] = 99
    with pytest.raises(worm.WormError, match="different content"):
        worm.write_archive_record(changed)
