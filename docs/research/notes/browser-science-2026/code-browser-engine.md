# Browser-engine audit — remaining gaps vs the 2026 state of the art

Read-only code audit of the Jambubrowser agent browser engine on branch
`agent-browser-p0`.

- Working tree: `cf47093` **plus the uncommitted P0 tranche** (engine-origin
  blocking, ref identity, password masking, `browser_task` loop, egress policy,
  security-gap scanner). Line numbers are the working tree on 2026-11-14, not
  `HEAD`; the P0 changes are uncommitted (`git status` shows modified
  `browser_agent.py`, `browser_page.py`, `browser_debug.py`,
  `browser_agent_service.py`, the routes and MCP wrappers).
- Method: code reading only. The repo's `.venv` is a symlink chain to
  `/private/tmp/dt_venv`, which does not exist, so the suite could not be run.
  Token sizes below were measured by reconstructing the exact
  `_read_state()` payload shape and applying the engine's own `len(json)//4`
  estimator; they are not Playwright runtime measurements.
- Scope: `backend/modules/browser_page.py`, `browser_agent.py`,
  `browser_agent_service.py`, `browser_flow.py`, `browser_step_actions.py`,
  `browser_assertions.py`, `browser_debug.py`, `backend/routes/browser_sessions.py`,
  the MCP wrappers, `backend/modules/browser.py`, and the native-agent browser
  tools in `backend/agent/builtin_tools.py`.

The P0 tranche is real and closes several of the prior audit's worst findings
(engine-origin denial, `DELETE` from MCP, assertion redaction, replanning,
positional-ref rebinding as a *silent* failure, password values in snapshots).
This note is about what is still missing after it.

---

## Short verdict

The engine is now a **defensible scripted app-test runner** for a known,
single-origin web app: it has a request-level policy, approvals, receipts,
bounded observation, a compact projection, and a flow language with real
assertions. It is **not yet a 2026-state-of-the-art browsing agent**:

- Perception is still a hand-rolled DOM walk over five tags and six ARIA
  roles — not an accessibility tree — and it computes accessible names wrongly
  enough that the product's own login template cannot fill a form that labels
  its inputs only with `<label for>`.
- The primitive `act` verb exposes **three usable actions** (click, type,
  upload). Press/select/check/hover/drag/dblclick/wheel exist only inside the
  flow runner, so a one-action-per-call agent cannot submit a form with Enter,
  open a menu, tick a box, or choose an option.
- There is **no tab/popup model**, so any `target=_blank` link, OAuth window,
  or 3-D Secure popup leaves the agent acting on the old page — silently.
- Assertions are **single-shot reads**. Modern SPAs render asynchronously; the
  dominant failure mode is a correct action followed by an assertion that ran
  50 ms too early.
- The session lifecycle has a **live-session reaper** that closes an actively
  used context after five minutes, no per-session lock, no crash recovery, and
  no storage-state export.
- A **second, unhardened browser stack** is registered in the in-product
  agent's tool registry and bypasses every rail the P0 tranche added.

---

## 1. Perception

### 1.1 What `snapshot()` actually is

`PlaywrightPage.snapshot()` (`browser_page.py:1094-1099`) evaluates
`SNAPSHOT_JS` (`browser_page.py:1773-1841`) in the main frame, or
`_snapshot_frames()` (`:1101-1137`) across `page.frames`. The collector is:

```js
const TAGS  = new Set(['A', 'BUTTON', 'INPUT', 'SELECT', 'TEXTAREA']);
const ROLES = new Set(['button', 'link', 'checkbox', 'tab', 'textbox', 'combobox']);
const interactive = (el) => TAGS.has(el.tagName)
  || ROLES.has((el.getAttribute('role') || '').toLowerCase());
```

That is the entire vocabulary (`browser_page.py:1776-1781`). It is a DOM
heuristic, not the CDP accessibility tree. There is no
`Accessibility.getFullAXTree`, no `locator.aria_snapshot()`, and no use of
Playwright's `get_by_role` for observation; the only `internal:role` in the
codebase is an assertion selector (`browser_assertions.py:369-381`). The
`/ax-tree` route (`routes/browser_sessions.py:703-713`) is not an AX tree: it
renders the flat catalog as `[Root: document]` plus one line per element
(`browser_agent.py:1898-1932`). There is no hierarchy, depth, landmark,
parent/child, or computed state.

Each element carries only:

`ref, tag, role (explicit attr only), type, name, href, value, visible,
disabled, checked, shadow` (`browser_page.py:1813-1820`).

Implicit roles are not stored. `ax_role()` reconstructs a small subset for
display (`browser_agent.py:275-299`), and `_AX_TAG_ROLES` maps `summary →
button` even though `SUMMARY` is not in `TAGS`, so `<details>/<summary>` is
never collected at all.

### 1.2 What the catalog misses

| Missing | Evidence / consequence |
|---|---|
| `<label for>` and wrapping labels | Name is `innerText \|\| value \|\| label`; for an empty `<input>` with a `<label>` this yields `""` (`browser_page.py:1804-1808`). This is why the built-in login plan targets `"Email"`/`"Password"` (`browser_plan.py:39-46`) and fails on a form that labels its inputs only with `<label for>` — a very common pattern. |
| `aria-labelledby` | Never read. |
| `alt` and SVG titles | `alt` is not used; `input[type=image]` is named by `value`/placeholder only. |
| ARIA widget roles | `menuitem`, `menuitemcheckbox`, `option`, `switch`, `radio`, `slider`, `spinbutton`, `searchbox`, `treeitem`, `gridcell`, `dialog`, `alertdialog` are not in `ROLES` and not collected. Radix/Headless UI/MUI/shadcn menus, switches and custom selects are invisible. |
| `<summary>` / `<details>` | Not in `TAGS`; the `_AX_TAG_ROLES` mapping is unreachable. |
| `contenteditable` without a role | Not collected; rich-text editors are invisible. |
| `<canvas>` and `role=img` | Not collected. Canvas is only reachable by selector and only through visual assertions. |
| headings, landmarks, tables, lists, images | Not catalogued; reading is `innerText` only. |
| `iframe` host elements | The frame's contents are collected, but the host element (to scroll/focus/replace) is not. |
| ARIA state | `aria-checked`, `aria-expanded`, `aria-pressed`, `aria-selected`, `aria-current`, `aria-required`, `aria-invalid`, `aria-disabled` are absent. The catalog's `checked` is `!!el.checked` (native input only), `disabled` is `!!el.disabled` (no `aria-disabled`, no fieldset inheritance). A custom `role=switch` always looks unchecked. |
| form constraints | `required`, `readonly`, `maxlength`, `pattern`, `autocomplete` are not exposed (autocomplete is read only to decide secrecy, then discarded). |
| geometry / viewport state | No `bbox`. `visible` is CSS box only (`rect.width/height > 0`, `visibility`, `display`; no opacity, no `aria-hidden`, no viewport intersection — `browser_page.py:1810-1812`). A button 300 px below the fold is `visible: true`, so the model cannot prioritise what is on screen. `DESCRIBE_SELECTOR_JS` computes `in_viewport` and `covered_by`, but only for failure diagnosis (`browser_page.py:99-158`), never for the catalog. |
| element text beyond 120 chars | `name` is sliced to 120, `value` to 200 (`browser_page.py:1805-1808, 1817`). |

**Accessible-name precedence is wrong and has a security consequence.** The
expression is `innerText || value || aria-label || placeholder || title`. An
icon button rendered as `<button aria-label="Delete account">×</button>` is
named `"×"`. `classify_risk()` (`browser_agent.py:302-308`) matches only
`name` and `href` (`:722-724`, `:840`), so the button is classified safe and
does **not** require `approve=true`. The P0 tranche hardened ref identity but
left the risk classifier reading the poisoned name. This is a live
prompt-injection bypass, not a cosmetic naming issue.

### 1.3 Iframes and shadow DOM

- Frames: `_snapshot_frames()` caps at `MAX_FRAMES = 12` and evaluates each
  frame **sequentially** (`browser_page.py:1101-1137`). A frame that throws is
  recorded as `{"i","url","error":true}`; its contents are absent. Frames
  beyond 12 are dropped with no flag.
- Budget starvation: each frame's `SNAPSHOT_JS` can return up to
  `MAX_ELEMENTS = 200`; `_snapshot_frames` appends the whole frame list and
  only then checks `count >= MAX_ELEMENTS` (`:1133`). If frame 0 has 150
  elements and the payment iframe has 200, `count` becomes 350 and the loop
  breaks; `_read_state` then slices to 200 (`browser_agent.py:704`), silently
  cutting most of the iframe. Conversely, a 200-element host page means
  **no later frame is scanned at all**. The global budget is not actually
  global.
