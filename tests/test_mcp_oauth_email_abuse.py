"""Per-IP throttling, email templates, resend and change-email tests."""
from __future__ import annotations

import base64
import json
import logging
import os
import socket
import socketserver
import sqlite3
import threading
import time
from urllib.parse import unquote

import pytest

RESOURCE = "http://testserver/mcp"
ISSUER = "http://testserver/oauth"
REDIRECT = "http://localhost:8765/callback"


@pytest.fixture(autouse=True)
def oauth_env(monkeypatch, tmp_path):
    monkeypatch.setenv("JAMBU_MCP_TOKEN", "static-token")
    monkeypatch.setenv("JAMBU_MCP_PUBLIC_URL", "http://testserver")
    for key in (
        "JAMBU_MCP_ISSUER", "JAMBU_MCP_AUTH_SERVER", "JAMBU_MCP_RESOURCE_URI",
        "JAMBU_MCP_OAUTH_SECRET", "JAMBU_MCP_OAUTH_JWKS",
        "JAMBU_MCP_OAUTH_JWKS_FILE", "JAMBU_MCP_OAUTH_JWKS_URI",
        "JAMBU_MCP_OAUTH_SIGNING_KEY", "JAMBU_OAUTH_AUTO_APPROVE",
        "JAMBU_OAUTH_USERS", "JAMBU_OAUTH_REQUIRE_LOGIN",
        "JAMBU_OAUTH_SESSION_SECRET",
        "JAMBU_OAUTH_OIDC_ISSUER", "JAMBU_OAUTH_OIDC_CLIENT_ID",
        "JAMBU_OAUTH_OIDC_CLIENT_SECRET", "JAMBU_OAUTH_OIDC_REDIRECT_URI",
        "JAMBU_OAUTH_SIGNUP_ENABLED", "JAMBU_OAUTH_PASSWORD_RESET_ENABLED",
        "JAMBU_OAUTH_EMAIL_BACKEND", "JAMBU_OAUTH_SMTP_HOST",
        "JAMBU_OAUTH_SMTP_PORT", "JAMBU_OAUTH_SMTP_USER",
        "JAMBU_OAUTH_SMTP_PASSWORD", "JAMBU_OAUTH_SMTP_FROM",
        "JAMBU_OAUTH_SMTP_STARTTLS", "JAMBU_OAUTH_SMTP_TIMEOUT",
        "JAMBU_OAUTH_EMAIL_LINK_BASE", "JAMBU_OAUTH_VERIFY_TTL",
        "JAMBU_OAUTH_RESET_TTL", "JAMBU_OAUTH_EMAIL_CHANGE_TTL",
        "JAMBU_OAUTH_EMAIL_TEMPLATES", "JAMBU_OAUTH_EMAIL_TEMPLATES_DIR",
        "JAMBU_OAUTH_TRUST_FORWARDED_FOR",
        "JAMBU_OAUTH_SIGNUP_RATE_LIMIT", "JAMBU_OAUTH_SIGNUP_RATE_WINDOW",
        "JAMBU_OAUTH_RESET_RATE_LIMIT", "JAMBU_OAUTH_RESET_RATE_WINDOW",
        "JAMBU_OAUTH_EMAIL_CHANGE_RATE_LIMIT",
        "JAMBU_OAUTH_EMAIL_CHANGE_RATE_WINDOW",
        "JAMBU_OAUTH_RATE_LIMIT_BACKEND", "JAMBU_OAUTH_REDIS_URL",
        "JAMBU_OAUTH_REDIS_PREFIX", "JAMBU_OAUTH_REDIS_TIMEOUT",
        "JAMBU_OAUTH_MASTER_KEY", "JAMBU_OAUTH_MASTER_KEY_FILE",
        "JAMBU_OAUTH_KEY_PROVIDER", "JAMBU_OAUTH_KEY_PROVIDER_COMMAND",
    ):
        monkeypatch.delenv(key, raising=False)
    db = tmp_path / "email-abuse.db"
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
    reset_rate_limit_state()
    reset_session_manager()
    reset_key_provider_cache()


@pytest.fixture
def client(oauth_env):
    from starlette.testclient import TestClient

    from backend.mcp_http import build_app

    with TestClient(build_app()) as c:
        yield c


def _pkce():
    verifier = base64.urlsafe_b64encode(os.urandom(32)).rstrip(b"=").decode()
    from backend.mcp_oauth_server import pkce_challenge

    return verifier, pkce_challenge(verifier)


def _params():
    verifier, challenge = _pkce()
    return verifier, {
        "response_type": "code",
        "client_id": "local-agent",
        "redirect_uri": REDIRECT,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "scope": "mcp:read mcp:tools",
        "state": "state-1",
        "resource": RESOURCE,
    }


def _links(caplog, kind: str) -> list[str]:
    import re

    pattern = rf"/oauth/{kind}\?token=([A-Za-z0-9_\-%]+)"
    return [unquote(token) for token in re.findall(pattern, caplog.text)]


def _enable_flows(monkeypatch):
    monkeypatch.setenv("JAMBU_OAUTH_SIGNUP_ENABLED", "1")
    monkeypatch.setenv("JAMBU_OAUTH_PASSWORD_RESET_ENABLED", "1")
    monkeypatch.setenv("JAMBU_OAUTH_EMAIL_BACKEND", "console")


