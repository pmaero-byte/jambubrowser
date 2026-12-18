"""Self-contained WebAuthn/passkey verification (CBOR, COSE, ES/RSA/EdDSA).

Used by the built-in OAuth authorization server so local accounts can register
passkeys and sign in without an external dependency. Attestation verification
is enforced for ``none`` and ``packed`` (self or x5c leaf signature), with
optional x5c certificate-chain trust policies and CRL/OCSP revocation checks
against configured roots/revocation data; other attestation formats are
accepted after full
authData/clientData validation (attestation conveyance effectively ``none``).
Authentication assertions are always signature-verified over authenticatorData
+ clientDataHash with rpIdHash, challenge, origin, user-presence/
user-verification and sign-counter checks.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
from datetime import datetime, timezone
from typing import Any, Mapping, Optional, Sequence

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import (
    ec,
    ed448,
    ed25519,
    padding,
    rsa,
)
from cryptography.x509 import ocsp
from cryptography.x509.oid import ExtendedKeyUsageOID


class WebAuthnError(ValueError):
    """Raised for malformed or invalid WebAuthn registration/assertion data."""


def parse_pem_certificates(data: bytes) -> list[bytes]:
    """Parse one or more PEM certificates and return DER bytes."""
    if not isinstance(data, (bytes, bytearray)):
        raise WebAuthnError("PEM certificate data must be bytes")
    certs: list[bytes] = []
    blocks = re.findall(
        rb"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----",
        bytes(data), re.DOTALL,
    )
    for block in blocks:
        try:
            cert = x509.load_pem_x509_certificate(block)
            certs.append(
                cert.public_bytes(serialization.Encoding.DER)
            )
        except Exception as exc:  # noqa: BLE001 - malformed root bundle
            raise WebAuthnError(
                "invalid PEM certificate in attestation roots"
            ) from exc
    return certs


def _normalize_attestation_roots(
    roots: Optional[Sequence[Any]],
) -> list[bytes]:
    normalized: list[bytes] = []
    for item in roots or []:
        raw = item.encode("utf-8") if isinstance(item, str) else bytes(item)
        if b"BEGIN CERTIFICATE" in raw:
            normalized.extend(parse_pem_certificates(raw))
        else:
            normalized.append(raw)
    return normalized


def parse_crls(data: bytes) -> list[bytes]:
    """Parse PEM CRL blocks or a single DER CRL and return DER bytes."""
    if not isinstance(data, (bytes, bytearray)):
        raise WebAuthnError("CRL data must be bytes")
    raw = bytes(data)
    blocks = re.findall(
        rb"-----BEGIN X509 CRL-----.*?-----END X509 CRL-----",
        raw, re.DOTALL,
    )
    if blocks:
        parsed: list[bytes] = []
        for block in blocks:
            try:
                crl = x509.load_pem_x509_crl(block)
                parsed.append(crl.public_bytes(serialization.Encoding.DER))
            except Exception as exc:  # noqa: BLE001 - malformed CRL
                raise WebAuthnError(
                    "invalid PEM certificate revocation list"
                ) from exc
        return parsed
    if not raw.strip():
        return []
    try:
        crl = x509.load_der_x509_crl(raw)
    except Exception as exc:  # noqa: BLE001 - malformed CRL
        raise WebAuthnError(
            "invalid DER certificate revocation list"
        ) from exc
    return [crl.public_bytes(serialization.Encoding.DER)]


def _normalize_crls(crls: Optional[Sequence[Any]]) -> list[bytes]:
    normalized: list[bytes] = []
    for item in crls or []:
        raw = item.encode("utf-8") if isinstance(item, str) else bytes(item)
        if b"BEGIN X509 CRL" in raw:
            normalized.extend(parse_crls(raw))
        else:
            normalized.append(raw)
    return normalized


def parse_ocsp_responses(data: bytes) -> list[bytes]:
    """Parse PEM OCSP response blocks or a single DER OCSP response."""
    if not isinstance(data, (bytes, bytearray)):
        raise WebAuthnError("OCSP response data must be bytes")
    raw = bytes(data)
    blocks = re.findall(
        rb"-----BEGIN OCSP RESPONSE-----.*?-----END OCSP RESPONSE-----",
        raw, re.DOTALL,
    )
    if blocks:
        parsed: list[bytes] = []
        for block in blocks:
            body = re.sub(
                rb"-----(?:BEGIN|END) OCSP RESPONSE-----", b"", block,
            )
            body = re.sub(rb"\s+", b"", body)
            if not body:
                raise WebAuthnError("invalid PEM OCSP response")
            try:
                der = base64.b64decode(body, validate=True)
                ocsp.load_der_ocsp_response(der)
                parsed.append(der)
            except Exception as exc:  # noqa: BLE001 - malformed OCSP
                raise WebAuthnError("invalid PEM OCSP response") from exc
        return parsed
    if not raw.strip():
        return []
    try:
        ocsp.load_der_ocsp_response(raw)
    except Exception as exc:  # noqa: BLE001 - malformed OCSP
        raise WebAuthnError("invalid DER OCSP response") from exc
    return [raw]


def _normalize_ocsp_responses(
    responses: Optional[Sequence[Any]],
) -> list[bytes]:
    normalized: list[bytes] = []
    for item in responses or []:
        raw = item.encode("utf-8") if isinstance(item, str) else bytes(item)
        if b"BEGIN OCSP RESPONSE" in raw:
            normalized.extend(parse_ocsp_responses(raw))
        else:
            normalized.append(raw)
    return normalized


def _certificate_validity(cert: x509.Certificate) -> tuple[datetime, datetime]:
    not_before = getattr(cert, "not_valid_before_utc", None)
    not_after = getattr(cert, "not_valid_after_utc", None)
    if not_before is None or not_after is None:
        not_before = cert.not_valid_before  # type: ignore[assignment]
        not_after = cert.not_valid_after  # type: ignore[assignment]
        if not_before.tzinfo is None:
            not_before = not_before.replace(tzinfo=timezone.utc)
        if not_after.tzinfo is None:
            not_after = not_after.replace(tzinfo=timezone.utc)
    return not_before, not_after


def _verify_certificate_validity(cert: x509.Certificate) -> None:
    not_before, not_after = _certificate_validity(cert)
    now = datetime.now(timezone.utc)
    if now < not_before or now > not_after:
        raise WebAuthnError("attestation certificate is expired or not yet valid")


def _verify_public_key_signature(
    public_key: Any, signature: bytes, data: bytes, hash_alg: Any,
    *, error: str,
) -> None:
    try:
        if isinstance(public_key, rsa.RSAPublicKey):
            public_key.verify(
                signature, data, padding.PKCS1v15(), hash_alg,
            )
        elif isinstance(public_key, ec.EllipticCurvePublicKey):
            public_key.verify(signature, data, ec.ECDSA(hash_alg))
        elif isinstance(
            public_key, (ed25519.Ed25519PublicKey, ed448.Ed448PublicKey),
        ):
            public_key.verify(signature, data)
        else:
            raise WebAuthnError("unsupported attestation issuer key type")
    except WebAuthnError:
        raise
    except InvalidSignature as exc:
        raise WebAuthnError(error) from exc
    except Exception as exc:  # noqa: BLE001 - malformed signature/cert
        raise WebAuthnError(error) from exc


def _verify_certificate_signed_by(
    child: x509.Certificate, issuer: x509.Certificate,
) -> None:
    if child.issuer != issuer.subject:
        raise WebAuthnError(
            "attestation certificate issuer/subject mismatch"
        )
    _verify_public_key_signature(
        issuer.public_key(), child.signature, child.tbs_certificate_bytes,
        child.signature_hash_algorithm,
        error="attestation certificate chain signature verification failed",
    )


def _verify_ca_constraints(
    cert: x509.Certificate, *, ca_below: int,
) -> None:
    try:
        basic = cert.extensions.get_extension_for_class(x509.BasicConstraints).value
    except x509.ExtensionNotFound as exc:
        raise WebAuthnError(
            "attestation CA certificate missing basic constraints"
        ) from exc
    if not basic.ca:
        raise WebAuthnError(
            "attestation CA certificate is not a CA"
        )
    if basic.path_length is not None and ca_below > basic.path_length:
        raise WebAuthnError(
            "attestation CA path length constraint exceeded"
        )
    try:
        usage = cert.extensions.get_extension_for_class(x509.KeyUsage).value
    except x509.ExtensionNotFound:
        return
    if not usage.key_cert_sign:
        raise WebAuthnError(
            "attestation CA certificate lacks keyCertSign"
        )


def _crl_validity_times(
    crl: x509.CertificateRevocationList,
) -> tuple[datetime, Optional[datetime]]:
    last = getattr(crl, "last_update_utc", None)
    if last is None:
        last = crl.last_update  # type: ignore[assignment]
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
    nxt = getattr(crl, "next_update_utc", None)
    if nxt is None:
        raw_next = getattr(crl, "next_update", None)
        if raw_next is not None:
            nxt = (
                raw_next if raw_next.tzinfo is not None
                else raw_next.replace(tzinfo=timezone.utc)
            )
    return last, nxt


def _load_crls(crls: Optional[Sequence[Any]]) -> list[tuple[Any, bytes]]:
    parsed: list[tuple[x509.CertificateRevocationList, bytes]] = []
    for raw in _normalize_crls(crls):
        try:
            crl = x509.load_der_x509_crl(raw)
        except Exception as exc:  # noqa: BLE001 - malformed CRL
            raise WebAuthnError(
                "invalid certificate revocation list"
            ) from exc
        parsed.append((crl, raw))
    return parsed


def _load_ocsp_responses(responses: Optional[Sequence[Any]]) -> list[Any]:
    parsed: list[Any] = []
    for raw in _normalize_ocsp_responses(responses):
        try:
            parsed.append(ocsp.load_der_ocsp_response(raw))
        except Exception as exc:  # noqa: BLE001 - malformed OCSP
            raise WebAuthnError("invalid OCSP response") from exc
    return parsed


def _der_tlv(data: bytes, offset: int) -> tuple[int, bytes, int]:
    if offset + 2 > len(data):
        raise WebAuthnError("invalid public key encoding")
    tag = data[offset]
    first = data[offset + 1]
    offset += 2
    if first < 0x80:
        length = first
    elif first == 0x80:
        raise WebAuthnError("invalid public key encoding")
    else:
        count = first & 0x7F
        if count == 0 or count > 4 or offset + count > len(data):
            raise WebAuthnError("invalid public key encoding")
        length = int.from_bytes(data[offset:offset + count], "big")
        offset += count
    if offset + length > len(data):
        raise WebAuthnError("invalid public key encoding")
    return tag, data[offset:offset + length], offset + length


def _subject_public_key_bits(public_key: Any) -> bytes:
    spki = public_key.public_bytes(
        serialization.Encoding.DER,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    tag, body, _end = _der_tlv(spki, 0)
    if tag != 0x30:
        raise WebAuthnError("invalid public key encoding")
    alg_tag, _alg, pos = _der_tlv(body, 0)
    if alg_tag != 0x30:
        raise WebAuthnError("invalid public key encoding")
    bits_tag, bits, _end = _der_tlv(body, pos)
    if bits_tag != 0x03 or not bits or bits[0] != 0:
        raise WebAuthnError("invalid public key encoding")
    return bits[1:]


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _ocsp_single_times(single: Any) -> tuple[datetime, Optional[datetime]]:
    if hasattr(single, "this_update_utc"):
        this_update = single.this_update_utc
    else:
        this_update = single.this_update
    if hasattr(single, "next_update_utc"):
        next_update = single.next_update_utc
    else:
        next_update = getattr(single, "next_update", None)
    return (
        _as_utc(this_update),
        _as_utc(next_update) if next_update is not None else None,
    )


def _ocsp_cert_id_matches_issuer(single: Any, issuer: x509.Certificate) -> bool:
    try:
        algorithm = single.hash_algorithm
        name_hash = hashes.Hash(algorithm)
        name_hash.update(issuer.subject.public_bytes())
        key_hash = hashes.Hash(algorithm)
        key_hash.update(_subject_public_key_bits(issuer.public_key()))
        return hmac.compare_digest(
            name_hash.finalize(), single.issuer_name_hash,
        ) and hmac.compare_digest(
            key_hash.finalize(), single.issuer_key_hash,
        )
    except Exception:  # noqa: BLE001 - malformed CertID/key encoding
        return False


def _ocsp_signer_candidates(response: Any, issuer: x509.Certificate) -> list[Any]:
    candidates: list[x509.Certificate] = [issuer]
    issuer_der = issuer.public_bytes(serialization.Encoding.DER)
    try:
        included = list(response.certificates)
    except Exception:  # noqa: BLE001 - malformed certificates list
        included = []
    for item in included:
        try:
            if isinstance(item, x509.Certificate):
                cert = item
            else:
                cert = x509.load_der_x509_certificate(bytes(item))
        except Exception:  # noqa: BLE001 - malformed responder cert
            continue
        if cert.public_bytes(serialization.Encoding.DER) != issuer_der:
            candidates.append(cert)
    return candidates


def _ocsp_authorized_signer(
    response: Any, issuer: x509.Certificate, now: datetime,
) -> Optional[x509.Certificate]:
    try:
        if response.response_status != ocsp.OCSPResponseStatus.SUCCESSFUL:
            return None
        responder_name = response.responder_name
        responder_key_hash = response.responder_key_hash
    except Exception:  # noqa: BLE001 - malformed/unsuccessful response
        return None
    issuer_der = issuer.public_bytes(serialization.Encoding.DER)
    for signer in _ocsp_signer_candidates(response, issuer):
        if responder_name is not None:
            if signer.subject != responder_name:
                continue
        elif responder_key_hash is not None:
            try:
                digest = hashes.Hash(hashes.SHA1())
                digest.update(_subject_public_key_bits(signer.public_key()))
                key_hash = digest.finalize()
            except Exception:  # noqa: BLE001 - malformed signer key
                continue
            if not hmac.compare_digest(key_hash, responder_key_hash):
                continue
        else:
            continue
        is_issuer = signer.public_bytes(serialization.Encoding.DER) == issuer_der
        if not is_issuer:
            try:
                _verify_certificate_validity(signer)
                _verify_certificate_signed_by(signer, issuer)
                eku = signer.extensions.get_extension_for_class(
                    x509.ExtendedKeyUsage,
                ).value
                if ExtendedKeyUsageOID.OCSP_SIGNING not in eku:
                    continue
                try:
                    usage = signer.extensions.get_extension_for_class(
                        x509.KeyUsage,
                    ).value
                except x509.ExtensionNotFound:
                    usage = None
                if usage is not None and not usage.digital_signature:
                    continue
            except (WebAuthnError, x509.ExtensionNotFound):
                continue
        try:
            _verify_public_key_signature(
                signer.public_key(), response.signature,
                response.tbs_response_bytes,
                response.signature_hash_algorithm,
                error="OCSP response signature verification failed",
            )
        except WebAuthnError:
            continue
        return signer
    return None


def _check_ocsp_responses_for_certificate(
    cert: x509.Certificate, issuer: x509.Certificate,
    parsed_ocsp: Sequence[Any], now: datetime,
) -> bool:
    covered = False
    for response in parsed_ocsp:
        if _ocsp_authorized_signer(response, issuer, now) is None:
            continue
        try:
            singles = list(response.responses)
        except Exception:  # noqa: BLE001 - malformed response list
            continue
        for single in singles:
            if single.serial_number != cert.serial_number:
                continue
            if not _ocsp_cert_id_matches_issuer(single, issuer):
                continue
            if single.certificate_status == ocsp.OCSPCertStatus.REVOKED:
                raise WebAuthnError("attestation certificate is revoked")
            if single.certificate_status != ocsp.OCSPCertStatus.GOOD:
                continue
            try:
                this_update, next_update = _ocsp_single_times(single)
            except Exception:  # noqa: BLE001 - malformed times
                continue
            if this_update > now:
                continue
            if next_update is not None and now > next_update:
                continue
            covered = True
    return covered


def _check_certificate_revocation(
    cert: x509.Certificate, issuer: x509.Certificate,
    parsed_crls: Sequence[tuple[x509.CertificateRevocationList, bytes]],
    parsed_ocsp: Sequence[Any], policy: str, now: datetime,
) -> bool:
    covered = False
    for crl, _der in parsed_crls:
        if crl.issuer != issuer.subject:
            continue
        try:
            _verify_public_key_signature(
                issuer.public_key(), crl.signature, crl.tbs_certlist_bytes,
                crl.signature_hash_algorithm,
                error="certificate revocation list signature verification failed",
            )
        except WebAuthnError:
            continue
        if crl.get_revoked_certificate_by_serial_number(
            cert.serial_number,
        ) is not None:
            raise WebAuthnError("attestation certificate is revoked")
        last, nxt = _crl_validity_times(crl)
        if last > now:
            continue
        if nxt is not None and now > nxt:
            continue
        covered = True
    if _check_ocsp_responses_for_certificate(
        cert, issuer, parsed_ocsp, now,
    ):
        covered = True
    if policy == "required" and not covered:
        raise WebAuthnError(
            "attestation revocation status unavailable: "
            "no valid CRL or OCSP response for issuer"
        )
    return covered


def verify_attestation_chain(
    x5c_chain: Sequence[bytes], roots: Sequence[bytes], *,
    crls: Optional[Sequence[Any]] = None,
    ocsp_responses: Optional[Sequence[Any]] = None,
    revocation_policy: str = "off",
) -> list[bytes]:
    """Verify an x5c DER certificate chain against trusted root DER certs.

    ``revocation_policy``: ``off`` (default), ``if-present`` (check matching
    CRLs/OCSP responses and reject revoked certificates) or ``required``
    (every non-root certificate must be covered by a current valid CRL or a
    fresh valid GOOD OCSP response from an authorized responder).
    """
    revocation = str(revocation_policy or "off").strip().lower()
    if revocation not in ("off", "if-present", "required"):
        raise WebAuthnError(
            f"invalid attestation revocation policy: {revocation_policy!r}"
        )
    if not x5c_chain:
        raise WebAuthnError("attestation x5c chain is empty")
    certs: list[x509.Certificate] = []
    for raw in x5c_chain:
        try:
            certs.append(x509.load_der_x509_certificate(bytes(raw)))
        except Exception as exc:  # noqa: BLE001 - malformed certificate
            raise WebAuthnError("invalid attestation x5c certificate") from exc
    for cert in certs:
        _verify_certificate_validity(cert)
    for index in range(len(certs) - 1):
        _verify_certificate_signed_by(certs[index], certs[index + 1])
    for index in range(1, len(certs)):
        _verify_ca_constraints(certs[index], ca_below=index - 1)
    normalized_roots = _normalize_attestation_roots(roots)
    if not normalized_roots:
        raise WebAuthnError("no trusted attestation roots configured")
    root_certs: list[x509.Certificate] = []
    for raw in normalized_roots:
        try:
            root_certs.append(x509.load_der_x509_certificate(raw))
        except Exception as exc:  # noqa: BLE001 - malformed root
            raise WebAuthnError("invalid trusted attestation root") from exc
    last = certs[-1]
    last_der = last.public_bytes(serialization.Encoding.DER)
    matched_root: Optional[x509.Certificate] = None
    root_is_last = False
    for root in root_certs:
        if last_der == root.public_bytes(serialization.Encoding.DER):
            root_is_last = True
            break
        try:
            _verify_certificate_signed_by(last, root)
        except WebAuthnError:
            continue
        _verify_ca_constraints(root, ca_below=len(certs) - 1)
        matched_root = root
        break
    if not root_is_last and matched_root is None:
        raise WebAuthnError("attestation certificate chain is not trusted")
    if revocation != "off":
        parsed_crls = _load_crls(crls)
        parsed_ocsp = _load_ocsp_responses(ocsp_responses)
        if not parsed_crls and not parsed_ocsp:
            raise WebAuthnError(
                "attestation revocation checking requires CRLs or OCSP responses"
            )
        links = [(certs[i], certs[i + 1]) for i in range(len(certs) - 1)]
        if matched_root is not None:
            links.append((last, matched_root))
        now = datetime.now(timezone.utc)
        for child, issuer in links:
            _check_certificate_revocation(
                child, issuer, parsed_crls, parsed_ocsp, revocation, now,
            )
    return [c.public_bytes(serialization.Encoding.DER) for c in certs]


def b64url_encode(data: bytes) -> str:
    """Encode bytes as unpadded base64url."""
    return base64.urlsafe_b64encode(bytes(data)).decode("ascii").rstrip("=")


def b64url_decode(value: str) -> bytes:
    """Decode an unpadded base64url string strictly enough for WebAuthn."""
    if not isinstance(value, str) or not value:
        raise WebAuthnError("expected non-empty base64url string")
    text = value.strip()
    if any(ch.isspace() for ch in text):
        raise WebAuthnError("base64url value contains whitespace")
    if not re.match(r"^[A-Za-z0-9_-]+={0,2}$", text):
        raise WebAuthnError("invalid base64url value")
    if len(text.rstrip("=")) % 4 == 1:
        raise WebAuthnError("invalid base64url length")
    try:
        raw = base64.urlsafe_b64decode(
            (text + "=" * (-len(text) % 4)).encode("ascii")
        )
    except Exception as exc:  # noqa: BLE001 - malformed base64url
        raise WebAuthnError("invalid base64url value") from exc
    return raw


def _cbor_length(data: bytes, offset: int, additional: int) -> tuple[int, int]:
    if additional < 24:
        return additional, offset
    if additional == 24:
        size = 1
    elif additional == 25:
        size = 2
    elif additional == 26:
        size = 4
    elif additional == 27:
        size = 8
    else:
        raise WebAuthnError("unsupported CBOR additional-info value")
    if offset + size > len(data):
        raise WebAuthnError("truncated CBOR length")
    return int.from_bytes(data[offset:offset + size], "big"), offset + size


def _cbor_decode_at(
    data: bytes, offset: int, *, depth: int = 0,
) -> tuple[Any, int]:
    if depth > 32:
        raise WebAuthnError("CBOR nesting too deep")
    if offset >= len(data):
        raise WebAuthnError("truncated CBOR value")
    initial = data[offset]
    offset += 1
    major = initial >> 5
    additional = initial & 0x1F
    if major in (0, 1):
        value, offset = _cbor_length(data, offset, additional)
        return (value if major == 0 else -1 - value), offset
    if major in (2, 3):
        length, offset = _cbor_length(data, offset, additional)
        if offset + length > len(data):
            raise WebAuthnError("truncated CBOR string")
        raw = data[offset:offset + length]
        offset += length
        if major == 2:
            return raw, offset
        try:
            return raw.decode("utf-8"), offset
        except UnicodeDecodeError as exc:
            raise WebAuthnError("invalid UTF-8 in CBOR text") from exc
    if major == 4:
        length, offset = _cbor_length(data, offset, additional)
        items = []
        for _ in range(length):
            item, offset = _cbor_decode_at(data, offset, depth=depth + 1)
            items.append(item)
        return items, offset
    if major == 5:
        length, offset = _cbor_length(data, offset, additional)
        result: dict[Any, Any] = {}
        for _ in range(length):
            key, offset = _cbor_decode_at(data, offset, depth=depth + 1)
            value, offset = _cbor_decode_at(data, offset, depth=depth + 1)
            if not isinstance(key, (int, str, bytes)):
                raise WebAuthnError("unsupported CBOR map key type")
            if key in result:
                raise WebAuthnError("duplicate CBOR map key")
            result[key] = value
        return result, offset
    if major == 6:
        _, offset = _cbor_length(data, offset, additional)
        value, offset = _cbor_decode_at(data, offset, depth=depth + 1)
        return value, offset
    if major == 7:
        if additional == 20:
            return False, offset
        if additional == 21:
            return True, offset
        if additional in (22, 23):
            return None, offset
        if additional in (25, 26, 27):
            size = {25: 2, 26: 4, 27: 8}[additional]
            if offset + size > len(data):
                raise WebAuthnError("truncated CBOR float")
            raw = data[offset:offset + size]
            import struct  # noqa: PLC0415 - only needed for floats

            if size == 2:
                return struct.unpack(">e", raw)[0], offset + size
            if size == 4:
                return struct.unpack(">f", raw)[0], offset + size
            return struct.unpack(">d", raw)[0], offset + size
        raise WebAuthnError("unsupported CBOR simple value")
    raise WebAuthnError("invalid CBOR major type")


def cbor_decode(data: bytes) -> Any:
    """Decode one definite-length CBOR item, rejecting trailing bytes."""
    if not isinstance(data, (bytes, bytearray)):
        raise WebAuthnError("CBOR data must be bytes")
    value, offset = _cbor_decode_at(bytes(data), 0)
    if offset != len(data):
        raise WebAuthnError("trailing bytes after CBOR value")
    return value


def parse_client_data(
    credential: Mapping[str, Any], *, expected_type: str,
    expected_challenge: str, expected_origin: str,
) -> tuple[dict[str, Any], bytes]:
    """Decode and validate clientDataJSON for a browser credential response."""
    response = credential.get("response")
    if not isinstance(response, Mapping):
        raise WebAuthnError("credential response object is missing")
    encoded = response.get("clientDataJSON")
    if not isinstance(encoded, str):
        raise WebAuthnError("clientDataJSON is missing")
    raw = b64url_decode(encoded)
    try:
        client_data = json.loads(raw.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001 - malformed JSON
        raise WebAuthnError("clientDataJSON is not valid JSON") from exc
    if not isinstance(client_data, dict):
        raise WebAuthnError("clientDataJSON must be a JSON object")
    if client_data.get("type") != expected_type:
        raise WebAuthnError(
            f"clientData type mismatch: expected {expected_type}"
        )
    challenge = client_data.get("challenge")
    if not isinstance(challenge, str) or not hmac.compare_digest(
        challenge.encode("utf-8"), str(expected_challenge).encode("utf-8"),
    ):
        raise WebAuthnError("challenge mismatch")
    origin = client_data.get("origin")
    if not isinstance(origin, str) or origin != expected_origin:
        raise WebAuthnError("origin mismatch")
    if client_data.get("crossOrigin") is True:
        raise WebAuthnError("crossOrigin requests are not allowed")
    return client_data, raw


def client_data_challenge(credential: Mapping[str, Any]) -> str:
    """Extract the base64url challenge from a credential's clientDataJSON."""
    response = credential.get("response")
    if not isinstance(response, Mapping):
        raise WebAuthnError("credential response object is missing")
    encoded = response.get("clientDataJSON")
    if not isinstance(encoded, str):
        raise WebAuthnError("clientDataJSON is missing")
    try:
        client_data = json.loads(b64url_decode(encoded).decode("utf-8"))
    except WebAuthnError:
        raise
    except Exception as exc:  # noqa: BLE001 - malformed JSON
        raise WebAuthnError("clientDataJSON is not valid JSON") from exc
    if not isinstance(client_data, dict) or not isinstance(
        client_data.get("challenge"), str,
    ):
        raise WebAuthnError("clientDataJSON missing challenge")
    return str(client_data["challenge"])


