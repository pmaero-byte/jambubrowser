# Browser sessions for agents — the loop, with rails

The category's bake-offs agree on the winning perception pattern:
**accessibility/DOM snapshot → typed element catalog with refs → deterministic
dispatch by ref** (not pixel clicking, not selector guessing). Jambubrowser
already had the pieces — Playwright sessions, DevTools telemetry, the
anti-framing proxy, privacy modes, PII detection — this module turns them
into a service an agent (or MCP client) can use safely.

## The loop

```
POST /browser/sessions            {allow_domains: ["example.com"], require_approval: true}
  → session_id, allowlist, approval policy

POST /browser/sessions/{id}/navigate   {url}          # allowlist-checked; returns generation
GET  /browser/sessions/{id}/snapshot                  # catalog: @e1… + scrubbed text + generation
GET  /browser/sessions/{id}/snapshot?compact=true     # token-budgeted projection (+ generation)
POST /browser/sessions/{id}/act        {action, ref, text?, value?, key?, approve?, approval_token?, timeout?, generation?}
POST /browser/sessions/{id}/approvals  {action, ref, ...}         # admin-key signed one-time token (or {kind:"step"|"webmcp", ...})
GET  /browser/sessions/{id}/approvals/pending      # last blocked action summary (action/target/page/digest)
POST /browser/sessions/{id}/approvals/pending      # admin-key token for that exact blocked action
GET  /browser/sessions/{id}/receipts                  # full chain from genesis + chain_valid + Merkle root
POST /browser/sessions/{id}/evidence                  # signed bundle (chain replayed by verifier; MCP browser_session_evidence)
GET  /browser/sessions/{id}/evidence                  # latest signed bundle + verification/anchor fields
POST /browser/sessions/{id}/evidence/anchor           # anchor payload_hash via MeshPay (Solana or labelled mock)
POST /browser/sessions/{id}/receipts/archive           # persist immutable snapshot in SQLite archive
GET  /browser/sessions/{id}/receipts/export?format=…   # live NDJSON/CEF/JSON SIEM export
GET  /browser/receipts/archives                        # list archived snapshots (metadata)
GET  /browser/receipts/archives/{id}                   # snapshot metadata + receipts
POST /browser/receipts/archives/prune                 # apply retention days + max-row rotation
POST /browser/receipts/archives/{id}/push?force=…     # push archive to signed SIEM webhook / retry
GET  /browser/receipts/archives/{id}/export?format=…   # export archived snapshot (NDJSON/CEF/JSON)
DELETE /browser/receipts/archives/{id}                 # delete one archive snapshot (+ its webhook jobs)
GET  /browser/receipts/webhook/status                  # webhook config state (no secrets), policy + queue/attempt stats
GET  /browser/receipts/webhook/jobs?status=&archive_id= # durable retry/dead-letter jobs + lease fields
GET  /browser/receipts/webhook/attempts?archive_id=&job_id=&status= # per-attempt delivery audit history
POST /browser/receipts/webhook/jobs/{id}/retry         # reset attempts + attempt delivery now
DELETE /browser/receipts/webhook/jobs/{id}             # delete one retry/dead-letter job
POST /browser/receipts/webhook/process?limit=20&worker_id= # deliver due jobs now with leased claims (worker also runs in engine)
GET  /browser/receipts/worm/status                     # WORM ledger enablement/integrity counts
GET  /browser/receipts/worm/records?record_type=&limit= # immutable WORM archive/attempt records + verification
POST /browser/receipts/worm/archives/{id}              # seal existing archive snapshot to WORM (idempotent)
GET  /browser/mandates/actor-auth/status               # actor-auth mode/secret readiness/header (no secret)
POST /browser/mandates/actor-tokens                    # mint signed actor token (admin key protected)
POST /browser/mandates/actor-keys                      # provision persistent per-user Ed25519 key (admin key; ed25519 mode)
GET/POST /browser/mandates                             # list / create capability-scoped team mandates (POST admin key)
GET  /browser/mandates/{id}                            # mandate + live status/remaining actions + members
POST /browser/mandates/{id}/revoke                     # revoke immediately (admin key or member role with revoke)
GET/POST /browser/mandates/{id}/members                # list / add-update member roles (POST admin key or manager role)
DELETE /browser/mandates/{id}/members/{email}          # remove member (admin key or manager role; last owner protected)
POST /browser/sessions/{id}/webmcp/call               # optional approval_token (kind=webmcp)
DELETE /browser/sessions/{id}
```

