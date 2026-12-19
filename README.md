# Jambubrowser

**A local-first, auditable browser runtime for AI agents — and a research harness for the questions that make agentic browsing trustworthy.**

[Research agenda](docs/RESEARCH.md) · [Readiness report, November 2026](docs/research/agent-browser-readiness-2026.md) · [2026 gap report](docs/research/browser-science-gaps-2026.md) · [Research artifacts](docs/research/) · [Architecture](docs/ARCHITECTURE.md) · [Air-gap & egress](docs/EGRESS.md) · [Evidence bundles](docs/EVIDENCE.md) · [MCP tools](docs/MCP_TOOLS.md) · [llms.txt](llms.txt)

---

## Abstract

Agents can already drive browsers. What they cannot yet do reliably is *know what they are acting on*, *stay inside authority granted by an operator*, and *prove what happened afterwards*. Most systems treat those as prompt-engineering problems. This project treats them as systems problems: observation, action, authority, and evidence.

Jambubrowser is a local-first runtime in which a Python engine drives Chromium through Playwright, exposes the browser over HTTP and the Model Context Protocol (MCP), and records the steps it takes in a hash-chained receipt. The repository is also a research harness. It contains the mechanisms we are testing, the tests that currently pass, the live checks we have run, and an explicit list of claims we do **not** yet make.

The current position is deliberately narrow:

- **Usable today:** deterministic web-app testing, air-gapped local browsing (`offline` default), deterministic security-gap reports, scripted flows, telemetry, evidence bundles, and hardened browser sessions with allowlists and approvals.
- **Prototype:** observation-driven browsing (`browser_task`), the native agent loop, and the security model around model-supplied policy.
- **Not claimed:** a standard web-agent benchmark score, injection immunity, or production readiness as a general consumer browser.

The strategic bet is that, after the retreat of standalone agentic browsers and the collapse of hosted browser-hour pricing, the durable differentiator is not the renderer. It is the **control and proof plane** around the browser. The evidence for that claim — product landscape, benchmark reality, standards and security — is in the [readiness report](docs/research/agent-browser-readiness-2026.md).

---

## Research questions

| ID | Question | Why it matters | Current status |
|---|---|---|---|
| **RQ1** | Can ref-addressed observation with live identity validation eliminate wrong-element actions under DOM mutation? | Wrong-element clicks are a silent, high-consequence failure mode; stale refs are the usual cause. | Mechanism implemented; unit and live-browser checks pass; no controlled study yet. |
| **RQ2** | Does an observation-driven observe→act loop outperform plan-once tool calling on real websites? | The native agent previously chose tool arguments before seeing a page, which cannot generalise to live UIs. | `browser_task` implements the loop; plan-once remains the default planner. Comparative study specified, not run. |
| **RQ3** | Can deterministic capability controls contain prompt injection better than classifier-based detection? | Adaptive attacks bypass most detectors; environment controls are the only ones that survive incidents. | Engine-origin denylist, allowlists, approvals and receipting implemented; adaptive evaluation not yet run. |
| **RQ4** | What is the cost/accuracy frontier of local-first browsing versus cloud-planner architectures? | Local execution preserves sessions and privacy but may lose planning quality; cloud planners see the page but widen the trust boundary. | Local providers supported; no published cost/accuracy curve. |
| **RQ5** | Can tamper-evident receipts make agent actions independently auditable without trusting the runtime? | Auditability is the product thesis; a log the producer can forge is not evidence. | Append-only hash chain from genesis, Merkle root, Ed25519 bundles and full-chain verification in the standalone verifier implemented/tested; no external timestamp anchor or receipts UI yet, and the real-model study is ungraded. |
| **RQ6** | Can one egress policy enforce no-public-egress without breaking local web-app testing? | "Local-first" is meaningless if a subresource, model call or scraper can leave the machine. | `offline` is the default; one policy covers browser routing, navigation and engine HTTP; tested, plus an opt-in kernel isolation wrapper (macOS Seatbelt / Linux netns) with startup fail-closed check. |
| **RQ7** | Does a deterministic, non-exploiting security-gap report change what developers fix? | Agents should surface openings, not only complete tasks; the report must be useful without being a penetration test. | Passive checks and bounded same-origin probes implemented; developer study not run. |