- The per-frame `truncated` flag is computed (`browser_page.py:1837`) but
  `_read_state()` never copies it into the returned state
  (`browser_agent.py:729-738`), so the agent cannot know the catalog was
  capped.
- Shadow DOM: `SNAPSHOT_JS` descends into `el.shadowRoot` (`:1791, :1830`) —
  **open roots only**. Closed roots are unreachable (expected for CSS-based
  engines). `clear()` (`:1785-1792`) and `DESCRIBE_REF_JS` (`:1845-1858`) also
  recurse through open roots, so refs inside open roots work. But assertion
  probes use `document.querySelector` and do **not** pierce shadow roots (see
  §3.3), so a shadow-DOM control can be clicked yet not asserted on.
- Frame indices are unstable: `_ref_frames` maps ref → index in
  `page.frames` (`browser_page.py:1112-1126`), and `_target_frame()` looks that
  index up in the *current* frame list, falling back to the main page if it is
  out of range (`:1084-1092`). Adding/removing an ad frame between snapshot and
  action can dispatch into the wrong frame or the main document. The
  `describe_ref` check usually catches this (fail-closed), at the cost of a
  refused action and another snapshot.

### 1.4 Virtualized lists, canvas, PDFs

- Virtualized lists: only rendered rows exist in the DOM at snapshot time.
  There is no scroll action addressed by ref, no scroll-until-text, no row
  reconciliation. `wheel` requires explicit `x/y` coordinates
  (`browser_step_actions.py:115-121`), and `act` cannot dispatch it at all.
  A 1,000-row grid is permanently the first ~20 rows.
- Canvas/WebGL: not catalogued. `assert_canvas` measures a clipped screenshot
  (`browser_assertions.py:420-508`) but there is no way to *operate* a
  canvas-only app: pointer gestures are flow-only, require `approve=true`, and
  must be described with hardcoded coordinates or a CSS selector.
- PDFs: there is no PDF path in the agent session. Navigating to a PDF opens
  Chromium's viewer; `document.body.innerText` is empty and the catalog is
  empty. `backend/modules/pdf.py` is wired only to `/webdata`, not to
  `browser_agent`/`browser_page`/`browser_step_actions`. A "read this PDF"
  task needs `download` + external parsing, which the engine does not do.

### 1.5 Token footprint and truncation

The full state is a JSON object with 12 fields per element plus 4,000 chars of
text. Measured by reconstructing the exact `_read_state` shape:

| Observation | Bytes | ~Tokens (`len//4`) |
|---|---:|---:|
| 200 elements with hrefs + 4,000-char text | 45,981 | **11,495** |
| 200 elements, no hrefs (typical button/input page) | 34,289 | 8,572 |
| 4,000-char page text alone | 4,000 | 1,000 |
| `ax_tree_text()` for 200 elements (approx. 55 chars/line) | ~11,000 | ~2,750 |
| `compact=true`, 60 rows × ref/role/name (~53 chars/row) | ~3,200 | ~800 |
| MCP full renderer: 25 elements + 600 chars (approx.) | ~2,400 | ~600 |
| `browser_task` prompt per step: 60 elements + 1,500 chars (approx.) | ~5,700 | ~1,400 |

Truncation behaviour:

- `MAX_ELEMENTS = 200` (`browser_page.py:51`), `MAX_TEXT_CHARS = 4000`
  (`:54`), duplicated in `browser_agent.py:68`.
- `MAX_TEXT_CHARS` is a hard slice of `document.body.innerText` after the
  whole text has been materialised (`browser_page.py:1838`). Content beyond
  4,000 chars is not merely hidden from the model: it is invisible to
  `assert_text`, `assert_visible` fallback, and `assert_count` (see §3.3).
- The element cap is **silent** at the session API: the raw `truncated` flag is
  dropped by `_read_state` (`browser_agent.py:729-738`), and the MCP
  non-compact renderer prints "… and N more" but offers no paging/offset.
- `MAX_OBSERVE_ROWS = 60`, `MAX_OBSERVE_TEXT = 600`,
  `MAX_OBSERVE_MATCHES = 12` (`browser_debug.py:403-405`). `max_tokens` is a
  hard ceiling with a bug (§6, P0-2).
- `MAX_TELEMETRY = 100` for console, request and response buffers
  (`browser_page.py:53`); `MAX_ASSERT_TEXT = 2000`
  (`browser_agent.py:80`); `MAX_STEPS = 200` receipts (`:67`).
- The MCP full renderer (`mcp_tools/browser_sessions.py:155-162`) shows only
  the first 25 elements, drops `visible`/`disabled`/`checked`/`href`, and
  truncates text to 600 chars. A caller cannot enumerate 26–200 without
  switching to `compact=true` with a query; there is no offset/page parameter.

### 1.6 Screenshot and vision path

There is a screenshot layer, and the agent loop does not use it.

- Adapter: `screenshot()` returns base64 PNG (`browser_page.py:1754-1758`);
  `screenshot_clip()` returns a clipped PNG plus geometry (`:1547-1566`);
  `screencast_jpeg()` / `start_screencast()` are the live-view sources
  (`:969-1060`).
- HTTP: `GET /browser/sessions/{id}/screenshot` (`routes/browser_sessions.py:656-667`)
  and `GET /frame` (`:728-734`); `POST /{id}/stream` pushes frames.
- Flow: a `screenshot` step puts the full base64 into the step result
  (`browser_agent.py:1693-1698`, `:1407`), and every failed diagnosable step
  pays for a screenshot whose base64 is then popped and discarded
  (`browser_agent.py:1871-1879`, `:1426-1432`).
- No model ever sees the image in the agent loop. `browser_task` builds a
  text-only prompt from `state["elements"][:60]` and `state["text"][:1500]`
  (`builtin_tools.py:483-504`). The MCP flow renderers ignore
  `screenshot_base64` (`mcp_tools/browser_testing.py:16-92`;
  `builtin_tools.py:581-592`). `backend/mcp_tools/vision.py` exposes
  `visual_grounding`/`analyze_screenshot`, but they are separate one-shot
  routes, return selectors/descriptions that are not merged into the session
  catalog, and `browser_task` never calls them.
- Net: there is **no closed screenshot → model → coordinate action loop**, no
  Set-of-Mark / numbered-overlay grounding, and no vision fallback for canvas,
  PDF, or closed shadow DOM. The image path exists for humans and for
  `assert_canvas`, not for agent perception.

### 1.7 Perception verdict

Bounded and fast for simple HTML; structurally blind to modern component
libraries, ARIA state, normal form labels, canvas/PDF, and virtualized content.
The single highest-leverage change is to replace the name/role computation with
a real accessible-name + AX-state projection (or Playwright's `aria_snapshot`
on Chromium) while keeping the ref dispatcher.

---

## 2. Action and session surface

### 2.1 How many actions are actually reachable

`_ACT_ACTIONS` nominally lists seven (`browser_agent.py:92`):
`click, type, upload, drag, wheel, dblclick, set_range`. Only **three** are
executable through `act()`:

- `click` → adapter click (`:854-861`)
- `type` → adapter `fill` (`:873-874`)
- `upload` → `upload_files()` (`:798-802`)

The pointer verbs are dead in `act`: with a ref they hit
`target_required` (`:862-872`); with only a selector they are routed to
`act_selector`, which accepts only click/type (`:914-923`). They work only
through `run_flow`/`act_many` → `run_pointer_step`
(`browser_step_actions.py:56-183`).

The flow runner reaches roughly 30 actions: navigate, reload, back, forward,
dialog, click, type, press, hover, select, check, uncheck, drag, wheel, mouse,
click_at, dblclick, set_range, api/http/request, upload/attach_file/
set_input_files, download, expect_download/assert_download, evaluate, wait/
wait_for, screenshot, and the assertion kinds
(`browser_step_actions.py`, `browser_agent.py:1631-1711`,
`browser_assertions.py:221-347`).

MCP surface:

- `browser_session_act` documents and passes only click/type/upload
  (`mcp_tools/browser_sessions.py:176-208`). No selector, timeout, chooser, or
  hover/select/check.
- `browser_session_act_batch` can carry any flow step (`:211-254`), so the
  remaining vocabulary is reachable in a batch — but not as one primitive per
  call, and `act_many` forwards no timeout (`browser_agent.py:1070-1078`), so
  each click in the batch can wait 120 s.
