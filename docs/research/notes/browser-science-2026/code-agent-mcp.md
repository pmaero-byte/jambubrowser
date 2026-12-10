# Agent + MCP surfaces: post-P0 audit

Read-only code audit, 2026-11-14, branch `agent-browser-p0`.
Scope: `backend/agent/`, `backend/mcp_server.py`, `backend/mcp_http.py`,
`backend/mcp_tools/`, `backend/core/observations.py`, `quarantine.py`,
`schemas.py`, and the engine paths those surfaces call
(`backend/modules/browser_agent.py`, `browser_agent_service.py`,
`browser_flow.py`, `backend/routes/browser_sessions.py`).
No code changes were made.

Tests were inspected, not executed: the checkout's `.venv` is empty and the
system Python lacks `httpx`/`fastapi`/`mcp`, so the suite could not be booted
in this environment. Claims below are source-level; test names are cited as
coverage evidence, not as passing results.

**Short verdict.** The recent P0 tranche is real: replanning now executes,
the native agent has a `browser_task` that drives the hardened session, final
synthesis is observation-fed, `DELETE` works, and stale refs are rejected by
live identity. But the main loop is still a plan-once executor with a nested
browser sub-agent — not an observation-fed ReAct loop. The MCP surface is
still a 2025-era, text-only, 52-tool server: no object-structured output, no
image content, no elicitation/approvals, no tasks, no resources, no OAuth.
Two fresh, high-impact defects stand out: `browser_session_snapshot(gaps=true)`
is unusable on a page with text, and the `browser_task` name means two
different tools on the two surfaces.

---

## What changed since the previous audit (not re-reported)

These are fixed and were verified in source, so they are excluded from the
gap list below:

| Previously reported | Current evidence |
|---|---|
| Replanning was dead code; replacement steps never ran | Mutable queue + `index` in `loop.py:351-357`, replan adoption `loop.py:402-410`; pinned by `tests/test_agent_browser_p0.py:302-344`. |
| Plan-time `final_answer` could not contain browsing evidence | `_OBSERVATION_TOOLS` `loop.py:71-75`; synthesis runs when evidence exists `loop.py:417-426`; pinned by `tests/test_agent_browser_p0.py:437-482`. |
| Native agent had no browser session / refs / approvals | `browser_task` `builtin_tools.py:431-578`; registered at `builtin_tools.py:784-817`. |
| MCP `browser_session_close` always failed | `_shared.call_engine` now dispatches `DELETE` `_shared.py:52-55`; pinned by `tests/test_agent_browser_p0.py:268-295`. |
| Refs could silently rebind to another element | Live identity check `browser_agent.py:817-839`; pinned by `tests/test_agent_browser_p0.py:226-249`. |
| Security-gap report was missing | `backend/modules/security_gaps.py`; attached at `routes/browser_sessions.py:398-400` and in `browser_task` `builtin_tools.py:397-407,517,535,547`. |
| Egress was process-global with no per-session mode | `network_mode` on open/run/matrix/native `browser_task`; `backend/core/egress.py`; `browser_agent_service.py:95-127`. |
| MCP snapshot had no compact projection | `compact`/`delta`/`query`/`roles`/`max_tokens` `browser_sessions.py:110-146`; `tests/test_mcp_server.py:356-370`. |

Two caveats on the “fixed” items are covered later: `gaps=true` is broken in
the MCP wrapper, and the replan/synthesis paths still lose earlier
observations when a plan is replaced.

---

## 1. Agent loop

### 1.1 It is still plan-once with a browser sub-agent, not observation-fed ReAct

`decompose_goal` is called once per run (`loop.py:325-339`), producing a list
of `PlanStep(tool, args)` from a single completion (`plan.py:121-169`). The
executor is deterministic Python: it calls the named tool and verifies the
result; the planner never sees a page, a tool result, or a conversation
history. `_describe_tools` gives the planner only `name(params): description`
— no types, required/default markers, or per-argument descriptions
(`plan.py:105-118`). The prompt tells the planner to pre-compute browser
arguments before any page exists (`plan.py:95-101`).

The native tool-use API is not used. `ToolRegistry.to_openai_tools()` and
`to_anthropic_tools()` exist (`tools.py:181-204`) but nothing in
`backend/agent/` calls them; the loop sends the plan as JSON, not native
tool calls. The module docstring’s “ReAct/Plan-Execute” claim
(`loop.py:1-17`) is only half true: there is planning, execution and
verification, but no per-step model choice from a live observation.

The only observation-fed loop is **inside** `browser_task`
(`builtin_tools.py:482-528`): snapshot → one LLM action → dispatch → repeat,
bounded to 12 actions. That sub-agent’s observations never reach the outer
planner or verifier; the outer loop sees only the final dict
(`builtin_tools.py:510-556`). So the architecture is:

```
planner (blind, once)
  └─ deterministic step executor
       └─ browser_task: tiny observe→act sub-agent (raw page text, 2 verbs)
  └─ verifier (sees one result, may trigger a blind replan)
  └─ synthesis (sees the current plan's stored results)
```

That is a plan-and-execute hybrid with a browser sub-agent, not ReAct. It is
also not the “planner emits subgoals; executor grounds them” shape the
repo’s own readiness note recommends
(`docs/research/agent-browser-readiness-2026.md:385-401`).

### 1.2 Failure paths: recovery exists, but browser failures are mostly soft

The outer loop has three deterministic exits from a step
(`loop.py:452-478`):

| Failure | Outer-loop behavior | Evidence |
|---|---|---|
| Tool raised | record `tool_failed`, mark step failed, replan | `loop.py:496-509` |
| Tool returned `success=False` | record `tool_failed`, mark failed, replan | `loop.py:511-524` |
| Tool succeeded but verifier says “not advanced” | replan if confidence ≥ threshold and auto-replan is on | `loop.py:537-561` |
| Replan repeated | cap at 3, emit a warning and stop | `loop.py:402-410` |

This is a genuine improvement over the dead-replan version. But most native
browser tools never raise and never set `success=False` for an operational
failure: they return `{"error": ...}` as a *successful* Python return value
(`browser_navigate` `builtin_tools.py:266-285`, `browser_click`
`:288-311`, `browser_extract` `:314-342`, `browser_fill` `:345-361`). Even
`browser_task` returns `{"status": "error"}` / `"blocked"` /
`"max_steps"` as a normal dict (`builtin_tools.py:537-572`). `Tool.__call__`
therefore wraps it as `ToolResult(success=True)` (`tools.py:77-91`), and the
deterministic failure branch never fires. The verifier only has a heuristic
for `result.get("success") == False` (`verifier.py:71-78`), so the decision
falls through to the LLM judge. A failed navigation can be recorded as
“advanced” unless the judge notices.

`browser_task` is especially lossy:

- **Stale ref / unknown ref**: `session.act()` raises
  `SessionRefused("stale_ref" | "unknown_ref")` (`browser_agent.py:808-839`);
  `browser_task` catches every `SessionRefused` in one outer handler and
  returns `status="blocked"` with the reason, then closes the session
  (`builtin_tools.py:537-556,573-578`). There is no re-snapshot and one-step
  retry, even though a fresh snapshot is exactly the documented remedy
  (`browser_agent.py:811,828,838`).
