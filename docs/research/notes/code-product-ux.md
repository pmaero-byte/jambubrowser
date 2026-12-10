# Jambu Browser — product/UX audit of the “browser as an agent tool” experience

**Scope:** code investigation only (no runtime testing). `browser-app/` React 19 + Vite + Tauri, its Rust shell, the Python engine surfaces it calls, `ios-app/` where relevant, and the five named docs.
**Commit:** `cf47093` (2026-11-10).
**Question behind the audit:** can a normal person ask an agent to do something on the web, watch it, approve it, take over, and see what happened — and does the code make that safe and legible?

---

## Verdict

Jambu has unusually strong *backend* rails for agent browsing — allowlists, a risk classifier, approval refusals, hash-chained receipts, signed evidence, human takeover, a real accessibility-tree addressing model — and almost none of those rails reach the product surface. The UI contains several separate browser engines and at least four separate “agent” displays, and none of them is the agent the user is actually talking to.

The primary flow is: **Chat → invisible headless Playwright → tool names in a timeline → source chips**. The visible browser is a different engine, in a different tab, with no agent in it. The one pane named “Agent Browser” cannot accept a task; it is a manual accessibility-tree inspector with a live JPEG viewport. Approvals are hard-coded *off* in that pane (`require_approval: false`, `approve: true`), so the one place a user can watch an agent-capable session is also the one place the risk classifier is bypassed.

The result is a product that demos as an impressive agent platform and behaves, for a first-time user, as a research chat with a developer browser bolted onto the side. The gap is not in capability; it is in **task identity, session linkage, and consent**.

---

### What is genuinely good and should be preserved

The critique below is severe because the product layer is far behind the engine layer. These pieces are real and worth building on:

- **The AX-tree view.** “Agent view · AX tree” is the right abstraction: it shows the model’s perception, with `@refs`, roles, and flags (`AgentBrowserPane.tsx:619-676`; `sessionUtils.ts:8-59`).
- **The session rails.** Fail-closed allowlists, subdomain matching, post-navigation reverts, risk classification, and refusal reasons are well designed (`browser_agent.py:9-20,251-267,785-800`).
- **Receipts and evidence.** Hash-chained steps, Merkle roots, and signed bundles are a genuine differentiator (`browser_agent.py:512-528`; `browser_sessions.py:602-605,653-673`).
- **The live transport.** WS frames with polling fallback and a watchdog is the right resilience pattern (`AgentBrowserPane.tsx:107-204`; `hooks/useScreencast.ts`).
- **Engine-tab reconciliation.** Adopting engine IDs and recreating tabs after a restart is careful engineering (`ChromiumPane.tsx:475-517`; `appStore.ts:76-81`).
- **The intent of the source chips.** One click from a claim to the source page is the right “trust bridge” design (`ChatPane.tsx:35-40`; `USER_GUIDE.md:132-138`), even though the Tauri implementation currently loses the tab.
- **Memory, audit, vault, monitoring.** The four-store memory, hash-chained audit log, AES vault, and scheduled audit/flow monitors are shipped and useful (`MemoryPanel.tsx`; `AuditLogViewer.tsx`; `ChromiumPane.tsx:735-806`; `MonitorsView.tsx`).


---

## 1. The journey, end to end

| Stage | What the product promises | What actually happens | Verdict |
|---|---|---|---|
| Cold start | “Your sovereign, local-first AI research agent” (`OnboardingWizard.tsx:15-36`) | Lands on a feature-map dashboard (`appStore.ts:87`), four marketing slides, no provider/model setup, and an engine that is an invisible prerequisite (auto-spawned by the packaged app, manual in the dev flow) | Broken setup |
| Ask | “Send a command or research query…” (`ChatPane.tsx:97`) | Every input is sent to the ReAct research agent; no command grammar (`App.tsx:117-190`) | Understandable, narrow |
| Watch | “Watch the live timeline as it searches, reads, and writes” (`OnboardingWizard.tsx:29`) | Timeline shows tool names and durations; no URL, page, screenshot, or target (`AgentTimeline.tsx:61-185`) | Half-built |
| Approve | “Approval gates … irreversible-element classification” (`JAMBUBROWSER_REPORT_2026.md:83-90`) | **No approval UI exists.** The only agent-session pane hard-codes `require_approval:false` and `approve:true` (`AgentBrowserPane.tsx:266,324`) | Missing |
| Take over | “human_takeover … a session can be handed to a person mid-run” (`JAMBUBROWSER_REPORT_2026.md:89-90`) | Requires manually typing an engine session id into a field in a different pane (`ChromiumPane.tsx:1448-1454`); the chat agent has no session to take over | Manual, fragile |
| See what happened | “Tamper-evident … Merkle-rooted receipts” (`JAMBUBROWSER_REPORT_2026.md:92-95`) | Receipts endpoint exists (`backend/routes/browser_sessions.py:602-605`) but is never called by the UI; no run history; conversation lost on reload | Unreachable |
| Return later | “Missions” and “Recordings” | Missions are a separate cron object; recordings must be created via `curl` (`RecordingsPanel.tsx:134-142`); chat is not persisted | Fragmented |

### 1.1 Cold start: a demo showroom, not a front door

- The default tab is `abilities` (`browser-app/src/store/appStore.ts:87`), a 24-card feature inventory whose own header says “every ability, one map” and whose cards are labelled “demo” (`AbilitiesGrid.tsx:145-148,269`). The user’s first screen is a map of the product’s internals, not a task box.
- Onboarding is four static slides with no inputs (`OnboardingWizard.tsx:15-36`); it never asks for a provider, a model, a privacy posture, or a permission default. Its “Get Started” only writes a localStorage flag (`OnboardingWizard.tsx:53-57`).
- The engine is a separate Python process on `:8001`. The packaged app auto-spawns a sidecar or a checkout venv and reuses an existing healthy engine (`src-tauri/src/orchestrator/services.rs:108-151`; `LOCAL_AGENTS.md:85-89`), but the dev flow asks the user to run `uvicorn` by hand (`USER_GUIDE.md:7-17`). In both cases the UI can detect the engine is down (`StatusBar.tsx:97-100`; `AgentBrowserPane.tsx:430-436`) yet offers no start/retry/repair action; the only instruction is “Start the Jambubrowser engine, then reload the page” (`AgentBrowserPane.tsx:602-605`).
- There is no API-key entry and no model picker anywhere on desktop. Settings renders the provider list read-only (`SettingsPanel.tsx:129-152`). The top bar displays `activeModel`, which is permanently `"auto"` because nothing calls `setActiveModel` (`appStore.ts:88,101`; `TopBar.tsx:32-35`).
- The store ships with a live remote tab: `https://astrogenesis.net` (`appStore.ts:93`), and `addBrowserTab()` defaults to the same URL (`appStore.ts:118`). Every path that uses the store default rather than ChromiumPane’s `about:blank` (for example the shell’s ⌘T handler when the native menu does not consume the key, or the palette’s Browser action, `CommandPalette.tsx:107`) opens a stranger’s website.

### 1.2 Ask: the agent is real, but it is not the browser on screen

The chat path is the only place a user can express a goal (`App.tsx:117-190`). It streams `/v2/agent/run` SSE events into a client-side array (`App.tsx:114,156-170`). The agent can call `browser_navigate`, `browser_click`, `browser_extract`, `browser_fill` (`backend/agent/builtin_tools.py:541-565`) — but those tools drive a **private headless Chromium singleton** with a fresh context, created on first use (`builtin_tools.py:24-45`). It is not the ChromiumPane session, not the AgentBrowserPane session, and it is invisible.

So the mental model the UI invites — “I am chatting with an agent that is using the browser pane” — is false. The browser pane is the user’s; the agent’s browser is off-screen.

### 1.3 Watch: a timeline of nouns

