# Jambubrowser — Feature Map (Harness / Browser / DeepNet / Developer)

> **Why this doc exists.** The product has grown to ~34k LOC of backend + ~6.7k LOC
> of frontend across 136 Python files and 44 TS/TSX files. The README's flat
> feature list no longer makes the product comprehensible. This document groups
> every feature into the four pillars the product actually ships, names the
> real problem each pillar solves, and points at the canonical files.

---

## The four pillars

| Pillar    | One-line value                                                | Real problem it solves                                                                 |
|-----------|---------------------------------------------------------------|----------------------------------------------------------------------------------------|
| **Harness**   | Run multiple AI agents in concert to do hard, multi-step work | "I need one model to plan, one to act, one to verify, and I need memory across runs."  |
| **Browser**   | Give the AI eyes and hands on the live web                    | "Audit my real webapp — not a screenshot, not a curl, the actual DOM and network."     |
| **DeepNet**   | Reach information the surface web hides                        | "Find what Google won't show, from onion routes to P2P-shared research."              |
| **Developer** | Embed Jambubrowser into other tools and workflows             | "I want this in my terminal, my CI, my editor, and my own product."                    |

Every feature in the repo maps to one of these four. The mapping is
defensible by file: if you can't grep the feature to a pillar, the feature
isn't real yet.

---

## 1. Harness — multi-agent orchestration

**Headline value:** Compose specialist agents (planner, critic, executor,
verifier) with shared memory and budgets, instead of trusting a single model.

### What exists today
- **Unified LLM layer** (`backend/llm/`, ~2k LOC) — 7 providers behind one
  protocol: Anthropic, OpenAI, Ollama, MLX, MiniMax, DecentraCode Mesh (DCM),
  Mock. Auto-discovery,
  per-request cost tracking, smart routing (`cheapest` / `fastest` /
  `quality` / `fallback` / `local_only`).
- **Mixture-of-Agents provider** (`backend/llm/providers/moa.py`, 375 LOC) —
  fan-out to N reference models, then aggregate with a "thinking" model.
  Inspired by Nous Research Hermes; presets via `JAMBU_LLM_MOA_PRESETS`.
- **ReAct agent loop** (`backend/agent/loop.py`, 466 LOC) — Plan → Execute
  → Verify → Replan with SSE streaming, budget-aware (steps/tokens/seconds).
- **10 built-in tools** (`backend/agent/builtin_tools.py`, 420 LOC) — every
  capability wrapped as a typed async function with auto-derived JSON Schema:
  `web_search`, `scrape_url`, `vault_get`, `knowledge_query`,
  `memory_recall`, `memory_store`, `code_exec`, `goal_set`, `risk_check`,
  `final_answer`.
- **4-store memory** (`backend/memory/`, ~500 LOC) — user profile, session,
  semantic (embeddings), procedural (success rates). Hybrid retrieval
  (60% vector + 30% recency + 10% FTS).
- **HarnessX orchestrator** (`backend/agent/harness.py`) — typed harness
  configs, edit algebra, config store. The AEGIS evolution pipeline
  (`backend/agent/evolution.py`) and co-evolution trainer
  (`backend/agent/coevolution.py`) are EXPERIMENTAL: not wired into any
  route, CLI command, or MCP tool — importable as a library only.
- **6 specialist reviewers** (`backend/employees/`, 8 files) — SecurityAuditor,
  PerformanceInspector, UXUIReviewer, SEOAnalyzer, AccessibilityAuditor,
  CodeQualityScout. Parallel dispatch from `backend/routes/audit.py`.
- **Goal orchestrator** (`backend/modules/goal_orchestrator.py`, 593 LOC) —
  sovereign goal lifecycle: create → activate → approach → block → fallback
  → achieve.
- **Skill synthesizer** (`backend/modules/skill_synthesizer.py`, 410 LOC) —
  detects failure → LLM writes a new tool → sandbox-tests → iterates →
  persists to DB.
- **Consensus engine** (`backend/modules/consensus_engine.py`) — multi-node
  proposal/vote/tally.