- **Approval**: the same handler maps `approval_required` to
  `status="needs_approval"` and returns the target name
  (`builtin_tools.py:540-547`), but the `finally` block closes the session
  (`builtin_tools.py:573-578`). There is no `session_id`, resume handle, or
  approve parameter, so the only recovery is to rerun the whole task — and
  the same risky element will block again.
- **Partial success**: at `max_steps` the result carries `history` and
  `steps` but an empty `answer` (`builtin_tools.py:529-536`). The outer
  synthesis cannot use the history: `prose_from` keeps only prose keys or
  scalar values (`observations.py:61-104`), and `history` is a list,
  `security` is a dict. The synthesized answer sees `url`, `status`,
  `steps` and an empty answer, not what actually happened.
- **Invalid model reply**: the sub-agent appends “invalid reply” to
  `history` and continues (`builtin_tools.py:505-508`); it does not retry
  with a corrective message. A model that keeps emitting prose burns all
  steps and returns `max_steps`.
- **Click/type exception**: any Playwright error that is not a
  `SessionRefused` hits the generic `except Exception` and returns
  `status="error"` (`builtin_tools.py:566-572`), again as a successful
  tool result.

The practical consequence: a browser step failure is **not** a typed,
retryable event in the outer loop. It is either a soft dict that the LLM
judge may or may not catch, or a terminal `blocked` that ends the sub-agent.

### 1.3 Budgets are still not real

Defaults are 10 steps / 30,000 tokens / 120 s (`loop.py:235-237`), and the
budget is checked before each step (`loop.py:363-373`). Steps and wall-clock
mostly bind, but a single call can overrun the wall-clock budget: the check
is only before a step, while `browser_test_flow` allows 300 s
(`browser_testing.py:174`) and `browser_test_matrix` 600 s (`:275`).
Tokens do not bind at all:

- `decompose_goal` discards `resp.usage` (`plan.py:151-156`).
- `verify_step` discards `resp.usage` (`verifier.py:90-97`).
- `replan` discards `resp.usage` (`plan.py:252-257`).
- The per-step attribution constructs `Usage(prompt_tokens=..., completion_tokens=...)`
  without `total_tokens` or `cost_usd` (`loop.py:531-534`).
- The synthesis attribution does the same (`loop.py:423-426`).
- `budget_exhausted` checks `total_usage.total_tokens` (`loop.py:133-134`),
  which therefore stays 0 for the whole run.

So `max_tokens` cannot fire from planner, verifier, replanner, tool or
synthesis usage, and `run_completed` always reports `total_cost_usd=0`
(`loop.py:450`; `events.py:90-94`). A `browser_task` also makes up to 12
inner `llm.chat` calls (`builtin_tools.py:482-504`) that are never counted
at all.

There is a second accounting bug: `self._last_synth_usage` is instance state
on the process-wide singleton (`loop.py:722`; singleton at `:755-772`). If a
later run synthesizes without resetting it, the previous run’s synthesis
usage can be added to the next run (`loop.py:423-426`). It also loses
`total_tokens` and `cost_usd`, so even a correct synthesis call does not
move the budget.

`max_steps` has its own honesty problem: only reasoning steps and successful
tool steps set `outcome.counted` (`loop.py:482-492,526-534`); failed steps
do not. A run can fail repeatedly without consuming the step budget, bounded
only by `max_replans=3` (`loop.py:355,403-406`). The plan parser also caps
at 10 steps (`plan.py:193`), while the browser harness preset asks for 15
(`harness_defaults.py:153-154`).

### 1.4 Cross-session memory and workflow reuse are shallow

There are two advisory sources:

- **Procedural memory**: per-user hints are fetched in `enrich_context`
  (`loop.py:94-102`) and inserted into the planner’s context. Only the
  planner sees them; the verifier/executor do not.
- **Plan library**: a global JSON file of successful plans
  (`plan_library.py:35,56-113`). `enrich_context` calls
  `advise_planner(query)` with no user or tenant (`loop.py:103-108`), and
  `_cache_plan_template` writes every completed run as `success=True`
  (`loop.py:604-616`). `record_outcome` exists (`plan_library.py:115-129`)
  but has no caller in `backend/agent/`; the test suite is the only caller
  (`tests/test_plan_library.py:44-51`). Every entry therefore tends toward a
  100% success rate, and a failure never lowers it. The library is also
  global, so one user’s goal/plan template can be advised to another user’s
  planner.

There is **no workflow macro layer**: no parameterized flow keyed by origin
and goal, no deterministic replay with model fallback, and no reuse of a
browser session between agent runs. `browser_task` always opens and closes
its own session (`builtin_tools.py:473-479,573-578`). The flow language
already supports export/import (`browser_testing.py:295-354`) and the engine
has a session recorder/replayer for flows
(`backend/modules/session_recorder.py:1-13,146-175`), but neither is wired
into the agent.

The harness configuration does not fix this. `MemoryPolicy` is stored at
`loop.py:256` and never read anywhere in the loop; `use_session_memory` is
declared at `harness.py:47` and advertised by the browser preset at
`harness_defaults.py:147-152`, but no session memory is implemented.
`tool_registry_names` is likewise not enforced by the loop. The browser
preset still lists the old `browser_navigate/click/extract/fill` primitives,
not `browser_task` (`harness_defaults.py:143-146`).

**Answer to Q1:** no, it is not a true observation-fed ReAct loop. It is
plan-once plus a bounded browser sub-agent, with real failure-triggered
replanning and observation-based final synthesis. A browser step failure is
usually a soft dict; stale refs and approvals terminate the sub-agent;
partial success is discarded by synthesis; planner/executor/verifier tokens
are not budgeted; cross-session reuse is a global, unfed plan cache and
per-user procedural hints, not workflow memory.

---

## 2. Tool surface

### 2.1 Counts

| Surface | Total | Browser-related | Notes |
|---|---:|---:|---|
| Native agent (`backend/agent/builtin_tools.py`) | 18 | 8 | `browser_navigate`, `browser_click`, `browser_extract`, `browser_fill`, `browser_task`, `browser_test_flow`, `browser_test_plan`, `browser_import_playwright`; expected set pinned in `tests/test_builtin_tool_registry.py:45-63`. |
| MCP (`backend/mcp_tools/`) | 52 | 22 | 5 one-shot actions + 2 vision + 8 sessions + 7 testing; registration in `backend/mcp_tools/__init__.py:14-28` and per-module `register()`. |

The MCP browser share is 42% of the entire server. The native surface is
smaller but has the same verbs under different names.

### 2.2 Duplication, overlap and naming conflicts

There are 30 browser-ish names across the two surfaces and 26 unique names.
Four exact names mean different things:

| Name | Native meaning | MCP meaning | Conflict |
|---|---|---|---|
| `browser_task` | Observe→act browse of a live page, returns `status/answer/history/security` (`builtin_tools.py:431-578`) | Plan a **test flow**, substitute placeholders, run it, return a pass/fail report (`browser_testing.py:357-409`) | Same name, different input, output and risk. A model seeing both cannot choose reliably. |
| `browser_test_flow` | `steps` required; `local=True`; `network_mode` default offline (`builtin_tools.py:595-633`) | `steps` default `"[]"`; `local=False`; extra `allow_domains`, `storage_state`, `clock`, `throttle`, `coverage` (`browser_testing.py:95-105`) | Same name, different defaults and schema. |
| `browser_test_plan` | Returns a dict (`builtin_tools.py:636-651`) | Returns text (`browser_testing.py:216-243`) | Same authoring helper, different result shape. |
| `browser_import_playwright` | Returns a dict (`builtin_tools.py:654-666`) | Returns text (`browser_testing.py:320-354`) | Same translator, different result shape. |