MCP tools mirror it: `browser_session_open`, `browser_session_navigate`,
`browser_session_snapshot`, `browser_session_act`, `browser_session_tabs`,
`browser_session_profile`, `browser_session_receipts`,
`browser_session_close`. `browser_session_open` also accepts
`allow_private=true` to admit loopback/private targets in `online` mode
(offline/local modes already do); without it, a localhost navigation in
online mode is refused as typed `egress_policy` (HTTP 403) rather than an
unhandled error, with the hint to check allowlist/`allow_private`/`network_mode`.

## Spending fewer tokens on perception

A full snapshot ships every interactive element as a dict plus the scrubbed
body text, on every read. On a real page that is the single largest line item
in an agent's context, and nothing in the pipeline budgets for it. The
snapshot endpoint (and `browser_session_snapshot`) therefore takes an opt-in
projection:

```
GET /browser/sessions/{id}/snapshot?compact=true&query=save&roles=button
```

| Param | Effect |
|---|---|
| `compact` | `columns`/`rows` instead of one dict per element, with default-valued cells dropped |
| `query` | Keep only elements matching these words (name/value/href/role/type); `match=any` gives a candidate set |
| `roles` | Comma-separated role/tag allowlist, e.g. `button,input` |
| `fields` | Columns to keep; `ref` is always included since the agent needs a handle |
| `text` | Return only the page-text lines matching this phrase, instead of 4000 characters |
| `max_tokens` | Halve the view until it fits the budget |
| `delta` | Report only what moved **since the previous snapshot** |

`delta` is the cheapest way to answer "did that click do anything?" after a
mutating step: it returns added/changed/removed rows keyed on element
*content*, not on refs (which renumber on every read and would otherwise
report the whole page as churn). On a first snapshot there is nothing to
compare against, so it degrades to a plain row listing rather than claiming
every element is new.

The projection never widens what the agent may see — it is applied to the
same scrubbed state, after the same allowlist and approval rails — and it
reports what it dropped (`truncated`, `omitted`, `hint`, `tokens_estimate`)
rather than trimming silently.

## Snapshot generations and ref versioning

Every fresh observation bumps a monotonic `generation` and reissues `@eN`
refs. The generation appears on full and compact/delta snapshots, on
`GET /browser/sessions/{id}`, and on `navigate`/`act`/`act_batch` results. Pass
the generation back with `browser_session_act` / `browser_session_act_batch`
(the HTTP `generation` field, or the MCP tool's `generation=` argument; `0`
omits it for legacy callers): if it no longer matches, the engine refuses with
`stale_ref` **before** approval, mandate budget or dispatch — even when a newer
snapshot reused the same `@e1` id for a different element. Omitting generation
keeps the live tag/name identity check and `unknown_ref` behaviour for older
clients. Navigation (direct or click-triggered), tab switching/opening/closing
and storage-state import invalidate the catalog and advance the generation, so
refs from before the transition fail fast until the agent snapshots again.

## Computed accessibility tree (ARIA roles/states/labels + structure)

A full snapshot includes the browser's computed accessibility tree via
Playwright `aria_snapshot_json()`:

- `ax`: `{source, tree, text, nodes, interactive, roles, truncated,
  text_truncated}` — nodes are `{role, name, text, states, children}`, bounded
  (300 nodes / 12k text chars) and PII-scrubbed.
- `ax_tree`: the compact indented text rendering (e.g.
  `- textbox "Email address" [placeholder=you@example.com, required]`,
  `- checkbox "Accept terms" [checked]`, `- button "Filters" [expanded]`).
- Compact projections omit `ax`/`ax_tree` to keep the token budget small.
- Dedicated endpoint: `GET /browser/sessions/{id}/accessibility`;
  `GET /browser/sessions/{id}/ax-tree` keeps the catalog tree and adds
  `computed`. The interactive catalog also recognises `<summary>`,
  `contenteditable` and ARIA widgets (`menuitem`, `option`, `slider`, `switch`,
  `radio`, `treeitem`, `gridcell`, `listbox`, `searchbox`, …) and exposes
  computed `states` on elements.