- **Sandbox executor** (`backend/core/sandbox.py`, 354 LOC) — subprocess
  + Docker backends, network isolation, 256MB cap, 30s timeout.

### Real problems this solves
- "I want a 12B local model to do most of the work but a 70B cloud model
  to arbitrate hard calls" → MoA presets.
- "I want my agent to remember what I told it last week and what worked"
  → procedural memory + success rates.
- "I want to give my agent tools, but I don't want to write tool-call
  JSON by hand" → auto-derived JSON Schema on every tool.
- "I want the agent to *write new tools* when it gets stuck" → skill
  synthesizer.

### What still hurts (improvement targets)
1. ~~MoA not in auto-discovery~~ — verified false 2026-10-03: a fresh
   `ProviderRegistry` resolves all 8 providers including `moa` on miss.
2. ~~No shared "plan library"~~ — shipped 2026-10-03: `backend/agent/plan_library.py` caches successful plan templates, advises the planner on near-duplicate goals, tracks per-template success rate, and exposes `/agent/plan-library` for inspection/pruning. `tests/test_plan_library.py` covers matching/scoring/persistence/eviction.
3. ~~Goal orchestrator UI missing~~ — `GoalsPanel.tsx` landed in `d44fcb9`.
4. **AEGIS evolution / co-evolution pipeline** (`backend/agent/evolution.py`,
   `backend/agent/coevolution.py`, ~1.8k LOC) — mutation paths remain
   library-only by design, but the persisted store now has an operator
   surface: `GET /agent/aegis/configs`, `GET /agent/aegis/configs/latest`
   (read-only; evolving via HTTP is an explicit product decision).
5. **Harness bridge targets infrastructure that isn't shipped**
   (`backend/modules/harness_bridge.py`) — every `/harness/*` endpoint
   delegates to an external "Harness Gateway" at `localhost:9090` that
   doesn't exist in this repo or docker-compose. The endpoints (and the
   MCP tools calling them) are now gated behind
   `JAMBU_ENABLE_EXPERIMENTAL=1` and return 501 by default instead of
   failing against a dead gateway.

---

## 2. Browser — eyes and hands on the live web

**Headline value:** The audit/automation layer drives a real Playwright
browser, captures real telemetry, and exposes a DevTools-grade view of
the page being audited.

### What exists today
- **Token-efficient test flows** (`backend/modules/browser_agent.py`, 2026-09) —
  one-call declarative testing: `browser_test_flow` / `POST /browser/sessions/run`
  open a session, run a step list (navigate/click/type/press/wait/assert_*),
  resolve elements by intent, auto-attach console/network telemetry, and return
  a compact pass/fail report — collapsing a 40–50-call loop into one call. Local
  dev servers are reachable via the explicit `local=true`/`allow_private` opt-in.
  See `docs/BROWSER_TESTING.md`.
- **Inline browser pane** (`browser-app/src/components/browser/BrowserPane.tsx`,
  262 LOC) — iframe with tabs, URL bar, navigation, plus a devtools toggle
  wired to `devtoolsStore`.
- **Server-side web proxy** (`backend/routes/proxy.py`, 526 LOC) —
  fetches any URL and strips `X-Frame-Options` / `frame-ancestors` so the
  iframe can display sites that normally refuse framing. Path-based
  rewrite keeps relative `import()` and CSS `url()` resolving correctly.
- **DevTools-grade telemetry** (4 new tabs, 682 LOC total):
  - `ConsoleTab.tsx` (159) — captured console errors/warnings/logs
  - `NetworkTab.tsx` (210) — request waterfall, DNS/TCP/TTFB timing
  - `PerformanceTab.tsx` (203) — LCP/FCP/CLS, long tasks, navigation
  - `DevToolsPanel.tsx` (110) — orchestrator
  - Plus `devtoolsStore.ts` (270 LOC) — zustand store
- **Browser session manager** (`backend/modules/browser.py`) — session
  isolation, privacy wrapper, Playwright lifecycle.