- `browser_session_open` takes only `allow_domains`, `require_approval`,
  `network_mode` (`mcp_tools/browser_sessions.py:14-37`): no start URL, no
  storage state, no viewport/device, no permissions. There is **no MCP
  navigate tool** for a persistent session. The only way to load a URL is
  `browser_session_run` with a `navigate` step. `open` + `act` is a dead end.

### 2.2 Missing actions

| Capability | Status | Evidence |
|---|---|---|
| Tabs: list/new/close/switch | **Missing** | No `context.pages` usage; `PlaywrightPage` wraps one page (`browser_page.py:329`). |
| Popups / `target=_blank` / OAuth windows | **Missing** | No `page.on("popup")`, no `context.on("page")`, no `expect_popup` anywhere in `backend/modules`. |
| Back/forward/reload as primitives | Flow only; not in `act`/MCP act | `browser_step_actions.py:46-52`; `browser_page.py:1745-1752` |
| Dialogs (alert/confirm/prompt/beforeunload) | Yes, one-shot, default dismiss | `browser_page.py:386-412`; `browser_agent.py:977-988`; telemetry records every dialog |
| Press/select/check/hover as primitives | Flow only | Not in `_ACT_ACTIONS` (`browser_agent.py:92`). |
| Typing as keystrokes | Missing | `type` is `locator.fill()` (`browser_page.py:1142-1145`): one `input` event, no keydown/keyup; masked inputs, OTP boxes, credit-card formatting and autocomplete widgets often need keystrokes. No `press_sequentially`, no `insert_text`. |
| Key chords | Yes via `press` key string (`Control+A`) | `browser_page.py:1726-1730`; but not via `act`. |
| Key down/up held across steps | Missing | Only mouse has down/move/up (`browser_page.py:1403-1438`). |
| Focus / blur | Missing | `focused_ref()` is read-only (`browser_page.py:956-967`); no focus action. |
| Scroll page / scroll container / scroll into view | Missing | Only `mouse.wheel(x,y,dx,dy)` (`browser_page.py:1392-1401`), flow-only and coordinate-based. |
| Select by label/index | Value only | `select_option(ref, value)` (`browser_page.py:1735-1738`). |
| Custom checkbox/radio/switch (`role=checkbox`) | Broken | `check()` calls `set_checked`, which only accepts native checkbox/radio (`browser_page.py:1740-1743`); ARIA widgets fail. |
| Drag-and-drop element→element / `dataTransfer` | Partial | `mouse_drag` and `drag_selector` produce a real mouse movement (`browser_page.py:1357-1452`); no `locator.drag_to`, no HTML5 DnD event synthesis. |
| File chooser opened by a plain click | Unhandled | Only the `upload` step with `chooser=true` arms `expect_file_chooser` (`browser_page.py:1172-1180`). |
| Downloads started by a plain click / async export | Unobservable | `expect_download` reads `_last_download`, which only a prior `download` step sets (`browser_step_actions.py:537-559`); no `page.on("download")` queue. |
| Permissions / geolocation / notifications / clipboard | Context-creation only | `permissions` is a pass-through context key (`browser_context_options.py:45`); no `grant_permissions`, no runtime grant, not exposed by the MCP open. |
| Print / save as PDF | Missing | `page.pdf()` is not called anywhere. |
| Clipboard read/write | Only via `evaluate` + permissions | No action. |
| HTTP auth / mTLS | Context pass-through only | `http_credentials`, `client_certificates` (`browser_context_options.py:45-46`); not exposed by the MCP open. |
| Network response bodies | Not captured | Request bodies are also structurally broken (§3.3). |
| WebSocket message observation | Missing | The policy sees open/close and forwards frames, but does not record messages (`browser_page.py:621-657`). |
| Storage-state export / persistent profile | Missing | See §2.4. |

### 2.3 Can a real OAuth/login/checkout flow complete?

**Password login on one allowlisted origin: sometimes.** `browser_test_flow`
with `approve=true` can click/type/press/wait/assert. It fails when the input
has only a `<label for>` (no placeholder/aria-label), and `press` must be
expressed as a flow step, not an `act`. `browser_task` (the autonomous loop)
cannot press Enter, so it can only submit by clicking a visible submit button.

**OAuth / SSO: no.** Three independent blockers:

1. No popup/tab adoption (above). Clicking "Sign in with Google" opens a
   window the session never sees; `page.url` does not change, so the action is
   reported `ok` and the agent continues on the old page.
2. Cross-domain redirects are reverted. `navigate()` and `_settle_navigation()`
   require the landing host to be in `allow_domains`
   (`browser_agent.py:539-598, 898-912`); `host_matches_allowlist` rejects `*`
   (`browser_debug.py:45-54`). Any hop to `accounts.google.com` or an IdP is
   sent to `about:blank` and raises `blocked_domain`.
3. `browser_task` opens with `allow_domains=[host]` only
   (`builtin_tools.py:473-479`), so even listing the IdP manually is not
   possible through that tool.

**Checkout: partial.** A same-origin form with a test card can be filled
(`type` is plaintext; no vault/secret injection) and a `pay`/`checkout`
button is gated by `RISKY_PATTERNS`. Stripe Elements in a same-page iframe is
catalogued only if the host frame did not consume the 200-element budget
(§1.3) and the iframe is within the first 12 frames. Redirect-based 3-D
Secure goes to a bank domain and is reverted; popup-based 3-D Secure is
invisible. So "click pay and assert the confirmation" is feasible only for a
no-3DS, same-page payment form.

**A real login cannot be reused.** `run_test`/`browser_task` always close the
ephemeral context (`browser_agent_service.py:178, 292-293`;
`builtin_tools.py:573-578`), and the close path never exports `storage_state`
(`browser_agent_service.py:408-454`). Every task re-authenticates.
`storage_state` can be injected into `browser_test_flow`
(`mcp_tools/browser_testing.py:169`) but not into `browser_session_open`, so
the workaround exists only for the one-shot flow tool.

**Secrets:** there is no browser-side secret handle. `vault_get` exists as a
separate agent tool (`builtin_tools.py:131-139, 711-718`), so the model can
fetch a credential and then pass it as a `type` argument — meaning the secret
still passes through the model and the tool-call payload. Output-side masking
(the P0 tranche) does not solve input-side secret handling.

### 2.4 Session persistence

`BrowserAgentService.open()` always creates `SessionMode.EPHEMERAL`
(`browser_agent_service.py:177-180`). `BrowserSession.save_state()` exists but
only for `PERSISTENT` mode (`browser.py:565-567`) and the agent never uses that
mode. There is no `storage_state()` export on the agent service, no
`storage_state_path` input (only the codegen import route reads one,
`routes/browser_sessions.py:509-527`), and no profile directory. Cookie/local
storage from a login is destroyed with the context.

### 2.5 Action/session verdict

The flow DSL is broad enough for scripted QA. The *agent-facing primitive*
surface is too thin, has no tabs/popups, no keystroke typing, no focus/scroll
by ref, no persistence, and no secret injection. The gap to a 2026 browser
agent is not the number of assertion kinds; it is the missing session and
interaction model around them.

---

## 3. Reliability

### 3.1 Auto-wait and settling

Playwright's actionability checks (visible, stable, enabled,
receives-events, scroll-into-view) do the heavy lifting for `click`, `fill`,
`hover`, `select` and `set_checked`. That part is solid when the action is
reached.

What the engine adds after an action is thin:

- `_settle_navigation()` compares `page.current_url()` before/after
  (`browser_agent.py:898-912`). A same-URL SPA mutation gets **no wait**.
- `settle_ms` is only consulted for `navigate`, `reload`, `back` and `forward`
  (`browser_step_actions.py:42-43, 50-51`). It is **ignored for click, type,
  press, select, check, hover, evaluate, upload and download**. The option the
  docs present as a settle knob does nothing for the actions that need it.
- `network_idle=True` runs after a step has already passed and after that
  step's own `_read_state()`/cause attribution
  (`browser_agent.py:1452-1453`, after `_run_step` at `:1401-1407`). It delays
  the next step, so it can help a following assertion; it cannot make the
  observation taken by the step that just ran fresh.
- `_wait_network_quiet()` polls `performance.getEntriesByType('resource').length`
  every 100 ms and treats a *non-changing count* as quiet
  (`browser_agent.py:2060-2081`). The resource count is monotonic and never
  decreases, so an app that fetches periodically (analytics, polling, HMR)
  always burns the full timeout; a single long in-flight request looks
  "quiet" because the count did not change.
