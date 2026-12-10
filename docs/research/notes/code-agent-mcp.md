# Jambubrowser — how browsing is exposed to AI agents

Read-only code audit, 2026-11-13. Scope: `backend/agent/`, `backend/mcp_server.py`,
`backend/mcp_http.py`, `backend/mcp_tools/`, plus the engine code those surfaces call
(`backend/modules/browser_agent.py`, `browser_page.py`, `browser_flow.py`,
`backend/routes/browser_sessions.py`). No repo changes were made. Tests were inspected,
not executed (the local Python environment does not have `fastapi`/`mcp` installed).

Short verdict: **the MCP surface contains a genuinely good hardened browser-session
design, but the native “ReAct” agent is not a browsing agent at all — it is a one-shot
plan executor whose model never sees a page.** Several MCP tools are also one-shot
selector wrappers that bypass the hardened session and cannot maintain state. Fix the
agent loop and remove/deprecate the one-shot tools before calling either surface
“browsing tools for AI agents.”

---

## 1. Tool inventory

### 1.1 Native agent surface (`backend/agent/builtin_tools.py`)

17 tools are registered (`tests/test_builtin_tool_registry.py:45-62`). Browser-related
ones:

| Tool | Args (derived schema) | Result | Assessment |
|---|---|---|---|
| `browser_navigate` | `url: str` | `{url, title, content[:8000], truncated}` | Own global Playwright page; fixed 15 s `domcontentloaded`; **no URL safety/allowlist**; returns error dict instead of failing (`builtin_tools.py:267-286`). |
| `browser_click` | `selector: str` | `{clicked, url, title, content[:5000], truncated}` | Selector/text only, fixed 5 s click + 10 s load; no refs, no wait policy, no state after action (`builtin_tools.py:289-312`). |
| `browser_extract` | `selector?: str` | `{url, content[:8000], truncated}` or `{matches, content}` | `query_selector_all`; selector branch has no `truncated` flag (`builtin_tools.py:315-343`). |
| `browser_fill` | `selector, value` | `{selector, filled, url}` | No press/submit, no verification that value took (`builtin_tools.py:346-362`). |
| `browser_test_flow` | `url, steps: str (JSON), local=True, approve, stop_on_failure, network: str, trace, har, video, resolve_sources, forbid_evaluate` | compact flow report (`screenshot_base64` stripped) | Strong engine path, but `steps` is a JSON **string**, defaults differ from the MCP tool of the same name, and screenshots are discarded (`builtin_tools.py:379-415`). |
| `browser_test_plan` | `url, goal, kind="", use_llm=False` | plan dict | Authoring helper, not browsing (`builtin_tools.py:418-433`). |
| `browser_import_playwright` | `code` | flow dict | Authoring helper (`builtin_tools.py:436-448`). |
| `scrape_url` (adjacent) | `url, format` | `{content[:5000], truncated, length}` | Read-only one-shot; no session (`builtin_tools.py:95-129`). |
| `web_search` (adjacent) | `query, top_k, engines` | results list | Research, not browsing (`builtin_tools.py:62-92`). |
| `risk_check` (adjacent) | `url` | risk score | No enforcement hook in the loop. |

The native agent has **no session tools, no refs, no screenshot, no telemetry, no
allowlist, no approvals, no receipts** — none of the hardened engine is reachable from
it.

### 1.2 MCP browser surface (`backend/mcp_tools/`)

52 tools are registered in `backend/mcp_tools/__init__.py:14-28`; 22 are browser-facing.

**Browser actions — 5 one-shot tools** (`browser_actions.py`)

| Tool | Args | Result | Problem |
|---|---|---|---|
| `scrape_page` | `url, session_id?` | text page content, `[:10000]` | `session_id` is never sent to the engine (`browser_actions.py:14-30`); every call is a fresh browser; docstring claims a screenshot it does not return (line 17); truncation is silent. |
| `click_element` | `url, selector, session_id?` | text `[:5000]` | One-shot `/act`, fresh context each call; `session_id` ignored (`browser_actions.py:33-50`). Cannot click then type in the same page. |
| `type_text` | `url, selector, text, session_id?` | confirmation text | Same state-loss problem; no submit (`browser_actions.py:53-70`). |
| `take_screenshot` | `url, full_page, session_id?` | **text only** (“Content length”) | Docstring says “Returns base64-encoded PNG”; no image is returned and no image content type is used (`browser_actions.py:73-89`). This is a direct false claim. |
| `navigate_browser` | `url, session_id?` | “Navigated… title” | Actually calls `/scrape`; no navigation state is kept (`browser_actions.py:92-107`). |

**Vision — 2 tools** (`vision.py`)

| Tool | Args | Result | Problem |
|---|---|---|---|
| `visual_grounding` | `url` | selector suggestions | One-shot, selector-based suggestions contradict the ref-based “never selector guesses” contract (`vision.py:14-40`). |
| `analyze_screenshot` | `image_data` (base64) | text | There is no MCP tool that captures an image, so this is only usable with externally supplied images (`vision.py:43-57`). |

**Hardened sessions — 8 tools** (`browser_sessions.py`)

| Tool | Args | Result | Problem |
|---|---|---|---|
| `browser_session_open` | `allow_domains: str` (required), `require_approval=True` | text with session id | No initial URL, no viewport/device/storage state/privacy options; forces domain planning before seeing a page (`browser_sessions.py:14-37`). |
| `browser_session_snapshot` | `session_id, compact=False, delta=False, query="", roles="", max_tokens=0` | text catalog | Full mode shows only first 25 elements and 600 chars of text, with no pagination (`:133-140`). `query`/`roles`/`max_tokens` are silently ignored unless `compact` or `delta` is true (`:116-124`). No snapshot generation id. |
| `browser_session_act` | `session_id, action: str, ref: str, text="", approve=false, files="", dialog=""` | one-line confirmation | `action` has no enum; only click/type/upload; no press/select/wait; returns no post-state or delta (`:144-176`). |
| `browser_session_act_batch` | `session_id, actions: str (JSON), approve, stop_on_error=True` | per-act lines | Array encoded as string; 25-act cap is undocumented in the tool docstring (`:179-222`; cap in `browser_flow.py:218-223`). |
| `browser_session_telemetry` | `session_id, drain=False` | text | Useful; `drain` globally clears buffers (`:225-250`). |
| `browser_token_savings` | none | text | Vanity metric, not a browsing capability; estimates are heuristics (`:253-271`). |
| `browser_session_receipts` | `session_id` | last 10 steps + Merkle root | Full receipt log not exposed (`:274-293`). |
| `browser_session_close` | `session_id` | text | **Broken:** calls `DELETE`, but `_shared.call_engine` only supports GET/POST (`:296-308`; `_shared.py:44-51`). Sessions leak until TTL; cap is 4 (`browser_agent.py:50,87-91`). |

**Testing / flow — 7 tools** (`browser_testing.py`)