The full protocol — conditions, metrics, baselines, falsifiers, and threats to validity — is in [`docs/RESEARCH.md`](docs/RESEARCH.md). The November 2026 readiness report, including the code audit and the external literature review, is in [`docs/research/agent-browser-readiness-2026.md`](docs/research/agent-browser-readiness-2026.md).

---

## Mechanisms under test

### M1. Ref-addressed observation with live identity validation

An observation returns a catalog of interactive elements with short refs (`@e1`, `@e2`, …). Actions address the ref, not a CSS selector. Before dispatch, the runtime compares the element's live tag and accessible name with the catalog; if the page moved the ref, changed the element, or a later snapshot reused the position, the action fails with `stale_ref` instead of clicking the wrong thing.

- **Invariant:** an approved action either reaches the element the operator saw, or reaches nothing.
- **Implementation:** `backend/modules/browser_page.py` (`SNAPSHOT_JS`, `DESCRIBE_REF_JS`), `backend/modules/browser_agent.py` (`act`).
- **What would falsify it:** a reproducible page that changes an element between snapshot and dispatch while keeping tag and accessible name identical, causing a wrong-element action. The current check is necessary, not sufficient; stable server-side handles are the next step.

### M2. Observation-driven browser sub-agent

`browser_task(url, goal)` opens a hardened session, observes the page, asks the configured model for exactly one action, dispatches it through the session's rails, and repeats up to a bounded step count. Risky elements stop at `approval_required`; the tool never approves on the model's behalf. The result is quarantined as untrusted data before synthesis.

- **Invariant:** the model chooses an action *after* seeing the page, not before.
- **Implementation:** `backend/agent/builtin_tools.py`; schema `browser_task_result` in `backend/core/schemas.py`.
- **What would falsify it:** on a controlled task suite, the loop fails to improve success over plan-once at equal token and step budgets, or its gains disappear when the planner is given the same observation.

### M3. Capability-scoped sessions

A session carries an allowlist and approval policy, and the runtime enforces them on every navigation and action. The engine's own HTTP surface is a hard deny, including loopback spellings and DNS aliases that resolve to loopback. Risky element names (`buy`, `pay`, `delete`, `send`, …) require explicit approval. Password, OTP and payment-card values are masked at the snapshot layer; typed values are redacted from receipts.

- **Invariant:** page content cannot widen the session's authority, reach the engine, or read a credential.
- **Implementation:** `backend/core/security.py` (`is_engine_url`), `backend/modules/browser_agent.py`, `backend/modules/browser_debug.py` (`NetworkPolicy`), `backend/routes/vault.py`, `backend/core/approval.py`.
- **Authority modes:** **signed approvals are the default boundary** (`JAMBU_BROWSER_APPROVAL_MODE=signed`, legacy `JAMBU_BROWSER_REQUIRE_SIGNED_APPROVALS=1` also accepted): model-supplied `approve` is ignored and risky/input actions require an admin-issued, short-lived, one-time HMAC token bound to session, page URL, exact action/target/payload (or a full flow step), served by `POST /browser/sessions/{id}/approvals` (or `/approvals/pending` for the last blocked action). `JAMBU_BROWSER_APPROVAL_MODE=boolean` is the explicit trusted-local opt-out; unknown values fail closed to `signed`. Operator env vars (`JAMBU_BROWSER_ALLOWED_DOMAINS`, `JAMBU_BROWSER_FORCE_APPROVAL`, `JAMBU_BROWSER_FORCE_SCRUB_PII`) cap what a model-supplied session open can ask for.
- **Honest limit:** signed mode requires `JAMBU_BROWSER_APPROVAL_SECRET` (or `_FILE`) and `JAMBU_ADMIN_API_KEY` before risky actions can be approved; the desktop Agent Browser pane collects the admin key in the per-action approval card, and `browser_task` keeps a session open with `pending_approval` and resumes with `resume_session_id` + `approval_token`. Without those secrets the default mode denies risky actions rather than silently falling back to the boolean.

### M4. Quarantine boundary with typed schemas

