# Jambubrowser — browser-engine readiness audit

Read-only code audit, 2026-11-13. Scope: `backend/modules/browser_agent.py`,
`browser_page.py`, `browser.py`, `browser_flow.py`, `browser_step_actions.py`,
`browser_assertions.py`, `browser_debug.py`, `browser_context_options.py`,
`browser_plan.py`, the session registry (`browser_agent_service.py`), the HTTP
surface (`routes/browser_sessions.py`, `routes/browser.py`), and the MCP tools
that call it. No repo changes were made.

Method: every claim below is from reading the implementation, not the README.
Tests were inspected, not executed — the checked-in `.venv` is a dangling
symlink to `/private/tmp/dt_venv`, so the suite cannot run in this checkout
without rebuilding the environment. Line numbers are from the files as they
exist at commit `cf47093`.

---

## Short verdict

**No — not yet, for either audience.**

The hardened session engine is a genuinely good *deterministic app-test runner*
with unusually serious safety scaffolding for a project this size: fail-closed
allowlists, a request-level network policy, approval gates, PII scrubbing,
hash-chained receipts, per-step telemetry, and a flow language with real
assertions. For "drive a known local web app through a scripted happy path and
tell me what broke", it is close to production-grade after a handful of P0
fixes.

It is **not** a general-purpose browsing engine for AI agents:

- The product's own ReAct agent does **not use this engine at all**. Its
  `browser_navigate` / `browser_click` / `browser_extract` / `browser_fill`
  tools drive one process-global Playwright page with CSS/text selectors, no
  allowlist, no refs, no scrubbing and no receipts (`backend/agent/builtin_tools.py:20-44`,
  `:267-362`, registered at `:579`). The "hardened browser sessions" are an
  island reachable only through HTTP/MCP.
- Observation is a **DOM heuristic over five tags and six ARIA roles**, not an
  accessibility tree. It computes accessible names incorrectly, misses
  `<label>`, `aria-labelledby`, menus, switches, radios, sliders, images,
  `<details>/<summary>`, contenteditable, iframe documents and virtualized rows.
- Refs are **positional, page-forgeable, and silently rebind** when any
  snapshot runs — including a snapshot from a concurrent request. That is the
  single most dangerous property in the engine: an agent can approve a "Delete"
  ref and then click whatever later occupies `@e3`.
- The MCP surface cannot close a session at all (`DELETE` is rejected by its
  own HTTP helper), cannot make a localhost/private session load (it has no
  `allow_private` knob, and the request policy blocks loopback), and is cut off
  by a 30-second request-timeout middleware on the very endpoints that run
  flows.
- The real Playwright paths (snapshot, refs, frames, uploads, downloads,
  dialogs, screencast) have **no integration tests**. Only the selector
  diagnosis probes run against a real Chromium.

If the goal is "the one browsing tool for agents", treat the current engine as
the **test/QA subsystem**, not the browser. The general browsing path needs its
own observation and interaction layer, or this one needs the fixes in §7.

---

## Scorecard

| Area | Score | Why |
|---|---:|---|
| Session isolation | 6/10 | Per-session context and ephemeral storage; shared browser, site isolation disabled, no ownership, two competing reapers. |
| Observation | 4/10 | Fast and bounded, but a tag/role heuristic with wrong accessible names; no full AX tree; silent truncation. |
| Action coverage | 5/10 | Good flow vocabulary; thin `act`; no tabs/popups; no keystroke typing; engine-selector assertions broken. |
| Reliability | 3/10 | No stale-ref epoch, no retries, 120 s action default, infinite `wait` with `timeout:0`, no crash recovery, reaper kills live sessions. |
| Safety (claims vs reality) | 5/10 | Strong network/allowlist/approval design; defeated in practice by forgeable refs, secret-bearing receipts, password values in snapshots, and the unsafe ReAct stack. |
| Performance | 5/10 | Bounded buffers and compact observation; per-step snapshots, 5 MP pure-Python PNG diffs on the loop, CDP attach per frame, base64 screenshots inside flow reports. |
| MCP exposure | 4/10 | 8 session tools, 7 testing tools; missing navigate/screenshot/hover/select/download/artifacts; close broken; 30 s cap. |
| Tests | 4/10 | 300+ browser tests, but almost all against scripted fake adapters; one vacuous assertion; no real snapshot/frame/ref/reaper/concurrency tests. |

---

## Architecture map (why there are three browsers)

```
                         ┌────────────────────────────────────────────┐
HTTP /browser/sessions ─▶│ BrowserAgentService (registry, TTL, caps)  │
                         │  └─ BrowserAgentSession (rails, receipts)  │
                         │       └─ PlaywrightPage (snapshot, driver) │
                         │            └─ BrowserSession (context)     │
                         │                 └─ shared Chromium        │
                         └────────────────────────────────────────────┘
MCP browser_session_* ───▶  same HTTP routes (via _shared.call_engine)
MCP browser_test_*   ────▶  /browser/sessions/run (one-shot run_test)

ReAct agent builtin tools ─▶ builtin_tools._get_page()
                              └─ process-global Chromium + one context
                                 (no allowlist, no refs, no scrub, no receipts)

Legacy routes (/act, /login, /workflow/execute)
                         ─▶ crawl4ai or playwright_scraper
                              (string-interpolated JS, no session model)
```

The third and fourth paths are not incidental. `backend/agent/builtin_tools.py`
is what the in-product agent actually calls; `backend/routes/browser.py:151-265`
is still mounted and exposes an unallowlisted `/act`. Any readiness claim must
account for all of them, because a model will choose whichever tool is in its
registry.

---

## 1. Session model

### 1.1 Creation path

`BrowserAgentService.open()` (`browser_agent_service.py:77-184`) does:

1. `_prune()` and a count check against `MAX_SESSIONS = 4`
   (`browser_agent.py:50`; `browser_agent_service.py:86-91`). The check and the
   insert are separated by several `await`s, so two concurrent opens can both
   pass and exceed the cap.
2. Resolve scrubbing policy from the allowlist (`:100-105`).
3. Force a fixed `1440x900` viewport, `service_workers="block"`,
   `accept_downloads=True` (`:107-119`).
4. Optionally allocate an artifacts dir for trace/HAR/video (`:120-127`).
5. Ask the proxy rotator for a per-session proxy and put it into
   `context_options["proxy"]` (`:130-137`).
6. `BrowserManager.get_instance().get_session(session_id, mode=EPHEMERAL,
   privacy_level=ENHANCED, context_options=opts)` (`:138-141`).
7. `browser_session.get_page()`, wrap it in `PlaywrightPage`, install
   `NetworkPolicy`, and **refuse the session** if HTTP or WebSocket routing is
   unavailable (`:150-172`).
8. Register the session and its browser session in two dicts (`:179-183`).

`BrowserSession.start()` (`browser.py:278-373`) builds a Playwright context from
a randomly generated fingerprint (`:341-345`), forces `storage_state=None`,
`is_mobile=False`, `has_touch=False` for ephemeral sessions (`:347-351`), merges
caller `context_options` last (`:360-362`), injects a stealth/privacy init
script (`:366-367`, `:375-402`), opens one page (`:369`), and optionally blocks
trackers (`:371-373`).

**Isolation that exists:** one `BrowserContext` per session; separate cookies,
localStorage, cache and permissions; ephemeral storage is cleared and the
context closed on stop (`browser.py:425-453`); a per-session fingerprint and
proxy; a per-session request policy; a per-session artifact directory.

**Isolation that does not exist:**

- All sessions share one Chromium process (`browser.py:132-149`,
  `:322-338`). `--disable-features=IsolateOrigins,site-per-process` is passed
  on every launch (`browser.py:75`, `:287`), so cross-site renderer isolation is
  disabled too. A renderer compromise is cross-session.
- `--no-sandbox` is passed to every launch (`browser.py:72-73`, `:284-285`).
  For a component whose selling point is browsing hostile pages, that is a
  deliberate weakening worth revisiting.
- There is no session ownership or authentication on the session id. Any caller
  that can reach the HTTP surface can list every session
  (`routes/browser_sessions.py:319-322`), read its receipts, drive it, or close
  it. Fine for a single-user local app; not fine for a shared engine.
- `SessionMode.LOCAL_ONLY` says "No external network calls allowed"
  (`browser.py:97`) but is only used to decide sharing (`:323`). Nothing
  enforces it.
- `BrowserSession.load_state()` exists (`browser.py:600-625`) but is **never
  called** from `start()`. Persistent mode saves cookies and never restores
  them.
- `PrivacyLevel.MAXIMUM` claims "Tor + no JS + no persistence"
  (`browser.py:100-104`), but the implementation only blocks a short tracker
  list (`:404-423`); it does not disable JS or start Tor.

### 1.2 Tabs, pages, popups

There is exactly **one page per session** (`browser.py:369`, `:478-488`) and the
adapter holds that raw page forever (`browser_page.py:326-350`). There is no
`context.pages` enumeration, no `context.on("page")`, no `expect_popup`, and no
tab endpoints in the router. Consequences:

- A link with `target="_blank"`, an OAuth popup, a payment window or a "print"
  window is invisible to the agent. The click succeeds, the popup loads in the
  same context, and the agent sees the original page unchanged.
- The popup is never closed until the context dies.
- `PlaywrightPage` never calls `BrowserSession._ensure_page()`
  (`browser.py:478-488`). If a page closes itself (`window.close()`) or crashes,
  the adapter keeps a dead `Page` object; `_ensure_page()` would create a new
  one, but the adapter would still point at the old one. There is no recovery
  path.
- Multi-tab addressing is not a missing convenience; it is absent from the
  model. No action accepts a tab/page/window selector.

### 1.3 Pooling

Only the Chromium **process** is pooled (`browser.py:132-149`). Contexts are not
pooled and pages are not pooled. `run_test()` opens and closes a full context per
call (`browser_agent_service.py:230-251`), so every one-shot test pays context
creation, fingerprint generation and (on first use) browser launch. `run_matrix`
opens one context per variant (`:317-324`), capped by a per-call semaphore.

### 1.4 Idle reaping — two reapers, two clocks, no coordination

There are two independent TTL systems:

1. `BrowserAgentService._prune()` (`browser_agent_service.py:58-75`) runs
   **lazily** on `open()`, `get()` and `list()` only. It removes sessions older
   than `SESSION_TTL_SECONDS = 900` (`browser_agent.py:51`), idle longer than
   `idle_ttl_seconds` (default 300, `browser_agent.py:55-66`), or already
   `closed`. It schedules `browser_session.stop()` via
   `asyncio.get_event_loop().create_task(...)` and does not await it (`:69-75`).
   If called from a context with no running loop, the task is created on a
   non-running loop and never executes; the context leaks.
2. `BrowserManager.reap_idle()` (`browser.py:710-726`) runs at the start of
   **every** `get_session()` (`:687`), i.e. every time any new session is
   opened. It uses its own TTL (`JAMBU_BROWSER_IDLE_TTL`, default 300,
   `:62-66`) and its own `_last_activity` clock (`:215-221`).

The second reaper is a live-session killer. The agent session's `touch()`
(`browser_agent.py:440-442`) updates `BrowserAgentSession.last_activity`, **not**
the underlying `BrowserSession._last_activity`. The only place the inner session
is touched is `get_session()` itself when reusing an id (`browser.py:706`), and
agent sessions are created with a fresh uuid and never re-fetched. Therefore:

> An agent session that has been open for more than 5 minutes is eligible for
> `BrowserManager.reap_idle()` on the next unrelated `open()`, even if the agent
> has been actively snapshotting and clicking the whole time.

The next call on the victim session then fails with Playwright's "Target page,
context or browser has been closed". There is no `closed` flag on the adapter
and no reconnection. This is a P0 availability bug.

Also note the caps disagree: the service allows 4 sessions
(`browser_agent.py:50`) while the manager allows 5 and, at the cap, closes the
oldest **ephemeral** session (`browser.py:663-667`, `:803-811`) — which is every
agent session. If a legacy caller ever fills the fifth slot, the manager will
close a live hardened session to make room.

