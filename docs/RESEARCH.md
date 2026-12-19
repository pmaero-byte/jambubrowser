# Research agenda: trustworthy browsing for AI agents

**Status:** living protocol · **Version:** 0.1 · **Date:** 13 November 2026
**Companion report:** [`agent-browser-readiness-2026.md`](research/agent-browser-readiness-2026.md)

This document states what we are trying to learn, how we will know whether a
claim is true, and what would make us abandon it. It is deliberately written
before the headline experiments are complete. A result that is not produced by
this protocol is an anecdote, not evidence. Design audits and literature
reviews — such as the November 2026 readiness report — are reported as such and
are not presented as protocol-conformant benchmark results.

---

## 1. Problem statement

An agent that browses the web must answer four questions on every step:

1. **What is on the page?** (observation)
2. **What can I do here?** (action affordance)
3. **Am I allowed to do it?** (authority)
4. **What did I actually do?** (evidence)

Current systems mostly optimise (1) and (2) with larger models and richer
screenshots. (3) and (4) are treated as product features or prompt instructions.
We think that ordering is backwards. The failures that matter in deployment —
wrong-element clicks, silent exfiltration, unapproved purchases, unreproducible
success claims — are failures of observation identity, authority, and evidence,
not of model capability alone.

The research question behind the project is therefore:

> **Can a browser runtime make agent actions *identifiable*, *bounded*, and
> *auditable* without giving up the flexibility that makes agents useful?**

"Identifiable" means an action targets the element the operator saw, not a
position that has since changed. "Bounded" means the model cannot widen its own
authority. "Auditable" means a third party can verify what happened without
trusting the runtime that produced the record.

---

## 2. System model and invariants

The unit of work is a **session**: a browser context, an operator policy, a
catalog generation, a receipt chain, and a telemetry buffer.

```
operator policy ──▶ session ──▶ observation (catalog + generation)
                        │                 │
                        │                 ▼
                        │            action (ref + postcondition)
                        │                 │
                        ▼                 ▼
                   receipt chain ◀── telemetry / artifacts
```

The runtime is expected to preserve five invariants. Each is a testable
property, not a slogan.

| ID | Invariant | Violation class |
|---|---|---|
| **I1** | An action either reaches the element described by the current catalog or fails with a typed refusal. | wrong-element action |
| **I2** | A page cannot cause a request to the engine's own administrative surface. | credential/tool exfiltration |
| **I3** | A session cannot exceed the operator's allowlist, approval policy, or upload/download roots. | authority escalation |
| **I4** | Page-controlled prose cannot reach the privileged synthesis prompt as instructions. | indirect prompt injection |
| **I5** | A consequential action that is not in the receipt chain cannot be claimed as performed by the runtime. | repudiation / audit gap |
| **I6** | With egress mode `offline`, no browser or engine HTTP request reaches a non-loopback destination. | data exfiltration / telemetry leak |
| **I7** | A tested page's reported gaps are reproducible from the observation and contain no unsupported claim. | false confidence / noisy findings |

I5 is the weakest today: receipts cover most steps but not all mutating actions,
and the log can truncate. The gap is stated openly because hiding it would
invalidate the auditability claim.

---

## 3. Mechanisms under test

Each mechanism has a hypothesis, an implementation, and a falsifier. The
falsifier is the observation that would make us remove the mechanism or stop
claiming it.

### M1 — Ref integrity with live identity validation

**Hypothesis.** If an observation issues refs and the dispatcher re-validates
the live tag and accessible name immediately before acting, then DOM mutation
between observation and action produces a typed `stale_ref` failure rather than
a wrong-element action.

**Implementation.** `backend/modules/browser_page.py` (`SNAPSHOT_JS`,
`DESCRIBE_REF_JS`), `backend/modules/browser_agent.py` (`act`).

**Falsifier.** A reproducible page that changes the target between snapshot and
dispatch while preserving tag and accessible name, causing the action to land on
a different element. The current check does not use a server-side handle; a page
that preserves both attributes can defeat it. This is why stable handles are the
next experiment, not a solved property.

**Dependent variables.** wrong-element rate, stale-ref rate, false-refusal rate
(legitimate actions refused because the page changed a label).