def credential_id(credential: Mapping[str, Any]) -> str:
    """Validate basic credential envelope and return canonical credential id."""
    if not isinstance(credential, Mapping):
        raise WebAuthnError("credential must be an object")
    if credential.get("type") != "public-key":
        raise WebAuthnError("credential type must be public-key")
    cid = credential.get("id")
    raw_id = credential.get("rawId")
    if not isinstance(cid, str) or not isinstance(raw_id, str):
        raise WebAuthnError("credential id/rawId are required")
    try:
        raw = b64url_decode(raw_id)
    except WebAuthnError as exc:
        raise WebAuthnError("credential rawId is not valid base64url") from exc
    if b64url_encode(raw) != cid.rstrip("="):
        raise WebAuthnError("credential id and rawId do not match")
    return b64url_encode(raw)


def parse_auth_data(
    auth_data: bytes, *, rp_id: Optional[str] = None,
) -> dict[str, Any]:
    """Parse WebAuthn authenticatorData including optional attested data."""
    if not isinstance(auth_data, (bytes, bytearray)) or len(auth_data) < 37:
        raise WebAuthnError("authenticatorData is too short")
    raw = bytes(auth_data)
    rp_id_hash = raw[0:32]
    if rp_id is not None:
        expected = hashlib.sha256(rp_id.encode("utf-8")).digest()
        if not hmac.compare_digest(rp_id_hash, expected):
            raise WebAuthnError("rpIdHash mismatch")
    flags = raw[32]
    sign_count = int.from_bytes(raw[33:37], "big")
    result: dict[str, Any] = {
        "rp_id_hash": rp_id_hash,
        "flags": flags,
        "sign_count": sign_count,
        "up": bool(flags & 0x01),
        "uv": bool(flags & 0x04),
        "be": bool(flags & 0x08),
        "bs": bool(flags & 0x10),
        "at": bool(flags & 0x40),
        "ed": bool(flags & 0x80),
        "aaguid": None,
        "credential_id": None,
        "credential_public_key": None,
        "credential_public_key_bytes": None,
        "extensions": None,
    }
    offset = 37
    if result["at"]:
        if len(raw) < offset + 18:
            raise WebAuthnError("attestedCredentialData is truncated")
        result["aaguid"] = raw[offset:offset + 16].hex()
        offset += 16
        cred_len = int.from_bytes(raw[offset:offset + 2], "big")
        offset += 2
        if cred_len == 0 or offset + cred_len > len(raw):
            raise WebAuthnError("credentialId length is invalid")
        result["credential_id"] = raw[offset:offset + cred_len]
        offset += cred_len
        key_start = offset
        cose_key, offset = _cbor_decode_at(raw, offset)
        if not isinstance(cose_key, dict):
            raise WebAuthnError("credentialPublicKey is not a CBOR map")
        result["credential_public_key"] = cose_key
        result["credential_public_key_bytes"] = raw[key_start:offset]
    if result["ed"]:
        extensions, offset = _cbor_decode_at(raw, offset)
        if not isinstance(extensions, dict):
            raise WebAuthnError("authenticator extensions must be a CBOR map")
        result["extensions"] = extensions
    if offset != len(raw):
        raise WebAuthnError("unexpected trailing bytes in authenticatorData")
    return result