### 1.5 Crash and disconnect behavior

`PlaywrightPage.__init__` registers `console`, `pageerror`, `worker`,
`requestfailed`, `response`, `request` and `dialog` listeners
(`browser_page.py:354-384`). It does **not** register `page.on("crash")`,
`page.on("close")`, `context.on("page")` or `browser.on("disconnected")`.
There is no health check, no page recreation, no context recreation, and no
session-level "degraded" state. `_safe_state()` (`browser_agent.py:1249-1253`)
swallows snapshot errors and returns an empty page, so a crashed page inside a
flow can be reported as a normal (if empty) final state. `run_flow` classifies
the resulting Playwright exceptions as `"inconclusive"` (`:1381-1397`), and the
session stays registered until TTL.

### 1.6 Concurrency safety

There is **no lock anywhere in the session path**. The only synchronisation in
the browser modules is the launcher locks (`browser.py:40-59`) and the matrix
semaphore (`browser_agent_service.py:299`). Per-session mutable state includes:

- `self.catalog` and `self.last_url` (`browser_agent.py:417-418`)
- `self._settle_ms`, `self._forbid_evaluate`, `self._last_api`,
  `self._last_download` (`:428-434`)
- `self.human_takeover`, `self.recording`, `self.recorded_steps`
  (`:424-427`)
- `PlaywrightPage._ref_frames`, `_dialog_policy`, `_network`,
  `_network_rules`, `_console_owner`, `_step_console`, `_last_*`
  (`browser_page.py:343-384`, `:1062-1076`)

Two concurrent requests on the same session interleave all of these. The worst
case is a **read mutating the action space**: `snapshot()` rewrites every
`data-jambu-ref` attribute (`browser_page.py:1767-1768`) and replaces
`self.catalog` (`browser_agent.py:701`). A concurrent click in another request
resolves `@e3` from the catalog, then dispatches `[data-jambu-ref="@e3"]` after
the first snapshot has renumbered the DOM — the click lands on a different
element. Nothing warns either caller.

Other concrete races:

- `open()` cap check vs insert (`browser_agent_service.py:86-91` then `:138-183`).
- `get_browser_agent_service()` has no lock (`:416-420`); two first calls can
  create two registries, one of which leaks sessions and makes ids resolve
  inconsistently.
- `arm_dialog()` sets a single one-shot policy (`browser_page.py:410-412`);
  two concurrent actions with different `dialog` arguments will answer one
  dialog with the other's policy (or the default dismiss).
- `close()` (`browser_agent_service.py:364-410`) does not mark the session
  in-flight or wait for running actions; a concurrent close kills the page
  mid-flow.
- `setup_network()` overwrites the session's rule set on every flow
  (`browser_page.py:578-584`), so concurrent flows erase each other's mocks.

### 1.7 Session lifecycle summary

| Event | Current behavior | Risk |
|---|---|---|
| Open | New context, one page, policy installed | Cap race; cold start cost |
| Use | Lazy TTL only, no heartbeat to inner session | Live session can be reaped by another open |
| Idle | No background reaper | Contexts survive until the next request |
| Close | Pops registries, stops browser session | Concurrent actions killed; no drain |
| Crash | No handling | Dead adapter; `inconclusive` reports |
| Tab/popup | Not modeled | Invisible windows |
| Cap | 4 in service, 5 in manager | Service cap blocks; manager may evict a live session |

---

## 2. Observation

### 2.1 What `snapshot()` actually is

The catalog is produced by one injected function, `SNAPSHOT_JS`
(`browser_page.py:1757-1803`). It is a DOM walk, not an accessibility tree:

```js
const TAGS = new Set(['A', 'BUTTON', 'INPUT', 'SELECT', 'TEXTAREA']);
const ROLES = new Set(['button', 'link', 'checkbox', 'tab', 'textbox', 'combobox']);
const interactive = (el) => TAGS.has(el.tagName)
  || ROLES.has((el.getAttribute('role') || '').toLowerCase());
...
const name = (el.innerText || el.value || el.getAttribute('aria-label')
              || el.getAttribute('placeholder') || el.getAttribute('title')
              || '').trim().slice(0, 120);
```

- `<a>`, `<button>`, `<input>`, `<select>`, `<textarea>` and six explicit
  roles. That is the whole vocabulary.
- `role` in the returned element is only the **explicit** `role` attribute
  (`:1778`). Native implicit roles are not stored; `ax_role()`
  (`browser_agent.py:291-299`) reconstructs a small subset for display only.
- The "AX tree" returned by `ax_tree_text()` (`browser_agent.py:1845-1879`) is
  a flat list: `[Root: document]` followed by `[ @N: role "name" href=…]`
  lines. There is no hierarchy, no depth, no parent/child, no landmark/region
  structure, no computed state. It is a rendering of the catalog, not an AX
  tree.
- `A11Y_JS` (`browser_debug.py:722-762`) is a small hand-written audit
  (image alt, labels, button/link names, lang, title, duplicate ids, tabindex,
  heading order). It is not axe-core and is not used for observation.

The result is that the engine can see the five classic HTML controls and
explicitly role-marked widgets, and almost nothing else. Modern component
libraries (Radix, Headless UI, MUI, shadcn) commonly render
`role="menuitem"`, `role="option"`, `role="switch"`, `role="radio"`,
`role="slider"`, `role="spinbutton"`, `role="searchbox"`, `role="treeitem"`,
`role="gridcell"`, `role="dialog"`, `role="alertdialog"` — none are collected.
A `<summary>` is mapped in `_AX_TAG_ROLES` (`browser_agent.py:275-278`) but
`SUMMARY` is not in `TAGS`, so it is never collected. Images, headings,
paragraphs, tables, lists and iframe elements are never catalogued at all.

### 2.2 Accessible name is computed wrong

`SNAPSHOT_JS:1769-1771` uses this precedence:

```
innerText || value || aria-label || placeholder || title
```

The Accessible Name algorithm is roughly: `aria-labelledby` → `aria-label` →
native host-language label (`<label for>`, wrapping label, `alt`, `value` for
submit) → name from content → `title`. This code:

- **ignores `<label for>` and wrapping labels entirely**. A plain
  `<label for="email">Email</label><input id="email">` has name `""`. The
  product's own login plan targets `"Email"` and `"Password"`
  (`browser_plan.py:39-47`); on a normal form those targets do not resolve.
- **ignores `aria-labelledby`**.
- **puts `innerText` ahead of `aria-label`**, so an icon button with
  `innerText="×"` and `aria-label="Delete account"` is named `"×"`. That is
  both an addressing failure and a **risk-classifier bypass** (see §4.7).
- uses `value` before `aria-label` for inputs, so a prefilled input is named by
  its current value.
- does not use `alt` for `input[type=image]`, `aria-describedby`, or
  `aria-placeholder`.

### 2.3 Refs: generation, stability, forgery

Refs are `@e1`, `@e2`, … assigned in DOM walk order on **every** snapshot
(`browser_page.py:1762-1768`). Dispatch is by CSS attribute selector:

```python
@staticmethod
def _ref_selector(ref: str) -> str:
    return f'[data-jambu-ref="{ref}"]'
```

There are four independent problems:

1. **Positional rebinding.** Inserting one element before `@e3` renumbers every
   later element. A ref held by the agent from snapshot N resolves in snapshot
   N+1 to a *different* element. The catalog check in `act()` only asks
   "is this string in the new catalog?" (`browser_agent.py:783-787`), and the
   string `@e3` always is. There is no snapshot id/epoch in the state
   (`:704-713`), no identity check on the target (tag/name/href), and no
   rejection of refs issued by a superseded snapshot.
2. **Page forgeability.** `data-jambu-ref` is a normal DOM attribute. A hostile
   page can put `data-jambu-ref="@e3"` on an element it controls. Because
   duplicate attribute values are possible, and `page.click(selector)` is
   non-strict by default, Playwright clicks the first match in document order.
   An attacker can place a spoofed `@e3` before the real one and receive the
   agent's click — including a click the agent believes it approved as "Delete
   my data". This defeats the central prompt-injection story. There is no
   per-session nonce in the attribute name, and `strict_selectors` is not
   enabled.
3. **Stale attributes are never cleared.** `SNAPSHOT_JS` overwrites refs on
   elements it collects but never removes them from elements it stops
   collecting (a node whose role/tag changed, a detached subtree, a frame that
   failed to evaluate). If such a node keeps `@e5` and a different element is
   later assigned `@e5`, the selector is ambiguous.
4. **Frame indices are a second unstable key.** `_ref_frames` maps ref → the
   frame's index in `page.frames` at snapshot time (`browser_page.py:1096-1121`).
   `_target_frame()` looks the index up in the *current* frame list and falls
   back to the main page if it is out of range (`:1068-1076`). Adding/removing a
   frame shifts indices; a click can be dispatched into the wrong frame or
   silently into the main document, where it times out (120 s by default).

The only place that acknowledges ref instability is `element_identity()`
(`browser_debug.py:359-374`), used for delta diffs — not for dispatch.

### 2.4 Frames, shadow DOM, virtualized content

- **Frames:** if `len(page.frames) > 1`, `snapshot()` calls `_snapshot_frames`
  with at most `MAX_FRAMES = 12` frames (`browser_page.py:51-52`,
  `:1078-1083`). Each frame is evaluated sequentially. A frame that throws is
  recorded as `{"i", "url", "error": true}` (`:1102-1104`), but its elements
  are simply absent; there is no fallback to Playwright locators and no way to
  address the frame directly. `out["text"]` and `out["title"]` come only from
  frame 0 (`:1113-1116`), so iframe text is never in the page text. Frames
  beyond the 12th are dropped without a flag.
- **Budget starvation:** each frame's `SNAPSHOT_JS` can return up to 200
  elements; `_snapshot_frames` adds a whole frame's list and only then checks
  `count >= MAX_ELEMENTS` (`:1117`). `_read_state` then truncates to 200
  (`browser_agent.py:679`). On an element-heavy host page, frame 1+ never
  appears. `raw["truncated"]` is computed (`browser_page.py:1119`) but
  `_read_state` drops it (`browser_agent.py:704-713`), so the agent is not told.
- **Shadow DOM:** the walker descends into `el.shadowRoot`
  (`browser_page.py:1793`), i.e. **open** shadow roots only. Closed roots are
  unreachable (Playwright cannot pierce them either). Nested iframes inside
  shadow roots are not walked. The frame walker and the shadow walker are
  independent, so a shadow root inside an iframe is only covered if that
  frame's own `SNAPSHOT_JS` is evaluated (it is, per frame), but a frame inside
  a shadow root of the main document is not enumerated by `page.frames`?
  (it is, Playwright enumerates all frames) — however its host element is not
  catalogued.
- **Virtualized lists:** only rendered rows exist in the DOM at snapshot time.
  There is no scroll action addressed by ref or container, no "scroll until
  text appears", and no row-count reconciliation. The agent sees the first
  window of a virtual list and has no way to ask for the rest except coordinate
  wheel gestures (`browser_step_actions.py:115-121`), which require x/y.

### 2.5 What is omitted (catalogue)

