# Browser Agents Grew Up; Jambu Still Plans Once

The best independently verified browser agent in November 2026 solves **42.33%** of Online-Mind2Web tasks, not the 90–97% vendors advertise with custom judges, and the best long-horizon desktop agent completes **20.6%** of OSWorld 2.0 workflows. Jambu's latest tranche is real — engine-origin blocking, live ref-identity checks, password masking, executable replanning, a bounded `browser_task`, a unified egress policy with an `offline` default, and a deterministic gap scanner — but the product is still a plan-once planner driving a deterministic Python executor that hands the page to a two-verb sub-agent. Perception is a five-tag DOM walk rather than the accessibility tree Playwright has shipped since 1.63; the primitive action surface cannot submit a form with Enter or survive an OAuth popup; the strongest claims are not CI-verified. The gap to a state-of-the-art browsing tool is six coupled problems: perception, action/session coverage, an observation-fed loop, a 2026 MCP surface, a hard rather than advisory security boundary, and a reproducible number. All six have known designs. None requires a research breakthrough. The 90-day plan fixes truth and availability first, then the loop, then the proof.

## Executive verdict: strong rails, a two-generation perception gap, and no defensible number

A browser tool for AI agents is state of the art in November 2026 only if it clears six bars. It exposes a **computed accessibility tree** with correct names, ARIA state, frame/shadow semantics, and stable refs (Playwright 1.63/1.64-class, or CDP `Accessibility.getFullAXTree`). It supports a **complete primitive action and session model**: press, select, check, hover, focus, scroll, history, tabs/popups, persistent auth, keystroke typing. It runs an **observation-fed control loop** with dynamic replanning and typed, retryable failures. It speaks **MCP 2026-07-28** with structured output, images, multi-round-trip approvals, tasks, resources, and OAuth 2.1 resource binding. It enforces a **policy and approval boundary** a hijacked model cannot widen, backed by verifiable receipts. It publishes a **reproducible number**: standard benchmark, multiple seeds, `pass^k`, cost per success, CI gate.

Jambu meets roughly one and a half of those six. The network policy, receipts, flow language, quarantine, and telemetry are above average. Perception, actions, loop, MCP revision, approvals, and evaluation are below the 2026 baseline. The honest summary: **a credible hardened web-app test runner with an early browsing loop, not a state-of-the-art browsing tool for AI agents.**

| Dimension | Grade (13 Nov → 14 Nov) | Verdict |
|---|---|---|
| Observation | D+ → D+ | Masking improved, structure did not. Five tags/six roles; wrong names for `<label for>` and icon buttons; no ARIA state, bbox, occlusion, or vision. |
| Actions | D → D | Seven nominal verbs, three reachable through `act`; no press/select/check/hover/focus/scroll/history as primitives; typing is `fill`. |
| Tabs and auth | F → F | One page, no `context.on("page")`, no popup/OAuth adoption, no persistent profile, no browser-side secret handle. |
| Reliability | D → D+ | Stale refs fail closed. Assertions never poll; 120 s action default exceeds the 30 s HTTP cap; the manager reaper can kill a live session. |
| Agent loop | F → D− | Replanning executes and `browser_task` exists, but the outer loop is plan-once and the sub-agent has two verbs. |
| MCP surface | C− → C− | `DELETE` works; `gaps=true` is broken; 52 text-only tools, 2025-06-18 protocol, no structured content, images, MRTR, tasks, resources, or OAuth. |
| Security | C → C | Vault oracle and hardened engine-origin path closed, but raw routes still SSRF the engine and the Docker image is an unauthenticated admin/RCE surface. Approval is a model-supplied boolean; coordinate input, uploads, and legacy tools bypass the classifier. |
| Egress | — → D+ | One policy with an `offline` default is real progress, but 15+ runtime paths and local egress services (SearXNG, Ollama, Greenwich, Memory Bridge) bypass it; no OS capture, canary, or credential-removal test. |
| Evaluation | F → F | Wrong golds, any-of substring grading including `"v"`, 0 of 391 browser tests in CI, no benchmark, baseline, seed, `pass^k`, or cost. |
| Observability | B− → B− | Hash-chained receipts and Merkle roots exist; incomplete, not joined to a run, not surfaced, verifier does not walk the chain. |
| Product UX | D → D | Approvals on in the pane. Still no task pane, run center, persisted `AgentTask`, per-action card, receipts view, working stop, or resume. |
| **Overall** | **Not SOTA** | **B− as a scripted test runner; D as a general browsing agent.** |

### The 15 gaps that matter most

| # | Severity | Gap | Evidence | Fix | Effort |
|---|---|---|---|---|---|
| 1 | Critical | Plan-once outer loop; only `browser_task` observes, with two verbs | `backend/agent/loop.py:325-339`; `backend/agent/tools.py:181-204` unused; `backend/agent/builtin_tools.py:364-394,431-578` | Plan-and-execute plus observation-fed ReAct with native tool calls; unify the sub-agent | 10–12 d |
| 2 | Critical | Perception is a five-tag/six-role DOM heuristic | `backend/modules/browser_page.py:1773-1841`; no `Accessibility.getFullAXTree`, no `ariaSnapshotJSON`, no `getByRef`; `/ax-tree` is flat (`backend/routes/browser_sessions.py:703-713`) | Playwright 1.64 `ariaSnapshotJSON` + `getByRef`, or CDP AX with DOM enrichment | 8–12 d |
| 3 | Critical | No tabs, popups, OAuth windows, or persistent auth | `backend/modules/browser_page.py:329`; no `context.on("page")`; `backend/modules/browser_agent_service.py:177-180,408-454` | Tab registry, popup policy, `storage_state` in/out, named profiles | 7–9 d |
| 4 | Critical | Seven nominal acts, only click/type/upload reachable | `backend/modules/browser_agent.py:92,774-923`; MCP documents three (`backend/mcp_tools/browser_sessions.py:176-208`) | Full verb set by ref and selector; timeout; navigate tool | 4–6 d |
| 5 | Critical | Browser failures are soft successes; UI says "succeeded" | `backend/agent/builtin_tools.py:266-361,537-578`; `backend/agent/tools.py:77-91`; `AgentTimeline.tsx:90-101` | Typed `ToolResult(success=False, error_code)`; inspect `status`; honest timeline | 2–3 d |
| 6 | Critical | Approvals self-asserted, session-wide, unresumable | `backend/mcp_tools/browser_sessions.py:176-208`; `AgentBrowserPane.tsx:565-577`; `backend/agent/builtin_tools.py:537-578`; `backend/modules/browser_agent_service.py:267-277`; `backend/routes/browser_desktop.py:333-354` | Server policy, canonical effect descriptor, signed one-time token, resume handle; no forced approval on `run_test`/`desktop_act` | 6–8 d |
| 7 | Critical | Legacy unhardened stack plus unauthenticated admin/RCE surface | `backend/agent/builtin_tools.py:20-53,266-361,762-783`; `Dockerfile:99`; `backend/routes/tools.py:34-89`; `backend/routes/api_keys.py:43-53` | Delete/route legacy; bind loopback, auth every admin route, remove `/tool/save`+`/tool/exec` from non-local binds | 3–4 d |
| 8 | High | Token and cost budgets are fictional | `backend/agent/plan.py:151-156`; `backend/agent/verifier.py:90-97`; `backend/agent/loop.py:423-426,531-534` | Usage sink, `total_tokens`/`cost_usd`, count inner calls, enforce pre/post | 3 d |
| 9 | Critical | Single-shot assertions, 120 s vs 30 s, reaper, no lock, no crash recovery | `backend/modules/browser_agent.py:957-973,1637,1700-1709`; `backend/engine.py:369-380`; `backend/modules/browser.py:690-732` | Poll assertions; 10 s default/120 s ceiling; touch session; lock; crash handlers | 4–6 d |
| 10 | High | `gaps=true` crashes; compact loop hangs; count/render drift | `backend/mcp_tools/browser_sessions.py:136-154`; `backend/modules/browser_debug.py:638-652`; `backend/mcp_http.py:51-53` | Compact-with-gaps or full renderer; drop rows, cap loops; derive counts | 1 d |
| 11 | Critical | CI runs 0/391 browser, 0 bench, 0 egress/gap/P0; golds wrong | `.github/workflows/test.yml:54-70`; `backend/eval/tasks/webarena_mini.py:85-96,111-123`; `backend/eval/tasks/gaia.py:128-138` | Chromium CI, fix golds, exact/number match, local suite, baseline/gate | 8–12 d |
| 12 | High | MCP is 2025-era, text-only, 52 tools, four collisions; `browser_actions` bypasses the hardened session | `requirements.txt:63-64`; `backend/mcp_server.py:20`; `backend/mcp_tools/browser_actions.py:14-107`; `backend/mcp_tools/browser_testing.py:357-409` | 2026-07-28, structured output, images, MRTR, tasks, OAuth; 12-tool core; delete one-shot actions | 12–15 d |
| 13 | Critical | `offline` is a convention, not a boundary: raw routes, subprocesses, local services, and engine SSRF | `backend/routes/research.py:745-815`; `backend/routes/browser.py:151-321`; `backend/routes/audit.py:109-160`; `backend/core/sandbox.py:121-137`; `backend/core/security.py:135-154`; `Dockerfile:99` | One transport and launcher; auth admin; remove raw clients; OS namespace/firewall; capture, canaries, credential removal | 10–12 d |
| 14 | High | Ask→watch→approve→take-over→receipts→resume incomplete | `App.tsx:135-137,151-196`; `AgentBrowserPane.tsx:534-546,702-729`; `appStore.ts:90` | Task pane, run center, persisted `AgentTask`, cards, receipts, stop/resume | 10–12 d |
| 15 | Medium | Gap scanner is noisy and leaks samples: `.env` false criticals, broad markers, root-relative probes, 8×5 s auto-probes; UI hides evidence | `backend/modules/security_gaps.py:410-521`; `AgentBrowserPane.tsx:702-729` | Specific markers, redacted samples, opt-in probes with budget, confidence-adjusted score, seeded fixture, evidence UI | 4 d |

Items 1–11 and 13 are **truth and availability** defects: the product reports things that are not true or stops working while in use. Items 12 and 14–15 are **capability and proof** defects. Do not touch the second group first; every benchmark number produced on a soft-failure, soft-budget, CI-less stack is uninterpretable.

## Scope, method, and the limits of this audit

This report synthesises six external research notes and four read-only code audits (ten streams total) on browser science, agent architecture, standards, security, products, and the `agent-browser-p0` working tree, dated **14 November 2026**, plus the 13 November readiness report and a fresh spot-check of the cited code. The working tree contains uncommitted P0, egress, and gap-scanner changes; line numbers refer to that tree, not `HEAD` or `cf47093`. No code was modified.

