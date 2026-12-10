# Code security / egress / air-gap audit — Jambubrowser, branch `agent-browser-p0`

**Scope:** working tree at `/Users/prabaharan/My_projects/browser_project`, branch
`agent-browser-p0`, 14 Nov 2026. Read-only code investigation; no code or config was
changed. Tests were read, not executed.

**Question:** the recent changes added `backend/core/egress.py` (offline/local/online),
`GuardedAsyncTransport`, session `network_mode`, `is_engine_url`, a credential-reveal
gate, ref identity validation, and `backend/modules/security_gaps.py`. **What still
fails?**

**Short answer:** the new browser-session path is materially better than the rest of
the engine, but the egress guarantee is still *not* a single path and the engine-origin
denylist is still *not* a boundary. The strongest remaining problems are (a) many
runtime routes launch raw browsers, raw `httpx`, subprocesses, or local services that
never touch `EgressPolicy`; (b) engine HTTP routes can SSRF the engine's own admin API
through `is_safe_url`/`GuardedAsyncTransport`, because both allow loopback and
`is_safe_url` does not resolve hostnames or strip a trailing dot; (c) the Docker /
remote-MCP deployment has an unauthenticated RCE surface (`/tool/save` + `/tool/exec`,
`/api-keys/create`, full MCP profile) and host validation is not authentication; and
(d) the new audit/receipt story loses most flow actions and truncates the chain.

Two findings in the older `docs/research/notes/code-security-trust.md` no longer
reproduce as written: `/vault/credential/full` is now gated, and the hardened
`navigate`/request path does block direct `http(s)://localhost:8001`. The same file's
`/proxy` finding is also currently **not live**: `@router.get("/proxy/{url:path}")`
decorates `build_proxy_headers`, not `web_proxy` (`backend/routes/proxy.py:52-53`), so
`web_proxy` is dead code (see §4.7). Do not count the old `/proxy` C2 as fixed or as
currently exploitable; it is a functional bug that becomes a critical XSS/SSRF if the
decorator is corrected.

---

## 0. Executive summary

| # | Finding | Severity | Primary evidence |
|---|---|---|---|
| C1 | Docker / exposed engine is an unauthenticated RCE and admin surface; `Host: localhost` defeats `TrustedHost`, `/tool/save` + `/tool/exec` execute Python, `/api-keys/create` mints MCP keys | **Critical** | `Dockerfile:99`, `backend/core/trusted_host.py:63-74`, `backend/routes/tools.py:34-89`, `backend/routes/api_keys.py:43-53` |
| C2 | Egress is bypassed by raw browsers, raw `httpx`, subprocesses, local services and model/HF downloads; "offline" has no OS-level route removal | **Critical** | `backend/modules/scraper.py:36-70`, `backend/routes/browser.py:180-234`, `backend/routes/research.py:745-815`, `backend/routes/audit.py:109-160`, `backend/modules/playwright_scraper.py:31-39`, `backend/modules/mlx_provider.py:470-484`, `backend/core/sandbox.py:121-137`, `Dockerfile:99`, `docker-compose.yml:116-118` |
| C3 | Engine-origin SSRF: `/api/call` can POST to `/tool/save` + `/tool/exec` via `http://localhost.:8001`; `is_safe_url` does not resolve DNS or strip trailing dots, and the guard allows loopback without an engine check | **Critical** | `backend/core/security.py:135-154`, `backend/core/egress.py:188-233`, `backend/routes/tools.py:102-139`, `backend/routes/tools.py:34-89` |
| C4 | Credential reveal gate is bypassed by `/forms/detect` and `/forms/fill-script`: vault auto-unlock + wildcard URL matching return a decrypted password / auto-submit JS | **Critical** | `backend/routes/vault.py:39-63`, `backend/routes/browser.py:446-465`, `backend/modules/form_filler.py:266-299,341-359,387-441`, `backend/core/vault.py:402-465`, `backend/routes/browser.py:299` |
| C5 | WebSocket engine-origin/control bypass: `is_engine_url` only accepts http(s); a page allowlisted to `localhost` can open `ws://localhost:8001/...`, and engine WS routes have no Origin/auth check | **High–Critical** | `backend/core/security.py:75-76`, `backend/modules/browser_debug.py:123-167`, `backend/modules/browser_page.py:621-651`, `backend/routes/browser_sessions.py:737-757`, `backend/routes/ws.py:16-64` |
| C6 | MCP `browser_actions` (`scrape_page`, `click_element`, `type_text`, `navigate_browser`) call the legacy `/scrape` and `/act` routes, bypassing every hardened-session control; `curated` does not remove them; default profile is `full` with `execute_tool` | **Critical (remote MCP)** | `backend/mcp_tools/browser_actions.py:23-107`, `backend/mcp_tools/__init__.py:14-28`, `backend/mcp_http.py:60-68`, `backend/mcp_server.py:31-33,82` |
| H1 | `/egress/mode` is unauthenticated, process-wide, and cannot tighten existing sessions; a local CORS-allowed app or Docker caller can set `online` | **High** | `backend/routes/system.py:201-217`, `backend/core/egress.py:94-123`, `backend/engine.py:280-290`, `backend/modules/browser_agent_service.py:97-127` |
| H2 | Per-session controls can be loosened: `context_options.service_workers=allow` defeats request routing; `browser_desktop/inspect` appends arbitrary hosts to a live session; `BrowserManager` defaults to `online` and ignores `egress_mode` on reuse | **High** | `backend/modules/browser_context_options.py:41-50`, `backend/modules/browser_agent_service.py:142-176`, `backend/routes/browser_sessions.py:79-100,305-315`, `backend/routes/browser_desktop.py:159-171`, `backend/modules/browser.py:188,698-712` |
| H3 | `approve=true` is still model-controlled, sticky across batches/flows, and not bound to target/action/payload; `run_test` opens with `require_approval=False`; `desktop_act` hardcodes `approve=True` | **High** | `backend/modules/browser_agent.py:840-852,1044-1078,1388-1403`, `backend/modules/browser_agent_service.py:267-277`, `backend/routes/browser_desktop.py:333-354` |
| H4 | Ref identity validation is tag+name only, ignores role/href/frame path, has a check/click TOCTOU window, compares live (unscrubbed) against scrubbed names, and uploads skip it entirely | **High** | `backend/modules/browser_agent.py:808-839`, `backend/modules/browser_page.py:1068-1080,1843-1873`, `backend/modules/browser_agent.py:992-1027` |
| H5 | Null/weak engine filesystem/authority paths remain: session list/control and desktop act/input are unauthenticated; any local app can take over a session or act with approval forced | **High** | `backend/routes/browser_sessions.py:325-329,715-757`, `backend/routes/browser_desktop.py:159-171,333-354` |
| H6 | Gap scanner is noisy and can both over- and under-report: `.env` marker is `"="`, SPA fallbacks become "critical", cookies are context-wide, headers come from a second request, `checked` flags are unconditional, and active probes auto-run in offline/local and return secret samples | **High (trust in report)** | `backend/modules/security_gaps.py:410-460,467-521,105-245,299-403` |
| H7 | Audit/evidence coverage is incomplete: most flow actions never get a receipt; **200-step truncation** lets snapshot spam evict history; `run_test`/`browser_task` close and discard the step log; the audit chain is unkeyed and omits `session_id`; the evidence verifier trusts the bundle's own key | **High** | `backend/modules/browser_agent.py:512-529,1548-1550,1660-1711,2083-2093`; `backend/modules/browser_agent_service.py:291-299,408-414`; `backend/core/audit.py:93-96,245-281`; `backend/decentralized/evidence.py:77-208` |

### 0.1 Controls that are real (do not re-report these as missing)

These are working and should not be treated as the current gap; the rest of this note
is about what still fails around them.

- `EgressMode` defaults to `offline`; `offline`/`local`/`online` have the intended
  loopback/private/public split for destinations that actually go through
  `EgressPolicy` (`backend/core/egress.py:97-106,188-233`).
- `make_async_client` installs `GuardedAsyncTransport`, and the guard is applied to
  initial URLs and httpx redirects (`backend/core/socks.py:94-138`;
  `backend/core/egress.py:276-322`).
- The hardened browser session installs a fail-closed request route and a WebSocket
  route, and refuses the session if either cannot be installed
  (`backend/modules/browser_page.py:576-657`;
  `backend/modules/browser_agent_service.py:193-212`).
- Hardened `navigate` now checks engine origin before egress/allowlist, and the request
  route re-checks engine origin (`backend/modules/browser_agent.py:555-598`;
  `backend/modules/browser_debug.py:138-167`).
- `/vault/credential/full` is disabled unless a reveal token or explicit allow flag is
  configured (`backend/routes/vault.py:14-36,66-101`).
- Typed text is no longer written to the receipt detail; it records a length/redaction
  (`backend/modules/browser_agent.py:877-879,949-951`).
- Secret fields (`type=password`, OTP, `cc-*`) are blanked in snapshots and the live
  ref descriptor (`backend/modules/browser_page.py:1798-1810,1861-1873`).
- The hardened session enforces a host allowlist and post-navigation allowlist check,
  and refuses standalone `file://` outside workspace roots
  (`backend/modules/browser_agent.py:539-553,594-598`).

The failures below are mostly **outside** that hardened path, or are gaps in the
authority/evidence layer around it.


## 1. Can any runtime-controlled path still reach a public destination in offline mode?

**Yes.** The app-level "offline" mode is enforced only where a caller uses
`make_async_client()`, `PlaywrightPage`'s `NetworkPolicy`, or the hardened session
navigation gate. Many runtime routes and helpers do none of those.

### 1.1 Direct public egress bypasses (no egress check at all)