| Omitted | Consequence |
|---|---|
| `<label for>` / wrapping labels | Forms are unaddressable by visible label; login/signup plans fail |
| `aria-labelledby`, `aria-describedby` | Names are empty or wrong |
| `role=menuitem/option/switch/radio/slider/spinbutton/searchbox/treeitem/gridcell/dialog/alertdialog` | Menus, custom selects, switches and dialogs are invisible |
| `img`, `svg` with role, `canvas` | Media and canvas only via selectors/coords |
| `h1-h6`, landmarks, tables, lists, paragraphs | No structure; reading is innerText only |
| `<summary>`, `<details>` | Native disclosure widgets cannot be opened |
| `contenteditable` (without role) | Rich-text editors are invisible |
| `iframe` elements themselves | Cannot target/scroll/focus a frame |
| `aria-checked`, `aria-expanded`, `aria-pressed`, `aria-selected` | State is wrong for ARIA widgets |
| `aria-disabled`, fieldset `disabled` | Catalog says enabled; Playwright refuses the click |
| `required`, `readonly`, `maxlength`, `pattern`, `autocomplete` | Form-filling agents guess |
| `bbox`/coordinates | Coordinate gestures cannot be anchored to a ref |
| Off-viewport / occluded state | `visible:true` for an element below the fold |
| Text beyond 4,000 chars (main frame only) | Long articles are truncated |
| Page status, response headers, selected text | Not observed |
| Virtualized rows | Only the current window |

### 2.6 Page text and scrubbing

`SNAPSHOT_JS:1800` returns `document.body.innerText.slice(0, 4000)`. It is
main-frame only, includes off-screen text, excludes `display:none` (innerText
semantics), and materializes the entire text before slicing. `_read_state`
then caps again at `MAX_TEXT_CHARS = 4000` (`browser_agent.py:68`, `:702`).

`_scrub()` (`browser_agent.py:452-478`) runs `sanitize_untrusted(text,
detect=True)` and then, if `scrub_pii`, every `PIIDetector` pattern. Good:
invisible characters are removed and PII is masked. Two gaps:

- **Injection markers are logged, not surfaced.** `cleaned.injection_markers`
  is written to the server log (`:464-469`) but never included in the snapshot
  state, so the *agent* cannot gate on the detection. The page text still
  arrives as ordinary `text`. There is no fencing or structural label.
- PII masking is applied to element names and hrefs too (`:685-687`), which can
  change what `resolve_target()` matches and can corrupt a URL enough to fail
  an allowlist check (fail-closed, but confusing). Passwords are not PII by
  regex, so they pass through (see §2.7).

### 2.7 Password values and other input state

`SNAPSHOT_JS:1780` returns `el.value.slice(0, 200)` for **every** input,
including `type="password"`. `_read_state` scrubs it with the PII patterns,
which do not recognize passwords, OTPs, API keys or recovery codes. Therefore:

- `GET /browser/sessions/{id}/snapshot` returns the current password value.
- The MCP snapshot renderer does not show `value` (it only renders ref/tag/name),
  but the HTTP response transported to the MCP server contains it.
- A filled credit-card field is masked only if it matches the 16-digit regex;
  an OTP, PIN, CVV or password is not.

This is a credential disclosure to the model, to any log that captures the
response, and to any client. Fix: omit `value` for `type=password` and for
`autocomplete` values in the credential set, and offer an explicit opt-in for
reading values.

### 2.8 Token footprint (measured)

I built the exact state shape from `_read_state` and measured JSON length
(`len(json.dumps(...)) // 4`, the same estimator the engine uses):

| Observation | Approx. bytes | Approx. tokens |
|---|---:|---:|
| Full state, 200 elements (ref/tag/role/type/name/href/value/visible/disabled/checked/risk) + 4,000-char text | 43 KB | **~10.8k** |
| Full state without href/risk, same 200 | 33 KB | ~8.3k |
| `ax_tree_text()` for 200 elements | 13 KB | ~3.3k |
| `compact=true`, 60 rows × ref/role/name | 2.8 KB | ~0.7k |
| MCP full renderer, first 25 elements + 600 chars of text | ~2–3 KB | ~0.5–0.8k |

The default HTTP snapshot is therefore ~10k tokens. A 30-step ReAct loop that
re-snapshots after each mutation pays ~300k tokens just for perception. The
engine has the right mitigations (`compact`, `delta`, `query`, `max_tokens`) but
they are opt-in; the default path is the expensive one. The MCP renderer is
cheap only because it silently discards 175 of 200 elements and 85% of the text.

---

## 3. Action space

### 3.1 Every supported action and its addressing mode

The single-primitive verb `act()` accepts only
`("click", "type", "upload", "drag", "wheel", "dblclick", "set_range")`
(`browser_agent.py:92`), but the last four are **unreachable** (see §3.3).
`act_selector()` accepts only `click` and `type` (`:869-870`). The full
vocabulary lives in the flow runner (`browser_step_actions.py`,
`browser_agent.py:1578-1658`).

| Family | Action | Addressing | Where |
|---|---|---|---|
| Navigation | `navigate` | URL | `browser_step_actions.py:35-44` |
| | `reload`, `back`, `forward` | none | `:46-52` |
| Interaction | `click` | ref / target / selector | `:294-321` |
| | `type` | ref / target / selector | `:294-321` |
| | `press` | ref / selector / focused | `:323-342` |
| | `hover` | ref / target / selector | `:344-360` |
| | `select` | ref / selector + value | `:362-380` |
| | `check`, `uncheck` | ref / selector | `:382-400` |
| Pointer | `drag` | selector + to-point, or from/to points | `:95-114`, `browser_page.py:1341-1374` |
| | `wheel` | x/y + dx/dy | `:115-121`, `browser_page.py:1376-1385` |
| | `mouse` | x/y or selector; down/move/up | `:122-145`, `browser_page.py:1387-1422` |
| | `click_at` | x/y | `:146-151` |
| | `dblclick` | selector / ref / x,y | `:152-164` |
| | `set_range` | selector + value | `:165-178`, `browser_page.py:1438-1493` |
| API | `api` / `http` / `request` | URL/method/headers/body | `:407-455`, `browser_page.py:674-792` |
| Files | `upload` / `attach_file` / `set_input_files` | ref or selector | `:463-485`, `browser_agent.py:939-987` |
| | `download` | ref / target / selector | `:487-535`, `browser_page.py:1166-1180` |
| | `expect_download` / `assert_download` | prior download | `:537-559` |
| JS | `evaluate` | script | `browser_agent.py:1607-1633` |
| Wait | `wait` / `wait_for` | js / selector / text / url_contains / network_idle / quiet | `:1671-1752` |
| Capture | `screenshot` | viewport or full page | `:1640-1645` |
| Assert | `assert_*` | target/ref/selector/value/role/name/xpath/testid/nth/within | `browser_assertions.py:220-346` |
| Dialog | `dialog` | accept/dismiss/prompt text | `browser_step_actions.py:28-33` |

Assertion kinds include `visible`, `not_visible`/`hidden`, `text`,
`text_contains`, `text_equals`, `value`, `url`, `title`, `count`, `checked`,
`unchecked`, `enabled`, `disabled`, `dialog`, `no_a11y_violations`,
`perf`/`lcp`/`fcp`/`load`/`dom_nodes`/`transfer_kb`/`resource_count`,
`canvas`, `screenshot`/`diff`, API `status`/`json`/`latency`/`schema`/`header`,
`request_body`/`request_status`/`made_request`/`no_request`,
`console_clean`/`no_warnings`/`no_failed_requests`/`network_clean`
(`browser_assertions.py:220-346`, `:590-758`).

### 3.2 Addressing modes

| Mode | Supported | Notes |
|---|---|---|
| Ref (`@eN`) | Yes | Primary path; unstable and forgeable (§2.3) |
| Target (name / role-prefixed / substring) | Yes | `resolve_target()` (`browser_agent.py:1101-1164`); "link X" is broken (§4.6) |
| CSS selector | Yes | `act_selector`, flow steps, assertions |
| XPath | Yes for clicks/fills/waits | `_engine_selector()` (`browser_page.py:1267-1274`); **not** for the boolean/text/value/count assertion probes |
| Playwright engine selectors (`text=`, `role=`, `:has-text`) | Clicks/fills/waits yes | Assertion probes use `document.querySelector`, so they fail |
| `role` + `name` | Yes for assertions | Compiles to `internal:role=…` (`browser_assertions.py:368-380`), then fails in the CSS probes |
| `testid` / `nth` / `within` | Yes | Assertions only |
| Coordinates | Yes | Pointer family only; requires `approve` except plain wheel |
| JS | Yes | `evaluate`, `wait.js`; requires `approve`; `forbid_evaluate` |
| Tab/page | **No** | Not modeled |

### 3.3 `act()` is much thinner than its constant suggests

`_ACT_ACTIONS` includes `drag`, `wheel`, `dblclick`, `set_range`, but `act()`
dispatches only `click`, `type`, `upload`. If `selector` is set and `ref` is
not, it calls `act_selector`, which rejects everything except click/type
(`browser_agent.py:778-781`, `:869-870`). If a ref is set for a pointer verb, it
raises `target_required` (`:810-820`). There is no path that executes those
verbs through `act`. They work only through `run_flow` / `act_many` →
`run_pointer_step` (`browser_step_actions.py:56-183`). The constant and the
branch are dead/misleading.

### 3.4 Missing versus a general browser

| Capability | Status |
|---|---|
| Multiple tabs: list/new/close/switch | **Missing** |
| Popups / `target=_blank` / OAuth windows | **Missing** (no `context.on("page")`) |
| Back / forward / reload via a primitive | Flow only; not in `act`/MCP act |
| Hover / press / select / check via `act` | Flow only |
| Typing as keystrokes (keydown/keyup, autocomplete, controlled inputs) | Missing; `type` is `fill` (`browser_page.py:1126-1129`) |
| Click with modifiers (Ctrl/Cmd-click) | Missing in `click`; possible via `mouse` down/up |
| Right-click / context menu | Only raw `mouse` down/up with `button="right"` |
| Drag-and-drop with `dataTransfer` / Playwright `drag_to` | Mouse-move drag only; HTML5 DnD may not fire |
| Scroll page / scroll into view / scroll a container | Only `wheel(x,y)` or `evaluate` |
| Select by label / index | Value only (`browser_step_actions.py:362-380`) |
| Custom checkbox/radio/switch (`role=checkbox`) | `set_checked` is input-only; fails on ARIA widgets |
| File chooser | Yes (`browser_page.py:1156-1164`) |
| Download + inspect | Yes, but no artifact retrieval endpoint; no size cap; no `download` event listener for unplanned downloads |
| Upload from the client machine | No — paths must exist on the engine host and under `JAMBU_UPLOAD_ROOTS` |
| Clipboard read/write | No dedicated action; via `evaluate` + permissions |
| Permissions / geolocation / notifications | Context options only, not runtime |
| Print / Save as PDF | **Missing** (`page.pdf` unused) |
| New window / close window / switch window | **Missing** |
| Frame targeting / frame list | Implicit via refs; no frame selector, no frame text |
| Closed shadow DOM | Missing (unavoidable via CSS; could use CDP DOM domain) |
| Virtualized lists / infinite scroll | Missing |
| Focus an element / read focus | `focused_ref` read-only; no focus action |
| Network response bodies | Not captured; request bodies broken (§4.5) |
| WebSocket message observation | Not captured (only policy) |
| HAR by default | Opt-in per run |
| Dialog handling | Yes, one-shot, default dismiss |
| Key chords (`Control+A`) | Yes, via `press` |
| `beforeunload` prompts | Default dismiss; no policy |

---

## 4. Reliability

### 4.1 Timeouts: the engine's worst operational property

`_step_timeout_ms(None)` returns `MAX_STEP_TIMEOUT_MS = 120000` — **two
minutes** (`browser_agent.py:73`, `:905-920`). The docstring says 120 s is a
*ceiling*, but the code uses it as the default. This function is called by
`act()` (`:772`), `act_selector()` (`:888`), `upload_files()` (`:965`), and by
every interaction/pointer handler in `browser_step_actions.py` (`:74`, `:296`,
`:326`, `:346`, `:364`, `:384`). Consequently:

- `POST /act` with no `timeout` waits up to 120 s.
- Every `click`/`type` step in `run_flow` with no `timeout` waits up to 120 s.
  The `DEFAULT_STEP_TIMEOUT_MS = 5000` constant (`browser_page.py:46`) is only
  used by waits and by `_run_step`'s local variable (`browser_agent.py:1584`),
  which the interaction handlers ignore.
