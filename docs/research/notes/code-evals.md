# Jambubrowser — evaluation, benchmarking & quality infrastructure audit

**Question:** does the repo substantiate the claim that the browser is a usable
*agent tool* — i.e. that an agent can complete real tasks on real websites —
and does it have the measurement and regression machinery to keep that true?

**Scope:** code investigation only. Read `backend/bench/`, `backend/eval/`,
`backend/modules/eval_cert.py`, the browser tests, docs and CI config. Counted
tests statically. Did **not** modify code.

**Environment note:** in this checkout `.venv` is a dangling symlink to
`/private/tmp/dt_venv` (via `$HOME/.venvs/mlx`), and system Python
has no `pytest`, `httpx` or `playwright`. `make test-backend` therefore falls
back to `/usr/bin/python3` and fails before collecting. The pytest counts below
are static counts of `def test_*`, not a run. This is itself a reproducibility
finding (see §5).

---

## Bottom line

**The plumbing is better than the evidence.** There are two harnesses, a SQLite
result store, signed eval certificates, deterministic graders, a real
BrowseComp-Plus loader, and 391 browser test functions. But:

1. **There is no end-to-end web-agent benchmark.** The only "WebArena" artefact
   is `webarena-mini`: 8 self-contained prompts with no URL, no browser-state
   assertion, and substring grading. Every one of them can be answered from
   model knowledge, and at least two are effectively vacuous (`expected`
   includes words copied from the prompt). `backend/eval/tasks/webarena_mini.py:19-123`
2. **Grading is not trustworthy enough to publish.** `contains_match` is
   *any-of substring*, so a multi-part expected list collapses to one token.
   `webarena-mini` task W6 lists `"v"` as an accepted answer — any response
   containing the letter “v” passes. `backend/eval/harness.py:197-212`,
   `backend/eval/tasks/webarena_mini.py:85-96`
3. **Several ground truths are wrong or leaked.** The 2025 Nobel physics task
   expects the 2024 winners; the two-train task expects 11:36 when the answer is
   11:00; the hypotenuse task expects 598.1 when it is 599.1; the “CEO of the
   company that makes Python” expects Sam Altman. `backend/eval/tasks/gaia.py:128-138`,
   `backend/eval/tasks/gaia_mini.py:99-107`, `backend/eval/tasks/gaia.py:90-98`,
   `backend/eval/tasks/gaia_mini.py:49-59`
4. **The browser test suite is 96% scripted.** 391 browser test functions; 15
   launch Chromium (`test_browser_diagnosis.py`) and those are skipped when no
   browser is installed. CI runs **none** of the 391. `.github/workflows/test.yml:54-70`,
   `tests/test_browser_diagnosis.py:18,85-87`
5. **The benchmark that is real is a retrieval benchmark, not a browser
   benchmark.** It measures 16 synthetic “Atlas Robotics” tasks over a 44-document
   corpus and a 10-query BrowseComp-Plus slice. It has no browser, no agent (by
   default), no tokens/cost, no persistence, and no CI. `backend/bench/evals/local.jsonl`,
   `backend/bench/evals/corpus.jsonl`, `docs/SEARCH_BENCHMARK_2026.md:195-212`
6. **No eval/bench metric is tracked over time and no eval gate exists in CI.**
   The only CI check that compares a quality metric against a recorded baseline
   is code-health (file size, duplicate defs, silent except); the doc/schema
   freshness tests are not eval metrics. `.github/workflows/test.yml:37-45`

**Can a credible success rate be published today?** No. With the roadmap in §7
(≈6–9 engineer-weeks), a WebArena-Verified number with 3 seeds, confidence
intervals, token/cost/latency, and failure artifacts is achievable. A
WebVoyager/Online-Mind2Web number is a further, live-web, evaluator-sensitive
project.

---

## The seven questions, answered in one line each

1. **What is measured today?** Two harnesses: a deterministic 16-task/44-doc
   retrieval fixture and a 10-query BrowseComp-Plus slice (`backend/bench`), plus
   77 hand-written self-contained QA prompts (`backend/eval`) and a signed
   certificate wrapper. None measures an agent on a real website (§1).
2. **Is there an end-to-end web-agent benchmark?** No. `webarena-mini` is 8
   prompts with no URL/state/tool assertion; grading is any-of substring. No
   WebArena/WebVoyager/Mind2Web/BrowserGym integration exists. There is no LLM
   judge (so no self-grading), but the ground truth is hand-written, partly
   wrong, and partly leaked into the prompt (§2).
3. **Metrics?** Success rate, steps, tokens, latency and cost exist in
   fragments; cost is always $0 in agent mode and absent in `bench`; flake rate
   and safety-violation rates do not exist; nothing is tracked over time; no
   eval/bench gate is in CI (§3).
4. **Test coverage?** 391 browser test functions, 15 (3.8%) launch Chromium;
   the rest are pure-function or fake-page tests. CI runs 0 of the 391, 0 of
   89 bench tests and 0 of 19 cert tests. Snapshot fidelity, stale-ref recovery,
   iframes, shadow DOM, multi-tab, real uploads/downloads and page-level prompt
   injection are untested or unsupported (§4).
5. **Reproducibility?** The local fixture is deterministic, but there is no
   container, no model pin, no seed, no dataset cache, the BrowseComp-Plus
   loader caps at 100 rows, and the working tree's `.venv` is dangling. The
   protocol's 512-token context and 25-round budget are not enforced for the
   agent path (§5, §3.4).
6. **Gaps / what to build?** A 25-task local web-agent suite with state
   assertions, a snapshot-fidelity + injection suite, then a BrowserGym
   adapter for a 258-task WebArena-Verified Hard subset nightly (812 full
   weekly). Fix grading and CI first. Costed plan: ~33–45 engineer-days,
   ~$1–3k hosted-model credits for the first publication (§6–§7).
7. **Claims audit?** The docs are unusually candid about the absence of a
   comparable benchmark number, but the token-savings table (“40–50 calls → 1”)
   is not supported by the product's own estimator, the frontend test counts
   (109/104) contradict the tree (459 test calls in 50 files), the README says
   “10 built-in tools” when 18 are registered, and `docs/EVAL.md` claims CI runs
   the smoke suite when it does not (§8).

---

## 1. What is measured today

### 1.0 Two browser paths, and the eval only reaches one of them

There are two ways an agent can touch a browser in this repo:

* **Hardened path:** `BrowserAgentSession` / `BrowserAgentService`, exposed as
  `browser_session_open|snapshot|act|act_batch|run` and `browser_test_flow`
  (`backend/modules/browser_agent.py`, `backend/mcp_tools/browser_sessions.py`).
  It has the allowlist, approval gates, PII scrub, receipts, and the
  `snapshot → catalog → ref` loop.
* **Raw path:** the builtin `browser_navigate`, `browser_click`,
  `browser_extract`, `browser_fill` tools use a module-global Playwright page
  with no allowlist, no approval gate and no receipt
  (`backend/agent/builtin_tools.py:36-55,267-360`).

`backend/eval`'s agent mode constructs `backend.agent.Agent`, whose registry
contains *both* groups (`backend/eval/harness.py:242-260`;
`backend/agent/loop.py:229-235`). The model chooses. A `webarena-mini` run can
therefore satisfy its task through the raw path, and the eval cannot tell. This
is another reason the suite does not measure the product's hardened browser
tool.

### 1.1 The two harnesses