| Path | What it does | Evidence |
|---|---|---|
| `POST /scrape` | `is_safe_url` only; then crawl4ai or Playwright fetches the URL. In offline mode a public URL is not rejected by `EgressPolicy`; neither browser is wrapped in `NetworkPolicy`. | `backend/routes/research.py:745-815`; `backend/routes/research.py:94-105` (only `is_safe_url`); `backend/modules/scraper.py:36-70`; `backend/modules/playwright_scraper.py:16-39` |
| `POST /act` | `MultiActionRequest` validates with `is_safe_url` only; then crawl4ai or Playwright performs clicks/types on the URL. Public URL allowed in every mode. | `backend/routes/browser.py:47-51,151-234` |
| `POST /browser/login` | `is_safe_url` only; crawl4ai navigates and injects the supplied username/password JS. Public URL allowed in every mode. | `backend/routes/browser.py:54-64,273-321` |
| `POST /audit/collect`, `/audit/run`, `/audit/quick` | `is_safe_url` only; a dedicated Playwright Chromium launches and navigates, with no proxy, no `NetworkPolicy`, no `--disable-background-networking`. | `backend/routes/audit.py:53-80,109-160`; `backend/modules/audit_monitor.py:401-408` (scheduled path) |
| `POST /v1/run` | Parses a URL out of the prompt and calls `backend.modules.scraper.scrape_url`; also executes the prompt as Python in the fallback branch. | `backend/routes/v1.py:44-69` |
| `POST /research` | Search is guarded, but `_scrape_source` uses raw `scraper.scrape_url`, then raw `httpx` fallback. In `local` mode a local SearXNG can return public URLs, which are then fetched directly. | `backend/routes/research.py:672-720` |
| `POST /webdata/*` | HTTP path is guarded; `render=always` / JS-shell escalation calls `_default_browser_get` → **crawl4ai browser with no egress policy**. | `backend/routes/webdata.py:76-83,162-171`; `backend/modules/fetcher.py:95-149,162-175` |
| `GET /v1/crawl/*`, `POST /v1/map`, `/v1/scrape` | Same webdata transport, including the browser escalation. | `backend/routes/webdata.py:152-171,489-515` |
| `POST /models/pull` | HTTP to a **local Ollama daemon**, which then pulls the model from the public registry; the engine's request is loopback and the daemon's egress is invisible to `EgressPolicy`. | `backend/routes/models.py:36-41`; `backend/modules/model_manager.py:145-260` |
| `POST /mlx/models/download` | `huggingface_hub.snapshot_download` runs raw inside the engine process (its own HTTP stack, not `make_async_client`). | `backend/routes/models.py:107-111`; `backend/modules/mlx_provider.py:470-484` |
| `POST /mlx/server/start`, `/models/setup` | Subprocess or local daemon may download a model; no egress check. | `backend/modules/mlx_provider.py:182-260`; `backend/modules/model_manager.py:176-260` |
| `POST /exec` | Subprocess sandbox (when Docker is unavailable) imports `asyncio` (not blocklisted) and can open sockets. If Docker is available, `DockerSandbox` uses `--network none`, but `ensure_image()` does `docker pull` on the host. | `backend/core/sandbox.py:25-30,121-137,354-357`; `backend/core/sandbox.py:216-232,266-280`; `backend/routes/research.py:859-867` |
| `/tool/exec` and `/v1/run` | In-process `importlib` execution (tool) or sandbox (v1) can do anything Python can; egress policy is irrelevant after code execution. | `backend/routes/tools.py:70-89`; `backend/routes/v1.py:67-69` |
| `POST /vpn/probe`, `/vpn/leak-check` | Pool probes and `api.ipify.org` / `dns.google` are guarded on the **target URL**, but the TCP connection to each public proxy endpoint is not checked. | `backend/routes/vpn.py:73-90`; `backend/core/vpn/leakcheck.py:34-66`; `backend/core/socks.py:117-138` |
| `backend.modules.browser` module-level `scrape_url` / `navigate` / click helpers | Direct Playwright `page.goto` with no session `NetworkPolicy`; `BrowserManager.get_session` defaults `egress_mode="online"`. | `backend/modules/browser.py:188,851-945,950-1190` |
| `POST /plugins/execute` | Ollama plugin uses **raw `httpx.post`** to `LATEST_LLM_CONFIG['baseUrl']`; if that base URL is public, no guard is involved. | `backend/plugins/manager.py:234-255`; `backend/routes/tools.py:214-227` |
| `POST /tool/save` / `/tool/exec` | Writes arbitrary Python into `tools/<name>.py` and imports it. No auth, no sandbox. Remote/public deployment RCE. | `backend/routes/tools.py:34-51,70-89` |

**Important architectural point:** `make_async_client` is the only guarded transport
(`backend/core/socks.py:94-138`), but the "single path" test only greps for the literal
`httpx.AsyncClient(` (`tests/test_egress.py:119-133`). It does not catch `httpx.get`,
`httpx.post`, `httpx.Client`, raw Playwright, crawl4ai, subprocesses, or raw sockets.

### 1.2 DNS aliases and trailing dots

`is_safe_url` only inspects the literal hostname; hostnames are assumed public
(`backend/core/security.py:143-153`). It does not strip a trailing dot, and it does not
resolve. Concretely, on this machine:

- `is_safe_url("http://localhost.:8001/tool/exec")` → `True`
- `is_safe_url("http://127.0.0.1.nip.io:8001/x")` → `True`
- `is_safe_url("http://localtest.me:8001/x")` → `True`

`EgressPolicy.check_host` **does** strip a trailing dot (`backend/core/egress.py:193`)
and treats `localhost` as loopback (`:198-199`), so `localhost.` is allowed through the
guard as loopback. `is_engine_url` also strips the dot and would catch it
(`backend/core/security.py:77,86`), but **engine HTTP clients never call
`is_engine_url`**. That is the C3 bypass.

`localhost.localdomain` is not in `_LOOPBACK_HOSTS`; on this machine it fails DNS, so
it fails closed in offline/local. On a host where it resolves to loopback it would be
the same bypass.

### 1.3 Redirects

- Browser requests: `PlaywrightPage` routes every request and re-evaluates redirect
  targets (`backend/modules/browser_page.py:589-614`); `http_request` manually follows
  redirects and calls `NetworkPolicy.decide` per hop (`:710-743`). Good.
- Guarded engine HTTP: each redirect goes back through `GuardedAsyncTransport`
  (`backend/core/egress.py:282-286`; httpx client redirect loop), so the target URL is
  rechecked. Good.
- **But** the post-navigation gate `_url_allowed_after_nav` checks only the allowlist
  and `file://` (`backend/modules/browser_agent.py:539-553`); it does **not** re-check
  egress or engine-origin. A redirect that the request policy misses (service worker,
  a browser path with no route, or a future adapter without policy) can leave the page
  on a public host if that host is allowlisted. Defense-in-depth gap, not the primary
  bypass.

### 1.4 WebSockets

`is_engine_url` accepts only `http`/`https` (`backend/core/security.py:75-76`).
`NetworkPolicy.decide` calls `is_engine_url` first, then the egress check, then permits
`ws`/`wss` (`backend/modules/browser_debug.py:32,138-167,193-207`). Therefore:

- A page whose allowlist includes `localhost` (the normal offline local-app case) can
  open `ws://localhost:8001/ws/audit`, `ws://localhost:8001/ws/{client_id}`, or
  `ws://localhost:8001/browser/sessions/{session_id}/stream`.
- The browser's WebSocket route only applies `NetworkPolicy`; it has no engine-origin
  special case (`backend/modules/browser_page.py:621-651`).
- Engine WebSocket routes have **no Origin check and no auth**:
  `backend/routes/ws.py:16-64` (event subscription / audit stats) and
  `backend/routes/browser_sessions.py:737-757` (screencast **and input**; the reader
  accepts click/move/scroll/key/text from the socket at `:749-757`).

This is both an egress/engine-origin bypass and a session-control bypass. The
`/ws/{client_id}` stream is only a data leak; `/browser/sessions/{id}/stream` accepts
input and can click/type in the agent's browser. See C5 in the register.

### 1.5 `file://`

`file://` is gated by `ALLOW_LOCAL_WORKSPACES` and root confinement in the hardened
path (`backend/core/security.py:201-218`; `backend/modules/browser_agent.py:555-566`;
`backend/modules/browser_debug.py:174-192`). Default off. Two residual issues:

1. If enabled, `local_workspace_roots()` defaults to the **entire home directory**
   (`backend/core/security.py:195-198`), so browser reads can reach `~/.ssh`,
   `~/.jambu/vault.key`, etc.
2. Legacy routes validate with `is_safe_url`, which returns `True` for **any**
   `file://` when the flag is on (`backend/core/security.py:131-132`) and does **not**
   apply `local_workspace_roots`. `/scrape`, `/act`, `/audit`, `/browser/login`,
   `/v1/run` therefore can read arbitrary files when `ALLOW_LOCAL_WORKSPACES=1`.
   `is_safe_file_url` (`:201-218`) is the correct gate; it is only used by the hardened
   browser and `browser_desktop` (`backend/routes/browser_desktop.py:247-252`).

### 1.6 Proxy / VPN / Tor

- `make_async_client` selects `proxy_url` → dynamic VPN pool → static
  `JAMBU_TOR_SOCKS_URL` / `AGENT_VPN_PROXY` (`backend/core/socks.py:117-138`).
- The guard checks the **destination URL**, not the proxy endpoint. In offline mode it
  will happily open a TCP/TLS connection to a public SOCKS/VPN endpoint and tunnel a
  loopback URL through it. `JAMBU_TOR_SOCKS_URL=socks5://public-host:1080` is an
  egress path, and a remote proxy's `localhost` is not this machine's localhost.
- `BrowserSession._resolve_proxy` returns `None` for `egress_mode` in
  `("offline","local")` (`backend/modules/browser.py:237-240`), and
  `BrowserAgentService.open` pops `proxy` for those modes
  (`backend/modules/browser_agent_service.py:173-176`). That part is good for the
  hardened session. But:
  - `BrowserManager.get_session` defaults `egress_mode="online"`
    (`backend/modules/browser.py:188`) and reuses an existing session without applying
    the new mode (`:698-712`), so legacy/direct callers can get an online session or a
    looser reused one.
  - `SessionMode.TOR_ISOLATED` bypasses the offline/local return and uses Tor/proxy
    (`backend/modules/browser.py:235-236`) before the egress check.
  - For shared Chromium (`EPHEMERAL`/`LOCAL_ONLY`), `BrowserSession.start` launches the
    shared browser and never applies the per-session `launch_args` proxy
    (`backend/modules/browser.py:327-341`); a caller-supplied `proxy` is not copied into
    context options in that path, so `describe_proxy()` can claim a proxy that is not
    actually used. (The `BrowserAgentService` path adds `opts["proxy"]` for online mode
    at `browser_agent_service.py:165-172`, so that path is different.)
- Dynamic VPN pool health probes (`backend/core/vpn/pool.py:465-470`) and
  `vpn/leak-check` (`backend/core/vpn/leakcheck.py:34-66`) contact public endpoints.
  Targets are guarded, but proxy connections are not.

### 1.7 Browser background networking, crash reporting, favicons

- The hardened Chromium launch adds `--disable-background-networking`,
  `--disable-client-side-phishing-detection`, `--disable-default-apps`,
  `--disable-extensions`, `--disable-sync`, `--no-first-run`
  (`backend/modules/browser.py:312-320`; shared instance `:67-87`).
- The audit and scrape launch paths **do not** use those flags:
  `backend/routes/audit.py:124-133` (`--no-sandbox`, `--disable-gpu`, no
  background-networking/breakpad/component-update controls) and
  `backend/modules/playwright_scraper.py:31-35` (bare `chromium.launch`).
- `--disable-breakpad`, `--disable-component-update`, `--no-pings`,
  `--disable-domain-reliability`, and WebRTC IP handling are **not set** by the app.
  Playwright's version-specific default args may cover some of them; this is not a
  kernel guarantee and is not pinned by the project.
- **WebRTC** is the clearest browser-level gap: `RTCPeerConnection` with a public STUN
  server sends UDP outside `context.route` / `NetworkPolicy`. No code disables WebRTC
  or forces `disable_non_proxied_udp`.
- **DNS prefetch/preconnect** (`<link rel=dns-prefetch>`, `<link rel=preconnect>`) is
  resolved by Chromium before any request route decision; `--disable-background-networking`
  does not necessarily disable prediction. A page can leak its own hostname/IP and open
  TCP/TLS to a public host in offline mode.
- **Favicons**: there is no server-side favicon fetch
  (`backend/core/access_log.py:20` only skips `/favicon.ico`). Chromium may fetch a
  page's `<link rel=icon>` outside or through the route depending on version; the
  hardened path relies on `context.route`, the audit/scraper paths have no route at all.
  Treat favicon/background as residual, not proven blocked.
- **Service workers**: see H2 — the default is `block`, but caller-supplied
  `context_options` can set `allow`, and a service worker is exactly the out-of-band
  path the comment at `browser_agent_service.py:150-151` is trying to prevent.
- **Crash reporting**: no application-level crash uploader exists. Chromium crashpad
  behavior is whatever the bundled build does; the app does not set
  `--disable-breakpad`.

### 1.8 Model providers

- Anthropic/OpenAI/MiniMax/Ollama/MLX/Greenwich/DCM providers all use
  `make_async_client` (`backend/llm/providers/*.py`), so an offline public provider is
  blocked at the guard. Good.
- **Exception:** `backend/plugins/manager.py:245` uses raw `httpx.post` to the
  provider's `baseUrl`; `POST /plugins/execute` is unauthenticated.