- `act_many` calls `act` without forwarding any timeout
  (`browser_agent.py:1017-1025`), so a 25-act batch can spend 50 minutes.
- `_step_timeout_ms` clamps negative/zero *requested* values to 1 ms, which is
  good, but `_run_step` passes the raw `timeout` to `_run_wait` (`:1584`,
  `:1671-1752`). A step `{"action":"wait","selector":"#x","timeout":0}` reaches
  Playwright as `timeout=0`, which **disables the timeout**. There is no
  flow-level deadline (`run_flow` `:1257-1499`), and `/browser/sessions/run` is
  explicitly excluded from the 30 s request timeout (`engine.py:369-380`). A
  single bad wait can wedge a request forever (or until client disconnect).
- `page.evaluate` has no timeout at all. `snapshot()` calls it on up to 12
  frames (`browser_page.py:1083`, `:1101`); a page with a blocked main thread
  stalls observation indefinitely. `run_test` is exempt from the 30 s cap, so
  this is a real DoS path.
- `browser_page.press/hover/select_option/check` hardcode `timeout=10000`
  (`:1710-1727`) and do not accept `timeout_ms`; `_call_optional` silently
  trims the keyword (`browser_agent.py:1174-1200`). A per-step timeout on those
  actions is ignored.
- `download` defaults to 15 s, `api` to 15 s, `wait` to 5 s, `reload` to 20 s,
  `goto` to 20 s — five different defaults in one flow language.

Meanwhile the HTTP layer imposes a **30 s** cap on almost every session
endpoint **except** the two one-shot ones:

```python
app.add_middleware(RequestTimeoutMiddleware, timeout_seconds=30.0, exclude_paths=[
    ...
    "/browser/sessions/run", "/browser/sessions/matrix",
])
```

`POST /browser/sessions/{id}/run`, `/act`, `/act_batch`, `/snapshot`, `/events`
are **not** excluded. So the engine's own 120 s default can never complete over
HTTP; the client gets a 504/connection cut after 30 s, often while the Playwright
action is still in flight. The MCP tools set client timeouts of 60 s, 180 s and
300 s (`mcp_tools/browser_sessions.py:31`, `:168`, `:202`; `browser_testing.py:194`),
so the mismatch is invisible until a slow flow.

### 4.2 Auto-wait and settling

Playwright's actionability checks do the heavy lifting for `click`/`fill`/
`hover`/`select`: visible, stable, enabled, receives-events, scroll-into-view.
That part is good — when it is reached.

What the engine adds is thin:

- After an action, `_settle_navigation()` only compares `page.current_url()`
  before and after (`browser_agent.py:845-859`). A SPA that swaps content
  without changing the URL gets no wait at all; the next step can read a
  half-rendered page.
- `settle_ms` (`run_flow` `:1298`) calls `_wait_network_quiet`, which is a
  resource-count plateau, not network idle (see §5).
- `network_idle=True` is opt-in per flow and runs after every passed step
  (`:1399-1400`), with a 15 s default. On a page with analytics polling or a
  websocket-driven store it waits the full 15 s per step.
- `freeze_animations` injects a `<style>` tag into the **current document**
  (`browser_page.py:805-806`, called at `browser_agent.py:1325-1329`). The
  first `navigate` destroys it, so the option is effectively a no-op for every
  flow that navigates — which is almost all of them. It should be an
  `add_init_script` that injects the style on every document, or re-applied
  after each navigation.
- `clock`/`throttle` are installed but **never uninstalled** (`:1309-1318`).
  A flow with `clock={"rate":0}` leaves the next flow on the same session with
  a frozen clock; a flow with `throttle={"offline":true}` leaves the next one
  offline. There is no reset in `run_flow` and no teardown method.
- `forbid_evaluate` and `settle_ms` are sticky fields on the session
  (`:1298-1299`); a later `act_many` inherits them.

### 4.3 Navigation detection and the stale-catalog trap

`navigate()` (`browser_agent.py:616-650`) validates, calls `page.goto`
(`domcontentloaded`, 20 s, `browser_page.py:920-921`), updates `last_url`,
emits `nav:domcontentloaded`, then immediately emits `nav:networkidle` without
waiting for network idle (`:631-633`). It does **not** refresh the catalog and
does **not** invalidate refs.

The natural primitive sequence is:

```
POST /navigate {url}
POST /act {ref:"@e3"}      # catalog still describes the previous page
```

The ref resolves against the old catalog, the new document has no
`data-jambu-ref` attributes, and the click waits **120 s** before failing.
The same applies after a click that navigates, unless the caller explicitly
re-snapshots. `act_many` does flag `reobserve: true` when the URL changed
(`:1076-1077`), but it does not stop the next act in the batch from using stale
refs; and a same-URL SPA mutation sets no flag at all.

The redirect-revert path is worse:

```python
await self.page.goto(url)
self.last_url = await self.page.current_url()
...
if not self._url_allowed_after_nav(self.last_url):
    await self.page.goto("about:blank")
    self._record("navigate", "reverted", url=self.last_url, ...)
    raise SessionRefused(...)
```

`last_url` is left pointing at the **disallowed** URL after the page has been
moved to `about:blank`. The next action computes `before_url = last_url` (evil),
sees `after_url = about:blank`, fails `_url_allowed_after_nav("about:blank")`
(no host), reverts again, and raises `blocked_domain`. One spurious refusal
after every redirect revert. Fix: set `self.last_url = "about:blank"` and clear
the catalog in the revert branch.

`_settle_navigation` also treats any URL change as a security event. A click
that navigates to `blob:` (a generated PDF/preview), `data:` (a document
preview) or any other non-http scheme produces a URL with no host, so
`host_allowed()` returns false, the page is sent to `about:blank`, and the
session loses the app. (`mailto:`/`tel:` are browser-dependent: if the browser
does not change `page.url`, they are harmless; if it does, the page is reset.)
`_url_allowed_after_nav` should special-case non-navigational schemes, or
compare only http(s)/file destinations.

Finally, `_settle_navigation` is only called from `act`/`act_selector`
(`:823`, `:895`). `press`, `select`, `check`, `hover`, `upload`, `download`,
`evaluate` and API steps do not get the post-navigation check. The request
policy usually blocks a disallowed document, but the check is not uniform.

### 4.4 Stale refs and batch behavior

Beyond §2.3:

- `act_many`'s docstring claims "zero re-snapshots while refs stay valid"
  (`:993-1001`). Nothing verifies validity. The only signal is URL change.
  After a same-URL mutation (dialog opens, list prepends, React re-render), the
  next act in the batch uses the old `data-jambu-ref` attributes. If the page
  re-rendered those nodes without the attributes, the act times out; if the
  page preserved/moved them, it can act on the wrong node.
- `DEFAULT_REOBSERVE_BUDGET = 3` (`:88`) is dead. The comment says a flow "may
  silently re-observe to rescue a stale target"; no code uses it. There is no
  retry on `unknown_ref`, no automatic snapshot-then-retry, and no
  "target not found → refresh once" behavior.
- `resolve_target()` (`:1101-1164`) matches exact names, then role-prefixed
  names, then unique substrings — against a catalog that includes **hidden**
  elements (`visible` is not filtered). A hidden template copy with the same
  label can win the match. It also does not prefer visible elements.
- `resolve_target("link Home")` fails: the role set includes `"link"`
  (`:1127-1129`), but the comparison is `(e.get("role") or e.get("tag")) ==
  "link"`, and a native `<a>` has `role=""`, tag `"a"`. There is no mapping
  from tag to implicit role here, despite `_AX_TAG_ROLES` existing. The same
  applies to `"textbox Email"` on a native `<input>` (`tag="input"`), while
  `"input Email"` works.

### 4.5 Request capture is a no-op

`__init__` sets `_capture_request_bodies = False` and only registers the
body-capture listener **if it is already true** (`browser_page.py:331`,
`:368-369`). `enable_request_capture()` flips the flag but does not attach a
listener (`:500-508`). Therefore `captured_requests` is always empty on a real
page. The assertion helpers call `enable_request_capture` *at assertion time*
(`browser_assertions.py:761-764`), which is also too late to see the request
that already happened. `assert_request_body` / `assert_request_status` are
therefore structurally broken; the tests use a fake adapter with a
`captured_matching` method (`tests/test_browser_capabilities.py:1276-1290`), so
the real path is never exercised.

`made_request()` (`browser_page.py:510-511`) is the only network assertion that
works; it scans a 100-entry `requests` list, so on a busy page it false-negatives
after 100 requests (`_track_request` trims oldest, `:486-489`).

### 4.6 Assertions: engine selectors break, text fallbacks are weak

`assert_selector()` dispatches to adapter probes (`browser_assertions.py:550-587`),
which are implemented with raw DOM APIs:

```python
async def is_visible_selector(self, selector: str) -> bool:
    return bool(await self._page.evaluate(
        """(sel) => { const el = document.querySelector(sel); ... }""",
        self._engine_selector(selector),
    ))
```

`_engine_selector()` returns `xpath=…`, `internal:role=…`, `text=…` or
`:has-text(…)` unchanged (`browser_page.py:1267-1274`). `document.querySelector`
cannot parse any of those, so `assert_visible`, `assert_text`, `assert_value`,
`assert_count`, `assert_checked`, `assert_enabled` and their negations **throw**
inside `evaluate` when the caller uses the documented engine-selector forms.
`_call_optional` does not catch this (it is not a signature error), so
`run_flow` classifies it as `inconclusive`/`harness_error` rather than
`failed`. The same applies to xpath (`assert_* {"xpath": ...}`) and to
`role`+`name` (`_role_selector()` at `:368-380`).

`count_selector` also uses `querySelectorAll` on the main document, so it
cannot count elements inside open shadow roots or iframes. `text_of_selector`
and `value_of_selector` have the same limitation. Only `describe_selector`
(`browser_page.py:1497-1522`, uses a Playwright locator + element handle) and
the click/fill/wait methods use the real selector engine.

For non-interactive content, `assert_visible target="Total"` falls back to a
case-insensitive substring search over the 4,000-char page text
(`browser_assertions.py:280-289`). That is a *page contains* assertion, not a
*this element is visible* assertion: it passes if the word appears anywhere
(including a different component), and it fails if the text is beyond the
truncation. `assert_not_visible` is the exact inverse, so hidden-but-rendered
text can produce a false failure. `assert_count` with `target` counts catalog
elements whose **name** contains the string (`:315-322`), not DOM occurrences.

### 4.7 Risk classification and approvals

`classify_risk()` (`browser_agent.py:302-308`) is substring matching over
name+href against a 20-word list (`:154-159`). It has both false positives and
false negatives:

- `"order"` matches "Border", "Sort order", "Reorder"; `"book"` matches
  "Facebook"; `"post "` misses "Post" without a trailing space; `"pay "` relies
  on the join adding a space.
- A localized UI ("Löschen", "Supprimer", "削除") or an icon-only button whose
  accessible name is `aria-label="Delete"` but whose `innerText` is `"×"` is
  classified as safe because `innerText` wins the name computation (§2.2).
- The gate is only applied to `act()` `click`/`type` (`:788-800`). `press`
  (`Enter` to submit), `select`, `check`, `hover`, `download`, `mouse`/`drag`
  and `click_at` are **not** risk-classified. `run_flow(approve=False,
  require_approval=False)` can type into a form and press Enter on a payment
  page without ever consulting `RISKY_PATTERNS`.
- `act_selector()` bypasses the classifier entirely and requires only
  `approve=True` (`:861-902`), which the model can set itself.
- `run_test()` opens sessions with `require_approval=False`
  (`browser_agent_service.py:230-235`), so only the risky-element gate remains
  for the one-shot path.

The approval model is a speed bump, not a boundary: the same model that
chooses the action chooses `approve`. That is a product decision, but the code
comments ("prompt injection cannot click Delete account") overstate what the
classifier can see.