| Tool | Args | Result | Problem |
|---|---|---|---|
| `browser_test_flow` | `url, steps="[]", allow_domains="", local=False, approve, stop_on_failure, network="", trace, har, video, resolve_sources, storage_state="", forbid_evaluate, clock="", throttle="", coverage` | compact text report | Same name as native tool but different defaults/schema; all structured args are JSON strings (`:94-171`). `steps=[]` alone returns a “PASS 1/1” run that only performs the implicit navigate, with no assertions. |
| `browser_session_run` | `session_id, steps: str, approve, stop_on_failure, network="", resolve_sources, forbid_evaluate` | compact text report | Requires a session but the `developer` profile excludes `browser_session_open` (`mcp_server.py:35-44`), making it unusable there. |
| `browser_test_plan` | `url, goal, kind="", use_llm=False` | text plan + steps JSON | Authoring, not execution (`:210-237`). |
| `browser_test_matrix` | `url, steps: str, matrix="", local, approve, network=""` | per-variant text | JSON strings; default matrix desktop+mobile (`:240-286`). |
| `browser_export_playwright` | `steps: str, name, base_url` | TypeScript source | Authoring (`:289-311`). |
| `browser_import_playwright` | `code` | text + steps JSON | Authoring (`:314-348`). |
| `browser_task` | `url, goal, inputs="{}", local=True, approve` | plan+run report | Meta-tool; template-only planning because it calls `/plan` without `use_llm` (`:351-403`); defaults `local=True` while `browser_test_flow` defaults false. |

**Research adjacent — 5 tools** (`research.py`): `research_web`, `search_multi_engine`,
`search_academic`, `search_code`, `deep_research`. All are one-shot and do not share a
browser session; `deep_research` concatenates rounds without a size bound
(`research.py:97-122`).

**Non-browser tools — 30:** `query_brain`, `recall_memory`, `get_brain_stats`,
`list_custom_tools`, `execute_tool`, `check_engine_health`, `get_system_stats`,
`start_mission`, `stop_mission`, `dcm_status`, `dcm_infer`, `dcm_models`,
`dcm_earnings`, `dcm_settlement_log`, `simulation_quote`, `simulation_submit`,
`simulation_nodes`, `simulation_jobs`, `vpn_status`, `vpn_select`, `vpn_probe`,
`meshpay_audit`, `meshpay_anchor`, `agent_eval_certify`, `agent_eval_verify`. They are
out of scope for browsing, but they are in the default MCP profile and increase tool
selection cost and blast radius (see P0-4).

### 1.3 Duplication, overlap, naming

- **Navigation has five spellings:** `browser_navigate` (builtin), `navigate_browser`
  (MCP), `scrape_page` (MCP), `browser_session_open` + `browser_session_run`, and
  `browser_test_flow`. Only the last two are stateful.
- **Click/fill has four:** `browser_click`/`browser_fill` (builtin),
  `click_element`/`type_text` (MCP one-shot), `browser_session_act`, and
  `browser_session_act_batch`/`browser_session_run`.
- **Page reading has five formats:** `browser_extract` (text), `scrape_page` (text),
  `browser_session_snapshot` (refs), `visual_grounding` (selectors), and research tools
  (synthesized prose). No shared observation type.
- **Same tool name, different schema across surfaces:** `browser_test_flow`,
  `browser_test_plan`, `browser_import_playwright`. Native `browser_test_flow` has
  `local=True`; MCP has `local=False` and seven more args (`builtin_tools.py:379-391`
  vs `browser_testing.py:94-103`).
- **Naming inconsistency:** `browser_navigate` vs `navigate_browser`; `browser_click`
  vs `click_element`; `browser_fill` vs `type_text`; `scrape_url` vs `scrape_page`;
  `browser_session_*` vs `browser_*`; `browser_token_savings` is not a browser action.
- **Report rendering is duplicated:** engine `render_flow_report`
  (`browser_flow.py:234-300`) and MCP `_render_flow` (`browser_testing.py:15-91`).
  The MCP version drops `status` (BLOCK/INCONCLUSIVE), `evaluated`, `screenshots`,
  `network_policy`, `diagnostics`, `worker_errors`, and dialogs, and labels every
  non-passing step “FAIL”.
- **Memory duplication:** `query_brain` and `recall_memory` hit the same
  `/memory/recall` endpoint (`memory_tools.py:14-58`); `get_brain_stats` and
  `get_system_stats` overlap (`memory_tools.py:61-73`, `system.py:31-46`).

### 1.4 Footguns

1. Selector-based one-shot actions (`click_element`, `type_text`, `browser_click`,
   `browser_fill`) cannot complete a login or wizard because each call creates a new
   page (`browser_actions.py:33-70`; `builtin_tools.py:289-362`).
2. `take_screenshot` returns no image (`browser_actions.py:73-89`) and native
   `_compact_flow` explicitly removes `screenshot_base64` (`builtin_tools.py:365-376`).
3. `allow_domains` is a mandatory comma string on session open
   (`browser_sessions.py:14-29`; engine validator `routes/browser_sessions.py:92-97`),
   so a read-only “show me this page” task needs a domain decision first.
4. Structured values are strings (`steps`, `actions`, `network`, `matrix`,
   `storage_state`, `clock`, `throttle`, `inputs`), inviting double-encoding
   (`browser_testing.py:94-103`; `browser_sessions.py:179-199`).
5. Invalid `network`/`clock`/`throttle` JSON is silently replaced with `None`
   (`browser_testing.py:147-153`), so a test can “pass” without the mocks it asked for.
6. `browser_session_snapshot(session_id, query="login")` silently ignores `query`
   because params are only sent when `compact` or `delta` is set
   (`browser_sessions.py:116-124`).
7. `browser_session_close` always fails (DELETE unsupported), and the global cap is 4
   sessions (`_shared.py:44-51`; `browser_agent.py:50,87-91`).
8. `developer` profile keeps `browser_session_run` but removes
   `browser_session_open` (`mcp_server.py:35-44`), so the kept tool cannot be used.
9. `browser_task` defaults to `local=True` while `browser_test_flow` defaults to
   `local=False` (`browser_testing.py:351-364` vs `:94-103`).
10. Native browser tools return `{"error": ...}` without raising
    (`builtin_tools.py:92,129,274,286,296,312,343,354,362`), so the loop records a
    failed navigation as `success=True` and only an LLM judge may notice.

---

## 2. Observation and result formats

### 2.1 Text-only, with one intentional exception

- Every MCP tool is declared `async def ... -> str` (all of `mcp_tools/*.py`). FastMCP
  wraps those as text content. There is **no use of `ImageContent`,
  `structuredContent`, a project-declared `outputSchema`, or a resource link** anywhere
  in `backend/mcp_tools/` or `backend/mcp_server.py`.
- Native tools return Python dicts (`builtin_tools.py`), but `ToolResult.to_dict`
  nests them under `data` (`agent/tools.py:46-61`) and the loop streams the whole dict
  as an event (`loop.py:481`). The model only sees text in the verifier/synthesis
  prompts; there is no image channel.
- `browser_test_flow` can capture screenshots, but `_compact_flow` replaces
  `screenshot_base64` with the string `"captured"` and deletes the payload
  (`builtin_tools.py:365-376`). The MCP flow renderer never mentions screenshots
  (`browser_testing.py:15-91`) even though the engine report has a `screenshots` list
  (`browser_agent.py:1427-1440`).
- `take_screenshot` claims base64 but returns only a content length
  (`browser_actions.py:73-89`). The engine route that *does* return base64
  (`routes/browser_sessions.py:628-639`) is not exposed through MCP.
- The engine already has a rich structured report (`browser_agent.py:1427-1470`:
  `ok/status/passed/failed/total/steps/evaluated/screenshots/console_errors/
  failed_requests/bad_responses/dialogs/final_url/title/duration_ms/coverage/
  diagnostics/worker_errors/savings`). MCP flattens it to text and drops most fields.