- `browser_task` embeds a bounded computed AX tree (80 lines / 2.6k chars) in
  its planner prompt; the MCP full snapshot render includes it too.

## Blind spots: closed shadow roots, canvas and PDF fallbacks

- **Closed shadow roots** are invisible to page JS. CDP `DOM.getDocument(
  pierce=True)` + `Accessibility.getFullAXTree` expose interactive nodes as
  `@cN` catalog refs (snapshot `elements` with `cdp: true`); click/type/select/
  press/check/hover/dblclick dispatch via CDP with live identity checks, the
  same risk/approval rails and receipts.
- **Canvas:** visible `<canvas>` elements are cataloged with refs (click by
  ref targets the centre). Snapshots carry a `fallbacks` entry
  `{kind:"canvas", ref, label, bbox, note}`. `POST /browser/sessions/{id}/
  fallback {key, vision?, prompt?}` (MCP `browser_session_fallback`) captures
  a PNG screenshot and optionally runs the configured vision model. The MCP
  tool's `native_image=true` returns a native `image/png` MCP content block
  plus a short caption (for multimodal clients); `include_image=true` keeps
  the legacy inline text data URL.
- **PDF:** navigating to a `.pdf` URL extracts text via pypdf through the
  guarded request context; snapshot `text` holds the extracted text,
  `pdf` holds page/parsing metadata and `fallbacks` has
  `{kind:"pdf", id:"pdf", no_text_layer?, vision_needed?}`. Scanned PDFs
  without a text layer are flagged for the vision/OCR fallback.
- `browser_task` prompt includes a bounded `Fallbacks / blind spots` section.

## The rails (what prompt injection cannot do)

| Rail | Behaviour |
|---|---|
| **Domain allowlist** | Sessions fail closed (non-empty list required). Navigations, redirects, *and link clicks* are checked; a disallowed landing page is reverted to `about:blank` and recorded as a violation. |
| **Engine-origin denylist** | The engine's own HTTP surface (`localhost`/`127.0.0.1`/`::1`/`0.0.0.0`/`host.docker.internal` on the configured port and 8001) is never reachable from a page, an `api` step or a navigation, even when `allow_private=true`. This closes the `/vault/credential/full` oracle. |
| **Single egress mode** | `offline` (default) allows loopback only; `local` adds RFC1918/ULA private addresses; `online` is explicit public internet. The mode is enforced in navigation, page requests, redirects, WebSockets and `api` steps. Metadata/link-local addresses are blocked in every mode. |
| **Request-level network policy** | Every page request is intercepted through Playwright routing: subresources, `fetch`/XHR, redirects, API steps, and WebSockets are checked against the same allowlist. Unsafe protocols, disallowed hosts, and private-IP DNS rebinding are aborted. The session info and flow report include a bounded policy report. |
| **Approval gates** | Sessions can require `approve=true` for input actions; a risk classifier (buy/pay/delete/send/transfer/subscribe/confirm…) **always** requires approval, even when the session doesn't — "Delete account" cannot be clicked by an injected instruction. Flow-runner interactions (`press`/`select`/`check`/`hover`) now route through the same acts/risk gates/receipts instead of calling the adapter directly. Signed approvals are the default (`JAMBU_BROWSER_APPROVAL_MODE=signed`, unknown values fail closed): model-supplied `approve=true` is ignored and an operator-issued one-time token bound to session, page URL and exact action/step is required; `JAMBU_BROWSER_APPROVAL_MODE=boolean` is the explicit trusted-local opt-out. Legacy `JAMBU_BROWSER_REQUIRE_SIGNED_APPROVALS=1` is still accepted; flow steps accept a step-bound `approval_token`. |
| **Operator policy** | `JAMBU_BROWSER_ALLOWED_DOMAINS` rejects session opens requesting domains outside the operator allowlist; `JAMBU_BROWSER_FORCE_APPROVAL` forces approval on every session; `JAMBU_BROWSER_FORCE_SCRUB_PII` forces scrub-on. The model cannot override these envs from session open. |
| **Human takeover** | While `human_takeover` is active, mutations (`act`, selector/upload, navigation, tab/storage/profile operations, WebMCP calls, flow mutations) are refused with `human_takeover`; observation stays available. Coordinate input in signed-approval mode also requires takeover or is refused. |
| **PII scrubbing** | Snapshot text, element names and hrefs, and the computed accessibility tree pass through the shared `PIIDetector` before an agent sees them (`scrub_pii: false` opts out). Password, OTP and payment-card values are always masked at the snapshot layer. |
| **Ref integrity** | Every snapshot clears stale `data-jambu-ref` attributes and bumps a monotonic `generation`; clients sending an older generation get `stale_ref` before approval/dispatch, and immediately before dispatch the session also compares the live tag/name with the catalog and returns `stale_ref` if the element moved or changed. |
| **Receipts** | Every flow step and direct action appends a receipt with `outcome: ok/blocked/failed/reverted`, hash-chained from genesis (`seq` 1, `prev_hash` null) with no truncation; per-step failure receipts are written even when the adapter raises. `GET /receipts` reports `chain_valid`, `verified_from_genesis`, `chain_genesis`, `chain_head` and `merkle_root`; signed evidence bundles are verified from genesis by the standalone verifier. |
| **Resource bounds** | Max sessions, 15-minute TTL, max steps (flow list cap) and elements per snapshot. |