`AgentTimeline` renders `step_started`, `tool_called`, `tool_failed`, `step_verified`, and `run_completed` (`AgentTimeline.tsx:68-155`). Each row is a tool name plus a one-line, truncated detail (`AgentTimeline.tsx:157-185`). The SSE payload actually contains tool `args` and `result` (`backend/agent/events.py:67-74`), but the UI discards them. There is no “open the page the agent is on”, no per-step screenshot, no DOM/AX excerpt, no URL list.

`AgentWorking` is a polished animation over the same names (`AgentWorking.tsx:35-72`); it adds affect, not evidence.

The dedicated live view exists only in `AgentBrowserPane`: WebSocket frames with polling fallback (`AgentBrowserPane.tsx:107-204`), an AX tree the model sees (`:94-105, 619-676`), and an SSE event ticker (`:206-242, 715-740`). That is genuinely good and distinctive. But it is a **manual** inspector: the pane’s only “actions” are navigate, click a ref, type into a ref, and “Remember” (`:281-385, 678-710`). There is no goal input. The word “agent” in the tab name describes the engine, not a task.

### 1.4 Approve: the rails exist, the UI bypasses them

This is the sharpest finding in the audit.

- The engine’s session model defaults `require_approval: true` (`backend/routes/browser_sessions.py:81`), and the Rust bridge defaults it true as well (`src-tauri/src/commands/agent.rs:146-158`).
- The desktop Agent Browser pane explicitly disables it, disables PII scrubbing, and allows private hosts:
  ```ts
  require_approval: false,
  allow_private: true,
  scrub_pii: false,
  ```
  (`browser-app/src/components/agentbrowser/AgentBrowserPane.tsx:266-268`)
- Every ref action then sends `approve: true` (`AgentBrowserPane.tsx:324`).
- The backend’s risk classifier treats `buy`, `purchase`, `checkout`, `pay`, `delete`, `send`, `transfer`, `submit`, `sign up`, `close account` as irreversible and **refuses without approval** (`backend/modules/browser_agent.py:152-160, 785-800`). Because the UI always sends `approve:true`, that classifier can never fire from this surface.
- There is no other approval surface in the app. A repo-wide grep for approval UI returns only the pane’s disabled flag, the forced `approve:true`, and an unused `approve: boolean` field on flow monitors (`FlowMonitorsPanel.tsx:15`) that is never sent when creating a monitor (`FlowMonitorsPanel.tsx:118-141`).
- The chat agent is worse: tool `risk_level` is descriptive metadata only (`backend/agent/tools.py:35-42`); the loop never gates on it (`backend/agent/loop.py` has no risk/approval branch). `code_exec` is declared HIGH (`builtin_tools.py:504-512`) and runs without confirmation.

So the answer to “is there confirmation fatigue?” is: **not yet — there are no confirmations to be fatigued by.** The product instead confirms the wrong things: switching to `maximum`/`local_only` privacy gets a warning + confirm (`PrivacyControls.tsx:82-89,118-133`), and clearing local history uses `confirm()` (`HistoryPanel.tsx:138`), while an agent can submit a form, click “Delete”, or execute code with zero prompts.

### 1.5 Take over: a manual flag on a session you have to know about

`takeover.ts` is a clean little client for `POST /browser/sessions/{id}/takeover` (`browser-app/src/components/browser/takeover.ts:30-45`). The UI surface is a hand icon in ChromiumPane’s toolbar (`ChromiumPane.tsx:1189-1193`) and a banner that appears when `takeover` is true (`:1443-1461`).

But:
- The pane requires the user to paste an **agent session id** into a text field (`ChromiumPane.tsx:1448-1454`). Nothing links the visible browser to an agent session; the id must be found elsewhere (`AgentBrowserPane` shows it as a non-input chip at `AgentBrowserPane.tsx:471-475`).
- If the field is empty, `applyTakeover` just flips local state and shows “Human control — agent paused” (`ChromiumPane.tsx:190-197`) — a banner that can be false.
- The backend `navigate()` does **not** check `human_takeover` (`browser_agent.py:616-623`), unlike `act()` (`:769`) and `upload()` (`:948`). So “paused” does not pause navigation.
- For the chat agent, there is no session id at all. Takeover is impossible.

### 1.6 See what happened: evidence exists, but not in the product

- `/browser/sessions/{id}/receipts` returns the hash-chained step log + Merkle root (`backend/routes/browser_sessions.py:602-605`); `/screenshot` (`:628-640`) and `/evidence` (`:653-673`) exist too. None are called from `browser-app/src` (grep).
- `AgentTimeline` shows `steps · duration · cost` from `run_completed` (`AgentTimeline.tsx:137-144, 229-235`) and `MessageCard` repeats the same three numbers (`MessageCard.tsx:85-97`). No token count (although `run_completed` carries `total_tokens`, `events.py:90-94`), no per-step cost, no URL log.
- The audit log (`AuditLogViewer.tsx`) is a system-wide, category-filtered log with a live tail — useful for developers, not a per-run “what did my agent do?” view.
- Recordings can be replayed (`RecordingsPanel.tsx:68-90`), but the UI cannot create one; the empty state instructs the user to call `POST /sessions/recordings/run` (`RecordingsPanel.tsx:134-142`). The per-session recorder (`POST /browser/sessions/{id}/record`, `browser_sessions.py:607-625`) is never wired.

### 1.7 Return later: nothing to return to

- Chat messages live only in Zustand memory (`appStore.ts:50,90,104-113`). Session restore persists **browser tabs only** (`utils/sessionRestore.ts:9-11,52-70`). Reload loses the conversation, the plan, the tool results, and the run summary.
- The Agent Browser pane holds its session id in component state (`AgentBrowserPane.tsx:53`). Switching canvas tabs unmounts the component, closing the transports but **not** the engine session (`:244-250` vs explicit DELETE at `:152-158`). The session survives until the 5-minute idle TTL (`backend/modules/browser_agent.py:50-55`), and sessions are capped at 4 (`:50`). Four visits to the pane can produce `session_limit` (HTTP 429) with no way to see or close the orphans.
- Missions persist and run in the background (`MissionsPanel.tsx`), but the chat run does not. There is no run tray, no “resume”, no notification.

---

## 2. Q1 — Entry points and the “agent task” object

### 2.1 Entry points that exist

| Entry point | Where | What it can actually do |
|---|---|---|
| Research chat | `App.tsx:206-207`; `ChatPane.tsx` | Free-text goal → ReAct agent (`/v2/agent/run`), tool timeline, answer + sources |
| Browser | `App.tsx:208-211`; `ChromiumPane.tsx` | User-driven Chromium over CDP screencast; native/stream per-tab mode; takeover toggle |
| Agent Browser | `App.tsx:212-213`; `AgentBrowserPane.tsx` | Manual engine session: URL, live frame, AX tree, click/type a ref, save page to memory |
| Agent Room | `App.tsx:242-243`; `AgentView.tsx` | Animated robot + telemetry, fed by the shared agent WS; interrupt bar |
| Abilities | `App.tsx:200-203`; `AbilitiesGrid.tsx` | Navigation hub / capability demo |
| Command palette | `CommandPalette.tsx` | Navigation only; **no “ask the agent” action** (`:36-50`) and no `agent-browser` / `agent` entries |
| Missions / Monitors / QA / Recordings | `App.tsx:218-231`; panels | Scheduled research, scheduled audit/flow checks, managed QA cases, replay |
| External agents (MCP/Tauri) | `src-tauri/src/commands/agent.rs:146-223`; `LOCAL_AGENTS.md:46-67` | Full railed sessions — **entirely outside the UI** |

The command palette is a particularly telling omission: the fastest surface in the product cannot start an agent task, and cannot reach the two panes most relevant to agent browsing (`CommandPalette.tsx:36-50`).

### 2.2 Is there one coherent task object?

No. There are at least five identity systems:

| Object | Owner | ID | Lifetime |
|---|---|---|---|
| `ChatMessage` + `AgentEvent[]` | `App.tsx` local state | SSE `run_id` (unused in UI) | Component lifetime; lost on reload |
| Live task | `useAgentWebSocket` singleton | `task_id` | WebSocket event lifetime (`utils/useAgentWebSocket.ts:26-35,146-170`) |
| Agent browser session | `AgentBrowserPane` | `session_id` | Until explicit close or 5-min idle TTL |
| Mission | `MissionsPanel` / engine | mission `id` | Persisted server-side |
| Recording | `RecordingsPanel` / engine | numeric `id` | Persisted server-side |
| Flow/audit monitor | `MonitorsView` / engine | numeric `id` | Persisted server-side |

Worse, the same chat run is represented by **two different IDs**: `/v2/agent/run` generates a `task_id` for the WS broadcast (`backend/routes/v2.py:150-155`) while the agent loop emits a separate `run_id` inside every SSE event (`backend/agent/events.py:35-46`). The UI never joins them. `ChatMessage.agentRun` is a third, lossy summary (`appStore.ts:37-41`).

The sidebar and status bar show the WS `task_id` flow (`StatusBar.tsx:112-115`; `Sidebar.tsx:135-138`), while the timeline shows the SSE `run_id` flow. They are two views of one run that do not share an object.

---

## 3. Q2 — Live view, timeline, receipts, control, approvals

### 3.1 What streams

| Surface | Transport | What is visible | Citation |
|---|---|---|---|
| Chat | SSE events per step | Tool name, duration, result count; verdict; final cost | `App.tsx:156-176`; `AgentTimeline.tsx:61-155` |
| Chat answer text | **No token streaming** | The final answer is synthesised in one blocking call (`backend/agent/loop.py:663-678`) and written into the message only after the stream ends (`App.tsx:172-176`). `MessageCard`’s per-character reveal is an animation, not a stream (`MessageCard.tsx:26-48`) | same |
| Browser pane | CDP `Page.startScreencast` over Tauri channel, fallback screenshot poll | Live frames, ~30–60 FPS claimed | `hooks/useScreencast.ts:29-78`; `ChromiumPane.tsx:217-227,554-582`; `commands/chromium.rs:34-77` |
| Agent Browser | WS `/browser/sessions/{id}/stream` + `/frame` poll + SSE `/events` | Live frames, refresh mode badge, AX tree, engine-level ticker | `AgentBrowserPane.tsx:161-251` |
| Agent Room | WS `/ws/default` | Coarse state (“thinking” → “reading” → “idle”), one telemetry action per run | `backend/routes/v2.py:152-171`; `utils/useAgentWebSocket.ts:60-65` |

### 3.2 Per-step timeline

Yes in chat, but only at the level of tool names. The data to do better is already in the event (`args`, `result`, `step`), and is thrown away by `AgentTimeline.tsx:90-101`. There is no per-step screenshot, no page URL, no “show me the element it clicked”.

In the Agent Browser pane, the “timeline” is an engine event ticker (`nav:*`, `audit:*`, `error`), not an agent-action log (`sessionUtils.ts:98-133`; `AgentBrowserPane.tsx:715-740`). It does not show which refs were clicked or by whom.

**Current URL and tab.** The Agent Browser shows the URL in its address field and the page title with the URL as a hover tooltip (`AgentBrowserPane.tsx:466-470,490-503`), but it has no tab strip and no notion of “the tab this session is on”. ChromiumPane shows URL + tabs for the user’s browser (`ChromiumPane.tsx:1166-1245,1344-1390`). Chat shows neither, because its browser is off-screen.

### 3.3 Certificates of action

- Backend: per-step hash chain with `prev_hash`, Merkle root, signed evidence (`browser_agent.py:512-528`; `browser_sessions.py:602-605,653-673`).
- UI: none. No receipts view, no export, no hash, no “verify” affordance. The product’s most differentiated trust feature is invisible.
- The browser pane’s “page audit” (CDP security/perf/a11y) is a different feature (`ChromiumPane.tsx:1183-1188`) and is not the agent’s audit trail.

### 3.4 Pause / stop / take over

| Control | Status | Evidence |
|---|---|---|
| Stop a chat run | **Broken** for the default path. `handleStop` aborts `abortRef`, but `abortRef` is only assigned in the `legacy` branch; `runAgentStream` takes no signal and creates its own internal controller only in the non-Tauri branch | `App.tsx:135-137,192-196`; `utils/agent.ts:24-63` |
| Pause an agent | No such control | — |
| Close an agent browser session | Trash icon → `DELETE /browser/sessions/{id}` | `AgentBrowserPane.tsx:136-159,476-486` |
| Take over | Manual session-id field; no linkage; `navigate` still allowed while “paused” | `ChromiumPane.tsx:1443-1461`; `browser_agent.py:616-623` |
| Redirect an Agent Room task | POST `/interrupt/{task_id}` — but this endpoint belongs to the `/research` task path, not the ReAct chat run | `AgentView.tsx:76-92`; `backend/routes/research.py:290-305` |
| Stop an Agent Browser action | No in-flight cancel; only close the whole session | `AgentBrowserPane.tsx:310-340` |

### 3.5 Approval surfacing and confirmation fatigue

- No approval modal, sheet, badge, plan-approval step, or per-action prompt exists anywhere in `browser-app/src` (grep for approval UI returns only the forced flags above).
- The UI-design doc explicitly planned a “Plan Surface — pre-execution step list with approve/skip/edit” (`UI_REDESIGN_v4.md:67-68`). It was not built. `plan_created` is rendered as a single line, “Plan created (N steps)” (`AgentTimeline.tsx:75-80`), so the data needed for approval is present and unused.
- Refusal reasons are machine-readable at the API (`approval_required`, `blocked_domain`, `human_takeover`, `unknown_ref`; `browser_sessions.py:28-33`) but the pane collapses them: it only uses `detail.detail` if it is a **string**, otherwise it throws `HTTP 403` (`AgentBrowserPane.tsx:294-296,328-330`). The engine returns an object, so the user sees a status code, not “this element looks irreversible”.
- Net: zero confirmation fatigue, and zero confirmations on the actions that matter. This is an inversion, not a balance.

---

## 4. Q3 — Tab model, persistence, auth, profile switching

### 4.1 Native tabs vs webview tabs

- The browser uses one CDP Chromium process with a tab map (`backend`-independent; Rust `ChromiumManager`), rendered as JPEG frames and input forwarded over CDP (`ChromiumPane.tsx:981-1085`; `commands/chromium.rs:34-77`).
- “Native” mode mounts a Tauri child system webview over the viewport rect (`hooks/useNativeView.ts:48-127`; `src-tauri/src/chromium/native_view.rs:30-69`).
- The mode is **per-tab React state**, not in the store: `const [viewModes, setViewModes] = ...` (`ChromiumPane.tsx:221-222`). It is lost when the pane unmounts, and there is no per-domain persistence.

`MULTIWEBVIEW_PLAN.md` says Phase 2 shipped and lists a “capabilities matrix … audit/devtools buttons disabled with an explanatory tooltip in native mode” as part of it (`MULTIWEBVIEW_PLAN.md:44-46,72-82`). The code does not do that: the audit, DevTools, find, copy, and PDF buttons remain enabled in native mode, and most operate on the CDP tab rather than the visible native child. Only a small badge says “Native view — system engine, no audits” (`ChromiumPane.tsx:1487-1492`). The doc itself admits Phase 3 parity and Phase 4 hardening are unfinished (`:86-92`).

### 4.2 Multi-tab agent support

There is none.

- The agent session model is one page per session (`browser_agent.py` session = one Playwright page/context; `info()` exposes a single `last_url`).
- `AgentBrowserPane` can hold exactly one session id (`AgentBrowserPane.tsx:53`).
- The engine can list multiple sessions (`GET /browser/sessions`, `browser_sessions.py:319-322`) and caps at 4 with a 5-minute idle TTL (`browser_agent.py:50-55`), but the UI never lists, selects, or closes them. Orphans from unmount (`AgentBrowserPane.tsx:244-250`) consume slots invisibly.
- The user tab strip is a plain list with drag reorder and hover previews (`ChromiumPane.tsx:1344-1390`); nothing marks a tab as agent-owned, agent-visited, or agent-controlled.

