"""Single egress policy for the runtime.

The promise is simple to state and easy to undermine: *no data leaves the
machine unless the operator explicitly allows it.* Every outbound path must
therefore pass one policy, and the policy must be enforced at the last hop
we control — not only in a URL validator that a new caller can forget.

Three modes:

``offline``
    Loopback only. This is the default. A local web app on
    ``127.0.0.1``/``localhost`` works; public and private-LAN destinations do
    not. Link-local/metadata addresses are always blocked.

``local``
    Loopback plus RFC1918/ULA private addresses. Use this for a local Docker
    network, a VM, or a LAN service. Public internet remains blocked.

``online``
    Public destinations are allowed, subject to each caller's own allowlist.
    This is the explicit opt-in for cloud models, web search, and remote sites.

Browser sessions have a second, per-session policy in
``backend/modules/browser_debug.py`` (``NetworkPolicy``) because a page can
issue subresource, WebSocket and redirect requests that never pass through
Python. Both policies call :func:`get_egress` so there is one definition of
"local".
"""
from __future__ import annotations

import ipaddress
import logging
import os
import socket
from dataclasses import dataclass
from enum import Enum
from typing import Optional, Union
from urllib.parse import urlparse

import httpx

log = logging.getLogger("jambu.egress")

MODE_ENV = "JAMBU_EGRESS_MODE"
ALLOW_INTERNET_ENV = "JAMBU_ALLOW_INTERNET"

_LOOPBACK_HOSTS = {
    "localhost", "localhost.localdomain", "127.0.0.1", "::1", "0:0:0:0:0:0:0:1",
}
_METADATA_HOSTS = {
    "metadata.google.internal", "metadata.goog", "instance-data",
}


class EgressMode(str, Enum):
    OFFLINE = "offline"
    LOCAL = "local"
    ONLINE = "online"


class EgressBlocked(RuntimeError):
    """Raised when a destination is outside the current egress mode.

    It intentionally carries the decision so callers can surface a typed
    reason (``offline``, ``local_only``, ``link_local``) instead of a generic
    connection error.
    """

    def __init__(self, decision: "EgressDecision"):
        self.decision = decision
        super().__init__(
            f"egress blocked ({decision.reason}): {decision.host or '?'}"
            + (f" [{decision.address}]" if decision.address else "")
        )


@dataclass(frozen=True)
class EgressDecision:
    allowed: bool
    reason: str
    mode: str
    host: str = ""
    address: str = ""
    port: Optional[int] = None

    def to_dict(self) -> dict:
        return {
            "allowed": self.allowed,
            "reason": self.reason,
            "mode": self.mode,
            "host": self.host,
            "address": self.address,
            "port": self.port,
        }


_MODE_OVERRIDE: Optional[EgressMode] = None


def _env_mode() -> EgressMode:
    raw = (os.environ.get(MODE_ENV) or "").strip().lower()
    if raw in (m.value for m in EgressMode):
        return EgressMode(raw)
    # A single explicit flag is friendlier than remembering the mode name.
    if (os.environ.get(ALLOW_INTERNET_ENV) or "").strip().lower() in (
        "1", "true", "yes", "on",
    ):
        return EgressMode.ONLINE
    return EgressMode.OFFLINE


def current_mode() -> EgressMode:
    return _MODE_OVERRIDE or _env_mode()


def set_mode(mode: Union[str, EgressMode]) -> EgressMode:
    """Set a process-wide override (tests, a UI switch, a CLI flag)."""
    global _MODE_OVERRIDE
    value = mode if isinstance(mode, EgressMode) else EgressMode(str(mode).lower())
    _MODE_OVERRIDE = value
    return value


def reset_mode() -> None:
    global _MODE_OVERRIDE
    _MODE_OVERRIDE = None


def _is_loopback(address: str) -> bool:
    try:
        return ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False