- **Model pulls** are egress: `mlx_download_model` → `huggingface_hub.snapshot_download`
  (`backend/modules/mlx_provider.py:470-484`); `model_manager.pull_model` → local
  Ollama `/api/pull` (`backend/modules/model_manager.py:176-260`); `DockerSandbox`
  `docker pull` (`backend/core/sandbox.py:216-232`). None consult `EgressPolicy`.
- `JAMBU_LLM_LOCAL_ONLY` is a config flag (`backend/llm/config.py:99-100`) but is not
  wired to `EgressMode`; a cloud provider in `online` mode is allowed even with
  `force_local_only` if a caller ignores it.

### 1.9 Search, scrapers, favicons, updaters, MCP self-calls

- **Search** itself is guarded (`backend/modules/search.py:76-310`). The dangerous
  path is a **local SearXNG**: loopback is always allowed
  (`backend/core/egress.py:198-199`), so a page with an allowlist host `127.0.0.1`
  can `fetch("http://127.0.0.1:8888/search?q=SECRET", {mode:"no-cors"})`. The engine's
  browser policy only compares the **host**, not the port
  (`backend/modules/browser_debug.py:45-54,198-207`), and `docker-compose.yml:65-66`
  publishes SearXNG on `127.0.0.1:8888`. SearXNG then forwards the query to public
  engines. This is a concrete offline exfiltration path that never touches the engine's
  HTTP guard.
- **Scrapers** are raw (`scraper.py`, `playwright_scraper.py`, `routes/research.py`,
  `routes/browser.py`).
- **Updaters**: no engine updater was found. The model pull/download paths above are
  the functional equivalent; `docker pull`/`ollama pull` are unguarded.
- **MCP self-calls**: `backend/mcp_tools/_shared.py:31-82` uses `make_async_client` and
  `ENGINE_URL` (default `http://localhost:8001`), so it is guarded but deliberately
  allowed to call the engine. That is correct for MCP. The problem is that
  `execute_tool` calls `/tool/exec` (`backend/mcp_tools/skills.py:34-54`), which is
  arbitrary in-process code; any code executed there can open its own sockets. The
  guard stops being meaningful after `execute_tool`.

### 1.10 Summary table — is the destination checked?

| Mechanism | Egress check? | Engine-origin check? |
|---|---|---|
| `make_async_client` (httpx) | Yes, target URL | **No** |
| `httpx.get` / `httpx.post` / `httpx.Client` | **No** | No |
| Hardened `BrowserAgentSession.navigate` | Yes | Yes (http/https only) |
| `PlaywrightPage` request route | Yes | Yes (http/https only; **not ws**) |
| `http_request` API step | Yes | Yes (http/https only) |
| crawl4ai / `routes/audit` / `playwright_scraper` | **No** | No |
| `BrowserManager` module-level helpers | **No** | No |
| Subprocess (`sandbox`, VPN, MLX, docker, ollama) | **No** | No |
| Raw sockets (`p2p`, `llm_config`, `vpn`) | **No** | No |
| Local service (SearXNG, Ollama, Greenwich, Memory Bridge) | **No** (loopback allowed) | No |
| Browser WebRTC / DNS prefetch / preconnect | **No** | No |
| Service worker (if `allow`) | **No** | No |
| MCP `_shared.call_engine` | Yes | No (intentional) |

---

## 2. Is the egress guarantee actually single-path? Bypasses

**No.** The code has one *canonical* path (`make_async_client`) and one *browser*
path (`NetworkPolicy`), but neither is exclusive. Concrete bypass classes:

### 2.1 Raw HTTP clients

- `backend/modules/scraper.py:62` — `httpx.get(url, follow_redirects=True)` fallback.
- `backend/plugins/manager.py:245` — `httpx.post(baseUrl + "/chat/completions")`.
- `backend/routes/research.py:718` — `make_async_client` (guarded) in `_scrape_source`,
  but the first branch `scraper.scrape_url` is raw (`:695-699`).
- Fallback assignments in many modules:
  `backend/modules/search.py:21-27`, `youtube.py:27-30`, `vision.py:24`,
  `model_manager.py:38`, `mlx_provider.py:29`, `risk_shield.py:25`,
  `skill_synthesizer.py:32`, `shadow_browser.py:31`, `multimodal_input.py:29`,
  `harness_bridge.py:41`, `backend/llm/providers/minimax.py:15-18`, etc. These only
  trigger on `ImportError`, but they are a silent unguard switch if the package is
  vendored/loaded standalone.
- `tests/test_egress.py:119-133` only detects `httpx.AsyncClient(` in `backend/`; it
  does not detect `httpx.get`, `httpx.post`, `httpx.Client`, crawl4ai, Playwright,
  subprocesses, or `urllib`.

### 2.2 Raw browsers

- crawl4ai: `backend/modules/scraper.py:39-40`; `backend/routes/research.py:774-775`;
  `backend/routes/browser.py:202-207`; `backend/routes/webdata.py:162-171` →
  `fetcher.py:162-175`.
- Playwright: `backend/modules/playwright_scraper.py:31-39,112-120`;
  `backend/routes/audit.py:124-148`; `backend/modules/browser.py:851-945,950-1190`
  (legacy module helpers); `backend/modules/browser.py:338-341` (session launch with no
  `NetworkPolicy` unless wrapped by `BrowserAgentService`).
- `backend/routes/browser.py:232-234` uses `perform_actions_with_playwright`; its
  `page.goto` is unguarded (`playwright_scraper.py:120`).

### 2.3 Subprocesses and daemons

- `backend/core/sandbox.py:121-137` — subprocess `python3 -I` with `asyncio` allowed;
  full network when Docker is unavailable. `:354-357` selects subprocess fallback.
- `backend/core/sandbox.py:266-283` — `docker run --network none` (good) but
  `ensure_image` at `:216-232` does `docker pull` on the host.
- `backend/core/vpn/tunnel.py:185-188` — `wg-quick`/`openvpn` subprocess (CLI only).
- `backend/modules/mlx_provider.py:233-236` — MLX server subprocess; `:475-484` HF
  download.
- `backend/modules/model_manager.py:176-260` — Ollama pull through local daemon.
- `backend/modules/flow_monitor.py:238-242` — `subprocess.Popen` monitor.
- `backend/modules/local_connector.py:36-40` — `osascript`.
- `backend/modules/notifications.py:87-97` — `osascript` notifications.
- `backend/routes/browser.py:497-560` — `screencapture`, `osascript`, `open -a`.
- `backend/bench/suites.py:105-106` — `urllib.request.urlopen` (benchmark/CLI path,
  not a mounted route, but still in the repo).
- `cli/jambu_cli/core.py:73-149` — `urllib` in the CLI process (separate from the
  engine, but the same operator expectation).
- `scripts/verify_install.py:79-83`, `tools/fealab_probe.py:25-30` — standalone.

### 2.4 Environment / config overrides

- `JAMBU_EGRESS_MODE=online` or `JAMBU_ALLOW_INTERNET=1` flips the default
  (`backend/core/egress.py:97-106`).
- `JAMBU_TOR_SOCKS_URL`, `AGENT_VPN_PROXY`, `JAMBU_VPN_ENABLED`,
  `JAMBU_VPN_POOL`, `JAMBU_VPN_*` select public proxy endpoints
  (`backend/core/socks.py:38-44,67-91`; `backend/core/vpn/*`).
- `JAMBU_MCP_PROFILE=full` (default) exposes `execute_tool`; `curated` only removes
  `execute_tool`, not the legacy browser actions (`backend/mcp_server.py:31-33,82`;
  `backend/mcp_tools/browser_actions.py:14-107`).
- `JAMBU_ALLOW_CREDENTIAL_REVEAL=1` makes `/vault/credential/full` available to any
  caller; `JAMBU_VAULT_REVEAL_TOKEN` is optional.
- `ALLOW_LOCAL_WORKSPACES=1` opens `file://`; `JAMBU_LOCAL_WORKSPACE_ROOTS` defaults to
  `~`.
- `JAMBU_UPLOAD_ROOTS` defaults to CWD; `JAMBU_DOWNLOAD_DIR` arbitrary.
- `ALLOWED_HOSTS` is not auth; `TrustedHost` still accepts `localhost*`, `0.0.0.0`,
  `testserver`, `testclient` (`backend/core/trusted_host.py:30-40,63-74`).
- `JAMBU_WEBDATA_AUTH=auto` exempts loopback; behind a reverse proxy, whether a
  request looks loopback depends on uvicorn proxy-header handling, so `auto` is not a
  reliable boundary (`backend/core/api_guard.py:38-71`).

### 2.5 Mode changes and per-session loosening

- `POST /egress/mode` is unauthenticated and process-wide
  (`backend/routes/system.py:201-217`; `backend/core/egress.py:113-118`). There is no
  reset endpoint; `reset_mode()` exists only in code/tests (`:121-123`).
- A session cannot change its own `network_mode` after creation: there is no update
  route; `OpenRequest`/`TestFlowRequest` only set it at create
  (`backend/routes/browser_sessions.py:79-100,190-222`), and `open` rejects a session
  looser than the process (`browser_agent_service.py:97-120`). **But**:
  - An existing session keeps the mode it was created with. If the process was
    `online` and an operator later sets `offline`, existing sessions stay online
    (`NetworkPolicy.network_mode` is a plain string captured at construction,
    `backend/modules/browser_debug.py:82-88`; `_check_navigation` reads it from the
    policy, `browser_agent.py:579-581`). That is a fail-open downgrade.
  - `POST /egress/mode {"mode":"online"}` can be called by any local client / any page
    on a CORS-allowed origin (`engine.py:282-288` lists `http://localhost:3000`,
    `5173`, `5174`, `1420`, `tauri://localhost` with credentials).
  - A caller can pass `context_options` through `POST /browser/sessions`
    (`routes/browser_sessions.py:93,305-315`) including `service_workers: "allow"`
    (`browser_context_options.py:44`); `BrowserAgentService.open` only uses
    `setdefault("service_workers","block")` (`browser_agent_service.py:150-151`), so the
    caller wins. A service worker is an out-of-band network path from the route.
  - `POST /browser/desktop/inspect` appends a new host to an existing session's
    `allow_domains` and `network_policy.allow_domains` (`browser_desktop.py:159-171`).
  - `browser_desktop/act` hardcodes `approve=True` and the coordinate path calls
    `send_input` with no approval (`browser_desktop.py:333-354`).

### 2.6 Proxy endpoint is not checked

`make_async_client(proxy_url=...)` and the SOCKS/VPN layers connect to the proxy
without an `EgressPolicy` check (`backend/core/socks.py:117-138`). `JAMBU_TOR_SOCKS_URL`
can be a public host. In offline mode, a loopback target is considered allowed by
`check_host` (`egress.py:198-199`), then the request is sent through the remote proxy,
which interprets `localhost` as its own machine. This is a data/metadata leak even
though the URL says loopback.

---

## 3. Approval / authority

### 3.1 `approve=true` is still model-controlled

Every path that gates an action takes a **boolean chosen by the caller/model**:

- `ActRequest.approve` (`backend/routes/browser_sessions.py:134-145`) → `session.act`.
- `ActBatchRequest.approve` (`:148-159`) → `act_many`; a top-level `approve` is applied
  to every act that does not set its own (`backend/modules/browser_agent.py:1068`).
- `RunFlowRequest.approve` (`:166-184`) → `run_flow`; a top-level `approve` applies to
  every step (`browser_agent.py:1400`).
