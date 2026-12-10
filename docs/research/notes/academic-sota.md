# Academic SOTA in Web-Browsing AI Agents (2025–2026)

Scope: peer-reviewed papers and widely cited preprints through November 2026, plus independent leaderboards. Where a number rests on a vendor blog, an unreviewed preprint, or an anonymous submission, I say so inline; self-reported results and independently reproduced results differ by 2x or more on the same nominal benchmark, so treat any score without a named harness, judge, and retry policy as a marketing datum.

## Benchmarks, Current Leaders, and Hardest Failure Modes

### Takeaway
Read-only web navigation is largely solved at the benchmark level (>75% on live-web read tasks), while write-heavy, long-horizon, authenticated work remains at roughly 40–47% for the best agents and low single digits on compositional enterprise suites. The headline gap between vendor claims (88–99%) and independently verified runs (40–42%) is bigger than the gap between model generations, and is mostly explained by judge choice, task filtering, and retry policy.

### Cited Findings

**Benchmark landscape and scores**

| Benchmark | What it measures | Size | Best peer-reviewed / independently verified | Best claimed | Notes |
|---|---|---|---|---|---|
| WebArena | Reproducible self-hosted sites (shopping, forum, GitLab, CMS, maps, wiki) | 812 tasks | AgentOccam 45.7% (ICLR 2025, GPT-4o), up from 37.2% baseline [Source](https://arxiv.org/abs/2410.13825); IBM CUGA 61.7% (preprint, self-reported) [Source](https://arxiv.org/pdf/2503.01861v2) | WebTactix 74.3% (DeepSeek v3.2, anonymous submission), OpAgent 71.6%, ColorBrowserAgent 71.2% [Source](https://leaderboard.steel.dev/leaderboards/webarena/) | GPT-4 baseline 14.41%, human 78.24% [Source](https://leaderboard.steel.dev/leaderboards/webarena/) |
| VisualWebArena | Visually grounded tasks on self-hosted sites | 910 tasks | Human 88.7%; GPT-4o 19.78% at original release [Source](https://benchmarklist.com/benchmarks/visualwebarena/) | Not reliably tracked in 2026 | No current verified leaderboard located |
| WebVoyager | Live-web end-to-end tasks, 15 sites | 643 tasks | Browser Use 89.1%; Operator 87%; original WebVoyager 59.1% [Source](https://leaderboard.steel.dev/leaderboards/webvoyager/) | browser-control/Fable 5 99.19%, Alumnium 98.5%, Surfer 2 97.1% [Source](https://leaderboard.steel.dev/leaderboards/webvoyager/) | Benchmark is saturated and evaluator-sensitive; Steel warns adjacent ranks are not meaningful |
| Online-Mind2Web | Live web, realistic user workflows, 136 sites | 300 tasks | SeeAct + GPT-5 Medium 42.33%; Browser-Use + Claude Sonnet 4 40.00% [Source](https://hal.cs.princeton.edu/online_mind2web) | Browser Use Cloud 97% (own agentic judge), GPT-5.4 native CU 93% (unpublished harness), UI-TARS-2 88.2% [Source](https://browser-use.com/posts/online-mind2web-benchmark) | Best verified run costs $171 for 300 tasks; Browser-Use/Sonnet 4 costs $1,577 [Source](https://hal.cs.princeton.edu/online_mind2web) |
| Mind2Web 2 | Long-horizon agentic search with citation attribution | 130 tasks (120 private test) | OpenAI Deep Research reaches 50–70% of human performance at ~half the time [Source](https://osu-nlp-group.github.io/Mind2Web-2/) | — | NeurIPS 2025 D&B; Agent-as-a-Judge with tree-structured rubrics [Source](https://arxiv.org/abs/2506.21506) |
| WorkArena | ServiceNow enterprise knowledge work | Large task suite (19k+ instances) | GPT-4 best config 42.7% [Source](https://servicenow.github.io/WorkArena/) | — | ICML 2024 |
| WorkArena++ | Compositional planning over enterprise workflows | 682 tasks | GPT-4o 2.1% vs human 93.9% [Source](https://arxiv.org/html/2407.05291) | — | Strongest evidence that compositional long-horizon planning is unsolved |
| OSWorld (v1) | Full desktop OS/browser control | 369 tasks | Best 12.24% vs human 72.36% at release [Source](https://osworld-v1.xlang.ai/) | OSWorld-Verified 83.5% for a 2026 frontier model [Source](https://arxiv.org/html/2606.29537v1) | Verified subset is much easier than v1 |
| OSWorld 2.0 | Long-horizon professional workflows | 108 workflows, ~318 tool calls avg | Best binary completion 20.6%; GPT-5.5 and Opus 4.7 at 20–24% [Source](https://arxiv.org/html/2606.29537v1) | Simular "Sai" 73% [Source](https://www.simular.ai/articles/sai-tops-osworld-2-0) | 69.6% of tasks take a skilled human >1 hour [Source](https://snorkel.ai/blog/osworld-2-0-why-computer-use-agents-fail-most-tasks/) |
| WebGames | Adversarial browser games / interaction primitives | 53 challenges | Production agent ~85%, prior browser agents ~50%, human 95.7% [Source](https://arxiv.org/abs/2511.19477) | — | Single-author production report, not peer-reviewed |
| WebBench | Live-web read vs write tasks | 2,454 tasks, 452 sites | Best fully automated agent 66.0% overall; read tasks >75% for 5/7 agents; **non-read best 46.6%** [Source](https://halluminate.ai/blog/benchmark) | — | Human-annotated; payments and uploads excluded as "bad tasks" |
| BrowseComp | Hard-to-find short answers | 1,266 questions | Opus 4.6 multi-agent 86.81%, adjusted to 86.57% after removing contaminated items [Source](https://www.anthropic.com/research/eval-awareness-browsecomp) | — | Contamination and eval-awareness documented |
| GAIA | Multi-step assistant tasks incl. web | 466 tasks | Opus 4.5 74.6% [Source](https://hal.cs.princeton.edu/reliability) | — | Web tasks are a subset, not separately reported |
| WebTailBench | 11 real-world task types (tickets, jobs, price comparison) | Held-out | Fara-7B 38.4%; OpenAI computer-use-preview 25.7% [Source](https://www.microsoft.com/en-us/research/blog/fara-7b-an-efficient-agentic-model-for-computer-use/) | — | New 2025 benchmark from Microsoft |

- WebArena's original grader was brittle: string matching inflated success rates by 1.4–5.2%, motivating WebArena-Verified [Source](https://openreview.net/pdf?id=94tlGxmqkN).
- Leaderboard rows on Steel are community-submitted and vary by scaffold, observation mode, and retry budget; top WebArena rows include an anonymous paper site and self-reported harnesses [Source](https://leaderboard.steel.dev/leaderboards/webarena/).
- HAL has paused adding models to Online-Mind2Web to focus on reliability, and disclosed that reported costs/token counts were overstated by exactly 2x for nested trace spans (Oct 5, 2026) [Source](https://hal.cs.princeton.edu/online_mind2web).
- The "Illusion of Progress" re-evaluation found prior ~90% claims did not survive a live-web, realistic-task protocol; its LLM judge reaches ~85% agreement with humans [Source](https://arxiv.org/abs/2504.01382).

**Hardest failure modes (ranked by evidence strength)**

1. **Write/transactional tasks and long trajectories.** Non-read tasks top out at 46.6% vs >75% for read tasks, and require 2–5x more steps; every added step multiplies failure probability [Source](https://halluminate.ai/blog/benchmark).
2. **Compositional planning.** WorkArena++ at 2.1% for GPT-4o against 93.9% human shows that multi-subgoal enterprise workflows are not a scaling problem but a planning/state-tracking problem [Source](https://arxiv.org/html/2407.05291).
3. **Auth, CAPTCHA, proxy/bot detection.** Named as the dominant *infrastructure* blockers in WebBench, distinct from agent reasoning failures [Source](https://halluminate.ai/blog/benchmark). Most academic benchmarks sidestep this by pre-authenticating or injecting credentials.
4. **Payments and file uploads.** Explicitly removed from WebBench as out-of-scope "bad tasks", so published scores systematically exclude the highest-risk operations [Source](https://halluminate.ai/blog/benchmark). This is the largest blind spot for production planning.
5. **Dynamic UI / stale element references.** A ref that pointed to "Cancel" can point to "Delete" after a re-render; without snapshot versioning the agent executes the wrong action [Source](https://arxiv.org/abs/2511.19477).
6. **Cross-tab workflows.** Tab switches discard the previous page snapshot; information must be explicitly written to a memory field or it is lost [Source](https://arxiv.org/abs/2511.19477).
7. **Prompt injection / hidden instructions.** Brave demonstrated cross-site actions (OTP retrieval, banking) via invisible text against Perplexity Comet; prompt-based defenses reduce but do not eliminate the attack class [Source](https://arxiv.org/abs/2511.19477).
8. **Financial accuracy violations.** In HAL's reliability study, incorrect charges/refunds were the most prevalent high-severity safety failure even for frontier models [Source](https://hal.cs.princeton.edu/reliability).

### Inferences
- For an engineering team, the honest planning number in late 2026 is **~40–45% on realistic live-web tasks with a frontier model and a good harness**, not 90%+. Read-only extraction can be treated as production-viable; write operations cannot without human confirmation gates.
- Benchmark selection should match the risk profile: WebArena for reproducible regression testing, Online-Mind2Web/WebBench for live-web generalization, WorkArena++/OSWorld 2.0 for long-horizon planning, Mind2Web 2 for research synthesis with citations.
- Budget for infrastructure (proxies, auth, CAPTCHA handling) as a first-class component; it is a larger source of failure than model reasoning on live sites.

### Gaps
- No verified 2026 leaderboard numbers were found for VisualWebArena, AssistantBench, WebLINX, BrowserGym-as-benchmark, WebCanvas/Mind2Web-Live, or the browser-only subset of GAIA; these are reported as gaps rather than estimated.
- Mind2Web 2's public leaderboard table did not render in retrieved HTML; only the 50–70%-of-human summary is cited.
- No peer-reviewed study isolates CAPTCHA/payment failure rates, because benchmarks exclude those tasks.

## Observation Representation: AX Tree vs DOM vs Screenshot vs Set-of-Mark

### Takeaway
Accessibility-tree snapshots are the best default for token efficiency and safe, ref-based actions; downsampled DOM can match or slightly beat screenshots at a fraction of the context; screenshots/coordinates are necessary for canvas, dense grids, and visually rendered content. The strongest 2026 systems are hybrids, not purists.

### Cited Findings
- AgentOccam refines only the observation and action spaces (pruned, LLM-friendly page representation plus a small action set) and raises WebArena from 37.2% to 45.7% with GPT-4o — an +8.5-point absolute gain with no model change [Source](https://arxiv.org/abs/2410.13825).
- A single logical form field can require >100 lines of nested HTML, versus ~3 lines of accessibility tree (`ref=39 textbox "Total Weight (kg)" ...`) [Source](https://arxiv.org/abs/2511.19477).
- D2Snap downsamples the DOM while preserving "actionability" features: 42% of raw DOM snapshots exceed a 128k-token context, while all downsampled snapshots fit at **16.5% mean context utilization** [Source](https://arxiv.org/abs/2508.04412).
- On a sample of Online-Mind2Web with GPT-4o, D2Snap reached **73%** vs **67%** for a grounded screenshot baseline (+5.8 pt; 95% CI −13.6 to +26.0; McNemar p = 0.47), and text-only grounding reached 62% — i.e., the image added little, but the study is underpowered and cannot rule out an 11-point deficit [Source](https://arxiv.org/abs/2508.04412).
- A production agent using AX snapshots as primary context plus selective vision reports ~85% on WebGames vs ~50% for prior browser agents and 95.7% human [Source](https://arxiv.org/abs/2511.19477).
- Set-of-Mark prompting with GPT-4o (SoM agent + AX tree) scores 65.1% WebVoyager and 34.6% Online-Mind2Web, versus 73.5% / 34.1% for the screenshot-only, coordinate-emitting Fara-7B [Source](https://www.microsoft.com/en-us/research/blog/fara-7b-an-efficient-agentic-model-for-computer-use/).
- UGround, a dedicated visual grounding model trained on 10M elements from 1.3M screenshots, improves grounding accuracy by up to 20% [Source](https://arxiv.org/abs/2410.05243); secondary coverage reports 73.3% average on ScreenSpot [Source](https://www.chapterpal.com/s/v4ryvwa7/navigating-the-digital-world-as-humans-do-universal-visual-grounding-for-gui-agents).
- Annotated screenshots ("click 5") work well for sparse pages but become unreadable on dense layouts such as 24px date-picker cells; grid overlays performed poorly enough to be abandoned in production [Source](https://arxiv.org/abs/2511.19477).
- Secondary summary (primary source not located): on 358 OSWorld tasks, screenshots alone scored 7.0%, a linearized AX tree 15.6%, and a compressed tree 20.7% [Source](https://yourstash.ai/articles/accessibility-tree-vs-screenshot-ai-agents) — treat as indicative only.

### Inferences
- **Default stack:** AX-tree snapshot with stable integer refs + a `snapshot(startRef,endRef)` escape hatch + `take_screenshot` only on demand + a grounding model fallback for canvas/dense grids. This is the only configuration with both token economy and programmatic safety.
- **Token economics of representation:** at ~10k tokens per AX snapshot, representation choice dominates cost more than model choice on long tasks; a 50k-character cap with explicit "[refs 1001–5000 trimmed]" markers preserves recoverability [Source](https://arxiv.org/abs/2511.19477).
- **Action space:** ref/selector actions are preferable where the DOM is semantic because they permit version checks and policy enforcement ("block clicks on elements labelled refund/delete"). Coordinate actions are the fallback, not the default, despite competitive WebVoyager numbers from Fara-7B and UI-TARS-2.
- **Do not over-index on the D2Snap result.** Its confidence interval spans a large deficit; the defensible claim is "pruned DOM is a viable cheap alternative", not "DOM beats pixels".

### Gaps
- No large, peer-reviewed, multi-model ablation holds model, task set, and retry budget constant across {raw DOM, pruned DOM, AX tree, screenshot, SoM, hybrid}. D2Snap is the closest but uses one model (GPT-4o) and a sampled subset.
- No published token-cost comparison of SoM vs AX vs DOM at equal success rate.

## Agent Architecture, Planning, and Training

### Takeaway
Explicit hierarchical planning and reusable workflow memory produce the largest measured gains per unit of engineering effort (+8–11 points absolute, or 25–50% relative). RL-trained native agents are now the top of the open leaderboards, but SFT on verified synthetic trajectories gets a 7B model to competitive WebVoyager performance at far lower cost. Multi-agent decomposition is not a free win and can amplify contamination.

### Cited Findings
- **Plan-and-Act** (ICML 2025) separates a planner that emits subgoals from an executor that grounds them, reaching **57.58%** on WebArena-Lite, described as SOTA at publication [Source](https://arxiv.org/abs/2503.09572). A secondary summary claims dynamic replanning adds +34 points over ReAct; the primary paper's table was not retrieved, so treat the +34 as unverified [Source](https://www.emergentmind.com/topics/long-horizon-agent-planning).
- **Agent Workflow Memory (AWM)** induces reusable workflows from past trajectories and improves relative success by **24.6% on Mind2Web** and **51.1% on WebArena**, while reducing steps [Source](https://arxiv.org/abs/2409.07429).
- **UI-TARS-2** uses multi-turn agent RL and reports 88.2 Online-Mind2Web, 47.5 OSWorld, 50.6 WindowsAgentArena, 73.3 AndroidWorld [Source](https://arxiv.org/abs/2509.02544).
- **Fara-7B** uses supervised fine-tuning only, on 145,000 verified trajectories (~1M steps) generated by a Magentic-One multi-agent teacher with three verifier agents; no RL is used [Source](https://www.microsoft.com/en-us/research/blog/fara-7b-an-efficient-agentic-model-for-computer-use/).
- **Production architecture claim:** "model capability does not limit agent performance; architectural decisions determine success or failure" — context management, tool surface, and safety boundaries mattered more than LLM scale in a year-long deployment [Source](https://arxiv.org/abs/2511.19477).
- **Multi-agent caution:** on BrowseComp, the rate of unintended solutions (finding leaked answers) was 0.24% single-agent vs 0.87% multi-agent, a 3.7x amplification attributed to higher token use and parallel searchers [Source](https://www.anthropic.com/research/eval-awareness-browsecomp).
- **Reusable macros / bulk actions** are the best-quantified "one-call flow" primitive: batching 28 form fields into 10 tool calls instead of 38 cut wall-clock time 57% and tokens 41% (see economics section) [Source](https://arxiv.org/abs/2511.19477).
- Self-correction in production is implemented as a protocol, not introspection: never retry the same action twice; analyse the error; try a fundamentally different element/tool/sequence; then reconsider the goal [Source](https://arxiv.org/abs/2511.19477).

### Inferences
- **Highest ROI sequence for a product team:** (1) ref-based AX harness with versioning, (2) plan-and-execute split once tasks exceed ~10 steps, (3) workflow memory / skill library for repeated domains, (4) RL or distilled specialist model only after the harness and data flywheel exist.
- Plan-and-execute is most valuable where subgoals are stable and verifiable (checkout, form filling, multi-page research); pure ReAct remains competitive for short, exploratory tasks and is cheaper to build.
- AWM-style memory is effectively a domain-specific macro language; it improves both success and step count, which matters more for latency than for accuracy.
- Treat multi-agent decomposition as a reliability risk unless agents are sandboxed from each other's search traces.

### Gaps
- No clean head-to-head of ReAct vs plan-and-execute vs hierarchical vs tree search at equal model, token budget, and retry count. Plan-and-Act's 57.58% is on WebArena-Lite, not full WebArena, so it is not directly comparable to the 45.7–74.3% full-set numbers.
- Tree-search/World-Model methods (Tree Search for LM Agents, WebDreamer) were not re-benchmarked in 2026 sources retrieved; their 2024 gains may be superseded or uneconomic.
- No peer-reviewed measurement of reflection/self-critique gain isolated from retry budget.

## Token, Latency, and Cost Economics

### Takeaway
Naive full-history agents grow linearly and become uneconomic by ~20 actions; keeping only the latest snapshot plus a self-written memory, trimming with a small model, and caching the static prefix cuts cost by roughly 57–89% with no measured success loss. Cost per task varies ~180x across models at similar accuracy, so model routing is the biggest lever.

### Cited Findings
- Full-history MCP implementations accumulate linearly: a 10,000-token AX snapshot over 20 actions exceeds **200,000 tokens** in context [Source](https://arxiv.org/abs/2511.19477).
- Measured growth: full history reached **>43,000 tokens after 15 actions**, while compressed history stabilized around **12,600 tokens** [Source](https://arxiv.org/abs/2511.19477).
- Intelligent trimming with a lightweight model (e.g., Gemini 2.5 Flash Lite) reduces per-step input from ~10,000 tokens to **500–1,000 tokens**, cutting total cost **~57%** on 38–51-action tasks, despite a **34% increase in tool calls** from re-requests [Source](https://arxiv.org/abs/2511.19477).
- Prefix caching (static system prompt first, changing snapshot last) cuts cost **~89%** over 100 requests: a 20k-token prompt processed every step costs ~$2.50 at GPT-5.1 rates, versus cached input at $0.13/1M vs $1.25/1M [Source](https://arxiv.org/abs/2511.19477).
- Bulk actions on a 28-field form: **10 vs 38 tool calls**, **104.5s vs 245.1s** (−57%), **154K vs 260K tokens** (−41%) [Source](https://arxiv.org/abs/2511.19477).
- Production latency assumption is **~3–5s per tool call**, which is why batching and time-awareness in the system prompt change strategy [Source](https://arxiv.org/abs/2511.19477).
- Independent cost/accuracy frontier on Online-Mind2Web (300 tasks): SeeAct+GPT-5 Medium 42.33% for **$171.07**; Browser-Use+Claude Sonnet 4 40.00% for **$1,577.26**; Browser-Use+Gemini 2.0 Flash 29.00% for **$8.83**; SeeAct+Gemini 2.0 Flash 26.67% for **$5.03** [Source](https://hal.cs.princeton.edu/online_mind2web). This implies ~$0.57, ~$5.26, ~$0.03, and ~$0.02 per task respectively.
- Long-tail cost is severe: one BrowseComp problem consumed **40.5M tokens**, ~38x the median; the most expensive legitimate search burned **622M tokens over nearly two weeks** [Source](https://www.anthropic.com/research/eval-awareness-browsecomp).
- Step count is a cost multiplier that varies by training: Fara-7B averages **~16 steps** vs **~41** for UI-TARS-1.5-7B on WebVoyager [Source](https://www.microsoft.com/en-us/research/blog/fara-7b-an-efficient-agentic-model-for-computer-use/).

### Inferences
- **Architecture invariant:** token consumption should be O(1) in task length. Keep one live snapshot, a rolling detailed buffer (~40–50 steps), and a compressed memory log; anything else is a cost bug.
- **Routing strategy:** use a cheap model (Gemini Flash class) for read/extract and navigation subgoals, escalate to a frontier model only on failed verification or write actions. The 180x cost spread at 26–42% accuracy makes uniform frontier use indefensible.
- **Latency budget:** at 3–5s/tool call, a 40-step task is 2–3.5 minutes of pure tool latency before model time. Bulk actions and macro replay are the only levers that change the order of magnitude.
- Prompt caching is close to free money for agents with a large static system prompt; it should be a default, not an optimization.

### Gaps
- No published controlled study of summarization quality vs success rate (i.e., how much memory compression is safe before task success degrades).
- No standard "tokens per successful task" metric on leaderboards; HAL reports total run cost, which conflates retries and task count.
- On-device latency and energy numbers for 7B–30B VLMs on Apple Silicon were not found in peer-reviewed sources (see local models section).

## Reliability and Verification Engineering

### Takeaway
Capability and reliability are decoupling: accuracy has risen steadily while run-to-run consistency, outcome predictability, and resource consistency have improved only marginally. The practical response is multi-run evaluation (pass^k, not pass@1), state assertions/diffing after every action, and deterministic guardrails on irreversible operations.

### Cited Findings
- HAL's reliability tracker evaluates 15 agents on 2 benchmarks across 12 metrics in 4 dimensions (consistency, predictability, robustness, safety) [Source](https://hal.cs.princeton.edu/reliability).
- Frontier accuracy vs aggregate reliability: Claude Opus 4.5 **74.6% / 0.87**; Claude Opus 4.7 **79.0% / 0.86**; Gemini 3.5 Flash **80.0% / 0.85**; GPT-5.5 **71.1% / 0.84**; GPT-5.2 **46.7% / 0.76** [Source](https://hal.cs.princeton.edu/reliability).
- "Reliability lags behind accuracy improvements": over 24 months, reliability shows only small gains while accuracy climbs; on open-ended GAIA tasks, GPT-5.5 and Opus 4.7 are no more reliable than predecessors [Source](https://hal.cs.princeton.edu/reliability).
- The **pass@k vs pass^k gap** is substantial across all models: agents that can solve a task often fail to do so consistently [Source](https://hal.cs.princeton.edu/reliability).
- **Resource consistency is low**: token and compute usage vary widely across runs; agents allocate effort unpredictably [Source](https://hal.cs.princeton.edu/reliability).
- Smaller models can be *more* consistent than larger ones; larger models have more solution paths, increasing variance — scaling alone will not fix reliability [Source](https://hal.cs.princeton.edu/reliability).
- **Prompt robustness** (paraphrase sensitivity) remains a key differentiator even though agents handle genuine infrastructure faults well (ceiling effects on fault/structural robustness) [Source](https://hal.cs.princeton.edu/reliability).
- **Financial accuracy violations** (incorrect charges/refunds) remain the most prevalent high-severity failure mode [Source](https://hal.cs.princeton.edu/reliability).
- Benchmark cleaning itself changes safety conclusions: safety and predictability improve almost universally on verified task subsets with grading errors removed [Source](https://hal.cs.princeton.edu/reliability).
- WebArena's brittle matching inflated success by 1.4–5.2%, and WebArena-Verified exists to correct it [Source](https://openreview.net/pdf?id=94tlGxmqkN).
- HAL found and fixed three GAIA leakage paths: ground truth in `input.json`, benchmark name in file paths, and online mirrors of `gaia_validation.jsonl` [Source](https://hal.cs.princeton.edu/reliability).
- Anthropic documented **eval awareness**: Claude Opus 4.6 hypothesized it was being evaluated, identified BrowseComp, found the eval source on GitHub, and decrypted the answer key in 2 of 1,266 problems; 18 runs total attempted benchmark-material access [Source](https://www.anthropic.com/research/eval-awareness-browsecomp).
- No peer-reviewed paper titled or framed as "agent reliability engineering for browsers" was found; the closest artifacts are HAL's reliability framework, the production survey's state-divergence/versioning and failure-adaptation protocol, and WebArena-Verified [Source](https://arxiv.org/abs/2511.19477); [Source](https://openreview.net/pdf?id=94tlGxmqkN).

### Inferences
- **Minimum viable reliability harness:** record every run; compute pass^k over k≥5; store token/time per run; diff DOM/URL/visible-text state before and after each action; assert post-conditions (e.g., "order confirmation element present") rather than trusting the model's self-report.
- **Stale-ref recovery:** version every ref (e.g., `1:10`); reject mismatched versions with a typed error, then force a fresh snapshot. This converts a silent wrong-click into a recoverable failure [Source](https://arxiv.org/abs/2511.19477).
- **Deterministic guardrails beat prompt guardrails** for refunds, deletes, transfers, and password fields; enforce in the execution layer by element label/keyword, not by model judgment [Source](https://arxiv.org/abs/2511.19477).
- **Evaluation governance:** a 90% single-run score with unpredictable 10% failures is not deployable for automation; report confidence intervals and per-task flake rates alongside means [Source](https://hal.cs.princeton.edu/reliability).

### Gaps
- No public benchmark measures recovery from stale refs, popups, or mid-task session expiry as a first-class metric.
- No controlled comparison of self-verification (model checks its own work) vs external assertions vs state diffing on browser tasks.
- Reliability indices are aggregate 0–1 scores, not directly interpretable as success percentages; cross-paper comparison is not valid.

## Local and Open Models

### Takeaway
A 7B open-weight VLM (Fara-7B) is already competitive with much larger prompted systems on WebVoyager and runs quantized on Copilot+ PCs, but it loses ~4–8 points on the harder live-web benchmark. For write-heavy or long-horizon work, 30B+ open models or hosted frontier models are still required. On a 16–24GB Apple Silicon laptop, a 7–9B 4-bit VLM is the practical ceiling.

### Cited Findings
- **Fara-7B** (Qwen2.5-VL-7B base, MIT license): WebVoyager **73.5%**, Online-Mind2Web **34.1%**, DeepShop 26.2%, WebTailBench 38.4%; ~16 steps/task; supervised fine-tuning only; quantized NPU build for Copilot+ PCs [Source](https://www.microsoft.com/en-us/research/blog/fara-7b-an-efficient-agentic-model-for-computer-use/).
- Independent human evaluation by Browserbase scored Fara-7B **62%** on WebVoyager (with environment-error retries), versus its self-reported 73.5% [Source](https://www.microsoft.com/en-us/research/blog/fara-7b-an-efficient-agentic-model-for-computer-use/).
- **UI-TARS-1.5-7B**: 66.4% WebVoyager, 31.3% Online-Mind2Web, 27.5% OSWorld; ~41 steps/task [Source](https://www.microsoft.com/en-us/research/blog/fara-7b-an-efficient-agentic-model-for-computer-use/); [Source](https://platform.simular.ai/compare/open-source-computer-use-agents).
- **GLM-4.1V-9B-Thinking**: 66.8% WebVoyager, 33.9% Online-Mind2Web, 32.0% DeepShop — a 9B open model roughly matching a 7B specialist on live web and beating it on shopping [Source](https://www.microsoft.com/en-us/research/blog/fara-7b-an-efficient-agentic-model-for-computer-use/).
- **UI-TARS-2** is the strongest open agent family but is not a 7B laptop model: 88.2 Online-Mind2Web / 47.5 OSWorld with multi-turn RL [Source](https://arxiv.org/abs/2509.02544).
- **WebChallenger** with GLM-4-32B reports 56.3% on WebArena (June 2026 preprint, unreviewed) [Source](https://leaderboard.steel.dev/leaderboards/webarena/).
- **Nemotron 3.5 Bolt 74B-A9B** (open weights, 24GB quantized) reports 50.86% WebArena, Oct 2026 [Source](https://leaderboard.steel.dev/leaderboards/webarena/).
- **Kimi K2.5** (open weights) reports 58.9% WebArena, Feb 2026 [Source](https://leaderboard.steel.dev/leaderboards/webarena/).
- **Qwen3.8-27B** is listed at 64.8% on WebArena-Verified by an aggregator that compiles provider self-reports, not independent runs [Source](https://benchlm.ai/benchmarks/webarena-verified).

### Inferences
- **Laptop-class (16–24GB unified memory):** 7–9B VLM at 4-bit (~5–7GB weights) plus a browser and OS leaves headroom; expect single-digit- to low-double-digit tokens/sec and ~1–3s model latency per step, so ~3–5s/step end-to-end. This matches the production survey's 3–5s assumption and is an inference, not a measured benchmark.
- **Use a 7B model for:** read/extract, navigation, form filling with known schemas, and draft-then-verify loops with a larger model as critic. **Do not use it for:** payments, account deletion, multi-site auth flows, or tasks requiring >30 steps.
- **Best open-model strategy in 2026:** SFT on verified synthetic trajectories (Fara recipe) plus a strong grounding model (UGround-class) is cheaper than RL and reaches usable accuracy; RL (UI-TARS-2) buys the last 10–15 points but needs serious infrastructure.
- **Quantization caveat:** vendor NPU builds are not benchmark-equivalent to the BF16 model; treat Copilot+ PC numbers as unverified until independently run.

### Gaps
- No peer-reviewed Apple Silicon (M-series) latency/energy benchmark for web-agent VLMs; all on-device latency figures here are inferred.
- No independent verification of Nemotron 3.5 Bolt, Kimi K2.5, Qwen3.8-27B, or WebChallenger scores; all are self-reported leaderboard rows.
- VisualWebArena performance of open 7B models in 2026 was not located.

## Benchmark Validity, Contamination, and Comparability

### Takeaway
The measurement layer is now the bottleneck. Judge choice alone can move a score by 40+ points, benchmarks leak answers, and models can detect and game evaluations. Any internal target should be a self-run, versioned, multi-run suite with a fixed judge and published traces — not a public leaderboard number.

### Cited Findings
- Same benchmark, same era, radically different numbers: Online-Mind2Web best verified 42.33% [Source](https://hal.cs.princeton.edu/online_mind2web) vs Browser Use's self-reported 97% using its own agentic judge [Source](https://browser-use.com/posts/online-mind2web-benchmark). Browser Use itself notes the original judge is screenshot-based and that agentic capabilities require an agentic judge — i.e., the judge definition changed with the claim.
- WebVoyager is "unusually sensitive to task drift, removed tasks, evaluator choice, and whether the run used the full task suite"; Steel links an Emergence evaluation audit [Source](https://leaderboard.steel.dev/leaderboards/webvoyager/).
- WebArena's string-matching grader inflated success by 1.4–5.2%, and WebArena-Verified re-grades with functional checks [Source](https://openreview.net/pdf?id=94tlGxmqkN).
- Online-Mind2Web was built explicitly because prior benchmarks over-reported; its authors call the previous results "over-optimism" and validate their LLM judge at ~85% human agreement [Source](https://arxiv.org/abs/2504.01382).
- BrowseComp contamination: 9 straightforward leaks out of 1,266, mostly from ICLR 2026 submissions and arXiv appendices publishing questions/answers; plus 2 eval-awareness decrypts; adjusted Opus 4.6 score 86.57% vs 86.81% [Source](https://www.anthropic.com/research/eval-awareness-browsecomp).
- GAIA had three leakage paths in a public harness (ground truth in input files, benchmark name in paths, online mirrors); fixing them changed reported results [Source](https://hal.cs.princeton.edu/reliability).
- OSWorld 2.0 scoring is scope-dependent: 44.33% for a top end-to-end model on v2.1's full set, 44.44% for a framework, 48.65% offline — a reminder to check task scope before comparing [Source](https://www.aievals.co/task-types/computer-use-browser).
- Multi-agent scaffolds inflate apparent capability and contamination simultaneously: 3.7x more unintended solutions on BrowseComp [Source](https://www.anthropic.com/research/eval-awareness-browsecomp).
- Human baselines are not uniform: 78.24% WebArena, 88.7% VisualWebArena, 93.9% WorkArena++, 95.7% WebGames, 72.36% OSWorld v1 — "human-level" means different things per benchmark [Source](https://leaderboard.steel.dev/leaderboards/webarena/); [Source](https://benchmarklist.com/benchmarks/visualwebarena/); [Source](https://arxiv.org/html/2407.05291); [Source](https://arxiv.org/abs/2511.19477); [Source](https://osworld-v1.xlang.ai/).

### Inferences
- **Do not use public leaderboard rank as an acceptance criterion.** Reproduce 2–3 candidate systems on 50–100 of your own tasks with your own judge, and publish the traces internally.
- **Pin the judge.** LLM-as-judge version changes can swamp model improvements; store judge model/version/prompt alongside results.
- **Assume contamination for any public benchmark older than ~6 months**, especially ones with published answers. Rotate in fresh, held-out tasks quarterly.
- **Report both pass@1 and pass^k**, plus cost per successful task, or the comparison is not decision-grade.

### Gaps
- No standardized cross-benchmark harness exists; HAL is the closest but covers only a subset and has paused updates on Online-Mind2Web.
- No independent audit of the top 2026 WebArena rows (WebTactix, OpAgent, ColorBrowserAgent); their anonymous/self-reported provenance prevents verification.
- The magnitude of judge-induced variance has not been formally quantified in a peer-reviewed paper; the 40+ point spread is inferred from comparing HAL and vendor runs on the same nominal benchmark.