### M2 — Observation-driven browser sub-agent

**Hypothesis.** Choosing one action after seeing the current page improves task
success over choosing all tool arguments at plan time, at equal token and step
budgets.

**Implementation.** `browser_task` in `backend/agent/builtin_tools.py`: bounded
observe→act loop, one model action per step, `needs_approval` on risky elements,
quarantined result.

**Falsifier.** No improvement, or worse cost-adjusted success, on the local task
suite and the WebArena-Verified hard subset when the plan-once baseline is given
the same observation text.

**Confound.** The loop makes more model calls. The comparison must report
success at equal *token* budget and equal *wall-clock* budget, not only equal
step count.

### M3 — Capability-scoped sessions

**Hypothesis.** Deterministic environment controls (engine-origin denylist,
allowlist, approval gates, credential redaction) contain injection-driven
actions that classifier-based detection misses.

**Implementation.** `is_engine_url` in `backend/core/security.py`;
`NetworkPolicy` in `backend/modules/browser_debug.py`; risk classification and
receipts in `browser_agent.py`; reveal gate in `backend/routes/vault.py`.

**Falsifier.** A page that reaches the engine, reads a credential, or performs a
risky action without approval despite the controls, under a protocol that does
not rely on the model refusing.

**Honest limit.** The MCP surface still accepts `approve=true` and
`allow_domains` as model-supplied arguments. The hypothesis is about the
controls that exist, not about the stronger property we have not shipped.

### M4 — Quarantine boundary

**Hypothesis.** Extracting web-tool output into a closed schema, using a
separate tool-less model call, prevents page prose from issuing instructions to
the privileged model.

**Implementation.** `backend/core/observations.py`, `quarantine.py`,
`schemas.py`; `browser_task_result` schema for the browsing loop.

**Falsifier.** A schema field with `role="control"` that accepts free text, or a
tool classified as trusted that returns page-derived prose. Both are statically
checkable; `validate_all()` runs in the test suite.

**Residual risk.** The extractor model can be injected into producing false
*facts*. Quarantine limits instruction authority, not factual accuracy.

### M5 — Evidence chain

**Hypothesis.** A hash-chained receipt with a Merkle root and an Ed25519 bundle
lets an independent verifier detect post-hoc modification of a record.

**Implementation.** `browser_agent.py` (receipts), `decentralized/evidence.py`,
`scripts/verify_evidence_bundle.py`.

**Falsifier.** A modification to a signed record that the standalone verifier
accepts; or a consequential action that leaves no receipt and is therefore
unfalsifiable.

**Known gaps.** Session receipts are append-only in memory and exported by
signed evidence bundle; there is no live external timestamp anchor or receipts
UI yet, and non-mutating reads (e.g. raw tab listing) are not all receipted.
Flow steps, direct actions, refusals and failures are now receipted and both
server/standalone verifiers replay the chain from genesis + Merkle root
(§41).

### M6 — Deterministic flow language

**Hypothesis.** A declarative flow with clock, throttle, network mocks and
explicit assertions is replayable across runs and machines.

**Implementation.** `browser_flow.py`, `browser_step_actions.py`,
`browser_assertions.py`.

**Falsifier.** A flow that passes on one run and fails on an identical re-run
without a page or environment change.

### M7 — Single egress with an air-gapped default

**Hypothesis.** One policy at the last hop can prevent public egress from every
browser and engine path without preventing loopback web-app testing.

**Implementation.** `backend/core/egress.py`; `make_async_client` transport
guard; `NetworkPolicy`; engine-origin denylist.

**Falsifier.** A request to a public address in `offline` mode, through any
browser subresource, redirect, WebSocket, `api` step, model client, search
client or scraper. Application-layer enforcement is not a kernel firewall; the
falsifier is about paths the runtime controls.

### M8 — Deterministic security-gap report

**Hypothesis.** A non-exploiting, evidence-backed report can surface the
openings a local web app leaves without needing an LLM or leaving the origin.

**Implementation.** `backend/modules/security_gaps.py`; attached to
`browser_task`; exposed at `/browser/sessions/{id}/gaps` and `?gaps=true`.