Refusals are explicit HTTP 403s with machine-readable reasons:
`blocked_domain`, `approval_required`, `approval_invalid`, `approval_expired`,
`approval_replayed`, `approval_mismatch`, `unsafe_url`, `unknown_ref`,
`human_takeover`, `session_limit` (429), `not_found` (404),
`approval_unavailable` (503).

The Agent Browser pane renders a per-action **Approval required** card for
these refusals: it shows the raw action/target/page and digest, collects the
operator admin key (`X-Admin-Api-Key`, kept in memory only), requests a
one-time token from `POST /approvals/pending`, and retries the exact
`act-by-ref` action (type+Enter is one action and one token).

For inbound webhook push, set `JAMBU_RECEIPTS_WEBHOOK_URL` (HTTPS required unless
`JAMBU_RECEIPTS_WEBHOOK_ALLOW_HTTP=1` for a local receiver) plus
`JAMBU_RECEIPTS_WEBHOOK_SECRET` (or `_FILE`), with optional
`JAMBU_RECEIPTS_WEBHOOK_TIMEOUT` (default 10 s, range 0.5–30):
- New/extant archive snapshots auto-push on archive creation when configured;
  retry via `POST /browser/receipts/archives/{id}/push` (`force=true` resends
  even after delivered).
- Every delivery POSTs a canonical `jambu.receipts.webhook.v1` JSON envelope
  (`archive` metadata + `events` list) with headers `X-Jambu-Event:
  browser.receipts.archived`, `X-Jambu-Archive-Id`, `X-Jambu-Timestamp`, and
  `X-Jambu-Signature: sha256=<hex HMAC-SHA256(secret, "<timestamp>." + body)>`.
- Delivery status/attempts/last error/signature/delivered_at persist on the
  archive row; failures never silently pretend delivery.
- Retention/rotation: archive creation applies `JAMBU_RECEIPTS_ARCHIVE_RETENTION_DAYS`
  (default 90, 0 disables age expiry) and `JAMBU_RECEIPTS_ARCHIVE_MAX_ROWS`
  (default 10000, 0 disables count rotation); `POST /browser/receipts/archives/prune`
  returns the removed-row counts and deletes orphaned/expired webhook jobs.
- Durable retry queue / DLQ: failed pushes create/update one job per archive
  in `browser_receipt_webhook_jobs` (`retrying` with exponential backoff, or
  `dead_letter` after `JAMBU_RECEIPTS_WEBHOOK_MAX_ATTEMPTS` default 6; backoff
  `JAMBU_RECEIPTS_WEBHOOK_RETRY_BASE_SECONDS` default 30 × 2^(attempt-1) capped
  at `JAMBU_RECEIPTS_WEBHOOK_RETRY_MAX_SECONDS` default 3600). Successful manual
  or worker delivery marks the job `delivered`; operator retry via
  `POST /browser/receipts/webhook/jobs/{id}/retry` resets attempts and retries
  immediately. The engine lifespan starts a sweep worker
  (`JAMBU_RECEIPTS_WEBHOOK_WORKER=0` disables, interval
  `JAMBU_RECEIPTS_WEBHOOK_RETRY_INTERVAL` default 30 s) that drains due jobs;
  `GET /browser/receipts/webhook/status` and `/webhook/jobs` expose config
  state (no secrets), queue counts and job errors.
