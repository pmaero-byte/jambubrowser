"""Signed / per-user / IdP-JWKS actor authentication for mandate RBAC.

Modes via ``JAMBU_MANDATE_ACTOR_AUTH`` (unknown values fail closed to
``signed``):

* ``signed`` (default) — HMAC-SHA256 shared-secret actor tokens
  ``v1.<base64url(payload)>.<hex>``; secret from
  ``JAMBU_MANDATE_ACTOR_SECRET``/``_FILE``; minted by
  ``POST /browser/mandates/actor-tokens``.
* ``ed25519`` — per-user Ed25519 JWT actor tokens (``alg=EdDSA``). Public keys
  (and optional private keys for local minting) live in
  ``JAMBU_MANDATE_ACTOR_KEYS_FILE``/``_JSON`` (list under ``keys``: email,
  kid, hex public_key, optional hex private_key). Tokens are signed by the
  user's key and verified against that user's registered public key.
* ``jwks`` — IdP-issued JWT actor tokens verified against a JWKS from
  ``JAMBU_MANDATE_ACTOR_JWKS_FILE``/``_JSON``/``_URL`` (optional issuer and
  audience checks; algorithms default ``RS256,ES256,EdDSA``). Minting is done
  by the IdP, not this endpoint.
* ``asserted`` — explicit trusted-local opt-out accepting the plain
  ``X-Jambu-Actor``/``actor`` email header.

Every resolved identity includes token expiry (``exp``); sessions store it and
revalidate on every mutating action.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Optional

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

log = logging.getLogger("jambu.mandate_actor_auth")

TOKEN_VERSION = "v1"
AUDIENCE = "jambu-mandate-actor"
DEFAULT_ACTOR_TTL = 900
MAX_ACTOR_TTL = 86400
ALLOWED_JWT_ALGORITHMS = ("RS256", "ES256", "EdDSA")
DEFAULT_JWKS_CACHE_SECONDS = 300
_JWKS_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


class ActorAuthError(RuntimeError):
    """Actor token missing, malformed, expired, tampered or unavailable."""

    def __init__(self, reason: str, message: str):
        self.reason = reason
        self.message = message
        super().__init__(message)


def actor_auth_mode() -> str:
    """Resolve actor auth mode (default ``signed``; unknown fails closed)."""
    raw = (os.environ.get("JAMBU_MANDATE_ACTOR_AUTH") or "").strip().lower()
    if raw in ("signed", "asserted", "ed25519", "jwks"):
        return raw
    return "signed"


def normalize_actor_email(raw: Any) -> str:
    text = str(raw or "").strip().lower()
    if not text or len(text) > 120 or any(ch.isspace() for ch in text):
        raise ActorAuthError(
            "mandate_actor_invalid", f"invalid actor email: {raw!r}",
        )
    return text


def _read_secret(env_name: str, file_env: str) -> Optional[str]:
    raw = (os.environ.get(env_name) or "").strip()
    if raw:
        return raw
    path = (os.environ.get(file_env) or "").strip()
    if not path:
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            secret = handle.read().strip()
    except OSError as exc:
        raise ActorAuthError(
            "mandate_actor_unavailable",
            f"cannot read {file_env}: {exc}",
        ) from exc
    if not secret:
        raise ActorAuthError(
            "mandate_actor_unavailable", f"{file_env} is empty",
        )
    return secret


def actor_secret() -> str:
    """Return the HMAC actor-token secret or raise fail-closed error."""
    raw = _read_secret(
        "JAMBU_MANDATE_ACTOR_SECRET", "JAMBU_MANDATE_ACTOR_SECRET_FILE",
    )
    if not raw:
        raise ActorAuthError(
            "mandate_actor_unavailable",
            "JAMBU_MANDATE_ACTOR_SECRET (or _FILE) is required in signed "
            "actor-auth mode; set JAMBU_MANDATE_ACTOR_AUTH=asserted only for "
            "trusted local use",
        )
    return raw


def actor_ttl_seconds(requested: Any = None) -> int:
    """Resolve/clamp actor token TTL (seconds)."""
    raw = requested if requested is not None else os.environ.get(
        "JAMBU_MANDATE_ACTOR_TTL"
    )
    try:
        ttl = int(raw) if raw not in (None, "") else DEFAULT_ACTOR_TTL
    except (TypeError, ValueError):
        ttl = DEFAULT_ACTOR_TTL
    return max(1, min(ttl, MAX_ACTOR_TTL))


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _canonical_json(payload: dict[str, Any]) -> bytes:
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode("utf-8")


def _sign(secret: str, signing_input: str) -> str:
    return hmac.new(
        secret.encode("utf-8"), signing_input.encode("utf-8"), hashlib.sha256,
    ).hexdigest()


# ---------------------------------------------------------------------------
# HMAC shared-secret tokens (``signed`` mode)
# ---------------------------------------------------------------------------

def issue_actor_token(
    secret: str, email: str, *, ttl_seconds: Any = None,
    now: Optional[float] = None,
) -> dict[str, Any]:
    """Mint a signed HMAC actor token bound to *email* and return metadata."""
    if not secret:
        raise ActorAuthError("mandate_actor_unavailable", "actor token secret is empty")
    actor = normalize_actor_email(email)
    ttl = actor_ttl_seconds(ttl_seconds)
    stamp = int(time.time() if now is None else float(now))
    payload = {
        "aud": AUDIENCE,
        "sub": actor,
        "iat": stamp,
        "exp": stamp + ttl,
    }
    body = f"{TOKEN_VERSION}.{_b64encode(_canonical_json(payload))}"
    signature = _sign(secret, body)
    return {
        "token": f"{body}.{signature}",
        "email": actor,
        "sub": actor,
        "audience": AUDIENCE,
        "issued_at": stamp,
        "expires_at": stamp + ttl,
        "ttl_seconds": ttl,
        "mode": "signed",
        "algorithm": "HS256",
        "header": "X-Jambu-Actor-Token",
    }


def _validate_claims(
    payload: dict[str, Any], *, audience: str, issuer: Optional[str] = None,
    now: Optional[float] = None,
) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ActorAuthError(
            "mandate_actor_token_invalid", "actor token payload is not an object",
        )
    aud = payload.get("aud")
    aud_ok = aud == audience or (
        isinstance(aud, list) and audience in aud
    )
    if not aud_ok:
        raise ActorAuthError(
            "mandate_actor_token_invalid", "actor token audience mismatch",
        )
    if issuer:
        if str(payload.get("iss") or "") != issuer:
            raise ActorAuthError(
                "mandate_actor_token_invalid", "actor token issuer mismatch",
            )
    try:
        actor = normalize_actor_email(payload.get("sub"))
    except ActorAuthError as exc:
        raise ActorAuthError(
            "mandate_actor_token_invalid", "actor token subject is invalid",
        ) from exc
    try:
        exp = float(payload.get("exp") or 0)
        iat = float(payload.get("iat") or 0)
    except (TypeError, ValueError) as exc:
        raise ActorAuthError(
            "mandate_actor_token_invalid", "actor token timestamps are invalid",
        ) from exc
    stamp = time.time() if now is None else float(now)
    if exp <= stamp:
        raise ActorAuthError(
            "mandate_actor_token_expired", "actor token has expired",
        )
    if iat > stamp + 60:
        raise ActorAuthError(
            "mandate_actor_token_invalid", "actor token issued-at is in the future",
        )
    return {**payload, "sub": actor, "exp": exp, "iat": iat}


def verify_actor_token(
    token: str, secret: Optional[str] = None, *,
    now: Optional[float] = None,
) -> dict[str, Any]:
    """Verify an HMAC signed actor token and return its payload."""
    raw = str(token or "").strip()
    if not raw:
        raise ActorAuthError(
            "mandate_actor_token_required", "an actor token is required",
        )
    key = secret if secret is not None else actor_secret()
    if not key:
        raise ActorAuthError("mandate_actor_unavailable", "actor token secret is empty")
    parts = raw.split(".")
    if len(parts) != 3 or parts[0] != TOKEN_VERSION:
        raise ActorAuthError(
            "mandate_actor_token_invalid", "malformed actor token",
        )
    signing_input = f"{parts[0]}.{parts[1]}"
    expected = _sign(key, signing_input)
    if not hmac.compare_digest(parts[2], expected):
        raise ActorAuthError(
            "mandate_actor_token_invalid", "actor token signature is invalid",
        )
    try:
        payload = json.loads(_b64decode(parts[1]).decode("utf-8"))
    except Exception as exc:  # malformed base64/json
        raise ActorAuthError(
            "mandate_actor_token_invalid", "actor token payload is malformed",
        ) from exc
    return _validate_claims(payload, audience=AUDIENCE, now=now)


# ---------------------------------------------------------------------------
# Per-user Ed25519 JWT tokens (``ed25519`` mode)
# ---------------------------------------------------------------------------

def _parse_key_payload() -> Any:
    raw_json = (os.environ.get("JAMBU_MANDATE_ACTOR_KEYS_JSON") or "").strip()
    if raw_json:
        try:
            return json.loads(raw_json)
        except ValueError as exc:
            raise ActorAuthError(
                "mandate_actor_unavailable",
                f"JAMBU_MANDATE_ACTOR_KEYS_JSON is invalid JSON: {exc}",
            ) from exc
    path = (os.environ.get("JAMBU_MANDATE_ACTOR_KEYS_FILE") or "").strip()
    if not path:
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError) as exc:
        raise ActorAuthError(
            "mandate_actor_unavailable",
            f"cannot read JAMBU_MANDATE_ACTOR_KEYS_FILE: {exc}",
        ) from exc


def _lock_handle(path: Path):
    lock_path = Path(f"{path}.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(lock_path, "a+", encoding="utf-8")
    try:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
    except (ImportError, OSError):
        log.debug("fcntl locking unavailable for actor key file", exc_info=True)
    return handle


def _unlock_handle(handle: Any) -> None:
    try:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except (ImportError, OSError):
        log.debug("fcntl unlock unavailable for actor key file", exc_info=True)
    try:
        handle.close()
    except OSError:
        log.debug("closing actor key lock handle failed", exc_info=True)


def _atomic_write_private(path: Path, data: bytes) -> None:
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd: Optional[int] = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(temp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        view = memoryview(data)
        offset = 0
        while offset < len(data):
            written = os.write(fd, view[offset:])
            if written <= 0:
                raise OSError("short write")
            offset += written
        os.fsync(fd)
        os.close(fd)
        fd = None
        os.replace(str(temp), str(path))
        os.chmod(str(path), 0o600)
    except OSError as exc:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                log.debug("closing temp actor key file failed", exc_info=True)
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            log.debug("unlinking temp actor key file failed", exc_info=True)
        raise ActorAuthError(
            "mandate_actor_unavailable",
            f"cannot persist actor key file {path}: {exc}",
        ) from exc


def _read_key_entries(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ActorAuthError(
            "mandate_actor_unavailable",
            f"cannot read actor key file {path}: {exc}",
        ) from exc
    entries: Any
    if isinstance(raw, dict) and "keys" in raw:
        entries = raw.get("keys")
    elif isinstance(raw, dict):
        entries = [
            {**value, "email": email}
            for email, value in raw.items()
            if isinstance(value, dict)
        ]
    else:
        entries = raw
    if not isinstance(entries, list):
        raise ActorAuthError(
            "mandate_actor_unavailable", "actor key registry must contain a keys list",
        )
    return [dict(item) for item in entries if isinstance(item, dict)]


def provision_ed25519_actor_key(
    email: str, *, kid: Optional[str] = None,
    keys_file: Optional[str] = None,
) -> dict[str, Any]:
    """Create/persist a per-user Ed25519 keypair in the shared key file.

    Idempotent for an existing email; writes atomically with 0600 permissions
    and a sibling lock file so multiple processes can share the registry.
    """
    path_str = (
        keys_file
        or (os.environ.get("JAMBU_MANDATE_ACTOR_KEYS_FILE") or "").strip()
    )
    if not path_str:
        raise ActorAuthError(
            "mandate_actor_unavailable",
            "JAMBU_MANDATE_ACTOR_KEYS_FILE is required to persist Ed25519 keys",
        )
    actor = normalize_actor_email(email)
    path = Path(path_str).expanduser()
    lock = _lock_handle(path)
    try:
        entries = _read_key_entries(path)
        for item in entries:
            try:
                item_email = normalize_actor_email(item.get("email"))
            except ActorAuthError:
                continue
            if item_email == actor:
                return {
                    "email": actor,
                    "kid": str(item.get("kid") or f"{actor}-ed25519"),
                    "public_key": str(item.get("public_key") or ""),
                    "algorithm": "EdDSA",
                    "created": False,
                    "keys_file": str(path),
                }
        clean_kid = (kid or "").strip() or f"{actor}-ed25519"
        if any(str(item.get("kid") or "") == clean_kid for item in entries):
            raise ActorAuthError(
                "mandate_actor_invalid", f"actor key id {clean_kid!r} already exists",
            )
        private_key = Ed25519PrivateKey.generate()
        public_bytes = private_key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw,
        )
        private_bytes = private_key.private_bytes(
            serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
            serialization.NoEncryption(),
        )
        entry = {
            "email": actor,
            "kid": clean_kid,
            "public_key": public_bytes.hex(),
            "private_key": private_bytes.hex(),
        }
        entries.append(entry)
        payload = json.dumps(
            {"keys": entries}, indent=2, sort_keys=True,
        ).encode("utf-8") + b"\n"
        _atomic_write_private(path, payload)
        return {
            "email": actor,
            "kid": clean_kid,
            "public_key": public_bytes.hex(),
            "algorithm": "EdDSA",
            "created": True,
            "keys_file": str(path),
        }
    finally:
        _unlock_handle(lock)


def _jwks_cache_file_path() -> Optional[Path]:
    raw = (os.environ.get("JAMBU_MANDATE_ACTOR_JWKS_CACHE_FILE") or "").strip()
    return Path(raw).expanduser() if raw else None


def _read_jwks_cache_file(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.warning("could not read JWKS cache file %s", path, exc_info=True)
        return {}
    return data if isinstance(data, dict) else {}


def _write_jwks_cache_file(path: Path, data: dict[str, Any]) -> None:
    try:
        _atomic_write_private(
            path,
            json.dumps(data, sort_keys=True).encode("utf-8") + b"\n",
        )
    except ActorAuthError:
        log.warning("could not persist JWKS cache file %s", path, exc_info=True)


def actor_ed25519_keys() -> dict[str, dict[str, Any]]:
    """Load/validate per-user Ed25519 public (and optional private) keys."""
    raw = _parse_key_payload()
    if raw is None:
        raise ActorAuthError(
            "mandate_actor_unavailable",
            "JAMBU_MANDATE_ACTOR_KEYS_FILE (or _JSON) is required for "
            "ed25519 actor-auth mode",
        )
    entries: Any
    if isinstance(raw, dict) and "keys" in raw:
        entries = raw.get("keys")
    elif isinstance(raw, dict):
        entries = [{**value, "email": email} for email, value in raw.items()
                   if isinstance(value, dict)]
    else:
        entries = raw
    if not isinstance(entries, list) or not entries:
        raise ActorAuthError(
            "mandate_actor_unavailable", "actor Ed25519 key registry is empty",
        )
    keys: dict[str, dict[str, Any]] = {}
    for item in entries:
        if not isinstance(item, dict):
            raise ActorAuthError(
                "mandate_actor_unavailable", "invalid actor key entry",
            )
        try:
            email = normalize_actor_email(item.get("email") or item.get("sub"))
        except ActorAuthError as exc:
            raise ActorAuthError(
                "mandate_actor_unavailable",
                f"invalid actor key email: {item.get('email')!r}",
            ) from exc
        try:
            public_bytes = bytes.fromhex(str(item.get("public_key") or ""))
            Ed25519PublicKey.from_public_bytes(public_bytes)
        except Exception as exc:
            raise ActorAuthError(
                "mandate_actor_unavailable",
                f"invalid Ed25519 public_key for {email}",
            ) from exc
        private_bytes: Optional[bytes] = None
        raw_private = str(item.get("private_key") or "").strip()
        if raw_private:
            try:
                candidate = bytes.fromhex(raw_private)
                private_key = Ed25519PrivateKey.from_private_bytes(candidate)
                derived = private_key.public_key().public_bytes(
                    serialization.Encoding.Raw,
                    serialization.PublicFormat.Raw,
                )
                if derived != public_bytes:
                    raise ValueError("public/private key mismatch")
                private_bytes = candidate
            except Exception as exc:
                raise ActorAuthError(
                    "mandate_actor_unavailable",
                    f"invalid Ed25519 private_key for {email}",
                ) from exc
        kid = str(item.get("kid") or f"{email}-ed25519").strip()
        keys[email] = {
            "email": email,
            "kid": kid,
            "public_key": public_bytes,
            "private_key": private_bytes,
        }
    return keys


def issue_ed25519_actor_token(
    email: str, *, ttl_seconds: Any = None, now: Optional[float] = None,
) -> dict[str, Any]:
    """Mint a per-user Ed25519 (EdDSA) JWT actor token."""
    actor = normalize_actor_email(email)
    keys = actor_ed25519_keys()
    entry = keys.get(actor)
    if entry is None:
        raise ActorAuthError(
            "mandate_actor_key_not_found",
            f"no Ed25519 actor key registered for {actor}",
        )
    if not entry["private_key"]:
        raise ActorAuthError(
            "mandate_actor_unavailable",
            f"no private key configured for {actor} to mint Ed25519 tokens",
        )
    ttl = actor_ttl_seconds(ttl_seconds)
    stamp = int(time.time() if now is None else float(now))
    issuer = (os.environ.get("JAMBU_MANDATE_ACTOR_ISSUER") or "jambu-local").strip()
    payload = {
        "aud": AUDIENCE,
        "iss": issuer,
        "sub": actor,
        "iat": stamp,
        "exp": stamp + ttl,
    }
    private_key = Ed25519PrivateKey.from_private_bytes(entry["private_key"])
    token = jwt.encode(
        payload, private_key, algorithm="EdDSA",
        headers={"kid": entry["kid"]},
    )
    return {
        "token": token,
        "email": actor,
        "sub": actor,
        "audience": AUDIENCE,
        "issuer": issuer,
        "issued_at": stamp,
        "expires_at": stamp + ttl,
        "ttl_seconds": ttl,
        "mode": "ed25519",
        "algorithm": "EdDSA",
        "kid": entry["kid"],
        "header": "X-Jambu-Actor-Token",
    }


def _decode_jwt(token: str, key: Any, algorithms: list[str]) -> dict[str, Any]:
    try:
        decoded = jwt.decode(
            token, key, algorithms=algorithms,
            options={
                "verify_signature": True,
                "verify_exp": False,
                "verify_iat": False,
                "verify_nbf": False,
                "verify_aud": False,
                "verify_iss": False,
            },
        )
    except jwt.InvalidTokenError as exc:
        raise ActorAuthError(
            "mandate_actor_token_invalid", f"actor token invalid: {exc}",
        ) from exc
    if not isinstance(decoded, dict):
        raise ActorAuthError(
            "mandate_actor_token_invalid", "actor token payload is not an object",
        )
    return decoded


def verify_ed25519_actor_token(
    token: str, *, now: Optional[float] = None,
) -> dict[str, Any]:
    """Verify a per-user EdDSA JWT against the registered public key."""
    raw = str(token or "").strip()
    if not raw:
        raise ActorAuthError(
            "mandate_actor_token_required", "an actor token is required",
        )
    try:
        header = jwt.get_unverified_header(raw)
    except jwt.InvalidTokenError as exc:
        raise ActorAuthError(
            "mandate_actor_token_invalid", "malformed actor token",
        ) from exc
    if header.get("alg") != "EdDSA":
        raise ActorAuthError(
            "mandate_actor_token_invalid", "unexpected actor token algorithm",
        )
    try:
        unverified = jwt.decode(
            raw, options={"verify_signature": False},
        )
        actor = normalize_actor_email(unverified.get("sub"))
    except Exception as exc:
        raise ActorAuthError(
            "mandate_actor_token_invalid", "actor token subject is invalid",
        ) from exc
    keys = actor_ed25519_keys()
    entry = keys.get(actor)
    if entry is None:
        raise ActorAuthError(
            "mandate_actor_token_invalid",
            f"no Ed25519 public key registered for {actor!r}",
        )
    if header.get("kid") and str(header.get("kid")) != entry["kid"]:
        raise ActorAuthError(
            "mandate_actor_token_invalid", "actor token key id mismatch",
        )
    public_key = Ed25519PublicKey.from_public_bytes(entry["public_key"])
    decoded = _decode_jwt(raw, public_key, ["EdDSA"])
    return _validate_claims(decoded, audience=AUDIENCE, now=now)


# ---------------------------------------------------------------------------
# IdP JWKS JWT tokens (``jwks`` mode)
# ---------------------------------------------------------------------------

def _jwks_config() -> dict[str, Any]:
    raw_alg = (os.environ.get("JAMBU_MANDATE_ACTOR_JWKS_ALGORITHMS")
               or ",".join(ALLOWED_JWT_ALGORITHMS)).strip()
    algorithms = [
        part.strip() for part in raw_alg.split(",") if part.strip()
    ]
    invalid = [alg for alg in algorithms if alg not in ALLOWED_JWT_ALGORITHMS]
    if invalid or not algorithms:
        raise ActorAuthError(
            "mandate_actor_unavailable",
            f"unsupported JAMBU_MANDATE_ACTOR_JWKS_ALGORITHMS: {raw_alg!r}",
        )
    json_data = (os.environ.get("JAMBU_MANDATE_ACTOR_JWKS_JSON") or "").strip()
    file_path = (os.environ.get("JAMBU_MANDATE_ACTOR_JWKS_FILE") or "").strip()
    url = (os.environ.get("JAMBU_MANDATE_ACTOR_JWKS_URL") or "").strip()
    if not (json_data or file_path or url):
        raise ActorAuthError(
            "mandate_actor_unavailable",
            "JAMBU_MANDATE_ACTOR_JWKS_FILE, _JSON or _URL is required for "
            "jwks actor-auth mode",
        )
    try:
        cache = max(1, min(int(os.environ.get("JAMBU_MANDATE_ACTOR_JWKS_CACHE_SECONDS") or DEFAULT_JWKS_CACHE_SECONDS), 3600))
    except ValueError:
        cache = DEFAULT_JWKS_CACHE_SECONDS
    return {
        "algorithms": algorithms,
        "json": json_data or None,
        "file": file_path or None,
        "url": url or None,
        "audience": (os.environ.get("JAMBU_MANDATE_ACTOR_JWKS_AUDIENCE")
                     or os.environ.get("JAMBU_MANDATE_ACTOR_AUDIENCE")
                     or AUDIENCE).strip(),
        "issuer": (os.environ.get("JAMBU_MANDATE_ACTOR_JWKS_ISSUER")
                   or os.environ.get("JAMBU_MANDATE_ACTOR_ISSUER")
                   or "").strip() or None,
        "cache_seconds": cache,
        "cache_file": (os.environ.get("JAMBU_MANDATE_ACTOR_JWKS_CACHE_FILE") or "").strip() or None,
    }


def _parse_jwks(raw: Any) -> dict[str, Any]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError as exc:
            raise ActorAuthError(
                "mandate_actor_unavailable", f"invalid JWKS JSON: {exc}",
            ) from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("keys"), list) or not raw["keys"]:
        raise ActorAuthError(
            "mandate_actor_unavailable", "JWKS has no keys",
        )
    return raw


def _fetch_jwks_url(url: str) -> dict[str, Any]:
    """Fetch a JWKS document over HTTP(S) (monkeypatched in tests)."""
    import httpx

    try:
        response = httpx.get(url, timeout=5.0, follow_redirects=True)
        response.raise_for_status()
        return _parse_jwks(response.json())
    except ActorAuthError:
        raise
    except Exception as exc:
        raise ActorAuthError(
            "mandate_actor_unavailable", f"cannot fetch JWKS URL: {exc}",
        ) from exc


def load_jwks(config: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Load JWKS from inline JSON, file or URL (with URL cache)."""
    cfg = config if config is not None else _jwks_config()
    if cfg.get("json"):
        return _parse_jwks(cfg["json"])
    if cfg.get("file"):
        try:
            with open(cfg["file"], "r", encoding="utf-8") as handle:
                return _parse_jwks(json.load(handle))
        except OSError as exc:
            raise ActorAuthError(
                "mandate_actor_unavailable", f"cannot read JWKS file: {exc}",
            ) from exc
    url = cfg.get("url")
    if not url:
        raise ActorAuthError("mandate_actor_unavailable", "JWKS source missing")
    now = time.time()
    cached = _JWKS_CACHE.get(url)
    if cached is not None and cached[0] > now:
        return cached[1]
    cache_file_raw = cfg.get("cache_file") or (
        os.environ.get("JAMBU_MANDATE_ACTOR_JWKS_CACHE_FILE") or ""
    ).strip()
    cache_path = Path(cache_file_raw).expanduser() if cache_file_raw else None
    file_cache: dict[str, Any] = {}
    if cache_path is not None:
        file_cache = _read_jwks_cache_file(cache_path)
        entry = file_cache.get(url)
        if isinstance(entry, dict) and float(entry.get("expires_at") or 0) > now:
            document = entry.get("jwks")
            if isinstance(document, dict) and document.get("keys"):
                expires = float(entry["expires_at"])
                _JWKS_CACHE[url] = (expires, document)
                return document
    fetched = _fetch_jwks_url(url)
    expires = now + float(cfg.get("cache_seconds") or DEFAULT_JWKS_CACHE_SECONDS)
    _JWKS_CACHE[url] = (expires, fetched)
    if cache_path is not None:
        file_cache[url] = {"expires_at": expires, "jwks": fetched}
        _write_jwks_cache_file(cache_path, file_cache)
    return fetched


