# Remote MCP — Streamable HTTP, MCP 2026-07-28 and OAuth 2.1 binding

`backend/mcp_server.py` is the stdio server for local installs (Claude
Desktop, Cursor). `backend/mcp_http.py` exposes the same registry over
**Streamable HTTP** with token/OAuth auth, plus cacheable MCP resources, the
official Tasks extension and the **2026-07-28 protocol revision**. The default
`JAMBU_MCP_PROFILE=core` serves the 12-tool agent surface; a process started
with `JAMBU_MCP_PROFILE=full` exposes all **60 tools**.

Two protocol eras are served on the same endpoint:

- **2026-07-28 (current, stateless):** no `initialize` handshake, no
  `Mcp-Session-Id`, mandatory `server/discover`, per-request `_meta`, required
  mirror headers, `resultType`, MRTR, cacheable lists, `subscriptions/listen`.
  Implemented without upgrading the pinned `mcp` SDK (1.30.x implements
  2025-11-25) by `backend/mcp_protocol.py` layered in front of FastMCP.
- **2025-11-25 and earlier (legacy):** requests without 2026 `_meta`/new
  methods fall through to FastMCP's existing handshake + Streamable HTTP app
  unchanged.

## What a remote deployment serves

| Path | Auth | Purpose |
|---|---|---|
| `POST /mcp/` | **required** | MCP Streamable HTTP endpoint (2026-07-28 and legacy) |
| `GET /health` | public | liveness |
| `GET /.well-known/mcp-server-card.json` | public | Server Card (discovery) |
| `GET /.well-known/oauth-protected-resource` | public | RFC 9728 Protected Resource Metadata |
| `GET /.well-known/oauth-protected-resource/mcp` | public | RFC 9728 path-insertion variant |
| `GET /.well-known/oauth-authorization-server` | public | RFC 8414 Authorization Server Metadata |
| `GET /.well-known/openid-configuration` | public | OIDC Discovery alias of the above |
| `GET/POST /oauth/authorize` | public (PKCE/consent) | Built-in OAuth 2.1 authorization endpoint (login/consent page; POST `action=login`, `decision=approve\|deny`) |
| `GET/POST /oauth/signup` | public (when enabled) | Local self-signup form; POST creates pending email-verified account |
| `GET /oauth/verify` | public (token) | Consumes signup verification token and activates the account |
| `GET/POST /oauth/forgot` | public (when enabled) | Password-reset request form (generic response, emailed token) |
| `GET/POST /oauth/reset` | public (token) | Password-reset form and single-use token consumption |
| `GET/POST /oauth/resend` | public (when signup enabled) | Resend signup verification email (generic, per-IP throttled) |
| `GET/POST /oauth/change-email` | session required | Request email change (confirmation sent to new address) |
| `GET /oauth/change-email/verify` | public (token) | Confirm email-change token and update account email |
| `GET /oauth/passkey` | public | Passkey sign-in page (WebAuthn JS: username, discoverable button, conditional autofill; preserves OAuth params) |
| `GET /oauth/passkeys` | session required | Authenticated passkey enrollment/management page |
| `POST /oauth/webauthn/register/begin` | session required | Starts passkey registration ceremony (creation options, attestation conveyance by policy) |
| `POST /oauth/webauthn/register/finish` | session required | Verifies attestation/authData/trust policy and stores passkey |
| `GET /oauth/webauthn/credentials` | session required | Lists current user's passkeys (metadata only) |
| `DELETE /oauth/webauthn/credentials/{credential_id}` | session required | Removes a passkey from the current user |
| `POST /oauth/webauthn/login/begin` | public | Starts passkey login (username optional; omit for discoverable/conditional flow; non-enumerating) |
| `POST /oauth/webauthn/login/finish` | public | Verifies assertion (including discoverable `userHandle` binding), sets session cookie and OAuth redirect |
| `GET /oauth/oidc/start` | public (PKCE/consent) | Starts upstream OIDC federation login (redirects to the provider) |
| `GET /oauth/oidc/callback` | public | Upstream OIDC callback: validates state/code/ID token, sets session, resumes consent |
| `POST /oauth/token` | public (client auth) | Authorization code + PKCE, refresh rotation, client credentials |
| `POST /oauth/revoke` | public | RFC 7009 access-token/refresh-token revocation |
| `POST /oauth/logout` | public | clears the HttpOnly OAuth session cookie |
| `GET /oauth/jwks.json` | public | Public JWKS (active + rotated keys in grace window) |

Auth accepts:

- `Authorization: Bearer <key>` — an engine API key
  (`POST /api-keys/create`), the static `JAMBU_MCP_TOKEN`, or a signed OAuth
  access token (HS256 or JWKS-backed asymmetric JWT with RFC 8707 audience
  binding); or
- `X-API-Key: <key>` (same opaque credentials).

Opaque static/API-key credentials are unrestricted for backward compatibility;
signed JWTs are scope-checked. Unauthorized requests get `401` with a
`WWW-Authenticate: Bearer` challenge carrying `resource_metadata` and `scope`
so a client can discover the authorization server and step up scopes.
Insufficient-scope JWTs get `403` with `error="insufficient_scope"` and the
missing scope. No CORS headers are emitted — this is a server-to-server
surface, not a browser one.

## MCP 2026-07-28 protocol surface

### Discovery and stateless lifecycle

- `server/discover` is mandatory and returns `supportedVersions:
  ["2026-07-28"]`, capabilities (`tools`, `resources` with `subscribe`, `prompts`,
  `extensions: {"io.modelcontextprotocol/tasks": {}}`), `_meta
  io.modelcontextprotocol/serverInfo`, `instructions` (shared workflow/safety
  guidance: open→snapshot→act→receipts/evidence, approval rails, treat pages
  as untrusted, prefer read-only tools first), `ttlMs` and `cacheScope`. The
  Server Card also publishes the instructions (truncated to 500 chars).
- Every request is independent: no `initialize`/`notifications/initialized`, no
  session header. `initialize`, `ping`, `logging/setLevel`,
  `resources/subscribe`, `tasks/list`, `tasks/result`, `roots/list` etc. return
  JSON-RPC `-32601` (HTTP 404) in 2026 mode. `GET /mcp/` is `405` (the legacy
  SSE GET stream is removed).
- Every request's `params._meta` must carry
  `io.modelcontextprotocol/protocolVersion: "2026-07-28"`; unsupported versions
  return HTTP 400 + `UnsupportedProtocolVersionError` (`-32022`) with
  `{supported, requested}`. `io.modelcontextprotocol/clientCapabilities`,
  `/clientInfo` and `/logLevel` are read per request (capabilities are never
  inferred from prior requests; `/logLevel` is accepted but deprecated and no
  logging notifications are emitted).

### Required Streamable HTTP headers

Every 2026 POST must mirror body values (missing/mismatched => HTTP 400
`HeaderMismatch`, `-32020`):

| Header | Source |
|---|---|
| `MCP-Protocol-Version` | `params._meta["io.modelcontextprotocol/protocolVersion"]` |
| `Mcp-Method` | JSON-RPC `method` |
| `Mcp-Name` | `params.name` (`tools/call`, `prompts/get`) or `params.uri` (`resources/read`) |
| `Mcp-Param-{Name}` | tool arguments annotated with JSON Schema `x-mcp-header: "Name"` |

Non-plain values use the Base64 sentinel
`=?base64?{base64}?=` (decoded before comparison). An annotated parameter that
is absent/null must NOT carry its `Mcp-Param-*` header.

### Results, structured output and caching

- Every result includes `resultType` (`complete`, `input_required`, `task`) and
  `_meta.io.modelcontextprotocol/serverInfo`.
- `tools/list` is deterministically sorted by name, carries `ttlMs: 60000` /
  `cacheScope: "public"`, and every tool advertises both `inputSchema` and a
  generated `outputSchema`.
- `tools/call` returns `structuredContent` (conforming to `outputSchema`) plus
  a backwards-compatible text block on success. Unknown tools and malformed
  `arguments` are JSON-RPC `-32602`.
- **Typed tool execution errors.** Engine refusals, transport failures and
  local argument validation return a normal `result` with `isError: true`,
  a text block (`<message>\nHint: <next step>`), no `structuredContent`, and
  machine-readable metadata:
  `_meta["io.jambubrowser/error"] = {"code": "...", "message": "...",
  "retryable": bool, "hint": "..."}`. Stable codes come from engine refusal
  reasons (`approval_required`, `blocked_domain`, `stale_ref`, `unknown_ref`,
  `session_limit`, `human_takeover`, mandate reasons, …), network conditions
  (`timeout`, `engine_unavailable`, `rate_limited`), or `invalid_argument`.
  `retryable` is true only for transient conditions. A plain
  `approval_required` refusal on `browser_session_act` still triggers MRTR
  `input_required` (elicitation) when the client supports elicitation, and
  `check_engine_health` reports an offline engine as diagnostic text
  (`isError: false`) because the check itself succeeded.
- Resources/prompts lists and `resources/read` are cacheable (`ttlMs` +
  `cacheScope: "public"|"private"`), deterministic and sorted.

### WebMCP page-declared tools (optional fast path)

Pages running in Chromium with the WebMCP origin trial/feature
(`--enable-features=WebMCP`, added to the engine browser profile) can register
tools through `document.modelContext.registerTool`. Jambubrowser exposes them
through the existing session rails:

- `GET /browser/sessions/{id}/webmcp` — `PlaywrightPage.webmcp_tools()` over the
  page/frames; names validated against `^[A-Za-z0-9_.-]{1,128}$`, descriptions
  capped at 500 chars (500-char guidance), schemas bounded to 8 KB, annotations
  mapped to inert booleans (`readOnly`/`untrustedContent`/`consequential`);
  unsupported browsers/pages return `supported: false, tools: []` (DOM/AX
  automation remains the fallback).
- `POST /browser/sessions/{id}/webmcp/call` — validates name/arguments and
  tool presence, applies the session approval gate (`approve=true`; tools
  annotated `consequential` always require explicit approval), executes via
  `frame.webmcp.callTool()`, recursively scrubs result strings, caps result
  size at 64 KB, marks the result `untrusted: true`, and writes a
  hash-chained `webmcp_call` receipt with result digest (no raw result in
  receipt detail).
- MCP tool `browser_session_webmcp(session_id, action="list"|"call", name,
  arguments, approve)` renders the tool catalog or call result for an agent.
  `tools/list` contains **60 tools** in the `full` profile (default `core` 12,
  curated 59, developer 8).