- Per-attempt audit history: every real delivery attempt (manual push,
  per-job retry or worker sweep) appends a row in
  `browser_receipt_webhook_attempts` with archive/job ids, attempt number,
  status (`delivered`/`failed`), HTTP status, error, signature, duration,
  worker id and start/finish timestamps. `GET /browser/receipts/webhook/attempts`
  filters by `archive_id`/`job_id`/`status` (limit 1..200) and returns
  `stats`; archive prune/delete removes orphaned/related attempts.
- Leased queue claims: each worker sweep atomically leases due rows with a
  `<worker>:<random>` token and `lease_expires_at`
  (`JAMBU_RECEIPTS_WEBHOOK_LEASE_SECONDS` default 120, clamp 1–3600; worker id
  from `JAMBU_RECEIPTS_WEBHOOK_WORKER_ID`). Unexpired leases are skipped by
  other workers; expired leases (crashed worker) can be reclaimed; completion
  clears the lease. Jobs expose `lease_owner`/`lease_expires_at` and stats
  include `leased`.
- WORM-compatible immutable ledger via `JAMBU_RECEIPTS_WORM_BACKEND=dir|s3`
  (auto-detected from env if unset):
  - `dir` (`JAMBU_RECEIPTS_WORM_DIR`): `archives/archive-<id>.json` /
    `attempts/attempt-<id>.json` via exclusive create (`O_CREAT|O_EXCL`) +
    mode 0444; existing files are never overwritten and conflicting content
    raises an error.
  - `s3` (`JAMBU_RECEIPTS_WORM_S3_BUCKET`, optional `_PREFIX` default
    `jambubrowser/receipts`, `_REGION`, `_ENDPOINT_URL`, `_ACCESS_KEY_ID` +
    `_SECRET_ACCESS_KEY`, `_USE_SSL`, `_KMS_KEY_ID`, `_SSE`,
    `_OBJECT_LOCK_MODE` default `GOVERNANCE`/`COMPLIANCE`,
    `_RETENTION_DAYS` default 365): writes objects with `ObjectLockMode`,
    `ObjectLockRetainUntilDate`, `ChecksumSHA256` and KMS SSE; checks existing
    object bytes before put (identical idempotent, different refused). Requires
    `boto3` (optional `kms` extra).
  Each record is a canonical `jambu.receipts.worm.v1` envelope with
  `payload_sha256`; the verifier recomputes hashes and reports invalid/writable
  files. SQLite retention/deletion never removes WORM records.
  `JAMBU_RECEIPTS_WORM_REQUIRED=1` makes archive/attempt row creation fail and
  roll back if the WORM write fails. `GET /browser/receipts/worm/status|records`
  and `POST /browser/receipts/worm/archives/{id}` (409 when unconfigured)
  expose/backfill the ledger; the Archive tab shows WORM backend/verified/count
  state and S3 bucket/mode/retention.