- `freeze_animations` injects a `<style>` into the current document with
  `add_style_tag` (`browser_page.py:805-806`), called at flow start
  (`browser_agent.py:1378-1382`). The first `navigate` destroys it.
  `run_test` prepends a navigate when the flow has none
  (`browser_agent_service.py:281-282`), so almost every flow starts by
  destroying it.
- `clock` and `throttle` are installed and never uninstalled
  (`browser_agent.py:1361-1371`). A frozen clock or offline profile leaks into
  the next flow on the same session.
- `forbid_evaluate` and `settle_ms` are sticky session fields
  (`browser_agent.py:428, 1351-1352`); a later `act_many` inherits them.

**Actions have no postconditions.** `act` records `ok` after dispatch without
checking the effect (`browser_agent.py:877-896`): `type` does not read the
value back, `check` does not read `checked`, `select` does not read the
selection, `press` does not check that anything happened, and `upload` does not
verify the file was attached. Only `download` verifies bytes/digest
(`browser_step_actions.py:564-617`). A page that silently ignores a click or
resets an input is reported as a successful step.

### 3.2 Stale-ref failure and recovery

The P0 tranche made a stale ref **fail closed** instead of silently
rebinding: `snapshot()` clears every `data-jambu-ref` before reissuing
(`browser_page.py:1782-1792`), and `act()` calls `describe_ref()` immediately
before dispatch (`browser_agent.py:808-839`).

What remains:

- **No automatic recovery.** `DEFAULT_REOBSERVE_BUDGET = 3`
  (`browser_agent.py:88`) is dead code; nothing re-observes and retries on
  `unknown_ref`/`stale_ref`. The agent must pay a full snapshot round trip.
- **Identity is tag + exact name only** (`browser_agent.py:830-839`). A page
  can move a ref onto a different element with the same tag and name (two
  "Pay" buttons, two "Delete" links, a re-rendered row) and the check passes.
  `role`, `type`, `href` and a DOM path are not compared. The catalog href
  guard uses the *snapshot* href (`:600-614`), not the live one.
- **False positives on dynamic labels.** A button whose name includes a
  counter ("Inbox (3)") legitimately changes between snapshot and click; the
  action is refused as `stale_ref`. A stable element handle or a
  role+DOM-path identity would avoid this.
- The ref attribute remains a normal DOM attribute (`data-jambu-ref="@eN"`),
  so a hostile page can observe it, forge a duplicate and win the non-strict
  CSS lookup. The identity check only requires the forged node to share tag and
  name. A per-session random attribute name or snapshot-bound element handles
  would close this.
- `_ref_frames` is keyed by frame index, which shifts when frames are added or
  removed (`browser_page.py:1084-1092`).

### 3.3 Assertions: single-shot, DOM-only, text-truncated

This is the largest practical reliability gap for modern SPAs.

- `_run_step` for `assert_*` calls `_read_state()` once and
  `evaluate_assert()` once (`browser_agent.py:1700-1709`). There is no poll,
  retry, backoff or `toPass` equivalent. If the UI updates 100 ms later, the
  assertion fails.
- `wait` is a separate manual step; there is no combined "assert eventually".
- `assert_selector()` dispatches to adapter probes implemented with
  `document.querySelector` (`browser_assertions.py:551-588`;
  `browser_page.py:1663-1706`). Therefore:
  - Playwright engine selectors (`text=`, `role=`, `:has-text`) fail.
  - `internal:role=…` from `_role_selector()` (`browser_assertions.py:369-381`)
    fails at runtime — the advertised `role`+`name` assertion path is not
    executable.
  - `nth=` / `within=` chaining produced by `_narrow_selector()`
    (`:384-412`) is not valid CSS and fails.
  - XPath assertions fail: only the Playwright dispatch paths
    (click/fill/wait/hover/select/check/diagnosis) translate `//` to
    `xpath=`; the DOM-probe assertions do not.
  - Shadow DOM and iframe content are not searched at all.
  These failures arrive as `harness_error`/`inconclusive`, not as clean
  assertion failures. The fake test adapter implements the probes as dict
  lookups (`tests/test_browser_flow.py:247-263`), so the suite does not see it.
- Text fallbacks are page-substring checks over the 4,000-char
  `state["text"]` (`browser_assertions.py:281-306`). `assert_visible
  target="Total"` passes if "Total" appears anywhere — a different component
  or a footer. The inverse is a false failure. Text beyond 4,000 chars is
  unassertable.
- `assert_count` with `target` counts catalog elements whose *name* contains
  the string (`:316-323`), not DOM occurrences; elements past 200 are
  invisible.
- `assert_request_body` / `assert_request_status` are structurally broken on a
  real page: the body-capture listener is only attached if
  `_capture_request_bodies` is already true at construction
  (`browser_page.py:331, 368-369`), while `enable_request_capture()` only
  flips the flag (`:500-508`). Assertions enable it at assertion time
  (`browser_assertions.py:771`), long after the request happened.
- `assert_screenshot` accepts `masks` (`browser_assertions.py:522-531`) but
  `diff_screenshot()` never reads the parameter (`browser_page.py:1598-1648`).
  The documented masking feature does nothing.
- `screenshot_clip` clamps an off-screen box into the viewport instead of
  scrolling it into view (`browser_page.py:1582-1590`). A canvas at y=2000 in
  a 900 px viewport is captured at y=500 — a different part of the page — and
  the visual assertion measures unrelated pixels.

### 3.4 Navigation detection and the allowlist boundary

`navigate()` validates before the request and re-checks after
(`browser_agent.py:641-675`). `_settle_navigation()` re-checks after
`act`/`act_selector` (`:898-912`). That is where the uniformity ends:

- `press`, `select`, `check`, `hover`, `evaluate`, `dblclick`, `drag`,
  `upload` and `download` do **not** call `_settle_navigation`. Pressing Enter
  in a search box is the canonical navigation trigger and has no post-check
  (`browser_step_actions.py:323-342`); `evaluate` can do
  `location.href='https://evil'` and `_read_state()` simply adopts the new URL
  (`browser_agent.py:1660-1686`).
- `back`, `forward` and `reload` (`browser_step_actions.py:46-52`) do not check
  the landing host at all. History traversal can restore a document from
  BFCache without a network request, so the `NetworkPolicy` route is not a
  substitute for a post-navigation check.
- In the `navigate()` revert path, `last_url` is left pointing at the
  **disallowed** URL after the page is moved to `about:blank`
  (`browser_agent.py:660-672`). The next action computes `before_url` from the
  evil URL, sees `about:blank`, fails the check, reverts again, and raises a
  spurious `blocked_domain`. `_settle_navigation` does set
  `last_url="about:blank"` (`:905`); `navigate()` does not.
- A click that navigates to `blob:` or `data:` (generated PDF, preview,
  download) has no host, so `_url_allowed_after_nav()` returns false and the
  page is reset (`browser_agent.py:539-553`).
- `navigate()` emits `nav:networkidle` immediately after `domcontentloaded`
  without waiting for network idle (`browser_agent.py:658`), so the event bus
  reports something that did not happen.
- `goto` uses `domcontentloaded` and then snapshots immediately
  (`browser_page.py:920-921`; `browser_agent.py:653-658`). On a client-rendered
  app the first snapshot often sees an empty root; there is no
  "wait for app mount" step unless the flow author adds one. `browser_task`
  does not.

### 3.5 Popups, tabs, iframe navigation

There is no popup/tab model anywhere in the engine path:

- No `page.on("popup")`, no `context.on("page")`, no `context.pages` indexing.
- `_settle_navigation()` reads only `page.url`; an iframe navigation or a
  popup navigation is invisible.
- A `target=_blank` click returns "ok", leaves `last_url` unchanged and the
  agent operates on the old page. This is worse than a failure because the
  report says the action succeeded.

### 3.6 Crash recovery

No `page.on("crash")`, `page.on("close")`, `context.on("close")` or
`browser.on("disconnected")` listener is registered
(`browser_page.py:354-384`). There is no health flag, no page/context
recreation, no reconnect. A renderer crash surfaces as a Playwright
`TargetClosedError` on the next call; `run_flow` classifies it as
`harness_error`/`inconclusive` and the session stays in the registry until TTL.
`_safe_state()` swallows snapshot errors and returns an empty page
(`browser_agent.py:1302-1306`), so a crashed page can be reported as a normal,
if empty, final state.

### 3.7 Timeouts

