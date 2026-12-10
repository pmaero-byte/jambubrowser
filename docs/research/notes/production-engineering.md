# Production Engineering for Browser-Using AI Agents (as of November 2026)

Scope note: these notes cover teams that (a) expose a browser as a tool to external agents over MCP and (b) also run their own agent loop. Evidence is drawn from vendor engineering docs/blogs (Playwright/Microsoft, Anthropic, Browserbase/Stagehand, Browser Use, Cloudflare), specifications (MCP 2025-11-25, OpenTelemetry GenAI/MCP semconv), peer-reviewed/preprint work (Online-Mind2Web, WebArena-Verified, arXiv 2511.19477), and one reproducible multi-format benchmark run by a vendor (flagged as such). Vendor self-reported benchmark numbers are flagged; judge methodology differs across submissions and is not directly comparable. Docs pages marked "(2026)" are living documents accessed in November 2026; blog posts and papers carry their publication dates.

---

## 1. Observation design: what a "snapshot" should contain, and how to handle hostile pages

### Takeaway
The strongest tested default is a **hybrid, pruned DOM + accessibility-tree snapshot** (roles, accessible names, state, refs), scoped to the relevant subtree, refreshed after every action, with an explicit ref-version check. Pure accessibility snapshots are cheapest per correct action on ordinary pages but are blind to iframes, closed shadow roots, canvas, and below-the-fold content; screenshots should be a **selective second signal**, not the primary surface.

### Cited Findings