Web tools are marked untrusted. Their output is extracted into a closed JSON schema by a separate, tool-less model call; free-text fields are capped and rendered as data, never as instructions. If extraction fails, the prose is dropped rather than passed through.

- **Invariant:** raw page prose never reaches the privileged synthesis prompt.
- **Implementation:** `backend/core/observations.py`, `backend/core/quarantine.py`, `backend/core/schemas.py`.
- **What would falsify it:** an extraction schema that permits a control field to carry free text, or a tool marked trusted that returns page-derived text.

### M5. Evidence chain

The session appends each recorded browser step to a hash chain. It exposes a Merkle root, and evidence bundles sign a canonical payload with Ed25519 so a third party can verify what was signed without running the engine.

- **Invariant:** a consequential action cannot be removed or altered without breaking the chain.
- **Implementation:** `backend/core/receipt_chain.py`, `backend/modules/browser_agent.py` (receipts), `backend/decentralized/evidence.py`, `scripts/verify_evidence_bundle.py`.
- **Honest limit:** the append-only chain now starts at genesis and never truncates, every flow step/direct action records a receipt (including refusals and failures), and both server and standalone verifiers replay each `step_hash`, link, count, chain head and Merkle root. Remaining gaps: the in-memory session log is only preserved when exported as an evidence bundle; there is no external timestamp/SIEM anchor by default, no receipts UI, and the signing key still lives on the producer host unless moved to KMS/vault.

### M6. Deterministic flow language

A declarative flow vocabulary (`navigate`, `click`, `type`, `press`, `select`, `upload`, `download`, `wait`, assertions, network mocks, clock and throttle control) makes a browser task replayable. A successful flow can be exported as a Playwright test.

- **Invariant:** a flow that passes once can be re-run against the same fixtures and produce the same result.
- **Implementation:** `backend/modules/browser_flow.py`, `browser_step_actions.py`, `browser_assertions.py`.
- **What would falsify it:** a flow whose result depends on wall-clock time, network jitter, or element order that the deterministic controls do not pin.

### M7. Single egress policy with an air-gapped default

`EgressPolicy` is the one definition of reachable: `offline` (loopback only),
`local` (loopback + private LAN) or `online` (explicit public opt-in). Browser
subresources, navigation, redirects, WebSockets, `api` steps and the engine's
own HTTP clients all consult it. The default is `offline`; a public URL is
refused before the request is issued.

- **Invariant:** with `offline` selected, no browser or engine HTTP request
  reaches a non-loopback destination.
- **Implementation:** `backend/core/egress.py`, `make_async_client` in
  `backend/core/socks.py`, `NetworkPolicy` in
  `backend/modules/browser_debug.py`, and opt-in kernel isolation in
  `backend/core/egress_isolation.py` (macOS Seatbelt / Linux netns wrapper,
  startup fail-closed check, `GET /egress` `isolation` status).
- **Honest limit:** the default guarantee is application-layer; enable
  `JAMBU_EGRESS_ISOLATION` + the wrapper for a kernel-level guarantee on macOS
  Seatbelt or Linux `unshare --net`. The Linux netns tests passed live on a
  Linux VM/container kernel (root and non-root after the unprivileged-userns
  sysctl) and are wired into a dedicated Linux CI job; they skip on macOS.
- **What would falsify it:** a browser or engine path that reaches a public
  address in `offline` mode.

### M8. Deterministic security-gap report

Every `browser_task` result carries a `security` block: missing headers, cookie
flags, unsafe forms, mixed content, DOM anti-patterns, storage of credential-like
keys, and — in local mode — a bounded same-origin probe list for exposed
development artifacts. Each finding has evidence, severity and remediation; the
report is not generated by an LLM.

- **Invariant:** a local-app test reports the gaps it can see without
  exploiting them or leaving the origin.
- **Implementation:** `backend/modules/security_gaps.py`; exposed at
  `GET /browser/sessions/{id}/gaps` and `?gaps=true` on the snapshot.
- **Honest limit:** passive checks are not a penetration test; a clean report
  is not a security guarantee.
- **What would falsify it:** a reported gap with no reproducible evidence, or a
  probe that leaves the tested origin.

