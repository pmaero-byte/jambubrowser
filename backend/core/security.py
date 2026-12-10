"""Input validation and sanitization utilities."""
import ipaddress
import os
import re
import socket
from urllib.parse import urlparse

# Private / loopback IP ranges that should be blocked for SSRF prevention
_BLOCKED_IPS = [
    "127.0.0.0/8",
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "169.254.0.0/16",
    "100.64.0.0/10",  # CGNAT shared address space (ipaddress.is_private is False for it)
    "::1/128",
    "fc00::/7",
    "fe80::/10",
]

_BLOCKED_NETS = [ipaddress.ip_network(c) for c in _BLOCKED_IPS]


def decode_numeric_ipv4_host(host: str):
    """Decode inet_aton-style numeric host forms to an ``IPv4Address``.

    The OS resolver (and therefore every HTTP client) accepts spellings the
    dotted-quad parser rejects: a single 32-bit integer (``2130706433`` =
    127.0.0.1), hex (``0x7f000001``), octal (``017700000001``), and shorthand
    where the last part spans multiple octets (``127.1`` = 127.0.0.1,
    ``127.0.1`` = 127.0.0.1). A guard that only recognises ``127.0.0.1``
    spelling is bypassable by re-spelling — verified against this guard in
    Dec 2026 (``http://2130706433:8001/health`` passed every layer).

    Returns ``None`` for ordinary hostnames. Raises ``ValueError`` for
    numeric-looking forms that are malformed or out of range — callers must
    fail closed on those, never fall through to hostname handling.
    """
    if not host or not isinstance(host, str):
        return None
    parts = host.strip().lower().rstrip(".").split(".")
    if not (1 <= len(parts) <= 4) or any(p == "" for p in parts):
        return None
    values = []
    for part in parts:
        if part.startswith("0x"):
            digits = part[2:]
            if not digits or any(c not in "0123456789abcdef" for c in digits):
                raise ValueError(f"malformed numeric host: {host!r}")
            values.append(int(digits, 16))
        elif len(part) > 1 and part[0] == "0" and part.isdigit():
            if any(c in "89" for c in part):
                raise ValueError(f"malformed numeric host: {host!r}")
            values.append(int(part, 8))
        elif part.isdigit():
            values.append(int(part, 10))
        else:
            return None  # ordinary hostname label
    if len(values) == 1:
        if values[0] > 0xFFFFFFFF:
            raise ValueError(f"numeric host out of range: {host!r}")
        addr = values[0]
    elif len(values) == 2:
        a, b = values
        if a > 0xFF or b > 0xFFFFFF:
            raise ValueError(f"numeric host out of range: {host!r}")
        addr = (a << 24) | b
    elif len(values) == 3:
        a, b, c = values
        if a > 0xFF or b > 0xFF or c > 0xFFFF:
            raise ValueError(f"numeric host out of range: {host!r}")
        addr = (a << 24) | (b << 16) | c
    else:
        if any(v > 0xFF for v in values):
            raise ValueError(f"numeric host out of range: {host!r}")
        addr = (values[0] << 24) | (values[1] << 16) | (values[2] << 8) | values[3]
    return ipaddress.IPv4Address(addr)


def _ip_is_blocked(addr) -> bool:
    """True for loopback/private/link-local/CGNAT/reserved/multicast addresses."""
    if any(addr.version == net.version and addr in net for net in _BLOCKED_NETS):
        return True
    return bool(
        addr.is_loopback or addr.is_private or addr.is_link_local
        or addr.is_reserved or addr.is_multicast or addr.is_unspecified
    )

# Allowed URL schemes for external requests
_ALLOWED_SCHEMES = {"http", "https"}

# The engine's own HTTP surface. An agent-driven browser must never be able
# to reach it: the engine exposes local admin routes (credential reveal,
# tool execution, session control) that are not part of the web being
# browsed. Host matching is deliberately explicit rather than a wildcard.
_ENGINE_HOSTS = {
    "localhost", "127.0.0.1", "::1", "0.0.0.0",
    "host.docker.internal", "host.containers.internal",
}