- **Playwright scraper** (`backend/modules/playwright_scraper.py`,
  195 LOC) — dedicated JS-aware scraper.
- **Fingerprint rotator** (`backend/modules/fingerprint_rotator.py`) —
  generates unique user-agent / canvas / WebGL / audio fingerprints per
  session.
- **Form filler** (`backend/modules/form_filler.py`) — auto-detect forms,
  match to vault credentials, fill.
- **Vision grounding** (`backend/modules/vision.py`) — OCR, UI element
  detection, screen verification.
- **Computer use** (vision + `backend/modules/multimodal_input.py`) —
  macOS screen capture, mouse, keyboard.
- **Audit engine integration** (`backend/routes/audit.py` for the routes,
  `backend/routes/audit_collect.py` for the collection phases) —
  Playwright-based data collection (network, console, DOM, a11y tree)
  feeds the 6 employees. Each phase (listeners, navigation, screenshots, DOM,
  page source, performance) is a separate function and individually
  best-effort, so a failed phase never fails the audit.
- **HTML reports + share links** (2026-09) — `findings_to_html` renders a
  self-contained, escaped, print-friendly report; `GET /audit/report/{id}`
  and `GET /audit/shared/{token}/report` serve it; the AuditPanel shows
  recent audits with Report / Share / Export actions (the endpoints
  existed for months with no UI — now surfaced). CLI: `jambu report`,
  `jambu share` prints both JSON + HTML URLs.
- **Audit monitors** (`backend/modules/audit_monitor.py`, 2026-09) —
  recurring audits that diff each run's active findings against the
  previous run (new / resolved / persisting) and alert on regressions via
  desktop notification + optional webhook. **Visual regression**: the
  run screenshot is stored and pixel-diffed against the previous run
  (`backend/modules/visual_diff.py`), alerting past
  `visual_threshold_pct` (default 2.0). Scheduler runs in the engine
  lifespan; CLI: `jambu monitor add|list|rm|run|runs`; UI: Monitors panel
  (`browser-app/src/components/monitors/MonitorsPanel.tsx`). Shares the
  exact pipeline (`_audit_event_stream`) with `/audit/run`, so dismissals
  and dedupe apply identically.

### Real problems this solves
- "Most websites block iframe embedding" → the proxy endpoint fixes
  that and is the single most important piece of browser plumbing.
- "I need to *see* what the audit is collecting" → the DevTools tabs
  turn opaque telemetry into a user-visible waterfall.
- "I need to look like a different browser every session" →
  fingerprint rotator.
- "I need to *do* things, not just read" → form filler, computer use,
  Playwright.

### What still hurts (improvement targets)
0. ~~No deterministic clock / network shaping / JS coverage~~ — shipped
   2026-10-04 (`clock`, `throttle`, `coverage` flow options; see
   `tests/test_browser_determinism.py`). Still missing: multi-tab steps
   (`expect_page`/`new_tab`), response-body `patch`/contract assertions,
   auth recipes (basic/digest/OAuth-PKCE + vault-backed personas), and
   one-bundle artifact manifests for CI.
1. **Desktop browser rendering** — the Tauri pane streams live frames over a
   CDP `Page.startScreencast` channel (~30–60 FPS) with the polled screenshot
   as a fallback. **Dual-mode tabs** now also allow a per-tab native system
   webview (`browser_native_view`) for real caret/selection at the cost of
   audit parity (clearly labelled). Remaining: measured desktop spike and
   native-mode parity shims — see `docs/MULTIWEBVIEW_PLAN.md`.
2. **DevTools performance-trace comparison** — the network waterfall now
   exports to HAR/CSV (`networkExport.ts` toolbar buttons, resolved
   2026-08), but there's no side-by-side comparison of two audits'
   performance traces yet.
3. **Form filler backend is solid** — locked-vault 500 fixed and MCP
   schema mismatch repaired (2026-08, live-verified on github.com/login);
   remaining work is surfacing detection results in a UI panel beyond
   the existing vault-autofill key icon.