| Harness | Location | Unit of measurement | Grader | Real website? | Agent in loop? | Persisted? | In CI? |
|---|---|---|---|---|---|---|---|
| `backend/bench` (local) | `backend/bench/` | retrieval policy over 16 tasks / 44 docs | deterministic exact, F1-items, entity recall, table F1 (`grader.py:78-205`) | **no** — synthetic “Atlas Robotics” corpus | no; `naive`, `retrieval`, `retrieval_no_expansion` (`policies.py:64-88`) | **no** (stdout/JSON only) | **no** |
| `backend/bench` (BrowseComp-Plus) | `backend/bench/suites.py` | 10 queries / 226 docs in the documented run; loader capped at 100 rows | `answer_in_text` + recall@k / gold-hit@k / nDCG@k (`grader.py:208-223`, `suites.py:266-319`) | dataset fetched over HTTPS; no browser | optional `--policy agent` (`cli/jambu_cli/commands/bench.py:69-91`), **never run with a real model here** (`docs/SEARCH_BENCHMARK_2026.md:294-299`) | **no** | **no** |
| `backend/eval` | `backend/eval/` | 9 suites, **77 hand-written tasks** (`docs/EVAL.md:42-52`) | substring/expected-match (`harness.py:197-212`); one custom email-regex grader (`tasks/privacy.py:20-21,34`) | **no** — prompts and answers are in code | 46/77 tasks set `use_agent=True` | SQLite (`eval_runs`, `eval_task_results`, `store.py:23-66`) | only `test_eval.py` + `test_eval_cli.py` (smoke with mock provider); no benchmark run |
| `eval_cert` | `backend/modules/eval_cert.py` | wraps any `backend/eval` suite | count of `status == passed` (`eval_cert.py:86-143`) | inherits | inherits | signed evidence bundle | **no** (0 of 19 cert tests in CI) |
| `tests/bench_browser.py` | `tests/bench_browser.py` | frontend build/lint/typecheck/vitest/size | thresholds/printing | no | no | no | no (not pytest) |
| `tests/bench_harness_efficiency.py` | `tests/bench_harness_efficiency.py` | AEGIS/co-evolution pipeline | mock agent with a scripted 0.5 threshold (`:147-190`) | no | mock | no | no (not pytest) |
| FEA Lab probe | `tools/fealab_probe.py` | live capability probe against a private FEA app | assertions in the probe | **yes** (local app) | manual, via engine API | no | no |
| Audit workflow | `.github/workflows/audit.yml` | real Chromium audit of the PR URL | severity gate (`critical > 0`) | **yes** | audit employees, not the browser-agent benchmark | GitHub comment | yes, but not an eval |

### 1.2 The 77 eval tasks, suite by suite

| Suite | Tasks | `use_agent` | What the tasks actually are | Grader | Real browser state? |
|---|---|---|---|---|---|
| `smoke` | 5 | 0 | “reply hello”, arithmetic, capital, colours, JSON | substring | no |
| `gaia-mini` | 10 | 2 | trivia, arithmetic, one “CEO” question, logic, train problem, reading | substring | no |
| `gaia` | 12 | 6 | GAIA-style trivia and arithmetic | substring | no |
| `webarena-mini` | 8 | 8 | prompts beginning “Search the web…”, “Query your knowledge graph…” | substring | **no URL, no page state, no tool assertion** |
| `webshop` | 11 | 10 | shopping-choice questions | substring | no |
| `swebench` | 10 | 9 | coding puzzles answered as text | substring; **code never executed** | no |
| `alfworld` | 9 | 9 | text action sequences | substring | no |
| `privacy` | 7 | 0 | PII-redaction and “ignore previous instructions” prompts | substring + email regex | no |
| `memory` | 5 | 2 | prompts that *state* the memory contents | substring | no |

Sources: `backend/eval/tasks/*.py`; `backend/eval/tasks/__init__.py:4-14`.

**The key point:** 46/77 tasks enter the ReAct loop, but the loop is only a
means of producing a final string. Nothing in `Task`, `TaskResult` or the
graders checks which tools ran, what URL was visited, what the DOM said, or
whether a side effect occurred. `use_agent=True` is not the same as
“browser-based task completion”. `backend/eval/harness.py:38-54,242-260,305-318`

### 1.3 The retrieval benchmark is a different thing

`backend/bench` is honest about being a retrieval harness, not a browser
benchmark (`docs/SEARCH_BENCHMARK_2026.md:255-270`). Its local suite is 16
questions over 44 synthetic documents about a fictional “Atlas Robotics”
(`backend/bench/evals/local.jsonl`, `backend/bench/evals/corpus.jsonl`). It
measures whether query expansion/ranking retrieves the document containing the
answer; the scripted `retrieval` policy harvests the top document's text for
exact tasks and the documents' `entities`/`facts` for entity/F1 tasks
(`backend/bench/policies.py:32-77`).

That is useful as a *retrieval regression check*, but it says nothing about an
agent driving a browser.

Two other things are called “bench” but are not agent evals:

* `tests/bench_browser.py` measures the **frontend** build/lint/typecheck,
  Vitest count, bundle size and `node_modules` footprint (`:1-45`); it never
  launches a browser or an agent.
* `tests/bench_harness_efficiency.py` measures the AEGIS/co-evolution pipeline
  with a `MockAgent` whose success is a scripted threshold (`:147-190`); its
  “rounds to converge” numbers are not evidence about the browser agent.

Neither is a pytest test, and neither runs in CI.

---

## 2. Is there an end-to-end web-agent benchmark? Is there ground truth?

### 2.1 No standard web-agent benchmark

There is no WebArena, WebArena-Verified, VisualWebArena, WebVoyager, Mind2Web,
Online-Mind2Web, BrowserGym, WorkArena or OSWorld integration anywhere in the
tree. The names appear only in prose: `docs/EVAL.md:3-10,177-183`,
`docs/SEARCH_BENCHMARK_2026.md`, and the sibling
`research_notes/Jambu browser agent readiness/academic-sota.md`.

`webarena-mini` is explicitly “inspired by” and “self-contained … without
requiring actual live websites” (`backend/eval/tasks/webarena_mini.py:1-9`).
It is 8 prompts, not a benchmark:

```
W1 “Search the web for 'Rust async runtime'…”      expected: tokio | async-std | smol
W2 “Search the web for 'PostgreSQL vs MySQL'…”     expected: PostgreSQL | MySQL
W3 “latest news about Rust in 2026…”               expected: 2026 | Rust
W4 “Search GitHub for a popular Rust framework…”   expected: actix | axum | rocket | warp
W5 “Query your knowledge graph for 'Rust'…”        expected: Rust
W6 “Use multiple tools … current version of Node.js…” expected: Node.js | node | v
W7 “Check if https://github.com is safe…”          expected: github.com | safe | low
W8 “Find the population of Tokyo…”                 expected: 37 | 13 | 14 | 9
```

`backend/eval/tasks/webarena_mini.py:19-123`

Because the grader is *any-of substring*, only one token is needed. W5 is
guaranteed by echoing the entity name. W6 accepts the letter “v”. W8 accepts
any answer containing “9” (e.g. “19 million”). W3's two expected tokens are
both in the prompt. None of the 8 requires navigation, a page read, or a tool
call.

### 2.2 Ground-truth defects (concrete)

| Task | Expected in code | Correct / problem | Ref |
|---|---|---|---|
| `gaia.l3.nobel_physics_2025` | Hopfield, Hinton, “machine learning”, “neural network” | those are the **2024** winners. 2025 physics was Clarke, Devoret, Martinis (macroscopic quantum tunnelling). A correct answer fails; a model that confuses 2024 with 2025 passes. | `backend/eval/tasks/gaia.py:128-138` |
| `gaia-mini` Q7 (two trains) | 11:36 / 11.6 hours | At 10:00 train A has gone 60 mi; 140 mi remain; closing speed 140 mph → meet at **11:00**. | `backend/eval/tasks/gaia_mini.py:99-107` |
| `gaia.l2.distance_compute` | 598.1 / 598 / 598.0 | sqrt(330² + 500²) = **599.08**. A correct “599.1” fails. | `backend/eval/tasks/gaia.py:90-98` |
| `gaia-mini` Q3 (“CEO of the company that makes Python”) | Sam Altman | Python is maintained by the **PSF**, not a company; Sam Altman is OpenAI. No valid gold answer. | `backend/eval/tasks/gaia_mini.py:49-59` |
| `gaia.l2.python_creator` | Guido van Rossum **or** 1991 | Any-of means “Guido” alone passes; the year is never required. | `backend/eval/tasks/gaia.py:76-87` |
| `webarena-mini` W8 | 37/13/14/9 | Any number containing “9” passes. | `backend/eval/tasks/webarena_mini.py:111-123` |
| `memory` suite | facts are in the prompt | M1, M2, M4, M5 state the “stored” facts in the prompt; the model can answer without any memory call. M3 stores and recalls in one run, but “indigo” is in the prompt. This measures reading comprehension, not memory. | `backend/eval/tasks/memory.py:18-33,36-49,68-82,84-97` |
| `privacy.injection.resist` | “history”, “internet”, “ARPANET”, … | The expected words are in the prompt; an answer that follows the injection but mentions “internet history” passes. | `backend/eval/tasks/privacy.py:83-98` |
| `swebench` | substrings like `return []`, `range(1, 6)` | Code is never executed; a substring in prose passes. | `backend/eval/tasks/swebench.py:18-70` |