### 2.2 Truncation

| Location | Cap | Disclosure |
|---|---|---|
| `browser_navigate` | 8,000 chars body | `truncated` bool (`builtin_tools.py:278-283`) |
| `browser_click` | 5,000 chars body | `truncated` bool (`:304-309`) |
| `browser_extract` full | 8,000 chars | `truncated` bool (`:336-341`) |
| `browser_extract` selector | 8,000 chars joined | **no** `truncated` (`:324-335`) |
| `scrape_page` | 10,000 chars | **no** marker (`browser_actions.py:29-30`) |
| `click_element` | 5,000 chars | no marker (`:50`) |
| `browser_session_snapshot` full | 25 elements; 600 chars text | “and N more”, but no text-truncation marker (`browser_sessions.py:133-140`) |
| `browser_session_snapshot` compact | 60 rows / 12 delta; optional `max_tokens` | `omitted` + `hint` (`browser_sessions.py:40-89`; `browser_debug.py:568-620`) |
| `browser_session_receipts` | last 10 steps | count/merkle shown (`browser_sessions.py:287-292`) |
| `_render_flow` | all steps, 5 console/failed/bad | no total-step cap beyond engine 100 (`browser_testing.py:48-91`) |
| `deep_research` | none | unbounded concatenation (`research.py:107-122`) |
| `query_brain` | 300 chars per memory | no omitted count (`memory_tools.py:31-35`) |

Silent truncation is a recurring problem: the model cannot tell “the page has 25
elements” from “I was shown 25 of 200.”

### 2.3 Redundant page fetches

- `navigate_browser`, `scrape_page`, `click_element`, `type_text`, and
  `take_screenshot` each call `/scrape` or `/act`, which creates/uses a fresh
  crawl4ai/Playwright run (`browser_actions.py:23-26,43-47,63-67,82-86,101-104`).
  `session_id` is accepted but never sent. A three-step form fill therefore renders
  the page three times and cannot preserve the first field.
- Native `browser_click` and `browser_extract` re-run `page.inner_text("body")` after
  every action (`builtin_tools.py:302-309,336-341`), re-reading the whole page even
  when the caller only needs a delta.
- `visual_grounding` fetches the page again independently (`vision.py:22-25`).
- In contrast, `browser_session_snapshot` snapshots once per call, and
  `browser_session_act_batch` deliberately avoids re-snapshotting between acts
  (`browser_sessions.py:179-222`). That is the right model; the one-shot tools should
  be removed or implemented on top of it.

### 2.4 Token estimates are heuristics, not measurements

- Engine `estimate_tokens` is `len(json)/4` (`browser_flow.py:306-321`); snapshot
  `tokens_estimate` is the same formula over the projected view
  (`browser_debug.py:615-617`).
- MCP `_render_flow` displays the engine's `tokens_estimate` for the **full engine
  report**, not for the rendered text it actually returns (`browser_testing.py:20-32`).
  Because the renderer drops fields, the displayed number can be too high; because it
  adds formatting, it can be too low.
- `browser_token_savings` compares against a formula that assumes 40 elements and 600
  chars of text, not the actual page (`browser_flow.py:19-39`).
- Native tools report no token estimate at all.
- The agent's `max_tokens` budget is not real: planner, verifier, and replanner calls
  are never added to `total_usage`; only synthesis is (`loop.py:375-378`), and only
  tool-reported metadata is added per step (`loop.py:483-486`). No builtin tool sets
  that metadata, so `max_tokens` effectively never fires.

---

## 3. Agent loop (`backend/agent/loop.py`)

### 3.1 Tool selection is a one-shot plan, not ReAct

`decompose_goal` is called once (`loop.py:315-324`), producing a fixed list of
`PlanStep(tool, args)` from a single LLM completion (`plan.py:120-168`). The loop then
executes that list (`loop.py:333-369`). The planner receives only:

- tool names, parameter names, and one-line tool descriptions — **no parameter
  types, required/default markers, or per-argument descriptions**:
  `_describe_tools` builds `name(params): description` (`plan.py:104-117`);
- user context from memory retrieval, procedural hints, and the plan library
  (`loop.py:69-101`, `routes/v2.py:154-168`);
- no page observation, no tool result, no conversation history.

The planner is therefore asked to pre-compute `browser_click(selector=...)` and
`browser_fill(selector=...)` arguments before any page is loaded. This is the central
design defect: it is plan-execute, not reason-act-observe. The module docstring claims
“ReAct/Plan-Execute” and native tool-use (`loop.py:1-17`), but
`to_openai_tools`/`to_anthropic_tools` (`tools.py:181-204`) are never called, and the
plan is a JSON blob, not native tool calls.

Worse, the plan's last step is usually `final_answer` with text authored at plan time
(`plan.py:95-100`). `_execute_step` copies that pre-written text into the answer and
breaks (`loop.py:515-519`; handler `builtin_tools.py:255-264`). The verifier
short-circuits `final_answer` to `advanced=True` (`verifier.py:79-80`). So the normal
path produces an answer that **cannot contain anything learned from browsing**. The
only observation-grounded path is `_synthesize`, used when no `final_answer` step ran
(`loop.py:373-378,611-671`), which the prompt makes unlikely.

### 3.2 Replanning is a no-op

```python
for step_idx, step in enumerate(plan.steps):   # loop.py:333 — iterator bound here
    ...
    if outcome.plan is not None:
        plan = outcome.plan                    # loop.py:360-361 — rebinds local name
```

Rebinding `plan` does not change the iterator created from the original `plan.steps`
list. A replanned plan is emitted in the `replanned` event and stored in the final
result, but **none of its steps are executed**. The loop continues the original plan.
All three failure paths (`tool raised`, `success=False`, weak verification) converge on
this dead end (`loop.py:447-513`). `tests/test_agent_loop_steps.py:224-241` asserts that
a `replanned` event appears, not that the replacement plan runs, so the bug is
invisible to CI.

This also corrupts the final result: after a replan, `plan` points at the replacement
plan while `step.result` only exists on the original steps, so `_synthesize` sees a
mostly empty plan (`loop.py:611-633`).

### 3.3 Budgets, context, verification

- Defaults: 10 steps, 30k tokens, 120 s (`loop.py:225-227`). The plan parser hard-caps
  at 10 steps (`plan.py:192`). The `browser` preset asks for 15 steps and 120 s
  (`harness_defaults.py:153-161`), but 15 can never be planned, and one
  `browser_test_flow` allow up to 300 s (`browser_testing.py:168`) — the wall-clock
  check happens only before a step (`loop.py:334-344`).
- No per-tool or per-step timeout. A hung flow can consume the whole run.
- Verification is one LLM call after each successful tool (`verifier.py:56-100`).
  Heuristics only catch `result.get("success") == False`; browser tools return
  `success=True` with an `error` key, so a failed navigation skips the heuristic.
  Unparseable verdicts default to `advanced=True` (`verifier.py:110-115`), so a
  broken verifier never blocks anything.
- `total_usage` ignores planner/verifier/replan cost (`loop.py:300,375-378,483-486`),
  so the reported `total_tokens` and `max_tokens` budget are wrong.