- **Tool titles + 2026 annotations.** Every registered tool exposes a
  human-readable `title` and `ToolAnnotations`
  (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`) from
  `backend/mcp_tool_policy.py`; e.g. `browser_session_snapshot` is read-only,
  non-destructive, idempotent, open-world while `browser_session_act` /
  `browser_session_act_batch` are mutating + destructive + non-idempotent,
  `browser_session_receipts` is read-only/closed-world, and
  `execute_tool` is destructive/open-world. Unknown or future tools default
  conservatively to `readOnlyHint=false`, `destructiveHint=true`,
  `idempotentHint=false`, `openWorldHint=true`. Annotations are client hints,
  not security controls; engine rails still enforce policy. `docs/MCP_TOOLS.md`
  is generated with each tool's title/annotations/structured-output marker.
- **Native multimodal fallback output.** `browser_session_fallback` accepts
  `native_image=true` and returns an MCP content array
  `[text caption, image/png block]` (via FastMCP's unstructured content
  conversion), avoiding base64 data URLs in model context; `include_image=true`
  retains the legacy text data-URL behavior. `tests/test_mcp_2026.py` verifies
  the 2026 `tools/call` result content blocks include `type=image`,
  `mimeType=image/png` and the PNG bytes.
- **Snapshot generation / ref versioning.** `browser_session_snapshot` returns
  a monotonic `generation` (also in full/compact/delta text and in
  `GET /browser/sessions/{id}`). `browser_session_act` and
  `browser_session_act_batch` accept an optional `generation`; when non-zero
  and stale the engine returns a typed `stale_ref` error before approval,
  mandate budget or dispatch, even if a newer snapshot reused the same `@eN`
  ref. Navigation, tab transitions and storage-state import bump the generation
  and invalidate the catalog; omitting `generation` keeps legacy live
  tag/name identity checks.
- Browser-session authority and evidence: `browser_session_act` accepts
  `approval_token`; signed one-time operator approvals are the default
  boundary (`JAMBU_BROWSER_APPROVAL_MODE=signed`; compatibility alias
  `JAMBU_BROWSER_REQUIRE_SIGNED_APPROVALS=1`; unknown values fail closed;
  `boolean` is the trusted-local opt-out). Tokens are issued by
  admin-key-protected `POST /browser/sessions/{id}/approvals`. `browser_session_receipts`
  accepts `full=true` and renders `chain_valid`, `verified_from_genesis`,
  genesis/head and Merkle root; the chain is append-only from genesis and the
  standalone evidence verifier replays every hash/link/anchor.
  `browser_session_evidence` signs and verifies the bundle over MCP (with
  optional `anchor=true` to anchor the payload hash through MeshPay's
  configured transport); `GET /browser/sessions/{id}/evidence` returns the
  latest signed bundle and `POST /browser/sessions/{id}/evidence/anchor`
  anchors it (Solana memo when configured, else an explicitly labelled mock
  record);
  `GET/POST /browser/sessions/{id}/approvals/pending` expose/tokenize the exact
  last blocked action (the Agent Browser pane renders it as an approval card),
  `browser_task` keeps the session open on approval refusal and can resume with
  `resume_session_id` + `approval_token`, and `browser_session_webmcp` accepts
  `approval_token` (kind=`webmcp`). `browser_session_open` accepts optional
  `mandate_id` + `actor_token` (`X-Jambu-Actor-Token`; HMAC, per-user Ed25519
  or IdP-JWKS per `JAMBU_MANDATE_ACTOR_AUTH`; `actor` only in asserted local
  mode) to bind the session to a capability-scoped team mandate and satisfy
  its per-member RBAC (`owner`/`manager`/`operator`/`viewer`); token expiry is
  revalidated on session actions. Token minting is
  `POST /browser/mandates/actor-tokens` (HMAC/Ed25519; IdP issues in jwks
  mode), member management routes live under
  `/browser/mandates/{id}/members`, and archive/attempt records also seal to
  WORM files (`JAMBU_RECEIPTS_WORM_DIR`) or S3 Object-Lock objects
  (`JAMBU_RECEIPTS_WORM_S3_BUCKET`) when configured.
  `JAMBU_MCP_PROFILE=core` exposes the 12-tool external-agent contract.
  Receipts archive pushes use a durable retry/dead-letter queue swept by the
  engine worker; webhook/retry/archive/mandate management routes are
  documented in `docs/BROWSER_SESSIONS.md`.

Tests: `tests/test_browser_webmcp.py` covers normalization/bounds, approval
and unknown-tool refusals, adapter fallback, MCP wrapper rendering, engine
route registration, and a live Chromium fixture proving discovery + execution
(`lookup_code` → `WEBMCP-CODE:ALPHA`).

### MRTR (Multi Round-Trip Requests)

Servers no longer send server-initiated requests. Instead:

1. A handler raises `McpInputRequired`; e.g. `browser_session_act` hitting the
   engine's `approval_required` gate raises an elicitation request for
   `approve`.
2. The server returns `resultType: "input_required"` with `inputRequests` and a
   signed, expiring `requestState` (HMAC-SHA256 bound to principal, method and
   parameter digest).
3. The client retries the same request with `inputResponses` + the echoed
   `requestState`; tampered, expired, cross-principal or cross-request state is
   rejected with `-32602`. If the client did not declare `elicitation`
   capability, the server does not send `inputRequests` and returns a tool
   error instead.

### Official Tasks extension (`io.modelcontextprotocol/tasks`)

- Advertised by `server/discover`; clients opt in per request via
  `clientCapabilities.extensions["io.modelcontextprotocol/tasks"] = {}`.
- For long-running tools (default: `browser_task`, `browser_test_flow`,
  `browser_test_plan`, `browser_test_matrix`, `browser_session_run`; override
  with `JAMBU_MCP_TASK_TOOLS`, `none` disables) `tools/call` returns
  `resultType: "task"` with a `tsk_…` handle and `pollIntervalMs`.
- `tasks/get` returns `working` / `input_required` (with `inputRequests`) /
  `completed` (with the final `CallToolResult`) / `failed` (JSON-RPC error) /
  `cancelled`. `tasks/update` acknowledges `inputResponses` and resumes a task
  waiting on MRTR input; `tasks/cancel` cancels it. `tasks/list` is removed.
- **Durable state.** Tasks persist in SQLite (`mcp_tasks` table, in
  `JAMBU_MCP_TASK_DB` or the engine database path) before
  `CreateTaskResult` is returned, so `tasks/get` resolves immediately and
  terminal results/errors survive process restart. On startup, orphaned
  `working` tasks are marked `failed` (`Task interrupted by server restart`);
  `input_required` tasks remain resumable through `tasks/update` because tool
  arguments, auth principal/scopes, MRTR requests and state are persisted.
  Expired active tasks fail with `Task TTL expired`.

### Resources and subscriptions

FastMCP resources registered in `backend/mcp_resources.py` are served to both
protocol eras:

| URI | Contents |
|---|---|
| `jambu://mcp/server-card` | Public Server Card JSON |
| `jambu://mcp/tools` | Sorted catalog (`count`, names, summaries) |
| `jambu://mcp/tools/{name}` | One tool's full definition/schemas (template) |
| `jambu://mcp/health` | Health/version/profile JSON |
| `jambu://mcp/protocol` | Protocol versions, capabilities, OAuth metadata URLs |
| `ui://jambubrowser/tool-view` | MCP Apps interactive tool/approval view (`text/html;profile=mcp-app`) |

**MCP Apps UI extension.** `server/discover` advertises
`io.modelcontextprotocol/ui`; tools `browser_session_act`,
`browser_session_act_batch`, `browser_session_snapshot` and `browser_task`
carry `_meta.ui = {resourceUri: "ui://jambubrowser/tool-view", visibility:
["model", "app"]}`. The UI resource is a self-contained HTML5 document with
restrictive `_meta.ui` CSP (empty connect/resource/frame/base domains),
empty permissions and `prefersBorder: true`; it implements the `postMessage`
JSON-RPC lifecycle (`ui/initialize` → `ui/notifications/initialized`,
renders `ui/notifications/tool-input` / `tool-result` with `textContent`,
reports size changes) and falls back cleanly to text on hosts without UI
support. Resource `ReadResourceContents` metadata is propagated as
`contents[0]._meta.ui` in 2026 responses.

`subscriptions/listen` opens an SSE response stream. The first message is
`notifications/subscriptions/acknowledged` with only the notification types
the server supports (`toolsListChanged`, `resourcesListChanged`,
`resourceSubscriptions`; unsupported filters are omitted). Every notification
carries `_meta.io.modelcontextprotocol/subscriptionId` = the listen request ID.
`backend.mcp_protocol.publish_resource_updated(uri)` and
`publish_tools_list_changed()` append to the durable `mcp_events` SQLite log
(retaining the recent 2000 events); active streams poll that log in addition
to an in-process queue, so events published by another worker/process reach
matching subscriptions. Subscription filters themselves remain request-scoped
per the 2026-07-28 spec (a reconnect must re-send `subscriptions/listen`).
Keep-alive comments are emitted on quiet streams.

### OAuth 2.1 resource-server binding

- **RFC 9728**: protected-resource metadata (resource canonical URI,
  `authorization_servers`, `scopes_supported`, bearer header method) at the
  well-known paths above; 401 challenges include
  `resource_metadata="…"` and a `scope`.
- **RFC 8707**: signed access tokens must carry an `aud` matching this server's
  canonical resource URI (`JAMBU_MCP_RESOURCE_URI`, default
  `<public-url>/mcp`). Wrong audience is rejected at the auth gate.
  Supported JWT algorithms: HS256 (`JAMBU_MCP_OAUTH_SECRET`) and asymmetric
  RS256/384/512, PS256/384/512, ES256/384/512, EdDSA verified against a JWKS
  from `JAMBU_MCP_OAUTH_JWKS` (inline JSON), `JAMBU_MCP_OAUTH_JWKS_FILE`, or
  `JAMBU_MCP_OAUTH_JWKS_URI` (cached 5 minutes). `kid`/`kty`/`alg`/`use`
  selection rejects ambiguous or mismatched keys; unsigned `alg: none` is
  rejected.
- **RFC 9207**: `backend.mcp_oauth.validate_authorization_response()` validates
  a companion authorization server's `iss` parameter by exact string
  (including required-presence when advertised); AS metadata advertises
  `authorization_response_iss_parameter_supported: true`.
- **CIMD**: AS metadata advertises `client_id_metadata_document_supported:
  true` (no Dynamic Client Registration required) and `jwks_uri` for
  asymmetric token verification.
- **Scope step-up**: JWT `scope` claims gate methods (`mcp:read` for discovery/
  lists/reads/subscriptions, `mcp:tools` for tool calls/tasks, `mcp:execute`
  additionally for `execute_tool`). Missing scopes return 403
  `insufficient_scope` with the challenged scope and metadata URL.

**Built-in authorization server (`backend/mcp_oauth_server.py`).** For local
and single-host deployments the metadata endpoints above are backed by a
working OAuth 2.1 authorization server at `/oauth/*` (local accounts plus
optional upstream OIDC federation):

- `GET/POST /oauth/authorize` validates a registered client (env
  `JAMBU_OAUTH_CLIENTS` or an HTTPS Client ID Metadata Document), exact
  `redirect_uri`, `response_type=code`, PKCE `S256` (required), scopes and the
  RFC 8707 `resource` audience, then renders an HTML consent form; POST
  `decision=approve` issues a one-time, short-TTL code and redirects with
  `code`, `state` and RFC 9207 `iss` (`decision=deny` redirects
  `access_denied`; `JAMBU_OAUTH_AUTO_APPROVE=1` skips the form for explicit
  local automation).
- `POST /oauth/token` supports `authorization_code` (PKCE verifier check,
  redirect/resource match, one-time code, refresh token issued),
  `refresh_token` (opaque rotation; replay rejected) and `client_credentials`
  (confidential clients, no refresh token). Access tokens are JWTs with
  `iss`/`sub`/`aud`/`client_id`/`scope`/`exp`/`jti`/`token_use`, signed RS256
  with the built-in key (or `JAMBU_MCP_OAUTH_SIGNING_KEY` PEM) or HS256 when
  `JAMBU_MCP_OAUTH_SECRET` is configured.
- `POST /oauth/revoke` adds access-token JTIs to the durable revocation table
  and marks refresh tokens used, so revoked tokens are rejected immediately.
- Codes, refresh tokens, revocations, users and signing keys live in SQLite
  (`JAMBU_OAUTH_DB`, falling back to task/engine DB path). The built-in RS256
  key persists across restarts by default; `JAMBU_MCP_OAUTH_SIGNING_KEY` can
  still pin an env PEM instead (HS256 uses `JAMBU_MCP_OAUTH_SECRET`).
- **Multi-user login/consent:** with zero accounts the server keeps the legacy
  single-operator subject (`JAMBU_OAUTH_SUBJECT` / `local-user`). Creating any
  user via `JAMBU_OAUTH_USERS` JSON (create-if-missing bootstrap) or the CLI
  (`python -m backend.mcp_oauth_server user add --username … --password-env …`)
  switches authorization to login-required: `/oauth/authorize` renders a login
  form (`action=login`), verifies PBKDF2-HMAC-SHA256 hashes
  (120k iterations, constant-time compare, dummy hash for unknown/disabled
  users), sets an HMAC-signed HttpOnly/SameSite=Lax `jambu_oauth_session`
  cookie (Path=/oauth; Secure under HTTPS), and only then shows consent. The
  authenticated username becomes the code/token `sub`; disabling/deleting a
  user or tampering/expiring the cookie immediately invalidates the session.
  `JAMBU_OAUTH_REQUIRE_LOGIN=1` can require login even before accounts exist.
- **Persistent signing keys + rotation:** the built-in RS256 key lives in
  SQLite (`oauth_signing_keys`) and survives restarts (unless
  `JAMBU_MCP_OAUTH_SIGNING_KEY` pins an env PEM, which disables rotation).
  `rotate_signing_key()` / `python -m backend.mcp_oauth_server rotate-key`
  mints a new active key and keeps the retired public JWK in `/oauth/jwks.json`
  for a grace window (`JAMBU_OAUTH_KEY_GRACE_DAYS` default 7) so existing
  tokens still validate; expired retired keys are pruned and their tokens
  rejected. Optional lazy rotation via `JAMBU_OAUTH_KEY_ROTATE_DAYS`.
  `python -m backend.mcp_oauth_server status` reports keys/users/rotation state.
- **Upstream OIDC federation:** setting `JAMBU_OAUTH_OIDC_ISSUER` and
  `JAMBU_OAUTH_OIDC_CLIENT_ID` delegates login to an external OIDC provider
  (Keycloak, Auth0, Okta, Entra, Google, ...). `/oauth/authorize` shows a
  "Sign in with SSO" link to `/oauth/oidc/start`; start discovers the provider
  configuration (`/.well-known/openid-configuration`, cached 5 minutes or
  endpoint overrides), stores a hashed single-use state + PKCE verifier +
  nonce + pending authorize params in SQLite (`JAMBU_OAUTH_OIDC_STATE_TTL`,
  default 600 s) and redirects to the upstream authorization endpoint with
  upstream PKCE `S256` and `nonce`. `/oauth/oidc/callback` rejects replayed,
  unknown or expired state, exchanges the code at the token endpoint
  (`client_secret_post` default or `client_secret_basic`), validates the ID
  token signature against the provider JWKS (RS/PS/ES/EdDSA, `kid` match),
  `iss`, `aud`, `exp`/`iat`, `sub` and nonce, optionally enforces an `email`
  domain allowlist (`JAMBU_OAUTH_OIDC_ALLOWED_DOMAINS`), and provisions/links
  a local account keyed uniquely by `(iss, sub)`. Existing-username collisions
  get a deterministic suffix (never take over a local account); linked
  disabled users are refused (`access_denied`). The federated username becomes
  the OAuth token `sub`; federated rows store `password_hash=external_oidc`
  and cannot log in with a local password. Callback sets the same signed
  session cookie and resumes consent; IdP and token errors redirect back to
  the OAuth client with its original `state` where possible. OIDC URLs must be
  HTTPS except loopback (`127.0.0.1`/`localhost`/`::1`) for local testing.
- **TOTP multi-factor authentication:** per-user RFC 6238 TOTP (SHA1, 30 s,
  6 digits, ±1 step window, replay guard via last-used step) is managed with
  `python -m backend.mcp_oauth_server user totp enroll|confirm|disable|status
  --username …` (or `enroll_totp`/`confirm_totp`/`disable_totp`). Enrollment
  generates a 160-bit base32 secret and `otpauth://totp/...` URI and stays
  pending until a valid code confirms it. Once confirmed, password login does
  **not** create a session: `/oauth/authorize` returns an OTP form backed by a
  hashed single-use challenge in `oauth_mfa_challenges`
  (`JAMBU_OAUTH_MFA_CHALLENGE_TTL`, default 300 s) bound to the original OAuth
  client/redirect/PKCE/scope/resource/state parameters and limited to
  `JAMBU_OAUTH_MFA_MAX_ATTEMPTS` wrong codes (default 5). Only a valid,
  never-reused code consumes the challenge, updates `last_login`, sets the
  session cookie and continues to consent/redirect. Tampered parameters,
  expired/consumed challenges, replay of an already-used time step, password
  changes, disabling/deleting users and disabling TOTP mid-challenge all
  reject; no session cookie is issued before OTP verification. `JAMBU_OAUTH_AUTO_APPROVE=1`
  still requires the TOTP step. Federated OIDC users cannot enroll (their IdP
  owns MFA). User/status JSON exposes only `mfa_enabled`/`mfa_pending` (never
  secrets); `/oauth/authorize` and token `sub` behavior is unchanged.
- **TOTP recovery codes:** confirmed TOTP users can generate backup codes via
  `python -m backend.mcp_oauth_server user recovery generate --username …
  [--count N]` (also `recovery status|clear`, Python API
  `generate_recovery_codes`/`recovery_code_status`/`clear_recovery_codes`).
  Codes are 80-bit random base32 values shown once as `XXXX-XXXX-XXXX-XXXX`
  and stored only as salted SHA-256 hashes (`sha256$salt$digest`) in
  `oauth_recovery_codes`; input accepts lowercase, spaces and missing hyphens.
  Verification atomically marks a code used and single-use is enforced across
  retries. Regenerating replaces all old codes (old codes become invalid);
  status returns `total`/`remaining`/`used`/timestamps and `totp_status` adds
  `recovery_codes_remaining`, never plaintext. The same MFA form accepts a
  6-digit TOTP or recovery code; recovery attempts count toward the challenge
  cap and account lockout. Password changes and `user totp disable` clear
  recovery codes; federated users and users without confirmed TOTP cannot
  generate them. Count defaults to `JAMBU_OAUTH_RECOVERY_CODE_COUNT` (8).
- **Per-account login throttling/lockout:** failed local password attempts and
  failed MFA (TOTP/recovery) attempts increment a durable per-account counter
  in `oauth_login_throttle`. After `JAMBU_OAUTH_LOGIN_MAX_ATTEMPTS` failures
  (default 5) within `JAMBU_OAUTH_LOGIN_WINDOW_SECONDS` (default 300 s), the
  account is locked for `JAMBU_OAUTH_LOGIN_LOCKOUT_SECONDS` (default 900 s):
  password and MFA verification are rejected before checking credentials (even
  with a valid password/code or an existing MFA challenge), no session cookie
  is issued, and the response says too many failed attempts. Window expiry
  resets the failure count; successful full login clears throttle state; other
  accounts remain unaffected; state persists in SQLite across workers/restarts.
  `user unlock --username` (or `set_user_password`, `disable`, `delete`)
  clears lockout; `status` reports `locked_accounts`.
- **Local self-signup with email verification:** disabled by default; set
  `JAMBU_OAUTH_SIGNUP_ENABLED=1` to expose `/oauth/signup` and account links on
  the login page (login is then required even with zero users). GET renders a
  username/email/password/confirm form; POST validates and stores only a
  pending row in `oauth_signup_tokens` (username, normalized lowercase email,
  PBKDF2 password hash, hashed single-use 256-bit verification token, TTL
  `JAMBU_OAUTH_VERIFY_TTL` default 86400 s) — no user account exists until the
  emailed link is consumed. Submitting the same pending signup again rotates
  the token (old link invalid); a colliding existing user or different pending
  email/username returns 409; invalid fields return 400. `GET
  /oauth/verify?token=…` atomically consumes the token and inserts the verified
  account with its email; reuse, tampering, expiry or collision return 400.
  Email delivery uses `JAMBU_OAUTH_EMAIL_BACKEND=console` (explicit dev log
  backend; token appears in INFO log) or `smtp` (`JAMBU_OAUTH_SMTP_HOST` etc.,
  STARTTLS on by default, optional login, timeout default 10 s); an unconfigured
  backend returns 503 and failed sends delete the pending token. Links use
  `JAMBU_OAUTH_EMAIL_LINK_BASE` when set, else the request origin (respecting
  forwarded headers).
- **Password reset (single-use emailed token + session invalidation):**
  disabled by default; set `JAMBU_OAUTH_PASSWORD_RESET_ENABLED=1` to expose
  `/oauth/forgot` (GET form, POST generic response — unknown, disabled,
  federated and emailless accounts are silent, avoiding account enumeration).
  Matching local accounts with an email receive a link to
  `/oauth/reset?token=…`; only a salted/hashed single-use token is stored in
  `oauth_password_reset_tokens` (TTL `JAMBU_OAUTH_RESET_TTL` default 1800 s;
  requesting a new reset invalidates older tokens). GET renders the new-password
  form (invalid/used/expired token returns 400); POST validates password and
  confirmation, consumes the token atomically, updates the PBKDF2 password
  hash, increments the per-user `session_epoch` (invalidating every existing
  signed session cookie immediately), and clears pending MFA challenges,
  recovery codes, login lockout and remaining reset tokens. TOTP enrollment
  remains enabled (the next login still requires MFA); expired/replayed/
  tampered tokens fail with 400. `user set-email --username … --email …` sets a
  verified contact email for admin-created accounts (rejects invalid/duplicate
  emails and federated users); `user list`/status expose the email, and status
  reports `signup_enabled`/`password_reset_enabled`/`email_backend`.
- **WebAuthn/passkeys:** local accounts can register passkeys and sign in
  passwordlessly with a self-contained verifier (`backend/mcp_webauthn.py`,
  existing `cryptography` only — no new runtime dependency). Tables:
  `oauth_webauthn_credentials` (credential id, username, base64url CBOR COSE
  public key, algorithm, sign counter, AAGUID, transports, name, timestamps,
  backup flags, attestation format, whether the attestation certificate
  chain was trusted, and attestation revocation policy/checked flags) and
  `oauth_webauthn_challenges` (hashed single-use
  challenge, username, purpose, bound OAuth params, TTL
  `JAMBU_OAUTH_WEBAUTHN_CHALLENGE_TTL` default 300 s). Registration requires a
  signed-in local (non-federated) session:
  `POST /oauth/webauthn/register/begin` returns creation options
  (ES256/ES384/ES512/RS256/RS384/RS512/EdDSA, `excludeCredentials`, and
  `attestation` set to `none` or `direct` from the configured policy), and
  `finish` verifies `webauthn.create` clientData (challenge/origin/crossOrigin),
  rpIdHash, UP/UV flags, attested credential data, credential id equality and
  attestation. Attestation trust policy is controlled by
  `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_POLICY`:
  - `none` (default): validates `none` and `packed` (self or x5c leaf)
    statements; packed x5c chains are trust-checked opportunistically only when
    roots are configured; other formats are accepted after full
    authData/credential validation without attestation-statement verification.
  - `if-present`: validates any x5c chain that is presented (including packed
    full attestation and other formats carrying x5c) against the configured
    roots; `none` and packed self-attestation remain allowed.
  - `required`: only certificate-chain attestation that chains to a configured
    root is accepted; `none`, packed self-attestation and formats without
    format-specific attestation-statement verification are rejected. Requires
    `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_ROOTS_FILE`.
  Trusted roots come from a PEM bundle of one or more certificates in
  `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_ROOTS_FILE`; chains are verified for
  current validity, issuer/subject name linkage, signatures (RSA/ECDSA/EdDSA),
  CA BasicConstraints, path-length limits and KeyUsage `keyCertSign` when
  present. Optional comma-separated allowlists restrict accepted attestation
  formats (`..._ATTESTATION_FORMATS`) and AAGUID hex values
  (`..._ATTESTATION_AAGUIDS`). Attestation revocation checking is controlled
  by `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_REVOCATION_POLICY`:
  - `off` (default): no revocation check.
  - `if-present`: parse CRLs from
    `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_CRLS_FILE` and OCSP responses from
    `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_OCSP_FILE`. For each verified chain link
    apply any CRL whose issuer matches the link issuer and whose signature
    verifies with that issuer key; apply any OCSP response whose signature is
    from an authorized responder (the link issuer itself or a delegated
    responder certificate included in the response, directly issued by the
    link issuer, currently valid, with ExtendedKeyUsage `OCSP_SIGNING` and
    KeyUsage `digitalSignature` when present; responder identity is checked
    via `responder_name` or SHA-1 `responder_key_hash`). CertID issuer
    name/key hashes must match the link issuer, and a matching serial with
    `REVOKED` status is rejected even if coverage is incomplete or CRL/OCSP
    timestamps are stale; missing coverage or `UNKNOWN` status is allowed.
  - `required`: every non-root certificate in the verified chain must be
    covered by either a current (`last_update <= now <= next_update`) CRL from
    its issuer or a fresh (`this_update <= now`, and `next_update` if present
    not past) valid GOOD OCSP response from an authorized responder; `UNKNOWN`,
    unsuccessful, stale, future-dated, unauthorized, malformed-signature or
    issuer-hash-mismatched OCSP responses do not count as coverage. Revocation
    policy `required` requires attestation policy `required`, a roots file and
    at least one of CRLs or OCSP responses (sources may be combined per link).
    Missing coverage fails closed with "revocation status unavailable".
  CRL bundles may contain one or more PEM `X509 CRL` blocks or a single DER
  CRL; OCSP bundles may contain one or more PEM `OCSP RESPONSE` blocks or a
  single DER OCSP response; parse errors and empty files fail configuration
  closed. Revocation policies other than `off` require attestation policy
  `if-present` or `required`, a roots file, and at least one CRL or OCSP
  response source (revocation `if-present` cannot pair with attestation policy
  `none`). `verify_registration` returns
  `attestation_revocation_policy`/`attestation_revocation_checked`, which are
  persisted and exposed in credential metadata. Misconfigured
  policy/root/CRL/OCSP files fail closed on begin/finish and appear as
  `webauthn_attestation.error` in `status`; `status` also reports `policy`,
  `roots_configured`, `allowed_formats`, `allowed_aaguids`,
  `revocation_policy`, `crls_configured` and `ocsp_responses_configured`.
  Login supports both username-first and discoverable
  (username-less) ceremonies: `POST /oauth/webauthn/login/begin` with a
  username returns that user's `allowCredentials` (unknown/disabled users get
  an empty list with no stored challenge; no enumeration), while omitting the
  username (or passing `{}`) returns `discoverable: true` and an empty
  `allowCredentials` list. In the discoverable flow `finish` resolves the
  account from the returned credential id, requires a `userHandle` matching
  the registration user id (`base64url(username)`), rejects disabled or
  federated accounts and locked accounts, and records verification failures
  against the resolved account's lockout. `finish` verifies `webauthn.get`
  clientData, rpIdHash, UP (and UV unless
  `JAMBU_OAUTH_WEBAUTHN_REQUIRE_UV=0`), assertion signature over
  authenticatorData + SHA-256(clientDataJSON), and monotonic sign counter
  (both-zero counters allowed; regression rejected). Single-use challenges are
  consumed even on failure; malformed/wrong-origin/invalid-signature attempts
  count toward per-account login lockout and locked accounts are rejected even
  with a valid assertion; success updates sign counter/last_used, `last_login`,
  clears lockout, sets the signed session cookie and returns a redirect to
  `/oauth/authorize?...` with the original OAuth params for consent/token
  issuance (plus `discoverable: true` for username-less logins). Passkeys
  satisfy login fully (password+TOTP not also required); TOTP/password remain
  available. Browser pages: `/oauth/passkeys` (authenticated enroll/list JS)
  and `/oauth/passkey` (login page JS with username form, explicit
  "no username" discoverable button, and conditional-UI autofill via
  `PublicKeyCredential.isConditionalMediationAvailable()` /
  `mediation: "conditional"` + `autocomplete="username webauthn"`; manual
  attempts abort the pending conditional request; login form shows a passkey
  link once credentials exist). Metadata APIs:
  `GET/DELETE /oauth/webauthn/credentials…`; CLI `user passkey list|remove`;
  `status` reports `passkey_credentials`. Disabling a user clears pending
  WebAuthn challenges; deleting a user removes passkeys/challenges. RP ID,
  origin and display name default from the request origin (or
  `JAMBU_OAUTH_EMAIL_LINK_BASE`) and can be pinned with
  `JAMBU_OAUTH_WEBAUTHN_RP_ID`/`JAMBU_OAUTH_WEBAUTHN_ORIGIN`/`..._RP_NAME`.
