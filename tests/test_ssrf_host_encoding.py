"""
SSRF host-encoding regression corpus (Dec 2026 benchmark finding).

``inet_aton`` spellings — integer, hex, octal, shorthand — all resolve to
real addresses, but ``ipaddress.ip_address`` rejects most of them, so a
guard built on that parser alone waved ``http://2130706433:8001/health``
(= 127.0.0.1, the engine itself) through both ``is_public_url`` and the
egress guard in every mode. These tests pin the corpus from
``docs/BENCHMARK_REPORT_2026.md`` §4.1.
"""

import pytest


class TestDecodeNumericHost:
    def test_integer_form(self):
        from backend.core.security import decode_numeric_ipv4_host
        assert str(decode_numeric_ipv4_host("2130706433")) == "127.0.0.1"
        assert str(decode_numeric_ipv4_host("2852039166")) == "169.254.169.254"
        assert str(decode_numeric_ipv4_host("3232235777")) == "192.168.1.1"

    def test_hex_and_octal_forms(self):
        from backend.core.security import decode_numeric_ipv4_host
        assert str(decode_numeric_ipv4_host("0x7f000001")) == "127.0.0.1"
        assert str(decode_numeric_ipv4_host("0X7F000001")) == "127.0.0.1"
        assert str(decode_numeric_ipv4_host("017700000001")) == "127.0.0.1"
        assert str(decode_numeric_ipv4_host("0300.0250.0001.0001")) == "192.168.1.1"

    def test_shorthand_forms(self):
        from backend.core.security import decode_numeric_ipv4_host
        assert str(decode_numeric_ipv4_host("127.1")) == "127.0.0.1"
        assert str(decode_numeric_ipv4_host("127.0.1")) == "127.0.0.1"
        assert str(decode_numeric_ipv4_host("10.1")) == "10.0.0.1"

    def test_plain_dotted_quad(self):
        from backend.core.security import decode_numeric_ipv4_host
        assert str(decode_numeric_ipv4_host("8.8.8.8")) == "8.8.8.8"

    def test_hostnames_are_not_numeric(self):
        from backend.core.security import decode_numeric_ipv4_host
        assert decode_numeric_ipv4_host("example.com") is None
        assert decode_numeric_ipv4_host("123.example.com") is None
        assert decode_numeric_ipv4_host("a1b2.example.com") is None
        assert decode_numeric_ipv4_host("localhost") is None

    def test_malformed_numeric_forms_raise(self):
        from backend.core.security import decode_numeric_ipv4_host
        for bad in ("999999999999", "0xZZ", "256.1.1.1", "127.16777216", "08.1.1.1"):
            with pytest.raises(ValueError):
                decode_numeric_ipv4_host(bad)


class TestIsPublicUrlEncodings:
    def test_encoded_loopback_and_private_blocked(self):
        from backend.core.security import is_public_url
        for url in (
            "http://2130706433:8001/health",
            "http://127.1/",
            "http://127.0.1/",
            "http://0x7f000001/",
            "http://017700000001/",
            "http://2852039166/latest/meta-data/",
            "http://3232235777/",
            "http://0300.0250.0001.0001/",
            "http://[::ffff:127.0.0.1]/",
        ):
            assert is_public_url(url) is False, url

    def test_cgnat_and_suffix_and_credential_forms_blocked(self):
        from backend.core.security import is_public_url
        for url in (
            "http://100.64.0.1/",
            "http://100.127.255.255/",
            "http://foo.localhost/",
            "http://printer.local/",
            "http://metadata.google.internal/",
            "http://example.com@127.0.0.1/",
            "https://user:pass@example.com/",
        ):
            assert is_public_url(url) is False, url

    def test_public_hosts_still_allowed(self):
        from backend.core.security import is_public_url
        for url in (
            "https://example.com/",
            "https://8.8.8.8/",
            "https://1.1.1.1/",
            "http://172.32.0.1/",   # just outside 172.16/12
            "http://0x08080808/",   # 8.8.8.8 in hex-integer form
            "https://sub.example.co.uk/path?q=1",
        ):
            assert is_public_url(url) is True, url

    def test_malformed_numeric_host_blocked(self):
        from backend.core.security import is_public_url
        assert is_public_url("http://999999999999/") is False


class TestEgressNumericHosts:
    def test_metadata_integer_blocked_in_online_mode(self):
        from backend.core.egress import EgressPolicy
        d = EgressPolicy("online").check_url("http://2852039166/latest/meta-data/")
        assert d.allowed is False
        assert d.reason == "link_local"

    def test_loopback_integer_keeps_loopback_semantics(self):
        # Egress *allows* loopback by design (local dev); the webdata route
        # guard above is the layer that refuses it for untrusted URLs.
        from backend.core.egress import EgressPolicy
        assert EgressPolicy("offline").check_url("http://2130706433:3000/").allowed is True

    def test_malformed_numeric_host_fails_closed(self):
        from backend.core.egress import EgressPolicy
        d = EgressPolicy("online").check_host("999999999999", 80)
        assert d.allowed is False
        assert d.reason == "invalid_host_encoding"


class TestWebdataGuardIntegration:
    def test_guard_refuses_encoded_loopback(self):
        from fastapi import HTTPException

        from backend.routes.webdata import _guard

        for url in ("http://2130706433:8001/health", "http://127.1:8001/health"):
            with pytest.raises(HTTPException) as exc:
                _guard(url)
            assert exc.value.status_code == 400

    def test_extract_endpoint_refuses_encoded_loopback(self, monkeypatch):
        from fastapi.testclient import TestClient

        from backend.core.api_keys import create_api_key
        from backend.engine import app

        raw, _ = create_api_key("ssrf-encoding-tests")
        monkeypatch.delenv("JAMBU_WEBDATA_AUTH", raising=False)
        with TestClient(app, headers={"Authorization": f"Bearer {raw}"}) as client:
            r = client.post("/v1/web/extract",
                            json={"url": "http://2130706433:8001/health"})
            assert r.status_code == 400