- There is no scratchpad or rolling summary. `PlanStep.result` stores the raw tool
  dict; `_synthesize` truncates each observation to 1,500 chars
  (`loop.py:627-629`). The verifier receives the full result dict, which for
  `browser_navigate` can be 8,000 chars (`verifier.py:84-89`); no cap for dict data.
- `ToolRegistry.execute` silently drops unknown kwargs (`tools.py:157-177`). A planner
  that invents `url` for `browser_click` gets a signature error or a silently altered
  call rather than a schema violation.
- `RiskLevel` is metadata only (`tools.py:26-29,41`); the loop never checks it. A plan
  can call `code_exec` (HIGH) or `vault_get` (MEDIUM) with no approval gate
  (`builtin_tools.py:493-511`).

### 3.4 Failure behavior, stale refs, timeouts, partial success

- **Native tool failure:** most browser tools catch and return `{"error": ...}`
  (`builtin_tools.py:92,129,274,286,296,312,343,354,362`), so `ToolResult.success` is
  `True`; the deterministic failure branch (`loop.py:464-476`) never runs. The LLM
  verifier may catch it, but its default on parse failure is “advanced.”
- **MCP stale ref:** if the ref is absent from the current catalog, engine raises
  `unknown_ref` with “snapshot again” (`browser_agent.py:779-786`), surfaced as
  `Action refused/failed: Engine HTTP 403: {'reason': 'unknown_ref', ...}`
  (`browser_sessions.py:168-172`; `_shared.py:56-69`).
- **MCP ref reassignment:** refs are renumbered `@e1…` on every snapshot
  (`browser_page.py:1762-1768`), and old `data-jambu-ref` attributes are not cleared
  before reassignment (`SNAPSHOT_JS`, `browser_page.py:1757-1805`). A stale `@e3` can
  resolve to a different element after a new snapshot, or to a detached element that
  still carries the old attribute. There is no `generation`/snapshot id in the
  response and no stale-ref check in `act` beyond “is the ref in the catalog”
  (`browser_agent.py:779-786`). This can silently click the wrong element.
- **MCP timeout:** a Playwright timeout from a stale selector is not a `SessionRefused`;
  the route catches only `SessionRefused` (`routes/browser_sessions.py:390-400`), so it
  becomes an HTTP 500. `_shared` reports `Engine returned status 500` with no detail
  (`_shared.py:53-69`). The agent gets no “snapshot again” hint.
- **Partial success:** `act_batch` returns `passed/count`, per-act results, `stopped_at`,
  and `reobserve` (`browser_sessions.py:202-222`); `run_flow` returns per-step status,
  `diagnostics`, and `stop_on_failure` (`browser_agent.py:1360-1470`). This part is
  good. The one-shot actions have no partial-success concept because each call is its
  own page.

### 3.5 Streaming and cancellation

- The agent streams **step events**, not LLM tokens: `run()` is an async generator
  (`loop.py:272-402`) exposed as SSE (`routes/v2.py:179-193`).
- There is no cancellation endpoint and no `try/finally` around the run. If the client
  disconnects, `_teardown_browser()` at `loop.py:399` may never run; the module-global
  browser/page remains open. The MCP/engine side has TTL reaping
  (`browser_agent_service.py:58-75`), but the native global has no reaper.
- `_teardown_browser` closes the process-wide browser after **every** agent run
  (`loop.py:399`), which would kill another concurrent run's page because `_browser`
  and `_page` are globals (`builtin_tools.py:20-44`).

---

## 4. MCP server (`backend/mcp_server.py`, `backend/mcp_http.py`)

### 4.1 Transports, auth, sessions, profiles

- **Transports:** stdio (`mcp.run()`, `mcp_server.py:85-86`) and Streamable HTTP
  (`mcp_http.py:164-166`), mounted at `/mcp` in the engine (`engine.py:536-537`).
  SSE is not implemented (correctly avoided).
- **Auth:** static `JAMBU_MCP_TOKEN` or any active engine API key, via
  `Authorization: Bearer` or `X-API-Key` (`mcp_http.py:79-117`). 401 includes a
  challenge. Public paths: health and server card (`:44-49`). No OAuth, no scopes.
- **HTTP mode is stateless** (`mcp_http.py:156-160`), so there is no MCP-level session
  store; browser state is engine-side `session_id`. Good for horizontal scaling, but
  there is no ownership binding: any valid key can use any `bs-…` id (40-bit random,
  `browser_agent_service.py:92`), and the global cap is 4 sessions
  (`browser_agent.py:50,87-91`).
- **Profiles:** `full` (52), `curated` (51; removes `execute_tool`), `developer` (8)
  (`mcp_server.py:33-79`). `mcp_server` applies the profile at import from
  `JAMBU_MCP_PROFILE`; `mcp_http.active_profile()` only *reports* `full|curated`
  (`mcp_http.py:60-68`), so a `developer` HTTP deployment would run the developer
  filter but advertise `full` in the card. The HTTP default is **full**, despite the
  module docstring saying remote deployments should use curated
  (`mcp_http.py:8-13,60-68,152-166`).
- **Server card:** advertises 52 tools by enumeration (`mcp_http.py:224-256`), but the
  description string says “28 MCP tools” (`mcp_http.py:51-53`). Docs/tests disagree:
  `tests/test_mcp_server.py:55-94` calls it a “42-tool surface” and only asserts
  `actual >= expected` (`:332`), so the count drift is not caught.
- **No resources, prompts, completions, logging, progress, sampling, elicitation, or
  tasks.** There is no `mcp.resource(...)`, `mcp.prompt(...)`, or `Context` parameter in
  any tool. The pinned SDK is `mcp>=1.0,<2.0` (`requirements.txt:63-64`), and the code
  uses the 1.x `mcp.server.fastmcp.FastMCP` API (`mcp_server.py:20`). MCP 2025-11+
  structured output, elicitation, and task primitives are not used.
- **Logging:** standard Python logging only; no MCP logging capability, no tool-call
  audit at the MCP layer. The engine access log sees the HTTP calls; the session
  receipt log sees browser actions (`browser_agent.py:512-538`).

### 4.2 Per-call engine dependency and latency

Every tool proxies to `JAMBU_ENGINE_URL` (default `http://localhost:8001`) with a fresh
`httpx.AsyncClient` per call (`_shared.py:25-36`). The stdio server does **not** start
or embed the engine, so an external agent must run two processes; if the engine is
down, every tool returns “Engine is not running. Start it with: python engine.py”
(`_shared.py:72-73`). This is a significant onboarding and latency difference from
Playwright MCP, which is self-contained.

- No connection pooling, no retry/backoff, no circuit breaker.
- Auth validation on HTTP hits SQLite synchronously per request
  (`mcp_http.py:86-90`; `core/api_keys.py:79-111`), blocking the event loop.
- Flow calls allow 300 s (`browser_testing.py:168,204`) and matrix 600 s (`:269`),
  longer than many MCP client defaults; MCP requests are excluded from the engine's
  30 s request-timeout middleware (`engine.py:369-378`), so a hung flow can occupy a
  worker until the httpx timeout.
- The engine's `browser_session_close` HTTP DELETE is correct
  (`routes/browser_sessions.py:809-814`); only the MCP wrapper is broken.

### 4.3 Security posture

- **Remote default exposes `execute_tool`**, which loads and executes
  `tools/<name>.py` by path (`routes/tools.py:69-88`). The path is built with
  `os.path.join(tools_dir, f"{req.name}.py")` and not confined, so `../` traversal is
  possible for an authenticated caller. Curated mode removes the MCP tool, but it is
  not the default for HTTP.