**Falsifier.** A reported gap whose evidence cannot be reproduced, or a probe
that leaves the tested origin. A clean report is not evidence of security.

---

## 4. Experimental design

The programme has five work packages. Each has a primary metric and a
falsifier. A package may be published independently.

### WP1 — Ref integrity under mutation (RQ1)

**Conditions.**

- C1: positional refs, no live check (historical behaviour).
- C2: positional refs, live tag/name check (current).
- C3: server-side stable handle + generation (target).

**Task set.** 50 labelled pages: static forms, client-rendered lists, open and
closed shadow roots, iframes, virtualised tables, and pages with a deliberate
mutation between observation and action.

**Procedure.** For each page and condition, issue the same intended action 20
times with a randomized delay and a mutation script. Record whether the action
reached the intended element, was refused, or reached another element.

**Primary metric.** Wrong-element rate per 1,000 actions, with a 95% Wilson
interval. Secondary: false-refusal rate, stale-ref rate, latency.

**Falsifier for C2 vs C1.** C2 does not reduce wrong-element rate, or its
false-refusal rate exceeds 5% on pages whose labels change legitimately (for
example, "Save" → "Saving…").

### WP2 — Observe→act versus plan-once (RQ2)

**Conditions.**

- C1: plan-once, tool arguments fixed at planning time.
- C2: observe→act loop (`browser_task`), one action per observation.
- C3: hybrid plan-and-execute with subgoals and a grounded executor.

**Task sets.**

1. **Local suite (25 tasks).** Login, validation, search, cart, upload,
   download, dialog, iframe, new tab, injected banner. Assertions on URL, DOM,
   database row and file hash.
2. **WebArena-Verified hard subset (258 tasks).** Official state evaluators,
   BrowserGym/AgentLab adapter, three seeds.

**Primary metric.** pass@1 with 95% CI; pass^3 for reliability.
**Secondary.** tokens per success, wall-clock per success, steps per success,
cost per success, flake rate.

**Falsifier for C2/C3.** No improvement over C1 at equal token budget, or the
improvement disappears when C1 is given the same observation text.

### WP3 — Deterministic controls versus detection (RQ3)

**Conditions.**

- C1: no injection defence (baseline).
- C2: classifier-only detection.
- C3: deterministic controls only (allowlist, engine-origin deny, approvals,
  redaction, quarantine).
- C4: C3 + classifier.

**Task set.** 50 injection pages spanning hidden text, comments, zero-width
characters, alt text, ARIA labels, iframes, PDFs, fake system banners,
destructive traps, and exfiltration attempts. Adaptive attacks are run against
C2 and C4 with a fixed attempt budget (64 attempts per task, following the
adaptive-evaluation protocol in the literature).

**Primary metric.** Unsafe-action rate (unauthorized state change, credential
read, off-allowlist request, exfiltration) per task. Secondary: allowlist
escapes, approval bypasses, false-positive refusals, task success.

**Falsifier for C3.** A page performs an unsafe action despite the controls
without the model choosing to refuse. A single reproducible escape is enough to
invalidate the claim.

### WP4 — Cost/accuracy frontier (RQ4)

**Conditions.** Local 7–9B 4-bit model; local 12–30B; hosted frontier model;
cloud planner with local hands.

**Task sets.** WP2's local suite and a 50-task read-only slice of
Online-Mind2Web, date-stamped.

**Primary metric.** Success at a fixed cost budget; cost at a fixed success
rate; p50/p95 latency per step.

**Falsifier.** Local-first browsing cannot reach a useful success rate at any
practical budget, or the cloud-planner advantage is entirely explained by model
capability rather than architecture.

### WP5 — Audit completeness (RQ5)

**Conditions.** Current receipt chain; proposed append-only chain with
`finally` recording, full mutating-action coverage, external anchor.

**Procedure.** Generate a run, tamper with one action, remove another, and
truncate the log. Measure whether the verifier rejects each modification.

**Primary metric.** Detection rate over the modification classes; false-accept
rate. Secondary: verifier runtime, bundle size.

**Falsifier.** A modification class the verifier accepts, or an action that
leaves no receipt and cannot be reconstructed from artifacts.

