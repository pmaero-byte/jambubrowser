# Evidence bundles — signed claims a third party can verify

An evidence bundle is a self-contained JSON document that says *"this is
what the engine observed, at this time, about this subject"* — signed with
Ed25519 so it cannot be altered afterwards, and verifiable by someone who
**does not run, install, or trust this codebase**.

```
scripts/verify_evidence_bundle.py bundle.json     # exit 0 = VALID, 1 = INVALID
```

The verifier imports the standard library plus `cryptography` (Ed25519) and
nothing else — no `backend.*`, no project code. That is the point.

## What a bundle contains

```json
{
  "version": 1,
  "kind": "audit_report | x402_receipts | dcm_settlement | browser_session",
  "created_at": 1760000000.0,
  "subject": { "audit_id": 1, "url": "https://example.com" },
  "payload": { "findings": [ ... ] },
  "payload_canonical": "<exact bytes that were hashed and signed>",
  "payload_hash": "<sha256 hex>",
  "statement_hash": "<sha256 hex of the signed statement>",
  "algorithm": "ed25519",
  "public_key": "<32-byte hex>",
  "signature": "<64-byte hex>"
}
```

Three properties make it checkable:

1. **Canonical bytes are embedded.** The producer serializes with MeshPay's
   JS-faithful `js_dumps` (pinned against Node.js output) and signs the
   *bytes*, so verifiers need no serializer of their own — they hash what
   was signed. The payload must also parse back to the embedded JSON value.
2. **Metadata is signed too.** The signature covers a signing statement —
   `version`, `kind`, `created_at`, `subject`, `payload_hash` — so a
   timestamp or subject cannot be swapped after signing.
3. **Browser-session bundles replay their receipt chain.** For
   `browser_session` bundles the standalone verifier (and `verify_bundle`)
   walks `payload.steps` from genesis: `seq` must start at 1, `prev_hash`
   links each step, each `step_hash` is recomputed from the canonical fields,
   and `count`, `chain_head` and `merkle_root` are recomputed and compared. A
   producer that signs a truncated, reordered or altered chain is rejected even
   though its Ed25519 signature is valid.
4. **Anchoring is optional and explicit.** A bundle's `payload_hash` can be
   written to Solana (memo program) or the labelled mock transport through
   the same anchor module MeshPay uses.

## What signing proves — and what it does not

- **Proves:** the payload has not changed since signing; it was signed by
  the holder of the public key whose fingerprint you see; the metadata is
  part of the same statement.
- **Does not prove:** that the audit's findings are correct, that the chain
  observation is true, or that the signer is honest. A signature makes a
  claim *accountable*, not *true* — verifiers must decide whether they
  trust the signer's fingerprint. That is the same trust model as any
  signed attestation.

## API

| Route | Purpose |
|---|---|
| `GET /evidence/key` | Signing identity: algorithm, public key, fingerprint |
| `POST /evidence/audit/{audit_id}` | Sign a saved audit's findings + envelope |
| `POST /evidence/x402-receipts?limit=N` | Sign the x402 receipt window + Merkle root |
| `POST /evidence/dcm-settlement?limit=N` | Sign an independent DCM chain-verification verdict |
| `GET /evidence/bundles?limit=N` | Bundle history + anchor status |
| `GET /evidence/bundles/{id}` | Full bundle, ready for the standalone verifier |
| `POST /evidence/verify` | Verify a posted bundle (convenience) |
| `POST /evidence/anchor` | Anchor a bundle's payload hash (`{"bundle_id": N}`) |

## Keys

- `JAMBU_EVIDENCE_KEY` — hex Ed25519 seed (environment-managed keys, CI).
- `JAMBU_EVIDENCE_KEY_PATH` — file path, default
  `~/.jambu/evidence_ed25519.key`, generated on first use with mode `0600`.

Publish the fingerprint (`GET /evidence/key`) so verifiers know which key to
expect. Rotating keys changes the identity: bundles stay verifiable with the
*old* public key, which is embedded in each bundle — keep old public keys
around if you rotate.

## Worked example (from the live verification run)

