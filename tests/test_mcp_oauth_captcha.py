"""Pluggable CAPTCHA/edge abuse protection tests for OAuth flows."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import pytest

REDIRECT = "http://localhost:8765/callback"
RESOURCE = "http://testserver/mcp"
ISSVER = "http://testserver/oauth"


@pytest.fixture(autouse=True)
def oauth_env(monkeypatch, tmp_path):
    monkeypatch.setenv("JAMBU_MCP_TOKEN", "static-token")
    monkeypatch.setenv("JAMBU_MCP_PUBLIC_URL", "http://testserver")
    for key in (
        "JAMBU_OAUTH_DB", "JAMBU_OAUTH_CLIENTS",
        "JAMBU_OAUTH_SIGNUP_ENABLED", "JAMBU_OAUTH_PASSWORD_RESET_ENABLED",
        "JAMBU_OAUTH_EMAIL_BACKEND", "JAMBU_OAUTH_EMAIL_LINK_BASE",
        "JAMBU_OAUTH_SMTP_HOST", "JAMBU_OAUTH_SMTP_FROM",
        "JAMBU_OAUTH_TRUST_FORWARDED_FOR",
        "JAMBU_OAUTH_SIGNUP_RATE_LIMIT", "JAMBU_OAUTH_SIGNUP_RATE_WINDOW",
        "JAMBU_OAUTH_RESET_RATE_LIMIT", "JAMBU_OAUTH_RESET_RATE_WINDOW",
        "JAMBU_OAUTH_EMAIL_CHANGE_RATE_LIMIT",
        "JAMBU_OAUTH_EMAIL_CHANGE_RATE_WINDOW",
        "JAMBU_OAUTH_VERIFY_TTL", "JAMBU_OAUTH_RESET_TTL",
        "JAMBU_OAUTH_EMAIL_CHANGE_TTL",
        "JAMBU_OAUTH_CAPTCHA_PROVIDER",
        "JAMBU_OAUTH_CAPTCHA_SITE_KEY",
        "JAMBU_OAUTH_CAPTCHA_SECRET",
        "JAMBU_OAUTH_CAPTCHA_SECRET_FILE",
        "JAMBU_OAUTH_CAPTCHA_VERIFY_URL",
        "JAMBU_OAUTH_CAPTCHA_ALLOW_HTTP",
        "JAMBU_OAUTH_CAPTCHA_TIMEOUT",
        "JAMBU_OAUTH_CAPTCHA_SCOPES",
        "JAMBU_OAUTH_CAPTCHA_EXPECTED_HOSTNAME",
        "JAMBU_OAUTH_CAPTCHA_EXPECTED_ACTION",
        "JAMBU_OAUTH_CAPTCHA_MIN_SCORE",
        "JAMBU_OAUTH_CAPTCHA_REPLAY_PROTECTION",
        "JAMBU_OAUTH_CAPTCHA_REPLAY_BACKEND",
        "JAMBU_OAUTH_CAPTCHA_REPLAY_TTL",
        "JAMBU_OAUTH_REDIS_URL", "JAMBU_OAUTH_REDIS_PREFIX",
        "JAMBU_OAUTH_REDIS_TIMEOUT",
        "JAMBU_OAUTH_KEY_PROVIDER", "JAMBU_OAUTH_KEY_PROVIDER_COMMAND",
    ):
        monkeypatch.delenv(key, raising=False)
    db = tmp_path / "captcha.db"
    monkeypatch.setenv("JAMBU_OAUTH_DB", str(db))
    monkeypatch.setenv("JAMBU_OAUTH_CLIENTS", json.dumps({
        "local-agent": {
            "redirect_uris": [REDIRECT],
            "scopes": ["mcp:read", "mcp:tools"],
            "client_name": "Local Agent",
        },
    }))
    from backend.core.key_provider import reset_key_provider_cache
    from backend.mcp_http import reset_session_manager
    from backend.mcp_oauth_server import reset_rate_limit_state

    reset_key_provider_cache()
    reset_session_manager()
    reset_rate_limit_state()
    yield db
    reset_session_manager()
    reset_rate_limit_state()
    reset_key_provider_cache()


@pytest.fixture
def client(oauth_env):
    from starlette.testclient import TestClient

    from backend.mcp_http import build_app

    with TestClient(build_app()) as c:
        yield c


class _CaptchaMockServer:
    """Local HTTP siteverify mock recording secret/token/remoteip POSTs."""

    def __init__(self):
        self.requests = []
        self.expected_secret = "secret-key"
        self.valid_tokens = {"good-token"}
        self.response_extra = {}
        self.status_code = 200
        self.malformed = False
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or "0")
                raw = self.rfile.read(length)
                fields = {
                    key: values[0]
                    for key, values in parse_qs(
                        raw.decode("utf-8", "replace"),
                        keep_blank_values=True,
                    ).items()
                }
                with outer.lock:
                    outer.requests.append(fields)
                    status = outer.status_code
                    malformed = outer.malformed
                    ok = (
                        fields.get("secret") == outer.expected_secret
                        and fields.get("response") in outer.valid_tokens
                    )
                    extra = dict(outer.response_extra)
                if status != 200:
                    self.send_response(status)
                    self.end_headers()
                    self.wfile.write(b"mock error")
                    return
                if malformed:
                    body = b"not-json"
                else:
                    payload = {"success": ok}
                    payload.update(extra)
                    body = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                return

        class Server(ThreadingHTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        self.server = Server(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}/siteverify"
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True,
        )
        self.thread.start()

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


def _enable_flows(monkeypatch):
    monkeypatch.setenv("JAMBU_OAUTH_SIGNUP_ENABLED", "1")
    monkeypatch.setenv("JAMBU_OAUTH_PASSWORD_RESET_ENABLED", "1")
    monkeypatch.setenv("JAMBU_OAUTH_EMAIL_BACKEND", "console")


def _set_http_captcha_env(monkeypatch, server, *, provider="turnstile"):
    monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_PROVIDER", provider)
    monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_SITE_KEY", "site-key")
    monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_SECRET", "secret-key")
    monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_VERIFY_URL", server.url)
    monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_ALLOW_HTTP", "1")
    monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_TIMEOUT", "2")


def _params():
    from backend.mcp_oauth_server import pkce_challenge

    verifier = base64.urlsafe_b64encode(os.urandom(32)).rstrip(b"=").decode()
    return verifier, {
        "response_type": "code",
        "client_id": "local-agent",
        "redirect_uri": REDIRECT,
        "code_challenge": pkce_challenge(verifier),
        "code_challenge_method": "S256",
        "scope": "mcp:read mcp:tools",
        "state": "state-1",
        "resource": RESOURCE,
    }


def _password_login(client, params, username, password, headers=None):
    return client.post("/oauth/authorize", data={
        **params, "action": "login", "username": username,
        "password": password,
    }, headers=headers, follow_redirects=False)


def _write_plugin(tmp_path):
    plugin_name = "mock_captcha_plugin"
    (tmp_path / f"{plugin_name}.py").write_text(
        """