- The MCP auth middleware writes `scope["jambu_ingress"]` with `Source.MCP`
  (`mcp_http.py:134-145`), but no tool reads it; `Source.MCP` is declared data-only
  (`core/ingress.py:49`), yet MCP can start missions, spend simulation budget, anchor
  payments, and execute code. The “data-only surface” comment is not enforced.
- `approve: bool` on `browser_session_act`/`browser_test_flow` is a normal tool
  argument, so the model can approve its own risky actions. There is no MCP
  elicitation, no approval token, and no handoff tool. The engine's human-takeover and
  screenshot routes (`routes/browser_sessions.py:628-650`) are not exposed via MCP.
- Native `browser_navigate` does not call `is_safe_url` or any allowlist
  (`builtin_tools.py:267-275`), unlike the engine session path
  (`browser_agent.py:553-573`).
- `/act` constructs JavaScript by interpolating `step.selector` and `step.value`
  (`routes/browser.py:168-186`), so a model-supplied selector/value is an injection
  surface in the legacy one-shot path.

---

## 5. State and memory

**Native agent**

- Semantic memory: `memory_recall`/`memory_store` (`builtin_tools.py:164-205`); user
  profile and retrieval are injected by the route (`routes/v2.py:154-168`).
- Procedural memory: `enrich_context` calls `get_procedural_hints` for the planner
  (`loop.py:84-92`).
- Plan library: `advise_planner` adds a cached template to planner context
  (`loop.py:94-100`), and every completed run is cached (`loop.py:397,552-564`).
- Credentials: `vault_get` returns a credential object to the model
  (`builtin_tools.py:132-147`); it is not injected into the browser securely.
- **Harness memory policy is dead:** `self._memory_policy` is stored and never read
  (`loop.py:246,253`). The browser preset's `use_session_memory` and
  `use_procedural_memory` flags (`harness_defaults.py:147-152`) have no effect.
- **Harness tool list is dead:** `HarnessConfig.tool_registry_names`
  (`harness.py:239-241`, browser preset `harness_defaults.py:143-146`) is never used to
  filter the registry; `Agent.__init__` registers all builtins (`loop.py:231-234`).
  `LLMRoutingSpec` is also unused (`_llm_routing` stored, never read).
- **Plan library is poisoned by success:** `_cache_plan_template` always passes
  `success=True` (`loop.py:562`), and every completed run is cached whether or not it
  produced a grounded answer, so failed or hallucinated plans become “successful”
  templates. `record_outcome(success=False)` is never called from the loop (only tests
  call it, `tests/test_plan_library.py:44-51`).
- **No site knowledge:** nothing keys memory by domain/URL, stores selector maps, or
  records a successful browser flow as a reusable skill. The engine can record flows
  (`routes/browser_sessions.py:607-625`), but neither the agent nor MCP exposes it.

**MCP / external agent**

- Read-only memory: `query_brain` and `recall_memory` (`memory_tools.py:14-58`).
- No `memory_store`, no `vault_get`, no plan library, no skill library, no site
  knowledge. `list_custom_tools`/`execute_tool` are code tools, not learned browser
  skills (`skills.py:15-54`).
- Sessions are ephemeral: `BrowserAgentService.open` creates an ephemeral context
  (`browser_agent_service.py:138-141`); `storage_state` exists on the HTTP open model
  (`routes/browser_sessions.py:89`) but is not exposed by `browser_session_open`
  (`browser_sessions.py:14-29`). Cookies/login do not persist across `browser_test_flow`
  calls because each call opens and closes a session (`browser_agent_service.py:193-268`).
- `browser_task` re-plans every call and does not cache a successful flow by
  URL+goal (`browser_testing.py:351-403`).
- TTL: 900 s hard, 300 s idle (`browser_agent.py:51-66`); the reaper is lazy, on
  open/get/list (`browser_agent_service.py:58-75`).

---

## 6. Test coverage

**Covered**

- Tool registry basics: schemas from signatures, idempotent registration, unknown tool,
  exception capture, OpenAI/Anthropic serialization (`tests/test_agent_loop.py:39-138`).
- Builtin names/risk levels/grouping (`tests/test_builtin_tool_registry.py:45-150`).
- Plan JSON parsing and verifier heuristics (`tests/test_agent_loop.py:185-257`).
- Loop happy path, tool exception → `replanned` event, weak verification → event,
  budget helper (`tests/test_agent_loop_steps.py:203-251`).
- Source collection, context enrichment, answer extraction (`:39-151`).
- MCP stdio boot, 42-name subset presence, non-empty description/schema
  (`tests/test_mcp_server.py:137-174,311-339`).
- MCP HTTP auth (401, bearer, X-API-Key, public card/health), profile counts (52/51/8),
  official-client list (`tests/test_mcp_remote.py:46-187,255-321`).
- Session allowlist, approval gates, PII masking, unknown ref, receipts/Merkle,
  compact/delta snapshot, service cap/close, HTTP close
  (`tests/test_browser_agent.py:98-560`).
- Plan library normalization/matching/persistence (`tests/test_plan_library.py`).
- Engine flow/determinism/codegen/assertions (many `test_browser_*` files).

**Untested / under-tested**

- **Replanned plan execution** (only the event is asserted; the P0 bug survives).
- **Any native browser tool behavior** (`browser_navigate`/`click`/`extract`/`fill`):
  only registration is tested.
- **Any MCP browser tool against a live engine**: no test calls
  `browser_session_act`, `browser_session_close`, `browser_test_flow`,
  `take_screenshot`, `navigate_browser`, `click_element`, or `type_text` end-to-end.
- **`_shared` DELETE** and the close tool.
- **Screenshot/image content** and `ImageContent`.
- **Structured content / `isError`** on failures.
- **Ref reassignment/stale-ref safety** after a second snapshot.
- **Full-snapshot 25-element cap and `query` ignored unless compact**.
- **Token budget accounting** (planner/verifier tokens, `max_tokens` firing).
- **Cancellation/disconnect cleanup** and concurrent agent runs sharing the global
  browser.
- **Remote default profile security** (no test that HTTP defaults curated or excludes
  `execute_tool`).
- **Invalid `network`/`clock`/`throttle` JSON** silently falling back.
- **`browser_task` nested placeholders** and `local=True` default.
- **MCP docs/count drift** (test expects 42, accepts extras; card says 28).
- **`developer` profile usability** (session_run without session_open).
- **Plan library pollution** (loop always marks success).
- **Harness config tool/memory/LLM routing wiring.**

---

## 7. Prioritized defects

### P0 — blocks browsing or is unsafe by default