4. **Record / replay shipped** — `backend/modules/session_recorder.py`
   + `/sessions/recordings/*` routes (2026-08): record a scripted run,
   replay it with per-step results; verified live end-to-end, with a
   Recordings panel (2026-08).

> **Resolved 2026-08:** the proxy response cache listed here as a gap is
> now implemented — `backend/core/response_cache.py` (LRU, TTL 60 s,
> 50 MB budget) wired into `backend/routes/proxy.py` with a `_cb`
> cache-bust query param, hit/miss proxy logging, and 28 tests
> (`tests/test_response_cache.py`, `tests/test_proxy_log.py`).

---

## 3. DeepNet — reach what the surface web hides

**Headline value:** Multi-engine search, knowledge graph, Tor routing, P2P
federation — the information-access surface a normal browser can't offer.

### What exists today
- **Multi-engine metasearch** (`backend/modules/search.py`, 315 LOC) —
  SearXNG primary (90+ engines), DuckDuckGo fallback, Google last-resort.
  SOCKS-aware for Tor.
- **SearXNG fork** (`searxng/`, 142 MB vendored) — full source tree of
  the metasearch engine; config at `searxng-config/`.
- **SOCKS5 / Tor transport** (`backend/core/socks.py`) — drop-in
  `make_async_client()` wrapper, lazy-imports `httpx-socks`.
- **Dynamic VPN** (`backend/core/vpn/`, ~1.3k LOC; `docs/VPN.md`) — layered
  egress: a **tunnel** (WireGuard/OpenVPN) forms the base, a **pool** of proxy
  endpoints sits on top with rotation (failover/round_robin/random/
  least_latency), per-session stickiness, consecutive-failure quarantine,
  EWMA latency, and an optional background health probe. Fail-closed by
  default; credentials redacted in every output. Reached through
  `make_async_client()` (so all outbound HTTP inherits it) and
  `BrowserSession` (sticky endpoint at launch). Surfaces:
  `/vpn/status|config`, `/vpn/select`, `/vpn/probe`, `jambu vpn status|up|down`,
  MCP `vpn_status|vpn_select|vpn_probe`.
  Inert unless `JAMBU_VPN_ENABLED=1`; `JAMBU_VPN_DRY_RUN=1` for rootless/CI.
  Tests: `tests/test_vpn.py` (103).
- **Knowledge graph** (`backend/modules/knowledge_graph.py`) — entity
  extraction, relationship inference, topic clustering, persistence,
  neighborhood explorer (depth-limited ego subgraph).
  Exposed via `/knowledge/*` (ingest, graph, search, stats, entity,
  entity/{id}/neighborhood, clusters).
- **P2P discovery** (`backend/modules/p2p_discovery.py`) — mDNS/UDP
  peer discovery for a multi-node research mesh. Single-node in practice:
  finds nothing unless other Jambubrowser nodes run on the same LAN.
- **Simulation compute** (`backend/decentralized/simulation/`,
  `docs/SIMULATION_COMPUTE.md`) — decentralised job execution: the spec is
  canonicalised and `sha256`-hashed *before* dispatch (optional
  `module_digest` pins the artefact), the job is priced in DCT and its USD
  value selects the verification tier, replicas run concurrently across
  registered nodes and are compared with the `numeric` comparator, and the
  job settles **only** if they agreed. Disagreement or an unmet tier means
  `QUARANTINED` with `charged_dct = 0`. Replicas are judged against the
  per-path **median**, so a strict majority settles and the outlier is named
  (`MATCH_CONSENSUS`) instead of the first responder being trusted; an even
  split is `disputed` and blames nobody. Failing nodes are quarantined for a
  self-healing window and disagreeing nodes are deprioritised from the
  `verification` scorecards the mesh already records. `idempotency_key`
  makes retries free; `/simulation/jobs/{id}/evidence` signs a
  `compute_simulation` bundle. Surfaces: `/simulation/*`, `jambu sim`, MCP ×4.
  A durable queue (`JAMBU_SIM_QUEUE=1`, `POST /simulation/submit?queued=1`,
  `jambu sim run --queued`) drains QUEUED rows FIFO via `SimulationWorker` and
  re-queues RUNNING jobs a crashed process left behind.