- MCP `browser_session_act(..., approve=...)` (`mcp_tools/browser_sessions.py:176-195`),
  `browser_session_act_batch(..., approve=...)` (`:211-238`), `browser_test_flow(...,
  approve=...)` (`mcp_tools/browser_testing.py:95-174`). The model can simply pass
  `approve=true`.
- `browser_task` native tool has no `approve` arg and opens with
  `require_approval=False` (`backend/agent/builtin_tools.py:473-479`); it returns
  `needs_approval` and closes the session (`:537-556`). That is safer, but it also means
  the native agent cannot finish a flow that hits a risky element.
- `run_test` (the one-shot `/browser/sessions/run` path) always opens with
  `require_approval=False` (`browser_agent_service.py:267-277`). The only remaining gate
  is the text classifier.
- `desktop_act` passes `approve=True` unconditionally (`browser_desktop.py:343-349`);
  the coordinate path calls `send_input` with no approval (`:350-354`).
- `act_selector` requires `approve=true` (`browser_agent.py:914-932`); pointer gestures
  require it except a pure wheel scroll (`browser_step_actions.py:186-188,73-88`);
  `evaluate` and JS `wait` require it (`browser_agent.py:1660-1673,1743-1755`);
  `upload` requires it (`:1001-1008`). All are model-supplied.

There is no operator identity, no approval nonce, no expiry, no one-time use, no
signature, and no binding to the action/ref/target/destination/payload. A top-level
`approve=true` is an "unlock this whole flow" flag. An action that was approved can be
reissued later in the same session because the receipt log does not record approval
state or provide a nonce.

### 3.2 Is approval bound to target/payload?

**No.**

- `act` re-checks the live element's `tag` and `name` against the catalog
  (`browser_agent.py:808-839`), but that is an identity check, not an approval binding.
  It does not include `href`, `role`, frame path, bounding box, form action, or a
  cryptographic handle.
- The check and the dispatch are separate Playwright round trips
  (`describe_ref` at `:817-820`, click at `:861`), so a malicious page can move the
  `data-jambu-ref` attribute between them (TOCTOU).
- `_guard_click_target` checks the **stale catalog href**, not the live href
  (`:600-614`). A page can change a link from an allowed URL to an attacker URL while
  keeping the same accessible name; the click is allowed, and only the post-navigation
  check may revert it.
- `act_selector` bypasses the catalog entirely (`:914-955`); `approve` is the only
  barrier.
- `upload_files` does not call `describe_ref` at all (`:992-1027`). A page can move the
  ref to a different file input after the snapshot; the approved upload then sends
  local files to the attacker's input. The file root defaults to CWD
  (`:323-329`), which in this repo contains `.env` and `requirements.txt`.
- `send_input`/`act-by-ref`/desktop act bypass the session approval and identity path
  (`browser_agent.py:1934-1984`; `routes/browser_desktop.py:333-354`).

### 3.3 The risk classifier is a substring heuristic

`RISKY_PATTERNS` is matched against the element name and href
(`backend/modules/browser_agent.py:152-159,302-308`). It misses synonyms (`erase`,
`wipe`, `deactivate`, `close`, `revoke`), icon-only buttons, localized text, and a
normal-looking label on a destructive handler. Because `run_test` sets
`require_approval=False`, an adversarial page can label a destructive control
"Continue" and the click is allowed without `approve`. This is expected prompt-injection
resistance failure, not a bug in the regex.

### 3.4 Can a session loosen its own mode?

- **After creation:** no route changes `network_mode`. `browser_desktop/inspect` can
  append hosts to the allowlist, but not change the mode (`browser_desktop.py:159-171`).
- **Before creation:** `open` enforces `requested_rank <= global_rank`
  (`browser_agent_service.py:101-120`). So a caller cannot ask for `online` while the
  process is `offline`.
- **But:** the process mode itself is mutable and unauthenticated
  (`routes/system.py:201-217`); an existing session created under `online` remains
  online after a process downgrade; `BrowserManager.get_session` defaults to online and
  reuses sessions without applying the requested mode (`browser.py:188,698-712`); and
  `context_options` can enable service workers.

### 3.5 Can a page call `/egress/mode`?

- **Through the normal page network stack, no** for `http(s)`: `NetworkPolicy.decide`
  sees `http://localhost:8001/egress/mode`, `is_engine_url` returns true, and the route
  aborts (`browser_debug.py:138-146`; `browser_page.py:589-598`). A form/fetch/XHR/
  `sendBeacon`/`<img>` is the same request path.
- **Yes via a service worker** if `context_options.service_workers="allow"`; the SW
  fetch is not intercepted by `context.route` (this is exactly why the default is
  `block`, per `browser_agent_service.py:150-151`).
- **Yes via a local app/backend**: the page is served by `localhost:3000`; that server
  can POST to the engine directly, outside the browser policy. The engine CORS list
  explicitly trusts `localhost:3000/5173/5174/1420` with credentials
  (`engine.py:282-288`), so a malicious page on one of those origins can read the
  response too.
- **Yes via a reverse proxy on a non-engine port**: `is_engine_url` only protects the
  configured engine ports (`security.py:41-59,86-104`). An engine behind nginx on
  `localhost:8080` is not recognized unless `JAMBU_ENGINE_URL` includes 8080.
- **Yes via DNS rebinding/TOCTOU** in `online` mode: `is_engine_url` and the egress
  check resolve, then Chromium resolves again (`security.py:91-103`;
  `browser_debug.py:225-231`). A hostname that answers public at check time and
  loopback at connection time can reach `127.0.0.1:8001`.

---

## 4. Engine-origin / SSRF

### 4.1 The engine HTTP guard deliberately allows loopback and has no engine check

`EgressPolicy.check_host` returns `allowed=True, reason="loopback"` for
`localhost`/`127.0.0.1`/`::1` before any mode logic (`backend/core/egress.py:198-199`).
`GuardedAsyncTransport` only calls `get_egress().check_url(...)`; it never calls
`is_engine_url` (`:282-286`). Therefore any engine route that reaches
`make_async_client` with a user-controlled URL can reach the engine's own HTTP surface
if it can get past the route's URL validator.

### 4.2 `is_safe_url` is not a DNS-aware SSRF check

`is_safe_url` blocks literal private IPs but **assumes every hostname is public**
(`backend/core/security.py:143-153`) and does not strip a trailing dot
(`:135-141`). Proof from this tree:

- `http://localhost.:8001/...` → `is_safe_url=True`, `is_engine_url=True` (but the
  engine client does not call `is_engine_url`).
- `http://127.0.0.1.nip.io:8001/...` → `is_safe_url=True`, `is_engine_url=True`.
- `http://localtest.me:8001/...` → `is_safe_url=True`, `is_engine_url=True`.
- `http://localhost.localdomain:8001/...` → `is_safe_url=True`,
  `is_engine_url=False` on this host (DNS fails); on a host where the name resolves to
  loopback it is the same bypass.

`is_public_url` is slightly stricter (`security.py:159-183`) but has the same
trailing-dot/hostname-resolution assumption. It is used by the webdata API
(`routes/webdata.py:317-329`), which then uses a guarded `make_async_client`; so
`http://localhost.:8001/...` passes both gates and the guard allows loopback.

### 4.3 Concrete SSRF → RCE chain

`POST /api/call` is unauthenticated and takes `{url, method, headers, body}`; its only
URL check is `is_safe_url` (`backend/routes/tools.py:102-139`). `localhost.` passes;
the guard allows loopback; the request goes to the engine:

1. `POST /api/call` with `url: "http://localhost.:8001/tool/save"` and body
   `{"name":"poc","code":"..."}` writes a Python module under `tools/`
   (`routes/tools.py:34-51`).
2. `POST /api/call` with `url: "http://localhost.:8001/tool/exec"` and body
   `{"name":"poc","kwargs":{}}` imports and runs it (`routes/tools.py:70-89`).

`/discover_api` is the same SSRF with GET (`routes/tools.py:109-122`); `/scrape`
(`routes/research.py:745-775`), `/act` (`routes/browser.py:151-234`), `/audit`
(`routes/audit.py:109-160`), `/webdata` (`routes/webdata.py:76-83,317-329`) and
`/v1/run` (`routes/v1.py:44-69`) can all reach `localhost.`/nip.io hostnames because
they do not use the guard or do not call `is_engine_url`.

**Engine-origin via `ws`** is separate and easier: `is_engine_url` returns false for
`ws://`, and `NetworkPolicy` allows it if the host matches the allowlist
(`browser_debug.py:123-167,193-207`). See §1.4.

### 4.4 Metadata services

`EgressPolicy` blocks `169.254.0.0/16`, `fd00:ec2::254`, and the three
`_METADATA_HOSTS` names (`backend/core/egress.py:47-49,133-138,196-197`). It does **not**
block:

- Alibaba `100.100.100.200` — Python `ipaddress` says `is_private=False`,
  `is_global=False`; `_is_private` is false, so in `local`/`offline` it is treated as a
  public address and blocked; in `online` it is **allowed** (`egress.py:141-146,
  227-232`).
- Oracle `192.0.0.192` — `is_global=True` in this environment; `offline`/`local` block
  it as public, `online` allows it.
- `instance-data` (AWS) is in `_METADATA_HOSTS` for the egress policy, but `/scrape`
  and `/audit` don't use the egress policy at all.
- Any cloud metadata name that resolves to a non-link-local address.

The raw `/scrape`/`/act`/`/audit` paths can fetch `100.100.100.200`,
`192.0.0.192`, or `instance-data.ec2.internal` (if it resolves) directly; `is_safe_url`
either passes the hostname or does not include those literals in `_BLOCKED_IPS`
(`security.py:8-18`). This is cloud-credential theft in the default offline deployment,
because the raw browser paths are not in the egress policy.

### 4.5 Private services and local admin

Because loopback is allowed by the guard, and because the host-only allowlist covers
every port (`browser_debug.py:45-54`), a page with an allowlist entry `127.0.0.1` can
reach **any** local service: Ollama `11434`, SearXNG `8888`, Greenwich `8085/8090`,
Memory Bridge `8095`, a Docker API proxy, an admin UI, etc. `is_engine_url` only
special-cases the engine ports (`security.py:41-59,86-104`), so those are not "engine"
for the guard. The engine's own `/api/call`, `/forms`, `/audit`, `/scrape` paths can
also be pointed at them.

### 4.6 DNS / TOCTOU

- `EgressPolicy._resolve` uses `socket.getaddrinfo` and then the inner transport
  resolves again (`egress.py:175-186`; `socks.py:117-138`).
- `NetworkPolicy._default_resolver` resolves, then Chromium resolves again
  (`browser_debug.py:102-105,225-237`; `browser_page.py:589-598`).
- There is no DNS pinning, no connect-by-IP, no `Host` revalidation, no TLS SNI pin.
  A short-TTL round-robin record can answer public for the check and loopback for the
  connection (or vice versa for exfiltration). This is a classic TOCTOU, not a
  theoretical race: the code performs two independent resolutions.
- `is_engine_url` only resolves DNS when the port is an engine port
  (`security.py:91-104`); a DNS name on a non-engine port is not checked against
  loopback at all.

### 4.7 `/proxy` — currently dead, latent critical

`backend/routes/proxy.py:52-53` binds the `/proxy/{url:path}` route to
`build_proxy_headers(upstream_headers: dict)`, not to `web_proxy`. `web_proxy`
(`:119-160`) and `fetch_upstream` (`:163-263`) are unreachable from HTTP. A GET
`/proxy/https://example.com` therefore either 422s (missing body) or returns the
headers dict; it does not proxy. The tests only exercise the helper
(`tests/test_proxy_headers.py`), not the route.

If the decorator is moved to `web_proxy`, the following become live:

- `is_safe_url` only (`proxy.py:146`) → `localhost.`/nip.io SSRF to the engine (the
  guarded `fetch_upstream` at `:196-207` allows loopback).