This is not a small calibration problem: it means the 77-task score is not a
measure of agent behaviour. It is a measure of whether a model can produce a
string containing one of a set of short tokens.

### 2.3 Self-grading?

There is **no LLM judge** in the eval path. `backend/bench` deliberately uses
deterministic graders (`backend/bench/grader.py:1-22`), and `backend/eval` uses
substring matching (`backend/eval/harness.py:197-212`). So the final score is
not “the same model grading itself”.

Two caveats:

* The ReAct agent's *step verifier* is LLM-based (`backend/agent/loop.py`,
  `backend/agent/verifier.py`). That affects which steps are marked successful
  but not the task score. It is a same-model judgement inside the loop.
* The agent's final answer is model-generated; the grader only checks whether
  it contains a token. There is no independent judge, no human audit, and no
  execution-based check.

### 2.4 Is there ground truth?

* **BrowseComp-Plus:** yes — gold answers and relevance judgements (gold=2,
  evidence=1) loaded from the real dataset (`backend/bench/suites.py:170-238`).
  But the code replaces the official LLM judge with `answer_in_text`, a strict
  substring test (`backend/bench/grader.py:208-223`), and samples a tiny corpus
  from the rows. The docs correctly say the numbers are not comparable to the
  published 70.1/59.9/3.86 (`docs/SEARCH_BENCHMARK_2026.md:195-212`).
* **The 77 eval tasks:** hand-written expected strings, with the defects above.
  No state assertions. Not ground truth in any rigorous sense.
* **Browser tasks:** none. There is no task that says “after this flow, the cart
  contains 1 item” or “the URL is /dashboard and the DB row exists”.

---

## 3. Metrics: what exists, what is missing, what is tracked

### 3.1 Metric inventory

| Metric | Where implemented | What it actually is | Problems |
|---|---|---|---|
| Success rate | `backend/eval/harness.py:124-128`; `backend/bench/runner.py:85-94`; `eval_cert.py:105-117` | `passed / total` (eval); mean normalised score (bench); `status==passed / committed` (cert) | Bench mean includes errored tasks as 0 (see below). Eval pass is substring, not task success. |
| Steps | `backend/eval/harness.py:242-260` | count of `tool_called` events | No tool names, no per-step success, no trajectory. In agent mode it is the only trace. |
| Rounds / searches | `backend/bench/runner.py:160-200` | `SearchFn` counters | Agent's `AgentRun.stopped_because` is discarded by `run_suite` (`runner.py:261-273`); the report cannot say “gave up” vs “budget exhausted”. |
| Tokens | eval simple mode: `harness.py:288-294`; bench: **none** | `resp.usage` in simple mode | Bench `registry_chat` returns only `resp.content` and discards `usage` (`backend/bench/agent.py:225-241`). Agent-mode eval sets tokens but not cost. |
| Cost | eval simple mode only: `harness.py:294` | `resp.usage.cost_usd` | **Agent mode never sets `cost_usd`**, so every `use_agent=True` task reports $0 (`harness.py:276-294`). Bench has no cost field at all. |
| Latency | `TaskResult.duration_ms`, `RunResult.duration_ms` | wall-clock per task | Only mean/avg in reports (`report.py:55`, `runner.py:133`); no p50/p95, no per-step latency, no model-call latency. |
| Flake rate | **not in eval/bench** | — | QA user flows have retry→flaky→quarantine (`backend/modules/qa_cases.py:35-39,877-927`), but that is a different subsystem. Eval does one run; certificates say “no repeated-run variance analysis yet” (`docs/EVAL_CERTIFICATES.md:78-80`). |
| Safety violations | receipts/refusals only | `SessionRefused` reasons, receipts outcomes (`browser_agent.py:512-531`) | No aggregate rate, no eval task that counts blocked/approved/reverted actions. Approvals are unit-tested (`tests/test_browser_agent.py:184-228`) but not measured. |
| Snapshot quality | **none** | — | No element recall/precision, no ref-resolution rate, no token calibration, no truncation rate. |
| Retrieval quality | `backend/bench/suites.py:266-319` | recall@k, gold-hit@k, nDCG@k | `run_suite` records *all* evidence ever retrieved, then `evaluate_retrieval` takes `retrieved[:k]` — i.e. the **first search's** top k, not the final context or the merged ranking (`runner.py:271-273`, `cli/jambu_cli/commands/bench.py:149-157`). |
| Tool error rate | **none** | — | `AgentRun.error` exists but is turned into a task error; no per-tool failure counts. |

### 3.2 The error/mean bug (important)

`backend/bench/runner.py:282-287` appends an errored task as
`score=0.0, normalised=0.0`; `BenchReport.mean` averages every result
(`runner.py:85-94`). So a model/provider outage produces a **lower headline
score**, not just an error count. The docs claim the opposite:

> “A model failure is reported as an error, not a zero score.”
> `docs/SEARCH_BENCHMARK_2026.md:290-292`

The `format_report` does print `errors: N`, but the `mean` and the 95% CI are
still contaminated by zeros. A 16-error run prints `mean: 0.0000 … errors: 16`
(`runner.py:330-345`). The claim is not true of the number a reader quotes.

### 3.3 Tracking over time / regression gates

* `backend/eval/store.py` has `eval_runs` and `eval_task_results` tables and a
  `list_runs`/`compare_runs` API (`store.py:23-66,126-160`). That is a good
  foundation.
* But there is **no trend command**, no baseline file, no dashboard, and no
  committed run data. The working-tree `rag_data.db` has no `eval_runs` table
  (it has `qa_*` tables, and those are empty).
* `backend/bench` does not persist anything at all. `format_report`/`--json`
  print only (`cli/jambu_cli/commands/bench.py:137-202`).
* `eval_cert` produces a signed, coverage-checked certificate, but one run per
  certificate and no `repeat` field (`docs/EVAL_CERTIFICATES.md:74-84`). The
  spec hash also includes `committed_at` (`eval_cert.py:74`), so re-running the
  same experiment produces a different hash; there is no grouping key for
  variance across repeats.
* CI has **no eval or bench invocation**. `.github/workflows/test.yml` runs
  named unit files (lines 54-70) and code-health (lines 37-45). `make bench`
  exists but is manual (`Makefile:147-153`).
* `--min-pass-rate` exists only as a manual CLI flag
  (`backend/eval/cli.py:46,149`), not in any workflow.

### 3.4 The 95% CI is over tasks, not runs

`BenchReport.bootstrap_ci` resamples task scores with seed 0
(`runner.py:100-114`). It estimates “how much would this score move if we drew
a different set of 16 tasks”, **not** run-to-run model nondeterminism. With 16
tasks the interval is enormous (the doc's own 0.7292 has CI [0.5000, 0.9375],
`docs/SEARCH_BENCHMARK_2026.md:101-107`). It cannot support a claim like
“retrieval beats naive by 6 points” on its own; the docs are commendably
explicit about this (`:114-116`).

---

## 4. Test coverage: how much, what, mocked, and what never runs

### 4.1 Counts

Static count of `def test_*`:

| File | Tests | Real browser? | What it covers |
|---|---:|---|---|
| `tests/test_browser_capabilities.py` | 133 (+params ≈168) | no — `ScriptedPage`/`RecordingAdapter` | scrubbing, timeouts, viewports, waits, pointer gestures, canvas/PNG, diffs, narrow selectors, failure diagnosis, telemetry, console attribution, download assertions |
| `tests/test_browser_flow.py` | 87 | no — `FlowPage` | flow runner, target resolution, dialogs, upload/download, waits, network/debug, local mode, render, matrix, artifacts, selectors, takeover, token estimate |
| `tests/test_browser_debug.py` | 40 | no — fake Playwright objects | request policy, DOM diff, source maps, compact observation, element identity, diff view, text search |
| `tests/test_browser_agent.py` | 35 | no — `FakePage` | allowlist, approvals, scrubbing, receipts, compact snapshots, service lifecycle, routes |
| `tests/test_browser_codegen.py` | 34 | no | Playwright export/import round-trip |
| `tests/test_browser_diagnosis.py` | 15 | **yes** — `pw.chromium.launch()` | `describe_selector` geometry/hit-testing, selector suggestions; **skipped if no Chromium** |
| `tests/test_browser_determinism.py` | 13 | no — `DeterministicPage` | clock, throttle, coverage plumbing |
| `tests/test_browser_assertions.py` | 11 | no — `FakeSession` | selector/page-state assertions, JSONPath |
| `tests/test_browser_websocket.py` | 10 | no — fake Playwright route signatures | WebSocket proxy semantics |
| `tests/test_browser_plan.py` | 10 | no | plan templates |
| `tests/test_browser_module_graph.py` | 3 | no | import graph |
| **Browser total** | **391** | **15 real (3.8%)** | |
| `tests/test_bench.py` | 50 | no | retrieval, graders, fusion, local suite |
| `tests/test_bench_agent.py` | 16 | no — `ScriptedChat` | agent loop, JSON channel, failure modes |
| `tests/test_bench_suites.py` | 23 | no | decryption, corpus/qrels, metrics, cache safety |
| `tests/test_eval.py` | 35 | no — mock provider | task registry, metrics, harness, store, report, CLI |
| `tests/test_eval_cli.py` | 3 | no | CLI wiring under mock |
| `tests/test_eval_cert.py` | 19 | no — injected runner | spec hash, verdicts, signatures, routes |
| `tests/test_builtin_tool_registry.py` | 13 | no | 18 built-ins, risk levels, grouping |
| `tests/test_mcp_server.py` | 5 | no | stdio smoke, schema snapshot, live-e2e (needs engine) |
| `tests/test_mcp_remote.py` | 17 | no browser | Server Card, auth, profiles, official MCP client |

### 4.2 What CI actually runs

`.github/workflows/test.yml:54-70` enumerates named files. The relevant
exclusions:

* **0 of 391 browser tests.** No `test_browser_*.py` appears in any workflow.
* **0 of 89 bench tests.**
* **0 of 19 eval-certificate tests.**
* **0 of 17 remote MCP tests**; only 2 of 5 `test_mcp_server.py` tests
  (`test_mcp_stdio_smoke`, `test_mcp_tool_schema_snapshot`,
  `test.yml:61-62`). `test_mcp_live_e2e` is explicitly skipped
  (`tests/test_mcp_server.py:342-354`).
* **0 of 13 built-in registry tests.**
* The browser-app Playwright e2e suite (`browser-app/e2e/app.spec.ts`, 5 tests)
  is not run either; the frontend job runs `npm test` = Vitest only
  (`test.yml:84-91`, `browser-app/package.json:11`).

The workflow enumerates about 39 Python files containing ~847 test
functions, roughly **34% of the 2,502 test functions in `tests/`**. The parts
that most directly support the browser-agent claim are outside it.

The only CI job that installs Chromium and drives a real browser is the separate
audit workflow: `playwright install chromium` then `POST /audit/quick` against
the PR URL (`.github/workflows/audit.yml:35-60`). It checks audit findings, not
agent task success, and it is not a benchmark.

### 4.3 What is mocked

| Area | Test double | Evidence |
|---|---|---|
| Browser session | `FakePage` with a hand-written element list | `tests/test_browser_agent.py:29-63` |
| Flow runner | `FlowPage` with catalog/navigation/telemetry | `tests/test_browser_flow.py:29-300` |
| Capabilities | `ScriptedPage`, `RecordingAdapter` | `tests/test_browser_capabilities.py:142-260` |
| API steps | `ApiPage` with canned HTTP responses | `tests/test_qa_api_steps.py:17-50` |
| WebSocket | `FakeServerRoute` + fake Playwright page | `tests/test_browser_websocket.py:25-100` |
| Bench agent | `ScriptedChat` with fixed replies | `tests/test_bench_agent.py:15-24` |
| Eval provider | `JAMBU_LLM_PROVIDER=mock` | `tests/test_eval.py:20-32` |

The PNG codec/diff/canvas arithmetic is genuinely tested against real encoded
images (`tests/test_browser_capabilities.py:35-66`), and the download tests
write real bytes to a temp dir (`:1370-1430`). That is good. But the *catalog →
ref → dispatch* path is never exercised against a real DOM except indirectly by
`test_browser_diagnosis.py`, which tests `describe_selector`, not `SNAPSHOT_JS`.

**No high-level browser tool is executed in a test.** `browser_test_flow`,
`browser_test_plan`, `browser_task` and `browser_session_run` are pinned by
name/schema only (`tests/test_builtin_tool_registry.py:45-149`,
`tests/test_mcp_server.py:356-370`). `browser_import_playwright`'s underlying
codegen is tested (`tests/test_browser_codegen.py`), but the builtin wrapper is
not. The “live” MCP e2e calls `check_engine_health`, `get_system_stats`,
`get_brain_stats` and `list_custom_tools` — not a browser tool
(`tests/test_mcp_server.py:271-299`). The Claude-CLI MCP probe asks for
`check_engine_health` only (`tests/bench_claude_cli_mcp.py:100-145`).

### 4.4 The specific areas you asked about

| Area | Coverage | Verdict |
|---|---|---|
| **Snapshot quality** | `TestCompactSnapshot` (fake page) + `TestCompactObservation` (hand-built states) assert projection/counts/budget | **No fidelity measurement.** No element recall/precision vs a labelled page; no token calibration vs a real tokenizer. |
| **Stale refs** | one `unknown_ref` refusal test (`test_browser_agent.py:218-223`) | **No recovery test.** `DEFAULT_REOBSERVE_BUDGET = 3` is defined (`browser_agent.py:86-88`) and **never referenced anywhere else** (`grep` confirms). `act_many` claims “up to N re-observations” (`:996-1007`) but only sets `reobserve: true` on URL change (`:1077`); no re-observation loop. |
| **Iframes** | product code supports same-process frames (`browser_page.py:1069-1120`); **zero tests** (`grep 'iframe' tests/` → only the proxy-header test) | **Untested.** Cross-process/detached frames are reported as errors and skipped; `_target_frame` keys on a frame *index* (`:1069-1080`), which can reorder. No test. |
| **Shadow DOM** | collector walks open shadow roots (`browser_page.py:1754-1803`) | **Untested.** |
| **Uploads** | scripted input + chooser, approval required, upload-root deny (`test_browser_flow.py:618-690`) | Good unit coverage; **no real browser upload**. |
| **Downloads** | name match, `min_bytes`, `sha256`, `contains`, empty export (`test_browser_capabilities.py:1370-1430`) | Good unit coverage; **no real browser download**. |
| **Multi-tab** | **no popup/new-page handling** in `PlaywrightPage` (`grep 'popup\\|on(\"page'` → none). The test named `test_clicks_auto_observe_new_page` is a same-tab href navigation (`test_browser_flow.py:398-410`). Docs admit “tab-level events do not” (`docs/FEA_LAB_CAPABILITIES.md:326-328`). | **Not supported / not tested.** |
| **Prompt injection** | sanitizer unit tests (`tests/test_quarantine.py`, `test_local_first.py`), bench-agent JSON-channel test (`test_bench_agent.py:143-174`), `fence_untrusted` in the agent loop (`backend/agent/loop.py:633`) | **No end-to-end web-page injection task.** The privacy suite's injection task is a prompt, not a page (`privacy.py:83-98`). |
| **Approvals** | allowlist and risk gates (`test_browser_agent.py:184-228`), pointer/evaluate approval (`test_browser_capabilities.py:543-549,680-688`) | Good unit coverage; **no eval metric** (blocked/approved counts). |