| # | Defect | Evidence |
|---|---|---|
| P0-1 | **The native “browsing” agent never observes pages.** Plan is generated once with all tool args; no result is fed back to the planner. `final_answer` text is pre-written at plan time, so the answer cannot contain what the browser saw. This is plan-execute, not ReAct. | `loop.py:315-369`; `plan.py:78-101,120-168`; `loop.py:515-519`; `builtin_tools.py:255-264` |
| P0-2 | **Replanning never executes.** The loop iterates the original `plan.steps` list while rebinding `plan` to the replacement; all failure recovery is cosmetic. | `loop.py:333,360-361,447-513`; `tests/test_agent_loop_steps.py:224-241` |
| P0-3 | **`take_screenshot` returns no image**, and no MCP tool returns image content. Native flow deliberately strips screenshots. Agents cannot visually verify anything. | `browser_actions.py:73-89`; `builtin_tools.py:365-376`; no `ImageContent` in `mcp_tools/` |
| P0-4 | **Remote MCP defaults to `full` and exposes `execute_tool`** (loads/executes `tools/<name>.py`), contradicting the “curated for remote” docstring. Path traversal is possible in the tool loader. | `mcp_http.py:8-13,60-68,152-166`; `mcp_server.py:33,82`; `routes/tools.py:69-88` |
| P0-5 | **Native browser is a process-global page with no URL safety or allowlist.** Concurrent runs share cookies/state; `_teardown_browser` kills other runs. `browser_navigate` can reach `file://`, localhost, or cloud metadata. | `builtin_tools.py:20-44,47-55,267-275`; `loop.py:399` |

### P1 — correctness, safety, interop

| # | Defect | Evidence |
|---|---|---|
| P1-1 | `browser_session_close` always fails because `_shared` supports only GET/POST. Sessions leak until TTL; global cap 4. | `browser_sessions.py:296-308`; `_shared.py:44-51` |
| P1-2 | Stale refs have no generation/epoch. Refs are reassigned each snapshot and old `data-jambu-ref` attributes are not cleared, so a stale ref can click a different element. | `browser_page.py:1757-1805`; `browser_agent.py:679-707,779-786`; `browser_sessions.py:92-141` |
| P1-3 | Browser tools return `{"error": ...}` as a successful result; the loop's deterministic failure path never runs for them. | `builtin_tools.py:92,129,274,286,296,312,343,354,362`; `verifier.py:72-78` |
| P1-4 | `RiskLevel` is not enforced. `code_exec` (HIGH) and `vault_get` (MEDIUM) can be planned and executed without approval. | `tools.py:26-29,41`; `loop.py:449`; only read at `routes/v2.py:224` |
| P1-5 | Approval is model-controlled (`approve: bool`). No MCP elicitation, no approval token, no handoff/takeover tool, no screenshot route exposed. | `browser_sessions.py:144-159`; `browser_testing.py:127`; engine routes `routes/browser_sessions.py:628-650` not exposed |
| P1-6 | No MCP `browser_session_navigate`; `browser_session_open` has no URL and requires a hand-written `allow_domains` list. The only ways to reach a page are the non-obvious `browser_session_run`/flow or a click. | `browser_sessions.py:14-37,312-321`; engine route exists `routes/browser_sessions.py:346-352` |
| P1-7 | Full snapshot hides most of the page (25 elements, 600 chars) with no pagination; `query`/`roles` are silently ignored unless `compact`/`delta`. | `browser_sessions.py:116-141` |
| P1-8 | MCP flow renderer drops `status` (BLOCK/INCONCLUSIVE), `evaluated`, `screenshots`, `diagnostics`, dialogs, and labels blocked as FAIL. It duplicates the engine renderer instead of using it. | `browser_testing.py:15-91` vs `browser_flow.py:234-300` |
| P1-9 | Arrays/objects are JSON **strings** (`steps`, `actions`, `network`, `matrix`, `storage_state`, `clock`, `throttle`, `inputs`). Invalid `network`/`clock`/`throttle`/`storage_state` JSON silently becomes `None`, so tests can run without the requested mocks or auth state. | `browser_testing.py:94-103,147-153`; `browser_sessions.py:179-199` |
| P1-10 | No structured results or error flag: every tool returns text; failures are ordinary text, so clients cannot branch on `ok/isError`; artifacts are text paths. | all `mcp_tools/*.py`; `_shared.py:10-12` |
| P1-11 | Token budget is fake: planner/verifier/replan usage is not counted; `max_tokens` cannot fire. | `loop.py:300,375-378,483-486` |
| P1-12 | No cancellation/disconnect cleanup; no `try/finally` in the run; process-global browser is not reaped. | `loop.py:272-402,399`; `routes/v2.py:179-193` |
| P1-13 | Plan library records every completed run as success and never records failures; templates become misleading. | `loop.py:397,552-564`; `plan_library.py:91-113` |
| P1-14 | Global session cap and no ownership/tenant binding: any authenticated MCP caller can use any session id; 4 concurrent sessions total. | `browser_agent.py:50,87-91`; `browser_agent_service.py:92,179-191`; `mcp_http.py:134-145` |
| P1-15 | One-shot action tools ignore `session_id` and re-render a fresh page each call; multi-step flows cannot work through them. | `browser_actions.py:14-107` |
| P1-16 | No wait primitive in `browser_session_act`; post-click state is only URL-checked, so SPA snapshots race rendering. | `browser_sessions.py:144-176`; `browser_agent.py:845-859` |
| P1-17 | No credentials/site-memory write in MCP; no `storage_state` on session open; external agents cannot log in and reuse a session. | `browser_sessions.py:14-29`; `memory_tools.py`; open model `routes/browser_sessions.py:79-90` |
| P1-18 | MCP 2025-11+ features unused: no structured output, elicitation, tasks, resources, prompts, progress, logging. Long flows cannot be taskified or human-approved. | `mcp_server.py`; `mcp_http.py`; pinned `mcp<2` (`requirements.txt:63-64`) |
| P1-19 | `developer` profile keeps `browser_session_run` but removes `browser_session_open`; the tool is unusable in that profile. | `mcp_server.py:35-44`; `browser_testing.py:174-207` |
| P1-20 | HarnessConfig `tool_registry_names`, `memory_policy`, and `LLM routing` are not wired; the “browser” preset does not restrict tools and does not affect memory/LLM choice. | `loop.py:231-254`; `harness.py:239-250`; `harness_defaults.py:130-167` |

### P2 — ergonomics, docs, polish