| Call | Effective timeout | Evidence |
|---|---:|---|
| `act` click/type with no `timeout` | **120,000 ms** | `_step_timeout_ms(None)` returns `MAX_STEP_TIMEOUT_MS` (`browser_agent.py:957-973`), passed at `:797, :861` |
| Every flow click/type with no `timeout` | **120,000 ms** | `run_interaction` calls `_step_timeout_ms(step.get("timeout"))` (`browser_step_actions.py:296, 305`) |
| `act_many` click/type | **120,000 ms each** | `act_many` forwards no timeout (`browser_agent.py:1070-1078`) |
| `press` / `hover` / `select` / `check` | 10,000 ms, **step timeout ignored** | adapter hardcodes `timeout=10000` (`browser_page.py:1726-1743`); `_call_optional` trims the unsupported `timeout_ms` (`browser_agent.py:1227-1253`) |
| `wait` with `timeout` unset | 5,000 ms | `DEFAULT_STEP_TIMEOUT_MS` (`browser_agent.py:1637`) |
| `wait` with `"timeout": 0` | **infinite** | raw `0` is passed to Playwright (`browser_agent.py:1637, 1743-1799`), which treats 0 as "no timeout"; `_step_timeout_ms`'s 0→1 clamp is **not** applied here |
| `goto` / reload / back / forward | 20,000 ms | `browser_page.py:920-921, 1745-1752` |
| `download` / `api` | 15,000 ms | `browser_step_actions.py:490, 425` |
| HTTP `POST /browser/sessions/{id}/act`, `.../act_batch`, `.../run`, `GET .../snapshot` | **30,000 ms** | `backend/engine.py:369-380`; these paths are not in `exclude_paths` |

The 120 s default is asserted by a test
(`tests/test_browser_capabilities.py:363`, `test_timeout_is_clamped`), so
changing it requires changing the test. The 30 s HTTP cap is worse: a
single slow click can still be running server-side when the client receives a
504; the caller cannot know whether the action happened.
`/browser/sessions/run` and `/browser/sessions/matrix` are excluded from the
cap; the session-scoped equivalents are not.

### 3.8 Session reaper

There are two independent reapers with different clocks:

1. `BrowserAgentService._prune()` (`browser_agent_service.py:58-75`) runs only
   on `open()`, `get()` and `list()`, so an idle session with no traffic is
   never reaped. It closes the context via
   `asyncio.get_event_loop().create_task(...)` without awaiting, and if there
   is no running loop the task never executes (context leak). It pops the
   artifacts dict and never stops a trace, so a reaped session loses its
   `trace.zip`/HAR/video.
2. `BrowserManager.reap_idle()` runs at the start of **every**
   `get_session()` (`browser.py:690-692, 716-732`) against
   `BrowserSession._last_activity`. `BrowserAgentSession.touch()` updates the
   agent's own `last_activity`, **not** the underlying session's
   (`browser_agent.py:440-442`). Therefore:

> An agent session older than the 5-minute manager TTL is closed by the next
> unrelated `open()`, even if it has been snapshotting and clicking the whole
> time. The victim's next call fails with a closed-target error.

The manager's cap is 5 while the service's cap is 4 (`browser.py:666-671`;
`browser_agent.py:50`), and at its cap the manager evicts the oldest
*ephemeral* session (`browser.py:809-817`) — which is every agent session.

### 3.9 Concurrency

There is no per-session lock. The session mutates `catalog`, `last_url`,
`_settle_ms`, `_forbid_evaluate`, `_last_api`, `_last_download`, `recording`,
`recorded_steps`, and the adapter mutates `_ref_frames`, `_dialog_policy`,
`_network_rules`, `_console_owner` and `_step_console`
(`browser_agent.py:417-436`; `browser_page.py:336-384, 1062-1092`).

The worst interleaving is a read mutating the action space: a concurrent
`snapshot()` clears every `data-jambu-ref` (`browser_page.py:1785-1792`) and
replaces `catalog`; an in-flight `act()` has already resolved `@e3` and then
dispatches `[data-jambu-ref="@e3"]` after the renumber. The `describe_ref`
check narrows the window but does not close it (it too is a separate
evaluate). Two concurrent flows also overwrite each other's `network` rules
(`setup_network`, `:576-584`). The `open()` cap check and insert are separated
by several `await`s (`browser_agent_service.py:88` vs `:219`), so two
concurrent opens can exceed `MAX_SESSIONS`. `close()` does not wait for an
in-flight action.

---

## 4. Performance

### 4.1 Snapshot cost

Per snapshot, per frame:

1. `clear()` walks `root.querySelectorAll('*')` and every open shadow root
   once to remove stale refs (`browser_page.py:1785-1792`).
2. `walk()` walks `root.querySelectorAll('*')` again to collect
   (`:1824-1834`).
3. For each collected element: `getBoundingClientRect()` and
   `getComputedStyle()` (`:1809-1812`) — a forced layout/style read.
4. `document.body.innerText` materialises the **entire** rendered text before
   slicing to 4,000 chars (`:1838`).
5. Only then does the engine scrub up to 200 × {name, href, value} through
   `sanitize_untrusted` + every PII regex (`browser_agent.py:696-738`).

There is no node budget: a 50k-node page pays both full traversals even though
only 200 elements are collected. Frames are evaluated sequentially, up to 12,
so an ad-heavy page multiplies the wall time. `innerText` on a large grid or
editor is the single most expensive call in the path.

A 30-step flow with `observe=True` (the default) pays this **after every
interaction, wait and assertion** (`browser_step_actions.py:306, 316, 336,
350, 369, 389`; `browser_agent.py:1690, 1701`), i.e. ~30 full snapshots.
`_attribute()` then diffs two 200-element catalogs per step. The flow's
external token cost is small; the browser wall-clock cost is not.

### 4.2 Token cost

See the table in §1.5. The important points:

- The default HTTP `/snapshot` payload is ~9–11k tokens for a 200-element
  page. The MCP renderer is ~0.6k only because it silently drops 175 elements
  and 85% of the text; there is no way to retrieve the rest without a compact
  query or a fresh snapshot.
- `browser_task` pays ~1.4k tokens of prompt per step (default 8 steps,
  capped at 12; `builtin_tools.py:460-464`), plus one LLM round trip per step
  (`builtin_tools.py:483-504`).
- `compact=true` is good (~0.8k tokens / 60 rows) but opt-in. The native
  agent loop does not use it.
- `estimate_tokens(report)` serialises the whole report, including base64
  screenshots, on every flow (`browser_agent.py:1529`), so the "tokens" metric
  is wrong for any flow with a screenshot and the savings ledger
  (`browser_flow.py:49-73`) collapses toward zero (it clamps at zero, so it
  understates the real cost rather than reporting a negative).

### 4.3 Screenshot cost

- Screenshots are PNG by default (`browser_page.py:1754-1758`) at the
  context's `device_scale_factor`, which defaults to **2**
  (`browser_context_options.py:31-36, 236`). A 1440×900 viewport is captured
  at 2880×1800 pixels.
- A `screenshot` step embeds the full base64 in the flow result
  (`browser_agent.py:1407, 1693-1698`); a full-page shot of a long page is
  multi-megabyte and not written to the artifact directory.
- Every failed diagnosable step captures a screenshot, then pops the base64
  and keeps only the byte count (`browser_agent.py:1871-1879, 1426-1432`).
  The capture cost is paid; the evidence is discarded.
- `screencast_jpeg()` creates and detaches a CDP session per frame
  (`browser_page.py:969-995`); the screencast push path is better but a
  single `_screencast_session` is shared by all viewers, so a second viewer
  or `stop_screencast()` kills the first (`:997-1060`).

### 4.4 Per-call overhead

- Every `act`: catalog lookup + `describe_ref` (one `frame.evaluate`) +
  Playwright action + `current_url` (one round trip) + SHA-256 receipt +
  scrub. Two to four browser round trips for a click.
- Every `_call_optional`: `inspect.signature()` per call
  (`browser_agent.py:1227-1253`), and for `press`/`hover`/`select`/`check`
  a `TypeError` is raised and caught on every call because the adapter does
  not accept `timeout_ms` — an exception as normal control flow.
- Every `run_flow` step copies the telemetry lists and the catalog
  (`browser_agent.py:1392-1394`) and diffs 200 elements (`:1583`); with
  `observe=True` it also snapshots.
- Every request: `asyncio.to_thread(NetworkPolicy.decide, ...)`
  (`browser_page.py:589-597`) with an uncached `socket.getaddrinfo`
  (`browser_debug.py:102-105, 224-237`). A 300-resource page performs up to
  300 DNS lookups and 300 thread-pool hops, serialising on the default
  executor under load.