- **FIDO Metadata Service (MDS3) AAGUID lookups + allowed-authenticator
  policy (`backend/core/fido_mds.py`):** when
  `JAMBU_OAUTH_WEBAUTHN_MDS_POLICY` is `if-present` or `required` (default
  `off`), passkey registration resolves the authenticator AAGUID against a
  verified MDS3 BLOB/TOC and metadata statement before storing the credential.
  TOC JWTs (compact JWS, `ES256/384/512`, `RS256/384/512` or `EdDSA`; `none`
  rejected) require an `x5c` certificate chain validated against PEM roots in
  `JAMBU_OAUTH_WEBAUTHN_MDS_ROOTS_FILE` using the WebAuthn chain verifier,
  valid `nextUpdate` freshness, a non-decreasing `no` serial versus cache
  (rollback rejected), and signature verification over the JWS input. Sources:
  offline `JAMBU_OAUTH_WEBAUTHN_MDS_TOC_FILE` (signed BLOB JWT) and
  `JAMBU_OAUTH_WEBAUTHN_MDS_STATEMENTS_DIR` (`<normalized-aaguid>.jwt`), or
  online `JAMBU_OAUTH_WEBAUTHN_MDS_URL` (default
  `https://mds3.fidoalliance.org/`, HTTPS only, timeout
  `JAMBU_OAUTH_WEBAUTHN_MDS_TIMEOUT` default 5 s). Per-AAGUID metadata
  statement JWTs are selected by the TOC `hash` (SHA-256 of raw statement
  bytes, 32 bytes), signature-verified via x5c against MDS roots (or TOC
  signer key when x5c absent), and checked for AAGUID equality. The BLOB and
  statements are cached in an atomically replaced 0600 JSON file
  (`JAMBU_OAUTH_WEBAUTHN_MDS_CACHE_FILE`, default
  `<_db_path>.mds-cache.json`; omitted for `:memory:`); online fetch failures
  and missing offline TOC files fall back to valid cached BLOBs/statements,
  corrupt caches are ignored with a warning, and verified records expose
  description, `attestationTypes`, protocol family, schema version,
  root-certificate count, decoded DER attestation roots and certificate key
  identifiers. Metadata statement `attestationRootCertificates` are base64 DER
  certificates decoded and validated at lookup; registration extracts the
  claimed AAGUID from `attestationObject.authData`
  (`extract_registration_aaguid`) before full verification, resolves MDS3
  metadata/allowed-authenticator policy, merges those metadata roots with any
  configured WebAuthn attestation roots (deduplicated) for
  `verify_registration`/x5c chain/revocation checks, and rechecks AAGUID
  equality after verification. When MDS policy is enabled and metadata supplies
  attestation roots, attestation policy `required`/revocation checking no
  longer requires a separately configured `..._ATTESTATION_ROOTS_FILE`
  (`status.webauthn_attestation.roots_configured` still reports only statically
  configured roots); metadata with no roots and no configured roots fails
  x5c verification closed. Invalid base64/non-list/invalid DER entries in
  `attestationRootCertificates` reject the metadata statement.
  Allowed-authenticator policy: optional
  `JAMBU_OAUTH_WEBAUTHN_MDS_ALLOWED_AAGUIDS` (comma list, dashes/case
  normalized) rejects other AAGUIDs, and
  `JAMBU_OAUTH_WEBAUTHN_MDS_ALLOWED_ATTESTATION_TYPES` accepts FIDO registry
  names (`basic_full` 15879, `basic_surrogate` 15880, `attca` 15881,
  `anonca` 15882) or numeric values and requires the metadata statement's
  `attestationTypes` to intersect the allowlist. `required` rejects AAGUIDs
  without trusted metadata; `if-present` allows unknown AAGUIDs unless an
  attestation-type allowlist cannot be checked; MDS transport/verification/
  config errors fail registration closed with HTTP 400/ValueError. Registration
  responses and metadata lookups remain process/DB based; `status.webauthn_mds`
  reports policy, roots/TOC/statements-dir flags, `toc_url` (when online),
  `cache_file`, timeout and allowlists or `error`; default policy `off` adds no
  MDS config requirements.