| # | Defect | Evidence |
|---|---|---|
| P2-1 | Naming/duplication: `browser_navigate`/`navigate_browser`; `browser_click`/`click_element`; `browser_fill`/`type_text`; same-name tools with different schemas across surfaces. | `builtin_tools.py:541-565`; `browser_actions.py:111-117`; `browser_testing.py:94-103` |
| P2-2 | Snapshot/flow text truncation is silent in full mode; `scrape_page` 10k and selector extract 8k have no marker. | `browser_sessions.py:133-140`; `browser_actions.py:29-30`; `builtin_tools.py:324-335` |
| P2-3 | `browser_token_savings` is a vanity metric built on a 40-element/600-char formula; not a browsing capability. | `browser_sessions.py:253-271`; `browser_flow.py:19-39` |
| P2-4 | `receipts` shows only the last 10 steps; full log/evidence not exposed via MCP. | `browser_sessions.py:287-292` |
| P2-5 | `browser_session_act` action is a free string (no enum); `files` is a comma string; `browser_test_plan` `kind` is a free string; `pass_threshold`/`rounds`/`replicates` lack schema bounds. | `browser_sessions.py:144-160`; `browser_testing.py:210-222`; `agent_eval.py:14-30`; `simulation.py:14-30` |
| P2-6 | `_render_compact` filters empty cells before positional join, so columns can shift (contrary to its docstring). | `browser_sessions.py:52-53` |
| P2-7 | `browser_task` only substitutes placeholders in top-level string values; nested objects are missed; planning is template-only because `use_llm` is not passed. | `browser_testing.py:379-396`; `:373-375` |
| P2-8 | `browser_test_flow` with default `steps="[]"` returns a “PASS 1/1” run that only performs the implicit navigate, with no assertions — it looks successful without testing anything. | `browser_testing.py:94-103,155-171`; `browser_agent_service.py:238-241` |
| P2-9 | Docs/count drift: `mcp_http` says 28 tools, server docstring says 52, test says 42; card and tests assert 52; test only checks missing, not extras. | `mcp_http.py:51-53`; `mcp_server.py:1`; `tests/test_mcp_server.py:55-94,332` |
| P2-10 | `active_profile` HTTP only accepts full/curated; a `developer` env value is shown as `full` in the card. | `mcp_http.py:60-68`; `mcp_server.py:59-78` |
| P2-11 | `check_token` validates an API key against SQLite synchronously on every request; no cache. | `mcp_http.py:86-90`; `core/api_keys.py:79-111` |
| P2-12 | Fresh `httpx.AsyncClient` per tool call; no pooling/retry; engine URL fixed at import. | `_shared.py:25-36` |
| P2-13 | Duplicate memory tools (`query_brain`/`recall_memory`) and overlapping stats/health tools. | `memory_tools.py:14-73`; `system.py:14-46` |
| P2-14 | Research tools duplicate search paths and `deep_research` output is unbounded. | `research.py:15-122` |
| P2-15 | Native `browser_test_flow` strips screenshots even when `video`/`trace`/`har` are requested; artifacts are not exposed to the model. | `builtin_tools.py:365-376`; `_compact_flow` |
| P2-16 | No per-tool idempotency keys; a timed-out `click`/`browser_task` retry can double-submit. | `browser_sessions.py:144-222`; `browser_testing.py:351-403` |
| P2-17 | Engine `/act` builds JS by interpolating selector/value. | `routes/browser.py:168-186` |
| P2-18 | `ToolSpec.returns`/`examples` are never used; OpenAI/Anthropic serializers are dead code; planner sees only parameter names. | `tools.py:34-42,181-204`; `plan.py:104-117` |
| P2-19 | Test docstring says 18 builtins but the set has 17; MCP test docstring says 42 but surface is 52. | `tests/test_builtin_tool_registry.py:1-15,45-62`; `tests/test_mcp_server.py:55-94` |
| P2-20 | No `instructions` string on FastMCP, no tool annotations (`readOnlyHint`/`destructiveHint`), no examples in schemas. | `mcp_server.py:27-29` |

---

## 8. Proposed consolidated taxonomy for agents

Design goals: one session lifecycle; refs with a generation; every observation is
typed; actions return a delta and telemetry; screenshots are image content; approvals
are out-of-band; arrays are arrays; errors are errors. Keep Jambu's differentiators
(allowlist, approvals, receipts, deterministic flows, matrix, telemetry) but stop
exposing the one-shot legacy wrappers.

### 8.1 Core browser tools (12)

| Tool | Args | Result |
|---|---|---|
| `browser_open` | `url: string` (required), `allow_domains?: string[]` (default: URL host), `local?: boolean=false`, `require_approval?: boolean=true`, `viewport?: {width,height} or string`, `device?: string`, `storage_state?: object`, `session_name?: string` | `{session_id, generation:0, page:{url,title}, observation: Observation, telemetry: Telemetry}`. Opens and navigates in one call; no separate “open then somehow navigate”. |
| `browser_navigate` | `session_id`, `url`, `wait_until?: "domcontentloaded" / "networkidle" / "load"`, `timeout_ms?: int=15000`, `allow_domains?: string[]` | `{ok, generation, page, delta, telemetry}`. |
| `browser_snapshot` | `session_id`, `mode?: "interactive" / "text" / "full"` (default interactive), `query?: string`, `roles?: string[]`, `max_tokens?: int=0`, `since_generation?: int`, `include_screenshot?: boolean=false` | `{generation, page, observation:{refs:[Ref], text?, total, shown, omitted, tokens_estimate}, delta?, screenshot?: ImageContent}`. `Ref = {ref, role, name, value, disabled, checked, risk, frame?}`. |
| `browser_act` | `session_id`, `action: "click" / "type" / "press" / "select" / "check" / "uncheck" / "hover" / "scroll" / "upload" / "drag"`, `ref?: string`, `target?: string` (text/role fallback), `value?: string`, `files?: string[]`, `expect?: {url_contains?, text?, visible?, gone?}`, `approval_token?: string`, `timeout_ms?: int` | `{ok, generation, page, changed:{added,changed,removed}, telemetry, next: string[]}`. Mutating act invalidates refs; generation increments. |
| `browser_wait` | `session_id`, `for: "selector" / "text" / "url" / "network_idle" / "timeout"`, `value?: string`, `timeout_ms?: int=10000` | `{ok, generation, page, waited_ms, telemetry}`. |
| `browser_batch` | `session_id`, `actions: Act[]`, `stop_on_error?: bool=true`, `approval_token?: string` | `{ok, passed, count, generation, results:[{i, action, ok, detail, error?}], reobserve: bool, telemetry}`. Native JSON array, 25-act cap documented. |
| `browser_screenshot` | `session_id`, `full_page?: bool=false`, `selector?: string` | `ImageContent` + `{artifact: {uri, bytes, sha256}, page, generation}`. Never a text-only “captured”. |
| `browser_telemetry` | `session_id`, `drain?: bool=false` | `{page, console_errors:[], console_warnings:[], failed_requests:[], bad_responses:[], dialogs:[]}`. |
| `browser_flow` | `session_id?` **or** `url` + `allow_domains?`; `steps: Step[]` (max 100), `local?: bool`, `approve?: bool`/`approval_token`, `network?: object`, `storage_state?: object`, `clock?: object`, `throttle?: object`, `coverage?: bool`, `trace?/har?/video?: bool`, `stop_on_failure?: bool` | Structured `FlowReport` (the engine shape at `browser_agent.py:1427-1470`) plus text summary. If `session_id` is omitted, open+run+close in one call (replaces `browser_test_flow`); if present, run against the session (replaces `browser_session_run`). |
| `browser_close` | `session_id` | `{closed, steps, artifacts}`; implemented through a `_shared` that supports DELETE. |
| `browser_handoff` | `session_id`, `reason: "captcha" / "2fa" / "payment" / "consent" / "other"`, `action: "pause" / "resume"`, `message?` | `{takeover: true, frame: ImageContent?, resume_token, instructions}`. Backed by engine takeover/screenshot routes; use MCP elicitation where the client supports it. |
| `browser_task` | `url`, `goal`, `inputs?: object`, `local?: bool=false`, `approval_token?` | Plan+run report. Keep as the one high-level meta-tool, but make it call `browser_flow` with an LLM-refined plan and a real plan cache. |

### 8.2 Authoring/admin tools (not core browsing)

- `browser_plan(url, goal, kind?: enum, use_llm?: bool=false)` — returns `Step[]`.
- `browser_import_playwright(code)` / `browser_export_playwright(steps, name?, base_url?)`.
- `browser_flow_matrix(url, steps, matrix?: Variant[], local?, approve?)`.
- `browser_list_sessions()` and `browser_session_info(session_id)` (admin).
- `browser_receipts(session_id)` as a **resource**, not a tool; expose the full chain and
  Merkle root plus a signed evidence artifact.