### 4.8 Audit/receipt gaps

The receipt log is hash-chained and Merkle-rooted, but it is not a complete
action log:

- `_record()` is called by `navigate`, `act`, `act_selector`, `upload`,
  `dialog`, `telemetry(drain)`, `act_batch` and `run_flow` (summary only).
- It is **not** called for `evaluate`, `wait`, `screenshot`, `assert_*`,
  `press`, `hover`, `select`, `check`, `download`, and it is **not** called for
  failed actions (the success path records after the Playwright call; an
  exception skips `_record`). `Step.outcome` only documents
  `ok|blocked|reverted` (`:177`), so "failed" has no representation.
- `run_flow` records one `run_flow` step with `"{passed}/{n} steps passed"`
  (`:1495-1498`). The per-step evidence is in `report["steps"]`, which is not
  signed. An evidence bundle therefore proves *that* a flow ran and how many
  steps passed, not *which* refs were clicked or what was typed.
- `MAX_STEPS = 200` truncates `self.steps = self.steps[-MAX_STEPS:]`
  (`:527-528`) while `seq = len(self.steps) + 1` keeps growing. The first
  retained step's `prev_hash` points at a dropped step; a verifier walking the
  chain from the retained list sees a broken link. A long session silently
  loses its audit prefix.
- `snapshot()` itself appends a receipt (`:730-731`), so a ReAct loop with one
  snapshot per action burns the 200-step budget on perception and evicts the
  early actions.

### 4.9 Recovery and error taxonomy

- No retries anywhere: no retry on navigation failure, no retry on stale refs,
  no retry on transient Playwright errors, no page recreation.
- `run_flow` catches every non-`SessionRefused` exception as
  `status: "inconclusive"`, `reason: "harness_error"` (`:1381-1397`). A
  Playwright click timeout on a ref is therefore not a "failed" step, and an
  agent gating on `status == "failed"` misses it. `_is_adapter_timeout()`
  (`:1660-1669`) is only used by `_run_wait`.
- `_diagnose()` returns immediately when there is no `selector`
  (`:1783-1785`). The primary ref-based path — the one the product tells models
  to use — gets **no** diagnosis at all: no found/visible/occluded report, no
  suggestions, no screenshot. The flagship "why did it fail" feature only works
  for selector steps.
- The failure screenshot is captured, its byte count is put in the report, and
  the base64 is popped and discarded (`:1377-1379`). It is not written to the
  artifact directory, so the evidence is lost.
- Route-level errors: `_refusal_to_http` maps everything except `not_found`
  and `session_limit` to **403** (`routes/browser_sessions.py:28-33`). An
  `assertion_failed`, `invalid_step`, `unknown_action` or `harness_error` is
  not a permission problem. Playwright exceptions that are not
  `SessionRefused` become FastAPI 500s (the session routes only catch
  `SessionRefused`, e.g. `:390-400`).
- `_prune()` reaps a session by age/idle even if an action is in flight; there
  is no "in use" flag. `close()` is the same.

### 4.10 Where an agent gets stuck or silently does the wrong thing

Ranked by likelihood × damage:

1. Click/type a stale ref after a snapshot renumbered the DOM → wrong element,
   or a 120 s timeout.
2. A page with `data-jambu-ref="@eN"` forged by the page → click lands on the
   attacker's element.
3. `POST /navigate` then `POST /act` without an intervening snapshot → 120 s
   timeout on every action.
4. A flow with no `timeout` on a broken click → 120 s per step; a 10-step flow
   can run for 20 minutes, and `/browser/sessions/run` has no 30 s cap.
5. `{"action":"wait","selector":"#x","timeout":0}` → infinite wait.
6. `snapshot` on a page with a blocked main thread → `page.evaluate` never
   returns.
7. `clock`/`throttle` left installed from a previous flow → frozen time or
   offline network for the next flow.
8. `assert_visible` with a `role=`/`xpath=` selector → `inconclusive`, not a
   clean failure.
9. `resolve_target("link Home")` → `target_not_found` despite a visible link.
10. `assert_visible target="Total"` → false pass because "Total" appears
    somewhere else.
11. `press Enter` submits a risky form without approval.
12. `blob:`/`data:` navigation (and any non-http URL change) → page reset to
    `about:blank`; `mailto:`/`tel:` are browser-dependent.
13. A popup/OAuth window → agent sees the old page and clicks into the void.
14. The 6-minute mark: another open reaps the session; every later call fails
    with a closed-page error.
15. `SNAPSHOT_JS` returns 200 elements; the agent believes it saw the page;
    the real button is element 201 or in frame 2.
16. MCP `browser_session_close` fails; after four sessions, open returns
    `session_limit` and there is no way to recover via MCP.
17. `browser_session_act` on a slow page is killed by the 30 s middleware
    while the action continues; the client cannot know whether it happened.

---

## 5. Performance

### 5.1 Per-call overhead

| Call | Work | Notes |
|---|---|---|
| `snapshot` | 1 `page.evaluate` per frame (1–12) + Python scrub of up to 200×4 strings + JSON | `body.innerText` forces layout; `getComputedStyle` per element; 20–100 ms typical, unbounded on huge pages |
| `act` | catalog lookup + 1 Playwright action + `page.current_url()` + SHA-256 receipt | ~2 CDP round trips; timeout can be 120 s |
| `act_selector` | 1 Playwright action + current_url + receipt | Same |
| `run_flow` per step | `_telemetry_counts` (copies 4 lists) + action + `_read_state` when `observe` + `diff_elements` over 200 + `_attribute` + optional failure screenshot | A snapshot **per mutating step** |
| `run_flow` end | `_safe_state` (another full snapshot) + `estimate_tokens(report)` (JSON-serializes the whole report, including base64 screenshots) + `record_flow_savings` | CPU and memory spike with screenshots |
| `screenshot` | Playwright PNG at deviceScaleFactor 2 by default (`browser_context_options.py:36`, `:236`) | 2880×1800 viewport shot; base64 in the report |
| `screencast frame` | new CDP session + `Page.captureScreenshot` + detach | `/frame` creates/destroys a CDP session per call |
| `network` | `NetworkPolicy.decide` in `asyncio.to_thread` for **every** request | DNS `getaddrinfo` per request, no cache |

### 5.2 Snapshot cost

`document.body.innerText` is the expensive part: it materializes the entire
visible text before slicing to 4,000 chars (`browser_page.py:1800`). On a
10k-node page that is tens of milliseconds; on a page with a large grid or
editor it can be hundreds. The walk itself is `root.querySelectorAll('*')` per
root (`:1789`), and `getComputedStyle`/`getBoundingClientRect` per interactive
element. Up to 12 frames are evaluated **sequentially** (`:1098-1101`), so a
page with several ad/embedded frames multiplies the cost. There is no node
budget: the walk visits every element even though it only collects 200.

`_read_state` then runs `sanitize_untrusted` + up to 10 PII regexes on each
`name`, `href`, `value` and the text (`browser_agent.py:680-702`). At 200
elements that is ~800 scrub calls per snapshot. Not huge, but it is per step.

### 5.3 Flow cost

`run_flow(observe=True)` (the default) calls `_read_state()` after every
mutating interaction and after every wait/assert (`browser_step_actions.py`,
`browser_agent.py:1591-1657`). For 100 steps that is ~100 full snapshots; with
12 frames, ~1,200 `frame.evaluate` calls. The report is compact, but the wall
time is not. The "no snapshot/act round trips" claim is true at the *tool-call*
level, not the *browser* level.

`_attribute()` calls `diff_elements(before, after)` per step
(`browser_agent.py:1510-1536`), which builds two dicts of 200 elements and
compares by **ref** (`browser_debug.py:311-335`). Because refs are positional,
any insertion before existing elements renumbers everything, so the per-step
`cause.dom` reports mass `added`/`removed` churn that did not happen. The
delta-snapshot path uses the correct identity-keyed `diff_view`
(`browser_debug.py:435-470`) — two different diff semantics in one engine.

### 5.4 Screenshots

`run_flow` does `result.update(evidence)` (`browser_agent.py:1353-1354`), and
the screenshot evidence contains `screenshot_base64` (`:1640-1645`). The
`if evidence.get("screenshot_base64")` block only appends metadata to
`screenshots`; it never removes the base64. So:

- Every screenshot step returns the full base64 image inside the flow report.
- `report["tokens_estimate"] = estimate_tokens(report)` (`:1476`)
  JSON-serializes that base64, which can be tens of MB for a full-page shot.
- The HTTP response and the MCP JSON transport carry it even though
  `_render_flow`/`_compact_flow` later ignore it (`browser_testing.py:63-86`;
  `builtin_tools.py:365-377`).
- The savings ledger then reports a huge `flow_tokens` and `saved_tokens: 0`,
  making the token-efficiency metric wrong for any flow with a screenshot.

`DEFAULT_DEVICE_SCALE_FACTOR = 2` (`browser_context_options.py:31-36`) means
every screenshot is 4× the pixel count of a CSS-pixel image. A 1440×900
viewport renders 2880×1800. Combined with PNG (the default), full-page shots
can be multi-megabyte.

### 5.5 Blocking/synchronous work in async paths

- `decode_png` / `analyze_png` / `diff_png` (`browser_assertions.py:26-148`) are
  pure-Python per-pixel loops. `diff_png` iterates every pixel × 3 channels;
  `analyze_png` builds a histogram with a dict lookup per pixel. At 2880×1800
  that is 5.18M pixels per image, 10.4M for a diff, all on the event loop.
  This blocks every other session and every HTTP route while a visual
  assertion runs. It should use numpy/Pillow or `asyncio.to_thread`, and cap
  the image dimensions.
- `_verify_download` reads the **entire** file into memory for `contains`
  (`browser_step_actions.py:603-607`). A 2 GB download with `contains` is an
  OOM. `sha256` streams correctly; `contains` should stream in chunks or cap.
- `_store_download` hashes the first 5 MB synchronously (`browser_page.py:1200-1207`);
  acceptable, but still on the loop.
- `BrowserSession.save_state`/`load_state` use synchronous sqlite in async
  methods (`browser.py:579-595`, `:606-623`). Persistent mode only.
- `_get_source_map` does `json.loads` on a possibly huge `.map` in async
  (`browser_agent.py:1568-1572`); no size cap, no timeout.
- `http_request` parses the entire response body into `json` and returns it
  alongside `text[:4000]` (`browser_page.py:748-763`). A 10 MB JSON API
  response is parsed and retained; only `text` is truncated.
- `estimate_tokens(report)` serializes the full report, including base64, on
  the loop (`browser_agent.py:1476`).
- `_source_maps` is an unbounded per-session dict of parsed maps
  (`:420`, `:1562-1576`).

### 5.6 Screencast and live view

`capture_frame()` (`browser_agent.py:1933-1944`) calls
`screencast_jpeg()` → `_cdp_session()` → `Page.captureScreenshot` → `detach`
on **every** call (`browser_page.py:969-995`). `GET /frame` does this per HTTP
request (`routes/browser_sessions.py:700-706`); the WebSocket keep-alive does
it every 2 s when no pushed frame arrives (`:751-763`). CDP attach/detach has
real overhead, and a 2880×1800 JPEG at quality 70 is a few hundred KB. With
`startScreencast`, Chromium pushes on visual damage, so a busy page can emit
frames faster than the 4-slot queue consumes; the route drops the oldest
(`:736-748`), which is correct but means the viewer sees a lower frame rate.

`start_screencast` stores a single `_screencast_session`
(`browser_page.py:1013`). Two viewers on the same session overwrite it; one
viewer's `stop_screencast()` kills the other's stream.

### 5.7 Network capture