def verify_jwks_actor_token(
    token: str, *, now: Optional[float] = None,
    config: Optional[dict[str, Any]] = None,
    jwks: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Verify an IdP-issued JWT actor token against JWKS keys."""
    raw = str(token or "").strip()
    if not raw:
        raise ActorAuthError(
            "mandate_actor_token_required", "an actor token is required",
        )
    cfg = config if config is not None else _jwks_config()
    try:
        header = jwt.get_unverified_header(raw)
    except jwt.InvalidTokenError as exc:
        raise ActorAuthError(
            "mandate_actor_token_invalid", "malformed actor token",
        ) from exc
    alg = str(header.get("alg") or "")
    if alg not in cfg["algorithms"]:
        raise ActorAuthError(
            "mandate_actor_token_invalid",
            f"actor token algorithm {alg!r} is not allowed",
        )
    document = jwks if jwks is not None else load_jwks(cfg)
    kid = header.get("kid")
    entries = [k for k in document.get("keys", []) if isinstance(k, dict)]
    if kid:
        matches = [k for k in entries if k.get("kid") == kid]
    else:
        matches = entries if len(entries) == 1 else []
    if not matches:
        raise ActorAuthError(
            "mandate_actor_token_invalid", "actor token key id not found in JWKS",
        )
    jwk = matches[0]
    try:
        public_key = jwt.PyJWK(jwk, algorithm=alg).key
    except Exception as exc:
        raise ActorAuthError(
            "mandate_actor_token_invalid", f"JWKS key unusable: {exc}",
        ) from exc
    decoded = _decode_jwt(raw, public_key, [alg])
    claims = _validate_claims(
        decoded, audience=cfg["audience"], issuer=cfg["issuer"], now=now,
    )
    return {**claims, "algorithm": alg, "kid": header.get("kid")}


# ---------------------------------------------------------------------------
# Resolution / issuance / status
# ---------------------------------------------------------------------------

def resolve_actor_claims(
    *, actor: Optional[str] = None, actor_token: Optional[str] = None,
    mode: Optional[str] = None, now: Optional[float] = None,
) -> dict[str, Any]:
    """Resolve actor identity + token expiry claims for the active mode."""
    resolved_mode = mode or actor_auth_mode()
    if resolved_mode == "asserted":
        actor_clean = str(actor or "").strip().lower() or None
        return {
            "actor": actor_clean, "exp": None, "mode": "asserted",
            "algorithm": None, "issuer": None, "jti": None, "kid": None,
        }
    token = str(actor_token or "").strip()
    if not token:
        raise ActorAuthError(
            "mandate_actor_token_required",
            "a signed actor token (X-Jambu-Actor-Token / actor_token) is "
            "required in signed actor-auth mode",
        )
    if resolved_mode == "signed":
        payload = verify_actor_token(token, actor_secret(), now=now)
        return {
            "actor": str(payload["sub"]).lower(),
            "exp": float(payload["exp"]),
            "mode": "signed",
            "algorithm": "HS256",
            "issuer": payload.get("iss"),
            "jti": payload.get("jti"),
            "kid": None,
        }
    if resolved_mode == "ed25519":
        payload = verify_ed25519_actor_token(token, now=now)
        try:
            header = jwt.get_unverified_header(token)
        except jwt.InvalidTokenError:
            header = {}
        return {
            "actor": str(payload["sub"]).lower(),
            "exp": float(payload["exp"]),
            "mode": "ed25519",
            "algorithm": "EdDSA",
            "issuer": payload.get("iss"),
            "jti": payload.get("jti"),
            "kid": header.get("kid"),
        }
    if resolved_mode == "jwks":
        payload = verify_jwks_actor_token(token, now=now)
        return {
            "actor": str(payload["sub"]).lower(),
            "exp": float(payload["exp"]),
            "mode": "jwks",
            "algorithm": payload.get("algorithm"),
            "issuer": payload.get("iss"),
            "jti": payload.get("jti"),
            "kid": payload.get("kid"),
        }
    raise ActorAuthError(
        "mandate_actor_unavailable", f"unsupported actor-auth mode: {resolved_mode!r}",
    )


def resolve_actor(
    *, actor: Optional[str] = None, actor_token: Optional[str] = None,
    mode: Optional[str] = None, now: Optional[float] = None,
) -> Optional[str]:
    """Resolve the authenticated actor email for the active auth mode."""
    return resolve_actor_claims(
        actor=actor, actor_token=actor_token, mode=mode, now=now,
    )["actor"]


def issue_actor_token_for_mode(
    email: str, *, ttl_seconds: Any = None, now: Optional[float] = None,
) -> dict[str, Any]:
    """Mint an actor token using the active mode (HMAC or per-user Ed25519)."""
    mode = actor_auth_mode()
    if mode == "signed":
        return issue_actor_token(
            actor_secret(), email, ttl_seconds=ttl_seconds, now=now,
        )
    if mode == "ed25519":
        return issue_ed25519_actor_token(
            email, ttl_seconds=ttl_seconds, now=now,
        )
    if mode == "jwks":
        raise ActorAuthError(
            "mandate_actor_unavailable",
            "actor tokens are issued by the configured IdP/JWKS, not this endpoint",
        )
    raise ActorAuthError(
        "mandate_actor_unavailable",
        f"actor tokens are not used in {mode!r} actor-auth mode",
    )


def actor_auth_status() -> dict[str, Any]:
    """Non-secret actor-auth status for UI/operator discovery."""
    mode = actor_auth_mode()
    out: dict[str, Any] = {
        "mode": mode,
        "configured": False,
        "secret_configured": False,
        "error": None,
        "default_ttl_seconds": DEFAULT_ACTOR_TTL,
        "max_ttl_seconds": MAX_ACTOR_TTL,
        "header": "X-Jambu-Actor-Token",
        "asserted_header": "X-Jambu-Actor",
        "audience": AUDIENCE,
    }
    if mode in ("signed", "asserted"):
        try:
            actor_secret()
            out["secret_configured"] = True
            out["configured"] = True
        except ActorAuthError as exc:
            out["configured"] = mode == "asserted"
            out["error"] = exc.message
        out["algorithms"] = ["HS256"]
        return out
    if mode == "ed25519":
        try:
            keys = actor_ed25519_keys()
            out["configured"] = True
            out["key_count"] = len(keys)
            out["mintable_count"] = sum(1 for v in keys.values() if v["private_key"])
            out["algorithms"] = ["EdDSA"]
            out["keys_file"] = (os.environ.get("JAMBU_MANDATE_ACTOR_KEYS_FILE") or "").strip() or None
        except ActorAuthError as exc:
            out["error"] = exc.message
        return out
    try:
        cfg = _jwks_config()
        document = load_jwks(cfg)
        out["configured"] = True
        out["jwks_key_count"] = len(document.get("keys") or [])
        out["algorithms"] = cfg["algorithms"]
        out["issuer"] = cfg["issuer"]
        out["audience"] = cfg["audience"]
        out["jwks_source"] = (
            "json" if cfg.get("json") else "file" if cfg.get("file") else "url"
        )
        out["jwks_cache_file"] = cfg.get("cache_file")
    except ActorAuthError as exc:
        out["error"] = exc.message
    return out
