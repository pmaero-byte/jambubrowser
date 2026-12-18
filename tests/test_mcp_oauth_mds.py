"""FIDO Metadata Service (MDS3) verification, cache and OAuth policy tests."""
from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime, timezone

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

from tests.test_mcp_oauth_webauthn import SoftwareAuthenticator, _make_cert

AAGUID_HEX = "00112233445566778899aabbccddeeff"
AAGUID_UUID = "00112233-4455-6677-8899-aabbccddeeff"
OTHER_AAGUID_HEX = "ffeeddccbbaa99887766554433221100"
OTHER_AAGUID_UUID = "ffeeddcc-bbaa-9988-7766-554433221100"
FIXED_NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def oauth_env(monkeypatch, tmp_path):
    monkeypatch.setenv("JAMBU_MCP_TOKEN", "static-token")
    monkeypatch.setenv("JAMBU_MCP_PUBLIC_URL", "http://testserver")
    for key in (
        "JAMBU_OAUTH_DB", "JAMBU_OAUTH_CLIENTS",
        "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_POLICY",
        "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_ROOTS_FILE",
        "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_FORMATS",
        "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_AAGUIDS",
        "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_REVOCATION_POLICY",
        "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_CRLS_FILE",
        "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_OCSP_FILE",
        "JAMBU_OAUTH_WEBAUTHN_MDS_POLICY",
        "JAMBU_OAUTH_WEBAUTHN_MDS_URL",
        "JAMBU_OAUTH_WEBAUTHN_MDS_TOC_FILE",
        "JAMBU_OAUTH_WEBAUTHN_MDS_STATEMENTS_DIR",
        "JAMBU_OAUTH_WEBAUTHN_MDS_ROOTS_FILE",
        "JAMBU_OAUTH_WEBAUTHN_MDS_CACHE_FILE",
        "JAMBU_OAUTH_WEBAUTHN_MDS_TIMEOUT",
        "JAMBU_OAUTH_WEBAUTHN_MDS_ALLOWED_AAGUIDS",
        "JAMBU_OAUTH_WEBAUTHN_MDS_ALLOWED_ATTESTATION_TYPES",
        "JAMBU_OAUTH_KEY_PROVIDER", "JAMBU_OAUTH_KEY_PROVIDER_COMMAND",
    ):
        monkeypatch.delenv(key, raising=False)
    db = tmp_path / "mds.db"
    monkeypatch.setenv("JAMBU_OAUTH_DB", str(db))
    monkeypatch.setenv("JAMBU_OAUTH_CLIENTS", json.dumps({
        "local-agent": {
            "redirect_uris": ["http://localhost:8765/callback"],
            "scopes": ["mcp:read", "mcp:tools"],
            "client_name": "Local Agent",
        },
    }))
    from backend.core.key_provider import reset_key_provider_cache
    from backend.mcp_http import reset_session_manager

    reset_key_provider_cache()
    reset_session_manager()
    yield db
    reset_session_manager()
    reset_key_provider_cache()


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _mds_material():
    root_key, root_cert, _root_der, root_pem = _make_cert(
        "MDS Root CA", is_ca=True,
    )
    signer_key, _signer_cert, signer_der, _ = _make_cert(
        "MDS Signer", issuer_key=root_key, issuer_name=root_cert.subject,
    )
    auth_root_key, auth_root_cert, auth_root_der, auth_root_pem = _make_cert(
        "Auth Attestation Root CA", is_ca=True,
    )
    x5c = [base64.b64encode(signer_der).decode("ascii")]
    return {
        "root_pem": root_pem,
        "root_key": root_key,
        "root_cert": root_cert,
        "signer_key": signer_key,
        "x5c": x5c,
        "attestation_root_key": auth_root_key,
        "attestation_root_cert": auth_root_cert,
        "attestation_root_der": auth_root_der,
        "attestation_root_pem": auth_root_pem,
    }