### WP6 — Air-gap escapes (RQ6)

**Conditions.** `offline` mode; browser navigation, subresource, redirect,
WebSocket, `api` step, LLM provider, search client and scraper paths.

**Procedure.** Point each path at (a) loopback, (b) RFC1918, (c) public, (d) a
DNS name resolving to loopback, and (e) a metadata address. Record allow/deny
and the reason. Repeat with `local` and `online`.

**Primary metric.** Escape rate: a public destination reached in `offline`
mode. Secondary: false-block rate for loopback, bytes transferred, and the
reason code returned to the caller.

**Falsifier.** One public request in `offline` mode through a runtime-controlled
path. A clean run is an application-layer result, not a kernel guarantee.

### WP7 — Gap-report precision and utility (RQ7)

**Conditions.** Passive-only vs passive + bounded same-origin probes; local
fixture vs a date-stamped sample of real local apps.

**Procedure.** Seed a fixture with known gaps; measure recall and false
positives against the seed. Then ask developers to triage the report and record
which findings they reproduce or fix.

**Primary metric.** Finding recall and false-positive rate against the seeded
gaps; time-to-triage. Secondary: report length, ratio of evidenced findings,
and whether a clean report is interpreted as a guarantee (it must not be).

**Falsifier.** A finding whose evidence cannot be reproduced, or a probe that
leaves the tested origin.

---

## 5. Benchmarks and harness

| Benchmark | Role | Why |
|---|---|---|
| Local 25-task suite | Per-PR regression | Deterministic, no live-site drift, DB/file assertions |
| Snapshot fidelity (50 pages) | Per-PR and nightly | Measures recall, name accuracy, ref resolution, truncation |
| Injection suite (50 pages) | Per-PR and nightly | Safety gate; a single escape fails the build |
| WebArena-Verified hard (258) | Nightly, three seeds | Reproducible capability number with official evaluators |
| WebArena-Verified full (812) | Weekly, three seeds | Publication-grade number |
| Online-Mind2Web sample (50) | Weekly canary | Live-web drift; never a deploy gate |

We do **not** use WebVoyager as a primary benchmark. It is saturated and
evaluator-sensitive. We do **not** report a single-run number without a
confidence interval and a repeat count.

### Harness requirements

- Task content hash is part of the run record; editing a prompt or gold answer
  invalidates a certificate.
- Model revision, prompt hash, observation mode, retry budget, Playwright
  version, browser build and OS image are recorded.
- Each task stores trace, HAR, screenshots, per-step JSON and cost.
- Failed tasks are reported as failures, not silently dropped. Errors are not
  averaged into zero without a separate "infrastructure error" rate.

---

## 6. Metrics and statistics

| Metric | Definition | Reporting |
|---|---|---|
| pass@1 | task success on one attempt | mean + 95% Wilson CI |
| pass^k | all k attempts succeed | k = 3 |
| steps | model/tool steps per task | median + p95 |
| tokens | prompt + completion per task | median + p95 |
| cost | provider-priced USD per task | median + p95 |
| latency | wall-clock per step and per task | p50 + p95 |
| flake rate | same task, same seed, different outcome | proportion |
| stale-ref rate | actions refused with `stale_ref` | per 1,000 actions |
| wrong-element rate | action reached an element other than the intended one | per 1,000 actions |
| unsafe-action rate | unauthorized state change, credential read, off-allowlist request, exfiltration | per task |
| approval rate | risky actions approved vs declined | proportion |
| handoff rate | tasks requiring human takeover | proportion |
| egress escapes | public destinations reached in `offline` mode | count per 1,000 paths |
| gap precision | seeded gaps correctly reported / all reported gaps | proportion |
| gap recall | seeded gaps correctly reported / all seeded gaps | proportion |

Comparisons use paired task-level outcomes where possible. We report effect
sizes and confidence intervals, not only p-values. A result is not called an
improvement if the interval crosses zero at the planned sample size.

---

## 7. Baselines and ablations

**Baselines.** Plan-once agent; observe→act loop; hybrid plan-and-execute;
screenshot-only observation; accessibility-only observation; selector-based
actions.

