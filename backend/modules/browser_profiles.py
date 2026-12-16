"""Named, encrypted browser-profile storage (storage_state in/out).

Profiles hold a Playwright ``storage_state`` (cookies + localStorage origins).
Because cookies are credentials, profiles are stored **encrypted at rest** with
the same Fernet primitive as the credential vault (AES-128-CBC + HMAC-SHA256,
tamper-evident) in ``JAMBU_PROFILE_DIR`` (default ``~/.jambubrowser/profiles``)
with mode 0600 and atomic replace.

Constraints enforced here:
- profile names are strict slugs (no path traversal, no separators);
- storage_state shape is validated and bounded (256 KiB, 500 cookies,
  200 origins) and normalised to plain JSON types;
- exported summaries never include cookie/localStorage values;
- missing/corrupt/tampered profiles raise explicit errors.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlsplit

__all__ = [
    "ProfileError", "ProfileNotFound", "ProfileStore", "get_profile_store",
    "validate_storage_state", "summarize_storage_state",
    "filter_storage_state",
]

_PROFILE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
MAX_STATE_BYTES = 256 * 1024
MAX_COOKIES = 500
MAX_ORIGINS = 200
MAX_LOCAL_ITEMS = 2000


class ProfileError(ValueError):
    """Invalid profile name or storage state."""


class ProfileNotFound(ProfileError):
    """The requested named profile does not exist."""


def _profile_dir() -> Path:
    raw = os.environ.get("JAMBU_PROFILE_DIR", "")
    base = Path(raw).expanduser() if raw else Path.home() / ".jambubrowser" / "profiles"
    return base


def _validate_name(name: str) -> str:
    if not isinstance(name, str) or not _PROFILE_NAME_RE.match(name):
        raise ProfileError(
            "profile name must be 1-64 characters of letters, digits, '.', '_' or '-'"
        )
    if ".." in name:
        raise ProfileError("profile name must not contain '..'")
    return name


def validate_storage_state(state: Any) -> Dict[str, Any]:
    """Validate + normalise a Playwright storage_state dict (raises ProfileError)."""
    if not isinstance(state, dict):
        raise ProfileError("storage_state must be an object")
    cookies_raw = state.get("cookies") or []
    origins_raw = state.get("origins") or []
    if not isinstance(cookies_raw, list) or not isinstance(origins_raw, list):
        raise ProfileError("storage_state.cookies and .origins must be lists")
    if len(cookies_raw) > MAX_COOKIES:
        raise ProfileError(f"too many cookies ({len(cookies_raw)} > {MAX_COOKIES})")
    if len(origins_raw) > MAX_ORIGINS:
        raise ProfileError(f"too many origins ({len(origins_raw)} > {MAX_ORIGINS})")

    cookies: List[Dict[str, Any]] = []
    for c in cookies_raw:
        if not isinstance(c, dict):
            raise ProfileError("each cookie must be an object")
        name, value, domain, path = (c.get("name"), c.get("value"),
                                     c.get("domain"), c.get("path"))
        if not isinstance(name, str) or not name:
            raise ProfileError("cookie.name must be a non-empty string")
        if not isinstance(value, str):
            raise ProfileError("cookie.value must be a string")
        if not isinstance(domain, str) or not domain:
            raise ProfileError("cookie.domain must be a non-empty string")
        if not isinstance(path, str) or not path.startswith("/"):
            raise ProfileError("cookie.path must start with '/'")
        out = {"name": name, "value": value, "domain": domain, "path": path}
        for k in ("expires", "httpOnly", "secure", "sameSite"):
            if k in c and c[k] is not None:
                out[k] = c[k]
        cookies.append(out)

    origins: List[Dict[str, Any]] = []
    item_count = 0
    for o in origins_raw:
        if not isinstance(o, dict):
            raise ProfileError("each origin must be an object")
        origin = o.get("origin")
        if not isinstance(origin, str) or not origin:
            raise ProfileError("origin.origin must be a URL string")
        parts = urlsplit(origin)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ProfileError(f"invalid origin URL: {origin[:80]!r}")
        items_raw = o.get("localStorage") or []
        if not isinstance(items_raw, list):
            raise ProfileError("origin.localStorage must be a list")
        items: List[Dict[str, str]] = []
        for item in items_raw:
            if not isinstance(item, dict):
                raise ProfileError("localStorage entry must be an object")
            name, value = item.get("name"), item.get("value")
            if not isinstance(name, str) or not isinstance(value, str):
                raise ProfileError("localStorage name/value must be strings")
            items.append({"name": name, "value": value})
            item_count += 1
            if item_count > MAX_LOCAL_ITEMS:
                raise ProfileError("too many localStorage items")
        origins.append({"origin": origin, "localStorage": items})

    state_out = {"cookies": cookies, "origins": origins}
    encoded = json.dumps(state_out, separators=(",", ":")).encode("utf-8")
    if len(encoded) > MAX_STATE_BYTES:
        raise ProfileError(f"storage_state exceeds {MAX_STATE_BYTES} bytes")
    return state_out


def summarize_storage_state(state: Dict[str, Any]) -> Dict[str, Any]:
    """Counts-only summary safe to print in receipts/logs."""
    cookies = state.get("cookies") or []
    origins = state.get("origins") or []
    return {
        "cookies": len(cookies),
        "origins": len(origins),
        "local_storage_items": sum(
            len((o or {}).get("localStorage") or []) for o in origins
        ),
        "domains": sorted({
            str(c.get("domain", "")).lstrip(".") for c in cookies
            if c.get("domain")
        })[:20],
    }


def filter_storage_state(state: Dict[str, Any],
                         allow_domains: Iterable[str]) -> Tuple[Dict[str, Any], int]:
    """Keep only cookies/origins whose host is inside the session allowlist.

    Returns ``(filtered_state, dropped_entries)``. Cookie domains keep their
    leading-dot semantics stripped for the allowlist comparison; every kept
    cookie/origin is still validated by Playwright on import.
    """
    from backend.modules.browser_agent import host_allowed

    clean = validate_storage_state(state)
    domains = list(allow_domains or [])
    cookies: List[Dict[str, Any]] = []
    origins: List[Dict[str, Any]] = []
    dropped = 0
    for c in clean["cookies"]:
        host = str(c.get("domain", "")).lstrip(".").lower()
        if host_allowed(host, domains):
            cookies.append(c)
        else:
            dropped += 1
    for o in clean["origins"]:
        host = (urlsplit(o["origin"]).hostname or "").lower()
        if host_allowed(host, domains):
            origins.append(o)
        else:
            dropped += 1
    return {"cookies": cookies, "origins": origins}, dropped


class ProfileStore:
    """Encrypted named storage-state files."""

    SUFFIX = ".jambu"

    def __init__(self, directory: Optional[Path] = None,
                 cipher: Any = None):
        self._directory = Path(directory) if directory is not None else None
        self._cipher = cipher

    @property
    def directory(self) -> Path:
        return self._directory or _profile_dir()

    def _path(self, name: str) -> Path:
        safe = _validate_name(name)
        root = self.directory.resolve()
        candidate = (root / (safe + self.SUFFIX)).resolve()
        if candidate.parent != root:
            raise ProfileError("profile path escapes the profile directory")
        return candidate

    def _get_cipher(self):
        if self._cipher is None:
            from backend.core.vault import _get_cipher
            self._cipher = _get_cipher()
        return self._cipher

    def save(self, name: str, state: Dict[str, Any]) -> Dict[str, Any]:
        safe = _validate_name(name)
        clean = validate_storage_state(state)
        payload = json.dumps(clean, separators=(",", ":")).encode("utf-8")
        token = self._get_cipher().encrypt(payload)
        path = self._path(safe)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
        fd, tmp = tempfile.mkstemp(prefix=".profile-", dir=str(path.parent))
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(token)
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)
        finally:
            try:
                if os.path.exists(tmp):
                    os.unlink(tmp)
            except OSError:
                pass
        summary = summarize_storage_state(clean)
        return {
            "name": safe, "encrypted": True,
            "path": str(path), "bytes": len(token), **summary,
        }

    def load(self, name: str) -> Dict[str, Any]:
        safe = _validate_name(name)
        path = self._path(safe)
        if not path.is_file():
            raise ProfileNotFound(f"no profile named {safe!r}")
        try:
            token = path.read_bytes()
            raw = self._get_cipher().decrypt(token)
            data = json.loads(raw.decode("utf-8"))
        except ProfileError:
            raise
        except Exception as exc:  # noqa: BLE001 — tamper/format is explicit
            raise ProfileError(
                f"profile {safe!r} could not be decrypted (corrupt or wrong key)"
            ) from exc
        return validate_storage_state(data)

    def exists(self, name: str) -> bool:
        try:
            return self._path(name).is_file()
        except ProfileError:
            return False

    def list(self) -> List[Dict[str, Any]]:
        root = self.directory
        if not root.exists():
            return []
        out: List[Dict[str, Any]] = []
        for path in sorted(root.glob("*" + self.SUFFIX)):
            name = path.name[:-len(self.SUFFIX)]
            if not _PROFILE_NAME_RE.match(name):
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            out.append({
                "name": name, "encrypted": True,
                "bytes": stat.st_size,
                "updated_at": round(stat.st_mtime, 3),
            })
        return out

    def delete(self, name: str) -> bool:
        path = self._path(name)
        try:
            path.unlink()
            return True
        except FileNotFoundError:
            return False


def get_profile_store() -> ProfileStore:
    """Return a ProfileStore for the current JAMBU_PROFILE_DIR (testable)."""
    return ProfileStore()
