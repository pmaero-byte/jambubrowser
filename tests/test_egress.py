"""Tests for the single egress policy and the air-gapped browser modes."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from backend.core import egress
from backend.core.egress import (
    EgressBlocked,
    EgressMode,
    EgressPolicy,
    GuardedAsyncTransport,
)
from backend.modules.browser_debug import NetworkPolicy


def run(coro):
    return asyncio.run(coro)


class TestModes:
    def test_offline_allows_loopback_only(self):
        p = EgressPolicy("offline")
        assert p.check_url("http://127.0.0.1:3000/").allowed
        assert p.check_url("http://localhost:8001/").allowed
        assert not p.check_url("http://192.168.1.10/").allowed
        assert p.check_url("http://192.168.1.10/").reason == "offline"
        assert not p.check_url("https://example.com/").allowed
        assert p.check_url("https://example.com/").reason == "offline"

    def test_local_allows_private_but_not_public(self):
        p = EgressPolicy("local")
        assert p.check_url("http://127.0.0.1:3000/").allowed
        assert p.check_url("http://10.1.2.3/").allowed
        assert p.check_url("http://172.16.0.5/").allowed
        assert not p.check_url("https://example.com/").allowed
        assert p.check_url("https://example.com/").reason == "local_only"

    def test_online_allows_public(self):
        p = EgressPolicy("online")
        assert p.check_url("https://example.com/").allowed
        assert p.check_url("http://127.0.0.1:3000/").allowed

    def test_metadata_and_link_local_are_blocked_in_every_mode(self):
        for mode in ("offline", "local", "online"):
            p = EgressPolicy(mode)
            assert not p.check_url("http://169.254.169.254/latest/meta-data/").allowed
            assert not p.check_url("http://metadata.google.internal/").allowed

    def test_dns_alias_to_private_is_not_public(self, monkeypatch):
        p = EgressPolicy("local")
        monkeypatch.setattr(
            p, "_resolve",
            lambda host, port: ["10.0.0.7"] if host == "app.internal" else [],
        )
        assert p.check_url("http://app.internal:3000/").allowed
        offline = EgressPolicy("offline")
        monkeypatch.setattr(
            offline, "_resolve", lambda host, port: ["10.0.0.7"],
        )
        assert not offline.check_url("http://app.internal:3000/").allowed

    def test_unresolvable_fails_closed_in_private_modes(self, monkeypatch):
        p = EgressPolicy("offline")
        monkeypatch.setattr(p, "_resolve", lambda host, port: [])
        assert not p.check_url("https://does-not-resolve.invalid/").allowed
        assert p.check_url("https://does-not-resolve.invalid/").reason == "unresolvable"

    def test_env_default_and_override(self, monkeypatch):
        monkeypatch.delenv("JAMBU_EGRESS_MODE", raising=False)
        monkeypatch.delenv("JAMBU_ALLOW_INTERNET", raising=False)
        egress.reset_mode()
        assert egress.current_mode() is EgressMode.OFFLINE
        monkeypatch.setenv("JAMBU_ALLOW_INTERNET", "1")
        assert egress.current_mode() is EgressMode.ONLINE
        egress.set_mode("local")
        assert egress.current_mode() is EgressMode.LOCAL
        egress.reset_mode()


class TestGuardTransport:
    def test_public_request_is_refused_in_offline_mode(self, monkeypatch):
        monkeypatch.setenv("JAMBU_EGRESS_MODE", "offline")
        egress.reset_mode()
        inner = httpx.MockTransport(lambda request: httpx.Response(200, text="ok"))
        transport = GuardedAsyncTransport(inner)
        request = httpx.Request("GET", "https://example.com/")
        with pytest.raises(EgressBlocked):
            run(transport.handle_async_request(request))

    def test_loopback_request_reaches_the_inner_transport(self, monkeypatch):
        monkeypatch.setenv("JAMBU_EGRESS_MODE", "offline")
        egress.reset_mode()
        seen = {}

        def handler(request):
            seen["url"] = str(request.url)
            return httpx.Response(200, text="ok")

        transport = GuardedAsyncTransport(httpx.MockTransport(handler))
        request = httpx.Request("GET", "http://127.0.0.1:3000/health")
        response = run(transport.handle_async_request(request))
        assert response.status_code == 200
        assert seen["url"] == "http://127.0.0.1:3000/health"

    def test_make_async_client_installs_the_guard(self, monkeypatch):
        monkeypatch.setenv("JAMBU_EGRESS_MODE", "offline")
        egress.reset_mode()
        from backend.core.socks import make_async_client

        client = make_async_client()
        try:
            assert isinstance(client._transport, GuardedAsyncTransport)
        finally:
            run(client.aclose())

    def test_no_raw_async_clients_outside_the_factory(self):
        """The single-path guarantee is a code invariant, not a convention."""
        from pathlib import Path

        root = Path(__file__).resolve().parents[1] / "backend"
        allowed = {"core/egress.py", "core/socks.py"}
        offenders = []
        for path in root.rglob("*.py"):
            rel = path.relative_to(root).as_posix()
            if rel in allowed:
                continue
            text = path.read_text(errors="ignore")
            if "httpx.AsyncClient(" in text:
                offenders.append(rel)
        assert offenders == [], (
            "use make_async_client() so the egress guard is installed: "
            + ", ".join(offenders)
        )


class TestBrowserNetworkPolicy:
    def test_offline_blocks_public_and_allows_loopback(self):
        policy = NetworkPolicy(["example.com", "127.0.0.1"], network_mode="offline")
        assert policy.decide("http://127.0.0.1:3000/").allowed
        blocked = policy.decide("https://example.com/")
        assert blocked.allowed is False
        assert blocked.reason.startswith("egress_offline")

    def test_local_allows_private_and_blocks_public(self):
        policy = NetworkPolicy(
            ["10.0.0.5", "example.com"], network_mode="local",
        )
        assert policy.decide("http://10.0.0.5:3000/").allowed
        blocked = policy.decide("https://example.com/")
        assert blocked.allowed is False
        assert blocked.reason.startswith("egress_local_only")

    def test_online_keeps_the_allowlist_as_a_second_gate(self):
        policy = NetworkPolicy(["example.com"], network_mode="online")
        assert policy.decide("https://example.com/").allowed
        assert not policy.decide("https://other.example.net/").allowed
        assert policy.decide("https://other.example.net/").reason == "blocked_domain"

    def test_engine_origin_is_blocked_before_egress(self):
        policy = NetworkPolicy(["127.0.0.1"], network_mode="local")
        decision = policy.decide("http://127.0.0.1:8001/vault/credential/full")
        assert decision.allowed is False
        assert decision.reason == "engine_origin"

    def test_report_carries_the_mode(self):
        policy = NetworkPolicy(["127.0.0.1"], network_mode="offline")
        assert policy.report()["network_mode"] == "offline"
