"""Redis-compatible fixed-window IP rate limiting for OAuth abuse controls.

Uses a small standard-library RESP2 client (no third-party Redis SDK) so
multiple OAuth server workers can share per-IP signup/reset/change-email
throttle counters. Each check opens a short-lived connection, optionally
authenticates/selects a database/TLS, updates a hashed namespaced fixed-window
key, and returns the same ``(allowed, retry_after)`` contract as the SQLite
fallback. All transport/configuration errors raise ``RedisRateLimitError`` so
the OAuth server can record the failure and fall back to SQLite.
"""
from __future__ import annotations

import hashlib
import math
import os
import socket
import ssl
from typing import Any, Optional
from urllib.parse import unquote, urlsplit

DEFAULT_REDIS_URL = "redis://127.0.0.1:6379/0"
DEFAULT_REDIS_PREFIX = "jambu:oauth:ratelimit:"
DEFAULT_REDIS_TIMEOUT = 1.0
MIN_REDIS_TIMEOUT = 0.05
MAX_REDIS_TIMEOUT = 30.0
MAX_PREFIX_LENGTH = 128


class RedisRateLimitError(RuntimeError):
    """Raised when the Redis-compatible throttle backend fails or is misconfigured."""


class RedisRateLimitBackend:
    """Stateless Redis RESP2 client for per-IP fixed-window throttling."""

    def __init__(
        self, url: str = DEFAULT_REDIS_URL,
        prefix: str = DEFAULT_REDIS_PREFIX,
        timeout: float = DEFAULT_REDIS_TIMEOUT,
    ):
        """Parse and validate a redis/rediss URL, key prefix and timeout."""
        raw_url = str(url or "").strip()
        if not raw_url:
            raise RedisRateLimitError("JAMBU_OAUTH_REDIS_URL is empty")
        parts = urlsplit(raw_url)
        if parts.scheme not in ("redis", "rediss"):
            raise RedisRateLimitError(
                "JAMBU_OAUTH_REDIS_URL must use redis:// or rediss://"
            )
        if parts.query or parts.fragment:
            raise RedisRateLimitError(
                "JAMBU_OAUTH_REDIS_URL must not include a query or fragment"
            )
        try:
            host = parts.hostname
            port = parts.port
        except ValueError as exc:
            raise RedisRateLimitError(f"invalid Redis URL: {exc}") from exc
        if not host:
            raise RedisRateLimitError("JAMBU_OAUTH_REDIS_URL requires a host")
        self.host = host
        self.port = int(port or 6379)
        if not 1 <= self.port <= 65535:
            raise RedisRateLimitError("JAMBU_OAUTH_REDIS_URL has invalid port")
        self.tls = parts.scheme == "rediss"
        db_path = (parts.path or "").strip("/")
        if not db_path:
            self.db = 0
        elif db_path.isdigit():
            self.db = int(db_path)
        else:
            raise RedisRateLimitError(
                "JAMBU_OAUTH_REDIS_URL database path must be an integer"
            )
        self.username = (
            unquote(parts.username) if parts.username is not None else None
        )
        self.password = (
            unquote(parts.password) if parts.password is not None else None
        )
        if self.username and self.password is None:
            raise RedisRateLimitError(
                "Redis URL username requires a password"
            )
        clean_prefix = str(
            prefix if prefix is not None else DEFAULT_REDIS_PREFIX
        ).strip() or DEFAULT_REDIS_PREFIX
        if len(clean_prefix) > MAX_PREFIX_LENGTH or any(
            ord(ch) < 32 or ord(ch) == 127 for ch in clean_prefix
        ):
            raise RedisRateLimitError(
                "JAMBU_OAUTH_REDIS_PREFIX must be <=128 printable characters"
            )
        self.prefix = clean_prefix
        try:
            timeout_val = float(timeout)
        except (TypeError, ValueError) as exc:
            raise RedisRateLimitError(
                "JAMBU_OAUTH_REDIS_TIMEOUT must be numeric"
            ) from exc
        if not MIN_REDIS_TIMEOUT <= timeout_val <= MAX_REDIS_TIMEOUT:
            raise RedisRateLimitError(
                f"JAMBU_OAUTH_REDIS_TIMEOUT must be between "
                f"{MIN_REDIS_TIMEOUT} and {MAX_REDIS_TIMEOUT} seconds"
            )
        self.timeout = timeout_val

    @classmethod
    def from_env(cls) -> "RedisRateLimitBackend":
        """Build a backend from JAMBU_OAUTH_REDIS_URL/PREFIX/TIMEOUT."""
        url = (
            (os.environ.get("JAMBU_OAUTH_REDIS_URL") or "").strip()
            or DEFAULT_REDIS_URL
        )
        prefix = (
            (os.environ.get("JAMBU_OAUTH_REDIS_PREFIX") or "").strip()
            or DEFAULT_REDIS_PREFIX
        )
        raw_timeout = (
            os.environ.get("JAMBU_OAUTH_REDIS_TIMEOUT") or ""
        ).strip()
        if raw_timeout:
            try:
                timeout = float(raw_timeout)
            except ValueError as exc:
                raise RedisRateLimitError(
                    "JAMBU_OAUTH_REDIS_TIMEOUT must be numeric"
                ) from exc
        else:
            timeout = DEFAULT_REDIS_TIMEOUT
        return cls(url=url, prefix=prefix, timeout=timeout)

    def describe(self) -> dict[str, Any]:
        """Return non-secret connection metadata (never username/password)."""
        return {
            "host": self.host,
            "port": self.port,
            "tls": self.tls,
            "db": self.db,
            "prefix": self.prefix,
            "timeout": self.timeout,
            "auth_configured": self.password is not None,
        }

    def key(self, scope: str, ip: str) -> str:
        """Return a namespaced Redis key for scope and hashed client IP."""
        digest = hashlib.sha256(str(ip).encode("utf-8")).hexdigest()[:32]
        return f"{self.prefix}{scope}:{digest}"

    def check(
        self, scope: str, ip: str, max_attempts: int, window: float,
    ) -> tuple[bool, int]:
        """Record one attempt and return ``(allowed, retry_after_seconds)``."""
        if max_attempts < 1 or window <= 0:
            raise RedisRateLimitError("invalid rate-limit parameters")
        key = self.key(scope, ip)
        window_ms = max(1, int(round(float(window) * 1000)))
        sock: Optional[socket.socket] = None
        reader: Any = None
        try:
            sock, reader = self._connect()
            set_reply = self._command(
                sock, reader, "SET", key, "1", "NX", "PX", str(window_ms),
            )
            if set_reply == "OK":
                count = 1
            else:
                incr_reply = self._command(sock, reader, "INCR", key)
                if not isinstance(incr_reply, int):
                    raise RedisRateLimitError(
                        "Redis INCR returned non-integer reply"
                    )
                count = incr_reply
                if count == 1:
                    expire_reply = self._command(
                        sock, reader, "PEXPIRE", key, str(window_ms),
                    )
                    if not isinstance(expire_reply, int):
                        raise RedisRateLimitError(
                            "Redis PEXPIRE returned non-integer reply"
                        )
            if count <= max_attempts:
                return True, 0
            ttl_reply = self._command(sock, reader, "PTTL", key)
            if not isinstance(ttl_reply, int):
                raise RedisRateLimitError(
                    "Redis PTTL returned non-integer reply"
                )
            retry_after = (
                1 if ttl_reply <= 0
                else max(1, int(math.ceil(ttl_reply / 1000.0)))
            )
            return False, retry_after
        finally:
            if reader is not None:
                try:
                    reader.close()
                except OSError:
                    pass
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass

    def claim_once(self, key: str, ttl_seconds: int) -> bool:
        """Atomically claim *key* once with SET NX EX; return True if first."""
        if not isinstance(key, str) or not key.strip():
            raise RedisRateLimitError("Redis replay key is invalid")
        try:
            ttl = int(ttl_seconds)
        except (TypeError, ValueError) as exc:
            raise RedisRateLimitError("Redis replay TTL is invalid") from exc
        if ttl < 1:
            raise RedisRateLimitError("Redis replay TTL must be at least 1s")
        sock: Optional[socket.socket] = None
        reader: Any = None
        try:
            sock, reader = self._connect()
            reply = self._command(
                sock, reader, "SET", key, "1", "NX", "EX", str(ttl),
            )
            if reply == "OK":
                return True
            if reply is None:
                return False
            raise RedisRateLimitError("unexpected Redis replay SET reply")
        finally:
            if reader is not None:
                try:
                    reader.close()
                except OSError:
                    pass
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass

    def _connect(self) -> tuple[socket.socket, Any]:
        sock: Optional[socket.socket] = None
        try:
            sock = socket.create_connection(
                (self.host, self.port), timeout=self.timeout,
            )
            sock.settimeout(self.timeout)
            if self.tls:
                context = ssl.create_default_context()
                sock = context.wrap_socket(sock, server_hostname=self.host)
            reader = sock.makefile("rb")
        except Exception as exc:  # noqa: BLE001 - connection/TLS failure
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
            raise RedisRateLimitError(
                f"Redis rate-limit connection to {self.host}:{self.port} "
                f"failed: {str(exc)[:160]}"
            ) from exc
        try:
            if self.password is not None:
                if self.username and self.username != "default":
                    reply = self._command(
                        sock, reader, "AUTH", self.username, self.password,
                    )
                else:
                    reply = self._command(sock, reader, "AUTH", self.password)
                if reply != "OK":
                    raise RedisRateLimitError("Redis AUTH was rejected")
            if self.db:
                reply = self._command(sock, reader, "SELECT", str(self.db))
                if reply != "OK":
                    raise RedisRateLimitError("Redis SELECT was rejected")
        except Exception:
            try:
                reader.close()
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
            raise
        return sock, reader

    def _command(
        self, sock: socket.socket, reader: Any, *parts: str,
    ) -> Any:
        chunks = [f"*{len(parts)}\r\n".encode("ascii")]
        for part in parts:
            raw = str(part).encode("utf-8")
            chunks.append(f"${len(raw)}\r\n".encode("ascii"))
            chunks.append(raw)
            chunks.append(b"\r\n")
        try:
            sock.sendall(b"".join(chunks))
            return self._read_reply(reader)
        except RedisRateLimitError:
            raise
        except Exception as exc:  # noqa: BLE001 - socket/shutdown failure
            raise RedisRateLimitError(
                f"Redis rate-limit command failed: {str(exc)[:160]}"
            ) from exc

    @staticmethod
    def _read_reply(reader: Any) -> Any:
        line = reader.readline()
        if not line:
            raise RedisRateLimitError("Redis closed connection before reply")
        if not line.endswith(b"\r\n"):
            raise RedisRateLimitError("malformed Redis reply line")
        prefix = line[:1]
        body = line[1:-2]
        if prefix == b"+":
            return body.decode("utf-8", errors="replace")
        if prefix == b"-":
            detail = body.decode("utf-8", errors="replace")[:200]
            raise RedisRateLimitError(f"Redis error: {detail}")
        if prefix == b":":
            try:
                return int(body)
            except ValueError as exc:
                raise RedisRateLimitError(
                    "malformed Redis integer reply"
                ) from exc
        if prefix == b"$":
            try:
                length = int(body)
            except ValueError as exc:
                raise RedisRateLimitError(
                    "malformed Redis bulk length"
                ) from exc
            if length == -1:
                return None
            if length < 0:
                raise RedisRateLimitError("invalid Redis bulk length")
            data = reader.read(length + 2)
            if len(data) != length + 2 or not data.endswith(b"\r\n"):
                raise RedisRateLimitError("truncated Redis bulk reply")
            return data[:length]
        raise RedisRateLimitError(
            f"unexpected Redis reply type: {prefix!r}"
        )