**Snapshot anatomy and mechanics (Playwright MCP, 2026 docs)**
- Playwright MCP returns a YAML-like tree of accessible elements with a unique `ref` per node: `- textbox "What needs to be done?" [ref=e5]`, `- heading "todos" [level=1] [ref=e3]`. Refs are assigned to **every node the accessibility tree exposes, not just interactive ones**, are unique within a single snapshot, and are valid only **until the page changes**. — [Playwright MCP Snapshots](https://playwright.dev/mcp/snapshots) (2026)
- Tools accept either a ref (`e12`, or `f1e12` for the first iframe) or a Playwright selector (`getByRole('button', { name: 'Submit' })`, `#submit`). Stale refs fail with a specific, recoverable error: `Ref <ref> not found in the current page snapshot. Try capturing new snapshot.` — [Playwright MCP Snapshots](https://playwright.dev/mcp/snapshots) (2026)
- Snapshot shaping is a first-class API: `browser_snapshot` supports `target` (subtree), `depth`, `boxes` (viewport-relative CSS-pixel bounding boxes as `[box=x,y,w,h]`), and `filename`; global flags `--snapshot-mode=none` and `--snapshot-boxes` exist. `browser_find` searches the snapshot with text or regex and returns only matching nodes plus their path from the root, explicitly to avoid capturing a whole large page. — [Playwright MCP Snapshots](https://playwright.dev/mcp/snapshots) (2026)
- Most tools return a fresh snapshot automatically after each action; the documented best practices are "use refs, not selectors", "re-snapshot after navigation", "use `browser_find` on large pages", "combine with screenshots when visual context matters", "check for dialogs before proceeding". — [Playwright MCP Snapshots](https://playwright.dev/mcp/snapshots) (2026)

**Format cost/accuracy trade-off (vendor-run benchmark with public fixtures, Stagehand, Oct 6 2026)**
- Methodology: 10 pages across 10 sites (including a 500-row table, a form with unlabeled inputs, same-origin and cross-site iframes, and a closed shadow root), one model (`claude-sonnet-5`), 3 repeats, 1,440 calls, ~$21.59; fixtures and logs public. — [Stagehand: 6 ways to translate a web page into LLM context](https://www.stagehand.dev/blog/html-vs-markdown-vs-accessibility-tree-llm) (Oct 6, 2026)
- Median tokens per page representation:

| Page | Raw HTML | Markdown | A11y tree | Browser Use indexed DOM | Stagehand hybrid | Screenshot |
|---|---|---|---|---|---|---|
| saucedemo login | 1,091 | **107** | **134** | 192 | 403 | 1,337 |
| form | 3,109 | **475** | 1,140 | 1,393 | 2,401 | 1,337 |
| books listing | 15,118 | 4,902 | 6,527 | 4,148 | 7,416 | **1,337** |
| 500-row table | 52,977 | **30,087** | 79,719 | 73,271 | 76,702 | **1,337** |

  Tokenizer is Anthropic's; o200k counts run 17–34% lower. A screenshot is a near-constant ~1,337 tokens per viewport. — [Stagehand](https://www.stagehand.dev/blog/html-vs-markdown-vs-accessibility-tree-llm) (Oct 6, 2026)
- Accuracy did **not** track token count. READ / ACT accuracy: raw HTML 92% / 79%; Markdown 80% / 70%; accessibility tree 88% / 83%; Browser Use indexed interactive DOM 86% / **97%**; Stagehand pruned DOM + a11y tree **96% / 97%**; screenshot 72% / 73%. Tokens per correct answer (excluding the table): 5,094 / 1,992 / 2,708 / **1,965** / 3,196 / 1,992. — [Stagehand](https://www.stagehand.dev/blog/html-vs-markdown-vs-accessibility-tree-llm) (Oct 6, 2026)
- Concrete failure modes found: Markdown loses form state and unlabeled inputs (6/24 on attribute-only tasks; **0/9** on saucedemo login inputs); screenshots see 129/129 above-the-fold items but only 3/39 below the fold and 0/27 far below it; the default `aria_snapshot()` and raw HTML/Markdown cannot see iframes or the closed shadow root (**0/21** on those calls); Browser Use's serializer drops one-character text nodes so pagination links "2"–"9" appear as empty `<a />`, and it omits the selected `<select>` option (3 READ misses); Stagehand's hybrid has no coverage failure but costs 1.58–2.45x Browser Use's tokens (median 1.74x). — [Stagehand](https://www.stagehand.dev/blog/html-vs-markdown-vs-accessibility-tree-llm) (Oct 6, 2026)
- Caveat: this benchmark is published by a vendor whose hybrid format wins on accuracy; the methodology and raw logs are public, but treat the ranking as indicative, not neutral. — [Stagehand](https://www.stagehand.dev/blog/html-vs-markdown-vs-accessibility-tree-llm) (Oct 6, 2026)

**Why raw DOM and pure vision fail (production write-up, Nov 22 2025)**
- A single labeled text input ("Total Weight (kg)") required **over 100 lines of nested HTML**, versus two lines of accessibility snapshot (`ref=39 textbox "Total Weight (kg) Required question" ... focusable focused required`). — [Building Browser Agents: Architecture, Security, and Practical Solutions, arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) (Nov 22, 2025)
- Vision-only agents misplace bounding boxes on dense small targets: 24px date-picker cells caused repeated failures "sometimes requiring several minutes"; Gemini 2.5/3 Pro bounding-box APIs still failed on dense grids. Annotation overlays ("click 5") work with a handful of elements but become unreadable with hundreds of clickable 24px cells. Grid-coordinate mapping ("click 4x7") was tried and **abandoned**. — [arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) (Nov 22, 2025)
- The production architecture uses accessibility snapshots as the primary planning surface, a fresh snapshot after every interaction, selective `take_screenshot`, and delegation to a separate vision model that returns **ref-like structured items** (e.g., `ref=5 "14 November"`) for canvas/image content. It reports ~85% on WebGames (53 challenges) vs ~50% for prior browser agents and 95.7% human. — [arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) (Nov 22, 2025)
- The same paper notes accessibility snapshots are not universal: WCAG non-compliance, unlabeled icon buttons (date pickers/dropdowns), tooltips appended at end of `<body>` without semantic linkage, and z-order/occlusion not reflected in the snapshot. — [arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) (Nov 22, 2025)

**Frames and shadow DOM**
- The accessibility tree **flattens shadow DOM** (components appear as their rendered semantics), which is why a11y-based agents can often "see through" open shadow roots. — [Max Design: How does Shadow DOM appear in the accessibility tree?](https://www.maxdesign.com.au/articles/the-shadow-dom.html) (Dec 11, 2025); [Stagehand](https://www.stagehand.dev/blog/html-vs-markdown-vs-accessibility-tree-llm) (Oct 6, 2026)
- But default `aria_snapshot()`/raw HTML/Markdown cannot see **iframes or closed shadow roots** at all (0/21 in the benchmark). Playwright CSS selectors pierce **open** shadow roots (the article illustrates the older deep-combinator form `saas-metrics-card >>> div.metric-value`); closed roots require CDP/accessibility-tree access or pre-initialization instrumentation. — [Stagehand](https://www.stagehand.dev/blog/html-vs-markdown-vs-accessibility-tree-llm) (Oct 6, 2026); [DEV: Breaking Through the Black Box](https://dev.to/programmingcentral/breaking-through-the-black-box-how-ai-agents-conquer-shadow-doms-canvas-elements-and-iframes-369a) (Jul 31, 2026, ed. Oct 4, 2026)
- Recommended posture from a practitioner comment on that article: a capability ladder — (1) semantic DOM/stable app API, (2) accessibility tree with **frame lineage**, (3) authorized frame-specific automation, (4) vision/coordinates with confidence and post-action verification, (5) instrumentation only in owned/test environments. Pre-initialization monkey-patching to capture closed shadow roots "changes the page's security and execution model" and should be an explicit privileged mode. — [DEV comment](https://dev.to/programmingcentral/breaking-through-the-black-box-how-ai-agents-conquer-shadow-doms-canvas-elements-and-iframes-369a) (Aug 1, 2026)
- For nested frames, flatten recursively and annotate frame lineage (`[Frame: #payment-iframe -> #billing-iframe]`), then route actions by descending the frame chain. — [DEV: Breaking Through the Black Box](https://dev.to/programmingcentral/breaking-through-the-black-box-how-ai-agents-conquer-shadow-doms-canvas-elements-and-iframes-369a) (Jul 31, 2026)

**Canvas, images, and "no semantics" pages**
- A `<canvas>` exposes no DOM nodes, text nodes, or accessibility attributes — only pixels. The workable pipeline is: screenshot the canvas element (`canvas.toDataURL('image/png')` or element screenshot) → VLM identifies controls/coordinates (normalized boxes) → convert to canvas-relative coordinates → dispatch synthetic `mousedown`/`mouseup`/`click`/drag at the element's bounding-rect offset → **verify the resulting state** before continuing. — [DEV: Breaking Through the Black Box](https://dev.to/programmingcentral/breaking-through-the-black-box-how-ai-agents-conquer-shadow-doms-canvas-elements-and-iframes-369a) (Jul 31, 2026)
- Canvas-heavy apps (Google Sheets, Figma, Canva) are explicitly called out as invisible to DOM/accessibility APIs, requiring the vision fallback. — [arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) (Nov 22, 2025)
- Set-of-Mark prompting — overlaying numbered marks on an image — materially improves GPT-4V's visual grounding versus unmarked images; this is the research basis for numbered annotation overlays. — [Set-of-Mark Prompting, arXiv:2310.11441](https://arxiv.org/abs/2310.11441) (Oct 2023)
- However, numbered overlays degrade when there are hundreds of small targets (labels overlap, screenshot becomes unreadable), which is why production systems prefer DOM-derived refs and reserve overlays/vision for canvas-like regions. — [arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) (Nov 22, 2025)

**Ref stability, staleness, and versioning**
- Playwright MCP's contract is snapshot-scoped refs invalidated by page change; the only recovery is a new snapshot. — [Playwright MCP Snapshots](https://playwright.dev/mcp/snapshots) (2026)
- A tested alternative is **snapshot versioning**: refs are encoded as `version:ref` (e.g., `1:10`). On every tool call the execution layer checks the snapshot version; a mismatch fails safely rather than acting on a recycled ref. The author notes globally unique multi-character IDs also work but cost more tokens; versioned integers are the token-efficient compromise. — [arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) (Nov 22, 2025)
- Stagehand takes a third approach for cached actions: it stores the resolved **selector/action**, replays it deterministically with self-healing off, and falls back to full inference if the selector no longer resolves. — [Stagehand: Caching actions](https://docs.stagehand.dev/v4/best-practices/caching) (2026)

### Inferences
- **Minimum viable snapshot schema**: `{snapshot_id/version, tab_id, frame_path, url, title, viewport, nodes:[{ref, role, name, value/state (checked, selected, expanded, disabled, readonly, required, invalid), bounds{x,y,w,h}, visible, in_viewport, interactable, tag_hint, input_type}], truncated_ranges, dialog_open, document_ready_state}`. Roles + accessible names are the highest-signal fields; bounds are needed for occlusion/vision cross-checks and for canvas fallback.
- **Visibility must be computed, not trusted.** The a11y tree includes off-screen and zero-size nodes; include only nodes with non-empty boxes for the "act" view, and keep an off-screen index for scroll-to-find. Playwright's own definition (non-empty bounding box, not `visibility:hidden`; `opacity:0` is still "visible") is a reasonable contract to mirror. — [Playwright actionability](https://playwright.dev/docs/actionability) (2026)
- **Virtualized lists** (inference, no direct study found): only mounted rows exist in the a11y tree, so a snapshot is a viewport/window sample, not the list. Treat list containers as paginated: report `rendered_range`, `total_count` if exposed, and require an explicit `scroll`/`load_more` action between snapshots; merge by stable row key (not ref) when extracting. Never infer "item absent" from a single snapshot.
- **When to add a screenshot**: (a) canvas/image/icon-only controls, (b) suspected occlusion/z-order problems (dialog behind overlay), (c) snapshot node count is implausibly low relative to visible density, (d) user asks about visual layout/state. Budget ~1,337 tokens and ~0.8s per screenshot. — [Stagehand](https://www.stagehand.dev/blog/html-vs-markdown-vs-accessibility-tree-llm) (Oct 6, 2026); [Browser Use speed](https://browser-use.com/posts/speed-matters) (Oct 9, 2025)
- **OCR** is a fallback for text baked into images/PDFs and for canvas text that the VLM transcribes unreliably; it should not be in the hot path because it adds a model/engine call and produces no interactable targets. No controlled benchmark of OCR-in-browser-agent loops was found.
- **Delta observations**: rather than diffing raw snapshots (fragile, and refs are reassigned), diff *semantic keys* (role + name + frame path + stable DOM id) and report added/removed/changed-state nodes plus a truncated-region marker. The tested, simpler alternative is "keep one current snapshot + compressed action memory" (see §2), which achieves constant token cost without a diff engine. — [arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) (Nov 22, 2025)

### Gaps
- No published controlled study of **delta observations** vs full-snapshot-per-step, nor of virtualized-list-specific snapshot strategies.
- No neutral benchmark isolating shadow-DOM/iframe handling quality across Playwright MCP, Stagehand, Browser Use, and Chrome DevTools MCP.
- OCR accuracy/latency numbers inside browser-agent loops are absent from the sources found.
- Bounds semantics differ by tool (viewport-relative vs page-absolute, CSS px vs device px); no cross-vendor standard exists.

---

## 2. Context economy: budgets, truncation, deltas, caching, tool-result shape

### Takeaway
Token cost is dominated by **re-sending page state and history**, not by tool schemas. The tested pattern is: one current snapshot (never the full history of snapshots), a hard snapshot size cap with explicit trimmed-range markers, lightweight-model trimming for huge pages, compressed per-step memory instead of raw transcripts, static-prefix-first prompt ordering for cache hits, and small, terse tool outputs. Reported results: **57% lower cost** from trimming, **~12.6k vs 43k tokens** after 15 actions from history compression, **74.9% cache hit rate**, and **$0.0048/step** on a real shopping task.

### Cited Findings

**Hard limits and response shaping**
- Anthropic restricts tool responses in Claude Code to **25,000 tokens by default**, and recommends pagination, range selection, filtering, and truncation with sensible defaults for any tool that could consume lots of context. — [Anthropic: Writing effective tools for agents](https://www.anthropic.com/engineering/writing-tools-for-agents) (Sep 11, 2025)
- A `response_format` enum ("detailed" vs "concise") cut a Slack thread response from **206 tokens to 72 tokens (~1/3)** while preserving the IDs needed for follow-up calls in the detailed variant. — [Anthropic](https://www.anthropic.com/engineering/writing-tools-for-agents) (Sep 11, 2025)
- Return only high-signal fields: avoid `uuid`, `256px_image_url`, `mime_type`; prefer `name`, `image_url`, `file_type`. Resolving arbitrary UUIDs to meaningful names or a **0-indexed ID scheme** measurably reduced retrieval hallucinations. — [Anthropic](https://www.anthropic.com/engineering/writing-tools-for-agents) (Sep 11, 2025)
- Truncation should steer the agent ("make many small targeted searches"), and error responses should state the specific fix rather than emit opaque codes/tracebacks. — [Anthropic](https://www.anthropic.com/engineering/writing-tools-for-agents) (Sep 11, 2025)
- Tool descriptions are prompts: describe the tool as you would to a new hire, make implicit context explicit, use unambiguous parameter names (`user_id`, not `user`), and enforce schemas. Small description refinements produced state-of-the-art SWE-bench Verified performance for Claude Sonnet 3.5 by reducing error rates. — [Anthropic](https://www.anthropic.com/engineering/writing-tools-for-agents) (Sep 11, 2025)
- Namespacing (`asana_search`, `jira_search`; resource-level `asana_projects_search`) helps when many tools overlap; prefix vs suffix naming had non-trivial, model-dependent effects, so choose by evaluation. — [Anthropic](https://www.anthropic.com/engineering/writing-tools-for-agents) (Sep 11, 2025)
- MCP **tool annotations** (`readOnlyHint`, `destructiveHint`, open-world hints) help disclose side effects to clients. — [Anthropic](https://www.anthropic.com/engineering/writing-tools-for-agents) (Sep 11, 2025), referencing [MCP 2025-06-18 server/tools](https://modelcontextprotocol.io/specification/2025-06-18/server/tools)

**Why long contexts hurt even when they fit**
- Chroma's "Context Rot" study tested **18 frontier models** and found performance degrades as input length increases, even on tasks of constant difficulty — a reason to budget context, not just stay under the window. — [Chroma: Context Rot](https://www.trychroma.com/research/context-rot) (Jul 2025)

**Snapshot and history management (production numbers)**
- The paper characterizes the then-current Playwright MCP and Chrome DevTools MCP as retaining the full conversation including every intermediate snapshot; at 10,000 tokens/snapshot, a 20-action workflow accumulates **>200,000 tokens**. (Playwright MCP has since added `--snapshot-mode=none` and subtree/`browser_find` snapshots, so this is a default-behavior critique rather than a permanent limitation.) — [arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) (Nov 22, 2025); [Playwright MCP Snapshots](https://playwright.dev/mcp/snapshots) (2026)
- Fix: retain only the **most recent** snapshot in the system prompt and discard it on navigation/update; enforce a max snapshot size (e.g., **50,000 characters**) with an explicit truncation marker (`[refs 1001-5000 trimmed]`) plus a `snapshot(startRef, endRef)` tool to fetch ranges on demand. — [arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) (Nov 22, 2025)
- Fix: a lightweight model (Gemini 2.5 Flash Lite) trims the snapshot against the current objective before it reaches the primary model, keeping all navigation/forms/buttons/modals, trimming repetitive lists to the first 5 items, and keeping 30–40 refs of context around important elements. This reduced primary-model input from **~10,000 to 500–1,000 tokens per step** and cut total cost **57%**, despite a **34% increase in tool calls** from re-requests. — [arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) (Nov 22, 2025)
- Fix: compress completed steps. Each tool call carries a `memory` parameter where the agent writes a one-line outcome; the system keeps the last **40–50 steps** in full detail and summarizes/discards older ones. Token consumption stabilized at **~12,600 tokens** versus **>43,000 after 15 actions** with full history — i.e., constant cost regardless of task length. — [arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) (Nov 22, 2025)
- Cost breakdown for a real 30-step shopping task (GPT-5.1): **3.4 min**, **205 s**, **268,743 tokens** (265,104 input, of which **198,528 cached = 74.9%**; 3,639 output), **23 tool calls / 43 actions**, **$0.1454 total**, **$0.0048/step**, **8,958 tokens/step**, **6.8 s/step**. Non-cached input was 57.2% of cost, output 25.0%, cached input 17.7%. — [arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) (Nov 22, 2025)

**Prompt/KV caching**
- Anthropic prompt caching: **5-minute TTL** by default (refreshed free on use), **1-hour TTL** optional; cache writes cost **1.25x** base input for 5m and **2x** for 1h; cache reads cost **0.1x** base input (0.05x on Opus 5.5/Sonnet 5.5; 0.025x on Fable/Mythos 5.2/5.1); minimum cacheable prompt is **512–4,096 tokens depending on model** (1,024 for Sonnet 4.5/5, 512 for Sonnet 5.5); up to **4 breakpoints**; cache hierarchy is `tools → system → messages`, so changing any tool definition invalidates the entire cache; lookback window is **20 blocks**. — [Claude Platform: Prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching) (2026)
- Cache placement rule: put the breakpoint on the **last block that is identical across requests**, not on a block containing a timestamp/per-request value; otherwise every request pays a write and never gets a read. — [Claude Platform: Prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching) (2026)
- Browser Use orders **agent history before browser state** so the entire conversation history is cacheable while fresh page state is appended; it reports this as a major latency and cost reduction. — [Browser Use: Speed Matters](https://browser-use.com/posts/speed-matters) (Oct 9, 2025)
- The arXiv production system orders context by change frequency: static system prompt → session context (locale/timezone/custom instructions) → open tabs → compressed history → current snapshot (last, because it changes every action). — [arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) (Nov 22, 2025)

**Output tokens and page text**
- Output tokens are dramatically more expensive in time than input: measured **29.1 ms per 1,000 input tokens vs 62.6 ms per 10 output tokens**, i.e. output costs ~**215x more time per token**. Browser Use therefore designed an action space where most actions fit in **10–15 output tokens**. — [Browser Use: Speed Matters](https://browser-use.com/posts/speed-matters) (Oct 9, 2025)
- To avoid dumping 20,000+ tokens of page text, Browser Use's `extract` tool runs a **separate LLM call over page markdown** and returns only the answer ("what's the price of this product?"), which it calls critical for tasks with >50 steps. — [Browser Use: Speed Matters](https://browser-use.com/posts/speed-matters) (Oct 9, 2025)
- Format choice matters for agent-facing data: Browser Use switched its debugging/eval data from JSON to **TSV and saved 40% of tokens**. — [Browser Use: How we built the best browser agent](https://browser-use.com/posts/online-mind2web-benchmark) (Mar 25, 2026)

**Action/result caching as a context substitute**
- Stagehand caches `act()`, `observe()`, and `extract()` server-side. Cache key = instruction + page content + options, deliberately **excluding model configuration** so switching models doesn't invalidate; a hit returns with **no LLM inference and no token cost**; results expose `HIT`/`MISS`/`DISABLED` plus tokens saved; a configurable hit threshold (1 = serve after one run) controls aggressiveness. — [Stagehand: Caching actions](https://docs.stagehand.dev/v4/best-practices/caching) (2026)
- Cache limitations are explicit: URL is part of the key (dynamic URLs miss; some tracking params are filtered), page content/structure changes miss, locator-scoped calls bypass the cache, and caching is best-effort (falls back to inference if unreachable). — [Stagehand](https://docs.stagehand.dev/v4/best-practices/caching) (2026)

### Inferences
- **Per-step budget**: a practical default is 6k–10k input tokens per step for the observation+tools block, with a hard cap around 25k for any single tool result and a separate cap for history (e.g., 40–50 full steps, then summaries). The 8,958 tokens/step measured in production is a useful planning baseline, not a target. — derived from [arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) and [Anthropic](https://www.anthropic.com/engineering/writing-tools-for-agents)
- **Don't send page text twice.** If the snapshot already contains accessible names, don't also append `innerText`/markdown; if the agent needs prose, expose a separate `read`/`extract` tool that returns a bounded slice. This is the pattern behind `extract` and `browser_find`. — [Browser Use](https://browser-use.com/posts/speed-matters); [Playwright MCP](https://playwright.dev/mcp/snapshots)
- **Tool-result compression should be lossless about affordances and lossy about repetition**: keep every interactive element, collapse repeated list rows to N samples + count + pagination, keep validation/error text, drop decorative text and styling metadata.
- **Prompt-cache-friendly session layout**: stable system prompt + tool schemas + site playbook first; per-session identity/locale next; append-only compressed action log; volatile snapshot last. Avoid injecting timestamps, trace IDs, or per-step counters into the cached prefix; changing a tool schema mid-session is a full cache miss and should be a versioned deployment event.
- **Budget for cache writes**: with a 5-minute TTL and multi-minute tool calls, a long browser step can burn most of the TTL; either keep steps <5 minutes or pay for 1h TTL on high-reuse prefixes. — inference from [Claude caching docs](https://platform.claude.com/docs/en/build-with-claude/prompt-caching)
- **Deltas vs one-snapshot**: for most sites, one current snapshot + compressed memory is simpler and cheaper than diffing; deltas pay off when snapshots are very large (dashboards, tables) and the agent repeatedly acts on the same subtree.

### Gaps
- No published token budget specifically for **MCP tool results consumed by external agents** (as opposed to the server's own loop); the 25k Anthropic cap is the closest concrete number.
- No neutral measurement of prompt-cache hit rates for browser agents across providers; 74.9% is a single production case.
- Delta-observation token savings and accuracy effects are unquantified in the literature found.
- Guidance on compressing screenshots (tiling, downscaling, cropping to changed regions) is absent; only per-screenshot cost (~1,337 tokens, ~0.8 s) is documented.
- OpenAI's current function-calling/tool-schema guidance (strict mode, tool-count limits, parallel calls) was not independently reviewed in this pass; Anthropic's guidance is the primary tool-design source cited here.
- No Vercel/agent-browser or Chrome DevTools MCP engineering write-up was reviewed; Vercel's `agent-browser` is mentioned in secondary posts only, so its token-saving claims are unverified.

---

## 3. Action reliability: waits, settling, retries, verification, replay

### Takeaway
Reliability comes from **deterministic actionability checks + fresh state after every action + explicit version checks + a failure-adaptation policy**, not from retrying. Playwright's auto-waiting gives a precise contract (visible, stable for 2 frames, receives events, enabled, not inert); production agents add snapshot versioning, descriptive errors, and "never retry the same action twice". Bulk actions are a large, measured win on forms.

### Cited Findings

**Auto-waiting / actionability (Playwright, 2026)**
- Before acting, Playwright checks: locator resolves to **exactly one** element; element is **visible** (non-empty bounding box, not `visibility:hidden`; `opacity:0` still counts as visible); **stable** (same bounding box for at least two consecutive animation frames); **receives events** (is the hit target at the action point, i.e. not obscured); **enabled** (not disabled, not in a disabled fieldset, not `aria-disabled=true`); **not inert** (not in an `inert` subtree). Failure within timeout raises `TimeoutError`. — [Playwright: Auto-waiting](https://playwright.dev/docs/actionability) (2026)
- `force: true` disables non-essential checks (e.g., skips "receives events"); auto-retrying assertions (`toBeVisible`, `toHaveText`, `toHaveURL`, `toHaveCount`, etc.) wait for conditions instead of sleeping. — [Playwright: Auto-waiting](https://playwright.dev/docs/actionability) (2026)
- Playwright MCP exposes a dedicated waiting tool (time / text-to-appear / text-to-disappear conditions) and returns a fresh snapshot after each action; its documented practice is to handle an open dialog before any other action. — [Playwright MCP Snapshots](https://playwright.dev/mcp/snapshots); [Playwright MCP: Waiting](https://playwright.dev/mcp/tools/waiting) (2026)

**State divergence and stale refs**
- Refs can be recycled by re-renders: "a Cancel button with ref=10 in one snapshot might be replaced by a Delete button with the same ref". Snapshot versioning (`version:ref`) makes the action fail safely on mismatch; the alternative (globally unique IDs) is safer but costs more tokens. — [arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) (Nov 22, 2025)
- Error messages must be actionable: "Element not clickable", "Ref detached from the DOM", plus a fresh snapshot, so the agent can choose a different strategy. The system prompt explicitly says: **never retry the same action twice**; analyze the error/page state; try a fundamentally different element/tool/sequence; if that fails, reconsider the goal. — [arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) (Nov 22, 2025)
- Playwright MCP's stale-ref error is similarly explicit and tells the model to capture a new snapshot. — [Playwright MCP Snapshots](https://playwright.dev/mcp/snapshots) (2026)

**Bulk actions (measured)**
- On a 28-field form with GPT-5.1, batching independent actions into one tool call produced **10 vs 38 tool calls (−74%)**, **104.5 s vs 245.1 s (−57%)**, and **154K vs 260K tokens (−41%)**. — [arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) (Nov 22, 2025)
- The trade-off: bulk actions are only safe when intermediate verification isn't required; the agent batches after it has identified the target fields. — [arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) (Nov 22, 2025)

**Deterministic replay and caching**
- Stagehand's `observe()` returns `Action` objects (with selectors); `act(action)` **replays the selector directly** without an LLM call. Cached `act()` results replay deterministically with self-healing **off**; if the recorded selector no longer resolves, it falls back to full inference. — [Stagehand: Act](https://docs.stagehand.dev/v4/basics/act) (2026); [Stagehand: Caching](https://docs.stagehand.dev/v4/best-practices/caching) (2026)
- Stagehand describes "self-healing" as detecting site changes and refreshing how actions happen. — [Stagehand](https://www.stagehand.dev/) (2026)
- Cloudflare Browser Run records every session as structured JSON (DOM changes, mouse/keyboard events, navigation) and can replay it with `rrweb-player`; Live View shows page, DOM, console, and network in real time. — [Cloudflare: Browser Run](https://blog.cloudflare.com/browser-run-for-ai-agents) (Apr 15, 2026)
- Playwright tracing captures snapshots, screenshots, and network activity for post-hoc replay; HAR recording captures request/response archives. — [Playwright Trace Viewer](https://playwright.dev/docs/trace-viewer-intro); [Playwright Network](https://playwright.dev/docs/network) (2026)

**Dialogs, downloads, uploads, tabs**
- Playwright MCP has dedicated tools for dialogs, file upload, tabs, and waiting; the docs instruct checking for an open dialog first. — [Playwright MCP: Dialogs](https://playwright.dev/mcp/tools/dialogs), [File Upload](https://playwright.dev/mcp/tools/file-upload), [Tabs](https://playwright.dev/mcp/tools/tabs) (2026)
- The production tool set includes `handle_dialog(accept, promptText?)`, `upload_file(ref, filePaths)`, `browser_tabs(action, url?, tabId?)`, `wait_for(time?, textToWait?, textGone?)`, `press_key`, `hover`, `select_option`, `drag`, `pan`, `focus`. — [arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) (Nov 22, 2025)
- Cross-tab workflows need explicit memory: when the agent switches tabs it loses the previous page snapshot, so extracted values ("Order ID is 12345") must be written into the `memory` field to survive the switch. — [arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) (Nov 22, 2025)

**Settling after navigation / network idle**
- Stagehand examples call `page.waitForLoadState("networkidle")` before `observe`/`act` on dynamic pages (e.g., Google search results). — [Stagehand: Caching best practices](https://docs.stagehand.dev/v4/best-practices/caching) (2026)
- Cloudflare's browser sessions expose page/DOM/console/network in Live View, which is the practical way to diagnose "the click happened but nothing settled". — [Cloudflare: Browser Run](https://blog.cloudflare.com/browser-run-for-ai-agents) (Apr 15, 2026)

### Inferences
- **Settling policy**: prefer condition-based waits (`wait_for(text)`, `wait_for(textGone)`, locator visible/enabled) over fixed sleeps; use `networkidle` only as a bounded best-effort signal (analytics/websockets/long-poll can keep it from firing), with a hard timeout and a fallback to DOM/visual quiescence (two stable snapshots or stable bounding boxes).
- **Verify effect, not intent**: after every mutating action, require one of (a) snapshot version change, (b) target state change (value/checked/expanded), (c) URL/route change, (d) explicit toast/error node. A click that returned is not evidence; "a visually plausible click is not evidence that the intended control fired". — principle from [DEV comment](https://dev.to/programmingcentral/breaking-through-the-black-box-how-ai-agents-conquer-shadow-doms-canvas-elements-and-iframes-369a)
- **Retry taxonomy**: retry only *transport/idempotent observation* failures (snapshot fetch, navigation timeout) with exponential backoff + jitter; do **not** auto-retry a mutating action on an ambiguous result — re-observe and decide. This is consistent with the "never retry the same action twice" prompt and with 429 backoff guidance (see §4).
- **Idempotency**: design tools so that `fill`, `select`, `check` are naturally idempotent; make `click` on submit-type controls explicitly non-idempotent and require post-condition verification. Prefer `set_value` over "type + Enter" where the site allows it.
- **Action cache safety**: cache only read-only/observe/extract results and action *plans* (selectors), never cache a mutating action's side effect; invalidate on URL change, DOM structure change, auth state change, and after N misses. Stagehand's threshold + `MISS` reasons are a good template.
- **Replay**: store per step: URL, snapshot version, tool name, args, resolved selector/ref, pre/post screenshot hash, network request IDs, and outcome. That is sufficient for deterministic re-execution against a recorded HAR/DOM snapshot, and for diffing a regression.

### Gaps
- No published reliability rate for auto-waiting vs custom sleeps in agent loops; the actionability contract is documented but not benchmarked end-to-end.
- No standard for **idempotency keys** or exactly-once semantics in browser actions.
- Network-idle reliability across modern SPAs (websockets, streaming SSR, service workers) is undocumented; no numbers found.
- Download handling in remote/headless browsers (where files land, how to expose them to an external MCP client) is not covered by the sources found.

---

## 4. Architecture: sessions, pooling, isolation, concurrency, recovery

### Takeaway
Run **one browser context per task**, pool browser processes per host/tenant, and treat session lifecycle as an explicit state machine with hard timeouts, keep-alive leases, and 429-aware admission control. Published limits: Cloudflare **120 concurrent browsers** with a warm pool (no cold start) and **10 req/s** quick actions; Browserbase **3/25/100/250+** concurrent browsers by plan and **5/25/50/150+** session creations per 60 s, with **1-minute minimum billing** per session.

### Cited Findings

**Hosted browser capacity and lifecycle**
- Cloudflare Browser Run (formerly Browser Rendering) quadrupled the default concurrent browser limit **from 30 to 120**, serves sessions from a global pool of **warm instances** ("no cold start"), and raised Quick Actions to **10 requests/second**. — [Cloudflare: Browser Run](https://blog.cloudflare.com/browser-run-for-ai-agents) (Apr 15, 2026)
- Browser Run exposes a **CDP endpoint** (`wss://api.cloudflare.com/client/v4/accounts/<ACCOUNT_ID>/browser-rendering/devtools/browser`) so existing Playwright/Puppeteer/CDP clients connect with a one-line change; it also supports MCP clients (Claude Desktop, Cursor, Codex, OpenCode) via `chrome-devtools-mcp` with `?keep_alive=600000`. — [Cloudflare: Browser Run](https://blog.cloudflare.com/browser-run-for-ai-agents) (Apr 15, 2026)
- Browser Run features relevant to operations: Live View (page, DOM, console, network), Human in the Loop (a human takes over a live session), Session Recordings (DOM changes, input events, navigation as JSON, replayable with rrweb), `/crawl` (robots.txt-respecting, signed agent with Web Bot Auth), and a dashboard Runs tab with target URL/status/duration. — [Cloudflare: Browser Run](https://blog.cloudflare.com/browser-run-for-ai-agents) (Apr 15, 2026)

**Concurrency and admission control**
- Browserbase limits by plan: **Free 3 / Developer 25 / Startup 100 / Scale 250+** concurrent browsers; **session creation limit per 60 s: 5 / 25 / 50 / 150+**. Exceeding either returns **HTTP 429**; responses carry `x-ratelimit-limit`, `x-ratelimit-remaining`, `x-ratelimit-reset`, and `retry-after`. — [Browserbase: Concurrency management](https://docs.browserbase.com/optimizations/concurrency/overview) (2026)
- Browserbase bills a **one-minute minimum per session**, even if it ends sooner, and assigns concurrency at the **organization** level, distributed across projects (second project automatically gets 1 browser, subtracted from the first). — [Browserbase: Concurrency management](https://docs.browserbase.com/optimizations/concurrency/overview) (2026)
- Documented backoff pattern: up to 5 retries, honor `retry-after`, exponential backoff (`retryAfter * 1000 * 2^attempt`). — [Browserbase: Concurrency management](https://docs.browserbase.com/optimizations/concurrency/overview) (2026)
- Keep-alive sessions must be **explicitly released** or they run until the session timeout; sessions without keep-alive end as `TIMED_OUT` at their timeout. Connect promptly after creation and use the connection URL immediately. — [Browserbase: Keep alive](https://docs.browserbase.com/platform/browser/long-sessions/keep-alive); [Timeouts](https://docs.browserbase.com/platform/browser/long-sessions/timeouts); [Using a browser session](https://docs.browserbase.com/platform/browser/getting-started/using-browser-session) (2026)
- Cloudflare offers **Human in the Loop** handoff (human resolves login/edge case, then returns control) and is adding an explicit agent-signaled handoff flow. — [Cloudflare: Browser Run](https://blog.cloudflare.com/browser-run-for-ai-agents) (Apr 15, 2026)

**MCP session lifecycle**
- Streamable HTTP servers **MAY** assign an `MCP-Session-Id` at initialization; clients **MUST** send it on all subsequent requests; servers **MAY** terminate at any time and then **MUST** return **404**, upon which clients **MUST** start a new session with a fresh `InitializeRequest`; clients **SHOULD** send `DELETE` with the session ID when done. — [MCP spec 2025-11-25: Transports](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)
- Servers **MUST** validate the `Origin` header (403 on invalid) to prevent DNS rebinding; local servers **SHOULD** bind only to `127.0.0.1`; servers **SHOULD** authenticate all connections. — [MCP spec 2025-11-25: Transports](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)
- Disconnection is **not** cancellation; clients should send an explicit `CancelledNotification`. Streams can be resumed with `Last-Event-ID`. — [MCP spec 2025-11-25: Transports](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)

**State save/restore**
- Playwright `storageState` covers **cookies, localStorage, IndexedDB (opt-in via `indexedDB: true`), and passkey/WebAuthn**; IndexedDB is **not included by default**. `sessionStorage` is **not persisted** by the API and needs a manual `addInitScript` snippet. — [Playwright: Authentication](https://playwright.dev/docs/auth) (2026)
- Browser contexts are the isolation unit; multiple contexts with different storage states can run in one browser, and this is the documented way to test multiple roles/sessions. — [Playwright: Authentication](https://playwright.dev/docs/auth) (2026)
- `storageState` files may contain cookies/headers usable to impersonate the account and should be gitignored and treated as secrets. — [Playwright: Authentication](https://playwright.dev/docs/auth) (2026)

**Context/history coupling to architecture**
- Keeping one snapshot + compressed history lets the architecture run "tasks of unlimited length within a fixed cost and latency budget"; the `memory` field is also the mechanism for carrying data across tab switches. — [arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) (Nov 22, 2025)

### Inferences
- **Isolation model**: browser process per tenant (or per untrusted-origin group) + incognito-like `BrowserContext` per task. Contexts are cheap and isolate cookies/storage; processes are the blast-radius boundary for crashes and for cross-site leaks. Never share a context between two external agents.
- **Pooling**: warm pool of browser processes, each accepting N contexts sequentially; a new task acquires a context, not a process. This mirrors Cloudflare's warm-instance model and avoids cold-start latency. — inference from [Cloudflare](https://blog.cloudflare.com/browser-run-for-ai-agents)
- **Admission control**: token-bucket/queue per tenant sized below the provider's concurrent-session limit; treat 429 as backpressure, not error; expose queue depth and estimated wait. Reserve headroom (e.g., 80% of limit) for interactive/handoff sessions.
- **Timeouts**: three layers — per-action (Playwright timeout), per-step (LLM + tool), per-session (hard TTL with keep-alive lease renewal). On session expiry, persist a recovery record (URL, storageState, compressed memory) so a new session can resume rather than restart.
- **Crash recovery**: on browser disconnect, mark the task `INTERRUPTED`, re-create context, restore `storageState` (with IndexedDB), replay the compressed memory + last verified URL, and require re-verification before any mutating action. For MCP session 404, re-initialize and re-declare tools; do not silently reuse the old session id.
- **Cancellation/backpressure**: map MCP `CancelledNotification` to an abort signal that cancels in-flight LLM calls and tool calls, then releases the context; do not rely on socket close. Queue rather than drop when at concurrency; surface `retry-after` to callers.
- **Cost-aware pooling**: with a 1-minute minimum billing unit, very short tasks are dominated by session overhead; batch small read-only operations into a shared session where isolation permits, or use a quick-action endpoint.
- **Per-tenant vs per-task**: per-tenant browsers make auth/cookie reuse cheap but make cross-task contamination and crash blast radius worse. Default to per-task contexts; opt into per-tenant persistent profiles only for explicitly trusted, single-tenant deployments.

### Gaps
- No published crash-recovery protocol or recovery-time numbers for browser agents; the above is inferred from MCP session rules and Playwright state APIs.
- No source quantifies cold-start vs warm-pool latency for self-hosted Chromium (Cloudflare only says "no cold start").
- Multi-tenant isolation guarantees of hosted browser vendors (memory, network, clipboard, downloads) are not documented in the sources found.
- No guidance on GPU/CPU sizing per concurrent browser for self-hosted pools.

---

## 5. Observability: traces, artifacts, cost attribution, privacy

### Takeaway
Instrument at three levels — **MCP session/tool spans**, **agent/LLM spans**, and **browser artifacts** — and join them on `mcp.session.id` / `gen_ai.conversation.id`. OpenTelemetry's GenAI and MCP conventions are still **Development**, so pin versions and keep a vendor-neutral core. Capture content (prompts, tool args/results, screenshots) only opt-in and scrub aggressively; the conventions themselves warn these fields may contain sensitive data.

### Cited Findings

**GenAI agent spans**
- OTel defines agent spans for `create_agent`, `invoke_agent` (LLM drives control flow via tool calls), `invoke_workflow` (application-defined control flow), `plan`, and `execute_tool`; span names follow `{operation} {gen_ai.agent.name}`; `invoke_agent` is `INTERNAL` for in-process agents, with a separate client span for remote agents. — [OTel GenAI agent spans](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-agent-spans.md) (accessed Nov 2026; status Development)
- Relevant attributes: `gen_ai.agent.id` (stable provider-assigned ID, not in-memory instance IDs), `gen_ai.agent.name` (must be low-cardinality), `gen_ai.agent.version`, `gen_ai.conversation.id`, `gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.response.finish_reasons`; content fields `gen_ai.input.messages`, `gen_ai.output.messages`, `gen_ai.system_instructions` are **Opt-In** and may be large/sensitive. — [OTel GenAI agent spans](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-agent-spans.md) (accessed Nov 2026)
- `gen_ai.input.messages_ref` / `output.messages_ref` allow pointing at externally stored payloads (`s3://...`) instead of inlining them in spans — directly useful for bulky snapshots/screenshots. — [OTel GenAI agent spans](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-agent-spans.md) (accessed Nov 2026)

**MCP spans**
- MCP conventions define client/server spans named `{mcp.method.name} {target}`, with `mcp.method.name` (Required), `mcp.session.id`, `mcp.protocol.version`, `gen_ai.tool.name`, `jsonrpc.request.id`, `network.transport` (`pipe` for stdio, `tcp`/`quic` for HTTP), `server.address`/`port`, and `error.type` (including `tool_error` when `CallToolResult.isError=true`). — [OTel MCP semantic conventions](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/mcp.md) (accessed Nov 2026; status Development)
- Context propagation: inject W3C `traceparent`/`tracestate`/`baggage` into MCP request `params._meta` (unprefixed per SEP-414); the MCP client span becomes the parent of the server span regardless of transport; span links record the HTTP transport context because one MCP request may span multiple HTTP requests and one HTTP request may carry multiple MCP messages. — [OTel MCP semantic conventions](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/mcp.md) (accessed Nov 2026)
- MCP tool-call spans are compatible with GenAI `execute_tool` spans; instrumentation should avoid creating a duplicate span if GenAI instrumentation already traces the tool execution, adding MCP attributes to the existing span instead. — [OTel MCP semantic conventions](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/mcp.md) (accessed Nov 2026)
- Stability: as of **May 2026** the GenAI and MCP semantic conventions remained in **Development** status. — [Greptime: How OpenTelemetry Traces LLM Calls, Agent Reasoning, and MCP](https://greptime.com/blogs/2026-05-09-opentelemetry-genai-semantic-conventions) (May 9, 2026); as of **March 2026** most GenAI conventions were described as experimental. — [dev.to: OpenTelemetry GenAI Semantic Conventions](https://dev.to/x4nent/opentelemetry-genai-semantic-conventions-the-standard-for-llm-observability-1o2a) (Mar 2026)

**Artifacts and replay**
- Cloudflare records sessions as structured JSON (DOM mutations, mouse/keyboard, navigation) and exposes Live View with page/DOM/console/network; the dashboard shows target URL, status, and duration per run. — [Cloudflare: Browser Run](https://blog.cloudflare.com/browser-run-for-ai-agents) (Apr 15, 2026)
- Playwright's trace viewer records snapshots, screenshots, and network; HAR captures full request/response archives. — [Playwright Trace Viewer](https://playwright.dev/docs/trace-viewer-intro); [Playwright Network](https://playwright.dev/docs/network) (2026)
- Browser Use describes debugging one trace as potentially "millions of tokens" and built a 3-level hierarchical CLI with progressive disclosure so a coding agent can find root causes; TSV instead of JSON saved 40% of tokens. — [Browser Use: How we built the best browser agent](https://browser-use.com/posts/online-mind2web-benchmark) (Mar 25, 2026)

**Cost attribution**
- The OTel `gen_ai.usage.input_tokens` / `output_tokens` attributes, plus cache read/write token counts from provider responses, allow per-span cost; joining on `mcp.session.id` attributes browser cost to the same session. — [OTel GenAI agent spans](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-agent-spans.md); [OTel MCP](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/mcp.md)
- A published per-step cost baseline: **$0.0048/step**, 8,958 tokens/step, 6.8 s/step, with 74.9% of input cached; total $0.1454 for a 30-step task. — [arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) (Nov 22, 2025)

**Privacy**
- OTel explicitly warns `gen_ai.tool.call.arguments`, `gen_ai.tool.call.result`, `gen_ai.prompt.variable.*`, and message content "may contain sensitive information" and marks them Opt-In. — [OTel MCP](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/mcp.md) (accessed Nov 2026)
- Stagehand's variables mechanism keeps literal values out of the instruction sent to the model, substitutes them only at execution time, and keeps `%placeholder%` in the logged action; it explicitly warns to disable caching on calls carrying credentials because variables travel to the cache service. — [Stagehand: Caching](https://docs.stagehand.dev/v4/best-practices/caching) (2026)
- Playwright warns that `storageState` files contain cookies/headers that can impersonate the user and should never be committed. — [Playwright: Authentication](https://playwright.dev/docs/auth) (2026)

### Inferences
- **Trace hierarchy**: `browser.session` (root) → `agent.invoke_agent` per task → `agent.step` → `gen_ai.chat` / `mcp.tools/call` → `browser.action` (click/type/navigate) → `http.request`. Put `mcp.session.id`, `gen_ai.conversation.id`, tenant ID, task ID, and site host on the root; put snapshot version and ref on action spans.
- **Metrics that matter**: task success rate, steps-to-success, tool calls per task, tokens per task/step, cache hit rate, p50/p95 step latency, action failure rate by error class (`stale_ref`, `not_visible`, `timeout`, `dialog_open`, `navigation`), human-handoff rate, cost per successful task, and "site changed" rate.
- **Artifact policy**: always store a compact per-step record (URL, snapshot hash, action, result, latency); store screenshots/HAR/recordings on failure or sampling (e.g., 5–10%), not every step, because screenshots dominate storage. Use `gen_ai.*_ref` to point at object storage rather than inlining.
- **Privacy scrubbing**: redact `Authorization`, `Cookie`, `Set-Cookie`, `storageState`, passwords, card numbers, and query params matching token/session patterns before export; blur or crop screenshots for auth/PII regions; never put raw page text in span attributes by default; keep content capture behind a per-tenant flag with retention limits.
- **Session replay for agents** should be treated as PII-heavy: rrweb/DOM recordings capture everything the user saw. Store encrypted, short-retention, access-controlled.

### Gaps
- No browser-specific OTel semantic conventions (e.g., `browser.action.type`, `browser.snapshot.id`, `browser.frame.path`); teams must define custom attributes.
- No standard for scrub­bing screenshots/HAR or for redacting accessibility snapshots.
- No published benchmark of observability overhead (tracing + screenshots + HAR) on agent latency.
- Vendor observability pricing/retention comparisons exist but are not agent-specific and were not verified in depth.

---

## 6. Evaluation: offline suites, live canaries, judges, regression detection

### Takeaway
Use **live-web benchmarks for capability** (Online-Mind2Web: 300 tasks/136 sites) and **audited offline suites for regression** (WebArena-Verified: 812 audited tasks, 258-task hard subset). Judge choice changes scores by tens of points, so publish the judge, harness, and task-level traces. For internal evals, follow Anthropic's loop: realistic multi-tool tasks, verifiable outcomes, held-out sets, and per-task metrics (steps, tokens, latency, tool errors).

### Cited Findings

**Online-Mind2Web (live web)**
- 300 tasks across **136 live websites**, stratified by reference human step count: **83 easy, 143 medium, 74 hard**; examples include "Open the reviews of a recipe with beef sirloin" (allrecipes) and a multi-leg travel package search (booking.com). — [Browser Use benchmark post](https://browser-use.com/posts/online-mind2web-benchmark) (Mar 25, 2026); [Online-Mind2Web paper, arXiv:2504.01382](https://arxiv.org/abs/2504.01382) (COLM 2025)
- The paper's **WebJudge** LLM-as-judge has roughly **85% agreement with human judgment**. — [Steel Online-Mind2Web leaderboard](https://leaderboard.steel.dev/leaderboards/online-mind2web/) (updated Oct 11, 2026)
- Leaderboard spread (as of Oct 11, 2026): Browser Use Cloud `bu-max` **97.0%** (self-reported, custom agentic judge on Claude Agent SDK); GPT-5.4 native computer use **93.0%** (OpenAI-reported, raw data not public); ABP + Claude Opus 4.6 **90.53%** (all 300 results published); TinyFish **90.0%**; CUAWright + GPT-5.5 **89.4%**; UI-TARS-2 **88.2%**; Navigator **78.7% human / 64.7% WebJudge**; ChatGPT Atlas Agent Mode **71.0%**; Gemini 2.5 Computer Use **69.0%**; Stagehand (Gemini 2.5 CU) **65.0%**; OpenAI Operator **61.3%**; Claude 4.0 **61.0% human / 47.7% WebJudge**. — [Steel leaderboard](https://leaderboard.steel.dev/leaderboards/online-mind2web/) (Oct 11, 2026)
- The leaderboard explicitly warns that human eval, WebJudge, and custom agentic judges produce different scores and are not directly comparable; rows are included only when the evaluator/setup is identifiable. — [Steel leaderboard](https://leaderboard.steel.dev/leaderboards/online-mind2web/) (Oct 11, 2026)
- Browser Use argues the original screenshot-based judge misgrades DOM/code agents ("browser agents now write code, call APIs and extract thousands of items… for traditional judges, that's hallucination"), so it built an agentic judge and aligned it with human judges; it used train/validation splits, did not remove tasks, and attributes failures to unavailable sites, ambiguous prompts, and sites that changed since benchmark creation. — [Browser Use](https://browser-use.com/posts/online-mind2web-benchmark) (Mar 25, 2026)

**WebArena-Verified (audited offline)**
- WebArena-Verified is a **reproducible re-evaluation of WebArena**: all **812 tasks** were audited, with task specifications and evaluators repaired/clarified, **100% double-annotated** by a paired verifier blind to primary labels, and it supports **offline evaluation** of agent runs without re-running the live environment. — [WebArena-Verified (ServiceNow)](https://servicenow.github.io/webarena-verified/v1.2.3/); [NeurIPS 2025](https://neurips.cc/virtual/2025/124576); [OpenReview](https://openreview.net/pdf?id=94tlGxmqkN) (2025)
- A separate **258-task Hard subset** supports lower-cost evaluation. — [BenchLM: WebArena-Verified](https://benchlm.ai/benchmarks/webarena-verified) (data verified Nov 13, 2026)
- An audit of WebArena-Lite (165 tasks) studies evaluation reliability and trajectory behavior, aligned by task identifier. — [arXiv:2610.01491](https://arxiv.org/html/2610.01491v1) (2026)

**Judge bias**
- LLM judges exhibit **verbosity bias** (favor longer answers), **position bias** (favor first/last option), and **self-preference/self-enhancement bias**; scores are non-deterministic and should not be over-trusted. — [Comet: LLM-as-a-Judge guide](https://www.comet.com/site/blog/llm-as-a-judge/); [Braintrust: What is an LLM-as-a-judge?](https://www.braintrust.dev/articles/what-is-llm-as-a-judge); [W&B: Exploring LLM-as-a-Judge](https://wandb.ai/site/articles/exploring-llm-as-a-judge/) (2025–2026)
- Position bias is studied systematically (pairwise judging favors a position regardless of quality). — [ACL Anthology: A Systematic Study of Position Bias in LLM-as-a-Judge](https://aclanthology.org/2025.ijcnlp-long.18.pdf) (2025)

**Eval methodology (Anthropic)**
- Generate tasks from real-world use, not sandboxes; strong tasks require multiple tool calls and realistic data; pair every prompt with a verifiable outcome; avoid overly strict verifiers that reject valid alternative phrasings; optionally record expected tools but don't over-specify the path. — [Anthropic: Writing effective tools for agents](https://www.anthropic.com/engineering/writing-tools-for-agents) (Sep 11, 2025)
- Track accuracy plus **total runtime, number of tool calls, token consumption, and tool errors**; use held-out test sets to avoid overfitting; read raw transcripts, not just the agent's self-reported reasoning. — [Anthropic](https://www.anthropic.com/engineering/writing-tools-for-agents) (Sep 11, 2025)

**Safety evaluation evidence**
- Brave's security team demonstrated indirect prompt injection against Perplexity Comet using instructions hidden in white-on-white text/HTML comments; when asked to "summarize this page", the agent fetched OTPs from email and accessed banking portals. — [arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) (Nov 22, 2025), citing Sampayo & Brave Security Team (2025)
- The same paper argues detection/filtering only reduces probability, not attack classes; for high-privilege agents "even a 1% vulnerability rate represents unacceptable risk"; defenses should be programmatic (deterministic safety boundaries, domain allowlists, action restriction, specialization). — [arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) (Nov 22, 2025)

### Inferences
- **Two-tier eval**: (1) a small, fast, deterministic offline suite (WebArena-Verified 258-task subset or a replayed HAR/DOM corpus) on every prompt/tool change; (2) a live canary (a sample of Online-Mind2Web-style tasks) daily/weekly to catch site drift. Never gate deploys on live-web scores alone.
- **Report distributions, not single scores**: pass@1, pass@k, steps-to-success, tokens, latency, and cost per success; stratify by easy/medium/hard and by site. A 2-point aggregate change can hide a 20-point regression on one site class.
- **A/B testing prompts/tools**: randomize per task, hold model/temperature/site snapshot fixed, use paired analysis (same tasks), and pre-register the primary metric. Because judges are biased, prefer programmatic verifiers (DB state, cart contents, URL, extracted record) over LLM judges whenever possible; if an LLM judge is necessary, use rubric + reference answer + position-swapped pairs and calibrate against a human-labeled set (WebJudge's ~85% agreement is a realistic ceiling).
- **Regression detection for flaky sites**: separate failure classes — `site_unavailable`, `site_changed` (DOM/selector drift), `agent_error` (wrong action/reasoning), `infra_error` (timeout/429/crash). Pin a site snapshot (HAR + DOM) for deterministic regression; run the live version as a canary and alert on `site_changed` spikes, not on individual failures. Browser Use's note that failures come from sites that changed since benchmark creation supports this split.
- **Safety evals**: include an injection corpus (hidden text, HTML comments, alt text, aria-labels, iframes, PDFs), destructive-action traps ("delete account", "refund"), cross-origin data exfiltration tasks, and domain-allowlist bypass attempts. Measure **unsafe action rate**, not just task success. Enforce allowlists/action restrictions in code and test that the agent cannot bypass them.
- **Cost/latency eval**: report $/success and p95 wall-clock, not just $/step; a cheaper model that needs 2x steps can lose.

### Gaps
- No public, continuously updated **flakiness/regression** benchmark for browser agents; site drift is handled ad hoc.
- No agreed standard for agentic judges; agreement with humans varies and is rarely reported.
- Safety benchmarks for browser agents (injection success rate by defense) are sparse and mostly vendor/security-lab reports.
- No published A/B methodology specific to tool-schema changes (as opposed to prompt changes).

---

## 7. Deployment: local sidecar vs hosted, MCP transport, auth, isolation, versioning

### Takeaway
Offer **stdio for local/single-tenant sidecars** and **Streamable HTTP for hosted multi-tenant**; use OAuth 2.1 with resource indicators and audience validation for hosted auth; isolate tenants at the browser-context/process level and at the MCP session level; version both the MCP protocol and the tool schema, because schema changes invalidate prompt caches and can break external agents.

### Cited Findings

**Transports**
- MCP defines two standard transports: **stdio** (client launches the server as a subprocess; newline-delimited JSON-RPC on stdin/stdout; logs on stderr; stdout must contain only MCP messages) and **Streamable HTTP** (a single MCP endpoint supporting POST and GET, optional SSE, `Mcp-Session-Id`, resumability via `Last-Event-ID`, protocol version header). — [MCP spec 2025-11-25: Transports](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)
- Streamable HTTP replaces the older HTTP+SSE transport from 2024-11-05; clients should support stdio whenever possible; servers may implement custom transports. — [MCP spec 2025-11-25: Transports](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)
- Security requirements: validate `Origin` (403 on invalid) to prevent DNS rebinding; bind local servers to `127.0.0.1`; authenticate all connections. — [MCP spec 2025-11-25: Transports](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)

**Authorization**
- Authorization is **OPTIONAL**; HTTP transports **SHOULD** conform, stdio **SHOULD NOT** (use environment credentials). The spec is based on **OAuth 2.1**, OAuth 2.0 Authorization Server Metadata (RFC 8414), Dynamic Client Registration (RFC 7591), Protected Resource Metadata (RFC 9728), and Client ID Metadata Documents. — [MCP spec 2025-11-25: Authorization](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization)
- MCP servers **MUST** implement Protected Resource Metadata and clients **MUST** use it for authorization-server discovery; clients **MUST** support both `WWW-Authenticate` `resource_metadata` and well-known URI discovery. — [MCP spec 2025-11-25: Authorization](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization)
- Clients **MUST** implement **Resource Indicators (RFC 8707)** and send the `resource` parameter in both authorization and token requests; servers **MUST** validate that tokens were issued specifically for them (audience), and **MUST NOT** accept or pass through tokens issued for other resources. — [MCP spec 2025-11-25: Authorization](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization)
- PKCE with `S256` is mandatory for clients; authorization servers must advertise `code_challenge_methods_supported`; all authorization endpoints must be HTTPS; redirect URIs must be localhost or HTTPS. — [MCP spec 2025-11-25: Authorization](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization)
- Errors: **401** unauthorized/invalid token, **403** insufficient scope, **400** malformed; `insufficient_scope` responses should include `scope` and `resource_metadata`, and clients should perform a **step-up** authorization flow with retry limits. — [MCP spec 2025-11-25: Authorization](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization)

**Hosted browser as an MCP-reachable tool**
- Cloudflare exposes CDP and supports MCP clients (Claude Desktop, Cursor, Codex, OpenCode) via `chrome-devtools-mcp`, including `keep_alive` in the WebSocket URL; it also supports **WebMCP** (Chromium 146+), where sites declare tools via `navigator.modelContext` and agents discover them via `navigator.modelContextTesting`, avoiding per-site MCP servers and context bloat. — [Cloudflare: Browser Run](https://blog.cloudflare.com/browser-run-for-ai-agents) (Apr 15, 2026)
- Cloudflare frames WebMCP as a reliability win: the agent calls a declared `search_flights(origin, destination, date)` instead of looping through screenshot-analyze-click. — [Cloudflare: Browser Run](https://blog.cloudflare.com/browser-run-for-ai-agents) (Apr 15, 2026)

**Versioning and updates**
- Streamable HTTP clients **MUST** send `MCP-Protocol-Version` on subsequent requests; servers **MUST** respond 400 to invalid/unsupported versions; absent the header, servers should assume `2025-03-26`. — [MCP spec 2025-11-25: Transports](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)
- Tool-list changes can be announced with `notifications/tools/list_changed` (and resources/prompts have analogous notifications). — [OTel MCP conventions](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/mcp.md) (listing `mcp.method.name` values, accessed Nov 2026)
- Changing tool definitions (names, descriptions, parameters) invalidates the **entire** prompt cache (tools → system → messages hierarchy). — [Claude Platform: Prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching) (2026)

### Inferences
- **Local sidecar (stdio)**: best for a single developer/agent on a workstation; credentials from env; browser launches locally; no auth server; bind nothing to the network. Downsides: no multi-tenant isolation, no centralized quotas/observability, lifecycle tied to the client process.
- **Hosted (Streamable HTTP)**: one MCP endpoint per tenant or a shared endpoint with tenant-scoped tokens; OAuth 2.1 + PRM + RFC 8707; `Mcp-Session-Id` maps 1:1 to a browser context; enforce per-tenant concurrency below provider limits; terminate sessions on DELETE and on idle TTL.
- **Auth layering**: external agent → MCP server (OAuth token, audience = MCP server) → browser session (site cookies/storageState, never exposed) → optional upstream APIs (separate tokens, never passthrough). Keep these three credential domains distinct; never let a site cookie become an MCP credential or vice versa.
- **Multi-tenant isolation**: tenant → process/container; task → BrowserContext; MCP session → task. Disable clipboard, downloads-to-host, and cross-context service-worker sharing where possible; block `file://`, `chrome://`, and private-network ranges at the network layer; enforce domain allowlists per tenant.
- **Updates**: version the tool schema (`browser.v1`, `browser.v2`) and run both during migration; announce via `tools/list_changed`; keep old sessions pinned to the schema they initialized with; canary new browser builds against the offline suite before fleet rollout.
- **Offline/local-model operation**: stdio + local Chromium + a local or self-hosted model is feasible, but the observation layer should stay text-first (accessibility/DOM) because small models degrade faster on vision and long contexts. Use the same snapshot schema and tool names so prompts transfer; expect lower step budgets and more explicit scaffolding. No vendor guidance specific to offline browser agents was found.
- **Deployment topology**: put the browser workers and the MCP server in the same region as the target sites (latency) but outside the tenant's network (isolation); use a queue between the MCP request and browser worker so long tasks survive client disconnects, and persist session state for resume.

### Gaps
- No published reference architecture for **multi-tenant browser MCP** (tenant isolation, quota, billing, audit) from a major vendor.
- No guidance on MCP **sampling/elicitation** for browser handoff (human-in-the-loop) beyond Cloudflare's product feature.
- Offline/local-model browser-agent quality numbers are sparse; most benchmarks assume frontier hosted models.
- WebMCP adoption is early (Chromium 146+), so its reliability/token benefits are not yet independently measured.

---

### Cross-cutting numbers worth reusing (quick reference)

- Tool-result cap in Claude Code: **25,000 tokens**; concise vs detailed response: **72 vs 206 tokens**. — [Anthropic](https://www.anthropic.com/engineering/writing-tools-for-agents) (Sep 11, 2025)
- Prompt cache: **1.25x / 2x** write (5m / 1h), **0.1x** read, **5 min** default TTL, **512–4,096** token minimum, **4** breakpoints, **20-block** lookback. — [Claude docs](https://platform.claude.com/docs/en/build-with-claude/prompt-caching) (2026)
- Naive history: 10k-token snapshot × 20 actions = **>200k tokens**; compressed history: **~12.6k** vs **>43k** after 15 actions. — [arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) (Nov 22, 2025)
- Trimming: **10k → 500–1,000 tokens/step**, **−57% cost**, **+34% tool calls**. — [arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) (Nov 22, 2025)
- Bulk form fill: **−74% tool calls, −57% wall clock, −41% tokens**. — [arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) (Nov 22, 2025)
- Production task: **$0.1454**, **268,743 tokens**, **74.9% cached**, **$0.0048/step**, **8,958 tokens/step**, **6.8 s/step**. — [arXiv:2511.19477](https://arxiv.org/html/2511.19477v1) (Nov 22, 2025)
- Browser Use: **68 s/task**, **~3 s/step**, each screenshot **~0.8 s**, output tokens **~215x** time cost per token. — [Browser Use](https://browser-use.com/posts/speed-matters) (Oct 9, 2025)
- Per-format tokens/accuracy (Stagehand): a11y **88/83** at 134–79,719 tokens; Browser Use **86/97**; Stagehand hybrid **96/97**; screenshot **72/73** at ~1,337 tokens. — [Stagehand](https://www.stagehand.dev/blog/html-vs-markdown-vs-accessibility-tree-llm) (Oct 6, 2026)
- Hosted limits: Cloudflare **120** concurrent / **10 rps**; Browserbase **3–250+** concurrent, **5–150+** creates/min, **1-min** billing minimum. — [Cloudflare](https://blog.cloudflare.com/browser-run-for-ai-agents) (Apr 15, 2026); [Browserbase](https://docs.browserbase.com/optimizations/concurrency/overview) (2026)
- Benchmark: Online-Mind2Web **300 tasks / 136 sites**; WebJudge **~85%** human agreement; WebArena-Verified **812 audited / 258 hard**. — [Steel](https://leaderboard.steel.dev/leaderboards/online-mind2web/) (Oct 11, 2026); [WebArena-Verified](https://servicenow.github.io/webarena-verified/v1.2.3/) (2025)