def cose_key_to_public_key(cose_key: Mapping[str, Any]) -> tuple[Any, int]:
    """Convert a COSE public key map to a cryptography key + COSE algorithm."""
    if not isinstance(cose_key, Mapping):
        raise WebAuthnError("COSE key must be a map")
    kty = cose_key.get(1)
    alg = cose_key.get(3)
    if not isinstance(kty, int) or not isinstance(alg, int):
        raise WebAuthnError("COSE key missing kty/alg")
    try:
        if kty == 2:
            curve_map = {
                -7: (1, ec.SECP256R1()),
                -35: (2, ec.SECP384R1()),
                -36: (3, ec.SECP521R1()),
            }
            if alg not in curve_map:
                raise WebAuthnError(f"unsupported EC COSE algorithm: {alg}")
            expected_crv, curve = curve_map[alg]
            if cose_key.get(-1) != expected_crv:
                raise WebAuthnError("COSE EC curve does not match algorithm")
            x = cose_key.get(-2)
            y = cose_key.get(-3)
            if not isinstance(x, bytes) or not isinstance(y, bytes):
                raise WebAuthnError("COSE EC2 x/y coordinates missing")
            numbers = ec.EllipticCurvePublicNumbers(
                int.from_bytes(x, "big"), int.from_bytes(y, "big"), curve,
            )
            return numbers.public_key(), alg
        if kty == 3:
            if alg not in (-257, -258, -259):
                raise WebAuthnError(f"unsupported RSA COSE algorithm: {alg}")
            n = cose_key.get(-1)
            e = cose_key.get(-2)
            if not isinstance(n, bytes) or not isinstance(e, bytes):
                raise WebAuthnError("COSE RSA modulus/exponent missing")
            numbers = rsa.RSAPublicNumbers(
                int.from_bytes(e, "big"), int.from_bytes(n, "big"),
            )
            return numbers.public_key(), alg
        if kty == 1:
            if alg != -8 or cose_key.get(-1) != 6:
                raise WebAuthnError("unsupported OKP COSE key")
            x = cose_key.get(-2)
            if not isinstance(x, bytes):
                raise WebAuthnError("COSE OKP x coordinate missing")
            return ed25519.Ed25519PublicKey.from_public_bytes(x), alg
    except WebAuthnError:
        raise
    except Exception as exc:  # noqa: BLE001 - invalid key material
        raise WebAuthnError("invalid COSE public key") from exc
    raise WebAuthnError(f"unsupported COSE key type: {kty}")