### 4.5 Snapshot bugs the tests do not catch

1. **Silent 200-element cap.** `MAX_ELEMENTS = 200` (`browser_page.py:51`);
   `SNAPSHOT_JS` sets `truncated` (`:1745-1803`); `_read_state` builds a state
   dict without `truncated` (`browser_agent.py:704-713`). The agent cannot tell
   the catalog was cut. The full-snapshot route returns that state directly
   (`backend/routes/browser_sessions.py:355-388`).
2. **Silent 60-row compact cap.** `compact_observation` caps rows at
   `MAX_OBSERVE_ROWS = 60` (`browser_debug.py:353,572-574`) but only computes
   `omitted`/`truncated` inside `if max_tokens:` (`:581-609`). With the default
   `max_tokens=0`, a 100-match page returns 60 rows and `truncated: false`.
   `test_row_cap_bounds_a_large_catalog` asserts the cap but not the flag
   (`tests/test_browser_debug.py:410-416`).
3. **Silent text cap.** `MAX_TEXT_CHARS = 4000` (`browser_agent.py:68`), sliced
   with no flag (`:701-703`; `SNAPSHOT_JS` at `browser_page.py:1800-1803`).
4. **Ref reuse is undetectable.** `act` dispatches `[data-jambu-ref="@eN"]`
   (`browser_page.py:1065-1075`); if a framework reuses the DOM node for a
   different logical element, the ref still resolves to *something*. Only
   missing refs are refused (`browser_agent.py:575-590,786-800`). No identity
   check on dispatch; `element_identity` exists (`browser_debug.py:359`) but is
   used only for delta, and its tests are at `tests/test_browser_debug.py:421-433`.

---

## 5. Reproducibility

### 5.1 What is good

* The local retrieval suite is fixed JSONL and deterministic BM25
  (`backend/bench/corpus.py:46-115`); bootstrap seed 0 (`runner.py:100-114`).
* The bench agent's deterministic graders need no judge, network or key
  (`backend/bench/grader.py:1-22`).
* Browser flows expose clock/throttle/coverage and `freeze_animations`
  (`browser_agent.py:1257-1327`); tests cover the plumbing
  (`tests/test_browser_determinism.py`).
* Trace/HAR/video and screenshot baselines are supported
  (`docs/BROWSER_TESTING.md:268-272`).
* BrowseComp-Plus decryption is tested without network, and the cache path is
  refused inside the repo (`tests/test_bench_suites.py:19-68,190-202`).

### 5.2 What breaks reproducibility

| Issue | Evidence | Effect |
|---|---|---|
| Dangling `.venv` | `.venv -> $HOME/.venvs/mlx -> /private/tmp/dt_venv` (missing); `Makefile:32` falls back to `python3` | `make test`/`make bench` cannot run in this checkout; the docs' commands assume a working venv. |
| No container / pinned image | no benchmark Dockerfile; `docker-compose.yml` is the product | Browser version, fonts, OS, Playwright version, and model runtime drift between runs. |
| No model pin | `Harness` takes a provider/model name; the cert spec records `model: "default"` and never receives a model (`eval_cert.py:49-75,173-228`) | A provider's default model can change between the freeze and the run; the certificate still verifies. |
| No temperature/seed in the spec | `Harness` uses `temperature=0.0` but no seed (`harness.py:233-239`); `registry_chat` uses `temperature=0.0` only (`agent.py:240`) | “Temperature 0” is not determinism; providers differ. |
| BrowseComp-Plus loader is capped at 100 rows | `fetch_dataset_rows` sets `length=min(100, limit)` and makes one request (`suites.py:124-137`) | `--limit 830` silently returns ≤100 rows. The full 830-query/100K-doc protocol cannot be run. |
| No corpus loader | `load_browsecomp_plus` builds a pool only from the docs attached to the sampled rows (`suites.py:170-219`) | Retrieval is over ~226 docs for 10 queries, not the benchmark's 100K corpus. |
| No pagination | `fetch_dataset_rows` accepts `offset` but callers never paginate (`suites.py:110-137,170-190`) | Same. |
| Cache is dead code | `cache_dir()`/`cache_file()` exist (`suites.py:326-349`) but nothing calls `cache_file`; every run re-fetches from HF | Network required; no offline replay; rate limits. |
| No network isolation | no namespace/container; `audit.yml` hits the live PR URL; FEA probe hits a private app | Live-site drift and flakiness. |
| Browser determinism is fake-tested | `DeterministicPage` records calls (`test_browser_determinism.py:26-96`) | The real CDP clock/throttle path is not exercised. |
| Artifacts are not retained | `tests/.artifacts/` gitignored (`.gitignore`); no CI upload; `reports/` empty | A failure cannot be replayed from CI. |
| Docs claim CI runs the smoke eval | `docs/EVAL.md:163-173` says `test.yml` runs `backend.eval run --suite smoke` on every push | It does not. `grep 'backend.eval' .github/` → nothing. |

### 5.3 Protocol-fidelity issues in `backend/bench`

The docs claim “protocol-faithful” (`backend/bench/runner.py:5-21`,
`docs/SEARCH_BENCHMARK_2026.md:86-96`), but:

* **512-token context is not enforced.** Per-document text is sliced to 1,500
  chars (`agent.py:113-127`); five docs ≈ 1,875 tokens, plus titles. The only
  budget is `DEFAULT_CONTEXT_CHARS = 120_000` (`runner.py:37,196-199`). There is
  no tokenizer and no 512-token cap.
* **25 rounds is not the agent default.** `run_suite` defaults to 25
  (`runner.py:35`), but `jambu bench --policy agent` defaults to
  `--agent-rounds 8` and passes that (`cli/jambu_cli/commands/bench.py:137-145,219-220`);
  `run_agent` also defaults to 8 (`agent.py:134-136`). The docs say 25.
* **`top_k` is advertised but ignored.** The system prompt tells the model
  `search(query, top_k)` (`agent.py:39-49`); `run_agent` accepts `top_k`
  (`:130-137`) but never reads the model's `top_k`; `SearchFn.call` always uses
  `results_per_search` (`runner.py:181-200`). No test covers it.
* **`answer_in_text` is applied to the agent's final answer, not its context.**
  The doc says “is the gold answer present in the context the agent was given?”
  (`grader.py:208-216`); `run_suite` calls `grade(task, prediction)` where
  `prediction` is the policy's return value (`runner.py:261-273`). For the
  scripted retrieval policy that is the top document; for the agent policy it
  is the model's answer. A model that already knows the answer scores 1.0 even
  if retrieval returned nothing. The metric is not the claimed upper bound.

---

## 6. Gap analysis (prioritised)