class Verifier:
    name = "mock-edge"
    response_field = "edge_challenge"

    def __init__(self):
        self.seen = []

    def verify(self, token, *, remote_ip="", scope=""):
        self.seen.append((token, remote_ip, scope))
        if token == "dict-ok":
            return {"success": True}
        if token == "string-true":
            return {"success": "true"}
        if token == "policy-ok":
            return {
                "success": True, "hostname": "plugin.example.com",
                "action": "signup", "score": 0.9,
            }
        if token == "policy-bad":
            return {
                "success": True, "hostname": "evil.example.com",
                "action": "signup", "score": 0.9,
            }
        if token == "bool-ok":
            return True
        return {"success": token == "edge-ok"}

    def render_html(self):
        return '<div class="edge-captcha">edge widget</div>'

    def status(self):
        return {
            "kind": "module", "name": "mock-edge", "provider": "mock-edge",
            "challenge_configured": True,
        }


class VerifierClass(Verifier):
    pass


class BrokenFactory:
    def __new__(cls):
        raise RuntimeError("factory boom")


class MissingVerify:
    name = "missing-verify"
    def render_html(self):
        return ""
    def status(self):
        return {}


class BadRender(Verifier):
    def render_html(self):
        return 123


class BadStatus(Verifier):
    def status(self):
        return ["not", "a", "dict"]