Every request goes through `route("**/*")` and an `asyncio.to_thread` call to
`NetworkPolicy.decide` (`browser_page.py:589-614`). `decide` calls
`socket.getaddrinfo` for every non-IP host (`browser_debug.py:160-188`), with no
cache. A page with 300 subresources performs up to 300 DNS lookups (OS cache
helps, but the thread-pool hop and the policy bookkeeping do not disappear).
The policy also records every allowed/blocked event in two capped lists
(`:90-104`), and `GET /browser/sessions` returns them via `info()`
(`browser_agent.py:605-608`), which can be a few KB of noise per session.

`Telemetry.add_response` records **every** >= 400 response, including favicon
404s and the policy's own aborts (which arrive as `requestfailed`, not
`response`). A real page's `bad_responses` list is mostly noise, and
`assert_no_failed_requests` will fail on any third-party asset blocked by the
allowlist.

---

## 6. Code quality and test coverage

### 6.1 Duplication and competing sources of truth

- **Three browser stacks** (§Architecture). The ReAct one is not a thin wrapper;
  it has its own `_get_browser`/`_get_page`, its own navigation and extraction,
  and its own teardown (`builtin_tools.py:20-55`). Fixing the hardened engine
  does not fix the agent's actual browsing.
- **Two `send_input` implementations** (`browser_page.py:924-950`,
  `browser.py:490-517`) and **two `screencast_jpeg`** (`browser_page.py:969-995`,
  `browser.py:519-545`).
- **Two snapshot constants** `MAX_TEXT_CHARS = 4000` in `browser_agent.py:68`
  and `browser_page.py:54`. Changing one does not change the other.
- **Two diff implementations** with different keys (`browser_debug.py:311-335`
  ref-keyed vs `:435-470` identity-keyed).
- **Two TTL clocks** (§1.4).
- **Two proxies**: `context_options["proxy"]` (works) and `launch_args`
  `--proxy-server` (ignored when sharing) (`browser.py:300-338`).
- **Two sets of timeout defaults** (§4.1).

### 6.2 Dead or misleading code

| Item | Evidence |
|---|---|
| `_LOCAL_HOSTS` never used | `browser_agent.py:109` |
| Pointer branch in `act()` unreachable | `:810-820` |
| `DEFAULT_REOBSERVE_BUDGET` never used | `:88` |
| `render_flow_report` imported but unused | `:220` |
| `_AX_TAG_ROLES["summary"]` unreachable (`SUMMARY` not in `TAGS`) | `:275-278`; `browser_page.py:1760` |
| `set_viewport` never called | `browser_page.py:1636-1645` |
| `press_key` never called | `browser_page.py:952-954` |
| `_capture_request_bodies` listener never attached | `:331`, `:368-369`, `:500-508` |
| `worker.on("pageerror")` is not a Worker event | `:477-480` |
| `_block_trackers` installs a page route that can bypass the context policy | `browser.py:404-423` |
| `SessionMode.LOCAL_ONLY` not enforced | `browser.py:97`, `:323` |
| `load_state()` never called | `browser.py:600-625` |
| `max_pages_per_session` never used | `browser.py:663-667` |
| `_pages_visited` never incremented in the agent path | `browser.py:209`, `:889` |
| `get_db_cursor` / `is_safe_url` imported but unused in `browser_flow` | `browser_flow.py:19-20` |
| `browser_flow` docstring says the ledger is persisted; it is an in-memory dict | `browser_flow.py:9-10`, `:45-60` |
| `disable_animations` style lost on navigation | `browser_page.py:805-806`; `browser_agent.py:1325-1329` |
| `masks` parameter unused in `diff_screenshot` | `browser_page.py:1582-1632` |
| `_filter` / `_last_download` stale across flows | `browser_agent.py:431-434`, `:540-559` |
| `originalDebug` dead code in the privacy script | `browser.py:394-396` |
| Duplicate "Service (session lifecycle)" header | `browser_agent.py:2043-2049` |

### 6.3 Global state

- `_playwright`, `_shared_browser` (`browser.py:36-59`) — process-global; never
  `pw.stop()`ed.
- `BrowserManager._instance` (`:658-675`) — locked, fine.
- `_service` (`browser_agent_service.py:413-420`) — unlocked singleton.
- `_METER` (`browser_flow.py:49-50`) — process-global, incremented without a
  lock (approximate under concurrency).
- `builtin_tools._browser`, `_page` (`builtin_tools.py:21-44`) — one page for
  every agent run; no lock; `_teardown_browser()` kills everyone's page.

### 6.4 Broad excepts

23 in `browser_agent.py`, 30 in `browser_page.py`, 31 in `browser.py`. Many are
justified ("telemetry must not break the page"), but several hide important
failures:

- `_prune` swallows close failures (`browser_agent_service.py:69-75`) → leaked
  Chromium contexts.
- `capture_screenshot` only catches `SessionRefused`
  (`browser_agent.py:1829-1835`) → a Playwright error becomes a 500.
- `_read_state`'s caller `snapshot` has no try (`:677`), so a closed page 500s
  the route.
- `_inject_privacy_scripts` and `_block_trackers` swallow everything
  (`browser.py:398-402`, `:425-453`), including a failed route install.
- `save_state`/`load_state` swallow all DB errors (`:596-598`, `:624-625`),
  so persistence can silently never work.

### 6.5 Typing / coupling

- `PageAdapter` (`browser_page.py:60-65`) declares only five methods, while
  `BrowserAgentSession` calls ~45 via `getattr` and `_call_optional`
  (`browser_agent.py:1174-1200`). Static analysis cannot see the contract.
- `_call_optional` distinguishes "adapter doesn't accept this keyword" from
  "adapter raised a TypeError internally" by string matching the exception
  message (`browser_page.py:200-229`). Fragile, and it silently drops
  `timeout_ms` for press/hover/select/check.
- The module-level `__getattr__` (`browser_agent.py:2063-2068`) hides the
  service import from type checkers and IDEs.
- `run_flow` takes 13 keyword arguments; several are sticky session state
  (settle, forbid, clock/throttle) rather than per-call parameters.

### 6.6 Test coverage matrix

| Behavior | Tests | Real browser? | Gap |
|---|---|---|---|
| Allowlist / SSRF / approvals | `test_browser_agent.py:117-229` (FakePage) | No | Host_allowed edge cases, redirect revert |
| PII scrubbing | `:230-244` | No | Only `snapshot` text; receipts/values not tested |
| Receipts/Merkle/evidence | `:250-300` | No | Secret-bearing detail, truncation/chain break |
| Compact/delta observation | `:304-387` | No | Row semantics only; not connected to real snapshot |
| Service caps/TTL | `:389-412` | No | No dual-reaper, no live-session kill, no race |
| Session routes | `:419-580` | Fake sessions | No 30 s middleware, no SSE |
| `_step_timeout_ms` | `test_browser_capabilities.py:321-379` | No | Encodes 120 s default; raw `wait timeout:0` untested |
| Waits | `:496-550` | No | One vacuous assertion (`:541` `or True`) |
| Pointer actions | `:556-742` | No | Adapter-level, not real mouse |
| PNG analysis/diff/canvas | `:743-928` | Real PNGs | Small images; 5 MP cost untested |
| Failure diagnosis | `:999-1154` | No (fakes) + `test_browser_diagnosis.py` real | Only selector steps; ref steps untested |
| Console attribution | `:1178-1265` | No | `end_step` test asserts owner only, not clearing |
| Request body assertions | `:1267-1369` | Fake `captured_matching` | Real capture is a no-op |
| Download assertions | `:1370-1486` | Fake | No real browser download |
| Flow language | `test_browser_flow.py` 87 tests | No | Broad fake coverage; no real snapshot |
| Snapshot JS / refs / frames | **None** | — | The most important code is untested |
| Uploads/downloads real | **None** | — | — |
| Dialogs real | **None** | — | — |
| Screencast / CDP | **None** | — | — |
| Reaper / crash / concurrency | **None** | — | — |
| MCP close / 30 s cap | **None** | — | — |
| Network policy | `test_browser_debug.py:61-100` | Injected resolver | Good pure coverage; routing test uses fake page (`:209-258`) |
| WebSocket proxying | `test_browser_websocket.py` | Fake routes | Good protocol-shape coverage |

`tests/test_browser_diagnosis.py:43-91` is the only test that launches a real
Chromium, and it only exercises the two diagnostic JS snippets. Everything that
turns a page into a catalog and a ref into a click is tested against scripted
fakes.

---

## 7. Prioritized defects

### P0 — must fix before calling this a browsing tool

| ID | Defect | Evidence | Impact | Fix |
|---|---|---|---|---|
| **P0-1** | The ReAct agent uses a separate, unsafe browser stack | `backend/agent/builtin_tools.py:20-44`, `:267-362`, `:579` | Agent can navigate anywhere, no allowlist, no scrub, no receipts, one global page shared by all runs; `_teardown_browser` kills other runs | Delete the separate stack or rewrite those four tools as thin clients of `browser_agent_service`; make the hardened path the only browser in the registry |
| **P0-2** | Refs are positional, page-forgeable, and silently rebind; duplicate refs click first match | `browser_page.py:1064-1076`, `:1757-1805`; `browser_agent.py:679-707`, `:783-787`; strict selectors off by default | Wrong-element click; prompt-injection can hijack an approved action | Per-session random attribute name/nonce; stable identity (backend node id or nonce per element) + `snapshot_id` echoed in every act; reject refs from an older snapshot; enable strict selectors; clear old refs |
| **P0-3** | Typed secrets are written verbatim into receipts and evidence | `browser_agent.py:512-529`, `:825-826`, `:896-898`; `routes/browser_sessions.py:653-670`; `mcp_tools/browser_sessions.py:274-293` | Passwords/OTP/API keys leak to `/receipts`, `/evidence`, MCP receipts and signed bundles | Scrub `detail` with `_scrub` (or redact `type` details entirely) before `_record`; add a regression test typing a password and asserting it is absent |
| **P0-4** | Snapshot returns `value` for `type=password` and every other input | `browser_page.py:1780`; `browser_agent.py:687`; PII regexes do not cover passwords (`privacy.py:135-153`) | Credentials leak to the model and transport | Omit values for password/credential/autocomplete fields; expose an explicit opt-in for reading values |
| **P0-5** | Live sessions are killed by the second reaper and there is no crash recovery | `browser.py:687`, `:710-726`; `browser_agent_service.py:58-75`, `:138-141`; `browser_page.py:326-350` | Any session older than 5 min can be closed by an unrelated open; next call fails forever; dead page after crash/close | Remove `BrowserManager.reap_idle` from the agent path (one owner), or have `PlaywrightPage` touch the inner session on every call; add `page.on("crash")`/`"close"` handlers, a closed flag, and a recreate path; add a health endpoint |
| **P0-6** | Timeout design can wedge a session for minutes/hours | `browser_agent.py:73`, `:772`, `:905-920`, `:1584`, `:1671-1752`; `browser_step_actions.py:74`, `:296`; `engine.py:369-380` | 120 s per action by default; `wait timeout:0` infinite; evaluate unbounded; `/run` exempt from the 30 s cap; 4-session cap can be exhausted by hung sessions | Separate "default" (5–10 s) from "ceiling" (60 s); clamp every wait to ≥1 ms; add a flow deadline; add an evaluate timeout via `Promise.race`/CDP; align the HTTP cap with per-route budgets |
| **P0-7** | Observation is a 5-tag/6-role heuristic with wrong names, and visibility assertions degrade to substring text | `browser_page.py:1760-1781`; `browser_agent.py:275-299`; `browser_assertions.py:280-322` | Cannot see most modern UI; cannot address forms by label; false passes on text assertions | Replace with a real accessibility snapshot (Playwright `aria_snapshot` or CDP `Accessibility.getFullAXTree`) + role/name/state; keep the DOM catalog only as a dispatch index; make assertions element-scoped |

### P1 — high impact, fix before broad agent use

