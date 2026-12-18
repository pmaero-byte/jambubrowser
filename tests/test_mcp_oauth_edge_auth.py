"""Optional signed edge/CDN header authentication tests."""
from __future__ import annotations

import json
import sqlite3
import time

import pytest

REDIRECT = "http://localhost:8765/callback"
RESOURCE = "http://testserver/mcp"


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
        "JAMBU_OAUTH_PASSKEY_RATE_LIMIT", "JAMBU_OAUTH_PASSKEY_RATE_WINDOW",
        "JAMBU_OAUTH_EMAIL_CHANGE_RATE_LIMIT",
        "JAMBU_OAUTH_EMAIL_CHANGE_RATE_WINDOW",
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
        "JAMBU_OAUTH_EDGE_HMAC_SECRET",
        "JAMBU_OAUTH_EDGE_HMAC_SECRET_FILE",
        "JAMBU_OAUTH_EDGE_CLIENT_IP_HEADER",
        "JAMBU_OAUTH_EDGE_TIMESTAMP_HEADER",
        "JAMBU_OAUTH_EDGE_SIGNATURE_HEADER",
        "JAMBU_OAUTH_EDGE_CAPTCHA_HEADER",
        "JAMBU_OAUTH_EDGE_MAX_SKEW",
        "JAMBU_OAUTH_EDGE_CAPTCHA_BYPASS",
        "JAMBU_OAUTH_KEY_PROVIDER", "JAMBU_OAUTH_KEY_PROVIDER_COMMAND",
    ):
        monkeypatch.delenv(key, raising=False)
    db = tmp_path / "edge-auth.db"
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


def _enable_flows(monkeypatch):
    monkeypatch.setenv("JAMBU_OAUTH_SIGNUP_ENABLED", "1")
    monkeypatch.setenv("JAMBU_OAUTH_PASSWORD_RESET_ENABLED", "1")
    monkeypatch.setenv("JAMBU_OAUTH_EMAIL_BACKEND", "console")


def _write_captcha_plugin(tmp_path):
    plugin_name = "edge_captcha_plugin"
    (tmp_path / f"{plugin_name}.py").write_text(
        """
class Verifier:
    name = "edge-test-captcha"
    response_field = "captcha_token"
    policy_enforced = True

    def __init__(self):
        self.calls = []

    def verify(self, token, *, remote_ip="", scope=""):
        self.calls.append((token, remote_ip, scope))
        return token == "origin-token"

    def render_html(self):
        return '<div class="edge-plugin-widget"></div>'

    def status(self):
        return {"kind": "module", "name": "edge-test-captcha"}


verifier = Verifier()
""",
        encoding="utf-8",
    )
    return plugin_name