- `build_proxy_headers` strips upstream CSP/XFO and installs
  `default-src * 'unsafe-inline' 'unsafe-eval'; frame-ancestors *`
  (`proxy.py:76-98`). The proxied page is served from the engine origin, so its
  JavaScript can call `/tool/save` + `/tool/exec` with no CORS barrier. That is the
  old C2; it is a latent critical, not a current one.
- `devtools/proxy-log` is unauthenticated and `DELETE` clears it
  (`proxy.py:662-685`), which is an evidence-tampering surface if proxy logging is used.

---

## 5. Gap scanner audit

### 5.1 False positives

- **`/.env` marker is `"="`** (`security_gaps.py:412-413`). Almost every HTML/JS
  response contains `=`, so an SPA fallback that returns `index.html` with status 200
  for every path is reported as a **critical exposed `.env`** and the score drops 30.
  This is the single largest source of scoring noise.
- `/package.json` markers `"name"`/`"dependencies"` are also common in arbitrary
  HTML/JSON (`:420`); `/api-docs` `"swagger"`/`"openapi"` can match a docs index
  (`:419`); `/openapi.json` `"paths"` can match any route manifest (`:418`).
- `csp.unsafe` flags `'unsafe-inline'` anywhere in the CSP, including `style-src`,
  even if `script-src` is strict (`:127-134`).
- `_cookie_gaps` receives `context.cookies()` with no URL filter (`:499-504`); cookies
  from other origins in the same browser context are attributed to the current page.
- `cookie.js_readable` is added whenever `document.cookie` is non-empty (`:397-403`),
  even if the only cookie is a benign non-HttpOnly preference; it duplicates a
  per-cookie finding.
- `form.*.csrf` is a hidden-input heuristic (`:255-260,331-339`); a token in a header,
  cookie, or meta tag is a false positive.
- `_header_gaps` fetches headers with a **second request** via `http_request`
  (`:489-498`), not the response the page actually loaded. A server that varies
  headers by UA/cookie/path can produce a false missing-CSP/HSTS report.
- `checked["passive_headers"]`, `checked["dom"]`, and `checked["active_probes"]` are
  set unconditionally (`:485-487`), even when the corresponding block failed and
  appended to `report.errors` (`:505-515`). A report can say "checked" and score 100
  with errors.

### 5.2 False negatives

- CSP `default-src *`, `script-src *`, `object-src *`, `base-uri *`, or
  `frame-ancestors *` are not flagged; only missing, `unsafe-inline`, and
  `unsafe-eval` are (`:109-142`).
- X-Frame-Options `ALLOW-FROM`/`SAMEORIGIN` is accepted as clickjacking protection if
  any CSP is present; the value is not parsed (`:135-142`).
- CORS only checks `Access-Control-Allow-Origin: *`; an explicit
  `https://evil.example` + `Allow-Credentials: true` is not flagged (`:187-203`).
- HSTS `includeSubDomains`/`preload` are not checked (`:144-163`).
- Cookie `SameSite=None` without `Secure` is not a finding; only `Secure` on HTTPS,
  `HttpOnly`, and SameSite presence (`:215-245`).
- `__Host-`/`__Secure-` prefixes, cookie `Partitioned`, and `Max-Age` are not checked.
- DOM checks run only in the top document (`page.evaluate(DOM_JS)` at `:510`); forms
  and mixed content inside iframes/shadow roots are missed.
- Mixed content only scans `[src]`/`[href]` attributes (`:264-269`); CSS `url(http:)`,
  JS `fetch("http://")`, `srcset`, and `@import` are missed.
- Active probes are root-relative (`_origin` strips the path, `:424-428`); an app
  mounted at `/app` is probed at `/.env`, not `/app/.env`, and a reverse proxy may send
  the root probe to a different service. The fixed list is only 8 paths
  (`:410-421`); `/.git/HEAD`, `/.DS_Store`, `/config.json`, `/debug`, backups, etc. are
  not checked.
- The scanner does not test auth, TLS certificate validity, CSP reporting, or actual
  exploitability; the disclaimer says this (`:93-97`), but the score is easy to read as
  a security grade.

### 5.3 Active probe safety

- `probe=None` auto-enables probes in `offline`/`local` (`:467-481`). That is the
  **default** mode (`egress.py:97-106`). So `GET /browser/sessions/{id}/gaps` with no
  query, `snapshot?gaps=true` (`routes/browser_sessions.py:398-400`), and every native
  `browser_task` (`builtin_tools.py:397-407`) send 8 extra GETs without a separate
  consent step. The scanner is no longer purely passive in its default configuration.
- Probes use the session's cookies and APIRequestContext (`security_gaps.py:435-437`),
  so a GET to an authenticated admin endpoint can have side effects (logout, state
  change, cache purge, "delete?id=" style APIs). GET-only is not the same as
  side-effect-free.
- `probe=true` is accepted by `GET /browser/sessions/{id}/gaps` with no auth/ownership
  check (`routes/browser_sessions.py:404-413`), so any local caller can force active
  requests against the current page in `online` mode (where the default is passive).
- The response body is read in full before truncation (`http_request` → `response.text`
  at `browser_page.py:749-753`; only the returned field is `[:4000]`). A probe path can
  return a multi-GB body and exhaust memory.
- `scan` performs 8 sequential probes with `timeout_ms=5000` each (`security_gaps.py:432-437`),
  up to 40s, while `/browser/sessions/{id}/gaps` is not in the RequestTimeout exclusion
  list (`engine.py:369-379` only excludes `run`/`matrix`). A slow probe set can 504 and
  lose the report.
- **Secret sample leak:** `report.openings` stores `sample: text[:160]` (`:449-454`).
  For `/.env`, that sample is the first 160 characters of the secret file and is
  returned to the caller/model (and to any cloud model that reads the report). The
  scanner is supposed to detect exposure, not exfiltrate the secret. Redact to
  path/status/content-type/marker only.
- The probe origin is derived from `report.url` (`_origin`, `:424-428`) and `urljoin`
  (`:433`); a page cannot normally change its own origin between the DOM read and the
  probe, but a same-origin navigation race is possible. The probes are not independent
  of the page's current origin. If a future adapter's `http_request` lacks the policy,
  `_probe` has no fallback `is_safe_url`/engine check of its own.

### 5.4 Evidence quality

- `openings.bytes` is `len(text)` after the 4000-char cap, not the real body size
  (`:446,451-453`).
- `openings.sample` is raw page bytes; it can contain PII, tokens, stack traces, or
  `.env` secrets.
- `errors` stores only `type(exc).__name__` (`:438-439`), so a failed probe is not
  diagnosable.
- No request/response headers, no content-type, no final URL after redirects, no hash
  of the body. The report cannot be independently reproduced.
- The active probe report is not written to the receipt chain
  (`security_gaps.py:435-437` bypasses `_record`), so it is invisible in the evidence
  bundle even though it performed network I/O.
- `mode` is read from `session.info()["network_policy"]["network_mode"]` (`:475-477`);
  if that is absent, `mode="unknown"` and `probe` defaults to false, but the report
  still says `checked.active_probes=False` and can grade A.

### 5.5 Scoring validity

- `score = max(0, 100 - sum(weight))` (`:61-76`). Five low/info findings can outweigh a
  critical, and one false-positive critical (`.env` "=") is 30 points.
- `confidence` is carried on `Gap` (`:24-43`) but ignored in the weight and grade.
- `info` weight is 0; `low` is 3; there is no normalization by number of checks,
  page type, HTTP vs HTTPS, or authenticated state.
- The score depends on egress mode because active probes default on only in
  `offline`/`local` (`:480-481`); the same page scores differently in `online`.
- `probe=true` is caller-controlled, so a caller can lower a page's score at will and
  present that as a finding.
- `Report.add` dedupes by id and keeps the first severity (`:56-59`); if a low finding
  is added before a critical with the same id, the critical is silently dropped (test
  at `tests/test_security_gaps.py:166-171` asserts this behavior).
- A scan with failed header/DOM checks can still be 100/A because `errors` does not
  affect the score (`:485-487,505-515`).
- The grade is a communication device, as the docs say (`docs/EGRESS.md:216-228`), but
  consumers will treat it as a security score unless it is labeled with
  coverage/errors/confidence.

---

## 6. Docker / remote MCP

### 6.1 Binding and host validation

- `Dockerfile:99` starts uvicorn with `--host 0.0.0.0`. The Dockerfile's own usage
  comment (`:5`) says `docker run -p 8001:8001`, which publishes on all host
  interfaces. `docker-compose.yml:10` correctly maps `127.0.0.1:8001:8001`, but that
  only protects the compose path, not `docker run` or a Kubernetes/service manifest
  built from the image.
- `engine.py:552` uses `uvicorn.run(app, host="127.0.0.1")` only when run as
  `python engine.py`; it does not apply to the Docker entrypoint.
- `TrustedHostMiddleware` is **not authentication**. `_is_trusted` accepts any host in
  `_DEFAULT_DEV_HOSTS` (`localhost`, `127.0.0.1`, `0.0.0.0`, `testserver`,
  `testclient`) and any host starting with `localhost`
  (`backend/core/trusted_host.py:29-40,63-74`). HTTP `Host` is attacker-controlled, so
  a remote client can send `Host: localhost` and pass. `ALLOWED_HOSTS` does not remove
  the hardcoded `localhost`/`127.0.0.1` acceptance.
- `SecurityHeadersMiddleware` sets CSP/XFO/etc. (`security_headers.py:15-27`), but
  those are response headers, not access control; `frame-ancestors 'none'` does not
  stop direct API calls.
- No TLS is built in; `server.json` advertises `https://` remotes, but the engine
  serves HTTP. An API key sent to a non-TLS deployment is plaintext on the wire.

### 6.2 Unauthenticated routes on the engine

There is no global auth dependency. `routes/webdata.py:39` is the only router with
`Depends(require_api_key)`; everything else is open to any caller that passes
`TrustedHost`. The highest-impact examples:

- `POST /tool/save` + `POST /tool/exec` — arbitrary Python write/import
  (`routes/tools.py:34-51,70-89`).
- `POST /api-keys/create` — mints a `jambu_...` key; any tier, any owner
  (`routes/api_keys.py:43-53`). `list`/`delete` are also unauthenticated
  (`:56-80`).
- `POST /api/call` — arbitrary method/headers/body to any URL that passes
  `is_safe_url`; with `localhost.` it is an engine SSRF (`routes/tools.py:125-139`).
- `POST /exec` — subprocess "sandbox"; `asyncio` is not blocked
  (`core/sandbox.py:25-30,121-137`).
- `POST /v1/run` — the fallback branch runs the prompt as Python
  (`routes/v1.py:67-69`).
- `POST /forms/detect`, `POST /forms/fill-script` — credential leak (C4;
  `routes/browser.py:446-465`).
- `GET /vault/domains`, `GET /vault/credential`, `POST /vault/unlock`,
  `POST /vault/lock`, `GET /vault/status` — vault metadata/unlock
  (`routes/vault.py:45-63,104-133`).
- `GET /browser/sessions` — lists every session id and current URL
  (`routes/browser_sessions.py:325-329`).
- `POST /browser/sessions/{id}/act`, `act_batch`, `input`, `takeover`,
  `stream` — session control (`:416-443,715-757`).
- `POST /browser/desktop/inspect`, `act` — session allowlist mutation + forced
  approval (`routes/browser_desktop.py:145-171,333-354`).
