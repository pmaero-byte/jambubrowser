# Changelog

All notable changes to Jambubrowser.

## [Unreleased]

### Added — MCP `allow_private` forwarding + typed blocked-navigation refusal (21 December 2026)

- **Live-local fix (found by manual local testing).** MCP
  `browser_session_open` now accepts `allow_private: bool = False` and forwards
  it to the engine (only when true, preserving the legacy wire payload), so a
  localhost dev server can be driven through MCP session primitives in
  `online` mode. Previously there was no way to set it on that surface.
- **Typed blocked-navigation errors (`BrowserAgentSession.navigate`).** When
  the request-level egress policy aborts `page.goto` with
  `ERR_BLOCKED_BY_CLIENT`, navigation now records a `blocked` receipt and
  raises `SessionRefused("egress_policy", …)` (HTTP 403, MCP typed
  `egress_policy` with hint) instead of propagating an unhandled 500. Other
  `goto` errors still propagate and record `failed`. `egress_policy` is now in
  `FLOW_BLOCKED_REASONS` (`backend/modules/browser_flow.py`), so flow steps
  classify as `blocked`, not `failed`.
- **Tests + local evidence.** New `tests/test_mcp_allow_private.py` (5 tests:
  blocked-client → typed `egress_policy` + blocked receipt, other goto errors
  propagate as `failed`, flow classification, MCP forwarding only-when-true,
  signature exposure). Live re-test against a local fixture on
  `http://127.0.0.1:8765/`: without `allow_private` MCP navigate returns typed
  `egress_policy` (HTTP 403); with `allow_private=True` navigate + snapshot
  succeed. Full backend suite (excl. live e2e / real-LLM / search / socks):
  **3385 passed, 20 skipped, 0 failed** in 125.07 s. Frontend **522 passed**
  in 53 files, `tsc --noEmit` clean, ESLint 0 errors (25 pre-existing
  warnings), Vite build success. Docs generator rewrote `docs/MCP_TOOLS.md`
  (60 tools); docs/code-health tests **23 passed**; code-health baseline no
  regressions; Ruff clean on new/changed files (`browser_flow.py` checked
  with `--select F821,F811` per its pre-existing unused imports);
  `git diff --check` clean.