The pane also has a **Receipts** tab (`SessionReceiptsPanel.tsx`): it shows
the full chain status/genesis/head/Merkle root and recent steps, signs an
Ed25519 evidence bundle (`POST /evidence`), anchors the payload hash
(`POST /evidence/anchor`), archives an immutable snapshot
(`POST /receipts/archive`), pushes that archive to the signed SIEM webhook
(`POST /browser/receipts/archives/{id}/push`) and offers NDJSON/CEF/JSON SIEM
export links. A global **Archive** tab (`ReceiptsArchivePanel.tsx`) lists
every archived snapshot across sessions, exposes per-archive export links,
prune/process-due controls, push/delete actions and the retry/dead-letter job
queue with per-job Retry. A **Mandates** tab (`MandatePanel.tsx`) lists/
creates/revokes team mandates and selects one for the next Agent Browser
session; sessions opened with `mandate_id` inherit `require_approval` when the
mandate requires it, and every mutating action (navigate/click/type/upload/
download/evaluate/api/webmcp, including flow steps and batches) checks and
atomically consumes the mandate budget. Refusal reasons:
`mandate_not_found`, `mandate_revoked`, `mandate_expired`,
`mandate_capability`, `mandate_origin`, `mandate_limit` (all recorded as
blocked receipts). Mandates also carry per-member RBAC in
`browser_mandate_members`: roles are `owner`, `manager`, `operator`, `viewer`
with permissions `view/use/manage/revoke` (`owner`/`manager` manage+revoke,
`operator` view+use, `viewer` view only). The creator is seeded as `owner`;
the last owner cannot be removed/demoted. Manage members via
`GET/POST /browser/mandates/{id}/members` and
`DELETE /browser/mandates/{id}/members/{email}` using `JAMBU_ADMIN_API_KEY`
break-glass or a member actor with `manage`; revoke accepts admin key or a
member with `revoke`. Actor authentication modes via
`JAMBU_MANDATE_ACTOR_AUTH`:
- `signed` (default): HMAC-SHA256 `v1.<base64url(payload)>.<hex-hmac>` tokens
  bind `sub` email, `aud=jambu-mandate-actor`, `iat`, `exp`; secret
  `JAMBU_MANDATE_ACTOR_SECRET`/`_FILE`; TTL `JAMBU_MANDATE_ACTOR_TTL` default
  900 s, max 86400; mint via admin-key-protected
  `POST /browser/mandates/actor-tokens`.
- `ed25519`: per-user EdDSA JWT tokens; key registry in
  `JAMBU_MANDATE_ACTOR_KEYS_FILE`/`_JSON` (`keys`: email, kid, hex public_key,
  optional hex private_key); tokens signed by the user's Ed25519 key and
  verified against that user's public key; mint endpoint signs with the
  user's private key (422 `mandate_actor_key_not_found` if unknown, 503 if no
  private key).
- `jwks`: IdP-issued JWT tokens verified against
  `JAMBU_MANDATE_ACTOR_JWKS_FILE`/`_JSON`/`_URL` (URL memory cache
  `JAMBU_MANDATE_ACTOR_JWKS_CACHE_SECONDS` default 300 plus optional shared
  persistent cache file `JAMBU_MANDATE_ACTOR_JWKS_CACHE_FILE`, 0600 atomic
  replace, reused across processes/restarts), issuer
  `JAMBU_MANDATE_ACTOR_JWKS_ISSUER`, audience `JAMBU_MANDATE_ACTOR_JWKS_AUDIENCE`
  (default `jambu-mandate-actor`), algorithms
  `JAMBU_MANDATE_ACTOR_JWKS_ALGORITHMS` (default `RS256,ES256,EdDSA`); local
  mint returns 503 (tokens come from the IdP).
- `asserted`: explicit trusted-local opt-out accepting plain `X-Jambu-Actor`.
Unknown modes fail closed to `signed`. Requests send the token as
`X-Jambu-Actor-Token` or `actor_token` (session open; MCP
`browser_session_open(actor_token=…)`); plain `X-Jambu-Actor`/`actor` is
ignored unless asserted. Resolved token expiry is stored on the session and
revalidated before every mutating action (`mandate_actor_token_expired`
blocked receipt); member roles are also re-checked every action. RBAC refusals
are `mandate_rbac_required` / `mandate_rbac_forbidden` (blocked receipts).
Legacy zero-member mandates are migrated closed on schema init: `created_by`
is seeded as `owner`. The Mandates tab shows active actor-auth mode, lets
operators set the actor email/token, mint tokens where supported, add/remove
members and choose roles.
Anchors on the default MeshPay mock transport are labelled "offline mock (no
external chain transaction)"; configuring `JAMBU_MESHPAY_CLUSTER` +
`JAMBU_MESHPAY_KEYPAIR` uses the Solana memo program and shows the explorer
link.

## Live verification (real Playwright, real example.com)