def _curve_hash(alg: int) -> hashes.HashAlgorithm:
    if alg in (-7, -257):
        return hashes.SHA256()
    if alg in (-35, -258):
        return hashes.SHA384()
    if alg in (-36, -259):
        return hashes.SHA512()
    raise WebAuthnError(f"unsupported signature algorithm: {alg}")


def _verify_signature(
    public_key: Any, alg: int, signature: bytes, signed: bytes,
) -> None:
    try:
        if alg in (-7, -35, -36):
            public_key.verify(
                signature, signed, ec.ECDSA(_curve_hash(alg)),
            )
        elif alg in (-257, -258, -259):
            public_key.verify(
                signature, signed,
                padding.PKCS1v15(), _curve_hash(alg),
            )
        elif alg == -8:
            public_key.verify(signature, signed)
        else:
            raise WebAuthnError(f"unsupported signature algorithm: {alg}")
    except WebAuthnError:
        raise
    except InvalidSignature as exc:
        raise WebAuthnError("signature verification failed") from exc
    except Exception as exc:  # noqa: BLE001 - malformed signature/key
        raise WebAuthnError("signature verification failed") from exc


def _verify_packed_attestation(
    att_stmt: Mapping[str, Any], auth_data: bytes, client_data_hash: bytes,
    *, cose_alg: int, credential_public_key: Any,
) -> tuple[bool, list[bytes]]:
    signed = auth_data + client_data_hash
    sig = att_stmt.get("sig")
    if not isinstance(sig, bytes):
        raise WebAuthnError("packed attestation missing sig")
    if "x5c" in att_stmt:
        chain = att_stmt.get("x5c")
        if (
            not isinstance(chain, list) or not chain
            or not all(isinstance(item, bytes) for item in chain)
        ):
            raise WebAuthnError("packed attestation x5c is invalid")
        try:
            cert = x509.load_der_x509_certificate(chain[0])
        except Exception as exc:  # noqa: BLE001 - malformed certificate
            raise WebAuthnError("packed attestation certificate invalid") from exc
        alg = att_stmt.get("alg")
        if not isinstance(alg, int):
            raise WebAuthnError("packed attestation alg is missing")
        _verify_signature(cert.public_key(), alg, sig, signed)
        return True, list(chain)
    alg = att_stmt.get("alg")
    if not isinstance(alg, int) or alg != cose_alg:
        raise WebAuthnError("packed self-attestation alg mismatch")
    _verify_signature(credential_public_key, cose_alg, sig, signed)
    return True, []