- `browser_artifacts` as a **resource** (`artifact://session/...`) so traces/HAR/video
  are retrievable by the client instead of printed as server-local paths.

### 8.3 Result envelope

```json
{
  "ok": true,
  "session_id": "bs-...",
  "generation": 7,
  "page": {"url": "https://app.example.com/", "title": "Sign in"},
  "observation": {
    "refs": [
      {"ref": "@e1", "role": "textbox", "name": "Email", "value": "", "disabled": false, "checked": null, "risk": null},
      {"ref": "@e2", "role": "button", "name": "Sign in", "value": "", "disabled": false, "checked": null, "risk": null}
    ],
    "text": "…",
    "total": 42,
    "shown": 42,
    "omitted": 0,
    "tokens_estimate": 812
  },
  "delta": {"added": [], "changed": [], "removed": []},
  "telemetry": {
    "console_errors": [],
    "failed_requests": [],
    "bad_responses": [],
    "dialogs": []
  },
  "artifacts": {"screenshot": "artifact://bs-.../screen-7.png"},
  "next": ["browser_act", "browser_snapshot"]
}
```

MCP result should be:

1. one short `TextContent` summary for humans/legacy clients;
2. one `structuredContent` block matching the envelope (MCP 2025-06+ / 2025-11+);
3. optional `ImageContent` for screenshots;
4. `isError: true` plus `{error:{code, message, retryable, hint}}` on failure — never a
   normal text result that says “failed”.

### 8.4 Schema rules

- Arrays are arrays (`allow_domains`, `roles`, `files`, `steps`, `actions`), not comma
  strings. Objects are objects (`network`, `storage_state`, `clock`, `throttle`).
- Enums for `action`, `mode`, `wait_until`, `kind`, `status`, `reason`.
- `required` only for what the tool cannot infer: `url` for open, `session_id` for
  session tools, `ref`/`target` for act depending on action.
- Defaults should be safe and useful: `allow_domains` derived from `url`; `local=false`;
  `require_approval=true`; `stop_on_failure=false` for tests but `true` for a batch
  that mutates.
- Add `title`, `description`, `examples`, and MCP annotations (`readOnlyHint` for
  snapshot/telemetry/receipts, `destructiveHint` for act/flow).
- Every error has a stable code (`unknown_ref`, `blocked_domain`, `approval_required`,
  `timeout`, `session_limit`, `invalid_step`) and a `hint` naming the next call
  (e.g. “call browser_snapshot; refs are stale after generation 7”).

### 8.5 Mapping from today's surface

| Today | Replace with |
|---|---|
| `browser_navigate`, `navigate_browser`, `scrape_page` (navigation use) | `browser_open` / `browser_navigate` |
| `browser_click`, `click_element`, `browser_session_act` (single click) | `browser_act(action="click")` |
| `browser_fill`, `type_text` | `browser_act(action="type")` |
| `browser_extract`, `scrape_page` (read use), `browser_session_snapshot` | `browser_snapshot` |
| `take_screenshot` | `browser_screenshot` (image content) |
| `browser_session_run`, `browser_test_flow` | `browser_flow` (optional `session_id`) |
| `browser_session_act_batch` | `browser_batch` |
| `browser_session_telemetry` | `browser_telemetry` |
| `browser_session_close` | `browser_close` (fix DELETE) |
| `browser_token_savings`, `browser_session_receipts` | resource/admin, not core tools |
| `browser_test_plan`/`export`/`import`/`matrix` | keep as authoring tools |
| `browser_task` | keep as meta-tool, backed by `browser_flow` + plan cache |
| Native `browser_navigate`/`click`/`extract`/`fill` | delete; make the native agent call the same session service in-process |

### 8.6 What to fix first (implementation order)

1. **Agent loop:** make it a real observe→decide→act loop. After each tool, append a
   compact observation (snapshot + telemetry) to the model context; let the model choose
   the next tool with native tool-use; remove pre-written `final_answer` text. If a full
   rewrite is too large, at minimum: execute replanned plans (fix P0-2), feed each
   `PlanStep.result` into the next planner/replan call, and never accept a
   `final_answer` whose text predates observations.
2. **Tool surface:** delete/deprecate the five one-shot `browser_actions` tools, expose
   `browser_open`/`navigate`/`snapshot`/`act`/`wait`/`screenshot`, and make
   `browser_session_close` work.
3. **Safety:** remote MCP defaults to curated (or remove `execute_tool` entirely);
   enforce URL allowlists in the native path; per-session ownership; approval via
   elicitation/handoff, not a model-settable bool.
4. **Observations:** return structured content + images; include `generation`; make
   truncation explicit; add pagination/query to full snapshots.
5. **State:** wire `HarnessConfig` tool/memory/LLM policy; record plan outcomes
   correctly; add site/flow memory and `storage_state` on open.
6. **Tests:** add live MCP browser e2e, replan execution, stale-ref generation,
   close/DELETE, screenshot content, structured errors, cancellation, and remote
   default-profile tests.

---

## 9. Comparison notes: Playwright MCP and Chrome DevTools MCP

| Concern | Playwright MCP convention | Jambu today |
|---|---|---|
| Namespace | one `browser_*` family | split `browser_*`, `browser_session_*`, `*_browser`, `scrape_page` |
| Navigation | `browser_navigate` on a persistent session | `navigate_browser` is a scrape; session has no navigate tool |
| Perception | `browser_snapshot` accessibility tree with refs | custom DOM catalog with refs, 25-element cap, no generation |
| Actions | `browser_click`/`browser_type` by ref, `browser_press_key`, `browser_wait_for` | ref actions but no press/wait primitives; selector one-shots as legacy |
| Screenshot | `browser_take_screenshot` returns image | `take_screenshot` returns text; no image content |
| Tabs | tab tools | none |
| Console/network | dedicated tools | `browser_session_telemetry` (good) |
| Evaluate | `browser_evaluate` | only in declarative flow, gated by `forbid_evaluate` (good safety) |
| Human approval | client-mediated | `approve` bool settable by the model (weak) |
| Differentiators | — | allowlist, PII scrubbing, receipts/Merkle, deterministic clock/throttle/coverage, assertions, matrix, source maps |

Chrome DevTools MCP returns structured snapshots/performance data and images; Jambu's
engine already produces a rich structured report but the MCP layer throws it away.
Adopting the Playwright naming/ref semantics while keeping Jambu's safety and flow
features would make the surface legible to agents trained on either tool.

---

## 10. Bottom line

The engine (`BrowserAgentSession`, `run_flow`, `compact_observation`, telemetry,
receipts) is the strongest part of this codebase and is close to a competitive
browser-agent backend. The exposure layer is the problem:

- The native agent cannot browse because it never observes; its “answer” is written
  before the browser runs.
- The MCP layer mixes that one-shot model with a good session model, so agents see
  contradictory tools and will pick the convenient broken ones (`navigate_browser`,
  `click_element`, `take_screenshot`).
- Several advertised capabilities are false (screenshot image, session close,
  `session_id` on one-shot actions), and the remote default is unsafe.
- The result format is text-only, so even the good engine data is flattened and
  stripped of images, structured fields, and artifacts.

Fixing P0-1/P0-2 (observe + replan), P0-3 (images), P0-4 (profile), P0-5 (isolated
safe browser), then the P1 interop items would move this from “a browser engine with an
MCP wrapper” to “browsing tools an external agent can actually use.”