```
open: 200 | bs-03611f4fb1 | allowlist: ['example.com']
navigate example.com: 200
snapshot: 200 | elements: 1
   first link: @e1 | Learn more | href: https://iana.org/domains/example
navigate iana.org: 403 → blocked_domain
click external link: 403 → blocked_domain      ← refused *before* the click
receipts: 3 steps | outcomes: ['ok', 'ok', 'blocked']
session evidence → VALID (exit 0)              ← standalone verifier
close: 200
```

## Native agent entry point

The in-process agent does not have to drive the primitive loop itself. Its
`browser_task(url, goal, max_steps=8, local=False)` builtin opens a hardened
session, observes the live page, asks the configured LLM for one action at a
time, and returns a transcript plus `done`, `max_steps`, `needs_approval` or
`blocked`. Catalog actions are `click`, `type`, `select`, `press` (with or
without a ref), `check`, `uncheck`, `hover`, `dblclick`, `wheel`,
`set_range`, `navigate`, `upload`, `drag` and `done`; select takes `value`,
press takes `key` (default Enter), drag takes `to` and always stops at
`needs_approval` in `browser_task`, and upload also requires operator
approval. Risky elements stop at `approval_required`; the tool never self-approves. On
an approval refusal the session is kept open and the result includes
`session_id`, the operator-readable `pending_approval` descriptor (action,
target, page, digest) and resumable instructions; issuing a one-time token for
that pending action and calling `browser_task(..., resume_session_id=...,
approval_token=...)` replays the approved action and continues the loop. The
result is quarantined as untrusted data before synthesis, using the
`browser_task_result` schema (`backend/core/schemas.py`).

## Security-gap report

Every `browser_task` result includes a deterministic `security` block. For a
session, the report is available at:

```
GET /browser/sessions/{id}/gaps
GET /browser/sessions/{id}/snapshot?gaps=true
```

The report contains missing security headers, cookie-flag problems, unsafe
forms, mixed content, DOM anti-patterns, credential-like storage keys, and —
when the session is `offline`/`local` — a bounded same-origin probe list for
exposed development artifacts (`/.env`, `/.git/config`, Actuator, server-status,
OpenAPI docs, `package.json`). Findings carry evidence, severity and
remediation; probes never leave the tested origin and never submit a form.

`probe=true` forces active probes, `probe=false` forces passive-only. The
report is not a penetration test: it does not exploit a finding, guess
credentials, or guarantee security. The full policy is in
[`docs/EGRESS.md`](EGRESS.md).

## Tabs, storage_state and named encrypted profiles

- **Tabs/popups:** a session tracks its pages (`tab1`, `tab2`, …). Popups
  opened by `target=_blank` / `window.open` are adopted via
  `context.on("page")`; `new_tab` / `switch_tab` / `close_tab` are available
  through `POST /browser/sessions/{id}/act`, REST tab routes
  (`GET /tabs`, `POST /tabs/new|switch|close`), MCP `browser_session_act`
  (`tab`/`url`) and `browser_session_tabs`. Snapshots include `tabs`
  (`id/url/title/active/popup`). The last tab cannot be closed; switching
  clears stale refs.
- **storage_state in/out:** `GET/POST /browser/sessions/{id}/storage_state`
  exports/imports cookies + localStorage filtered to the session allowlist.
  Export is sensitive (cookie values are returned to the operator); receipts
  record counts only.
- **Named encrypted profiles:** save the current allowlisted state with
  `POST /browser/sessions/{id}/profile/save {name}` and apply one with
  `POST /browser/sessions/{id}/profile/load {name}` (MCP
  `browser_session_profile`). Open a session seeded from a profile by passing
  `profile` to `POST /browser/sessions` (or `browser_session_open`). Profiles
  are encrypted at rest with the vault key in `JAMBU_PROFILE_DIR` (default
  `~/.jambubrowser/profiles`), 0600 atomic files, strict slug names; list and
  delete via `GET/DELETE /browser/profiles`.

## What is not done yet

- **OAuth/SSO popup choreography and passkey/2FA flows.** Popups are adopted
  and switchable, and cookies/localStorage profiles persist auth, but
  multi-window OAuth choreography is not specifically modelled or benchmarked.
- **Cost metering.** Sessions are not x402-priced yet; the paywall covers
  audits and mesh inference.