- `goto` is 20 s, `domcontentloaded` only; no warm-up, no context pool.

### 4.5 Context reuse and memory

- The Chromium **process** is shared (`browser.py:326-342`); contexts and
  pages are not. `run_test` opens/closes a context per call
  (`browser_agent_service.py:271-293`), so every one-shot flow pays context
  creation + fingerprint generation.
- `MAX_SESSIONS = 4` (`browser_agent.py:50`) is global and racy; `run_matrix`
  competes with live sessions for the same slots (`browser_agent_service.py:342`).
- Buffers are bounded: 100 console/request/response entries
  (`browser_page.py:53, 240-315`), 100 captured request bodies up to 64 KiB
  each when body capture is enabled (`:57, 513-555`) → worst case ~6.4 MiB per
  session; 200 receipts (`browser_agent.py:527-528`); 100 console entries per
  step.
- Unbounded: `_source_maps` per session (`browser_agent.py:420, 1615-1629`);
  `http_request` parses the entire response body into `json` and keeps it
  (`browser_page.py:759-764`); the flow report holds every screenshot base64;
  an `evaluate` result can be arbitrarily large before `MAX_ASSERT_TEXT`
  slices the string (`browser_agent.py:1683-1684`).

### 4.6 Blocking work on the event loop

- `compact_observation`'s `max_tokens` loop is synchronous and can spin
  forever (§6 P0-2) — it blocks the entire engine, not just one session.
- `decode_png` / `analyze_png` / `diff_png` are pure-Python per-pixel loops
  (`browser_assertions.py:27-149`). At 2880×1800 that is 5.18M pixels per
  image, 10.4M for a diff, on the event loop. A single `assert_canvas` or
  `assert_screenshot` can block every other route for seconds.
- `_verify_download(contains=…)` reads the whole file into memory
  (`browser_step_actions.py:603-607`); a large export can OOM.
- `_store_download` hashes the first 5 MiB synchronously
  (`browser_page.py:1216-1223`).
- `estimate_tokens(report)` serialises the full report including base64
  (`browser_agent.py:1529`).
- `_get_source_map` `json.loads` a potentially huge `.map` with no size cap
  (`browser_agent.py:1615-1629`).
- `SNAPSHOT_JS` itself blocks the **page's** main thread (not the engine's),
  which can make the next action time out on a heavy page.

### 4.7 Performance verdict

Good bones — shared Chromium, bounded telemetry, a compact projector. The
costs that matter are the per-step full snapshot (clear + walk + innerText +
PII scrub), the per-request DNS/thread hop, the pure-Python image math, and the
base64 screenshots in reports. All are fixable without an architectural
rewrite.

---

## 5. Test coverage: fakes vs a real browser

Only **one** browser test file launches Chromium:
`tests/test_browser_diagnosis.py:40-87` (real `chromium.launch()`), and it
tests only `DESCRIBE_SELECTOR_JS` and `SUGGEST_SELECTORS_JS` — not the
snapshot, refs, actions, frames, dialogs, uploads, downloads or sessions.

Everything else is a scripted adapter or a fake service:

| Area | Test file | Real browser? |
|---|---|---|
| Snapshot, refs, shadow DOM, iframes | `test_browser_agent.py`, `test_browser_capabilities.py` | No — `ScriptedPage`/`FlowPage` dict catalogs |
| Click/type/press/select/check/hover/drag | `test_browser_flow.py`, `test_browser_capabilities.py` | No |
| Upload/download | `test_browser_flow.py:618-760` | No — fake methods append to lists |
| Dialogs | `test_browser_flow.py:536-617` | No |
| Selector diagnosis | `test_browser_diagnosis.py` | **Yes** |
| Determinism (clock/throttle/coverage) | `test_browser_determinism.py` | No — fakes/pure arithmetic |
| WebSocket routing | `test_browser_websocket.py` | No — `FakePageRoute`/`FakeServerRoute` |
| Network policy | `test_browser_debug.py` | No — matcher units + fake routes |
| Reaper / TTL | `test_browser_agent.py:403-412` | No — only age-based `list()` |
| Routes/MCP | `test_browser_agent.py`, `test_agent_browser_p0.py` | No — sessions inserted into `_sessions` |
| Canvas/screenshot math | `test_browser_capabilities.py:1370+` | Real PNGs, but no browser |
| P0 security tranche | `test_agent_browser_p0.py` | No — `_Page` fake |

Untested behaviours that have produced bugs above:

- `SNAPSHOT_JS` against a real DOM: shadow roots, iframes, `<label>`,
  `<summary>`, ARIA widgets, 200-element truncation, frame budget starvation.
- `describe_ref` against a real page: dynamic labels, forged refs, frame
  renumbering.
- The `max_tokens` budget loop with a low ceiling or long URL.
- `nth` / `within` / `role+name` / `xpath` / shadow-DOM assertions against a
  real selector engine.
- `press` / `select` / `check` / `hover` timeout plumbing (the fake adapter
  swallows the unsupported keyword).
- `back`/`forward`/`reload` allowlist enforcement and BFCache.
- Popups, `target=_blank`, OAuth windows.
- Reaper interaction with a live session; concurrent `snapshot` + `act`.
- `page.on("crash")` / recovery.
- Download collisions, size caps, async downloads.
- `freeze_animations` after navigation; clock/throttle reset.
- Real `NetworkPolicy` route precedence and DNS behaviour.

The fake probes (`tests/test_browser_flow.py:247-263`) are dictionary lookups,
so a real-browser selector failure is invisible to the suite. That is why the
assertion-selector defects in §3.3 survived.

---

## 6. Prioritized remaining gaps

Effort is engineer-days for one engineer familiar with the module, including
tests. P0 = blocks the "2026 browsing agent" claim; P1 = high-impact;
P2 = correctness/operability polish.

### P0 — fix before calling this a general browsing engine

**P0-1. The unhardened legacy browser stack bypasses every rail.**
`backend/agent/builtin_tools.py:20-53` launches its own Chromium with
`b.new_context()` and no `NetworkPolicy`; `browser_navigate/click/extract/fill`
(`:266-361`) are registered into the native agent's registry (`:759-783`,
`:962`). `browser_navigate("http://127.0.0.1:8001/...")` reaches the engine
origin that the new `is_engine_url` check exists to block; there is no
allowlist, egress policy, PII scrub, refs or receipt. A model will choose this
tool because it is in the registry.
*Fix:* delete the four tools or make them thin wrappers over
`BrowserAgentService.open()` with a one-host allowlist and the same policy;
add a regression test that asserts the agent tool path cannot launch a raw
`chromium` context.
*Effort: 0.5–1 day.*

**P0-2. `compact_observation(max_tokens=…)` can hang the event loop forever.**
`browser_debug.py:638-652`: once `rows` has one entry,
`view["rows"][:max(1, 1//2)]` keeps one entry; `size()` never drops below the
fixed overhead (URL/title/columns/counts), so the `while size() > max_tokens`
loop never exits. The same applies to a one-entry `delta.changed` or
`delta.added`. It is synchronous, so it blocks every session and route. I
reproduced the loop shape: with a 300-char URL and `max_tokens=5`, it does not
terminate. A caller asking for 50–100 tokens on a long URL is realistic.
*Fix:* when one row remains and the budget is still exceeded, drop `rows`
entirely (set `[]`) and record `omitted`; add a hard iteration cap; check the
fixed-overhead size before entering the loop; add a test with `max_tokens=1`
and a long URL.
*Effort: 0.5 day.*

**P0-3. A live agent session is closed by the manager's idle reaper.**
`browser.py:690-692, 716-732` reaps on every `get_session()` using
`BrowserSession._last_activity`; `BrowserAgentSession.touch()` only updates
its own timestamp (`browser_agent.py:440-442`). Any agent session older than
300 s is killed by an unrelated open, even while actively used. The manager's
cap (5) can also evict an agent session at `browser.py:809-817`.
*Fix:* have the adapter/agent call `browser_session.touch()` on every action,
or remove the manager reaper for agent-owned sessions and add a background
service reaper that respects an `in_flight` counter; make caps agree; stop
traces before reaping.
*Effort: 1 day.*