def _sign_jwt(header: dict, payload: dict, key) -> str:
    head = _b64url(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    body = _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{head}.{body}".encode("ascii")
    signature = key.sign(signing_input, ec.ECDSA(hashes.SHA256()))
    return f"{head}.{body}.{_b64url(signature)}"


def _make_statement(
    material, *, aaguid: str = AAGUID_UUID,
    description: str = "Test Authenticator",
    attestation_types=(15879, 15880), signer_key=None,
    attestation_roots_der=None, attestation_root_certificates=None,
) -> str:
    if attestation_root_certificates is not None:
        roots_payload = list(attestation_root_certificates)
    else:
        roots = (
            [material["attestation_root_der"]]
            if attestation_roots_der is None else list(attestation_roots_der)
        )
        roots_payload = [
            base64.b64encode(raw).decode("ascii") for raw in roots
        ]
    payload = {
        "aaguid": aaguid,
        "description": description,
        "attestationTypes": list(attestation_types),
        "schemaVersion": 3,
        "protocolFamily": "fido2",
        "attestationRootCertificates": roots_payload,
        "attestationCertificateKeyIdentifiers": ["key-id"],
    }
    return _sign_jwt(
        {"alg": "ES256", "typ": "JWT", "x5c": material["x5c"]},
        payload, signer_key or material["signer_key"],
    )


def _make_toc(
    material, statement_jwt: str, *, no: int = 1,
    next_update: str = "2035-01-01",
    aaguid: str = AAGUID_UUID, entry_hash: str | None = None,
    url: str = "https://mds.example/statements/test.jwt",
    signer_key=None,
) -> str:
    statement_hash = entry_hash or _b64url(
        hashlib.sha256(statement_jwt.encode("utf-8")).digest()
    )
    payload = {
        "no": no,
        "nextUpdate": next_update,
        "entries": [{
            "aaguid": aaguid, "url": url, "hash": statement_hash,
        }],
    }
    return _sign_jwt(
        {"alg": "ES256", "typ": "JWT", "x5c": material["x5c"]},
        payload, signer_key or material["signer_key"],
    )


def _write_files(tmp_path, material, toc_jwt, statement_jwt):
    roots_file = tmp_path / "mds-roots.pem"
    roots_file.write_bytes(material["root_pem"])
    toc_file = tmp_path / "mds-toc.jwt"
    toc_file.write_text(toc_jwt, encoding="utf-8")
    statements_dir = tmp_path / "statements"
    statements_dir.mkdir()
    (statements_dir / f"{AAGUID_HEX}.jwt").write_text(
        statement_jwt, encoding="utf-8",
    )
    cache_file = tmp_path / "mds-cache.json"
    return roots_file, toc_file, statements_dir, cache_file


def _register_passkey(aaguid_hex: str = AAGUID_HEX):
    from backend.mcp_oauth_server import (
        begin_passkey_registration,
        finish_passkey_registration,
    )

    auth = SoftwareAuthenticator(aaguid=bytes.fromhex(aaguid_hex))
    begin = begin_passkey_registration("alice", rp_id="testserver")
    credential = auth.registration_credential(begin["challenge"], fmt="none")
    return finish_passkey_registration(
        "alice", credential, origin="http://testserver", rp_id="testserver",
    )


class TestMds3Client:
    def test_offline_lookup_cache_and_policy(self, tmp_path):
        from backend.core import fido_mds as mds

        material = _mds_material()
        statement_jwt = _make_statement(material)
        toc_jwt = _make_toc(material, statement_jwt)
        _roots, toc_file, statements_dir, cache_file = _write_files(
            tmp_path, material, toc_jwt, statement_jwt,
        )
        client = mds.Mds3Client(
            [material["root_pem"]],
            toc_file=str(toc_file),
            statements_dir=str(statements_dir),
            cache_path=str(cache_file),
            now=lambda: FIXED_NOW,
        )
        record = client.lookup(AAGUID_UUID)
        assert record == {
            "aaguid": AAGUID_HEX,
            "description": "Test Authenticator",
            "attestation_types": [15879, 15880],
            "protocol_family": "fido2",
            "schema_version": 3,
            "attestation_root_certificates": 1,
            "attestation_root_certificates_der": [
                material["attestation_root_der"],
            ],
            "attestation_certificate_key_identifiers": ["key-id"],
        }
        cache = json.loads(cache_file.read_text(encoding="utf-8"))
        assert cache["no"] == 1 and cache["toc_jwt"] == toc_jwt
        assert cache["statements"][AAGUID_HEX]["jwt"] == statement_jwt
        assert cache["statements"][AAGUID_HEX]["hash"] == _b64url(
            hashlib.sha256(statement_jwt.encode("utf-8")).digest()
        )

        # Statement and then TOC are served from cache when files vanish.
        (statements_dir / f"{AAGUID_HEX}.jwt").unlink()
        cached_statement_client = mds.Mds3Client(
            [material["root_pem"]],
            toc_file=str(toc_file),
            statements_dir=str(statements_dir),
            cache_path=str(cache_file),
            now=lambda: FIXED_NOW,
        )
        assert cached_statement_client.lookup(AAGUID_UUID)["description"] == (
            "Test Authenticator"
        )
        toc_file.unlink()
        cached_toc_client = mds.Mds3Client(
            [material["root_pem"]],
            toc_file=str(toc_file),
            statements_dir=str(statements_dir),
            cache_path=str(cache_file),
            now=lambda: FIXED_NOW,
        )
        assert cached_toc_client.lookup(AAGUID_UUID)["description"] == (
            "Test Authenticator"
        )
        assert client.lookup(OTHER_AAGUID_HEX) is None

        assert mds.enforce_mds_policy(
            AAGUID_HEX, policy="required", client=client,
            allowed_aaguids=[AAGUID_UUID.upper()],
            allowed_attestation_types=[15879],
        )["description"] == "Test Authenticator"
        with pytest.raises(mds.MdsError, match="AAGUID is not allowed"):
            mds.enforce_mds_policy(
                AAGUID_HEX, policy="required", client=client,
                allowed_aaguids=[OTHER_AAGUID_HEX],
            )
        with pytest.raises(mds.MdsError, match="attestation types are not allowed"):
            mds.enforce_mds_policy(
                AAGUID_HEX, policy="required", client=client,
                allowed_attestation_types=[15881],
            )
        with pytest.raises(mds.MdsError, match="metadata not found in MDS3"):
            mds.enforce_mds_policy(
                OTHER_AAGUID_HEX, policy="required", client=client,
            )
        with pytest.raises(mds.MdsError, match="metadata unavailable"):
            mds.enforce_mds_policy(
                OTHER_AAGUID_HEX, policy="if-present", client=client,
                allowed_attestation_types=[15879],
            )
        assert mds.enforce_mds_policy(
            OTHER_AAGUID_HEX, policy="if-present", client=client,
        ) is None
        assert mds.enforce_mds_policy(
            OTHER_AAGUID_HEX, policy="off", client=None,
        ) is None
        with pytest.raises(mds.MdsError, match="invalid MDS policy"):
            mds.enforce_mds_policy(
                AAGUID_HEX, policy="bogus", client=client,
            )
        assert mds.normalize_aaguid(AAGUID_UUID.upper()) == AAGUID_HEX
        with pytest.raises(mds.MdsError, match="invalid AAGUID"):
            mds.normalize_aaguid("not-an-aaguid")
        assert mds.parse_attestation_types("basic_full, 15881") == [
            15879, 15881,
        ]
        with pytest.raises(mds.MdsError, match="unknown MDS attestation type"):
            mds.parse_attestation_types("mystery")

    def test_online_fetch_cache_fallback(self, tmp_path, monkeypatch):
        from backend.core import fido_mds as mds

        material = _mds_material()
        statement_jwt = _make_statement(material)
        toc_jwt = _make_toc(material, statement_jwt)
        responses = {
            "https://mds.example/blob.jwt": toc_jwt.encode("utf-8"),
            "https://mds.example/statements/test.jwt": (
                statement_jwt.encode("utf-8")
            ),
        }
        requested = []

        def fake_get(url, timeout, max_bytes):
            requested.append((url, timeout, max_bytes))
            return responses[url]

        monkeypatch.setattr(mds, "_http_get", fake_get)
        cache_file = tmp_path / "online-cache.json"
        client = mds.Mds3Client(
            [material["root_pem"]], toc_url="https://mds.example/blob.jwt",
            cache_path=str(cache_file), timeout=3.0, now=lambda: FIXED_NOW,
        )
        assert client.lookup(AAGUID_UUID)["description"] == "Test Authenticator"
        assert [item[0] for item in requested] == [
            "https://mds.example/blob.jwt",
            "https://mds.example/statements/test.jwt",
        ]
        assert requested[0][1] == 3.0
        assert cache_file.exists()
        assert json.loads(cache_file.read_text(encoding="utf-8"))["no"] == 1

        def failing_get(url, timeout, max_bytes):
            requested.append((url, timeout, max_bytes))
            raise mds.MdsError("simulated offline")

        monkeypatch.setattr(mds, "_http_get", failing_get)
        offline_client = mds.Mds3Client(
            [material["root_pem"]], toc_url="https://mds.example/blob.jwt",
            cache_path=str(cache_file), timeout=3.0,
            now=lambda: FIXED_NOW,
        )
        assert offline_client.lookup(AAGUID_UUID)["description"] == (
            "Test Authenticator"
        )
        assert len(requested) == 3
        assert requested[-1][0] == "https://mds.example/blob.jwt"

    def test_verification_failures_rollback_and_cache_corruption(
        self, tmp_path, caplog,
    ):
        from backend.core import fido_mds as mds

        material = _mds_material()
        statement_jwt = _make_statement(material)
        toc_jwt = _make_toc(material, statement_jwt)
        _roots, toc_file, statements_dir, cache_file = _write_files(
            tmp_path, material, toc_jwt, statement_jwt,
        )
        other_material = _mds_material()

        def tamper_signature(jwt_text: str) -> str:
            head, body, signature = jwt_text.split(".")
            changed = ("A" if signature[0] != "A" else "B") + signature[1:]
            return f"{head}.{body}.{changed}"

        def make_client(**overrides):
            params = {
                "toc_file": str(toc_file),
                "statements_dir": str(statements_dir),
                "cache_path": str(cache_file),
                "now": lambda: FIXED_NOW,
            }
            params.update(overrides)
            return mds.Mds3Client(
                [material["root_pem"]], **params,
            )

        tampered_toc = tamper_signature(toc_jwt)
        toc_file.write_text(tampered_toc, encoding="utf-8")
        with pytest.raises(mds.MdsError, match="signature verification failed"):
            make_client().lookup(AAGUID_UUID)

        no_x5c = _sign_jwt(
            {"alg": "ES256", "typ": "JWT"},
            {"no": 1, "nextUpdate": "2035-01-01", "entries": []},
            material["signer_key"],
        )
        toc_file.write_text(no_x5c, encoding="utf-8")
        with pytest.raises(mds.MdsError, match="missing x5c"):
            make_client().lookup(AAGUID_UUID)

        none_alg = _sign_jwt(
            {"alg": "none", "typ": "JWT", "x5c": material["x5c"]},
            {"no": 1, "nextUpdate": "2035-01-01", "entries": []},
            material["signer_key"],
        )
        toc_file.write_text(none_alg, encoding="utf-8")
        with pytest.raises(mds.MdsError, match="alg is missing or disallowed"):
            make_client().lookup(AAGUID_UUID)

        toc_file.write_text(toc_jwt, encoding="utf-8")
        with pytest.raises(mds.MdsError, match="not trusted"):
            mds.Mds3Client(
                [other_material["root_pem"]], toc_file=str(toc_file),
                statements_dir=str(statements_dir),
                cache_path=str(cache_file), now=lambda: FIXED_NOW,
            ).lookup(AAGUID_UUID)

        expired_toc = _make_toc(
            material, statement_jwt, next_update="2020-01-01",
        )
        toc_file.write_text(expired_toc, encoding="utf-8")
        with pytest.raises(mds.MdsError, match="expired"):
            make_client().lookup(AAGUID_UUID)

        bad_hash_toc = _make_toc(
            material, statement_jwt, entry_hash="A" * 40,
        )
        toc_file.write_text(bad_hash_toc, encoding="utf-8")
        with pytest.raises(mds.MdsError, match="hash must be 32 bytes"):
            make_client().lookup(AAGUID_UUID)
        wrong_hash_toc = _make_toc(
            material, statement_jwt,
            entry_hash=_b64url(hashlib.sha256(b"other").digest()),
        )
        toc_file.write_text(wrong_hash_toc, encoding="utf-8")
        with pytest.raises(mds.MdsError, match="hash mismatch"):
            make_client().lookup(AAGUID_UUID)

        other_statement = _make_statement(
            material, aaguid=OTHER_AAGUID_UUID,
        )
        mismatch_toc = _make_toc(material, other_statement)
        toc_file.write_text(mismatch_toc, encoding="utf-8")
        (statements_dir / f"{AAGUID_HEX}.jwt").write_text(
            other_statement, encoding="utf-8",
        )
        with pytest.raises(mds.MdsError, match="AAGUID mismatch"):
            make_client().lookup(AAGUID_UUID)

        tampered_statement = tamper_signature(statement_jwt)
        bad_sig_toc = _make_toc(material, tampered_statement)
        toc_file.write_text(bad_sig_toc, encoding="utf-8")
        (statements_dir / f"{AAGUID_HEX}.jwt").write_text(
            tampered_statement, encoding="utf-8",
        )
        with pytest.raises(mds.MdsError, match="signature verification failed"):
            make_client().lookup(AAGUID_UUID)

        http_toc = _make_toc(
            material, statement_jwt,
            url="http://mds.example/statements/test.jwt",
        )
        toc_file.write_text(http_toc, encoding="utf-8")
        with pytest.raises(mds.MdsError, match="must use https"):
            make_client(statements_dir=None).lookup(AAGUID_UUID)
        with pytest.raises(mds.MdsError, match="must use https"):
            mds.Mds3Client(
                [material["root_pem"]], toc_url="http://mds.example/blob",
            )

        bad_root_statement = _make_statement(
            material, attestation_root_certificates=["not-base64!"],
        )
        bad_root_toc = _make_toc(material, bad_root_statement)
        toc_file.write_text(bad_root_toc, encoding="utf-8")
        (statements_dir / f"{AAGUID_HEX}.jwt").write_text(
            bad_root_statement, encoding="utf-8",
        )
        with pytest.raises(mds.MdsError, match="attestationRootCertificates"):
            make_client().lookup(AAGUID_UUID)
        invalid_der_statement = _make_statement(
            material,
            attestation_root_certificates=[
                base64.b64encode(b"not-a-certificate").decode("ascii"),
            ],
        )
        invalid_der_toc = _make_toc(material, invalid_der_statement)
        toc_file.write_text(invalid_der_toc, encoding="utf-8")
        (statements_dir / f"{AAGUID_HEX}.jwt").write_text(
            invalid_der_statement, encoding="utf-8",
        )
        with pytest.raises(mds.MdsError, match="invalid attestation root"):
            make_client().lookup(AAGUID_UUID)
        non_list_statement = _sign_jwt(
            {"alg": "ES256", "typ": "JWT", "x5c": material["x5c"]},
            {
                "aaguid": AAGUID_UUID, "description": "Bad roots",
                "attestationTypes": [15879],
                "attestationRootCertificates": "not-a-list",
            },
            material["signer_key"],
        )
        non_list_toc = _make_toc(material, non_list_statement)
        toc_file.write_text(non_list_toc, encoding="utf-8")
        (statements_dir / f"{AAGUID_HEX}.jwt").write_text(
            non_list_statement, encoding="utf-8",
        )
        with pytest.raises(mds.MdsError, match="must be a list"):
            make_client().lookup(AAGUID_UUID)

        # Restore a valid TOC for cache/rollback behavior.
        toc_file.write_text(toc_jwt, encoding="utf-8")
        (statements_dir / f"{AAGUID_HEX}.jwt").write_text(
            statement_jwt, encoding="utf-8",
        )
        cache_file.write_text("not valid json", encoding="utf-8")
        assert make_client().lookup(AAGUID_UUID)["description"] == (
            "Test Authenticator"
        )
        assert json.loads(cache_file.read_text(encoding="utf-8"))["no"] == 1

        newer_toc = _make_toc(material, statement_jwt, no=5)
        toc_file.write_text(newer_toc, encoding="utf-8")
        assert make_client().lookup(AAGUID_UUID)["description"] == (
            "Test Authenticator"
        )
        rollback_toc = _make_toc(material, statement_jwt, no=4)
        toc_file.write_text(rollback_toc, encoding="utf-8")
        with pytest.raises(mds.MdsError, match="rollback"):
            make_client().lookup(AAGUID_UUID)

        missing_toc = tmp_path / "missing-toc.jwt"
        missing_cache = tmp_path / "missing-cache.json"
        with pytest.raises(mds.MdsError, match="cannot read MDS3 TOC file"):
            mds.Mds3Client(
                [material["root_pem"]], toc_file=str(missing_toc),
                statements_dir=str(statements_dir),
                cache_path=str(missing_cache),
            ).lookup(AAGUID_UUID)
        toc_file.write_text(toc_jwt, encoding="utf-8")
        empty_statements = tmp_path / "empty-statements"
        empty_statements.mkdir()
        with pytest.raises(mds.MdsError, match="cannot read MDS3 metadata"):
            make_client(
                statements_dir=str(empty_statements),
                cache_path=str(missing_cache),
            ).lookup(AAGUID_UUID)


class TestMdsOAuthPolicy:
    def test_registration_mds_policy_allowlists_and_config_errors(
        self, tmp_path, monkeypatch, caplog,
    ):
        from backend.mcp_oauth_server import (
            auth_server_status,
            create_user,
            passkey_credential_count,
        )

        material = _mds_material()
        statement_jwt = _make_statement(material)
        toc_jwt = _make_toc(material, statement_jwt)
        roots_file, toc_file, statements_dir, cache_file = _write_files(
            tmp_path, material, toc_jwt, statement_jwt,
        )
        create_user("alice", "alice-password-1")
        assert auth_server_status()["webauthn_mds"] == {"policy": "off"}
        assert _register_passkey()["aaguid"] == AAGUID_HEX
        assert passkey_credential_count("alice") == 1

        monkeypatch.setenv("JAMBU_OAUTH_WEBAUTHN_MDS_POLICY", "required")
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_MDS_ROOTS_FILE", str(roots_file),
        )
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_MDS_TOC_FILE", str(toc_file),
        )
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_MDS_STATEMENTS_DIR",
            str(statements_dir),
        )
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_MDS_CACHE_FILE", str(cache_file),
        )
        monkeypatch.setenv("JAMBU_OAUTH_WEBAUTHN_MDS_TIMEOUT", "2.5")
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_MDS_ALLOWED_AAGUIDS",
            f"{AAGUID_UUID.upper()}",
        )
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_MDS_ALLOWED_ATTESTATION_TYPES",
            "basic_full",
        )
        status = auth_server_status()["webauthn_mds"]
        assert status == {
            "policy": "required",
            "roots_configured": 1,
            "toc_file_configured": True,
            "statements_dir_configured": True,
            "toc_url": None,
            "cache_file": str(cache_file),
            "timeout": 2.5,
            "allowed_aaguids": [AAGUID_HEX],
            "allowed_attestation_types": [15879],
        }
        result = _register_passkey()
        assert result["aaguid"] == AAGUID_HEX
        assert passkey_credential_count("alice") == 2
        cache = json.loads(cache_file.read_text(encoding="utf-8"))
        assert AAGUID_HEX in cache["statements"]

        with pytest.raises(ValueError, match="AAGUID is not allowed"):
            _register_passkey(OTHER_AAGUID_HEX)
        monkeypatch.delenv("JAMBU_OAUTH_WEBAUTHN_MDS_ALLOWED_AAGUIDS")
        with pytest.raises(ValueError, match="metadata not found in MDS3"):
            _register_passkey(OTHER_AAGUID_HEX)
        assert passkey_credential_count("alice") == 2

        monkeypatch.setenv("JAMBU_OAUTH_WEBAUTHN_MDS_POLICY", "if-present")
        monkeypatch.delenv(
            "JAMBU_OAUTH_WEBAUTHN_MDS_ALLOWED_ATTESTATION_TYPES",
        )
        assert _register_passkey(OTHER_AAGUID_HEX)["aaguid"] == (
            OTHER_AAGUID_HEX
        )
        assert passkey_credential_count("alice") == 3
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_MDS_ALLOWED_ATTESTATION_TYPES",
            "basic_full",
        )
        with pytest.raises(ValueError, match="metadata unavailable"):
            _register_passkey(OTHER_AAGUID_HEX)
        assert passkey_credential_count("alice") == 3

        monkeypatch.setenv("JAMBU_OAUTH_WEBAUTHN_MDS_POLICY", "required")
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_MDS_ALLOWED_ATTESTATION_TYPES",
            "attca",
        )
        with pytest.raises(ValueError, match="attestation types are not allowed"):
            _register_passkey(AAGUID_HEX)
        monkeypatch.delenv(
            "JAMBU_OAUTH_WEBAUTHN_MDS_ALLOWED_ATTESTATION_TYPES",
        )
        assert passkey_credential_count("alice") == 3

        monkeypatch.setenv("JAMBU_OAUTH_WEBAUTHN_MDS_POLICY", "bogus")
        assert "error" in auth_server_status()["webauthn_mds"]
        with pytest.raises(ValueError, match="must be off"):
            _register_passkey()
        monkeypatch.setenv("JAMBU_OAUTH_WEBAUTHN_MDS_POLICY", "required")
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_MDS_ALLOWED_AAGUIDS", "bad-aaguid",
        )
        assert "error" in auth_server_status()["webauthn_mds"]
        with pytest.raises(ValueError, match="ALLOWED_AAGUIDS"):
            _register_passkey()
        monkeypatch.delenv("JAMBU_OAUTH_WEBAUTHN_MDS_ALLOWED_AAGUIDS")
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_MDS_ALLOWED_ATTESTATION_TYPES", "mystery",
        )
        assert "error" in auth_server_status()["webauthn_mds"]
        with pytest.raises(ValueError, match="ALLOWED_ATTESTATION_TYPES"):
            _register_passkey()
        monkeypatch.delenv(
            "JAMBU_OAUTH_WEBAUTHN_MDS_ALLOWED_ATTESTATION_TYPES",
        )

        monkeypatch.delenv("JAMBU_OAUTH_WEBAUTHN_MDS_ROOTS_FILE")
        assert "error" in auth_server_status()["webauthn_mds"]
        with pytest.raises(ValueError, match="ROOTS_FILE"):
            _register_passkey()
        assert passkey_credential_count("alice") == 3

    def test_registration_attestation_trust_uses_mds_metadata_roots(
        self, tmp_path, monkeypatch,
    ):
        from backend.mcp_oauth_server import (
            auth_server_status,
            begin_passkey_registration,
            create_user,
            finish_passkey_registration,
            passkey_credential_count,
        )

        material = _mds_material()
        statement_jwt = _make_statement(material)
        toc_jwt = _make_toc(material, statement_jwt)
        roots_file, toc_file, statements_dir, cache_file = _write_files(
            tmp_path, material, toc_jwt, statement_jwt,
        )
        create_user("alice", "alice-password-1")
        monkeypatch.setenv("JAMBU_OAUTH_WEBAUTHN_MDS_POLICY", "required")
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_MDS_ROOTS_FILE", str(roots_file),
        )
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_MDS_TOC_FILE", str(toc_file),
        )
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_MDS_STATEMENTS_DIR",
            str(statements_dir),
        )
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_MDS_CACHE_FILE", str(cache_file),
        )
        monkeypatch.setenv(
            "JAMBU_OAUTH_WEBAUTHN_ATTESTATION_POLICY", "required",
        )
        status = auth_server_status()
        assert "error" not in status["webauthn_attestation"]
        assert status["webauthn_attestation"]["roots_configured"] == 0

        leaf_key, _leaf_cert, leaf_der, _ = _make_cert(
            "Auth Leaf", issuer_key=material["attestation_root_key"],
            issuer_name=material["attestation_root_cert"].subject,
        )
        auth = SoftwareAuthenticator(aaguid=bytes.fromhex(AAGUID_HEX))
        begin = begin_passkey_registration("alice", rp_id="testserver")
        credential = auth.registration_credential(
            begin["challenge"], fmt="packed", x5c_chain=[leaf_der],
            attestation_key=leaf_key,
        )
        result = finish_passkey_registration(
            "alice", credential, origin="http://testserver",
            rp_id="testserver",
        )
        assert result["attestation_format"] == "packed"
        assert result["attestation_chain_trusted"] is True
        assert result["attestation_policy"] == "required"
        assert result["aaguid"] == AAGUID_HEX
        assert passkey_credential_count("alice") == 1

        other_root_key, other_root_cert, _, _ = _make_cert(
            "Other Auth Root CA", is_ca=True,
        )
        bad_leaf_key, _, bad_leaf_der, _ = _make_cert(
            "Bad Auth Leaf", issuer_key=other_root_key,
            issuer_name=other_root_cert.subject,
        )
        bad_auth = SoftwareAuthenticator(aaguid=bytes.fromhex(AAGUID_HEX))
        begin_bad = begin_passkey_registration("alice", rp_id="testserver")
        bad_credential = bad_auth.registration_credential(
            begin_bad["challenge"], fmt="packed",
            x5c_chain=[bad_leaf_der], attestation_key=bad_leaf_key,
        )
        with pytest.raises(ValueError, match="not trusted"):
            finish_passkey_registration(
                "alice", bad_credential, origin="http://testserver",
                rp_id="testserver",
            )
        assert passkey_credential_count("alice") == 1

        no_roots_statement = _make_statement(
            material, attestation_roots_der=[],
        )
        no_roots_toc = _make_toc(material, no_roots_statement, no=2)
        toc_file.write_text(no_roots_toc, encoding="utf-8")
        (statements_dir / f"{AAGUID_HEX}.jwt").write_text(
            no_roots_statement, encoding="utf-8",
        )
        no_roots_auth = SoftwareAuthenticator(
            aaguid=bytes.fromhex(AAGUID_HEX),
        )
        begin_nr = begin_passkey_registration("alice", rp_id="testserver")
        nr_credential = no_roots_auth.registration_credential(
            begin_nr["challenge"], fmt="packed", x5c_chain=[leaf_der],
            attestation_key=leaf_key,
        )
        with pytest.raises(ValueError, match="no trusted attestation roots"):
            finish_passkey_registration(
                "alice", nr_credential, origin="http://testserver",
                rp_id="testserver",
            )
        assert passkey_credential_count("alice") == 1