Near-duplicates with no shared observation type:

- **Navigation**: `browser_navigate` (native), `navigate_browser` (MCP,
  actually a `/scrape` call), `scrape_page` (MCP), `browser_session_open` +
  `browser_session_run`, `browser_test_flow`.
- **Click/type**: `browser_click`/`browser_fill` (native),
  `click_element`/`type_text` (MCP), `browser_session_act`,
  `browser_session_act_batch`, `browser_session_run`.
- **Read page**: `browser_extract` (text), `scrape_page` (text),
  `browser_session_snapshot` (refs), `visual_grounding` (selectors),
  research tools (synthesized prose). No shared observation model.
- **Screenshot**: `take_screenshot` (MCP, broken — see §4.4),
  `browser_test_flow` screenshot steps, the engine’s
  `GET /browser/sessions/{id}/screenshot` (`routes/browser_sessions.py:656-665`),
  and native `_compact_flow`, which strips the payload
  (`builtin_tools.py:581-592`).

Report rendering is duplicated too: the engine has
`render_flow_report` (`browser_flow.py:231-303`), the MCP has a second
implementation (`browser_testing.py:16-92`). The MCP version ignores the
engine’s `status` taxonomy (`BLOCK`/`INCONCLUSIVE`) and labels every
non-passing step `FAIL` (`browser_testing.py:20-21,49-56`). It also drops
`dialogs`, `savings`, `receipts`, `network_policy`, `diagnostics` and
`worker_errors`.

### 2.3 Footguns

1. **One-shot MCP actions cannot complete a stateful task.**
   `scrape_page`, `click_element`, `type_text`, `take_screenshot` and
   `navigate_browser` accept `session_id` but never send it
   (`browser_actions.py:14-107`). Each call hits `/scrape` or `/act` with a
   fresh context (`:23-26,43-47,63-67,82-86,101-104`). A login or form fill
   is impossible in three calls.
2. **`take_screenshot` does not return a screenshot.** The docstring says
   “Returns base64-encoded PNG” (`browser_actions.py:74`), but the body
   calls `/scrape` and returns only the character count of `context`
   (`:82-89`). There is no `ImageContent` anywhere.
3. **`browser_session_run` is unusable in the `developer` profile.**
   `DEVELOPER_TOOLS` keeps `browser_session_run` but not
   `browser_session_open` (`mcp_server.py:35-44`), so a fresh external
   client cannot obtain the session id the tool requires.
4. **A test with no steps “passes”.** MCP `browser_test_flow` defaults
   `steps="[]"` (`browser_testing.py:95`), the request becomes an empty list
   (`:165-166`), and `run_test` prepends the implicit navigate
   (`browser_agent_service.py:281-283`). The report is `PASS 1/1` with no
   assertions. The same tool’s `network`, `storage_state`, `clock` and
   `throttle` JSON are silently replaced with `None` on parse failure
   (`browser_testing.py:152-158`), so a test can run without the mocks it
   asked for.
5. **Inconsistent defaults make a plan non-portable.** Native
   `browser_test_flow` defaults `local=True` (`builtin_tools.py:598-599`);
   MCP defaults `local=False` (`browser_testing.py:95-96`). Native
   `browser_task` defaults `network_mode="offline"`
   (`builtin_tools.py:465-467`), while MCP flow tools leave it empty and
   inherit the process mode (`browser_testing.py:173`;
   `browser_agent_service.py:97-100`). MCP `browser_task` cannot set
   `network_mode` at all (`browser_testing.py:357-358,404-406`) and calls
   `/plan` without `use_llm`, so its “plan” is template-only
   (`browser_testing.py:379-381`; `routes/browser_sessions.py:252-257`).
   The planner prompt tells the model to use `browser_task` for a live page
   but never mentions `network_mode` (`plan.py:100`); with the offline
   default, a public URL fails at egress, and the error names the mode but
   not the fix (`core/egress.py:58-71`).
6. **`browser_task` can only click, type or finish.** The prompt defines
   only `click`, `type` and `done` (`builtin_tools.py:368-371`); the catalog
   is capped at 60 elements and the text at 1,500 chars
   (`:484-498`). The failure line even says “refine the goal or scroll”
   (`:491`), but there is no scroll action. No press/Enter, select, check,
   hover, wait, back or tab. Many forms and menus are unreachable.
7. **`browser_task` disables the approval gate.** It opens the session with
   `require_approval=False` (`builtin_tools.py:473-479`) and calls
   `session.act("click"/"type", ...)` without an `approve` argument
   (`:521-526`). Only name-pattern “risky” elements
   (`buy`/`delete`/`send`/…, `browser_agent.py:154-159,840-847`) stop; typing
   into a password/email field is auto-approved by the tool.
8. **The `browser_task` sub-agent is the prompt-injection surface.** It
   puts raw page text in the same user message as the goal, fenced with a
   soft `<untrusted_page>` marker (`builtin_tools.py:387-390`), then lets
   the model choose click/type actions. The quarantine boundary that
   protects synthesis (`loop.py:676-679`) is not used here. The model can be
   told by a page to click a same-origin link or type data; the only
   deterministic rails are the starting-host allowlist and the name-pattern
   risk gate (`browser_agent.py:840-852`).
9. **Remote `full` still exposes `execute_tool`.** `active_profile()`
   defaults to `full` (`mcp_http.py:60-68`), `apply_tool_profile` defaults to
   full (`mcp_server.py:82`), and `execute_tool` loads
   `tools/<name>.py` without validating `name` against traversal
   (`routes/tools.py:70-88`; `mcp_tools/skills.py:34-54`). This is outside
   the browser verbs but is in the same remote surface.
10. **`browser_task` and `browser_test_flow` results are not auditable as
    browser evidence.** `browser_task` never returns the session id, receipt
    count or Merkle root; it closes the session in `finally`
    (`builtin_tools.py:510-556,573-578`). The MCP flow renderer drops the
    `receipts` block that `run_test` attaches
    (`browser_agent_service.py:291-299`; `browser_testing.py:16-92`).

### 2.4 Schema honesty

**Native.** The registry’s JSON Schema inference is decent for scalars,
arrays and `Annotated` descriptions (`tools.py:227-287`), and the explicit
schemas for `browser_task`/`browser_test_flow` are readable
(`builtin_tools.py:791-814,838-901`). But:

- Every `ToolSpec.returns` stays the default `{"type": "object"}`
  (`tools.py:38-39`); no registration passes `returns=`, so no tool declares
  its actual output shape.
- `browser_test_flow.steps` is typed `string` even though it is semantically
  an array of objects (`builtin_tools.py:845-858`). The model must
  double-encode JSON.
- Optional `list[str]` fields are arrays, which is good (`web_search.engines`,
  `goal_set.criteria`), but the browser tools mostly avoid them.
- `browser_task.max_steps` has no `minimum`/`maximum`; the description says
  1–12 and the handler clamps (`builtin_tools.py:434-436,460-464`).