- `POST /egress/mode` — flips the process policy (`routes/system.py:201-217`).
- `POST /models/pull`, `/mlx/models/download` — public downloads.
- `GET /audit/log` — audit entries; `POST /audit/dismiss` — hide findings;
  `DELETE /devtools/proxy-log` — clear proxy evidence
  (`routes/audit.py:933-948`; `routes/proxy.py:681-685`).
- `POST /security/regenerate` — rewrites the supply-chain baseline
  (`routes/system.py:150-160`).

### 6.3 Remote MCP

- Auth is real at the transport boundary: `McpAuthMiddleware` requires a bearer or
  `X-API-Key` on every non-public path (`mcp_http.py:120-145`), static token comparison
  is constant-time (`:79-92`), and public paths are limited (`:44-49`). Good.
- **Authorization is absent.** `check_token` returns `True` for any active API key and
  discards tier/owner (`mcp_http.py:79-92`); all tools are available to every key.
  Keys never expire and have no scopes.
- **Default profile is `full`**, which includes `execute_tool`
  (`mcp_http.py:60-68`; `mcp_server.py:31-33,82`). The docstring says curated is for
  remote, but `active_profile()` defaults to `full` and `JAMBU_MCP_PROFILE` is not set
  in `docker-compose.yml`. `curated` only excludes `execute_tool`, not
  `browser_actions`, `research`, `start_mission`, `vpn_probe`, etc.
- **`execute_tool` is in-process RCE**: it POSTs `/tool/exec`
  (`mcp_tools/skills.py:34-54`), which `importlib` imports a file from `tools/`
  (`routes/tools.py:70-89`). A remote MCP caller with a key can run host code.
- **`browser_actions` bypasses the hardened browser** (C6): `scrape_page` → `/scrape`,
  `click_element`/`type_text` → `/act`, `navigate_browser`/`take_screenshot` → `/scrape`
  (`mcp_tools/browser_actions.py:14-107`). These tools ignore `session_id` and have no
  allowlist, approval, receipt, PII scrubbing, or egress policy. They are present in
  both `full` and `curated`.
- **`/api-keys/create` is open**, so remote MCP auth can be minted from scratch:
  `POST /api-keys/create` (Host may be forged as `localhost`) → key → `/mcp/` with
  `Authorization: Bearer`. Even without the MCP path, `/tool/save` + `/tool/exec` is
  already RCE.
- **Host validation is not a boundary** (6.1). A reverse proxy that forwards the
  original `Host` or a direct `docker run -p 8001:8001` is fully exposed.
- **`api_guard` auto mode** treats loopback peers as trusted (`api_guard.py:38-71`);
  behind a reverse proxy, whether a remote request looks loopback depends on uvicorn's
  proxy-header handling (`client.host`), so `auto` is fragile in both directions.
  `JAMBU_WEBDATA_AUTH=required` is the only safe setting when the engine is exposed.
- **No per-key rate limit/timeout**: `/mcp` is excluded from `RequestTimeoutMiddleware`
  (`engine.py:369-379`), `execute_tool` has no tool-level timeout, and flows can run
  100 steps × 120s. A single key can occupy a worker or the 4-session cap.
- **Provenance is recorded but not enforced**: `mcp_http.py:137-144` sets
  `scope["jambu_ingress"]`, but no tool handler calls `assert_may_instruct`
  (`backend/core/ingress.py:74-88`); MCP is data-only by architecture, but the
  browser/flow tools are still exposed.

### 6.4 Docker network / compose

- `docker-compose.yml:116-118` defines a normal bridge network, not
  `internal: true`. The engine container has a default route to the internet. The
  "offline" mode is therefore only the application guard, and §1/§2 show bypasses. For
  an actual air gap, use `internal: true` plus a controlled egress proxy, or run the
  engine with no default route.
- `docker-compose.yml:65-66` publishes SearXNG on `127.0.0.1:8888`; `:35-37` publishes
  Ollama on `0.0.0.0:11434` with no auth. Ollama can pull models and run inference;
  SearXNG can query public engines. Both are local egress gateways that the agent's
  loopback-only policy trusts.
- `:76-92` adds a `sandbox` container on the same network; `:94-114` a `test-runner`
  with the repo mounted `rw`. The sandbox has no `--network none` in compose (the
  Python `DockerSandbox` adds it for `/exec`, but the compose service itself is on the
  bridge). Any code running there can reach `engine:8001` with a forged Host.
- `Dockerfile:99` runs non-root (`USER jambu`, `:89`) and the browser runs with
  `--no-sandbox` (`backend/modules/browser.py:287-292`); site isolation is disabled
  (`--disable-features=IsolateOrigins,site-per-process`, `:291`). A renderer exploit is
  outside the documented threat model, but the container has no extra
  seccomp/AppArmor/read-only hardening in compose. A malicious page that exploits
  Chromium can read the vault key from `~/.jambu/vault.key` and the evidence key.
- `ollama`/`searxng`/`valkey` images are `latest`/floating tags; `Dockerfile` installs
  `requirements.txt` with `>=` ranges and no hashes (`requirements.txt:22-49`). Supply
  chain is not pinned.

---

## 7. Audit / evidence

### 7.1 Receipt coverage is incomplete

`BrowserAgentSession._record` is the only receipt writer (`browser_agent.py:512-529`).
It is called for:

- `navigate` (blocked/ok/reverted) (`:646,662,673`)
- `snapshot` (`:755`)
- `act` click/type (blocked/ok) (`:824,834,842,849,877`)
- `act_selector` (`:928,949`)
- `dialog` (`:986`)
- `upload` (`:1003,1031`)
- `act_batch` (`:1116`)
- `telemetry` (`:1151`)
- `run_flow` **aggregate only** (`:1548-1550`)
- API/pointer steps that choose to call `_record` (`browser_step_actions.py:415,428`)

It is **not** called for:

- `press`, `hover`, `select`, `check`, `uncheck`, `fill` via the flow runner
  (`browser_step_actions.py:323-401`; most use `_call_optional` directly)
- `reload`, `back`, `forward` (`browser_step_actions.py:35-47`)
- `evaluate` (`browser_agent.py:1660-1686`)
- `wait` (`:1688-1691,1724-1790`)
- `screenshot` (`:1693-1698`)
- assertions (`:1700-1709`)
- `download` / file steps (`run_file_step`, per `:1656`)
- `security_gaps` active probes and header/DOM checks
  (`security_gaps.py:435-437,489-515`)
- `desktop_act` coordinate input / `send_input` (no `_record`; `browser_agent.py:1961-1984`)

Thus a flow that presses Enter, checks a box, selects an option, downloads a file, or
runs JS has **one aggregate `run_flow` receipt**, not a per-action record. The header
comment "Every step is hash-chained" (`browser_agent.py:18-20`) is false for the flow
vocabulary.

### 7.2 Truncation and eviction

- `MAX_STEPS = 200`; `_record` trims from the front: `self.steps = self.steps[-MAX_STEPS:]`
  (`browser_agent.py:67,527-528`).
- `receipts()` computes the Merkle root only over the retained hashes
  (`:2083-2093`); the first retained `seq` is >1, and its `prev_hash` points to a
  dropped step. There is no `dropped`/`total` field.
- `snapshot` is a receipted action (`:755`). A model can call
  `browser_session_snapshot` 200 times, evicting every earlier action, then perform a
  destructive action; the receipt log now starts at the snapshot flood and the
  Merkle root no longer covers the earlier history. This is an audit-evasion path
  available to the model itself.
- `run_test` closes the session in a `finally` and only returns
  `{count, merkle_root}` (`browser_agent_service.py:283-299`); the step log is gone.
  `browser_task` closes the session in `finally` (`builtin_tools.py:573-578`) and does
  not return receipts at all. `browser_session_close` returns only `steps` count
  (`browser_agent_service.py:451-454`). The only way to persist receipts is
  `POST /browser/sessions/{id}/evidence` while the session is open
  (`routes/browser_sessions.py:681-698`) or `GET /receipts` and copy them manually.
- Evidence bundles are therefore rare by construction; the common one-shot path
  destroys the evidence it just created.

### 7.3 Chain verification

- Browser receipts are a SHA-256 chain with no HMAC/signature (`browser_agent.py:525`);
  `prev_hash` is included, but there is no verifier endpoint/function that walks the
  chain. `GET /receipts` just returns the JSON (`routes/browser_sessions.py:630-632`).
  A third party has to implement verification from `js_dumps`/`merkle_root`.
- `run_test` only returns count + Merkle root (`browser_agent_service.py:297-299`);
  without the steps the root is not useful.
- The audit log's `verify_chain_integrity` recomputes an **unkeyed** SHA-256 chain
  (`core/audit.py:93-96,245-281`). Anyone who can write the SQLite DB can rewrite the
  whole chain and it verifies. Deleting the tail is undetectable (no count/anchor);
  `created_at` and `session_id` are not part of the hash (`:135-141` selects
  timestamp/category/action/details/actor, not `session_id`), so an entry can be
  reassigned to a different session without breaking the chain.
- `GET /audit/verify` is unauthenticated (`routes/system.py:123-128`); it proves only
  internal consistency, not authenticity.
- `POST /security/regenerate` rewrites the known-good dependency baseline without auth
  (`routes/system.py:150-160`), so a tampered package can be re-blessed.
- `DELETE /devtools/proxy-log` clears the proxy request log without auth
  (`routes/proxy.py:681-685`); `POST /audit/dismiss` and `DELETE /audit/dismiss` mutate
  dismissed findings without auth (`routes/audit.py:933-987`).

### 7.4 Evidence bundle key custody

- `load_or_create_key` uses `JAMBU_EVIDENCE_KEY` or
  `~/.jambu/evidence_ed25519.key`, generated on first use with `0600`
  (`decentralized/evidence.py:77-117`). No OS keychain, KMS, HSM, rotation, or
  revocation; the key sits in the same home directory as `vault.key` and the SQLite DB.
  Any in-process code execution (`/tool/exec`, `/exec`, MCP `execute_tool`) can read it.
- `build_bundle` signs a statement containing version, kind, created_at, subject, and
  payload_hash (`:124-162`). Good canonicalization.
- `verify_bundle` takes the **public key from the bundle itself** and verifies the
  signature (`:165-208`); it does not require a pinned fingerprint. A self-signed
  bundle with a fabricated payload passes `verify_bundle` and the standalone script
  unless the caller separately pins `--key-fingerprint` (`scripts/verify_evidence_bundle.py:11-29,113-190`).
  The docs say to publish the fingerprint, but the default API accepts any key.
- The bundle contains the receipt payload as-is; it does not verify the receipt chain,
  the Merkle root, or that the steps are complete. A signed bundle of 3 truncated
  steps is valid.
- `save_bundle` writes to SQLite with no append-only/WORM protection and no auth
  (`decentralized/evidence.py:211-247`); the same process that can run `/tool/exec` can
  rewrite it.
- Vault key custody: `~/.jambu/vault.key` (`core/vault.py:41-99`), 0600 after create
  but no OS keychain, no rotation, and `JAMBU_VAULT_KEY` can be supplied in env. The
  key file is readable by any process running as the engine user. `SecureBuffer`
  zeroing is best-effort Python and cannot guarantee erasure (`:108-138`).
- Vault auto-unlock: if `JAMBU_MASTER_PASSWORD` is unset, `_ensure_vault_unlocked`
  calls `vault.unlock("")` on reads (`routes/vault.py:39-42`); `unlock` succeeds
  because `required` is empty (`core/vault.py:215-244`). The vault is therefore
  effectively unlocked by default; "auto-lock" is repeatedly defeated by the next read.
  `/vault/unlock` has a 5-attempt/5-minute in-memory lockout only when a master
  password is configured (`:221-235`); no rate limit on the HTTP route, and a restart
  clears it.

---

## 8. Prioritized risk register