- **Numeric verification comparator**
  (`backend/decentralized/verification.py`) — solver output is compared as
  numbers under absolute/relative tolerances with the deviation's JSON path
  reported. Replaces difflib, which scores `100.0` vs `1000.0` at 0.909
  and would certify a 10× error as a MATCH. A replica that drops a numeric
  field is a MISMATCH; anything unparseable is `ERROR`, never a pass.
- **Federated RAG** (`backend/modules/federated_rag.py`) — query trusted
  peers for answers; routes at `/p2p/*`. Returns empty results with no
  peers on the LAN.
- **Risk shield** (`backend/modules/risk_shield.py`) — URL risk
  assessment before visiting.
- **Shadow browser** (`backend/modules/shadow_browser.py`) — autonomous
  background research without user interaction. Nothing starts it on a
  schedule; `POST /shadow/start` and `/shadow/stop` are gated behind
  `JAMBU_ENABLE_EXPERIMENTAL=1` (501 by default).
- **Privacy manager** (`backend/core/privacy.py`, 433 LOC) — 4 modes
  (Standard / Enhanced / Maximum / Local-Only), PII detection,
  tracking protection, network isolation.
- **Vault** (`backend/core/vault.py`, 567 LOC) — Fernet (AES-128-CBC +
  HMAC-SHA256) credential storage with PBKDF2 (480k iterations),
  machine-specific salt.
- **SSRF protection** (`backend/core/security.py`) — `is_safe_url`
  blocks private IPs and unsafe schemes on URL endpoints; the browser
  request policy additionally resolves hostnames and pins the decision.
- **Missions** (`backend/modules/missions.py`) — cron-based background
  research scheduler. Fixed 2026-09: create/list/stop round-trip through
  one store, `/mission/start-scheduler` actually starts the loop, the
  engine wires a real research handler, and run state survives reloads.
  Results persist to `mission_results` (`/mission/{id}/results`).

### Real problems this solves
- "I want search results that aren't SEO-spam" → SearXNG over 90 engines.
- "I want to research a topic anonymously" → Tor + SOCKS routing.
- "I want my local nodes to share knowledge" → P2P + federated RAG.
- "I want to research a topic, leave, and come back to results" →
  mission scheduler + knowledge graph.

### What still hurts (improvement targets)
1. ~~Knowledge graph has no neighborhood view~~ — shipped 2026-10-03:
   `get_neighborhood()` + `GET /knowledge/entity/{id}/neighborhood`.
2. **Federated RAG has no trust model surfaced to the user** — peers are
   "trusted" but the user can't see or revoke.
3. ~~Missions have no results browser~~ — `MissionResultsViewer.tsx`
   ships with the desktop app against `/mission/{id}/results`.
4. **P2P / federated / consensus features are single-node in practice** —
   the routes and MCP tools work, but with no second Jambubrowser node on
   the LAN discovery finds no peers, federated queries return empty, and
   consensus votes are local-only. They remain enabled (they are
   functional, just inert alone); consider hiding them in the UI until a
   peer is actually discovered.

---

## 3.5 QA team — managed test cases (the automation-tester layer)

**Headline value:** Managed test cases with verdicts, self-healing,
data-driven matrices, API assertions, and a flake-quarantined CI gate —
the daily loop of a manual + automation QA team, run by AI.

### What exists today (2026-09, Milestones 1–3)
- **Managed cases** (`backend/modules/qa_cases.py`, routes `backend/routes/qa.py`)
  — case = goal + steps + severity + owner; every run persisted with a
  verdict; heal events propose-only (accepting is the ONLY step mutator);
  per-case stats (pass/heal/flake rates). NL authoring: `POST /qa/from-goal`
  (template plan → stored case) and `jambu qa create --goal "test login"`.
