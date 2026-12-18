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