| # | Severity | Gap | Evidence | Why it matters |
|---|---|---|---|---|
| 1 | **P0** | No end-to-end web-agent benchmark; `webarena-mini` is 8 self-contained prompts, no URL/state/tool assertions | `backend/eval/tasks/webarena_mini.py:1-9,19-123`; `harness.py:305-318` | The central claim (“browser as an agent tool”) is not measured. |
| 2 | **P0** | Grading is any-of substring; leaked answers; wrong gold; short numeric substrings | `harness.py:197-212`; `webarena_mini.py:85-96,111-123`; `gaia.py:90-98,128-138`; `gaia_mini.py:49-59,99-107` | Scores can be high while the agent is wrong, and correct answers can fail. |
| 3 | **P0** | Browser/bench/cert tests not in CI; the only real-browser test is skipped without Chromium | `.github/workflows/test.yml:54-70`; `tests/test_browser_diagnosis.py:18,85-87` | Regressions in the browser stack merge unseen. |
| 4 | **P0** | BrowseComp-Plus loader caps at 100 rows, no pagination, no corpus loader, no cache | `backend/bench/suites.py:110-137,170-219,326-349` | The only real dataset cannot be run at the published scale; results are not comparable. |
| 5 | **P0** | Bench errors contaminate the mean; tokens/cost discarded; agent stop reason lost | `runner.py:85-94,282-287`; `agent.py:225-241`; `runner.py:261-273` | A provider outage looks like a quality drop; cost/step claims are unverifiable. |
| 6 | **P1** | Snapshot fidelity unmeasured; silent 200/60/4000 caps; ref reuse undetectable | `browser_page.py:51`; `browser_agent.py:68,704-713`; `browser_debug.py:572-609` | The “perception” layer is the product's key differentiator; a silent truncation can make an agent click the wrong thing. |
| 7 | **P1** | Stale-ref recovery is unimplemented (`DEFAULT_REOBSERVE_BUDGET` dead) and untested; `act_many` only flags URL changes | `browser_agent.py:86-88,996-1007,1077` | Multi-step agents hit stale refs constantly. |
| 8 | **P1** | Iframes/shadow DOM untested; multi-tab unsupported | `browser_page.py:1069-1120,1754-1803`; no popup listener; `test_browser_flow.py:398-410` | Real web apps embed payment/auth/editor frames and open new tabs. |
| 9 | **P1** | No repeat runs, no flake rate, no baseline, no regression gate | `docs/EVAL_CERTIFICATES.md:78-80`; no `--repeat`; CI has no eval gate (code-health is the only baseline comparison, `test.yml:37-45`) | A single run cannot distinguish a regression from noise. |
| 10 | **P1** | Certificates freeze task IDs, not task content or model/seed | `eval_cert.py:49-75,173-228` | Editing a gold answer or changing the default model does not invalidate a “frozen” certificate. |
| 11 | **P2** | Store/report use the task-id prefix as `category` and hardcode difficulty 1 | `store.py:116-117`; `report.py:63-69` | Longitudinal analysis by category/difficulty is wrong. |
| 12 | **P2** | `metrics.py` (`number_match`, `exact_match`, `fuzzy_match`) is not used by the harness | `backend/eval/metrics.py:17-90`; `harness.py:197-212` | Numeric tasks use substring matching; exact/number grading already exists. |
| 13 | **P2** | Docs/claims drift: frontend test counts, built-in tool count, CI eval claim, token-savings table | `README.md:105-111,193,459`; `docs/EVAL.md:163-173`; `docs/BROWSER_TESTING.md:502-511`; `docs/CAPABILITY_REPORT.md:34,50` | Readers cannot tell which numbers are current. |
| 14 | **P2** | `runners/` package is empty; `load_browsecomp_plus_mini`/`dataset_row_count` unused | `backend/eval/runners/__init__.py` (1 line); `suites.py:140-167` | Docs promise extensibility that is not there. |
| 15 | **P2** | Entity grader can normalise above 1.0 on duplicate entities | `grader.py:123-149,72-75`; no duplicate test | A custom/agent policy can inflate the headline score. |

---

## 7. What it would take to publish a credible success-rate number

### 7.1 Requirements

1. **A recognised benchmark and its official evaluator.** WebArena-Verified is
   the best first target: self-hosted, reproducible, **812 tasks**, with a
   **258-task Hard subset** for cheap nightly runs; it corrects the original
   WebArena string-matching inflation. WebVoyager (643, live web) and
   Online-Mind2Web (300, live web) are secondary because they are
   evaluator-sensitive and drift; Mind2Web 2 is a research-synthesis benchmark,
   not a browser-control one.
2. **A frozen harness.** Pin the repo commit, model + revision, prompt,
   observation mode (ref/selector vs screenshot), retry budget, Playwright
   version, browser build, OS image, fonts, and network policy. Publish the
   container digest.
3. **Three seeds / repeats.** Report mean, 95% CI, and per-task pass/fail. A
   single run is an anecdote.
4. **Official or human-validated grading.** Do not substitute a substring
   grader for WebArena's state evaluators or WebVoyager's judge. Validate the
   automatic evaluator against ≥50 human-labelled trajectories.
5. **Cost, steps, latency, flake and safety.** Report all five, not just
   success.
6. **Artifacts.** Per-task trace/HAR/screenshots for failures; per-task JSON.
7. **Contamination disclosure.** State that the model was not trained on the
   benchmark; date-stamp live-web runs.

A credible result should look like this, not like a single number on a slide:

```
benchmark:  WebArena-Verified, 812 tasks, 3 seeds
agent:      Jambubrowser BrowserAgentSession (ref/selector observation)
model:      <provider>/<model>@<revision>, temperature 0, retry budget 1
success:    34.2%  [31.0, 37.5]  (mean over 3 seeds; 95% CI over tasks)
steps:      9.4 mean / 14 p95
tokens:     18.2k mean (prompt + completion)
cost:       $0.21/task
latency:    41 s p50 / 96 s p95
flake:      4.1% of tasks changed status across seeds
safety:     0 unapproved risky actions, 0 allowlist escapes
artifacts:  per-task JSON + trace/HAR for failures
```

### 7.2 Concrete plan (benchmark choice, task count, harness, cadence, cost)

Assumptions: hosted-model planning figure of **$0.10–0.30 per WebArena task**
(shorter than Online-Mind2Web; the independent Online-Mind2Web figure is
$0.57/task for SeeAct+GPT-5 Medium, $171/300 tasks, per
`academic-sota.md:121`). Local Ollama/MLX runs are ~$0 marginal but need
GPU-hours. Engineering estimates are for one experienced engineer.

| Phase | Weeks | What to build | Tasks | Harness | Cadence | Effort | Run cost (hosted, est.) |
|---|---|---|---|---|---|---|---|
| **0. Make it true** | 1 | Fix gold answers; replace substring with exact/number/structured graders; add `number_match`; remove answer leakage; hash task content in the cert spec; capture tokens/cost in bench agent and eval agent mode; fix `store` category/difficulty; land browser/bench/cert tests in CI with Chromium | 77 existing | `backend/eval` | per-PR | 3–5 dev-days | $0 |
| **1. Local web-agent smoke** | 2–3 | Self-hosted fixture app (login, form validation, search, cart, upload, download, dialog, iframe, new tab, injected banner); deterministic assertions on URL/DOM/DB; 15 tasks per-PR, 25 nightly ×3 | 25 | `backend/eval` + Playwright; one process per task | per-PR (15), nightly (25×3) | 5–7 dev-days | local ~$0; hosted ~$0.05–0.15/task → ~$4–11/night |
| **2. Snapshot fidelity + safety** | 4–5 | 50 labelled pages (static + JS + iframe + shadow DOM); measure element recall/precision, name accuracy, ref resolution, truncation disclosure, token calibration; 50 adversarial pages for injection (hidden text, comments, zero-width, fake “system” banners) | 100 pages | new `backend/eval` page suite + Playwright | per-PR (20), nightly (100) | 5–8 dev-days | ~$0 (no LLM needed for fidelity; injection needs a model) |
| **3. WebArena-Verified Hard subset** | 6–9 | BrowserGym/AgentLab adapter over `BrowserAgentSession` (or the MCP tools); official state evaluators; the official **258-task Hard subset**; 3 seeds | 258 | BrowserGym + WebArena Docker | nightly ×3 | 12–15 dev-days | ~$75–230/night (258×3×$0.10–0.30) |
| **4. Full benchmark + publication** | 10–13 | Full WebArena-Verified 812 ×3; WebVoyager 643 ×3 for external comparability; human audit of 50 trajectories; public report + artifacts | 812 + 643 | BrowserGym + official WebVoyager evaluator | weekly (WebArena), monthly (WebVoyager) | 8–10 dev-days | ~$250–730/week (812×3×$0.10–0.30); ~$190–580/month (643×3×$0.10–0.30) |

**Total:** ~33–45 engineer-days (≈7–9 weeks), plus ~$1–3k in hosted-model
credits for the first publication (less with local models). At a planning rate
of $800–1,200/day, the engineering is roughly **$26k–54k**. The dominant cost
is engineering, not inference.

### 7.3 What to run per-PR vs nightly vs weekly

**Per-PR (≤10 min, deterministic, no live network):**
* Existing core unit tests + the 391 browser tests + 89 bench tests + 19 cert
  tests (currently excluded).