def _attestation_verify_options(
    attestation_policy: str,
    attestation_roots: Optional[Sequence[Any]],
    attestation_crls: Optional[Sequence[Any]],
    attestation_ocsp: Optional[Sequence[Any]],
    revocation_policy: str,
) -> tuple[str, str, list[Any], list[Any], list[Any], dict[str, Any]]:
    policy = str(attestation_policy or "none").strip().lower()
    if policy not in ("none", "if-present", "required"):
        raise WebAuthnError(f"invalid attestation policy: {attestation_policy!r}")
    revocation = str(revocation_policy or "off").strip().lower()
    if revocation not in ("off", "if-present", "required"):
        raise WebAuthnError(
            f"invalid attestation revocation policy: {revocation_policy!r}"
        )
    roots_input = list(attestation_roots or [])
    crls_input = list(attestation_crls or [])
    ocsp_input = list(attestation_ocsp or [])
    if revocation != "off":
        if policy == "none":
            raise WebAuthnError(
                "attestation revocation policy requires attestation_policy "
                "if-present or required"
            )
        if revocation == "required" and policy != "required":
            raise WebAuthnError(
                "attestation revocation policy required requires "
                "attestation_policy required"
            )
        if not roots_input:
            raise WebAuthnError(
                "attestation revocation checking requires attestation_roots"
            )
        if not crls_input and not ocsp_input:
            raise WebAuthnError(
                "attestation revocation checking requires CRLs or OCSP responses"
            )
    options = {
        "crls": crls_input,
        "ocsp_responses": ocsp_input,
        "revocation_policy": revocation,
    }
    return policy, revocation, roots_input, crls_input, ocsp_input, options