**MCP.** FastMCP derives the schema from the Python signature, and the
browser tools deliberately use strings for structured data:

- `browser_session_open(allow_domains: str)` — comma-separated string, not
  an array (`browser_sessions.py:14-15`).
- `browser_session_snapshot(roles: str)` — comma-separated string, not an
  array (`browser_sessions.py:110-113`).
- `browser_session_act(action: str)` — no enum, though the engine only
  accepts `_ACT_ACTIONS` (`browser_agent.py:92`) and the docstring lists only
  click/type/upload (`browser_sessions.py:186-190`).
- `browser_session_act_batch(actions: str)` — JSON array as a string; the
  25-act cap is only in the engine model (`routes/browser_sessions.py:153-159`),
  not in the tool docstring (`browser_sessions.py:211-224`).
- `browser_test_flow(steps: str, network: str, storage_state: str,
  clock: str, throttle: str)`, `browser_test_matrix(matrix: str)`,
  `browser_task(inputs: str)` — all objects/arrays as strings
  (`browser_testing.py:95-105,246-248,357-358`).
- Invalid object JSON is silently `None` for the auxiliary fields
  (`browser_testing.py:152-158`).
- `browser_session_act` requires `ref` and takes `files` as a comma-separated
  string, not an array (`browser_sessions.py:176-199`).

The result is a schema that is *technically* honest about `str` but
*semantically* dishonest: the model is told “string” where the domain is an
array of step objects. That is a direct cause of malformed calls and
double-encoded JSON.

**Answer to Q2:** 18 native tools (8 browser) and 52 MCP tools (22 browser),
30 browser-ish names / 26 unique, four exact-name collisions, heavy
duplication, several sharp footguns, and schemas that hide arrays/objects
behind JSON strings. The worst footguns are the one-shot MCP actions,
`take_screenshot`, the broken `developer` profile, `steps=[]` passing, the
two-verb `browser_task`, and ambient `execute_tool`.

---

## 3. MCP

### 3.1 Protocol revision, transport and auth

- **Protocol revision:** the server is built on `mcp>=1.0,<2.0`
  (`requirements.txt:63-64`) and `mcp.server.fastmcp.FastMCP`
  (`mcp_server.py:20`). The checked-in tests and docs initialize with
  `protocolVersion: "2025-06-18"` (`tests/test_mcp_remote.py:102-117`;
  `docs/LOCAL_AGENTS.md:38`). No 2026-07-28 methods appear anywhere: no
  `server/discover`, no per-request `_meta` protocol/capabilities, no
  `subscriptions/listen`, no Multi Round-Trip Requests, no cacheable
  list-result metadata. The repo’s own research note identifies 2026-07-28
  as current and lists the missing primitives
  (`docs/research/agent-browser-readiness-2026.md:101-111`).
- **Transport:** stdio (`mcp_server.py:85-86`) and Streamable HTTP
  (`mcp_http.py:152-166,278-289`). SSE is correctly not used. HTTP is
  configured stateless (`mcp_http.py:156-160`), which is directionally
  aligned with the 2026 stateless model, but the implementation is still the
  1.x initialize-handshake FastMCP.
- **Auth:** static `JAMBU_MCP_TOKEN` or any active engine API key, via
  `Authorization: Bearer` or `X-API-Key` (`mcp_http.py:75-117`). 401 includes
  a `WWW-Authenticate` challenge (`:106-117`). There is no OAuth 2.1, no
  RFC 8707 resource indicator, no scopes, and no principal binding:
  `check_token` returns a bool (`:79-92`), and the middleware records only
  `Source.MCP` plus the client host (`:132-145`). Any valid key can use any
  `bs-…` session id; sessions are not owned by the caller
  (`browser_agent_service.py:44-52,226-231`). API-key validation does
  synchronous SQLite work inside the async middleware
  (`core/api_keys.py:79-123`).
- **Server card:** enumerates the actual tool names and count
  (`mcp_http.py:224-256`), but the human description says “28 MCP tools”
  (`:51-53`), the registry has 52 (`mcp_server.py:1`), the old test docstring
  says “42-tool” (`tests/test_mcp_server.py:55-56`), and the Makefile says
  “21 tools” (`Makefile:79`). The card’s `profiles.available` lists only
  `full`/`curated` (`mcp_http.py:250-254`), while `apply_tool_profile`
  supports `developer` (`mcp_server.py:47-79`) and `active_profile()` coerces
  anything not `full`/`curated` back to `full` (`mcp_http.py:60-68`). A
  developer-profile HTTP deployment would run 8 tools but advertise “full”.

### 3.2 Structured output, image content, elicitation, tasks, resources

All of these are absent:

- **Structured output:** every registered MCP tool is a plain `async def …
  -> str` (e.g. `browser_sessions.py:14`, `browser_testing.py:95`,
  `browser_actions.py:14`). There is no Pydantic/dict return, no
  object-shaped `outputSchema`, and no `structuredContent`. A client must
  parse prose for status, refs, URLs and errors.
- **Image content:** no `ImageContent`, no image block, no image resource.
  `take_screenshot` returns text (`browser_actions.py:73-89`), and
  `analyze_screenshot` only accepts an externally supplied base64 string
  (`vision.py:43-57`). The engine route that does return base64
  (`routes/browser_sessions.py:656-665`) is not exposed through MCP.
- **Elicitation / approvals:** no `Context` parameter, no `elicit`, no MRTR.
  The only approval is the caller-supplied `approve: bool`
  (`browser_sessions.py:176-199`; `browser_testing.py:95-105,357-370`).
- **Tasks:** no `Task` or task extension. The longest calls block for 300 s
  (`browser_testing.py:174,210`) or 600 s (`:275`) with no progress
  notifications, cancellation, or task handle.
- **Resources:** no `mcp.resource` / `mcp.prompt` anywhere. Receipts,
  artifacts and screenshots are returned as text paths or not at all, so a
  remote client cannot fetch them by URI. The receipt log is truncated to
  the last 10 steps even in the tool that exposes it
  (`browser_sessions.py:306-325`, esp. `:321`).
- **Tool annotations:** no `readOnlyHint`, `destructiveHint`, `idempotentHint`
  or `openWorldHint` on any registration. A client cannot tell
  `browser_session_snapshot` from `browser_test_flow` by metadata.

### 3.3 `browser_session_snapshot(gaps=true)` is broken

This is a fresh, reproducible defect in the newly added `gaps` parameter.

The MCP wrapper sets `params` whenever `compact`, `delta` **or** `gaps` is
true, then always renders with `_render_compact`:

```python
# backend/mcp_tools/browser_sessions.py:136-146
if compact or delta or gaps:
    params = {"compact": compact, "delta": delta}
    ...
    if gaps:
        params["gaps"] = "true"
...
# :153-154
if params:
    return _render_compact(result)
```

But the engine returns the full snapshot — with `text` as a **string** — when
`compact=false` and `delta=false`:

```python
# backend/modules/browser_agent.py:757-758
if not compact and not delta:
    return state
# state["text"] is a str, built at :727, :729-735
```

`_render_compact` assumes the compact projection, where `text` is a dict with
a `matches` list:

```python
# backend/mcp_tools/browser_sessions.py:82-85
if view.get("text"):
    matches = view["text"].get("matches") or []
    lines.append("\nPage text matches:")
```

On a page with any body text, `view["text"]` is a string and `.get("matches")`
raises `AttributeError`. On a page with empty text, the function does not
crash but renders “0 of 0 elements” and no element catalog, because the full
state has `elements`/`count`, not `columns`/`rows`. Either way,
`gaps=true` is not usable for acting:

- The security block itself is fine (`routes/browser_sessions.py:398-400`;
  `security_gaps.py:467-521`).
- The catalog is lost, so the caller cannot act on a ref after reading the
  gap report.

There is no test for `gaps` at all. `test_snapshot_tool_exposes_compact_arguments`
checks only `compact`, `delta`, `query`, `roles` and `max_tokens`
(`tests/test_mcp_server.py:356-370`), and
`test_render_compact_surfaces_omissions` only feeds compact/delta shapes
(`:373-412`).

**Fix (0.5 day):** in `browser_session_snapshot`, when `gaps` is requested
without `compact`/`delta`, request `compact=true` as well (cheapest, keeps the
catalog) or call `GET /browser/sessions/{id}/gaps` separately and render the
full state with a full-state renderer. Add a test with a full snapshot that
has both body text and more than 25 elements.

### 3.4 Approvals over MCP

**Technically possible, but not an approval control.** A client can:

1. Call `browser_session_act(..., approve=false)`.
2. Receive a text result `Action refused/failed: Engine HTTP 403:
   {'reason': 'approval_required', ...}` (`browser_sessions.py:200-208`;
   `_shared.py:60-76`).
3. Ask its user out-of-band.
4. Re-call with `approve=true`.

But:

- The same model that may have been injected can set `approve=true` itself;
  there is no server-side policy, no human binding, no one-time token, no
  expiry, no payload hash and no destination binding.
- `browser_test_flow(approve=true)` and `browser_task(approve=true)` apply
  blanket approval to every step (`browser_testing.py:95-105,167,405`).
- The refusal is a prose prefix, not a typed `isError` result; a client
  cannot reliably distinguish `approval_required` from `stale_ref` or a
  transport error without parsing the string.
- Native `browser_task` has no `approve` parameter and closes the session on
  `needs_approval` (`builtin_tools.py:537-556,573-578`), so its approval
  signal is a dead end.

**Fix (5–7 days):** introduce a server-side approval object keyed by
`(session, action, target identity hash, destination, expiry)`, return it
from an `approval_required` result, and verify a signed one-time token on
the retry. Expose `browser_approval_request` / `browser_approval_decide`
(or MRTR `input_required` once on 2026-07-28). Do not close the session on
`needs_approval`.

### 3.5 Tool count vs guidance

The repo’s research note states the current guidance: 5–8 tools per toolset,
20–25 sweet spot, 40 per server upper bound
(`docs/research/agent-browser-readiness-2026.md:101-104`). This server is 52
tools, 22 of them browser-facing. `curated` removes only `execute_tool`
(51 tools, `mcp_server.py:33,47-58`); `developer` is 8 but internally
inconsistent (`browser_session_run` without `browser_session_open`,
`mcp_server.py:35-44`). There is no `core` profile, no lazy tool registry and
no search-for-tools endpoint. A default remote client pays the full selection
cost and blast radius.

**Answer to Q3:** protocol 2025-06-18-era FastMCP over stdio + stateless
Streamable HTTP, bearer/API-key auth with no principal binding, text-only
results, no images/elicitation/tasks/resources/annotations. `gaps=true` is
broken. Approvals are only a self-asserted boolean, not a control. 52 tools
is over guidance and the "small" profile is unusable.

---

## 4. Result formats

### 4.1 Text vs structured

- **Native:** tools return Python dicts, but the registry wraps them as
  `ToolResult.data` (`tools.py:45-61`) and every `ToolSpec.returns` is the
  generic `{"type": "object"}` (`:38-39`). There is no declared output
  schema, and the loop passes the whole dict to the verifier and events
  (`loop.py:528-529`; `events.py:70-71`).
- **MCP:** every tool returns a prose string. The engine’s rich structured
  flow report — `ok/status/passed/failed/total/steps/evaluated/screenshots/
  console_errors/failed_requests/bad_responses/dialogs/final_url/title/
  duration_ms/coverage/diagnostics/worker_errors/receipts`
  (`browser_agent.py:1477-1538`; `browser_agent_service.py:291-301`) — is
  flattened by `_render_flow` (`browser_testing.py:16-92`). The model gets
  lines like `ok #1 click`; a program gets no JSON.

This is a deliberate token optimization, but it is not a 2026 MCP result:
there is no compact text *plus* `structuredContent`. The text renderer is
also not the engine’s renderer, so it loses status, dialogs, savings,
receipts and diagnostics (see §2.2).

### 4.2 Truncation

| Location | Cap | Disclosure |
|---|---|---|
| `browser_navigate` body | 8,000 chars | `truncated` bool (`builtin_tools.py:278-283`) |
| `browser_click` body | 5,000 chars | `truncated` bool (`:304-309`) |
| `browser_extract` full | 8,000 chars | `truncated` bool (`:336-341`) |
| `browser_extract` selector | 8,000 chars joined | **no** `truncated` (`:322-334`) |
| `scrape_page` | 10,000 chars | **no** marker (`browser_actions.py:29-30`) |
| `click_element` | 5,000 chars | no marker (`:50`) |
| `browser_session_snapshot` full | 25 elements + 600 text chars | “and N more”; no text truncation marker (`browser_sessions.py:155-162`) |
| `browser_session_snapshot` compact | 60 rows / 12 delta; `max_tokens` optional | `omitted`/`truncated` only computed inside `if max_tokens:` (`browser_debug.py:631-664`) |
| `browser_session_receipts` | last 10 steps | count + Merkle shown (`browser_sessions.py:319-325`) |
| `_render_flow` | all steps; 5 console/failed/bad | counts shown, no total-step cap beyond engine 100 (`browser_testing.py:48-91`; `browser_flow.py:332`) |
| `deep_research` | none | unbounded concatenation (`research.py:97-122`) |
| `_synthesize` | 1,500 chars per observation, or 6,000 through quarantine | `loop.py:676-684`; `observations.py:107-142` |
| `browser_task` prompt | 60 elements, 1,500 chars text | “and N more”; text is cut silently (`builtin_tools.py:484-498`) |

The compact projection is the best of these: it reports `shown/total`,
`omitted` and a `hint` (`browser_debug.py:607-664`). But because the omission
marker is inside the `max_tokens` branch, a 100-match page with
`compact=true` and no `max_tokens` returns 60 rows with `truncated:false`.
That is still a silent truncation.

### 4.3 Token estimates

- `estimate_tokens` is `len(json)/4` (`browser_flow.py:306-321`); snapshot
  `tokens_estimate` is the same formula over the projected view
  (`browser_debug.py:665-667`).
- MCP `_render_flow` displays the engine’s estimate for the **full** report,
  not for the text it actually returns (`browser_testing.py:20-33`).
- `browser_token_savings` compares against a formula that assumes 40
  elements and 600 chars, not the actual page (`browser_sessions.py:285-303`;
  `browser_flow.py` savings calculation).