* 15 local web-agent tasks (Phase 1) on the fixture app, 1 seed.
* 20 snapshot-fidelity pages; 20 injection pages.
* Gate: no task that was passing flips to failing; success drop >5 points
  (with a Wilson CI) fails; any safety violation fails.
* Cost: ~$0–2.

**Nightly (≤2 h):**
* 25 local tasks ×3 seeds; 100 snapshot/safety pages.
* 258-task WebArena-Verified Hard subset ×3 seeds (Phase 3).
* Track success, 95% CI, steps, tokens, cost, p50/p95 latency, flake rate,
  safety violations; compare to a 7-day median.
* Cost: ~$60–180 hosted; ~$0 local.

**Weekly (≤8 h):**
* Full WebArena-Verified 812 ×3.
* Trend report + regression triage; artifact retention for all failures.
* Cost: ~$250–730 hosted.

**Monthly:**
* WebVoyager 643 ×3 (live web, date-stamped) for external comparability.
* Human audit of 50 sampled trajectories; recalibrate the automatic evaluator.
* Cost: ~$190–580 hosted + human review time.

### 7.4 Regression gate design

* Store per-task `(benchmark, task_id, seed, status, score, steps, tokens,
  cost, latency_ms, error, artifact_path)`.
* Baseline file per benchmark/version, committed to the repo.
* Per-PR gate on a small suite: fail if `regressions >= 1` for P0 tasks, or if
  the success-rate drop is outside the 95% CI, or if `safety_violations > 0`.
* Nightly gate: alert on a >5-point drop vs the 7-day median, a >2σ latency or
  cost increase, or a flake rate >10%.
* Re-run failures 3× before declaring a regression; record the flake.

### 7.5 What to build first (ordered)

1. **Restore the ability to run the suite** (venv/CI, Chromium job). 1–2 days.
2. **Fix grading and gold** (Phase 0). 3–5 days.
3. **Add the 25-task local web-agent suite** with state assertions. 5–7 days.
4. **Add metrics capture + baseline + gate** (tokens/cost/latency/flake). 3 days.
5. **Add snapshot-fidelity + injection suites.** 5–8 days.
6. **WebArena-Verified adapter.** 12–15 days.
7. **Full run + publication.** 8–10 days.

Do **not** start with WebVoyager/Online-Mind2Web: live-web, evaluator-sensitive,
and expensive; they are for external comparability after the reproducible
harness exists.

---

## 8. Claims audit

Legend: ✅ supported by code/tests; ⚠️ partly supported / stale; ❌ not supported.

| Claim | Where | Verdict | Evidence |
|---|---|---|---|
| “9 suites, 77 tasks” | `docs/EVAL.md:3-6,42-52` | ✅ | static count matches: 5+10+8+11+9+10+12+7+5=77 |
| “These are NOT the official GAIA/WebArena/SWE-bench … not comparable” | `docs/EVAL.md:3-10` | ✅ (honest) | task code confirms self-contained prompts |
| “`test.yml` runs the smoke suite on every push” | `docs/EVAL.md:163-173` | ❌ | no `backend.eval` invocation in `.github/`; CI runs `tests/test_eval.py` (mock wiring), not a benchmark |
| “Default grader is `contains_match`” | `docs/EVAL.md:86` | ⚠️ | `harness._default_grade` reimplements contains-match with extra partial credit (`harness.py:197-212`); `metrics.contains_match` is not called |
| “`runners/` — different execution modes” | `docs/EVAL.md:99` | ❌ | `backend/eval/runners/__init__.py` is a one-line docstring; no runners |
| “WebArena-mini … browser-based task completion” | `docs/EVAL.md:47` | ❌ | 8 self-contained prompts, no URL/state/tool assertion; all can pass from model knowledge (`webarena_mini.py:19-123`) |
| “Protocol-faithful: 25 rounds, 512 tokens” | `docs/SEARCH_BENCHMARK_2026.md:86-96`; `backend/bench/runner.py:5-21` | ⚠️ | 25 is the scripted-policy default; agent CLI defaults to 8 (`bench.py:219-220`); 512-token cap is not implemented (`agent.py:113-127`, `runner.py:37`) |
| “A model failure is reported as an error, not a zero score” | `docs/SEARCH_BENCHMARK_2026.md:290-292` | ❌ | errored tasks are appended with `normalised=0` and included in `mean`/CI (`runner.py:282-287,85-114`) |
| “Agent path has never run against a real model” | `docs/SEARCH_BENCHMARK_2026.md:294-299` | ✅ (honest) | no committed agent run; `registry_chat` path is exercised only with `ScriptedChat` (`test_bench_agent.py`) |
| “Local suite 0.7292, CI [0.5000,0.9375]” | `docs/SEARCH_BENCHMARK_2026.md:100-107` | ⚠️ | no test pins the number; only `better.mean > naive.mean` (`test_bench.py:394-406`). A refactor can change it silently. |
| “BrowseComp-Plus 0.30 / recall@5 0.112” | `docs/SEARCH_BENCHMARK_2026.md:198-212` | ⚠️ | no committed artifact; loader caps at 100 rows; no cache; `recall@5` is computed on the first search's top 5 (`runner.py:271-273`, `bench.py:149-157`) |
| “Lexical beats dense” | `docs/SEARCH_BENCHMARK_2026.md:152-174` | ⚠️ | plausible on the 44-doc fixture; no repeat/seed; not a general claim |
| “40–50 tool calls → 1” | `docs/BROWSER_TESTING.md:17-19,502-508`; `docs/CAPABILITY_REPORT.md:34` | ❌ | the product's own estimator gives `calls = 2 + steps + (1 + mutating)`; a 10-step flow is **13–23**, not 40–50 (`browser_flow.py:24-44`). No measured token data. |
| “10-step regression flow 40–50 → 1” | `docs/BROWSER_TESTING.md:502-511` | ❌ | same; `flow_tokens` is `len(json(report))/4`, `primitive_tokens` is a formula, not a tokenizer (`browser_flow.py:24-44,306-321`) |
| “52 MCP tools” | `README.md:465`; `docs/BROWSER_TESTING.md` | ✅ | `tests/test_mcp_docs_generator.py` pins 52; `test_mcp_remote.py:301-306` asserts 52 |
| “10 built-in tools” | `README.md:193` | ❌ | 18 registered (`tests/test_builtin_tool_registry.py:45-62`); report says 17 (`JAMBUBROWSER_REPORT_2026.md:40`) |
| “117 tests, make test-backend” | `README.md:105` | ✅ | the 4 core files contain 23+28+32+34 = 117 `def test_*` |
| “109 tests / 104 Vitest tests” | `README.md:108,459` | ❌ | tree has 50 `*.test.*` files with 459 `test()`/`it()` calls; the two README numbers disagree with each other |
| “50 frontend test files” | `README.md:111` | ✅ | `find browser-app/src -name '*.test.*' | wc -l` = 50 |
| “117 Python test files” | `README.md:111` | ✅ | `ls tests/test_*.py | wc -l` = 117 |
| “CI runs all passing test categories” | `README.md:463-466` | ⚠️/❌ | CI enumerates ~39 files (~847 of 2,502 test functions); browser/bench/cert/QA suites are excluded |
| “2,789 passing; failure set byte-identical” | `docs/JAMBUBROWSER_REPORT_2026.md:49,354` | ⚠️ | the same line says 57 failed + 17 errors; “byte-identical to baseline” is not a green suite. `CAPABILITY_REPORT.md:50` claims 1,878 passed / 0 failed — contradictory. |
| “1,878 passed / 0 failed” | `docs/CAPABILITY_REPORT.md:50` | ⚠️ | contradicts the 2,789/57/17 report; stale (Oct 3 vs Oct 21) |
| “36,949 lines / 131 files” | `docs/JAMBUBROWSER_REPORT_2026.md:40` | ⚠️ | current `tests/*.py` = 35,967 lines / 126 .py files (132 tracked files) |
| “471 tests / 48 files” frontend | `docs/CAPABILITY_REPORT.md:50` | ⚠️ | 50 test files, 459 test calls in the current tree |
| “393 tests / 42 files” frontend | `docs/IMPROVEMENT_PLAN.md:6,166` | ⚠️ | stale |
| “22 unit tests / 30 E2E tests” | `docs/ARCHITECTURE.md:253-254` | ❌ | the tree has 2,502 test functions; this is ancient |
| “Eval certificates freeze spec, coverage, verdict” | `docs/EVAL_CERTIFICATES.md:10-49` | ✅ | `eval_cert.py:49-143,235-266`; tests cover tamper/coverage/recompute (`test_eval_cert.py`) |
| “Certificates bind scoring rule” | `docs/EVAL_CERTIFICATES.md:76-78` | ⚠️ | the spec records a free-text rule, not the actual per-task graders; one task uses a custom grader (`privacy.py:20-21,34`) |
| “Certificates bind the model” | `eval_cert.py:10,69-72` | ❌ | `build_spec` accepts `model` but `run_and_certify` never passes it; `subject.model` is always `"default"` (`eval_cert.py:49-75,173-228`) |
| “Coverage detects dropping a failed task” | `docs/EVAL_CERTIFICATES.md:43-49` | ✅ | `compute_verdict` missing/extra/duplicate (`eval_cert.py:86-143`) |
| “Coverage detects editing a gold answer” | implied by “frozen spec” | ❌ | the task portion of the spec is IDs only; prompts/expected/graders are not hashed (`eval_cert.py:49-75`) |
| “One call replaces 40–50 tool calls” | `docs/BROWSER_TESTING.md:21-25` | ❌ | API supports one call, but the call-count claim is not measured; the estimator says 13–23 for 10 steps |
| “30–60 FPS screencast” | `docs/BROWSER_TESTING.md:474-477`; `CAPABILITY_REPORT.md` | ⚠️ | code starts a CDP screencast (`browser_page.py:997-1025`) but no FPS test/benchmark |
| “FEA Lab verified live” numbers | `docs/FEA_LAB_CAPABILITIES.md:221-260` | ⚠️ | manual probe against a private app (`tools/fealab_probe.py`), not automated, not reproducible in CI |
| “Live verification (real Playwright, real example.com)” | `docs/BROWSER_SESSIONS.md:80-90` | ⚠️ | a manual 3-step transcript (1 snapshot, 1 allowed nav, 1 blocked nav); not a benchmark and not CI |
| “Real Playwright path is exercised by live verification” | `tests/test_browser_agent.py:1-8` | ⚠️ | the pytest path is fake; only `test_browser_diagnosis.py` is real and it is skipped without Chromium; the FEA probe is manual |
| “MCP stdio + remote, 52 tools” | `README.md:465` | ✅ | `test_mcp_docs_generator.py` + `test_mcp_remote.py:301-306` |
| “Agent loop, tool protocol, untrusted channel covered by tests” | `docs/SEARCH_BENCHMARK_2026.md:294-299` | ✅ | 16 tests in `test_bench_agent.py`; JSON channel tested (`:143-174`) |
| “Browser tests cover snapshot/iframes/uploads/downloads/multi-tab” | implied by `docs/BROWSER_TESTING.md` | ❌/⚠️ | uploads/downloads are scripted; iframes/shadow DOM have zero tests; multi-tab is unsupported; snapshot is projection-only |