def extract_registration_aaguid(
    credential: Mapping[str, Any], *, rp_id: str,
) -> str:
    """Extract the attested credential AAGUID for pre-verification MDS lookup.

    Only parses ``attestationObject.authData``; full WebAuthn verification must
    still succeed before the credential is trusted or stored.
    """
    if not isinstance(credential, Mapping):
        raise WebAuthnError("credential must be an object")
    response = credential.get("response")
    if not isinstance(response, Mapping):
        raise WebAuthnError("credential response object is missing")
    att_encoded = response.get("attestationObject")
    if not isinstance(att_encoded, str):
        raise WebAuthnError("attestationObject is missing")
    attestation = cbor_decode(b64url_decode(att_encoded))
    if not isinstance(attestation, dict):
        raise WebAuthnError("attestationObject must decode to a CBOR map")
    auth_data = attestation.get("authData")
    if not isinstance(auth_data, (bytes, bytearray)):
        raise WebAuthnError("attestationObject missing authData")
    parsed = parse_auth_data(bytes(auth_data), rp_id=rp_id)
    if not parsed["at"] or parsed["aaguid"] is None:
        raise WebAuthnError("attested credential data missing")
    return str(parsed["aaguid"])


def verify_registration(
    credential: Mapping[str, Any], *, expected_challenge: str,
    expected_origin: str, rp_id: str, require_user_verification: bool = True,
    require_user_presence: bool = True,
    attestation_policy: str = "none",
    attestation_roots: Optional[Sequence[Any]] = None,
    allowed_formats: Optional[Sequence[str]] = None,
    allowed_aaguids: Optional[Sequence[str]] = None,
    attestation_crls: Optional[Sequence[Any]] = None,
    attestation_ocsp: Optional[Sequence[Any]] = None,
    revocation_policy: str = "off",
) -> dict[str, Any]:
    """Verify navigator.credentials.create() output and return credential data.

    ``attestation_policy`` is ``none``, ``if-present`` or ``required``;
    ``revocation_policy`` is ``off``, ``if-present`` or ``required`` and uses
    ``attestation_crls``/``attestation_ocsp`` with ``attestation_roots``.
    """
    policy, revocation, roots_input, _crls_input, _ocsp_input, chain_options = (
        _attestation_verify_options(
            attestation_policy, attestation_roots,
            attestation_crls, attestation_ocsp, revocation_policy,
        )
    )
    cid = credential_id(credential)
    client_data, client_data_raw = parse_client_data(
        credential, expected_type="webauthn.create",
        expected_challenge=expected_challenge, expected_origin=expected_origin,
    )
    response = credential["response"]
    if not isinstance(response, Mapping):
        raise WebAuthnError("credential response object is missing")
    att_encoded = response.get("attestationObject")
    if not isinstance(att_encoded, str):
        raise WebAuthnError("attestationObject is missing")
    attestation = cbor_decode(b64url_decode(att_encoded))
    if not isinstance(attestation, dict):
        raise WebAuthnError("attestationObject must decode to a CBOR map")
    fmt = attestation.get("fmt")
    auth_data = attestation.get("authData")
    att_stmt = attestation.get("attStmt")
    if not isinstance(fmt, str) or not isinstance(
        auth_data, (bytes, bytearray),
    ):
        raise WebAuthnError("attestationObject missing fmt/authData")
    if not isinstance(att_stmt, dict):
        raise WebAuthnError("attestationObject attStmt must be a map")
    parsed = parse_auth_data(auth_data, rp_id=rp_id)
    if not parsed["up"] and require_user_presence:
        raise WebAuthnError("user presence flag not set")
    if not parsed["uv"] and require_user_verification:
        raise WebAuthnError("user verification flag not set")
    if not parsed["at"] or parsed["credential_id"] is None:
        raise WebAuthnError("attested credential data missing")
    embedded_id = b64url_encode(parsed["credential_id"])
    if embedded_id != cid:
        raise WebAuthnError("credentialId in authData does not match rawId")
    format_set = {
        str(item).strip().lower() for item in (allowed_formats or [])
        if str(item).strip()
    }
    if format_set and fmt.strip().lower() not in format_set:
        raise WebAuthnError(f"attestation format not allowed: {fmt}")
    aaguid_set = {
        str(item).strip().lower().replace("-", "")
        for item in (allowed_aaguids or [])
        if str(item).strip()
    }
    if aaguid_set and str(parsed["aaguid"] or "").lower() not in aaguid_set:
        raise WebAuthnError("attestation AAGUID not allowed")
    cose_key = parsed["credential_public_key"]
    public_key, alg = cose_key_to_public_key(cose_key)
    client_data_hash = hashlib.sha256(client_data_raw).digest()
    attestation_verified = False
    chain_trusted = False
    revocation_checked = False
    if fmt == "none":
        if att_stmt:
            raise WebAuthnError("none attestation must have empty attStmt")
        if policy == "required":
            raise WebAuthnError(
                "trusted attestation required; none attestation has no chain"
            )
    elif fmt == "packed":
        attestation_verified, x5c_chain = _verify_packed_attestation(
            att_stmt, bytes(auth_data), client_data_hash,
            cose_alg=alg, credential_public_key=public_key,
        )
        if x5c_chain:
            if policy in ("if-present", "required"):
                verify_attestation_chain(
                    x5c_chain, roots_input, **chain_options,
                )
                chain_trusted = True
                revocation_checked = revocation != "off"
            elif roots_input:
                try:
                    verify_attestation_chain(
                        x5c_chain, roots_input, **chain_options,
                    )
                    chain_trusted = True
                    revocation_checked = revocation != "off"
                except WebAuthnError:
                    chain_trusted = False
        elif policy == "required":
            raise WebAuthnError(
                "trusted attestation required; packed self-attestation is not trusted"
            )
    else:
        raw_chain = att_stmt.get("x5c")
        x5c_chain = []
        if isinstance(raw_chain, list) and raw_chain:
            if not all(isinstance(item, bytes) for item in raw_chain):
                raise WebAuthnError("attestation x5c is invalid")
            x5c_chain = list(raw_chain)
        if policy == "required":
            raise WebAuthnError(
                "trusted attestation required; format "
                f"{fmt!r} is not supported for trust verification"
            )
        if policy == "if-present" and x5c_chain:
            verify_attestation_chain(
                x5c_chain, roots_input, **chain_options,
            )
            chain_trusted = True
            revocation_checked = revocation != "off"
    return {
        "credential_id": cid,
        "public_key": cose_key,
        "public_key_cbor": b64url_encode(
            parsed["credential_public_key_bytes"]
        ),
        "algorithm": alg,
        "sign_count": parsed["sign_count"],
        "aaguid": parsed["aaguid"],
        "user_verified": parsed["uv"],
        "backup_eligible": parsed["be"],
        "backup_state": parsed["bs"],
        "attestation_format": fmt,
        "attestation_verified": attestation_verified,
        "attestation_chain_trusted": chain_trusted,
        "attestation_policy": policy,
        "attestation_revocation_policy": revocation,
        "attestation_revocation_checked": revocation_checked,
        "client_data": client_data,
    }