- Native browser tools and `browser_task` report no token estimate at all.
- The agent’s `max_tokens` budget is not real (§1.3), so the displayed
  `total_tokens` is 0 even when the run spent thousands.

### 4.4 Screenshot handling

- **MCP `take_screenshot` is a false claim:** docstring says base64 PNG
  (`browser_actions.py:74`), body returns “Screenshot captured… Content
  length: N chars” (`:82-89`).
- **Flow screenshots are captured then dropped.** The engine’s screenshot
  step returns `screenshot_base64` (`browser_agent.py:1693-1697`) and the
  report records only `{i, action, bytes}` (`:1411-1413`). Native
  `_compact_flow` explicitly replaces `screenshot_base64` with the string
  `"captured"` and deletes the payload (`builtin_tools.py:581-592`); MCP
  `_render_flow` never mentions screenshots at all (`browser_testing.py:16-92`).
- The engine can serve a screenshot (`routes/browser_sessions.py:656-665`),
  but no MCP tool calls it and no resource URI exposes it.
- `analyze_screenshot` only accepts an external base64 string
  (`vision.py:43-57`), so there is no capture→analyze loop.
- **Recommendation:** a `browser_screenshot` tool returning `ImageContent`
  (viewport/full-page/element), plus an `artifact://` or `screenshot://`
  resource for remote clients. Keep a text fallback with dimensions/bytes.

### 4.5 Error taxonomy, stale refs and approval signaling

There is a good taxonomy in the engine:

- `classify_step_failure` / `FLOW_BLOCKED_REASONS` distinguish `blocked`
  from `failed` and `inconclusive` (`browser_flow.py:347-355`; report status
  `browser_agent.py:1478-1483`).
- `SessionRefused` carries typed reasons: `stale_ref`, `unknown_ref`,
  `approval_required`, `blocked_domain`, `egress_policy`, `session_limit`,
  `upload_path_denied` (`browser_agent.py:808-852`; `browser_agent_service.py:88-120`).

None of that survives cleanly:

- **MCP** `_render_flow` collapses every non-passed step to `FAIL`
  (`browser_testing.py:20-21,49-56`). `browser_session_act` returns
  “Action refused/failed: …” for both refusals and transport errors
  (`browser_sessions.py:203-204`). `_shared` turns a 403 detail dict into a
  Python-repr string (`_shared.py:60-76`). No `isError`, no code, no
  retryable flag.
- **Native** `browser_task` maps `needs_approval`/`blocked` into a dict, but
  the outer loop treats it as success (`builtin_tools.py:537-556`;
  `tools.py:77-91`). Its `status` is never inspected by `_execute_step`.
- **Stale refs:** the engine now re-checks live tag/name before dispatch
  (`browser_agent.py:817-839`), which fixes wrong-element dispatch. Remaining
  gaps: no snapshot `generation`/id in the response, so a client cannot tell
  whether its refs are stale until a call fails; `browser_task` treats
  `stale_ref` as terminal instead of re-snapshotting; MCP returns it as
  prose.
- **Approval signaling:** engine `approval_required` is clear; MCP gives a
  text prefix; native gives `status="needs_approval"` + `target` but then
  closes the session. No structured approval object, no resume.

---

## 5. Observability

- **No traces or spans.** There is no OpenTelemetry import or span model in
  `backend/` (grep). Agent events are SSE records only (`events.py:19-103`);
  they carry `run_id` and a timestamp but no parent/span, token or cost
  fields. Tool calls stream the full result (`events.py:70-71`), which can be
  an 8 KB page, but nothing accounts for its context cost.
- **No durable agent run store.** `Agent._run_history` is an in-memory list
  on a process-wide singleton (`loop.py:266,444,755-772`); `/v2/agent/history`
  reads the same list (`routes/v2.py:232-243`). A restart loses every run.
  `AgentRunResult` stores `plan` and `answer` (`loop.py:185-216`), but no
  per-step timestamps, artifacts, session id, or cost.
- **Cost attribution is absent.** As above, `total_tokens` and `cost_usd`
  stay 0 because the `Usage` objects are constructed without them
  (`loop.py:423-426,531-534`; `base.py:86-99`). Planner, verifier and inner
  `browser_task` calls are not counted at all.
- **Browser receipts exist but are not linked to a run.** The session keeps
  a hash-chained log (`browser_agent.py:512-538`) and Merkle root
  (`:2083-2094`), and
  `run_test` returns `{count, merkle_root}` (`browser_agent_service.py:291-299`).
  `browser_task` does not return either, and closes the session
  (`builtin_tools.py:510-556,573-578`); MCP `browser_session_receipts`
  exposes only the last 10 steps (`browser_sessions.py:306-325`). There is no
  `run_id ↔ session_id ↔ receipt root` join, so the “what did the agent do?”
  question cannot be answered from a run id.
- **Per-step artifacts are missing for the agent.** Browser flows can
  capture trace/HAR/video and return artifact paths
  (`browser_agent_service.py:271-301`), but agent steps have no artifacts,
  and remote MCP clients receive paths they cannot fetch. No resource URI.
- **Replay exists only for browser flow recordings.** `session_recorder.py`
  records and replays declarative steps (`:1-13,146-175`); there is no
  equivalent for an `AgentRunResult`, no event log persistence, and no way
  to replay from `run_id`. The SSE stream is the only timeline, and it is
  not stored.

---

## 6. Tests

### 6.1 What is covered

- Agent loop helpers and failure→replan events:
  `tests/test_agent_loop_steps.py:203-251`.
- Replan execution: `tests/test_agent_browser_p0.py:302-344`.
- Observation synthesis overriding a plan-time answer:
  `tests/test_agent_browser_p0.py:437-482` (with quarantine disabled at
  `:476`).
- Native `browser_task` happy path and approval refusal:
  `tests/test_agent_browser_p0.py:402-434` (fake session, fake LLM).
- Stale-ref identity and receipt redaction:
  `tests/test_agent_browser_p0.py:226-261`.
- MCP `DELETE`: `tests/test_agent_browser_p0.py:268-295`.
- MCP stdio smoke, schema presence, compact snapshot args and compact render:
  `tests/test_mcp_server.py:311-412`.
- Remote transport, auth, exact 52 count, profiles, protocol E2E:
  `tests/test_mcp_remote.py:46-321`.
- Quarantine schemas and `_synthesize` source inspection:
  `tests/test_quarantine_schemas.py:116-222`.
- Plan library unit tests: `tests/test_plan_library.py:22-115`.

### 6.2 What is not covered

- **No test for `browser_session_snapshot(gaps=true)`.** The args test omits
  `gaps` (`tests/test_mcp_server.py:356-370`), and the renderer test only
  feeds compact/delta shapes (`:373-412`). This is why the bug in §3.3
  survives.
- **No test for token/cost budgets.** `tests/test_agent_loop_steps.py:78-101`
  tests `budget_exhausted` directly, not the integration. Nothing asserts
  that planner/verifier/replan/synthesis usage reaches `total_usage`; a test
  that sets `max_tokens=1` would currently fail to stop.
- **No test for native `browser_task` at `max_steps`, on stale ref, on
  egress block, or with an invalid JSON reply.** Only “done” and
  “approval” are tested (`tests/test_agent_browser_p0.py:402-434`).