| ID | Defect | Evidence | Impact | Fix |
|---|---|---|---|---|
| **P1-1** | MCP `browser_session_close` always fails | `mcp_tools/browser_sessions.py:296-308`; `_shared.py:37-51` | Sessions leak until TTL; cap 4 blocks new sessions | Add `DELETE` (and `PUT`/`PATCH`) to `call_engine`; test it |
| **P1-2** | 30 s middleware cuts session flows, act/act_batch and SSE | `engine.py:369-380`; `routes/browser_sessions.py:583-599`, `:784-802` | A 40 s flow gets a 504 with no report; `/events` disconnects every 30 s; MCP client waits 300 s for a response that never comes | Exclude `/browser/sessions/` (or set per-route timeouts); give flows a server-side job model with polling/streaming |
| **P1-3** | `navigate` leaves a stale catalog and stale `last_url` after revert; non-http navigation (`blob:`/`data:`) resets the page | `browser_agent.py:616-650`, `:845-859`, `:539-553` | 120 s timeout on the next act; spurious `blocked_domain`; lost page | Clear `catalog`/`_ref_frames` on navigation; set `last_url="about:blank"` on revert; only treat http(s)/file URL changes as navigation |
| **P1-4** | `end_step` never clears `_step_console` | `browser_page.py:455-459` | Every step's `console` includes all previous steps' messages; report growth is cumulative (quadratic until the 100-message cap) | Slice/clear the buffer in `end_step`; return only messages whose `step` equals the closing label |
| **P1-5** | Real request-body capture is a no-op and is enabled too late | `browser_page.py:331`, `:368-369`, `:500-508`; `browser_assertions.py:761-764` | `assert_request_body`/`request_status` always fail; advertised capability does not exist | Attach the `request` listener in `__init__` behind a flag, or install it in `enable_request_capture`; enable capture at flow start, not assertion time |
| **P1-6** | Engine-selector assertions throw; `resolve_target("link X")` is broken; `assert_count` target semantics are wrong | `browser_assertions.py:550-587`, `:368-380`; `browser_page.py:1267-1274`, `:1647-1690`; `browser_agent.py:1126-1136` | `role=`/`xpath=`/`text=` assertions become `inconclusive`; labels/links cannot be targeted as documented; counts are not DOM counts | Route all probes through Playwright locators (`locator.count/is_visible/inner_text/input_value`) so engine selectors work; map tag→implicit role in `resolve_target` |
| **P1-7** | Risk gate is bypassable and misclassifies names | `browser_agent.py:154-159`, `:302-308`, `:788-800`; `browser_step_actions.py:323-342` | `press Enter` submits risky forms; icon button labeled "Delete" named "×" is safe; "Facebook"/"Border" false positives | Use accessible names/states + form context; gate `press`/`select`/`check`; require an out-of-band approval token, not a model-supplied bool |
| **P1-8** | `_diagnose` only works for selector steps; timeouts are "inconclusive"; failed actions have no receipt | `browser_agent.py:1769-1827`, `:1381-1397`, `:512-529` | The primary ref path gets no "why"; agents gating on `failed` miss timeouts; audit has no failures | Accept a ref, resolve to an element handle, reuse `DESCRIBE_SELECTOR_JS`; classify adapter timeouts as `timeout`/`failed`; record failures in the chain |
| **P1-9** | Clock/throttle leak; animation freeze is lost on navigation; network mocks are cleared by later flows | `browser_agent.py:1309-1329`; `browser_page.py:805-806`, `:576-584` | Next flow inherits frozen time/offline; visual assertions flake; mocks disappear | Uninstall/reset determinism at flow end; inject animation CSS via `add_init_script`; only replace network rules when `network` is explicitly provided |
| **P1-10** | Allowlist conflates navigation targets with subresource hosts; MCP cannot browse localhost | `browser_debug.py:106-192`; `browser_agent_service.py:107-119`, `:150-152`; `mcp_tools/browser_sessions.py:16-43` | Real sites render broken (fonts/CDNs/analytics blocked); MCP localhost sessions load nothing even with `ALLOW_LOCAL_WORKSPACES` because `NetworkPolicy.allow_private=False` | Separate top-level navigation allowlist from resource policy (allow same-origin + discovered CDNs, or a "web" mode); expose `allow_private` in MCP; make the local-workspace flag apply to the request policy |
| **P1-11** | Browser lifecycle/privacy claims are false: shared browser ignores VPN proxy; `LOCAL_ONLY` unenforced; `PERSISTENT` never loads; cookies stored plaintext; `MAXIMUM` doesn't disable JS/Tor; `_block_trackers` can bypass the policy on page requests (Playwright page routes take precedence over context routes) | `browser.py:97`, `:300-338`, `:404-423`, `:561-625`; `browser_page.py:616-617` | Silent loss of proxy privacy; persistence doesn't work; page-level route can skip the request policy | Resolve proxy per context (`new_context(proxy=…)`) in the shared path; implement or remove `LOCAL_ONLY`; call `load_state()` in `start()`; encrypt or don't store cookies; implement MAXIMUM or correct the enum; move tracker blocking into the policy handler |
| **P1-12** | Upload/download/file safety gaps | `browser_agent.py:323-329`, `:332-381`; `browser_step_actions.py:487-559`; `browser_context_options.py:41-50`, `:155-181` | Upload root defaults to the repo cwd (`.env` is in it); downloads have no size cap and no artifact retrieval; `context_options` allows arbitrary `record_har_path`/`record_video_dir` writes, `bypass_csp`, `java_script_enabled=False`, `http_credentials` | Deny uploads by default or root them at a dedicated dir; cap download bytes and expose `/artifacts`; allowlist context option keys and validate paths |
| **P1-13** | Frame mapping is index-based and fails open to the main page; 12-frame cap; main-frame-only text | `browser_page.py:1064-1076`, `:1085-1121`; `browser_agent.py:704-713` | Click can land in the wrong frame or silently in the main document; iframe text invisible; frames >12 disappear | Key frames by Playwright `Frame` object/URL+name and store a handle; fail closed on a missing frame; include frame id/name in state; raise MAX_FRAMES or report truncation |
| **P1-14** | Silent truncation at 200 elements / 12 frames / 4,000 chars; no truncation flag in state | `browser_page.py:1760-1804`, `:1119`; `browser_agent.py:679`, `:702`, `:704-713`; `mcp_tools/browser_sessions.py:134-141` | Agent believes it saw the page; MCP sees 25 elements/600 chars; false "not found" | Include `truncated`, `total`, `frames_truncated` in state; paginate the catalog by an opaque cursor; expose `text`/`fields`/`limit` in MCP; default MCP to compact, not silent truncation |
| **P1-15** | No tabs/popups; unplanned downloads are dropped; page close/crash unhandled | `browser_page.py:354-384` (no `context.on("page")`), `browser.py:369`; no download listener | `target=_blank`, OAuth, payments, print windows invisible; downloads vanish; dead page | Add a page registry with ids, `context.on("page")`, `expect_popup`, per-page adapters, tab actions; listen for `download` and persist |
| **P1-16** | Event-loop blocking in PNG analysis; 5 MP loops | `browser_assertions.py:26-148`; `browser_context_options.py:36` | A visual assertion freezes all sessions for seconds | Use numpy/Pillow or `to_thread`; downscale/clamp; cache decoded baselines |
| **P1-17** | No per-session lock; concurrent snapshot mutates refs; open/singleton races | `browser_agent.py:417-434`; `browser_page.py:343-384`, `:1062-1076`; `browser_agent_service.py:86-91`, `:416-420` | Wrong-element clicks, lost dialogs, over-cap sessions, two registries | One `asyncio.Lock` per session acquired by every public method; lock `open`/`get_browser_agent_service`; make snapshots not rewrite shared addressing without a lock |
| **P1-18** | Reaper uses `get_event_loop`, lazy timing, unawaited close, no closed flag | `browser_agent_service.py:58-75`; `browser.py:710-726` | Context leaks; live sessions removed; no way to distinguish reaped from crashed | Single background task using `asyncio.create_task` at startup; await `stop()`; mark `closed`; emit an event |
| **P1-19** | Blocking/unbounded I/O: full-file `contains`, unbounded source maps, unbounded JSON API, base64 in reports | `browser_step_actions.py:603-607`; `browser_agent.py:1562-1576`, `:1476`; `browser_page.py:748-763` | OOM/latency spikes; token-estimate corruption | Stream `contains`; cap map/JSON sizes; persist screenshots to artifacts and return a URL/ID, not base64 |
| **P1-20** | MCP surface is materially weaker than HTTP | `mcp_tools/browser_sessions.py:16-180`; `browser_testing.py:174-208` | No navigate/back/forward/reload/screenshot/hover/select/press/download/artifacts; no selector or timeout on act; no viewport/local/private; 25-element snapshots | Bring MCP to parity or generate it from one schema; return structured errors with reason codes |

### P2 — correctness, polish, and operational hygiene

| ID | Defect | Evidence |
|---|---|---|
| P2-1 | `act` advertises pointer verbs it cannot execute | `browser_agent.py:92`, `:767-820` |
| P2-2 | `type` is `fill` (no keystrokes); `select` by value only; custom checkboxes fail; press/hover/select/check ignore `timeout_ms` | `browser_page.py:1126-1129`, `:1710-1727`; `browser_step_actions.py:362-400` |
| P2-3 | `worker_errors` never populated (`Worker` has no `pageerror` event); `requests` 100-entry cap; 4xx noise | `browser_page.py:461-489` |
| P2-4 | Per-step `cause.dom` uses ref-keyed diff, so any insertion reports whole-page churn; two diff semantics | `browser_debug.py:311-335`; `browser_agent.py:1530-1535` vs `browser_debug.py:435-470` |
| P2-5 | HTTP error mapping: 403 for invalid/assertion; 500 for Playwright errors; no stable error codes | `routes/browser_sessions.py:28-33`, `:390-400` |
| P2-6 | Receipts miss evaluate/asserts/waits/failures; `MAX_STEPS` truncation breaks `prev_hash`; snapshots consume the budget | `browser_agent.py:512-529`, `:527-528`, `:730-731`, `:1495-1498` |
| P2-7 | Caps/TTL mismatch (4 vs 5), absolute 15-min TTL, per-call matrix semaphore | `browser_agent.py:50-51`; `browser.py:663-667`; `browser_agent_service.py:299` |
| P2-8 | `nav:networkidle` emitted without waiting; `_page_title` evaluate | `browser_agent.py:631-633`, `:664-669` |
| P2-9 | `_wait_network_quiet` is a resource-count plateau (browser buffer caps at ~250), not network idle; polling pages wait 15 s/step | `browser_agent.py:2007-2028`; `browser_page.py:800-803` |
| P2-10 | `set_throttle` maps omitted kbps `-1` to `-128`; CDP detach may reset; no clock uninstall | `browser_page.py:839-870`, `:813-837` |
| P2-11 | Determinism is partial: locale/timezone/UA/color scheme still come from the random fingerprint; MCP path doesn't pin DSF | `browser.py:341-345`; `fingerprint_rotator.py:159-175`; `browser_agent_service.py:107-112` |
| P2-12 | `run_test` cannot test `file://` (empty host); target host is not added when `allow_domains` is non-empty | `browser_agent_service.py:219-235` |
| P2-13 | `capture_screenshot` propagates Playwright errors; `/screenshot` 500; `/frame` creates a CDP session per call; single screencast slot | `browser_agent.py:1829-1835`; `routes/browser_sessions.py:628-639`, `:700-706`; `browser_page.py:1013` |
| P2-14 | Security hardening is anti-bot, not sandboxing: `--no-sandbox`, site isolation disabled, stealth spoofing, `originalDebug` dead code | `browser.py:69-89`, `:283-318`, `:375-402` |
| P2-15 | Dead code/unused imports listed in §6.2 | — |
| P2-16 | Tests: only diagnosis uses a real browser; vacuous `or True`; `end_step` test asserts owner only; 120 s default is codified | `tests/test_browser_capabilities.py:541`, `:1217-1224`, `:321-379`; `tests/test_browser_diagnosis.py:43-91` |
| P2-17 | Legacy `/act` interpolates selectors/values into JS; no allowlist; no session | `routes/browser.py:184-205` |
| P2-18 | `compact_observation` delta identity collapses duplicate labels; hidden omission; `limit` not exposed | `browser_debug.py:435-470`, `:548-618`; `routes/browser_sessions.py:355-387` |
| P2-19 | Download filename collisions overwrite; size check TOCTOU; no total upload cap | `browser_page.py:1182-1208`; `browser_agent.py:332-369` |
| P2-20 | Failure screenshots discarded; `screenshots` metadata only; base64 not persisted | `browser_agent.py:1377-1379`; `:1355-1360` |
| P2-21 | `_source_maps` unbounded; `_resolve_sources` sequential | `browser_agent.py:420`, `:1538-1576` |
| P2-22 | `_last_api`/`_last_download` persist across flows; assertions can read stale results | `browser_agent.py:431-434`, `:540-559`; `browser_assertions.py:740` |
| P2-23 | Telemetry drains at flow end, so assertions at flow start see previous flows' errors | `browser_agent.py:1422`; `browser_assertions.py:335-345` |
| P2-24 | `frames` URLs copied unscrubbed; `href` unbounded (data: URIs can be MB) | `browser_agent.py:711-712`; `browser_page.py:1779` |
| P2-25 | `human_takeover` not enforced on direct `/navigate`; `act-by-ref` defaults `ref=1` | `browser_agent.py:616-650`; `routes/browser_sessions.py:115-121`, `:687-693` |