### 4.3 Session persistence and resume

- Browser tabs/URLs persist in localStorage (`utils/sessionRestore.ts:9-11,52-70`); engine tabs are recreated on start and IDs adopted (`ChromiumPane.tsx:475-517`; `appStore.ts:76-81`). That reconciliation is thoughtful.
- Agent sessions do not persist across pane unmount or app restart; the session id is not stored. Only a *takeover* session id is stored (`takeover.ts:10-27`), which is a strange asymmetry.
- Chat runs have no checkpoint/resume; budgets are fixed per request (`App.tsx:156-160`; `utils/agent.ts:30-37`).

### 4.4 Auth state and profile switching

The comparison document claims agentic browsing “acts inside your logged-in session” (`docs/AI_BROWSER_COMPARISON_2026.html:183`). In code, the opposite is the default:

- Chrome launches with a **fresh temp profile** unless `persistent_profile` is enabled (`src-tauri/src/chromium/manager.rs:20-38,92-135`; `chromium/settings.rs:15-26`). The profile is wiped on shutdown (`manager.rs:539-552`).
- The only profile control is a single global boolean toggle that applies after a restart (`SettingsPanel.tsx:166-193`). There is no profile picker, no account separation, no per-task profile.
- The agent browser session supports `storage_state` (`browser_sessions.py:81-88`) but the UI never sends it. So even with the persistent user profile, the agent session is logged out.
- The chat agent creates a new headless context with no storage state (`builtin_tools.py:37-45`). It cannot use the user’s logins at all.

This is the single biggest capability gap versus consumer agentic browsers: **Jambu can browse as a stranger, not as you.** That makes authenticated tasks (email, banking, SaaS, checkout) impossible in the primary flow.

### 4.5 What is missing per `MULTIWEBVIEW_PLAN.md`

- Phase 2 UI half: capability gating/tooltips in native mode — not implemented (`MULTIWEBVIEW_PLAN.md:44-46` vs `ChromiumPane.tsx:1180-1220,1487-1492`).
- Phase 3: downloads/find/copy parity, focus management, **persistence of mode preference per domain** — not implemented (`:48-53,86-90`).
- Phase 4: native-webview crash fallback, security review of what native mode does not inherit — not implemented (`:55-61,86-92`).
- Entirely absent from the plan but necessary for agent browsing: agent tab ownership, agent session listing, per-session profile/storage, and a “this tab is being driven” indicator.

---

## 5. Q4 — Trust UX: risk, page-vs-instruction, sources, errors

### 5.1 How risky actions are explained

They aren’t. The backend has a real classifier and a real refusal vocabulary (`browser_agent.py:152-160,785-800`; `browser_sessions.py:28-33`). The UI:
- disables the gate (`AgentBrowserPane.tsx:266`),
- force-approves every action (`:324`),
- and flattens refusals to `HTTP 403` (`:294-296,328-330`).

There is no “this button looks like a purchase”, no highlighted element, no screenshot with a bounding box, no “allow once / allow for this site / decline” choice. The trust model is inverted: the safest-looking pane (live view of the engine session) is the one where all actions are pre-approved.

### 5.2 Page content vs agent instructions

- The backend does the hard work **for the session path**: invisible/bidi/hidden content is stripped, injection markers are detected, and element names/hrefs are sanitized (`browser_agent.py:456-474`; `backend/core/untrusted.py` referenced in `JAMBUBROWSER_REPORT_2026.md:110-132`).
- **But the chat agent’s browser verbs fall outside the boundary.** `UNTRUSTED_TOOLS` lists `browse`, `browser_task`, `browser_session_run`, `browser_act`, `browser_test_flow`, `act`, `scrape_url`, `web_search` — not `browser_navigate`, `browser_click`, `browser_extract`, or `browser_fill` (`backend/core/observations.py:34-40,57-63`). Those names are exactly the built-ins the chat agent uses (`builtin_tools.py:267-357,541-565`), so their page prose is classified “trusted/internal” and passed to the synthesis prompt as raw JSON (capped at 1500 chars), with no quarantine and no fence (`observations.py:119-121`; `backend/agent/loop.py:612-633`). This contradicts the report’s claim that the browser tools cross the untrusted boundary (`JAMBUBROWSER_REPORT_2026.md:150-157`).
- The UI does not surface any of it. No marker, no warning badge, no “this text came from the page” styling. Injection markers are only `log.warning` (`browser_agent.py:465-468`).
- The one good affordance is the Agent Browser’s “Agent view · AX tree” panel (`AgentBrowserPane.tsx:619-626`), which visually separates *what the model sees* from the rendered page. This is the right instinct; it should be the model for chat tool results too.
- In chat, the assistant answer is plain text. There is no distinction between “the model reasoned” and “the page said this”. Sources are a footer of chips, not inline attribution (`MessageCard.tsx:98-100,116-158`).

### 5.3 Sources / citations

- Source chips show only the hostname (`MessageCard.tsx:13-19,116-140`), no page title, no snippet, no visited timestamp, no “this source was actually read” indicator.
- Clicking a chip is supposed to open that URL in the browser (`ChatPane.tsx:35-40`). On Tauri the code path is unreliable: the handler adds a store tab, then ChromiumPane mounts and replaces the store tabs with the engine’s authoritative list (`ChromiumPane.tsx:483-493`; `appStore.ts:179-191`), discarding the new tab once the engine already has tabs. The “Deep Trust Bridge” described in `USER_GUIDE.md:132-138` fails in the main desktop build after first use.
- The Inspector shows sources for the **last message only** (`InspectorPanel.tsx:12-21,66-92`), so scrolling back loses the evidence panel.
- There is no citation-to-claim mapping; the agent may return URLs it never visited, and nothing checks.

### 5.4 Errors and refusals

- Chat: transport/exception failures become “Sorry, I encountered an error processing your request”, with a special-case “Research timed out” for `AbortError` (`App.tsx:178-184`). An in-stream `run_failed`, which carries the real error, is rendered only as a red timeline row; the assistant bubble stays empty because the answer variable is never set (`App.tsx:172-176`; `AgentTimeline.tsx:145-150`).
- Agent Browser: a one-line red banner with `error` text (`AgentBrowserPane.tsx:540-563`); refusal reasons are lost as above.
- Browser pane: a full-pane “Engine Error” overlay (`ChromiumPane.tsx:1476-1490`) with a Dismiss button and no remediation.
- The backend’s three-way classification (`failed` / `inconclusive` / `blocked`, `JAMBUBROWSER_REPORT_2026.md:97-102`) never reaches the UI. A guardrail block and a broken page look the same to the user.
- Session-limit (`429`), domain block (`403`), dangerous element (`403 approval_required`), and unknown ref (`403`) are all shown as undifferentiated HTTP codes.

### 5.5 Where confirmation *does* appear

- Privacy: only `maximum` and `local_only` show a warning/confirm (`PrivacyControls.tsx:82-89,118-133`).
- Destructive local UI: clear history/storage use browser `confirm()` (`HistoryPanel.tsx:138`; `StorageTab.tsx:72`).
- Vault autofill: one click fills username + password with no confirmation of site/account (`ChromiumPane.tsx:735-806`), despite the comparison doc claiming “autofill with approval” (`AI_BROWSER_COMPARISON_2026.html:218`).

---

## 6. Q5 — Task management: history, replay, resume, schedules, notifications, cost