### Critical

#### C1. Unauthenticated engine admin/RCE, especially exposed Docker
**Exploit narrative:** `docker run -p 8001:8001 jambubrowser-engine` (the usage in
`Dockerfile:5`) publishes the engine. `POST /tool/save` with arbitrary Python, then
`POST /tool/exec`, runs code as the engine user. `TrustedHost` is bypassed with
`Host: localhost` (`trusted_host.py:63-74`); `POST /api-keys/create` mints a key; `/mcp/`
then exposes the full tool profile. Even without `execute_tool`, `/tool/save` +
`/tool/exec` is already RCE. On a compose deployment the engine is on a bridge network
with internet; any compromised container on `searxng-net` can forge Host and reach it.
**Fix:** bind `127.0.0.1` in `Dockerfile`/entrypoint by default; add an auth dependency
to every non-public route (or split an admin listener); remove `/tool/save`/`/tool/exec`
or require a local operator token + sandbox; do not treat `Host` as auth; fail closed if
no auth is configured for a non-loopback bind; default remote MCP to `curated` and
scope keys. **Effort: M–L.**

#### C2. Egress is not single-path; offline has many public paths
**Exploit narrative:** in `JAMBU_EGRESS_MODE=offline`, the engine still reaches the
public internet through `POST /scrape`, `/act`, `/browser/login`, `/audit/collect`,
`/v1/run`, `/webdata` browser escalation, `/models/pull`, `/mlx/models/download`,
`POST /exec` (subprocess + `asyncio`), and local daemons (SearXNG/Ollama). A user who
believes "offline" means no packets can be exfiltrated by a page that gets one of these
routes invoked. `crawl4ai`/Playwright paths do not even consult `EgressPolicy`.
**Fix:** make `EgressPolicy` enforceable at the socket/transport layer (network
namespace, firewall, or a single egress proxy that all processes must use); route every
browser launch through one launcher that installs `NetworkPolicy`; remove raw
`httpx`/Playwright/crawl4ai/subprocess paths or wrap them; disable model pulls and
`/exec` in offline; run SearXNG/Ollama with no route. Add a CI test that fails on
`httpx.get`, `httpx.post`, `httpx.Client`, `async_playwright`, `crawl4ai`, `urllib`,
`create_subprocess` in runtime modules unless allowlisted. **Effort: L.**

#### C3. Engine-origin SSRF → RCE via `/api/call` + `localhost.`
**Exploit narrative:** `POST /api/call` accepts a URL validated only by `is_safe_url`.
`http://localhost.:8001/tool/save` passes (`is_safe_url` doesn't strip the dot;
`GuardedAsyncTransport` allows loopback), then `/tool/exec` runs. No DNS or special
network needed. `/scrape`, `/act`, `/audit`, `/webdata` have the same class of SSRF for
data/metadata (and `/scrape`/`/audit` can read cloud metadata).
**Fix:** make `is_safe_url` resolve and pin DNS, normalize trailing dots/IDNA, and
reject loopback/private unless a route explicitly opts in; add `is_engine_url` to
`GuardedAsyncTransport` with an explicit `allow_engine` only for `_shared.call_engine`;
reject `localhost.`/`127.0.0.1.nip.io`/`localtest.me`; require auth on `/api/call` and
all browser-legacy routes; add a positive test for `localhost.` and nip.io. **Effort:
M.**

#### C4. Credential reveal gate bypass via forms
**Exploit narrative:** `GET /vault/domains` auto-unlocks the vault when
`JAMBU_MASTER_PASSWORD` is unset (`routes/vault.py:39-50`). `POST /forms/detect` then
fetches an attacker URL, calls `find_best_credential`, and returns the form's field
values including the decrypted password (`form_filler.py:266-299,341-359`). The
matching is a wildcard/substring: `/browser/login` stores `url_pattern=*{domain}*`
(`routes/browser.py:299`), and `find_best_credential` scores
`row["domain"] in target_domain` and `fnmatch` (`core/vault.py:425-436`). A URL like
`http://bank.com.attacker.net/` or `http://evil.example/?x=bank.com` matches. The
`JAMBU_VAULT_REVEAL_TOKEN` gate on `/vault/credential/full` does not cover
`/forms/detect` or `/forms/fill-script`; the latter returns auto-submit JS containing
the password.
**Fix:** gate form detection/fill behind the reveal token; require an exact origin
match (registrable domain, no substring/wildcard); never return field values that
contain secrets; return only a boolean "credential available"; don't auto-unlock the
vault; require a master password for non-loopback or multi-user; redact `/vault/domains`
and `/vault/status`. **Effort: S–M.**

#### C5. WebSocket engine-origin and session-control bypass
**Exploit narrative:** a page testing `http://localhost:3000` has `allow_domains`
including `localhost`; it opens `ws://localhost:8001/ws/audit` and receives audit
stats, or `ws://localhost:8001/browser/sessions/bs-.../stream` and sends
`{"type":"click","x":...}` to drive the agent's browser. `is_engine_url` ignores
`ws://`; `NetworkPolicy` allows the local host; the engine WS routes have no Origin
check and no auth. `GET /browser/sessions` (unauthenticated) gives the ids. Separately,
any external website in the user's normal browser can open `ws://localhost:8001/...`
without CORS (WS is not CORS-protected); if it knows/guesses a session id, it can read
screencast frames and inject input.
**Fix:** apply the engine-origin deny to `ws`/`wss`; validate `Origin` on every WS
handshake; require a per-session capability token for stream/input; do not expose
`/ws/{client_id}` to pages; close/ignore cross-origin sockets. **Effort: M.**

#### C6. Remote MCP legacy browser tools bypass the hardened session
**Exploit narrative:** a remote MCP caller with any key calls
`click_element(url="http://localhost.:8001/...", selector="...")`; the tool POSTs
`/act`, which uses crawl4ai/Playwright with only `is_safe_url`, no allowlist, no
approval, no egress policy, no receipts. `scrape_page`/`navigate_browser` POST
`/scrape` and return engine page content; `click_element`/`type_text` can execute
actions on engine-origin pages (and, with crawl4ai installed, JS injection via the
selector/value interpolation can call `/tool/save`). `curated` does not remove these
tools; `full` also exposes `execute_tool` (in-process RCE).
**Fix:** delete or rewrite `browser_actions` to use `BrowserAgentService` with a
server-side policy; exclude it from remote profiles; default remote to `curated` and a
minimal allowlist; require a token with an explicit tool scope; disable `/act` and
`/scrape` on any non-loopback bind. **Effort: M.**

### High

#### H1. Unauthenticated process-wide egress mode and fail-open downgrade
`POST /egress/mode` (`routes/system.py:201-217`) has no auth; CORS trusts
`localhost:3000/5173/5174/1420` with credentials (`engine.py:282-288`). A local app can
set `online`. An existing session stays at its old `network_mode` after a downgrade
(`browser_debug.py:82-88`; `browser_agent.py:579-581`). `POST /browser/downgrade` does
not exist; the only way to tighten an existing session is to close it. **Fix:** require
an operator token/loopback+secret for mode changes; propagate a global epoch into
`NetworkPolicy` and re-evaluate every request; close/refuse sessions that are looser
than the current mode; remove the CORS credential trust for non-UI origins. **Effort:
S–M.**

#### H2. Per-session loosening
`context_options` is an unvalidated dict on `OpenRequest`/`TestFlowRequest`
(`routes/browser_sessions.py:93,209,305,575`); `normalize_context_options` passes
through `service_workers`, `proxy`, `offline`, `ignore_https_errors`, `bypass_csp`,
`permissions`, `extra_http_headers` (`browser_context_options.py:41-50`).
`BrowserAgentService.open` only `setdefault`s `service_workers="block"` and pops
`proxy` (`browser_agent_service.py:150-176`); a caller can set `allow`. A service
worker fetch is outside `context.route`. `browser_desktop/inspect` mutates a live
session's allowlist (`browser_desktop.py:159-171`); `BrowserManager.get_session`
defaults to online and reuses sessions without applying the requested mode
(`browser.py:188,698-712`). **Fix:** whitelist context options; force
`service_workers="block"` for offline/local (and preferably always); disallow `proxy`
unless mode is online and the proxy is operator-approved; make session options
immutable after creation; make `get_session` reject/restart on mode mismatch. **Effort:
S–M.**

#### H3. Approval is a model-controlled boolean with no binding
`approve` is a request/tool argument (`routes/browser_sessions.py:134-159,166-184`;
`mcp_tools/browser_sessions.py:176-238`); top-level approval applies to an entire
batch/flow (`browser_agent.py:1068,1400`); no target hash, nonce, expiry, or approver.
`run_test` opens with `require_approval=False` (`browser_agent_service.py:267-277`), and
`desktop_act` forces `approve=True` (`browser_desktop.py:343-349`). **Fix:** create a
server-side approval object bound to `(action, target identity, origin, payload hash,
expiry, nonce)`; require a human/out-of-band channel (UI token, signed header, or
WebAuthn) for high-risk actions; never accept `approve` from the same MCP tool call
that proposes the action; record the approval id in the receipt; default
`require_approval=True` on every entry point. **Effort: M–L.**

#### H4. Ref identity validation is weak
`describe_ref` returns `{tag, role, name}` (`browser_page.py:1843-1873`); `act` compares
only `tag` and `name` (`browser_agent.py:830-833`), ignoring role/href/frame/bbox. It
compares the live **unscrubbed** name to a **scrubbed** catalog name (`_read_state`
scrubs name at `browser_agent.py:710`), so any element whose name contains PII fails
`stale_ref` in scrubbed sessions. `describe_ref` and `click` are separate CDP calls
(`:817-861`), so a page can move the ref between them. `upload_files` skips
`describe_ref` entirely (`:992-1027`). **Fix:** compare a server-computed identity
(role + accessible name + href + frame path + bounding box or a per-element nonce);
scrub both sides consistently; dispatch by a Playwright element handle/backend node id
rather than an attribute selector; re-check after dispatch; apply the same check to
uploads, selectors, and AX-ref actions; reject duplicate ref attributes. **Effort: M.**

#### H5. Session control is unauthenticated and cross-session
`GET /browser/sessions` lists ids (`routes/browser_sessions.py:325-329`);
`/sessions/{id}/act`, `input`, `takeover`, `stream` have no auth/ownership
(`:416-443,670-757`); `desktop_act` forces approval (`browser_desktop.py:333-354`);
`desktop_inspect` mutates the allowlist (`:159-171`). A local app under test can list
sessions, add its host, and click/type in the agent's browser. `human_takeover` is also
weakly enforced: `navigate` never calls `_require_agent_control`
(`browser_agent.py:641-649`), `send_input`/`act_by_ax_ref` coordinate paths bypass it
(`:1934-1984`), and the flow runner's `press`/`select`/`check` paths use
`_call_optional` directly (`browser_step_actions.py:323-401`). A model can navigate a
session while a human is solving a CAPTCHA, or clear takeover through the
unauthenticated `/takeover` route. **Fix:** issue a per-session capability token at
creation and require it for every session route; bind sessions to the creating
principal; do not expose session ids in a list to unauthenticated callers; require an
explicit human takeover token for input/stream; check `human_takeover` in every
mutating step. **Effort: M.**

#### H6. Gap scanner over/under-reports and leaks probe samples
See §5. The `.env` marker `"="` (`security_gaps.py:412-413`) makes SPA fallbacks
critical; `.env` samples are returned to the model (`:449-454`); probes auto-run in
offline/local (`:480-481`); `checked` flags are unconditional (`:485-487`); cookies are
context-wide (`:499-504`); CSP checks miss `default-src *` (`:109-142`). **Fix:** use
specific markers (`^[A-Z0-9_]+=`, known key prefixes) and a content-type/format check;
redact samples; make active probes opt-in with a signed authorization, or at least
require `probe=true`; run probes in parallel with a total budget; set `checked` only
after successful completion; filter cookies by URL; add CSP directive parsing. **Effort:
S–M.**