**P0-4. Post-navigation allowlist enforcement is not uniform.**
Only `navigate`, `act` click/type and `act_selector` check the landing host.
`press`, `select`, `check`, `hover`, `evaluate`, `dblclick`, `drag`, `upload`
and `download` skip `_settle_navigation`
(`browser_step_actions.py:323-342`, `browser_agent.py:1660-1686`), and
`back`/`forward`/`reload` do no check at all (`browser_step_actions.py:46-52`).
BFCache history restore needs no network request, so `NetworkPolicy` is not a
substitute. `navigate()`'s revert path also leaves `last_url` at the
disallowed URL (`browser_agent.py:660-672`).
*Fix:* one `_post_action_navigation()` in `_run_step` after every action,
plus `page.on("framenavigated")`; reset `last_url`/catalog in the revert
branch; add real-browser tests for `press Enter` and history traversal.
*Effort: 1–2 days.*

**P0-5. No popup/tab model; OAuth and `target=_blank` silently no-op.**
No `page.on("popup")`, no `context.pages`, no tab handle. A click that opens a
window returns `ok` and the agent keeps acting on the old page
(`browser_page.py:329`; no listener in `:354-384`).
*Fix:* adopt `context.on("page")`/`page.on("popup")` into a small tab registry
on the session, expose `tabs`, `switch_tab`, `close_tab`, route new pages
through the same policy, and make `act`/`_settle_navigation` report a new tab
as a navigation. Add an OAuth-popup integration test.
*Effort: 3–5 days.*

**P0-6. Assertions never retry, so async UIs flake.**
`assert_*` is one `_read_state()` + one `evaluate_assert()` call
(`browser_agent.py:1700-1709`). No polling, no timeout, no `toPass`.
*Fix:* add `timeout`/`poll` to assertion steps and loop `evaluate_assert`
with a fresh state until it passes or the deadline expires; reuse
`_run_wait`'s timeout classification; keep the last failure detail. This is
the highest-leverage reliability change in the engine.
*Effort: 2–3 days.*

**P0-7. Timeout defaults and the 30 s HTTP cap contradict each other.**
A click with no `timeout` waits 120 s (`browser_agent.py:957-973`), while
`POST /browser/sessions/{id}/act`, `.../act_batch`, `.../run` and
`GET .../snapshot` are cut at 30 s by `backend/engine.py:369-380`. The client
gets a 504 while the action continues.
`wait` with `timeout: 0` is infinite because the raw value is passed to
Playwright (`browser_agent.py:1637`), unlike `_step_timeout_ms`'s 0→1 clamp.
*Fix:* default actions to `DEFAULT_ACTION_TIMEOUT_MS` (10 s), keep 120 s only
as an explicit ceiling; route `wait` through `_step_timeout_ms`; add the
long-running session routes (`/{id}/run`, `/{id}/act`, `/{id}/act_batch`) to
the middleware exclusions or add a per-request deadline that is at least the
max step budget, and document the client timeout.
*Effort: 0.5–1 day.*

### P1 — high impact, fix before broad agent use

**P1-1. Real accessible names and ARIA state.** Compute the accessible name
per spec (`aria-labelledby` → `aria-label` → `<label>`/`alt`/`value` for
submit → content → `title`), add `aria-expanded/selected/pressed/checked/
current/disabled/required/invalid`, implicit roles for the widget set, and
collect `<summary>`, `contenteditable`, `role=img`/`canvas`. Prefer a CDP
`Accessibility.getFullAXTree` or `aria_snapshot` on Chromium and merge the
AX node ids with the ref catalog. Evidence: `browser_page.py:1773-1841`;
`browser_plan.py:39-46`; `browser_agent.py:275-299`.
*Effort: 3–5 days.*

**P1-2. Fix the risk classifier's input.** Use `aria-label`/`title`/`alt` and
the visible text separately; do not let `innerText` outrank `aria-label` for
risk. Add action-level checks for `press Enter`, `select`, `check`, `hover`
and downloads; add localized verbs or a page-supplied intent signal. Evidence:
`browser_page.py:1804-1808`; `browser_agent.py:154-159, 302-308, 840-852`.
*Effort: 1–2 days.*

**P1-3. Modernize the primitive `act` surface and MCP tools.** Make
`press/select/check/uncheck/hover/dblclick/drag/wheel/focus/scroll_into_view`
reachable by ref and selector; add `timeout`, `value` and tab actions; add a
`browser_session_navigate` MCP tool and expose `url`, `storage_state`,
`viewport/device`, `permissions` and `context_options` on
`browser_session_open`; add `selector`/`timeout` to `browser_session_act`.
Evidence: `browser_agent.py:92, 774-923`; `mcp_tools/browser_sessions.py:14-45,
176-208`.
*Effort: 3–4 days.*

**P1-4. Storage-state in and out, plus secret injection.** Allow
`storage_state` on open, export `context.storage_state()` on close/endpoint,
support `SessionMode.PERSISTENT` for a named profile, and a `secret`/`vault`
field on type steps so the model never sees the password. Evidence:
`browser_agent_service.py:177-180, 408-454`; `browser.py:565-602`;
`mcp_tools/browser_sessions.py:14-45`.
*Effort: 3–4 days.*

**P1-5. Settle after every mutating action and make determinism persistent.**
Apply `settle_ms`/`network_idle` after click/type/press/select/check, replace
the resource-count plateau with a request-in-flight counter or
`page.wait_for_load_state("networkidle")` with a short quiet window, inject
`DISABLE_ANIM_CSS` with `add_init_script`, and reset clock/throttle at flow
end. Evidence: `browser_step_actions.py:42-51`; `browser_page.py:805-806`;
`browser_agent.py:1361-1382`.
*Effort: 2 days.*

**P1-6. Assertion selector engine and text semantics.** Make
`assert_selector` use Playwright locators (so `text=`, `role=`, `nth`,
`within`, XPath, shadow DOM and iframes work), or resolve the locator once and
pass an element handle to the probes. Fix the `assert_visible` text fallback
to a DOM query rather than a 4,000-char substring; report truncation when the
text was cut. Evidence: `browser_assertions.py:281-323, 369-412, 551-588`;
`browser_page.py:1663-1706`.
*Effort: 2–3 days.*

**P1-7. Password/OTP secrecy is incomplete.** `secret` only covers
`type=password`, `autocomplete=one-time-code` and `autocomplete^=cc-`
(`browser_page.py:1801-1803`). `autocomplete="current-password"` or
`new-password` on a `type=text` field is not secret, so its value is returned
and its name is derived from the value. The recording path masks by element
type/name only, so a selector-based type of a password is stored in
`recorded_steps` (`browser_agent.py:886-895, 952-954`). Extend the autocomplete
set, detect `current-password`/`new-password`/`inputmode` OTP, and mask typed
values in the recorder by field sensitivity, not just by name.
*Effort: 1 day.*

**P1-8. Frame budget and truncation reporting.** Allocate one global element
budget across frames, report skipped frames and per-frame truncation, include
the frame path/name, and make `truncated` a first-class field in
`_read_state`/MCP. Evidence: `browser_page.py:1101-1137`;
`browser_agent.py:729-738`.
*Effort: 0.5–1 day.*

**P1-9. Downloads: safety, collisions and async capture.** Add
`page.on("download")`/an `expect_download` that waits for the next download,
write each download into a unique subdirectory (not directly into
`artifacts_dir`, where a page-supplied name can overwrite `trace.zip`/HAR),
cap bytes, and require approval for downloads. Evidence:
`browser_page.py:1182-1224`; `browser_step_actions.py:487-559`;
`browser_agent.py:372-381, 619-621` (downloads land in the artifact dir, where
`trace.zip`/`network.har` are also written).
*Effort: 1 day.*

**P1-10. Per-session lock and in-flight tracking.** Serialise
snapshot/act/navigate with `asyncio.Lock`; add an `in_flight` counter the
reaper respects; make `close()` wait or cancel cleanly; make the `open()` cap
atomic. Evidence: `browser_agent.py:417-436`; `browser_agent_service.py:58-75,
88, 408-454`.
*Effort: 1 day.*

**P1-11. Cache DNS in `NetworkPolicy`.** Resolve once per host per session
with a TTL and single-flight, or pre-resolve the allowlist; move the egress
check off the per-request thread hop where possible. Evidence:
`browser_page.py:589-597`; `browser_debug.py:102-105, 224-241`.
*Effort: 1 day.*

**P1-12. Move PNG math and large file work off the event loop.** Use
Pillow/numpy or `asyncio.to_thread`, downscale before diffing, cap image
dimensions, stream `contains`, and cap `http_request`/source-map sizes.
Evidence: `browser_assertions.py:27-149`; `browser_step_actions.py:603-607`;
`browser_agent.py:1529, 1615-1629`.
*Effort: 1–2 days.*

