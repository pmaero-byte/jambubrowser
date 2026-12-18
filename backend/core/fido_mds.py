"""FIDO Metadata Service (MDS3) verification, caching and AAGUID policy.

Fetches or loads offline MDS3 BLOB (TOC) JWTs, verifies their x5c signing chain
against configured trusted MDS roots and JWS signature/validity/serial
rollback, resolves per-AAGUID metadata statement JWTs bound by the TOC hash,
verifies their signatures/trust and caches both BLOB and statements in an
atomic JSON cache file. ``enforce_mds_policy`` applies optional allowed-AAGUID
and FIDO ``attestationTypes`` allowlists for passkey registration.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import tempfile
import time
import urllib.request
from datetime import date, datetime, timezone
from typing import Any, Callable, Optional, Sequence
from urllib.parse import urlsplit

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import (
    ec,
    ed448,
    ed25519,
    padding,
    rsa,
)

from backend.mcp_webauthn import verify_attestation_chain

log = logging.getLogger("jambu.fido_mds")

MDS3_DEFAULT_URL = "https://mds3.fidoalliance.org/"
MDS_ATTESTATION_TYPES = {
    "basic_full": 15879,
    "basic_surrogate": 15880,
    "attca": 15881,
    "anonca": 15882,
}
_JWT_ALGORITHMS = {
    "RS256": ("rsa", hashes.SHA256()),
    "RS384": ("rsa", hashes.SHA384()),
    "RS512": ("rsa", hashes.SHA512()),
    "ES256": ("ec", hashes.SHA256()),
    "ES384": ("ec", hashes.SHA384()),
    "ES512": ("ec", hashes.SHA512()),
    "EdDSA": ("ed", None),
}
_MAX_TOC_BYTES = 2 * 1024 * 1024
_MAX_STATEMENT_BYTES = 512 * 1024


class MdsError(RuntimeError):
    """Raised when MDS3 metadata is unavailable, untrusted or policy-rejected."""


def normalize_aaguid(value: Any) -> str:
    """Normalize a UUID/AAGUID string to 32 lowercase hex characters."""
    text = str(value or "").strip().lower().replace("-", "")
    if len(text) != 32 or any(ch not in "0123456789abcdef" for ch in text):
        raise MdsError("invalid AAGUID")
    return text


def parse_attestation_types(raw: str) -> list[int]:
    """Parse comma-separated FIDO attestation type names or registry numbers."""
    parsed: list[int] = []
    for part in str(raw or "").split(","):
        token = part.strip().lower()
        if not token:
            continue
        if token in MDS_ATTESTATION_TYPES:
            value = MDS_ATTESTATION_TYPES[token]
        elif token.isdigit():
            value = int(token)
        else:
            raise MdsError(f"unknown MDS attestation type: {token!r}")
        if value not in parsed:
            parsed.append(value)
    return parsed


def _b64url_decode_strict(value: str) -> bytes:
    if not isinstance(value, str) or not value:
        raise MdsError("empty base64url value")
    if not re.match(r"^[A-Za-z0-9_-]+={0,2}$", value):
        raise MdsError("invalid base64url value")
    unpadded = value.rstrip("=")
    if len(unpadded) % 4 == 1:
        raise MdsError("invalid base64url length")
    try:
        return base64.urlsafe_b64decode(
            (unpadded + "=" * (-len(unpadded) % 4)).encode("ascii")
        )
    except Exception as exc:  # noqa: BLE001 - malformed base64url
        raise MdsError("invalid base64url value") from exc


def _b64_std_decode(value: str) -> bytes:
    if not isinstance(value, str) or not value:
        raise MdsError("empty base64 certificate value")
    compact = re.sub(r"\s+", "", value)
    if not re.match(r"^[A-Za-z0-9+/]+={0,2}$", compact):
        raise MdsError("invalid base64 certificate value")
    try:
        return base64.b64decode(
            compact + "=" * (-len(compact) % 4), validate=True,
        )
    except Exception as exc:  # noqa: BLE001 - malformed base64
        raise MdsError("invalid base64 certificate value") from exc


def _parse_mds_jwt(jwt_text: str) -> tuple[dict, dict, bytes, bytes]:
    parts = str(jwt_text or "").strip().split(".")
    if len(parts) != 3 or not all(parts):
        raise MdsError("MDS3 JWT must contain three compact parts")
    header_raw = _b64url_decode_strict(parts[0])
    payload_raw = _b64url_decode_strict(parts[1])
    signature = _b64url_decode_strict(parts[2])
    try:
        header = json.loads(header_raw.decode("utf-8"))
        payload = json.loads(payload_raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MdsError("MDS3 JWT header/payload is not valid JSON") from exc
    if not isinstance(header, dict) or not isinstance(payload, dict):
        raise MdsError("MDS3 JWT header and payload must be objects")
    return header, payload, signature, f"{parts[0]}.{parts[1]}".encode("ascii")


def _verify_jwt_signature(
    public_key: Any, alg: str, signature: bytes, signing_input: bytes,
) -> None:
    spec = _JWT_ALGORITHMS.get(alg)
    if spec is None:
        raise MdsError(f"unsupported MDS3 JWT algorithm: {alg!r}")
    family, hash_alg = spec
    try:
        if family == "rsa":
            if not isinstance(public_key, rsa.RSAPublicKey):
                raise MdsError("MDS3 JWT algorithm/key type mismatch")
            public_key.verify(
                signature, signing_input, padding.PKCS1v15(), hash_alg,
            )
        elif family == "ec":
            if not isinstance(public_key, ec.EllipticCurvePublicKey):
                raise MdsError("MDS3 JWT algorithm/key type mismatch")
            public_key.verify(signature, signing_input, ec.ECDSA(hash_alg))
        else:
            if not isinstance(
                public_key,
                (ed25519.Ed25519PublicKey, ed448.Ed448PublicKey),
            ):
                raise MdsError("MDS3 JWT algorithm/key type mismatch")
            public_key.verify(signature, signing_input)
    except MdsError:
        raise
    except InvalidSignature as exc:
        raise MdsError("MDS3 JWT signature verification failed") from exc
    except Exception as exc:  # noqa: BLE001 - malformed signature/key
        raise MdsError("MDS3 JWT signature verification failed") from exc


def _verify_mds_jws(
    jwt_text: str, trusted_roots: Sequence[Any], *,
    fallback_public_key: Any = None,
) -> tuple[dict, dict, Any]:
    header, payload, signature, signing_input = _parse_mds_jwt(jwt_text)
    alg = header.get("alg")
    if not isinstance(alg, str) or alg.strip().lower() == "none":
        raise MdsError("MDS3 JWT alg is missing or disallowed")
    x5c = header.get("x5c")
    public_key = None
    if x5c is not None:
        if (
            not isinstance(x5c, list) or not x5c
            or not all(isinstance(item, str) and item for item in x5c)
        ):
            raise MdsError("MDS3 JWT x5c header is invalid")
        chain = [_b64_std_decode(item) for item in x5c]
        try:
            verify_attestation_chain(chain, trusted_roots)
        except Exception as exc:  # noqa: BLE001 - untrusted/invalid chain
            raise MdsError(
                f"MDS3 JWT certificate chain is not trusted: {str(exc)[:160]}"
            ) from exc
        try:
            leaf = x509.load_der_x509_certificate(chain[0])
            public_key = leaf.public_key()
        except Exception as exc:  # noqa: BLE001 - malformed signer cert
            raise MdsError("MDS3 JWT signer certificate is invalid") from exc
    elif fallback_public_key is not None:
        public_key = fallback_public_key
    else:
        raise MdsError("MDS3 JWT missing x5c certificate chain")
    _verify_jwt_signature(public_key, alg.strip(), signature, signing_input)
    return header, payload, public_key


def _parse_mds_time(value: Any) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise MdsError("MDS3 BLOB is missing nextUpdate")
    text = value.strip()
    try:
        if len(text) == 10 and text[4] == "-" and text[7] == "-":
            day = date.fromisoformat(text)
            parsed = datetime(
                day.year, day.month, day.day, 23, 59, 59, 999999,
                tzinfo=timezone.utc,
            )
        else:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise MdsError(f"invalid MDS3 nextUpdate: {value!r}") from exc
    return parsed.astimezone(timezone.utc)


def _validate_https_url(url: str) -> None:
    parsed = urlsplit(str(url or "").strip())
    if parsed.scheme != "https" or not parsed.hostname:
        raise MdsError("MDS3 URL must use https://")


def _http_get(url: str, timeout: float, max_bytes: int) -> bytes:
    request = urllib.request.Request(
        url, headers={
            "User-Agent": "Jambubrowser-MDS3/1.0",
            "Accept": "application/jwt, application/json, */*",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = getattr(response, "status", 200)
            if status != 200:
                raise MdsError(f"MDS3 HTTP status {status} for {url}")
            final_url = getattr(response, "geturl", lambda: url)()
            if urlsplit(str(final_url)).scheme != "https":
                raise MdsError("MDS3 redirect must remain on https")
            data = response.read(max_bytes + 1)
    except MdsError:
        raise
    except Exception as exc:  # noqa: BLE001 - network/timeout failure
        raise MdsError(f"MDS3 fetch failed: {str(exc)[:160]}") from exc
    if len(data) > max_bytes:
        raise MdsError("MDS3 response exceeds size limit")
    return bytes(data)


class Mds3Client:
    """Verified MDS3 BLOB/metadata-statement client with atomic JSON cache."""

    def __init__(
        self,
        trusted_roots: Sequence[Any],
        *,
        toc_url: str = MDS3_DEFAULT_URL,
        toc_file: Optional[str] = None,
        statements_dir: Optional[str] = None,
        cache_path: Optional[str] = None,
        timeout: float = 5.0,
        now: Optional[Callable[[], datetime]] = None,
    ):
        """Configure roots, online/offline sources, cache path and timeout."""
        roots = list(trusted_roots or [])
        if not roots:
            raise MdsError("MDS3 trusted roots are required")
        try:
            timeout_val = float(timeout)
        except (TypeError, ValueError) as exc:
            raise MdsError("MDS3 timeout must be numeric") from exc
        if not 0.5 <= timeout_val <= 30.0:
            raise MdsError("MDS3 timeout must be between 0.5 and 30 seconds")
        self.trusted_roots = roots
        self.toc_file = str(toc_file).strip() if toc_file else None
        self.statements_dir = (
            str(statements_dir).strip() if statements_dir else None
        )
        self.cache_path = str(cache_path).strip() if cache_path else None
        self.timeout = timeout_val
        self.max_toc_bytes = _MAX_TOC_BYTES
        self.max_statement_bytes = _MAX_STATEMENT_BYTES
        self._now = now or (lambda: datetime.now(timezone.utc))
        raw_url = str(toc_url or MDS3_DEFAULT_URL).strip()
        if not self.toc_file:
            _validate_https_url(raw_url)
        self.toc_url = raw_url

    def lookup(self, aaguid: str) -> Optional[dict[str, Any]]:
        """Return verified metadata for *aaguid*, or None if absent from TOC."""
        normalized = normalize_aaguid(aaguid)
        cache = self._read_cache()
        previous_no = cache.get("no")
        previous_toc = cache.get("toc_jwt")
        toc_payload, toc_entry, toc_jwt = self._load_toc(cache)
        entries = toc_payload.get("entries")
        if not isinstance(entries, list):
            raise MdsError("MDS3 TOC entries are missing")
        entry = None
        for item in entries:
            if not isinstance(item, dict):
                continue
            try:
                if normalize_aaguid(item.get("aaguid")) == normalized:
                    entry = item
                    break
            except MdsError:
                continue
        statements = cache.get("statements")
        new_cache: dict[str, Any] = {
            "no": toc_payload.get("no"),
            "toc_jwt": toc_jwt,
            "fetched_at": time.time(),
            "statements": dict(statements) if isinstance(statements, dict) else {},
        }
        changed = new_cache["no"] != previous_no or toc_jwt != previous_toc
        if entry is None:
            if changed:
                self._write_cache(new_cache)
            return None
        entry_hash = entry.get("hash")
        if not isinstance(entry_hash, str) or not entry_hash:
            raise MdsError("MDS3 TOC entry is missing hash")
        try:
            expected_hash = _b64url_decode_strict(entry_hash)
        except MdsError as exc:
            raise MdsError("MDS3 TOC entry has invalid hash") from exc
        if len(expected_hash) != 32:
            raise MdsError("MDS3 TOC entry hash must be 32 bytes")
        cached_statement = new_cache["statements"].get(normalized)
        record = None
        if (
            isinstance(cached_statement, dict)
            and cached_statement.get("hash") == entry_hash
            and isinstance(cached_statement.get("jwt"), str)
        ):
            try:
                record = self._parse_statement(
                    cached_statement["jwt"], normalized, expected_hash,
                    toc_entry,
                )
            except MdsError:
                record = None
        if record is None:
            raw_statement = self._fetch_statement(
                normalized, entry, toc_entry,
            )
            record = self._parse_statement(
                raw_statement, normalized, expected_hash, toc_entry,
            )
            new_cache["statements"][normalized] = {
                "hash": entry_hash,
                "jwt": raw_statement,
                "fetched_at": time.time(),
            }
            changed = True
        if changed:
            self._write_cache(new_cache)
        return record

    def _load_toc(self, cache: dict[str, Any]) -> tuple[dict, Any, str]:
        toc_jwt: Optional[str] = None
        if self.toc_file:
            try:
                with open(self.toc_file, "r", encoding="utf-8") as handle:
                    toc_jwt = handle.read().strip()
            except OSError as exc:
                cached = cache.get("toc_jwt")
                if isinstance(cached, str) and cached.strip():
                    toc_jwt = cached.strip()
                    log.warning(
                        "MDS3 TOC file unreadable; using cached BLOB: %s",
                        str(exc)[:160],
                    )
                else:
                    raise MdsError(
                        f"cannot read MDS3 TOC file: {str(exc)[:160]}"
                    ) from exc
        else:
            try:
                data = _http_get(
                    self.toc_url, self.timeout, self.max_toc_bytes,
                )
                toc_jwt = data.decode("utf-8").strip()
            except (MdsError, UnicodeDecodeError) as exc:
                cached = cache.get("toc_jwt")
                if isinstance(cached, str) and cached.strip():
                    toc_jwt = cached.strip()
                    log.warning(
                        "MDS3 TOC fetch failed; using cached BLOB: %s",
                        str(exc)[:160],
                    )
                else:
                    if isinstance(exc, UnicodeDecodeError):
                        raise MdsError("MDS3 TOC is not UTF-8") from exc
                    raise
        if not toc_jwt:
            raise MdsError("MDS3 TOC is empty")
        _toc_header, payload, signer_key = _verify_mds_jws(
            toc_jwt, self.trusted_roots,
        )
        serial = payload.get("no")
        if isinstance(serial, bool) or not isinstance(serial, int) or serial < 0:
            raise MdsError("MDS3 TOC is missing a valid serial number")
        cached_no = cache.get("no")
        if isinstance(cached_no, int) and serial < cached_no:
            raise MdsError("MDS3 BLOB rollback detected")
        expires = _parse_mds_time(payload.get("nextUpdate"))
        if self._now() > expires:
            raise MdsError("MDS3 BLOB is expired (nextUpdate passed)")
        return payload, signer_key, toc_jwt

    def _fetch_statement(
        self, aaguid: str, entry: dict[str, Any], toc_signer: Any,
    ) -> str:
        if self.statements_dir:
            path = os.path.join(self.statements_dir, f"{aaguid}.jwt")
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    raw = handle.read().strip()
            except OSError as exc:
                raise MdsError(
                    "cannot read MDS3 metadata statement for "
                    f"{aaguid}: {str(exc)[:160]}"
                ) from exc
        else:
            url = entry.get("url")
            if not isinstance(url, str) or not url.strip():
                raise MdsError("MDS3 TOC entry is missing statement URL")
            _validate_https_url(url)
            data = _http_get(url, self.timeout, self.max_statement_bytes)
            try:
                raw = data.decode("utf-8").strip()
            except UnicodeDecodeError as exc:
                raise MdsError("MDS3 metadata statement is not UTF-8") from exc
        if not raw:
            raise MdsError("MDS3 metadata statement is empty")
        return raw

    def _parse_statement(
        self, jwt_text: str, aaguid: str, expected_hash: bytes,
        toc_signer: Any,
    ) -> dict[str, Any]:
        digest = hashlib.sha256(jwt_text.encode("utf-8")).digest()
        if not hmac.compare_digest(digest, expected_hash):
            raise MdsError("MDS3 metadata statement hash mismatch")
        _header, payload, _signer = _verify_mds_jws(
            jwt_text, self.trusted_roots, fallback_public_key=toc_signer,
        )
        metadata = payload.get("metadataStatement")
        if not isinstance(metadata, dict):
            metadata = payload
        try:
            statement_aaguid = normalize_aaguid(metadata.get("aaguid"))
        except MdsError as exc:
            raise MdsError("MDS3 metadata statement AAGUID is invalid") from exc
        if statement_aaguid != aaguid:
            raise MdsError("MDS3 metadata statement AAGUID mismatch")
        raw_types = metadata.get("attestationTypes")
        attestation_types: list[int] = []
        if isinstance(raw_types, list):
            for item in raw_types:
                if isinstance(item, int) and not isinstance(item, bool):
                    attestation_types.append(item)
                elif isinstance(item, str) and item.isdigit():
                    attestation_types.append(int(item))
        roots = metadata.get("attestationRootCertificates")
        if roots is None:
            raw_certificates = []
        elif isinstance(roots, list):
            raw_certificates = roots
        else:
            raise MdsError(
                "MDS3 metadata statement attestationRootCertificates "
                "must be a list"
            )
        attestation_roots_der: list[bytes] = []
        for item in raw_certificates:
            if not isinstance(item, str) or not item.strip():
                raise MdsError(
                    "MDS3 metadata statement has invalid "
                    "attestationRootCertificates entry"
                )
            try:
                der = _b64_std_decode(item)
            except MdsError as exc:
                raise MdsError(
                    "MDS3 metadata statement has invalid "
                    "attestationRootCertificates entry"
                ) from exc
            try:
                x509.load_der_x509_certificate(der)
            except Exception as exc:  # noqa: BLE001 - malformed root cert
                raise MdsError(
                    "MDS3 metadata statement has invalid attestation root "
                    "certificate"
                ) from exc
            attestation_roots_der.append(der)
        return {
            "aaguid": statement_aaguid,
            "description": str(metadata.get("description") or ""),
            "attestation_types": sorted(set(attestation_types)),
            "protocol_family": metadata.get("protocolFamily"),
            "schema_version": metadata.get("schemaVersion"),
            "attestation_root_certificates": len(attestation_roots_der),
            "attestation_root_certificates_der": attestation_roots_der,
            "attestation_certificate_key_identifiers": (
                list(metadata.get("attestationCertificateKeyIdentifiers") or [])
                if isinstance(
                    metadata.get("attestationCertificateKeyIdentifiers"), list,
                ) else []
            ),
        }

    def _read_cache(self) -> dict[str, Any]:
        if not self.cache_path:
            return {}
        try:
            with open(self.cache_path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except FileNotFoundError:
            return {}
        except (OSError, json.JSONDecodeError) as exc:
            log.warning("MDS3 cache unreadable; ignoring: %s", str(exc)[:160])
            return {}
        if not isinstance(data, dict):
            log.warning("MDS3 cache is not an object; ignoring")
            return {}
        statements = data.get("statements")
        return {
            "no": data.get("no") if isinstance(data.get("no"), int) else None,
            "toc_jwt": (
                data.get("toc_jwt")
                if isinstance(data.get("toc_jwt"), str) else None
            ),
            "fetched_at": data.get("fetched_at"),
            "statements": statements if isinstance(statements, dict) else {},
        }

    def _write_cache(self, data: dict[str, Any]) -> None:
        if not self.cache_path:
            return
        tmp_path = None
        try:
            parent = os.path.dirname(os.path.abspath(self.cache_path)) or "."
            os.makedirs(parent, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(prefix=".mds-cache-", dir=parent)
            try:
                os.fchmod(fd, 0o600)
            except (AttributeError, OSError):
                pass
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, sort_keys=True)
                handle.write("\n")
            os.replace(tmp_path, self.cache_path)
            tmp_path = None
        except OSError as exc:
            log.warning("MDS3 cache write failed: %s", str(exc)[:160])
        finally:
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass


def enforce_mds_policy(
    aaguid: str, *, policy: str, client: Optional[Mds3Client],
    allowed_aaguids: Optional[Sequence[str]] = None,
    allowed_attestation_types: Optional[Sequence[int]] = None,
) -> Optional[dict[str, Any]]:
    """Apply MDS3 lookup and allowed-authenticator policy for an AAGUID."""
    policy_value = str(policy or "off").strip().lower()
    if policy_value == "off":
        return None
    if policy_value not in ("if-present", "required"):
        raise MdsError(f"invalid MDS policy: {policy!r}")
    normalized = normalize_aaguid(aaguid)
    allow_aaguids = [
        normalize_aaguid(item) for item in (allowed_aaguids or [])
    ]
    if allow_aaguids and normalized not in allow_aaguids:
        raise MdsError("authenticator AAGUID is not allowed by MDS policy")
    if client is None:
        raise MdsError("MDS3 client is not configured")
    record = client.lookup(normalized)
    if record is None:
        if policy_value == "required":
            raise MdsError("authenticator metadata not found in MDS3")
        if allowed_attestation_types:
            raise MdsError(
                "authenticator metadata unavailable to verify allowed "
                "attestation types"
            )
        return None
    allowed_types = {
        int(item) for item in (allowed_attestation_types or [])
    }
    if allowed_types:
        actual_types = {
            int(item) for item in (record.get("attestation_types") or [])
            if isinstance(item, int)
        }
        if not actual_types.intersection(allowed_types):
            raise MdsError(
                "authenticator attestation types are not allowed by MDS policy"
            )
    return record