| Capability | Exists? | Evidence / gap |
|---|---|---|
| Conversation history | In-memory only | `appStore.ts:50,90`; no persistence; `sessionRestore.ts` only tabs |
| Agent run history | No | `run_id` is emitted and ignored; no store of runs |
| Replay | Backend + panel, but not for agent runs | `RecordingsPanel.tsx:68-90`; recording creation requires an external POST (`:134-142`); per-session record endpoint unwired (`browser_sessions.py:607-625`) |
| Resume | No | No checkpoints; fixed `max_steps=10`, `max_tokens=30000`, `max_seconds=120` (`App.tsx:156-160`; `utils/agent.ts:30-37`) |
| Scheduled / recurring | Yes, two separate systems | Missions (cron research, `MissionsPanel.tsx:45-78`) and audit/flow monitors (`MonitorsView.tsx`; `FlowMonitorsPanel.tsx:118-141`) |
| Schedule picker | Partial | Missions accept only a query; the schedule is displayed but not chosen (`MissionsPanel.tsx:45-56,118-127`); monitors choose from fixed intervals (`FlowMonitorsPanel.tsx:26-31`) |
| Notifications (desktop) | No | `tauri-plugin-notification` is in `Cargo.toml:26` and `notification:default` in `capabilities/default.json:15`, but the plugin is never initialised (`src-tauri/src/lib.rs:162-164`) and there is no JS dependency or call |
| Background execution | Server-side for missions/monitors; not for chat | Chat SSE lives in `App.tsx`; closing the app kills it. No run tray. |
| Cost display | Post-hoc only | `MessageCard.tsx:85-97`; `AgentTimeline.tsx:229-235`; live telemetry cost in `StatusBar.tsx:108-111`; no pre-run estimate, no budget, no per-step cost, no token display |
| Approval history | No | No UI for past approvals/refusals |

The mission/monitor distinction itself is confusing: “Missions” is scheduled *research*, “Monitors” is scheduled *audits/flows*, and neither is scheduled *agent browsing*. A user asking “do this every Monday” has no home for it.

---

## 7. Q6 — Onboarding and configuration

### 7.1 Provider / model selection

- Settings lists providers and model names read-only; there is no selection, key entry, or test button (`SettingsPanel.tsx:129-152`).
- `activeModel` is a dead switch: set only to `"auto"`, never changed by any UI (`appStore.ts:88,101`; `TopBar.tsx:32-35`).
- The Abilities card literally promises “Pick a provider, see cost note” (`AbilitiesGrid.tsx:60`), but no such control exists.
- The only writable model config is the Mixture-of-Agents preset editor (`SettingsPanel.tsx:154-164`; `MoaPresetsEditor.tsx`), an advanced feature that presupposes the provider setup the user cannot perform.

### 7.2 Local-only mode

- The backend enforces local-only at one choke point and refuses to silently substitute (`JAMBUBROWSER_REPORT_2026.md:228-232`; `backend/core/privacy.py:506-510`).
- The UI treats it as a privacy label. There is no first-run choice, no “this run will use a cloud model” disclosure, and no linkage between the privacy mode and the agent request.
- The Settings toggle for “Local Only” only mutates Zustand (`SettingsPanel.tsx:195-219`); it does **not** call `POST /privacy/mode` (unlike `PrivacyControls.tsx:66-79`). The label can therefore claim a mode the engine is not in.

### 7.3 Permissions / domain allowlists

- No UI for approvals, no per-site permission prompt, no allow-once/site/all/decline, no domain allowlist manager.
- Agent Browser derives a single exact-host allowlist from the URL (`sessionUtils.ts:78-82`). Subdomains are allowed by the engine (`browser_agent.py:251-267`), but sibling domains are not. There is no “add this domain and continue” affordance.
- The URL bar invites a second URL, but `ensureSession` reuses the existing session without widening the allowlist (`AgentBrowserPane.tsx:254-279,281-308`). Navigating to a new host therefore fails — and the failure is shown as `HTTP 403` (`:294-296`). The pane looks like a browser but behaves like a one-host kiosk.
- The chat agent has no allowlist at all: `browser_navigate` calls `page.goto(url)` directly (`builtin_tools.py:267-287`).

### 7.4 Is the default safe? Is it understandable?

Mixed, and the unsafe parts are the agent parts:

| Default | Verdict | Evidence |
|---|---|---|
| Chrome profile | Safe-ish: ephemeral, wiped on exit | `manager.rs:20-38,539-552` |
| Agent Browser session | **Unsafe for an agent session:** no approvals, no PII scrub, private hosts allowed | `AgentBrowserPane.tsx:266-268` |
| Chat agent | **Unsafe and invisible:** headless, unrestricted, no allowlist, no approvals, HIGH-risk tools ungated | `builtin_tools.py:24-45,267-357,504-512`; `agent/tools.py:35-42` |
| Privacy mode | Backend default `enhanced`, but UI can desync from Settings | `backend/core/privacy.py:506-510`; `SettingsPanel.tsx:195-219` |
| Vault autofill | Fills credentials with one click, no site/account confirmation | `ChromiumPane.tsx:735-806` |

Understandability is low: the product’s own docs are developer-oriented (`USER_GUIDE.md:7-17` uses `uvicorn` and port numbers), the engine is an unexplained prerequisite, and the first-run flow teaches none of the trust model.

---

## 8. Q7 — Accessibility and keyboard UX of the agent surfaces

### 8.1 Accessibility

- **No live regions anywhere.** A repo-wide grep for `role="log"`, `aria-live`, `aria-busy`, `role="status"` returns nothing. Streaming agent steps and new messages are silent to screen readers. `UI_REDESIGN_v4.md:200-205` required `role="log"`, `aria-live`, `aria-busy`; it was not implemented.
- **Chat composer icon buttons are unlabeled and dead.** Paperclip and microphone have no `aria-label`, no handler, and no tooltip (`ChatPane.tsx:85-87,101-103`). They are pure decoration that looks actionable.
- **Timeline collapse is a clickable `<div>`.** The header has `onClick` and no `role`/`tabIndex`/keyboard handler; the chevron button has no label (`AgentTimeline.tsx:218-253`).
- **AX tree rows are mouse-only.** Each row is a `<div onClick>` with no `tabIndex`; the click affordance is a `<span role="button" tabIndex={-1}>` that only appears on hover (`AgentBrowserPane.tsx:636-674`). A keyboard user cannot select or click a ref.
- **The live frame is a click-only `<img>`.** It has `alt` text but no keyboard equivalent (`AgentBrowserPane.tsx:575-590`). The container is focusable and forwards only special keys — typing letters does nothing (`:419-428`), so the “Click to interact” promise (`title`, `:573`) is only half true.
- **No reduced-motion support.** No `useReducedMotion` and no `prefers-reduced-motion` in `src/styles/globals.css`, despite motion-heavy event rows, pulsing indicators, and the Agent Room (`UI_REDESIGN_v4.md:184-188,211-213`).
- **Good:** the shell correctly uses `aria-hidden` + `inert` for collapsed side panels (`AppShell.tsx:52-79`); the command palette uses cmdk/Radix and is the most accessible surface in the app (`CommandPalette.tsx:90-155`).

### 8.2 Keyboard shortcuts

- `⌘L` is claimed twice. The shell maps it to “Logs” (`AppShell.tsx:31-32`), while ChromiumPane maps it to “focus address bar” (`ChromiumPane.tsx:905`). Both listeners are on `window`, so both fire; because the shell switches the canvas to Logs, the browser pane unmounts and the address bar it just focused disappears. The user is thrown into Logs.
- `⌘T` has **three** handlers: the native menu (`src-tauri/src/lib.rs:178-180`), the shell (`AppShell.tsx:35-36`), and ChromiumPane (`ChromiumPane.tsx:903`). Only ChromiumPane consults the menu-handled timestamp (`wasHandledByMenu`, `:902-912`); the shell does not. When the key reaches JS, the shell adds a store-only tab and the pane adds an engine tab — duplicates (and the shell’s tab defaults to `astrogenesis.net`, `appStore.ts:118`).
- The command palette advertises `⌘1` for “Research Chat” (`CommandPalette.tsx:37`), but there is no global `Meta+1` binding; the only digit bindings are ChromiumPane’s per-tab switch while that pane is mounted (`ChromiumPane.tsx:891-897`; `AppShell.tsx:26-44`).
- `Escape` only closes the command palette (`AppShell.tsx:43`), not the inspector or a modal, contradicting `UI_REDESIGN_v4.md:229`.
- `USER_GUIDE.md:115-123` documents `Cmd+P` for Privacy, `Cmd+L` for Audit, `Cmd+1` for Research, and `Cmd+K` to focus the chat input. Actual bindings are `Cmd+Shift+P`, `Cmd+L` → Logs, no `Cmd+1`, and `Cmd+K` → command palette. The documented first step (“press Cmd+K, type your question”, `USER_GUIDE.md:21`) does not work.
- Agent Browser’s primary actions are mouse-first: rows are click-only and the click affordance is hover-revealed (`AgentBrowserPane.tsx:636-674`). The ref/type inputs are reachable by Tab, but selecting the ref in the first place requires a click or typing its number from memory.