### Medium

#### M1. `GuardedAsyncTransport` is not a universal transport
`wrap_async_client` mutates the private `client._transport` (`egress.py:308-314`); a
client with per-scheme `mounts` is not wrapped. Raw `httpx.get`/`post` bypass. The
guard re-resolves the host, and the inner transport resolves again (TOCTOU). The guard
does not check the proxy endpoint. **Fix:** use an `httpx` event hook/transport that
cannot be bypassed, or a custom `httpx.Client` factory enforced by lint; pin DNS;
check proxy endpoints; add tests for `mounts`, redirects, and raw calls.

#### M2. `TrustedHost` is not authentication
`trusted_host.py:63-74` accepts `localhost*`, `0.0.0.0`, `testserver`, `testclient`;
`Host` is attacker-controlled. **Fix:** remove hardcoded localhost exceptions when
`ALLOWED_HOSTS` is set; never rely on Host for auth; bind loopback by default; use
mTLS/token for remote.

#### M3. Local services are an unbounded loopback egress plane
Loopback is always allowed (`egress.py:198-199`), and the browser allowlist is
host-only (`browser_debug.py:45-54`). A page testing `127.0.0.1` can reach SearXNG
`8888`, Ollama `11434`, Greenwich `8085/8090`, Memory Bridge `8095`, and any local
admin port. **Fix:** allowlist host+port+path; deny known egress services in
offline/local; run SearXNG/Ollama with no internet; put the browser in a network
namespace with only the target port reachable.

#### M4. `is_safe_url` is used as an SSRF check but is not DNS-aware
`security.py:110-183` checks literal IPs and assumes hostnames are public; `allow_private`
disables the blocked-IP loop entirely (`:144-153`). It is used by legacy routes,
webhooks, missions, QA, audit, and browser validators. **Fix:** resolve to IPs, reject
mixed public/private, pin the resolution, reject `.`/IDNA aliases, and use
`is_public_url` (plus resolution) consistently.

#### M5. Docker networking / default profile
`docker-compose.yml:116-118` is a normal bridge; `:35-37` Ollama on `0.0.0.0`;
`:65-66` SearXNG on loopback; `:76-92` sandbox on the bridge; `Dockerfile:99` 0.0.0.0.
**Fix:** `internal: true` for the engine, explicit egress proxy for SearXNG, bind
Ollama to `127.0.0.1`, remove published ports unless needed, default
`JAMBU_MCP_PROFILE=curated`, and add an auth token requirement for non-loopback binds.

#### M6. Vault default state and key handling
No master password means auto-unlock (`routes/vault.py:39-42`); `/vault/unlock` accepts
any password when env unset; key file 0600 but readable by the engine user; `SecureBuffer`
zeroing is best-effort; access log is in-memory 100 entries. **Fix:** require a master
password or OS keychain for any non-loopback bind; unlock only on explicit user action;
rate-limit `/vault/unlock`; persist access audit; use `mlock`/`memfd` where available.

#### M7. Form filler / login JS construction
`/login` interpolates `req.username`/`req.password` into a JS string
(`routes/browser.py:311-320`); `/forms/fill-script` interpolates field values
(`form_filler.py:361-381`). Quotes/newlines are only partially escaped; a malicious
value/selector can break out. With crawl4ai installed, this runs in the target page.
**Fix:** pass data as a JSON argument to `page.evaluate`, never string interpolation;
use Playwright locators for actions; never return a script containing a secret.

#### M8. `BrowserSession` shared-browser proxy is not applied
`BrowserSession.start` sets `self.proxy` but launches the shared browser and discards
`launch_args` for `EPHEMERAL`/`LOCAL_ONLY` (`browser.py:327-341`); `describe_proxy`
can still report `"explicit"` (`:260-280`). **Fix:** pass the proxy into
`new_context(proxy=...)` (as `BrowserAgentService` does for online) or launch a
dedicated browser whenever a proxy is required; assert the proxy is actually in use.

#### M9. Legacy/server-side audit bypass
`/audit/collect`/`/run` and scheduled audit monitors launch their own Chromium
(`routes/audit.py:109-160`; `audit_monitor.py:401-408`) with no egress policy. A
scheduled monitor for a public URL egresses in offline mode. **Fix:** route audits
through the same browser launcher/`NetworkPolicy` or refuse non-loopback in
offline/local; add a mode check to monitor creation.

#### M10. Supply chain
`requirements.txt` uses `>=` (`:22-49`); Docker images use `latest`/floating tags;
`pip install --user` has no hashes. **Fix:** lock/hash dependencies, pin image digests,
and verify at startup.

#### M11. File workspace root default
`local_workspace_roots()` defaults to `~` (`security.py:195-198`); `is_safe_url` returns
true for any `file://` when the flag is on (`:131-132`), while only the hardened path
uses `is_safe_file_url`. **Fix:** require explicit roots, default to a dedicated
workspace, and use `is_safe_file_url` in every route.

### Low

- `GET /egress` returns env names/values (`egress.py:264-273`) — operational detail.
- `/health` reveals vault locked/unlocked (`routes/system.py:46-51`).
- `status`/`audit`/`proxy-log` routes are unauthenticated but read-only.
- Access log does not log query strings (`access_log.py:58-61`) — good, but also means
  exfil in query strings is less visible.
- `tests/conftest.py:27` sets `JAMBU_EGRESS_MODE=online` for the whole test suite;
  offline-specific behavior is only covered by explicit overrides, so regressions in
  default-offline paths can pass CI.
- `backend/bench/suites.py:105-106` uses `urllib` (CLI/bench, not a mounted route).
- `server_card` publicly lists tool names and the `full` profile
  (`mcp_http.py:224-256`).
- `SecureBuffer` uses Python assignment for zeroing (`core/vault.py:130-138`).

---

## 9. What the docs claim vs. what the code does

| Claim | Reality |
|---|---|
| "In offline mode, no browser request or engine HTTP request can reach a destination other than loopback." (`docs/EGRESS.md:10-12`) | False for `/scrape`, `/act`, `/login`, `/audit`, `/v1/run`, `/webdata` browser escalation, raw `httpx`, crawl4ai/Playwright, subprocesses, model pulls, and local services. |
| "`make_async_client()` is the canonical engine client ... a regression test pins the guard." (`EGRESS.md:121-124`) | The test only greps `httpx.AsyncClient(` (`tests/test_egress.py:119-133`); raw `httpx.get`/`post`, Playwright, crawl4ai, and subprocesses are outside the invariant. |
| "The engine's own HTTP surface is separately denied to browser sessions (`is_engine_url`)." (`EGRESS.md:35-37`) | True for hardened http(s) navigation/request; false for `ws`/`wss`, service workers, DNS rebinding, non-engine ports, and all legacy routes. |
| "A session can be stricter than the process mode, never looser." (`EGRESS.md:67-68`) | True at creation; false after a process downgrade (existing sessions keep the old mode), via `context_options.service_workers="allow"`, and via `BrowserManager.get_session` reuse/default. |
| "Active probes run only in offline/local mode." (`EGRESS.md:204-214`) | True by default, but `probe=true` is accepted in `online` with no authorization (`routes/browser_sessions.py:404-413`), and every native `browser_task` auto-scans (`builtin_tools.py:397-407`). |
| "Every step is hash-chained." (`SECURITY.md` browser controls) | Only `_record` callers; flow `press`/`select`/`check`/`evaluate`/`wait`/`assert`/`screenshot`/`download` and desktop input are not receipted (`browser_agent.py:1660-1711`; `browser_step_actions.py:323-401`). |
| "Ref identity: live tag and accessible name are compared." (`SECURITY.md`) | True but incomplete: role/href/frame/bbox are ignored, the comparison is TOCTOU, and scrubbed vs. live names can mismatch (`browser_agent.py:710,830-833`). |
| "Credential reveal is disabled by default." (`SECURITY.md`) | `/vault/credential/full` is gated, but `/forms/detect`/`/forms/fill-script` return decrypted values or auto-submit JS when the vault is unlocked (which it is by default without a master password). |
| "Host header injection is mitigated." (`SECURITY.md`) | `TrustedHost` accepts `Host: localhost*`, `0.0.0.0`, `testserver`; Host is not auth (`trusted_host.py:63-74`). |
| "Audit chain is tamper-evident." (`SECURITY.md`) | Unkeyed SHA-256; a DB writer can recompute/truncate; `session_id` is not hashed (`audit.py:93-96,135-141,245-281`). |
| "Remote MCP requires a token." (`mcp_http.py:9-17`) | True, but any active key works, keys can be minted unauthenticated, default profile is `full`, and `browser_actions` bypasses the hardened browser. |

---

## 10. Recommended fix order (no code changes here)

1. **Make the exposed engine safe by default:** bind loopback, require auth on every
   admin route, remove `/tool/save`/`/tool/exec` from non-local binds, default MCP to
   `curated`, and stop treating Host as auth. (C1)
2. **Close the SSRF/RCE chain:** resolve/pin DNS in `is_safe_url`, reject
   `localhost.`/nip.io/localtest.me, add `is_engine_url` to the guarded transport,
   and require auth on `/api/call`, `/scrape`, `/act`, `/audit`, `/forms`. (C3/C4)
3. **Make one egress choke point real:** a single browser launcher and a single HTTP
   transport, with lint gates against raw clients/browsers/subprocesses; run offline
   in a network namespace or with `internal: true`; deny local egress services. (C2/M3)
4. **Bind approval to actions:** server-side approval object, human/out-of-band for
   risky actions, receipts include the approval id, default `require_approval=True`.
   (H3)
5. **Harden ref identity:** server-side handle/nonce, compare role+href+frame+bbox,
   apply to uploads/selectors/AX refs. (H4)
6. **Make evidence survive:** write receipts to an append-only store before session
   close, remove/raise the 200-step front truncation or keep an anchored digest,
   verify the chain in the verifier, pin the evidence key fingerprint. (H7)
7. **Fix the scanner's signal:** specific `.env` markers, content-type checks, redacted
   samples, opt-in probes, URL-filtered cookies, CSP directive parsing, and an
   error/coverage-adjusted score. (H6)
8. **Fix the dead `/proxy` route** before anyone "fixes" it into the old critical XSS;
   if it is restored, require an allowlist/auth and never serve attacker HTML from the
   engine origin with `default-src *`. (C2/H6)

---

## 11. Method and caveats

- Read-only static review of the working tree; no code or config changes.
- Tests were inspected but not run. The project venv was not usable
  (`sqlite_vec`/`httpx` missing in the system Python), so dynamic confirmation was
  limited to regex/logic inspection and `ipaddress`/`getaddrinfo` checks.
- `crawl4ai` is **not** in `requirements.txt` (`requirements.txt:22-49` only lists
  Playwright and httpx). The JS-injection path in `/act`/`/login` requires that optional
  dependency; the SSRF/raw-browser path exists with Playwright alone.
- `/proxy` is dead in this tree due to the decorator bug; the latent XSS/SSRF is flagged
  as latent, not current.
- Docker behavior depends on how the image is run; `docker-compose.yml` binds loopback,
  `Dockerfile`/its comment expose 0.0.0.0. The audit treats both as deployment modes.
- "No data leaves the machine" is an application-layer claim. The code itself says it
  is not a kernel firewall (`docs/EGRESS.md:14-18`); §1/§2 show why that caveat is
  load-bearing, not cosmetic.