### Iteration note: the November 2026 P0 tranche

The first implementation tranche after the readiness audit landed on
13 November 2026. It is an engineering change, not a benchmark result:

- an engine-origin denylist that also covers DNS aliases to loopback;
- assertion messages that report a fingerprint rather than the observed value;
- an opt-in credential-reveal endpoint;
- password/OTP/card masking in snapshots and typed-value redaction in receipts;
- stale-ref clearing plus live identity validation before dispatch;
- a working MCP `DELETE` for session close;
- `browser_task`, a bounded observe→act browser tool with approval stops;
- executable replanning and observation-based synthesis in the agent loop;
- approval rails on by default in the agent pane, with an explicit Approve checkbox;
- loopback-only Docker publishing;
- a single egress policy with `offline` as the default, and per-session
  `network_mode` for local web apps;
- a deterministic security-gap report attached to every `browser_task` result,
  with passive checks and bounded same-origin probes.

The corresponding regression suite is `tests/test_agent_browser_p0.py`. The
mechanisms remain hypotheses until the protocol in
[`docs/RESEARCH.md`](docs/RESEARCH.md) is run; the evidence table below records
what has actually been exercised.

---

## Evidence status

This table is intentionally conservative. "Live" means a real Chromium process was driven on a local fixture or a public page; it does not mean a controlled experiment.

| Area | Implemented | Unit tests | Live browser check | Benchmark | Claim |
|---|---|---|---|---|---|
| Ref integrity (`stale_ref`) | Yes | Yes | Yes — mutated DOM refused | Not yet | Mechanism works; sufficiency unproven |
| `browser_task` observe→act | Yes | Yes | Yes — click and read on a local page | Not yet | Can browse a simple page; comparative gain unknown |
| Engine-origin denylist | Yes | Yes | Yes — engine URL refused | Not yet | Closes the demonstrated vault path |
| Single egress / air-gap modes | Yes | Yes | Yes — public URL refused in `offline` | Not yet | Application-layer guarantee; opt-in kernel isolation (Seatbelt/netns) |
| Security-gap report | Yes | Yes | Yes — local fixture, exposed `.env` | Not yet | Deterministic gaps + openings; not a pen test |
| Credential reveal gate | Yes | Yes | Endpoint test | Not yet | Disabled by default |
| Password/OTP masking | Yes | Static + live snapshot | Yes | Not yet | Values absent from snapshot |
| Receipt redaction | Yes | Yes | — | Not yet | Typed values absent from receipts |
| Quarantine boundary | Yes | Yes | — | Not yet | Schema validation; coverage gaps |
| Evidence bundles | Yes | Yes | — (in-process fake page + standalone verifier) | Not yet | Signature, full chain + Merkle root verified; MCP evidence tool + REST; no external anchor/receipts UI |
| Deterministic flows | Yes | Yes | Yes | Not yet | Usable as a test runner |
| Standard agent benchmark | No | — | — | — | **No score claimed** |

The reproducible evaluation plan — a 25-task local suite, a snapshot-fidelity suite, an injection suite, and the WebArena-Verified 258-task hard subset — is specified in [`docs/RESEARCH.md`](docs/RESEARCH.md). Results will be published with task hashes, model revisions, seeds, prompts and per-task artifacts.

---

## System at a glance

```
┌─────────────────────────────────────────────────────────────────────┐
│  Clients: React/Tauri UI · CLI (`jambu`) · MCP clients · HTTP API   │
└───────────────────────────────┬─────────────────────────────────────┘
                                │
┌───────────────────────────────▼─────────────────────────────────────┐
│  FastAPI engine                                                     │
│  ┌────────────────┐  ┌────────────────┐  ┌───────────────────────┐  │
│  │ Agent loop     │  │ Browser runtime│  │ Quarantine / evidence │  │
│  │ plan + observe │  │ sessions, refs │  │ schemas, receipts,    │  │
│  │ → act → verify │  │ policy, telemetry│ │ Merkle, Ed25519      │  │
│  └───────┬────────┘  └───────┬────────┘  └───────────┬───────────┘  │
│          │                   │                       │              │
│  ┌───────▼───────────────────▼───────────────────────▼───────────┐  │
│  │ LLM providers (local + cloud) · memory · knowledge graph      │  │
│  └───────────────────────────────┬───────────────────────────────┘  │
└──────────────────────────────────┼──────────────────────────────────┘
                                   │
                    ┌──────────────▼──────────────┐
                    │ Playwright / Chromium (CDP) │
                    │ local browser, real pages   │
                    └─────────────────────────────┘
```