---

## 9. Q8 — Gaps vs consumer agentic browsers (exists vs stub)

| Consumer pattern (2026) | Jambu status | Evidence |
|---|---|---|
| Persistent side panel beside the page | **Absent.** Chat is a full-canvas tab; you cannot chat while browsing. The Inspector is a global knowledge/sources panel, not an agent panel. | `App.tsx:206-213,255-260`; `InspectorPanel.tsx:17-21` |
| Agent-owned tab / “agent is here” indicator | **Absent.** Tabs are user tabs; nothing marks agent activity. | `ChromiumPane.tsx:1344-1390` |
| Agent acts in the user’s logged-in session | **Absent.** Ephemeral profile by default; agent sessions have no storage state; chat agent has a fresh headless context. | `manager.rs:20-38`; `browser_sessions.py:81-88`; `builtin_tools.py:37-45` |
| Per-site permission prompt (allow once/site/all/decline) | **Absent.** | grep; `AgentBrowserPane.tsx:266` |
| Pause / take over any time | **Manual and partial.** Needs a session id; doesn’t pause navigation; impossible for chat. | `ChromiumPane.tsx:1448-1454`; `browser_agent.py:616-623` |
| Purchase / checkout confirmation | **Absent.** Risk words include `buy`/`pay`/`checkout`, but the UI pre-approves. MeshPay is crypto settlement, not commerce. | `browser_agent.py:152-160`; `AgentBrowserPane.tsx:324`; `Sidebar.tsx:59` |
| Wallet / payments | **Different feature.** MeshPay payout planning/anchoring; vault autofill. No checkout, no merchant allowlist, no spend limit. | `MeshPayPanel.tsx`; `ChromiumPane.tsx:735-806` |
| Memory the user can inspect and forget | **Exists, but disconnected.** Four-store memory + manual panel; no per-run “what I remembered”, no forget-from-run, no memory events in the timeline beyond generic tool rows. | `MemoryPanel.tsx`; `AgentTimeline.tsx:34-45`; `JAMBUBROWSER_REPORT_2026.md:234-246` |
| Background tasks + notifications | **Partial.** Missions/monitors run server-side; no notifications; no run tray. | `MissionsPanel.tsx`; `Cargo.toml:26` vs `lib.rs:162-164` |
| Multi-tab agent workflows | **Absent.** One page per session; one session per pane. | `browser_agent.py`; `AgentBrowserPane.tsx:53` |
| Live step receipts / replay | **Backend yes, UI no.** | `browser_sessions.py:602-605`; grep |
| Mobile companion that can watch/take over | **Absent.** iOS is a dashboard/run-task/terminal app; no live browser view or takeover. | `ios-app/Jambubrowser/Views/Run/RunTaskView.swift`; `JambubrowserKit/Services/GatewayService.swift` |

---

## 10. Prioritized gap list

### P0 — breaks the core promise or is unsafe

| # | Gap | Evidence | User impact |
|---|---|---|---|
| P0-1 | **Approvals are hard-coded off in the only agent-capable pane.** `require_approval:false`, `scrub_pii:false`, `allow_private:true`, and every action sent with `approve:true`, bypassing the `buy/pay/delete/submit` classifier. | `AgentBrowserPane.tsx:266-268,324`; `browser_agent.py:152-160,785-800` | An agent can perform irreversible actions with no consent, on the surface that looks most trustworthy. Directly contradicts `JAMBUBROWSER_REPORT_2026.md:83-90` and `LOCAL_AGENTS.md:110-116`. |
| P0-2 | **The user cannot watch or take over the agent they are talking to.** Chat drives a hidden headless Playwright context; the visible browser is a different engine. | `App.tsx:117-190,208-213`; `builtin_tools.py:24-45,267-357`; `ChromiumPane.tsx:176` | “Watch it / take over” is impossible for the primary flow. The live-view work is spent on a pane that runs no agent. |
| P0-3 | **Stop does not stop a run.** `handleStop` aborts a controller that is never assigned in the default path; `runAgentStream` has no signal. | `App.tsx:135-137,192-196`; `utils/agent.ts:24-63` | A runaway browsing run cannot be cancelled from the UI. Basic control failure. |
| P0-4 | **Source-chip navigation is discarded on Tauri.** Adding a store tab then remounting ChromiumPane reconciles to the engine’s tabs and replaces the store. | `ChatPane.tsx:35-40`; `ChromiumPane.tsx:483-493`; `appStore.ts:179-191` | The flagship “click a source to verify the claim” gesture fails after the engine has any tab. Trust bridge broken. |
| P0-5 | **No run record, no receipts UI, no persistence.** The conversation is memory-only; receipts/evidence endpoints are unused; reload loses everything. | `appStore.ts:50,90`; `sessionRestore.ts:9-11`; `browser_sessions.py:602-605`; grep | “See what happened” is impossible after the fact; the strongest trust differentiator is invisible. |
| P0-6 | **The chat agent is unrestricted, invisible, and outside the untrusted-content boundary.** No allowlist, no approvals, no PII scrub; HIGH-risk tools ungated (`risk_level` is advisory only); `browser_navigate/click/extract/fill` are not in `UNTRUSTED_TOOLS`, so page prose reaches synthesis unfenced. | `builtin_tools.py:267-357,504-512`; `agent/tools.py:35-42`; `core/observations.py:34-40,57-63,119-121`; `agent/loop.py:612-633` | The most-used agent path has the weakest rails, contradicting the product thesis. |

### P1 — the difference between “demo” and “daily driver”

| # | Gap | Evidence |
|---|---|---|
| P1-1 | Takeover requires manually typing a session id; the banner can claim “agent paused” with no session; `navigate` is not paused. | `ChromiumPane.tsx:190-197,1448-1454`; `browser_agent.py:616-623` |
| P1-2 | Agent Browser sessions orphan on unmount (5-min TTL, max 4) and cannot be listed/closed. | `AgentBrowserPane.tsx:244-250,152-158`; `browser_agent.py:50-55`; `browser_sessions.py:319-322` |
| P1-3 | Refusal reasons are flattened to `HTTP 403`; `blocked` vs `failed` is invisible. | `AgentBrowserPane.tsx:294-296,328-330`; `browser_sessions.py:28-33` |
| P1-4 | The Agent Browser is a one-host kiosk: the URL bar invites navigation but the allowlist never widens. | `AgentBrowserPane.tsx:254-279,281-308`; `sessionUtils.ts:78-82` |
| P1-5 | No provider/model picker; `activeModel` is a dead label; no API-key entry. | `SettingsPanel.tsx:129-152`; `appStore.ts:88,101`; `TopBar.tsx:32-35` |
| P1-6 | Settings’ privacy toggle does not call the backend, so the label can lie. | `SettingsPanel.tsx:195-219` vs `PrivacyControls.tsx:66-79` |
| P1-7 | Onboarding is a marketing tour with no setup, no permissions, no first task. | `OnboardingWizard.tsx:15-57` |
| P1-8 | No run history / resume / unified task list; chat, missions, monitors, recordings are separate objects. | `App.tsx:114`; `useAgentWebSocket.ts:26-35`; `MissionsPanel.tsx`; `RecordingsPanel.tsx` |
| P1-9 | No desktop notifications for background missions/monitors; Tauri plugin never initialised. | `Cargo.toml:26`; `lib.rs:162-164`; `capabilities/default.json:15` |
| P1-10 | Keyboard conflicts: ⌘L (Logs vs URL), ⌘T (three handlers), advertised ⌘1 unbound, Escape scope wrong. | `AppShell.tsx:26-44`; `ChromiumPane.tsx:891-916`; `CommandPalette.tsx:37`; `lib.rs:178-180` |
| P1-11 | A11y: no live regions; unlabeled/dead chat buttons; mouse-only AX rows; click-only frame; no reduced motion. | `ChatPane.tsx:85-103`; `AgentTimeline.tsx:218-253`; `AgentBrowserPane.tsx:419-428,575-590,636-674` |
| P1-12 | Native mode leaves audit/find/copy/DevTools enabled while the visible page is a different engine; contradicts the plan’s capability matrix. | `ChromiumPane.tsx:1180-1220,1487-1492`; `MULTIWEBVIEW_PLAN.md:44-46` |
| P1-13 | Confirmation inversion: privacy mode and history clearing confirm; agent pay/delete/submit do not. | `PrivacyControls.tsx:82-89`; `HistoryPanel.tsx:138`; `AgentBrowserPane.tsx:324` |
| P1-14 | No side panel: chat and browsing are mutually exclusive canvases. | `App.tsx:198-251`; `InspectorPanel.tsx:17-21` |
| P1-15 | No agent-owned tabs or per-tab agent indicator; no “agent opened this tab” history. | `ChromiumPane.tsx:1344-1390` |
| P1-16 | Telemetry/Agent Room are disconnected from per-step reality: one telemetry event per run, and the reasoning trace can never populate because `broadcast_agent_reasoning` is defined but never called. | `backend/routes/v2.py:152-171`; `backend/engine_runtime.py:439-447`; `AgentView.tsx:41-49`; `TelemetryPanel.tsx:29-38` |