class TestEdgeAuthModule:
    def test_signature_validation_and_env_configuration(
        self, monkeypatch, tmp_path,
    ):
        from backend.core import edge_auth as edge
        from backend.core.edge_auth import EdgeAuthError

        now = 1_700_000_000
        headers = {
            "X-Jambu-Edge-Client-IP": "203.0.113.5",
            "X-Jambu-Edge-Timestamp": str(now),
            "X-Jambu-Edge-Captcha-Verified": "1",
        }
        signature = edge.compute_edge_signature(
            "edge-secret", str(now), "203.0.113.5", "post",
            "/oauth/signup", "1",
        )
        headers["X-Jambu-Edge-Signature"] = signature
        context = edge.edge_context_from_headers(
            headers, method="POST", path="/oauth/signup",
            secret="edge-secret", now=now,
        )
        assert context == {
            "client_ip": "203.0.113.5", "timestamp": now,
            "captcha_value": "1", "captcha_verified": True,
        }
        assert edge.edge_context_from_headers(
            headers, method="POST", path="/oauth/signup",
            secret="edge-secret", now=now + 300,
        ) is not None
        assert edge.edge_context_from_headers(
            headers, method="POST", path="/oauth/signup",
            secret="edge-secret", now=now + 301,
        ) is None
        assert edge.edge_context_from_headers(
            headers, method="POST", path="/oauth/signup",
            secret="edge-secret", now=now - 301,
        ) is None

        for changed_headers, changed_kwargs in (
            ({**headers, "X-Jambu-Edge-Client-IP": "203.0.113.6"}, {}),
            ({**headers, "X-Jambu-Edge-Timestamp": str(now + 1)}, {}),
            ({**headers, "X-Jambu-Edge-Captcha-Verified": "0"}, {}),
            ({**headers, "X-Jambu-Edge-Signature": "0" * 64}, {}),
            ({**headers, "X-Jambu-Edge-Signature": "not-hex"}, {}),
            ({k: v for k, v in headers.items()
              if k != "X-Jambu-Edge-Signature"}, {}),
            (headers, {"method": "GET"}),
            (headers, {"path": "/oauth/forgot"}),
            (headers, {"secret": "wrong-secret"}),
        ):
            kwargs = {
                "method": "POST", "path": "/oauth/signup",
                "secret": "edge-secret", "now": now,
            }
            kwargs.update(changed_kwargs)
            assert edge.edge_context_from_headers(
                changed_headers, **kwargs,
            ) is None
        bad_timestamp = {
            **headers, "X-Jambu-Edge-Timestamp": "not-a-number",
        }
        assert edge.edge_context_from_headers(
            bad_timestamp, method="POST", path="/oauth/signup",
            secret="edge-secret", now=now,
        ) is None
        bad_ip = {**headers, "X-Jambu-Edge-Client-IP": "bad ip"}
        assert edge.edge_context_from_headers(
            bad_ip, method="POST", path="/oauth/signup",
            secret="edge-secret", now=now,
        ) is None
        assert edge.edge_context_from_headers(
            headers, method="POST", path="/oauth/signup",
            secret="",
        ) is None

        custom_sig = edge.compute_edge_signature(
            "edge-secret", str(now), "203.0.113.7", "POST", "/oauth/forgot",
            "",
        )
        custom_headers = {
            "X-Custom-IP": "203.0.113.7",
            "X-Custom-TS": str(now),
            "X-Custom-Sig": custom_sig,
        }
        custom_context = edge.edge_context_from_headers(
            custom_headers, method="POST", path="/oauth/forgot",
            secret="edge-secret", client_ip_header="X-Custom-IP",
            timestamp_header="X-Custom-TS", signature_header="X-Custom-Sig",
            captcha_header="X-Custom-Cap", now=now,
        )
        assert custom_context["client_ip"] == "203.0.113.7"
        assert custom_context["captcha_verified"] is False

        assert edge.edge_auth_from_env() is None
        monkeypatch.setenv("JAMBU_OAUTH_EDGE_HMAC_SECRET", "edge-secret")
        assert edge.edge_auth_from_env() == {
            "secret": "edge-secret",
            "client_ip_header": edge.DEFAULT_EDGE_CLIENT_IP_HEADER,
            "timestamp_header": edge.DEFAULT_EDGE_TIMESTAMP_HEADER,
            "signature_header": edge.DEFAULT_EDGE_SIGNATURE_HEADER,
            "captcha_header": edge.DEFAULT_EDGE_CAPTCHA_HEADER,
            "max_skew": 300,
            "captcha_bypass": False,
        }
        monkeypatch.setenv("JAMBU_OAUTH_EDGE_CLIENT_IP_HEADER", "X-Custom-IP")
        monkeypatch.setenv("JAMBU_OAUTH_EDGE_TIMESTAMP_HEADER", "X-Custom-TS")
        monkeypatch.setenv(
            "JAMBU_OAUTH_EDGE_SIGNATURE_HEADER", "X-Custom-Sig",
        )
        monkeypatch.setenv("JAMBU_OAUTH_EDGE_CAPTCHA_HEADER", "X-Custom-Cap")
        monkeypatch.setenv("JAMBU_OAUTH_EDGE_MAX_SKEW", "120")
        monkeypatch.setenv("JAMBU_OAUTH_EDGE_CAPTCHA_BYPASS", "yes")
        settings = edge.edge_auth_from_env()
        assert settings["client_ip_header"] == "X-Custom-IP"
        assert settings["timestamp_header"] == "X-Custom-TS"
        assert settings["signature_header"] == "X-Custom-Sig"
        assert settings["captcha_header"] == "X-Custom-Cap"
        assert settings["max_skew"] == 120
        assert settings["captcha_bypass"] is True

        monkeypatch.delenv("JAMBU_OAUTH_EDGE_HMAC_SECRET")
        secret_file = tmp_path / "edge.secret"
        secret_file.write_text("file-secret\n", encoding="utf-8")
        monkeypatch.setenv(
            "JAMBU_OAUTH_EDGE_HMAC_SECRET_FILE", str(secret_file),
        )
        assert edge.edge_auth_from_env()["secret"] == "file-secret"
        monkeypatch.setenv(
            "JAMBU_OAUTH_EDGE_HMAC_SECRET_FILE",
            str(tmp_path / "missing-secret"),
        )
        with pytest.raises(EdgeAuthError, match="secret file"):
            edge.edge_auth_from_env()
        empty_file = tmp_path / "empty.secret"
        empty_file.write_text("\n", encoding="utf-8")
        monkeypatch.setenv(
            "JAMBU_OAUTH_EDGE_HMAC_SECRET_FILE", str(empty_file),
        )
        with pytest.raises(EdgeAuthError, match="empty"):
            edge.edge_auth_from_env()
        monkeypatch.delenv("JAMBU_OAUTH_EDGE_HMAC_SECRET_FILE")
        monkeypatch.setenv("JAMBU_OAUTH_EDGE_HMAC_SECRET", "edge-secret")
        monkeypatch.setenv("JAMBU_OAUTH_EDGE_CLIENT_IP_HEADER", "bad header")
        with pytest.raises(EdgeAuthError, match="header name"):
            edge.edge_auth_from_env()
        monkeypatch.setenv(
            "JAMBU_OAUTH_EDGE_CLIENT_IP_HEADER", "X-Jambu-Edge-Client-IP",
        )
        monkeypatch.setenv("JAMBU_OAUTH_EDGE_MAX_SKEW", "0")
        with pytest.raises(EdgeAuthError, match="between"):
            edge.edge_auth_from_env()
        monkeypatch.setenv("JAMBU_OAUTH_EDGE_MAX_SKEW", "bad")
        with pytest.raises(EdgeAuthError, match="integer"):
            edge.edge_auth_from_env()