The detailed module map is in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md); the exhaustive capability inventory is in [`docs/FEATURE_MAP.md`](docs/FEATURE_MAP.md).

The runtime still contains legacy one-shot browser tools alongside the hardened session engine. Consolidating them into a single dispatcher is an explicit research-engineering task, not a finished property.

---

## Quick start

Requirements: Python 3.10+, Node.js 20+, and Chromium for Playwright.

```bash
git clone https://github.com/pmaero-byte/jambubrowser.git
cd jambubrowser

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
python -m playwright install chromium

python engine.py          # serves http://127.0.0.1:8001
```

The default egress mode is **`offline`**: browser and engine HTTP requests may
reach loopback only. To test a local web app, keep it. To use cloud models, web
search, or remote sites, opt in explicitly:

```bash
export JAMBU_EGRESS_MODE=local    # add private LAN / Docker
export JAMBU_EGRESS_MODE=online   # explicit public internet
```

See [`docs/EGRESS.md`](docs/EGRESS.md) for the modes, the single choke point,
and what is not covered.

The frontend is a React 19 + Vite app with a Tauri desktop shell:

```bash
cd browser-app
npm install
npm run dev               # web target, port 1420
npm run tauri dev         # desktop target
```

Docker is available for the engine only. The compose file binds the engine to
loopback because it is an administrative surface:

```bash
docker compose up --build
curl http://127.0.0.1:8001/health
```

### Model providers

The runtime is local-first and provider-agnostic. To force local inference and
refuse cloud calls:

```bash
export JAMBU_LLM_PROVIDER=auto
export JAMBU_LLM_LOCAL_ONLY=true
```

Provider setup and the fail-closed local-only semantics are documented in
[`docs/LOCAL_FREE_SECURE.md`](docs/LOCAL_FREE_SECURE.md); the environment
variables are listed in [`.env.example`](.env.example).

---

## Tests and reproduction

```bash
# The P0 regression suite for the mechanisms above
pytest tests/test_agent_browser_p0.py -q

# Backend core (mock providers, no engine required)
make test-backend

# Frontend typecheck, lint and unit tests
make test-browser
```

The repository does not print a hard-coded "all tests pass" count in this
README. Run the suites; the numbers move as the harness grows. The research
protocol specifies which results are per-PR gates and which are nightly.

---

## Repository map

| Path | Contents |
|---|---|
| `backend/agent/` | Agent loop, planner, verifier, tool registry, `browser_task` |
| `backend/modules/` | Browser sessions, Playwright adapter, flows, assertions, telemetry |
| `backend/core/` | Security, quarantine, schemas, vault, database, middleware |
| `backend/mcp_tools/`, `backend/mcp_server.py` | MCP tool surface and transports |
| `backend/routes/` | HTTP API routers |
| `backend/llm/` | Provider protocol, registry, routing, local/cloud providers |
| `browser-app/` | React 19 + Vite + Tauri desktop/web client |
| `cli/` | `jambu` command-line interface |
| `tests/` | Python test suite, including the P0 browser regressions |
| `docs/` | Architecture, research agenda, readiness report, evidence, API and MCP references |
| `docs/research/` | November 2026 readiness report and supporting research notes |

---

## Design principles

1. **Treat the page as untrusted input, not as an instruction source.** Tool output is quarantined or fenced before synthesis.
2. **Fail closed.** An empty allowlist denies everything; an unknown ref denies the action; an engine origin is never reachable.
3. **Observe before acting.** The planner may propose; the executor must see the current page before choosing a target.
4. **Authority is granted, not inferred.** The operator owns the policy; the model does not grant itself permission.
5. **Prove what happened.** Every consequential action should leave a receipt that a third party can verify.
6. **Local first, cloud optional.** The default path runs on the operator's hardware; cloud providers are an explicit choice.