- **No test for MCP `browser_task` (the meta-tool) at all.** No plan+run,
  placeholder miss, or run failure test.
- **No test for MCP error semantics.** Nothing asserts `isError` or a
  structured error code; the current tools cannot satisfy such a test
  because they return strings.
- **No test for approvals/resume over MCP.** No test that a refusal can be
  followed by a human-approved retry, or that `approve=true` is bound to a
  human/payload.
- **No test for `browser_session_run` in the `developer` profile.** The
  profile test only checks names (`tests/test_mcp_remote.py:176-187`), not
  that the kept tools can be used together.
- **The canonical MCP tool set is stale and only a superset assertion.**
  `_expected_tool_names()` lists 42 names (`tests/test_mcp_server.py:55-94`);
  it omits `browser_session_act_batch`, `browser_session_telemetry`,
  `browser_token_savings`, the four `simulation_*` tools and the three
  `vpn_*` tools. The test asserts `actual >= expected` (`:332`), so those 10
  tools can disappear without failing it. The separate exact-52 test in
  `tests/test_mcp_remote.py:306` would catch a removal, but only if that file
  is run (CI does not run it).
- **No test for quarantine fidelity on browser reports.** The `prose_from`
  tests cover `scrape_url`-shaped data only (`tests/test_quarantine_schemas.py:88-110`);
  nothing checks that `browser_test_flow` console errors or
  `browser_task` security fields survive synthesis. They do not.
- **No test for plan-library outcomes.** `record_outcome` is tested in
  isolation (`tests/test_plan_library.py:44-51`), but no agent test asserts
  that a failed run lowers a template’s score; the loop never calls it.
- **No test for cancellation, concurrent runs, or teardown.** `run()` has no
  `try/finally` (`loop.py:357-450`), `_teardown_browser()` is after the loop
  (`:447`), and the browser/page are module globals
  (`builtin_tools.py:19-43`). A disconnect or two concurrent runs can leak or
  kill each other’s page.
- **CI does not run the new suites.** `.github/workflows/test.yml:52-66` runs
  `tests/test_agent_loop.py` and only two MCP tests; it does not run
  `test_agent_browser_p0.py`, `test_agent_loop_steps.py`, `test_quarantine*`,
  `test_security_gaps.py`, `test_egress.py`, `test_browser_agent.py`,
  `test_mcp_remote.py`, `test_plan_library.py` or `test_builtin_tool_registry.py`.
  `Makefile:48` repeats the same four core test files, and
  `Makefile:79` still says “21 tools”.

### 6.3 Fakes vs real models/browser

- Agent tests stub `decompose_goal`, `replan` and `verify_step`
  (`tests/test_agent_loop_steps.py:180-200`; `tests/test_agent_browser_p0.py:320-337`).
- `browser_task` tests use `_TaskSession`, `_TaskService` and `_FakeLLM`
  (`tests/test_agent_browser_p0.py:351-411`), so the real
  session/egress/Playwright path is not exercised.
- Browser-agent tests use `FakePage` and scripted catalogs
  (`tests/test_browser_agent.py:1-60`); the real Playwright path is described
  as “live verification”, not CI.
- MCP stdio tests boot the real server but a fake/absent engine; live E2E
  skips if the engine is down (`tests/test_mcp_server.py:229-258`).
- Real-model E2E is a wrapper around `tests/council.py` and is not part of
  CI (`tests/full_e2e_real_llm.py:1-31`).

**Answer to Q6:** good unit coverage of the fixed P0 mechanics, but the new
features that matter for 2026 — `gaps`, token budgets, approvals, MCP
structured errors, partial success, cancellation — are untested, and CI does
not run most of the suites that do exist. Most agent/browser tests use fakes;
the real model and real browser paths are outside CI.

---

## 7. Prioritized remaining gaps

Effort is engineer-days for one experienced engineer; split across two where
independent. “P0” means the surface is wrong or unsafe for the claim it
makes, not merely incomplete.

### P0 — fix before calling the agent/MCP surface 2026-ready

| # | Gap | Concrete fix | Files | Days |
|---|---|---|---|---:|
| **P0-1** | `browser_session_snapshot(gaps=true)` crashes or returns no catalog | When `gaps` is set without `compact`/`delta`, request `compact=true` too, or call `/browser/sessions/{id}/gaps` and render the full snapshot with a full-state renderer. Add a full-snapshot test with body text and >25 elements. | `mcp_tools/browser_sessions.py:110-173`; `routes/browser_sessions.py:361-413` | 0.5 |
| **P0-2** | Token/cost budgets are fictional (`total_tokens=0`; planner/verifier/replanner/inner browser calls uncounted) | Return `Usage` from `decompose_goal`/`verify_step`/`replan` (or pass a usage sink), set `total_tokens` and `cost_usd` on every `Usage`, count `browser_task`’s inner `llm.chat` calls, reset `_last_synth_usage` per run, enforce the token/cost budget before and after each step. Add a `max_tokens=1` integration test. | `agent/plan.py`, `agent/verifier.py`, `agent/loop.py:423-426,531-534`, `agent/builtin_tools.py:482-504` | 3 |
| **P0-3** | Browser failures are soft success; `browser_task` statuses never reach the failure path | Make native tools return `ToolResult(success=False)` (or a typed `error_code`) on `error`/`status != done`; have `_execute_step` inspect `status`/`reason`; add `isError` and coded errors to MCP. | `agent/builtin_tools.py:266-361,537-572`; `agent/loop.py:511-544`; `mcp_tools/*` | 3 |
| **P0-4** | Approvals are self-asserted and `browser_task` cannot resume | Server-side policy keyed by principal; signed one-time approval token bound to `(session, action, target hash, destination, expiry)`; leave the session open on `needs_approval`; return a resume handle; add approval/deny tools. | `browser_agent.py:840-852`; `mcp_tools/browser_sessions.py:176-208`; `agent/builtin_tools.py:537-578` | 6 |
| **P0-5** | Native `browser_task` is a two-verb, injection-exposed sub-agent with approval off | Use the full act vocabulary via `act_batch`/flow; add scroll/press/select/check/wait/back; feed delta + telemetry; put page text in a separate JSON-encoded user message and treat it as data; require approval for input actions; keep the session open for resume. | `agent/builtin_tools.py:364-394,431-578`; `modules/browser_agent.py:92,774-852` | 6 |
| **P0-6** | Remote default `full` includes `execute_tool` with an unconfined path join | Remove `execute_tool` from the remote/default surface (keep it only in a local/admin profile); validate `name` as an identifier/safe path; default remote to `curated` (and fix the card); add a traversal test. | `mcp_http.py:60-68`; `mcp_server.py:33-44,82`; `routes/tools.py:70-88`; `mcp_tools/skills.py:34-54` | 1 |

### P1 — make it a real 2026 runtime