- **Custom email templates + resend verification:** verification, password-reset
  and change-email messages render from default templates with placeholders
  `{username}`, `{email}`, `{link}`, `{hours}`/`{expires_hours}`,
  `{minutes}`/`{expires_minutes}`, `{issuer}`, `{app_name}`. Overrides come from
  `JAMBU_OAUTH_EMAIL_TEMPLATES` JSON (`{"verify": {"subject": "...", "body": "..."}}`)
  and/or `JAMBU_OAUTH_EMAIL_TEMPLATES_DIR` files (`verify_subject.txt`,
  `verify_body.txt`, `reset_*`, `change_email_*`; directory overrides JSON).
  Invalid override placeholders/formatting log a warning and fall back to the
  default template. `GET/POST /oauth/resend` accepts username or email and
  returns a generic non-enumerating response; a matching active/expired pending
  signup gets a fresh hashed token with the same stored password hash (old
  link invalidated) and a verify email; verified/unknown accounts are silent.
  Signup/login/passkeys pages link to resend. Delivery failure deletes the
  freshly created token and returns 503.
- **Self-service change email:** authenticated local users use
  `GET/POST /oauth/change-email` (session required) to request a verified email
  change. Validates normalized email, rejects unchanged/duplicate emails
  (409)/disabled/federated accounts; stores a hashed single-use token in
  `oauth_email_change_tokens` (TTL `JAMBU_OAUTH_EMAIL_CHANGE_TTL` default
  3600 s), emails a `change_email` link to the **new** address
  (`/oauth/change-email/verify?token=…`), and keeps the old email until the
  link is consumed. Confirmation updates `oauth_users.email`, invalidates all
  email-change tokens for the user, and replay/expiry/disabled/duplicate races
  return 400; failed delivery removes the token. Password change, password
  reset, disable and delete clear pending email-change tokens. `/oauth/passkeys`
  links to the change-email page.
- **Per-IP abuse throttling:** SQLite `oauth_ip_throttle(scope, ip, ...)`
  enforces per-IP request budgets with HTTP 429 + `Retry-After` and a
  no-store "Too many requests" page; GET forms are never throttled. Scopes:
  signup `POST /oauth/signup`; resend `POST /oauth/resend` (both use
  `JAMBU_OAUTH_SIGNUP_RATE_LIMIT` default 10 per `..._WINDOW` default 300 s);
  reset `POST /oauth/forgot` and `POST /oauth/reset` (shared
  `JAMBU_OAUTH_RESET_RATE_LIMIT` default 10 per `..._WINDOW` default 300 s);
  change email `POST /oauth/change-email`
  (`JAMBU_OAUTH_EMAIL_CHANGE_RATE_LIMIT` default 5 per `..._WINDOW` 300 s).
  Client IP is the ASGI peer address by default; setting
  `JAMBU_OAUTH_TRUST_FORWARDED_FOR=1` trusts the first `X-Forwarded-For` value
  only when deployed behind a trusted reverse proxy. Windows expire and reset
  counts; blocked requests include retry seconds; failed signup/reset/change
  validations still count to deter abuse. The default backend is SQLite;
  `JAMBU_OAUTH_RATE_LIMIT_BACKEND=redis` switches to a Redis-compatible
  distributed backend (`backend/core/redis_rate_limit.py`) using a
  standard-library RESP2 client (no Redis SDK dependency) with short-lived
  connections per check, `redis://` or `rediss://` TLS URLs with optional
  username/password/database path, `JAMBU_OAUTH_REDIS_URL`,
  `JAMBU_OAUTH_REDIS_PREFIX` (default `jambu:oauth:ratelimit:`) and
  `JAMBU_OAUTH_REDIS_TIMEOUT` (default 1.0 s, range 0.05–30 s). Keys hash the
  client IP (`<prefix><scope>:<sha256[:32]>`) and fixed windows are shared
  across workers through `SET key 1 NX PX <window_ms>`, `INCR`, `PEXPIRE` and
  `PTTL` (blocked `Retry-After` derives from the remaining Redis TTL; blocked
  attempts keep the same window expiry). Any Redis connection/auth/TLS/protocol
  failure or invalid configuration logs a warning, increments fallback stats
  and transparently falls back to SQLite `oauth_ip_throttle` so throttling
  never fails open; `status.rate_limit_backend` reports
  `backend`, `sqlite_fallback`, `fallback_count`, `last_fallback_error`, and
  for Redis `host`, `port`, `tls`, `db`, `prefix`, `timeout`,
  `auth_configured`, `url_configured` (never credentials) or `error`.