```bash
# 1. Produce a bundle for a saved audit
curl -s -X POST localhost:8001/evidence/audit/1 -o bundle.json

# 2. Verify it without the engine
python3 scripts/verify_evidence_bundle.py bundle.json
# kind: audit_report | version: 1
# signer fingerprint: 10ba682c8ad13513971e8b56881aab8bd702bb807796eca81932c735a94d6e6d
#   [PASS] fields / version / algorithm / payload_hash / payload_matches
#          / statement_hash / signature
# VALID

# 3. Tamper and watch it fail
python3 - <<'PY'
import json; b = json.load(open("bundle.json"))
b["payload"]["findings"].append({"severity": "critical", "title": "injected"})
json.dump(b, open("tampered.json", "w"))
PY
python3 scripts/verify_evidence_bundle.py tampered.json   # INVALID, exit 1

# 4. Anchor the x402 receipts bundle (mock by default, devnet via MeshPay env)
curl -s -X POST localhost:8001/evidence/x402-receipts -o rc.json
curl -s -X POST localhost:8001/evidence/anchor \
     -H 'Content-Type: application/json' \
     -d "{\"bundle_id\": $(jq .id rc.json)}" | jq .
# { "transport": "mock", "signature": "mock:…", "cluster": "mock", ... }
```

## Honest limitations

1. **Key custody is file-based** (0600 file or env var). Production should
   move it to the vault/KMS; revocation is not implemented.
2. **Browser-session evidence is exposed over REST and MCP**
   (`browser_session_evidence(session_id, include_payload=false, anchor=false)`,
   `GET /browser/sessions/{id}/receipts`, `GET/POST /evidence`,
   `POST /evidence/anchor`). The Agent Browser pane has a Receipts tab to
   inspect the chain, sign the bundle and anchor its payload hash. Signed
   bundles auto-archive the full receipt snapshot in
   `browser_receipt_archives`; archives can also be created on demand and
   exported as NDJSON, CEF or JSON via the archive/session export routes.
   Retention/rotation is env-driven (`JAMBU_RECEIPTS_ARCHIVE_RETENTION_DAYS`
   default 90, `JAMBU_RECEIPTS_ARCHIVE_MAX_ROWS` default 10000) and applied on
   archive creation or `POST /browser/receipts/archives/prune`. Archived
   snapshots can be pushed to a signed SIEM webhook
   (`JAMBU_RECEIPTS_WEBHOOK_URL` + `JAMBU_RECEIPTS_WEBHOOK_SECRET`/`_FILE`,
   HTTPS required unless `..._ALLOW_HTTP=1`) with HMAC-SHA256 signature over
   `"<timestamp>." + body` in `X-Jambu-Signature: sha256=…`; delivery status,
   attempts and last error persist on the archive row and retry via
   `POST /browser/receipts/archives/{id}/push`. Anchoring uses Solana memo when
   `JAMBU_MESHPAY_CLUSTER` + keypair are configured, otherwise an explicitly
   labelled offline mock record (no external chain transaction). Failed pushes
   enter a durable SQLite retry/dead-letter queue drained by leased sweep
   claims (`POST /browser/receipts/webhook/process` / per-job retry routes);
   every real delivery attempt is appended to
   `browser_receipt_webhook_attempts` and exposed via
   `GET /browser/receipts/webhook/attempts`, and the Agent Browser pane's
   Archive tab shows archives, queue stats, leases, jobs and attempts. With
   `JAMBU_RECEIPTS_WORM_BACKEND=dir` (`JAMBU_RECEIPTS_WORM_DIR`) archive
   snapshots and attempts are sealed as write-once 0444 JSON files
   (`archives/archive-<id>.json`, `attempts/attempt-<id>.json`); with
   `JAMBU_RECEIPTS_WORM_BACKEND=s3` (`JAMBU_RECEIPTS_WORM_S3_BUCKET` and
   Object Lock mode/retention/KMS SSE settings) the same records are written
   to an S3-compatible bucket with `ObjectLockMode`,
   `ObjectLockRetainUntilDate` and `ChecksumSHA256`, refusing conflicting
   overwrites. Both backends carry payload SHA-256 verification,
   `JAMBU_RECEIPTS_WORM_REQUIRED=1` fail-closed rollback, and SQLite
   retention deletion never removes WORM copies. There is no automatic cloud
   lifecycle configuration or external replicated queue/attempt database
   built in; the S3 path requires `boto3` and credentials and is covered by
   an env-gated live test (`tests/test_live_integrations.py`,
   `JAMBU_LIVE_S3_WORM_BUCKET`) in `.github/workflows/live-services.yml`
   which skips until a real Object-Lock bucket is supplied.
3. **`x402_receipts` bundles capture settled *and* failed settlements** — a
   verifier sees exactly what the engine recorded, including
   `error_skipped` rows for work that was authorized but not charged.
4. **The canonical serializer is ours.** It is pinned against Node.js on
   representative values, but any change to it is a bundle-breaking change —
   treat `js_dumps` as frozen for bundle format v1.