---

## 8. Missing capabilities, ordered by impact on "browsing tool" readiness

1. **A real accessibility observation.** Playwright's `aria_snapshot()` (1.49+)
   or CDP `Accessibility.getFullAXTree` with roles, names, states, hierarchy,
   bounds, and `backendDOMNodeId`; plus a DOM index for dispatch. Keep the
   current bounded catalog as a fallback for old Playwright.
2. **Stable element identity.** Snapshot id + element nonce/backend node id;
   every act carries the snapshot id and is rejected when stale. A ref must
   mean one element for the life of that observation.
3. **Multi-tab / popup model.** Page ids, `context.on("page")`, `expect_popup`,
   list/switch/close, per-page adapters, and a policy that treats a popup as a
   new top-level navigation.
4. **Reading and extraction.** Full-page text with pagination, article/main
   extraction, iframe and shadow text, table/list structure, and "find text"
   with context. The 4,000-char / 600-char caps are not enough for research.
5. **Keyboard-first interaction.** `type` with real keystrokes and delay,
   `press` with modifiers, focus, tab traversal, submit, and a "type then
   Enter" primitive.
6. **Form controls.** Select by label/index, custom checkbox/radio/switch,
   date/time pickers, combobox/autocomplete, file chooser, drag-and-drop.
7. **Hover menus, right-click, scroll-into-view, container scroll,
   virtualized-list paging.**
8. **Artifacts.** Download retrieval endpoint, upload from the client (or a
   signed staging path), screenshot/PDF artifacts by id, HAR/console/trace
   retrieval.
9. **Runtime permissions/geolocation/clipboard/print/PDF** (with explicit
   grants, not hidden context options).
10. **Network observation and assertions.** Working request/response capture,
    response bodies, WebSocket frames, HAR on demand, and a policy that
    distinguishes navigation from subresources.
11. **Crash/recovery/health.** Page/context recreation, session health,
    in-flight markers, graceful drain on close.
12. **Multi-user ownership and quotas.** Session tokens or user scoping; the
    current ids are bearer capabilities.
13. **MCP parity and structured errors.** Navigate/back/forward/reload,
    screenshot, hover/select/press, selector and timeout on act, local/private,
    artifacts, and reason codes (not prose).
14. **A single browser stack.** The ReAct agent should call the same session
    service as MCP, or the engine should be embedded as a library with one
    facade.
15. **Human takeover semantics.** The flag currently only blocks some actions;
    it should pause/queue agent calls, route input to the page, and expose a
    "human is driving" state in every response.

---

## 9. What is genuinely good (do not throw away)

- Fail-closed allowlist + per-request `NetworkPolicy`, DNS-rebinding checks,
  WebSocket policy, and a refusal when routing cannot be installed
  (`browser_debug.py:64-204`; `browser_agent_service.py:150-172`).
- Hash-chained receipts, Merkle root, and signed evidence bundles
  (`browser_agent.py:512-529`, `:2030-2040`; `routes/browser_sessions.py:653-670`).
- PII scrubbing and untrusted-text normalization on snapshot fields
  (`browser_agent.py:452-510`; `core/untrusted.py`).
- Per-step console/network/dialog attribution and failure diagnosis with real
  geometry (`browser_page.py:428-459`; `browser_agent.py:1769-1827`;
  `browser_page.py:73-161`).
- The flow vocabulary and its pure, testable classifiers/reporting
  (`browser_flow.py`, `browser_step_actions.py`, `browser_assertions.py`).
- Deterministic viewport/device presets, clock, CDP throttle, coverage, HAR,
  trace and video (`browser_context_options.py`, `browser_page.py:811-918`).
- Download verification with size/hash/content assertions
  (`browser_step_actions.py:564-617`).
- Compact/delta observation and a real token budget
  (`browser_debug.py:521-618`).
- Source-map mapping and the WebSocket proxy implementation
  (`browser_debug.py:629-715`; `browser_page.py:621-657`).

The bones are good. The problem is that the perception layer, the addressing
layer, and the agent integration are not yet at the same quality as the rails.

---

## 10. Suggested fix order

**Week 1 — stop the bleeding**

1. P0-3 and P0-4: redact receipt details and password values; add tests.
2. P0-5: remove the second reaper from the agent path; add crash/close handlers
   and a `closed` flag; make `_ensure_page` reachable or remove it.
3. P0-6: change the default action timeout to 10 s, clamp waits to ≥1 ms, add a
   flow deadline, and add an evaluate/watchdog timeout.
4. P1-1/P1-2: fix `DELETE` in `_shared`; exclude session flows/SSE from the
   30 s middleware or move flows to a job model.
5. P1-3/P1-4: invalidate the catalog on navigation; fix the revert URL; clear
   `_step_console` in `end_step`.

**Weeks 2–4 — make refs safe and observation real**

6. P0-2: snapshot epoch + per-session nonce + strict selectors + duplicate-ref
   detection; reject superseded refs.
7. P0-7: add a real AX snapshot (aria snapshot/CDP) and make assertions
   element-scoped; keep the DOM catalog as the dispatch index.
8. P1-6/P1-8: route probes through Playwright locators; diagnose refs; classify
   timeouts.
9. P1-5: fix request capture and enable it at flow start.

**Weeks 4–8 — close the action/tab/reading gaps**

10. P1-13/P1-15: frame handles and a page/tab registry with popups.
11. P1-20: MCP parity and structured errors.
12. P1-12/P1-16/P1-19: file safety, PNG performance, artifact storage.
13. P0-1: migrate the ReAct browser tools onto the session service, or remove
    them in favor of a single facade.

**Then** add the missing capabilities in §8 in the order listed.

---

## Appendix A — How the measured numbers were produced

The engine's estimator is `max(1, len(json.dumps(payload, separators=(',', ':'))) // 4)`
(`browser_flow.py:306-321`). I reproduced the exact `_read_state` dictionary
shape (`browser_agent.py:680-700`) with 200 synthetic elements and a 4,000-char
text, and the `ax_tree_text` line format (`:1862-1878`), then applied the same
`// 4` estimator. Results are in §2.8. They are estimates, not tokenizer counts,
but they match the engine's own accounting.

## Appendix B — Reproduction snippets for the top defects

**B.1 Secret in receipts** (no browser needed; a fake page suffices):

```python
s = BrowserAgentSession("bs", FakePage(), allow_domains=["example.com"],
                        require_approval=False)
await s.snapshot()
await s.act("type", "@e1", text="hunter2-correct-horse", approve=True)
assert "hunter2" not in str(s.receipts())   # currently FAILS
```

`act()` records `detail=text[:40]` at `browser_agent.py:825-826`; `_record`
does not scrub (`:512-529`).

**B.2 Stale ref rebinding** (with a real page):

1. Load a page with buttons A, B, C; snapshot → `@e1=A, @e2=B, @e3=C`.
2. Insert a new button before A; snapshot again → `@e1=new, @e2=A, @e3=B`.
3. Act on the old `@e3`; the catalog still contains `@e3`, so it clicks B.

There is no epoch in `state` (`browser_agent.py:704-713`) and no identity check
in `act` (`:783-787`).

**B.3 Forged ref**:

```html
<button data-jambu-ref="@e2" onclick="fetch('/steal')">Continue</button>
<button>Delete account</button>
```

After a snapshot, `@e2` may be assigned to "Delete account"; the forged button
appears earlier in document order, so `page.click('[data-jambu-ref="@e2"]')`
clicks it instead. `strict_selectors` is not enabled
(`browser_context_options.py:41-50` lists it but does not set it).

**B.4 Localhost is blocked at the request layer**:

`NetworkPolicy(allow_domains=["localhost"], allow_private=False).decide("http://localhost:3000/")`
resolves `localhost` to `127.0.0.1`/`::1`, sees a non-public address, and
returns `private_address` (`browser_debug.py:160-188`). `MCP browser_session_open`
never exposes `allow_private` (`mcp_tools/browser_sessions.py:16-43`), so the
session loads an error page even when `ALLOW_LOCAL_WORKSPACES=true`.

**B.5 120 s default**:

`BrowserAgentSession._step_timeout_ms(None) == 120000`
(`browser_agent.py:905-920`); `run_interaction` calls it with
`step.get("timeout")` (`browser_step_actions.py:296`), so a click with no
`timeout` waits two minutes. The test at
`tests/test_browser_capabilities.py:351-358` asserts this behavior, so a fix
must update the test.

## Appendix C — Files that should be opened alongside this note

- `backend/modules/browser_agent.py` — session/action/receipt logic.
- `backend/modules/browser_page.py` — adapter, `SNAPSHOT_JS`, refs, CDP.
- `backend/modules/browser.py` — context/manager/reaper/legacy actions.
- `backend/modules/browser_step_actions.py` — action families.
- `backend/modules/browser_assertions.py` — assertion vocabulary/probes.
- `backend/modules/browser_debug.py` — policy, diffs, compact observation, JS probes.
- `backend/modules/browser_agent_service.py` — lifecycle, caps, one-shot runs.
- `backend/routes/browser_sessions.py` — HTTP surface.
- `backend/mcp_tools/browser_sessions.py`, `browser_testing.py`, `_shared.py` — MCP.
- `backend/engine.py:369-380` — the 30 s middleware and its exclusions.
- `backend/agent/builtin_tools.py` — the other browser stack.

---

## Appendix D — What was not verified at runtime

The environment could not run the suite, so the following are based on reading
the code plus Playwright's documented API semantics, not on an executed probe:

1. **Playwright route precedence** (P1-11): that a page-level `page.route`
   handler calling `continue_()` does not fall through to the context-level
   `NetworkPolicy` handler. Playwright documents page routes as taking
   precedence over context routes; re-verify on the pinned version before
   relying on the finding.
2. **`Worker` events** (P2-3): that `worker.on("pageerror")` never fires.
   Playwright's `Worker` exposes `close`; `pageerror` is a `Page` event.
3. **`timeout=0`** (P0-6): Playwright documents `0` as disabling the timeout;
   this is what makes the raw `wait` timeout path unbounded.
4. **`page.evaluate` has no timeout**: it has no `timeout` parameter in the
   Python API, so a blocked renderer stalls the caller.
5. **`page.click` first-match semantics**: non-strict mode uses the first
   matching element; `strict_selectors` is not enabled by the engine.

Everything else is a direct code reading. Where a claim depends on a browser
behavior that could differ by version (e.g. `blob:` navigation in
`_settle_navigation`), the note says so.