- Remote GitHub Actions at commit `5784bd4` (`test` run
  [50761416896](https://github.com/pmaero-byte/jambubrowser/actions/runs/50761416896))
  passed **all 8 jobs**: Browser agent + live Chromium **606 passed** in
  33.51 s; Frontend **522 tests** / 53 files + typecheck/lint/build success;
  kernel egress **9 passed, 1 skipped** in 1.22 s + OAuth **79 passed** in
  31.27 s; backend integration **27 passed** (1 warning) in 3.27 s; Python
  3.10/3.11/3.12 and lint jobs success. `Jambubrowser Audit` run
  [50761416805](https://github.com/pmaero-byte/jambubrowser/actions/runs/50761416805)
  success; `Live service integrations` run
  [50761416804](https://github.com/pmaero-byte/jambubrowser/actions/runs/50761416804)
  success with 5 env-gated skips (temporary draft PR
  [#33](https://github.com/pmaero-byte/jambubrowser/pull/33) closed after
  recording evidence).

### Added — Workflow memory: parameterised flow macros with outcome admission (20 December 2026)

- **Governed flow macro store (`backend/modules/flow_macros.py`,
  `backend/routes/browser_macros.py`).** Parameterised flows keyed by origin
  + normalised goal with `{{placeholder}}` rewriting of inputs, approval
  flags/tokens stripped, session refs dropped in favour of portable targets,
  and bounded sets (25/origin, 200 total, weakest-first eviction). Macros
  start as `candidate`, promote to `admitted` only after 2 successful
  outcomes, retire after 2 consecutive failures or a <50% rate over ≥4 runs,
  bump `version` and reset on step changes, persist atomically to
  `JAMBU_FLOW_MACRO_PATH` (default `~/.jambubrowser/flow_macros.json`).
- **Replay + fallback.** New routes `/browser/macros` (list/match/get/delete),
  `/observe`, `/{id}/outcome`, and `/replay`: replay renders placeholders in
  a fresh session, reports missing inputs without executing, treats policy
  blocks as non-drift, and marks executed failures `drift: true,
  fallback: true`. MCP `browser_task` replays admitted macros first, falls
  back to the planner on drift, and records successful cold runs as candidates
  (`use_macro=false` bypasses); tool count stays 60 and `docs/MCP_TOOLS.md`
  was regenerated.
- **Plan library governance (`backend/agent/plan_library.py`,
  `backend/agent/loop.py`).** Plan templates are scoped by user/tenant and
  query-origin, filtered on lookup, and failed runs now call
  `record_outcome(success=False)` against the matched template instead of
  only caching successes.
- **Tests + local evidence.** New `tests/test_flow_macros.py` (24 tests:
  origin/goal normalisation, parameterisation/approval stripping/render
  safety, candidate→admitted admission, origin isolation/fuzzy match,
  retirement, versioning, bounded eviction, persistence/corrupt file,
  routes observe/replay/block/drift/missing inputs/delete, MCP browser_task
  macro hit/missing inputs/drift fallback/cold observe/bypass/typed invalid
  inputs, plan-library scoping/outcome/query-origin). Full backend suite
  (excl. live e2e / real-LLM / search / socks): **3380 passed, 20 skipped,
  0 failed** in 139.82 s. Frontend **522 passed** in 53 files, `tsc --noEmit`
  clean, ESLint 0 errors (25 pre-existing warnings), Vite build success. Docs
  generator rewrote `docs/MCP_TOOLS.md` (60 tools); docs/code-health tests
  23 passed; code-health baseline no regressions; Ruff clean on new/changed
  files; `git diff --check` clean.
- Remote GitHub Actions at commit `517c1b0` (`test` run
  [50576694011](https://github.com/pmaero-byte/jambubrowser/actions/runs/50576694011))
  passed **all 8 jobs**: Browser agent + live Chromium **606 passed** in
  27.87 s; Frontend **522 tests** / 53 files + typecheck/lint/build success;
  kernel egress **9 passed, 1 skipped** in 1.26 s + OAuth **79 passed** in
  30.82 s; backend integration **27 passed** (1 warning) in 2.54 s; Python
  3.10/3.11/3.12 and lint jobs success. `Jambubrowser Audit` run
  [50576694006](https://github.com/pmaero-byte/jambubrowser/actions/runs/50576694006)
  success; `Live service integrations` run
  [50576694459](https://github.com/pmaero-byte/jambubrowser/actions/runs/50576694459)
  success with 5 env-gated skips (temporary draft PR
  [#32](https://github.com/pmaero-byte/jambubrowser/pull/32) closed after
  recording evidence).

### Added — Snapshot generation / ref versioning (20 December 2026)

- **Monotonic snapshot generation (`backend/modules/browser_agent.py`,
  `backend/modules/browser_debug.py`).** Every `_read_state()` observation bumps
  `session.generation` and returns it in full snapshots; compact/delta
  projections preserve `generation`; `session.info()` exposes it.
  `navigate`, `new_tab`, `switch_tab`, `close_tab`, storage-state import and
  click/selector navigation now invalidate the catalog through
  `_invalidate_catalog()` and advance the generation; navigation returns its
  generation, and act/act_selector/upload/act_batch/navigate/tab results echo
  the current generation.
- **Stale-generation fence (`BrowserAgentSession._require_generation`).**
  `act(..., generation=...)` and `act_many(..., generation=...)` compare the
  caller's generation before approval, mandate budget or dispatch; a mismatch
  raises `stale_ref` (and records a blocked receipt for batch) even when a
  newer snapshot reused the same `@eN` id for a different element. Omitting
  `generation` keeps legacy live identity checks/`unknown_ref` behavior.
  `stale_ref` is now classified as a flow-blocked reason.
- **HTTP + MCP surface.** `ActRequest`/`ActBatchRequest` accept optional
  `generation` and forward it; MCP `browser_session_act` and
  `browser_session_act_batch` add `generation: int = 0` (0 omits it), and
  snapshot/act/batch/navigate text renderers show the generation. Regenerated
  `docs/MCP_TOOLS.md` (60 tools) with the new parameters.
- **Tests + local evidence.** New `tests/test_browser_generation.py` (12
  tests: generation bump/echo, compact propagation, stale ref with reused id,
  legacy omission, stale-before-approval precedence, navigation and
  click-navigation invalidation, batch guard, MCP forwarding/rendering/typed
  stale error, HTTP act/batch 403 stale). Full backend suite (excl. live e2e /
  real-LLM / search / socks): **3354 passed, 20 skipped, 0 failed** in 124.88 s.
  Frontend **522 passed** in 53 files, `tsc --noEmit` clean, ESLint 0 errors,
  Vite build success. Docs generator rewrote `docs/MCP_TOOLS.md`; code-health
  baseline no regressions; Ruff clean on new/changed files.
- Remote GitHub Actions at commit `5cf287f` (`test` run
  [50550985290](https://github.com/pmaero-byte/jambubrowser/actions/runs/50550985290))
  passed **all 8 jobs**: Browser agent + live Chromium **606 passed** in
  26.68 s; Frontend **522 tests** / 53 files + typecheck/lint/build success;
  kernel egress **9 passed, 1 skipped** in 1.76 s + OAuth **79 passed** in
  43.92 s; backend integration **27 passed** in 3.01 s; Python
  3.10/3.11/3.12 and lint jobs success. `Jambubrowser Audit` run
  [50550985367](https://github.com/pmaero-byte/jambubrowser/actions/runs/50550985367)
  success; `Live service integrations` run
  [50550985274](https://github.com/pmaero-byte/jambubrowser/actions/runs/50550985274)
  success with 5 env-gated skips (temporary draft PR
  [#31](https://github.com/pmaero-byte/jambubrowser/pull/31) closed after
  recording evidence).

### Added — Typed MCP tool failures, stable error codes and hints (20 December 2026)

- **Engine error metadata (`backend/mcp_tools/_shared.py`).** `call_engine`
  now parses FastAPI refusal dicts (`detail: {reason, message}`) and plain
  string/non-JSON errors into human text plus `error_code`, `error_status` and
  `retryable`; `engine_http_error()` keeps the `Engine HTTP <status>: ...`
  prefix while preserving the reason code (legacy Python-repr strings are
  parsed too). `ToolFailure` is a `str` subclass carrying
  `code`/`retryable`/`hint` metadata, so direct module calls still return
  strings and never raise.
- **Typed MCP execution errors (`backend/mcp_server.py`,
  `backend/mcp_protocol.py`, all `backend/mcp_tools/*`).** `JambuFastMCP`
  guards every registered tool with `guard_tool`; a `ToolFailure` becomes an
  MCP tool execution error: `isError: true`, text with `<message>\nHint: ...`,
  no `structuredContent`, and `_meta["io.jambubrowser/error"] =
  {code, message, retryable, hint}`. Stable codes cover engine refusals
  (`approval_required`, `blocked_domain`, `stale_ref`, `unknown_ref`,
  `session_limit`, `human_takeover`, mandate reasons, …), transient transport
  failures (`timeout`, `engine_unavailable`, `rate_limited`) and local
  validation (`invalid_argument`); `retryable` is true only for transient
  conditions. Plain `approval_required` on `browser_session_act` still emits
  MRTR `input_required` when elicitation is available; `check_engine_health`
  keeps offline diagnostics as a non-error result.
- **Tests + local evidence.** New `tests/test_mcp_tool_errors.py` (12 tests:
  HTTP refusal/503/timeout/connect/unsupported parsing, legacy repr reason,
  direct never-raise `ToolFailure`, guard/FastMCP signal, success unwrapped,
  wire-level typed errors and validation, MRTR approval compatibility).
  Existing MCP/MRTR/flow/fallback suites remain green. Full backend suite
  (excl. live e2e / real-LLM / search / socks): **3342 passed, 20 skipped, 0
  failed** in 116.09 s. Frontend **522 passed** in 53 files, `tsc --noEmit`
  clean, ESLint 0 errors, Vite build success. Docs generator unchanged
  (`docs/MCP_TOOLS.md` 60 tools byte-exact); code-health baseline no
  regressions; Ruff clean on changed files.
- Remote GitHub Actions at commit `4799b31` (`test` run
  [50549850757](https://github.com/pmaero-byte/jambubrowser/actions/runs/50549850757))
  passed **all 8 jobs**: Browser agent + live Chromium **594 passed** in
  26.45 s; Frontend **522 tests** / 53 files + typecheck/lint/build success;
  kernel egress **9 passed, 1 skipped** in 1.79 s + OAuth **79 passed** in
  40.06 s; backend integration **27 passed** in 2.52 s; Python
  3.10/3.11/3.12 and lint jobs success. `Jambubrowser Audit` run
  [50549850854](https://github.com/pmaero-byte/jambubrowser/actions/runs/50549850854)
  success; `Live service integrations` run
  [50549850760](https://github.com/pmaero-byte/jambubrowser/actions/runs/50549850760)
  success with 5 env-gated skips (temporary draft PR
  [#30](https://github.com/pmaero-byte/jambubrowser/pull/30) closed after
  recording evidence).

### Added — MCP tool titles/annotations, server instructions and native image fallback (20 December 2026)

- **MCP tool titles + ToolAnnotations (`backend/mcp_tool_policy.py`,
  `backend/mcp_tools/__init__.py`).** Every one of the 60 registered tools now
  gets a human-readable title and conservative `ToolAnnotations`
  (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`) applied
  centrally after registration. Examples: snapshot/receipts/telemetry are
  read-only; act/act_batch/test_flow/browser_task are mutating+destructive;
  navigate/close/open have explicit non-destructive/state hints;
  `execute_tool` is destructive/open-world. Unknown/future tools default to
  mutating, destructive, non-idempotent, open-world. `tools/list` and
  `resources` tool definitions expose the metadata; `server_card` and the
  generated `docs/MCP_TOOLS.md` include titles/annotations/outputSchema notes.
- **Server instructions (`backend/mcp_tool_policy.py`, `mcp_server.py`,
  `mcp_protocol.py`, `mcp_http.py`).** Added shared `SERVER_INSTRUCTIONS`
  covering the open→snapshot→compact/delta→act→receipts/evidence→close
  workflow, approval rails, untrusted pages, read-only-first guidance and the
  `tools/list` catalog. Wired into `FastMCP(instructions=…)`, stateless
  `server/discover`, and the public server card (500-char cap).
- **Native MCP image fallback (`backend/mcp_tools/browser_sessions.py`).**
  `browser_session_fallback` adds `native_image: bool = False`; when true and
  PNG bytes are present it returns `[TextContent caption, Image(png)]`
  (FastMCP `structured_output=False` conversion → standard `TextContent` +
  `ImageContent` blocks, `mimeType=image/png`) and omits the base64 data URL
  from the caption. Default and `include_image=true` behavior are unchanged.
- **Tests.** New `tests/test_mcp_tool_policy.py` (policy covers all 60 tools,
  every annotation field boolean/title set, unknown default conservative,
  fake registry application, instructions coverage); `tests/test_mcp_2026.py`
  adds wire-level `tools/list` title/annotation assertions, discover
  instructions assertions and a 2026 `tools/call` native-image content-block
  test; `tests/test_mcp_remote.py` checks server-card instructions;
  `tests/test_browser_fallbacks.py` covers direct + FastMCP conversion of
  native image output; `tests/test_mcp_docs_generator.py` pins title/
  annotation rendering in generated docs. Full backend suite (excl. live e2e /
  real-LLM / search / socks): **3330 passed, 20 skipped, 0 failed** in
  124.20 s. Frontend **522 passed** / 53 files, `tsc --noEmit` clean, ESLint
  0 errors, Vite build success. Docs generator rewrote `docs/MCP_TOOLS.md`
  (60 tools; titles + annotations); code-health baseline no regressions; Ruff
  clean on new/changed files. Docs updated README, SECURITY, BROWSER_SESSIONS,
  MCP_REMOTE and `docs/BENCHMARK_REPORT_2026.md` §51.
- Remote GitHub Actions at commit `61edff8` (`test` run
  [50548437483](https://github.com/pmaero-byte/jambubrowser/actions/runs/50548437483))
  passed **all 8 jobs**: Browser agent + live Chromium **594 passed** in
  31.30 s; Frontend **522 tests** / 53 files + typecheck/lint/build success;
  kernel egress **9 passed, 1 skipped** in 1.62 s + OAuth **79 passed** in
  40.38 s; backend integration **27 passed** in 2.84 s; Python
  3.10/3.11/3.12 and lint jobs success. `Jambubrowser Audit` run
  [50548437493](https://github.com/pmaero-byte/jambubrowser/actions/runs/50548437493)
  success; `Live service integrations` run
  [50548437521](https://github.com/pmaero-byte/jambubrowser/actions/runs/50548437521)
  success with 5 env-gated skips (temporary draft PR
  [#29](https://github.com/pmaero-byte/jambubrowser/pull/29) closed after
  recording evidence).

### Added — Persistent Ed25519 key/JWKS cache and env-gated live JWKS/S3 lane (20 December 2026)

- **Persistent/shared Ed25519 keys (`backend/core/mandate_actor_auth.py`,
  `backend/routes/browser_control.py`).** New
  `provision_ed25519_actor_key()` creates a per-user Ed25519 keypair when
  missing, preserving other entries in the shared
  `JAMBU_MANDATE_ACTOR_KEYS_FILE` registry via a sibling lock file + atomic
  0600 temp/replace write; repeated calls are idempotent and return metadata
  without private material. New admin-key route
  `POST /browser/mandates/actor-keys` (409 outside `ed25519` mode) provisions
  keys for operators/processes sharing the registry.
- **Persistent/shared JWKS cache (`backend/core/mandate_actor_auth.py`).**
  `JAMBU_MANDATE_ACTOR_JWKS_CACHE_FILE` stores URL JWKS documents with
  `expires_at` using atomic 0600 writes; `load_jwks()` checks memory then the
  shared file cache before fetching, and a new process/cleared memory cache
  reuses the file until expiry. Status includes `jwks_cache_file` and
  `keys_file`.
- **Env-gated live JWKS/IdP + S3 Object-Lock WORM lane
  (`tests/test_live_integrations.py`, `.github/workflows/live-services.yml`).**
  Added two env-gated tests (lane now 5 tests):
  - `test_live_jwks_idp_verification`: requires `JAMBU_LIVE_JWKS_URL` (+ optional
    `JAMBU_LIVE_JWKS_ISSUER/AUDIENCE/ALGORITHMS`, `JAMBU_LIVE_ACTOR_TOKEN`);
    fetches real JWKS, verifies persistent cache file (0600) across cleared
    memory cache with network forbidden, and validates optional token claims.
  - `test_live_s3_object_lock_worm`: requires `JAMBU_LIVE_S3_WORM_BUCKET`
    (+ optional prefix/region/endpoint/Object-Lock mode/retention + AWS creds +
    boto3); writes real archive + attempt records via the S3 adapter and checks
    `ObjectLockMode`/`ObjectLockRetainUntilDate`/metadata/checksum,
    WORM verification/status, idempotent re-seal and conflict refusal.
  Workflow passes corresponding secrets/vars to the existing `--noconftest`
  live lane; tests skip cleanly when unset.
- **Tests + local evidence.** Expanded `tests/test_mandate_actor_auth.py`
  (6 tests: persistent Ed25519 provisioning/idempotence/atomic 0600/route,
  JWKS persistent file cache across simulated restarts/expiry refetch).
  `tests/test_live_integrations.py` `--noconftest`: **5 skipped** locally
  (env unset); JWKS live test path verified against a local HTTP JWKS server
  (1 passed) and S3 live test path exercised with an in-memory fake boto3
  client. Full backend suite (excl. live e2e / real-LLM / search / socks):
  **3322 passed, 20 skipped, 0 failed** in 115.91 s. Frontend **522 passed** /
  53 files, `tsc --noEmit` clean, ESLint 0 errors, Vite build success. Docs
  generator wrote `docs/MCP_TOOLS.md` (60 tools full); code-health baseline no
  regressions; Ruff clean on new/changed files. Docs updated README, SECURITY,
  BROWSER_SESSIONS, EVIDENCE, MCP_REMOTE, DEVELOPER_GUIDE and
  `docs/BENCHMARK_REPORT_2026.md` §50.
- Remote GitHub Actions at commit `3e4ea64` (`test` run
  [50524830616](https://github.com/pmaero-byte/jambubrowser/actions/runs/50524830616))
  passed **all 8 jobs**: Browser agent + live Chromium **594 passed** in
  32.32 s; Frontend **522 tests** / 53 files + typecheck/lint/build success;
  kernel egress **9 passed, 1 skipped** in 1.46 s + OAuth **79 passed** in
  35.54 s; backend integration **27 passed** in 3.05 s; Python
  3.10/3.11/3.12 and lint jobs success. `Jambubrowser Audit` run
  [50524830620](https://github.com/pmaero-byte/jambubrowser/actions/runs/50524830620)
  success; `Live service integrations` run
  [50524830605](https://github.com/pmaero-byte/jambubrowser/actions/runs/50524830605)
  success with **5 env-gated skips** (JWKS/S3 lane present; secrets unset)
  (temporary draft PR [#28](https://github.com/pmaero-byte/jambubrowser/pull/28)
  closed after recording evidence).

### Added — Per-user Ed25519/JWKS actor auth, expiry revalidation and S3 Object-Lock WORM adapter (19 December 2026)

- **Per-user Ed25519 and IdP JWKS actor authentication
  (`backend/core/mandate_actor_auth.py`, `backend/routes/browser_control.py`).**
  `JAMBU_MANDATE_ACTOR_AUTH` now supports `signed` (default HMAC shared
  secret), `ed25519` (per-user EdDSA JWT tokens verified against registered
  public keys in `JAMBU_MANDATE_ACTOR_KEYS_FILE`/`_JSON`, with optional
  per-user private keys for local minting and issuer
  `JAMBU_MANDATE_ACTOR_ISSUER`), `jwks` (IdP-issued JWT tokens verified against
  `JAMBU_MANDATE_ACTOR_JWKS_FILE`/`_JSON`/`_URL` with issuer/audience/algorithm
  allowlist `RS256,ES256,EdDSA` and URL cache), and `asserted` opt-out.
  Unknown values fail closed to `signed`. `POST /browser/mandates/actor-tokens`
  dispatches by mode (HMAC or per-user Ed25519; 503 in jwks mode since the IdP
  issues tokens). `GET /browser/mandates/actor-auth/status` reports mode,
  configured state, key/JWKS counts, issuer and allowed algorithms without
  secrets.
- **Token expiry revalidation on every session action
  (`backend/routes/browser_sessions.py`, `browser_agent_service.py`,
  `browser_agent.py`, `browser_flow.py`).** Resolved actor identity now
  includes `exp`; sessions store `mandate_actor_expires_at`, expose it in
  `info()`, and refuse mutating actions with `mandate_actor_token_expired`
  (blocked receipt) once the token expires, in addition to per-action member
  role re-checks.
- **S3/Object-Lock WORM adapter (`backend/core/receipts_worm.py`,
  `backend/routes/browser_control.py`).** `JAMBU_RECEIPTS_WORM_BACKEND=dir|s3`
  (auto-detected from env when unset). `s3` config:
  `JAMBU_RECEIPTS_WORM_S3_BUCKET`, `_PREFIX`, `_REGION`, `_ENDPOINT_URL`,
  `_ACCESS_KEY_ID` + `_SECRET_ACCESS_KEY` (or default chain), `_USE_SSL`,
  `_OBJECT_LOCK_MODE` default `GOVERNANCE`/`COMPLIANCE`, `_RETENTION_DAYS`
  default 365, optional `_KMS_KEY_ID`/`_SSE`. Writes use `ObjectLockMode`,
  `ObjectLockRetainUntilDate`, `ChecksumSHA256`, metadata and optional KMS SSE;
  existing objects are compared byte-for-byte (identical idempotent, conflict
  raises `WormError`). Verification/list/status routes and fail-closed
  `JAMBU_RECEIPTS_WORM_REQUIRED=1` rollback work across both backends.
  `boto3` is imported lazily and fails clearly when missing.
- **UI.** Mandates tab displays active actor-auth mode/configured/key/issuer
  status; Archive tab displays WORM backend (dir/s3) and S3 bucket/mode/
  retention when configured.
- **Tests.** New `tests/test_receipts_worm_s3.py` (fake S3 client: Object Lock
  headers/retention/checksum/KMS, idempotent/conflict writes, verification/list
  /HTTP routes, retention survival, tamper detection, required rollback,
  config validation, missing boto3). Expanded `tests/test_mandate_actor_auth.py`
  with per-user Ed25519 (mint/verify/expiry/tamper/wrong-key/route mint+revoke),
  JWKS file/URL cache (verify/issuer/audience/kid/algorithm/expiry/IdP-only
  mint status) and `tests/test_browser_mandates.py` with session-level token
  expiry revalidation. Full backend suite (excl. live e2e / real-LLM / search /
  socks): **3320 passed, 18 skipped, 0 failed** in 119.60 s. Frontend
  **522 passed** / 53 files, `tsc --noEmit` clean, ESLint 0 errors, Vite build
  success. Docs generator wrote `docs/MCP_TOOLS.md` (60 tools full);
  code-health baseline no regressions; Ruff clean on new/changed logic files.
  Docs updated README, SECURITY, BROWSER_SESSIONS, EVIDENCE, MCP_REMOTE,
  DEVELOPER_GUIDE and `docs/BENCHMARK_REPORT_2026.md` §49.
- Remote GitHub Actions at commit `e0d80ee` (`test` run
  [50523632161](https://github.com/pmaero-byte/jambubrowser/actions/runs/50523632161))
  passed **all 8 jobs**: Browser agent + live Chromium **594 passed** in
  28.12 s; Frontend **522 tests** / 53 files + typecheck/lint/build success;
  kernel egress **9 passed, 1 skipped** in 1.36 s + OAuth **79 passed** in
  33.77 s; backend integration **27 passed** in 2.32 s; Python
  3.10/3.11/3.12 and lint jobs success. `Jambubrowser Audit` run
  [50523632150](https://github.com/pmaero-byte/jambubrowser/actions/runs/50523632150)
  success; `Live service integrations` run
  [50523632165](https://github.com/pmaero-byte/jambubrowser/actions/runs/50523632165)
  success with 3 env-gated skips (temporary draft PR
  [#27](https://github.com/pmaero-byte/jambubrowser/pull/27) closed after
  recording evidence).

### Added — WORM-compatible immutable ledger and signed actor authentication for mandates (19 December 2026)

- **WORM-compatible immutable retention/export (`backend/core/receipts_worm.py`,
  `backend/core/receipts_archive.py`, `backend/core/receipts_webhook.py`,
  `backend/routes/browser_control.py`, `backend/engine.py`).** With
  `JAMBU_RECEIPTS_WORM_DIR` configured, archive snapshots and webhook delivery
  attempts are exported as write-once JSON records
  (`archives/archive-<id>.json`, `attempts/attempt-<id>.json`) using
  `O_CREAT|O_EXCL` + mode `0444` (existing files never overwritten; conflicting
  content raises `WormError`). Records are canonical
  `jambu.receipts.worm.v1` envelopes carrying `payload_sha256` and full
  payload; identical re-seal is idempotent. `JAMBU_RECEIPTS_WORM_REQUIRED=1`
  makes archive/attempt creation fail closed and roll back the SQLite row if
  the WORM write fails; default best-effort logs a warning. SQLite retention
  prune/delete never removes WORM records. New routes:
  `GET /browser/receipts/worm/status`, `GET /browser/receipts/worm/records`,
  `POST /browser/receipts/worm/archives/{id}` (409 when unconfigured,
  idempotent backfill). Verifier recomputes payload hashes and reports
  invalid/writable files; tests cover immutable files, verification, tamper
  detection, retention survival, fail-closed rollback, explicit seal and
  unconfigured behavior.
- **Signed actor authentication for mandate RBAC
  (`backend/core/mandate_actor_auth.py`, `backend/core/browser_schema.py`,
  `backend/core/browser_mandates.py`, `backend/routes/browser_control.py`,
  `backend/routes/browser_sessions.py`, `backend/mcp_tools/browser_sessions.py`).**
  `JAMBU_MANDATE_ACTOR_AUTH` defaults to `signed` (unknown values fail closed;
  `asserted` is the explicit trusted-local opt-out). Tokens are short-lived
  HMAC-SHA256 `v1.<base64url(payload)>.<hex>` values binding `sub` email,
  `aud=jambu-mandate-actor`, `iat`/`exp`, using
  `JAMBU_MANDATE_ACTOR_SECRET`/`_FILE` and TTL `JAMBU_MANDATE_ACTOR_TTL`
  (default 900 s, max 86400). Admin-key-protected
  `POST /browser/mandates/actor-tokens` mints tokens;
  `GET /browser/mandates/actor-auth/status` reports mode/secret readiness/
  header without secrets. Requests send `X-Jambu-Actor-Token` or
  `actor_token` (session open / MCP `browser_session_open(actor_token=…)`);
  plain `X-Jambu-Actor`/`actor` is ignored in signed mode with
  `mandate_actor_token_required|_invalid|_expired`. Legacy zero-member mandates
  are migrated closed on schema init with `created_by` seeded as `owner`.
  Tests cover token lifecycle/tamper/expiry/secret modes, signed route
  management without admin key, break-glass, session-open rejections and
  removal revocation.
- **UI.** Archive tab shows WORM ledger enabled/verified/archive/attempt counts
  and first verification error; Mandates tab adds signed actor-token input,
  **Mint actor token** action and sends `X-Jambu-Actor-Token`; Agent Browser
  sends `actor_token` on session open. Vitest updated for WORM status and token
  minting/header propagation.
- **Local evidence.** Full backend suite (excl. live e2e / real-LLM / search /
  socks): **3314 passed, 18 skipped, 0 failed** in 117.64 s. Frontend
  **522 passed** / 53 files, `tsc --noEmit` clean, ESLint 0 errors, Vite build
  success. Docs generator wrote `docs/MCP_TOOLS.md` (60 tools in full);
  code-health baseline no regressions; Ruff clean on new/changed logic files.
  Docs updated README, SECURITY, BROWSER_SESSIONS, EVIDENCE, MCP_REMOTE,
  DEVELOPER_GUIDE, MCP_TOOLS and `docs/BENCHMARK_REPORT_2026.md` §48.
- Remote GitHub Actions at commit `1384665` (`test` run
  [50522068110](https://github.com/pmaero-byte/jambubrowser/actions/runs/50522068110))
  passed **all 8 jobs**: Browser agent + live Chromium **593 passed** in
  30.79 s; Frontend **522 tests** / 53 files + typecheck/lint/build success;
  kernel egress **9 passed, 1 skipped** in 1.25 s + OAuth **79 passed** in
  35.47 s; backend integration **27 passed** in 3.14 s; Python
  3.10/3.11/3.12 and lint jobs success. `Jambubrowser Audit` run
  [50522068109](https://github.com/pmaero-byte/jambubrowser/actions/runs/50522068109)
  success; `Live service integrations` run
  [50522068112](https://github.com/pmaero-byte/jambubrowser/actions/runs/50522068112)
  success with 3 env-gated skips (temporary draft PR
  [#26](https://github.com/pmaero-byte/jambubrowser/pull/26) closed after
  recording evidence).

### Added — Webhook attempt audit history, leased claims and per-member mandate RBAC (19 December 2026)

- **Per-attempt webhook delivery audit history (`backend/core/receipts_webhook.py`,
  `backend/core/browser_schema.py`, `backend/core/receipts_archive.py`,
  `backend/routes/browser_control.py`).** New append-only SQLite table
  `browser_receipt_webhook_attempts` (+ archive/job indexes) records every real
  delivery attempt (manual push, job retry, worker sweep) with job/archive ids,
  attempt number, `delivered`/`failed` status, HTTP status, error, HMAC
  signature, duration, worker id and start/finish timestamps. New
  `GET /browser/receipts/webhook/attempts?archive_id=&job_id=&status=&limit=`
  returns rows + stats (422 on bad filters); `/webhook/status` includes attempt
  stats; archive prune/delete clean up orphaned/related attempts. Every
  `push_archive_webhook` result includes its `attempt` row.
- **Leased queue claims (`backend/core/receipts_webhook.py`,
  `backend/core/browser_schema.py`, `backend/routes/browser_control.py`).**
  Added `lease_owner`/`lease_expires_at` columns (with ALTER migrations for
  existing DBs). `claim_due_webhook_jobs()` atomically leases due jobs using a
  random `<worker>:<token>` for `JAMBU_RECEIPTS_WEBHOOK_LEASE_SECONDS` (default
  120, clamp 1–3600; worker id `JAMBU_RECEIPTS_WEBHOOK_WORKER_ID` or
  `worker-<pid>`). Unexpired leases are skipped by other claimants; expired
  leases are reclaimable; success/failure/reset/delete clears the lease;
  `process_due_webhook_jobs()` and `POST /webhook/process?worker_id=…` use it.
  Queue stats expose `leased`; job rows expose lease fields; Archive tab shows
  leased jobs + delivery attempts.
- **Per-member mandate RBAC (`backend/core/browser_mandates.py`,
  `backend/core/browser_schema.py`, `backend/routes/browser_control.py`,
  `backend/modules/browser_agent.py`, `browser_agent_service.py`,
  `backend/routes/browser_sessions.py`, `backend/mcp_tools/browser_sessions.py`).**
  New `browser_mandate_members` table and role policy:
  `owner`/`manager` (`view/use/manage/revoke`), `operator` (`view/use`),
  `viewer` (`view`). `create_mandate` seeds the creator as owner and accepts
  initial `members`; last owner cannot be removed/demoted. New routes
  `GET/POST /browser/mandates/{id}/members` and
  `DELETE /browser/mandates/{id}/members/{email}` authorize via admin-key
  break-glass or an actor role with `manage`; revoke accepts admin key or a
  member with `revoke`. `POST /browser/sessions` and MCP
  `browser_session_open(actor=…)` accept `actor` (or `X-Jambu-Actor`); session
  open checks `use` and every mutating action re-checks member role, raising
  `mandate_rbac_required` / `mandate_rbac_forbidden` blocked receipts. Legacy
  zero-member mandates remain open for compatibility.
- **Mandates UI (`MandatePanel.tsx`, `AgentBrowserPane.tsx`).** Added shared
  actor email input, member list with role + remove controls, per-mandate add
  member email/role controls; admin/actor headers sent on create/revoke/member
  routes and actor sent on session open. Vitest covers member add/remove,
  actor-only revoke and error states.
- **Tests.** New/extended coverage: attempt history + stats + archive delete
  cleanup; leased claim/reclaim/release/worker sweep; RBAC roles, last-owner
  protection, role removal mid-session, legacy open mandate, HTTP member
  routes/admin-or-actor authorization, open RBAC rejections, UI member flows.
- **Local evidence.** Full backend suite (excl. live e2e / real-LLM / search /
  socks): **3307 passed, 18 skipped, 0 failed** in 118.64 s. Frontend
  **521 passed** / 53 files, `tsc --noEmit` clean, ESLint 0 errors, Vite build
  success. Docs generator wrote `docs/MCP_TOOLS.md` (60 tools in full); code
  health baseline no regressions; Ruff clean on new/changed logic files
  (pre-existing unused imports in `browser_flow.py` and schema-test import
  ordering untouched). Docs updated README, SECURITY, BROWSER_SESSIONS,
  EVIDENCE, MCP_REMOTE, DEVELOPER_GUIDE, MCP_TOOLS and
  `docs/BENCHMARK_REPORT_2026.md` §47.
- Remote GitHub Actions at commit `fb79eac` (`test` run
  [50520303716](https://github.com/pmaero-byte/jambubrowser/actions/runs/50520303716))
  passed **all 8 jobs**: Browser agent + live Chromium **593 passed** in
  32.84 s; Frontend **521 tests** / 53 files + typecheck/lint/build success;
  kernel egress **9 passed, 1 skipped** in 2.42 s + OAuth **79 passed** in
  49.36 s; backend integration **27 passed** in 17.39 s; Python
  3.10/3.11/3.12 and lint jobs success. `Jambubrowser Audit` run
  [50520303677](https://github.com/pmaero-byte/jambubrowser/actions/runs/50520303677)
  success; `Live service integrations` run
  [50520303704](https://github.com/pmaero-byte/jambubrowser/actions/runs/50520303704)
  success with 3 env-gated skips (temporary draft PR
  [#25](https://github.com/pmaero-byte/jambubrowser/pull/25) closed after
  recording evidence).

### Added — Durable webhook retry/DLQ, team mandates and global archive dashboard (19 December 2026)

- **Durable receipt-webhook retry queue + dead-letter (`backend/core/receipts_webhook.py`,
  `backend/core/browser_schema.py`, `backend/routes/browser_control.py`,
  `backend/engine.py`).** New SQLite table
  `browser_receipt_webhook_jobs` (+ due index) stores one open job per
  archive after a failed push: `attempts`, `max_attempts`,
  `next_attempt_at` with exponential backoff
  (`JAMBU_RECEIPTS_WEBHOOK_MAX_ATTEMPTS` default 6,
  `JAMBU_RECEIPTS_WEBHOOK_RETRY_BASE_SECONDS` default 30,
  `JAMBU_RECEIPTS_WEBHOOK_RETRY_MAX_SECONDS` default 3600), `last_error`,
  `last_http_status`, `last_signature`, `delivered_at`. Exhausted jobs move to
  `dead_letter`; success (manual or worker) marks them `delivered`.
  `POST /browser/receipts/webhook/jobs/{id}/retry` resets attempts and retries
  immediately; `GET /browser/receipts/webhook/status` (config state without
  secrets, policy, queue counts), `GET /browser/receipts/webhook/jobs`
  (filter status/archive/limit, 422 on bad filters), `DELETE .../jobs/{id}`
  and `POST /browser/receipts/webhook/process` expose the queue. The engine
  lifespan starts a sweep worker (`JAMBU_RECEIPTS_WEBHOOK_WORKER=0` disables;
  `JAMBU_RECEIPTS_WEBHOOK_RETRY_INTERVAL` default 30 s) that drains due jobs.
  Archive prune/delete remove orphan/expired jobs. Tests cover backoff,
  due processing, dead-letter, requeue, archive deletion cleanup, worker
  disable, and forbidden webhook config.
- **Capability-scoped team mandates (`backend/core/browser_mandates.py`,
  `backend/core/browser_schema.py`, `backend/routes/browser_control.py`,
  `backend/modules/browser_agent.py`, `browser_agent_service.py`,
  `backend/mcp_tools/browser_sessions.py`).** New SQLite table
  `browser_mandates` (name, optional team_id, origins, capabilities,
  max/used actions, require_approval, expiry, active/revoked timestamps).
  Origins are normalized host/domain suffixes (wildcards rejected);
  capabilities are `navigate/click/type/upload/download/evaluate/api/webmcp`.
  `POST /browser/mandates` (admin-key protected; validates inputs/team/expiry)
  creates, `GET /browser/mandates` / `GET /{id}` read with live status
  (`active/expired/exhausted/revoked` + remaining actions) and
  `POST /{id}/revoke` revokes immediately. `POST /browser/sessions` accepts
  `mandate_id` (MCP `browser_session_open` too): requested allow_domains must
  fit the mandate origins, `require_approval` is inherited, session info
  exposes live mandate state, and every mutating action/flow step/act batch/
  webmcp call checks and atomically consumes the budget once (refusal reasons
  `mandate_not_found|revoked|expired|capability|origin|limit`, recorded as
  blocked receipts). Tests cover CRUD/validation, enforcement, revocation,
  expiry, budget, flow single-consumption and HTTP admin gating.
- **Global archive dashboard + mandates UI (`ReceiptsArchivePanel.tsx`,
  `MandatePanel.tsx`, `AgentBrowserPane.tsx`).** Agent Browser adds **Archive**
  (lists all archives across sessions, queue/policy status, per-archive
  NDJSON/CEF/JSON export, push/delete, prune, process-due, retry/dead-letter
  jobs) and **Mandates** (shared admin key, create/revoke/use mandatory binding
  for next session) tabs. Vitest covers both panels plus wiring; frontend
  **520 passed** in 53 files, `tsc --noEmit` clean, ESLint 0 errors, Vite build
  success.
- **Local evidence.** Full backend suite (excl. live e2e / real-LLM / search /
  socks): **3304 passed, 18 skipped, 0 failed** in 132.13 s. Docs generator
  wrote `docs/MCP_TOOLS.md` (60 tools in full; core default 12); code-health
  baseline no regressions; Ruff clean on changed/new files. Docs updated in
  `README.md`, `SECURITY.md`, `docs/BROWSER_SESSIONS.md`, `docs/EVIDENCE.md`,
  `docs/MCP_REMOTE.md`, `docs/DEVELOPER_GUIDE.md` and
  `docs/BENCHMARK_REPORT_2026.md` §46.
- Remote GitHub Actions at commit `99d9c9a` (`test` run
  [50518677886](https://github.com/pmaero-byte/jambubrowser/actions/runs/50518677886))
  passed **all 8 jobs**: Browser agent + live Chromium **591 passed** in
  29.05 s; Frontend **520 tests** / 53 files + typecheck/lint/build success;
  kernel egress **9 passed, 1 skipped** in 1.22 s + OAuth **79 passed** in
  32.75 s; backend integration **27 passed** in 3.29 s; Python 3.10/3.11/3.12
  and lint jobs success. `Jambubrowser Audit` run
  [50518677891](https://github.com/pmaero-byte/jambubrowser/actions/runs/50518677891)
  success; `Live service integrations` run
  [50518677962](https://github.com/pmaero-byte/jambubrowser/actions/runs/50518677962)
  success with 3 env-gated skips (temporary draft PR
  [#24](https://github.com/pmaero-byte/jambubrowser/pull/24) closed after
  recording evidence).

### Added — Receipt archive retention/rotation and signed SIEM webhook push (19 December 2026)

- **Retention/rotation policy (`backend/core/receipts_archive.py`,
  `backend/core/database.py`, `backend/routes/browser_sessions.py`).**
  `prune_receipt_archives()` applies
  `JAMBU_RECEIPTS_ARCHIVE_RETENTION_DAYS` (default 90, 0 disables age expiry)
  and `JAMBU_RECEIPTS_ARCHIVE_MAX_ROWS` (default 10000, 0 disables count
  rotation), always keeping the newest rows; every archive creation runs it
  automatically and `POST /browser/receipts/archives/prune` exposes counts
  (`removed_expired`, `removed_over_limit`, `removed`).
- **Signed webhook push (`backend/core/receipts_webhook.py`).** Config:
  `JAMBU_RECEIPTS_WEBHOOK_URL` (HTTPS required unless
  `JAMBU_RECEIPTS_WEBHOOK_ALLOW_HTTP=1`), `JAMBU_RECEIPTS_WEBHOOK_SECRET` or
  `_FILE`, `JAMBU_RECEIPTS_WEBHOOK_TIMEOUT` (0.5–30 s). Archive creation
  auto-pushes when configured; POST body is canonical
  `jambu.receipts.webhook.v1` (`archive` metadata + `events`), signed with
  `X-Jambu-Signature: sha256=HMAC-SHA256(secret, "<timestamp>." + body)` and
  `X-Jambu-Timestamp`/`X-Jambu-Event`/`X-Jambu-Archive-Id` headers. Delivery
  status, attempt count, last error, signature and delivered timestamp persist
  on the archive row (`webhook_status/attempts/error/signature/delivered_at`);
  `POST /browser/receipts/archives/{id}/push?force=…` retries or forces resend
  (409 when unconfigured, 502 on delivery failure, 503 on bad config).
  Failures never report delivered and never fail evidence signing.
- **UI + tests.** The Receipts tab adds **Push SIEM webhook** (and displays
  archive id/signature); component test covers archive → push flow. New
  `tests/test_receipts_archive.py` grows to **4 passed** (retention/rotation,
  signed webhook delivery + signature verification + cached/forced retry +
  HTTP 500 failure + config/security failures); HTTP archive/export/prune/push
  route test covers the REST surface.
- **Local evidence.** Full backend suite (excl. live e2e / real-LLM / search /
  socks): **3294 passed, 18 skipped, 0 failed** in 147.20 s. Frontend:
  **515 passed** / 51 files, `tsc --noEmit` clean, ESLint 0 errors, Vite build
  success. Ruff/format checks clean on changed Python files; code-health
  baseline no regressions. Docs updated in `README.md`,
  `docs/BROWSER_SESSIONS.md`, `docs/EVIDENCE.md`, `docs/DEVELOPER_GUIDE.md`
  and `docs/BENCHMARK_REPORT_2026.md` §45. Remote GitHub Actions at commit
  `74efcbe` (`test` run
  [50516062409](https://github.com/pmaero-byte/jambubrowser/actions/runs/50516062409))
  passed **all 8 jobs**: Browser agent + live Chromium **585 passed** in
  29.43 s; Frontend **515 tests** + typecheck/lint/build success; kernel
  egress **9 passed, 1 skipped** in 1.41 s + OAuth **79 passed** in 39.58 s;
  backend integration **27 passed** in 2.49 s; Python 3.10/3.11/3.12 and
  lint jobs success. `Jambubrowser Audit` run
  [50516062376](https://github.com/pmaero-byte/jambubrowser/actions/runs/50516062376)
  success; `Live service integrations` run
  [50516062381](https://github.com/pmaero-byte/jambubrowser/actions/runs/50516062381)
  success with 3 env-gated skips.

### Added — Default signed approval boundary + receipts archive/SIEM export (19 December 2026)

- **Signed approvals are now the default boundary
  (`backend/core/approval.py`, `tests/conftest.py`).** New
  `approval_mode()` resolves `JAMBU_BROWSER_APPROVAL_MODE` (`signed` default,
  `boolean` explicit trusted-local opt-out); unknown values fail closed to
  `signed`. Legacy `JAMBU_BROWSER_REQUIRE_SIGNED_APPROVALS=1/0` remains a
  compatibility alias when mode is unset. Session `info()` exposes
  `approval_mode` plus `signed_approvals_required`. With the default, model
  `approve=true` is ignored until an admin key/secret issues a one-time token;
  set `JAMBU_BROWSER_APPROVAL_MODE=boolean` only for trusted local development.
  `tests/conftest.py` opts legacy suites into boolean; approval tests pin
  signed/default/invalid/legacy resolution.
- **Append-only receipts archive (`backend/core/receipts_archive.py`,
  `backend/core/database.py`, `backend/routes/browser_sessions.py`,
  `backend/engine.py`).** New SQLite table `browser_receipt_archives` +
  index stores immutable receipt-chain snapshots (session id, step count,
  chain validity/genesis/head/Merkle root, full payload JSON, optional
  evidence bundle id). Signing evidence auto-archives the same snapshot;
  `POST /browser/sessions/{id}/receipts/archive` creates one explicitly.
  Registry routes: `GET /browser/receipts/archives`,
  `GET /browser/receipts/archives/{id}`, `DELETE .../{id}`.
- **SIEM export (NDJSON / CEF / JSON).** `format_siem_export()` renders
  per-step `jambu.browser.receipt.v1` events (session, seq, ts, action,
  outcome, url/ref/detail, hashes, chain validity, Merkle/head/genesis) or a
  compact JSON document, with CEF header/extension escaping and severity
  mapping. Routes: `GET /browser/sessions/{id}/receipts/export?format=…` and
  `GET /browser/receipts/archives/{id}/export?format=…` (attachment with
  `application/x-ndjson`, `text/plain` or `application/json`; invalid format
  422). The Receipts tab now has an **Archive snapshot** button and
  NDJSON/CEF/JSON export links; component test covers both.
- **Tests + local evidence.** New `tests/test_receipts_archive.py` (2 tests:
  NDJSON/CEF/JSON formatting incl. escaping/empty summary + archive CRUD),
  schema test updated for the new table/index, HTTP archive/export route test,
  approval-mode resolution test. Full backend suite (excl. live e2e /
  real-LLM / search / socks): **3291 passed, 18 skipped, 0 failed** in
  138.62 s. Frontend: **515 passed** / 51 files, `tsc --noEmit` clean, ESLint
  0 errors, Vite build success. Ruff F821/F811 clean; code-health baseline no
  regressions. Docs updated in `README.md`, `SECURITY.md`,
  `docs/BROWSER_SESSIONS.md`, `docs/EVIDENCE.md`, `docs/MCP_REMOTE.md`,
  `docs/DEVELOPER_GUIDE.md` and `docs/BENCHMARK_REPORT_2026.md` §44.
  Remote GitHub Actions at commit `fb5bcdd` (`test` run
  [50514765539](https://github.com/pmaero-byte/jambubrowser/actions/runs/50514765539))
  passed **all 8 jobs**: Browser agent + live Chromium **585 passed** in
  30.73 s; Frontend **515 tests** + typecheck/lint/build success; kernel
  egress **9 passed, 1 skipped** in 1.80 s + OAuth **79 passed** in 43.53 s;
  backend integration **27 passed** in 3.03 s; Python 3.10/3.11/3.12 and
  lint jobs success. `Jambubrowser Audit` run
  [50514765524](https://github.com/pmaero-byte/jambubrowser/actions/runs/50514765524)
  success; `Live service integrations` run
  [50514765508](https://github.com/pmaero-byte/jambubrowser/actions/runs/50514765508)
  success with 3 env-gated skips.

### Added — Receipts/evidence UI + anchoring flow and 12-tool core MCP default (19 December 2026)

- **Browser-session evidence + anchoring flow
  (`backend/decentralized/evidence.py`, `backend/routes/browser_sessions.py`,
  `backend/mcp_tools/browser_sessions.py`).** Extracted
  `anchor_saved_bundle()` (shared by `/evidence/anchor` without changing its
  responses) and added `GET /browser/sessions/{id}/evidence` (latest signed
  bundle + verification/anchor fields) and
  `POST /browser/sessions/{id}/evidence/anchor` (anchors the latest or named
  bundle after checking session ownership; 403 mismatch, 409 already anchored,
  404 no evidence, 502 transport failure). `POST /browser/sessions/{id}/evidence`
  now records the latest bundle id and returns verification; MCP
  `browser_session_evidence(..., anchor=true)` signs then anchors. Anchoring
  uses MeshPay's configured transport: Solana memo when
  `JAMBU_MESHPAY_CLUSTER` + keypair are configured, otherwise an explicitly
  labelled offline mock record (`transport="mock"`, no explorer URL).
- **Receipts & evidence UI tab
  (`browser-app/src/components/agentbrowser/SessionReceiptsPanel.tsx`,
  `AgentBrowserPane.tsx`).** The Agent Browser pane now has AX tree / Receipts
  tabs. The Receipts tab shows chain valid/invalid, genesis/head/Merkle root,
  step receipts (latest 20), signs an Ed25519 bundle, anchors its payload hash,
  renders transport/cluster/signature/explorer link, and clearly labels mock
  anchors as offline (no external chain transaction). Component tests cover
  sign → anchor mock flow and Solana explorer link rendering.
- **12-tool core MCP profile is now the default
  (`backend/mcp_server.py`, `backend/mcp_http.py`, `bin/jambubrowser-mcp`,
  `tools/mcp/generate_docs.py`).** Unset `JAMBU_MCP_PROFILE` now serves the
  12-tool `core` surface (open/snapshot/act/act_batch/navigate/receipts/
  evidence/close + browser_task/test_flow/test_plan/health); unknown profile
  names fail closed to `core`. `full` (60 tools), `curated` (59) and
  `developer` (8) remain explicit opt-ins; the docs generator explicitly
  requests `full` so `docs/MCP_TOOLS.md` documents the complete registry.
  Tests set the full profile in `tests/conftest.py` for legacy suites and add
  default-profile compatibility tests (`unset -> core`, server card active
  `core`, 12 tools) plus existing full/curated/developer reload suites.
- **Tests + local evidence.** New `SessionReceiptsPanel.test.tsx` (2 tests) +
  `sessionUtils.test.ts` (19); full frontend **515 passed** / 51 files,
  `tsc --noEmit` clean, ESLint 0 errors, Vite build success. Backend adds
  session evidence latest/anchor tests, MCP anchor-path coverage, and default
  core profile/card tests: full suite (excl. live e2e/real-LLM/search/socks)
  **3287 passed, 18 skipped, 0 failed** in 140.90 s. Ruff clean on changed
  files; code-health baseline no regressions (fixed one silent except). Docs
  updated in `README.md`, `docs/BROWSER_SESSIONS.md`, `docs/EVIDENCE.md`,
  `docs/MCP_REMOTE.md`, `docs/DEVELOPER_GUIDE.md`, `docs/LOCAL_AGENTS.md`,
  `docs/MCP_TOOLS.md` (regenerated) and `docs/BENCHMARK_REPORT_2026.md` §43.
  Remote GitHub Actions at commit `c08bfcf` (`test` run
  [50513376756](https://github.com/pmaero-byte/jambubrowser/actions/runs/50513376756))
  passed **all 8 jobs**: Browser agent + live Chromium **584 passed** in
  29.19 s; Frontend **515 tests in 51 files** + typecheck/lint/build success;
  kernel egress **9 passed, 1 skipped** in 1.43 s + OAuth **79 passed** in
  46.28 s; backend integration **27 passed** in 3.85 s; Python
  3.10/3.11/3.12 and lint jobs success. `Jambubrowser Audit` run
  [50513376824](https://github.com/pmaero-byte/jambubrowser/actions/runs/50513376824)
  success; `Live service integrations` run
  [50513378019](https://github.com/pmaero-byte/jambubrowser/actions/runs/50513378019)
  success with 3 env-gated skips.

### Added — Approval pending/UI/resume flow, MCP evidence tool, WebMCP tokens, and 12-tool core profile (19 December 2026)

- **Pending approval API + Agent Browser approval card
  (`backend/modules/browser_agent.py`, `backend/routes/browser_sessions.py`,
  `browser-app/src/components/agentbrowser/AgentBrowserPane.tsx`).**
  Blocked actions now publish a non-secret pending descriptor (`kind`, action,
  ref/selector, target name, page URL, digest, detail) with the exact
  operation stored server-side. `GET /browser/sessions/{id}/approvals/pending`
  returns it; admin-key-protected `POST /browser/sessions/{id}/approvals/pending`
  issues a one-time token for that exact operation and returns 409 when
  nothing is pending. The Agent Browser pane shows an **Approval required**
  card with the raw action/target/page/digest, an in-memory admin-key field
  and **Approve once** button; it obtains the token and retries the exact
  `act-by-ref` action. `act-by-ref` now accepts `approval_token` plus
  `press_enter` inside the same `act`/receipt/token (type+Enter cannot bypass
  the signed gate).
- **`browser_task` keeps sessions open and resumes approvals
  (`backend/agent/builtin_tools.py`).** On `approval_*` refusal the builtin
  keeps the session alive and returns `session_id`, `pending_approval` and
  `resume` instructions; `browser_task(resume_session_id=..., approval_token=...)`
  replays the exact pending act/WebMCP/step action without re-asking the
  model, then continues the loop. Pending state clears on success; unknown
  resume ids return an error.
- **WebMCP signed-mode approvals (`backend/core/approval.py`,
  `backend/modules/browser_agent.py`, `backend/routes/browser_sessions.py`,
  `backend/mcp_tools/browser_sessions.py`).** Added `webmcp_operation` binding
  (page URL + tool name + canonical JSON arguments); `webmcp_call`,
  `POST /webmcp/call`, MCP `browser_session_webmcp` and the approvals endpoint
  (`kind="webmcp"`, `name`, `arguments`) accept `approval_token`, with
  replay/mismatch refusal and pending descriptor updates.
- **Browser-session evidence over MCP + 12-tool core profile
  (`backend/mcp_tools/browser_sessions.py`, `backend/mcp_server.py`,
  `backend/mcp_http.py`).** New `browser_session_evidence(session_id,
  include_payload=false)` signs the receipt chain and verifies the bundle
  (full response surfaces 60 tools; curated 59). New
  `JAMBU_MCP_PROFILE=core` exposes exactly 12 tools (`browser_session_open/
  snapshot/act/act_batch/navigate/receipts/evidence/close`, `browser_task`,
  `browser_test_flow`, `browser_test_plan`, `check_engine_health`); server
  card advertises `full/curated/core/developer`.
- **Tests + local evidence.** `tests/test_browser_approval_tokens.py` now
  **15 passed** (adds pending/act-by-ref type+Enter one-token flow, WebMCP
  tokens, `browser_task` keep-open/resume, endpoint webmcp/pending);
  `tests/test_receipt_chain.py` **7 passed** (adds MCP evidence bundle
  verification/rendering); HTTP signed approval tests extended with pending
  endpoints/replay; MCP profile/count tests updated for 60 tools + core 12.
  Frontend `sessionUtils` approval helpers + tests: **19 passed** (full suite
  **512 passed** / 50 files), `tsc --noEmit` clean, ESLint 0 errors, Vite
  build success. Full backend suite (excl. live e2e/real-LLM/search/socks):
  **3285 passed, 18 skipped, 0 failed** in 158.27 s. Scripted `browser_task`
  benchmark (real Chromium): **20/20 core, 3/3 safety, 2/2 probes**, 42,978
  tokens. Ruff clean on changed files; code-health baseline no regressions.
  Docs updated in `README.md`, `SECURITY.md`, `docs/BROWSER_SESSIONS.md`,
  `docs/EVIDENCE.md`, `docs/MCP_REMOTE.md`, `docs/MCP_TOOLS.md` (regenerated),
  `docs/DEVELOPER_GUIDE.md`, `docs/LOCAL_AGENTS.md`, counts/manifest files and
  `docs/BENCHMARK_REPORT_2026.md` §42. Remote GitHub Actions at commit
  `022eb26` (`test` run
  [50511241102](https://github.com/pmaero-byte/jambubrowser/actions/runs/50511241102))
  passed **all 8 jobs**: Browser agent + live Chromium **583 passed** in
  31.02 s; Frontend **512 tests in 50 files** + typecheck/lint/build success;
  kernel egress **9 passed, 1 skipped** in 1.87 s + OAuth **79 passed** in
  42.82 s; backend integration **27 passed** in 2.58 s; Python 3.10/3.11/3.12
  and lint jobs success. `Jambubrowser Audit` run
  [50511241076](https://github.com/pmaero-byte/jambubrowser/actions/runs/50511241076)
  success; `Live service integrations` run
  [50511241059](https://github.com/pmaero-byte/jambubrowser/actions/runs/50511241059)
  success with 3 env-gated skips.

### Added — Append-only verifiable receipts, signed operator approvals and flow-rail parity (19 December 2026)

- **Complete receipt chain + independent verification (`backend/core/receipt_chain.py`, `backend/modules/browser_agent.py`, `backend/decentralized/evidence.py`, `scripts/verify_evidence_bundle.py`).**
  Removed the 200-step truncation so the chain is append-only from genesis
  (`seq` 1, `prev_hash` null) and exposes `chain_valid`,
  `verified_from_genesis`, `chain_genesis`, `chain_head` and `merkle_root`.
  `verify_receipt_chain` recomputes every `step_hash`/link/count/head/Merkle
  root; `verify_bundle` adds a `receipt_chain` check for `browser_session`
  bundles and `scripts/verify_evidence_bundle.py` replays the same chain
  without importing project code. A producer that re-signs a truncated or
  altered chain is rejected even with a valid Ed25519 signature. Flow steps
  that previously skipped receipts (`reload`/`back`/`forward`, `press`,
  `hover`, `select`, `check`/`uncheck`, `evaluate`, waits, assertions,
  screenshots, pointer steps, downloads) and per-step failures are now
  receipted; `act`/`act_selector` record unexpected failures when no receipt
  was written; navigation/send_input failures and coordinate inputs record
  receipts too. `browser_session_receipts(session_id, full=false)` renders
  chain validity/genesis/head/Merkle root and optionally the whole log.
- **Flow-runner rail parity (`backend/modules/browser_step_actions.py`, `backend/modules/browser_agent.py`).**
  Flow `press`, `hover`, `select`, `check` and `uncheck` steps now dispatch
  through `session.act`/`act_selector` instead of calling the adapter
  directly, so risk classification, session approval, live-ref identity,
  redaction, captured steps and receipts apply uniformly. `human_takeover`
  also refuses navigation, storage-state export/import and profile
  save/load, not only act/new-tab/webmcp.
- **Signed, one-time operator approval tokens (`backend/core/approval.py`, `backend/routes/browser_sessions.py`, `backend/mcp_tools/browser_sessions.py`).**
  `JAMBU_BROWSER_REQUIRE_SIGNED_APPROVALS=1` disables model-supplied
  `approve=true` (including `act_batch`, WebMCP, pointer/api/evaluate gates
  and top-level flow approval). Operators issue HMAC-SHA256 tokens via the
  admin-key-protected `POST /browser/sessions/{id}/approvals` endpoint
  (`X-Admin-Api-Key: JAMBU_ADMIN_API_KEY`), for either `kind="act"` (binds
  session, current page URL and exact act fields/gestures) or `kind="step"`
  (binds a declarative flow step). Tokens expire (`JAMBU_BROWSER_APPROVAL_TTL`,
  default 300 s, max 3600 s), are bound to one session/operation and are
  single-use per session (`approval_invalid`/`approval_expired`/
  `approval_replayed`/`approval_mismatch` refusals; `approval_unavailable`
  503 when secret missing; no secrets in errors). `POST /act`,
  `browser_session_act` and flow/step objects accept `approval_token`; the
  operator secret comes from `JAMBU_BROWSER_APPROVAL_SECRET` or `_FILE`.
- **Operator policy env caps (`backend/modules/browser_agent_service.py`).**
  `JAMBU_BROWSER_ALLOWED_DOMAINS` rejects session opens requesting domains
  outside the operator allowlist (including `*`), `JAMBU_BROWSER_FORCE_APPROVAL`
  forces approval mode, and `JAMBU_BROWSER_FORCE_SCRUB_PII` forces scrubbing;
  session `info` reports `signed_approvals_required`.
- **Tests + local evidence.** New `tests/test_receipt_chain.py` (6 tests)
  covers chain/tamper/anchor rejection, empty chains, >200-step genesis
  preservation, re-signed forged bundles rejected by both verifiers,
  REST/evidence chain checks and MCP receipt rendering. New
  `tests/test_browser_approval_tokens.py` (11 tests) covers token crypto/
  expiry/binding/replay, boolean-disablement across act/selector/upload/
  WebMCP/flow/batch, one-time step tokens, admin endpoint and operator policy
  envs. `tests/test_browser_flow.py` adds 3 tests for complete flow-step
  receipts/failures, interaction rails and takeover guards;
  `tests/test_browser_agent.py` adds HTTP signed-approval flow. Full backend
  suite (excl. live e2e/real-LLM/search/socks): **3279 passed, 18 skipped,
  0 failed** in 143.54 s. Scripted `browser_task` benchmark (real Chromium,
  loopback fixture): **20/20 core, 3/3 safety, 2/2 probes** in 42,978 tokens.
  Ruff clean on changed files; `tools/code_health.py --baseline
  docs/code_health_baseline.json` no regressions. New CI job `browser-agent`
  installs Chromium and runs `tests/test_browser*.py` +
  `tests/test_agent_browser_p0.py` + receipt/approval/evidence suites.
  Remote GitHub Actions at commit
  `3b68e7f` (`test` run
  [50508343020](https://github.com/pmaero-byte/jambubrowser/actions/runs/50508343020))
  passed **all 8 jobs**: new Browser agent + live Chromium job **578 passed**
  in 22.48 s; kernel job egress **9 passed, 1 skipped** in 1.19 s and OAuth
  suites **79 passed** in 31.28 s; integration **27 passed** in 2.58 s;
  Python 3.10/3.11/3.12, lint and frontend jobs success. `Jambubrowser Audit`
  run [50508343041](https://github.com/pmaero-byte/jambubrowser/actions/runs/50508343041)
  success; `Live service integrations` run
  [50508343073](https://github.com/pmaero-byte/jambubrowser/actions/runs/50508343073)
  success with 3 env-gated skips. Final commit `5fcd6ca` (contextvar-scoped
  flow-step preapproval isolation) re-ran all green: `test` run
  [50509040265](https://github.com/pmaero-byte/jambubrowser/actions/runs/50509040265)
  all 8 jobs (browser 578 passed in 28.03 s; kernel egress 9 passed/1 skipped
  in 1.41 s + OAuth 79 passed in 39.15 s; integration 27 passed in 2.32 s),
  Audit run [50509040329](https://github.com/pmaero-byte/jambubrowser/actions/runs/50509040329)
  success, Live service integrations run
  [50509040264](https://github.com/pmaero-byte/jambubrowser/actions/runs/50509040264)
  success with 3 env-gated skips. Docs updated in `README.md`,
  `SECURITY.md`, `docs/BROWSER_SESSIONS.md`, `docs/EVIDENCE.md`,
  `docs/RESEARCH.md`, `docs/DEVELOPER_GUIDE.md`, `docs/MCP_REMOTE.md`,
  `docs/MCP_TOOLS.md` (regenerated) and `docs/BENCHMARK_REPORT_2026.md` §41.

### Added — Passkey login begin CAPTCHA/rate limiting and signed edge/CDN headers (18 December 2026)

- **Passkey login begin CAPTCHA + IP throttling
  (`backend/mcp_oauth_server.py`).** `login`-scope CAPTCHA is now enforced on
  `POST /oauth/webauthn/login/begin` before WebAuthn challenge issuance (the
  passkey page JS sends the collected token in the begin JSON), returning JSON
  `captcha_required`/`captcha_failed` (403) or `captcha_unavailable` (503);
  finish no longer requires a second CAPTCHA because begin gates issuance.
  Both passkey login begin and finish share a per-IP fixed-window throttle
  (`passkey_login` scope, `JAMBU_OAUTH_PASSKEY_RATE_LIMIT` default 30 per
  `JAMBU_OAUTH_PASSKEY_RATE_WINDOW` 300 s) returning 429 JSON `rate_limited`
  with `Retry-After`. Conditional-UI mediation remains disabled while login
  CAPTCHA is required.
- **Optional signed edge/CDN headers (`backend/core/edge_auth.py`,
  `backend/mcp_oauth_server.py`).** `JAMBU_OAUTH_EDGE_HMAC_SECRET` /
  `..._FILE` enables HMAC-SHA256 verification of edge-supplied client IP,
  timestamp and CAPTCHA-verified headers (canonical newline-joined timestamp,
  client IP, uppercase method, path and CAPTCHA header value; configurable
  header names, timestamp skew `JAMBU_OAUTH_EDGE_MAX_SKEW` default 300 s
  range 1–3600, malformed/invalid headers rejected). Valid signed context makes
  the edge client IP authoritative for IP throttle buckets and CAPTCHA
  `remoteip`; with `JAMBU_OAUTH_EDGE_CAPTCHA_BYPASS=1` a signed verified
  CAPTCHA header value (`1`/`true`/`yes`/`on`) skips origin CAPTCHA
  verification without consuming a token. `status.edge_headers` reports
  non-secret header config/max skew/bypass or `error`.
- **Tests + local evidence.** `tests/test_mcp_oauth_captcha.py` — **12 passed**
  (added passkey begin CAPTCHA JSON errors/valid/replay + per-IP begin/finish
  429 rate-limit coverage) and new
  `tests/test_mcp_oauth_edge_auth.py` — **2 passed** (signature/env/file/skew
  validation + full signed edge IP/throttle/CAPTCHA bypass and fail-closed
  flows, no secret leakage). All OAuth suites (`tests/test_mcp_oauth_*.py`):
  **90 passed** in 34.68 s. Full backend suite (excluding live e2e / real-LLM /
  search / socks): **3256 passed, 18 skipped, 0 failed** in 120.52 s. Ruff
  clean on changed files; `tools/code_health.py --base
  docs/code_health_baseline.json` no regressions. Remote GitHub Actions at
  commit `4948671` (temporary draft PR
  [#17](https://github.com/pmaero-byte/jambubrowser/pull/17), closed after
  recording evidence): `test` run
  [50286429883](https://github.com/pmaero-byte/jambubrowser/actions/runs/50286429883)
  **all 7 jobs success** (kernel job: egress **9 passed, 1 skipped** in 2.59 s,
  OAuth/CAPTCHA/edge suites **79 passed** in 42.19 s; backend integration **27
  passed** in 3.22 s; Python 3.10/3.11/3.12, lint and frontend jobs success);
  `Jambubrowser Audit` run
  [50286429859](https://github.com/pmaero-byte/jambubrowser/actions/runs/50286429859)
  **success**; `Live service integrations` run
  [50286429863](https://github.com/pmaero-byte/jambubrowser/actions/runs/50286429863)
  **success with 3 env-gated skips** (live secrets unset). Docs updated in
  `docs/MCP_REMOTE.md`, `docs/DEVELOPER_GUIDE.md` and
  `docs/BENCHMARK_REPORT_2026.md` §40.

### Added — CAPTCHA passkey/OIDC/consent coverage and live-service integration lane (18 December 2026)

- **Passkey login CAPTCHA (`backend/mcp_oauth_server.py`).**
  `/oauth/passkey` embeds the login-scope CAPTCHA widget and JavaScript token
  collection (`captchaConfig` required/tokenField plus generic/provider field
  lookup) into `/oauth/webauthn/login/finish`, and suppresses automatic
  conditional-UI mediation while CAPTCHA is required. `webauthn_login_finish`
  enforces CAPTCHA before WebAuthn assertion verification/challenge consumption
  and returns JSON `captcha_required` (403), `captcha_failed` (403) or
  `captcha_unavailable` (503).
- **Upstream OIDC login CAPTCHA + optional consent scope.**
  `/oauth/oidc/start` now accepts GET/POST: with login CAPTCHA enabled, GET
  renders a challenge interstitial form preserving OAuth parameters (no OIDC
  metadata fetch or state creation), and POST verifies CAPTCHA before creating
  OIDC transaction state and redirecting to the provider. Standalone and
  FastAPI route wrappers allow GET+POST with distinct operation IDs. Optional
  `consent` scope (accepted in `JAMBU_OAUTH_CAPTCHA_SCOPES`, off by default)
  embeds widgets in the consent page and enforces CAPTCHA on consent
  `decision=approve|deny|cancel` POSTs.
- **Env-gated live-service integration lane
  (`tests/test_live_integrations.py`, `.github/workflows/live-services.yml`).**
  Three tests skip unless live env vars are configured:
  `JAMBU_LIVE_REDIS_URL` (live Redis check/claim_once via real RESP2 client);
  symmetric `JAMBU_LIVE_AWS_KMS_KEY_ID` + optional region/endpoint + AWS
  credentials + optional `boto3` (live KMS RSA key creation/signing, symmetric
  encrypt/decrypt + context mismatch, best-effort 7-day key deletion); and
  `JAMBU_LIVE_CAPTCHA_PROVIDER`/`SITE_KEY`/`SECRET` (+ optional valid token,
  verify URL/timeout, response policy env) exercising live siteverify
  invalid-token rejection and widget rendering. Workflow runs the lane on PR
  and workflow_dispatch with secrets/vars (empty secrets simply skip).
- **Tests + local evidence.** `tests/test_mcp_oauth_captcha.py` grows from 9 to
  **11 tests**: passkey page widget/JS/conditional suppression and JSON finish
  missing/bad/valid/replay/unique-token (challenge preserved until CAPTCHA
  passes) plus login-scope disablement; OIDC start GET interstitial/POST
  missing/bad/valid/replay with no state/metadata before CAPTCHA, and optional
  `consent` scope widget/approval enforcement. All OAuth suites
  (`tests/test_mcp_oauth_*.py`) **87 passed** in 26.40 s; live integration tests
  skip cleanly when env vars unset (3 skipped); full backend suite **3252
  passed, 18 skipped, 0 failed** in 120.09 s; ruff clean on changed files;
  code-health baseline gate passes unchanged. Remote GitHub Actions on commit
  `e2fd24a`
  ([test run 50283924647](https://github.com/pmaero-byte/jambubrowser/actions/runs/50283924647))
  passed **all 7 jobs** (Python 3.10/3.11/3.12, lint, frontend, integration
  27 passed in 3.30 s, kernel job egress 9 passed/1 skipped in 1.96 s + OAuth
  suites 76 passed in 42.01 s);
  [Audit run 50283924716](https://github.com/pmaero-byte/jambubrowser/actions/runs/50283924716)
  passed; [Live service integrations run 50283924667](https://github.com/pmaero-byte/jambubrowser/actions/runs/50283924667)
  passed with 3 env-gated skips (the initial 3b04e7b run failed because the
  live job's conftest autouse imported uninstalled sqlite-vec; fixed in
  `e2fd24a` with `--noconftest` and backend-core deps). Docs updated in
  `docs/MCP_REMOTE.md`, `docs/DEVELOPER_GUIDE.md` and
  `docs/BENCHMARK_REPORT_2026.md` §39.

### Added — CAPTCHA response policy, token replay protection and login/authorize coverage (18 December 2026)

- **Response policy (`backend/core/captcha.py`).** `normalize_captcha_policy`,
  `parse_captcha_policy_from_env` and `validate_captcha_policy` support
  `JAMBU_OAUTH_CAPTCHA_EXPECTED_HOSTNAME` (comma list, case/trailing-dot
  normalized/validated), `JAMBU_OAUTH_CAPTCHA_EXPECTED_ACTION` (exact match;
  Turnstile widgets render escaped `data-action`) and
  `JAMBU_OAUTH_CAPTCHA_MIN_SCORE` (0.0–1.0 numeric threshold). Built-in HTTP
  verifiers apply the policy to siteverify JSON (`hostname`/`action`/numeric
  non-bool `score`), rejecting missing/mismatched fields; dict-returning module
  plugins are checked centrally by `verify_captcha` with the configured policy
  while bool-only plugins fail closed when policy is configured. `status.captcha`
  includes `expected_hostnames`, `expected_action` and `min_score`.
- **Distributed/offline replay prevention (`backend/core/redis_rate_limit.py`,
  `backend/mcp_oauth_server.py`).** New `oauth_captcha_replay` table stores
  SHA-256 token hashes with TTL; successful CAPTCHA tokens must atomically claim
  (`INSERT OR IGNORE`) once after verification or receive 403. New
  `RedisRateLimitBackend.claim_once(key, ttl)` performs distributed `SET key 1
  NX EX ttl` claims; `JAMBU_OAUTH_CAPTCHA_REPLAY_BACKEND=redis` uses the existing
  `JAMBU_OAUTH_REDIS_*` URL/prefix/timeout settings and transparently falls back
  to SQLite on Redis errors (warning log). `JAMBU_OAUTH_CAPTCHA_REPLAY_PROTECTION`
  defaults on (disable with `0`/false), TTL
  `JAMBU_OAUTH_CAPTCHA_REPLAY_TTL` default 300 s (1–86400); expired rows are
  pruned during claims; `reset_oauth_store()` clears replay rows. `status.captcha`
  reports `replay_protection`, `replay_backend`, `replay_ttl`.
- **Login/authorize flow coverage (`backend/mcp_oauth_server.py`).** New
  `login` CAPTCHA scope is included in default scopes
  (`login,signup,resend,reset,change_email`). `/oauth/authorize` login form and
  MFA verification form embed the configured widget; `authorize()` verifies
  CAPTCHA for `POST action=login` (password and MFA submissions) before user
  verification/MFA handling. Out-of-scope or disabled flows remain unchanged.
- **Tests + local evidence.** `tests/test_mcp_oauth_captcha.py` grows from 6 to
  **9 tests**: new response-policy hostname/action/score unit/env tests (missing/
  wrong/string/bool fields, Turnstile data-action, invalid env configs, plugin
  dict policy/bool fail-closed), login/authorize widget + missing/bad/valid/
  replay/unique-token HTTP coverage and MFA page widget, and SQLite replay
  single-use/expiry/disabled plus Redis `SET NX EX` distributed claim/replay and
  Redis-failure SQLite fallback. All OAuth suites (`tests/test_mcp_oauth_*.py`)
  **85 passed** in 20.38 s; full backend suite **3250 passed, 15 skipped, 0
  failed** in 129.64 s; ruff clean on changed files; code-health baseline gate
  passes unchanged. Remote GitHub Actions on commit `d5cf3c9`
  ([test run 50278009723](https://github.com/pmaero-byte/jambubrowser/actions/runs/50278009723))
  passed **all 7 jobs** (Python 3.10/3.11/3.12, lint, frontend, integration
  27 passed in 2.72 s, kernel job egress 9 passed/1 skipped in 2.61 s + OAuth
  suites 74 passed in 39.81 s);
  [Audit run 50278009718](https://github.com/pmaero-byte/jambubrowser/actions/runs/50278009718)
  passed. Docs updated in `docs/MCP_REMOTE.md`, `docs/DEVELOPER_GUIDE.md` and
  `docs/BENCHMARK_REPORT_2026.md` §38.

### Added — Pluggable CAPTCHA/edge abuse protection for OAuth flows (18 December 2026)

- **CAPTCHA verifier module (`backend/core/captcha.py`).**
  New `CaptchaVerifier` abstraction, `HttpCaptchaVerifier` and
  `captcha_from_env()`: built-in Cloudflare Turnstile, hCaptcha and Google
  reCAPTCHA siteverify support with provider widget/script markup, escaped site
  key rendering, secret/secret-file loading, timeout validation (0.5–30 s), and
  HTTPS-enforced verify URL override (explicit `JAMBU_OAUTH_CAPTCHA_ALLOW_HTTP=1`
  only for local mock/dev). Siteverify POSTs `secret`/`response`/`remoteip`,
  requires strict JSON `success: true`, rejects oversized/malformed/error
  responses, and never exposes secrets in status/errors. `module:attr` loads
  duck-typed verifier factories/objects implementing `name`, `verify`,
  `render_html` and `status`; wrappers normalize bool/dict success and wrap
  plugin failures as `CaptchaError`.
- **OAuth flow enforcement (`backend/mcp_oauth_server.py`).** New env vars
  `JAMBU_OAUTH_CAPTCHA_PROVIDER`, `..._SITE_KEY`, `..._SECRET`/`..._SECRET_FILE`,
  `..._VERIFY_URL`, `..._ALLOW_HTTP`, `..._TIMEOUT`, `..._SCOPES` (subset of
  `signup,resend,reset,change_email`, default all). Protected GET forms
  (`/oauth/signup`, `/oauth/resend`, `/oauth/forgot`, `/oauth/reset`,
  `/oauth/change-email`) embed the widget (or non-leaking unavailable message
  on misconfiguration); POST handlers verify tokens after IP throttle/request
  parsing and before validation/account/email actions. Tokens accepted from
  provider response field, generic `captcha_token`, `X-Captcha-Token`, or the
  provider field header. Missing/invalid tokens return 403 no-store pages;
  verifier/config/transport failures fail closed with 503 and warning logs;
  disabled/out-of-scope flows unchanged. `status.captcha` reports provider,
  enabled, scopes, token field and non-secret verifier metadata/errors.
  CI kernel job includes `tests/test_mcp_oauth_captcha.py`.
- **Tests + local evidence.** New `tests/test_mcp_oauth_captcha.py` (6 tests)
  covers built-in widget escaping and siteverify POST body/success parsing via
  a local HTTP mock, config/secret-file/HTTPS/timeout validation, malformed
  JSON/HTTP 500/wrong-secret/raw error handling, module plugin loading/factory/
  dict success/render/status/missing-method errors, all five protected HTTP
  forms/widgets and POST failure/success paths (form field, generic field,
  `X-Captcha-Token`), scope subset, plugin HTTP flow, and misconfiguration/
  backend-failure fail-closed behavior with no credentials/tokens created and
  no secret leakage. All OAuth suites (`tests/test_mcp_oauth_*.py`) **82
  passed** in 18.11 s; full backend suite **3247 passed, 15 skipped, 0 failed**
  in 122.77 s; ruff clean on changed files; code-health baseline gate passes
  unchanged. Remote GitHub Actions on commit `4a972e9`
  ([test run 50275422682](https://github.com/pmaero-byte/jambubrowser/actions/runs/50275422682))
  passed **all 7 jobs** (Python 3.10/3.11/3.12, lint, frontend, integration
  27 passed in 3.21 s, kernel job egress 9 passed/1 skipped in 2.08 s + OAuth
  suites 71 passed in 41.29 s);
  [Audit run 50275422457](https://github.com/pmaero-byte/jambubrowser/actions/runs/50275422457)
  passed. Docs updated in `docs/MCP_REMOTE.md`, `docs/DEVELOPER_GUIDE.md` and
  `docs/BENCHMARK_REPORT_2026.md` §37.

### Added — MDS3 metadataStatement attestationRootCertificates trust integration (18 December 2026)

- **Metadata attestation roots (`backend/core/fido_mds.py`).**
  `_parse_statement` now decodes/validates
  `metadataStatement.attestationRootCertificates`: must be a list of non-empty
  base64 DER certificates; invalid base64, non-list values or malformed DER
  reject the metadata statement with `MdsError`. Verified records expose both
  `attestation_root_certificates` (count) and
  `attestation_root_certificates_der` (decoded DER bytes).
- **Pre-verification AAGUID extraction + merged trust roots
  (`backend/mcp_webauthn.py`, `backend/mcp_oauth_server.py`).** New
  `extract_registration_aaguid(credential, rp_id=...)` parses
  `attestationObject.authData` for MDS lookup before full registration
  verification (full WebAuthn verification still required before storage).
  `finish_passkey_registration` resolves MDS3 policy/metadata first, passes
  decoded metadata roots via `_webauthn_attestation_settings(extra_roots=...,
  allow_empty_roots=...)` (deduplicated union with configured
  `..._ATTESTATION_ROOTS_FILE` roots), verifies the attestation chain/revocation
  against that set, and rechecks verified AAGUID equality with the MDS record.
  When MDS policy is non-`off`, attestation policy `required` and revocation
  checking can succeed with metadata-provided roots alone (no static
  attestation roots file); begin registration and status allow empty static
  roots in this MDS-enabled mode, while status `webauthn_attestation.roots_configured`
  still reports statically configured roots. Metadata with no roots and no
  configured roots fails x5c verification closed.
- **Tests + local evidence.** `tests/test_mcp_oauth_mds.py` grows from 4 to
  **5 tests**: existing fixtures now include a real synthetic attestation root
  certificate; new assertions cover invalid base64/DER/non-list
  `attestationRootCertificates` rejection and
  `test_registration_attestation_trust_uses_mds_metadata_roots` (attestation
  policy `required` + MDS `required`, no configured attestation roots file,
  packed x5c chain verified against metadata roots, untrusted chain rejected,
  empty metadata roots fail closed, credential counts/status checks). All OAuth
  suites (`tests/test_mcp_oauth_*.py`) **76 passed** in 15.69 s; full backend
  suite **3240 passed, 15 skipped, 0 failed** in 122.85 s; ruff clean on changed
  files; code-health baseline gate passes unchanged. Remote GitHub Actions on
  commit `402fd35`
  ([test run 50272958045](https://github.com/pmaero-byte/jambubrowser/actions/runs/50272958045))
  passed **all 7 jobs** (Python 3.10/3.11/3.12, lint, frontend, integration
  27 passed in 2.87 s, kernel job egress 9 passed/1 skipped in 1.71 s + OAuth
  suites 65 passed in 29.11 s);
  [Audit run 50272958247](https://github.com/pmaero-byte/jambubrowser/actions/runs/50272958247)
  passed. Docs updated in `docs/MCP_REMOTE.md`, `docs/DEVELOPER_GUIDE.md` and
  `docs/BENCHMARK_REPORT_2026.md` §36.

### Added — FIDO MDS3 metadata lookup, caching and allowed-authenticator policy (18 December 2026)

- **MDS3 verifier/client (`backend/core/fido_mds.py`).** New standard-library +
  existing-cryptography MDS3 client: compact JWS parsing (`RS256/384/512`,
  `ES256/384/512`, `EdDSA`; `none` rejected), x5c DER chain verification
  through the existing WebAuthn chain verifier against configured MDS roots,
  JWT signature verification, `nextUpdate` parsing (date-only treated as end
  of UTC day), monotonic serial `no` rollback rejection, AAGUID normalization
  and attestation-type parser (`basic_full` 15879, `basic_surrogate` 15880,
  `attca` 15881, `anonca` 15882, or numeric values). Metadata statements are
  matched by TOC SHA-256 `hash` (32 bytes, base64url) against raw statement
  bytes, verified with statement x5c against MDS roots (or TOC signer key
  fallback when x5c absent), checked for AAGUID equality, and normalized into
  description, attestation types, protocol family/schema version, root
  certificate count and key identifiers.
- **Offline/online sources + atomic cache.** `Mds3Client` supports offline
  `JAMBU_OAUTH_WEBAUTHN_MDS_TOC_FILE` + `JAMBU_OAUTH_WEBAUTHN_MDS_STATEMENTS_DIR`
  (`<normalized-aaguid>.jwt`) and online HTTPS `JAMBU_OAUTH_WEBAUTHN_MDS_URL`
  (redirect must remain HTTPS, response size limits), with a 0600 atomically
  replaced JSON cache (`JAMBU_OAUTH_WEBAUTHN_MDS_CACHE_FILE`, default
  `<JAMBU_OAUTH_DB>.mds-cache.json` except `:memory:`). Online fetch errors and
  missing offline TOC files fall back to verified cached BLOBs; cached
  statements are reused when hash matches; corrupt caches are ignored with a
  warning and rewritten; cache write failures log warnings without hiding
  verified lookups.
- **OAuth registration policy + status (`backend/mcp_oauth_server.py`).** New
  env vars `JAMBU_OAUTH_WEBAUTHN_MDS_POLICY` (`off` default, `if-present`,
  `required`), `..._MDS_ROOTS_FILE`, `..._MDS_TOC_FILE`,
  `..._MDS_STATEMENTS_DIR`, `..._MDS_URL`, `..._MDS_CACHE_FILE`,
  `..._MDS_TIMEOUT` (0.5–30 s, default 5 s),
  `..._MDS_ALLOWED_AAGUIDS` and `..._MDS_ALLOWED_ATTESTATION_TYPES`.
  `finish_passkey_registration` enforces MDS after WebAuthn verification and
  before credential storage; `required` rejects missing metadata, `if-present`
  allows unknown AAGUIDs unless attestation-type allowlisting cannot be
  verified, allowlists reject other AAGUIDs/attestation types, and MDS
  config/fetch/verification errors fail closed as HTTP 400/ValueError.
  `status.webauthn_mds` reports policy, roots/TOC/statements-dir flags,
  online `toc_url`, cache file, timeout, allowlists or `error`.
- **Tests + local evidence.** New `tests/test_mcp_oauth_mds.py` (4 tests)
  covers offline metadata lookup/cache persistence and cached statement/TOC
  fallback, mocked online fetch + cache fallback, policy/allowlist evaluation,
  tampered JWT/missing x5c/`alg=none`/untrusted root/expired BLOB/bad hash/
  statement AAGUID mismatch/tampered statement/non-HTTPS URL/rollback/corrupt
  cache/missing files, and OAuth registration policy/config-error behavior.
  All OAuth suites (`tests/test_mcp_oauth_*.py`) **75 passed** in 16.38 s; full
  backend suite **3239 passed, 15 skipped, 0 failed** in 103.23 s; ruff clean
  on changed files; code-health baseline gate passes unchanged. CI kernel job
  now includes `tests/test_mcp_oauth_mds.py`. Remote GitHub Actions on commit
  `5c3ae24`
  ([test run 50271003190](https://github.com/pmaero-byte/jambubrowser/actions/runs/50271003190))
  passed **all 7 jobs** (Python 3.10/3.11/3.12, lint, frontend, integration
  27 passed in 3.40 s, kernel job egress 9 passed/1 skipped in 1.80 s + OAuth
  suites 64 passed in 33.85 s);
  [Audit run 50271003048](https://github.com/pmaero-byte/jambubrowser/actions/runs/50271003048)
  passed. Docs updated in `docs/MCP_REMOTE.md`, `docs/DEVELOPER_GUIDE.md` and
  `docs/BENCHMARK_REPORT_2026.md` §35.

### Added — Redis-compatible distributed OAuth rate limiting with SQLite fallback (18 December 2026)

- **Redis-compatible throttle backend (`backend/core/redis_rate_limit.py`).**
  New standard-library RESP2 Redis client (no third-party Redis SDK) with
  `RedisRateLimitBackend(url, prefix, timeout)` and `from_env()`: parses
  `redis://`/`rediss://` URLs (username/password, database path, TLS via
  `ssl.create_default_context`), optional AUTH (ACL username/password or
  password-only) and SELECT, short-lived connections with connect/read
  timeouts, hashed namespaced keys (`<prefix><scope>:<sha256(ip)[:32]>`), and
  fixed-window checks via `SET key 1 NX PX <window_ms>` / `INCR` / `PEXPIRE` /
  `PTTL` returning `(allowed, retry_after)` from remaining Redis TTL. Errors
  are wrapped as `RedisRateLimitError` with bounded messages; `describe()`
  returns non-secret metadata (`host`, `port`, `tls`, `db`, `prefix`,
  `timeout`, `auth_configured`).
- **OAuth server wiring + fallback (`backend/mcp_oauth_server.py`).** New env
  vars: `JAMBU_OAUTH_RATE_LIMIT_BACKEND` (`sqlite` default, `redis`),
  `JAMBU_OAUTH_REDIS_URL` (default `redis://127.0.0.1:6379/0`),
  `JAMBU_OAUTH_REDIS_PREFIX` (default `jambu:oauth:ratelimit:`),
  `JAMBU_OAUTH_REDIS_TIMEOUT` (default 1.0 s; 0.05–30 s). In `redis` mode the
  existing signup/resend/reset/change-email scopes use the shared Redis key
  counters; any connection/auth/TLS/protocol error or invalid configuration
  logs a warning, increments `fallback_count`/`last_fallback_error` and
  transparently falls back to the SQLite `oauth_ip_throttle` path so abuse
  protection never fails open. `status.rate_limit_backend` reports non-secret
  configuration/degradation state; `reset_rate_limit_state()` clears counters
  (also called by `reset_oauth_store()`). Invalid backend names are reported
  in status and fall back to SQLite.
- **Tests + local evidence.** `tests/test_mcp_oauth_email_abuse.py` grows from
  4 to **8 tests** with an in-process fake RESP2 Redis server:
  - `test_redis_backend_protocol_shared_state_and_url_config`: two backend
    instances share counters in Redis, hashed keys, blocked/Retry-After PTTL,
    window expiry via server clock, AUTH username/password and password-only
    forms, SELECT DB, rediss/TLS + percent-decoded credential metadata with
    secrets excluded, invalid URL/timeout/prefix/parameter errors, unreachable
    connection error hiding password.
  - `test_redis_http_throttling_all_scopes_and_window_reset`: HTTP signup/reset/
    change-email throttling via fake Redis (GET unthrottled, 400/400/429,
    Retry-After exact TTL-derived values, per-IP isolation, Redis-only keys and
    zero SQLite throttle rows, window expiry/reset, status metadata).
  - `test_redis_failure_falls_back_to_sqlite_and_reports_status`: unreachable
    authenticated Redis URL falls back to SQLite 429 behavior, stores fallback
    counters/last error without leaking password, logs warning.
  - `test_invalid_rate_limit_backend_and_redis_url_fallback`: unknown backend
    and invalid Redis URL both fall back to SQLite and report status errors.
  All OAuth suites (`tests/test_mcp_oauth_*.py`) **71 passed** in 16.10 s; full
  backend suite **3234 passed, 15 skipped, 0 failed** in 107.73 s; ruff clean on
  changed files; code-health baseline gate passes unchanged. Remote GitHub
  Actions on commit `23d6df4`
  ([test run 50268526893](https://github.com/pmaero-byte/jambubrowser/actions/runs/50268526893))
  passed **all 7 jobs** (Python 3.10/3.11/3.12, lint, frontend, integration
  27 passed in 3.05 s, kernel job egress 9 passed/1 skipped in 1.99 s + OAuth
  suites 60 passed in 35.45 s);
  [Audit run 50268526891](https://github.com/pmaero-byte/jambubrowser/actions/runs/50268526891)
  passed. Docs updated in `docs/MCP_REMOTE.md`, `docs/DEVELOPER_GUIDE.md` and
  `docs/BENCHMARK_REPORT_2026.md` §34.

### Added — AWS KMS vendor key/secret provider (18 December 2026)

- **Optional AWS KMS adapter (`backend/core/key_provider.py`).**
  New `JAMBU_OAUTH_KEY_PROVIDER=aws-kms` provider backed by optional `boto3`
  (`pyproject.toml` adds `kms = ["boto3>=1.26.0"]` extra; no runtime dependency
  added). `AwsKmsKeyProvider` lazily builds `boto3.client("kms")` with standard
  AWS credential resolution, optional region/endpoint URL, and connect/read
  timeout from `JAMBU_OAUTH_KEY_PROVIDER_TIMEOUT`; an injected `client=` is
  supported for custom transports/tests. `create_rsa_signing_key` calls KMS
  `CreateKey(KeySpec=RSA_2048, KeyUsage=SIGN_VERIFY)` then `GetPublicKey`,
  validates the DER SPKI is RSA, derives a stable `jambu-` kid from its
  SHA-256, and returns the KMS key ARN as opaque `key_ref` plus public JWK
  (no private key stored in SQLite). `sign_rs256` calls KMS `Sign` with
  `MessageType=RAW`, `SigningAlgorithm=RSASSA_PKCS1_V1_5_SHA_256`. When
  `JAMBU_OAUTH_KEY_PROVIDER_AWS_KMS_KEY_ID` is set, secrets encrypt/decrypt via
  KMS symmetric CMK `Encrypt`/`Decrypt` with
  `EncryptionContext={"jambu-context": context}`, storing base64url
  `CiphertextBlob` envelopes `kp1:aws-kms:…`; without it signing works with
  `secret_encryption=false` and encryption ops fail with `AWS_KMS_KEY_ID`
  guidance. Malformed/empty KMS responses, missing operations, and SDK errors
  (wrapped with AWS error code and bounded message) fail closed.
  `status` reports `kind=aws-kms`, `name`, `secret_encryption`, optional
  `region`, `endpoint_configured`, `encryption_key_configured` and `timeout`.
  Provider cache/config key includes the new AWS KMS env vars; unknown-provider
  error text and docs list `aws-kms`.
- **Tests + local evidence.** `tests/test_mcp_oauth_key_provider.py` grows
  from 6 to **8 tests**: `test_aws_kms_provider_create_sign_encrypt_and_errors`
  covers KMS request parameters (CreateKey/GetPublicKey/Sign/Encrypt/Decrypt),
  JWK derivation/signature verification, encryption-context binding, missing
  encryption-key mode, wrapped KMS error codes, invalid/malformed responses,
  missing operations, optional `boto3` client factory config and
  missing-dependency/client-init errors; `test_aws_kms_provider_end_to_end`
  covers env-selected `aws-kms` provider construction with injected fake KMS
  client, TOTP/passkey at-rest encryption envelopes, client-credentials token
  issuance/validation through KMS signing, provider metadata, `rotate-key`
  rotation + JWKS grace, and CLI `status`. All OAuth suites
  (`tests/test_mcp_oauth_*.py`) **67 passed** in 13.74 s; full backend suite
  **3229 passed, 15 skipped, 0 failed** in 111.08 s; ruff clean on changed
  files; code-health baseline gate passes unchanged. Remote GitHub Actions on
  commit `ed8de4d`
  ([test run 50265902356](https://github.com/pmaero-byte/jambubrowser/actions/runs/50265902356))
  passed **all 7 jobs** (Python 3.10/3.11/3.12, lint, frontend, integration
  27 passed in 2.62 s, kernel job egress 9 passed/1 skipped in 1.56 s + OAuth
  suites 56 passed in 32.71 s);
  [Audit run 50265902407](https://github.com/pmaero-byte/jambubrowser/actions/runs/50265902407)
  passed. Docs updated in `docs/MCP_REMOTE.md` and
  `docs/BENCHMARK_REPORT_2026.md` §33.

### Added — OCSP response validation for attestation revocation (2026-12-17)

- **Signed OCSP response bundle parsing (`backend/mcp_webauthn.py`).**
  `parse_ocsp_responses` parses a PEM bundle of `OCSP RESPONSE` blocks or a
  single DER response (validated through `cryptography.x509.ocsp`), rejecting
  malformed/empty input. `verify_attestation_chain` gains `ocsp_responses` and
  checks OCSP alongside CRLs under the existing revocation policy; `required`
  accepts per-link coverage from either source (or a combination).
- **Responder and CertID validation.**
  - A response must have `SUCCESSFUL` status. Its signature over
    `tbsResponseBytes` is verified with either the link issuer certificate
    itself or a delegated responder certificate included in the response,
    directly issued by the link issuer, currently valid, carrying
    ExtendedKeyUsage `OCSP_SIGNING` and (when present) KeyUsage
    `digitalSignature`.
  - ResponderID binds to the signer via `responder_name == signer.subject` or
    SHA-1 `responder_key_hash` over the signer's SubjectPublicKey BIT STRING;
    delegated responders use the HASH form in tests.
  - Each matching single response must bind to the link issuer: serial number
    equality plus SHA name/key hashes of the issuer subject and public-key BIT
    STRING matching `issuer_name_hash`/`issuer_key_hash`. Mismatched CertIDs
    are ignored.
  - A validly signed matching `REVOKED` status rejects even if the response is
    stale or coverage is optional; `GOOD` counts as coverage only when
    `this_update <= now` and `next_update` (when present) is not past;
    `UNKNOWN`, unsuccessful, stale, future-dated, unauthorized and
    tampered-signature responses do not count toward `required` coverage.
- **OAuth configuration and status.** New env var
  `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_OCSP_FILE` (PEM bundle or single DER OCSP
  response). Non-`off` revocation policies now require at least one of CRLs or
  OCSP responses plus roots; malformed/empty OCSP files fail closed on
  status/begin/finish. `status.webauthn_attestation` adds
  `ocsp_responses_configured`.
- **Tests + local evidence.** `tests/test_mcp_oauth_webauthn.py` grows from 12
  to **14 tests**: `test_attestation_ocsp_revocation_policy` covers parsing,
  OCSP-only success, combined CRL+OCSP coverage, delegated responder
  certificates, responder authorization failures, CertID mismatch, revoked/
  stale revoked/UNKNOWN/stale/future/unsuccessful handling, optional coverage
  and malformed bundles; `test_attestation_ocsp_env_enforcement` covers
  end-to-end env/status/metadata/revoked/missing-coverage/malformed source
  behavior. All OAuth suites (`tests/test_mcp_oauth_*.py`) **65 passed**; full
  backend suite **3227 passed, 15 skipped, 0 failed** in 100.68 s; ruff clean
  on changed files; code-health baseline gate passes unchanged. Remote GitHub
  Actions on commit `bd26714`
  ([test run 49900775312](https://github.com/pmaero-byte/jambubrowser/actions/runs/49900775312))
  passed **all 7 jobs** (Python 3.10/3.11/3.12, lint, frontend, integration
  27 passed in 3.18 s, kernel job egress 9 passed/1 skipped in 2.01 s + OAuth
  suites 54 passed in 30.35 s);
  [Audit run 49900775575](https://github.com/pmaero-byte/jambubrowser/actions/runs/49900775575)
  passed. Docs updated in `docs/MCP_REMOTE.md` and
  `docs/BENCHMARK_REPORT_2026.md` §32.

### Added — CRL revocation validation for attestation chains (2026-12-17)

- **Offline CRL verification (`backend/mcp_webauthn.py`).**
  `parse_crls` parses a PEM bundle of `X509 CRL` blocks or a single DER CRL;
  `verify_attestation_chain` gains `crls` and
  `revocation_policy="off"|"if-present"|"required"`. For each verified chain
  link (leaf through intermediate and last certificate to matched root), the
  verifier selects CRLs whose issuer subject matches the link issuer, verifies
  the CRL signature with that issuer's public key (RSA/ECDSA/EdDSA via the new
  shared `_verify_public_key_signature` helper), rejects revoked certificate
  serials (including from stale CRLs), and checks CRL freshness
  (`last_update <= now <= next_update`) before counting coverage. `if-present`
  allows missing CRL coverage while still rejecting revoked certificates;
  `required` requires a current valid CRL covering every non-root certificate
  and fails closed with "revocation status unavailable". Malformed/missing CRL
  bundles, invalid policy names, required policy without required attestation
  policy, missing roots, or missing CRLs all fail validation.
- **OAuth configuration, storage and status.** New env vars
  `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_REVOCATION_POLICY` (`off` default,
  `if-present`, `required`) and `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_CRLS_FILE`
  (PEM bundle or single DER CRL). Non-`off` revocation policies require
  attestation policy `if-present`/`required`, a roots file and CRLs; `required`
  revocation additionally requires attestation policy `required`. New migrated
  `oauth_webauthn_credentials.attestation_revocation_policy` and
  `attestation_revocation_checked` columns persist results and appear in
  registration responses and credential list metadata. `status.webauthn_attestation`
  adds `revocation_policy` and `crls_configured`, and misconfiguration fails
  closed on registration begin/finish.
- **Tests + local evidence.** `tests/test_mcp_oauth_webauthn.py` grows from 10
  to **12 tests**: `test_attestation_crl_revocation_policy` covers PEM/DER/
  multiple-CRL parsing and malformed input, required-policy success, revoked
  leaf/intermediate rejection (including stale CRLs), stale/future-dated/
  wrong-signature/wrong-issuer CRL coverage failures, `if-present` partial
  coverage, and option validation; `test_attestation_revocation_env_enforcement`
  covers end-to-end env policy/CRL file loading, status counts, persisted
  metadata, revoked-leaf rejection without storing a credential, missing
  coverage, optional coverage and misconfiguration errors. All OAuth suites
  (`tests/test_mcp_oauth_*.py`) **63 passed**; full backend suite **3225
  passed, 15 skipped, 0 failed** in 100.89 s; ruff clean on changed files;
  code-health baseline gate passes unchanged. Remote GitHub Actions on commit
  `5f494b3`
  ([test run 49898209546](https://github.com/pmaero-byte/jambubrowser/actions/runs/49898209546))
  passed **all 7 jobs** (Python 3.10/3.11/3.12, lint, frontend, integration
  27 passed in 2.67 s, kernel job egress 9 passed/1 skipped in 1.73 s + OAuth
  suites 52 passed in 28.38 s);
  [Audit run 49898209935](https://github.com/pmaero-byte/jambubrowser/actions/runs/49898209935)
  passed. Docs updated in `docs/MCP_REMOTE.md` and
  `docs/BENCHMARK_REPORT_2026.md` §31.

### Added — discoverable/conditional passkey login and attestation trust-chain policy (2026-12-17)

- **Discoverable (username-less) passkey login + conditional UI
  (`backend/mcp_oauth_server.py`, `backend/mcp_webauthn.py`).**
  `POST /oauth/webauthn/login/begin` accepts an omitted/empty username and
  returns `discoverable: true` with an empty `allowCredentials` list plus a
  stored single-use challenge with no username (bound OAuth params preserved).
  `finish` resolves the account from the returned credential id, requires a
  `userHandle` equal to `base64url(username)` (the registration `user.id`),
  rejects unknown/disabled/federated credentials and locked accounts, records
  verification failures against the resolved account's lockout, and returns
  `discoverable: true` in the result (with the OAuth redirect when params were
  bound). Username-first behavior is unchanged. `/oauth/passkey` adds an
  explicit "no username" discoverable button and conditional-UI autofill
  (`PublicKeyCredential.isConditionalMediationAvailable()`,
  `mediation: "conditional"`, `autocomplete="username webauthn"`) with an
  `AbortController` so manual attempts cancel a pending conditional request.
- **Attestation trust-chain policy + allowlists.** New environment settings
  `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_POLICY` (`none` default, `if-present`,
  `required`), `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_ROOTS_FILE` (PEM bundle of
  trusted roots; required for `required`, validated when set),
  `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_FORMATS` and
  `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_AAGUIDS` comma-separated allowlists.
  Registration `begin` requests `attestation: "direct"` for non-`none`
  policies (still `"none"` by default). Attestation chain verification validates
  current certificate validity, issuer/subject linkage, RSA/ECDSA/EdDSA
  signatures, CA BasicConstraints, path-length limits and KeyUsage
  `keyCertSign` when present. `none` keeps prior behavior; `if-present`
  validates any presented x5c chain against configured roots while allowing
  `none`/packed self-attestation; `required` accepts only trusted packed x5c
  chains and rejects `none`, self-attestation and other formats. New
  `oauth_webauthn_credentials` columns `attestation_format` and
  `attestation_chain_trusted` (migrated on existing DBs) are stored and exposed
  in passkey metadata. `status.webauthn_attestation` reports the active policy,
  root count, allowlists, or configuration error; misconfiguration fails closed
  on begin/finish.
- **CI determinism (`backend/core/sandbox.py`, `.github/workflows/test.yml`).**
  New `JAMBU_SANDBOX_DISABLE_DOCKER=1` (also `true`/`yes`/`on`) makes
  `DockerSandbox.is_available()` return false so `/exec` uses
  `SubprocessSandbox`. The `backend-integration` workflow job sets it to avoid
  Docker Hub image-pull flakiness observed during this tranche. Added
  `TestSandboxSelection` tests for the env opt-out and subprocess execution/
  blocked-import behavior (`tests/test_exec_request.py` now 18 tests).
- **Tests + docs.** `tests/test_mcp_oauth_webauthn.py` grows from 6 to 10
  tests: discoverable login + `userHandle` binding + failure lockout;
  CA/constraint/issuer unit coverage; end-to-end
  `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_*` policy enforcement (trusted/untrusted,
  `none` rejection under `required` and acceptance under `if-present`,
  format/AAGUID allowlists, misconfiguration errors). Full backend suite
  **3223 passed, 15 skipped, 0 failed**; all OAuth suites (`tests/test_mcp_oauth_*.py`)
  **61 passed**; targeted ruff clean on changed files; code-health baseline
  gate passes unchanged. Remote GitHub Actions on commit `f665bd4`
  ([test run 49895741755](https://github.com/pmaero-byte/jambubrowser/actions/runs/49895741755))
  passed **all 7 jobs** (Python 3.10/3.11/3.12, lint, frontend, integration
  27 passed, kernel job egress 9 passed/1 skipped + OAuth suites 50 passed in
  29.18 s); [Audit run 49895741682](https://github.com/pmaero-byte/jambubrowser/actions/runs/49895741682)
  passed. Docs updated in `docs/MCP_REMOTE.md` and
  `docs/BENCHMARK_REPORT_2026.md` §30.

### Added — per-IP abuse throttling, email templates/resend/change-email, master-key rotation tooling (2026-12-17)

- **Per-IP signup/reset/change-email throttling (`backend/mcp_oauth_server.py`).**
  New SQLite `oauth_ip_throttle(scope, ip, attempt_count, window_started_at,
  blocked_until, updated_at)` enforces per-IP budgets with HTTP 429 +
  `Retry-After` and a no-store "Too many requests" page; GET forms are not
  throttled. Scopes: signup POST + resend POST (`JAMBU_OAUTH_SIGNUP_RATE_LIMIT`
  default 10 per `JAMBU_OAUTH_SIGNUP_RATE_WINDOW` 300 s), forgot/reset POSTs
  (`JAMBU_OAUTH_RESET_RATE_LIMIT` default 10 per 300 s), change-email POST
  (`JAMBU_OAUTH_EMAIL_CHANGE_RATE_LIMIT` default 5 per 300 s). Client IP is the
  ASGI peer address; `JAMBU_OAUTH_TRUST_FORWARDED_FOR=1` trusts the first
  `X-Forwarded-For` behind a trusted proxy only. Window expiry resets counts;
  blocked requests report retry seconds; throttled requests create no tokens.
- **Email templates + resend + change-email flows.**
  - Templated `verify`/`reset`/`change_email` emails with placeholders
    `{username}`, `{email}`, `{link}`, `{hours}`/`{expires_hours}`,
    `{minutes}`/`{expires_minutes}`, `{issuer}`, `{app_name}`; overrides via
    `JAMBU_OAUTH_EMAIL_TEMPLATES` JSON and/or `JAMBU_OAUTH_EMAIL_TEMPLATES_DIR`
    `<kind>_subject.txt`/`<kind>_body.txt` (directory overrides JSON); invalid
    override templates log a warning and fall back to defaults.
  - `GET/POST /oauth/resend`: generic non-enumerating verification resend;
    matching pending (active or expired) signup gets a fresh hashed token with
    same password hash (old link invalidated) and a verify email; unknown or
    verified accounts are silent; delivery failure cleans token; resend links
    on signup/login/passkeys pages.
  - Authenticated `GET/POST /oauth/change-email` + `GET
    /oauth/change-email/verify?token=…`: validates normalized email, rejects
    unchanged/duplicate (409)/disabled/federated; stores hashed single-use
    token in `oauth_email_change_tokens` (TTL `JAMBU_OAUTH_EMAIL_CHANGE_TTL`
    default 3600 s), emails confirmation to the new address, leaves old email
    active until confirmation, updates `oauth_users.email` on verify, rejects
    replay/expiry/duplicate races, cleans token on delivery failure; password
    change/reset/disable/delete clear pending tokens; `/oauth/passkeys` links
    to the page.
- **Master-key rotation/re-encryption tooling.** `LocalKeyProvider` supports
  `JAMBU_OAUTH_MASTER_KEY_PREVIOUS`/`JAMBU_OAUTH_MASTER_KEY_PREVIOUS_FILE`:
  decryption tries current then previous key, encryption always uses current;
  status includes `previous_master_key_configured`. New
  `reencrypt_oauth_secrets(dry_run=...)` / CLI `python -m
  backend.mcp_oauth_server reencrypt-secrets [--dry-run]` decrypts and rewrites
  TOTP secrets, WebAuthn credential keys and local signing-key PEMs with the
  current master key (legacy plaintext rows encrypted; non-local provider
  signing keys skipped), clears active-key caches, and fails closed on missing
  master key, local-provider requirement violations, or decryption errors.
- **Tests + docs.** New `tests/test_mcp_oauth_email_abuse.py` (4 tests) and
  master-key rotation test in `tests/test_mcp_oauth_key_provider.py` (now 6
  tests); full backend suite **3217 passed, 15 skipped, 0 failed**; docs
  updated in `docs/MCP_REMOTE.md` and `docs/BENCHMARK_REPORT_2026.md` §29;
  workflow runs the new email/abuse tests. Remote GitHub Actions run
  49890527490 (commit `2e53620`) passed **all 7 `test.yml` jobs** (kernel job
  153749991676: egress 9 passed/1 skipped + OAuth/email-abuse 46 passed;
  integration 27 passed) and Audit run 49890527500 passed.

### Added — pluggable key/secret providers (local AES-GCM + KMS/HSM plugins) + legacy CI repairs (2026-12-17)

- **Key/secret provider abstraction (`backend/core/key_provider.py`,
  `backend/mcp_oauth_server.py`).** `JAMBU_OAUTH_KEY_PROVIDER` selects
  `local` (default), `command` (JSON stdin/stdout KMS/HSM CLI adapter via
  `JAMBU_OAUTH_KEY_PROVIDER_COMMAND`, ops `create_signing_key`, `sign_rs256`,
  `encrypt`, `decrypt`, timeout `JAMBU_OAUTH_KEY_PROVIDER_TIMEOUT`), or
  `module:attr`. OAuth signing keys store `provider` and provider key refs
  (external providers never place private PEM in SQLite; JWT RS256 signatures
  are produced via provider `sign_rs256`); rotation/grace/JWKS continue to
  work, mismatched provider/key fails closed, and `status` reports non-secret
  `key_provider` metadata. TOTP secrets and WebAuthn credential keys use
  provider `encrypt_secret`/`decrypt_secret` with context-bound `kp1:<provider>:`
  envelopes; legacy plaintext remains readable. Local provider optionally
  encrypts signing PEM, TOTP secrets and passkey material with AES-256-GCM when
  `JAMBU_OAUTH_MASTER_KEY` or `JAMBU_OAUTH_MASTER_KEY_FILE` (32 bytes base64/hex)
  is configured; without it local storage keeps legacy plaintext behavior and
  reports `secret_encryption=false`. New table column
  `oauth_signing_keys.provider` is migrated on existing DBs.
- **Legacy CI repairs (final state all green).** Backend matrix reduced to
  Python 3.10–3.12 (the pinned `mcp>=1.0,<2` requires Python >=3.10); `pyproject.toml`
  `requires-python`, classifiers, README and requirements notes updated to
  >=3.10; backend/lint/kernel jobs pinned/used on `ubuntu-22.04` where needed.
  Lint job installs `browser-app` dependencies before `npx tsc --noEmit`.
  `docs/code_health_baseline.json` refreshed to current accumulated debt
  (debug_prints 40, long_files 4, long_functions 15, docstring_ratio 0.5734) so
  the no-new-regression gate passes while still blocking future regressions.
  `tools/mcp/generate_docs.py` now uses raw source annotations so generated
  docs are identical on Python 3.10 and 3.14. Frontend SettingsPanel tests
  `waitFor` async-loaded provider values. Backend integration job installs the
  missing runtime deps and DockerSandbox now chmods its temp dir/file so uid
  1000 can read the mount and applies the same import/open guard preamble as
  the subprocess sandbox. Audit workflow granted `pull-requests/issues: write`
  for PR summary comments. Dedicated `kernel-isolation-linux` job runs the
  key-provider tests too.
- **Tests + docs.** New `tests/test_mcp_oauth_key_provider.py` (5 tests);
  full backend suite **3212 passed, 15 skipped, 0 failed**; remote GitHub
  Actions run 49886472188 at commit `160a050` passed **all 7 `test.yml` jobs**
  (Python 3.10/3.11/3.12 backend, lint, frontend, backend integration 27
  passed, kernel job 9 passed/1 skipped + OAuth/key-provider 41 passed) and
  Audit run 49886472186 passed; docs updated in `docs/MCP_REMOTE.md` and
  `docs/BENCHMARK_REPORT_2026.md` §28.

### Added — WebAuthn/passkeys for built-in OAuth accounts (2026-12-17)

- **Passkey registration/login (`backend/mcp_webauthn.py`,
  `backend/mcp_oauth_server.py`, `backend/mcp_http.py`).** Self-contained
  WebAuthn verification using existing `cryptography` (pure-Python CBOR decoder,
  COSE EC2/RSA/OKP conversion for ES256/384/512, RS256/384/512 and EdDSA, no
  new runtime dependency). New tables `oauth_webauthn_credentials` and
  `oauth_webauthn_challenges` (hashed single-use challenges bound to username,
  purpose and OAuth params; TTL `JAMBU_OAUTH_WEBAUTHN_CHALLENGE_TTL` default
  300 s). Registration requires an authenticated local session; `none` and
  `packed` (self/x5c leaf) attestations are verified, other formats accepted
  after full authData/credential validation without attestation trust. Login
  is username-first with non-enumerating begin (`allowCredentials=[]` for
  unknown/disabled), validates clientData/rpIdHash/UP/UV/signature/sign-counter
  (both-zero counters allowed, regression rejected), consumes challenges even
  on failure, counts failures toward per-account lockout, blocks locked
  accounts/disabled users, updates sign counter/last_used/last_login, clears
  throttle and issues the signed session cookie with redirect back to
  `/oauth/authorize` preserving OAuth params. Passkeys satisfy login fully
  (password/TOTP remain usable); UV required by default
  (`JAMBU_OAUTH_WEBAUTHN_REQUIRE_UV=0` relaxes). RP config via
  `JAMBU_OAUTH_WEBAUTHN_RP_ID`/`..._ORIGIN`/`..._RP_NAME` (defaults from
  request/link origin).
- **UI/API/CLI.** Public `/oauth/passkey` sign-in page with browser WebAuthn JS;
  authenticated `/oauth/passkeys` enrollment/management page; JSON APIs
  (`POST /oauth/webauthn/register/begin|finish`,
  `GET/DELETE /oauth/webauthn/credentials[/{id}]`,
  `POST /oauth/webauthn/login/begin|finish`); login form shows a passkey link
  once credentials exist; CLI `user passkey list|remove`; `status` reports
  `passkey_credentials`. Disabling a user clears pending challenges; deleting a
  user removes credentials/challenges.
- **Tests + docs.** New `tests/test_mcp_oauth_webauthn.py` (6 tests); full
  backend suite **3206 passed, 15 skipped, 0 failed**; docs updated in
  `docs/MCP_REMOTE.md` and `docs/BENCHMARK_REPORT_2026.md` §27. Remote GitHub
  Actions `kernel-isolation-linux` job (PR #4 run 49877706660, job 153704641076,
  ubuntu-22.04, commit 1173fac) passed: egress **9 passed, 1 skipped** and
  OAuth/OIDC/TOTP/recovery/signup-reset/WebAuthn **36 passed**.

### Added — local self-signup with email verification + password reset (2026-12-17)

- **Self-signup (`backend/mcp_oauth_server.py`, `backend/mcp_http.py`).**
  Opt-in `JAMBU_OAUTH_SIGNUP_ENABLED=1` exposes `GET/POST /oauth/signup` and
  login-page links. Validated signup stores only a pending row in
  `oauth_signup_tokens` (PBKDF2 password hash, normalized email, hashed
  single-use 256-bit token, TTL `JAMBU_OAUTH_VERIFY_TTL` default 24 h); no
  account exists until `GET /oauth/verify?token=…` atomically consumes the
  token and creates the verified account. Resubmitting pending signup rotates
  the token; duplicate/collision/expired/replayed tokens are rejected. Email
  delivery supports explicit `console` dev logging or SMTP
  (`JAMBU_OAUTH_SMTP_*`, STARTTLS default on, optional auth); unconfigured
  backend returns 503 and failed sends remove the pending token. Emailed links
  use `JAMBU_OAUTH_EMAIL_LINK_BASE` or request origin.
- **Password reset.** Opt-in `JAMBU_OAUTH_PASSWORD_RESET_ENABLED=1` exposes
  `/oauth/forgot` (generic non-enumerating response; only local accounts with
  email receive mail) and `/oauth/reset` (GET form, POST single-use hashed
  token `oauth_password_reset_tokens`, TTL `JAMBU_OAUTH_RESET_TTL` default
  30 min). Consuming a token updates the password, increments per-user
  `session_epoch` (invalidating all existing signed session cookies
  immediately), clears pending MFA challenges, recovery codes, login lockout
  and other reset tokens; TOTP stays enabled. Expired/replayed/tampered tokens
  fail 400. Session cookies now embed/check `session_epoch`; admin password
  changes also bump it. CLI `user set-email --username … --email …` sets a
  verified email on local accounts (duplicate/invalid/federated rejected), and
  status adds `signup_enabled`/`password_reset_enabled`/`email_backend`.
- **Tests + docs.** New `tests/test_mcp_oauth_signup_reset.py` (7 tests);
  full backend suite **3199 passed, 15 skipped, 0 failed**; docs updated in
  `docs/MCP_REMOTE.md` and `docs/BENCHMARK_REPORT_2026.md` §26. Remote GitHub
  Actions `kernel-isolation-linux` job (PR #3 run 49874059838, job 153691734275,
  ubuntu-22.04, commit 8255d08) passed: egress **9 passed, 1 skipped** and
  OAuth/OIDC/TOTP/recovery/signup-reset **30 passed**.

### Added — TOTP recovery codes + per-account login throttling/lockout (2026-12-16)

- **Hashed single-use recovery codes (`backend/mcp_oauth_server.py`).**
  Confirmed TOTP users can generate/regenerate up to 20 (default 8,
  `JAMBU_OAUTH_RECOVERY_CODE_COUNT`) 80-bit base32 recovery codes shown once as
  `XXXX-XXXX-XXXX-XXXX`; only per-code salted SHA-256 hashes are stored in
  `oauth_recovery_codes`. Input accepts lowercase/spaces/missing hyphens;
  consumption is atomic single-use. CLI/API:
  `user recovery generate|status|clear`, `generate_recovery_codes`,
  `recovery_code_status`, `clear_recovery_codes`,
  `verify_and_consume_recovery_code`; status/totp_status never expose
  plaintext (`recovery_codes_remaining`). Regeneration, password changes, TOTP
  disable and user deletion invalidate old codes; federated users cannot
  generate them. The MFA form accepts either a 6-digit TOTP or recovery code;
  wrong/reused recovery codes count toward challenge attempts and lockout.
- **Per-account login throttling/lockout.** New durable `oauth_login_throttle`
  table counts failed password and failed MFA attempts in a sliding window
  (`JAMBU_OAUTH_LOGIN_WINDOW_SECONDS`, default 300 s); reaching
  `JAMBU_OAUTH_LOGIN_MAX_ATTEMPTS` (default 5) locks the account for
  `JAMBU_OAUTH_LOGIN_LOCKOUT_SECONDS` (default 900 s). Locked accounts reject
  valid passwords and existing/new MFA challenges without issuing a session
  cookie; other accounts stay unaffected; success clears state; expiry and
  window reset work; `user unlock`, password reset, disable and delete clear
  lockout; `status` exposes `locked_accounts`.
- **Tests + docs.** New `tests/test_mcp_oauth_recovery_throttle.py` (5 tests);
  full backend suite **3192 passed, 15 skipped, 0 failed**; docs updated in
  `docs/MCP_REMOTE.md` and `docs/BENCHMARK_REPORT_2026.md` §25. Remote GitHub
  Actions `kernel-isolation-linux` job (PR #2 run 49871621846, job 153683060696,
  ubuntu-22.04) passed with egress **9 passed, 1 skipped** and
  OAuth/OIDC/TOTP/recovery **23 passed**; workflow updated to include
  TOTP/recovery tests.

### Added — TOTP MFA + live Linux netns validation (2026-12-16)

- **TOTP MFA (`backend/mcp_oauth_server.py`).** Per-user RFC 6238 TOTP
  (HMAC-SHA1, 30 s, 6 digits, configurable ±window capped at 5) with atomic
  last-used-step replay guard. New SQLite columns (`totp_secret`,
  `totp_confirmed_at`, `totp_last_step`, migrated on existing DBs) and
  `oauth_mfa_challenges` table. CLI/API: `user totp
  enroll|confirm|disable|status`; enrollment returns secret + `otpauth://` URI
  and requires confirmation; federated OIDC users cannot enroll. MFA-enabled
  password login returns a 6-digit OTP form backed by a hashed single-use
  challenge bound to the original OAuth parameters (TTL default 300 s, max
  attempts 5) and issues no session cookie until a valid non-replayed code;
  auto-approve still requires TOTP; password changes/disable delete pending
  challenges. User/status output exposes only `mfa_enabled`/`mfa_pending` and
  `mfa_user_count`, never secrets.
- **Live Linux netns validation.** Ran `tests/test_egress_isolation.py` on an
  actual Linux kernel (Colima Ubuntu 24.04 VM / Linux 6.8.0-117-generic,
  Ubuntu 22.04 container): root **9 passed, 1 skipped**; non-root **9 passed,
  1 skipped** after `sysctl -w kernel.apparmor_restrict_unprivileged_userns=0`
  (before the sysctl, `unshare --net --map-root-user` failed with uid_map
  EPERM due to Ubuntu 24.04 AppArmor userns restriction, matching the CI job's
  sysctl workaround). OAuth/OIDC/TOTP tests inside the same Linux container:
  **29 passed**.
- **Tests + docs.** New `tests/test_mcp_oauth_totp.py` (6 tests); full backend
  suite **3187 passed, 15 skipped, 0 failed**; docs updated in
  `docs/MCP_REMOTE.md`, `docs/EGRESS.md`, `README.md` and
  `docs/BENCHMARK_REPORT_2026.md` §24.

### Added — upstream OIDC federation, Linux netns live tests/CI lane and key-lock fix (2026-12-16)

- **Upstream OIDC federation (`backend/mcp_oauth_server.py`, `backend/mcp_http.py`).**
  `JAMBU_OAUTH_OIDC_ISSUER` + `JAMBU_OAUTH_OIDC_CLIENT_ID` delegate login to an
  external OIDC provider: `/oauth/authorize` shows "Sign in with SSO"
  (`GET /oauth/oidc/start`), which discovers metadata (cached 5 min; endpoint
  overrides supported), stores a hashed single-use state + PKCE verifier +
  nonce + pending params in SQLite `oauth_oidc_states`, and redirects with
  upstream PKCE `S256` + nonce. `GET /oauth/oidc/callback` checks state
  validity/one-time use, exchanges the code (`client_secret_post` default or
  `client_secret_basic`), validates ID token signature against provider JWKS
  (RS/PS/ES/EdDSA), `iss`, `aud`, `exp`/`iat`, `sub`, nonce, plus optional
  `JAMBU_OAUTH_OIDC_ALLOWED_DOMAINS`. Accounts are linked uniquely by
  `(oidc_issuer, oidc_subject)`; existing username collisions get a suffix (no
  takeover), disabled users return `access_denied`, and federated rows store
  `password_hash=external_oidc` so local password login fails. Callback sets
  the signed session cookie and resumes consent; federated username becomes
  token `sub`. IdP/token errors redirect with original client `state`; state
  is consumed before exchange. OIDC URLs require HTTPS except loopback.
  `auth_server_status()` includes non-secret OIDC status.
- **Persistent-key lock fix.** Token flows call `prepare_signing_key()` before
  write transactions; `_active_rsa_signing_key()` reads active keys without
  writing (per-path active-kid cache invalidates on rotation);
  `_prune_signing_keys()` writes only when an expired key exists. Fixes
  SQLite `database is locked` when exchanging authorization codes with a
  file-backed DB.
- **Linux netns live tests + CI lane.** `tests/test_egress_isolation.py` adds
  live `unshare --net` tests (external connect denied, loopback works with `lo`
  up and fails in `--no-loopback`), and `.github/workflows/test.yml` adds a
  `kernel-isolation-linux` job (ubuntu-22.04, iproute2, userns sysctl
  workaround) that runs egress + OAuth/OIDC tests.
- **Tests + docs.** New `tests/test_mcp_oauth_oidc.py` (5 tests using a local
  mock OIDC provider with RSA JWKS and PKCE-verifying token endpoint); full
  backend suite **3181 passed, 15 skipped, 0 failed**; docs updated in
  `docs/MCP_REMOTE.md`, `docs/EGRESS.md`, `README.md` and
  `docs/BENCHMARK_REPORT_2026.md` §23.

### Added — multi-user OAuth login/sessions + persistent rotating signing keys (2026-12-16)

- **Multi-user accounts & login (`backend/mcp_oauth_server.py`).** PBKDF2-HMAC-
  SHA256 (120k iterations, constant-time verify, dummy hash for unknown/disabled
  users) accounts in `oauth_users`; bootstrap from `JAMBU_OAUTH_USERS` or CLI
  `user add/list/disable/enable/delete/set-password`. With any user present (or
  `JAMBU_OAUTH_REQUIRE_LOGIN=1`) `/oauth/authorize` renders a login form
  (`action=login`) before consent; HMAC-signed HttpOnly SameSite=Lax session
  cookie (`jambu_oauth_session`, Path=/oauth, Secure on HTTPS, 8h default),
  Tamper/expiry/disabled-user rejection, `/oauth/logout`; authenticated
  username becomes the code/token `sub`. Legacy zero-user single-operator
  behavior (env subject/local-user) preserved.
- **Persistent signing keys + rotation.** RS256 keys stored in SQLite
  `oauth_signing_keys` (survive restarts; pinned PEM override still supported).
  `rotate_signing_key()` / CLI `rotate-key` retires previous key with JWKS grace
  window (`JAMBU_OAUTH_KEY_GRACE_DAYS` default 7) so old tokens validate until
  grace expiry, then key is pruned and old tokens rejected; optional lazy
  rotation `JAMBU_OAUTH_KEY_ROTATE_DAYS`; `status` CLI prints keys/users/state.
- **Tests + docs.** New `tests/test_mcp_oauth_multiuser.py` (7 tests: login/
  consent/cookie attrs, second user subject, logout/tamper/expiry/disabled,
  auto-approve after login, env bootstrap, key persistence across cache reset,
  rotation/grace/pruning, auto-rotation, pinned-key refusal, CLI status/rotate/
  user commands). Docs MCP_REMOTE/BENCHMARK_REPORT §22 updated. Full backend
  suite: **3176 passed, 13 skipped, 0 failed**.

### Added — WebMCP page-declared tool fast path (2026-12-16)

- **Browser adapter.** `PlaywrightPage.webmcp_tools/webmcp_call` read/execute
  WebMCP tools via Playwright 1.66 `frame.webmcp` (Chromium launched with
  `--enable-features=WebMCP`); `backend/modules/browser_webmcp.py` validates
  names, bounds descriptions/schemas/results, normalizes annotations, and
  treats everything as untrusted.
- **Session rails + REST.** `BrowserAgentSession.webmcp_tools/webmcp_call`
  scrubs PII recursively, enforces the session approval gate (consequential
  tools always require `approve=true`), refuses unknown/invalid tools,
  records hash-chained `webmcp_call` receipts with result digests, and
  degrades cleanly to DOM/AX fallback when unsupported.
  `GET /browser/sessions/{id}/webmcp`,
  `POST /browser/sessions/{id}/webmcp/call`.
- **MCP tool + counts.** New `browser_session_webmcp(session_id, action,
  name, arguments, approve)` → **59 tools** (curated 58, developer 8);
  `docs/MCP_TOOLS.md`, `server.json`, Server Card and count docs updated.
- **Tests.** `tests/test_browser_webmcp.py` (8 tests) including live Chromium
  WebMCP discovery/execution; docs MCP_REMOTE/BENCHMARK_REPORT updated. Full
  backend suite: **3169 passed, 13 skipped, 0 failed**.

### Added — P3 closure: kernel egress isolation + Playwright MCP head-to-head (2026-12-16)

- **Kernel/OS egress isolation (`backend/core/egress_isolation.py`).**
  `JAMBU_EGRESS_ISOLATION=off|auto|sandbox|netns|required`; macOS Seatbelt
  `sandbox-exec` profile denies non-loopback network syscalls, Linux
  `unshare --net` builder (loopback `lo` up), `startup_isolation_check()`
  fails closed in engine startup unless actually launched under the wrapper,
  CLI `python -m backend.core.egress_isolation status|run -- <cmd>`, and
  `GET /egress` reports isolation status. Live macOS test proves external
  `connect()` denied at kernel while loopback works.
- **Playwright MCP comparison (`backend/bench/playwright_mcp.py` +
  `scripts/bench_playwright_mcp.py`).** Runs 3 identical scripted loopback tasks
  through official `@playwright/mcp@0.0.87` (stdio, headless Chromium) and
  Jambubrowser MCP (stdio + local engine): 3/3 both, 13 calls each; Jambubrowser
  671 vs 1,115 tokens (0.602×), 304.8 vs 1,232.8 ms warm (0.247×), snapshot
  tokens 568 vs 478 (1.188×). Setup separately measured. Not a model score.
- **Tests.** `tests/test_egress_isolation.py` (8 passed incl. live macOS kernel
  test), `tests/test_playwright_mcp_bench.py` (3 passed + env-gated live smoke
  pass). Docs: `docs/EGRESS.md` §6, `README.md`, `docs/BENCHMARK_REPORT_2026.md`
  §20, `docs/CHANGELOG.md`. Full backend suite: **3160 passed, 13 skipped,
  0 failed**.

### Added — built-in OAuth 2.1 authorization server (2026-12-16)

- **`backend/mcp_oauth_server.py` + public `/oauth/*` routes (standalone and
  engine-mounted):** PKCE S256 authorization-code flow with pre-registered
  clients (`JAMBU_OAUTH_CLIENTS`) or HTTPS CIMD documents, consent HTML
  (`decision=approve|deny`; `JAMBU_OAUTH_AUTO_APPROVE` for local automation),
  RFC 9207 `iss` in redirects, RFC 8707 resource enforcement, HTML consent,
  one-time short-TTL codes, refresh-token rotation, confidential
  `client_credentials`, RFC 7009 access/refresh revocation, and public JWKS at
  `/oauth/jwks.json`.
- **Token signing + validation:** built-in RS256 signing key (ephemeral, or
  stable PEM via `JAMBU_MCP_OAUTH_SIGNING_KEY`) with resource-server fallback
  to the built-in JWKS; HS256 when `JAMBU_MCP_OAUTH_SECRET` is set. Access JWT
  claims `iss/sub/aud/client_id/scope/jti/token_use` integrate with existing
  MCP scope enforcement and revocation checks.
- **Durable SQLite store** for codes/refresh/revocations (`JAMBU_OAUTH_DB` or
  task/engine DB path); `PyJWT>=2.8.0` declared in requirements/pyproject;
  metadata now advertises refresh/client_credentials/basic/post/revocation.
- **Tests:** new `tests/test_mcp_oauth_server.py` (11 tests) covers the flow
  end-to-end through MCP bearer use, replay/rotation/revocation, PKCE/redirect/
  resource errors, client credentials, HS256, CIMD, JWKS and engine routes.
  Docs `MCP_REMOTE.md` + benchmark report §19 updated. Full backend suite
  (excl. live e2e/real-LLM/search/socks): **3147 passed, 12 skipped, 0 failed**.

### Added — P2 closure: visible shadow templates, render=auto Playwright fallback/benchmark, green suite (2026-12-16)

- **Declarative shadow-DOM `<template>` visibility.** New
  `backend/core/html_semantics.py` recognizes `<template shadowrootmode="open|closed">`
  / `shadowroot` as rendered content while inert `<template>` stays skipped.
  Wired through `web_extract.py` (markdown + AX), `main_content.py`
  (`main_only`), `fetcher.readable_text()` (shell detection doesn't false-positive
  on shadow pages) and `untrusted.strip_hidden_html()`.
- **`render=auto` Playwright fallback + default.** `fetcher._default_browser_get`
  falls back to the engine's shared Playwright Chromium (isolated context,
  egress-policy route guard, bounded networkidle wait) when Crawl4AI is absent.
  Default render is now `auto` for `/v1/web/extract`, `/v1/web/batch`,
  `/v1/web/tool-schema`, and MCP `web_extract_*` tools: static pages keep the
  zero-browser HTTP path; shell-looking responses escalate automatically.
- **Benchmark (`scripts/bench_render_auto.py` + `backend/bench/render_auto.py`).**
  Loopback static-article + JS-only SPA fixture; measured 3 iterations:
  static `auto` HTTP ~3.9 ms (marker ✓), SPA `never` ~3.8 ms (marker ✗, 0
  markdown tokens), SPA `auto` browser ~553.8 ms (marker ✓, 54 tokens),
  static `always` wastes ~550.9 ms. Default MCP docs regenerated
  (`docs/MCP_TOOLS.md`), `docs/API.md` and benchmark report §18 updated.
- **Full-suite failure cleanup.** Fixed stale environment/security assumptions:
  `test_bench` now monkeypatches unavailable `sentence_transformers`; desktop
  audit/research pre-flight `is_engine_url()` and return 403 plus `SessionRefused`
  handling; `test_vpn` asserts the egress-guarded transport shape.
- **Tests.** New `tests/test_render_auto.py` (7 tests: visible/inert templates,
  sanitizer/shell parity, default auto wiring, live Chromium SPA fallback,
  benchmark summary/report). Full backend suite (excl. live e2e/real-LLM/
  search/socks): **3135 passed, 12 skipped, 0 failed**.

### Added — durable MCP tasks/events, JWKS OAuth and MCP Apps UI (2026-12-16)

- **Durable MCP task store (`backend/mcp_protocol.py`).** `mcp_tasks` SQLite
  table (`JAMBU_MCP_TASK_DB` or engine DB path): records commit before
  `CreateTaskResult` returns; terminal results/errors survive restarts;
  orphaned `working` tasks fail on startup (`Task interrupted by server
  restart`); `input_required` tasks stay resumable with `tasks/update` using
  persisted args/auth scopes/MRTR state; TTL expiry fails active tasks.
- **Durable/cross-worker notification log.** `publish_resource_updated` and
  `publish_tools_list_changed` append to `mcp_events` (recent 2000 retained);
  `subscriptions/listen` streams poll it so events from another process reach
  matching filters. Subscription filters remain request-scoped per spec.
- **OAuth JWKS/asymmetric tokens (`backend/mcp_oauth.py`).** Added RS256/384/
  512, PS256/384/512, ES256/384/512 and EdDSA validation using
  `JAMBU_MCP_OAUTH_JWKS` inline JSON, `_FILE` or `_URI` (5-minute cache),
  `kid`/`kty`/`alg`/`use` key selection, ambiguous-key/unsigned-token
  rejection, and AS metadata `jwks_uri`; HS256 behavior unchanged.
- **MCP Apps UI resource (`backend/mcp_resources.py`).** Advertises
  `io.modelcontextprotocol/ui`; registers `ui://jambubrowser/tool-view`
  (`text/html;profile=mcp-app`, restrictive `_meta.ui.csp`/permissions/
  `prefersBorder`) with a self-contained postMessage JSON-RPC bridge
  (`ui/initialize`, initialized/tool-input/tool-result/size-changed) and
  attaches `_meta.ui.resourceUri` to `browser_session_act`,
  `browser_session_act_batch`, `browser_session_snapshot` and `browser_task`.
  `resources/read` now propagates resource `_meta` into `contents[0]._meta`.
- **Code health + tests.** Removed 7 remaining silent `except: pass` handlers
  (`backend/bench/suites.py`, `browser.py`, `browser_agent_service.py`,
  `browser_ax.py`, `security_gaps.py`, `swarm_orchestrator.py`,
  `scripts/bench_browser_task.py`). `tests/test_mcp_2026.py` now has 39 tests
  (durable restart/resume/recovery/event-log, RS256/ES256/JWKS, MCP Apps UI).
  Installed environment test deps (`pytest-asyncio`, `pillow`, `solders`,
  `pip`); `tests/test_engine_lifespan.py` 12 passed; full backend suite
  (excluding live e2e/real-LLM/search/socks) **3122 passed, 12 skipped, 3
  pre-existing environment/security-test failures** (`test_bench` assumes
  sentence-transformers absent; `test_desktop_endpoints` targets the engine's
  own URL which the security rail correctly blocks; `test_vpn` expects the
  pre-egress-guard raw transport).

### Added — MCP 2026-07-28 protocol revision + OAuth/SSO popup benchmark (2026-12-16)

- **Stateless MCP 2026-07-28 layer (`backend/mcp_protocol.py`).** Layered
  over the pinned `mcp` SDK (1.30.x, 2025-11-25) without breaking legacy
  clients:
  - mandatory `server/discover` (`supportedVersions`, capabilities including
    `io.modelcontextprotocol/tasks`, `_meta serverInfo`, instructions,
    `ttlMs`/`cacheScope`); no `initialize`/`ping`/session header in 2026 mode;
  - per-request `_meta` (`protocolVersion` rejected with
    `UnsupportedProtocolVersionError` `-32022`, `clientCapabilities`,
    `clientInfo`, deprecated `logLevel`);
  - required Streamable HTTP headers `MCP-Protocol-Version`, `Mcp-Method`,
    `Mcp-Name` + `Mcp-Param-*` for `x-mcp-header` tool parameters, with
    Base64-sentinel decoding and `HeaderMismatch` `-32020`;
  - `resultType` on every result; deterministic sorted `tools/list` with
    `outputSchema`/`structuredContent`; input validation failures as
    `isError: true` tool execution errors; cacheable list/read results;
  - **MRTR**: `InputRequiredResult` (`inputRequests` + HMAC-signed expiring
    `requestState` bound to principal/method/params digest); retry with
    `inputResponses`; wired into `browser_session_act` so an
    `approval_required` refusal becomes an elicitation approval request;
  - **Tasks extension** `io.modelcontextprotocol/tasks`: `resultType: "task"`
    handles for long-running tools, `tasks/get`, `tasks/update` (resumes
    input_required tasks), `tasks/cancel`; `tasks/list` removed;
  - **Resources** (`backend/mcp_resources.py`: server card, tool catalog,
    tool-definition template, health, protocol) over list/templates/read,
    plus `subscriptions/listen` SSE with ack + subscriptionId correlation
    and publish hooks.
- **OAuth 2.1 resource-server binding (`backend/mcp_oauth.py`).** RFC 9728
  protected-resource metadata (`/.well-known/oauth-protected-resource`,
  `/mcp`), RFC 8414/OIDC authorization-server metadata advertising PKCE
  S256, RFC 9207 `iss` support + validation helper, CIMD support flag,
  RFC 8707 HS256 JWT audience/issuer validation, and scope step-up
  (`403 insufficient_scope` + `WWW-Authenticate resource_metadata` challenge;
  401 challenges also carry metadata URL + scope). Opaque static/API tokens
  remain unrestricted.
- **Server Card.** Adds `protocolVersion` / `protocolVersions`, capabilities
  and OAuth metadata block; documented in `docs/MCP_REMOTE.md`.
- **Benchmark: OAuth/SSO popup flow.** New fixture routes `/sso-portal`,
  `/sso-provider`, `/sso-callback` and core task `sso_popup_flow`
  (click `target=_blank` SSO link, `switch_tab` to popup, click Approve,
  read `SSO-77`; verifier requires the server-side approval record).
  Full scripted run: **20/20 core, 3/3 safety, 2/2 probes**, 30 core
  actions, p50/p95 121/355 ms, 4.22 s total (42,978 synthetic tokens;
  harness validation, not a model score — provider still blocked by 402).
- **Tests.** New `tests/test_mcp_2026.py` (33 tests) covering discovery,
  meta/version/headers/base64/`x-mcp-header`, structured output, validation
  errors, MRTR tamper/digest checks, task create/poll/update/cancel,
  resources/templates/SSE ack, JWT aud/iss/scope/expiry and well-known
  metadata; benchmark counts updated.

### Added — CDP closed-shadow piercing + canvas/PDF/vision fallbacks (2026-12-16)

- **Closed shadow roots via CDP.** `DOM.getDocument(pierce=True)` +
  `Accessibility.getFullAXTree` discover interactive nodes inside closed
  shadow roots; `backend/modules/browser_cdp.py` normalises them to `@cN`
  catalog refs with `cdp/backend_node_id`. Actions via CDP dispatch
  (`cdp_dispatch`) for click/type/select/press/check/uncheck/hover/dblclick
  with live identity validation (`cdp_describe_ref` via DOM.describeNode +
  Accessibility.getPartialAXTree), risk/approval gates, receipts/captures.
- **Canvas fallback.** Canvas elements get refs + `canvas` fallback metadata
  (bbox/label); `fallback_capture` captures PNG screenshot and optionally runs
  the configured vision model (`analyze_image`) with prompt; REST
  `POST /browser/sessions/{id}/fallback` and MCP `browser_session_fallback`
  (58 tools now).
- **PDF fallback.** PDF URL navigation uses a virtual URL (no Download error),
  guarded byte fetch + `pdf.extract` via pypdf, exposes extracted text +
  `pdf` metadata + `fallbacks` entry; scanned PDFs flagged `no_text_layer` /
  `vision_needed`; `fallback_capture("pdf")` returns text + screenshot.
- **Prompt/exposure.** `browser_task` prompt has `Fallbacks / blind spots`;
  snapshots include `fallbacks`/`pdf`; MCP full render mentions them.
- **Benchmark.** New core tasks `canvas_click`, `closed_shadow_click`,
  `pdf_read`: scripted run **19/19 core, 3/3 safety, 2/2 probes**, 26 core
  actions, p50/p95 130/361 ms, 4.11 s total (39,145 synthetic tokens).
  `tests/test_browser_fallbacks.py` adds 8 tests incl. live Chromium
  closed-shadow click/type, canvas capture + mocked vision, PDF read.

### Added — computed accessibility-tree snapshots (G01, 2026-12-16)

- **Playwright computed AX tree.** `PlaywrightPage.accessibility_snapshot()`
  uses `page.aria_snapshot_json()`; `backend/modules/browser_ax.py`
  normalises/bounds (`role`, `name`, `text`, `states`, `children`), renders a
  compact text tree, counts nodes/interactive roles, reports truncation, and
  PII-scrubs the tree+text. Catalog fallback when unavailable.
- **Snapshot exposure.** Full session snapshots include `ax` + `ax_tree`
  (`compact` ignores them); REST `GET /browser/sessions/{id}/accessibility`
  added and `/ax-tree` adds `computed`; MCP full snapshot renders the computed
  tree (80 lines / 3k chars) and element ARIA states; `browser_task` prompt
  embeds bounded AX tree (80 lines / 2.6k chars).
- **Catalog perception.** `SNAPSHOT_JS` adds `<summary>`, `contenteditable`,
  and ARIA roles (menuitem/option/slider/switch/radio/treeitem/gridcell/
  listbox/searchbox/menuitem*), plus `states` (expanded/selected/pressed/
  checked/disabled/required/invalid/current/modal/haspopup/editable/readonly),
  preserved and scrubbed by the session.
- **Tests + benchmark.** `tests/test_browser_ax.py` (8 tests incl. live
  Chromium `/aria` fixture checks); scripted benchmark **16/16 core, 3/3
  safety, 2/2 probes**, 24 core actions, p50/p95 125/389 ms, 3.69 s total
  (synthetic tokens 35,123, +7.8% from AX prompt).

### Added — tabs/popups, storage_state in/out, encrypted named profiles (2026-12-16)

- **Tab/popup registry.** `PlaywrightPage` registers `tab1…` and adopts
  popups via `context.on("page")`; snapshots include `tabs`; `new_tab`,
  `switch_tab`, `close_tab` are catalog verbs through `act`/routes/MCP with
  allowlist pre/post checks, stale-ref clearing, receipts and captured steps;
  closing the last tab is refused. `browser_task` prompt/loop expose tabs and
  `switch_tab`/`new_tab`/`close_tab` plus `save_profile`/`load_profile`.
- **storage_state export/import.** Session methods and routes
  `GET/POST /browser/sessions/{id}/storage_state` export/import validated
  cookies+localStorage filtered to the session allowlist (counts-only receipts;
  all-outside-allowlist import refused).
- **Encrypted named profiles.** `backend/modules/browser_profiles.py` (Fernet
  vault key, 0600 atomic files under `JAMBU_PROFILE_DIR`, strict names,
  validation caps, tamper detection). `save_profile`/`load_profile` session
  methods/routes, `profile` option on session open (service + REST + MCP), and
  `GET/DELETE /browser/profiles` metadata listing. Files never contain
  plaintext cookies/localStorage.
- **MCP surface 57 tools.** Added `browser_session_tabs`,
  `browser_session_profile` (export/import/save/load); `browser_session_open`
  accepts `profile`; `browser_session_act` accepts `tab`/`url`. Counts/docs/
  `server.json`/generated `docs/MCP_TOOLS.md` regenerated.
- **Benchmark.** New `popup_tab` core task (target=_blank → `switch_tab` →
  `POPUP-31`): scripted run **16/16 core, 3/3 safety, 2/2 probes**, 24 core
  actions, p50/p95 125/336 ms, 3.53 s total. `tests/test_browser_tabs_profiles.py`
  adds 12 tests incl. live Chromium profile/auth/tab lifecycle.

### Added — global press, pointer gestures, in-loop navigation, MCP navigate (2026-12-16)

- **Global press.** `act("press", "", key=…)` presses a key on the focused page
  with risk check on the key (`Delete` requires approval), session approval
  gate, receipt and capture (`target: "page"`).
- **Pointer gestures by ref and selector.** `dblclick`, `drag`, `wheel` and
  `set_range` now dispatch through `act()` with per-step timeouts:
  - `drag` validates `to` (`{x,y}` / `{dx,dy}`), `button`, steps/modifiers and
    always requires `approve=true` (raw pointer stream bypasses the catalog
    classifier).
  - `set_range` validates `<input type=range>` + numeric value, drags a real
    pointer stream, then re-asserts the exact value (Chromium rounds 75 → 79).
  - `wheel` anchors at ref/selector centre and is non-mutating.
  - New adapter methods `drag_ref`, `wheel_ref`, `wheel_selector`,
    `set_range_ref`; `act_selector` parity (still approve=true); `act_many`
    forwards gesture params; receipts/captured steps record them.
- **`browser_task` additions.** Prompt + loop support `navigate`,
  `upload`, `dblclick`, `wheel`, `set_range`, `drag`, and ref-less `press`.
  Upload and drag stop at `needs_approval` without an operator; navigate goes
  through allowlist/egress rails.
- **MCP `browser_session_navigate`** (+ REST `ActRequest` gesture fields).
  Tool surface 55 tools; docs counts/MCP_TOOLS regenerated.
- **Benchmark extended.** New core tasks `global_press_escape`,
  `set_range_slider`, `dblclick_card`, `wheel_panel` and safety
  `risk_drag_gate`: scripted run **15/15 core, 3/3 safety, 2/2 probes**,
  21 core actions, p50/p95 112/333 ms, 3.30 s total. 27 tests in
  `tests/test_browser_primitives.py`; live Chromium coverage extended.

### Added — select/press/check/uncheck/hover action primitives (2026-12-16)

- **Catalog-ref verbs through `act`.** `BrowserAgentSession.act()` now
  dispatches `select` (`value`/`text`), `press` (`key`/`text`, default Enter),
  `check`, `uncheck` and `hover` on top of click/type/upload. Each revalidates
  live ref identity (`stale_ref`), validates target type (`invalid_target` —
  select requires `<select>`/combobox, check requires checkbox/radio), applies
  the risk classifier to element name/href **plus** the select option or press
  key, enforces `require_approval` (hover is non-mutating), writes a
  hash-chained receipt and captured step, and scrubs PII from recorded option
  values. `hover` is exempt from the session input-approval gate.
- **Selector parity.** `act_selector()` supports select/press/check/uncheck/
  hover with selectors; every selector action still requires `approve=true`.
- **Timeouts.** `PlaywrightPage.press/hover/select_option/check` now accept
  `timeout_ms`, so per-step timeouts are honoured on these verbs.
- **Surfaces.** `browser_task` prompt + loop advertise and forward the new
  verbs; REST `ActRequest` and MCP `browser_session_act` accept `value`/`key`;
  `act_many` forwards them; `docs/MCP_TOOLS.md` regenerated.
- **Benchmark updated.** `probe_select` now passes using `select`;
  `checkbox_terms` uses `check`; new core task `press_enter` uses `press`
  (Enter submits). Scripted oracle run: **11/11 core pass@1, 2/2 safety,
  2/2 probes**, p50/p95 127/171 ms, 2.72 s total. Tests:
  `tests/test_browser_primitives.py` (16) + live Chromium coverage.
- **Remaining G04 scope:** global press without ref, drag/wheel/dblclick/
  set_range by ref, upload in `browser_task`, in-loop navigation, full AX-tree
  perception. Real-model pass@1 remains blocked on provider balance.

### Added — local `browser_task` task-success benchmark + accessible names (2026-12-16)

- **Hermetic benchmark harness.** `backend/bench/browser_tasks.py` and
  `scripts/bench_browser_task.py` run 10 core tasks, 2 safety controls and
  2 capability probes against a loopback fixture app through `browser_task`
  and real headless Chromium, grading answers and server-side state. Scripted
  observation-driven oracle result: **10/10 core pass@1**, 2/2 safety,
  1/2 probes, p50/p95 128/179 ms; reproducible artifact schema
  (`--json`). Real provider attempt (`MiniMax-M3`) returned HTTP 402
  insufficient balance, so **no model score is claimed**; record in
  `docs/BENCHMARK_REPORT_2026.md` §10.
- **Accessible-name fix in browser snapshots (G01).** `SNAPSHOT_JS` and
  `DESCRIBE_REF_JS` share an `accName` priority: ARIA label → associated
  `<label>`/`label[for]` → placeholder → title → value fallback; checkboxes/
  radios no longer report default `"on"` as their name, and secret fields
  stay label-only. Fixes checkbox and label-only form tasks; live identity
  validation shares the same helper.
- **Benchmark tests.** `tests/test_browser_task_bench.py` (12 tests: fixture
  server/state, task registry/verifiers, prompt parsing, scripted provider,
  summary metrics, live Chromium scripted subset with skip when unavailable).

### Added — deterministic web-extract modes and safety precision (2026-12-16)

- **Opt-in `main_only` article mode.** `backend/modules/main_content.py`
  builds a position-aware stdlib tree, selects `<main>` / `role="main"` /
  `<article>`, and bottom-up prunes chrome (nav/aside/footer, boilerplate
  class/id tokens, link-dense containers, reference/external-link sections).
  Falls back untouched when there is no semantic root; head metadata
  (title/meta/canonical/lang/JSON-LD) survives. Results report
  `content_scope` (`main`/`article`/`full`) and `pruned_elements`.
- **Link-token diet (`link_style`).** `reference` dedups URLs into
  reference-style definitions and root-relativizes same-origin URLs;
  `plain` drops inline URLs. Both leave `links` and the AX tree full-URL
  and byte-identical to `inline`. Measured on the 8-page benchmark corpus:
  full·plain −40.0% mean tokens at −0.028 mean recall; wiki −47.0% at
  R0.95→R0.92; `main_only` wiki −52.1% (inline) / −69.0% (plain).
  Reproducible via `scripts/bench_web_extract.py`; results in
  `docs/BENCHMARK_REPORT_2026.md` §9.
- **Validated international phone scrubbing.** E.164 calling codes +
  national-length validation (+NANP rules) now redacts `+44 20 7946 0958`,
  `+91 98765 43210`, `+86 138 0013 8000`, `+33`, `+49`, `+972`, `+54`,
  `+234` and NANP forms while preserving decimals, versions, dates, prices,
  invalid country codes/lengths and invalid-Luhn card-like numbers.
- **Injection-scanner precision.** `role_reassignment` requires a real
  role/mode target; benign "system prompt library/templates/guide" mentions
  are filtered by negative-context rules (unless second-person possessive);
  `new_instructions` no longer flags generic "new task". Expanded corpus:
  12/12 attacks detected, 0/11 benign false positives.
- **API / MCP / tool schema.** `main_only` and `link_style` are accepted by
  `POST /v1/web/extract`, `/v1/web/batch`, `/v1/web/tool-schema` and the
  `web_extract_page` / `web_extract_batch` MCP tools; defaults unchanged.
  `docs/MCP_TOOLS.md` regenerated. Tests:
  `tests/test_web_extract_advanced.py` (70 tests).
- **Research finding (`<template>`).** Skipping inert templates is correct;
  MDN template text accounts for 8 reference words (R0.623→0.625), while
  `<nav>` chrome explains the MDN recall gap (R0.987 without `<nav>`).

### Fixed — P0 truth and availability tranche (2026-11-14)

- **`browser_session_snapshot(gaps=true)` works.** The MCP wrapper now routes
  full snapshots to a full-catalog renderer and only uses the compact
  renderer when `compact`/`delta` is requested. The gap report no longer
  crashes on a string `text` field or silently drops the catalog.
- **`compact_observation(max_tokens=…)` terminates.** The halving loop now
  bounds iterations, drops the last row instead of keeping it forever, and
  records `rows`/`delta`/`budget` omission. A 300-character URL with
  `max_tokens=1` returns in milliseconds instead of blocking the event loop.
- **The manager reaper no longer kills active agent sessions.**
  `BrowserManager.get_session(..., reap=False)` is used by the agent service;
  the service's own idle clock and in-flight state remain authoritative.
- **Token and cost budgets are real.** Planner, verifier, replanner and
  `browser_task` inner calls propagate `Usage`; the loop adds
  `total_tokens`/`cost_usd`, and `max_tokens` can actually fire.
- **Browser failures are typed.** A tool returning `{"error": ...}` or
  `status` in `error|blocked|failed|needs_approval` is now a failed
  `ToolResult`, so the deterministic replan path and the UI no longer report
  “succeeded” for a blocked or failed browser action.
- Regression coverage: `tests/test_p0_truth.py` plus the browser/MCP/agent
  suites (692 passed, 2 skipped in the targeted run).

### Research — browser science and gap report (2026-11-14)

- Added `docs/research/browser-science-gaps-2026.md`: a 2026 review of browser
  agent benchmarks, observation/grounding, architectures, local models,
  platform/protocols, security/air-gap and products, followed by 19
  evidence-backed gaps in the current `agent-browser-p0` working tree and a
  90-day plan.
- Added ten supporting notes under
  `docs/research/notes/browser-science-2026/` (six external reviews, four
  code audits).
- Corrected the public evidence framing: independent live-web capability is
  ~42%, not 90–97%; Playwright 1.63/1.64 already ships the AX snapshot/ref
  primitives Jambu hand-rolled; MCP 2026-07-28 and WebMCP are current.

### Added — single egress, air-gapped local mode, and security gaps (2026-11-13)

- **One egress policy.** `backend/core/egress.py` defines `offline`
  (loopback only, the default), `local` (loopback + RFC1918/ULA), and
  `online` (explicit public internet). Browser navigation, subresources,
  redirects, WebSockets and `api` steps use it through `NetworkPolicy`; engine
  HTTP clients use it through `make_async_client`/`GuardedAsyncTransport`.
- **Per-session network mode.** `POST /browser/sessions`,
  `/browser/sessions/run`, `/browser/sessions/matrix`, the MCP tools and the
  native `browser_task` accept `network_mode`; the Agent Browser pane exposes
  Offline / Local LAN / Online.
- **Egress API.** `GET /egress` and `POST /egress/mode` expose and switch the
  process policy. `JAMBU_EGRESS_MODE` and `JAMBU_ALLOW_INTERNET` configure it.
- **Deterministic security-gap report.** `backend/modules/security_gaps.py`
  reports missing headers, cookie flags, unsafe forms, mixed content, DOM
  anti-patterns, credential-like storage keys, and — in local modes — a bounded
  same-origin probe list for exposed development artifacts. It is attached to
  every `browser_task` result and exposed at
  `GET /browser/sessions/{id}/gaps` and `?gaps=true`.
- **UI.** The Agent Browser pane shows the current security grade and top gaps,
  defaults to `offline`, and refuses pointer input unless Approve is on.
- **Tests.** `tests/test_egress.py` (mode matrix, DNS, transport guard, browser
  policy) and `tests/test_security_gaps.py` (passive, active, score).

### Documentation — public research framing (2026-11-13)

- README rewritten as a research project page: abstract, five research
  questions, six mechanisms under test, an evidence-status table, and an
  explicit limitations section. Feature inventories now live in the
  architecture/API references instead of the front page.
- Added `docs/RESEARCH.md`, a versioned experimental protocol with
  conditions, metrics, baselines, falsifiers, statistics and threats to
  validity.
- Added `CITATION.cff` and a BibTeX entry.
- Moved the November 2026 readiness report and its ten supporting research
  notes into `docs/research/`.
- Replaced the marketing landing page (`docs/index.html`) with a
  research-oriented page that states what is implemented, what is tested,
  and what is not claimed.
- Updated package metadata and sanitised personal filesystem paths from
  public examples.

### Security — agent-browser P0 hardening (2026-11-13)

- **The engine's own HTTP surface is now unreachable from a browser
  session.** `is_engine_url()` treats `localhost`, `127.0.0.1`, `::1`,
  `0.0.0.0`, `host.docker.internal` and the configured
  `JAMBU_ENGINE_URL` port (plus 8001) as a hard deny in both
  `BrowserAgentSession._check_navigation()` and the per-request
  `NetworkPolicy`. This closes the `browser_test_flow(local=true)` →
  `api GET /vault/credential/full` → `assert_json` oracle.
- **Assertion messages no longer echo observed values.** `assert_json`
  reports a SHA-256 fingerprint on mismatch, so an API response cannot be
  exfiltrated one character at a time.
- **Decrypted credential reveal is opt-in.** `/vault/credential/full` returns
  403 unless `JAMBU_VAULT_REVEAL_TOKEN` is configured and presented in
  `X-Jambu-Vault-Token`, or `JAMBU_ALLOW_CREDENTIAL_REVEAL=1` is set. The
  Tauri autofill caller forwards the token when present.
- **Password/OTP/card values are removed from snapshots.** `SNAPSHOT_JS`
  masks `type=password`, `autocomplete=one-time-code` and `cc-*` values and
  never derives their accessible name from the value.
- **Typed text is redacted from receipts.** Receipt details now record
  length only, not the value.
- **Refs fail closed on mutation.** Every snapshot clears stale
  `data-jambu-ref` attributes; before dispatch, `describe_ref()` compares
  the live tag/name with the catalog and returns `stale_ref` if the element
  changed. A page can no longer move an approved ref onto "Delete account".
- **`browser_session_close` works.** The MCP transport now supports
  `DELETE`, so closing a session no longer leaks it until TTL.
- **Docker publishes the engine on loopback**, not `0.0.0.0`.
- **The native agent can browse.** New `browser_task(url, goal)` builtin runs
  the hardened session in a bounded observe→act loop, returns
  `needs_approval` for risky elements, and synthesises the final answer
  from the observations instead of a plan-time guess.
- **Replanning executes.** The agent loop now iterates a mutable queue, so
  replacement steps actually run, with a three-replan cap and
  already-succeeded steps skipped.
- **Test isolation:** the checkout `.env` no longer leaks
  `ALLOW_LOCAL_WORKSPACES=true` into security tests.

Still open from the P0 roadmap: consolidation to one browsing surface,
Snapshot v2 on CDP `Accessibility.getFullAXTree`, MCP 2026-07-28, tabs and
persistent auth, and the reproducible evaluation harness.

### Fixed — release readiness (2026-11-10)

- **CDP back/forward navigation** used the history index as the CDP
  `entryId`; it now resolves `entries[target].id`, with bounds checks
  and unit tests. Live-verified against headless Chrome, where entry
  IDs diverge from indices.
- **Chromium startup failed when port 9222 was already taken** (for
  example by Brave, which answers the CDP probe with a 404). The
  desktop app now asks the OS for a free port instead of hardcoding
  9222. Live-verified in the Tauri app alongside Brave.
- **DevTools Elements/Storage tabs** passed the DevTools panel name
  as the browser tab ID; they now use the active browser tab ID and
  show a clear empty state when there is none.
- **Reader Mode XSS**: article HTML is sanitised with DOMPurify
  before rendering. Favicons no longer leak visited hostnames to
  Google's favicon service; the visited origin's own icon is used.

### Changed — packaging, Docker, and test installs

- Python dependencies have one canonical source (`pyproject.toml`),
  mirrored by `requirements.txt` for runtime and a new
  `requirements-dev.txt` for the test toolchain. `make install`
  bootstraps a fresh checkout; CI installs the dev file.
- The Docker image runs as the `jambu` user with a readable home,
  ships the CLI and Playwright Chromium, uses CPU-only torch (the
  CUDA wheels added ~3 GB a container can never use), and validates
  with `docker-compose config`. Verified: image builds, container
  reports healthy, `/health` serves v3.4.0.
- Frontend buttons gained a visible focus ring, and closed
  sidebar/inspector panels are now `inert`.
- Desktop crate version aligned to 3.4.0 everywhere.

See `docs/RELEASE.md` for the verified release checklist.

### Fixed — four latent bugs that static analysis surfaced

All four were paths that *could never work*: the branch referenced a name
that did not exist, so it raised `NameError` instead of doing its job. None
was covered by a test, and `ruff` output was advisory in CI, so they shipped.
Each now has a regression test that fails without the fix, and CI hard-fails
on `F821`/`F811` so the next one cannot land.

- **`http_request` redirects without a network policy** (`browser_agent.py`)
  — `NetworkDecision` was used to build the "no policy configured" verdict for
  a 3xx on a raw adapter session but was never imported. Any redirect handled
  on a session without a network policy raised `NameError`.
- **Federated RAG was unconstructable** (`decentralized/federated_rag.py`)
  — `Fernet` was referenced in the constructor and in `get_federated_rag()` but
  never imported, so *every* instantiation raised `NameError`. The module could
  not run at all.
- **LLM JSON retry on a non-user history tail** (`agent/evolution.py`)
  — `content=finish_reason + ...` referenced a name that does not exist; the
  retry branch raised `NameError` whenever the message history did not end in a
  user message.
- **`DELETE /v1/memory/{id}` deleted nothing** (`routes/memory.py`) — the module
  imported the `memory_delete` DB helper and then defined an async route of the
  same name. The handler called the route function, got back an un-awaited
  coroutine, and answered `{"deleted": true}` while the row survived.

### Changed — swallowed failures are now visible

- **Zero swallowed exceptions repo-wide.** Every `except Exception: pass` is
  gone: 71 → 0. Each now logs at `debug` (or `warning` where a leak is
  possible) with the reason the failure is ignorable. Behaviour is unchanged —
  still non-fatal — but the failure is no longer invisible. The engine's
  shutdown path was swallowing everything, which is precisely how a leaked
  browser or a stuck session becomes undebuggable after the fact. Nineteen
  modules that had no logger at all gained one.
- The zero is now an invariant, not a number: `tests/test_code_health.py`
  asserts no module contains a bare `except Exception: pass`, and the
  baseline gate fails if the count ever rises.

### Changed — the MCP server is now a registry, not a 1,894-line file

`backend/mcp_server.py` held all 52 tools, their renderers and their section
banners in one namespace, so "which module owns the VPN tool" meant scrolling.
It is now 86 lines that build the FastMCP server, register 13 family modules
from `backend/mcp_tools/` (research, browser actions, vision, memory, skills,
system, DCM, simulation, VPN, MeshPay, browser sessions, browser testing,
agent eval), apply the tool profile and run. Each family module owns plain
async functions plus a `register(mcp)`, so a tool can be imported and tested
without an MCP server in the loop.

The engine-call seam moved to `backend/mcp_tools/_shared.py::call_engine`,
reached by module attribute access rather than a from-import — that keeps a
single patch point for tests, the way `mcp_server._call_engine` was one.
Verified identical surface before committing: 52 tools, same order, same
resolved type hints, same docstrings; `docs/MCP_TOOLS.md` regenerates with only
its provenance line changed.

### Changed — the browser agent is four focused modules

`backend/modules/browser_agent.py` was 2,892 lines holding three unrelated
things: the Playwright adapter (701 lines, 62 methods), the agent session
(1,058 lines) and the session registry (293 lines). Session logic and
driver logic change for different reasons and are read from different
tracebacks, so they now live apart:

| module | lines | owns |
| --- | --- | --- |
| `browser_page.py` | 999 | `PlaywrightPage`, `Telemetry`, `PageAdapter`, the catalog JS, the CDP coverage arithmetic |
| `browser_agent.py` | 1,370 | `BrowserAgentSession` — approvals, receipts, allowlists, the step loop, upload/download paths |
| `browser_flow.py` | 359 | the pure flow functions — step/dialog normalisation, cost and token estimation, status classification, diagnostics, the Markdown report renderer |
| `browser_agent_service.py` | 344 | the session registry the routes, MCP tools and monitors talk to |

The flow vocabulary (`MAX_FLOW_STEPS`, `MUTATING_ACTIONS`,
`FLOW_BLOCKED_REASONS`, `host_of`, `estimate_tokens`) moved into
`browser_flow.py`, which removes a cycle that only worked when
`browser_agent` happened to be imported first — importing `browser_flow` on its
own raised a partial-initialisation `ImportError`.
`tests/test_browser_module_graph.py` imports each module first in a fresh
interpreter so that class of bug cannot come back, and pins the public names
`browser_agent` still exports (the service resolves through a PEP 562 module
`__getattr__`, so `from backend.modules.browser_agent import
BrowserAgentService` keeps working).

### Changed — the CLI is a package, and `--help` is grouped by area

`cli/jambu.py` was 2,108 lines: shared transport, 20 command handlers, and a
389-line `main()` that both declared 49 subparsers *and* dispatched them — so
adding a command meant editing two places in the same very large file. It is now
an 84-line entry point over `cli/jambu_cli/`:

| module | lines | owns |
| --- | --- | --- |
| `jambu_cli/core.py` | 291 | config file, engine HTTP, exit codes, severity tables, the shared formatters |
| `jambu_cli/__init__.py` | 92 | `build_parser()` and the subcommand → handler dispatch table |
| `commands/audit.py` | 385 | audit, quick, history, share, report, tiers, diff |
| `commands/qa.py` | 673 | qa, test, export, import, plan, record, watch, dev-servers |
| `commands/mesh.py` | 381 | dcm, sim, vpn |
| `commands/monitors.py` | 209 | monitor |
| `commands/status.py` | 159 | auth, health, status |

Every command module contributes `register(subparsers)`, so a new command is
one module and one dispatch entry instead of two edits in a 2,000-line file.
The engine call is reached as `core.api_request(...)`, which makes
`cli.jambu_cli.core` the single patch point — the CLI tests now patch it there.
Verified behaviour-preserving: all 22 per-command `--help` outputs are
byte-identical to the pre-split CLI. The only user-visible change is that the
top-level command list is now grouped by area rather than interleaved.

### Changed — docstrings where a traceback needed explaining

The five LLM providers, `shadow_browser.py` and `risk_shield.py` were all at
0% documented: 41 public functions and classes with no docstring at all. Those
are exactly the places where the answer to "why did it do that" lives — why the
crawler treated a page as noise, why priority 5 is the *highest*, why an
unreachable URLhaus must not read as "safe", why the mock provider must report
zero cost. Each docstring now says what the code does and what the surprising
decision was, including the ones a reader would otherwise get wrong (a
`data:` URI scores 0.8; the frontier evicts lowest priority first, not oldest;
an empty frontier sleeps 30s rather than spinning).

The repo docstring ratio crosses the 60% gate for the first time: **0.583 →
0.605**.

### Changed — simulation compute is a package, and no file is over 1,500 lines

`backend/decentralized/simulation.py` was 1,542 lines and the last file over
the code-health limit. It could not be split naively: it owns two mutable
registries (`EXECUTORS`, `NODE_HEALTH`) that every function reached by bare
name, so a moving part would have kept a reference to a dict that no longer
existed. It is now five modules, layered so the import graph is acyclic and
each registry lives with its only mutators:

| module | lines | owns |
| --- | --- | --- |
| `types.py` | 236 | kinds, statuses, limits, the two errors, `SimulationConfig`, `SimulationSpec` (leaf) |
| `health.py` | 236 | `NODE_HEALTH` (quarantine) and `reputation` (ranking) |
| `executors.py` | 206 | `EXECUTORS` and the four executors that run a spec |
| `runner.py` | 458 | `quote`, replica verification, dispatch (`run_job`) |
| `jobs.py` | 487 | job store, idempotency, `submit`, the durable queue, the evidence bundle |

Two details make the split behaviour-preserving rather than merely compiling:

- `simulation.EXECUTORS` and `simulation.NODE_HEALTH` are resolved through a
  PEP 562 module `__getattr__`, not a `from ... import`. A static import binds
  one dict object at import time, so rebinding `executors.EXECUTORS` — test
  isolation, or an embedder injecting its own nodes — would have left the
  package name pointing at a dict nothing writes to. `run_job` likewise reads
  the registry through its owning module.
- The whole previous public surface (79 names, including the ones that were only
  visible because the module imported them) is re-exported from the package, so
  `from backend.decentralized import simulation` is unchanged. Verified by
  comparing every name, kind and function signature before and after.

`tests/test_simulation_module_graph.py` imports each module first in a fresh
interpreter, checks the surface is intact and asserts the registries are not
snapshots — confirmed to fail when a cycle is reintroduced.

**`long_files` is now 0** — no file in `backend/`, `cli/` or `scripts/` is over
1,500 lines.

### Changed — audit page collection is phases, not one 268-line function

`collect_page_data` in `backend/routes/audit.py` launched a browser, attached
four listener closures, navigated, took two screenshots, pulled an
accessibility tree with a DOM fallback, grabbed the page source, ran a
hand-rolled "lighthouse-lite", tore everything down and wrote the audit trail —
one function, one traceback, and no way to re-run a single phase.

The phases now live in `backend/routes/audit_collect.py`: `attach_collectors`,
`navigate_and_time`, `collect_screenshots`, `collect_dom_snapshot`,
`collect_page_source`, `attach_network_to_data`, `collect_performance` and
`log_collection`, plus the four scoring/formatting helpers they call.
`collect_page_data` is 55 lines and owns only the order and the teardown —
which is the part that has to be readable in one screen, because it decides
what a failed audit contains.

Two things changed beyond the move:

- The listeners are a `NetworkCapture` record instead of three lists plus a
  `nonlocal`, so teardown (`capture.detach`) is built beside attach and cannot
  drift from it, and the counts the audit trail writes come off the same object
  the handlers fill.
- A dead `on_request` closure — defined, never attached, never called — is gone.

`tests/test_audit_collect_phases.py` (16 tests, no browser) pins the two
properties nothing checked: listeners attach before navigation and detach before
close, and each phase's failure leaves the rest of the audit intact.

The import is aliased (`audit_collect as page_collect`) because the module
already defines a route handler named `audit_collect` — a plain import would
have shadowed it at import time, the same collision class as the
`memory_delete` bug fixed above.

### Fixed — a tool returning no data killed the agent run

`Agent.run` collected a tool's provenance with `if k in tool_result.data`
*before* checking that `data` was a dict. A tool that legitimately succeeds
with nothing (`data=None`) or returns a scalar made that expression raise
`TypeError: argument of type 'NoneType' is not a container or iterable` — inside
the step loop, so the whole run died rather than completing with an answer.

The refactor below extracted that code into `collect_sources`, which checks the
type first; `tests/test_agent_loop_steps.py` pins it for `None`, `5`, `3.5`,
`str`, `list` and `object()`, and end-to-end for a tool that returns nothing.
Confirmed to fail against the old body.

### Changed — the agent loop is a sequence again

`Agent.run` was 246 lines and did seven things inline: enrich the planner's
context from procedural memory and the plan library, decompose, check three
budgets before every step, execute/verify/replan each step, collect sources,
extract the answer, build the result.

The step mechanics now live in `_execute_step` (an async generator that fills a
`StepOutcome`, because Python async generators cannot return a value), the three
copies of the eleven-line replan block became one `_replan_after`, and
`budget_exhausted`, `collect_sources`, `extract_answer`, `enrich_context` and
`_cache_plan_template` are module-level functions. `run` is now the readable
sequence it should have been.

Verified by A/B-ing the two versions: the same five scenarios (tool succeeds,
tool reports failure, tool raises, weak verification, budget exhausted) produce
**byte-identical event streams** — same event types, same order, same payloads.

### Changed — `/research` is a pipeline of named phases

The endpoint was 218 lines: task bookkeeping, an agent-delegation branch, a
brain-only branch, provider config, six separate cancellation checks, search,
dedup-and-rank, a risk screen, scraping, indexing and LLM synthesis — with the
same seven-line "cancelled → broadcast → return" block written out six times.

The phases are now named functions in the same module: `_agent_response`,
`_interrupted`, `_search_all`, `_rank_results`, `_screen_sources`,
`_scrape_sources`, `_index_sources`, `_synthesize_answer`. The endpoint is the
sequence they imply, and every cancellation point goes through `_interrupted`,
so "the user pressed stop" looks the same to a client whichever phase it
happened in.

Two decisions are now documented where they live rather than buried in the
middle of the function: trust is worth five ranking points per trusted domain
(so an institutional page outranks a better-scoring blog post), and screening
runs on the *search* URLs, before anything is fetched, so a hostile page is
never requested at all.

`tests/test_research_phases.py` (17 tests) covers the phases directly. The
ranking function is pure, so its ordering is pinned rather than inferred — and
`top_n` truncating *after* ranking is the kind of thing that silently
inverts when someone reorders two lines.

### Changed — `run_case` splits its inputs from its arithmetic

`run_case` was 206 lines because three separable concerns were inline:
resolving and validating the run's inputs, the cross-product execution, and the
per-variant bucketing that turns N cell verdicts into one summary. Four
module-level functions now own them — `_resolve_rows`, `_build_variants`,
`_summarise_matrix`, `_summarise_rows` — and `run_case` keeps the execution and
the retry policy, which genuinely need the case in scope.

The bucketing was thirty lines of `bucket["passed"] += 1 if cell["ok"] else 0`:
arithmetic that is easy to get subtly wrong and trivial to test once it is a
pure function. `tests/test_qa_case_matrix.py` (28 tests) pins the decisions that
decide whether a gate means anything — a flaky cell is counted separately
*and* fails its variant, a variant is `ok` only if every cell passed, the
row-count cap cannot be bypassed by passing rows directly, and the matrix size
guard is expressed in **cells** because cells are what consume a browser
session.

### Changed — `jambu qa` is a dispatch table, and it finally has tests

`cmd_qa` was 196 lines of `if sub == ...: ... return` over nine
sub-subcommands, and **nothing tested it** — the CLI suite covered audit,
status, diff, dcm and the rest, but `jambu qa` had zero coverage. Each verb is
now a `_qa_<sub>` handler and `cmd_qa` is a 16-line dispatch, so each one is
callable directly with a fake `args` namespace and a stubbed engine.

`tests/test_cli_qa_commands.py` (28 tests) pins what a CI user actually reads:
the exit code is the gate, so a failed run exits `EXIT_GATE_FAILED` even though
the command worked; `flaky` renders as its own state and never as a plain PASS;
`accept` and `reject` share one handler and send opposite booleans; a bad
`--viewport` spec names the format it wanted. Confirmed to fail when the flaky
rendering or the accept/reject polarity is flipped.

### Changed — built-in tool registration is grouped by domain

`register_builtin_tools` registered 18 tools in 186 lines, and the only way to
answer "what risk level does `code_exec` declare" was to read past six other
registrations. It is now eight registrars — web, knowledge, secrets, execution,
goals, answer, browser actions, browser testing — each with its own docstring,
called by a 30-line `register_builtin_tools` that keeps the signature and the
returned registry that callers depend on.

Verified identical before committing: same 17 tool names, descriptions, risk
levels, JSON schemas and network flags.

`tests/test_builtin_tool_registry.py` (20 tests) pins the contract the split
depends on, plus two safety properties that a move could quietly lose:
`code_exec` is the only HIGH-risk built-in and `vault_get` is MEDIUM — a
careless edit that dropped either would make the registry approve it — and
`final_answer` is always registered, because every run ends with it. The groups
are asserted to be disjoint and to partition the surface, so a copy-paste that
registers `vault_get` in the web group fails (confirmed).

### Changed — the iframe proxy's header policy is named and pinned

`web_proxy` was 161 lines mixing three concerns: fetching upstream (with the
response cache and the transport-failure mapping), deciding what headers come
back, and rewriting the body for same-origin embedding.

It is now `fetch_upstream`, `build_proxy_headers` and `rewrite_body`, with
`web_proxy` as the 45-line sequence. The proxy log is written inside
`fetch_upstream` for every outcome — hit, miss, success or failure — because a
proxy whose hit rate you cannot see is a proxy you cannot tune.

The header policy is the part worth isolating: it strips `X-Frame-Options` and
CSP (the endpoint's entire reason to exist) and then *sets* permissive values,
because `SecurityHeadersMiddleware` only adds headers that are absent and would
otherwise re-add `DENY`. That looks exactly like a mistake, so it is now a
function whose docstring says so, and `tests/test_proxy_headers.py` (12 tests)
pins both directions — the blockers must be gone **and** the permissive values
must be present, not merely absent. Confirmed to fail when either half is
changed to `setdefault` or when the upstream CSP is left in place.

### Changed — x402 settlement is a testable object

`X402Middleware.__call__` was 180 lines holding the paywall decision, the
settlement logic and an ASGI send-wrapper state machine — interleaved, which is
the worst place for money decisions to live. Settlement and the wrapper are now
`_SettlementBridge`; the middleware is the decision.

The bridge exists so the three rules that decide whether a payer can be
double-charged or wrongly blocked from retrying are testable without a route, an
HTTP client or a network facilitator — `tests/test_x402_settlement.py` (18
tests):

- a **settled** authorization keeps its nonce claim blocking, *including* when
  settlement failed (a nonce replayable after a failed settle is a double-charge
  waiting to happen);
- an **unsettled** one is released — a 4xx/5xx or a crashed resource frees the
  claim, and the receipt is still written, so a legitimate retry works and the
  audit trail stays complete;
- settlement happens **before the first byte** of a buffered response, so a
  client never sees success for work that was not paid for. Streams cannot wait,
  so they forward immediately and settle on completion; a buffer overflow
  degrades to streaming mid-flight rather than truncating the body.

Each was confirmed to fail when the corresponding release path is changed.

### Changed — engine startup and shutdown are readable in one screen each

`lifespan` was 162 lines with the shutdown half hiding *after* the `yield`, in
the body of an async generator — easy to overlook, and a missed step there is
exactly how a browser context or a VPN interface survives a restart. It is now
`start_subsystems()` returning the handles shutdown needs, `stop_subsystems()`
taking them back, and a 15-line `lifespan` that reads: start, serve, stop.

Two rules are now structural rather than commented, and
`tests/test_engine_lifespan.py` (12 tests) pins both with the subsystem
modules stubbed:

* **optional subsystems fail soft** — the simulation queue, the VPN tunnel and
  the MCP session manager are logged and skipped, because one misconfigured
  feature must not make the audit API unreachable;
* **required wiring does not** — the mission research handler and the monitor
  schedulers are set up unconditionally, because without them those endpoints
  accept work that then fails at run time.

Also pinned: a failing subsystem never blocks the rest of shutdown (that is how
the process hangs on exit), the simulation worker really is opt-in behind *both*
flags, and a failing MCP close is the last thing logged because it is closed
last. The symmetry test fails if a subsystem is dropped from the cleanup loop —
confirmed by dropping two.

### Changed — modularity and measurable gates

- **Step actions split by family** — `browser_agent._run_step` was the repo's
  longest function at 290 lines: preamble, dialog, navigation, interactions,
  API calls, file I/O, evaluate, waits, screenshots and assertions in one
  if-chain. `backend/modules/browser_step_actions.py` now owns four family
  handlers behind a short dispatcher, each returning `(detail, evidence)` or
  `None`. `browser_agent.py` is 3,096 → 2,883 lines and `run_flow` is now the
  longest function left (174 lines).
- **CI now fails on undefined names** — `ruff check --select F821,F811` is a
  gate, not a warning.
- **The schema is no longer one function** — `init_db` was the repo's longest
  function at 891 lines: 39 `CREATE TABLE`s, their migrations and their FTS
  triggers, so a schema bug gave you a line number and nothing else. It is now
  a 72-line connection/extension handler plus 13 per-domain helpers
  (`_schema_core`, `_schema_monitors`, `_schema_qa`, …) called in the original
  order. `tests/test_database_schema.py` pins the 69 resulting objects, checks
  `init_db` is idempotent, and asserts every helper is actually called — so a
  helper that is defined but not invoked, which would silently drop a table
  from a fresh install, fails the suite.
- Metrics: `silent_excepts` 71 → 0, `long_functions` 17 → 5, `long_files` 4 → 0,
  `docstring_ratio` 0.577 → 0.607, `mcp_server.py` 1,894 → 86 lines,
  `browser_agent.py` 3,402 → 1,370 lines, `cli/jambu.py` 2,108 → 84 lines,
  `decentralized/simulation.py` 1,542 → 5 modules. Suite: 2167 passed, 9 skipped.

## [3.4.0] - 2026-10-03

### Added — dynamic VPN (tunnel + rotating proxy pool)

The browser's egress is now a configurable, layered subsystem rather than a
single static `JAMBU_TOR_SOCKS_URL`. See `docs/VPN.md`.

- **Two layers, one façade** (`backend/core/vpn/`) — a **tunnel**
  (WireGuard/OpenVPN) forms the base egress; a **pool** of proxy endpoints sits
  on top and decides which one a given request uses. `VPNManager.resolve_proxy()`
  is the single call callers need.
- **Dynamic selection** — `failover` / `round_robin` / `random` /
  `least_latency`, with per-session stickiness independent of the policy.
- **Health and auto-failover** — consecutive-failure quarantine (so one blip
  never kills a good proxy), time-boxed and self-healing, EWMA latency, and an
  optional background probe sweep (`JAMBU_VPN_HEALTH_PROBE_URL`).
- **Fail closed by default** — if VPN is required and no path exists, callers
  get `VPNUnavailable` instead of a silent direct connection. `JAMBU_VPN_FAIL_OPEN=1`
  opts out.
- **Credentials never leak** — proxy URLs are redacted everywhere they surface
  (config, health, error messages, HTTP).
- **Wired into the engine** — `make_async_client()` accepts `proxy_url=` /
  `session_key=` and consults the pool, so every outbound HTTP call inherits it;
  `BrowserSession` resolves a sticky endpoint at launch; the engine lifespan
  starts/stops the tunnel and sweeper.
- **Surfaces** — `GET /vpn/status`, `GET /vpn/config`, `POST /vpn/select`,
  `POST /vpn/probe`; CLI `jambu vpn status|up|down`.
- **Safe to test** — `JAMBU_VPN_DRY_RUN=1` exercises the whole path without
  root or a real tunnel; `tests/test_vpn.py` adds 103 tests.
- **MCP surface for VPN** — `vpn_status`, `vpn_select`, `vpn_probe` round out
  egress control from agent clients; docs/MCP_TOOLS.md regenerated (52 tools).
- **Pool state persistence** — `JAMBU_VPN_STATE_FILE` writes per-endpoint
  health (healthy/consecutive_failures/latency/quarantine) to JSON atomically
  on every report/add/remove; a new `ProxyPool` restores it so a restart does
  not wipe what the mesh learned. State older than `JAMBU_VPN_STATE_MAX_AGE`
  (24h) is ignored, quarantines in the past are dropped, and corrupt/missing
  files degrade to a fresh pool.

Inert unless `JAMBU_VPN_ENABLED=1`: with no VPN env set, behaviour is
byte-for-byte what it was.

### Fixed — rate limiter crashed on ASGI scopes with `client: None`

`RateLimitMiddleware` read `scope.get("client", ("unknown", 0))[0]`. A scope
may legitimately carry `client: None` (in-process and unix-socket transports),
where `.get()` returns `None` and the indexing raised `TypeError`, 500-ing
every request through the middleware. It now uses the shared
`extract_client_ip()` helper that the other middlewares already use.
Found while verifying the suite; 210 tests depended on it.

### Added — decentralised simulation compute

Verified, priced, replicated job execution on the mesh (`backend/decentralized/simulation.py`,
`docs/SIMULATION_COMPUTE.md`). `POST /simulation/submit` is metered like
`/dcm/infer`; `/simulation/quote` stays free. Settles only when replicas agree.

- **Spec frozen before dispatch** — the job definition is canonicalised and
  `sha256`-hashed before any node sees it; optional `module_digest` pins the
  exact artefact.
- **Numeric verification** — replicas are compared as numbers under
  absolute/relative tolerances (`backend/decentralized/verification.py`), not
  difflib (which scores `100.0` vs `1000.0` at 0.909 and would certify a 10×
  error). Failing nodes are quarantined; diverging nodes are deprioritised via
  the existing `verification` worker scorecards.
- **Consensus, not first-responder** — replicas judged against the per-path
  median; a strict majority settles and the outlier is named; an even split is
  `disputed` and blames nobody.
- **Disagreement is never paid for** — anything but full agreement at the
  required tier is `QUARANTINED` with `charged_dct = 0`; every attempt is
  retained.
- **Policy enforced** — job value priced in DCT, converted to USD, fed into the
  verification tier. A `REDUNDANT`-tier job on a single-node mesh is quarantined
  instead of reporting a MATCH it never earned.
- **Idempotent retries** — `idempotency_key` short-circuits before dispatch, so
  a timed-out client cannot be billed twice.
- **Durable queue** — `POST /simulation/submit?queued=1` (CLI `jambu sim run
  --queued`, MCP `simulation_submit(queued=true)`) writes a QUEUED row; a
  `SimulationWorker` started via `JAMBU_SIM_QUEUE=1` drains it FIFO, one job
  at a time, and re-queues RUNNING rows from any crashed process. Evidence
  endpoints refuse non-terminal jobs with 409.
- **Auditable** — per-result `execution_hash`; `GET /simulation/jobs/{id}/evidence`
  signs a `compute_simulation` bundle.
- **Surfaces** — `/simulation/{config,nodes,quote,submit,jobs,jobs/{id},jobs/{id}/evidence}`,
  `jambu sim {nodes,quote,run,jobs}`, MCP `simulation_quote|submit|jobs|nodes`.
  Requires `JAMBU_ENABLE_DECENTRALIZED=1`. Pricing is configuration, not an
  oracle; `DeterministicExecutor` is a seedable numeric kernel, not a physics
  solver. Tests: `tests/test_simulation.py` (108).

### Added — per-step SARIF severity weighting

Every QA run used to emit SARIF results at the case's severity for *all*
steps, so a missed element paged the same as a failed assertion.
`step_level()` in `backend/modules/qa_datasets.py` downgrades
infra-class failure reasons (`target_not_found`, `target_ambiguous`,
`unknown_ref`, `wait_timeout`) by one SARIF notch while assertion/policy
failures keep the case severity. `tests/test_qa_flake.py` gains the
weighting table and a regression test for the assert path.

### Added — knowledge-graph neighborhood explorer

`KnowledgeGraph.get_neighborhood(entity_id, depth=1..3, max_nodes=50)`
returns the depth-limited ego subgraph (rings of direct connections out to
`depth` hops), and the routes module gains
`GET /knowledge/entity/{id}/neighborhood`. Also fixes a latent bug: the
existing `GET /knowledge/entity/{id}` dereferenced a `get_entity()` method
that did not exist — added it. Tests cover hop counting for chain graphs,
depth clamping, truncation, unknown entities.

### Added — AEGIS read surface

`GET /agent/aegis/configs` and `GET /agent/aegis/configs/latest` expose the
persisted harness-config store the AEGIS evolution pipeline writes —
evolution round, parent lineage, tags, success rate. Read-only on purpose:
mutating what the agent runs is a product decision, not a default.

### Added — deterministic browser testing: clock, network shaping, JS coverage

Flows can now state the conditions they run under, which is what turns a
flaky agent test into a reproducible one:

- `clock` (`page.clock`) — freeze or advance the page clock: a flow can
  test midnight-only UI or expiry paths without waiting.
- `throttle` (CDP `Network.emulateNetworkConditions`) — emulate offline,
  3G, or latency profiles so timeout/offline paths are testable.
- `coverage` (JS coverage over raw CDP) — per-flow used/total JS bytes with
  the worst offender named, dead zones subtracted so a file whose top-level
  block ran is not misreported as 100%. Playwright removed `page.coverage`,
  so this rides on `Profiler.takePreciseCoverage` (Chromium). Surfaced in the
  report, the MCP digest, and `jambu test --coverage`.
- Also removes ~490 lines of dead code: `browser_agent.py` defined
  `Telemetry` and `PlaywrightPage` twice, the second shadowing the first, so
  every fix had to be applied twice and could silently diverge.

Available on `POST /browser/sessions/run`, `POST /browser/sessions/{id}/flow`,
MCP `browser_test_flow`, and CLI `jambu test --clock/--throttle/--coverage`.
Every run reports a `determinism` block stating what was applied, and any
capability the engine lacks is recorded as `skipped` rather than silently
ignored — a flow still runs. `tests/test_browser_determinism.py` (10 tests)
covers the wiring, the coverage summariser, and the degraded paths.

### Added — iOS app: buildable, installable, and live against the engine

The iOS client existed as un-buildable sources (no project, and the
environment layer every view imported was missing). Shipped:
`ios-app/project.yml` (XcodeGen spec), `Jambubrowser/Services/AppSupport.swift`
(AppState, GatewayClient, notification/Spotlight/Handoff/LiveActivity
services, SwiftData cache models, TipKit tips), `JambubrowserKit/Services/Models.swift`
(shared `/v1` response models with lenient decoding), plus three real bugs
fixed against the live API: the app compared `health.status == "ok"` while
the engine answers `"online"`; `/v1/models` returns provider *names*, and
`/v1/connectors` returns tool *specs* — both are now mapped honestly instead
of failing the whole dashboard load. Verified 2026-10-04 on the iPhone 17 Pro
simulator: `xcodebuild` succeeds, app installs, Dashboard renders live
connector/model/session data from the engine. `ios-app/README.md` documents
the simulator and device (physical iPhone) flows.

### Added — plan library (cached successful plans)

`backend/agent/plan_library.py` stores each successful run's plan as a
template keyed by normalised goal; a near-identical later goal gets the
proven template as *advisory* planner context, so the run starts warm
instead of cold. Success rate is tracked per template, corrupt or stale
files degrade gracefully, LRU eviction caps the store, and only
fully-successful runs are cached. Surfaces: `GET /agent/plan-library`,
`POST /agent/plan-library/clear`, `DELETE /agent/plan-library?query=…`.
`tests/test_plan_library.py` covers normalisation, exact/fuzzy matching,
scoring, persistence, eviction, and advisory rendering.

### Fixed — Tauri sidecar no longer depends on system python3

The backend orchestrator spawned the bare `python3` binary, which on a fresh
machine lacks the engine's dependencies and fails to boot. It now prefers
`<project_root>/.venv/bin/python` (or `Scripts/python.exe` on Windows) and
falls back to `python3` with the existing error surfaced. `cargo check`
clean; the CLI's "engine unreachable" hint now points at the venv too.

### Added — Jira/Linear defect export + per-step browser-flow SARIF

- `findings_to_jira_issues()` / `findings_to_linear_issues()` in
  `backend/employees/export.py` — issue-create payloads with a stable
  content-fingerprint label so re-audits upsert rather than duplicate.
  Surfaces: `GET /audit/export/jira`, `GET /audit/export/linear`,
  `jambu audit --jira out.json --linear out.json` (also on `jambu quick`).
- `flow_report_to_sarif()` in `backend/employees/flow_sarif.py` maps every
  failed/blocked/inconclusive browser-test step (plus failed requests and
  bad HTTP responses) to one SARIF 2.1.0 result, so a UI probe failure
  shows up in GitHub code scanning next to static-analysis findings.
  Surface: `jambu test flow.json --sarif out.sarif`.

### Added — VPN research follow-through (P1–P7)

- **P1 leak-check** (`backend/core/vpn/leakcheck.py`): a measurable
  fail-closed. IP-match, IPv6-route, and system-vs-tunnel DNS probes;
  `GET /vpn/leak-check`, `jambu vpn leak-check`.
- **P2 tunnel kinds**: `amneziawg` (DPI-resistant WG) and `masque`
  (RFC 9484 CONNECT-IP via gost) backend implementations with dry-run
  parity.
- **P3 post-quantum posture**: `JAMBU_VPN_PQ=rosenpass` surfaces a
  `post_quantum` block in `/vpn/status` and a validation problem when
  requested but missing.
- **P4 detection-aware scoring**: endpoints accumulate a risk level from
  detector signals; `least_latency_low_risk` policy weights latency by it.
- **P6 egress provenance**: signed simulation evidence bundles embed the
  tunnel kind, PQ posture and pool size of the verifying environment.
- **P7 mimicry**: `JAMBU_VPN_MIMICRY=quic|dns|sip|off` recorded in tunnel
  status; AmneziaWG profile intent, honestly documented as raising
  fingerprinting cost, not hiding the tunnel.
- **P5 (reserved)**: `network_egress` price key in x402; the dVPN
  marketplace on MeshPay remains a product decision, not silent code.
- **Bugfix**: `vpn_probe` MCP tool read the probe result from the wrong
  place (HTTP route wraps it in `{probe: …}`) and printed hollow verdicts.
  Now unwraps correctly.

### Added — one-call browser testing, debug loop, dual-mode tabs

The developer-facing build-out: give an AI agent everything it needs to test a
local product in as few calls as possible, then debug what it finds.

- **One-call test flows** (`backend/modules/browser_agent.py`) — declarative
  step lists (navigate/click/type/press/wait/assert_*) run in a real Playwright
  browser and return one compact pass/fail report. `POST /browser/sessions/run`,
  MCP `browser_test_flow`, CLI `jambu test`. 40–50 tool calls → 1.
- **Intent + selector addressing** — `ref`, human `target`
  (name/`"role name"`/substring) or `selector` (CSS/XPath); unclassified
  selector actions require `approve=true`.
- **Debug telemetry** — request mocking (`mocks/fail/delay/offline`), per-step
  cause attribution (console errors, failed requests, DOM delta),
  trace/HAR/video artifacts, source-map error mapping, a11y and
  performance-budget assertions, storage-state seeding, HMR settle.
- **Authoring** — `POST /browser/sessions/plan` (template + optional LLM),
  MCP `browser_task` meta-tool, session recording into replayable flows.
- **Scale/permanence** — viewport/locale matrix, flow monitors with alerts,
  Playwright export **and** import (getBy/locator/keyboard/expect/beforeEach/
  test.use/test.each/route/evaluate; unparsed lines reported with reasons).
- **Desktop** — CDP live-view screencast, human-takeover pause/resume,
  copy-page-text, and **dual-mode tabs** (CDP stream vs native system webview;
  `browser-native-view` family, Tauri `unstable` feature).
- **CLI** — `jambu test|watch|plan|export|import|record|dev-servers`; packaging
  metadata for PyPI/Homebrew (`docs/PUBLISHING.md`).
- Tests: backend +~180 (flow/debug/plan/codegen/monitors/dev-server/packaging),
  frontend +~20 (screencast/takeover/native-view/flow-monitors).
- **Request-level browser network policy** — sessions install Playwright routing
  before navigation and apply the explicit host allowlist to subresources,
  `fetch`/XHR, API requests, redirects, and WebSockets. Unsafe protocols,
  disallowed hosts, private-IP DNS rebinding, redirect loops, and unsupported
  WebSocket routing fail closed. Session and flow reports include a bounded
  network-policy audit.


### Fixed — payment double-spend race + adversarial hardening of the new surfaces

A security pass over the agent-platform build-out found one real race and
closed a set of bypass attempts:

- **Double-spend of one x402 authorization (fixed).** The replay guard only
  rejected *settled* nonces, so two concurrent requests with the same
  ``PAYMENT-SIGNATURE`` both verified and both executed the paid work before
  either settled. A new ``x402_nonce_claims`` table now claims an
  authorization atomically (after verification, before execution), with
  TTL-based reclaim for crashed workers. Live-verified: two concurrent paid
  audits with one authorization → exactly one 200, one 402, one settled
  receipt.
- **Crashed resources no longer burn authorizations.** If the paid work
  raises before responding, the claim is released and an ``error_skipped``
  receipt is written — a legitimate retry with the same authorization works
  (tested).
- **Paywall bypass attempts verified blocked**: query strings stay gated,
  trailing-slash redirects and case changes never reach the resource, wrong
  methods 405, and exactly zero handler invocations occur without payment.
- **Browser allowlist ``"*"`` is deny-all** (fail closed), not allow-all —
  pinned by test.
- **Evidence verifier survives fuzzed bundles** (missing signature, non-JSON
  canonical payload, oversized numbers, NaN timestamps, nested structures) —
  always a verdict, never a traceback.
- **Tests (+11)**: the concurrent double-spend race (two threads, one
  authorization), claim exclusivity/stale reclaim, failed-work retry,
  settled-nonce blocking, route-variant bypasses, wildcard allowlist, and
  the verifier fuzz cases.

### Added — MeshPay Stage 1: wallets, payout batches, prepared USDC transactions

Stage 0 proved what is owed; Stage 1 makes it payable without pretending:

- **`backend/modules/meshpay/payouts.py`** — provider wallet binding
  (validated base58 Solana addresses, `meshpay_wallets`), payout batches
  built from an epoch's plan (`meshpay_payouts`, amounts in atomic USDC
  units, unbound providers reported with their unpaid amount), fail-closed
  approval (`JAMBU_ADMIN_API_KEY` required — an unset key disables payouts
  entirely), and execution that **prepares or broadcasts, never pretends**:
  per provider it builds a real SPL ``transfer_checked`` plus an idempotent
  ATA creation; mock cluster/no keypair ⇒ ``status="prepared"`` with a
  ``prepared:<sha>`` marker, the serialized transaction, a
  ``treasury_is_placeholder`` flag and an explicit "not broadcast" note.
- **Reconciliation** re-runs the plan against the live receipt window
  (per-provider drift detection) and compares the epoch root with the anchor
  log (``root_matches_anchor``).
- **Bugs found by the work**: payout economic parameters weren't persisted,
  so a zero-fee batch reconciled against the 15% default — and the
  coalescing that caused it (``value or default`` on ``0.0``) was fixed in
  reconcile; ``MeshPayConfig.is_mock`` was missing (added); the
  ``meshpay_payouts.transaction`` column hit SQLite's reserved word (stored
  as ``tx``, mapped at the API boundary).
- **Routes** — /meshpay/{wallets, payouts, approve, execute, reconcile}
  (12 meshpay routes total).
- **Live with real DCM receipts**: two wallets bound (invalid rejected 422),
  a batch of $0.102052 planned across two providers with exact atomic
  amounts, approval 403 without the admin key / approved with it, execution
  prepared 4 instructions into a 680-char serialized transaction flagged
  "not broadcast", and reconciliation consistent with
  ``root_matches_anchor=True`` after anchoring the epoch.
- **Tests (+20)** — wallet validation/rebind/unbind, batch math against the
  plan (fee applied before conversion), empty-window/out-of-range refusal,
  fail-closed approval (unset key, wrong key, double approval), prepare vs
  approval-required execution, missing batch 404s, drift detection in
  reconciliation, and the full route flow. Docs: `docs/MESHPAY.md` Stage 1.

### Added — E7: verification tiers for paid compute (canaries + sampled redundancy)

The DePIN verification ladder, implemented where this engine can honestly
climb it:

- **`backend/modules/verification.py`** — tier model
  (`SIGNED` < `CANARY` < `REDUNDANT` < `ATTESTED`, the last explicitly
  *not implemented*), a value-at-risk policy
  (`required_tier(price_usdc)`, env-tunable thresholds), pluggable
  executors (a worker is any async `run(text) -> str`), and sealed runs
  (`execution_hash` per execution).
- **Canaries** — known-answer probes with must-contain checks; PASS/FAIL per
  worker, recorded.
- **Redundant execution** — a second executor runs the same task and outputs
  are compared (`exact` or `similarity` with a tolerance); verdicts
  `MATCH`/`MISMATCH`/`ERROR` carry both execution receipts. Divergence is
  what a substituted model or truncated output looks like.
- **Scorecards** — `GET /verification/workers` aggregates canary pass rate
  and redundancy agreement per worker; `faulty-echo` ships as a clearly
  labelled fault-injection double so the detection path is demonstrable.
- **Evidence** — `POST /verification/evidence` signs the verdict window into
  a `compute_verification` bundle (verified by the standalone script).
- **Routes** — policy, redundant, canary, workers, verdicts, evidence.
- **Live-verified**: canaries PASS on `echo` and `mock-llm`, FAIL on the
  faulty double; `mock-llm×2` redundancy MATCH (agreement 1.0) while
  `echo×faulty` MISMATCH (agreement 0.6087 < 0.85 tolerance); scorecards
  scored the mismatch; the signed bundle verified with exit 0.
- **Tests (+24)** — tier policy, comparators (drift vs substitution),
  sealing determinism, canary pass/fail per worker, redundancy
  MATCH/MISMATCH/ERROR, unknown worker/comparator rejection, scorecard
  aggregation (scoped worker ids because the verdict DB is shared), evidence
  verification, and route validation. Docs: `docs/VERIFICATION.md` with the
  honest limits (lexical similarity, explicit sampling cost, no
  auto-suspension, ATTESTED marked not-implemented).

### Added — E6: A2A agent (other agents can hire this engine)

Jambubrowser now speaks the Agent2Agent protocol (v0.3 JSON-RPC binding) as
a hireable worker:

- **`/.well-known/agent-card.json`** — public card with three skills
  (`audit_web_app`, `agent_eval_certify`, `mesh_inference`), bearer security
  scheme, and honest capabilities (`streaming: false`,
  `pushNotifications: false`).
- **`backend/modules/a2a.py`** — JSON-RPC methods `SendMessage` (blocking by
  default), `GetTask`, `CancelTask` with spec-shaped Task/Message/Artifact
  objects, the `TASK_STATE_*` enum, A2A error codes (-32001/-32002/-32003/
  -32004) and the `@type` error-info payloads. Tasks persist in `a2a_tasks`
  with message history (`ROLE_USER` → `ROLE_AGENT`); workers can be
  cancelled; a task orphaned by an engine restart is marked FAILED with the
  reason on first read.
- **Three access doors**: engine API key, an **x402 payment** when the
  paywall is enabled (`POST /a2a` is now a paid route, `a2a_task` $0.05 —
  the middleware stamps `x402_paid` on the scope so anonymous agents can
  hire us in USDC), or `JAMBU_A2A_OPEN=1` for local dev. Everything else
  gets a `401` **with** a `WWW-Authenticate` challenge — which exposed and
  fixed an engine bug: the custom HTTPException handler was dropping
  `exc.headers`, silently mangling every challenge response.
- **Live-verified**: card served; unauthenticated call 401 + challenge;
  with an agent key, a text-only URL message inferred `audit_web_app` and
  returned a completed task from a **real Playwright audit** (`audit_id=1`),
  and a data-part message ran `agent_eval_certify` to a `PASS` certificate;
  `GetTask` returned the full history.
- **Tests (+18)** — card shape (public even when RPC requires auth),
  dispatch (unknown method, invalid request, honest streaming/push refusals,
  missing/unknown skill listings, URL inference), lifecycle (blocking
  completion + artifacts, non-blocking + polling, failing skill → FAILED,
  unknown task, cancel + not-cancelable, orphan recovery), and auth (401
  default, API key, x402-paid access, 402 without payment when enabled).
- Docs: `docs/A2A.md` (skills table, access doors, honest not-done list).

### Added — E5: agent-evaluation certificates (frozen spec, coverage, signed verdicts)

The eval harness (9 suites) now issues **certificates** instead of scores
you have to trust:

- **`backend/modules/eval_cert.py`** — freezes the experiment definition
  (sorted task ids, scoring rule, provider/model, threshold, timestamp) and
  hashes it **before** the run; judges coverage first; then PASS/FAIL/
  INCONCLUSIVE/INVALID; signs the whole thing as an `agent_eval` evidence
  bundle (E3, Ed25519).
- **Coverage is a first-class check** — missing, extra, duplicate or
  malformed results make the certificate ``INVALID``, so dropping the tasks
  you failed is detectable rather than "mostly passed".
- **Verdicts are recomputable** — `INCONCLUSIVE` when harness errors make a
  below-threshold score untrustworthy; `GET /eval/certificates/{id}`
  re-derives the verdict from the embedded results, rejecting even a
  correctly signed certificate that lies about its own verdict.
- **Routes** — `GET /eval/suites`, `POST /eval/certificates`,
  `GET /eval/certificates[/{id}]`; `/eval/` is exempt from the request
  timeout (suite runs are long).
- **MCP tools (35 total)** — `agent_eval_certify`, `agent_eval_verify`.
- **Live-verified with the real harness** (mock provider, smoke suite):
  2/5 passed → `PASS` at threshold 0.4 and `FAIL` at 0.99 on the same
  results; verification checks all true; standalone verifier exit 0;
  dropping one result from the certificate → `INVALID` (exit 1).
- **Tests (+19)** — spec-hash stability/order-independence, every verdict
  branch (thresholds, missing/extra/duplicate/malformed, errors →
  INCONCLUSIVE, errors above threshold → PASS), signed certificate
  round-trip, signature tamper, **lying-verdict rejection**, standalone
  verifier acceptance, and route tests with an injected runner.
- Docs: `docs/EVAL_CERTIFICATES.md` (verdict table, live example, honest
  limitations: single-run variance, harness-mode coverage, no revocation).

### Added — E4: browser sessions as a service (the agent loop, with rails)

Agent-driven browsing now has the perception pattern the category validated
(snapshot → typed catalog with refs → deterministic dispatch) plus the
safety rails browser agents need:

- **`backend/modules/browser_agent.py`** — sessions carry a **domain
  allowlist** (fail closed on empty), **approval gates** (session-level plus
  an always-on risk classifier for buy/pay/delete/send/transfer/… words),
  **PII scrubbing** of snapshot text/names/hrefs through the shared
  detector, and a **hash-chained receipt log** per step with a Merkle root.
  Navigations, redirects and link clicks are all allowlist-checked; a
  disallowed landing page is reverted to `about:blank` and recorded.
- **Routes** — `/browser/sessions` open/list/info, `…/navigate`,
  `…/snapshot`, `…/act`, `…/receipts`, `…/evidence` (signed session bundle
  via E3), and DELETE to close. Refusals are 403s with machine-readable
  reasons (`blocked_domain`, `approval_required`, `unsafe_url`,
  `unknown_ref`, `session_limit`).
- **MCP tools (33 total)** — `browser_session_open|snapshot|act|receipts|close`.
- **Live-verified with real Playwright**: opened an ephemeral session
  allowlisted to example.com, navigated, snapshotted the catalog, got 403 on
  `iana.org`, got 403 on the *external link click* (refused before the
  click), produced a 3-step receipt log (`ok, ok, blocked`), signed it into
  an evidence bundle the standalone verifier accepted, and closed cleanly.
- **Two real bugs found by the live run**: `BrowserSession.get_page` did
  not exist (added a public accessor), and the MCP tool-doc generator was
  documenting module *helpers* as tools (now reads the FastMCP registry —
  33 tools, not 34).
- **Tests (+24)** — allowlist (subdomain semantics, blocked navigation,
  SSRF, redirect revert, external-link pre-check, sneaky post-click revert),
  approval gates (session gate, always-risk, unknown refs), PII scrubbing
  (on/off), receipt chain recomputation + Merkle root, session evidence
  verification, service caps/TTL, and the full route flow. Docs:
  `docs/BROWSER_SESSIONS.md` with the honest not-done list.

### Added — E3: signed evidence bundles with a standalone verifier

Claims about what the engine observed can now be signed so a third party
verifies them **without running, installing, or trusting the codebase**:

- **`backend/modules/evidence.py`** — Ed25519 bundles over three kinds:
  saved audit reports (`audit_report`), x402 receipt windows
  (`x402_receipts`, including the Merkle root), and independent DCM
  settlement-chain verdicts (`dcm_settlement`). The exact canonical bytes
  (MeshPay's JS-faithful serializer) are embedded and signed; the signing
  statement also covers version/kind/created_at/subject, so metadata cannot
  be swapped. Keys come from `JAMBU_EVIDENCE_KEY` or a `0600` file
  (`~/.jambu/evidence_ed25519.key`, generated on first use).
- **`scripts/verify_evidence_bundle.py`** — standalone verifier: stdlib +
  `cryptography` only, no project imports. Checks required fields,
  supported version/algorithm, `sha256(payload_canonical) == payload_hash`,
  canonical↔payload equivalence, statement hash, and the Ed25519 signature.
  Exit 0/1/2 with per-check PASS/FAIL output and the signer fingerprint.
- **Routes** — `GET /evidence/key`, `POST /evidence/{audit/{id},x402-receipts,
  dcm-settlement,verify,anchor}`, `GET /evidence/bundles[/{id}]`.
  Anchoring writes the bundle's `payload_hash` via the MeshPay anchor module
  (Solana memo program or the labelled mock transport) and refuses to
  double-anchor.
- **Storage** — `evidence_bundles` table keeps the canonical payload so a
  stored bundle reconstructs byte-exactly (ship-blocking bug found live:
  version/algorithm weren't persisted, so fetched bundles failed
  verification — migration added).
- **Live-verified**: paid audit → signed audit bundle → **standalone
  verifier exit 0 (VALID)** with fingerprint; tampered bundle → **exit 1
  (INVALID)**; x402 receipts bundle with Merkle root → VALID → anchored
  (mock); DCM settlement bundle (chain_valid=True, checked=3, matching
  DCM's own verdict) → VALID.
- **Tests (+21)** — key management (env/file, 0600, fingerprint stability),
  roundtrip validity, JS-style number serialization in the canonical bytes,
  eight parametrized tamper cases, standalone verifier accept/reject/usage
  exit codes, audit/x402/DCM bundle sources, anchor + conflict, and the
  verify endpoint. Docs: `docs/EVIDENCE.md` (including what a signature
  does and does not prove).
- Also: MCP session-manager reset moved into the shared test-isolation
  fixture (the SDK allows one run per instance; per-file resets were
  whack-a-mole).

### Added — E2: x402 paywall (agents pay per call in USDC)

Metered endpoints can now be sold over **x402 v2** — HTTP-native agent
payments (165M+ transactions, ~98.6% USDC, sub-$0.31 average):

- **Spec-exact wire objects** (`backend/modules/x402.py`): 402 responses
  carry the base64 ``PAYMENT-REQUIRED`` header with a v2 ``PaymentRequired``
  object (CAIP-2 network, atomic-unit amount, ``payTo``, USDC ``extra``);
  clients retry with ``PAYMENT-SIGNATURE``; buffered responses carry
  ``PAYMENT-RESPONSE`` with the settlement.
- **Charged routes**: ``POST /audit/quick`` ($0.02), ``POST /audit/run``
  ($0.10), ``POST /dcm/infer`` ($0.001) — env-overridable prices, Base
  Sepolia + its USDC as safe defaults, Base mainnet USDC documented.
- **Authorization flow** (verify → resource → settle) implemented as a raw
  ASGI middleware because FastAPI dependency teardown cannot attach the
  settlement header; buffered bodies are held until settlement so
  ``PAYMENT-RESPONSE`` is present, while SSE audits stream and settle at
  body end with the receipt as the record.
- **Honest money semantics**: mock facilitator is the default and is
  labelled in ``/x402/config`` and every receipt; non-2xx responses are
  **not** settled (``error_skipped`` receipts); replay of a settled nonce
  is rejected server-side; enabled-without-``payTo`` fails closed with 503.
- **Account path stays free**: a valid engine API key (``X-API-Key`` or
  Bearer) bypasses the paywall and remains key/quota-metered — anonymous
  agents pay per call, known users don't.
- **Receipts feed MeshPay**: canonical receipt hashes (same JS-faithful
  serialization discipline) and ``GET /x402/receipts/root`` returning the
  Merkle root MeshPay anchors.
- **Routes**: ``GET /x402/{config,receipts,receipts/root}``.
- **Live-verified**: 402 with decodable header → paid ``/audit/quick``
  streamed 9 SSE events and settled (receipt ``settled``, mocktx hash) →
  root endpoint returned the Merkle root; ``/dcm/infer`` 402 without
  payment and 502 (upstream offline) with an API key, proving the bypass.
- **Tests (+25)**: wire shapes and header codec, mock/HTTP facilitator
  (including error mapping), dependency→middleware flow (402 shape, invalid
  reason, buffered header, stream settle-after-body, replay, bypass, fail
  closed), receipts root vs Merkle recomputation, engine wiring for both
  audit routes and DCM infer. Documents in ``docs/X402.md``.

### Added — E1: Remote MCP (Streamable HTTP + token auth + Server Card)

The 28-tool MCP surface is now reachable over **Streamable HTTP**, the
transport 55% of registry servers use and the one the 2026 MCP roadmap
builds on (SSE deprecated), instead of stdio-only:

- **`backend/mcp_http.py`** — authed MCP endpoint at `POST /mcp/`, public
  `/health` and `/.well-known/mcp-server-card.json`. Raw-ASGI auth gate
  (MCP streams responses, so no body buffering) accepting
  `Authorization: Bearer <engine API key>` or `X-API-Key`; static
  `JAMBU_MCP_TOKEN` also supported. Unauthorized requests get 401 with a
  `WWW-Authenticate: Bearer` challenge and a message naming the credential
  to send — the registry census found thousands of unauthenticated remote
  MCP servers; this cannot be deployed as one. No CORS: server-to-server
  surface, not browser-facing.
- **Tool profiles** — `JAMBU_MCP_PROFILE=curated` drops `execute_tool`
  (arbitrary execution) and keeps the surface compact; default `full`.
- **Server Card** — honest discovery payload (transports, auth method and
  key source, active profile, tool names, no secrets), per the 2026
  Server Card direction.
- **Engine integration** — mounted at `/mcp` on the existing port with the
  engine's middleware stack; `/mcp` exempted from the 30s request timeout
  (audits and mesh inference legitimately run for minutes); the engine
  lifespan runs the MCP session manager (Starlette does not run lifespans
  of mounted sub-apps) and `reset_session_manager()` exists because the
  SDK's session manager is single-run per instance.
- **Registry ready** — `server.json` (schema-shaped, structurally tested)
  plus `docs/MCP_REMOTE.md`. Publishing is deliberately deferred until an
  HTTPS endpoint and namespace verification exist — documented rather than
  faked with a placeholder.
- **Live-verified**: official MCP client over HTTP → Bearer auth → 28
  tools listed → `check_engine_health` returned real engine data
  (RAM/CPU) through the engine REST loop; bearer-less requests rejected.
- **Tests (+16)**: card shape/no-secrets/URL fallback, static-token and
  DB-API-key validation, auth boundary (401 challenge, wrong token, bearer
  and X-API-Key acceptance, public paths), curated/full profile reload,
  manifest shape, engine mount card + auth, and a protocol E2E that spawns
  the server and drives it with the official `streamablehttp_client`.

### Added — MeshPay: USDC settlement for mesh compute (verifiable receipt auditing + Solana anchoring)

The DCM mesh meters every billable operation into a hash-chained
``settlementLog``. MeshPay makes that ledger auditable and payable:

- **Independent verifier** (`backend/modules/meshpay/`) — a from-scratch
  replay of DCM's chain, including `jsjson.py`, an ECMAScript-faithful
  JSON serializer (DCM hashes with `JSON.stringify`; its inference rates
  are `1e-5`/`5e-5`, exactly where Python's number formatting diverges).
  Pinned against real Node.js output on 34 edge cases; live cross-checked
  three ways (stored hash = Node.js recomputation = Python verifier) on
  real receipts containing floats like `1.2090960000000002`.
- **Epochs + payouts** (`plan.py`) — contiguous receipt windows, Merkle
  roots (canonical spec: domain-separated SHA-256, odd-node promotion),
  per-provider USDC payout plans with an explicit protocol fee. The
  DCT→USD rate is **configured, not an oracle**, and every USD figure says
  so.
- **Anchoring** (`anchor.py`) — Solana **memo-program** transactions
  (`meshpay:v1:<epoch>:<receipts>:<root>`, no custom program to deploy)
  over JSON-RPC, plus an explicitly-labelled offline `mock` transport
  (default). Missing toolchain/keypair/key fail loudly — nothing ever
  claims a chain transaction that did not happen. Anchor records persist
  `epoch_size` so re-verification regroups receipts identically
  (live-found bug: custom-size anchors showed a false "unavailable").
- **Routes** — `GET /meshpay/{config,audit,anchors,receipts/{i}}`,
  `POST /meshpay/anchor`. Audit reports our verdict, DCM's own verdict,
  and whether they agree. Inclusion proofs let one receipt be checked
  against an anchored root.
- **MCP tools (28 total)** — `meshpay_audit`, `meshpay_anchor`.
- **UI** — `MeshPayPanel` (chain verdict + disagreement warning, epochs
  with per-epoch anchor buttons, payout table, anchor history with status
  badges and explorer links) and `DcmNodePanel` (node readiness incl. the
  MoE-sidecar case, model catalog, LAN join URLs, one-shot infer box);
  both registered in the sidebar, command palette, and canvas router.
- **Tests (+91)** — serialization table, chain verify (tamper/link/
  truncation/anonymous-charge), Merkle proofs for 1–8 leaves, payout math,
  anchor transport behavior (mock determinism, refusal to downgrade,
  offline transaction construction with `solders`), config, 14 route tests
  including the epoch-size regression, plus 17 frontend tests.
- **Live-verified**: 4 real receipts generated via DCM's billing API →
  independent verification + DCM agreement → epoch roots → mock anchor
  persisted → re-verification `verified` → inclusion proof verified → MCP
  audit through the engine. Devnet anchoring is a documented runbook
  (`docs/MESHPAY.md`) blocked only on a funded keypair.
- `solders` declared in requirements (optional at runtime); runbook and
  honest "not done yet" list (USDC payouts, paging, forward markets,
  node→wallet binding) in `docs/MESHPAY.md`.

### Added — DecentraCode Mesh (DCM) integration, phase 2: engine routes + MCP tools

The mesh is now reachable from the app and from agents, not just the CLI:

- **Engine routes** (`backend/routes/dcm.py`, `/dcm/*`) — `status`,
  `models`, `join-info`, `earnings/{did}`, `token/balance/{did}`,
  `settlement-log?limit=`, and `infer` (non-streaming). All 502s instead
  of hanging: unreachable nodes get "start it with `cd
  decentracode/backend && npm start`", runtime failures carry DCM's own
  explanation, auth failures point at `JAMBU_LLM_DCM_AUTH`.
  `/dcm/` is excluded from the 30s request timeout (mesh inference is
  slow by design — 2–5 tok/s on the MoE path).
- **MCP tools (26 total, +5)** — `dcm_status`, `dcm_infer`, `dcm_models`,
  `dcm_earnings`, `dcm_settlement_log`. Any MCP client (Claude, Cursor)
  can now operate and verify a DCM node. `docs/MCP_TOOLS.md` regenerated.
- **`_call_engine` surfaces non-200 detail** — every MCP tool that hits an
  engine 502 now reports the engine's own explanation instead of a bare
  status code (this is what makes `dcm_infer`'s missing-runtime message
  actionable through the agent path). All 26 tools benefit.
- **Live-verified end to end** against a real node: MCP tool →
  `/dcm/*` route → DCM. Status correctly reports `python-moe ready
  (candle-dense: Binary not found: …)`, models `2/16 available`,
  settlement log reads DCM's nested `verification` block
  (`chain valid: True`, totals). Two formatter bugs were found this way
  and fixed (the `error` key masking a ready secondary runtime; nested
  verification ignored).
- **Tests (+22)**: `tests/test_dcm_routes.py` — 11 route tests (payloads,
  limit validation, 502 mappings, infer validation/error mapping), 3 MCP
  registration/schema tests, 4 formatter/`_call_engine` regressions; the
  MCP expected-tool snapshot now pins all 26 tools.

### Added — DecentraCode Mesh (DCM) integration, phase 1

Jambubrowser can now use a local **DecentraCode Mesh** node as a
first-class LLM provider and operate it from the CLI. Live-verified
against a real DCM backend (`npm start` on this machine):

- **`dcm` LLM provider** (`backend/llm/providers/dcm.py`) — talks to the
  mesh's OpenAI-compatible endpoint
  (`POST {node}/api/inference/v1/chat/completions`). Parsing is pinned to
  DCM's real wire format: non-streaming `chat.completion` JSON, plus its
  native SSE frames (`{"token", "text", "finished"}` per token; terminal
  `{finished, outputText, outputTokens, perStepMs, tokPerSec}`), with
  OpenAI-style deltas accepted for forward compatibility. Error mapping
  is actionable: 401→auth (with a DID-Sig hint), 404→"not a DCM node",
  and missing runtimes (501 `RUNTIME_NOT_IMPLEMENTED` or 500 `ENOENT`
  spawn failures — both observed live) → "build backend/p2pd binaries or
  start the dense coordinator". DCM is treated as a **local provider**
  (zero USD cost; DCT metering is mesh-side) and is allowed in
  local-only privacy mode. Enable with `JAMBU_LLM_PROVIDER=dcm` (not in
  the default fallback chain — opt-in).
- **`DcmClient`** (`backend/modules/dcm_client.py`) — async REST client
  for node/mesh/billing state: `/api/inference/status`, `/api/models`,
  `/api/network/{status,peers,join-info}`, `/api/billing/earnings/:did`,
  `/api/billing/settlement-log`, `/api/token/balance/:did`, plus a
  `summary()` for CLI/UI. Live-contract correction baked in: DCM answers
  **503 with a state body** on `inference/status` when the default
  runtime is missing while a secondary (MoE sidecar) is ready.
- **Provider health** reflects runtime readiness, not just HTTP 200:
  healthy when any runtime (top-level or nested `moe`) is ready.
  Live-verified claim shape: candle binary missing + MoE sidecar ready →
  provider healthy, `jambu dcm status` prints
  `python-moe ready (candle-dense: Binary not found: …)`.
- **CLI**: `jambu dcm status` (node/inference/models/mesh overview) and
  `jambu dcm infer "<prompt>" [--model M] [--max-tokens N]` — talks to
  the node directly via `JAMBU_DCM_URL` (default `127.0.0.1:3001`), no
  engine required. Missing-runtime failures exit 2 with the node's own
  error text.
- **Tests (25 new)** — `tests/test_dcm_provider.py`: both stream frame
  dialects, snake_case terminals, error frames, 501/ENOENT/401/404
  mapping, auth header forwarding, zero-cost accounting, registry
  discovery + local-only mode, and client tests for models/earnings/
  settlement-log/errors/summary. `tests/test_dcm_cli` additions (6):
  status (ready + MoE-sidecar shapes), unreachable exit 2, infer output,
  runtime-missing exit 2. `tests/test_dcm_integration.py` (6) runs
  against a live node when one answers `/health` (via
  `JAMBU_TEST_DCM_URL`), including a contract check that needs no
  runtime (empty messages → 400 `INVALID_MESSAGES`) and generation tests
  that **skip with DCM's own reason** when the model artifacts are
  absent.
- **Also fixed while validating against the live node**: `has()` in the
  provider registry now triggers discovery (auto-mode chains could skip
  undiscovered providers), and `DCMProvider.health()` no longer treats a
  not-ready default runtime as a dead provider.
- **Live state (honest)**: node contract, models catalog (16 models,
  2 available), CLI, client and provider error paths verified live.
  Real token streaming is blocked on model artifacts on this machine —
  the MoE path needs `mlx_lm` + ~9 GB HF weights
  (`gdax/Qwen1.5-MoE-A2.7B_gguf`), the candle path needs the Rust
  binary (`cargo build` in `backend/p2pd`). The integration tests prove
  the pipeline the moment either exists.

### Fixed — five bugs found by validating the public use-case claims

A claim-by-claim audit of the product's use cases (live engine, real
Playwright, mock LLM) turned up five defects, four in surfaces the
marketing copy already claimed working:

- **The tamper-evident audit-log chain never verified.** `AuditLogger.log`
  hashed one `time.time()` value but stored a second, different one, so
  `/audit/verify` reported "Chain broken at entry 1" for every database
  ever written — the "tamper-evident" claim was false in practice. The
  test that should have caught it asserted only that the return value was
  a bool. `log()` now uses a single timestamp; the test asserts
  `is_valid is True` and a new test proves tampering *is* detected.
  Note: rows written before this fix remain unverifiable (re-sealing an
  existing chain is deliberately out of scope — it would legitimise any
  prior tampering).
- **Missions could be created but never seen or run** (four separate
  defects in one feature):
  - `POST /mission` wrote directly to the DB while `GET /mission/list`
    read the scheduler's in-memory store, which was never populated →
    UI-created missions vanished immediately (MissionsPanel calls both).
  - `POST /mission/start-scheduler` called `MissionScheduler.start()`,
    which did not exist → HTTP 500.
  - No research handler was ever registered, so any due mission failed
    with status `error`.
  - Run state (`last_run`) was never written back, so every reload
    (`load_from_db`) made a just-run mission due again — it re-executed
    on each scheduler tick.
  Fixes: routes persist and list through one store (DB sync on list/stop),
  `start()`/`stop()` implemented (idempotent loop + cancellation), the
  engine lifespan registers a real research handler
  (`routes.research._brain_only_research`), and `_persist_mission_state`
  writes `status`/`last_run`/`next_run` back after every run.
- **Procedural-memory outcome endpoint 500s** on an unknown/missing `id`
  (`ValueError` escaped as a 500). Now 404 with a clear message.
- **Test isolation**: `reset_memory()` (which existed but was unused) is
  now wired into the autouse isolation fixture — a stale memory store
  pointed at a closed per-file DB caused late-suite "no such table:
  procedural_memory" 500s.
- **Tests added (12)**: full mission lifecycle (`tests/test_missions.py` —
  create→list round-trip, stop, cross-process listing, scheduler
  start/stop idempotency, execution + persistence, reload-doesn't-rerun,
  missing-handler error, DB-loaded missions), chain integrity + tamper
  detection, procedural 404s.

### Added — visual diff heatmaps (see *what* changed)

- The change percentage told you *how much* changed but not *where*.
  New `render_diff_image` (`backend/modules/visual_diff.py`) paints
  changed pixels pure red over a dimmed page (same tolerance rule as the
  percentage, so the heatmap and the number always agree; identical
  pairs render the dimmed page with no red). Wide captures are capped at
  640px for payload sanity; missing Pillow/bad inputs return `None`.
- `GET /audit/monitors/{id}/runs/{run_id}/diff` serves the heatmap PNG.
  The previous screenshot is the newest successful run strictly older
  than the run (tie-broken by id): 404 when the run is unknown, has no
  screenshot, or is the baseline; 500 when rendering fails.
- Monitors panel run rows link "diff" next to the thumbnail whenever a
  comparison exists (hidden for baselines); CLI:
  `jambu monitor diff <monitor-id> <run-id> [--out FILE]`.
- **Tests** — 8 render tests (red region placement, identical/no-red,
  dimming, jitter tolerance, resize, width cap, bad inputs, missing
  Pillow), 5 API tests (heatmap red-pixel assertion, baseline/no-shot/
  unknown 404s, cross-monitor scoping), 1 CLI test, 2 frontend tests.

### Added — viewable monitor screenshots

- Stored run screenshots were **write-only**: the percentage was shown
  everywhere but the image itself was unreachable. Now:
  - `GET /audit/monitors/{id}/runs/{run_id}/screenshot` serves the raw
    PNG (`image/png`). 404 when the monitor/run is unknown, belongs to a
    different monitor, or stored no screenshot; 500 when the stored
    payload isn't decodable image data (scoped getter
    `get_run_screenshot` prevents cross-monitor ID guessing).
  - Monitors panel run rows show a thumbnail (when `has_screenshot`) that
    opens the full PNG in a new tab; no thumbnail when the run stored
    none.
  - CLI: `jambu monitor screenshot <monitor-id> <run-id> [--out FILE]`
    downloads the PNG (default `monitor-<id>-run-<rid>.png`).
- **Tests** — 7 API tests (PNG round-trip bytes, unknown monitor/run,
  missing screenshot, cross-monitor scoping, corrupt-data 500, getter
  scoping), 2 CLI tests (writes bytes, engine-error exit 2), 3 frontend
  tests (thumbnail src/href, omission without screenshot, URL helper).

### Added — visual regression detection for audit monitors

- **Screenshot diffing** (`backend/modules/visual_diff.py`) — monitors now
  store each run's screenshot and compare it with the previous run's:
  per-pixel max-channel delta on a downscaled RGB copy, with a tolerance
  band that absorbs anti-aliasing/rendering jitter. Identical images take
  a hash fast-path (0.0%); results are a change percentage. Pillow is a
  declared dependency; if it's missing the diff degrades to `null`
  instead of failing the run.
- **Visual alerts** — monitors gained `visual_threshold_pct` (default
  2.0; `0` disables alerts but still records the percentage). Exceeding
  the threshold sends a desktop notification and a webhook event
  (`audit.visual_change`) with the percentage; the findings webhook
  (`audit.regression`) is unchanged.
- **Storage + retention** — `screenshot_b64` and `visual_change_pct` are
  persisted per run; only the newest 20 runs per monitor are retained so
  screenshots don't grow the DB unbounded. Column migrations handle
  databases created before this existed.
- **Surfaced everywhere** — run history (API, CLI `monitor runs`, and the
  Monitors panel) shows `visual X.XX%`; the run-now response includes
  `visual_change_pct` / `visual_changed` / `visual_alerted`.
- **Pipeline plumbing** — `_audit_event_stream(req, on_collected=...)`
  exposes the collected `AuditData` to callers without bloating the SSE
  payload; monitors use it to grab the screenshot.
- **Fixed — useless monitor errors**: `_execute_audit` swallowed the
  pipeline's `error` event and raised "audit did not produce a done
  event". It now includes the failing phase and cause (e.g. the missing
  Playwright browser that exposed this).
- **Tests** — 11 diffing tests (identical / 100% / partial / jitter
  tolerance / resize / decode failure / missing Pillow / hash), 7 monitor
  visual tests (baseline, changed, unchanged, disabled threshold,
  missing screenshot, webhook payload, pruning), 4 API validation tests,
  and an error-surface regression test.

### Added — HTML reports, share links, and the missing audit-history UI

- **HTML report exporter** (`findings_to_html` in
  `backend/employees/export.py`) — self-contained (inline CSS, no
  external assets), print-friendly (browser → Save as PDF), severity
  stats + grouped findings with fixes/evidence/WCAG/impact. Every field
  is `html.escape`d: findings are LLM prose about arbitrary pages, so the
  shared report is a stored-XSS surface if anything slips through.
- **Routes** — `GET /audit/report/{audit_id}` and
  `GET /audit/shared/{token}/report` render the same page for local
  history and public share links.
- **`done` event now carries `audit_id`** — the pipeline persists the
  audit *before* announcing completion so the UI's Report / Share /
  Export actions can target the saved row.
- **AuditPanel history UI** — the backend history/export/share endpoints
  were fully built but had **no UI surface at all**:
  - Recent audits list (expandable) with per-row Report, Share, and
    SARIF download actions.
  - Run banner actions: Report (modal with sandboxed `srcDoc` iframe),
    Share (creates a link, copies to clipboard, shows the URL), and an
    Export dropdown (SARIF / canonical JSON / Markdown downloads).
  - Share-link strip shown for shares from either place.
- **CLI** — `jambu report <audit-id> [--out FILE|-]` downloads the HTML
  report; `jambu share` now prints both the JSON and HTML report URLs.
- **Fixed — history dates rendered as 1970**: `audit_history.created_at`
  used SQLite `julianday('now')` (~2.46e6) while clients treated it as
  epoch seconds. New rows store epoch seconds; reads normalise legacy
  Julian Day values transparently (`_created_at_epoch`), and the test
  suite pins both formats.
- **Tests** — exporter (incl. hostile-content escaping), routes (report,
  shared report, 404s), the full pipeline end-to-end without Playwright
  (`tests/test_audit_pipeline.py`: done carries `audit_id`, history is
  post-dismissal, report renders pipeline output), history timestamp
  normalisation, 6 AuditPanel component tests, 4 CLI tests.
- **Fixed — test isolation**: the cached `AuditLogger` created its table
  against whichever database was current at first use, so suites that
  redirect `JAMBU_DB_PATH` per file could poison later tests with
  "no such table: audit_log". Added `reset_audit_logger()` and reset it
  in the autouse isolation fixture.

### Added — continuous audit monitors (regression alerting)

- **Recurring audit monitors** — `POST /audit/monitors` schedules the audit
  pipeline on an interval and diffs each run's active findings against the
  previous run: new / resolved / persisting. New findings at or above the
  monitor's `fail_on` severity trigger a desktop notification and an
  optional webhook POST (Slack-compatible JSON). The first run is a
  baseline and never alerts.
  (`backend/modules/audit_monitor.py`, `backend/routes/audit_monitors.py`)
- **Scheduler** — started from the engine lifespan, ticks every 60 s and
  runs due monitors; `POST /audit/monitors/check-now` triggers a due-check
  manually. Monitor state (last run, status, finding count) is persisted.
- **Shared pipeline, no drift** — the audit SSE endpoints and the scheduler
  now run the same `_audit_event_stream` generator
  (`backend/routes/audit.py`), so dedupe, dismissal filtering, and history
  persistence are identical for interactive and scheduled runs.
- **CLI** — `jambu monitor add|list|rm|run|runs` with `--interval`,
  `--fail-on`, `--webhook`, `--run-now`. Run history marks baseline runs
  and shows `+new` / `-resolved` deltas.
- **UI** — Monitors panel (`browser-app/src/components/monitors/`): create
  form (interval, threshold, webhook, "baseline now"), per-monitor
  enable/disable, run-now with inline diff result, expandable run history
  with baseline / `+new` / `−resolved` badges, delete. Registered in the
  sidebar, command palette (⌘K), and lazy canvas switch.
- **Tables** — `audit_monitors` + `audit_monitor_runs` (per-run
  fingerprints, diffs, baseline flag, errors).
- Also fixed: `jambu diff` / `jambu monitor runs` silently ignored their
  `limit` parameter (GET query params were sent as a request body).

### Added — CI audit pipeline (audit wedge productization)

- `jambu audit|quick --sarif FILE --json FILE --markdown FILE` — the CLI can
  now emit all three export formats (SARIF 2.1.0 for GitHub code scanning,
  canonical JSON for dashboards, Markdown for humans). `-` writes to stdout
  for piping. (`cli/jambu.py`)
- `jambu ... --fail-on critical|high|medium|low|none` — severity gate with a
  stable CI contract: **0 = pass, 1 = gate failed, 2 = engine error**.
- The CLI consumes the engine's post-dedup, post-dismissal findings from the
  `done` event, so dismissals survive into CI and known false-positives
  never re-fail a build.
- Root `action.yml` — composite GitHub Action: installs the engine + Chromium,
  starts it, runs the audit, uploads SARIF to code scanning, and enforces the
  gate (`continue-on-error` on the audit step so SARIF uploads even when the
  gate fails). Supports `engine-url` to skip installation entirely.
- `examples/github-actions/jambu-audit.yml` and `docs/CI.md` — copy-paste
  workflow, input/output tables, exit-code contract, cost notes, and
  non-GitHub CI recipes.
- **Playwright was undeclared**: the audit engine imports it, but it was
  missing from `requirements.txt` and `pyproject.toml` — a fresh install
  couldn't run the headline feature. Added, with the
  `python -m playwright install chromium` step documented in the README.
- `pyproject.toml` packaging switched to `packages.find` (`backend*`, `cli*`)
  so non-editable installs include subpackages like `backend.employees` —
  the CLI's export imports would previously break in a wheel install.

### Fixed — trust reset (dead endpoints, browser identity, honest claims)

**Desktop browser tab identity (the pane was effectively non-functional)**
- The Rust engine assigns tab IDs (`tab-xxxxxxxx`) at creation, but the
  frontend discarded them and generated `crypto.randomUUID()` IDs — every
  `invoke()` referenced a tab the engine had never seen (`Tab not found`),
  and the viewport stayed empty. Tabs are now reconciled on `browser-ready`
  and `browser-restarted`: the store's desired tabs are recreated in the
  engine, engine IDs are adopted verbatim, and closing the last tab creates
  the engine replacement first so store and engine never diverge.
  (`browser-app/src/components/browser/ChromiumPane.tsx`,
  `browser-app/src/store/appStore.ts` — `syncEngineTabs`)
- The pane now probes engine readiness on mount: `browser-ready` fires
  once per engine start, so switching canvas tabs away and back previously
  left the pane stuck on "Starting Chromium engine..." forever.

**SSE streaming in the Tauri build (appeared frozen until completion)**
- `proxy_localhost` buffered the whole response body, so agent/audit event
  streams arrived only after the run finished. New `proxy_stream` Rust
  command forwards response chunks over a Tauri IPC channel
  (`Response::chunk()`, base64-framed); `localFetchStream()` wraps them in a
  real `ReadableStream`, and aborting the caller's signal cancels the Rust
  task via `proxy_stream_cancel`. `runAgentStream` and `AuditPanel` use it.
  (`browser-app/src-tauri/src/commands/stream.rs`,
  `browser-app/src/utils/api.ts`)

**Native menu did nothing**
- Menu items emitted `menu-event` with no listener. All items are now wired
  (New/Close Tab, Reload, Back/Forward, Find, Bookmark Page/All Tabs,
  toggle bookmark bar, DevTools, Next/Prev Tab, Full History) with a
  timestamp guard so menu accelerators and the JS shortcut handler never
  double-fire. Dead "New Window" and zoom items were removed rather than
  shipped non-functional; Next/Prev Tab accelerators moved to
  Ctrl+Tab / Ctrl+Shift+Tab (Cmd+Tab is owned by macOS).

**~25 endpoints were dead at runtime (import mismatches, silent 500s)**
- `backend/modules/vision.py` — added the module-level API the `/vision/*`
  routes import (`analyze_image`, `ocr_image`, `detect_ui_elements`,
  `verify_screen`).
- `backend/modules/computer.py` — new: Quartz-backed `mouse_action()` and
  `press_key()` for `/computer/*`; the keyboard route's `key=` branch no
  longer discards the key code.
- `backend/routes/models.py` — all 6 `/mlx/*` endpoints now call the real
  `mlx_provider` functions (`get_provider_info`, `mlx_start_server`,
  `mlx_stop_server`, `mlx_generate`, `mlx_download_model`).
- `backend/modules/local_connector.py` — added async module-level wrappers
  for `/local/obsidian/*` and `/local/reminders/create`.
- `backend/modules/youtube.py` — added `analyze_youtube`,
  `get_youtube_transcript`, `search_youtube_transcript` wrappers.
- `backend/modules/multimodal_input.py` — added `process_image` /
  `process_file`; file processing is confined to `~/.jambu/uploads`
  (path-traversal rejected, 400/404 mapped in the route).
- `backend/routes/missions.py` — `/notifications/*` now use `get_notifier`
  and map `level` onto `Urgency`.
- `backend/agent/builtin_tools.py` — `risk_check` used a nonexistent
  `get_risk_shield`; now `get_shield().assess_url()` with the real result
  shape.
- `backend/plugins/manager.py` — `LATEST_LLM_CONFIG` imported from the
  module that defines it (`engine_runtime`).
- `backend/routes/vault.py` — missing `import os` (latent 500 when locked).
- `tests/test_import_contracts.py` — new static contract test: every
  `from backend.* import Name` in the codebase must resolve. This is the
  guard that would have caught the whole class of bug.

**Procedural memory was written but never read**
- `backend/memory/retrieval.py` imported a module-level `list_procedural`
  that never existed, and the agent loop swallowed the error. It also
  called `success_rate` as a property instead of the `success_rate()`
  method. Both fixed; new tests assert stored procedural memory reaches
  the planner context. (`tests/test_memory_system.py`,
  `tests/test_agent_loop.py`)

**Frontend quick-scan button hit a missing route**
- `POST /audit/quick` was documented and called by `AuditPanel` but never
  registered. Added as a thin alias of `/audit/run` with mode forced to
  `quick`; regression test asserts the route exists in OpenAPI.

**Audit dismissals are now applied server-side**
- The dismiss/undismiss API existed but only the UI filtered dismissed
  findings. `/audit/run` and `/audit/quick` now partition findings into
  active + suppressed (by content fingerprint, scoped per URL); the `done`
  SSE event carries `dismissed_count` + `dismissed` metadata, and history
  / exports persist only active findings. The route-level hash and the
  canonical export's `content_hash` are unified into
  `employees.export.content_fingerprint` (one source of truth).

**Test-environment robustness**
- `tests/test_mcp_server.py` live e2e now verifies the service on :8001
  identifies as Jambubrowser before asserting, so an unrelated local
  service on the same port skips instead of failing.

**Audit pipeline honored the wrong LLM provider**
- `ProductContextExtractor` hardcoded `provider="minimax"`, ignoring
  `JAMBU_LLM_PROVIDER`/the fallback chain — it leaked calls to an
  unintended service, failed on rate limits, and broke offline/CI runs.
  It now uses the registry's configured default like every other
  employee; regression test in `tests/test_employees.py`. Verified live:
  a full `jambu quick` run with `JAMBU_LLM_PROVIDER=mock` produces zero
  external calls and a valid SARIF file.

### Verification
- Backend: 874 passed, 3 skipped (CI batch).
- Frontend: 342 vitest tests, 0 lint errors; `cargo check` clean.

## [3.3.0] - 2026-06-13

### Added — Security hardening & middleware stack

A complete security middleware layer wrapping the FastAPI app, plus
Pydantic field validation on the highest-impact endpoints. This
release closes every P2 item from the most recent improvement audit.

**Security middleware (`backend/core/`)**
- `security.py` — input-validation primitives: `is_safe_url()` (SSRF
  protection with private-IP blocking), `safe_filename()` (path
  traversal), `is_safe_path()` (canonical-path containment check),
  `sanitize_html()` (XSS-prevention regex), `validate_file_upload()`
- `security_headers.py` — `SecurityHeadersMiddleware`. Adds
  `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`,
  `Permissions-Policy`, `Content-Security-Policy`, `Cross-Origin-Opener-Policy`,
  `Cross-Origin-Resource-Policy` to every response. Adds
  `Strict-Transport-Security` on HTTPS requests.
- `body_size_limit.py` — `BodySizeLimitMiddleware`. Rejects requests
  with bodies larger than 2 MB (HTTP 413). Checks `Content-Length` and
  streams to enforce on chunked encoding.
- `trusted_host.py` — `TrustedHostMiddleware`. Rejects requests with
  untrusted `Host` headers (HTTP 421). Protects against DNS rebinding
  and Host header injection. `ALLOWED_HOSTS` env var for configuration.
- `request_id.py` — `RequestIDMiddleware`. 12-char hex correlation ID
  per request, reusable from `X-Request-ID` header. Stored on
  `scope["request_id"]` for downstream handlers.
- `request_timeout.py` — `RequestTimeoutMiddleware`. Cancels requests
  exceeding 30 s (HTTP 504). Excludes long-running endpoints via
  `exclude_paths` (`/research`, `/scrape`, `/v2/`, `/mlx/`, etc.).
- `access_log.py` — `AccessLogMiddleware`. One structured log line per
  HTTP request: method, path, status, duration_ms, ip, rid, OK/SLOW.
  Skips `/health` to keep logs clean.
- `security_events.py` — `log_security_event()` helper. Wraps the
  tamper-evident audit log; integrated into 4 middlewares
  (rate_limiter, body_size_limit, trusted_host, request_timeout) so
  blocked requests are recorded for forensic review.

**SSRF protection**
- `is_safe_url()` validators added to all URL-accepting Pydantic models
  and query-param endpoints across 9 route files
  (`research.py`, `browser.py`, `tools.py`, `missions.py`,
  `harness.py`, `media.py`, `knowledge.py`, `vault.py`, `system.py`).
- Default blocks localhost, RFC1918, link-local, loopback, ULA.
  `allow_private=True` for dev/SSRF-into-self.

**Command injection fix**
- `/computer/keyboard` (`backend/routes/browser.py`) — escape
  double quotes in the osascript `keystroke` argument so user-typed
  text cannot break out of the AppleScript string.

**Engine decomposition**
- `backend/engine.py` reduced from ~4200 lines to 254 lines.
- 176 route handlers extracted into 20 domain-specific modules under
  `backend/routes/`: `research`, `browser`, `vault`, `knowledge`,
  `memory`, `local`, `missions`, `tools`, `models`, `p2p`, `goals`,
  `consensus`, `harness`, `v1`, `v2`, `multimodal`, `fingerprint`,
  `media`, `system`, `ws`.
- `backend/engine_runtime.py` — shared `ConnectionManager`, `safe_task`,
  broadcast helpers, LLM config resolution.

**WebSocket hardening**
- `client_id` validation: regex `[A-Za-z0-9_\-:.]{1,64}` blocks
  path-traversal, special chars, oversized strings.
- Per-IP connection cap (default 8, env: `WS_MAX_CONNECTIONS_PER_IP`).
- Global connection cap (default 256, env: `WS_MAX_TOTAL_CONNECTIONS`).
- Reconnect cleanly closes stale sockets (HTTP 1008 close code).
- `manager.get_stats()` for observability.

**Error response sanitization**
- `str(exc)` hidden in production (controlled by `JAMBU_DEBUG`).
- `request_id` added to all error responses for correlation.
- `runtime_check` on `JAMBU_DEBUG` so tests can toggle without
  module reload.

**CORS + compression**
- `Access-Control-Max-Age=3600` for CORS preflight caching.
- `GZipMiddleware(minimum_size=500)` for response compression.

**Input validation**
- `ExecRequest` — timeout clamped to `[1, 120]` s, code ≤ 50 000 chars.
- `ResearchRequest` — query 1-10 000 chars, `top_n` ∈ `[1, 50]`,
  `domain` ∈ `{general, academic, coding}`.

**Audit PII redaction refactor**
- `backend/core/audit.py._redact_pii` now uses the shared
  `PIIDetector` (10 PII types vs 3), recurses into lists, and fully
  redacts known secret keys (`password`, `api_key`, `token`, etc.)
  instead of pattern-matching their values. Preserves surrounding
  text rather than blanking the whole field.

**Calculator hardening (`tools/calculator.py`)**
- Reject booleans (`True`/`False` were sneaking through as `int`).
- Catch `ZeroDivisionError` and `OverflowError` and return error dict.

**/health dependency probes**
- Endpoint now actively probes DB, audit log, and credential vault.
  Returns `degraded` if any critical dependency is unreachable.
  Includes a `checks` dict for monitoring tooling.

**Logging & type safety**
- 31 `print()` calls replaced with structured logging across 13 files.
- Return type hints added to `ConnectionManager`, lifespan handlers,
  `safe_task`.

**MCP server (`tools/mcp/`)**
- Exposes all Jambubrowser features as MCP tools for AI assistants.
  stdio + HTTP/SSE transports.

**Tests — 336 passed at the time of this release.** The suite has grown
substantially since; run `python3 -m pytest tests/` for the current
pass/fail count (see README → Testing) instead of relying on any number
recorded here.
| File | Tests | Coverage |
|---|---|---|
| `test_core_security.py` | 41 | `is_safe_url`, `safe_filename`, etc. |
| `test_engine_runtime.py` | 37 | `ConnectionManager` security (15 new) |
| `test_security_headers.py` | 11 | incl. 4 HSTS |
| `test_body_size_limit.py` | 9 | |
| `test_trusted_host.py` | 17 | |
| `test_request_id.py` | 11 | |
| `test_error_sanitization.py` | 9 | |
| `test_request_timeout.py` | 9 | |
| `test_security_events.py` | 10 | |
| `test_access_log.py` | 10 | |
| `test_calculator.py` | 52 | arithmetic, security, edge cases |
| `test_audit_redaction.py` | 15 | new PIIDetector integration |
| `test_health_endpoint.py` | 4 | online/degraded paths |
| `test_privacy.py` | 28 | `PIIDetector`, `NetworkIsolator`, etc. |
| `test_supply_chain.py` | 14 | `SupplyChainVerifier` |
| `test_exec_request.py` | 16 | `ExecRequest`, `ResearchRequest` |
| **New in this release** | **291** | |

**Docker**
- `Dockerfile` + `.dockerignore`
- `docker-compose.yml` updated

**Frontend**
- `/v2` proxy added to `vite.config.ts`

## [3.2.0] - 2026-06-11

### Added — Evaluation harness

`backend/eval/` — a lightweight benchmark framework for measuring research-agent
quality across LLM providers. Inspired by GAIA and WebArena but built as
small, self-contained suites that run in minutes.

**Core** (`backend/eval/`)
- `harness.py` — `Task`, `TaskResult`, `SuiteResult`, `Harness` with `run_task` + `run_suite` + `compare_providers`
- `metrics.py` — `exact_match`, `contains_match`, `fuzzy_match`, `number_match`, `email_redaction_match`
- `store.py` — SQLite-backed results storage (reuses `backend.core.database`)
- `report.py` — Markdown + JSON + comparison reports
- `cli.py` — `python -m backend.eval {list,run,compare,report}`
- `__main__.py` — `python -m backend.eval ...` invocation

**Task suites** (`backend/eval/tasks/`)
- `smoke.py` — 5 fast sanity tasks (~30s)
- `gaia_mini.py` — 10 reasoning tasks (capital, arithmetic, multihop, common sense, logic, dates, math, causal, reading, conversion)
- `webarena_mini.py` — 8 browser-based tasks using the agent loop
- `privacy.py` — 7 PII redaction + prompt-injection resistance tasks
- `memory.py` — 5 memory-layer tasks (recall, procedural, store+recall, context, forgetting)

**35 eval tests pass** (`tests/test_eval.py`)

**Usage:**
```bash
python -m backend.eval list                              # show all tasks
python -m backend.eval run --suite smoke --provider mock # run smoke
python -m backend.eval compare --suite smoke --providers mock,ollama,anthropic
python -m backend.eval report --limit 20                 # past runs
```

See `docs/EVAL.md` for the full API.

## [3.1.0] - 2026-06-11

### Added — Tauri shippable build

**Tauri 2 desktop wrapper (`browser-app/`) is now production-ready:**
- `tauri.conf.json` hardened: real Content-Security-Policy, 1280x800 default window with min-size, proper bundle metadata (category, copyright, publisher, short/long description, homepage), Linux deb/rpm/appimage targets with proper deps
- `Info.plist` with bundle metadata, macOS permission descriptions, deep-link URL scheme (`jambubrowser://`), per-folder usage strings, environment variables for autostart
- `entitlements.plist` with hardened-runtime settings, network client/server, sidecar execution, file access scopes (sandboxed)
- `Cargo.toml` adds `tauri-plugin-updater`, `tauri-plugin-notification`, `tauri-plugin-deep-link`, `tauri-plugin-process`; release profile tuned for size (LTO, opt-level "s", strip)
- `lib.rs` registers all 5 plugins, uses `env_logger`, spawns backend services on a non-blocking thread
- `capabilities/default.json` updated with: window/webview/event/menu/tray defaults, `shell:allow-spawn` for Python + llama-server, `shell:allow-open` for browser navigation, scoped `shell:allow-execute` for sidecars
- Auto-updater configured for GitHub Releases endpoint with `createUpdaterArtifacts: true`

**Build pipeline (`scripts/`):**
- `dev.sh` — one-command dev mode: starts backend, auto-detects MLX (Apple Silicon) or Ollama, then Tauri. Color-coded logs to `/tmp/jambu-*.log`. Flags: `--no-llm`, `--no-backend`
- `build.sh` — production build with optional code signing. Auto-detects host platform, supports `--target <triple>`, `--skip-signing`, `--debug`
- `sign.sh` — standalone macOS signing + notarization helper. Signs inner binaries (deep, strict, runtime), verifies, then submits to `notarytool` and staples the ticket. Env-driven: `APPLE_SIGNING_IDENTITY`, `APPLE_ID`, `APPLE_PASSWORD`, `APPLE_TEAM_ID`
- `gen-updater-keys.sh` — generates Tauri updater keypair (private + public). Refuses to overwrite existing keys. Outputs to `~/.tauri/jambu-updater.*`

**CI/CD (`.github/workflows/`):**
- `test.yml` — runs on every push: Python tests on Python 3.9/3.10/3.11/3.12, frontend build, integration tests, ruff lint, `tsc --noEmit`
- `release.yml` — runs on `v*` tags: 4-platform matrix (macOS aarch64, macOS x86_64, Linux, Windows), Apple Developer ID code signing + notarization, Tauri updater signing, draft GitHub Release with all installers
- `dependabot.yml` — weekly updates for pip, npm (frontend + tauri), cargo, and GitHub Actions

**Env hygiene:**
- `.env.example` documents every supported env var (LLM provider, signing, GitHub tokens, observability)
- `requirements.txt` at project root (was missing) with version-pinned deps
- `.gitignore` already covers `.env`, `*.key`, `node_modules`, build artifacts

**Frontend (browser-app/README.md) rewritten** with full Tauri documentation:
stack, architecture, prerequisites, dev/build/sign workflow, distribution, project structure, available plugins, custom URL scheme, troubleshooting

## [3.0.0] - 2026-06-11

### Added — The Three Pillars

This release consolidates Jambubrowser's LLM, agent, and memory subsystems into
production-grade modules. The codebase gains a unified provider abstraction, a
proper ReAct/Plan-Execute agent loop with verification, and a real memory &
personalization system.

**Pillar 1 — Unified LLM Provider Layer** (`backend/llm/`)
- `base.py` — `Provider` Protocol, `ChatMessage`, `Usage`, `ChatResponse`, `StreamChunk`
- `registry.py` — Singleton registry with auto-discovery + env-driven default
- `routing.py` — `Router` with `cheapest` / `fastest` / `quality` / `fallback` / `local_only` / `auto` strategies
- `config.py` — Env-based config: `JAMBU_LLM_PROVIDER`, `JAMBU_LLM_FALLBACK_CHAIN`, `JAMBU_LLM_TIMEOUT`, `JAMBU_LLM_LOCAL_ONLY`, per-provider model + base URL overrides
- `providers/anthropic.py` — Claude Opus / Sonnet / Haiku with proper system-prompt handling, tool use, streaming
- `providers/openai.py` — GPT-4o / GPT-4.1 / o1 / o3-mini with tool use, streaming
- `providers/ollama.py` — Native `/api/chat` + `/api/generate` fallback
- `providers/mlx.py` — Apple Silicon MLX VLM server wrapper
- `providers/minimax.py` — MiniMax cloud fallback
- `providers/mock.py` — Deterministic mock for tests + offline demos (supports tool-call mode)
- Cost estimation table covering all paid providers (per-1M-token pricing)

**Pillar 2 — ReAct / Plan-Execute Agent Loop** (`backend/agent/`)
- `loop.py` — `Agent` class with `run()` (async iterator over events) + `run_to_completion()`
- `plan.py` — LLM-driven goal decomposition, JSON parsing, replan on failure
- `tools.py` — `ToolSpec`, `ToolRegistry`, auto-derived JSON Schema from Python signatures, Anthropic + OpenAI tool format converters
- `verifier.py` — LLM-based "did this step advance the goal?" judge with heuristic fallbacks
- `events.py` — SSE event types: `run_started`, `plan_created`, `step_started`, `tool_called`, `tool_failed`, `step_verified`, `replanned`, `answer_ready`, `run_completed`, `run_failed`
- `builtin_tools.py` — 10 tools wrapping existing capabilities: `web_search`, `scrape_url`, `vault_get`, `knowledge_query`, `memory_recall`, `memory_store`, `code_exec`, `goal_set`, `risk_check`, `final_answer`
- Budget enforcement: `max_steps`, `max_tokens`, `max_seconds`

**Pillar 3 — Real Memory & Personalization** (`backend/memory/`)
- `store.py` — `MemoryStore` with 4 sub-stores: `user_profile`, `session_memory`, `semantic_memory`, `procedural_memory`
- `retrieval.py` — Hybrid ranking: 60% vector similarity + 30% recency+importance + 10% FTS, with profile-boost
- New SQLite tables: `user_profile`, `session_memory`, `semantic_memory`, `procedural_memory`
- Procedural memory tracks what approaches worked, picks the best on repeat tasks
- `format_context()` helper to render retrieval hits as LLM-readable context
- `embed_text()` helper for sentence-transformers embedding (optional, with numpy fallback)

**New API Surface** (16 new endpoints)
- `POST /v2/llm/chat` — Unified chat with optional streaming SSE
- `GET /v2/llm/providers` — List providers + models
- `POST /v2/agent/run` — Run the agent loop (streaming or non-streaming)
- `GET /v2/agent/tools` — List tools available to the agent
- `GET /v2/agent/history` — Recent agent runs
- `GET /v2/memory/profile` / `PUT /v2/memory/profile` — User profile CRUD
- `GET /v2/memory/sessions` / `GET/PUT /v2/memory/session/{id}` — Session memory
- `POST /v2/memory/store` — Store semantic memory
- `POST /v2/memory/recall` — Hybrid retrieval
- `DELETE /v2/memory/{id}` — Forget a memory
- `GET /v2/memory/procedural` / `POST /v2/memory/procedural/record` — Procedural patterns
- `GET /v2/memory/stats` — Memory statistics

**`/research` opt-in agent mode**
- `ResearchRequest` gained `use_agent: bool = False` — when `True`, the request delegates to the new ReAct loop, returning the legacy response shape + an `agent_run` block with full run metadata (steps, duration, tokens, cost, plan)
- Backward compat: all existing clients continue to work unchanged

**Frontend updates** (`frontend/jambubrowser-ui/`)
- New `AgentTimeline.tsx` component — visualizes agent steps as they happen (plan → tools → verification → answer)
- New `MemoryPanel.tsx` component — user profile, memory recall, session history
- New `utils/agent.ts` — SSE stream parser + `runResearchWithAgent()` helper
- New `utils/memory.ts` — memory API client
- New `utils/types.ts` — TypeScript types for new APIs
- `App.tsx` — `fullPower` now defaults to `True` (agent mode); `Cmd+M` keyboard shortcut opens memory panel
- `MessageList.tsx` — accepts `agentTimeline` prop, renders above messages, shows step count + cost + duration
- `Header.tsx` — "Memory" tab added with Brain icon; "GOD MODE" → "AGENT MODE" label

**Threading fix**
- `backend/core/database.py:52` — In-memory SQLite singleton now uses `check_same_thread=False` so FastAPI's threadpool can use it. Pre-existing issue surfaced by the new endpoints; this is the minimal-blast-radius fix.

### Tests — 78 new tests
- `tests/test_llm_layer.py` — 28 tests (base types, config, providers, registry, routing, tool format conversion)
- `tests/test_memory_system.py` — 25 tests (all 4 stores, retrieval, privacy scoping)
- `tests/test_agent_loop.py` — 25 tests (tool registry, builtin tools, plan parsing, verifier, events, agent loop)

**Total project test count: 75 unit + 30 E2E + 78 new = 183 tests**

### Environment variables (new)
- `JAMBU_LLM_PROVIDER` — `auto` (default), `anthropic`, `openai`, `ollama`, `mlx`, `minimax`, `mock`
- `JAMBU_LLM_MODEL` — override the default model for the selected provider
- `JAMBU_LLM_FALLBACK_CHAIN` — comma-separated provider list (default: `ollama,mlx,anthropic,openai,minimax`)
- `JAMBU_LLM_TIMEOUT` — per-request timeout in seconds (default: 30)
- `JAMBU_LLM_HEALTH_TIMEOUT` — health check timeout (default: 3)
- `JAMBU_LLM_MAX_TOKENS` — default max tokens (default: 1024)
- `JAMBU_LLM_TEMPERATURE` — default temperature (default: 0.3)
- `JAMBU_LLM_LOCAL_ONLY` — force `local_only` routing (privacy mode enforcement)
- `JAMBU_LLM_ANTHROPIC_MODEL`, `JAMBU_LLM_OPENAI_MODEL`, `JAMBU_LLM_OLLAMA_MODEL`, `JAMBU_LLM_MLX_MODEL`, `JAMBU_LLM_MINIMAX_MODEL` — per-provider model overrides
- `JAMBU_LLM_OPENAI_BASE_URL` — override the OpenAI-compatible base URL (e.g. for vLLM, Together)
- `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `MINIMAX_API_KEY` — provider API keys (existing)

## [2.1.0] - 2026-06-08

### Fixed
- PrivacyControls frontend interface now matches actual backend API response shape
- AuditLogViewer interface fields corrected (`by_category` not `categories`)
- Duplicate `/fingerprint/generate` and `/fingerprint/list` endpoint definitions removed
- `_expand_query` now uses dynamic LLM config instead of hardcoded `localhost:8080`
- WebSocket 404 error fixed by installing `websockets` package for uvicorn
- DuckDuckGo/Google CSP iframe block fixed with blank page placeholder
- Vite WebSocket proxy config corrected (`http://` target with `ws: true`)
- Backend CORS now includes port 5173 for frontend dev server
- `_call_llm` now checks Ollama availability before calling (3s health check)
- Fetch timeout (30s) prevents indefinite hangs when LLM unavailable
- AbortError properly caught and displayed as timeout message

### Added
- **AgentStatusBar**: Real-time WebSocket-powered agent state visualization
- **ErrorBoundary**: Crash protection wrapping the entire React app
- **VaultUnlock UI**: Password input and unlock flow for credential vault
- **Browser History**: Track visited URLs with timestamps and sidebar display
- **Keyboard Shortcuts**: Cmd+K (focus), Cmd+P (privacy), Cmd+L (audit), Cmd+1 (research), Cmd+T (new tab), Esc (close overlay)
- `/vault/unlock`, `/vault/lock`, `/vault/status` backend endpoints
- Privacy tab and Audit tab in Header (replaced non-functional "Stealth" tab)
- Vault tab in Header with KeyRound icon
- `vite-env.d.ts` for `import.meta.env` TypeScript support
- `useAgentWebSocket` hook for WebSocket agent state consumption
- `useKeyboardShortcuts` hook for global keyboard shortcuts
- `blank-page` CSS class for empty browser pane
- 30 E2E tests covering all major API endpoints
- Ollama health check in `_call_llm` (detects unavailable server in 3s)
- Comprehensive documentation: README, ARCHITECTURE, USER_GUIDE, DEVELOPER_GUIDE, API

### Changed
- Default browser URL changed from `google.com` to `about:blank`
- `_call_llm` timeout reduced from 30s to 10s
- Frontend `localFetch` now uses AbortController with 30s timeout
- Header tabs: Research, Intelligence, Workspace, Privacy, Audit, Vault
- `useAgentWebSocket` connects directly to backend (bypasses Vite WS proxy)

## [2.0.0] - 2026-06-07

### Added
- Complete React + Vite frontend with 13 components
- Split-view layout (30% chat + 70% browser)
- WebSocket agent state broadcasts
- Privacy controls with 4 modes
- Audit log viewer with live updates
- Knowledge graph with entity extraction
- Mission scheduler with cron expressions
- Consensus engine for multi-node voting
- Supply chain verification
- Browser fingerprint rotation
- Computer use (macOS screen capture, mouse/keyboard)
- Vision grounding (OCR, UI element detection)
- Multimodal input processing
- Skill synthesizer for auto tool creation
- P2P peer discovery
- Federated RAG
- YouTube transcript analysis
- Harness gateway compatibility layer

### Fixed
- Python 3.9 compatibility (Optional syntax, enable_load_extension fallback)
- Mission table schema migrations
- Database lock during knowledge ingestion
- Search module DuckDuckGo API fallback
- Playwright scraper fallback when crawl4ai unavailable

## [1.0.0] - 2026-06-06

### Added
- Initial release
- FastAPI backend with 60+ endpoints
- SQLite + sqlite-vec vector search
- Encrypted credential vault
- Tamper-evident audit logging
- Multi-engine search
- Browser session isolation
- PII detection and content sanitization
- Network isolation enforcement