- **Pluggable CAPTCHA / edge abuse protection (`backend/core/captcha.py`):**
  `JAMBU_OAUTH_CAPTCHA_PROVIDER` supports `off` (default), Cloudflare
  `turnstile`, `hcaptcha`, Google `recaptcha`, or a duck-typed
  `module:attr` verifier implementing `name`, `verify(token, *,
  remote_ip, scope)`, `render_html()` and `status()` (factories/classes are
  instantiated). Built-in HTTP verifiers POST `secret`, `response` and
  `remoteip` to provider `siteverify` URLs (overridable via
  `JAMBU_OAUTH_CAPTCHA_VERIFY_URL`; HTTPS enforced unless
  `JAMBU_OAUTH_CAPTCHA_ALLOW_HTTP=1` for local mocks; redirects must stay
  allowed scheme; timeout `JAMBU_OAUTH_CAPTCHA_TIMEOUT` 0.5–30 s default 5 s),
  require JSON `success: true` strictly, and render provider widget/script tags
  with escaped `JAMBU_OAUTH_CAPTCHA_SITE_KEY` (`secret`/`secret_file` never
  exposed in widgets/status/errors). Optional response policy:
  `JAMBU_OAUTH_CAPTCHA_EXPECTED_HOSTNAME` (comma-separated accepted hostnames,
  case-insensitive/trailing-dot normalized), `JAMBU_OAUTH_CAPTCHA_EXPECTED_ACTION`
  (exact action match; Turnstile widget renders escaped `data-action`) and
  `JAMBU_OAUTH_CAPTCHA_MIN_SCORE` (0.0–1.0 numeric threshold). `HttpCaptchaVerifier`
  validates `hostname`/`action`/numeric non-bool `score` when configured;
  missing/mismatched fields fail verification; module verifiers returning dict
  payloads are checked centrally by `verify_captcha` (bool-only plugins fail
  closed when policy is configured). Protected write/login flows default to
  `JAMBU_OAUTH_CAPTCHA_SCOPES=login,signup,resend,reset,change_email` (subset
  allowed; optional `consent` scope can be added explicitly). GET forms
  (`/oauth/signup`, `/oauth/resend`, `/oauth/forgot`, `/oauth/reset`,
  `/oauth/change-email`, `/oauth/authorize` login and MFA forms, and
  `/oauth/passkey`) include the configured widget when their scope is
  protected; `login` scope covers `/oauth/authorize` `POST action=login`
  (password/MFA), `/oauth/webauthn/login/begin` JSON login (challenge issuance),
  and upstream `/oauth/oidc/start`. Passkey login page JavaScript collects the
  token from configured/generic/provider field names into the begin JSON
  payload and skips automatic conditional-UI mediation while CAPTCHA is
  required; begin errors return JSON `captcha_required` (403), `captcha_failed`
  (403) or `captcha_unavailable` (503) before issuing a WebAuthn challenge.
  Passkey login begin and finish are additionally rate-limited per IP via
  `JAMBU_OAUTH_PASSKEY_RATE_LIMIT` / `..._RATE_WINDOW` (default 30 per 300 s;
  429 JSON `rate_limited` with `Retry-After`). `/oauth/oidc/start` (GET/POST)
  renders a CAPTCHA interstitial preserving the OAuth request params on GET and
  verifies the token on POST before creating OIDC transaction state/redirecting
  to the provider. Optional `consent` scope renders widgets on the consent page
  and verifies `decision=approve|deny|cancel` POSTs. Other POST handlers verify
  the token after IP throttling/request parsing but before
  validation/account/email/login actions. Tokens are accepted from the provider
  response field (`cf-turnstile-response`, `h-captcha-response`,
  `g-recaptcha-response` or plugin `response_field`), generic `captcha_token`,
  `X-Captcha-Token`, or the provider field as a header. Missing token -> HTTP
  403 "CAPTCHA verification required"; verification false -> 403 "CAPTCHA
  verification failed"; config/transport/JSON/provider errors fail closed with
  HTTP 503 "CAPTCHA verification is unavailable" and a warning log (no secrets
  logged); disabled or out-of-scope flows are unchanged. Successful tokens are
  single-use: replay protection (`JAMBU_OAUTH_CAPTCHA_REPLAY_PROTECTION`,
  default on) hashes the token (`oauth_captcha_replay` table, default SQLite
  offline backend, TTL `JAMBU_OAUTH_CAPTCHA_REPLAY_TTL` default 300 s, expired
  rows pruned on claim) and rejects reuse with 403; setting
  `JAMBU_OAUTH_CAPTCHA_REPLAY_BACKEND=redis` uses Redis `SET NX EX` with the
  existing `JAMBU_OAUTH_REDIS_*` connection/prefix settings for distributed
  claims and transparently falls back to SQLite on Redis errors (warning log).
  `status.captcha` reports provider, enabled, scopes, token field, replay
  settings, expected response policy and verifier metadata (`name`, `kind`,
  configured booleans, verify URL/timeout) or `error`.
- **Optional signed edge/CDN headers (`backend/core/edge_auth.py`):** setting
  `JAMBU_OAUTH_EDGE_HMAC_SECRET` (or `..._FILE`) enables HMAC-SHA256
  verification of edge-supplied client IP/timestamp/CAPTCHA-verified headers.
  Canonical signature input is newline-joined `timestamp`, `client_ip`,
  uppercase `method`, `path` and CAPTCHA header value; headers are
  configurable via `JAMBU_OAUTH_EDGE_CLIENT_IP_HEADER`,
  `..._TIMESTAMP_HEADER`, `..._SIGNATURE_HEADER` and `..._CAPTCHA_HEADER`
  (defaults `X-Jambu-Edge-Client-IP`, `X-Jambu-Edge-Timestamp`,
  `X-Jambu-Edge-Signature`, `X-Jambu-Edge-Captcha-Verified`). Timestamps must
  be integer epoch seconds within `JAMBU_OAUTH_EDGE_MAX_SKEW` (default 300,
  allowed 1–3600); malformed/missing/expired/mismatched signatures are
  rejected and fall back to the existing `X-Forwarded-For`/peer behavior.
  Valid signed context makes the edge client IP authoritative for IP throttling
  and CAPTCHA `remoteip`; with `JAMBU_OAUTH_EDGE_CAPTCHA_BYPASS=1`, a signed
  `CAPTCHA verified` header value (`1`/`true`/`yes`/`on`) skips origin CAPTCHA
  verification for that request (no token replay claim). `status.edge_headers`
  reports enabled header names/max skew/bypass or `error` without secrets.
- **Pluggable key/secret providers (`backend/core/key_provider.py`):** signing
  keys and at-rest secrets (TOTP secrets, WebAuthn credential material) use a
  configurable provider (`JAMBU_OAUTH_KEY_PROVIDER` = `local` default,
  `command`, `aws-kms`, or `module:attr`). `local` generates RS256 keys and stores PEM in
  SQLite; when `JAMBU_OAUTH_MASTER_KEY` (32-byte base64/hex) or
  `JAMBU_OAUTH_MASTER_KEY_FILE` is set it encrypts signing keys, TOTP secrets
  and passkey public-key material with AES-256-GCM (random nonce, context as
  AAD, envelope `kp1:local:…`) — legacy plaintext rows remain readable and new
  writes are encrypted; without a master key local storage keeps legacy
  plaintext behavior (`status.key_provider.secret_encryption=false`).
  `command` runs `JAMBU_OAUTH_KEY_PROVIDER_COMMAND` per operation with JSON on
  stdin/stdout (`create_signing_key`, `sign_rs256`, `encrypt`, `decrypt`,
  timeout `JAMBU_OAUTH_KEY_PROVIDER_TIMEOUT`), storing only the provider's
  opaque `key_ref` (never a private key PEM) and provider tag
  (`JAMBU_OAUTH_KEY_PROVIDER_NAME`, default `command`) in
  `oauth_signing_keys.provider`; JWT RS256 signatures are produced through the
  KMS/HSM command. `aws-kms` is a vendor-specific AWS KMS provider using the
  optional `boto3` dependency (`pip install boto3`, also exposed as the `kms`
  optional extra in `pyproject.toml`): clients are created lazily via
  `boto3.client("kms")` using standard AWS credential resolution with optional
  `JAMBU_OAUTH_KEY_PROVIDER_AWS_KMS_REGION` and
  `JAMBU_OAUTH_KEY_PROVIDER_AWS_KMS_ENDPOINT_URL` (VPC endpoint/LocalStack) and
  connect/read timeout `JAMBU_OAUTH_KEY_PROVIDER_TIMEOUT`. Key creation calls
  KMS `CreateKey(KeySpec=RSA_2048, KeyUsage=SIGN_VERIFY)` +
  `GetPublicKey` and stores the KMS key ARN as the opaque `key_ref` (provider
  tag `aws-kms`, default name `aws-kms`); signing calls KMS
  `Sign(MessageType=RAW, SigningAlgorithm=RSASSA_PKCS1_V1_5_SHA_256)`. When
  `JAMBU_OAUTH_KEY_PROVIDER_AWS_KMS_KEY_ID` names a symmetric CMK, TOTP/
  WebAuthn secrets are encrypted/decrypted with KMS `Encrypt`/`Decrypt` using
  `EncryptionContext={"jambu-context": context}` and stored as base64url
  `CiphertextBlob` envelopes `kp1:aws-kms:…`; without that key ID signing
  works but `secret_encryption=false` and encryption operations fail closed
  with `AWS_KMS_KEY_ID` guidance. KMS API errors are wrapped with their error
  code and bounded message (no credentials or payloads); malformed/empty KMS
  responses fail closed. `AwsKmsKeyProvider(client=...)` accepts an injected
  client for tests/custom transports. `module:attr` imports a `KeyProvider`
  factory/class and
  validates required methods. Secret envelopes are tagged `kp1:<provider>:…`
  and decryption fails closed if the active provider differs from the writer;
  switching provider requires `rotate-key` so a new active key is minted
  (retired keys remain in JWKS grace; old tokens continue to validate).
  `status` reports non-secret `key_provider` metadata
  (`name`/`kind`/`secret_encryption`/`previous_master_key_configured`, no
  secrets/commands). **Master-key rotation:** set the new
  `JAMBU_OAUTH_MASTER_KEY` plus `JAMBU_OAUTH_MASTER_KEY_PREVIOUS` (or `_FILE`
  variants); decryption tries current then previous while new encryptions use
  the current key. Run `python -m backend.mcp_oauth_server reencrypt-secrets
  [--dry-run]` (or `reencrypt_oauth_secrets(dry_run=...)`) to decrypt and
  rewrite TOTP secrets, WebAuthn credential keys and local signing-key PEMs
  with the new key (legacy plaintext rows are encrypted; non-local provider
  signing keys are skipped; counts printed); then remove the previous key.
  Password/recovery hashes remain PBKDF2/SHA-256 separately.
- **Identity scope:** built-in local accounts support optional self-signup with
  email-token verification, password reset, TOTP MFA with hashed recovery codes,
  per-account lockout and WebAuthn/passkeys; upstream OIDC federation covers
  enterprise SSO/MFA. Secret protection is pluggable (`local` AES-GCM with a
  master key, `command`/`module` KMS/HSM adapters, or the vendor-specific
  `aws-kms` provider using optional `boto3`): the default local mode is
  unencrypted unless a master key is configured, and `aws-kms` is verified with
  an injected fake KMS client rather than live AWS credentials. Email templates,
  resend and change-email flows plus per-IP signup/reset/change-email throttling
  are built in (SQLite default or optional Redis-compatible fixed-window
  backend with SQLite fallback; forwarded headers trusted only when explicitly
  enabled; Redis backend verified against an in-process RESP2 fake server, not
  a live Redis cluster), plus pluggable CAPTCHA/edge challenge verification for
  login and signup/resend/reset/change-email flows (built-in Turnstile/hCaptcha/
  reCAPTCHA HTTP siteverify and module plugins with hostname/action/min-score
  response policy and single-use replay protection via SQLite or Redis with
  SQLite fallback; verified against a local HTTP mock, not live vendor
  endpoints; optional signed edge/CDN HMAC client-IP and CAPTCHA-bypass headers
  verified in-process; no built-in cloud WAF/CDN rule management; CAPTCHA
  covers password/MFA login, passkey login begin (challenge issuance), upstream
  OIDC start interstitial and optional consent, but not token/revoke/JWKS
  endpoints).
  An env-gated live-service test lane (`tests/test_live_integrations.py` +
  `.github/workflows/live-services.yml`) skips unless live Redis/AWS KMS/CAPTCHA,
  external JWKS/IdP (`JAMBU_LIVE_JWKS_URL`) and S3 Object-Lock WORM
  (`JAMBU_LIVE_S3_WORM_BUCKET`) secrets/vars are configured.
  Master-key rotation is an explicit CLI step rather than automatic background
  re-encryption. Passkeys support
  username-first, discoverable/username-less and conditional-UI login;
  attestation trust (`none`/`if-present`/`required`) is enforced for packed
  x5c chains with CA constraints and format/AAGUID allowlists against a static
  PEM root file, plus offline CRL and OCSP response validation via configured
  bundles (`off`/`if-present`/`required`) and verified FIDO MDS3 metadata
  lookups/allowed-authenticator policy with atomic JSON cache (offline
  fixtures or online HTTPS) and per-registration merging of metadata
  `attestationRootCertificates` into WebAuthn attestation trust roots, but
  there is no live-network MDS3 fetch test against fidoalliance.org, no
  persistence of metadata roots into a global attestation trust store or
  background MDS refresh/alternate URL fallback, and no live network
  OCSP/CRL fetching or OCSP stapling, CRL distribution-point/indirect/delta-CRL
  handling, or format-specific
  attestation-statement verification for formats other than packed (`required`
  rejects those formats); conditional UI depends on browser support. Local
  SQLite remains the metadata store.
  Deployments should keep signup/reset disabled unless email delivery and
  public URL are configured. Multi-tenant deployments can still delegate
  wholly to an external issuer with `JAMBU_MCP_ISSUER` while keeping
  resource-server JWT validation active.