**P1-13. Stop putting screenshot base64 in flow reports.** Save the PNG under
`artifacts_dir` and return a path plus dimensions/bytes; cap or compress
(JPEG) full-page shots. Evidence: `browser_agent.py:1407, 1693-1698,
1871-1879`.
*Effort: 0.5 day.*

**P1-14. Fix off-screen visual assertions.** Scroll the target into view
before clipping, or fail with `target_not_in_viewport` instead of clamping
the clip to a different region. Evidence: `browser_page.py:1582-1590`.
*Effort: 0.5 day.*

**P1-15. Close the `browser_task`/MCP name collision and improve the loop.**
The native agent's `browser_task` is the observe→act loop
(`builtin_tools.py:431-578`); the MCP `browser_task` is plan-and-run
(`mcp_tools/browser_testing.py:357-409`). Rename one (e.g.
`browser_run_goal`), include `visible`/`disabled`/`risk` in the loop prompt,
reject hidden/disabled refs, attach telemetry on failure, and verify the
model's `done` claim with a postcondition. Evidence: `builtin_tools.py:483-504`;
`mcp_tools/browser_testing.py:357-409`.
*Effort: 1–2 days.*

### P2 — correctness, operability and polish

| Item | Evidence | Fix / effort |
|---|---|---|
| Per-step console is cumulative | `browser_page.py:451-459` never clears `_step_console`; every later step re-reports earlier messages | clear on `end_step`, or slice by a start index — 1 h |
| Per-step DOM cause is ref-keyed churn | `browser_agent.py:1583` uses `diff_elements`, which keys by positional ref (`browser_debug.py:371-385`) | use `element_identity`/`diff_view` — 1 h |
| Receipt chain breaks at 200 steps | `browser_agent.py:527-528` truncates the head; snapshots consume slots (`:755`) | separate observation log or rolling root + archive — 1 day |
| Dialog policy leaks on a failed action | `act` arms before dispatch (`browser_agent.py:795-796`); an exception leaves `_dialog_policy` armed for the next action | clear on failure/navigation — 2 h |
| `expect_download` cannot see an unplanned download | `browser_step_actions.py:537-559` reads only `_last_download`; no download listener | download queue + `expect_download` wait — 0.5 day |
| `assert_screenshot` masks ignored | `browser_assertions.py:522-531`; `browser_page.py:1598-1648` never uses `masks` | implement masks or remove the parameter — 0.5 day |
| `resolve_target("link Home")` fails | `browser_agent.py:1180-1189` compares `role or tag` to `"link"`; a native `<a>` has tag `"a"`, role `""` | use `_AX_TAG_ROLES`/implicit role mapping — 2 h |
| Hidden elements can win a target match | `resolve_target` matches every catalog entry, including `visible:false` (`browser_agent.py:1172-1217`); a hidden template copy with the same label can beat the visible control | filter/prefer `visible` and disambiguate with candidates — 2 h |
| Flow status precedence hides failures | `browser_flow.py:92-101`: `blocked` outranks `failed` when both occur | `failed` wins if any real failure — 1 h |
| Agent errors classified as "blocked" | `browser_flow.py:350-355` includes `unknown_ref`, `target_required`, `redirect_loop` | move to `failed` — 1 h |
| HTTP 403 for most refusals | `routes/browser_sessions.py:28-33` maps everything except `not_found` (404) and `session_limit` (429) to 403 | map assertion/invalid/unknown to 4xx/422 — 2 h |
| Playwright timeouts classified `inconclusive` | `browser_agent.py:1434-1450` catches everything as `harness_error` | detect adapter timeouts in `run_flow` like `_run_wait` does — 2 h |
| `nav:networkidle` emitted without waiting | `browser_agent.py:658` | emit after an actual idle wait or rename the event — 1 h |
| `navigate()` revert leaves `last_url` evil | `browser_agent.py:660-672` | set `last_url="about:blank"` and clear the catalog — 1 h |
| `timeout: 0` on `wait` is infinite | `browser_agent.py:1637` | route through `_step_timeout_ms` — 1 h |
| `set_viewport` is dead; MCP has no viewport | `browser_page.py:1652-1661`; `mcp_tools/browser_sessions.py:14-45` | expose on `browser_session_open`/a resize route — 2 h |
| `ax_tree_text` is not an AX tree | `browser_agent.py:1898-1932` | rename to `catalog_text` or replace with CDP AX — part of P1-1 |
| Snapshot mutates the DOM on every read | `browser_page.py:1785-1792, 1795` | per-session random ref attribute/nonce or element handles; at least avoid clearing untouched roots — 2–3 days (or accept) |
| `MAX_SESSIONS=4` is global and racy | `browser_agent.py:50`; `browser_agent_service.py:88, 219` | atomic reservation + per-tenant quota — 0.5 day |
| MCP `browser_task` name collision | above (P1-15) | rename — 0.5 day |
| `browser_test_matrix` transports full reports | `browser_agent_service.py:378-391` | return only the digest — 0.5 day |
| Unbounded `_source_maps`/`http_request` JSON | `browser_agent.py:420, 1615-1629`; `browser_page.py:759-764` | size caps/LRU — 0.5 day |
| `worker.on("pageerror")` may not fire | `browser_page.py:477-480` | use the worker's actual error channel or drop it — 2 h |
| `_LOCAL_HOSTS` unused, `press_key` unused, `render_flow_report` imported unused | `browser_agent.py:109, 220`; `browser_page.py:952-954` | delete or wire up — 2 h |
| `MAX_TEXT_CHARS` duplicated | `browser_agent.py:68`; `browser_page.py:54` | one constant — 1 h |
| No `context.grant_permissions`, print/PDF, clipboard | §2.2 | 1–2 days |

---

## Appendix A — What the P0 tranche fixed (do not re-report)

- Engine-origin denial in `NetworkPolicy.decide`
  (`browser_debug.py:138-148`) and `_check_navigation`
  (`browser_agent.py:567-577`), plus the egress policy
  (`browser_debug.py:149-169`).
- `describe_ref()` and the pre-dispatch identity check
  (`browser_page.py:1068-1082`; `browser_agent.py:808-839`), and clearing
  refs before reissuing (`browser_page.py:1782-1792`).
- Password/OTP/card value masking in the snapshot and `DESCRIBE_REF_JS`
  (`browser_page.py:1801-1808, 1817, 1863-1870`), and redacted type receipts
  (`browser_agent.py:877-895, 949-951`).
- The bounded observe→act `browser_task` (native agent)
  (`builtin_tools.py:431-578`).
- `EgressPolicy` and the egress mode checks in
  `browser_agent_service.py:95-127, 189-192`.
- The security-gap scanner (`backend/modules/security_gaps.py`, attached at
  `routes/browser_sessions.py:398-400`).
- MCP `DELETE` support and the P0 regression suite
  (`tests/test_agent_browser_p0.py`).

The residual limits of those features are called out above (legacy stack
bypass, tag+name-only identity, `current-password`/recording leaks, thin
`browser_task` vocabulary, DNS cost). They are *not* re-reported as absent.

## Appendix B — What is genuinely good (do not throw away)

- Fail-closed allowlist plus a request-level policy that covers subresources,
  redirects and WebSockets; the WebSocket proxy fix is subtle and correct.
- Playwright actionability for the actions that reach it; the pointer-gesture
  family (drag/wheel/mouse/set_range) is unusually complete for a browser
  agent and is well tested at the adapter boundary.
- Per-step console/network/dialog telemetry, hash-chained receipts with a
  Merkle root, and a real evidence bundle.
- The compact observation projector (`compact`, `delta`, `query`, `roles`,
  `fields`, `max_tokens`) is the right idea and is cheap when used.
- `DESCRIBE_SELECTOR_JS` is genuinely useful failure diagnosis (and the only
  part covered against a real Chromium).
- `upload` root confinement, download content verification, `RISKY_PATTERNS`,
  and the `forbid_evaluate` switch show the right instincts.

## Appendix C — Suggested order

1. P0-1 (remove the bypass), P0-2 (hang), P0-3 (reaper), P0-4 (post-nav
   gate), P0-7 (timeouts) — these are security/availability.
2. P0-5 (tabs/popups), P0-6 (assertion polling) — these unlock real flows.
3. P1-1/P1-2 (names/ARIA/risk), P1-3 (action surface), P1-4 (persistence) —
   these close the product gap.
4. P1-5 through P1-15, then P2.

A good milestone is: a standard `<label>`-based login page completes via
`browser_session_open` → `navigate` → `type` by label → `press Enter` →
`assert_text` with retry, and the same session can be closed and reopened with
its `storage_state`. Today none of those four steps works end-to-end through
the MCP primitive surface.