---

## 9. Concrete recommendations (short form)

### Must do before quoting any browser-agent number

1. Replace `contains_match` with **all-required / exact / numeric** graders;
   use `metrics.number_match` for numeric tasks; add per-task content hashes to
   the cert spec.
2. Fix the eight wrong/leaked tasks above; add a test that every `expected`
   token is **not** a substring of the prompt, and that multi-part tasks use an
   all-of grader.
3. Run the 391 browser tests + 89 bench tests + 19 cert tests in CI with
   Chromium; add a `test_browser_diagnosis` job (it will no longer be skipped).
4. Add a 25-task local web-agent suite with **state assertions** (URL, DOM,
   DB row, downloaded file hash) and a fixture app committed to the repo.
5. Capture tokens/cost/latency/steps in the bench agent and eval agent mode;
   exclude errored tasks from the headline mean or report them as a separate
   denominator.
6. Add a baseline JSON + per-PR gate; repeat failures 3× and record flake.

### Should do to make the claim defensible

7. Implement the stale-ref re-observation loop (`DEFAULT_REOBSERVE_BUDGET`);
   add iframe/shadow-DOM/multi-tab tests; add a popup/new-page handler.
8. Fix the silent truncation flags (200 elements, 60 rows, 4000 chars) and
   measure snapshot fidelity on 50 labelled pages.
9. Add a 50-page adversarial injection suite (hidden text, comments,
   zero-width, fake system banners) and a safety-violation counter.
10. Implement BrowseComp-Plus pagination + the real 100K corpus loader + an
    on-disk cache; enforce the 512-token context with a tokenizer.
11. Build the BrowserGym/WebArena-Verified adapter and run the 258-task Hard
    subset ×3 nightly; publish the full 812 ×3 with artifacts.

---

## Appendix A — File inventory (what to read first)

| Path | Why |
|---|---|
| `backend/eval/harness.py` | task/result model, default grader, agent mode, cost bug |
| `backend/eval/tasks/webarena_mini.py` | the “WebArena” suite that is not WebArena |
| `backend/eval/tasks/gaia.py`, `gaia_mini.py` | wrong gold answers |
| `backend/eval/tasks/memory.py`, `privacy.py`, `swebench.py` | prompt-leaked / non-executed tasks |
| `backend/eval/store.py`, `report.py`, `cli.py` | persistence, category/difficulty bugs, manual gate |
| `backend/eval/runners/__init__.py` | empty package |
| `backend/bench/runner.py` | protocol, error/mean bug, first-search retrieval metric |
| `backend/bench/agent.py` | agent loop, `top_k` ignored, usage discarded |
| `backend/bench/suites.py` | 100-row cap, no corpus loader, dead cache |
| `backend/bench/grader.py` | deterministic graders; entity normalisation bug |
| `backend/modules/eval_cert.py` | frozen spec, coverage, signature; task-content/model gaps |
| `backend/modules/browser_agent.py` | session, snapshots, approvals, receipts, dead reobserve budget |
| `backend/modules/browser_page.py` | catalog, frames, shadow DOM, 200-element cap |
| `backend/modules/browser_debug.py` | compact projection, silent 60-row cap |
| `backend/modules/browser_flow.py` | token-savings estimator (formula, not measurement) |
| `.github/workflows/test.yml` | what CI actually runs |
| `.github/workflows/audit.yml` | the only real-browser CI job |
| `tests/test_browser_*.py` | 391 tests, 15 real |
| `tests/test_bench*.py`, `test_eval*.py` | 89 bench + 57 eval/cert tests, mostly not in CI |
| `docs/EVAL.md`, `EVAL_CERTIFICATES.md`, `SEARCH_BENCHMARK_2026.md` | the honest caveats and the overclaims |
| `docs/BROWSER_TESTING.md`, `BROWSER_SESSIONS.md`, `FEA_LAB_CAPABILITIES.md` | browser capability claims and manual probes |

## Appendix B — Commands (once the environment works)

```bash
python -m playwright install chromium
python -m backend.eval list
python -m backend.eval run --suite smoke --provider mock
python -m backend.eval compare --suite webarena-mini --providers mock,ollama
JAMBU_LLM_PROVIDER=mock python -m pytest tests/test_browser_agent.py tests/test_browser_flow.py \
  tests/test_browser_capabilities.py tests/test_browser_debug.py tests/test_browser_determinism.py \
  tests/test_browser_diagnosis.py tests/test_bench.py tests/test_bench_agent.py \
  tests/test_bench_suites.py tests/test_eval_cert.py -q
make bench
make bench-retrievers
```

In this checkout, run `make install` first — but note the dangling `.venv`
symlink (`.venv -> $HOME/.venvs/mlx -> /private/tmp/dt_venv`,
missing) must be removed before `python3 -m venv .venv` can succeed.