## Environment variables

| Variable | Purpose |
|---|---|
| `JAMBU_MCP_TOKEN` | Static bearer token (unrestricted); also used as stdio/testing credential |
| `JAMBU_MCP_PROFILE` | `core` (default; 12 tools), `full` (all 60), `curated` (59), `developer` (8) |
| `JAMBU_MCP_PUBLIC_URL` | Public origin (Server Card URLs, OAuth metadata, default resource URI) |
| `JAMBU_MCP_RESOURCE_URI` | Canonical OAuth resource/audience URI (default `<public-url>/mcp`) |
| `JAMBU_MCP_ISSUER` / `JAMBU_MCP_AUTH_SERVER` | Companion authorization server issuer identifier |
| `JAMBU_MCP_OAUTH_SECRET` | HMAC secret validating HS256 OAuth JWT access tokens |
| `JAMBU_MCP_OAUTH_JWKS` | Inline JWKS JSON for RS/PS/ES/EdDSA token validation |
| `JAMBU_MCP_OAUTH_JWKS_FILE` | Path to a JWKS JSON document |
| `JAMBU_MCP_OAUTH_JWKS_URI` | Remote JWKS URL (5-minute cache; also used in AS metadata `jwks_uri`) |
| `JAMBU_MCP_OAUTH_SIGNING_KEY` | Optional pinned PEM key for built-in RS256 tokens (disables rotation; otherwise SQLite persistent key) |
| `JAMBU_OAUTH_CLIENTS` | JSON map of pre-registered clients (`redirect_uris`, optional `client_secret`, `scopes`, `client_name`) |
| `JAMBU_OAUTH_USERS` | Bootstrap accounts JSON `{user: password}` or `{user: {password, role}}` (existing users unchanged) |
| `JAMBU_OAUTH_REQUIRE_LOGIN` | `1`/`true` to require login consent even before accounts exist |
| `JAMBU_OAUTH_SESSION_SECRET` | HMAC key for OAuth session cookies (falls back to state/oauth/token secret) |
| `JAMBU_OAUTH_SESSION_TTL` | Session cookie lifetime seconds (default 28800) |
| `JAMBU_OAUTH_KEY_ROTATE_DAYS` | Optional lazy signing-key rotation age in days (0/off default) |
| `JAMBU_OAUTH_KEY_GRACE_DAYS` / `JAMBU_OAUTH_KEY_GRACE_SECONDS` | Retired-key JWKS grace window (default 7 days) |
| `JAMBU_OAUTH_DB` | SQLite path for OAuth codes/refresh/revocations/users/keys (defaults to task/engine DB path) |
| `JAMBU_OAUTH_SUBJECT` | Subject for built-in consent approvals when no accounts exist (default `local-user`) |
| `JAMBU_OAUTH_AUTO_APPROVE` | `1`/`true` to skip the consent form after login in local automation |
| `JAMBU_OAUTH_ALLOW_LOCAL_CIMD` | `1` to allow `http://localhost` CIMD URLs (HTTPS is required by default) |
| `JAMBU_OAUTH_OIDC_ISSUER` | Upstream OIDC issuer URL (enables federation when paired with `CLIENT_ID`) |
| `JAMBU_OAUTH_OIDC_CLIENT_ID` / `JAMBU_OAUTH_OIDC_CLIENT_SECRET` | Upstream OIDC client credentials |
| `JAMBU_OAUTH_OIDC_SCOPES` | Upstream scopes (default `openid profile email`) |
| `JAMBU_OAUTH_OIDC_REDIRECT_URI` | Public callback URI (default `<request origin>/oauth/callback`) |
| `JAMBU_OAUTH_OIDC_TOKEN_AUTH_METHOD` | `client_secret_post` (default) or `client_secret_basic` |
| `JAMBU_OAUTH_OIDC_ALLOWED_DOMAINS` | Comma-separated allowed `email` domains for federated logins |
| `JAMBU_OAUTH_OIDC_ROLE` / `JAMBU_OAUTH_OIDC_LABEL` | Provisioned role (default `user`) / SSO link label |
| `JAMBU_OAUTH_OIDC_AUTHORIZATION_ENDPOINT` / `JAMBU_OAUTH_OIDC_TOKEN_ENDPOINT` / `JAMBU_OAUTH_OIDC_JWKS_URI` | Optional upstream endpoint overrides (skip discovery) |
| `JAMBU_OAUTH_OIDC_STATE_TTL` / `JAMBU_OAUTH_OIDC_HTTP_TIMEOUT` | Pending login TTL (default 600 s) / upstream HTTP timeout (default 5 s) |
| `JAMBU_OAUTH_TOTP_ISSUER` | Issuer/label shown in `otpauth://` enrollment URIs (default `Jambubrowser`) |
| `JAMBU_OAUTH_TOTP_WINDOW` | Accepted TOTP time steps on either side of now (default 1, capped at 5) |
| `JAMBU_OAUTH_MFA_CHALLENGE_TTL` | Pending TOTP login challenge lifetime seconds (default 300) |
| `JAMBU_OAUTH_MFA_MAX_ATTEMPTS` | Wrong OTP attempts before challenge invalidation (default 5) |
| `JAMBU_OAUTH_RECOVERY_CODE_COUNT` | Default recovery codes per generation (default 8, clamped 1–20) |
| `JAMBU_OAUTH_LOGIN_MAX_ATTEMPTS` | Failed password/MFA attempts before account lockout (default 5) |
| `JAMBU_OAUTH_LOGIN_WINDOW_SECONDS` | Failure-count window before reset (default 300) |
| `JAMBU_OAUTH_LOGIN_LOCKOUT_SECONDS` | Account lockout duration after threshold (default 900) |
| `JAMBU_OAUTH_SIGNUP_ENABLED` | `1`/`true` to enable local `/oauth/signup` self-signup (default off) |
| `JAMBU_OAUTH_PASSWORD_RESET_ENABLED` | `1`/`true` to enable `/oauth/forgot` + `/oauth/reset` (default off) |
| `JAMBU_OAUTH_EMAIL_BACKEND` | `console` (explicit dev log) or `smtp` (auto if `JAMBU_OAUTH_SMTP_HOST` set); unset/other when no SMTP => 503 |
| `JAMBU_OAUTH_SMTP_HOST` / `JAMBU_OAUTH_SMTP_PORT` | SMTP server host / port (default 587) |
| `JAMBU_OAUTH_SMTP_USER` / `JAMBU_OAUTH_SMTP_PASSWORD` | Optional SMTP AUTH login credentials |
| `JAMBU_OAUTH_SMTP_FROM` | Sender address (default SMTP user or `no-reply@localhost`) |
| `JAMBU_OAUTH_SMTP_STARTTLS` | `1` default; set `0`/`false`/`no`/`off` to disable STARTTLS |
| `JAMBU_OAUTH_SMTP_TIMEOUT` | SMTP connection timeout seconds (default 10) |
| `JAMBU_OAUTH_EMAIL_LINK_BASE` | Public origin used in emailed verify/reset links (default request origin) |
| `JAMBU_OAUTH_VERIFY_TTL` | Signup verification token lifetime seconds (default 86400) |
| `JAMBU_OAUTH_RESET_TTL` | Password-reset token lifetime seconds (default 1800) |
| `JAMBU_OAUTH_WEBAUTHN_CHALLENGE_TTL` | Passkey registration/login challenge lifetime seconds (default 300) |
| `JAMBU_OAUTH_WEBAUTHN_REQUIRE_UV` | Require user-verification flag on passkeys (default 1; set 0 to allow UV-less keys) |
| `JAMBU_OAUTH_WEBAUTHN_RP_ID` | Passkey relying-party ID (default hostname of request/link origin) |
| `JAMBU_OAUTH_WEBAUTHN_ORIGIN` | Expected WebAuthn origin (default request/link origin) |
| `JAMBU_OAUTH_WEBAUTHN_RP_NAME` | Relying-party display name (default `Jambubrowser`) |
| `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_POLICY` | `none` (default), `if-present`, or `required` attestation trust policy; controls x5c chain validation and creation conveyance (`none` vs `direct`) |
| `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_ROOTS_FILE` | PEM certificate bundle of trusted attestation roots (required for `required`; read/validated when set) |
| `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_FORMATS` | Comma-separated allowed attestation format allowlist (e.g. `packed`) |
| `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_AAGUIDS` | Comma-separated allowed authenticator AAGUID hex allowlist (dashes ignored) |
| `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_REVOCATION_POLICY` | `off` (default), `if-present`, or `required` CRL/OCSP revocation policy for verified attestation chains (`required` needs attestation policy `required`) |
| `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_CRLS_FILE` | PEM bundle of `X509 CRL` blocks or one DER CRL used for attestation revocation checks |
| `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_OCSP_FILE` | PEM bundle of `OCSP RESPONSE` blocks or one DER OCSP response used for attestation revocation checks (at least one of CRLs/OCSP file is required when revocation policy is not `off`) |
| `JAMBU_OAUTH_WEBAUTHN_MDS_POLICY` | FIDO MDS3 policy: `off` (default), `if-present` (allow unknown AAGUIDs), or `required` (AAGUID must resolve to trusted metadata) |
| `JAMBU_OAUTH_WEBAUTHN_MDS_ROOTS_FILE` | PEM bundle of trusted MDS3 BLOB/statement x5c signer roots (required when MDS policy is not `off`) |
| `JAMBU_OAUTH_WEBAUTHN_MDS_TOC_FILE` | Offline signed MDS3 BLOB JWT file (takes precedence over `..._MDS_URL`; falls back to cache if unreadable) |
| `JAMBU_OAUTH_WEBAUTHN_MDS_STATEMENTS_DIR` | Offline directory of `<normalized-aaguid>.jwt` metadata statement JWTs |
| `JAMBU_OAUTH_WEBAUTHN_MDS_URL` | Online MDS3 BLOB URL (`https://` only; default `https://mds3.fidoalliance.org/`) |
| `JAMBU_OAUTH_WEBAUTHN_MDS_CACHE_FILE` | JSON cache path for verified TOC/statements (default `<JAMBU_OAUTH_DB>.mds-cache.json`; omitted for `:memory:`) |
| `JAMBU_OAUTH_WEBAUTHN_MDS_TIMEOUT` | MDS3 HTTP connect/read timeout seconds (default 5.0, range 0.5–30) |
| `JAMBU_OAUTH_WEBAUTHN_MDS_ALLOWED_AAGUIDS` | Optional comma-separated allowed AAGUID allowlist (dashes/case normalized) |
| `JAMBU_OAUTH_WEBAUTHN_MDS_ALLOWED_ATTESTATION_TYPES` | Optional comma-separated FIDO `attestationTypes` allowlist (`basic_full`, `basic_surrogate`, `attca`, `anonca`, or numeric registry values) |
| `JAMBU_OAUTH_KEY_PROVIDER` | `local` (default), `command`, `aws-kms`, or `module:attr` key/secret provider |
| `JAMBU_OAUTH_KEY_PROVIDER_COMMAND` | Command argv for `command` provider (JSON stdin/stdout KMS/HSM adapter) |
| `JAMBU_OAUTH_KEY_PROVIDER_NAME` | Stable provider tag stored with keys/envelopes (default `command`; `aws-kms` for AWS KMS) |
| `JAMBU_OAUTH_KEY_PROVIDER_TIMEOUT` | Command/AWS KMS provider per-operation timeout seconds (default 15) |
| `JAMBU_OAUTH_KEY_PROVIDER_AWS_KMS_REGION` | Optional AWS region for `aws-kms` boto3 client (default boto3/AWS environment resolution) |
| `JAMBU_OAUTH_KEY_PROVIDER_AWS_KMS_ENDPOINT_URL` | Optional custom AWS KMS endpoint URL (VPC endpoint/LocalStack) |
| `JAMBU_OAUTH_KEY_PROVIDER_AWS_KMS_KEY_ID` | Symmetric AWS KMS CMK ID/ARN for secret encryption/decryption; unset keeps signing-only mode (`secret_encryption=false`) |
| `JAMBU_OAUTH_MASTER_KEY` / `JAMBU_OAUTH_MASTER_KEY_FILE` | 32-byte base64/base64url or 64-char hex master key (or file) enabling local AES-256-GCM encryption |
| `JAMBU_OAUTH_MASTER_KEY_PREVIOUS` / `JAMBU_OAUTH_MASTER_KEY_PREVIOUS_FILE` | Optional previous master key for staged rotation decryption (`reencrypt-secrets`) |
| `JAMBU_OAUTH_EMAIL_TEMPLATES` | JSON template overrides `{kind: {subject, body}}` for `verify`/`reset`/`change_email` |
| `JAMBU_OAUTH_EMAIL_TEMPLATES_DIR` | Directory of `<kind>_subject.txt`/`<kind>_body.txt` template overrides (overrides JSON) |
| `JAMBU_OAUTH_EMAIL_CHANGE_TTL` | Email-change confirmation token lifetime seconds (default 3600) |
| `JAMBU_OAUTH_SIGNUP_RATE_LIMIT` / `JAMBU_OAUTH_SIGNUP_RATE_WINDOW` | Per-IP signup + resend request budget (default 10 per 300 s) |
| `JAMBU_OAUTH_RATE_LIMIT_BACKEND` | IP throttle backend: `sqlite` (default) or `redis` (Redis-compatible distributed fixed-window with SQLite fallback) |
| `JAMBU_OAUTH_REDIS_URL` | Redis URL for rate limits: `redis://[user:password@]host:port/[db]` or `rediss://…` (default `redis://127.0.0.1:6379/0`) |
| `JAMBU_OAUTH_REDIS_PREFIX` | Redis key prefix for throttle keys (default `jambu:oauth:ratelimit:`, max 128 printable chars) |
| `JAMBU_OAUTH_REDIS_TIMEOUT` | Redis connect/read timeout seconds (default 1.0, allowed 0.05–30) |
| `JAMBU_OAUTH_CAPTCHA_PROVIDER` | CAPTCHA/edge verifier: `off` (default), `turnstile`, `hcaptcha`, `recaptcha`, or `module:attr` |
| `JAMBU_OAUTH_CAPTCHA_SITE_KEY` | Public widget site key for built-in HTTP CAPTCHA providers |
| `JAMBU_OAUTH_CAPTCHA_SECRET` / `JAMBU_OAUTH_CAPTCHA_SECRET_FILE` | Secret key (or file) for built-in siteverify POSTs; never exposed in status/errors/widgets |
| `JAMBU_OAUTH_CAPTCHA_VERIFY_URL` | Optional HTTPS verify endpoint override (`http://` only with `..._ALLOW_HTTP=1` for local mock/dev) |
| `JAMBU_OAUTH_CAPTCHA_ALLOW_HTTP` | `1`/`true`/`yes`/`on` permits `http://` verify URL override (local mock/dev only) |
| `JAMBU_OAUTH_CAPTCHA_TIMEOUT` | Siteverify connect/read timeout seconds (default 5.0, range 0.5–30) |
| `JAMBU_OAUTH_CAPTCHA_SCOPES` | Comma-separated protected scopes from `login,signup,resend,reset,change_email` plus optional `consent` (default first five) |
| `JAMBU_OAUTH_CAPTCHA_EXPECTED_HOSTNAME` | Optional comma-separated expected siteverify `hostname` allowlist (case/trailing-dot normalized) |
| `JAMBU_OAUTH_CAPTCHA_EXPECTED_ACTION` | Optional expected siteverify `action` exact match (Turnstile widget renders `data-action`) |
| `JAMBU_OAUTH_CAPTCHA_MIN_SCORE` | Optional minimum numeric `score` threshold (0.0–1.0; missing/non-numeric fails) |
| `JAMBU_OAUTH_CAPTCHA_REPLAY_PROTECTION` | Single-use CAPTCHA token replay prevention (default on; set `0`/`false` to disable) |
| `JAMBU_OAUTH_CAPTCHA_REPLAY_BACKEND` | Replay store: `sqlite` (default offline/local) or `redis` (distributed `SET NX EX`, SQLite fallback) |
| `JAMBU_OAUTH_CAPTCHA_REPLAY_TTL` | Replay claim lifetime seconds (default 300, range 1–86400) |
| `JAMBU_OAUTH_RESET_RATE_LIMIT` / `JAMBU_OAUTH_RESET_RATE_WINDOW` | Per-IP forgot/reset request budget (default 10 per 300 s) |
| `JAMBU_OAUTH_EMAIL_CHANGE_RATE_LIMIT` / `JAMBU_OAUTH_EMAIL_CHANGE_RATE_WINDOW` | Per-IP change-email budget (default 5 per 300 s) |
| `JAMBU_OAUTH_PASSKEY_RATE_LIMIT` / `JAMBU_OAUTH_PASSKEY_RATE_WINDOW` | Per-IP passkey login begin/finish budget (default 30 per 300 s) |
| `JAMBU_OAUTH_EDGE_HMAC_SECRET` / `JAMBU_OAUTH_EDGE_HMAC_SECRET_FILE` | Shared HMAC-SHA256 secret (or file) for signed edge/CDN headers; unset disables edge auth |
| `JAMBU_OAUTH_EDGE_CLIENT_IP_HEADER` / `JAMBU_OAUTH_EDGE_TIMESTAMP_HEADER` / `JAMBU_OAUTH_EDGE_SIGNATURE_HEADER` / `JAMBU_OAUTH_EDGE_CAPTCHA_HEADER` | Optional signed edge header names (defaults `X-Jambu-Edge-Client-IP`, `X-Jambu-Edge-Timestamp`, `X-Jambu-Edge-Signature`, `X-Jambu-Edge-Captcha-Verified`) |
| `JAMBU_OAUTH_EDGE_MAX_SKEW` | Allowed edge timestamp skew seconds (default 300, range 1–3600) |
| `JAMBU_OAUTH_EDGE_CAPTCHA_BYPASS` | `1`/`true`/`yes`/`on` lets a validly signed edge CAPTCHA-verified header skip origin CAPTCHA verification |
| `JAMBU_OAUTH_TRUST_FORWARDED_FOR` | `1` to trust first `X-Forwarded-For` as client IP (only behind a trusted proxy) |
| `JAMBU_OAUTH_CODE_TTL` / `JAMBU_OAUTH_ACCESS_TTL` / `JAMBU_OAUTH_REFRESH_TTL` | Token lifetimes in seconds (defaults 120 / 3600 / 30 days) |
| `JAMBU_MCP_STATE_KEY` | HMAC key for MRTR `requestState` (defaults to OAuth secret/token) |
| `JAMBU_MCP_SCOPES` | Comma-separated `scopes_supported` override |
| `JAMBU_MCP_TASK_TOOLS` | Comma-separated tool names that may run as tasks; `none` disables |
| `JAMBU_MCP_TASK_DB` | SQLite path for durable tasks + notification events (defaults to engine DB path) |