verifier = Verifier()
""",
        encoding="utf-8",
    )
    return plugin_name


class TestCaptchaModule:
    def test_builtin_http_verifiers_env_and_mock_siteverify(
        self, monkeypatch, tmp_path,
    ):
        from backend.core import captcha as cap

        with _CaptchaMockServer() as server:
            for provider, field, script, widget_class in (
                ("turnstile", "cf-turnstile-response",
                 "challenges.cloudflare.com/turnstile/v0/api.js",
                 "cf-turnstile"),
                ("hcaptcha", "h-captcha-response",
                 "js.hcaptcha.com/1/api.js", "h-captcha"),
                ("recaptcha", "g-recaptcha-response",
                 "www.google.com/recaptcha/api.js", "g-recaptcha"),
            ):
                verifier = cap.HttpCaptchaVerifier(
                    provider=provider, site_key="site-key",
                    secret="secret-key", verify_url=server.url,
                    timeout=1.5, allow_http=True,
                )
                assert verifier.response_field == field
                widget = cap.render_captcha(verifier)
                assert widget_class in widget and script in widget
                assert 'data-sitekey="site-key"' in widget
                assert cap.verify_captcha(
                    verifier, "good-token", remote_ip="203.0.113.5",
                    scope="signup",
                ) is True
                assert server.requests[-1] == {
                    "secret": "secret-key", "response": "good-token",
                    "remoteip": "203.0.113.5",
                }
                assert cap.verify_captcha(
                    verifier, "bad-token", remote_ip="203.0.113.5",
                    scope="signup",
                ) is False
                before = len(server.requests)
                assert cap.verify_captcha(verifier, "") is False
                assert cap.verify_captcha(verifier, "x" * 5000) is False
                assert len(server.requests) == before
                status = cap.captcha_status(verifier)
                assert status["kind"] == "http"
                assert status["provider"] == provider
                assert status["secret_configured"] is True
                assert status["site_key_configured"] is True
                assert "secret-key" not in json.dumps(status)
                default_verifier = cap.HttpCaptchaVerifier(
                    provider=provider, site_key="site-key", secret="secret-key",
                )
                assert default_verifier.verify_url == (
                    cap.CAPTCHA_PROVIDERS[provider]["verify_url"]
                )

            escaped = cap.HttpCaptchaVerifier(
                provider="turnstile", site_key='site"<x>', secret="s",
            )
            assert 'data-sitekey="site&quot;&lt;x&gt;"' in (
                cap.render_captcha(escaped)
            )

            secret_file = tmp_path / "captcha.secret"
            secret_file.write_text("secret-key\n", encoding="utf-8")
            monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_PROVIDER", "hcaptcha")
            monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_SITE_KEY", "site-key")
            monkeypatch.setenv(
                "JAMBU_OAUTH_CAPTCHA_SECRET_FILE", str(secret_file),
            )
            monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_VERIFY_URL", server.url)
            monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_ALLOW_HTTP", "1")
            monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_TIMEOUT", "3.5")
            env_verifier = cap.captcha_from_env()
            assert isinstance(env_verifier, cap.HttpCaptchaVerifier)
            assert env_verifier.timeout == 3.5
            assert cap.captcha_status(env_verifier)["allow_http"] is True
            assert cap.verify_captcha(env_verifier, "good-token") is True

    def test_captcha_response_policy_hostname_action_score(
        self, monkeypatch,
    ):
        from backend.core import captcha as cap

        with _CaptchaMockServer() as server:
            server.valid_tokens = {"policy-token"}
            server.response_extra = {
                "hostname": "app.example.com", "action": "signup",
                "score": 0.85,
            }
            verifier = cap.HttpCaptchaVerifier(
                provider="turnstile", site_key="site-key",
                secret="secret-key", verify_url=server.url,
                allow_http=True,
                expected_hostnames="App.Example.com.",
                expected_action="signup", min_score=0.7,
            )
            assert 'data-action="signup"' in cap.render_captcha(verifier)
            assert cap.verify_captcha(verifier, "policy-token") is True
            status = cap.captcha_status(verifier)
            assert status["expected_hostnames"] == ["app.example.com"]
            assert status["expected_action"] == "signup"
            assert status["min_score"] == 0.7
            assert "secret-key" not in json.dumps(status)
            for bad_extra in (
                {"hostname": "evil.example.com", "action": "signup",
                 "score": 0.9},
                {"hostname": "app.example.com", "action": "other",
                 "score": 0.9},
                {"hostname": "app.example.com", "action": "signup",
                 "score": 0.5},
                {"hostname": "app.example.com", "action": "signup",
                 "score": "0.9"},
                {"hostname": "app.example.com", "action": "signup"},
                {"hostname": "app.example.com", "action": "signup",
                 "score": True},
                {},
            ):
                server.response_extra = bad_extra
                assert cap.verify_captcha(
                    verifier, "policy-token",
                ) is False
            server.response_extra = {
                "hostname": "second.example.com", "action": "signup",
                "score": 1.0,
            }
            multi = cap.HttpCaptchaVerifier(
                provider="turnstile", site_key="site-key",
                secret="secret-key", verify_url=server.url,
                allow_http=True,
                expected_hostnames="app.example.com, second.example.com",
                expected_action="signup", min_score=1.0,
            )
            assert cap.verify_captcha(multi, "policy-token") is True

            monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_PROVIDER", "turnstile")
            monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_SITE_KEY", "site-key")
            monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_SECRET", "secret-key")
            monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_VERIFY_URL", server.url)
            monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_ALLOW_HTTP", "1")
            monkeypatch.setenv(
                "JAMBU_OAUTH_CAPTCHA_EXPECTED_HOSTNAME",
                "app.example.com, second.example.com",
            )
            monkeypatch.setenv(
                "JAMBU_OAUTH_CAPTCHA_EXPECTED_ACTION", "signup",
            )
            monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_MIN_SCORE", "0.95")
            server.response_extra = {
                "hostname": "app.example.com", "action": "signup",
                "score": 0.96,
            }
            env_verifier = cap.captcha_from_env()
            assert cap.verify_captcha(env_verifier, "policy-token") is True
            assert cap.captcha_status(env_verifier)["min_score"] == 0.95
            server.response_extra["score"] = 0.94
            assert cap.verify_captcha(
                env_verifier, "policy-token",
            ) is False
            for env_name, value, pattern in (
                ("JAMBU_OAUTH_CAPTCHA_EXPECTED_HOSTNAME",
                 "https://app.example.com", "invalid expected CAPTCHA hostname"),
                ("JAMBU_OAUTH_CAPTCHA_EXPECTED_HOSTNAME",
                 "app..example.com", "invalid expected CAPTCHA hostname"),
                ("JAMBU_OAUTH_CAPTCHA_EXPECTED_HOSTNAME", ",", "empty"),
                ("JAMBU_OAUTH_CAPTCHA_EXPECTED_ACTION",
                 "x" * 257, "invalid expected CAPTCHA action"),
                ("JAMBU_OAUTH_CAPTCHA_MIN_SCORE", "not-num",
                 "MIN_SCORE"),
                ("JAMBU_OAUTH_CAPTCHA_MIN_SCORE", "1.5", "between"),
                ("JAMBU_OAUTH_CAPTCHA_MIN_SCORE", "nan", "between"),
            ):
                with monkeypatch.context() as mp:
                    mp.setenv(env_name, value)
                    with pytest.raises(cap.CaptchaError, match=pattern):
                        cap.captcha_from_env()

    def test_http_verifier_errors_and_config_validation(
        self, monkeypatch, tmp_path,
    ):
        from backend.core import captcha as cap

        monkeypatch.delenv("JAMBU_OAUTH_CAPTCHA_PROVIDER", raising=False)
        assert cap.captcha_from_env() is None
        monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_PROVIDER", "mystery")
        with pytest.raises(cap.CaptchaError, match="unknown CAPTCHA provider"):
            cap.captcha_from_env()
        monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_PROVIDER", "turnstile")
        with pytest.raises(cap.CaptchaError, match="SITE_KEY"):
            cap.captcha_from_env()
        monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_SITE_KEY", "site-key")
        with pytest.raises(cap.CaptchaError, match="SECRET"):
            cap.captcha_from_env()
        monkeypatch.setenv(
            "JAMBU_OAUTH_CAPTCHA_SECRET_FILE",
            str(tmp_path / "missing-secret"),
        )
        with pytest.raises(cap.CaptchaError, match="secret file"):
            cap.captcha_from_env()
        monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_SECRET", "secret-key")
        monkeypatch.setenv(
            "JAMBU_OAUTH_CAPTCHA_VERIFY_URL", "http://127.0.0.1:9/verify",
        )
        with pytest.raises(cap.CaptchaError, match="must use https"):
            cap.captcha_from_env()
        monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_ALLOW_HTTP", "1")
        monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_TIMEOUT", "not-numeric")
        with pytest.raises(cap.CaptchaError, match="TIMEOUT"):
            cap.captcha_from_env()
        monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_TIMEOUT", "0.1")
        with pytest.raises(cap.CaptchaError, match="between"):
            cap.captcha_from_env()
        monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_TIMEOUT", "2")

        with _CaptchaMockServer() as server:
            monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_VERIFY_URL", server.url)
            verifier = cap.captcha_from_env()
            assert isinstance(verifier, cap.HttpCaptchaVerifier)
            server.malformed = True
            with pytest.raises(cap.CaptchaError, match="invalid JSON"):
                cap.verify_captcha(verifier, "good-token")
            server.malformed = False
            server.status_code = 500
            with pytest.raises(cap.CaptchaError, match="request failed"):
                cap.verify_captcha(verifier, "good-token")
            server.status_code = 200
            wrong_secret = cap.HttpCaptchaVerifier(
                provider="turnstile", site_key="site-key", secret="wrong",
                verify_url=server.url, allow_http=True,
            )
            assert cap.verify_captcha(wrong_secret, "good-token") is False
            server.expected_secret = "changed-secret"
            assert cap.verify_captcha(verifier, "good-token") is False

    def test_module_plugin_loader_and_validation(
        self, monkeypatch, tmp_path,
    ):
        from backend.core import captcha as cap

        plugin_name = _write_plugin(tmp_path)
        monkeypatch.syspath_prepend(str(tmp_path))
        monkeypatch.setenv(
            "JAMBU_OAUTH_CAPTCHA_PROVIDER", f"{plugin_name}:verifier",
        )
        verifier = cap.captcha_from_env()
        assert verifier is not None and verifier.name == "mock-edge"
        assert cap.verify_captcha(
            verifier, "edge-ok", remote_ip="198.51.100.2", scope="signup",
        ) is True
        assert verifier.seen[-1] == ("edge-ok", "198.51.100.2", "signup")
        assert cap.verify_captcha(verifier, "edge-bad") is False
        assert cap.verify_captcha(verifier, "dict-ok") is True
        assert cap.verify_captcha(verifier, "string-true") is False
        policy = cap.normalize_captcha_policy(
            expected_hostnames="Plugin.Example.com.",
            expected_action="signup", min_score=0.8,
        )
        assert policy == {
            "expected_hostnames": ["plugin.example.com"],
            "expected_action": "signup", "min_score": 0.8,
        }
        assert cap.verify_captcha(verifier, "policy-ok", policy=policy) is True
        assert cap.verify_captcha(verifier, "policy-bad", policy=policy) is False
        assert cap.verify_captcha(verifier, "bool-ok") is True
        assert cap.verify_captcha(verifier, "bool-ok", policy=policy) is False
        assert "<div class=\"edge-captcha\">" in cap.render_captcha(verifier)
        assert cap.captcha_status(verifier)["kind"] == "module"

        monkeypatch.setenv(
            "JAMBU_OAUTH_CAPTCHA_PROVIDER", f"{plugin_name}:VerifierClass",
        )
        factory_verifier = cap.captcha_from_env()
        assert isinstance(factory_verifier, type(verifier))
        assert factory_verifier is not verifier

        for provider, pattern in (
            ("no_such_captcha_module:Thing", "cannot import"),
            (f"{plugin_name}:Missing", "attribute not found"),
            (f"{plugin_name}:BrokenFactory", "factory failed"),
            (f"{plugin_name}:MissingVerify", "missing required method"),
        ):
            monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_PROVIDER", provider)
            with pytest.raises(cap.CaptchaError, match=pattern):
                cap.captcha_from_env()
        monkeypatch.setenv(
            "JAMBU_OAUTH_CAPTCHA_PROVIDER", f"{plugin_name}:BadRender",
        )
        with pytest.raises(cap.CaptchaError, match="render_html must return"):
            cap.render_captcha(cap.captcha_from_env())
        monkeypatch.setenv(
            "JAMBU_OAUTH_CAPTCHA_PROVIDER", f"{plugin_name}:BadStatus",
        )
        with pytest.raises(cap.CaptchaError, match="status must return"):
            cap.captcha_status(cap.captcha_from_env())
        with pytest.raises(cap.CaptchaError, match="missing required method"):
            cap.validate_captcha_verifier(object())


class TestCaptchaOAuthFlows:
    def test_captcha_passkey_login_flow_and_page(
        self, client, monkeypatch, oauth_env,
    ):
        from backend.mcp_oauth_server import (
            begin_passkey_registration,
            create_user,
            finish_passkey_registration,
            passkey_credential_count,
        )
        from tests.test_mcp_oauth_webauthn import SoftwareAuthenticator

        _enable_flows(monkeypatch)
        monkeypatch.setenv("JAMBU_OAUTH_TRUST_FORWARDED_FOR", "1")
        create_user("alice", "alice-password-1")
        auth = SoftwareAuthenticator()
        begin = begin_passkey_registration("alice", rp_id="testserver")
        finish_passkey_registration(
            "alice", auth.registration_credential(begin["challenge"]),
            origin="http://testserver", rp_id="testserver",
        )
        with _CaptchaMockServer() as server:
            _set_http_captcha_env(monkeypatch, server)
            server.valid_tokens.update({
                "passkey-token-1", "passkey-token-2",
            })
            _, params = _params()
            page = client.get("/oauth/passkey", params=params)
            assert page.status_code == 200
            assert 'class="cf-turnstile"' in page.text
            assert 'data-sitekey="site-key"' in page.text
            assert "captchaConfig" in page.text
            assert "getCaptchaToken" in page.text
            assert "Complete the CAPTCHA first." in page.text
            assert "if (captchaConfig.required) { return; }" in page.text
            headers = {"X-Forwarded-For": "203.0.113.60"}
            missing = client.post(
                "/oauth/webauthn/login/begin",
                json={"username": "alice"}, headers=headers,
            )
            assert missing.status_code == 403
            assert missing.json()["error"] == "captcha_required"
            assert "CAPTCHA verification required" in missing.json()[
                "error_description"
            ]
            bad = client.post(
                "/oauth/webauthn/login/begin",
                json={
                    "username": "alice", "captcha_token": "bad-token",
                },
                headers=headers,
            )
            assert bad.status_code == 403
            assert bad.json()["error"] == "captcha_failed"
            assert server.requests[-1]["remoteip"] == "203.0.113.60"
            login_begin = client.post(
                "/oauth/webauthn/login/begin",
                json={
                    "username": "alice",
                    "captcha_token": "passkey-token-1",
                },
                headers=headers,
            )
            assert login_begin.status_code == 200
            assertion = auth.assertion_credential(
                login_begin.json()["challenge"], counter=1,
            )
            ok = client.post(
                "/oauth/webauthn/login/finish",
                json={"credential": assertion}, headers=headers,
            )
            assert ok.status_code == 200
            body = ok.json()
            assert body["verified"] is True and body["username"] == "alice"
            assert "jambu_oauth_session=" in ok.headers.get(
                "set-cookie", "",
            )
            assert passkey_credential_count("alice") == 1

            client.cookies.clear()
            replay = client.post(
                "/oauth/webauthn/login/begin",
                json={
                    "username": "alice",
                    "captcha_token": "passkey-token-1",
                },
                headers=headers,
            )
            assert replay.status_code == 403
            assert replay.json()["error"] == "captcha_failed"
            begin2 = client.post(
                "/oauth/webauthn/login/begin",
                json={
                    "username": "alice",
                    "captcha_token": "passkey-token-2",
                },
                headers=headers,
            )
            assert begin2.status_code == 200
            assertion2 = auth.assertion_credential(
                begin2.json()["challenge"], counter=2,
            )
            fresh = client.post(
                "/oauth/webauthn/login/finish",
                json={"credential": assertion2}, headers=headers,
            )
            assert fresh.status_code == 200
            assert fresh.json()["sign_count"] == 2

            monkeypatch.setenv(
                "JAMBU_OAUTH_CAPTCHA_SCOPES", "signup",
            )
            no_widget = client.get("/oauth/passkey", params=params)
            assert no_widget.status_code == 200
            assert 'class="cf-turnstile"' not in no_widget.text
            assert 'data-sitekey=' not in no_widget.text
            assert client.post(
                "/oauth/webauthn/login/begin",
                json={"username": "alice"},
                headers={"X-Forwarded-For": "203.0.113.61"},
            ).status_code == 200

    def test_passkey_login_begin_and_finish_ip_rate_limit(
        self, client, monkeypatch, oauth_env,
    ):
        _enable_flows(monkeypatch)
        monkeypatch.setenv("JAMBU_OAUTH_TRUST_FORWARDED_FOR", "1")
        monkeypatch.setenv("JAMBU_OAUTH_PASSKEY_RATE_LIMIT", "2")
        monkeypatch.setenv("JAMBU_OAUTH_PASSKEY_RATE_WINDOW", "60")
        headers = {"X-Forwarded-For": "203.0.113.70"}
        for _ in range(2):
            response = client.post(
                "/oauth/webauthn/login/begin",
                json={"username": "nobody"}, headers=headers,
            )
            assert response.status_code == 200
        blocked = client.post(
            "/oauth/webauthn/login/begin",
            json={"username": "nobody"}, headers=headers,
        )
        assert blocked.status_code == 429
        assert blocked.json()["error"] == "rate_limited"
        assert int(blocked.headers["Retry-After"]) >= 1
        assert client.post(
            "/oauth/webauthn/login/begin",
            json={"username": "nobody"},
            headers={"X-Forwarded-For": "203.0.113.71"},
        ).status_code == 200
        finish_headers = {"X-Forwarded-For": "203.0.113.72"}
        for _ in range(2):
            response = client.post(
                "/oauth/webauthn/login/finish",
                json={"credential": {}}, headers=finish_headers,
            )
            assert response.status_code == 401
        blocked_finish = client.post(
            "/oauth/webauthn/login/finish",
            json={"credential": {}}, headers=finish_headers,
        )
        assert blocked_finish.status_code == 429
        assert blocked_finish.json()["error"] == "rate_limited"
        with sqlite3.connect(oauth_env) as conn:
            rows = conn.execute(
                "SELECT ip, attempt_count FROM oauth_ip_throttle "
                "WHERE scope = 'passkey_login'"
            ).fetchall()
        counts = dict(rows)
        assert counts["203.0.113.70"] == 3
        assert counts["203.0.113.72"] == 3

    def test_captcha_oidc_start_and_optional_consent_scope(
        self, client, monkeypatch, oauth_env,
    ):
        from backend.mcp_oauth_server import (
            _OIDC_CACHE,
            auth_server_status,
            create_user,
        )
        from tests.test_mcp_oauth_oidc import MockIdP

        _enable_flows(monkeypatch)
        monkeypatch.setenv("JAMBU_OAUTH_TRUST_FORWARDED_FOR", "1")
        idp = MockIdP()
        try:
            monkeypatch.setenv("JAMBU_OAUTH_OIDC_ISSUER", idp.issuer)
            monkeypatch.setenv("JAMBU_OAUTH_OIDC_CLIENT_ID", "jambu-as")
            monkeypatch.setenv(
                "JAMBU_OAUTH_OIDC_CLIENT_SECRET", "as-client-secret",
            )
            monkeypatch.setenv(
                "JAMBU_OAUTH_OIDC_REDIRECT_URI",
                "http://127.0.0.1:8000/oauth/callback",
            )
            _OIDC_CACHE.clear()
            with _CaptchaMockServer() as server:
                _set_http_captcha_env(monkeypatch, server)
                server.valid_tokens.update({
                    "oidc-token", "consent-token", "login-token",
                })
                _, params = _params()
                start_page = client.get(
                    "/oauth/oidc/start", params=params,
                    follow_redirects=False,
                )
                assert start_page.status_code == 200
                assert "Verify sign-in" in start_page.text
                assert 'class="cf-turnstile"' in start_page.text
                assert 'name="code_challenge"' in start_page.text
                assert 'name="client_id" value="local-agent"' in (
                    start_page.text
                )
                assert idp.discovery_requests == 0
                with sqlite3.connect(oauth_env) as conn:
                    assert conn.execute(
                        "SELECT COUNT(*) FROM oauth_oidc_states"
                    ).fetchone()[0] == 0
                headers = {"X-Forwarded-For": "203.0.113.61"}
                missing = client.post(
                    "/oauth/oidc/start", data=params, headers=headers,
                    follow_redirects=False,
                )
                assert missing.status_code == 403
                assert "CAPTCHA verification required" in missing.text
                assert server.requests == []
                bad = client.post(
                    "/oauth/oidc/start",
                    data={**params, "cf-turnstile-response": "oidc-bad"},
                    headers=headers, follow_redirects=False,
                )
                assert bad.status_code == 403
                assert idp.discovery_requests == 0
                with sqlite3.connect(oauth_env) as conn:
                    assert conn.execute(
                        "SELECT COUNT(*) FROM oauth_oidc_states"
                    ).fetchone()[0] == 0
                ok = client.post(
                    "/oauth/oidc/start",
                    data={**params, "cf-turnstile-response": "oidc-token"},
                    headers=headers, follow_redirects=False,
                )
                assert ok.status_code == 302
                assert ok.headers["location"].startswith(
                    idp.issuer + "/authorize?"
                )
                assert idp.discovery_requests == 1
                with sqlite3.connect(oauth_env) as conn:
                    assert conn.execute(
                        "SELECT COUNT(*) FROM oauth_oidc_states"
                    ).fetchone()[0] == 1
                replay = client.post(
                    "/oauth/oidc/start",
                    data={**params, "cf-turnstile-response": "oidc-token"},
                    follow_redirects=False,
                )
                assert replay.status_code == 403
                assert "CAPTCHA verification failed" in replay.text
                with sqlite3.connect(oauth_env) as conn:
                    assert conn.execute(
                        "SELECT COUNT(*) FROM oauth_oidc_states"
                    ).fetchone()[0] == 1

                monkeypatch.setenv(
                    "JAMBU_OAUTH_CAPTCHA_SCOPES", "login,consent",
                )
                status = auth_server_status()["captcha"]
                assert status["scopes"] == ["consent", "login"]
                create_user("alice", "alice-password-1")
                login = _password_login(
                    client, params, "alice", "alice-password-1",
                    headers={
                        "X-Captcha-Token": "login-token",
                        "X-Forwarded-For": "203.0.113.62",
                    },
                )
                assert login.status_code == 200
                assert "Authorize Local Agent" in login.text
                assert 'class="cf-turnstile"' in login.text
                assert "jambu_oauth_session=" in login.headers.get(
                    "set-cookie", "",
                )
                consent_missing = client.post(
                    "/oauth/authorize",
                    data={**params, "decision": "approve"},
                    headers={"X-Forwarded-For": "203.0.113.62"},
                    follow_redirects=False,
                )
                assert consent_missing.status_code == 403
                assert "CAPTCHA verification required" in consent_missing.text
                with sqlite3.connect(oauth_env) as conn:
                    assert conn.execute(
                        "SELECT COUNT(*) FROM oauth_codes"
                    ).fetchone()[0] == 0
                consent_ok = client.post(
                    "/oauth/authorize",
                    data={**params, "decision": "approve"},
                    headers={
                        "X-Captcha-Token": "consent-token",
                        "X-Forwarded-For": "203.0.113.62",
                    },
                    follow_redirects=False,
                )
                assert consent_ok.status_code == 302
                assert consent_ok.headers["location"].startswith(REDIRECT)
                assert "code=" in consent_ok.headers["location"]
                with sqlite3.connect(oauth_env) as conn:
                    assert conn.execute(
                        "SELECT COUNT(*) FROM oauth_codes"
                    ).fetchone()[0] == 1
        finally:
            _OIDC_CACHE.clear()
            idp.close()

    def test_captcha_login_authorize_coverage_and_replay(
        self, client, monkeypatch, oauth_env,
    ):
        from backend.mcp_oauth_server import (
            _mfa_page,
            auth_server_status,
            create_user,
        )

        _enable_flows(monkeypatch)
        monkeypatch.setenv("JAMBU_OAUTH_TRUST_FORWARDED_FOR", "1")
        create_user("alice", "alice-password-1")
        with _CaptchaMockServer() as server:
            _set_http_captcha_env(monkeypatch, server)
            server.valid_tokens.update({"login-token-1", "login-token-2"})
            status = auth_server_status()["captcha"]
            assert "login" in status["scopes"]
            _, params = _params()
            page = client.get("/oauth/authorize", params=params)
            assert page.status_code == 200
            assert 'class="cf-turnstile"' in page.text
            assert 'data-sitekey="site-key"' in page.text
            data = {
                **params, "action": "login", "username": "alice",
                "password": "alice-password-1",
            }
            headers = {"X-Forwarded-For": "203.0.113.30"}
            missing = client.post(
                "/oauth/authorize", data=data, headers=headers,
            )
            assert missing.status_code == 403
            assert "CAPTCHA verification required" in missing.text
            assert server.requests == []
            bad = client.post(
                "/oauth/authorize",
                data={**data, "cf-turnstile-response": "login-bad"},
                headers=headers,
            )
            assert bad.status_code == 403
            assert "CAPTCHA verification failed" in bad.text
            assert server.requests[-1]["remoteip"] == "203.0.113.30"
            ok = client.post(
                "/oauth/authorize",
                data={**data, "cf-turnstile-response": "login-token-1"},
                headers=headers,
            )
            assert ok.status_code == 200 and "Signed in as" in ok.text
            assert "jambu_oauth_session=" in ok.headers.get(
                "set-cookie", "",
            )
            client.cookies.clear()
            replay = client.post(
                "/oauth/authorize",
                data={**data, "cf-turnstile-response": "login-token-1"},
                headers=headers,
            )
            assert replay.status_code == 403
            assert "CAPTCHA verification failed" in replay.text
            assert "jambu_oauth_session=" not in replay.headers.get(
                "set-cookie", "",
            )
            ok2 = client.post(
                "/oauth/authorize",
                data={**data, "cf-turnstile-response": "login-token-2"},
                headers={"X-Forwarded-For": "203.0.113.31"},
            )
            assert ok2.status_code == 200 and "Signed in as" in ok2.text
            mfa = _mfa_page(
                params=params, client_name="Local Agent",
                challenge="c" * 64, scopes=["mcp:read"],
                resource=RESOURCE, mfa_token="tok", subject="alice",
            )
            assert mfa.status_code == 200
            assert 'class="cf-turnstile"' in mfa.body.decode()

    def test_captcha_replay_prevention_sqlite_redis_and_expiry(
        self, client, monkeypatch, oauth_env,
    ):
        from backend.mcp_oauth_server import auth_server_status
        from tests.test_mcp_oauth_email_abuse import _FakeRedisServer

        _enable_flows(monkeypatch)
        monkeypatch.setenv("JAMBU_OAUTH_TRUST_FORWARDED_FOR", "1")
        monkeypatch.setenv("JAMBU_OAUTH_SIGNUP_RATE_LIMIT", "100")
        with _CaptchaMockServer() as server:
            _set_http_captcha_env(monkeypatch, server)
            server.valid_tokens.update({
                "replay-token", "replay-token-2", "off-token",
                "redis-token", "redis-token-2", "fallback-token",
            })
            headers = {"X-Forwarded-For": "203.0.113.40"}

            def signup(username: str, email: str, token: str):
                return client.post("/oauth/signup", data={
                    "username": username, "email": email,
                    "password": f"{username}-password-1",
                    "password_confirm": f"{username}-password-1",
                    "captcha_token": token,
                }, headers=headers)

            first = signup("alice", "alice@example.com", "replay-token")
            assert first.status_code == 200
            with sqlite3.connect(oauth_env) as conn:
                rows = conn.execute(
                    "SELECT token_hash, expires_at FROM oauth_captcha_replay"
                ).fetchall()
            assert len(rows) == 1
            first_hash, first_expires = rows[0]
            assert first_hash == hashlib.sha256(
                b"replay-token"
            ).hexdigest()
            assert first_hash != "replay-token"
            assert first_expires > time.time()
            replay = signup("bob", "bob@example.com", "replay-token")
            assert replay.status_code == 403
            assert "CAPTCHA verification failed" in replay.text
            with sqlite3.connect(oauth_env) as conn:
                assert conn.execute(
                    "SELECT COUNT(*) FROM oauth_signup_tokens"
                ).fetchone()[0] == 1
            second = signup("bob", "bob@example.com", "replay-token-2")
            assert second.status_code == 200
            with sqlite3.connect(oauth_env) as conn:
                conn.execute(
                    "UPDATE oauth_captcha_replay SET expires_at = ? "
                    "WHERE token_hash = ?",
                    (time.time() - 5, first_hash),
                )
            third = signup("carol", "carol@example.com", "replay-token")
            assert third.status_code == 200
            with sqlite3.connect(oauth_env) as conn:
                assert conn.execute(
                    "SELECT COUNT(*) FROM oauth_signup_tokens"
                ).fetchone()[0] == 3
                assert conn.execute(
                    "SELECT COUNT(*) FROM oauth_captcha_replay"
                ).fetchone()[0] == 2
                conn.execute("DELETE FROM oauth_captcha_replay")
            monkeypatch.setenv(
                "JAMBU_OAUTH_CAPTCHA_REPLAY_PROTECTION", "0",
            )
            no_replay = signup("dave", "dave@example.com", "off-token")
            assert no_replay.status_code == 200
            with sqlite3.connect(oauth_env) as conn:
                assert conn.execute(
                    "SELECT COUNT(*) FROM oauth_captcha_replay"
                ).fetchone()[0] == 0
            monkeypatch.setenv(
                "JAMBU_OAUTH_CAPTCHA_REPLAY_PROTECTION", "1",
            )

            with _FakeRedisServer() as fake:
                monkeypatch.setenv(
                    "JAMBU_OAUTH_CAPTCHA_REPLAY_BACKEND", "redis",
                )
                monkeypatch.setenv("JAMBU_OAUTH_REDIS_URL", fake.url)
                monkeypatch.setenv(
                    "JAMBU_OAUTH_REDIS_PREFIX", "captcha-test:",
                )
                monkeypatch.setenv("JAMBU_OAUTH_REDIS_TIMEOUT", "2")
                monkeypatch.setenv(
                    "JAMBU_OAUTH_CAPTCHA_REPLAY_TTL", "120",
                )
                status = auth_server_status()["captcha"]
                assert status["replay_backend"] == "redis"
                assert status["replay_ttl"] == 120
                redis_first = signup(
                    "erin", "erin@example.com", "redis-token",
                )
                assert redis_first.status_code == 200
                expected_key = (
                    "captcha-test:captcha:"
                    + hashlib.sha256(b"redis-token").hexdigest()
                )
                assert fake.keys() == [expected_key]
                assert fake.get(expected_key) == (
                    1, fake.clock_value + 120.0,
                )
                assert (
                    "SET", expected_key, "1", "NX", "EX", "120",
                ) in fake.commands
                redis_replay = signup(
                    "frank", "frank@example.com", "redis-token",
                )
                assert redis_replay.status_code == 403
                with sqlite3.connect(oauth_env) as conn:
                    assert conn.execute(
                        "SELECT COUNT(*) FROM oauth_captcha_replay"
                    ).fetchone()[0] == 0
                redis_second = signup(
                    "frank", "frank@example.com", "redis-token-2",
                )
                assert redis_second.status_code == 200

                guard = socket.socket()
                guard.bind(("127.0.0.1", 0))
                closed_port = guard.getsockname()[1]
                guard.close()
                monkeypatch.setenv(
                    "JAMBU_OAUTH_REDIS_URL",
                    f"redis://127.0.0.1:{closed_port}/0",
                )
                monkeypatch.setenv("JAMBU_OAUTH_REDIS_TIMEOUT", "0.2")
                fallback_first = signup(
                    "grace", "grace@example.com", "fallback-token",
                )
                assert fallback_first.status_code == 200
                fallback_replay = signup(
                    "heidi", "heidi@example.com", "fallback-token",
                )
                assert fallback_replay.status_code == 403
                with sqlite3.connect(oauth_env) as conn:
                    rows = conn.execute(
                        "SELECT token_hash FROM oauth_captcha_replay"
                    ).fetchall()
                assert rows == [(
                    hashlib.sha256(b"fallback-token").hexdigest(),
                )]

    def test_captcha_protected_http_flows_and_widgets(
        self, client, monkeypatch, oauth_env,
    ):
        from backend.mcp_oauth_server import (
            auth_server_status,
            create_password_reset,
            create_user,
            set_user_email,
            validate_password_reset_token,
        )

        _enable_flows(monkeypatch)
        monkeypatch.setenv("JAMBU_OAUTH_TRUST_FORWARDED_FOR", "1")
        assert auth_server_status()["captcha"] == {
            "provider": "off", "enabled": False, "scopes": [],
        }
        assert "cf-turnstile" not in client.get("/oauth/signup").text
        with _CaptchaMockServer() as server:
            _set_http_captcha_env(monkeypatch, server)
            server.valid_tokens.update({
                "signup-token", "forgot-token", "resend-token",
                "reset-token", "login-token", "change-token",
            })
            status = auth_server_status()["captcha"]
            assert status == {
                "provider": "turnstile", "enabled": True,
                "scopes": [
                    "change_email", "login", "resend", "reset", "signup",
                ],
                "token_field": "cf-turnstile-response",
                "name": "turnstile", "kind": "http",
                "site_key_configured": True,
                "secret_configured": True,
                "verify_url": server.url,
                "response_field": "cf-turnstile-response",
                "timeout": 2.0, "allow_http": True,
                "replay_protection": True,
                "replay_backend": "sqlite",
                "replay_ttl": 300,
                "expected_hostnames": [], "expected_action": None,
                "min_score": None,
            }
            assert "secret-key" not in json.dumps(status)

            for path in ("/oauth/signup", "/oauth/forgot", "/oauth/resend"):
                page = client.get(path)
                assert page.status_code == 200
                assert 'class="cf-turnstile"' in page.text
                assert 'data-sitekey="site-key"' in page.text
                assert (
                    "challenges.cloudflare.com/turnstile/v0/api.js"
                    in page.text
                )

            signup_data = {
                "username": "alice", "email": "alice@example.com",
                "password": "alice-password-1",
                "password_confirm": "alice-password-1",
            }
            headers = {"X-Forwarded-For": "203.0.113.10"}
            missing = client.post(
                "/oauth/signup", data=signup_data, headers=headers,
            )
            assert missing.status_code == 403
            assert "CAPTCHA verification required" in missing.text
            assert server.requests == []
            bad = client.post(
                "/oauth/signup",
                data={**signup_data, "cf-turnstile-response": "bad-token"},
                headers=headers,
            )
            assert bad.status_code == 403
            assert "CAPTCHA verification failed" in bad.text
            assert server.requests[-1] == {
                "secret": "secret-key", "response": "bad-token",
                "remoteip": "203.0.113.10",
            }
            with sqlite3.connect(oauth_env) as conn:
                assert conn.execute(
                    "SELECT COUNT(*) FROM oauth_signup_tokens"
                ).fetchone()[0] == 0
            ok = client.post(
                "/oauth/signup",
                data={**signup_data, "cf-turnstile-response": "signup-token"},
                headers=headers,
            )
            assert ok.status_code == 200 and "Check your email" in ok.text
            with sqlite3.connect(oauth_env) as conn:
                assert conn.execute(
                    "SELECT COUNT(*) FROM oauth_signup_tokens"
                ).fetchone()[0] == 1

            forgot_missing = client.post(
                "/oauth/forgot", data={"identifier": "nobody"},
                headers=headers,
            )
            assert forgot_missing.status_code == 403
            forgot_ok = client.post(
                "/oauth/forgot", data={"identifier": "nobody"},
                headers={**headers, "X-Captcha-Token": "forgot-token"},
            )
            assert forgot_ok.status_code == 200
            assert server.requests[-1]["response"] == "forgot-token"

            resend_missing = client.post(
                "/oauth/resend", data={"identifier": "nobody"},
                headers=headers,
            )
            assert resend_missing.status_code == 403
            resend_ok = client.post(
                "/oauth/resend",
                data={"identifier": "nobody", "captcha_token": "resend-token"},
                headers=headers,
            )
            assert resend_ok.status_code == 200
            assert server.requests[-1]["response"] == "resend-token"

            create_user("carol", "carol-password-1")
            set_user_email("carol", "carol@example.com")
            reset = create_password_reset("carol")
            assert reset is not None
            reset_page = client.get(
                "/oauth/reset", params={"token": reset["token"]},
            )
            assert reset_page.status_code == 200
            assert 'class="cf-turnstile"' in reset_page.text
            reset_data = {
                "token": reset["token"],
                "password": "carol-password-2",
                "password_confirm": "carol-password-2",
            }
            reset_missing = client.post(
                "/oauth/reset", data=reset_data, headers=headers,
            )
            assert reset_missing.status_code == 403
            assert validate_password_reset_token(reset["token"]) is not None
            reset_ok = client.post(
                "/oauth/reset", data=reset_data,
                headers={**headers, "X-Captcha-Token": "reset-token"},
            )
            assert reset_ok.status_code == 200
            assert "Password updated" in reset_ok.text
            assert validate_password_reset_token(reset["token"]) is None

            _, params = _params()
            login = _password_login(
                client, params, "carol", "carol-password-2",
                headers={"X-Captcha-Token": "login-token"},
            )
            assert login.status_code == 200 and "Signed in as" in login.text
            change_page = client.get("/oauth/change-email")
            assert change_page.status_code == 200
            assert 'class="cf-turnstile"' in change_page.text
            change_missing = client.post(
                "/oauth/change-email", data={"new_email": "new@example.com"},
                headers=headers,
            )
            assert change_missing.status_code == 403
            change_ok = client.post(
                "/oauth/change-email", data={"new_email": "new@example.com"},
                headers={**headers, "X-Captcha-Token": "change-token"},
            )
            assert change_ok.status_code == 200
            assert "Check your new email" in change_ok.text

    def test_captcha_scope_subset_and_plugin_http_flow(
        self, client, monkeypatch, oauth_env, tmp_path,
    ):
        from backend.mcp_oauth_server import auth_server_status

        _enable_flows(monkeypatch)
        with _CaptchaMockServer() as server:
            _set_http_captcha_env(monkeypatch, server)
            monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_SCOPES", "signup")
            assert auth_server_status()["captcha"]["scopes"] == ["signup"]
            assert 'class="cf-turnstile"' in client.get(
                "/oauth/signup",
            ).text
            assert "cf-turnstile" not in client.get("/oauth/forgot").text
            assert "cf-turnstile" not in client.get("/oauth/resend").text
            assert client.post(
                "/oauth/forgot", data={"identifier": "nobody"},
            ).status_code == 200
            assert client.post(
                "/oauth/resend", data={"identifier": "nobody"},
            ).status_code == 200
            assert server.requests == []
            signup_data = {
                "username": "alice", "email": "alice@example.com",
                "password": "alice-password-1",
                "password_confirm": "alice-password-1",
            }
            assert client.post(
                "/oauth/signup", data=signup_data,
            ).status_code == 403
            assert server.requests == []

        plugin_name = _write_plugin(tmp_path)
        monkeypatch.syspath_prepend(str(tmp_path))
        monkeypatch.delenv("JAMBU_OAUTH_CAPTCHA_SITE_KEY", raising=False)
        monkeypatch.delenv("JAMBU_OAUTH_CAPTCHA_SECRET", raising=False)
        monkeypatch.delenv("JAMBU_OAUTH_CAPTCHA_VERIFY_URL", raising=False)
        monkeypatch.delenv("JAMBU_OAUTH_CAPTCHA_ALLOW_HTTP", raising=False)
        monkeypatch.delenv("JAMBU_OAUTH_CAPTCHA_SCOPES", raising=False)
        monkeypatch.setenv(
            "JAMBU_OAUTH_CAPTCHA_PROVIDER", f"{plugin_name}:verifier",
        )
        monkeypatch.setenv("JAMBU_OAUTH_TRUST_FORWARDED_FOR", "1")
        page = client.get("/oauth/signup")
        assert page.status_code == 200
        assert 'class="edge-captcha"' in page.text
        assert 'class="edge-captcha"' in client.get("/oauth/forgot").text
        status = auth_server_status()["captcha"]
        assert status["kind"] == "module"
        assert status["name"] == "mock-edge"
        assert status["token_field"] == "edge_challenge"
        assert status["scopes"] == [
            "change_email", "login", "resend", "reset", "signup",
        ]
        assert status["challenge_configured"] is True

        signup_data = {
            "username": "bob", "email": "bob@example.com",
            "password": "bob-password-2",
            "password_confirm": "bob-password-2",
        }
        headers = {"X-Forwarded-For": "203.0.113.20"}
        assert client.post(
            "/oauth/signup", data=signup_data, headers=headers,
        ).status_code == 403
        assert client.post(
            "/oauth/signup",
            data={**signup_data, "edge_challenge": "edge-bad"},
            headers=headers,
        ).status_code == 403
        ok = client.post(
            "/oauth/signup",
            data={**signup_data, "edge_challenge": "edge-ok"},
            headers=headers,
        )
        assert ok.status_code == 200 and "Check your email" in ok.text
        module = __import__(plugin_name)
        assert ("edge-ok", "203.0.113.20", "signup") in module.verifier.seen

        monkeypatch.setenv(
            "JAMBU_OAUTH_CAPTCHA_EXPECTED_HOSTNAME", "plugin.example.com",
        )
        monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_EXPECTED_ACTION", "signup")
        monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_MIN_SCORE", "0.8")
        policy_status = auth_server_status()["captcha"]
        assert policy_status["expected_hostnames"] == ["plugin.example.com"]
        assert policy_status["expected_action"] == "signup"
        assert policy_status["min_score"] == 0.8
        carol = {
            "username": "carol", "email": "carol@example.com",
            "password": "carol-password-3",
            "password_confirm": "carol-password-3",
        }
        assert client.post(
            "/oauth/signup",
            data={**carol, "edge_challenge": "policy-bad"},
            headers=headers,
        ).status_code == 403
        policy_ok = client.post(
            "/oauth/signup",
            data={**carol, "edge_challenge": "policy-ok"},
            headers=headers,
        )
        assert policy_ok.status_code == 200

    def test_captcha_misconfig_and_backend_failure_fail_closed(
        self, client, monkeypatch, oauth_env, caplog,
    ):
        import logging

        from backend.mcp_oauth_server import auth_server_status

        _enable_flows(monkeypatch)
        caplog.set_level(logging.WARNING, logger="jambu.mcp.oauth_server")
        monkeypatch.setenv("JAMBU_OAUTH_SIGNUP_RATE_LIMIT", "50")
        signup_data = {
            "username": "alice", "email": "alice@example.com",
            "password": "alice-password-1",
            "password_confirm": "alice-password-1",
        }
        with _CaptchaMockServer() as server:
            monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_PROVIDER", "turnstile")
            status = auth_server_status()["captcha"]
            assert "SITE_KEY" in status["error"]
            page = client.get("/oauth/signup")
            assert "CAPTCHA verification is currently unavailable" in page.text
            failed = client.post(
                "/oauth/signup",
                data={**signup_data, "captcha_token": "good-token"},
            )
            assert failed.status_code == 503
            assert "CAPTCHA verification is unavailable" in failed.text
            with sqlite3.connect(oauth_env) as conn:
                assert conn.execute(
                    "SELECT COUNT(*) FROM oauth_signup_tokens"
                ).fetchone()[0] == 0

            _set_http_captcha_env(monkeypatch, server)
            monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_TIMEOUT", "bad")
            assert "TIMEOUT" in auth_server_status()["captcha"]["error"]
            assert client.post(
                "/oauth/signup", data=signup_data,
            ).status_code == 503

            monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_TIMEOUT", "2")
            monkeypatch.delenv("JAMBU_OAUTH_CAPTCHA_ALLOW_HTTP")
            assert "must use https" in auth_server_status()["captcha"]["error"]
            assert client.post(
                "/oauth/signup", data=signup_data,
            ).status_code == 503

            monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_ALLOW_HTTP", "1")
            monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_PROVIDER", "mystery")
            assert "unknown CAPTCHA provider" in (
                auth_server_status()["captcha"]["error"]
            )
            assert client.post(
                "/oauth/signup", data=signup_data,
            ).status_code == 503

            _set_http_captcha_env(monkeypatch, server)
            monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_SCOPES", "signup,bogus")
            assert "unknown CAPTCHA scope" in (
                auth_server_status()["captcha"]["error"]
            )
            assert client.post(
                "/oauth/signup", data=signup_data,
            ).status_code == 503
            monkeypatch.delenv("JAMBU_OAUTH_CAPTCHA_SCOPES")

            server.malformed = True
            malformed = client.post(
                "/oauth/signup",
                data={**signup_data, "captcha_token": "good-token"},
            )
            assert malformed.status_code == 503
            assert "secret-key" not in malformed.text
            server.malformed = False
            server.status_code = 500
            backend_error = client.post(
                "/oauth/signup",
                data={**signup_data, "captcha_token": "good-token"},
            )
            assert backend_error.status_code == 503
            server.status_code = 200
            bad_token = client.post(
                "/oauth/signup",
                data={**signup_data, "captcha_token": "bad-token"},
            )
            assert bad_token.status_code == 403
            with sqlite3.connect(oauth_env) as conn:
                assert conn.execute(
                    "SELECT COUNT(*) FROM oauth_signup_tokens"
                ).fetchone()[0] == 0
            ok = client.post(
                "/oauth/signup",
                data={**signup_data, "captcha_token": "good-token"},
            )
            assert ok.status_code == 200 and "Check your email" in ok.text
            assert "CAPTCHA" in caplog.text