def _is_link_local(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return ip.is_link_local or str(ip) in {"169.254.169.254", "fd00:ec2::254"}


def _is_private(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback or ip.is_link_local


def _is_blocked_special(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return True
    return (
        ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


class EgressPolicy:
    """One policy, three modes, no per-caller exceptions."""

    def __init__(self, mode: Optional[Union[str, EgressMode]] = None):
        self._mode = (
            mode if isinstance(mode, EgressMode)
            else EgressMode(str(mode).lower()) if mode
            else None
        )

    @property
    def mode(self) -> EgressMode:
        return self._mode or current_mode()

    def _resolve(self, host: str, port: Optional[int]) -> list[str]:
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError:
            return []
        out = []
        for info in infos:
            try:
                out.append(str(info[4][0]))
            except (IndexError, TypeError):
                continue
        return out

    def check_host(
        self, host: str, port: Optional[int] = None, *, allow_private: bool = False,
    ) -> EgressDecision:
        """Decide whether ``host`` is reachable under the current mode."""
        mode = self.mode
        host = (host or "").strip().lower().rstrip(".")
        if not host:
            return EgressDecision(False, "invalid_host", mode.value, host=host, port=port)
        if host in _METADATA_HOSTS:
            return EgressDecision(False, "metadata_service", mode.value, host=host, port=port)
        if host in _LOOPBACK_HOSTS:
            return EgressDecision(True, "loopback", mode.value, host=host, port=port)

        # inet_aton numeric spellings (2130706433, 0x7f000001, 127.1 …) decode
        # deterministically here rather than trusting the platform resolver
        # to spell them the same way the connect path will. Malformed numeric
        # forms fail closed instead of falling through to a DNS lookup.
        try:
            from backend.core.security import decode_numeric_ipv4_host

            decoded = decode_numeric_ipv4_host(host)
        except ValueError:
            return EgressDecision(False, "invalid_host_encoding", mode.value, host=host, port=port)
        if decoded is not None:
            addresses = [str(decoded)]
        else:
            # Literal IPs are checked without DNS.
            try:
                literal = ipaddress.ip_address(host)
                addresses = [str(literal)]
            except ValueError:
                addresses = self._resolve(host, port)

        if not addresses:
            # Cannot prove the destination is local. Fail closed for the two
            # private modes; online lets the connection fail naturally.
            if mode is EgressMode.ONLINE:
                return EgressDecision(True, "resolved_by_network", mode.value, host=host, port=port)
            return EgressDecision(False, "unresolvable", mode.value, host=host, port=port)

        # A hostname with mixed public/private answers is not trusted.
        for address in addresses:
            if _is_blocked_special(address):
                return EgressDecision(False, "reserved_address", mode.value, host=host, address=address, port=port)
            if _is_link_local(address):
                return EgressDecision(False, "link_local", mode.value, host=host, address=address, port=port)
            if _is_loopback(address):
                continue
            if _is_private(address):
                if mode is EgressMode.OFFLINE and not allow_private:
                    return EgressDecision(False, "offline", mode.value, host=host, address=address, port=port)
                continue
            # Public address.
            if mode is not EgressMode.ONLINE:
                return EgressDecision(
                    False, "local_only" if mode is EgressMode.LOCAL else "offline",
                    mode.value, host=host, address=address, port=port,
                )
        return EgressDecision(True, "allowed", mode.value, host=host, address=addresses[0], port=port)

    def check_url(self, url: str) -> EgressDecision:
        if not url or not isinstance(url, str):
            return EgressDecision(False, "invalid_url", self.mode.value)
        try:
            parsed = urlparse(url)
        except (TypeError, ValueError):
            return EgressDecision(False, "invalid_url", self.mode.value)
        scheme = (parsed.scheme or "").lower()
        if scheme not in {"http", "https"}:
            return EgressDecision(False, "blocked_scheme", self.mode.value, host=parsed.hostname or "")
        host = (parsed.hostname or "").lower().rstrip(".")
        try:
            port = int(parsed.port) if parsed.port else (443 if scheme == "https" else 80)
        except (TypeError, ValueError):
            return EgressDecision(False, "invalid_port", self.mode.value, host=host)
        return self.check_host(host, port)


_POLICY = EgressPolicy()


def get_egress() -> EgressPolicy:
    return _POLICY


def check_url(url: str) -> EgressDecision:
    return get_egress().check_url(url)


def status() -> dict:
    mode = current_mode()
    try:
        from backend.core.egress_isolation import isolation_status

        isolation = isolation_status()
    except Exception:  # noqa: BLE001 - status must remain available
        log.debug("egress isolation status unavailable", exc_info=True)
        isolation = None
    return {
        "mode": mode.value,
        "default_mode": _env_mode().value,
        "offline": mode is EgressMode.OFFLINE,
        "allow_internet": mode is EgressMode.ONLINE,
        "env": {MODE_ENV: os.environ.get(MODE_ENV, ""),
                ALLOW_INTERNET_ENV: os.environ.get(ALLOW_INTERNET_ENV, "")},
        "isolation": isolation,
    }


class GuardedAsyncTransport(httpx.AsyncBaseTransport):
    """httpx transport that refuses destinations outside the egress policy."""

    def __init__(self, inner: httpx.AsyncBaseTransport):
        self._inner = inner

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        decision = get_egress().check_url(str(request.url))
        if not decision.allowed:
            raise EgressBlocked(decision)
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


class GuardedSyncTransport(httpx.BaseTransport):
    """Synchronous counterpart for the few ``httpx.Client`` call sites."""

    def __init__(self, inner: httpx.BaseTransport):
        self._inner = inner

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        decision = get_egress().check_url(str(request.url))
        if not decision.allowed:
            raise EgressBlocked(decision)
        return self._inner.handle_request(request)

    def close(self) -> None:
        self._inner.close()


def wrap_async_client(client: httpx.AsyncClient) -> httpx.AsyncClient:
    """Install the guard on an existing client, preserving its transport."""
    transport = getattr(client, "_transport", None)
    if transport is None or isinstance(transport, GuardedAsyncTransport):
        return client
    client._transport = GuardedAsyncTransport(transport)
    return client


def wrap_sync_client(client: httpx.Client) -> httpx.Client:
    transport = getattr(client, "_transport", None)
    if transport is None or isinstance(transport, GuardedSyncTransport):
        return client
    client._transport = GuardedSyncTransport(transport)
    return client