---

## Applications

The runtime is general. The repository also ships an **audit engine** in which six specialist reviewers (security, performance, UX, accessibility, SEO, code quality) consume the same browser telemetry. That application is a demonstration of the runtime, not the research thesis. Its API surface is documented in [`docs/API.md`](docs/API.md); its findings workflow lives under `backend/employees/` and `backend/routes/audit.py`.

---

## Status and limitations

- **The agent loop is a prototype.** It does not yet use a full observation-fed ReAct executor; `browser_task` is a bounded bridge.
- **Tabs and profiles are implemented with remaining limits.** `target=_blank` popups and explicit tabs plus encrypted named storage profiles work; OAuth/SSO choreography, IndexedDB and some conditional/passkey flows remain outside the benchmarked paths.
- **The MCP surface speaks 2026-07-28 with explicit profiles, agent hints and typed errors.** Structured output, MRTR, tasks, resources, OAuth 2.1 and MCP Apps are implemented. Every tool now carries a human-readable title plus conservative `ToolAnnotations` (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`; unknown/future tools default to mutating/destructive/open-world), and `server/discover`, the server card and `FastMCP` expose shared workflow/safety instructions. Engine and validation failures are real MCP tool execution errors (`isError: true`) carrying `_meta["io.jambubrowser/error"] = {code, message, retryable, hint}` with stable codes (`approval_required`, `blocked_domain`, `stale_ref`, `invalid_argument`, `timeout`, …), while legacy direct calls still receive strings. `browser_session_fallback(..., native_image=true)` returns a native MCP `image/png` content block (plus caption text) for multimodal agents instead of inline base64. Snapshots, navigation and actions carry a monotonic `generation`; passing it to `browser_session_act` / `browser_session_act_batch` rejects refs from an older snapshot with typed `stale_ref` before approval or dispatch, even if the ref id was reused. The default profile is `core` (12 tools: browser session lifecycle, receipts/evidence, task/flow/plan and health); `JAMBU_MCP_PROFILE=full` opts into all 60 tools, `curated` exposes 59 without arbitrary execution, and `developer` exposes 8 flow/agent verbs.
- **No standard web-agent benchmark score is claimed.** A 25-task local harness and scripted validation exist; the real-model run is blocked by provider HTTP 402.
- **Security is hardening, not immunity.** Deterministic controls reduce the blast radius of prompt injection; they do not make injection impossible. Signed approval tokens are the default boundary (`JAMBU_BROWSER_APPROVAL_MODE=boolean` is an explicit trusted-local opt-out).
- **The air gap is application-layer.** `offline` blocks every path the engine controls, but a kernel firewall or network namespace is still required for a hard guarantee.
- **The gap report is not a penetration test.** It checks headers, cookies, forms, DOM patterns, storage keys and a fixed same-origin probe list; it does not exploit findings.
- **Desktop verification is macOS-first.** Windows and Linux desktop paths are not yet verified to the same standard.
- **Signed approvals are the default boundary; mandates with per-user/IdP actor RBAC, WORM ledger and leased webhook queue.** Risky actions require admin-issued one-time tokens unless an operator explicitly sets `JAMBU_BROWSER_APPROVAL_MODE=boolean` for trusted local use; the Agent Browser pane renders a per-action approval card and `browser_task` can resume a kept-open session. The **Mandates** tab manages capability-scoped team mandates (origin allowlist, capability subset, action budget, expiry/revocation, per-member `owner/manager/operator/viewer` RBAC enforced at session open and on every mutating action), binds the next session to one, mints actor tokens, and shows the active actor-auth mode. Actor auth supports `signed` HMAC shared-secret tokens (default), `ed25519` per-user EdDSA keypairs (`JAMBU_MANDATE_ACTOR_KEYS_FILE`/`_JSON`; admin-key `POST /browser/mandates/actor-keys` provisions persistent 0600 keypairs atomically with locking so processes share the registry), `jwks` IdP-issued JWT verification (`JAMBU_MANDATE_ACTOR_JWKS_FILE`/`_JSON`/`_URL` with issuer/audience/algorithm checks and an optional persistent file cache `JAMBU_MANDATE_ACTOR_JWKS_CACHE_FILE`), and explicit trusted-local `asserted`; token expiry is stored on the session and revalidated before every mutating action. Legacy zero-member mandates are migrated closed with their creator seeded as owner. Receipts/evidence have a session tab, a global **Archive** tab, a SQLite append-only archive with env-driven retention/max-row rotation, NDJSON/CEF/JSON SIEM export, an HMAC-signed webhook push backed by a durable SQLite retry queue with exponential backoff, dead-letter handling, per-attempt delivery audit rows, leased multi-worker claims and a background sweep worker, plus a WORM-compatible immutable ledger supporting either a write-once 0444 directory (`JAMBU_RECEIPTS_WORM_DIR`) or an S3-compatible Object-Lock bucket (`JAMBU_RECEIPTS_WORM_S3_BUCKET` + lock mode/retention/KMS SSE/checksum, optional `JAMBU_RECEIPTS_WORM_REQUIRED=1` fail-closed). Anchoring still defaults to an honestly labelled offline mock and Solana-memo anchoring works when `JAMBU_MESHPAY_CLUSTER` + keypair are configured; there is no built-in external message broker or WORM lifecycle automation yet; an env-gated live lane (`tests/test_live_integrations.py` + `.github/workflows/live-services.yml`) covers real external JWKS/IdP and S3 Object-Lock WORM once credentials are supplied (skips otherwise).

If you need a production browser agent today, use a maintained hosted runtime and keep a human on consequential actions. Jambubrowser is for researchers and operators who need local control, inspectable behaviour, and an auditable record.

---

## Related work

The design draws on, and is intended to be compared against:

- **Web-agent benchmarks:** [WebArena](https://webarena.dev/), [WebArena-Verified](https://servicenow.github.io/webarena-verified/), [Online-Mind2Web](https://hal.cs.princeton.edu/online_mind2web), [Mind2Web 2](https://osu-nlp-group.github.io/Mind2Web-2/), [WebVoyager](https://arxiv.org/abs/2307.13854).
- **Observation and planning:** [AgentOccam](https://arxiv.org/abs/2410.13825), [D2Snap](https://arxiv.org/abs/2508.04412), [Plan-and-Act](https://arxiv.org/abs/2503.09572), [Agent Workflow Memory](https://arxiv.org/abs/2409.07429).
- **Security and isolation:** [CaMeL](https://arxiv.org/abs/2503.18813), [FIDES](https://arxiv.org/abs/2505.23643), [The Attacker Moves Second](https://arxiv.org/abs/2510.09023), [Meta's Rule of Two](https://ai.meta.com/blog/practical-ai-agent-security/).
- **Interfaces and protocols:** [Model Context Protocol](https://modelcontextprotocol.io/), [WebDriver BiDi](https://www.w3.org/TR/webdriver-bidi/), [WebMCP](https://webmachinelearning.github.io/webmcp/), [Playwright MCP](https://github.com/microsoft/playwright-mcp), [Chrome DevTools MCP](https://github.com/ChromeDevTools/chrome-devtools-mcp).
- **Agentic browser products:** the November 2026 report surveys ChatGPT Atlas, Perplexity Comet, Chrome auto browse, Edge Copilot, Browserbase, Browser Use, Stagehand, Notte, Hyperbrowser, Kernel, Steel and others, with source links.

---

## Contributing

See [`CONTRIBUTING.md`](CONTRIBUTING.md) for setup, project layout, and the gates to run before pushing. Research contributions should state a hypothesis, the condition being changed, the metric, and the falsifier. Security reports: [SECURITY.md](SECURITY.md).

## Citation

If you use this software or the research protocol, cite it via [`CITATION.cff`](CITATION.cff) or:

```bibtex
@software{jambubrowser2026,
  title     = {Jambubrowser: A Local-First, Auditable Browser Runtime for AI Agents},
  author    = {{pmaero-byte}},
  year      = {2026},
  version   = {3.4.0},
  license   = {MIT},
  url       = {https://github.com/pmaero-byte/jambubrowser}
}
```

## License

MIT — see [`LICENSE`](LICENSE).