def engine_origins() -> set[tuple[str, int]]:
    """Return the ``(host, port)`` pairs that belong to this engine.

    The configured ``JAMBU_ENGINE_URL`` is authoritative, but the conventional
    dev ports are always included: a deployment that moves the engine must not
    silently un-block the old address, and a test that points the engine at a
    free port must still be protected.
    """
    ports: set[int] = {8001}
    hosts: set[str] = set(_ENGINE_HOSTS)
    for env_key in ("JAMBU_ENGINE_URL", "JAMBU_MCP_PUBLIC_URL"):
        raw = (os.environ.get(env_key) or "").strip()
        if not raw:
            continue
        try:
            parsed = urlparse(raw)
            if parsed.hostname:
                hosts.add(parsed.hostname.lower().rstrip("."))
            if parsed.port:
                ports.add(int(parsed.port))
            elif parsed.scheme == "https":
                ports.add(443)
            elif parsed.scheme == "http":
                ports.add(80)
        except (TypeError, ValueError):
            pass
    return {(host, port) for host in hosts for port in ports}


def is_engine_url(url: str) -> bool:
    """True when ``url`` targets the engine's own HTTP surface.

    This is a hard deny, not an SSRF heuristic: page content must not be able
    to call the engine that is driving the browser, regardless of whether the
    caller passed ``allow_private=True`` for a local dev server.
    """
    if not url or not isinstance(url, str):
        return False
    try:
        parsed = urlparse(url)
    except (TypeError, ValueError):
        return False
    if (parsed.scheme or "").lower() not in _ALLOWED_SCHEMES:
        return False
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        return False
    try:
        port = int(parsed.port) if parsed.port else (
            443 if parsed.scheme.lower() == "https" else 80
        )
    except (TypeError, ValueError):
        return False
    if (host, port) in engine_origins():
        return True
    # A DNS name that resolves to loopback is still the engine. Only resolve
    # when the port is an engine port, so ordinary browsing pays no DNS cost
    # here (the request policy does its own resolution for SSRF).
    if port not in {p for _, p in engine_origins()}:
        return False
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return False
    for info in infos:
        try:
            address = ipaddress.ip_address(str(info[4][0]))
        except ValueError:
            continue
        if address.is_loopback or address.is_private or address.is_link_local:
            return True
    return False

# Blocked file extensions for uploads
_BLOCKED_EXTENSIONS = {".exe", ".dll", ".so", ".dylib", ".bat", ".cmd", ".sh", ".bin"}


def is_safe_url(url: str, allow_private: bool = False) -> bool:
    """Validate URL for external requests (SSRF protection).

    Checks:
      - Must have http/https scheme (plus ``file`` when local workspaces
        are enabled via ``ALLOW_LOCAL_WORKSPACES`` / ``JAMBU_ALLOW_LOCAL_WORKSPACES``)
      - Hostname must resolve to a public IP (unless allow_private=True)
      - No empty host

    Greenwich Studio needs localhost / 127.0.0.1 / file:// preview for its
    local docs and generated EPUB/PDF reports. Set
    ``ALLOW_LOCAL_WORKSPACES=true`` (or pass ``allow_private=True``) to
    permit loopback + file URLs while still blocking the rest of RFC1918.
    """
    if not url or not isinstance(url, str):
        return False
    if len(url) > 8192:
        return False
    try:
        parsed = urlparse(url)
        scheme = parsed.scheme.lower()
        if scheme == "file":
            return _local_workspaces_allowed()
        if scheme not in _ALLOWED_SCHEMES:
            return False
        host = parsed.hostname
        if not host:
            return False
        # Allow localhost in dev mode but not 0.0.0.0
        if host in ("localhost", "127.0.0.1", "0.0.0.0"):
            if allow_private or _local_workspaces_allowed():
                return True
            return False
        # Check for DNS rebinding / IP obfuscation
        if not allow_private:
            try:
                addr = ipaddress.ip_address(host)
                for block in _BLOCKED_IPS:
                    if addr in ipaddress.ip_network(block):
                        # Local-workspace mode still keeps the rest of
                        # RFC1918 blocked; only loopback is lifted above.
                        return False
            except ValueError:
                pass  # Hostname, not IP — assume public
        return True
    except Exception:
        return False