class TestEdgeAuthOAuthFlows:
    def test_signed_edge_client_ip_rate_limit_and_captcha_bypass(
        self, client, monkeypatch, oauth_env, tmp_path,
    ):
        from backend.core.edge_auth import compute_edge_signature
        from backend.mcp_oauth_server import auth_server_status

        _enable_flows(monkeypatch)
        plugin_name = _write_captcha_plugin(tmp_path)
        monkeypatch.syspath_prepend(str(tmp_path))
        monkeypatch.setenv("JAMBU_OAUTH_CAPTCHA_PROVIDER", f"{plugin_name}:verifier")
        monkeypatch.setenv("JAMBU_OAUTH_TRUST_FORWARDED_FOR", "1")
        monkeypatch.setenv("JAMBU_OAUTH_SIGNUP_RATE_LIMIT", "1")
        monkeypatch.setenv("JAMBU_OAUTH_SIGNUP_RATE_WINDOW", "60")
        monkeypatch.setenv("JAMBU_OAUTH_RESET_RATE_LIMIT", "1")
        monkeypatch.setenv("JAMBU_OAUTH_RESET_RATE_WINDOW", "60")
        assert auth_server_status()["edge_headers"] == {"enabled": False}
        monkeypatch.setenv("JAMBU_OAUTH_EDGE_HMAC_SECRET", "edge-secret")
        monkeypatch.setenv("JAMBU_OAUTH_EDGE_CAPTCHA_BYPASS", "1")
        plugin = __import__(plugin_name)

        def signed_headers(
            client_ip: str, path: str, *, captcha: str = "1",
            timestamp: int | None = None, spoof_ip: str = "198.51.100.1",
            secret: str = "edge-secret", names=None,
        ) -> dict[str, str]:
            ip_header, ts_header, sig_header, cap_header = names or (
                "X-Jambu-Edge-Client-IP", "X-Jambu-Edge-Timestamp",
                "X-Jambu-Edge-Signature", "X-Jambu-Edge-Captcha-Verified",
            )
            ts = int(time.time()) if timestamp is None else timestamp
            signature = compute_edge_signature(
                secret, str(ts), client_ip, "POST", path, captcha,
            )
            return {
                ip_header: client_ip,
                ts_header: str(ts),
                sig_header: signature,
                cap_header: captcha,
                "X-Forwarded-For": spoof_ip,
            }

        def signup_payload(username: str) -> dict[str, str]:
            return {
                "username": username, "email": f"{username}@example.com",
                "password": f"{username}-password-1",
                "password_confirm": f"{username}-password-1",
            }

        first = client.post(
            "/oauth/signup", data=signup_payload("alice"),
            headers=signed_headers("203.0.113.90", "/oauth/signup"),
        )
        assert first.status_code == 200
        assert plugin.verifier.calls == []
        blocked = client.post(
            "/oauth/signup", data=signup_payload("bob"),
            headers=signed_headers("203.0.113.90", "/oauth/signup"),
        )
        assert blocked.status_code == 429
        assert "Too many requests" in blocked.text
        assert int(blocked.headers["Retry-After"]) >= 1
        assert plugin.verifier.calls == []
        other_ip = client.post(
            "/oauth/signup", data=signup_payload("carol"),
            headers=signed_headers("203.0.113.91", "/oauth/signup"),
        )
        assert other_ip.status_code == 200
        assert plugin.verifier.calls == []

        invalid = client.post(
            "/oauth/signup", data=signup_payload("dave"),
            headers=signed_headers(
                "203.0.113.92", "/oauth/signup", spoof_ip="198.51.100.2",
            ) | {"X-Jambu-Edge-Signature": "0" * 64},
        )
        assert invalid.status_code == 403
        assert "CAPTCHA verification required" in invalid.text
        not_verified = client.post(
            "/oauth/signup", data=signup_payload("erin"),
            headers=signed_headers(
                "203.0.113.93", "/oauth/signup", captcha="0",
                spoof_ip="198.51.100.3",
            ),
        )
        assert not_verified.status_code == 403
        assert "CAPTCHA verification required" in not_verified.text
        expired = client.post(
            "/oauth/signup", data=signup_payload("frank"),
            headers=signed_headers(
                "203.0.113.96", "/oauth/signup",
                timestamp=int(time.time()) - 1000,
                spoof_ip="198.51.100.5",
            ),
        )
        assert expired.status_code == 403

        monkeypatch.setenv("JAMBU_OAUTH_EDGE_CAPTCHA_BYPASS", "0")
        no_bypass = client.post(
            "/oauth/signup", data=signup_payload("grace"),
            headers=signed_headers(
                "203.0.113.94", "/oauth/signup", spoof_ip="198.51.100.4",
            ),
        )
        assert no_bypass.status_code == 403
        assert "CAPTCHA verification required" in no_bypass.text
        origin_ok = client.post(
            "/oauth/signup",
            data={**signup_payload("heidi"), "captcha_token": "origin-token"},
            headers=signed_headers(
                "203.0.113.95", "/oauth/signup", spoof_ip="198.51.100.6",
            ),
        )
        assert origin_ok.status_code == 200, origin_ok.text[:500]
        assert plugin.verifier.calls[-1] == (
            "origin-token", "203.0.113.95", "signup",
        )

        monkeypatch.setenv("JAMBU_OAUTH_EDGE_CAPTCHA_BYPASS", "1")
        custom_names = (
            "X-Custom-IP", "X-Custom-TS", "X-Custom-Sig", "X-Custom-Cap",
        )
        monkeypatch.setenv("JAMBU_OAUTH_EDGE_CLIENT_IP_HEADER", custom_names[0])
        monkeypatch.setenv("JAMBU_OAUTH_EDGE_TIMESTAMP_HEADER", custom_names[1])
        monkeypatch.setenv("JAMBU_OAUTH_EDGE_SIGNATURE_HEADER", custom_names[2])
        monkeypatch.setenv("JAMBU_OAUTH_EDGE_CAPTCHA_HEADER", custom_names[3])
        status = auth_server_status()["edge_headers"]
        assert status == {
            "enabled": True, "secret_configured": True,
            "client_ip_header": "X-Custom-IP",
            "timestamp_header": "X-Custom-TS",
            "signature_header": "X-Custom-Sig",
            "captcha_header": "X-Custom-Cap",
            "max_skew": 300, "captcha_bypass": True,
        }
        assert "edge-secret" not in json.dumps(status)
        forgot = client.post(
            "/oauth/forgot", data={"identifier": "nobody"},
            headers=signed_headers(
                "203.0.113.97", "/oauth/forgot",
                spoof_ip="198.51.100.7", names=custom_names,
            ),
        )
        assert forgot.status_code == 200

        with sqlite3.connect(oauth_env) as conn:
            rows = dict(conn.execute(
                "SELECT ip || '|' || scope, attempt_count "
                "FROM oauth_ip_throttle"
            ).fetchall())
        assert rows["203.0.113.90|signup"] == 2
        assert rows["203.0.113.91|signup"] == 1
        assert rows["198.51.100.2|signup"] == 1
        assert rows["203.0.113.93|signup"] == 1
        assert rows["198.51.100.5|signup"] == 1
        assert rows["203.0.113.94|signup"] == 1
        assert rows["203.0.113.95|signup"] == 1
        assert rows["203.0.113.97|reset"] == 1
        assert "203.0.113.92|signup" not in rows
        assert "203.0.113.96|signup" not in rows
        assert "198.51.100.1|signup" not in rows

        monkeypatch.delenv("JAMBU_OAUTH_EDGE_HMAC_SECRET")
        monkeypatch.setenv(
            "JAMBU_OAUTH_EDGE_HMAC_SECRET_FILE",
            str(tmp_path / "missing"),
        )
        status = auth_server_status()["edge_headers"]
        assert status["enabled"] is True and "error" in status
