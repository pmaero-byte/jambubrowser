# MCP Tools Reference

Auto-generated from the `backend/mcp_tools/` family modules by `tools/mcp/generate_docs.py`. Do not edit by hand — re-run the generator after adding or renaming a tool.

**Total tools:** 60

## Table of contents

- [`agent_eval_certify`](#agent_eval_certify)
- [`agent_eval_verify`](#agent_eval_verify)
- [`analyze_screenshot`](#analyze_screenshot)
- [`browser_export_playwright`](#browser_export_playwright)
- [`browser_import_playwright`](#browser_import_playwright)
- [`browser_session_act`](#browser_session_act)
- [`browser_session_act_batch`](#browser_session_act_batch)
- [`browser_session_close`](#browser_session_close)
- [`browser_session_evidence`](#browser_session_evidence)
- [`browser_session_fallback`](#browser_session_fallback)
- [`browser_session_navigate`](#browser_session_navigate)
- [`browser_session_open`](#browser_session_open)
- [`browser_session_profile`](#browser_session_profile)
- [`browser_session_receipts`](#browser_session_receipts)
- [`browser_session_run`](#browser_session_run)
- [`browser_session_snapshot`](#browser_session_snapshot)
- [`browser_session_tabs`](#browser_session_tabs)
- [`browser_session_telemetry`](#browser_session_telemetry)
- [`browser_session_webmcp`](#browser_session_webmcp)
- [`browser_task`](#browser_task)
- [`browser_test_flow`](#browser_test_flow)
- [`browser_test_matrix`](#browser_test_matrix)
- [`browser_test_plan`](#browser_test_plan)
- [`browser_token_savings`](#browser_token_savings)
- [`check_engine_health`](#check_engine_health)
- [`click_element`](#click_element)
- [`dcm_earnings`](#dcm_earnings)
- [`dcm_infer`](#dcm_infer)
- [`dcm_models`](#dcm_models)
- [`dcm_settlement_log`](#dcm_settlement_log)
- [`dcm_status`](#dcm_status)
- [`deep_research`](#deep_research)
- [`execute_tool`](#execute_tool)
- [`get_brain_stats`](#get_brain_stats)
- [`get_system_stats`](#get_system_stats)
- [`list_custom_tools`](#list_custom_tools)
- [`meshpay_anchor`](#meshpay_anchor)
- [`meshpay_audit`](#meshpay_audit)
- [`navigate_browser`](#navigate_browser)
- [`query_brain`](#query_brain)
- [`recall_memory`](#recall_memory)
- [`research_web`](#research_web)
- [`scrape_page`](#scrape_page)
- [`search_academic`](#search_academic)
- [`search_code`](#search_code)
- [`search_multi_engine`](#search_multi_engine)
- [`simulation_jobs`](#simulation_jobs)
- [`simulation_nodes`](#simulation_nodes)
- [`simulation_quote`](#simulation_quote)
- [`simulation_submit`](#simulation_submit)
- [`start_mission`](#start_mission)
- [`stop_mission`](#stop_mission)
- [`take_screenshot`](#take_screenshot)
- [`type_text`](#type_text)
- [`visual_grounding`](#visual_grounding)
- [`vpn_probe`](#vpn_probe)
- [`vpn_select`](#vpn_select)
- [`vpn_status`](#vpn_status)
- [`web_extract_batch`](#web_extract_batch)
- [`web_extract_page`](#web_extract_page)

## Tools

### `agent_eval_certify`

**Title:** Agent Eval: Certify Suite

**Annotations:** readOnlyHint=false, destructiveHint=false, idempotentHint=false, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
agent_eval_certify(suite: str, provider: str = '', pass_threshold: float = 0.8)
```

**Description**

Run an eval suite under a frozen spec and issue a signed certificate.
The spec (task list + scoring + provider) is hashed before the run, so
dropping failed tasks afterwards is detectable; verdicts are PASS, FAIL,
INCONCLUSIVE (harness errors) or INVALID (coverage mismatch).

Args:
    suite: Suite name, e.g. "smoke" (see the GET /eval/suites list)
    provider: LLM provider under test (empty = engine default)
    pass_threshold: Pass rate required for PASS (0-1)

### `agent_eval_verify`

**Title:** Agent Eval: Verify Certificate

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=false

**Structured output:** yes (`outputSchema`)

**Signature**

```python
agent_eval_verify(certificate_id: int)
```

**Description**

Verify a certificate's signature and recompute its verdict from the
embedded results (a signed certificate whose verdict doesn't follow
from its data is rejected).

Args:
    certificate_id: Bundle id from agent_eval_certify

### `analyze_screenshot`

**Title:** Analyze Screenshot

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
analyze_screenshot(image_data: str)
```

**Description**

Analyze a screenshot or image using the vision model.
Describe what the agent sees in the image.

Args:
    image_data: Base64-encoded image data

### `browser_export_playwright`

**Title:** Browser Flow: Export Playwright

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=false

**Structured output:** yes (`outputSchema`)

**Signature**

```python
browser_export_playwright(steps: str, name: str = 'jambubrowser flow', base_url: str = '')
```

**Description**

Export a declarative flow as a Playwright Test (.spec.ts) file, so it can
run in the developer's own CI without lock-in.

Args:
    steps: JSON array of step objects (as used by browser_test_flow)
    name: Test name
    base_url: Optional Playwright baseURL

### `browser_import_playwright`

**Title:** Browser Flow: Import Playwright

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=false

**Structured output:** yes (`outputSchema`)

**Signature**

```python
browser_import_playwright(code: str)
```

**Description**

Convert a Playwright Test (.spec.ts) source into a declarative flow for
browser_test_flow. Translates the common getBy/keyboard/expect subset,
beforeEach setup, test.use baseURL/storageState, test.each data variants,
and page.route() policies; every line it cannot translate is reported so
you know what needs a hand.

Args:
    code: Playwright Test source text

### `browser_session_act`

**Title:** Browser Session: Act on Ref

**Annotations:** readOnlyHint=false, destructiveHint=true, idempotentHint=false, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
browser_session_act(session_id: str, action: str, ref: str = '', text: str = '', approve: bool = False, files: str = '', dialog: str = '', value: str = '', key: str = '', tab: str = '', url: str = '', approval_token: str = '', generation: int = 0)
```

**Description**

Deterministic dispatch by catalog ref. Refusals are explicit: blocked
domains, unknown refs, and actions needing approval (risky elements such
as delete/pay/send always require approve=true or an operator token).

Args:
    session_id: Session id
    action: click, type, select, press, check, uncheck, hover or upload
    ref: Element ref from the last snapshot (e.g. @e3)
    text: Text to type (for action="type"), select value fallback, or press key fallback
    approve: Explicit approval for input/risky actions (ignored in signed-approval mode)
    files: Comma-separated local file paths (for action="upload"); must sit inside JAMBU_UPLOAD_ROOTS
    dialog: Answer the dialog this action raises: "accept", "dismiss", or "accept:<text>" for prompt()
    value: Option value for action="select" (falls back to text)
    key: Key for action="press" (falls back to text, default Enter)
    tab: Tab id for action="switch_tab"/"close_tab"
    url: Target URL for action="new_tab"
    approval_token: Signed one-time operator approval token from the
        admin-protected /browser/sessions/{id}/approvals endpoint
    generation: Snapshot generation the ref belongs to (0 omits the check).
        When non-zero and stale the engine refuses with ``stale_ref``
        before approval, mandate budget or dispatch.

### `browser_session_act_batch`

**Title:** Browser Session: Batch Actions

**Annotations:** readOnlyHint=false, destructiveHint=true, idempotentHint=false, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
browser_session_act_batch(session_id: str, actions: str, approve: bool = False, stop_on_error: bool = True, generation: int = 0)
```

**Description**

Run several primitives in ONE call — the cheap way to fill a form or walk a
wizard. Every act still gets its own receipt and refusal; only the round
trips (and therefore the tokens) are shared, and no re-snapshot happens
between acts while refs stay valid.

Args:
    session_id: Session id
    actions: JSON array of acts, e.g. [{"action":"type","ref":"@e3","text":"a@b.com"},{"action":"check","ref":"@e7"},{"action":"press","ref":"@e9","text":"Enter"},{"action":"assert_visible","target":"Welcome"}]. Any flow step works: click/type/upload/press/select/check/hover/wait/assert_*/dialog/download
    approve: Explicit approval applied to acts that do not set their own
    stop_on_error: Stop at the first refusal (default) or run all acts and report each
    generation: Snapshot generation the refs belong to (0 omits the check);
        stale generations are refused before any act runs

### `browser_session_close`

**Title:** Browser Session: Close

**Annotations:** readOnlyHint=false, destructiveHint=true, idempotentHint=true, openWorldHint=false

**Structured output:** yes (`outputSchema`)

**Signature**

```python
browser_session_close(session_id: str)
```

**Description**

Close a browser session (ephemeral context is torn down).

Args:
    session_id: Session id

### `browser_session_evidence`

**Title:** Browser Session: Sign & Anchor Evidence

**Annotations:** readOnlyHint=false, destructiveHint=false, idempotentHint=false, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
browser_session_evidence(session_id: str, include_payload: bool = False, anchor: bool = False)
```

**Description**

Sign a session's full append-only receipt chain into an Ed25519 evidence
bundle and verify it (signature, payload hash, chain from genesis and
Merkle root). The bundle is saved by the engine; use the standalone
verifier for an independent check. Set ``anchor=true`` to also anchor the
payload hash through MeshPay (Solana memo if configured, otherwise an
explicitly labelled offline mock record).

Args:
    session_id: Session id
    include_payload: Include the full signed bundle JSON in the reply
    anchor: Also anchor the payload hash after signing

### `browser_session_fallback`

**Title:** Browser Session: Canvas/PDF Fallback

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=true

**Signature**

```python
browser_session_fallback(session_id: str, key: str, vision: bool = False, prompt: str = '', include_image: bool = False, native_image: bool = False)
```

**Description**

Capture a canvas/PDF fallback screenshot (and optionally run the configured
vision model). ``key`` is a canvas ref (e.g. @e4) or ``"pdf"`` from a
snapshot's ``fallbacks`` list. Closed-shadow nodes are already actionable
via @c refs and do not need this.

Args:
    session_id: Session id
    key: Fallback key/ref from the snapshot's ``fallbacks`` list
    vision: Run the configured vision model on the captured screenshot
    prompt: Optional vision prompt
    include_image: Include the base64 PNG data URL in the text response
    native_image: Return an MCP image content block (plus text caption)
        instead of only inline base64; useful for multimodal agent clients
        and avoids spending text tokens on base64.

### `browser_session_navigate`

**Title:** Browser Session: Navigate

**Annotations:** readOnlyHint=false, destructiveHint=false, idempotentHint=true, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
browser_session_navigate(session_id: str, url: str)
```

**Description**

Navigate an open hardened browser session to a URL. The allowlist and
egress policy are enforced before the request; redirects landing outside
the allowlist are reverted. A blocked navigation returns the refusal.

Args:
    session_id: Session id
    url: Target URL (must be inside the session's allowlist)

### `browser_session_open`

**Title:** Browser Session: Open

**Annotations:** readOnlyHint=false, destructiveHint=false, idempotentHint=false, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
browser_session_open(allow_domains: str, require_approval: bool = True, network_mode: str = '', profile: str = '', mandate_id: int = 0, actor: str = '', actor_token: str = '', allow_private: bool = False)
```

**Description**

Open an isolated browser session for agent-driven work, restricted to a
domain allowlist. Navigations outside it are refused; irreversible-looking
actions need ``approve=true``; PII is scrubbed from snapshots.

Args:
    allow_domains: Comma-separated domains the session may visit (subdomains allowed)
    require_approval: Require approve=true for input actions inside the allowlist
    network_mode: "" uses the engine default (offline); "offline" allows
        loopback only, "local" adds private LAN, "online" is explicit
        internet access. Use "offline" to test a local web app with no
        outbound network.
    profile: Optional named encrypted profile to seed storage_state
        (cookies/localStorage) at context creation.
    mandate_id: Optional capability-scoped team mandate id (0 = none).
        When set, allow_domains must fit the mandate origins and every
        mutating action consumes its action budget / checks capability.
    actor: Optional member email for mandate RBAC in asserted mode
        (X-Jambu-Actor); ignored in signed mode.
    actor_token: Signed mandate actor token (X-Jambu-Actor-Token) minted
        via POST /browser/mandates/actor-tokens; required in default signed
        actor-auth mode when the mandate has member roles.
    allow_private: Permit loopback/private targets in ``online`` mode
        (the offline/local modes already admit them). Required to drive a
        localhost dev server in online mode; without it the request
        policy aborts the navigation (``egress_policy``).

### `browser_session_profile`

**Title:** Browser Session: Storage & Profiles

**Annotations:** readOnlyHint=false, destructiveHint=true, idempotentHint=false, openWorldHint=false

**Structured output:** yes (`outputSchema`)

**Signature**

```python
browser_session_profile(session_id: str, action: str, name: str = '', storage_state: str = '')
```

**Description**

Storage-state and named encrypted-profile operations for a live session.

Actions:
  export — return the session's allowlisted storage_state JSON (sensitive)
  import — apply a storage_state JSON to the live context (allowlist-filtered)
  save   — encrypt the current allowlisted storage_state as profile ``name``
  load   — decrypt profile ``name`` and apply it to the live context

Args:
    session_id: Session id
    action: export | import | save | load
    name: Profile name for save/load (strict slug: letters, digits, . _ -)
    storage_state: storage_state JSON string for action=import

### `browser_session_receipts`

**Title:** Browser Session: Read Receipts

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=false

**Structured output:** yes (`outputSchema`)

**Signature**

```python
browser_session_receipts(session_id: str, full: bool = False)
```

**Description**

Hash-chained receipt log for a session (every action, blocked or not),
with genesis/head, chain verification and the Merkle root that can be
signed into an evidence bundle.

Args:
    session_id: Session id
    full: Include every receipt step (the default shows the last 10)

### `browser_session_run`

**Title:** Browser Session: Run Steps

**Annotations:** readOnlyHint=false, destructiveHint=true, idempotentHint=false, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
browser_session_run(session_id: str, steps: str, approve: bool = False, stop_on_failure: bool = False, network: str = '', resolve_sources: bool = False, forbid_evaluate: bool = False)
```

**Description**

Run a declarative step flow against an existing browser session and return
a compact pass/fail report (one call instead of many snapshot/act calls).

Args:
    session_id: Session from browser_session_open
    steps: JSON array of step objects (see browser_test_flow for actions)
    approve: Approve risky/input actions for every step
    stop_on_failure: Stop at the first failed step
    network: Optional JSON request-interception policy (see browser_test_flow)
    resolve_sources: Map console errors through source maps
    forbid_evaluate: Refuse JS-dependent evaluate steps

### `browser_session_snapshot`

**Title:** Browser Session: Observe Snapshot

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
browser_session_snapshot(session_id: str, compact: bool = False, delta: bool = False, query: str = '', roles: str = '', max_tokens: int = 0, gaps: bool = False)
```

**Description**

Perception step: accessibility-style snapshot with a typed element
catalog (refs @e1…). Act on refs, never on selector guesses.

Set ``compact`` to get the token-budgeted projection instead of the full
catalog: ``columns``/``rows`` rather than one dict per element, narrowed by
``query`` (matched against an element's name/value/href/role) and
``roles`` (comma-separated), and halved until it fits ``max_tokens``.
Prefer it on large pages — a 200-element catalog is the single largest
line item in your context. Add ``delta`` to report only what moved since
the previous snapshot, which is the cheapest way to check whether an act
changed anything. The reply carries a monotonic ``generation``; pass it to
``browser_session_act`` so refs from an older snapshot fail fast as
``stale_ref`` instead of resolving against a newer catalog.

Args:
    session_id: Session from browser_session_open
    compact: Return the token-budgeted projection instead of the full catalog
    delta: Report only what changed since the previous snapshot
    query: Only elements matching these words (compact mode)
    roles: Comma-separated role/tag allowlist, e.g. "button,input" (compact mode)
    max_tokens: Shrink the compact view until it fits this budget
    gaps: Attach the deterministic security-gap report for the current page

### `browser_session_tabs`

**Title:** Browser Session: List Tabs

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
browser_session_tabs(session_id: str)
```

**Description**

List the open tabs/popups in a browser session (id, active/popup flags,
URL, title). Use switch_tab/close_tab via browser_session_act to change
the active tab; snapshots always report the tab list too.

Args:
    session_id: Session id

### `browser_session_telemetry`

**Title:** Browser Session: Telemetry

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
browser_session_telemetry(session_id: str, drain: bool = False)
```

**Description**

Ask "did anything break?" without paying for a snapshot: collected console
errors, failed/4xx-5xx requests and native dialogs since the session opened.

Args:
    session_id: Session id
    drain: Clear the buffers after reading, so the next call is a fresh delta

### `browser_session_webmcp`

**Title:** Browser Session: WebMCP Tools

**Annotations:** readOnlyHint=false, destructiveHint=true, idempotentHint=false, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
browser_session_webmcp(session_id: str, action: str = 'list', name: str = '', arguments: str = '{}', approve: bool = False, approval_token: str = '')
```

**Description**

Optional fast path for pages that register WebMCP tools
(``document.modelContext.registerTool``). Page tools are untrusted:
descriptions/schemas are bounded and PII-scrubbed, results are marked
untrusted, and the session approval gate applies (consequential tools
require approve=true or a signed approval_token in signed mode). Pages
without WebMCP return supported=false; use snapshot/act DOM automation as
the fallback.

Args:
    session_id: Open browser session id
    action: "list" to discover page tools or "call" to execute one
    name: Exact WebMCP tool name (action="call")
    arguments: JSON object string of tool arguments (action="call")
    approve: Explicit approval required by the session gate / for
        consequential-annotated tools
    approval_token: Signed one-time operator approval token (kind=webmcp)

### `browser_task`

**Title:** Browser Task: Bounded Observe-Act

**Annotations:** readOnlyHint=false, destructiveHint=true, idempotentHint=false, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
browser_task(url: str, goal: str, inputs: str = '{}', local: bool = True, approve: bool = False, use_macro: bool = True)
```

**Description**

One-call meta-tool: turn a goal into a test flow and run it. Plans the
flow (template/LLM), substitutes any {{placeholders}} from `inputs`, then
executes it and returns the pass/fail report. Use this when you don't
want to author steps yourself.

Workflow memory: if an admitted, outcome-verified flow macro exists for
this origin + goal, it is replayed deterministically first (inputs fill
its placeholders). A drifted replay falls back to the planner and records
the new flow; a successful cold run is recorded as a candidate macro after
two successful outcomes.

Args:
    url: App URL, e.g. http://localhost:3000
    goal: What to test, e.g. "test login with a valid user"
    inputs: JSON object filling placeholders, e.g. {"email":"a@b.com","password":"..."}
    local: Allow loopback/private hosts (default true)
    approve: Approve risky/input actions for every step
    use_macro: Replay an admitted workflow macro first (default true);
        false bypasses workflow memory for this call

### `browser_test_flow`

**Title:** Browser Test: Run Flow

**Annotations:** readOnlyHint=false, destructiveHint=true, idempotentHint=false, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
browser_test_flow(url: str, steps: str = '[]', allow_domains: str = '', local: bool = False, approve: bool = False, stop_on_failure: bool = False, network: str = '', trace: bool = False, har: bool = False, video: bool = False, resolve_sources: bool = False, storage_state: str = '', forbid_evaluate: bool = False, clock: str = '', throttle: str = '', coverage: bool = False, network_mode: str = '')
```

**Description**

Test a web app end-to-end in ONE call: opens a browser session, runs a
declarative step list (navigate / click / type / press / wait / assert_*),
and returns a compact pass/fail report with console errors and failed
requests already attached. Prefer this over open→snapshot→act loops to
save tool calls.

Set local=true for localhost / private dev servers (e.g. http://localhost:3000).

Args:
    url: Starting URL (also the default allowlist host), e.g. http://localhost:3000
    steps: JSON array of step objects. Actions: navigate{url}, click{target|ref},
        type{target|ref,value}, press{key,target?}, hover, select{value},
        check/uncheck, reload, back, forward, wait{selector|text|url_contains},
        screenshot, assert_visible/assert_not_visible/assert_text{value}/
        assert_text_equals/assert_value/assert_url/assert_title/assert_count/
        assert_checked/assert_unchecked/assert_enabled/assert_disabled/
        assert_console_clean/assert_no_failed_requests/assert_no_a11y_violations/
        assert_lcp/assert_fcp/assert_load/assert_dom_nodes/assert_transfer_kb/
        assert_made_request{value}/assert_no_request{value}.
        'target' matches element text by exact name, unique substring, or "role name".
    allow_domains: Optional comma-separated allowlist (defaults to url host)
    local: Allow loopback/private hosts (local dev testing)
    approve: Approve risky/input actions for every step (delete/pay/send…)
    stop_on_failure: Stop at the first failed step
    network: Optional JSON request-interception policy:
        {"mocks":[{"url":"**/api/user","json":{...},"status":200}],
         "fail":["**/analytics/**"],
         "delay":[{"url":"**/slow","ms":3000}],"offline":false}
    trace: Capture a Playwright trace artifact (screenshots+snapshots)
    har: Capture a HAR network archive
    video: Capture a video recording
    resolve_sources: Map console errors through source maps to original files
    storage_state: Optional JSON storage state ({cookies,origins}) to seed auth
    forbid_evaluate: Refuse JS-dependent evaluate steps (evaluate-free coverage)
    clock: Optional JSON to make time deterministic, e.g.
        {"time":"2026-01-01T09:00:00Z","rate":0} freezes the page clock
    throttle: Optional JSON network shaping (Chromium/CDP), e.g.
        {"offline":true} or {"download_kbps":400,"latency_ms":300}
    coverage: Capture JS coverage and summarise used bytes per script
    network_mode: "" uses the engine default (offline); "offline" allows
        loopback only, "local" adds private LAN, "online" is explicit
        internet access

### `browser_test_matrix`

**Title:** Browser Test: Run Matrix

**Annotations:** readOnlyHint=false, destructiveHint=true, idempotentHint=false, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
browser_test_matrix(url: str, steps: str, matrix: str = '', local: bool = False, approve: bool = False, network: str = '')
```

**Description**

Run the same test flow across viewports/locales concurrently (responsive
and cross-locale checks) in ONE call, returning a per-variant digest.

Args:
    url: App URL
    steps: JSON array of step objects (see browser_test_flow)
    matrix: Optional JSON array of variants, e.g.
        [{"name":"desktop","viewport":{"width":1280,"height":800}},
         {"name":"mobile","viewport":{"width":390,"height":844},"locale":"en-GB"}]
        Defaults to desktop + mobile.
    local: Allow loopback/private hosts
    approve: Approve risky/input actions
    network: Optional JSON request-interception policy

### `browser_test_plan`

**Title:** Browser Test: Plan Flow

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
browser_test_plan(url: str, goal: str, kind: str = '', use_llm: bool = False)
```

**Description**

Author a browser test flow from a natural-language goal (does NOT run it).
Returns ready-to-run steps for browser_test_flow. Use this to turn
"test login and the dashboard" into a concrete flow, then run it.

Args:
    url: App URL, e.g. http://localhost:3000
    goal: What to test, e.g. "test login with a valid user"
    kind: Force a template: smoke|login|signup|checkout|search|accessibility|performance|responsive
    use_llm: Refine the plan with the configured LLM (default: template only)

### `browser_token_savings`

**Title:** Browser: Token Savings

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=false

**Structured output:** yes (`outputSchema`)

**Description**

What the flow/batch verbs saved versus driving the browser one primitive per
tool call: calls avoided and estimated tokens, counted for this engine.

(no args)

### `check_engine_health`

**Title:** Engine: Health Check

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=false

**Structured output:** yes (`outputSchema`)

**Description**

Check if the Jambubrowser engine is running and healthy.
Returns engine status and system metrics.

### `click_element`

**Title:** Legacy One-Shot: Click Element

**Annotations:** readOnlyHint=false, destructiveHint=true, idempotentHint=false, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
click_element(url: str, selector: str, session_id: str = None)
```

**Description**

Click an element on a webpage using a CSS selector.
Returns the page state after clicking.

Args:
    url: The page URL
    selector: CSS selector for the element to click
    session_id: Optional browser session ID

### `dcm_earnings`

**Title:** DCM: Earnings

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
dcm_earnings(did: str)
```

**Description**

Show accrued DCT earnings for a provider DID on the local DCM node.

Args:
    did: Provider DID (e.g. 'did:dcm:...' or the node's registered DID)

### `dcm_infer`

**Title:** DCM: Run Inference

**Annotations:** readOnlyHint=false, destructiveHint=false, idempotentHint=false, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
dcm_infer(prompt: str, model: str = '', max_tokens: int = 64)
```

**Description**

Run a prompt on the local DecentraCode Mesh (distributed inference).

Args:
    prompt: The prompt to run
    model: Optional DCM model id (e.g. 'qwen1.5-moe-a2.7b'); empty uses the node default
    max_tokens: Maximum tokens to generate (1-4096)

### `dcm_models`

**Title:** DCM: List Models

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Description**

List the local DecentraCode Mesh model catalog with availability and
runtime per model.

### `dcm_settlement_log`

**Title:** DCM: Settlement Log

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
dcm_settlement_log(limit: int = 20)
```

**Description**

Fetch the DCM node's hash-chained settlement receipts (billing audit
trail: usage, inference-charge, simulation-charge, settlement).

Args:
    limit: Number of receipts to fetch (1-500)

### `dcm_status`

**Title:** DCM: Node Status

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Description**

Check the local DecentraCode Mesh (DCM) node: reachability, inference
runtimes, available models, and connected peers.

### `deep_research`

**Title:** Research: Deep Multi-Round

**Annotations:** readOnlyHint=false, destructiveHint=false, idempotentHint=false, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
deep_research(query: str, rounds: int = 3)
```

**Description**

Perform multi-round recursive research that builds on previous findings.
More thorough than single-pass research.

Args:
    query: The research topic
    rounds: Number of recursive research rounds (default: 3, max: 5)

### `execute_tool`

**Title:** Custom Tool: Execute

**Annotations:** readOnlyHint=false, destructiveHint=true, idempotentHint=false, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
execute_tool(name: str, kwargs: str = '{}')
```

**Description**

Execute a previously saved custom tool/script.

Args:
    name: Name of the tool to execute
    kwargs: JSON string of keyword arguments to pass to the tool

### `get_brain_stats`

**Title:** Memory: Brain Stats

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=false

**Structured output:** yes (`outputSchema`)

**Description**

Get statistics about the local knowledge vault:
document count, active missions, stored tools, credentials.

### `get_system_stats`

**Title:** System: Stats

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=false

**Structured output:** yes (`outputSchema`)

**Description**

Get detailed system statistics: CPU usage, RAM, document count,
active missions, and database size.

### `list_custom_tools`

**Title:** Custom Tool: List

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=false

**Structured output:** yes (`outputSchema`)

**Description**

List all saved agent-generated tools and skills stored
in the toolbox.

### `meshpay_anchor`

**Title:** MeshPay: Anchor Receipts

**Annotations:** readOnlyHint=false, destructiveHint=false, idempotentHint=false, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
meshpay_anchor(epoch_index: int = -1, epoch_size: int = 50)
```

**Description**

Anchor an epoch's Merkle receipt root (Solana memo program on the
configured cluster, or the explicit mock transport). Returns the
signature and explorer link when a real cluster is configured.

Args:
    epoch_index: Epoch to anchor (-1 = latest)
    epoch_size: Receipts per epoch

### `meshpay_audit`

**Title:** MeshPay: Read Audit

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
meshpay_audit(limit: int = 200)
```

**Description**

Independently audit the DCM settlement receipt chain and preview the
USDC payout plan. Replays the hash chain with MeshPay's own verifier
and compares it to DCM's verdict.

Args:
    limit: Receipts to audit (1-200)

### `navigate_browser`

**Title:** Legacy One-Shot: Navigate

**Annotations:** readOnlyHint=false, destructiveHint=false, idempotentHint=true, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
navigate_browser(url: str, session_id: str = None)
```

**Description**

Navigate the browser to a URL. Use before other browser actions
to establish the page context.

Args:
    url: The URL to navigate to
    session_id: Optional browser session ID

### `query_brain`

**Title:** Memory: Query Brain

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=false

**Structured output:** yes (`outputSchema`)

**Signature**

```python
query_brain(query: str)
```

**Description**

Search the local knowledge vault (vector search) for relevant
previously-researched information.

Args:
    query: What to search for in the knowledge vault

### `recall_memory`

**Title:** Memory: Recall

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=false

**Structured output:** yes (`outputSchema`)

**Signature**

```python
recall_memory(query: str)
```

**Description**

Cross-session semantic recall. Finds information from past
research sessions that relates to the current query.

Args:
    query: Context to find related past research for

### `research_web`

**Title:** Research: Web Inquiry

**Annotations:** readOnlyHint=false, destructiveHint=false, idempotentHint=false, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
research_web(query: str, tor: bool = False)
```

**Description**

Perform an autonomous research mission using the Jambubrowser swarm.
Decomposes query into parallel sub-tasks and synthesizes findings.

Args:
    query: The research question or topic
    tor: Route through Tor for anonymity (default: False)

### `scrape_page`

**Title:** Web: Scrape Page

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
scrape_page(url: str, session_id: str = None)
```

**Description**

Scrape a webpage and return its text content as clean text.
Includes page title, main content, and a screenshot.

Args:
    url: The webpage URL to scrape
    session_id: Optional browser session ID for stateful navigation

### `search_academic`

**Title:** Search: Academic Papers

**Annotations:** readOnlyHint=false, destructiveHint=false, idempotentHint=false, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
search_academic(query: str)
```

**Description**

Search ArXiv for academic papers on a topic.
Returns paper titles, abstracts, and links.

Args:
    query: Research topic to search for

### `search_code`

**Title:** Search: Code Repositories

**Annotations:** readOnlyHint=false, destructiveHint=false, idempotentHint=false, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
search_code(query: str)
```

**Description**

Search GitHub for code repositories matching a query.
Returns repo names, descriptions, and links.

Args:
    query: Code or project topic to search for

### `search_multi_engine`

**Title:** Search: Multi-Engine Web

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
search_multi_engine(query: str, engines: str = 'google,bing,duckduckgo')
```

**Description**

Search across multiple engines without scraping pages.
Returns raw search results with URLs and snippets.

Args:
    query: Search query
    engines: Comma-separated engine list (default: google,bing,duckduckgo)

### `simulation_jobs`

**Title:** Simulation: List Jobs

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
simulation_jobs(limit: int = 20, status: str = '')
```

**Description**

List simulation jobs with outcomes and spend.

Args:
    limit: Jobs to return (1-500)
    status: Filter by outcome: SETTLED, FAILED, or QUARANTINED

### `simulation_nodes`

**Title:** Simulation: List Nodes

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Description**

Fleet health and reputation for the simulation mesh.

Health = can the node run right now (quarantined nodes recover on their
own). Reputation = does it agree with the rest of the mesh. Nodes are
listed in the order dispatch will actually use them.

### `simulation_quote`

**Title:** Simulation: Quote

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
simulation_quote(module: str, kind: str = 'native', steps: int = 0, seed: int = 0, replicates: int = 1)
```

**Description**

Price a simulation job and show the verification tier its value implies.

Nothing is dispatched — this is the pre-flight check. Use it to learn
what a job costs and whether it will be replicated before paying for it.

Args:
    module: Simulation module to run (e.g. 'heat', 'fluid', 'solve')
    kind: Workload kind: 'wasm', 'inference', or 'native' (default native)
    steps: Simulation steps (0 = configured default)
    seed: Deterministic seed for reproducible runs
    replicates: How many independent nodes should run it (1-32)

### `simulation_submit`

**Title:** Simulation: Submit Job

**Annotations:** readOnlyHint=false, destructiveHint=false, idempotentHint=false, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
simulation_submit(module: str, kind: str = 'native', steps: int = 0, seed: int = 0, replicates: int = 1, idempotency_key: str = '', queued: bool = False)
```

**Description**

Run a simulation across mesh nodes, verify the replicas agree, and settle.

The spec is frozen and hashed before dispatch. Replicas are compared
numerically; if they disagree the job is QUARANTINED and nothing is
charged. Reusing an idempotency_key returns the original job instead of
billing you twice.

Args:
    module: Simulation module to run (e.g. 'heat', 'fluid', 'solve')
    kind: Workload kind: 'wasm', 'inference', or 'native' (default native)
    steps: Simulation steps (0 = configured default)
    seed: Deterministic seed for reproducible runs
    replicates: Independent nodes to run it on (1-32)
    idempotency_key: Reuse to make retries safe (never double-charges)
    queued: Enqueue and let the durable worker settle it later; the job
        comes back QUEUED and can be polled with simulation_jobs

### `start_mission`

**Title:** Mission: Start

**Annotations:** readOnlyHint=false, destructiveHint=false, idempotentHint=false, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
start_mission(query: str, schedule: str = None)
```

**Description**

Register a long-running background research mission.
The engine will periodically research this topic and report findings.

Args:
    query: The research topic to monitor
    schedule: Cron-style schedule (e.g., '0 */6 * * *' for every 6 hours)

### `stop_mission`

**Title:** Mission: Stop

**Annotations:** readOnlyHint=false, destructiveHint=true, idempotentHint=true, openWorldHint=false

**Structured output:** yes (`outputSchema`)

**Signature**

```python
stop_mission(mission_id: str)
```

**Description**

Stop a running background research mission.

Args:
    mission_id: The mission ID to stop (from start_mission)

### `take_screenshot`

**Title:** Legacy One-Shot: Screenshot

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
take_screenshot(url: str, full_page: bool = False, session_id: str = None)
```

**Description**

Take a screenshot of a webpage. Returns base64-encoded PNG.

Args:
    url: The page URL to screenshot
    full_page: Capture the full scrollable page (default: viewport only)
    session_id: Optional browser session ID

### `type_text`

**Title:** Legacy One-Shot: Type Text

**Annotations:** readOnlyHint=false, destructiveHint=true, idempotentHint=false, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
type_text(url: str, selector: str, text: str, session_id: str = None)
```

**Description**

Type text into an input field on a webpage.

Args:
    url: The page URL
    selector: CSS selector for the input field
    text: Text to type
    session_id: Optional browser session ID

### `visual_grounding`

**Title:** Vision: Visual Grounding

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
visual_grounding(url: str)
```

**Description**

Analyze a webpage visually and identify interactive elements
(buttons, forms, links). Returns suggested actions the agent can take.

Args:
    url: The page URL to analyze visually

### `vpn_probe`

**Title:** VPN: Probe Endpoints

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Description**

Run one health sweep across the proxy pool right now.

Endpoints that fail consecutive probes are quarantined for a bounded,
self-healing window. Returns how many endpoints probed clean.

### `vpn_select`

**Title:** VPN: Select Endpoint

**Annotations:** readOnlyHint=false, destructiveHint=false, idempotentHint=false, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
vpn_select(session_key: str = '', exclude: str = '')
```

**Description**

Resolve which egress endpoint a session would be pinned to.

Does not open a connection — it answers "which proxy would this session
use right now", which is what you want before launching a browser or CI
job. Pass exclude as a comma-separated list of endpoints to skip.

Args:
    session_key: Pin this key to one endpoint for the sticky TTL
    exclude: Comma-separated endpoint URLs/aliases to skip

### `vpn_status`

**Title:** VPN: Status

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=false

**Structured output:** yes (`outputSchema`)

**Description**

Show the dynamic VPN state: tunnel, pool size, and per-endpoint health.

Credentials are redacted in every output. When VPN is disabled the pool
is empty and resolution falls through to a direct connection.

### `web_extract_batch`

**Title:** Web: Extract Batch

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
web_extract_batch(urls: str, scrub_pii: bool = True, max_tokens: int = 0, render: str = 'auto', main_only: bool = False, link_style: str = 'inline')
```

**Description**

Extract up to 5 public pages in parallel with the same deterministic
zero-LLM extraction as web_extract_page. Each page is isolated: a
blocked or failed URL reports its own error and never fails the batch.

Batch view truncates each page's Markdown at 6000 chars to bound the
total response — call web_extract_page for a full page.

Args:
    urls: Comma-separated public URLs (1-5), e.g.
        "https://a.test/, https://b.test/"
    scrub_pii: Redact emails/phones/SSNs/cards/common secrets per page
    max_tokens: Per-page Markdown token cap (0 = no cap)
    render: "auto" (default), "never" or "always" — see web_extract_page
    main_only: Opt-in article mode (see web_extract_page)
    link_style: "inline" (default), "reference" or "plain" — see web_extract_page

### `web_extract_page`

**Title:** Web: Extract Page

**Annotations:** readOnlyHint=true, destructiveHint=false, idempotentHint=true, openWorldHint=true

**Structured output:** yes (`outputSchema`)

**Signature**

```python
web_extract_page(url: str, scrub_pii: bool = True, max_tokens: int = 0, render: str = 'auto', main_only: bool = False, link_style: str = 'inline')
```

**Description**

Fetch one public page and return deterministic zero-LLM context for
reasoning: clean Markdown, the pruned accessibility tree with @refs,
a PII redaction report, prompt-injection findings (surfaced first),
token savings vs the raw HTML, and a SHA-256 digest of the Markdown.

This is the fast reading path — no browser is launched unless
``render`` asks for it. Prefer it over full browser sessions when you
only need to read a page. Private/loopback/link-local and non-HTTP
URLs are refused by the engine's SSRF guard.

Args:
    url: Public http(s) URL to fetch and extract
    scrub_pii: Redact emails, phones, SSNs, card numbers and common
        API keys/tokens from the Markdown before returning it
    max_tokens: Cap the returned Markdown at ~this many tokens
        (0 = no cap; the engine estimates at ~4 chars/token)
    render: "auto" (default — plain HTTP for static pages, escalate to
        the real browser only if the page looks like a JavaScript
        shell), "never" (force HTTP), or "always" (always render)
    main_only: Opt-in article mode — isolate <main>/<article> content
        and prune link-dense/boilerplate subtrees (falls back to the
        whole document when the page has no semantic content root)
    link_style: "inline" (default Markdown links), "reference" (dedup
        reference-style definitions, same-origin URLs root-relative) or
        "plain" (link text only; links/AX refs still carry every href)
