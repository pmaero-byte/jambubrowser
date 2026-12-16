# Remote MCP — Streamable HTTP, MCP 2026-07-28 and OAuth 2.1 binding

`backend/mcp_server.py` is the stdio server for local installs (Claude
Desktop, Cursor). `backend/mcp_http.py` exposes the same **58 tools** over
**Streamable HTTP** with token/OAuth auth, plus cacheable MCP resources, the
official Tasks extension and the **2026-07-28 protocol revision**.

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

Auth accepts:

- `Authorization: Bearer <key>` — an engine API key
  (`POST /api-keys/create`), the static `JAMBU_MCP_TOKEN`, or a signed OAuth
  access token (HS256 JWT with RFC 8707 audience binding); or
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
  io.modelcontextprotocol/serverInfo`, `instructions`, `ttlMs` and `cacheScope`.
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
  a backwards-compatible text block. Unknown tools and malformed
  `arguments` are JSON-RPC `-32602`; **input validation and execution failures
  are tool execution errors** (`isError: true` inside a normal result).
- Resources/prompts lists and `resources/read` are cacheable (`ttlMs` +
  `cacheScope: "public"|"private"`), deterministic and sorted.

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

`subscriptions/listen` opens an SSE response stream. The first message is
`notifications/subscriptions/acknowledged` with only the notification types
the server supports (`toolsListChanged`, `resourcesListChanged`,
`resourceSubscriptions`; unsupported filters are omitted). Every notification
carries `_meta.io.modelcontextprotocol/subscriptionId` = the listen request ID.
`backend.mcp_protocol.publish_resource_updated(uri)` and
`publish_tools_list_changed()` push to matching subscriptions. Keep-alive
comments are emitted on quiet streams.

### OAuth 2.1 resource-server binding

- **RFC 9728**: protected-resource metadata (resource canonical URI,
  `authorization_servers`, `scopes_supported`, bearer header method) at the
  well-known paths above; 401 challenges include
  `resource_metadata="…"` and a `scope`.
- **RFC 8707**: signed access tokens must carry an `aud` matching this server's
  canonical resource URI (`JAMBU_MCP_RESOURCE_URI`, default
  `<public-url>/mcp`). Wrong audience is rejected at the auth gate.
- **RFC 9207**: `backend.mcp_oauth.validate_authorization_response()` validates
  a companion authorization server's `iss` parameter by exact string
  (including required-presence when advertised); AS metadata advertises
  `authorization_response_iss_parameter_supported: true`.
- **CIMD**: AS metadata advertises `client_id_metadata_document_supported:
  true` (no Dynamic Client Registration required).
- **Scope step-up**: JWT `scope` claims gate methods (`mcp:read` for discovery/
  lists/reads/subscriptions, `mcp:tools` for tool calls/tasks, `mcp:execute`
  additionally for `execute_tool`). Missing scopes return 403
  `insufficient_scope` with the challenged scope and metadata URL.

The repository does not mint tokens or run an authorization server; set
`JAMBU_MCP_OAUTH_SECRET` and point clients at a companion issuer (or use the
configured `JAMBU_MCP_ISSUER` metadata) to validate HS256 JWTs.

## Environment variables

| Variable | Purpose |
|---|---|
| `JAMBU_MCP_TOKEN` | Static bearer token (unrestricted); also used as stdio/testing credential |
| `JAMBU_MCP_PROFILE` | `full` (default), `curated`, `developer` |
| `JAMBU_MCP_PUBLIC_URL` | Public origin (Server Card URLs, OAuth metadata, default resource URI) |
| `JAMBU_MCP_RESOURCE_URI` | Canonical OAuth resource/audience URI (default `<public-url>/mcp`) |
| `JAMBU_MCP_ISSUER` / `JAMBU_MCP_AUTH_SERVER` | Companion authorization server issuer identifier |
| `JAMBU_MCP_OAUTH_SECRET` | HS256 secret validating OAuth JWT access tokens |
| `JAMBU_MCP_STATE_KEY` | HMAC key for MRTR `requestState` (defaults to OAuth secret/token) |
| `JAMBU_MCP_SCOPES` | Comma-separated `scopes_supported` override |
| `JAMBU_MCP_TASK_TOOLS` | Comma-separated tool names that may run as tasks; `none` disables |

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

`JAMBU_MCP_PROFILE` (default `full`):

- `full` — all 58 tools.
- `curated` — 57 tools; drops `execute_tool` (arbitrary saved-tool
  execution) so remote callers must opt in explicitly to that capability.
  Curated also keeps the surface compact for better tool selection.
- `developer` — 8 tools; keeps only the high-level browser-testing verbs
  (`browser_task`, `browser_test_*`, `browser_session_run`,
  `browser_export_playwright`, `browser_import_playwright`,
  `check_engine_health`) so an agent pays the smallest selection cost.

The exact membership lives in `CURATED_EXCLUDES` / `DEVELOPER_TOOLS` in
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
  state). The engine lifespan runs the manager; Starlette does not run
  lifespans of mounted sub-apps itself.
- Requests are stateless (`stateless_http=True`) for legacy and 2026 surfaces.
  Task handles and MRTR state are explicit server-minted handles/opaque tokens,
  not connection state; task storage is in-process with TTL metadata.
- `/mcp` is exempt from the engine's 30s request timeout (tool calls can
  legitimately run for minutes: audits, mesh inference).
- Latency budget: tool calls proxy to the same engine that hosts them, so
  a remote deployment adds one network hop, nothing else.
- Tests: `tests/test_mcp_2026.py` covers discovery, meta/version/header
  validation (including base64 + `x-mcp-header`), structured output, MRTR
  state integrity, tasks get/update/cancel, resources/subscriptions, JWT
  audience/issuer/scopes and metadata endpoints. `tests/test_mcp_remote.py`
  keeps auth, profiles, Server Card and the legacy official-client path green.