def verify_authentication(
    credential: Mapping[str, Any], *, stored_public_key: Any,
    expected_challenge: str, expected_origin: str, rp_id: str,
    stored_sign_count: int = 0, require_user_verification: bool = True,
    require_user_presence: bool = True,
    expected_user_handle: Optional[str] = None,
    require_user_handle: bool = False,
) -> dict[str, Any]:
    """Verify navigator.credentials.get() output against a stored passkey."""
    cid = credential_id(credential)
    _, client_data_raw = parse_client_data(
        credential, expected_type="webauthn.get",
        expected_challenge=expected_challenge, expected_origin=expected_origin,
    )
    response = credential.get("response")
    if not isinstance(response, Mapping):
        raise WebAuthnError("credential response object is missing")
    auth_encoded = response.get("authenticatorData")
    sig_encoded = response.get("signature")
    if not isinstance(auth_encoded, str) or not isinstance(sig_encoded, str):
        raise WebAuthnError("authenticatorData/signature are missing")
    encoded_handle = response.get("userHandle")
    if require_user_handle and (
        not isinstance(encoded_handle, str) or not encoded_handle
    ):
        raise WebAuthnError(
            "userHandle is required for discoverable credentials"
        )
    if expected_user_handle is not None and encoded_handle is not None:
        if not isinstance(encoded_handle, str) or not encoded_handle:
            raise WebAuthnError("invalid userHandle")
        try:
            actual_handle = b64url_decode(encoded_handle)
            expected_handle = b64url_decode(expected_user_handle)
        except WebAuthnError as exc:
            raise WebAuthnError("invalid userHandle") from exc
        if not hmac.compare_digest(actual_handle, expected_handle):
            raise WebAuthnError("userHandle mismatch")
    auth_data = b64url_decode(auth_encoded)
    signature = b64url_decode(sig_encoded)
    parsed = parse_auth_data(auth_data, rp_id=rp_id)
    if parsed["at"]:
        raise WebAuthnError("assertion authData must not include attested data")
    if not parsed["up"] and require_user_presence:
        raise WebAuthnError("user presence flag not set")
    if not parsed["uv"] and require_user_verification:
        raise WebAuthnError("user verification flag not set")
    cose_key = stored_public_key
    if isinstance(cose_key, (str, bytes)):
        try:
            raw_key = (
                cose_key if isinstance(cose_key, bytes)
                else b64url_decode(cose_key)
            )
            cose_key = cbor_decode(raw_key)
        except WebAuthnError as exc:
            raise WebAuthnError("stored public key is invalid") from exc
    if not isinstance(cose_key, Mapping):
        raise WebAuthnError("stored public key is invalid")
    public_key, alg = cose_key_to_public_key(cose_key)
    client_data_hash = hashlib.sha256(client_data_raw).digest()
    _verify_signature(public_key, alg, signature, auth_data + client_data_hash)
    new_count = parsed["sign_count"]
    previous = max(0, int(stored_sign_count or 0))
    if new_count != 0 or previous != 0:
        if new_count <= previous:
            raise WebAuthnError("signature counter did not increase")
    return {
        "credential_id": cid,
        "sign_count": max(previous, new_count),
        "user_verified": parsed["uv"],
        "backup_eligible": parsed["be"],
        "backup_state": parsed["bs"],
    }


def match_credential_id(
    credential: Mapping[str, Any], stored_credential_id: str,
) -> bool:
    """Return True when a presented credential matches a stored id."""
    try:
        return hmac.compare_digest(
            credential_id(credential).encode("utf-8"),
            str(stored_credential_id).encode("utf-8"),
        )
    except WebAuthnError:
        return False