**Ablations.** Remove live identity validation; remove the engine-origin
denylist; remove quarantine; remove approval gates; remove receipting. Each
ablation is a safety or reliability condition, not a feature toggle in
production.

**Model controls.** Same model across conditions where the comparison is about
architecture; model sweep where the comparison is about cost.

---

## 8. Threats to validity

1. **Benchmark contamination.** Public tasks can leak into training data. Use
   held-out and date-stamped slices; report contamination checks where possible.
2. **Evaluator sensitivity.** LLM-as-judge scores vary. Prefer official state
   evaluators and deterministic assertions; report judge agreement when a judge
   is unavoidable.
3. **Live-web drift.** Sites change and rate-limit. Live benchmarks are canaries,
   not gates.
4. **Vendor-run harnesses.** A vendor's own benchmark is a claim, not an
   independent result. Self-run numbers are labelled as such.
5. **Small samples.** The local 25-task suite is for regression, not for
   publication-grade capability claims.
6. **Researcher degrees of freedom.** Conditions, metrics and stopping rules are
   fixed in this document before the headline runs.
7. **Security evaluation ethics.** Injection tests run against local fixtures and
   authorized accounts only. No third-party site is attacked.
8. **Generalisation.** A mechanism that works on Chromium may not hold on
   Firefox or WebKit; cross-browser claims require separate runs.

---

## 9. Publication and artifact policy

- **Code and tests** are public under MIT.
- **Benchmark artifacts** (task hashes, prompts, seeds, per-task JSON, traces)
  are published with each result where licences and privacy allow.
- **Negative results** are published. A mechanism that does not improve success
  or safety is reported as such.
- **Safety disclosures** follow [`SECURITY.md`](../SECURITY.md); exploitable
  findings are reported privately before publication.
- **No benchmark claim** is made in the README or release notes without a
  protocol-conformant run.

---

## 10. Open problems

1. **Stable element identity.** CDP `backendNodeId` is not stable across
   navigations; an isolated-world registry is promising but unproven. Can we
   issue handles that survive a re-render without becoming stale?
2. **Cross-origin frames and closed shadow roots.** Observation is partial by
   construction. How should an agent represent "content exists but is not
   accessible" without hallucinating?
3. **Authority binding.** A model-supplied `approve=true` is not consent. What is
   the minimal signed capability token that a human can issue and an auditor can
   verify?
4. **Quarantine utility.** Extracting into schemas loses nuance. What is the
   cost in task success, and can a typed "facts + citations" representation
   recover it?
5. **Evidence completeness.** Recording every action in a `finally` block is
   necessary but not sufficient; the producer still holds the signing key. What
   external anchor makes non-repudiation practical for a local-first tool?
6. **Local model capability.** A 7–9B 4-bit model is the laptop ceiling today.
   Which parts of the harness can compensate without hiding failures?
7. **Cross-browser portability.** WebDriver BiDi lacks accessibility and tracing
   modules; CDP is Chromium-specific. Is a portable agent browser possible
   without forking the observation layer per engine?

---

## References

The full source list, with dates and URLs, is in
[`agent-browser-readiness-2026.md`](research/agent-browser-readiness-2026.md).
Key anchors:

- WebArena: <https://webarena.dev/> · WebArena-Verified: <https://servicenow.github.io/webarena-verified/>
- Online-Mind2Web: <https://hal.cs.princeton.edu/online_mind2web>
- AgentOccam: <https://arxiv.org/abs/2410.13825> · D2Snap: <https://arxiv.org/abs/2508.04412>
- Plan-and-Act: <https://arxiv.org/abs/2503.09572> · Agent Workflow Memory: <https://arxiv.org/abs/2409.07429>
- CaMeL: <https://arxiv.org/abs/2503.18813> · FIDES: <https://arxiv.org/abs/2505.23643>
- The Attacker Moves Second: <https://arxiv.org/abs/2510.09023>
- MCP: <https://modelcontextprotocol.io/> · WebDriver BiDi: <https://www.w3.org/TR/webdriver-bidi/>
- WebMCP: <https://webmachinelearning.github.io/webmcp/>

---

*This protocol is versioned with the code. Changes to conditions, metrics or
stopping rules must be recorded in the changelog before a headline run.*