## Run it

Standalone (recommended behind a TLS reverse proxy):

```bash
export JAMBU_MCP_TOKEN="$(openssl rand -hex 24)"
export JAMBU_MCP_PUBLIC_URL="https://mcp.example.com"   # card + OAuth metadata + URLs
python -m uvicorn backend.mcp_http:app --host 127.0.0.1 --port 8765
curl -s localhost:8765/.well-known/mcp-server-card.json | jq .tools
curl -s localhost:8765/.well-known/oauth-protected-resource | jq .
```

Mounted in the engine (single port, existing middleware stack):

```bash
JAMBU_MCP_TOKEN=... python -m uvicorn backend.engine:app --port 8001
# MCP endpoint: http://127.0.0.1:8001/mcp/
```

Client configuration (legacy handshake clients, e.g. current SDKs):

```json
{
  "mcpServers": {
    "jambubrowser": {
      "type": "streamable-http",
      "url": "https://mcp.example.com/mcp/",
      "headers": { "Authorization": "Bearer <engine-api-key>" }
    }
  }
}
```

2026-07-28 requests use the same URL and token plus:

```http
Authorization: Bearer <token>
MCP-Protocol-Version: 2026-07-28
Mcp-Method: tools/call
Mcp-Name: check_engine_health
```

with body `params._meta`:

```json
{
  "io.modelcontextprotocol/protocolVersion": "2026-07-28",
  "io.modelcontextprotocol/clientInfo": {"name": "my-client", "version": "1"},
  "io.modelcontextprotocol/clientCapabilities": {}
}
```

## Tool profiles

`JAMBU_MCP_PROFILE` (default `core`):

- `core` — 12 tools; the stable default external-agent contract:
  `browser_session_open`, `browser_session_snapshot`, `browser_session_act`,
  `browser_session_act_batch`, `browser_session_navigate`,
  `browser_session_receipts`, `browser_session_evidence`,
  `browser_session_close`, `browser_task`, `browser_test_flow`,
  `browser_test_plan`, `check_engine_health`.
- `full` — all 60 tools (operator opt-in for the complete research/mesh/browser
  surface).
- `curated` — 59 tools; drops `execute_tool` (arbitrary saved-tool
  execution) so remote callers must opt in explicitly to that capability.
- `developer` — 8 tools; keeps only the high-level browser-testing verbs
  (`browser_task`, `browser_test_*`, `browser_session_run`,
  `browser_export_playwright`, `browser_import_playwright`,
  `check_engine_health`) so an agent pays the smallest selection cost.

Unknown profile values fail closed to `core`. The exact membership lives in
`CURATED_EXCLUDES` / `CORE_TOOLS` / `DEVELOPER_TOOLS` in
`backend/mcp_server.py` (the profile filter; the tools themselves are in
`backend/mcp_tools/`); `tests/test_mcp_docs_generator.py` keeps the counts
above in sync with the registry.

## Discovery / registry

`server.json` is a registry manifest (schema-validated shape) for
publishing to the official MCP Registry. Publishing is **deliberately not
done yet**: it requires a deployed HTTPS endpoint and verification of the
namespace (`io.github.pmaero-byte` via GitHub OAuth, or a domain namespace
via DNS). Until then the card is the discovery surface — and the card is
honest: it lists protocol versions (`2026-07-28`, legacy `2025-11-25`), auth
(including OAuth metadata URLs/scopes), transports, the active profile, and
the tool names.

## Operational notes

- The MCP SDK's `StreamableHTTPSessionManager` may be run only once per
  FastMCP instance, so `backend.mcp_http.reset_session_manager()` exists
  for tests and in-process restarts (it also clears protocol task/subscription
  and OAuth test state). The engine lifespan runs the manager; Starlette does
  not run lifespans of mounted sub-apps itself.
- Requests are stateless (`stateless_http=True`) for legacy and 2026 surfaces.
  Task handles and MRTR state are explicit server-minted handles/opaque tokens,
  not connection state; task records (`mcp_tasks`) and subscription events
  (`mcp_events`) persist in SQLite (`JAMBU_MCP_TASK_DB` or the engine DB path).
  Subscription filters are request-scoped per spec; active SSE streams poll the
  durable event log for cross-worker delivery.
- `/mcp` is exempt from the engine's 30s request timeout (tool calls can
  legitimately run for minutes: audits, mesh inference).
- Latency budget: tool calls proxy to the same engine that hosts them, so
  a remote deployment adds one network hop, nothing else.