Evidence is labelled **verified** (independent third party or primary document), **vendor** (self-reported, judge/harness partly undisclosed), **preprint** (not independently replicated), or **inference** (this report's judgement). Code claims are **local evidence**: checked against file and line, not runtime.

Three limits matter. **No fresh benchmark was run**: the audit environment did not have a runnable project environment (`pytest`, `httpx`, `fastapi`, `mcp`, and Playwright were unavailable in the checkout used for the audits). **The "700 passed, 1 skipped" line is a local implementer run, not a CI result**; CI runs none of the browser, egress, gap, P0, or bench suites. External evidence is dated 13–14 November 2026; live benchmarks drift weekly, and several vendor numbers are judge-sensitive.

"Air-gapped" here means a property of the whole system: the process has no network capability; no non-allowlisted packet left during a fully captured window; the process held no credential or authorization to a remote sink; and the data available was minimized. Jambu currently supports only a weaker claim: **no public egress by policy in offline mode**.

## 2026 was a correction year: measurement improved faster than capability

The defining change is a better instrument, not a smarter agent: audited deterministic evaluators replaced loose string matching, live leaderboards added independent reproduction, agent-as-judge rubrics were human-audited, multi-run reliability became normal, and contamination audits caught harness-level cheating. The capability gains that survive are real but smaller than the headlines: read/search improved substantially, write and long-horizon work modestly, and reliability barely moved.

### Verified capability is low-to-mid 40s, not 90

On **Online-Mind2Web** (300 tasks, 136 live sites), the best independently verified row is **SeeAct + GPT-5 Medium at 42.33%**, at **$171.07 for 300 tasks**; Browser-Use + Claude Sonnet 4 reaches **40.00%** at **$1,577.26** ([HAL/Princeton](https://hal.cs.princeton.edu/online_mind2web)). Vendors claim **97.0%** (Browser-Use Cloud, custom judge), **93.0%** (GPT-5.4), **90.53%** (ABP + Opus 4.6), **90.0%** (TinyFish), **88.2%** (UI-TARS-2) ([Steel](https://leaderboard.steel.dev/leaderboards/online-mind2web/); [Browser-Use](https://browser-use.com/posts/online-mind2web-benchmark)). The 57-point spread is primarily judge and harness, not a clean model comparison. HAL has paused new entries, so **no independent 2026 live-web result was found**.

On **WebArena-Verified** (812 audited tasks, deterministic JSON plus HAR), the best lab-run score is **Kimi K3 at 71.6%**, then Opus 4.8 **71.2%**, GPT-5.6 **69.7%**, Muse Spark 1.1 **69.0%** ([docs](https://servicenow.github.io/webarena-verified/latest/); [Village Atlas](https://atlas.village.dev/benchmarks/webarena-verified)). There is **no official leaderboard and no independent re-run**; the **258-task Hard subset has no published scores** ([Hard subset](https://servicenow.github.io/webarena-verified/latest/getting_started/hard_subset/)). On **OSWorld 2.0** (108 long-horizon workflows), the best is **Opus 4.8 at 20.6% binary / 54.8% partial**, with **318 tool calls** and a **1.6-hour** human median; **69.6%** of tasks take humans over an hour, and every model in the plot falls to **0% above 163 minutes** ([OSWorld 2.0](https://osworld-v2.xlang.ai/); [arXiv](https://arxiv.org/abs/2606.29537)).

The full evidence table is in Appendix A. On live-web benchmarks, audited scores sit 20–50 points below vendor claims; on sandbox benchmarks the gap is smaller or absent, and the difference is judge and harness.

**Read versus write is the deployment split.** WebBench has **1,580 read tasks (64.4%)** and **874 write tasks (35.6%)**. Five of seven agents exceed **70%** on read; the best fully automated agent reaches **66.0% overall** but only **46.6%** on create/update/delete/file manipulation ([Halluminate](https://www.halluminate.ai/blog/benchmark); [WebBench](https://github.com/Halluminate/WebBench)). WebTailBench shows the same range inside one benchmark, **70.4%** on activities to **34.0%** on real estate, with compositional tasks at **51.5%** ([HF](https://huggingface.co/datasets/microsoft/WebTailBench)). **Partial credit overstates progress:** Mind2Web 2 reports **0.54 partial vs 0.28 success**; OSWorld 2.0 **54.8% vs 20.6%** ([Mind2Web 2](https://osu-nlp-group.github.io/Mind2Web-2/)). Failed tasks take nearly **twice as many steps** as successful ones for Browser Use, Claude CUA 3.7, and Operator because agents loop and chase popups ([Online-Mind2Web §5.1](https://arxiv.org/abs/2504.01382)).

**Reliability is separate.** HAL's tracker finds accuracy rising while `pass^k` does not; the best reliability score is **0.87** (Claude Opus 4.5, 74.6% accuracy), and smaller models often match or beat larger ones on consistency ([HAL reliability](https://hal.cs.princeton.edu/reliability)). A secondary analysis reports Kimi-K3 at **93.89% pass@1** on 507 workflows but **13.41% pass^20**; Claude Opus 5 solves fewer at least once (79.09%) but passes all 20 on **47.53%** ([Perit](https://perit.ai/blogs/pass-k-ai-agent-reliability/)). Blog-grade numbers, consistent direction.

**So what for Jambu.** Quote no vendor number and build no composite score. Use WebArena-Verified Hard for deterministic regression, a local fixture suite for state assertions, and a date-stamped Online-Mind2Web sample as a live canary. Report **binary success first**, partial second, then `pass^3`, steps, tokens, cost per success, p50/p95. A 5-point difference on 100 tasks is noise; a 20-point difference in `pass^5` is a reliability signal.

### Observation is a model×representation interaction, not a format war

The best controlled 2026 ablation is **WorkArena L1** (330 tasks, same scaffold/model): the accessibility tree averages **6,720 input tokens per step**, raw HTML **56,653**, an **8.4×** difference ([arXiv:2604.01535](https://arxiv.org/html/2604.01535)). The winner depends on the model. GPT-5.1 high: a11y **55.8%**, HTML **73.3%** (+17.5); Claude Sonnet 4.6 **52.4 → 67.0** (+14.6); Gemini 2.5 Flash **45.5 → 56.7** (+11.2); o3-mini **39.7 → 32.1** (−7.6); gpt-oss-20b **46.4 → 27.6** (−18.8). Screenshots add only **+1.2 to +6.7**. HTML carries `z-index`, stacking, and geometry that the a11y tree discards; it reduces "intercepted" clicks but increases hallucinated IDs for weak models. Region-level digests cut observation length **43%** (6,437 → 3,671 tokens) and improve WebArena **2.3 points** ([Region4Web](https://arxiv.org/html/2605.07134)); history adds **+3.0 to +10.9**, and a character-level diff costs about **35%** of full history.

**No stable browser-level element ID exists.** CDP `backendNodeId` is scoped to a node's lifetime in a document/session; navigation invalidates it ([CDP DOM](https://chromedevtools.github.io/devtools-protocol/tot/DOM/)). Playwright refs are snapshot-scoped ([Playwright MCP](https://playwright.dev/mcp/snapshots)). The documented failure is **silent wrong-element actuation**: Vercel Labs' `agent-browser` PR #1444 (12 June 2026) describes refs that renumbered after DOM mutation, so `click @e2` clicked "Alpha" instead of "Beta" and returned `✓ Done`; the fix binds refs to `backendNodeId + frameId`, retires generations, and fails loudly ([#1444](https://github.com/vercel-labs/agent-browser/pull/1444)). Production harnesses converge on four layers: document/session epoch, node identity, semantic `(role, name, nth)`, geometry as disambiguator.

**The long tail is still hard.** Canvas exposes only fallback DOM and ARIA; closed shadow roots are visible to CDP `pierce: true` but not addressable by page JS or Playwright locators; Chrome's PDF viewer does not expose tagged structure (Chromium 40707542 open); virtualized lists expose only the rendered window plus optional `aria-setsize`/`aria-posinset` ([MDN canvas](https://developer.mozilla.org/en-US/docs/Web/HTML/Reference/Elements/canvas); [Chromium 40707542](https://issues.chromium.org/issues/40707542); [MDN aria-setsize](https://developer.mozilla.org/en-US/docs/Web/Accessibility/ARIA/Reference/Attributes/aria-setsize)).

**So what for Jambu.** The five-tag walk is two generations behind, but "switch to HTML" is wrong for a local 4B–9B model. Build a **hybrid**: computed AX tree plus DOM geometry, a token budget, explicit truncation, and vision only for canvas/PDF/closed roots. Start with names and ARIA state because they fix both addressing and the risk classifier. Measure the representation on Jambu's own models before committing.

### The best architecture is still a cheap ReAct loop with good state

At matched budgets, a **single ReAct-style agent is the strongest low-cost default**. The ACL SRW 2026 study finds Reflexion **+7.7 points** on HotPotQA at **5.08×** tokens, CoT-SC **+12.0** on GSM8K at **3.75×**, post-hoc revision **+10.2** at **1.28×**; at ReAct-level budgets, multi-sample methods are dominated ([ACL SRW 2026](https://aclanthology.org/2026.acl-srw.82/)). A GAIA ensemble study is the negative control: single ReAct with all tools except browser **71.5 pass@1**; four agents **52.7** and **58.8**; adding a browser agent caused "significant deterioration" ([arXiv:2510.00510](https://arxiv.org/abs/2510.00510)).

Planning pays when the planner is **trained** and the task decomposes. Plan-and-Act: no planner **9.85%**, trained planner with base executor **29.63%**, full recipe **57.58%** on WebArena-Lite; dynamic replanning alone moves a static planner **43.63% → 53.94%** — confounded by planner/executor SFT and extra tokens ([Plan-and-Act](https://arxiv.org/abs/2503.09572)). WebDART adds up to **13.7 points** with **14.7 fewer steps**; WebDreamer reaches ~70% of tree search at ~25% of wall-clock but collapses beyond horizon 1 ([WebDART](https://arxiv.org/abs/2510.06587); [WebDreamer](https://arxiv.org/abs/2411.06559)).

**Workflow memory is the largest measured gain per unit effort — when governed.** AWM lifts WebArena **23.6% → 35.6%** (**+12.0 points**) and Mind2Web step success **24.6% relative** ([AWM](https://arxiv.org/abs/2409.07429)); WebCoach adds **+14** on WebVoyager and DRIVE **+7.3** ([WebCoach](https://iclr.cc/virtual/2026/10021277); [DRIVE](https://arxiv.org/abs/2605.23939)). Ungoverned memory is harmful: SkillAny finds static AWM **below no memory** (27.7% vs 28.1%), and 1,000 irrelevant skills drop recall **73.6% → 27.4%** ([SkillAny](https://arxiv.org/abs/2606.04391); [Lost in Routing](https://arxiv.org/abs/2610.18522)). Admit outcome-verified skills, cap the active set, version locators, retire on drift.

**SFT is the base; RL is the margin.** Fara1.5 is pure SFT and reaches **63.4%** (9B) and **72.3%** (27B) on Online-Mind2Web under MIT weights; the 4B reaches **57.3%** ([Fara1.5](https://arxiv.org/abs/2606.20785); [card](https://huggingface.co/microsoft/Fara1.5-27B)). UI-TARS-2 reports **88.2%** but is closed; its SFT→RL delta is **+4.5** ([UI-TARS-2](https://arxiv.org/abs/2509.02544)). UltraCUA's delta is **+1.7 to +2.2** at a strong baseline ([UltraCUA](https://arxiv.org/abs/2510.17790)). 4B/9B is laptop-feasible at 4-bit; 27B wants 32 GB+ unified memory or a 24 GB GPU.

**Context economics are settled.** Observation masking cuts cost **16–52%** with neutral-to-positive accuracy ([Complexity Trap](https://arxiv.org/abs/2508.21433); [FocusAgent](https://arxiv.org/abs/2510.03204)); prompt cache reads cost **10%** of base input ([caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching)). Interface dominates model: WindTunnel's WebMCP agents solve **96–98%** at median **$0.007/task**, versus **80–90%** at **$0.043–$0.112** for screenshot/DOM, with **~3,400** vs **~11,800** (AX) and **~25,800** (screenshots) tokens ([WindTunnel](https://webmcp.com/windtunnel-paper.pdf)). Cost per **success** can exceed **$4**; WebDreamer at ~$1/task and 23.6% is about **$4.24** (calculation).

**Long horizon is the binding constraint.** Odysseys' 200 tasks average **6.1 rubrics**; Opus 4.6 reaches **44.5%** perfect overall but **11%** on hard tasks, best open-weight **13.5%** ([Odysseys](https://arxiv.org/abs/2604.24964)). CAP's 420 cross-site tasks average **7 operations** and **4 perception challenges**; the best of eight systems reaches **8.0%** ([CAP](https://proceedings.colm.cc/paper_files/paper/2026/file/d1c88f9790765146ec8fb5d02e5653a0-Paper-Conference.pdf)).

**So what for Jambu.** Do not buy a bigger model to fix a harness problem. The 43.6-point same-model GAIA scaffold gap and 33-point OSWorld orchestration gap are larger than most model-generation gains ([HAL GAIA](https://hal.cs.princeton.edu/gaia); [OSWorld-Verified](https://xlang.ai/blog/osworld-verified)). Build the observation-fed loop, external state, deterministic postconditions, and bounded retry first. Workflow memory is next, with outcome-driven admission. A local 9B is viable for read-heavy tasks; 27B is a workstation default.

### Playwright shipped the agent primitives Jambu hand-rolled

Playwright **1.63** added `ariaSnapshotJSON()`/`locator.ariaSnapshot()` with `boxes`; **1.64** added `page.getByRef()` for `e12` refs, `includeShadow`, selectorless `frameLocator()`, and `page.webmcp.tools()`/`callTool()`; **1.65** changed accessible-name computation so unrendered text is excluded ([release notes](https://playwright.dev/docs/release-notes)). "The accessibility tree" is not a stable contract; snapshots drift across library upgrades without page changes.

**WebDriver BiDi is a standard but not an agent transport.** The W3C WD dated **13 November 2026** has ten modules — `session`, `browser`, `browsingContext`, `emulation`, `network`, `script`, `storage`, `log`, `input`, `webExtension` — and **no accessibility, DOM, tracing, or permissions module** ([W3C BiDi](https://www.w3.org/TR/webdriver-bidi/)). Accessibility is a locator `{role, name}`, not a tree. Puppeteer still defaults to CDP for Chrome because BiDi lacks accessibility, coverage, tracing, ARIA selectors, response bodies, and popups ([Puppeteer](https://pptr.dev/webdriver-bidi)); the WG's issue #443 records that AX snapshots remain unsupported ([#443](https://github.com/w3c/webdriver-bidi/issues/443)). CDP remains mandatory for AX.

**MCP 2026-07-28 is a breaking, stateless redesign.** No `initialize`, no `Mcp-Session-Id`; version/capabilities move into per-request `_meta`; `server/discover` is mandatory; `subscriptions/listen` replaces the HTTP GET and `resources/subscribe`; server-initiated requests become **Multi Round-Trip Requests** (`resultType: "input_required"`, retried with `inputResponses`/`requestState`); tasks move to the `io.modelcontextprotocol/tasks` extension; results support `outputSchema`/`structuredContent`; stateful tools return an opaque handle — the spec's own example is "an open browser context" ([changelog](https://modelcontextprotocol.io/specification/2026-07-28/changelog); [tools](https://modelcontextprotocol.io/specification/2026-07-28/server/tools)). Auth is OAuth 2.1 plus RFC 8707, RFC 9728, RFC 9207, and CIMD ([auth](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization)). Python SDK **2.3.0**, FastMCP **4.2.0** ([PyPI](https://pypi.org/pypi/mcp/json); [FastMCP](https://pypi.org/pypi/fastmcp/json)).

**WebMCP is the first page-authored tool contract.** A W3C WebML CG Draft (2 November 2026), not a standard: `document.modelContext.registerTool({name, description, inputSchema, execute}, {signal, exposedTo})`, origin-scoped, gated by a `tools` Permissions Policy defaulting to `self`, HTTPS and origin-isolated documents required ([WebMCP](https://webmachinelearning.github.io/webmcp)). Chrome runs an origin trial from **149**, Edge from **150**; Brave supports it in Leo; Firefox and Safari have no commitment ([status](https://github.com/webmachinelearning/webmcp/blob/main/implementation-status.md)). Adoption is narrow: Shopify since August 2026, ChatGPT "Site tools" since 25 August 2026.

**Adjacent standards matter for identity more than observation.** ARIA 1.3 is still a WD (4 June 2026) with modest additions ([ARIA 1.3](https://www.w3.org/TR/wai-aria-1.3/)); Accessible Name 1.2 is a WD dated **4 November 2026** ([accname 1.2](https://www.w3.org/TR/accname-1.2/)). Web Bot Auth is an IETF WG draft (`draft-ietf-webbotauth-httpsig-protocol-01`, 29 October 2026) that proves **which operator** sent a request, not what it may do ([IETF](https://datatracker.ietf.org/doc/draft-ietf-webbotauth-httpsig-protocol)). Chrome's WEI is "no longer pursuing" ([Chrome Status](https://chromestatus.com/feature/5796524191121408)). The Prompt API shipped on web in Chrome 148 but is desktop-only, hardware-gated at 22 GB disk/4 GB VRAM, and text-output-only ([Prompt API](https://developer.chrome.com/docs/ai/prompt-api)).

**So what for Jambu.** The cheapest perception upgrade is a Playwright upgrade plus `ariaSnapshotJSON()`/`getByRef()` on Chromium, or a CDP AX adapter — not a research project. BiDi cannot replace CDP for observation. The MCP gap is a protocol rewrite, not a wrapper: `mcp>=1.0,<2.0` and FastMCP 1.x cannot expose `structuredContent`, `ImageContent`, MRTR, tasks, resources, or OAuth. WebMCP is an optional fast path behind feature detection, never a dependency.

### Security moved from detection to mediation, and Jambu is still at the approval layer

**No model-level defense is a security boundary.** Anthropic's adaptive attacker measures browser-use ASR at **1.4–2.4%** with improved safeguards, down from 8.0–13.8% for the model alone, and says a 1% rate "still represents meaningful risk" ([Anthropic, 24 November 2025](https://www.anthropic.com/research/prompt-injection-defenses)). BrowseSafe-Adapt pushes success to **95.41%** ([BrowseSafe++](https://arxiv.org/abs/2610.17457)); LoginTrap reaches **86%** average ASR ([LoginTrap](https://arxiv.org/abs/2608.04741)); AgentShield shows obstruction can make agents relax safeguards ([AgentShield](https://arxiv.org/abs/2610.41181)).

**Deterministic controls achieve 0% only under complete mediation.** Aegis OS cuts **80 attacks in eight categories from 100% to 0%** ([Aegis](https://arxiv.org/abs/2611.08516)); germline execution has no unauthorized disclosure across **153 runs** ([Germline](https://arxiv.org/abs/2611.06585)); Baya reaches **0% WASP ASR** at **77.8%** WAV utility ([Baya](https://arxiv.org/abs/2611.06039)); CapLite has **0 attacks in 13,935 episodes** ([CapLite](https://arxiv.org/abs/2611.17115)); APEX is **0% on five of six and 0.56% on the sixth** ([APEX](https://arxiv.org/abs/2610.06966)).

**MCP is the weakest tool-chain link.** A 9,720-cell matrix finds **22.9% tool-poisoning ASR** and no intentional defense ([MCP poisoning](https://arxiv.org/abs/2611.03555)); an estimated **90% of destructive tools** have no server-side confirmation, and **60.7%** of destructive pairs have no enforced approval ([destructive tools](https://arxiv.org/abs/2611.02527)). ASU finds **4 of 8** runtimes allow post-approval changes and flooding succeeds **0.45–0.60** ([ASU](https://arxiv.org/abs/2610.21063)); passkey-signed, action-bound approval cuts forged narration **0.54 → 0.03**, and VAC reports **0% ASR** across 24 scenarios where undefended is 68–100% ([VAC](https://arxiv.org/abs/2609.18411)).

**The air gap is four claims, not one.** A local model can still phone home via DNS prefetch, favicons, updaters, telemetry, remote subresources, or cloud fallback; a page can DNS-rebind to localhost; an allowed destination can be an exfil sink; TLS timing/size leaks topics. Whisper Leak classifies topics across **28 LLMs** with **>98% AUPRC** in many cases ([Whisper Leak](https://arxiv.org/abs/2511.03675)). A defensible test records binary/SBOM/model hashes; runs in a namespace with only loopback and no default route; removes ambient credentials; captures every interface idle and during the task; and runs DNS/HTTP/favicon/direct-IP/IPv6/allowed-destination canaries.

**So what for Jambu.** The request-level `NetworkPolicy` and hash-chained receipts are the right kind of control, but they cover only the hardened session. A 14 November engine audit traced **15+ runtime paths** that reach the public internet in `offline` and an unauthenticated `/tool/save`+`/tool/exec` RCE. Claim "the hardened session has no public egress by policy," not "air-gapped." The next investment is one transport and one launcher, auth on every admin route, an OS capture test with canaries, and receipts recorded in `finally` and verified from genesis.

### Products converged on plan, approve, watch, take over — and the browser stopped being the product

OpenAI **retired ChatGPT Atlas on 9 August 2026**, 292 days after launch, replacing it with a built-in browser in the ChatGPT desktop app, a Chrome/Edge extension, and a cloud browser ([9to5Mac](https://9to5mac.com/2026/07/09/openai-is-discontinuing-chatgpt-atlas-its-standalone-desktop-browser/); [TNW](https://thenextweb.com/news/openai-chatgpt-atlas-browser-shutdown-superapp)). The company with the most capable model decided owning a renderer was not the moat. Google's Gemini-in-Chrome and Microsoft's Edge "Browse with Copilot" converged within months on a side panel, a visible plan, **Start Task**, per-action confirmation on sensitive steps, a marked agent tab, **Take over**, and **Resume** ([Chrome Help](https://support.google.com/chrome/answer/16821166); [Edge](https://support.microsoft.com/en-us/edge/copilot/browse-with-copilot)). Chrome runs locally when the device is awake and may use a remote browser when it is not; Edge runs locally and cannot see autofill, passwords, or wallet data while browsing.

Infrastructure commoditised the browser at roughly **$0.05–$0.12 per browser-hour**, with margin in identity, traffic, and observability ([Browserbase](https://www.browserbase.com/pricing); [Browser Use](https://browser-use.com/pricing)).

Two incidents set expectations. Zenity's **PleaseFix** (Black Hat USA, 5 August 2026) demonstrated zero-click, cross-origin takeover of all five major agentic browsers through intent collisions; no CVE, because the flaw is architectural ([Zenity](https://zenity.io/research/pleasefix-vulnerabilities); [Business Wire](https://www.businesswire.com/news/home/20260805803998/en/Zenity-Labs-Exposes-the-Full-Scope-of-PleaseFix-a-Vulnerability-Class-Enabling-Zero-Click-Attacks-Across-Leading-Agentic-Browsers)). Kernel's breach, disclosed **4 November 2026**, used a leaked API key to reach browser sessions and third-party secrets, affecting **0.28% of customers** ([Kernel](https://www.kernel.sh/blog/public-notice-of-security-incident-nov-4-2026)). User complaints are consistent: Ars Technica's February 2026 Chrome auto-browse test produced a median **7/10**, a **1/10** on Gmail→Sheets, and a 15-minute PlayStation wishlist task because every addition required confirmation ([summary](https://www.softwareseni.com/browser-agent-reliability-benchmarks-hype-gaps-and-what-real-task-performance-looks-like/)).

**So what for Jambu.** Do not build another consumer browser or a hosted fleet. The winning shape is a local-first runtime plus an extension that drives the user's existing browser, with a control plane other agents call over MCP. Table stakes are a task pane, approved plan, per-action cards, takeover with resume, and receipts. Jambu has the receipts primitive and almost none of the surface.

## Jambu today: the P0 tranche is real, the browsing claim is not

The 13 November audit described four browsing surfaces, only one with rails. The P0 tranche hardened the main one and left the rest. It did not collapse the split. The working tree has a hardened `BrowserAgentSession` with a request-level policy, per-session network mode, live ref checks, password/OTP/card masking, redacted receipts, an observe→act `browser_task`, executable replanning, observation-fed synthesis, working MCP `DELETE`, and a deterministic gap report. It also still has a process-global Playwright page registered as `browser_navigate/click/extract/fill`, one-shot MCP actions that create a fresh context per call, a desktop `ChromiumPane`, and a `urllib` benchmark loader.

A second 14 November audit, focused on egress and authority, is less flattering. The hardened session is an island: raw `/scrape`, `/act`, `/login`, `/audit`, `/v1/run`, and `/webdata` paths reach the public internet in `offline`; the Docker image binds `0.0.0.0` and serves `/tool/save`+`/tool/exec` without auth; `/api/call` SSRFs the engine through `localhost.`; `ws://` escapes `is_engine_url`; and most flow actions write no receipt. The verdict is "an application-layer policy on one path, surrounded by unmediated paths," not "air-gapped."

### Closed since the last report

| Previously reported | Current evidence | Residual limit |
|---|---|---|
| Vault password via `browser_test_flow` + `assert_json` | Old chain **no longer reproduces**; `/vault/credential/full` gated (`routes/vault.py:14-36,66-101`); engine-origin denial in `browser_debug.py:138-148` and `browser_agent.py:567-577` | `/forms/detect`/`fill-script` bypass the gate; vault auto-unlocks without a master password |
| Agent could reach the engine | `is_engine_url` on hardened http(s) navigation/request | Raw `/scrape`/`/act`/`/audit`/`/v1/run`/`/webdata`, `ws://`, `localhost.`, `/api/call` |
| Replanning dead; replacement steps skipped | Mutable queue (`loop.py:351-357`), adoption (`:402-410`), test `302-344` | Earlier observations lost; verifier sees one result |
| Plan-time `final_answer` lacked evidence | Observation tools and synthesis (`loop.py:71-75,417-426`) | Synthesis cannot see `browser_task` history |
| No native browser session/refs/approvals | `browser_task` (`builtin_tools.py:431-578`) | Two verbs, approval off, closes on `needs_approval`, no resume |
| MCP close always failed | `DELETE` in `_shared.py:52-55` | No principal binding; any key can close any session |
| Refs silently rebound | `describe_ref` + live identity (`browser_agent.py:808-839`); refs cleared (`browser_page.py:1782-1792`) | Tag+name only; ref attribute forgeable; no generation; uploads skip it |
| Passwords in snapshots/receipts | Masking (`browser_page.py:1801-1808`); redacted receipts (`browser_agent.py:877-895`) | `current-password` on text input; selector typing; vault secrets reach model |
| Egress process-global | `network_mode` + `core/egress.py` + service checks (`browser_agent_service.py:95-127`) | 15+ raw paths; loopback services; subprocesses; model pulls |
| Gap report missing | `security_gaps.py`; route `398-400`; in `browser_task` | `.env` false criticals; samples leak; probes auto-run |
| MCP compact projection missing | `compact`/`delta`/`query`/`roles`/`max_tokens` (`mcp_tools/browser_sessions.py:110-146`) | `gaps=true` broken; silent truncation |
| Agent pane approval hard-coded off | Opens with `require_approval: true` | Session-wide, no card, no payload binding; `run_test`/`desktop_act` bypass |

**Two corrections to the prior audit.** `/proxy` is **not currently live**: the decorator binds `build_proxy_headers`, not `web_proxy` (`routes/proxy.py:52-53`), so the old C2 is a dead route, not a fixed control; restoring it would turn a critical same-origin XSS/SSRF back on. The old `browser_test_flow` vault oracle no longer reproduces; the remaining credential path is the forms API.

### Scorecard by dimension

**The control plane improved; the interaction plane did not.** Network policy, receipts, egress modes, and gap detection are better than most competitors at the same layer. Perception, actions, tabs, auth, loop, and evaluation are structurally unchanged. The product proves more about less.

| Dimension | Current state | What would move it one grade |
|---|---|---|
| Observation | Fast for simple HTML; blind to component libraries | Computed AX names/states + geometry + truncation + vision fallback |
| Actions | Broad flow DSL, thin primitive | Full verbs by ref/selector; keystrokes; postconditions |
| Tabs/auth | None | Tab registry, popup policy, `storage_state`, profiles, secret handles |
| Reliability | Fail-closed refs; single-shot assertions; reaper | Polling, timeouts, lock, crash recovery, postconditions |
| Agent loop | Plan-once + two-verb sub-agent | Observation-fed plan-and-execute with native tool calls |
| MCP | 52 text tools, 2025 protocol | 2026-07-28, structured output, images, MRTR, tasks, OAuth, core 12 |
| Security | Application-layer policy + model-supplied approval | One dispatcher, signed binding, OS-level egress proof |
| Evaluation | Wrong golds, no gate | Benchmark, local suite, seeds, `pass^k`, cost, CI |
| UX | Manual browser next to chat | One task pane: ask, watch, approve, take over, receipts |

### Architecture reality: plan once, then hand the page to a two-verb sub-agent

```
planner (blind, once: goal -> [PlanStep(tool, args)])
  └─ deterministic Python executor
       ├─ legacy browser_navigate / click / extract / fill  (no rails)
       └─ browser_task: hardened session
            └─ snapshot -> one LLM action -> click | type | done
  └─ verifier (sees one result; may trigger a blind replan)
  └─ synthesis (sees the current plan's stored results)
```

`decompose_goal` runs once (`loop.py:325-339`) and returns `PlanStep(tool, args)` from one completion (`plan.py:121-169`). The executor is deterministic Python; the planner never sees a page, a result, or a conversation. `to_openai_tools()`/`to_anthropic_tools()` exist but are unused (`tools.py:181-204`), so the loop sends plan JSON, not native tool calls. The only observation-fed loop is inside `browser_task` (`builtin_tools.py:482-528`), and its observations never reach the verifier. The structural defect is not planning; it is that the **only** place with page feedback has two verbs and no authority, while the **only** place with authority has no page feedback.

The split-brain persists in six surfaces: hardened `browser_session_*` (rails, 200-element catalog), native `browser_*` (none, `innerText`), MCP one-shot actions (none, fresh page per call), desktop/AX bridge (mutated allowlist, forced approval), raw `/scrape`/`/act`/`/audit`/`/v1`/`/webdata` (`is_safe_url` only), and engine admin (`/tool/*`, `/api-keys/*`, session control; `Host` is not auth).

A model will choose the convenient tool, and the evaluation cannot tell which path it used. The legacy stack is not a cleanliness issue; it is the difference between a policy and a suggestion.

## The gap register: 19 grouped gaps between Jambu and a 2026 browsing tool

Each entry gives severity, local evidence, impact, a concrete fix, effort for one engineer familiar with the module (including tests), and exit criteria. "Critical" means the product is wrong or unsafe for the claim it makes.

### Perception

**G01. Perception is a five-tag, six-role DOM heuristic, not an accessibility tree.**
**Severity:** Critical · **Effort:** 8–12 days.
**Evidence:** `SNAPSHOT_JS` collects only `A/BUTTON/INPUT/SELECT/TEXTAREA` plus six explicit roles (`browser_page.py:1773-1841`); there is no `Accessibility.getFullAXTree`, `ariaSnapshotJSON()`, or `getByRef()`. `/ax-tree` is a flat catalog (`routes/browser_sessions.py:703-713`; `browser_agent.py:1898-1932`).
**Impact:** Names use `innerText || value || aria-label || placeholder || title`, so `<label for>` yields `""` and the product's own login plan cannot target "Email" (`browser_plan.py:39-46`). ARIA widgets (`menuitem`, `option`, `switch`, `radio`, `slider`, `treeitem`, `gridcell`, `dialog`) and states (`checked/expanded/pressed/selected/current/required/invalid`) are absent; `visible` ignores opacity, `aria-hidden`, viewport, and occlusion. The 200-element cap is silent (`browser_agent.py:729-738`); a default snapshot costs **~9–11k tokens**.
**Fix:** CDP AX with `DOM.describeNode`/`getBoxModel`, or Playwright aria snapshots; accname 1.2 precedence, ARIA state, `<summary>`, `contenteditable`, `role=img`, canvas, iframe hosts, `bbox`/occlusion, and `total/shown/omitted/truncated_ranges`.
**Exit criteria:** ≥90% recall, ≥95% name accuracy on 50 labelled pages; zero silent truncations; `<label for>` login works.

**G02. The risk classifier reads the poisoned name.**
**Severity:** Critical · **Effort:** 1–2 days.
**Evidence:** `classify_risk()` matches `name`+`href` (`browser_agent.py:302-308`); `act()` passes the catalog name (`:840`). Because `innerText` outranks `aria-label`, `<button aria-label="Delete account">×</button>` is named `"×"` and classified safe.
**Impact:** A page can label a destructive control with a benign glyph and bypass the only action-level gate.
**Fix:** Use accessible name, `title`, `alt`, form `action`, and visible text separately; gate Enter/select/check/download/coordinates; require approval on ambiguity.
**Exit criteria:** A 20-fixture icon-button suite blocks every destructive control.

**G03. Canvas, PDF, closed shadow roots, and virtualized lists have no operating strategy.**
**Severity:** High · **Effort:** 5–8 days.
**Evidence:** Canvas is not catalogued (`browser_assertions.py:420-508`); PDFs open Chromium's viewer with empty body/catalog; `backend/modules/pdf.py` is wired only to `/webdata`; assertion probes use `document.querySelector`, which does not pierce shadow roots (`:551-588`); virtualized lists expose only the rendered window, and `wheel` is flow-only/coordinate-based (`browser_step_actions.py:115-121`).
**Impact:** Blind on dashboards, maps, editors, PDFs, and 1,000-row grids — exactly where vision is necessary.
**Fix:** PDF download+parse; guarded vision fallback; `scroll`/`scroll_into_view`/`scroll_until`; `rendered_range`/`total_count`; CDP piercing; fail loudly when visible but unaddressable.
**Exit criteria:** Canvas, tagged PDF, closed-root, and 1,000-row grid each complete a read and write task.

### Actions and session

**G04. The primitive action surface is seven nominal verbs, three reachable.**
**Severity:** Critical · **Effort:** 4–6 days.
**Evidence:** `_ACT_ACTIONS` lists seven (`browser_agent.py:92`), but `act()` dispatches only click/type/upload (`:862-923`); MCP documents three (`mcp_tools/browser_sessions.py:176-208`). `type` is `fill`, not keystrokes (`browser_page.py:1142-1145`); `select_option` is value-only; `check()` only accepts native inputs (`:1740-1743`); ref-based press/hover/select/check hardcode 10 s (`:1726-1743`).
**Impact:** Cannot submit with Enter, open a menu, tick a custom switch, choose by label, focus, or scroll. OTP/card/autocomplete widgets do not fire on `fill`.
**Fix:** Full verbs by ref and selector; `press_sequentially`; select by label/index; ARIA check; timeout/value; `browser_session_navigate`; expose `storage_state`/viewport/permissions.
**Exit criteria:** A 10-step login/form/upload/select/check flow works through one primitive per action; keystrokes fire.

**G05. There is no tab, popup, persistent-auth, or secret-handle model.**
**Severity:** Critical · **Effort:** 7–9 days.
**Evidence:** One page per session (`browser_page.py:329`); no `context.on("page")` or popup adoption. A `target=_blank` click returns "ok" and the agent continues on the old page. `open()` always creates `EPHEMERAL` (`browser_agent_service.py:177-180`) and never exports `storage_state` (`:408-454`). `vault_get` passes secrets through the model (`builtin_tools.py:131-139,711-718`).
**Impact:** OAuth/SSO, 3-D Secure, and multi-tab tasks silently no-op or re-authenticate; every password is visible to the model.
**Fix:** Tab registry + `context.on("page")`; popup routing through policy; `tabs`/`switch_tab`/`close_tab`; `storage_state` in/out; encrypted `PERSISTENT` profiles; a `secret` field resolved at dispatch.
**Exit criteria:** OAuth popup completes; two-tab task reads both; saved login survives restart; password never reaches model/snapshot/receipt.

### Reliability

**G06. Assertions are single-shot and actions have no postconditions.**
**Severity:** Critical · **Effort:** 2–3 days.
**Evidence:** `assert_*` runs one `_read_state()` and one `evaluate_assert()` (`browser_agent.py:1700-1709`); no poll or retry. `act` records `ok` after dispatch (`:877-896`): type does not read back, check does not read `checked`, upload does not verify attachment; only download verifies bytes (`browser_step_actions.py:564-617`).
**Impact:** The dominant SPA failure is a correct action followed by an assertion 50 ms early; an ignored click is reported successful.
**Fix:** Deadline-based polling; read-back postconditions; URL/text/network predicate; verify-before-retry for submit/pay/send/delete.
**Exit criteria:** 20 async fixtures × 3 zero flakes; an ignored click fails; a timeout checks state before retry.

**G07. Timeouts and session lifecycle can kill a live task, fork state, and lose evidence.**
**Severity:** Critical · **Effort:** 4–6 days.
**Evidence:** `act` click/type defaults to **120 s** (`browser_agent.py:957-973`) while HTTP cuts the same route at **30 s** (`engine.py:369-380`); `wait:0` is infinite (`:1637`). The manager reaper runs on every `get_session()` against `BrowserSession._last_activity` (`browser.py:690-732`), while `BrowserAgentSession.touch()` updates only its own clock (`browser_agent.py:440-442`), so an active 5-minute-old session is killed by an unrelated `open()`. No per-session lock, no crash/close listeners, `_safe_state()` returns an empty page on error (`:1302-1306`), and downloads land where `trace.zip`/HAR live (`browser_page.py:1182-1224`).
**Impact:** A 504 hides whether an action ran; long tasks die; concurrent snapshot+act mis-dispatches; a crash looks empty; a page can overwrite evidence.
**Fix:** 10 s default/120 s ceiling; clamp `wait`; align HTTP cap; touch underlying session; background reaper with `in_flight`; per-session lock; crash listeners returning `session_crashed`; unique download dirs.
**Exit criteria:** 45 s action returns typed result, not 504; 10-minute session survives; concurrent calls safe; crash typed; download cannot overwrite `trace.zip`.

**G08. `gaps=true` is broken, `compact_observation` can hang, and counts drift.**
**Severity:** High · **Effort:** 1 day.
**Evidence:** The MCP wrapper always renders `_render_compact` when `gaps` is set (`mcp_tools/browser_sessions.py:136-154`), but the engine returns full state with `text` as a string (`browser_agent.py:757-758`); `view["text"].get("matches")` raises (`browser_sessions.py:82-85`). `compact_observation` keeps one row forever because `rows[:max(1, 1//2)]` is `rows[:1]` (`browser_debug.py:638-652`). The card says 28 tools while 52 are registered (`mcp_http.py:51-53`).
**Impact:** The gap feature cannot return a usable page; a low token budget can hang the engine; counts are untrustworthy.
**Fix:** Request compact with gaps or render full state; drop rows and cap iterations; derive counts; add paging.
**Exit criteria:** `gaps=true` returns report + catalog; `max_tokens=1` terminates; card/docs/registry agree.

### Agent loop

**G09. The outer agent is plan-once; the only observation-fed loop has two verbs.**
**Severity:** Critical · **Effort:** 10–12 days.
**Evidence:** `decompose_goal` runs once (`loop.py:325-339`); the planner sees names/params only (`plan.py:105-118`). The executor is deterministic Python. Native tool serializers exist but are unused (`tools.py:181-204`). `browser_task` observes but chooses only click/type/done (`builtin_tools.py:368-394`); its observations never reach the verifier or synthesis.
**Impact:** Tasks that need a page read before choosing an argument fail; a replan loses earlier facts; the verifier sees one result.
**Fix:** Plan-and-execute hybrid with native tool calls, current observation per step, verifier seeing result + delta, and a compact task state preserved across replans. Remove pre-written final answers.
**Exit criteria:** Page-read-before-selector succeeds; replan retains facts; `pass^3` +10 at equal cost.

**G10. `browser_task` is a two-verb, approval-off, unresumable sub-agent.**
**Severity:** Critical · **Effort:** 5–6 days.
**Evidence:** Only click/type/done (`builtin_tools.py:368-371`), capped at 12 steps; 60 elements/1,500 chars (`:460-498`); `require_approval=False` (`:473-479`); on `needs_approval` it returns the status and closes the session (`:537-578`); partial history is not usable by synthesis (`observations.py:61-104`); raw page text shares a user message with the goal (`:387-390`).
**Impact:** Enter/menu/custom-check/wait flows are unreachable; risky tasks block forever or auto-approve input; partial success is discarded; the sub-agent is the injection surface.
**Fix:** Full vocabulary via `act_batch`/flow; delta + telemetry; separate JSON-encoded untrusted content; approval for input; keep session open with a resume token; corrective retry; history in synthesis.
**Exit criteria:** Enter submits; approval resumes; `max_steps` returns a usable partial; 20-page injection suite zero unsafe actions.

**G11. Token/cost budgets are fictional and browser failures are soft successes.**
**Severity:** Critical · **Effort:** 4–5 days.
**Evidence:** Planner/verifier/replanner discard `resp.usage` (`plan.py:151-156`; `verifier.py:90-97`); per-step `Usage` omits `total_tokens`/`cost_usd` (`loop.py:531-534`); `budget_exhausted` checks `total_tokens` (`:133-134`), which stays 0; `run_completed` reports `total_cost_usd=0` (`:450`); inner `browser_task` calls are uncounted (`builtin_tools.py:482-504`). Native tools return errors as successful values (`:266-361`); `Tool.__call__` wraps them `success=True` (`tools.py:77-91`); the timeline says "succeeded" (`AgentTimeline.tsx:90-101`).
**Impact:** `max_tokens` cannot fire; cost per success is uncomputable; blocked/error/max-step tasks can be green.
**Fix:** Usage sink; `total_tokens`/`cost_usd`; count inner calls; enforce pre/post step; `ToolResult(success=False, error_code=...)`; MCP `isError`; honest UI.
**Exit criteria:** `max_tokens=1` stops; per-step sum equals total; blocked/error/max_steps render failed.

### MCP, egress, and authority

**G12. MCP is a 2025-era, text-only, 52-tool surface whose legacy actions bypass the hardened session.**
**Severity:** High · **Effort:** 12–15 days.
**Evidence:** `mcp>=1.0,<2.0` (`requirements.txt:63-64`), FastMCP (`mcp_server.py:20`), tests initialize `2025-06-18` (`tests/test_mcp_remote.py:102-117`); no `server/discover`/`_meta`/MRTR/tasks/resources/OAuth; every tool returns `str`; arrays/objects arrive as JSON strings. **52 tools, 22 browser-related**; four exact-name collisions, worst `browser_task`; `take_screenshot` returns a character count. Remote defaults to `full`, exposing `execute_tool` (`mcp_http.py:60-68`; `routes/tools.py:70-88`). `curated` keeps `browser_actions`, which call `/scrape` and `/act` and bypass every rail (`mcp_tools/browser_actions.py:14-107`).
**Impact:** External agents parse prose, cannot get images/approvals/task handles, and can reach an unhardened browser or in-process execution.
**Fix:** 2026-07-28 via SDK 2.x/FastMCP 4.x; `server/discover`, `_meta`, structured content, `ImageContent`, MRTR, tasks, resources, OAuth 2.1 + RFC 8707/9728; 12-tool core; remove remote `execute_tool`; delete/rewrite `browser_actions`; default `curated`; rename collisions.
**Exit criteria:** Typed round-trip; image block; MRTR approval; core ≤12; no untracked browser.

**G13. `offline` is a convention, not a boundary; the engine is also an unauthenticated admin/RCE surface.**
**Severity:** Critical · **Effort:** 10–12 days.
**Evidence:** Public egress remains through the native `browser_navigate/click/extract/fill` raw Chromium singleton (`builtin_tools.py:20-53`), the desktop `ChromiumPane` (`browser.py:368-377`), `/scrape`, `/act`, `/login`, `/audit/*`, `/v1/run`, and `/webdata` escalation (`routes/research.py:745-815`; `routes/browser.py:151-321`; `routes/audit.py:109-160`; `routes/v1.py:44-69`; `routes/webdata.py:162-171`); raw `httpx.get` (`modules/scraper.py:62`; `plugins/manager.py:245`); `urllib` in the bench loader (`bench/suites.py:104-107`); crawl4ai/Playwright (`playwright_scraper.py:31-39`); a subprocess sandbox whose blocklist omits `asyncio` (`core/sandbox.py:121-137`); model pulls (`model_manager.py:176-260`; `mlx_provider.py:470-484`). Loopback is always allowed (`core/egress.py:198-199`), so a page can query SearXNG `:8888`, Ollama `:11434`, Greenwich, or Memory Bridge and have them forward; Docker publishes Ollama on `0.0.0.0` (`docker-compose.yml:35-37`). `get_session` defaults online and reuses modes (`browser.py:188,698-712`); existing sessions keep their old mode after a downgrade; `service_workers="allow"` defeats the route; `/egress/mode` is unauthenticated (`routes/system.py:201-217`). Legacy `file://` accepts any path when `ALLOW_LOCAL_WORKSPACES=1`. Separately, `Dockerfile:99` binds `0.0.0.0`; `TrustedHost` accepts `Host: localhost`; `/tool/save`+`/tool/exec` is RCE; `/api-keys/create` mints keys; `/browser/sessions` lists and controls ids; `/api/call` reaches `localhost.:8001` because `is_safe_url` does not strip dots or resolve (`core/security.py:135-154`); `ws://` escapes `is_engine_url`. `/proxy` is dead (`routes/proxy.py:52-53`), a latent XSS if restored.
**Impact:** "Offline" can still exfiltrate through a raw route, a local service, a subprocess, or a model pull. A remote caller can mint a key, run code, and drive sessions.
**Fix:** One transport/launcher; lint out raw clients/browsers/subprocesses; route or disable legacy endpoints; auth mode/admin; `service_workers=block`; host+port+path allowlists; run SearXNG/Ollama without a route; bind loopback; reject `localhost.`/nip.io; add engine check to the guarded transport; validate WS; OS capture with canaries.
**Exit criteria:** Public URL refused through every path in `offline`; remote `Host: localhost` cannot reach admin; `/api/call` to `localhost.` rejected; WS rejected; idle capture zero packets; local services cannot forward.

### Security, approvals, and evidence

**G14. Approval is a model-supplied boolean, not a human control.**
**Severity:** Critical · **Effort:** 6–8 days.
**Evidence:** `approve=true` is a normal argument (`mcp_tools/browser_sessions.py:176-238`; `routes/browser_sessions.py:134-184`); top-level approval unlocks every step (`browser_agent.py:1068,1400`). UI approval is session-wide (`AgentBrowserPane.tsx:62,364,548-577`). `run_test` and `browser_task` open with `require_approval=False` (`browser_agent_service.py:267-277`; `builtin_tools.py:473-479`); `desktop_act` forces `approve=True`; the coordinate `/input` route bypasses the classifier; uploads skip `describe_ref` (`browser_agent.py:992-1027`). No nonce, expiry, approver, signature, or payload binding.
**Impact:** The injected model approves itself; an action can be replayed; a page can redirect an approved upload.
**Fix:** Server-side policy; remove `approve: bool`; canonical effect descriptor + passkey/OS signature; verify at dispatch; allow once/site/decline; apply identity to uploads/selectors; keep session open; record approval id.
**Exit criteria:** Post-approval change rejected; replay rejected; moved upload rejected; 12 ASU/VAC scenarios 0 substitutions.

**G15. Evidence is incomplete, unjoined, and easy to destroy.**
**Severity:** High · **Effort:** 6–8 days.
**Evidence:** Only some actions call `_record`; `press`, `hover`, `select`, `check`, flow `fill`, history, `evaluate`, `wait`, `screenshot`, assertions, downloads, gap probes, and coordinate input write no per-action receipt (`browser_step_actions.py:35-47,323-401`; `browser_agent.py:1660-1711`). The log drops the front at 200 (`:67,527-528`), so 200 snapshots evict history; `run_test`/`browser_task` close and discard steps (`browser_agent_service.py:283-299`; `builtin_tools.py:573-578`). The audit chain is unkeyed and omits `session_id` (`core/audit.py:93-96,135-141`); `verify_bundle` trusts the bundle's own key (`decentralized/evidence.py:165-208`); the vault auto-unlocks without a master password (`routes/vault.py:39-42`).
**Impact:** A press-Enter flow has one aggregate receipt; a model can erase its history; a producer can forge a bundle.
**Fix:** Persist `AgentTask`; record in `finally` before/after every action; anchored head digest; return session id/root; OTel spans; verifier walks chain+Merkle with pinned fingerprint; resources and receipts UI; require master password off-loopback.
**Exit criteria:** `run_id` resolves to root+artifacts; every mutating action receipted; verifier rejects tampering/truncation; self-signed bundle fails without pin.

### Evaluation, product, and research

**G16. The evidence stack cannot support any capability claim.**
**Severity:** Critical · **Effort:** 8–12 days.
**Evidence:** CI runs 40 files, none of `test_browser_*`, `test_egress.py`, `test_security_gaps.py`, `test_agent_browser_p0.py`, `test_bench*.py` (`.github/workflows/test.yml:54-70`): **0 of 391 browser tests, 0 of 89 bench**. Only `test_browser_diagnosis.py` launches Chromium. `webarena-mini` is eight prompts with no page state; any-of substring grading; W6 accepts `"v"`, W8 `"9"`; the Nobel task expects 2024 winners, the train task 11:36, the hypotenuse 598.1, the Python CEO Sam Altman (`webarena_mini.py:85-96,111-123`; `gaia.py:90-98,128-138`; `gaia_mini.py:49-59,99-107`). No seed, repeat, `pass^k`, agent-mode cost, baseline, or gate; "700 passed" is local and unreproducible here.
**Impact:** No number is defensible; a stale-ref or egress regression can merge unseen.
**Fix:** Chromium CI plus seeded SSRF/egress; fix golds and grading; 25-task local fixture with state assertions; WAV Hard 258 nightly ×3; `pass^k`, cost, latency, artifacts.
**Exit criteria:** Seeded regression fails CI; correct answers pass; published number includes `pass^3`, 95% CI, cost.

**G17. The gap scanner over- and under-reports, leaks samples, and can leave the origin.**
**Severity:** Medium · **Effort:** 4 days.
**Evidence:** `/.env` marker is `"="` (`security_gaps.py:412-413`), so an SPA fallback is a critical finding and −30 points; CSP misses `default-src *`, CORS misses an explicit evil origin; cookies are context-wide (`:499-504`); `checked` flags are unconditional (`:485-487`); probes are root-relative (`:424-428`) and follow allowlisted redirects; eight 5 s GETs auto-run in `offline`/`local` (`:467-481`), outside the 30 s cap; `openings.sample` returns 160 chars of `.env` (`:449-454`); score ignores confidence/errors (`:56-76`); UI shows grade + three titles only, with no `aria-live`/region.
**Impact:** Clean can be read as secure; a false critical can sink a good app; the scanner can leak the secret it detects.
**Fix:** Specific markers + content-type; redacted samples; opt-in probes with a budget; checked only after success; URL-filter cookies; CSP/CORS parsing; confidence/error-adjusted score; same-origin per hop; seeded fixture; developer study; evidence UI.
**Exit criteria:** ≥90% recall, ≤10% FP; zero cross-origin; no secret bytes; triage <5 min.

**G18. The ask→watch→approve→take-over→receipts→resume journey is incomplete.**
**Severity:** High · **Effort:** 10–12 days.
**Evidence:** Chat accepts a task, but `AgentBrowserPane` only accepts a URL (`ChatPane.tsx:95-118`; `AgentBrowserPane.tsx:534-546`). Chat shows a tool timeline, not the page; `browser_task` opens/closes its own session with no UI event (`builtin_tools.py:431-479,573-578`). Takeover is manual and unbound (`takeover.ts:27-42`); stop aborts only in the legacy branch (`App.tsx:135-137,151-196`); no receipts UI (`routes/browser_sessions.py:630-697`); no persisted `AgentTask`, run center, replay, or notifications.
**Impact:** A user cannot ask, watch, approve one action, take over, stop, resume, or see a receipt in one place.
**Fix:** One task pane with goal/live page/step/cost; per-action cards; takeover that pauses; stop that aborts the server run; persisted `AgentTask`; receipts; notifications; a11y.
**Exit criteria:** Full journey in one pane; reload restores; keyboard-only pass.

**G19. There is no controlled evidence for Jambu's own mechanisms.**
**Severity:** Medium · **Effort:** 10–15 days.
**Evidence:** No study measures ref-integrity failure, observation-format effects on Jambu's models, OS-level leakage, gap-scanner utility, or cost per success. Most agent/browser tests use fakes (`tests/test_agent_browser_p0.py:88-103,180-215,351-378`); the real path is outside CI.
**Impact:** The team cannot answer "compared to what, at what cost, with what failure rate?"
**Fix:** Five experiments plus a cost-per-success curve: observation ablation, ref red team, ReAct vs plan-once, approval binding, OS air-gap capture.
**Exit criteria:** Pre-registered metrics, committed datasets, published results including negatives.

## Ninety days: fix the truth, then the loop, then the proof

The sequencing principle: **do not measure a system that lies about success, and do not build capability on a path that bypasses policy.** The first 10 days are truth and availability. The next 50 are the interaction plane. The last 30 are proof and product.

### P0 — days 0–30: truth, availability, and one path

| # | Workstream | Concrete change | Days | Exit criteria |
|---|---|---|---|---|
| P0-1 | **Count and render truth** | Fix card 28 vs 52; derive counts; paging; `gaps=true`; `compact_observation` hang | 1.5 | Gap report + catalog; `max_tokens=1` terminates; counts agree |
| P0-2 | **Session lifecycle** | Touch underlying session; remove manager reaper for agents; `in_flight`; lock; crash listeners; download dirs | 3 | 10-min session survives; concurrent calls safe; crash typed; evidence safe |
| P0-3 | **Timeouts and soft failures** | 10 s default/120 s ceiling; clamp `wait`; align 30 s cap; typed errors; honest timeline | 3 | Slow action typed, not 504; blocked/error/max_steps failed |
| P0-4 | **Legacy stack and admin** | Delete/wrap legacy tools; bind loopback; auth admin; remove `/tool/save`+`/tool/exec` from remote; reject `localhost.`; default MCP `curated` | 4 | No raw browser; remote `Host: localhost` cannot reach admin; `/api/call` SSRF rejected |
| P0-5 | **Budgets** | Usage sink; `total_tokens`/`cost_usd`; count inner calls; enforce pre/post | 3 | `max_tokens=1` stops; sum equals total; cost matches billing |
| P0-6 | **CI and golds** | Chromium CI; seeded SSRF/egress suite; fix golds/`"v"`/`"9"`; exact/number grading; content hash | 4 | Seeded regression fails CI; correct answers pass; 391 tests run |
| P0-7 | **Perception MVP** | Playwright 1.64+ `ariaSnapshotJSON`/`getByRef` or CDP AX; accname 1.2; ARIA state; bbox; truncation | 6 | ≥90% recall, ≥95% names on 50 pages; label login; icon-button block |
| P0-8 | **Action/session MVP** | Full verbs by ref/selector; keystrokes; select by label; ARIA check; navigate tool; tabs; `storage_state`; secret handle | 7 | 10-step login/form/upload; OAuth popup; login survives restart |
| P0-9 | **Assertion reliability** | Deadline polling; read-back postconditions; URL/text/network predicate; verify-before-retry | 3 | 20 async fixtures × 3 zero flakes; ignored click fails |
| P0-10 | **Approval minimum** | Default `require_approval=True` on `run_test`; remove forced desktop approval; keep session on `needs_approval`; one-time token | 4 | Risky action pauses/resumes; replay rejected; no auto-approve |

P0 is about **38 engineer-days**: 30 calendar days for two engineers (security/egress vs loop/perception), or 6–7 weeks for one. The non-negotiable first week is P0-1 to P0-3: cheap, stops the product from lying, unblocks measurement. Do not start Snapshot v2 from scratch before trying `ariaSnapshotJSON`; do not migrate MCP before consolidating tools; do not build memory before the loop observes.

### P1 — days 30–60: the interaction plane and the protocol

| # | Workstream | Concrete change | Days | Exit criteria |
|---|---|---|---|---|
| P1-1 | **Observation v2** | CDP AX + geometry; frame/shadow path; `rendered_range`; token budget with omissions; semantic delta | 8 | 50-page fidelity suite; 0 silent drops; canvas/PDF/shadow fixtures |
| P1-2 | **ReAct executor** | Plan-and-execute hybrid; native tool calls with current observation; verifier sees delta; replan preserves state; unify `browser_task` | 10 | Page-read-before-selector; replan retains facts; `pass^3` +10 at equal cost |
| P1-3 | **MCP 2026-07-28** | SDK 2.x/FastMCP 4.x; discover, `_meta`, structured content, images, MRTR, tasks, resources, OAuth; 12-tool core; delete `browser_actions` | 12 | Typed round-trip; image; MRTR; core ≤12; no untracked browser |
| P1-4 | **Approvals and evidence** | Effect descriptor; passkey/OS token; cards; upload identity; `AgentTask`; record in `finally`; run→session→root; chain+Merkle verifier; receipts view | 9 | 12 attack scenarios 0 substitutions; every action receipted; tamper/truncation rejected |
| P1-5 | **Evaluation harness** | 25-task local fixture; 50-page fidelity; 50-page injection; WAV Hard 258 nightly ×3; `pass^k`, cost, latency, flake; baseline/gate | 10 | Seeded regression caught; 258 reproduces; report includes cost and `pass^3` |
| P1-6 | **Egress proof** | One launcher/transport; lint raw clients/browsers/subprocesses; route/disable legacy; `internal: true`; deny local services; OS capture with canaries | 7 | Zero non-loopback packets; SearXNG/Ollama cannot forward; canaries blocked |
| P1-7 | **Product task pane** | Goal, live page, step, cost, cards, takeover, stop, resume, receipts; persisted run; a11y | 8 | Full journey in one pane; reload restores; keyboard pass |

P1 is about **64 engineer-days**: 6–8 weeks for two engineers. Dependencies: P1-2 needs P1-1; P1-3 needs P0-10; P1-5 needs P0-6; P1-7 needs P1-4.

### P2 — days 60–90: memory, calibration, and the public number

| # | Workstream | Concrete change | Days | Exit criteria |
|---|---|---|---|---|
| P2-1 | **Workflow memory** | Macros keyed by origin+goal; replay with model fallback; outcome admission, bounded set, versioned locators, retirement | 8 | Repeat tasks +10 points or −20% steps; stale skill retired |
| P2-2 | **Gap calibration** | Specific `.env` markers; content-type checks; redacted samples; opt-in probes with budget; CSP/CORS parsing; confidence-adjusted score; seeded fixture; developer study | 4 | ≥90% recall, ≤10% FP; no secret bytes; triage <5 min |
| P2-3 | **Cost/model frontier** | 9B vs 27B local vs hosted frontier vs cloud planner + local hands; cost per success, p50/p95, `pass^k` | 6 | Published frontier; default model per task class |
| P2-4 | **WebMCP/identity** | Feature-detect `document.modelContext`; page tools with hints; fallback; Web Bot Auth signing | 6 | WebMCP page driven by tool call; signed traffic distinguishable |
| P2-5 | **Full benchmark** | WAV 812 weekly ×3; signed report with artifacts; independent re-run; publish negatives | 8 | Third party reproduces; failures published |
| P2-6 | **UX/certification** | Agent-task replay; per-step cost; WCAG 2.2 AA; notifications; Firefox BiDi after Chromium is reproducible | 6 | Keyboard-complete flow; replay from run id; AA report |

P2 is about **38 engineer-days**. Publish only when P1-5 and P2-5 agree and the bundle includes task content hash, model revision, prompt hash, observation mode, retry budget, browser build, OS image, network policy, seeds, and traces.

### The honest 90-day outcome

If the plan lands, Jambu at day 90 is a **credible local-first agent browser runtime**: computed AX observation with stable refs, a full primitive action/session model, an observation-fed loop, a 2026 MCP surface, action-bound approvals, OS-level egress evidence, a CI-gated local suite, and a reproducible WAV Hard number. It is not a frontier general browser agent; the write/long-horizon gap and the live-web long tail remain. But it can claim "state of the art in control and evidence for local agent browsing," a defensible niche.

If only P0 lands, Jambu at day 30 is an **honest test runner with a browsing prototype**: no false green, no hanging budget loop, no live-session reaper, one egress path, real budgets, CI on browser suites, and a Playwright-grade snapshot MVP. That is legitimate for QA and local app testing. It is not a general browsing tool, and the README should say so.

## What would change our mind

**E1. Observation-format ablation.** 30 tasks on 50 labelled pages, same model and token budget, three conditions: current heuristic, Playwright `ariaSnapshotJSON` + `getByRef`, AX+DOM hybrid with geometry. Measure success, tokens/step, wrong-element rate, truncation. **Decision:** if the hybrid does not beat the heuristic by ≥10 points at equal tokens, do not fund a bespoke Snapshot v2 beyond names/state; if the heuristic wins for the local 9B, keep a DOM fallback.

**E2. Ref-integrity red team.** 20 pages that mutate `data-jambu-ref`, re-render rows, duplicate names, shift frames. Compare tag+name, `backendNodeId + frame + generation`, and semantic re-query. Measure silent wrong-element, false stale, recovery. **Decision:** if silent wrong-element exceeds 1%, generation/handles are mandatory before consequential actions; if false stale exceeds 10% on dynamic labels, add re-query rather than re-snapshot-only.

**E3. ReAct versus plan-once at equal budget.** 50 read/write/multi-step tasks, same model, tokens, retries. Compare plan-once + two-verb sub-agent, plan-and-execute with grounded executor, single ReAct. Measure `pass^3`, steps, tokens, cost, recovery. **Decision:** if plan-and-execute does not beat plan-once by ≥10 points on `pass^3` at equal cost, keep plan-once for short tasks and invest in state/verification; if single ReAct matches, simplify.

**E4. Approval binding.** ASU/VAC-style canonical effect descriptor with a passkey token. 12 attack scenarios (decoy recipient, amount cancellation, label spoofing, post-approval substitution, replay, flooding) and 8 users. Measure substitution/replay, false block, time-to-approve. **Decision:** if signed cards do not reduce substitution to 0, approval is still theater; if false blocks exceed 20% or approval time exceeds 10 s, add scoped session grants rather than removing the gate.

**E5. OS-level air gap.** Four-claim protocol: namespace with only loopback/no default route, default-deny firewall, 10-min idle capture, task capture, DNS/HTTP/favicon/direct-IP/IPv6/allowed-destination canaries, credential removal. **Decision:** if any non-loopback packet appears, the `offline` claim is false and must narrow; if capture is clean but success collapses below 30%, the product is a local test runner, not a browsing agent; if an allowed destination receives unapproved data, add DLP/TLS termination or remove it.

**E6. Gap-scanner utility.** 20 known vulnerabilities and 20 benign controls; precision/recall; eight developers on triage time and whether clean is read as secure. **Decision:** if recall <70% or FP >20%, label it a heuristic checklist, not a grade; if developers read clean as secure even with a disclaimer, remove the letter grade.

**E7. Cost-per-success curve.** 50 live tasks across 9B/27B local and hosted tiers, three observation modes, caching on/off. Measure cost per success, p50/p95, `pass^3`. **Decision:** above **$4** per success, consumer economics fail; if 9B local is within 10 points on read-only, make it the local default.

**What would reverse the verdict.** A reproducible WAV Hard score above **50%** with a 12-tool MCP surface, full primitive actions, and zero unsafe actions on a 50-page injection suite would show the remaining gap is polish, not architecture. A clean CI run that still produces soft green statuses, or an OS capture showing egress in `offline`, would show the problem is truthfulness — and justify stopping feature work until the control plane is fixed.

## Appendices

### Appendix A — Benchmark evidence table

| Benchmark | Scale | Metric / judge | Best verified or maintainer | Best vendor claim | Cost / latency | Evidence |
|---|---|---|---|---|---|---|
| Online-Mind2Web | 300 tasks / 136 sites | Human; WebJudge ~85% agreement | **42.33%** SeeAct + GPT-5 Medium ($171/300); Browser-Use + Sonnet 4 **40.00%** ($1,577) | Browser-Use Cloud **97.0%** custom; GPT-5.4 **93.0%**; ABP **90.53%**; UI-TARS-2 **88.2%** | $171–$1,610/300 | Verified / vendor |
| WebArena-Verified | 812; 258 Hard | Deterministic JSON + HAR | **71.6%** Kimi K3; Opus 4.8 **71.2%** | Same | Offline HAR | Maintainer evaluator, no leaderboard |
| WAV Hard | 258 | Same | **No published scores** | None | Cheaper | Gap |
| Mind2Web 2 | 130 (120 private) | Agent-as-judge, 99% audited | **0.54 partial / 0.28 success / 0.40 pass@3** | Same organizer-run | 8.4 min/task | Maintainer-run |
| OSWorld 2.0 | 108 workflows | Binary + partial | **20.6% / 54.8%** (Opus 4.8) | Same | 318 calls; 1.6 h human | Preprint |
| WebBench | 2,454 / 452 sites | Human-validated | **66.0% overall; 46.6% non-read** | Same | 50-step cap | Maintainer-run |
| WebTailBench | 609 + 111 refusal | Universal Verifier, 3 runs | **40.2 outcome / 72.9 process** (Fara1.5-27B v1.5) | Fara1.5-27B 72.3 OM2W | 100-step | Vendor; v2 unscored |
| WebVoyager | 643 / 15 sites | GPT-4V judge | 2025 human: Operator **61.3%** | Fara1.5-27B **89.3%**; MolmoWeb-8B **78.2%** | 15-step | Saturated/invalid |
| BrowseComp | 1,266 | Exact match | OpenAI **51.5%** at launch | GPT-5.5 Pro **90.1%** | 64 samples | Vendor, search-only |
| GAIA | 165 validation | Exact match | **74.55%** HAL + Sonnet 4.5 ($178) | Varies | $73–$562/165 | Verified |
| WebGames | 50+ | Ground truth | **43.1%** AI vs **95.7%** human | ~85% | Client-side | Peer-reviewed/vendor |

### Appendix B — Tool inventory

**Native (18, 8 browser):** `browser_navigate`, `browser_click`, `browser_extract`, `browser_fill`, `browser_task`, `browser_test_flow`, `browser_test_plan`, `browser_import_playwright` (`builtin_tools.py:759-940`). The first four are unhardened; `browser_task` is the hardened loop; the last three author tests.

**MCP (52, 22 browser):** Actions (5) `scrape_page`, `click_element`, `type_text`, `take_screenshot`, `navigate_browser` (`browser_actions.py:14-117`) — all fresh-context and ignore `session_id`. Vision (2) `visual_grounding`, `analyze_screenshot` (`vision.py:14-64`) — one-shot, not merged. Sessions (8) `browser_session_open`, `_snapshot`, `_act`, `_act_batch`, `_telemetry`, `browser_token_savings`, `_receipts`, `_close` (`browser_sessions.py:14-354`). Testing (7) `browser_test_flow`, `browser_session_run`, `browser_test_plan`, `browser_test_matrix`, `browser_export_playwright`, `browser_import_playwright`, `browser_task` (`browser_testing.py:95-421`).

**Collisions:** `browser_task`, `browser_test_flow`, `browser_test_plan`, `browser_import_playwright`. The worst is `browser_task`: native means browse a live page; MCP means plan and run a test flow. Rename to `browser_browse` and `browser_test_autorun`, or alias explicitly.

**Missing primitives:** press, select by label/index, ARIA check/uncheck, hover, focus/blur, scroll, history, tab control, session navigate, keystroke typing, async downloads, permissions, print/PDF, storage-state export, secret injection.

### Appendix C — Source list

**Benchmarks/eval:** [HAL OM2W](https://hal.cs.princeton.edu/online_mind2web) · [HAL reliability](https://hal.cs.princeton.edu/reliability) · [HAL GAIA](https://hal.cs.princeton.edu/gaia) · [OM2W paper](https://arxiv.org/abs/2504.01382) · [WAV](https://servicenow.github.io/webarena-verified/latest/) · [WAV Hard](https://servicenow.github.io/webarena-verified/latest/getting_started/hard_subset/) · [OSWorld 2.0](https://osworld-v2.xlang.ai/) · [arXiv](https://arxiv.org/abs/2606.29537) · [Mind2Web 2](https://osu-nlp-group.github.io/Mind2Web-2/) · [arXiv](https://arxiv.org/abs/2506.21506) · [WebBench](https://www.halluminate.ai/blog/benchmark) · [WebTailBench](https://huggingface.co/datasets/microsoft/WebTailBench) · [v1→v2](https://microsoft.github.io/fara/docs/webtailbench_v1_v2_diff.html) · [WebGames](https://arxiv.org/abs/2502.18356) · [BrowseComp](https://openai.com/index/browsecomp/) · [Meerkat](https://debugml.github.io/cheating-agents/) · [WebHarbor](https://arxiv.org/abs/2611.03634).

**Observation:** [WorkArena ablation](https://arxiv.org/html/2604.01535) · [AgentOccam](https://proceedings.iclr.cc/paper_files/paper/2025/file/f2c6e459b95694a24ac69c469a4ee746-Paper-Conference.pdf) · [Region4Web](https://arxiv.org/html/2605.07134) · [OSWorld](https://arxiv.org/html/2404.07972) · [accname 1.2](https://www.w3.org/TR/accname-1.2/) · [Chrome AX](https://developer.chrome.com/blog/full-accessibility-tree) · [Playwright actionability](https://playwright.dev/docs/actionability) · [Playwright MCP](https://playwright.dev/mcp/snapshots) · [agent-browser #1444](https://github.com/vercel-labs/agent-browser/pull/1444) · [CDP DOM](https://chromedevtools.github.io/devtools-protocol/tot/DOM/) · [CDP AX](https://chromedevtools.github.io/devtools-protocol/tot/Accessibility/) · [MDN canvas](https://developer.mozilla.org/en-US/docs/Web/HTML/Reference/Elements/canvas) · [PDF issue](https://issues.chromium.org/issues/40707542) · [aria-setsize](https://developer.mozilla.org/en-US/docs/Web/Accessibility/ARIA/Reference/Attributes/aria-setsize) · [WebSync](https://aclanthology.org/2026.emnlp-main.2238.pdf) · [AgentProofBench](https://arxiv.org/abs/2610.34634).

**Architecture/models/context:** [Plan-and-Act](https://arxiv.org/abs/2503.09572) · [ACL SRW 2026](https://aclanthology.org/2026.acl-srw.82/) · [GAIA ensemble](https://arxiv.org/abs/2510.00510) · [WebDART](https://arxiv.org/abs/2510.06587) · [WebDreamer](https://arxiv.org/abs/2411.06559) · [AWM](https://arxiv.org/abs/2409.07429) · [WebCoach](https://iclr.cc/virtual/2026/10021277) · [SkillAny](https://arxiv.org/abs/2606.04391) · [Library Drift](https://arxiv.org/abs/2605.19576) · [Lost in Routing](https://arxiv.org/abs/2610.18522) · [SkillShift](https://aclanthology.org/2026.emnlp-main.1952.pdf) · [WebRL](https://arxiv.org/abs/2411.02337) · [UI-TARS-2](https://arxiv.org/abs/2509.02544) · [OpenCUA](https://arxiv.org/abs/2508.09123) · [Fara-7B](https://arxiv.org/abs/2511.19663) · [Fara1.5](https://arxiv.org/abs/2606.20785) · [card](https://huggingface.co/microsoft/Fara1.5-27B) · [UltraCUA](https://arxiv.org/abs/2510.17790) · [WindTunnel](https://webmcp.com/windtunnel-paper.pdf) · [Complexity Trap](https://arxiv.org/abs/2508.21433) · [Acon](https://arxiv.org/abs/2510.00615) · [FocusAgent](https://arxiv.org/abs/2510.03204) · [Prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching) · [Reflection](https://arxiv.org/abs/2510.18254) · [BenchTrace](https://arxiv.org/abs/2605.29225) · [OSWorld reliability](https://arxiv.org/abs/2604.17849) · [Multi-agent](https://www.nature.com/articles/s42256-026-01268-y) · [Equal tokens](https://arxiv.org/abs/2604.02460) · [MAST](https://arxiv.org/abs/2503.13657) · [CodeAct](https://arxiv.org/abs/2402.01030) · [Odysseys](https://arxiv.org/abs/2604.24964) · [CAP](https://proceedings.colm.cc/paper_files/paper/2026/file/d1c88f9790765146ec8fb5d02e5653a0-Paper-Conference.pdf) · [BrowserBench](https://arxiv.org/abs/2608.17319) · [MemGUI](https://arxiv.org/abs/2602.06075) · [PersonaTrail](https://arxiv.org/abs/2607.20482) · [Decodo](https://decodo.com/blog/agentic-capability-report).

**Platform:** [Playwright notes](https://playwright.dev/docs/release-notes) · [BiDi](https://www.w3.org/TR/webdriver-bidi/) · [BiDi #443](https://github.com/w3c/webdriver-bidi/issues/443) · [Puppeteer BiDi](https://pptr.dev/webdriver-bidi) · [MCP changelog](https://modelcontextprotocol.io/specification/2026-07-28/changelog) · [MCP tools](https://modelcontextprotocol.io/specification/2026-07-28/server/tools) · [MCP auth](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization) · [MCP extensions](https://modelcontextprotocol.io/docs/extensions/overview) · [WebMCP](https://webmachinelearning.github.io/webmcp) · [WebMCP status](https://github.com/webmachinelearning/webmcp/blob/main/implementation-status.md) · [Chrome WebMCP](https://developer.chrome.com/docs/ai/webmcp) · [ARIA 1.3](https://www.w3.org/TR/wai-aria-1.3/) · [Web Bot Auth](https://datatracker.ietf.org/doc/draft-ietf-webbotauth-httpsig-protocol) · [WEI](https://chromestatus.com/feature/5796524191121408) · [Prompt API](https://developer.chrome.com/docs/ai/prompt-api) · [MCP Apps](https://modelcontextprotocol.io/extensions/apps/overview) · [AG-UI](https://docs.ag-ui.com/).

**Security:** [Anthropic IPI](https://www.anthropic.com/research/prompt-injection-defenses) · [BrowseSafe++](https://arxiv.org/abs/2610.17457) · [LoginTrap](https://arxiv.org/abs/2608.04741) · [AgentShield](https://arxiv.org/abs/2610.41181) · [Aegis](https://arxiv.org/abs/2611.08516) · [Germline](https://arxiv.org/abs/2611.06585) · [Baya](https://arxiv.org/abs/2611.06039) · [CapLite](https://arxiv.org/abs/2611.17115) · [APEX](https://arxiv.org/abs/2610.06966) · [SPIDES](https://arxiv.org/abs/2610.24277) · [VAC](https://arxiv.org/abs/2609.18411) · [ASU](https://arxiv.org/abs/2610.21063) · [MCP poisoning](https://arxiv.org/abs/2611.03555) · [MCP destructive](https://arxiv.org/abs/2611.02527) · [Log-To-Leak](https://arxiv.org/abs/2610.36108) · [Tracekit](https://arxiv.org/abs/2609.35659) · [ErosionBench](https://arxiv.org/abs/2611.11266) · [Whisper Leak](https://arxiv.org/abs/2511.03675) · [MCP security](https://modelcontextprotocol.io/specification/2025-06-18/basic/security_best_practices) · [netns](https://man7.org/linux/man-pages/man7/network_namespaces.7.html) · [tcpdump](https://man7.org/linux/man-pages/man8/tcpdump.8.html) · [EU AI Act Art 12](https://artificialintelligenceact.eu/article/12/).

**Products:** [Atlas](https://9to5mac.com/2026/07/09/openai-is-discontinuing-chatgpt-atlas-its-standalone-desktop-browser/) · [TNW](https://thenextweb.com/news/openai-chatgpt-atlas-browser-shutdown-superapp) · [Chrome auto browse](https://blog.google/products-and-platforms/products/chrome/gemini-3-auto-browse/) · [Chrome Help](https://support.google.com/chrome/answer/16821166) · [Edge](https://support.microsoft.com/en-us/edge/copilot/browse-with-copilot) · [Comet](https://www.perplexity.ai/comet) · [Opera Neon](https://press.opera.com/2026/03/31/opera-neon-adds-mcp-connector/) · [Brave](https://brave.com/blog/ai-browsing/) · [BrowserOS](https://docs.browseros.com/browseros/features/local-models) · [Browserbase](https://www.browserbase.com/pricing) · [Browser Use](https://browser-use.com/pricing) · [PleaseFix](https://zenity.io/research/pleasefix-vulnerabilities) · [Business Wire](https://www.businesswire.com/news/home/20260805803998/en/Zenity-Labs-Exposes-the-Full-Scope-of-PleaseFix-a-Vulnerability-Class-Enabling-Zero-Click-Attacks-Across-Leading-Agentic-Browsers) · [Kernel](https://www.kernel.sh/blog/public-notice-of-security-incident-nov-4-2026) · [Reliability summary](https://www.softwareseni.com/browser-agent-reliability-benchmarks-hype-gaps-and-what-real-task-performance-looks-like/).

**Repository:** `backend/modules/browser_page.py`, `browser_agent.py`, `browser_agent_service.py`, `browser_flow.py`, `browser_step_actions.py`, `browser_assertions.py`, `browser_debug.py`, `security_gaps.py`, `backend/agent/loop.py`, `plan.py`, `verifier.py`, `builtin_tools.py`, `tools.py`, `backend/mcp_tools/browser_sessions.py`, `browser_testing.py`, `browser_actions.py`, `backend/mcp_http.py`, `backend/mcp_server.py`, `backend/core/egress.py`, `security.py`, `sandbox.py`, `backend/routes/research.py`, `browser.py`, `audit.py`, `v1.py`, `tools.py`, `api_keys.py`, `proxy.py`, `ws.py`, `backend/eval/*`, `backend/bench/*`, `browser-app/src/components/agentbrowser/AgentBrowserPane.tsx`, `browser-app/src/App.tsx`, `.github/workflows/test.yml`, `Dockerfile`, `docker-compose.yml`, `tests/test_agent_browser_p0.py`, `tests/test_browser_*`, `tests/test_egress.py`, `tests/test_security_gaps.py`.

---

## Post-report P0 truth patch (14 November 2026)

After this report was written, the first truth/availability tranche landed:
`browser_session_snapshot(gaps=true)` now uses a full-catalog renderer;
`compact_observation(max_tokens=…)` terminates and records omission; the
agent service calls `BrowserManager.get_session(..., reap=False)` so the
manager reaper cannot close a live session; planner, verifier, replanner and
`browser_task` inner calls propagate `Usage`, making `max_tokens`/cost budgets
real; and tools returning `{"error": ...}` or
`status in error|blocked|failed|needs_approval` are typed failures instead of
soft successes. Regression coverage: `tests/test_p0_truth.py` and the targeted
browser/MCP/agent suites (692 passed, 2 skipped).

Still open: perception (G01–G03), action/tabs/auth (G04–G06), assertions and
lifecycle (G07–G09), the plan-once loop and `browser_task` (G10–G11), MCP 2026
(G12), egress/admin/RCE and approvals/evidence (G13–G15), CI/gold/benchmarks
(G16), gap-scanner calibration (G17), the product journey (G18), and the
controlled evidence programme (G19).

---

*Prepared 14 November 2026 against the `agent-browser-p0` working tree, including uncommitted P0, egress, and gap-scanner changes on top of `cf47093`. Line numbers refer to that tree. The main report describes the pre-patch audit; the post-report note records the P0 truth patch. External sources were published or accessed on or before 14 November 2026; benchmark numbers carry their harness and judge where known.*