| # | Gap | Concrete fix | Files | Days |
|---|---|---|---|---:|
| **P1-1** | MCP is 2025-era text-only; no `outputSchema`/`structuredContent`, `ImageContent`, MRTR/elicitation, tasks, resources or OAuth | Upgrade to an SDK/protocol that supports 2026-07-28 (or implement it over the low-level API): stateless `_meta`, `server/discover`, structured output, image content, MRTR `input_required` approvals, tasks, resources, OAuth 2.1 + RFC 8707/9728. Keep a compact text fallback. | `mcp_server.py`, `mcp_http.py`, `mcp_tools/*`, `requirements.txt:63-64` | 15 |
| **P1-2** | 52 tools, four exact-name collisions, one-shot MCP actions bypass the session | One `core` toolset (~12): open/navigate/snapshot/act/batch/wait/screenshot/tabs/telemetry/flow/approval/close; move authoring/admin to profiles; delete one-shot `browser_actions`; rename the MCP test meta-tool (e.g. `browser_test_autorun`) and alias native `browser_task` if needed. Default `core`. | `mcp_server.py:33-79`; `mcp_tools/browser_actions.py`; `browser_testing.py:357-409`; `builtin_tools.py:431-578` | 9 |
| **P1-3** | No run→session→receipt→artifact correlation; cost 0; no replay | Persist an `AgentTask/Run` record with steps, `session_id`, `receipt_merkle_root`, token/cost, artifacts; return the session id from `browser_task`; expose `receipt://`/`artifact://`/`session://` resources; add OTel spans joined on `run_id`/`session_id`; replay from the persisted run. | `agent/loop.py:185-216,444`; `agent/builtin_tools.py:510-578`; `browser_agent_service.py:291-301`; new `core/runs.py` | 10 |
| **P1-4** | Failure recovery: stale refs/unknown refs terminate; partial success lost; no cancellation/per-step timeout | Re-snapshot and retry once on `stale_ref`/`unknown_ref`; return per-action outcomes; keep partial results on `max_steps`/abort; add `try/finally` teardown, per-step timeout and a cancel endpoint; re-observe after navigation. | `agent/builtin_tools.py:482-556`; `agent/loop.py:357-450`; `routes/v2.py:146-208` | 5 |
| **P1-5** | Workflow memory is a global, always-successful plan cache | Scope the plan library by user/tenant and origin; call `record_outcome` on success/failure; store parameterized flow macros keyed by origin+goal signature; replay deterministically with model fallback. | `agent/plan_library.py:91-129`; `agent/loop.py:103-108,604-616`; `modules/browser_flow.py`; `modules/session_recorder.py` | 7 |
| **P1-6** | Schemas hide arrays/objects; invalid JSON silently degrades | Use `list[dict]`/`dict`/enums in MCP signatures; add `outputSchema`; make invalid `network`/`clock`/`throttle` an error, not `None`; document the 25-act/100-step caps; add contract tests for required args. | `mcp_tools/browser_sessions.py:14-15,110-113,176-199,211-254`; `mcp_tools/browser_testing.py:95-105,152-158,246-248` | 4 |
| **P1-7** | Tests/CI do not cover the new surfaces | Add the new suites to `.github/workflows/test.yml` and `Makefile`; add `gaps`, budget, error-taxonomy, approval-resume, partial-success and cancellation tests; add one real Chromium smoke test for open→snapshot→act→close; keep a mock-model CI lane and a nightly real-model lane. | `.github/workflows/test.yml:48-66`; `Makefile:48,79`; `tests/*` | 6 |
| **P1-8** | Auth is a static bearer with no principal/session binding | Bind each API key to an owner/tenant; store owner on the session; validate on every session route; add OAuth 2.1 resource indicators/scopes for remote deployments; rate-limit per principal. | `mcp_http.py:75-145`; `core/api_keys.py:79-123`; `browser_agent_service.py:44-52,226-231` | 5 |

### P2 — polish and protocol completeness

| # | Gap | Concrete fix | Files | Days |
|---|---|---|---|---:|
| **P2-1** | No tool annotations or titles | Add `readOnlyHint`/`destructiveHint`/`idempotentHint`/`openWorldHint`, titles and examples to the browser tools. | `mcp_tools/*` | 1.5 |
| **P2-2** | Long flows block with no progress/task handle | Emit progress notifications for flow/matrix steps; support the tasks extension for 300–600 s calls; return a handle early if the client opts in. | `mcp_tools/browser_testing.py:95-292` | 4 |
| **P2-3** | Receipts/artifacts/screenshots are not resources | Expose `receipt://session/{id}`, `artifact://run/{id}/{name}`, `screenshot://session/{id}/{n}`; return resource links from flow/run results. | `mcp_tools/browser_sessions.py:306-325`; `browser_agent_service.py:291-301` | 3 |
| **P2-4** | No snapshot generation/ref version | Add `generation` to snapshot and act results; reject refs from an older generation with `stale_ref`; let clients compare cheaply. | `browser_agent.py:740-772,817-839`; `mcp_tools/browser_sessions.py:110-173` | 2 |
| **P2-5** | Count/docs drift (`28`, `42`, `21`) and profile-card mismatch | Fix `DEFAULT_DESCRIPTION`, `test_mcp_server` docstring/expected set, Makefile text; make `active_profile()` accept/report `developer` or remove it from code; extend the drift test to these strings. | `mcp_http.py:51-53,60-68,250-254`; `tests/test_mcp_server.py:55-56`; `Makefile:79` | 0.5 |
| **P2-6** | No Origin validation on Streamable HTTP | Validate `Origin` for HTTP deployments (spec best practice); keep no-CORS for server-to-server. | `mcp_http.py:120-145` | 1 |
| **P2-7** | Native/MCP default and meta-tool drift | Align `local`/`network_mode` defaults; give MCP `browser_task` `use_llm` and `network_mode`; make missing placeholders a structured error; align `browser_test_flow` feature sets. | `builtin_tools.py:595-633`; `browser_testing.py:95-105,357-409` | 1.5 |
| **P2-8** | Unbounded research output and vanity savings | Cap `deep_research` output; label `browser_token_savings` as an estimate and compare against measured tokens where available. | `mcp_tools/research.py:97-122`; `mcp_tools/browser_sessions.py:285-303` | 0.5 |

---

## Appendix: browser tool inventory (for dedupe work)

**Native (8):** `browser_navigate`, `browser_click`, `browser_extract`,
`browser_fill`, `browser_task`, `browser_test_flow`, `browser_test_plan`,
`browser_import_playwright` (`builtin_tools.py:759-940`;
`tests/test_builtin_tool_registry.py:45-63`).

**MCP actions (5):** `scrape_page`, `click_element`, `type_text`,
`take_screenshot`, `navigate_browser` (`browser_actions.py:14-117`).

**MCP vision (2):** `visual_grounding`, `analyze_screenshot`
(`vision.py:14-64`).

**MCP sessions (8):** `browser_session_open`, `browser_session_snapshot`,
`browser_session_act`, `browser_session_act_batch`,
`browser_session_telemetry`, `browser_token_savings`,
`browser_session_receipts`, `browser_session_close`
(`browser_sessions.py:14-354`).

**MCP testing (7):** `browser_test_flow`, `browser_session_run`,
`browser_test_plan`, `browser_test_matrix`, `browser_export_playwright`,
`browser_import_playwright`, `browser_task`
(`browser_testing.py:95-421`).

The four exact-name collisions are `browser_task`, `browser_test_flow`,
`browser_test_plan` and `browser_import_playwright`. The safest short-term
change is to rename the MCP meta-tool (`browser_task` → `browser_test_autorun`)
and either alias or rename the native observe-act tool (`browser_task` →
`browser_browse`), then delete the one-shot MCP action family in favor of the
session tools.