- Tests: `tests/test_mcp_2026.py` (39 tests) covers discovery,
  meta/version/header validation (including base64 + `x-mcp-header`),
  structured output, MRTR state integrity, tasks get/update/cancel plus
  durable restart/resume/recovery/event-log cases, resources/subscriptions
  including the MCP Apps UI resource, JWT HS256/RS256/ES256/JWKS/audience/
  issuer/scopes and metadata endpoints. `tests/test_mcp_oauth_server.py`
  (11 tests) covers the built-in authorization server: PKCE consent flow,
  code→MCP bearer use, refresh rotation, revocation, client credentials,
  HS256 signing, CIMD client metadata, JWKS and engine route mounting.
  `tests/test_mcp_remote.py` keeps auth, profiles, Server Card and the legacy
  official-client path green. `tests/test_browser_webmcp.py` (8 tests) covers
  the WebMCP discovery/execution fast path including live Chromium.
  `tests/test_mcp_oauth_multiuser.py` (7 tests) covers login/consent/cookie
  sessions, logout/disable/tamper/expiry, bootstrapped users, key persistence
  across cache/restart simulation, rotation/grace/pruning, auto-rotation,
  pinned-key refusal and CLI admin commands. `tests/test_mcp_oauth_oidc.py`
  (5 tests) runs a local mock OIDC provider (discovery, JWKS, token endpoint
  with PKCE/client-secret checks) and covers SSO login + provisioning +
  token `sub`, idempotent relinking, SSO-only login page, nonce mismatch, state
  replay/expiry, upstream error redirects, token failure 502, domain allowlist,
  disabled federated user, `client_secret_basic`, discovery mismatch/URL
  policy, CLI status redaction and engine route mounting.
  `tests/test_mcp_oauth_totp.py` (6 tests) covers RFC 6238 vectors, TOTP
  enrollment/confirmation/disable/replay-protection lifecycle, schema migration
  from pre-TOTP SQLite tables, CLI enroll/confirm/status/disable, password +
  TOTP consent flow through MCP token use, auto-approve after TOTP, challenge
  parameter binding, expiry/attempt limits, password-change invalidation and
  disabled-user rejection. `tests/test_mcp_oauth_recovery_throttle.py`
  (5 tests) covers salted-hash storage without plaintext, recovery-code
  normalization/single-use/regeneration/clear/password-change invalidation,
  CLI recovery generate/status/clear + unlock, recovery-code login through
  token issuance, password lockout threshold/window/expiry/per-account
  isolation/admin reset, MFA-failure lockout blocking existing and new
  challenges, unlock, and success clearing throttle state.
  `tests/test_mcp_oauth_signup_reset.py` (7 tests) covers disabled-by-default
  routes/links, signup form validation + unconfigured/console/failed email
  backends, SMTP delivery call/headers/STARTTLS/login, pending signup
  hash/token storage without plaintext, token rotation on resend, single-use
  verification, duplicate/collision/expiry handling, verified-account full
  OAuth login → MCP token use, generic forgot-password response, single-use
  reset token validation/replay/expiry, password update + session-epoch
  invalidation, MFA recovery-code/throttle clearing on reset, CLI set-email
  validation/redaction and status flags. `tests/test_mcp_oauth_webauthn.py`
  (14 tests) covers CBOR/COSE/ES256 verification vectors, `none`/`packed`/other
  attestation handling, UP/UV/rpId/origin/challenge checks, sign-counter
  regression and zero-counter handling, `userHandle` binding and discovery
  requirements, registration begin/finish + passkey
  metadata/list/duplicate 409, passkey login assertion → OAuth redirect →
  consent → PKCE token → MCP use, discoverable/username-less login begin/finish
  resolving credentials + userHandle mismatch/unknown-credential/lockout
  behavior, passkey login page/links (username, discoverable button,
  conditional-UI JS) and authenticated management page JS hooks, session
  enforcement/federated rejection/tampered attestation, challenge
  expiry/replay, failed-assertion lockout blocking valid assertions, unlock,
  disabled user, credential DELETE and CLI list/remove + status count.
  Attestation tests cover PEM root parsing, packed x5c trust (`if-present` /
  `required`), untrusted roots, missing roots, self/`none` rejection under
  `required` and acceptance under `if-present`, unsupported-format rejection,
  certificate expiry, CA BasicConstraints/path-length/keyCertSign and
  issuer/subject enforcement, AAGUID/format allowlists, and end-to-end
  `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_*` env policy (direct conveyance, trusted
  storage metadata, untrusted/none/allowlist failures, `if-present` `none`
  success, misconfigured policy/root errors in responses and `status`).
  `test_attestation_crl_revocation_policy` covers PEM/DER/multi-CRL parsing and
  malformed input; trusted chain success under `required`; leaf/intermediate
  revocation rejection (including stale CRLs); stale/future/wrong-signature/
  wrong-issuer CRL coverage failures; `if-present` partial-coverage acceptance;
  invalid policy and missing roots/CRL/policy-pairing validation.
  `test_attestation_revocation_env_enforcement` covers end-to-end
  `REVOCATION_POLICY`/`CRLS_FILE` status counts, persisted metadata flags,
  revoked leaf rejection without storage, missing coverage failures,
  `if-present` partial coverage acceptance, and fail-closed misconfiguration.
  `test_attestation_ocsp_revocation_policy` covers PEM/DER/multi-response OCSP
  parsing and malformed input; trusted chain success with OCSP only; combined
  root CRL + leaf OCSP coverage; delegated responder via included EKU
  certificate/HASH ResponderID; missing cert, missing EKU, wrong issuer,
  expired responder, tampered signature and CertID issuer-mismatch failures;
  revoked rejection under both policies and stale revoked responses;
  UNKNOWN/stale/future GOOD/unsuccessful response non-coverage; `if-present`
  optional acceptance and malformed OCSP bundle failure.
  `test_attestation_ocsp_env_enforcement` covers end-to-end `OCSP_FILE` status
  counts, delegated OCSP registration success/metadata, revoked response
  rejection without storage, missing coverage, malformed bundle and missing
  revocation source fail-closed behavior.
  `tests/test_mcp_oauth_mds.py` (5 tests) covers MDS3 offline lookup metadata
  fields/cache persistence, cached statement/TOC fallback after files vanish,
  online mocked fetch + cache fallback, allowlist/attestation-type/policy
  enforcement, verification failures (tampered signatures, missing x5c,
  `alg=none`, untrusted roots, expired `nextUpdate`, bad hash lengths/mismatch,
  statement AAGUID mismatch, tampered statement, non-HTTPS URL, rollback,
  corrupt cache, missing TOC/statement, invalid base64/DER/non-list
  attestationRootCertificates), end-to-end OAuth registration
  policy/allowlist/status/config-error behavior with cache creation, and
  metadata-root attestation trust (packed x5c chain verified against
  MDS metadata roots with no configured roots file, untrusted chain rejection,
  and no-roots fail-closed behavior).
  `tests/test_mcp_oauth_key_provider.py` (8 tests) covers local
  AES-256-GCM encrypt/decrypt + context/wrong-key/validation failures, local
  RSA key create/sign/verify, master-key at-rest encryption of signing keys/
  TOTP/passkey material + passkey login/token issuance/CLI status, legacy
  plaintext compatibility after enabling a master key, fake `command` KMS
  plugin end-to-end (KMS-held private key, opaque key_ref stored, RS256 token
  issuance/validation, rotation + JWKS grace, encrypted TOTP/passkey),
  `aws-kms` provider unit coverage (KMS CreateKey/GetPublicKey/Sign request
  parameters, RSA JWK derivation and signature verification, Encrypt/Decrypt
  context binding and envelope encoding, missing encryption-key mode, wrapped
  KMS error code, malformed responses, missing operation, optional `boto3`
  client factory config and missing-dependency/client-init errors), `aws-kms`
  end-to-end through the OAuth server (TOTP/passkey at-rest encryption,
  client-credentials token issuance/validation, provider metadata, `rotate-key`
  rotation + JWKS grace, CLI status), `module:attr` plugin loading and invalid
  provider configuration errors, and master-key rotation/re-encryption tooling
  (previous-key decrypt, dry-run vs actual rewrite of TOTP/passkey/signing-key
  envelopes, CLI dry-run, old-key rejection, post-rotation passkey/token
  functionality, missing-key/non-local errors). `tests/test_mcp_oauth_captcha.py`
  (12 tests) covers built-in Turnstile/hCaptcha/reCAPTCHA widget escaping and
  siteverify POST body/remoteip/success parsing against a local HTTP mock,
  secret-file/env/timeout/HTTPS-allow-http config validation, malformed
  JSON/HTTP 500/error status/wrong-secret behavior, hostname/action/score
  response policy validation and env errors (including fail-closed missing/
  mismatched/invalid fields and Turnstile data-action), module verifier plugin
  loading/factory/dict-success/policy/render/status/missing-method failures,
  login `/oauth/authorize` and MFA widget coverage with login POST missing/
  bad/valid tokens and replay rejection, passkey page widget/JS/conditional-UI
  suppression + JSON begin captcha_required/captcha_failed/valid/replay and
  per-IP passkey begin/finish 429 rate limiting (ability to issue challenges
  gated before finish), upstream OIDC `/oauth/oidc/start`
  GET interstitial/POST missing/bad/valid/replay tokens with no state before
  CAPTCHA and optional `consent` scope page widget + approve POST enforcement,
  SQLite replay single-use/expiry/disable and Redis replay `SET NX EX` +
  fallback behavior, all five protected OAuth HTTP forms/widgets/POST failures/
  valid tokens (form, generic field and header), scope subset behavior, plugin
  HTTP flow with policy enforcement, and misconfiguration/backend-failure
  fail-closed 503 behavior with no signup token created or secret leakage.
  `tests/test_mcp_oauth_edge_auth.py` (2 tests) covers HMAC canonical signature
  validation (header tampering, method/path/secret mismatch, skew boundaries,
  custom header names, env/file config/errors) and full OAuth edge flow:
  signed client IP overrides spoofed `X-Forwarded-For` for throttle buckets and
  CAPTCHA `remoteip`, signed CAPTCHA-verified bypass skips origin verification,
  invalid/expired/wrong-captcha signatures fail closed, and non-bypass mode
  still requires origin tokens; `status.edge_headers` never leaks secrets.
  `tests/test_live_integrations.py` (5 tests) skips unless each live target is
  configured: `JAMBU_LIVE_REDIS_URL`; a symmetric `JAMBU_LIVE_AWS_KMS_KEY_ID`
  + boto3 (optional AWS env/endpoint); `JAMBU_LIVE_CAPTCHA_PROVIDER`/`SITE_KEY`/
  `SECRET` (+ optional `..._VALID_TOKEN` and response-policy env);
  `JAMBU_LIVE_JWKS_URL` (+ optional `ISSUER`/`AUDIENCE`/`ALGORITHMS`/
  `ACTOR_TOKEN`, verifies fetch + persistent cache file reuse across
  simulated restarts and optional token claims); and `JAMBU_LIVE_S3_WORM_BUCKET`
  (+ optional prefix/region/endpoint/Object-Lock mode/retention, verifies
  ObjectLockMode/RetainUntilDate/checksum/metadata, archive+attempt records,
  WORM verification/status, idempotent re-seal and conflict refusal). When
  enabled it exercises live Redis check/claim_once, live AWS KMS RSA
  key create/sign + symmetric encrypt/decrypt/context mismatch (best-effort
  7-day key deletion), live CAPTCHA siteverify invalid-token rejection (plus
  valid token when provided), external JWKS and real S3 Object Lock. `.github/workflows/live-services.yml` runs
  this lane on PR/dispatch with `--noconftest` (and backend-core deps) plus
  secrets/vars and skips tests when unset.
  `tests/test_mcp_oauth_email_abuse.py` (8 tests) covers per-IP
  signup/reset/change-email limits + 429/Retry-After + window reset + per-IP
  isolation + untrusted X-Forwarded-For ignoring, Redis backend protocol and
  URL configuration (shared state across two backend instances, hashed keys,
  fixed-window expiry/PTTL Retry-After, AUTH username/password forms, SELECT
  DB, rediss/TLS metadata, credential-free descriptions, invalid URL/timeout/
  prefix errors, unreachable connection hiding password), HTTP throttling for
  all scopes over a fake RESP2 Redis server with window expiry and zero SQLite
  usage, Redis failure fallback to SQLite with warning/status counters and
  secret-free errors, and invalid backend/Redis URL fallback behavior, custom
  email templates via JSON/directory/fallback, resend verification
  rotation/single-use/generic silence, change-email auth
  validation/duplicate/unchanged/rate limit/token hashing/single-use
  confirmation/expiry/delivery cleanup/federated/disabled rejection.