def _password_login(client, params, username, password):
    return client.post("/oauth/authorize", data={
        **params, "action": "login", "username": username,
        "password": password,
    }, follow_redirects=False)


class _FakeRedisError:
    def __init__(self, message: str):
        self.message = message


class _FakeRedisServer:
    """Minimal RESP2 Redis-compatible server for distributed throttle tests."""

    def __init__(
        self, *, password=None, username=None, required_db=None,
    ):
        self.lock = threading.Lock()
        self.data = {}
        self.commands = []
        self.clock_value = 1000.0
        self.password = password
        self.username = username
        self.required_db = required_db
        self.selected_db = 0
        self.authed = password is None
        outer = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                while True:
                    try:
                        line = self.rfile.readline()
                    except OSError:
                        return
                    if not line or not line.startswith(b"*"):
                        return
                    try:
                        count = int(line[1:].strip())
                        args = []
                        for _ in range(count):
                            header = self.rfile.readline()
                            if not header.startswith(b"$"):
                                return
                            length = int(header[1:].strip())
                            data = self.rfile.read(length)
                            self.rfile.read(2)
                            args.append(data.decode("utf-8"))
                    except Exception:  # noqa: BLE001 - malformed fake request
                        return
                    reply = outer._dispatch(args)
                    if isinstance(reply, _FakeRedisError):
                        payload = f"-{reply.message}\r\n".encode("utf-8")
                    elif reply is None:
                        payload = b"$-1\r\n"
                    elif isinstance(reply, int):
                        payload = f":{reply}\r\n".encode("ascii")
                    else:
                        payload = f"+{reply}\r\n".encode("utf-8")
                    try:
                        self.wfile.write(payload)
                        self.wfile.flush()
                    except OSError:
                        return

        class Server(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self.server = Server(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.url = f"redis://127.0.0.1:{self.port}/0"
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True,
        )
        self.thread.start()

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def _live_entry(self, db: int, key: str):
        entry = self.data.get((db, key))
        if (
            entry is not None and entry[1] is not None
            and entry[1] <= self.clock_value
        ):
            del self.data[(db, key)]
            return None
        return entry

    def keys(self, db: int = 0) -> list[str]:
        with self.lock:
            return [
                key for (entry_db, key) in list(self.data)
                if entry_db == db and self._live_entry(db, key) is not None
            ]

    def get(self, key: str, db: int = 0):
        with self.lock:
            entry = self._live_entry(db, key)
            return tuple(entry) if entry is not None else None

    def _dispatch(self, args: list[str]):
        with self.lock:
            self.commands.append(tuple(args))
            if not args:
                return _FakeRedisError("ERR empty command")
            cmd = args[0].upper()
            if cmd == "AUTH":
                if self.password is None:
                    return _FakeRedisError(
                        "ERR AUTH called without any password configured"
                    )
                if len(args) == 2:
                    given_user, given_password = "default", args[1]
                elif len(args) == 3:
                    given_user, given_password = args[1], args[2]
                else:
                    return _FakeRedisError(
                        "ERR wrong number of arguments for 'auth' command"
                    )
                expected_user = self.username or "default"
                if (
                    given_user != expected_user
                    or given_password != self.password
                ):
                    self.authed = False
                    return _FakeRedisError(
                        "WRONGPASS invalid username-password pair"
                    )
                self.authed = True
                return "OK"
            if self.password is not None and not self.authed:
                return _FakeRedisError("NOAUTH Authentication required")
            if cmd == "SELECT":
                db = int(args[1])
                if self.required_db is not None and db != self.required_db:
                    return _FakeRedisError("ERR DB index is out of range")
                self.selected_db = db
                return "OK"
            if cmd == "PING":
                return "PONG"
            if cmd == "SET":
                key, value = args[1], int(args[2])
                options = [item.upper() for item in args[3:]]
                nx = "NX" in options
                px_ms = None
                index = 0
                while index < len(options):
                    if options[index] == "PX":
                        px_ms = int(args[3 + index + 1])
                        index += 2
                    elif options[index] == "EX":
                        px_ms = int(args[3 + index + 1]) * 1000
                        index += 2
                    else:
                        index += 1
                existing = self._live_entry(self.selected_db, key)
                if nx and existing is not None:
                    return None
                expires = (
                    self.clock_value + px_ms / 1000.0
                    if px_ms is not None else None
                )
                self.data[(self.selected_db, key)] = [value, expires]
                return "OK"
            if cmd == "INCR":
                key = args[1]
                entry = self._live_entry(self.selected_db, key)
                if entry is None:
                    self.data[(self.selected_db, key)] = [1, None]
                    return 1
                entry[0] += 1
                return entry[0]
            if cmd == "PEXPIRE":
                key, ms = args[1], int(args[2])
                entry = self._live_entry(self.selected_db, key)
                if entry is None:
                    return 0
                entry[1] = self.clock_value + ms / 1000.0
                return 1
            if cmd == "PTTL":
                key = args[1]
                entry = self._live_entry(self.selected_db, key)
                if entry is None:
                    return -2
                if entry[1] is None:
                    return -1
                remaining = entry[1] - self.clock_value
                return max(0, int(round(remaining * 1000)))
            return _FakeRedisError(f"ERR unknown command '{cmd}'")


class TestIpRateLimiting:
    def test_signup_and_reset_per_ip_limits_and_window_reset(
        self, client, monkeypatch, oauth_env, caplog,
    ):
        _enable_flows(monkeypatch)
        caplog.set_level(logging.INFO, logger="jambu.mcp.oauth_server")
        monkeypatch.setenv("JAMBU_OAUTH_TRUST_FORWARDED_FOR", "1")
        monkeypatch.setenv("JAMBU_OAUTH_SIGNUP_RATE_LIMIT", "2")
        monkeypatch.setenv("JAMBU_OAUTH_SIGNUP_RATE_WINDOW", "300")
        monkeypatch.setenv("JAMBU_OAUTH_RESET_RATE_LIMIT", "2")
        monkeypatch.setenv("JAMBU_OAUTH_RESET_RATE_WINDOW", "300")
        ip1 = {"X-Forwarded-For": "203.0.113.10"}
        ip2 = {"X-Forwarded-For": "203.0.113.11"}

        for _ in range(4):
            assert client.get("/oauth/signup", headers=ip1).status_code == 200
        bad = {
            "username": "alice", "email": "alice@example.com",
            "password": "alice-password-1", "password_confirm": "different",
        }
        assert client.post("/oauth/signup", data=bad, headers=ip1).status_code == 400
        assert client.post("/oauth/signup", data=bad, headers=ip1).status_code == 400
        caplog.clear()
        blocked = client.post("/oauth/signup", data={
            **bad, "password_confirm": "alice-password-1",
        }, headers=ip1)
        assert blocked.status_code == 429
        assert "Too many requests" in blocked.text
        assert int(blocked.headers["Retry-After"]) >= 1
        assert _links(caplog, "verify") == []
        with sqlite3.connect(oauth_env) as conn:
            row = conn.execute(
                "SELECT attempt_count, blocked_until FROM oauth_ip_throttle "
                "WHERE scope = 'signup' AND ip = ?",
                ("203.0.113.10",),
            ).fetchone()
        assert row[0] == 3 and row[1] is not None

        ok_other = client.post("/oauth/signup", data={
            "username": "bob", "email": "bob@example.com",
            "password": "bob-password-2", "password_confirm": "bob-password-2",
        }, headers=ip2)
        assert ok_other.status_code == 200 and _links(caplog, "verify")
        with sqlite3.connect(oauth_env) as conn:
            conn.execute(
                "UPDATE oauth_ip_throttle SET window_started_at = ?, "
                "blocked_until = ? WHERE scope = 'signup' AND ip = ?",
                (time.time() - 999, time.time() - 1, "203.0.113.10"),
            )
        caplog.clear()
        after_window = client.post("/oauth/signup", data={
            "username": "carol", "email": "carol@example.com",
            "password": "carol-password-3", "password_confirm": "carol-password-3",
        }, headers=ip1)
        assert after_window.status_code == 200 and _links(caplog, "verify")

        for _ in range(2):
            res = client.post("/oauth/forgot", data={"identifier": "nobody"},
                              headers=ip1)
            assert res.status_code == 200
        caplog.clear()
        limited = client.post("/oauth/forgot", data={"identifier": "nobody"},
                              headers=ip1)
        assert limited.status_code == 429
        assert int(limited.headers["Retry-After"]) >= 1
        assert "Too many requests" in limited.text
        assert client.get("/oauth/forgot", headers=ip1).status_code == 200
        assert client.post("/oauth/forgot", data={"identifier": "nobody"},
                           headers=ip2).status_code == 200
        with sqlite3.connect(oauth_env) as conn:
            conn.execute(
                "UPDATE oauth_ip_throttle SET window_started_at = ?, "
                "blocked_until = ? WHERE scope = 'reset' AND ip = ?",
                (time.time() - 999, time.time() - 1, "203.0.113.10"),
            )
        assert client.post("/oauth/forgot", data={"identifier": "nobody"},
                           headers=ip1).status_code == 200

        # Password-reset confirmation POSTs share the reset IP budget.
        reset_ip = {"X-Forwarded-For": "203.0.113.12"}
        first = client.post("/oauth/reset", data={
            "token": "bogus", "password": "new-password-1",
            "password_confirm": "new-password-1",
        }, headers=reset_ip)
        second = client.post("/oauth/reset", data={
            "token": "bogus", "password": "new-password-1",
            "password_confirm": "new-password-1",
        }, headers=reset_ip)
        third = client.post("/oauth/reset", data={
            "token": "bogus", "password": "new-password-1",
            "password_confirm": "new-password-1",
        }, headers=reset_ip)
        assert [first.status_code, second.status_code, third.status_code] == [
            400, 400, 429,
        ]

    def test_forwarded_for_ignored_unless_trusted(self, client, monkeypatch):
        _enable_flows(monkeypatch)
        monkeypatch.setenv("JAMBU_OAUTH_SIGNUP_RATE_LIMIT", "1")
        bad = {
            "username": "a", "email": "a@example.com",
            "password": "password-1", "password_confirm": "different",
        }
        first = client.post("/oauth/signup", data=bad, headers={
            "X-Forwarded-For": "198.51.100.1",
        })
        second = client.post("/oauth/signup", data=bad, headers={
            "X-Forwarded-For": "198.51.100.2",
        })
        assert first.status_code == 400 and second.status_code == 429
        with sqlite3.connect(os.environ["JAMBU_OAUTH_DB"]) as conn:
            ips = [row[0] for row in conn.execute(
                "SELECT ip FROM oauth_ip_throttle WHERE scope = 'signup'"
            ).fetchall()]
        assert ips == ["testclient"]


class TestRedisRateLimiting:
    def test_redis_backend_protocol_shared_state_and_url_config(self):
        from backend.core.redis_rate_limit import (
            RedisRateLimitBackend,
            RedisRateLimitError,
        )

        with _FakeRedisServer() as fake:
            first = RedisRateLimitBackend(
                url=fake.url, prefix="jambu-test:", timeout=2.0,
            )
            second = RedisRateLimitBackend(
                url=fake.url, prefix="jambu-test:", timeout=2.0,
            )
            assert first.check("signup", "203.0.113.5", 2, 60) == (True, 0)
            assert second.check("signup", "203.0.113.5", 2, 60) == (True, 0)
            assert first.check("signup", "203.0.113.5", 2, 60) == (False, 60)
            assert second.check("signup", "203.0.113.5", 2, 60) == (False, 60)
            key = first.key("signup", "203.0.113.5")
            assert key == second.key("signup", "203.0.113.5")
            assert key.startswith("jambu-test:signup:")
            assert "203.0.113.5" not in key
            assert fake.keys() == [key]
            assert fake.get(key) == (4, 1060.0)
            fake.clock_value += 30
            assert first.check("signup", "203.0.113.5", 2, 60) == (False, 30)
            fake.clock_value += 31
            assert second.check("signup", "203.0.113.5", 2, 60) == (True, 0)
            assert fake.get(key) == (1, 1121.0)
            assert (
                "SET", key, "1", "NX", "PX", "60000",
            ) in fake.commands
            assert ("INCR", key) in fake.commands
            assert ("PTTL", key) in fake.commands
            assert not any(cmd[0] == "PEXPIRE" for cmd in fake.commands)
            assert first.describe() == {
                "host": "127.0.0.1", "port": fake.port, "tls": False,
                "db": 0, "prefix": "jambu-test:", "timeout": 2.0,
                "auth_configured": False,
            }

        with _FakeRedisServer(
            password="s3cret", username="app", required_db=2,
        ) as secure_db:
            authenticated = RedisRateLimitBackend(
                url=(
                    f"redis://app:s3cret@127.0.0.1:{secure_db.port}/2"
                ),
                prefix="auth:", timeout=2.0,
            )
            assert authenticated.describe()["auth_configured"] is True
            assert authenticated.check(
                "reset", "198.51.100.7", 1, 30,
            ) == (True, 0)
            assert ("AUTH", "app", "s3cret") in secure_db.commands
            assert ("SELECT", "2") in secure_db.commands
            wrong = RedisRateLimitBackend(
                url=f"redis://app:wrong@127.0.0.1:{secure_db.port}/2",
                prefix="auth:", timeout=2.0,
            )
            with pytest.raises(RedisRateLimitError, match="WRONGPASS"):
                wrong.check("reset", "198.51.100.7", 1, 30)

        with _FakeRedisServer(password="pw") as password_only:
            pwd_backend = RedisRateLimitBackend(
                url=f"redis://:pw@127.0.0.1:{password_only.port}/0",
                prefix="pw:", timeout=2.0,
            )
            assert pwd_backend.check(
                "change_email", "198.51.100.8", 1, 30,
            ) == (True, 0)
            assert ("AUTH", "pw") in password_only.commands
            assert not any(
                cmd[0] == "SELECT" for cmd in password_only.commands
            )

        secure = RedisRateLimitBackend(
            url="rediss://user:p%40ss@redis.example:6380/2",
            prefix="p:", timeout=1.5,
        )
        described = secure.describe()
        assert described == {
            "host": "redis.example", "port": 6380, "tls": True,
            "db": 2, "prefix": "p:", "timeout": 1.5,
            "auth_configured": True,
        }
        assert "p@ss" not in json.dumps(described)
        assert secure.key("reset", "1.2.3.4").startswith("p:reset:")

        for invalid_url in (
            "http://localhost:6379",
            "redis://localhost:99999",
            "redis://localhost:6379/notdb",
            "redis://user@localhost:6379/0",
            "redis://localhost:6379?db=1",
        ):
            with pytest.raises(RedisRateLimitError):
                RedisRateLimitBackend(url=invalid_url)
        with pytest.raises(RedisRateLimitError, match="TIMEOUT"):
            RedisRateLimitBackend(
                url="redis://localhost:6379/0", timeout=0.01,
            )
        with pytest.raises(RedisRateLimitError, match="PREFIX"):
            RedisRateLimitBackend(
                url="redis://localhost:6379/0", prefix="bad\nprefix",
            )
        with pytest.raises(RedisRateLimitError, match="parameters"):
            RedisRateLimitBackend(
                url="redis://localhost:6379/0",
            ).check("signup", "x", 0, 60)

        guard = socket.socket()
        guard.bind(("127.0.0.1", 0))
        closed_port = guard.getsockname()[1]
        guard.close()
        unreachable = RedisRateLimitBackend(
            url=(
                f"redis://:super-secret@127.0.0.1:{closed_port}/0"
            ),
            timeout=0.2,
        )
        with pytest.raises(
            RedisRateLimitError, match="connection",
        ) as exc_info:
            unreachable.check("signup", "192.0.2.1", 2, 60)
        assert "super-secret" not in str(exc_info.value)

    def test_redis_http_throttling_all_scopes_and_window_reset(
        self, client, monkeypatch, oauth_env, caplog,
    ):
        from backend.core.redis_rate_limit import RedisRateLimitBackend
        from backend.mcp_oauth_server import (
            auth_server_status,
            create_user,
            set_user_email,
        )

        _enable_flows(monkeypatch)
        caplog.set_level(logging.INFO, logger="jambu.mcp.oauth_server")
        with _FakeRedisServer() as fake:
            monkeypatch.setenv(
                "JAMBU_OAUTH_RATE_LIMIT_BACKEND", "redis",
            )
            monkeypatch.setenv("JAMBU_OAUTH_REDIS_URL", fake.url)
            monkeypatch.setenv(
                "JAMBU_OAUTH_REDIS_PREFIX", "oauth-test:",
            )
            monkeypatch.setenv("JAMBU_OAUTH_REDIS_TIMEOUT", "2")
            monkeypatch.setenv("JAMBU_OAUTH_TRUST_FORWARDED_FOR", "1")
            monkeypatch.setenv("JAMBU_OAUTH_SIGNUP_RATE_LIMIT", "2")
            monkeypatch.setenv("JAMBU_OAUTH_SIGNUP_RATE_WINDOW", "300")
            monkeypatch.setenv("JAMBU_OAUTH_RESET_RATE_LIMIT", "1")
            monkeypatch.setenv("JAMBU_OAUTH_RESET_RATE_WINDOW", "60")
            monkeypatch.setenv(
                "JAMBU_OAUTH_EMAIL_CHANGE_RATE_LIMIT", "1",
            )
            monkeypatch.setenv(
                "JAMBU_OAUTH_EMAIL_CHANGE_RATE_WINDOW", "45",
            )
            ip1 = {"X-Forwarded-For": "203.0.113.50"}
            ip2 = {"X-Forwarded-For": "203.0.113.51"}
            ip3 = {"X-Forwarded-For": "203.0.113.52"}
            for _ in range(3):
                assert client.get(
                    "/oauth/signup", headers=ip1,
                ).status_code == 200
            assert fake.commands == []

            bad = {
                "username": "alice", "email": "alice@example.com",
                "password": "alice-password-1",
                "password_confirm": "different",
            }
            statuses = [
                client.post(
                    "/oauth/signup", data=bad, headers=ip1,
                ).status_code
                for _ in range(3)
            ]
            limited = client.post(
                "/oauth/signup", data={**bad, "password_confirm": "alice-password-1"},
                headers=ip1,
            )
            assert statuses == [400, 400, 429]
            assert limited.status_code == 429
            assert int(limited.headers["Retry-After"]) == 300
            assert "Too many requests" in limited.text
            assert _links(caplog, "verify") == []
            backend = RedisRateLimitBackend(
                url=fake.url, prefix="oauth-test:", timeout=2.0,
            )
            signup_key = backend.key("signup", "203.0.113.50")
            assert fake.keys() == [signup_key]
            assert fake.get(signup_key) == (4, 1300.0)
            assert "203.0.113.50" not in signup_key

            bob = client.post("/oauth/signup", data={
                "username": "bob", "email": "bob@example.com",
                "password": "bob-password-2",
                "password_confirm": "bob-password-2",
            }, headers=ip2)
            assert bob.status_code == 200 and _links(caplog, "verify")
            bob_key = backend.key("signup", "203.0.113.51")
            assert set(fake.keys()) == {signup_key, bob_key}

            assert client.post(
                "/oauth/forgot", data={"identifier": "nobody"},
                headers=ip1,
            ).status_code == 200
            reset_limited = client.post(
                "/oauth/forgot", data={"identifier": "nobody"},
                headers=ip1,
            )
            assert reset_limited.status_code == 429
            assert int(reset_limited.headers["Retry-After"]) == 60
            reset_key = backend.key("reset", "203.0.113.50")
            assert fake.get(reset_key) == (2, 1060.0)

            fake.clock_value += 301
            caplog.clear()
            carol = client.post("/oauth/signup", data={
                "username": "carol", "email": "carol@example.com",
                "password": "carol-password-3",
                "password_confirm": "carol-password-3",
            }, headers=ip1)
            assert carol.status_code == 200
            assert _links(caplog, "verify")
            assert fake.get(signup_key) == (1, 1601.0)
            assert client.post(
                "/oauth/forgot", data={"identifier": "nobody"},
                headers=ip1,
            ).status_code == 200
            assert fake.get(reset_key) == (1, 1361.0)

            create_user("dave", "dave-password-4")
            set_user_email("dave", "dave@example.com")
            _, params = _params()
            login = _password_login(
                client, params, "dave", "dave-password-4",
            )
            assert login.status_code == 200 and "Signed in as" in login.text
            invalid_email = client.post(
                "/oauth/change-email", data={"new_email": "bad-email"},
                headers=ip3,
            )
            email_limited = client.post(
                "/oauth/change-email",
                data={"new_email": "new@example.com"}, headers=ip3,
            )
            assert invalid_email.status_code == 400
            assert email_limited.status_code == 429
            assert int(email_limited.headers["Retry-After"]) == 45
            change_key = backend.key("change_email", "203.0.113.52")
            assert fake.get(change_key) == (2, 1346.0)
            assert set(fake.keys()) == {
                signup_key, reset_key, change_key,
            }
            with sqlite3.connect(oauth_env) as conn:
                assert conn.execute(
                    "SELECT COUNT(*) FROM oauth_ip_throttle"
                ).fetchone()[0] == 0

            status = auth_server_status()["rate_limit_backend"]
            assert status == {
                "backend": "redis",
                "sqlite_fallback": True,
                "fallback_count": 0,
                "last_fallback_error": None,
                "url_configured": True,
                "host": "127.0.0.1",
                "port": fake.port,
                "tls": False,
                "db": 0,
                "prefix": "oauth-test:",
                "timeout": 2.0,
                "auth_configured": False,
            }

    def test_redis_failure_falls_back_to_sqlite_and_reports_status(
        self, client, monkeypatch, oauth_env, caplog,
    ):
        from backend.mcp_oauth_server import auth_server_status

        _enable_flows(monkeypatch)
        caplog.set_level(logging.WARNING, logger="jambu.mcp.oauth_server")
        guard = socket.socket()
        guard.bind(("127.0.0.1", 0))
        closed_port = guard.getsockname()[1]
        try:
            monkeypatch.setenv(
                "JAMBU_OAUTH_RATE_LIMIT_BACKEND", "redis",
            )
            monkeypatch.setenv(
                "JAMBU_OAUTH_REDIS_URL",
                f"redis://:topsecret@127.0.0.1:{closed_port}/0",
            )
            monkeypatch.setenv("JAMBU_OAUTH_REDIS_TIMEOUT", "0.2")
            monkeypatch.setenv("JAMBU_OAUTH_TRUST_FORWARDED_FOR", "1")
            monkeypatch.setenv("JAMBU_OAUTH_SIGNUP_RATE_LIMIT", "1")
            bad = {
                "username": "alice", "email": "alice@example.com",
                "password": "alice-password-1",
                "password_confirm": "different",
            }
            headers = {"X-Forwarded-For": "203.0.113.70"}
            first = client.post(
                "/oauth/signup", data=bad, headers=headers,
            )
            second = client.post(
                "/oauth/signup", data=bad, headers=headers,
            )
        finally:
            guard.close()
        assert first.status_code == 400
        assert second.status_code == 429
        assert int(second.headers["Retry-After"]) >= 1
        assert "Too many requests" in second.text
        with sqlite3.connect(oauth_env) as conn:
            row = conn.execute(
                "SELECT attempt_count, blocked_until FROM oauth_ip_throttle "
                "WHERE scope = 'signup' AND ip = ?",
                ("203.0.113.70",),
            ).fetchone()
        assert row[0] == 2 and row[1] is not None
        status = auth_server_status()["rate_limit_backend"]
        assert status["backend"] == "redis"
        assert status["sqlite_fallback"] is True
        assert status["fallback_count"] >= 2
        assert status["last_fallback_error"]
        assert "127.0.0.1" in status["last_fallback_error"]
        assert status["host"] == "127.0.0.1"
        assert status["port"] == closed_port
        assert status["auth_configured"] is True
        assert "topsecret" not in json.dumps(status)
        assert "falling back to SQLite" in caplog.text

    def test_invalid_rate_limit_backend_and_redis_url_fallback(
        self, client, monkeypatch, oauth_env,
    ):
        from backend.mcp_oauth_server import (
            auth_server_status,
            reset_rate_limit_state,
        )

        _enable_flows(monkeypatch)
        monkeypatch.setenv("JAMBU_OAUTH_TRUST_FORWARDED_FOR", "1")
        monkeypatch.setenv("JAMBU_OAUTH_SIGNUP_RATE_LIMIT", "1")
        bad = {
            "username": "alice", "email": "alice@example.com",
            "password": "alice-password-1",
            "password_confirm": "different",
        }
        ip = {"X-Forwarded-For": "203.0.113.80"}
        monkeypatch.setenv("JAMBU_OAUTH_RATE_LIMIT_BACKEND", "bogus")
        reset_rate_limit_state()
        assert client.post(
            "/oauth/signup", data=bad, headers=ip,
        ).status_code == 400
        assert client.post(
            "/oauth/signup", data=bad, headers=ip,
        ).status_code == 429
        status = auth_server_status()["rate_limit_backend"]
        assert status["backend"] == "bogus"
        assert status["sqlite_fallback"] is True
        assert status["fallback_count"] >= 2
        assert "must be sqlite or redis" in status["error"]
        assert "unsupported" in status["last_fallback_error"]

        reset_rate_limit_state()
        monkeypatch.setenv("JAMBU_OAUTH_RATE_LIMIT_BACKEND", "redis")
        monkeypatch.setenv(
            "JAMBU_OAUTH_REDIS_URL", "http://not-redis:6379/0",
        )
        ip2 = {"X-Forwarded-For": "203.0.113.81"}
        assert client.post(
            "/oauth/signup", data=bad, headers=ip2,
        ).status_code == 400
        assert client.post(
            "/oauth/signup", data=bad, headers=ip2,
        ).status_code == 429
        status = auth_server_status()["rate_limit_backend"]
        assert status["backend"] == "redis"
        assert status["url_configured"] is True
        assert status["sqlite_fallback"] is True
        assert status["fallback_count"] >= 2
        assert "redis:// or rediss://" in status["error"]
        assert "redis:// or rediss://" in status["last_fallback_error"]
        with sqlite3.connect(oauth_env) as conn:
            counts = dict(conn.execute(
                "SELECT ip, attempt_count FROM oauth_ip_throttle "
                "WHERE scope = 'signup'"
            ).fetchall())
        assert counts["203.0.113.80"] == 2
        assert counts["203.0.113.81"] == 2


class TestEmailTemplatesAndFlows:
    def test_custom_templates_resend_and_fallback(
        self, client, monkeypatch, oauth_env, caplog, tmp_path,
    ):
        _enable_flows(monkeypatch)
        caplog.set_level(logging.INFO, logger="jambu.mcp.oauth_server")
        monkeypatch.setenv("JAMBU_OAUTH_EMAIL_TEMPLATES", json.dumps({
            "verify": {
                "subject": "Custom Verify {username}",
                "body": (
                    "Hi {username} open {link} exp={expires_hours}h "
                    "app={app_name}"
                ),
            },
            "reset": {
                "subject": "Custom Reset {email}",
                "body": "Reset {link} exp={expires_minutes}m",
            },
        }))
        payload = {
            "username": "alice", "email": "alice@example.com",
            "password": "alice-password-1",
            "password_confirm": "alice-password-1",
        }
        signup = client.post("/oauth/signup", data=payload)
        assert signup.status_code == 200
        assert '<a href="/oauth/resend">' in signup.text
        assert "Custom Verify alice" in caplog.text
        assert "Hi alice open http://testserver/oauth/verify?token=" in caplog.text
        assert "exp=24h app=Jambubrowser" in caplog.text
        token1 = _links(caplog, "verify")[-1]

        assert client.get("/oauth/resend").status_code == 200
        templates_dir = tmp_path / "templates"
        templates_dir.mkdir()
        (templates_dir / "verify_subject.txt").write_text(
            "Dir Verify {username}", encoding="utf-8",
        )
        (templates_dir / "verify_body.txt").write_text(
            "Dir body {link} minutes={expires_minutes}", encoding="utf-8",
        )
        monkeypatch.setenv("JAMBU_OAUTH_EMAIL_TEMPLATES_DIR", str(templates_dir))
        caplog.clear()
        resent = client.post("/oauth/resend", data={
            "identifier": "ALICE@example.com",
        })
        assert resent.status_code == 200
        assert "If a pending signup matches" in resent.text
        assert "Dir Verify alice" in caplog.text
        assert "Dir body http://testserver/oauth/verify?token=" in caplog.text
        assert "minutes=1440" in caplog.text
        token2 = _links(caplog, "verify")[-1]
        assert token2 != token1
        assert client.get("/oauth/verify", params={"token": token1}).status_code == 400
        assert client.get("/oauth/verify", params={"token": token2}).status_code == 200

        caplog.clear()
        unknown = client.post("/oauth/resend", data={"identifier": "nobody"})
        assert unknown.status_code == 200
        assert "If a pending signup matches" in unknown.text
        assert _links(caplog, "verify") == []
        verified_again = client.post(
            "/oauth/resend", data={"identifier": "alice"},
        )
        assert verified_again.status_code == 200
        assert _links(caplog, "verify") == []

        from backend.mcp_oauth_server import set_user_email

        assert set_user_email("alice", "alice@example.com") is True
        monkeypatch.delenv("JAMBU_OAUTH_EMAIL_TEMPLATES_DIR")
        caplog.clear()
        forgot = client.post("/oauth/forgot", data={"identifier": "alice"})
        assert forgot.status_code == 200
        assert "Custom Reset alice@example.com" in caplog.text
        assert "Reset http://testserver/oauth/reset?token=" in caplog.text
        assert "exp=30m" in caplog.text
        assert _links(caplog, "reset")

        monkeypatch.setenv("JAMBU_OAUTH_EMAIL_TEMPLATES", json.dumps({
            "verify": {
                "subject": "Broken {missing}", "body": "Broken {missing}",
            },
        }))
        caplog.clear()
        fallback = client.post("/oauth/signup", data={
            "username": "bob", "email": "bob@example.com",
            "password": "bob-password-2", "password_confirm": "bob-password-2",
        })
        assert fallback.status_code == 200
        assert "Verify your Jambubrowser account" in caplog.text
        assert "using defaults" in caplog.text
        assert _links(caplog, "verify")

    def test_change_email_flow_errors_expiry_and_rate_limit(
        self, client, monkeypatch, oauth_env, caplog,
    ):
        from backend.mcp_oauth_server import (
            create_user,
            disable_user,
            provision_oidc_user,
            request_email_change,
            set_user_email,
        )

        _enable_flows(monkeypatch)
        caplog.set_level(logging.INFO, logger="jambu.mcp.oauth_server")
        monkeypatch.setenv("JAMBU_OAUTH_TRUST_FORWARDED_FOR", "1")
        monkeypatch.setenv("JAMBU_OAUTH_EMAIL_CHANGE_RATE_LIMIT", "2")
        create_user("alice", "alice-password-1")
        create_user("bob", "bob-password-2")
        set_user_email("alice", "old@example.com")
        set_user_email("bob", "bob@example.com")

        assert client.get("/oauth/change-email").status_code == 401
        assert client.post(
            "/oauth/change-email", data={"new_email": "x@example.com"},
        ).status_code == 401
        _, params = _params()
        login = _password_login(
            client, params, "alice", "alice-password-1",
        )
        assert login.status_code == 200 and "Signed in as" in login.text
        passkeys_page = client.get("/oauth/passkeys")
        assert passkeys_page.status_code == 200
        assert "/oauth/change-email" in passkeys_page.text
        form = client.get("/oauth/change-email")
        assert form.status_code == 200
        assert "old@example.com" in form.text and 'name="new_email"' in form.text

        ip1 = {"X-Forwarded-For": "198.51.100.20"}
        ip2 = {"X-Forwarded-For": "198.51.100.21"}
        invalid = client.post(
            "/oauth/change-email", data={"new_email": "bad-email"}, headers=ip1,
        )
        assert invalid.status_code == 400 and "invalid email" in invalid.text
        duplicate = client.post("/oauth/change-email", data={
            "new_email": "bob@example.com",
        }, headers=ip1)
        assert duplicate.status_code == 409 and "already registered" in duplicate.text
        caplog.clear()
        limited = client.post("/oauth/change-email", data={
            "new_email": "new@example.com",
        }, headers=ip1)
        assert limited.status_code == 429
        assert int(limited.headers["Retry-After"]) >= 1
        assert _links(caplog, "change-email/verify") == []

        accepted = client.post("/oauth/change-email", data={
            "new_email": "New@Example.com",
        }, headers=ip2)
        assert accepted.status_code == 200
        assert "Check your new email" in accepted.text
        assert "Confirm your new Jambubrowser email" in caplog.text
        token = _links(caplog, "change-email/verify")[-1]
        with sqlite3.connect(oauth_env) as conn:
            stored_hash = conn.execute(
                "SELECT token_hash FROM oauth_email_change_tokens"
            ).fetchone()[0]
        assert token not in stored_hash
        assert client.get("/oauth/change-email").text.find("old@example.com") >= 0

        verified = client.get(
            "/oauth/change-email/verify", params={"token": token},
        )
        assert verified.status_code == 200
        assert "Email updated" in verified.text
        assert "new@example.com" in verified.text
        with sqlite3.connect(oauth_env) as conn:
            assert conn.execute(
                "SELECT email FROM oauth_users WHERE username = 'alice'"
            ).fetchone()[0] == "new@example.com"
        assert client.get(
            "/oauth/change-email/verify", params={"token": token},
        ).status_code == 400

        unchanged = client.post("/oauth/change-email", data={
            "new_email": "new@example.com",
        }, headers={"X-Forwarded-For": "198.51.100.22"})
        assert unchanged.status_code == 400
        assert "unchanged" in unchanged.text

        import backend.mcp_oauth_server as oauth_server

        original_deliver = oauth_server._render_and_deliver_email
        monkeypatch.setattr(
            oauth_server, "_render_and_deliver_email",
            lambda *a, **k: (_ for _ in ()).throw(RuntimeError("smtp down")),
        )
        failed = client.post("/oauth/change-email", data={
            "new_email": "third@example.com",
        }, headers={"X-Forwarded-For": "198.51.100.23"})
        assert failed.status_code == 503
        assert "Email delivery failed" in failed.text
        with sqlite3.connect(oauth_env) as conn:
            assert conn.execute(
                "SELECT COUNT(*) FROM oauth_email_change_tokens "
                "WHERE username = 'alice'"
            ).fetchone()[0] == 0
        monkeypatch.setattr(
            oauth_server, "_render_and_deliver_email", original_deliver,
        )

        pending = request_email_change("alice", "fourth@example.com")
        with sqlite3.connect(oauth_env) as conn:
            conn.execute(
                "UPDATE oauth_email_change_tokens SET expires_at = ?",
                (time.time() - 1,),
            )
        assert client.get(
            "/oauth/change-email/verify", params={"token": pending["token"]},
        ).status_code == 400

        provision_oidc_user("https://idp.example", {
            "sub": "sso-1", "preferred_username": "federated",
        })
        with pytest.raises(ValueError, match="identity provider"):
            request_email_change("federated", "fed@example.com")
        disable_user("alice")
        with pytest.raises(ValueError, match="disabled"):
            request_email_change("alice", "fifth@example.com")