### P2 — polish, honesty, and parity

| # | Gap | Evidence |
|---|---|---|
| P2-1 | Answer text is not token-streamed; the character reveal is cosmetic. | `App.tsx:172-176`; `MessageCard.tsx:26-48`; `backend/agent/loop.py:663-678` |
| P2-2 | Timeline discards tool args/results and truncates detail; no expandable step. | `AgentTimeline.tsx:90-101`; `backend/agent/events.py:67-74` |
| P2-3 | Sources are hostname-only chips; Inspector shows last message only; no inline citations. | `MessageCard.tsx:116-158`; `InspectorPanel.tsx:12-21` |
| P2-4 | Cost/tokens are post-hoc only; no pre-run estimate, budget, or per-step cost. | `MessageCard.tsx:85-97`; `AgentTimeline.tsx:229-235`; `StatusBar.tsx:108-111` |
| P2-5 | Default landing is a feature map; default tabs point at `astrogenesis.net`. | `appStore.ts:87,93,118`; `AbilitiesGrid.tsx:145-148` |
| P2-6 | Dead UI: mic/paperclip, “Lock vault” menu item, timeline Dismiss no-op. | `ChatPane.tsx:85-103`; `CommandPalette.tsx:147-149`; `ChatPane.tsx:74` |
| P2-7 | A running agent has no global presence: `AgentWorking` lives inside the chat scroll, and the sidebar pulse only animates the currently-active nav item, so the Agent/Research entry never signals “working”. | `Sidebar.tsx:94`; `AgentWorking.tsx:74-96`; `ChatPane.tsx:68-77` |
| P2-8 | No reduced-motion support despite motion-heavy surfaces. | grep; `UI_REDESIGN_v4.md:184-188,211-213` |
| P2-9 | iOS has no live browser view/takeover; it is dashboard + run-task + terminal. | `ios-app/Jambubrowser/Views/Run/RunTaskView.swift:28-76`; `ios-app/JambubrowserKit/Services/GatewayService.swift:33-42` |
| P2-10 | Docs and UI disagree on shortcuts, default tab, login-session claim, native-mode capability gating, and “pick a provider”. | `USER_GUIDE.md:19-25,115-123`; `AI_BROWSER_COMPARISON_2026.html:183`; `AbilitiesGrid.tsx:60`; `MULTIWEBVIEW_PLAN.md:44-46` |

---

## 11. Eight changes that would most improve “browser as an agent tool”

Ordered by leverage. Each is scoped so it can ship independently.

### 1. Make the chat agent drive the visible browser (P0-2, P0-6)

Replace the hidden headless Playwright built-ins with a **bound agent session** that the UI owns:
- On “Ask”, create/reuse a `/browser/sessions` session with the site allowlist and `require_approval:true`.
- Route `browser_navigate/click/type/extract` to that session (or expose the session’s `act` verbs to the tool layer) instead of the module-level `_page` singleton (`backend/agent/builtin_tools.py:24-45`).
- Stream the session’s frames and `/events` into a docked agent view next to the chat.
- Keep the existing AX panel (`AgentBrowserPane.tsx:619-676`) as the “what the model sees” tab.

Why first: it collapses three browsers into one and makes “watch” physically possible. Without it, every other trust feature is attached to the wrong pane.

### 2. Introduce one `AgentTask` object and a Run Center (P0-5, P1-8)

Define a single client-side task model:
```
AgentTask { id, goal, kind, status, sessionId, plan, steps[], approvals[], artifacts[], cost, origin, createdAt }
```
- Use the SSE `run_id` as the canonical id and have `/v2/agent/run` broadcast the same id as its `task_id` (`backend/routes/v2.py:150-155`; `backend/agent/events.py:35-46`).
- Persist tasks (IndexedDB or backend `/agent/runs`) and render one “Runs” list with status, origin (chat / MCP / mission), duration, cost, and “open live view”.
- Migrate missions, monitors, recordings, and QA cases to reference the same task id where they represent the same kind of work.

Why: the app currently has five ID spaces and no place to return to. A run object is the backbone for history, replay, notifications, and audit.

### 3. Build a real approval UX (P0-1, P1-13)

Two levels, not a prompt per click:
- **Plan approval** before execution: render `plan_created` as an editable step list with Approve / Skip / Edit (the data already exists; `AgentTimeline.tsx:75-80` throws it away).
- **Risk-tiered action approval** during execution: for `classify_risk` hits (`buy/pay/delete/submit/…`, `browser_agent.py:152-160`) pause and show the element, the page, and the reason, with **Allow once / Allow for this site / Decline**. Add a session-scoped “allow for this site” token so repeat clicks don’t fatigue.
- Set `require_approval: true` by default in the UI, stop sending `approve:true` (`AgentBrowserPane.tsx:266,324`), and render the engine’s refusal `reason`/`message` instead of `HTTP 403`.
- Add the same gate to the generic agent loop for HIGH-risk tools (`code_exec`, `browser_fill`, `browser_click`), since `risk_level` is currently decorative (`agent/tools.py:35-42`).

Why: this is the product’s stated differentiator and the only way “approve it” becomes a real step in the journey.

### 4. Make takeover automatic and honest (P1-1, P1-2, P1-15)

- Bind the agent session id to the browser tab/task at creation; remove the manual “agent session id” field (`ChromiumPane.tsx:1448-1454`).
- Add an “agent tab” visual state: cursor/badge on the tab, a persistent “Agent is controlling this tab” chip, and a **Take over** button that flips the flag and disables agent actions.
- Make `navigate` honour `human_takeover` too (`browser_agent.py:616-623`), and make the banner state derive from the engine response, never from local optimism (`ChromiumPane.tsx:190-197`).
- Close sessions on pane unmount or show a session tray with an explicit close; don’t let orphans hit the 4-session cap (`browser_agent.py:50-55`).

Why: takeover is the human safety net; today it is a hidden developer switch.

### 5. Surface receipts and replay as first-class UI (P0-5, P2-2)

- Add a “What happened” drawer per task: step #, action, target, URL, outcome (`ok/blocked/reverted`), timestamp, duration, screenshot thumbnail, and a copyable hash.
- Fetch `/browser/sessions/{id}/receipts` and `/screenshot` (`browser_sessions.py:602-605,628-640`); show the Merkle root and an “Export evidence” button wired to `/evidence`.
- Add “Record this task” on the agent view (POST `/browser/sessions/{id}/record`, `:607-625`) and make Recordings replayable from the run list instead of requiring `curl` (`RecordingsPanel.tsx:134-142`).
- Make each timeline row expandable to show `args` and `result` (`backend/agent/events.py:67-74`), with an “open page” action.