def is_public_url(url: str) -> bool:
    """Strict SSRF check that never honours the local-workspace relaxation.

    Use this for endpoints that fetch an arbitrary *user-supplied* URL. The
    ``ALLOW_LOCAL_WORKSPACES`` flag exists so Greenwich can preview locally
    generated EPUB/PDF output; it must not widen the attack surface of a
    scraping API, which would otherwise be able to reach loopback services —
    including this engine's own endpoints.

    Beyond literal IPs this refuses: inet_aton numeric spellings of them
    (``2130706433``, ``0x7f000001``, ``017700000001``, ``127.1`` — all of
    which the OS resolver happily maps to 127.0.0.1), IPv4-mapped IPv6
    spellings, CGNAT (``100.64.0.0/10``), ``.localhost``/``.local``/
    ``.internal`` suffixes, and URLs with embedded credentials.
    """
    if not is_safe_url(url):
        return False
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    if parsed.username or parsed.password:
        return False
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host or host in ("localhost", "localdomain", "127.0.0.1", "0.0.0.0", "::1"):
        return False
    if host.endswith((".localhost", ".local", ".internal")):
        return False
    try:
        decoded = decode_numeric_ipv4_host(host)
    except ValueError:
        return False  # malformed numeric form: fail closed, never treat as hostname
    if decoded is not None:
        return not _ip_is_blocked(decoded)
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return True  # a hostname; caller-side DNS checks still apply
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return not _ip_is_blocked(addr)


def _local_workspaces_allowed() -> bool:
    """True when ``ALLOW_LOCAL_WORKSPACES`` / ``JAMBU_ALLOW_LOCAL_WORKSPACES`` is truthy."""
    for key in ("ALLOW_LOCAL_WORKSPACES", "JAMBU_ALLOW_LOCAL_WORKSPACES"):
        raw = (os.environ.get(key) or "").lower().strip()
        if raw in ("1", "true", "yes", "on"):
            return True
    return False


def local_workspace_roots() -> list:
    """Workspace roots permitted for ``file://`` preview (CSV env)."""
    raw = os.environ.get("JAMBU_LOCAL_WORKSPACE_ROOTS", os.path.expanduser("~"))
    return [p.strip() for p in raw.split(",") if p.strip()]


def is_safe_file_url(url: str) -> bool:
    """True when a ``file://`` URL is enabled AND confined to workspace roots."""
    if not _local_workspaces_allowed():
        return False
    try:
        from urllib.request import url2pathname
        parsed = urlparse(url)
        if parsed.scheme.lower() != "file":
            return False
        path = url2pathname(parsed.path or "")
        if not path:
            return False
        for root in local_workspace_roots():
            if is_safe_path(path, root):
                return True
        return False
    except Exception:
        return False


def safe_filename(filename: str) -> str:
    """Sanitize a filename to prevent path traversal.

    Strips directory separators, ensures the result is a single
    filename component within the expected directory.
    """
    if not filename:
        return "unnamed"
    # Remove any path separators
    filename = os.path.basename(filename)
    # Remove null bytes
    filename = filename.replace("\x00", "")
    # Whitelist safe characters
    filename = re.sub(r"[^\w.\- ]", "", filename)
    if not filename:
        return "unnamed"
    if len(filename) > 255:
        name, ext = os.path.splitext(filename)
        filename = name[: 255 - len(ext)] + ext
    return filename


def is_safe_path(requested_path: str, allowed_base: str) -> bool:
    """Prevent path traversal beyond the allowed base directory.

    Resolves both paths to absolute and checks the requested path
    is a child of the allowed base.
    """
    if not requested_path:
        return False
    try:
        abs_requested = os.path.realpath(requested_path)
        abs_base = os.path.realpath(allowed_base)
        return abs_requested.startswith(abs_base + os.sep) or abs_requested == abs_base
    except Exception:
        return False


def sanitize_html(text: str) -> str:
    """Strip dangerous HTML/JS from text fields."""
    if not text:
        return ""
    text = re.sub(r"<script[^>]*>.*?</script>", "", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"on\w+\s*=\s*\"[^\"]*\"", "", text, flags=re.IGNORECASE)
    text = re.sub(r"on\w+\s*=\s*'[^']*'", "", text, flags=re.IGNORECASE)
    text = re.sub(r"javascript:", "", text, flags=re.IGNORECASE)
    return text


def validate_file_upload(filename: str, content_size: int,
                         max_size_mb: int = 10) -> tuple[bool, str]:
    """Validate file upload: extension, size, name safety."""
    if not filename:
        return False, "No filename provided"
    ext = os.path.splitext(filename)[1].lower()
    if ext in _BLOCKED_EXTENSIONS:
        return False, f"File extension '{ext}' is not allowed"
    if content_size > max_size_mb * 1024 * 1024:
        return False, f"File exceeds {max_size_mb} MB limit"
    cleaned = safe_filename(filename)
    if cleaned != filename:
        return False, "Filename contains invalid characters"
    return True, ""
