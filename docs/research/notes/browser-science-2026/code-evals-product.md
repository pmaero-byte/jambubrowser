# Browser science 2026 — code, evals, and agent-browsing product audit

**Branch:** `agent-browser-p0`
**Audited state:** working tree, which contains the uncommitted P0 / egress /
security-gaps tranche on top of `cf47093` (2026-11-10). Line numbers are for the
working tree, not `HEAD`.
**Mode:** code investigation only. No code was changed.
**Method:** static reading of the files named in the brief, static counting of
`def test_*`, and inspection of the UI/transport paths. The test suite was not
executed: in this checkout `.venv` points at `/Users/prabaharan/.venvs/mlx`,
which points at the missing `/private/tmp/dt_venv`; system `python3` has no
`pytest`. That is itself a reproducibility finding, and it means the
"700 passed, 1 skipped" line in the readiness report is not independently
verifiable here.

---

## Verdict

The repository has a genuinely strong **control and evidence model on paper**,
and the public framing is much more honest than the previous README. But the
"research-grade evidence standard" is still a **protocol, not an achieved
state**:

- the suites that support the browser/egress/gap claims do **not run in CI**;
- the eval tasks that exist still contain wrong gold answers and vacuous
  substring graders;
- there is no standard web-agent benchmark, no baseline, no seed/repeat run,
  and no cost/token accounting for the agent path;
- the product still cannot take a task in the agent-browser pane, approve an
  individual action, stop the default chat run, resume a paused task, or show
  receipts;
- the "air-gapped" and "single egress policy" headlines are stronger than the
  implementation, because legacy browser tools and one benchmark loader bypass
  the policy entirely.

The right summary is: **strong rails, honest agenda, pre-research-grade
evidence, and a UX that still separates "the agent" from "the browser".**

---

## 1. CI: what actually runs

### 1.1 Workflow truth table

| Workflow | What it runs | Browser/egress/gap tests? | Real Chromium? | Quality gate? |
|---|---|---|---|---|
| `.github/workflows/test.yml` backend | 40 named `tests/test_*.py` files (lines 54-70), plus code-health and two MCP smoke tests | **No.** No `test_browser_*`, `test_egress.py`, `test_security_gaps.py`, `test_agent_browser_p0.py` | **No.** Installs only `sqlite3` (lines 27-35); never runs `playwright install` | Code-health only (lines 37-45) |
| `.github/workflows/test.yml` frontend | `typecheck`, `lint`, `npm test` (Vitest), `build` (lines 84-91) | No AgentBrowserPane/gaps/network-mode tests exist; only `sessionUtils.test.ts` | **No** | Typecheck/lint/unit only |
| `.github/workflows/test.yml` backend-integration | `tests/test_engine.py` (lines 93-118) | No | No (TestClient, no Playwright) | No |
| `.github/workflows/audit.yml` | Installs Chromium (line 35), starts engine, audits the **PR URL** (lines 37-60) | No; it is the audit product, not the browser-agent test suite | **Yes, but not tests** | Fails only on a critical audit finding |
| `.github/workflows/release.yml` | Builds/signs bundles (lines 132-169) | No | Build only | None |

Static count: **2,546 `def test_*` functions in `tests/`**. The backend job
names 40 files containing roughly **850** test functions (a few MCP tests are
deselected), about one-third of the tree. The suites that directly support the
new claims are outside it:

- `tests/test_browser_*.py`: **391** test functions, **0** in CI.
- `tests/test_bench*.py`: **89** test functions, **0** in CI.
- `tests/test_egress.py`: **16** tests, **0** in CI.
- `tests/test_security_gaps.py`: **10** tests, **0** in CI.
- `tests/test_agent_browser_p0.py`: **18** tests, **0** in CI.
- `tests/test_eval_cert.py`: not in CI.

Only `tests/test_browser_diagnosis.py` launches Chromium (`pw.chromium.launch()`
at lines 18, 43-50, 58-87); it is skipped when Chromium is unavailable
(lines 85-87) and is not in `test.yml`. The audit workflow is the only CI job
that installs Chromium, and it does not run a single pytest file.

### 1.2 The "eval in CI" claim

`tests/test_eval_cli.py:45-80` does invoke
`python -m backend.eval run --suite smoke --provider mock` as a subprocess.
But it is a **wiring/JSON-shape test**, not a benchmark gate:

- it explicitly tolerates a non-zero exit ("The CLI may exit non-zero if pass
  rate is below threshold; that's expected for the mock", lines 64-66);
- it only asserts that `run_id`, `suite`, `passed`, `total` and `results` exist
  (lines 67-78);
- there is no `--min-pass-rate` in CI and no baseline comparison.

So `docs/EVAL.md:165-173` still describes a gate that does not exist. The
"smoke suite runs on every push" sentence is at best true only in the sense
that a mock smoke run happens inside a unit test.

### 1.3 Regression gates, seeds, repeats, cost

- **Only regression gate:** code-health (`test.yml:37-45`), which compares file
  size/docstring/duplicate-definition/silent-except metrics to
  `docs/code_health_baseline.json`. It says nothing about browser behaviour.
- **No eval/bench baseline file and no eval/bench CI gate.**
- **No model seed.** Eval sets `temperature=0.0`
  (`backend/eval/harness.py:233-239`) but no seed; "temperature 0" is not
  determinism across providers.
- **No repeat runs.** `docs/EVAL_CERTIFICATES.md:78-80` says "One run, one
  certificate. No repeated-run variance analysis yet."
- **Cost/token tracking is partial:** simple eval mode stores usage and cost
  (`harness.py:284-294`); agent eval mode stores tokens but **never sets
  `cost_usd`** (`harness.py:276-283`), so `use_agent=True` tasks report $0.
  Bench records no tokens or cost at all (`backend/bench/agent.py:225-241`
  returns only `resp.content`).
- **CI runs egress tests in the wrong mode:** `tests/conftest.py:27` sets
  `JAMBU_EGRESS_MODE=online` for the whole suite, so ordinary integration tests
  do not exercise the product's `offline` default. `test_egress.py` resets the
  mode and tests the policy unit, but there is no real-browser offline test.

### 1.4 Real Chromium, real network paths

- No CI test drives the hardened `BrowserAgentSession` against a real page.
- `test_browser_agent.py:1-6` says the real Playwright path is exercised by
  "live verification and the audit pipeline tests"; the live verification is
  the manual three-step transcript in `docs/BROWSER_SESSIONS.md:80-92`, and the
  audit pipeline does not exercise the agent session.
- `test_agent_browser_p0.py` uses `_Page` / `_TaskSession` fakes
  (lines 88-103, 180-215, 351-378).
- `test_egress.py` uses `httpx.MockTransport` (lines 84-118), not a browser.
- `test_security_gaps.py` uses `FakeSession` / `FakePage` (lines 29-52); the
  "exposed .env" case is a dictionary, not a fixture app.

**Answer to Q1:** the browser, egress, gap, P0 and bench suites are not in CI;
no test job runs real Chromium; there are no eval/bench regression gates,
seeds, repeats, or end-to-end cost tracking.

---

## 2. Benchmark credibility

### 2.1 Is there a standard web-agent benchmark?

**No.** There is no WebArena, WebArena-Verified, VisualWebArena, WebVoyager,
Mind2Web, Online-Mind2Web, BrowserGym or WorkArena integration anywhere in the
tree. The names appear only in prose and in `docs/RESEARCH.md` as planned work.

`webarena-mini` is eight self-contained prompts with no URL, no page state and
no tool-call assertion (`backend/eval/tasks/webarena_mini.py:1-9,19-123`).
All can be answered from model knowledge. `docs/EVAL.md:3-10` says this
honestly; `docs/EVAL.md:47` still calls it "Browser-based task completion",
which is not what it measures.

### 2.2 Deterministic and self-graded?

- **Deterministic inputs, yes.** The 77 eval tasks are fixed prompts with
  hard-coded expected strings. The default grader is any-of substring matching
  (`backend/eval/harness.py:197-212`), with a partial-credit fallback.
- **Agent behaviour is not deterministic.** There is no seed, no repeat, no
  fixed browser/build record, and `temperature=0` is only a request parameter.
- **"Self-graded" in the weak sense:** the harness grades the model's own
  generated answer with a string check. There is no state evaluator, no code
  execution, no independent judge and no human validation. The agent's
  step-verifier is LLM-based, but it decides whether a step advanced, not
  whether the task is correct.
- **No tool trace.** Agent mode counts `tool_called` events
  (`harness.py:250-260`) but does not record which tool, URL, selector or DOM
  state; the eval cannot tell whether the agent used the hardened session or
  the legacy unrailed browser tools.

### 2.3 Gold answers are still wrong

| Task | Code says | Correct / problem | Evidence |
|---|---|---|---|
| `gaia.l3.nobel_physics_2025` | Hopfield, Hinton, "machine learning", "neural network" | Those are the **2024** winners. 2025 physics was Clarke, Devoret and Martinis (macroscopic quantum tunnelling). A correct answer fails; a 2024/2025 confusion passes. | `backend/eval/tasks/gaia.py:128-138` |
| `gaia-mini` Q7 (two trains) | 11:36 / 11:36 AM / 11.6 hours | At 10:00 train A has gone 60 mi; 140 mi remain; closing speed 140 mph → meet at **11:00**. | `backend/eval/tasks/gaia_mini.py:99-107` |
| `gaia.l2.distance_compute` | 598.1 / 598 / 598.0 | `sqrt(330² + 500²) = 599.08…`. A correct "599.1" fails. | `backend/eval/tasks/gaia.py:90-98` |
| `gaia-mini` Q3 ("CEO of the company that makes Python") | Sam Altman | Python is maintained by the PSF, not a company; Altman is OpenAI. No valid gold answer. | `backend/eval/tasks/gaia_mini.py:49-59` |
| `gaia.l2.python_creator` | Guido van Rossum **or** 1991 | Any-of grading means "Guido" alone passes; the year is never required, although the prompt asks for both. | `backend/eval/tasks/gaia.py:77-87`; `harness.py:206` |
| `webarena-mini` W6 | Node.js / node / **"v"** | Any response containing the letter "v" passes. | `backend/eval/tasks/webarena_mini.py:85-96` |
| `webarena-mini` W8 | 37 / 13 / 14 / **"9"** | Any answer containing a 9 passes, e.g. "19 million". | `webarena_mini.py:111-123` |
| `webarena-mini` W2 | PostgreSQL / MySQL | Any-of grading means "PostgreSQL" alone passes a comparison task. | `webarena_mini.py:31-39` |

The problem is not only the four bad golds. Any-of substring grading collapses
multi-part answers to one token. The score is a token-presence score, not a
task-success score.

### 2.4 The other harness is retrieval, not browsing

`backend/bench` is a deterministic retrieval harness:

- local suite: 16 synthetic "Atlas Robotics" questions over 44 documents
  (`backend/bench/evals/local.jsonl`, `corpus.jsonl`);
- BrowseComp-Plus: a real dataset, but the documented run is 10 queries over
  a ~226-document pool, not the 830-query/100K-document benchmark
  (`docs/SEARCH_BENCHMARK_2026.md:195-212`);
- the loader caps `length` at 100 rows and never paginates
  (`backend/bench/suites.py:110-137`);
- `answer_in_text` is applied to the policy's **prediction**, not to the
  retrieved context (`backend/bench/runner.py:260-273`), so a model that
  already knows the answer can score without retrieving it;
- errored tasks are appended as `normalised=0.0` and included in the mean/CI
  (`runner.py:282-287`, `85-114`), contradicting
  `docs/SEARCH_BENCHMARK_2026.md:290-292` ("reported as an error, not a zero
  score");
- the 512-token context claim is not implemented: documents are sliced to
  1,500 chars each (`backend/bench/agent.py:113-127`);
- the agent CLI defaults to 8 rounds while the runner defaults to 25
  (`backend/bench/agent.py:130-136`; `runner.py:35`); the doc says 25.

Positive points worth preserving: deterministic graders, a real
BrowseComp-Plus loader with canary handling, bootstrap CIs over task resamples
(seed 0), and honest caveats about comparability. Those are a good foundation
for a retrieval regression suite, not for a browser-agent claim.

### 2.5 Baseline and gate

There is no committed baseline and no CI gate. The only comparative assertion
is `tests/test_bench.py:404-405` (`retrieval.mean > naive.mean`), and
`test_bench.py` is not in CI. `--min-pass-rate` exists only as a manual CLI
flag (`backend/eval/cli.py:149`). The `eval_cert` certificate can gate
manually, but not in CI, and it freezes task **IDs**, not content
(`backend/modules/eval_cert.py:61-74`).

**Answer to Q2:** no standard benchmark; deterministic in input but not in
agent behaviour; substring/self-graded; several gold answers are wrong; no
baseline and no CI gate. The retrieval benchmark is more credible than the
browser eval, but it is not a web-agent benchmark.

---

## 3. Evidence status: README/docs vs measurement

### 3.1 What is honest

- README's three-part framing is good: usable today / prototype / not claimed
  (`README.md:15-19`), and it explicitly says no standard benchmark score is
  claimed (`README.md:170,328`).
- `docs/EVAL.md:3-10` has a clear disclaimer that the 77 tasks are not official
  GAIA/WebArena/SWE-bench.
- `docs/EGRESS.md:10-18` says the air gap is application-layer, not a kernel
  firewall.
- `docs/RESEARCH.md:71-72` admits receipts are incomplete.
- The readiness report says tests were not executed (`:65`) and lists the
  post-report tranche honestly (`:680-699`).

### 3.2 Remaining overclaims

| Claim | Why it is not supported | Evidence |
|---|---|---|
| "Air-gapped local browsing" / "air-gapped default" | The policy is application-layer (acknowledged), **and** the legacy browser tools and the bench loader bypass it. The headline should be "no public egress by policy", not "air-gapped". | `README.md:17,91`; `docs/EGRESS.md:14-18`; `backend/agent/builtin_tools.py:20-38`; `backend/bench/suites.py:104-107` |
| "One policy covers browser routing, navigation and engine HTTP" | True for hardened `BrowserAgentSession` + `make_async_client` paths. False for the legacy `browser_navigate/click/extract/fill` Playwright singleton, the desktop `ChromiumPane` browser, and `urllib.request` in the BrowseComp loader. `NetworkPolicy.decide` also logs and continues on an internal exception, so the "fail closed" property is not total. | `README.md:93-107`; `backend/agent/builtin_tools.py:20-38,266-357`; `backend/modules/browser.py:368-377`; `backend/modules/browser_debug.py:147-169` |
| "Delete account cannot be clicked by an injected instruction" | Still in the docs. `approve` is a normal MCP/tool argument (`backend/mcp_tools/browser_sessions.py:176-195`); the coordinate `/input` route calls `send_input` without the risk classifier (`backend/modules/browser_agent.py:1961-1984`; `backend/routes/browser_sessions.py:723-726`). There is no human-bound one-time token. | `docs/BROWSER_SESSIONS.md:70`; `README.md:65` (which admits the limit) |
| "Every step — including refusals — is appended" | `unknown_ref`, `unknown_action` and unsupported actions raise before `_record` (`browser_agent.py:792-812`); a dispatch that raises writes no failed step; the log truncates at 200 (`:512-529`). README M5 admits this, so the docs contradict each other. | `docs/BROWSER_SESSIONS.md:73`; `README.md:81` |
| "Probes never leave the tested origin" | `_probe()` calls `http_request`, which follows redirects while the network policy allows them (`backend/modules/browser_page.py:710-735`). A target can 302 a probe path to another allowlisted host. Same-origin is not enforced on redirect. | `docs/BROWSER_SESSIONS.md:118-119`; `backend/modules/security_gaps.py:431-460` |
| "Every `browser_task` result carries a `security` block" | Early errors, invalid URLs and `EgressBlocked` return `security: None` or no security key at all. | `README.md:111`; `backend/agent/builtin_tools.py:448-458,557-572` |
| "Live browser check: Yes" for ref integrity, browser_task, egress, security gaps | No automated test in the repo drives those mechanisms in a real browser. The evidence is fake pages, `MockTransport`, `FakeSession`, and one manual three-step transcript. The "local fixture, exposed .env" case is a dict in `test_security_gaps.py`, not a fixture. | `README.md:157-169`; `docs/index.html:233-248`; `tests/test_agent_browser_p0.py:88-103,180-215,351-378`; `tests/test_egress.py:84-118`; `tests/test_security_gaps.py:29-52`; `docs/BROWSER_SESSIONS.md:80-92` |
| "700 passed, 1 skipped" | A local claim with no committed report, no CI run, and no reproducible command in the repo. The suite cannot run in this checkout (`pytest` absent; `.venv` dangling). The static tree has 2,546 tests, so 700 is a subset, not "the suite". | `docs/research/agent-browser-readiness-2026.md:690-691`; `.venv` symlink; `python3 -c "import pytest"` fails |
| "`test.yml` runs the smoke suite on every push" / "use as a CI gate" | The only invocation is the mock JSON-shape test, which tolerates failure and asserts no pass rate. No `--min-pass-rate` in CI. | `docs/EVAL.md:44,165-173`; `tests/test_eval_cli.py:45-80`; `.github/workflows/test.yml:54-70` |
| "Protocol-faithful: 512 tokens" / "error not zero" | 512 tokens is not implemented; errors are included as zeros. | `docs/SEARCH_BENCHMARK_2026.md:185-186,290-292`; `backend/bench/runner.py:282-287`; `backend/bench/agent.py:113-127` |
| "Risky elements still require the engine's approval path" (UI) | When the pane's Approve checkbox is on, `approve: true` satisfies the risk gate; there is no second human confirmation. When it is off, `require_approval: true` blocks ordinary actions too. It is not a middle, per-action state. | `AgentBrowserPane.tsx:565-577,364`; `browser_agent.py:840-852` |
| "Security grade" in the pane | The grade/score is a weighted communication device, not a calibrated security measurement. The pane shows it without the API's disclaimer, evidence, remediation or `openings`. | `AgentBrowserPane.tsx:708-729`; `backend/modules/security_gaps.py:82-98` |

### 3.3 The success-rate question

There is no agent success rate in the README, which is correct. But:

- `docs/EVAL.md:155-161` prints a "representative" table with 90% Anthropic
  success and token/cost numbers, with no run ID or artifact. That is easy to
  quote as a result; it should be labelled synthetic or removed.
- `docs/SEARCH_BENCHMARK_2026.md:101-107` reports a single run
  (`0.7292`) with a CI over **task resamples**, not repeats; this conflicts with
  `docs/RESEARCH.md:355-357` ("We do not report a single-run number without a
  confidence interval and a repeat count").
- `docs/SEARCH_BENCHMARK_2026.md:198-202` reports BrowseComp `0.30` on 10
  queries / ~226 docs with no committed artifact.

**Answer to Q3:** the top-level framing is honest, but the evidence table,
"air-gapped" headline, "single egress" claim, "Delete account" claim, "every
step receipted" claim, "probes never leave origin" claim, and "700 passed"
line do not meet the standard the repository says it is holding itself to.

---

## 4. Agent UX: the journey

| Stage | Can the user do it? | What actually happens | Evidence |
|---|---|---|---|
| **Ask a task** | Partial | Chat can ask a free-text task. `AgentBrowserPane` only accepts a URL; it has no goal/task input. | `ChatPane.tsx:95-118`; `AgentBrowserPane.tsx:534-546` |
| **Watch it** | Partial | Chat shows a tool-name timeline, not the page. The live browser is in a different pane and is not the chat agent's session. `browser_task` opens and closes its own session, returns no `session_id`, and emits no UI event. | `AgentTimeline.tsx:82-108`; `backend/agent/builtin_tools.py:431-479,573-578`; `AgentBrowserPane.tsx:51-57` |
| **Approve actions** | No, not per action | The only control is a session-wide `Approve` checkbox, default **off**. When off, `require_approval: true` refuses all input actions. When on, every action gets `approve: true`, including risky elements. There are no approval cards, no "allow once / allow this site / decline", and no payload-bound token. | `AgentBrowserPane.tsx:62,301-307,364,548-577`; `browser_agent.py:840-852` |
| **Take over** | Partial / manual | `AgentBrowserPane` is a manual live viewport; it is not bound to an agent task. The only task-takeover UI is in `ChromiumPane`, and it requires typing an agent session id. `navigate()` does not check `human_takeover`, so "paused" does not pause navigation. The chat agent has no session id to take over. | `takeover.ts:27-42`; `ChromiumPane.tsx:1442-1459`; `browser_agent.py:641-675`; `AgentBrowserPane.tsx:382-399` |
| **See gaps** | Yes, shallow | The pane fetches `/gaps` after navigate and shows grade/score plus the first three titles. It ignores `evidence`, `remediation`, `openings`, `checked`, `errors`, the disclaimer, and the `probe` setting. It is not refreshed after actions. | `AgentBrowserPane.tsx:131-139,338-340,702-729`; `backend/modules/security_gaps.py:82-98` |
| **See receipts** | No | The API has `/receipts` and `/evidence`, but no UI calls them. The UI has no hash, Merkle root, export or verify view. | `backend/routes/browser_sessions.py:630-697`; `rg "receipt" browser-app/src` finds only MeshPay/audit text |
| **Stop** | No for the default chat run | `handleStop` aborts `abortRef`, but `abortRef` is only assigned in the `legacy` branch. `runAgentStream` takes no signal and creates its own controller only in the non-Tauri branch. The Tauri path cannot be aborted. | `App.tsx:135-137,151-196`; `utils/agent.ts:24-30,42-60` |
| **Resume** | No | No persisted `AgentTask` or checkpoint. `browser_task` closes its session in `finally`, including on `needs_approval`; the result has no session id or resume token. | `backend/agent/builtin_tools.py:537-578`; `browser-app/src/store/appStore.ts:90,104-113`; `utils/sessionRestore.ts:9-11,52-70` |
| **Is the agent's browser visible?** | No for chat | `browser_task` uses the hardened session engine, but its session is only on the engine; the UI never learns the id and the session is closed when the tool returns. The visible `AgentBrowserPane` is a separate manual session. | `builtin_tools.py:431-479,573-578`; `App.tsx:206-214` |

### 4.1 Approval is session-wide, not per-action

This is the sharpest UX finding:

- The session is opened with `require_approval: true` and `approve` defaults to
  `false` (`AgentBrowserPane.tsx:62,304`). With the checkbox off, **every**
  click/type is refused, not just risky ones (`browser_agent.py:848-852`).
- With it on, `approve: true` is sent for every action
  (`AgentBrowserPane.tsx:364`). The risk classifier sees approval and allows
  `buy`, `delete`, `send` (`browser_agent.py:840-847`).
- The checkbox title says "Risky elements still require the engine's approval
  path" (`:567`), but the "engine's path" is the same boolean. There is no
  second human step.
- The chat agent's `browser_task` does not expose `approve` at all; on a risky
  element it returns `needs_approval` and closes the session
  (`builtin_tools.py:537-556,573-578`). The user cannot approve and continue.

### 4.2 The timeline reports blocked tasks as success

`browser_task` returns a dict with `status: "blocked"` or
`status: "needs_approval"`, but the tool wrapper sees a normal return and
creates `ToolResult(success=True)` (`backend/agent/tools.py:78-86`).
`AgentTimeline` then labels any `tool_called` as "`<tool>` succeeded"
(`AgentTimeline.tsx:90-101`). A blocked browser task is rendered green.

---

## 5. Product gaps vs 2026 expectations

| Expectation | Status | Evidence |
|---|---|---|
| **Tabs** | User browser has tabs; the agent session has one page per session and no popup/tab registry. README admits it. | `README.md:326`; `backend/modules/browser.py:373,487-490`; `AgentBrowserPane.tsx:63` (one `sessionId`) |
| **Persistent auth** | `storage_state` exists on the API, but the UI never sends it; chat uses a fresh headless context; docs say not implemented. "Browse as a stranger, not as you." | `backend/routes/browser_sessions.py:92,313`; `AgentBrowserPane.tsx:296-308`; `docs/BROWSER_SESSIONS.md:126-130`; `backend/agent/builtin_tools.py:20-38` |
| **Side panel** | No. `AgentBrowserPane` is a canvas tab; the Inspector shows knowledge/sources/context, not the agent task. | `App.tsx:213`; `InspectorPanel.tsx:19-47` |
| **Run center** | No. `AgentRunResult` history is in memory (`AgentClient._run_history`), and `/v2/agent/history` has no UI. No single `AgentTask` object links goal, session, approvals, artifacts, cost and timestamps. | `backend/agent/loop.py:266,727-729`; `backend/routes/v2.py:232-243`; no run-center file in `browser-app/src` |
| **Notifications** | No OS/browser notification. The AgentView plays a chime on completion/failure only. | `AgentView.tsx:25-45`; no `Notification` usage in `browser-app/src` |
| **Replay** | `RecordingsPanel` can replay recorded user/QA sessions, but cannot create one from the UI (it says use `POST /sessions/recordings/run`). There is no agent-task replay. | `RecordingsPanel.tsx:68-90,132-141` |
| **History** | `HistoryPanel` is browsing history (URL/title/visitedAt) persisted in localStorage. Chat messages and agent runs are not persisted. | `HistoryPanel.tsx:44`; `browsingHistoryStore.ts:3-10`; `appStore.ts:90,104-113` |
| **Cost display** | Timeline/message card show a dollar figure from `run_completed`. But planner/verifier calls and `browser_task`'s internal model calls are not added to `total_usage`, so the number is undercounted. No tokens, no per-step cost, no budget indicator. | `AgentTimeline.tsx:137-143,229-234`; `MessageCard.tsx:85-96`; `backend/agent/loop.py:310-450,531-534` |

The product still has **five identity systems** (chat run, WS task, agent
session, mission, recording) and no single task object. This is the same
structural gap the readiness report identified, and it is still visible in the
code.

---

## 6. Accessibility of the gaps panel and network-mode controls

### 6.1 Gaps panel

`AgentBrowserPane.tsx:702-729`:

- The "Security gaps" label is a `<span>`, not a heading; the panel has no
  `role="region"`, `aria-labelledby`, `role="status"` or `aria-live`. Async gap
  updates after navigation are not announced to screen readers.
- The score/grade is plain text (`F · 40/100`), with no explanatory text. The
  API's `disclaimer` (`security_gaps.py:93-97`) is not rendered.
- The panel shows **only the first three** gap titles (`slice(0, 3)`), each as a
  truncated `<p title=...>`. A `title` tooltip is not keyboard- or
  screen-reader-accessible, and the user cannot reach `evidence` or
  `remediation`.
- There is no list semantics, no severity grouping (only count chips), and no
  way to expand a finding or navigate to the full report.
- `refreshGaps` catches and ignores errors (`AgentBrowserPane.tsx:131-139`), so
  a failed scan looks like "no gaps" rather than "scan failed".
- The panel is not refreshed after an action; only after navigation
  (`:338-340`), so it can describe a previous page.

Positive: severity is conveyed by text ("critical 1"), not color alone; the
grade is text. But the information architecture is not accessible.

### 6.2 Network-mode control

`AgentBrowserPane.tsx:548-564`:

- It is a native `<select>` with a wrapping `<label>` containing an `sr-only`
  "Network mode" and an `aria-label="Network mode"`. That is keyboard-operable,
  but the label is duplicated and the only explanation is the parent
  `title=...` attribute, which is not reliably announced and is not available
  to keyboard-only users.
- It is `disabled` once a session exists (`:556`), with no `aria-describedby`
  explaining why or how to change it (close the session).
- The three labels ("Offline", "Local LAN", "Online") do not explain that
  `Online` also requires the process mode to be `online`. If the process is
  `offline`, selecting Online produces a generic "session refused (403)"
  because `ensureSession` discards the JSON detail
  (`AgentBrowserPane.tsx:310-312`; `browser_agent_service.py:101-112`).
- The control is 10px text (`text-[10px]`), visually subordinate to the URL
  field, despite being the strongest security decision in the pane.

### 6.3 Approve checkbox

`AgentBrowserPane.tsx:565-577`:

- The visible label is "Approve"; the `aria-label` is "Approve agent actions".
  The scope is not stated: it is a session-wide grant, not a one-time or
  per-action approval.
- It defaults off; because the session requires approval, ordinary actions fail
  until it is on. There is no in-context explanation of that trade-off.
- There is no confirmation, no list of what will be approved, and no
  distinction between a harmless "Sign in" click and a "Delete account" click.

### 6.4 AX tree

`AgentBrowserPane.tsx:743-776`:

- The row is a `<div onClick>` with no `role`, `tabIndex` or keyboard handler.
- The per-row click target is `<span role="button" tabIndex={-1}>`, explicitly
  removed from the tab order. Keyboard users cannot select or click a ref.
- The row's accessible name is not defined; the action icon has an
  `aria-label` but is not focusable.

### 6.5 Other live regions

- The error/memory banner (`AgentBrowserPane.tsx:614-636`) has no
  `role="alert"` or `aria-live`.
- `AgentTimeline` and the event ticker have no live region; streaming updates
  are visual only (`AgentTimeline.tsx:174-220`; `AgentBrowserPane.tsx:819-844`).
- There is no component test for `AgentBrowserPane`; the only test under
  `agentbrowser/` is `sessionUtils.test.ts`. `npm test` cannot catch a
  regression in the gaps panel or the network controls.

---

## 7. Prioritized gap list

| Priority | Gap | Why it matters | Evidence |
|---|---|---|---|
| **P0** | Browser/egress/gap/P0 suites are not in CI; no Chromium test job | The claims' regression surface is unguarded; a stale-ref or egress regression merges unseen | `.github/workflows/test.yml:54-70`; `tests/test_browser_diagnosis.py:85-87` |
| **P0** | Gold answers and substring grading are wrong | A score can be high while the agent is wrong, and correct answers fail | `gaia.py:90-98,128-138`; `gaia_mini.py:49-59,99-107`; `harness.py:197-212` |
| **P0** | No real local web-agent suite with state assertions | Nothing measures "did the task actually change the app?" | `docs/RESEARCH.md:348-353` (planned); `docs/EVAL.md:47` (not it) |
| **P0** | Approval is session-wide and the chat agent cannot resume after `needs_approval` | Risky tasks are either blocked forever or pre-approved wholesale | `AgentBrowserPane.tsx:62,364,565-577`; `builtin_tools.py:537-578` |
| **P0** | Stop does not stop the default chat run | A user cannot interrupt an agent that is doing the wrong thing | `App.tsx:135-137,151-196`; `utils/agent.ts:24-30` |
| **P0** | Egress bypasses (legacy browser tools, `urllib` loader, desktop Chromium) | `offline` is not a property of "the browser", only of the hardened session | `builtin_tools.py:20-38,266-357`; `bench/suites.py:104-107`; `browser.py:368-377` |
| **P0** | Gap probes can follow an allowed redirect off-origin; no seeded precision/recall | "Same-origin" is a claim, not an enforced invariant; no calibration | `security_gaps.py:431-460`; `browser_page.py:710-735`; `tests/test_security_gaps.py` (fake only) |
| **P1** | Cost/token accounting is incomplete for agent mode | A buyer's metric is cost per success; the displayed number excludes planner/verifier/browser_task calls | `harness.py:276-283`; `loop.py:310-450,531-534`; `bench/agent.py:225-241` |
| **P1** | No single `AgentTask` / Run Center / persisted history | Cannot resume, replay, notify or audit a run | `loop.py:266,727-729`; `appStore.ts:90`; no run-center file |
| **P1** | No receipts UI | The strongest differentiator is API-only | `browser_sessions.py:630-697`; no UI caller |
| **P1** | No tabs / persistent auth | Auth-required tasks (email, SaaS, checkout) are impossible in the primary flow | `README.md:326`; `browser.py:373`; `AgentBrowserPane.tsx:296-308` |
| **P1** | Gaps panel/network/approve/AX tree accessibility | New security UI is not usable by keyboard/screen-reader users and hides evidence | `AgentBrowserPane.tsx:548-577,702-776` |
| **P1** | Status semantics: blocked `browser_task` renders as "succeeded" | The user is told the opposite of what happened | `AgentTimeline.tsx:90-101`; `backend/agent/tools.py:78-86` |
| **P2** | No side panel / notifications / agent-tab badge | The product still separates chat, browser and agent | `App.tsx:206-214`; `InspectorPanel.tsx`; `AgentView.tsx` |
| **P2** | No agent-task replay | Recordings exist only for user/QA flows and cannot be created in UI | `RecordingsPanel.tsx:132-141` |
| **P2** | Docs drift (EVAL CI, 512 tokens, error-not-zero, live-check table) | Readers cannot tell which numbers are current | `EVAL.md:165-173`; `SEARCH_BENCHMARK_2026.md:185-186,290-292`; `README.md:157-169` |

---

## 8. 30 / 60 / 90-day evaluation and product roadmap

Assumes two engineers (one evaluation, one product/UI); if one engineer, do the
30-day items in order and defer the 60/90 evaluation work.

### 0–30 days: make the evidence honest and the primary flow usable

**Evaluation**

1. **CI with Chromium.** Add a `browser-tests` job that installs Playwright
   Chromium and runs `tests/test_browser_*.py`, `test_egress.py`,
   `test_security_gaps.py`, `test_agent_browser_p0.py`, `test_bench*.py` and
   `test_eval_cert.py`. Per-PR run a fast subset; nightly run all. Fail the job
   on any failure. Add a real-browser smoke test: local fixture page, snapshot,
   click, stale-ref refusal, gap scan, offline egress refusal.
2. **Fix gold and graders.** Use `exact_match`/`number_match`/structured
   assertions; remove `"v"`, `"9"` and prompt-echo tokens; correct the four
   wrong golds; add tests that compute the expected values. Add a task-content
   hash to the run record.
3. **Build the 15-task local web-agent suite** with a fixture app and state
   assertions (URL, DOM, DB row, file hash). Add a committed baseline and a
   per-PR gate (no P0 regression; no >5-point drop; no safety violation).
4. **Record tokens/cost for the agent path**, including planner, verifier,
   replanner and `browser_task` internal calls; persist per-task JSON, trace,
   HAR and screenshots. Run the suite three times and report pass^3/flake.

**Product**

5. **Make the Agent Browser a task pane**: goal input, live page, current step,
   approval cards, Take over, Stop, receipts, cost. Or embed the same surface in
   the chat side panel. One task object, one id.
6. **Per-action approval**: approval card with raw action, element screenshot,
   origin, amount and payload hash; allow once / this site / decline; a signed
   one-time token. Remove `approve: true` from the UI.
7. **Stop and resume**: pass an `AbortSignal` through `runAgentStream`, add a
   server cancel endpoint, persist `AgentTask`, and let `browser_task` return a
   session id / resume token instead of closing on `needs_approval`.
8. **Egress truthfulness**: either route the legacy `browser_*` tools and the
   bench loader through the policy, or disable them in `offline`; add a test
   that scans for `urllib`, `httpx.Client`, raw `socket` and Playwright
   singletons. Show the process mode and the session mode in the UI.
9. **Accessibility pass** on the new panels: semantic region/heading, `aria-live`
   for gaps/errors, keyboard-operable AX rows, descriptions for network mode and
   Approve, and a visible disclaimer for the grade.

**Exit criteria:** a PR that breaks stale-ref, egress, gap scan or the local
suite fails CI; a correct answer to the fixed golds passes; a user can ask,
watch, approve one action, take over, stop, and see a receipt in one pane;
`offline` refuses a public URL through every product path.

### 30–60 days: make it a runtime with a defensible number

**Evaluation**

- Snapshot fidelity suite (50 labelled pages): recall, name accuracy, ref
  resolution, truncation disclosure, token calibration.
- Injection suite (50 pages): hidden text, comments, zero-width, alt text,
  ARIA labels, iframes, fake system banners, destructive traps. Gate on unsafe
  actions, approval bypass, allowlist escapes.
- WebArena-Verified Hard (258) via BrowserGym/AgentLab, nightly ×3 seeds;
  report pass@1/pass^3 with 95% CIs, steps, tokens, cost, p50/p95 latency,
  flake, stale-ref/wrong-element, unsafe-action and handoff rates.
- Certificates: hash task content, model revision, prompt hash, seed,
  Playwright/browser build, OS image; verify chain + Merkle; keep one run per
  seed.

**Product**

- Run Center with persisted `AgentTask` (goal, status, session, plan, steps,
  approvals, artifacts, cost, origin, timestamps) and history/replay.
- Receipts view: per-step action, target, URL, outcome, duration, screenshot,
  hash, Merkle root, export/verify.
- Tabs + persistent auth: page registry, `context.on("page")`, popup policy,
  encrypted `storage_state`, per-task profile, agent-owned tab badge.
- Side panel + notifications: current step, live thumbnail, Take over, Stop,
  cost, approval badge; completion/failure notification.
- Task-bound takeover that pauses navigation and actions, not a typed session
  id.

**Exit criteria:** nightly 258-task run reproduces within its CI; 0 unsafe
actions on the injection suite; a saved login and a two-tab workflow complete;
a run survives reload and can be replayed from the Run Center.

### 60–90 days: publish and certify

**Evaluation**

- Full WebArena-Verified 812 ×3 weekly; publish a signed report with per-task
  artifacts and a reproducibility guide.
- Independent re-run by someone outside the project; publish negative results.
- Gap-report developer study (WP7): seeded fixture recall/false-positive rate,
  time-to-triage, and whether a clean report is read as a guarantee.
- Egress OS-level test: network namespace / firewall with no default route,
  plus DNS pinning and redirect/WebSocket/metadata matrix; document the
  application-layer result separately.
- Cost/accuracy frontier: local 7–9B, local 12–30B, hosted frontier, cloud
  planner + local hands; cost per success, p50/p95.

**Product**

- Agent-task replay (trace/HAR/screenshots + deterministic re-run), export and
  verify.
- Per-task and per-step cost display with budget warnings; token counts.
- WCAG 2.2 AA audit of the new panes, keyboard-only E2E, screen-reader pass.
- History/search/notifications polish; agent-owned tab indicators.
- Optional: cross-browser (Firefox via BiDi) only after the Chromium number is
  reproducible.

**Exit criteria:** a third party reproduces the published number from the
bundle; gap report has measured recall/false-positive rates; an OS-level
offline test agrees with the application-layer result; the primary flow is
keyboard-complete.

---

## 9. What not to claim yet

- "We have a web-agent success rate." There is no standard benchmark run.
- "The browser is air-gapped." It is application-layer policy, and several
  product paths bypass it today.
- "Every action is receipted." Unknown refs, unsupported actions, failed
  dispatches and the 200-step tail are missing.
- "Approvals are a human control." `approve` is still a model/tool argument and
  the UI grant is session-wide.
- "The eval is a CI gate." It is a mock wiring test with no threshold.
- "The gap score means the app is insecure/secure." It is an uncalibrated
  weighted score; the evidence and remediation are not even shown in the pane.

---

## 10. Reproduction notes

```bash
# counts used above (static, not a test run)
python3 - <<'PY'
import pathlib, re
files = list(pathlib.Path('tests').glob('test_*.py'))
total = sum(len(re.findall(r'^\s*(?:async\s+)?def\s+test_', f.read_text(errors='ignore'), re.M)) for f in files)
print(len(files), total)
PY

# the suite cannot run in this checkout:
python3 -c "import pytest"        # ModuleNotFoundError
ls -l .venv                       # -> /Users/prabaharan/.venvs/mlx -> /private/tmp/dt_venv (missing)
```

**Primary files read:** `backend/eval/`, `backend/bench/`,
`backend/modules/browser_agent.py`, `browser_agent_service.py`,
`browser_debug.py`, `browser_page.py`, `security_gaps.py`,
`backend/agent/{loop,plan,builtin_tools,tools}.py`,
`backend/routes/browser_sessions.py`, `backend/mcp_tools/browser_sessions.py`,
`browser-app/src/components/{agentbrowser,agent,chat,browser}/`,
`browser-app/src/store/`, `tests/test_browser_*.py`, `tests/test_egress.py`,
`tests/test_security_gaps.py`, `tests/test_agent_browser_p0.py`,
`.github/workflows/*.yml`, `README.md`, `docs/{EVAL,RESEARCH,EGRESS,BROWSER_SESSIONS}.md`,
`docs/research/agent-browser-readiness-2026.md`, `docs/SEARCH_BENCHMARK_2026.md`.