- **Datasets + binding** (`backend/modules/qa_datasets.py`) — `{{placeholder}}`
  binding order: dataset row → env var → vault (`vault_<name>` keys pull the
  case host's credential password; secrets never live in the dataset) →
  unbound fails the run loudly. One case × N rows = N verdicts.
- **Flake policy** — a failed run auto-retries once; a retry that passes is
  `flaky` (green for the gate, counted); ≥3 flakes in 10 runs auto-quarantines
  the case (runs refuse with 409 unless `force`); 5 straight clean passes
  auto-promote it back. Thresholds: `JAMBU_QA_FLAKY_AFTER`,
  `JAMBU_QA_PROMOTE_STREAK`.
- **API steps** — `{"action": "api", "method", "url", "json", "expect_status"}`
  runs via the browser context (shared cookies), plus `assert_status`,
  `assert_json` (dot/index path), `assert_latency`, `assert_schema`,
  `assert_header`. Non-GET requires `approve` like every mutating action.
- **CI exports** — JUnit XML (`/qa/cases/{id}/junit`, `jambu qa run --junit`)
  and SARIF 2.1.0 (`/qa/cases/{id}/sarif`, `jambu qa run --sarif`) with
  stable rule ids (QA001…) + fingerprints so code scanning dedupes.
- **Codegen parity** — API steps export to Playwright's `request` fixture
  (`flow_to_playwright`), so exported specs keep UI + API assertions.
- **Viewport matrix** — `run_case(viewport_matrix=...)` composes
  `BrowserAgentService.run_matrix` variants with cases: the grid is dataset
  rows × viewport variants, cells run concurrently under the session-cap
  semaphore, each cell a first-class persisted `qa_run` tagged with
  `variant` (`qa_runs.variant`); `run_ids`, `by_variant` rollups, and
  variant-labelled JUnit (`[row 0/2 · mobile]`, `[desktop]`).
  `jambu qa run --viewport NAME=WxH` (repeatable) builds it from the CLI.
- **QA dashboard** — `/qa/overview` aggregate feed + lazy `QaPanel`
  (`browser-app/src/components/qa/QaPanel.tsx`, sidebar "QA"): suite
  pass/heal/flake/quarantine cards, per-case rates, one-click Run /
  Quarantine / Unquarantine. Panel tests: `QaPanel.test.tsx` (4 passed).
- CLI: `jambu qa create|list|run|heals|accept|reject|quarantine|unquarantine|auto-retry|dataset`.

### Real problems this solves
- "My E2E selectors rot every sprint" → propose-only heals with an audit trail.
- "The red gate nobody trusts" → flake counting + auto-quarantine + auto-promote.
- "UI says OK but did the backend actually persist?" → API steps share the
  browser session's cookies.
- "One test, fifty data rows" → datasets with vault-backed secrets.
- "CI needs native formats" → JUnit + SARIF, exit codes 0/1/2.
- "Desktop passed, mobile is red" → one case × datasets × viewports in a
  single run, visible per-variant, without the CLI (dashboard panel).

### What still hurts (improvement targets)
1. Jira/Linear export shipped (`findings_to_jira_issues`,
   `findings_to_linear_issues`, `/audit/export/jira|linear`, `jambu audit
   --jira/--linear`) — teams still need two-way sync server-side.
2. ~~SARIF severity is per-case~~ — fixed 2026-10-03: `step_level()` in
   `qa_datasets.py` downgrades infra-class reasons (target not found, wait
   timeout, stale ref) by one SARIF notch so assertion failures keep
   their severity. Per-step

   browser-flow SARIF shipped separately (`flow_report_to_sarif`,
   `jambu test --sarif`) so CI can attribute failures to individual steps.

---

## 4. Developer — embed Jambubrowser into other tools
## 4. Developer — embed Jambubrowser into other tools

**Headline value:** Other programs can use Jambubrowser as a library,
service, or agent — via CLI, MCP, eval framework, or plugins.

### What exists today
- **CLI tool** (`cli/`) — `jambu` command-line client + GitHub Action
  for CI/CD (`dd61dd7 feat(cli): jambu CLI tool + GitHub Action`).
- **MCP server** (`tools/mcp/`) — 54 tools exposed over Model Context
  Protocol, so Claude / Cursor / other MCP clients can drive Jambubrowser.
  Tests: `tests/test_mcp_server.py` (stdio smoke).
- **Eval framework** (`backend/eval/`, ~1.5k LOC) — harness, metrics,
  report, store, runners, 8 pre-defined task suites (`smoke`, `gaia`,
  `webarena_mini`, `webshop`, `swebench`, `memory`, `privacy`,
  `alfworld`).
- **Test council** (`tests/council.py`) — runs every gate in one command.
  Wired into `make test-council`.
- **Plugin system** (`backend/plugins/manager.py`) — load/configure
  plugins.
- **Supply chain verifier** (`backend/core/supply_chain.py`, 314 LOC) —
  SHA-256 hash check on every installed `.py` file, tracks
  known-good hashes in `~/.dependency_hashes.json`.
- **API key + billing** (`backend/routes/api_keys.py`, `backend/routes/billing.py`,
  `api_keys` + `audit_usage` tables) — programmatic access + per-key
  usage metering (billing is still a Stripe stub).
- **Teams** (`backend/routes/teams.py`, 196 LOC, 13 endpoints) — full CRUD
  for team-scoped finding assignments, activity feed, stats.

### Real problems this solves
- "I want `jambu audit https://my-app` in my terminal" → CLI.
- "I want my AI editor to be able to run Jambubrowser tools" → MCP.
- "I want to know if my change to a prompt made the agent worse" →
  eval framework + council.
- "I want this to fit into a CI gate" → GitHub Action.

### What still hurts (improvement targets)
1. **CLI packaging shipped** — `pyproject.toml` exposes the `jambu` entry
   point (`audit`, `quick`, `history`, `share`, `tiers`, `health`,
   `status`, `diff`), with 13 tests in `tests/test_cli_jambu.py`.
   Remaining: publish to PyPI/Homebrew and add `jambu watch`.
2. **MCP docs shipped** — `docs/MCP_TOOLS.md` documents the 54 canonical
   tools from `backend/mcp_tools/` (one module per family, registered by
   `backend/mcp_server.py`), with a drift test
   (`tests/test_mcp_docs_generator.py`). The undocumented second server
   in `tools/mcp/server.py` was retired — its surface is superseded by
   `backend/mcp_server.py`.
3. **Eval tasks live in `backend/eval/tasks/` but there's no benchmark
   dashboard** — results are in `tests/.artifacts/council.json` JSON.
4. **Supply chain verifier has no "regenerate baseline" workflow** —
   after a legitimate dep update the user must re-hash manually.
5. **Plugin manager is minimal** — no plugin discovery, no manifest
   spec, no examples.

---

## Cross-cutting capabilities (don't fit one pillar)

These touch every pillar and are the platform's connective tissue:
- **Security middleware stack** (`backend/core/`) — 9 middlewares:
  access log, request ID, trusted host, security headers, request
  timeout, GZip, body size limit, rate limit, error sanitization.
- **Audit log** (`backend/core/audit.py`, 369 LOC) — SHA-256 hash chain,
  PII redaction, tamper-evident.
- **WebSocket layer** (`backend/engine_runtime.py`) — per-IP caps,
  client_id validation, broadcast helpers for agent state + audit.
- **Tauri 2 desktop shell** (`browser-app/src-tauri/`) — native
  orchestrator, deep links (`jambubrowser://`), auto-updater.
- **iOS companion** (`ios-app/`, 2,949 LOC SwiftUI) — GatewayService,
  KeychainService, BackgroundTasks.

---

## How to use this map

- **Adding a feature?** Decide its pillar first, then add the file path
  to that pillar's section in this doc.
- **Reviewing a PR?** The pillar grouping is the rubric — if a change
  doesn't fit any pillar, question whether it belongs.
- **Pitching the product?** Lead with the four one-line values from the
  table at the top.