Why: this turns the strongest backend asset into the most visible reason to trust the product.

### 6. Add a persistent agent side panel (P1-14)

- Keep the page canvas; add a right-side or bottom-docked agent panel that is available in the Browser pane: goal input, current step, live thumbnail, Take over, Stop, cost.
- Reuse the existing Inspector slot (`AppShell.tsx:68-80`) but make its content task-aware: current plan, current tool call, approvals, sources for the current page.
- This is the single biggest consumer-parity gap versus Comet/Gemini-in-Chrome/Edge Copilot, all of which put the agent beside the page rather than in a separate tab.

Why: “ask, watch, approve, take over” must happen without losing sight of the page.

### 7. Fix the control plane and the first run (P1-5, P1-6, P1-7, P1-10, P0-3)

A single “make it behave” workstream:
- Pass an `AbortSignal` through `runAgentStream` and assign it to `abortRef`; make Stop actually abort (`App.tsx:135-137,192-196`; `utils/agent.ts:24-63`).
- Resolve the `⌘L`/`⌘T` collisions: one shortcut owner (native menu), with the webview handlers consulting the same handled-timestamp map for all shortcuts, not just ChromiumPane (`AppShell.tsx:26-44`; `ChromiumPane.tsx:891-916`; `lib.rs:178-180`).
- Fix source-chip navigation: navigate the existing tab or create the engine tab explicitly before switching, and make tab reconciliation additive rather than replacing a pending tab (`ChatPane.tsx:35-40`; `ChromiumPane.tsx:475-517`).
- Make Settings’ privacy choice call `POST /privacy/mode` and hydrate the store from `/privacy/report` on boot (`SettingsPanel.tsx:195-219`; `PrivacyControls.tsx:44-79`).
- Replace the marketing onboarding with a real setup: engine status/start, provider key + model pick (or “use local Ollama/MLX”), local-only choice, permission defaults, and one sample task. Remove the dead model pill or wire it (`TopBar.tsx:32-35`; `SettingsPanel.tsx:129-152`).

Why: these are small, independent fixes that remove the “demo only” feel and restore user control.

### 8. Accessibility and honesty pass on agent surfaces (P1-11, P2-1, P2-8)

- Add `role="log"`, `aria-live="polite"`, and `aria-busy` to the message list and timeline; throttle announcements (do not announce every step token).
- Label every icon-only button; remove or implement the mic/paperclip.
- Make AX rows keyboard-selectable (`tabIndex=0`, Enter to click), make the live frame focusable with a documented “type into selected ref” path, and add `aria-label`s to the viewport.
- Respect `prefers-reduced-motion` around event animations, pulsing rings, and the Agent Room.
- Either stream the answer token-by-token from the engine or stop animating a finished answer as if it were streaming; label the character reveal as formatting, not progress (`MessageCard.tsx:26-48`).

Why: an agent you cannot perceive or operate from the keyboard is not an agent tool; it is a demo.

---

## Appendix A — Doc-vs-code contradictions worth fixing

| Claim | Doc | Code |
|---|---|---|
| Agent browsing “acts inside your logged-in session” | `AI_BROWSER_COMPARISON_2026.html:183` | Fresh ephemeral profile by default (`manager.rs:20-38`); agent sessions have no storage state (`browser_sessions.py:81-88`); chat agent uses a new headless context (`builtin_tools.py:37-45`) |
| “Approval gates … irreversible-element classification” | `JAMBUBROWSER_REPORT_2026.md:83-90`; `LOCAL_AGENTS.md:110-116` | Backend implements them (`browser_agent.py:785-800`); the UI disables and force-approves them (`AgentBrowserPane.tsx:266,324`) |
| “Native tabs: downloads/find/copy disabled” | `AI_BROWSER_COMPARISON_2026.html:303`; `MULTIWEBVIEW_PLAN.md:44-46` | Buttons remain enabled and mostly target the CDP tab (`ChromiumPane.tsx:1180-1220,1487-1492`) |
| “Plan Surface — pre-execution step list with approve/skip/edit” | `UI_REDESIGN_v4.md:67-68` | Not built; plan collapses to one line (`AgentTimeline.tsx:75-80`) |
| `code_exec` is “gated on approval” | `builtin_tools.py:504-512` (registrar docstring) | HIGH risk is metadata only; the loop has no risk/approval branch (`agent/tools.py:35-42`; `agent/loop.py`) |
| “aria-live / role=log / reduced motion” | `UI_REDESIGN_v4.md:194-214` | None present (grep) |
| “Pick a provider” | `AbilitiesGrid.tsx:60` | Read-only list (`SettingsPanel.tsx:129-152`); `activeModel` dead (`TopBar.tsx:32-35`) |
| Shortcut table (`Cmd+P`, `Cmd+L`, `Cmd+1`, `Cmd+K` focus input) | `USER_GUIDE.md:115-123` | `Cmd+Shift+P`, `Cmd+L`→Logs, no `Cmd+1`, `Cmd+K`→palette (`AppShell.tsx:26-44`) |
| “Tap to take over” parity with consumer browsers | `JAMBUBROWSER_REPORT_2026.md:89-90` | Manual session-id field, no linkage, `navigate` not paused (`ChromiumPane.tsx:1448-1454`; `browser_agent.py:616-623`) |

## Appendix B — Method and coverage

Read in full or targeted:
- `browser-app/src/App.tsx`, `store/appStore.ts`, `utils/agent.ts`, `utils/api.ts`, `utils/useAgentWebSocket.ts`, `utils/sessionRestore.ts`, `utils/useKeyboardShortcuts.ts`.
- `components/agent/*` (AgentRoom, AgentView, TelemetryPanel, InterruptionInput), `components/agentbrowser/AgentBrowserPane.tsx` + `sessionUtils.ts`, `components/browser/ChromiumPane.tsx` + `takeover.ts`, `components/chat/*`, `components/command/CommandPalette.tsx`, `components/inspector/InspectorPanel.tsx`, `components/history/HistoryPanel.tsx`, `components/monitors/*`, `components/missions/*`, `components/recordings/*`, `components/privacy/PrivacyControls.tsx`, `components/settings/SettingsPanel.tsx`, `components/onboarding/OnboardingWizard.tsx`, `components/abilities/AbilitiesGrid.tsx`, `components/layout/*`.
- `browser-app/src-tauri/src/lib.rs`, `commands/chromium.rs`, `commands/stream.rs`, `commands/agent.rs`, `chromium/manager.rs`, `chromium/settings.rs`, `chromium/native_view.rs`, `Cargo.toml`, `capabilities/default.json`.
- Python surfaces the UI calls: `backend/routes/v2.py`, `backend/routes/browser_sessions.py`, `backend/routes/browser.py`, `backend/routes/research.py`, `backend/agent/loop.py`, `backend/agent/events.py`, `backend/agent/builtin_tools.py`, `backend/agent/tools.py`, `backend/modules/browser_agent.py`.
- Docs: `docs/AI_BROWSER_COMPARISON_2026.html`, `docs/MULTIWEBVIEW_PLAN.md`, `docs/UI_REDESIGN_v4.md`, `docs/USER_GUIDE.md`, `docs/LOCAL_AGENTS.md`, `docs/JAMBUBROWSER_REPORT_2026.md`; `README.md` relevant rows.
- `ios-app/`: `JambubrowserApp.swift`, `Views/Run/RunTaskView.swift`, `Views/Sessions/SessionsListView.swift`, `Services/NotificationService.swift`, `JambubrowserKit/Services/GatewayService.swift`.

Not verified at runtime: exact screencast FPS, native-view layout/focus behaviour on Windows, and whether Tauri menu accelerators always consume ⌘T before the webview (the code has guards, but the multi-handler risk is real).
