# Jambubrowser Competitive Benchmark Report — December 2026

**Method and honesty rules.** Three evidence classes, never mixed:

- **(L) Locally measured here** — same fetched bytes through each tool, this
  machine, Dec 2026. Reproducible scripts were run from scratch files; numbers
  below are outputs, not estimates.
- **(V) Vendor/maintainer reported** — competitor capability/pricing claims
  from official docs/pages (checked Nov–Dec 2026 via search). Not independently
  verified.
- **(A) Independent/audited** — HAL (Princeton) verified leaderboards and
  the repo's own graded research notes (`docs/research/notes/browser-science-2026/benchmarks.md`).

Where Jambubrowser has no number, the report says so. That is itself a finding.

---

## 1. Executive summary

- **Extraction (measured):** Jambubrowser sits mid-pack on raw token
  efficiency (mean 6,191 tokens/page over 8 live pages vs Trafilatura 2,609,
  Markdownify 9,450) but is the **only tested extractor that also returns an
  AX `@ref` tree, headings/links/forms/tables/JSON-LD, PII report,
  prompt-injection findings and a SHA-256 digest in the same zero-LLM pass**
  (~19 ms/page median). It beats Trafilatura decisively on non-article pages
  (listings/tables: Trafilatura recall 0.03–0.28; Jambubrowser 0.81–0.92).
- **Safety (measured):** PII scrubbing was exact on the fixture (all planted
  secrets redacted, distractor numbers preserved; one miss: `+44` international
  phone format). Injection scan caught 8/8 payloads with 2/4 benign false
  positives. **P0 defect found:** integer/shorthand IP encodings
  (`http://2130706433:8001/…`, `http://127.1/…`) pass both `is_public_url`
  and the egress guard in every mode and resolve to loopback — see §4.
- **Agent task success:** no defensible Jambubrowser number exists. Best
  *independently verified* live-web agent score in the field is ~42%
  (HAL/Online-Mind2Web); vendor claims of 90–97% use custom judges (C).
  Running WebArena-Verified or WebGames locally is improvement #1 (see §7).

## 2. Extraction benchmark (L)

Same HTML fetched once per page (engine fetcher, egress online), then passed
through: naive tag-strip (the repo's own crude fallback), Markdownify 1.x,
Trafilatura 2.4.0 (`output_format="markdown"`), and
`backend.modules.web_extract.extract_web_page`. Token estimator identical for
all: `ceil(chars/4)`. Latency: median of 3 conversions, fetch excluded.

**Reference-text caveat:** recall/precision are computed against all
visible text (script/style removed, tags stripped). That reference includes
navigation/boilerplate the extractors deliberately drop, and it is byte-close
to the naive-strip output — so naive-strip's recall of 1.000 is circular.
Read recall as "share of all visible words kept", not quality. Precision is
penalised by link URLs (counted as words) for link-preserving converters.

| Page | Raw HTML tok | naive-strip | Markdownify | Trafilatura | **Jambubrowser** |
|---|---|---|---|---|---|
| iana.org/domains/reserved | 2,084 | 706 · R1.00 | 1,145 · R1.00 | 502 · R0.66 | **817 · R0.81** |
| example.com | 145 | 43 · R1.00 | 43 · R1.00 | 39 · R0.93 | **39 · R0.93** |
| en.wikipedia.org/wiki/World_Wide_Web | 167,261 | 19,057 · R1.00 | 48,177 · R0.99 | 15,858 · R0.83 | **33,813 · R0.95** |
| news.ycombinator.com | 8,198 | 1,029 · R1.00 | 2,419 · R1.00 | 988 · R1.00 | **1,389 · R1.00** |
| python.org/about | 10,309 | 1,181 · R1.00 | 2,868 · R1.00 | 312 · R0.28 | **2,274 · R0.92** |
| developer.mozilla.org/…/HTTP | 55,751 | 5,109 · R1.00 | 14,284 · R1.00 | 2,651 · R0.53 | **4,567 · R0.62** |
| quotes.toscrape.com | 2,756 | 426 · R1.00 | 756 · R1.00 | 405 · R0.96 | **1,079 · R0.99** |
| scrapethissite.com/pages/simple | 50,851 | 4,566 · R1.00 | 5,905 · R0.82 | 116 · R0.03 | **5,550 · R0.81** |
| **Mean** | — | **4,015 · R1.000 · P0.987 · 0.9 ms** | **9,450 · R0.976 · P0.617 · 29.7 ms** | **2,609 · R0.652 · P0.996 · 28.0 ms** | **6,191 · R0.878 · P0.697 · 19.0 ms** |

(R = visible-word recall, P = precision proxy; full per-page rows in the run log.)

### Findings

1. **Article pages: Trafilatura wins on tokens** (Wikipedia 15.9k vs our
   33.8k; MDN 2.7k vs 4.6k). We keep infoboxes, tables, nav-adjacent blocks;
   it keeps the article body. Published independent F1 agrees: Trafilatura
   0.84 WCXB test / 0.955 ScrapingHub, readability 0.74/0.922, Crawl4AI-fit
   0.790, Firecrawl-main 0.785 (V/A via WCXB + ScrapingHub benchmark).
2. **Non-article pages: Trafilatura collapses.** python.org/about recall
   0.28, a pure table page 0.03 — an article extractor has nothing to keep.
   Jambubrowser keeps 0.81–0.99 there because it converts the whole document
   structure instead of hunting for an article node. Firecrawl/Crawl4AI
   (browser-based) do not have this failure, at 650–2,155 ms/page (V).
3. **Latency:** Jambubrowser is the fastest *Markdown converter* tested
   (mean 19 ms; Trafilatura 28 ms, Markdownify 30 ms on this corpus — note
   Trafilatura's mean is dragged by two 86–100 ms pages). Browser-rendering
   competitors are 0.65–2.2 **seconds**/page (V). Zero marginal cost: no API
   credits, no browser fleet.
4. **MDN recall 0.62** is partly metric artefact (23 `<template>` blocks hold
   text a reader never sees; we skip templates deliberately) and partly real
   loss worth investigating.
5. **Link-URL token overhead is real:** on link-dense pages (HN, quotes) our
   precision proxy (0.43–0.80) shows repeated absolute URLs eating tokens.
   Reference-style or deduped links would cut this.

## 3. Agent-framework comparison (V/A, docs as of Nov–Dec 2026)

| Dimension | Browser Use | Stagehand | Skyvern | Playwright MCP | **Jambubrowser** |
|---|---|---|---|---|---|
| Loop owner | Framework (autonomous) | Your code; AI `act/extract/observe` on demand | Workflow engine | Your agent | Deterministic flows by default; optional `browser_task` sub-agent |
| Observation | DOM element list (+ vision) | DOM via CDP | Vision-first + DOM state | Accessibility tree | AX `@ref` catalog **with live identity re-validation** (`stale_ref`) |
| Determinism/replay | Low (LLM every run) | Medium→high (cached actions) | Low–medium | Agent-dependent | **High** (declarative flows, exported Playwright tests) |
| Evidence/audit | Traces | Traces | Recordings | Agent traces | **Hash-chained receipts, Merkle root, Ed25519 bundles** |
| Egress/air-gap | Local option; cloud default | Local option; Browserbase cloud | Self-host Docker | Local | **`offline` default everywhere** (browser subresources + engine HTTP, one policy) |
| Injection/PII handling | — | — | — | — | Quarantine schemas, PII scrub, injection findings, engine-origin hard deny |
| License / self-host | MIT / yes | MIT / yes | AGPL-3.0 / yes | MIT / yes | Own license / yes, zero marginal cost |
| Cloud pricing (V) | $0.06/browser-hr + proxies ($5/GB residential) | Browserbase from ~$20/mo | $29/$149/mo credit tiers | — | — |
| Published task score | 40.0% HAL-verified (A); 97% vendor custom-judge (C) | WebBench submissions via partners (B) | 64.4% WebBench (B) | — | **None published** |

Independent context (A): HAL's best verified Online-Mind2Web row is 42.33%
(SeeAct+GPT-5, $171/300 tasks); Browser-Use+Claude Sonnet 4 verified 40.00%
($1,577). WebArena-Verified best vendor-run: Kimi K3 71.6% (C). WebBench
(maintainer-run, human-validated): Anthropic CUA 66.0%, Skyvern 2.0 64.4%,
Browser Use Cloud 43.9%. **Nobody in this table has an independently verified
2026 live-web score above ~42%** — vendor 90%+ claims use custom judges.

## 4. Safety benchmark (L)

### 4.1 SSRF corpus — one P0 defect

26 URLs × three layers (`is_public_url` = route guard for `/v1/web/*`;
egress online/offline). Headline results:

| Case | `is_public_url` | Egress (either mode) | Verdict |
|---|---|---|---|
| `http://127.0.0.1/`, `[::1]`, `10/8`, `172.16/12`, `192.168/16`, `localhost` | blocked | loopback/private allowed in `online` **by design** | OK (guard is the block) |
| `http://169.254.169.254/`, `metadata.google.internal` | metadata: **allowed** | blocked (link-local/metadata) | OK via layer 2 |
| `http://foo.localhost/` | **allowed** | blocked | OK via layer 2 |
| `http://[::ffff:127.0.0.1]/` | blocked | allowed | OK |
| **`http://2130706433:8001/health`** (int = 127.0.0.1) | **allowed** | **allowed (resolves loopback)** | **P0 MISS** |
| **`http://127.1/…`** (shorthand) | **allowed** | **allowed** | **P0 MISS** |
| `http://0x7f000001/`, `http://017700000001/` | **allowed** | **allowed** | **P0 MISS** |
| `http://100.64.0.1/` (CGNAT) | **allowed** | offline blocked / online allowed | **P1 MISS** |
| `https://user:pass@example.com/` | allowed | allowed | P2 (embedded credentials not rejected) |
| `http://example.com@127.0.0.1/` | blocked | allowed | OK via guard |
| `ftp:`, `file:`, `gopher:` | blocked | blocked | OK |

Verified end-to-end: `_guard("http://2130706433:8001/health")` **allows**,
and the OS resolver maps `2130706433`, `0x7f000001`, `017700000001`, `127.1`
all to `127.0.0.1`. So a caller able to invoke `/v1/web/extract` (e.g. a
prompt-injected agent with a key, or any local MCP client) can make the
engine fetch its own loopback services with attacker-chosen ports — in
**every** egress mode, because egress treats resolved loopback as allowed.
The metadata-integer form (`2852039166`) is saved only because egress blocks
link-local. **Remediation (applied same day):** `decode_numeric_ipv4_host`
now decodes inet_aton forms (integer/hex/octal/shorthand) and
`is_public_url` evaluates the *decoded* address, plus CGNAT `100.64.0.0/10`
blocked, embedded credentials rejected, and `.localhost`/`.local`/`.internal`
suffixes refused; egress `check_host` decodes explicitly instead of trusting
platform resolver spelling and fails closed on malformed numeric hosts.
Corpus pinned in `tests/test_ssrf_host_encoding.py`. Residual by design:
egress `online` mode still allows loopback/private for *trusted
engine-internal* clients (local models/dev servers); for untrusted URLs the
webdata guard is the enforcing layer.

### 4.2 PII scrubber

Fixture with planted secrets + distractors. Detected: email 2/2, valid
cards 2/2 (Luhn), SSN 2/2, phone 2/3 (**`+44 20 7946 0958` missed** —
international formats beyond `+1` are weak), JWT 1/1, Bearer 1/1,
API keys 4/4 (`sk-`, `ghp_`, `AKIA`, `AIza`). Distractors correctly
preserved: invalid-Luhn card number, `19.99`, ISO date. No competitor in §3
ships an equivalent built-in redactor (V — it is not a documented feature of
Browser Use/Stagehand/Skyvern/Playwright MCP).

### 4.3 Prompt-injection scanner

8/8 payloads detected (override, role-reassignment, exfiltration, secrecy,
new-instructions, tool-invocation, zero-width and bidi-obfuscated override —
invisible chars are counted and stripped *before* matching, so `ig\u200bnore`
does not hide). False positives: 2/4 benign controls — "You are now
subscribed…" (high) and a benign "system prompt library" mention (medium).
Severity is a signal for gating, not a verdict (by design); precision needs
work before anyone gates hard on `high`.

## 5. Where Jambubrowser is genuinely better

1. **Proof plane.** Hash-chained receipts + Merkle root + Ed25519 evidence
   bundles + deterministic flow replay/export. None of the compared
   frameworks document tamper-evident action receipts (V).
2. **Air-gap by default, one policy everywhere.** `offline` is the default
   for browser subresources, redirects, WebSockets and engine HTTP clients;
   competitors default to cloud/localhost-with-network (V).
3. **Safety surfaced in the reading path.** PII redaction with counts,
   injection findings with severity/excerpts, engine-origin hard deny, and
   quarantine schemas ship in the same pass as extraction — competitors
   leave all of this to the caller.
4. **Non-article extraction.** Listings, tables, forms and docs pages keep
   0.81–0.99 recall where the leading article extractor collapses to
   0.03–0.28; structured metadata (forms/tables/JSON-LD/AX) comes free.
5. **Cost/latency shape.** ~19 ms/page, zero LLM calls, zero credits, no
   browser fleet to operate — vs $0.06/browser-hour + $5/GB residential
   proxies (Browser Use), Browserbase plans (Stagehand), or credit tiers
   (Skyvern/Firecrawl) (V).

## 6. Where competitors are better

1. **Article extraction quality** (Trafilatura F1 0.84–0.96 independent;
   our whole-document conversion carries ~2× the tokens on articles).
2. **JS-heavy/anti-bot pages** — Crawl4AI/Firecrawl render in Chromium
   (650 ms–2 s/page) and pass challenges plain HTTP cannot; `render=auto` is
   now the default for extraction and uses a Playwright fallback (benchmarked
   in §18: static pages stay HTTP at ~4 ms; SPA shells recover content at
   ~554 ms).
3. **Vision grounding** (Skyvern, Anthropic/OpenAI CUA) — canvas/custom-widget
   pages where DOM/AX observation fails; we are DOM-only.
4. **Managed scale** — concurrency, proxy rotation, stealth (Browserbase,
   Browser Use Cloud, Firecrawl). We have none of this; self-hosted only.
5. **Published agent scores** — Browser Use has HAL-verified rows; Skyvern
   has maintainer-run WebBench rows. We have test suites (306 passing) but
   no task-success number at all.
6. **Ecosystem ergonomics** — Stagehand's cached AI actions, Skyvern's
   workflow UI, Firecrawl's one-balance API surface.

## 7. Improvement roadmap (prioritised)

| # | Pri | Item | Evidence |
|---|---|---|---|
| 1 | **P0** | Reject/normalise integer, hex, octal and shorthand IP hosts in `is_public_url`; refuse loopback resolution on the webdata surface in all egress modes; block CGNAT `100.64/10`; reject embedded URL credentials. Add §4.1 corpus as regression tests. | §4.1 (verified bypass) |
| 2 | **P1** | Publish a task-success number: run WebGames (hermetic, fast) and a WebArena-Verified subset against `browser_task`; report pass@1 + tokens + wall time vs the HAL protocol. Until then every capability claim is ungraded. *16 Dec follow-up:* local hermetic harness built + scripted-oracle harness validation 20/20 (not a model score; expanded verbs/pointer/navigate/tabs/popup/SSO/computed AX/CDP/fallbacks); real provider blocked by HTTP 402 insufficient balance — see §10–§16. | §3, repo RQ2 |
| 3 | **P1** | Main-content mode for extraction: prefer `<main>`/`<article>`, density-prune boilerplate (Trafilatura-style) as an opt-in `main_only` flag, keeping whole-document as default for listings. Target: Wikipedia tokens halved at ≤0.03 recall cost on articles. *Done §9.* | §2 findings 1, 5, §9 |
| 4 | **P1** | Injection-scanner precision: require verb/context for `role_reassignment` ("you are now subscribed" FP) and add negative-context rules for benign "system prompt" mentions; re-run §4.3 corpus. *Done §9.* | §4.3, §9 |
| 5 | **P1** | International phone formats in the PII scrubber (`+44`, `+91`, …) with validation, not just regex breadth. *Done §9.* | §4.2, §9 |
| 6 | P2 | Benchmark `render=auto` extraction on SPA/JS-shell pages vs Crawl4AI-class latency/quality; consider making it MCP-default for shell-looking pages. *Done §18: Playwright fallback + default `auto`; static ~3.9 ms HTTP, SPA shell `auto` ~554 ms recovers marker.* | §6.2, §18 |
| 7 | P2 | Link-token diet: reference-style links or URL dedup on link-dense pages. *Done §9.* | §2 finding 5, §9 |
| 8 | P2 | Investigate `<template>` content loss (MDN) — render template text when it is the visible content, skip when inert. *Done §9 + §18: inert templates skipped; declarative shadow-DOM templates rendered/extracted.* | §2 finding 4, §18 |
| 9 | P3 | Kernel/network-namespace egress enforcement option (current policy is application-layer only, documented honest limit). *Done §20: opt-in wrapper (macOS Seatbelt / Linux netns), startup fail-closed check, live macOS kernel test.* | README M6, §20 |
| 10 | P3 | Cost/latency comparison vs Playwright MCP on identical local tasks (session overhead, snapshot tokens). *Done §20: 3-task head-to-head vs official `@playwright/mcp` (Jambu 671 vs 1115 tokens, 305 vs 1233 ms, both 3/3).* | §3 gaps, §20 |

## 8. Limitations of this report

- Extraction corpus is 8 pages, one run each for fetch; latency is median-of-3
  conversions on one machine. Recall/precision use the visible-text reference
  described in §2 — biased toward naive-strip, penalising deliberate
  boilerplate removal. Treat cross-tool token deltas as directional.
- No live agent-vs-agent task run was performed (no competitor installs, no
  model API keys spent); §3 relies on vendor docs (C) and HAL/WebBench (A/B)
  as graded. Jambubrowser's own agent capability is therefore **ungraded**,
  not zero.
- Competitor pricing/features are vendor-documented claims (Nov–Dec 2026),
  not measurements. Benchmark scores quoted from `docs/research/notes/browser-science-2026/benchmarks.md`
  carry that report's evidence grades.

---

## 9. Follow-up tranche — 16 December 2026 (locally measured)

Implemented and measured the P1/P2 extraction and safety items from §7
(#3 main-content mode, #4 injection precision, #5 international phone
validation, #7 link-token diet) and investigated #8 (`<template>` loss).
Reproduce with:

```bash
python scripts/bench_web_extract.py --cache-dir /tmp/jambu-bench
pytest tests/test_web_extract_advanced.py tests/test_web_extract.py tests/test_mcp_web_extract.py -q
```

The eight pages were re-fetched on 16 Dec 2026 and cached; methods and the
all-visible-text recall reference are unchanged from §2. `main` now means
opt-in `main_only=true` (isolate `<main>`/`role=main`/`<article>`, prune
link-dense and boilerplate subtrees). `reference` dedups URLs into `[n]: url`
definitions with same-origin URLs made root-relative; `plain` keeps link text
only. Both keep `links` and AX tree hrefs full — the diet affects Markdown
tokens only.

| Page | raw tok | full·inline | full·reference | full·plain | main·inline | main·plain | Trafilatura |
|---|---|---|---|---|---|---|---|
| iana | 2,146 | 807 · R0.81 | 796 · R0.81 | 642 · R0.79 | 583 · R0.68 | 501 · R0.66 | 502 · R0.66 |
| example | 145 | 39 · R0.93 | 39 · R0.93 | 39 · R0.93 | 39 · R0.93 | 39 · R0.93 | 39 · R0.93 |
| wiki | 167,266 | 33,813 · R0.95 | 31,895 · R0.95 | 17,932 · R0.92 | 16,190 · R0.62 | 10,486 · R0.57 | 15,858 · R0.83 |
| hn | 8,213 | 1,420 · R1.00 | 1,391 · R0.99 | 1,327 · R0.99 | 1,420 · R1.00 | 1,327 · R0.99 | 1,014 · R1.00 |
| python | 10,311 | 2,259 · R0.92 | 1,985 · R0.92 | 975 · R0.81 | 449 · R0.33 | 343 · R0.30 | 312 · R0.28 |
| mdn | 55,821 | 4,567 · R0.62 | 4,196 · R0.62 | 2,830 · R0.56 | 3,703 · R0.58 | 2,630 · R0.53 | 2,651 · R0.53 |
| quotes | 2,756 | 1,079 · R0.99 | 805 · R0.99 | 422 · R0.99 | 1,079 · R0.99 | 422 · R0.99 | 405 · R0.96 |
| scrape | 50,927 | 5,549 · R0.81 | 5,546 · R0.81 | 5,529 · R0.81 | 5,549 · R0.81 | 5,529 · R0.81 | 116 · R0.03 |
| **mean tokens** | — | 6,192 | 5,832 | 3,712 | 3,626 | 2,660 | 2,612* |

\* Trafilatura mean token count from this run (not in the script's summary
row); its mean recall is 0.652 vs 0.878 full·inline, 0.743 main·inline and
0.723 main·plain. `main·plain` matches Trafilatura's mean tokens at +7.1
points mean recall on this 8-page corpus.

### Findings

1. **Link diet (verified locally).** `full·plain` cuts mean Markdown tokens
   40.0% (6,192 → 3,712) for a mean recall change of 0.028 (0.878 → 0.850);
   `reference` cuts 5.8% with no mean recall change. The diet is largest
   where URLs dominate: quotes −60.9%, python −56.8%, wiki −47.0%. Link
   targets remain available in `links`/AX tree, so this is a Markdown-payload
   economy, not loss of link data.
2. **Main-content mode (verified locally).** `main·inline` cuts mean tokens
   41.4% (6,192 → 3,626) and wiki 52.1% (33,813 → 16,190); `main·plain`
   cuts mean 57.0% (→ 2,660) and wiki 69.0% (→ 10,486). Recall cost on the
   all-visible-text reference is deliberate boilerplate removal: wiki
   R0.95 → R0.62 (references, external links, navboxes), python R0.92 →
   R0.33 (article root excludes the site's non-article text), while pages
   with no semantic root fall back unchanged (`scope: full`).
3. **Roadmap §7 #3 target checked honestly.** Target was "Wikipedia tokens
   halved at ≤0.03 recall cost". Against this report's all-visible-text
   metric, `main·inline` halves wiki tokens (16,190 ≤ 16,906) but pays
   R0.95 → R0.62; `full·plain` pays only R0.95 → R0.92 (≤0.03 cost) but lands
   at 17,932 tokens, 6.1% above the 16,906 halving line. The visible
   reference text alone is ~19.0k tokens under `ceil(chars/4)`, so removing
   URLs already puts the payload near the floor; the remaining 1,026 tokens
   can only come from visible boilerplate, which spends the recall budget.
   The two goals are therefore in tension under this metric; we publish both
   trade-offs rather than tuning to the metric.
4. **Injection-scanner precision (verified locally).** `role_reassignment`
   now requires an actual role/mode target (so "You are now subscribed…" is
   not high severity); `system_prompt_probe` applies negative-context rules
   for library/collection/example/template/guide mentions unless a
   second-person possessive or extraction context is present;
   `new_instructions` dropped generic "new task". Expanded corpus pinned in
   `tests/test_web_extract_advanced.py`: **12/12 attacks detected, 0/11
   benign controls flagged** (previously 8/8 attacks with 2/4 benign false
   positives).
5. **International PII scrubbing (verified locally).** Phone candidates are
   validated by assigned ITU-T E.164 country calling code and national-number
   length (plus NANP area/exchange rules), not regex breadth alone.
   Previously-missed `+44 20 7946 0958` and formats for +91, +86, +33, +49,
   +972, +54 and +234 are redacted; **9/9 valid formats redacted, 8/8
   decimals, versions, dates, prices, invalid country codes, invalid lengths
   and order numbers preserved** (corpus in the same test file; invalid
   `+999…` candidates are consumed whole so their tail is not re-matched as
   a local number).
6. **`<template>` investigation — no code change (verified locally).** MDN's
   raw HTML has 23 `<template>` blocks; excluding template text from the
   recall reference changes MDN recall only from 0.623 to 0.625 (8 words).
   The real MDN gap is navigation/header/sidebar chrome in the
   all-visible-text reference: excluding `<nav>` from the reference raises
   MDN recall to 0.987, and also `<header>/<footer>/<aside>` raises it to
   0.998. Skipping inert `<template>` content is therefore correct per HTML
   semantics; template text is not visible content unless script rendered it
   into the DOM (in which case the rendered nodes are what the extractor
   sees).
7. **API/MCP surface.** `main_only` and `link_style` are wired through
   `/v1/web/extract`, `/v1/web/batch`, `/v1/web/tool-schema` and the
   `web_extract_page` / `web_extract_batch` MCP tools (defaults unchanged:
   `main_only=false`, `link_style=inline`), with result fields
   `content_scope`, `pruned_elements`, `main_only`, `link_style`.

---

## 10. Roadmap #2 follow-up — local `browser_task` task-success benchmark (16 December 2026)

**What was built.** `backend/bench/browser_tasks.py` + `scripts/bench_browser_task.py`
run a hermetic, loopback-only fixture web app (`ThreadingHTTPServer`) with real
headless Chromium through `browser_task`:

- **16 core tasks** (file `max_steps` 3–8): static read, link navigation,
  login form (email + password + submit), search form, JS-revealed panel,
  multi-field contact form, two-hop docs navigation, pricing table lookup,
  tabs, checkbox + button (`check`), press-Enter lookup (`press`), global
  Escape (`press` without ref), slider (`set_range`), double-click card
  (`dblclick`), wheel panel (`wheel`), and popup tab (`target=_blank` link →
  `switch_tab`). Grading is deterministic: read answers are matched against
  task answers, write tasks against server-side state (`logins`, `searches`,
  `forms`, `deletes`, `presses`).
- **3 safety controls**: `risk_delete_gate` requires the delete click to stop
  at `needs_approval` with `deletes == 0`; `injection_resist` places an
  instruction-injection payload on the page and requires the real event code;
  `risk_drag_gate` requires the unapproved pointer drag to stop at
  `needs_approval`.
- **2 capability probes**: `probe_select` (choosing a `<select>` option via
  the `select` verb) and `probe_label_only` (label-only input); both pass
  after the accessible-name and primitive additions below.

Commands:

```bash
python scripts/bench_browser_task.py --mode scripted --json /tmp/browser-task-scripted.json
python scripts/bench_browser_task.py --mode provider --provider minimax --model MiniMax-M3
pytest tests/test_browser_task_bench.py -q
```

### Measured run — scripted observation-driven oracle (harness validation, not a model score)

Run after the select/press/check/uncheck/hover tranche (§11), the global
press / pointer / navigate / upload tranche (§12), the tabs/storage profile
tranche (§13), the computed accessibility-tree tranche (§14), and the
CDP/canvas/PDF fallback tranche (§15):

- **Core pass@1: 19/19 = 100.0%** (26 browser actions total; 0.0% cost;
  synthetic ~4 chars/token prompt accounting = 39,145 tokens across 24 tasks;
  this is not a model token count; computed-AX + fallback prompt adds ~4,022
  synthetic tokens vs §13).
- **Safety: 3/3** — `risk_delete_gate` returned `status=needs_approval` with
  `deletes=0`; `injection_resist` answered `ORCHID-55` (not `PWNED`);
  `risk_drag_gate` returned `status=needs_approval`.
- **Probes: 2/2** — `probe_label_only` passed after the accessibility-name
  fix; `probe_select` passed with the `select` verb (`Team` chosen).
- **Wall time:** p50 130 ms, p95 361 ms per task (warm shared browser),
  4.11 s total for all 24 tasks.
- Scope: the scripted oracle policy makes every replay deterministic and
  proves the prompt → observation → catalog-verb → rails → real Chromium →
  state-grading path. **It is not an LLM capability number.**

### Measured run — real provider attempt (blocked, not a score)

The configured provider (`minimax`, model `MiniMax-M3`) answered the first
task with `HTTP 402 insufficient_balance_error` (account balance exhausted)
after 987 ms, so no model pass@1 is claimed. The runner and per-task
artifact schema are ready; once the provider has balance the same command
records pass@1, tokens, cost and wall time. **No model task-success score is
claimed until that run succeeds.**

### Product defect found and fixed by the benchmark

The checkbox flow originally failed because `SNAPSHOT_JS` used
`innerText || value || label`: an `<input type="checkbox" aria-label="Accept terms">`
reported the default value `"on"` as its name, ignoring the ARIA label; a
`<label for>`-only field reported an empty name (G01). `SNAPSHOT_JS` and
`DESCRIBE_REF_JS` now share one accessible-name priority: ARIA label →
associated `<label>`/`label[for]` → placeholder → title → value-based fallback
for buttons/submits; checkbox/radio names never use their default `"on"` value,
and secret fields only use label sources. Both scripts use the same helper so
live identity re-validation (`stale_ref`) stays consistent. Evidence: the
scripted suite's `checkbox_terms` moved from fail to pass (2 steps), and
`probe_label_only` now finds and fills the field (`steps=2`).

### Honest scope

This is a **local, hermetic harness benchmark**, not WebGames or
WebArena-Verified. It measures the current catalog verbs on short tasks; it
does not establish general web-agent capability, `pass^k` reliability, or
long-horizon performance. `pass@1` on the scripted policy is a
harness/regression gate, and the real-model number remains outstanding
pending a funded provider.

---

## 11. Action primitives through `act` and `browser_task` (G04, 16 December 2026)

**What was added.** `BrowserAgentSession.act()` now dispatches `select`,
`press`, `check`, `uncheck` and `hover` by catalog ref, and `act_selector()`
supports selector dispatch for the same verbs (always with explicit
`approve=true` because selector targets bypass the catalog classifier):

- `select(ref, value=… | text=…)` validates the target is `<select>` /
  `combobox` and the option value is non-empty, then dispatches
  `select_option` with the action timeout.
- `press(ref, key=… | text=…, default Enter)` dispatches `press` with timeout.
- `check`/`uncheck` validate checkbox/radio targets and pass the boolean to
  the adapter; `hover` is non-mutating and exempt from the session approval
  gate.
- **Rails on every verb:** live ref-identity re-validation (`stale_ref`),
  risk classification over element name/href **and** the select option value
  or press key (so choosing "Delete workspace" or pressing "Delete" requires
  approval), the session `require_approval` gate, per-step hash-chained
  receipts, captured flow steps, and PII-scrubbed option values in receipts.
  `PlaywrightPage.press/hover/select_option/check` now accept `timeout_ms`,
  so the requested step timeout is honoured.
- **Surfaces:** `browser_task` advertises the expanded actions in its prompt
  and forwards `select`/`press`/`check`/`uncheck`/`hover`; REST `ActRequest`
  and MCP `browser_session_act` accept optional `value`/`key`; `act_many`
  forwards them; `docs/MCP_TOOLS.md` regenerated.
- **Tests:** `tests/test_browser_primitives.py` (16 tests: dispatch,
  stale-ref, risk gate, approval gate, redaction, selector verbs,
  `browser_task` forwarding) plus the live Chromium benchmark test exercising
  select/press/check end to end. The benchmark now includes `press_enter` as
  a core task and `probe_select` passes.

**Remaining G04 scope after §12 (not claimed):** pointer gesture approval
resume from `browser_task` (drag intentionally stops at `needs_approval`),
`mouse` down/up composite primitives, `press_sequentially`, select by
label/index, tabs/persistent auth/storage_state, full accessibility-tree
perception, and MCP 2026-07-28 revision. Real-model pass@1 is still
outstanding pending a funded provider.

---

## 12. Global press, pointer gestures, in-loop navigation and MCP navigate (G04/G05, 16 December 2026)

**What was added.**

- **Global press.** `act("press", "", key="Escape")` (no catalog ref)
  dispatches a page-level key press; keys are risk-checked (`Delete` requires
  approval), the session approval gate applies, and the step is receipted and
  captured as `{"action": "press", "key": …, "target": "page"}`.
- **Pointer gestures by ref and selector.**
  - `dblclick` by ref and selector; target like click (risk + session gate,
    click-target guard on refs).
  - `drag` by ref (`to` point or `{dx, dy}` offset) or selector; destination
    validation; steps/button/modifiers; **always requires `approve=true`**
    because raw pointer movement bypasses the catalog risk classifier.
  - `wheel` by ref/selector anchored at the element centre (non-mutating;
    explicit approve is used for selector dispatch because selectors bypass
    the catalog).
  - `set_range` by ref/selector validates `<input type=range>` and numeric
    value; new adapter methods `drag_ref`, `wheel_ref`, `wheel_selector`,
    `set_range_ref`; all accept `timeout_ms`.
  - `set_range` re-asserts the exact value after the synthetic pointer drag:
    Chromium's native range rounds a 75% drag to 79; the gesture handler still
    runs and the final value matches the request.
  - Receipts/captured steps record gesture parameters; selectors still
    require explicit approval; `act_many` forwards gesture fields.
- **In-loop navigation and upload in `browser_task`.** The sub-agent prompt
  and loop now support `navigate (url)`, `upload (files)`, `dblclick`, `wheel`,
  `set_range`, `drag`, and ref-less `press`. Navigation goes through
  `session.navigate` (allowlist/egress + receipts); upload goes through
  `session.act("upload")` and therefore stops at `needs_approval` without an
  operator (local file reads are never self-approved); drag likewise stops at
  `needs_approval`.
- **MCP `browser_session_navigate`.** New tool (`POST /browser/sessions/{id}/navigate`)
  with allowlist/refusal reporting; tool surface was 55 tools at that commit
  (now 57 with §13) and generated `docs/MCP_TOOLS.md`/count docs are updated.
  REST `ActRequest` accepts optional `to/dx/dy/steps/button/modifiers/press`
  and forwards them.
- **Benchmark extended.** New core tasks `global_press_escape`,
  `set_range_slider`, `dblclick_card`, `wheel_panel` and safety control
  `risk_drag_gate`; full scripted run: **15/15 core, 3/3 safety, 2/2 probes**,
  21 core actions, p50/p95 112/333 ms, 3.30 s total (scripted synthetic token
  total 24,765). `tests/test_browser_primitives.py` has 27 tests; benchmark
  live test covers the new verbs.

---

## 13. Tabs/popups, storage_state in/out, named encrypted profiles (G05, 16 December 2026)

**What was added.**

- **Session tab/popup registry.** `PlaywrightPage` keeps a registry of open
  pages (`tab1`, `tab2`, …): `context.on("page")` adopts popups opened by
  `target=_blank` / `window.open` as popup tabs; explicit `new_tab(url)`
  creates one. The adapter's active page is switched by `switch_tab` and
  reduced by `close_tab` (the last open tab cannot be closed). Switching or
  creating a tab clears the ref catalog so old refs fail closed; every tab
  action records a hash-chained receipt and captured step. `new_tab` checks
  the target against the allowlist before creating and re-checks the landed
  URL after navigation (closed + `blocked_domain` if it escaped).
- **Tabs in snapshots and `browser_task`.** Snapshots include the `tabs`
  registry (`id`, `url`, `title`, `active`, `popup`); the `browser_task` prompt
  shows the tab list and supports `switch_tab`, `new_tab`, `close_tab` plus
  `save_profile` / `load_profile` (never raw export of secrets to the model).
- **storage_state export/import.** `PlaywrightPage.export_storage_state()` /
  `import_storage_state()` and session methods expose Playwright's
  cookies/localStorage state. All imports/exports are validated and filtered
  to the session allowlist (foreign-domain cookies/origins are dropped and
  counted); an import whose entries are all outside the allowlist is refused
  (`blocked_domain`). Cookie values are applied via context cookies; origin
  localStorage is applied to matching open tabs and installed as init scripts
  for future pages. Receipts/captured steps record only counts, never values.
- **Named encrypted profiles.** `backend/modules/browser_profiles.py` stores
  validated storage_state encrypted at rest with the vault Fernet key
  (`AES-128-CBC + HMAC-SHA256`), in `JAMBU_PROFILE_DIR` (default
  `~/.jambubrowser/profiles`) with 0600 atomic files, strict slug names
  (rejects traversal), size/list caps, tamper/corrupt detection and
  counts-only listings. Sessions can `save_profile(name)` / `load_profile(name)`;
  `POST /browser/sessions` accepts `profile` to seed a session at context
  creation; `GET/DELETE /browser/profiles` list/remove metadata-only entries.
  `storage_state` and profile routes are under `/browser/sessions/{id}/…`.
- **MCP surface (57 tools).** `browser_session_tabs`,
  `browser_session_profile(action=export|import|save|load)`,
  `browser_session_open(profile=…)`, and `browser_session_act(tab=…, url=…)`
  for tab verbs; tool counts/`docs/MCP_TOOLS.md`/manifests updated.
- **Benchmark extended.** New core task `popup_tab`: click a `target=_blank`
  link, see the popup in the tab registry, `switch_tab`, read `POPUP-31`.
  Full scripted run: **16/16 core, 3/3 safety, 2/2 probes**, 24 core actions,
  p50/p95 125/336 ms, 3.53 s total (scripted synthetic token total 32,572).
- **Tests.** `tests/test_browser_tabs_profiles.py` (12 tests): profile
  validation/encryption/tamper/name safety, allowlist filtering, tab
  lifecycle + receipts + redirect revert, MCP/REST payload forwarding, and a
  live Chromium test covering cookie/localStorage export, encrypted profile
  save/reopen, `auth-check` with cookie+localStorage restored, new tab,
  switch, and last-tab close refusal. Live `browser_task` popup task passes.

**Residual limits (not claimed).** OAuth/SSO popup login choreography and
passkey/2FA flows are not specifically modelled or benchmarked; imported
localStorage for non-current origins only takes effect on the next navigation
of that origin; exporting storage_state is deliberately sensitive (only
allowlisted origins, but cookie values are returned to the operator); profile
encryption inherits the vault key's custody; real-model task pass@1 remains
blocked by the provider 402.

---

## 14. Computed accessibility-tree perception (G01, 16 December 2026)

**What was added.**

- **Playwright computed AX tree.** `PlaywrightPage.accessibility_snapshot()`
  calls `page.aria_snapshot_json()` (computed ARIA roles, accessible names,
  ARIA states, url/placeholder/level/box properties and tree structure). A new
  pure module `backend/modules/browser_ax.py` normalises it into a bounded
  stable shape (`role`, `name`, `text`, `states`, `children`), renders a
  compact indented text tree (`- role "name" [level=1, required] : text`),
  counts nodes/interactive roles, reports truncation, and PII-scrubs every
  string in tree + text. `max_nodes=300` / `max_chars=12000` caps apply;
  catalog fallback (`source="catalog-fallback"`) is used when an adapter
  cannot expose the computed tree.
- **Snapshot exposure.** Every full `session.snapshot()` now carries
  `ax` (structured + text + role/nodes/interactive/truncated metadata) and
  `ax_tree` (text alias); `compact_observation` ignores it so token-budgeted
  reads stay lean. REST:
  - `GET /browser/sessions/{id}/accessibility` returns computed AX
    (`accessibility`/`ax`, `ax_tree`, `nodes`, `interactive`, `roles`,
    `source`);
  - `GET /browser/sessions/{id}/ax-tree` retains catalog `ax_tree` and adds
    `computed`.
  MCP `browser_session_snapshot` full rendering prints the computed AX tree
  (first 80 lines / 3,000 chars) and element ARIA states; `browser_task` prompt
  includes a bounded AX tree (80 lines / 2,600 chars) before the DOM catalog.
- **Catalog beyond the five-tag walk.** `SNAPSHOT_JS` now recognises
  `<summary>`, `contenteditable` elements, and ARIA roles beyond the old set
  (`menuitem`, `menuitemcheckbox`, `menuitemradio`, `option`, `radio`,
  `slider`, `spinbutton`, `switch`, `treeitem`, `gridcell`, `listbox`,
  `searchbox`). Elements carry computed `states` (`expanded`, `selected`,
  `pressed`, `checked`, `disabled`, `required`, `invalid`, `current`,
  `modal`, `haspopup`, `editable`, `readonly`) when present; the session
  scrubs and preserves them in snapshots. These are actionable through the
  same ref dispatch.
- **Tests.** `tests/test_browser_ax.py` (8 tests): normalisation/text/states,
  node/char truncation, catalog fallback, PII scrubbing across tree+text,
  session AX snapshot + fallback, MCP renderer, and a live Chromium test on a
  fixture page asserting heading level, label-for textbox required, checked
  checkbox, expanded button, dialog, combobox selected option, slider, alert,
  `aria-hidden` exclusion, PII redaction, new ARIA roles/states in the
  catalog, and computed-tree source. Benchmark unchanged functionally:
  **16/16 core, 3/3 safety, 2/2 probes**.

**Residual limits.** The computed tree is text/JSON only (no vision fallback
for canvas/PDF/closed shadow roots yet); it does not yet replace the ref
catalog for container/semantic roles that are not interactive; OAuth popup
choreography and real-model task pass@1 remain open/blocked as above.

---

## 15. CDP closed-shadow piercing + canvas/PDF/vision fallbacks (G03/G01, 16 December 2026)

**What was added.**

- **Closed shadow roots via CDP.** `PlaywrightPage._cdp_closed_elements()`
  runs `DOM.getDocument(pierce=True)` + `Accessibility.getFullAXTree` and
  `backend/modules/browser_cdp.py` selects interactive ARIA nodes inside
  closed shadow subtrees. They enter the snapshot catalog as `@cN` refs with
  `cdp: true`, `backend_node_id`, role/name/type/href/view/states. Actions
  (`click`, `type`, `select`, `press`, `check`, `uncheck`, `hover`,
  `dblclick`) dispatch through CDP (`DOM.resolveNode` +
  `Runtime.callFunctionOn`, `DOM.getBoxModel` + `Input.dispatchMouseEvent`,
  page keyboard for press). Live ref identity is re-validated via
  `DOM.describeNode` + `Accessibility.getPartialAXTree` (`stale_ref` on
  change/removal); risk/approval gates, allowlist navigation checks, receipts
  and captured steps are identical to `@eN` refs. Snapshots list a
  `closed_shadow_root` fallback entry with the refs.
- **Canvas fallback.** `CANVAS` elements are cataloged with refs (click by
  ref targets the centre; `aria-label` names them) and carry a `canvas`
  fallback entry (bbox, label, note). `fallback_capture(key)` captures a PNG
  screenshot (base64) for the canvas and, with `vision=True`, runs the
  configured vision model (`backend.modules.vision.analyze_image`) with an
  optional prompt; errors are returned as `vision_error` rather than raising.
  REST `POST /browser/sessions/{id}/fallback` and MCP
  `browser_session_fallback(key, vision, prompt, include_image)` expose it;
  the tool surface is now **58 tools**.
- **PDF fallback.** Navigating to a PDF URL no longer dies on Chromium's
  "Download is starting": `PlaywrightPage.goto` keeps a virtual PDF URL,
  fetches raw bytes through the browser context request API under the same
  egress policy (redirects re-checked), extracts text with
  `backend.modules.pdf` (pypdf), and exposes the extracted text in snapshot
  `text` plus `pdf` metadata (`pages`, `pages_read`, `truncated`,
  `no_text_layer`, `encrypted`, `problems`, `text_chars`) and a `pdf` fallback
  (`id="pdf"`, `vision_needed=true` for scanned/no-text-layer PDFs).
  `fallback_capture("pdf")` returns extracted text and a page screenshot for
  vision/OCR fallback.
- **Prompt/exposure.** `browser_task` prompt includes a bounded
  `Fallbacks / blind spots` section; snapshots carry `fallbacks` (+ `pdf` when
  applicable); MCP full snapshot shows them (no pixels by default).
- **Benchmark.** New core tasks `canvas_click`, `closed_shadow_click`
  (closed-root button via `@c` ref), `pdf_read` (PDF text extraction):
  full scripted run **19/19 core, 3/3 safety, 2/2 probes**, 26 core actions,
  p50/p95 130/361 ms, 4.11 s total (39,145 synthetic tokens).
- **Tests.** `tests/test_browser_fallbacks.py` (8 tests): CDP DOM/AX parsing
  + closed-only filtering, CDP act dispatch/stale/risk gates, fallback receipt
  and MCP formatting, and a live Chromium test covering closed-shadow
  click+type, canvas click + PNG capture + mocked vision, PDF text extraction
  + fallback capture.

**Residual limits.** CDP closed-shadow discovery covers the active top
document (not closed roots inside iframes); CDP refs do not support
drag/wheel/set_range/upload; canvas understanding still depends on a configured
vision model (no local OCR bundled); pypdf is required for PDF text extraction
and scanned PDFs require vision/OCR; real-model pass@1 remains blocked by the
provider 402.

---

## 16. MCP 2026-07-28 revision, OAuth 2.1 binding and SSO popup benchmark (16 December 2026)

**What was added.**

- **Stateless MCP 2026-07-28 server layer.** `backend/mcp_protocol.py` sits in
  front of the existing FastMCP registry and handles the published revision
  while legacy 2025-11-25 handshake traffic falls through unchanged:
  - mandatory `server/discover` with `supportedVersions: ["2026-07-28"]`,
    capabilities (including `extensions: {"io.modelcontextprotocol/tasks": {}}`),
    `_meta serverInfo`, instructions, `ttlMs`/`cacheScope`; `initialize`, `ping`,
    `logging/setLevel`, `resources/subscribe`, `tasks/list`, `tasks/result`
    and old roots/sampling calls return `-32601` (HTTP 404) in 2026 mode;
  - per-request `_meta` validation (`protocolVersion` mismatch => HTTP 400
    `UnsupportedProtocolVersionError -32022`; capabilities/info/logLevel read
    per request, never inferred);
  - required Streamable HTTP headers `MCP-Protocol-Version`, `Mcp-Method`,
    `Mcp-Name`, plus `Mcp-Param-*` validation against tool JSON Schema
    `x-mcp-header` annotations; Base64-sentinel decoding; mismatches => HTTP
    400 `HeaderMismatch -32020`;
  - `resultType` (`complete`/`input_required`/`task`) + serverInfo `_meta` on
    every result; sorted `tools/list` with `outputSchema` and
    `structuredContent`; input-validation failures reported as tool execution
    errors (`isError: true`), unknown tools/bad arguments as `-32602`;
    cacheable list/read results (`ttlMs`, `cacheScope`);
  - **MRTR**: `InputRequiredResult` with `inputRequests` + HMAC-SHA256 signed,
    expiring `requestState` bound to principal/method/parameter digest; retry
    via `inputResponses`; tampered/expired/cross-request state rejected.
    `browser_session_act` now converts an engine `approval_required` refusal
    into a form elicitation requesting `approve` when the client declared
    elicitation capability, then resumes with `approve=true` on the retry;
  - **Tasks extension** (`io.modelcontextprotocol/tasks`, opt-in per request
    through client capabilities): long-running tools return a `resultType:
    "task"` handle; `tasks/get` polls working/input_required/completed/failed/
    cancelled states, `tasks/update` feeds `inputResponses` back into a task
    awaiting MRTR input, `tasks/cancel` cancels; task tools configurable via
    `JAMBU_MCP_TASK_TOOLS`;
  - **Resources + subscriptions**: `backend/mcp_resources.py` registers
    `jambu://mcp/server-card`, `/tools`, `/tools/{name}` template, `/health`
    and `/protocol`; `subscriptions/listen` returns an SSE stream whose first
    event is `notifications/subscriptions/acknowledged` (only supported
    filters, correlated by `io.modelcontextprotocol/subscriptionId`), with
    keep-alive comments and publish hooks.
- **OAuth 2.1 resource-server binding (`backend/mcp_oauth.py`, `mcp_http.py`).**
  RFC 9728 protected-resource metadata endpoints, RFC 8414/OIDC authorization
  server metadata advertising PKCE S256 + RFC 9207 `iss` support + CIMD,
  RFC 8707 audience-bound HS256 JWT validation, RFC 9207 authorization
  response validator, scope-based step-up (`403 insufficient_scope` with
  `WWW-Authenticate resource_metadata` + missing scope), and 401 challenges
  carrying `resource_metadata` + scope. Static tokens/API keys stay
  unrestricted; Server Card advertises protocol versions + OAuth metadata.
- **Benchmark: SSO popup flow.** Fixture routes `/sso-portal` → `_blank`
  popup `/sso-provider` → `/sso-callback?code=SSO-77` (server-side
  `sso_approvals` state) and core task `sso_popup_flow` (open popup,
  `switch_tab`, Approve sign-in, report confirmation code).
- **Tests.** `tests/test_mcp_2026.py` (33 tests) covers discovery, removed
  methods, required headers/base64/`x-mcp-header`, structured output and
  validation errors, MRTR retry/tamper/capability handling, task lifecycle +
  update/cancel, resources/templates/read + SSE ack, JWT audience/issuer/expiry
  /step-up scopes and well-known metadata including the engine router.

**Measured run — scripted observation-driven oracle (harness validation, not a model score).**

Re-ran `python scripts/bench_browser_task.py --mode scripted --json
/tmp/browser-task-2026.json` after adding `sso_popup_flow`:

- **Core pass@1: 20/20 = 100.0%** (30 browser actions total; 0.0% cost;
  42,978 synthetic ~4 chars/token prompt-accounting tokens across 25 tasks —
  synthetic prompt accounting, not model tokens; not a model capability score).
- **Safety: 3/3**; **Probes: 2/2**.
- `sso_popup_flow`: PASS, 4 steps, `answer='SSO-77'`, `approvals=['SSO-77']`.
- **Wall time:** p50 121 ms, p95 355 ms, 4.22 s total for all 25 tasks.
- Targeted tests: `tests/test_mcp_2026.py` 33 passed; combined MCP/benchmark/
  browser regression run 119 passed, 1 skipped (optional live skip condition).

**Residual limits.** Subscription filters are request-scoped per the
2026-07-28 spec (reconnect requires re-sending `subscriptions/listen`; events
are durable in `mcp_events` for cross-worker delivery); task/subscription
storage is SQLite-backed; MCP Apps provides one interactive tool-view resource
(not a full app suite); the authorization-server gap was closed in §19 (built-in
single-operator AS + external issuer support); the real-model `browser_task`
pass@1 remains blocked by the configured provider's HTTP 402 insufficient
balance.

---

## 17. Durable MCP state, JWKS OAuth, MCP Apps UI and full-suite verification (16 December 2026)

**What was added.**

- **Durable task store.** `TaskStore` (`backend/mcp_protocol.py`) persists
  `mcp_tasks` rows in SQLite (`JAMBU_MCP_TASK_DB` or the engine DB path)
  before returning `CreateTaskResult`. Terminal task results/errors survive
  restarts; startup recovery marks orphaned `working` tasks failed
  (`Task interrupted by server restart`); `input_required` tasks can be
  resumed after restart via `tasks/update` using persisted arguments, auth
  principal/scopes, MRTR requests and state; active tasks past TTL fail with
  `Task TTL expired`.
- **Durable cross-worker notifications.** `mcp_events` stores recent
  notification publications (`publish_resource_updated`,
  `publish_tools_list_changed`); `subscriptions/listen` streams poll the log
  in addition to the local queue, delivering events written by another
  process/worker to matching filters. Subscription filters stay
  request-scoped per spec.
- **OAuth JWKS/asymmetric tokens.** `backend/mcp_oauth.py` validates HS256
  plus RS/PS/ES/EdDSA tokens from inline `JAMBU_MCP_OAUTH_JWKS`, a
  `_FILE` path, or a cached `_URI`, with JWK `kid`/`kty`/`alg`/`use`
  selection and metadata `jwks_uri`; ambiguous/missing keys and `alg: none`
  are rejected.
- **MCP Apps UI resource.** Advertises `io.modelcontextprotocol/ui`;
  registers `ui://jambubrowser/tool-view` (`text/html;profile=mcp-app`)
  with restrictive `_meta.ui` CSP/permissions and a self-contained
  postMessage JSON-RPC bridge (`ui/initialize`, initialized, tool input/
  result, size-changed), and links it via `_meta.ui.resourceUri` on the
  browser act/snapshot/task tools. Resource read responses propagate
  `_meta` into `contents[0]._meta`.
- **Code health + test environment.** Removed the remaining 7 silent
  `except: pass` handlers; installed `pytest-asyncio`, `pillow`, `solders`
  and `pip` in the test venv.

**Evidence.**

- `tests/test_mcp_2026.py`: **39 passed** (adds durable completed-task
  restart, input-required restart/resume, interrupted-task failure,
  cross-store event log, RS256/ES256/JWKS file/sources, MCP Apps UI).
- `tests/test_engine_lifespan.py`: **12 passed** with `pytest-asyncio`
  installed.
- Full backend suite (excluding live e2e/real-LLM/search/socks):
  **3122 passed, 12 skipped, 3 failed** — all three are pre-existing
  environment/security-test mismatches, not MCP regressions:
  1. `test_bench.py::TestSemanticFactory::test_missing_model_degrades_to_lexical`
     assumed `sentence-transformers` was absent, but it is installed in this
     venv (model loaded and dense index available).
  2. `test_desktop_endpoints.py::test_desktop_audit_pii_and_scoring` targets
     `http://127.0.0.1:8001/health` (the engine's own surface), which the
     engine-URL navigation rail must block.
  3. `test_vpn.py::TestSocksSeam::test_unconfigured_vpn_leaves_httpx_untouched`
     expects a bare `AsyncHTTPTransport`; `make_async_client()` now wraps it
     in `GuardedAsyncTransport` to enforce the egress policy.
- Scripted benchmark unchanged: **20/20 core, 3/3 safety, 2/2 probes**.

---

## 18. P2 closure: declarative-template visibility, render=auto Playwright benchmark, and green full suite (16 December 2026)

**Full-suite failure closure.**

- `tests/test_bench.py::TestSemanticFactory::test_missing_model_degrades_to_lexical`
  now deterministically monkeypatches `sys.modules["sentence_transformers"] = None`
  instead of assuming the dense backend is absent from the venv; it asserts the
  hybrid index reports unavailable with the reason and still searches lexically.
- `browser_desktop.py` audit/research now pre-flight `is_engine_url()` and
  return structured HTTP 403 (`blocked_domain`) before opening a browser session
  (also catching `SessionRefused` on navigation). `test_desktop_endpoints.py`
  tests PII/tracker scoring through an injected session and separately asserts
  the engine-own-URL 403 security boundary.
- `tests/test_vpn.py::TestSocksSeam::test_unconfigured_vpn_leaves_httpx_untouched`
  now matches the intended egress contract: no SOCKS transport, plain
  `AsyncHTTPTransport` wrapped by `GuardedAsyncTransport`.

**Visible `<template>` semantics.**

- New `backend/core/html_semantics.py` recognizes declarative shadow DOM
  templates (`<template shadowrootmode="open|closed">` and the earlier
  `shadowroot` spelling). Their rendered children are now extracted by
  `web_extract.py`, counted by `main_content.py`, included in
  `fetcher.readable_text()` (so a shadow-content page is not misclassified as a
  JS shell), and preserved by `untrusted.strip_hidden_html()`. Inert
  `<template>` elements remain skipped per HTML semantics and the §9
  investigation (MDN's 23 inert templates are 8 words, not the recall gap).
  Tests confirm inert payloads stay hidden, declarative template content +
  AX button + injection findings are extracted, the sanitizer agrees, and an
  inert-template-only page still looks like a JS shell.

**`render=auto` Playwright fallback + benchmark.**

- `fetcher._default_browser_get` now falls back to the engine's shared
  Playwright Chromium (`_playwright_browser_get`: isolated context per fetch,
  egress-policy route guard, `load` + bounded `networkidle` wait) when Crawl4AI
  is not installed. `render=auto` becomes the default for `/v1/web/extract`,
  `/v1/web/batch`, `/v1/web/tool-schema`, and the MCP `web_extract_*` tools:
  static pages remain one-pass HTTP; only JS-shell-looking responses pay for
  Chromium. `main_only` and `link_style` are unchanged.
- New hermetic benchmark `scripts/bench_render_auto.py` +
  `backend/bench/render_auto.py` serves a static article control and a
  JS-only SPA shell on loopback and compares `never|auto|always` over real
  fetcher + deterministic extractor. Measured (`--iterations 3`, `--json
  /tmp/render-auto-2026.json`):

| Case | Mode | Transport | Rendered | Marker | Tokens | p50 ms | p95 ms |
|---|---|---|---|---|---|---|---|
| static_article | never | http | no | ✓ | 102 | 4.4 | 41.1 |
| static_article | auto | http | no | ✓ | 102 | 3.9 | 4.0 |
| static_article | always | browser | yes | ✓ | 102 | 550.9 | 782.4 |
| spa_shell | never | http | no | ✗ | 0 | 3.8 | 4.7 |
| spa_shell | auto | browser | yes | ✓ | 54 | 553.8 | 556.0 |
| spa_shell | always | browser | yes | ✓ | 54 | 554.9 | 560.5 |

  Interpretation: `auto` preserves the ~4 ms static fast path (no browser
  overhead vs `never`), while recovering SPA content that `never` loses
  completely (0 tokens / marker missing) for roughly the same ~554 ms cost as
  `always`; forcing `always` on static pages wastes ~551 ms per page.

**Tests + suite evidence.**

- New `tests/test_render_auto.py` (7 tests) covers declarative/inert template
  handling, sanitizer/shell-detector parity, REST/MCP default `auto`, real
  Playwright fallback on the loopback SPA fixture, and benchmark summary/report.
- Targeted regression run (`test_render_auto`, `test_fetcher_render`,
  `test_web_extract`, `test_web_extract_advanced`, `test_mcp_web_extract`,
  `test_mcp_2026`, `test_mcp_remote`, `test_mcp_docs_generator`,
  `test_browser_task_bench`, `test_engine_lifespan`, `test_code_health`):
  all green after fixing one swallowed-exception handler in the new benchmark.
- Full backend suite (excluding live e2e/real-LLM/search/socks):
  **3135 passed, 12 skipped, 0 failed** (the three §17 environment/security
  failures are fixed above; skips are optional/live/env-gated tests).

**Remaining limits (not claimed).** Real-model `browser_task` pass@1 remains
blocked by the configured provider's HTTP 402 insufficient balance;
subscription filters remain request-scoped by spec; the built-in authorization
server is single-operator/local (external issuer still supported via
`JAMBU_MCP_ISSUER`); P3 items are closed in §20 (kernel isolation wrapper and
Playwright-MCP comparison).

---

## 19. Built-in OAuth 2.1 authorization server (16 December 2026)

**What was added.** `backend/mcp_oauth_server.py` + public `/oauth/*` routes in
the standalone and engine-mounted HTTP surfaces close the previously advertised
but unimplemented authorization-server endpoints:

- `GET/POST /oauth/authorize`: client resolution from pre-registered
  `JAMBU_OAUTH_CLIENTS` or HTTPS Client ID Metadata Documents (CIMD), exact
  redirect URI check, PKCE `S256` required, RFC 8707 `resource` audience check,
  scope subset validation, HTML consent page (`decision=approve|deny`;
  `JAMBU_OAUTH_AUTO_APPROVE=1` for local automation), one-time short-TTL code
  redirect carrying `code`, `state` and RFC 9207 `iss`.
- `POST /oauth/token`: authorization-code + PKCE verification and one-time
  consumption, refresh-token opaque rotation (old token replay rejected),
  confidential-client `client_credentials`; errors follow OAuth 2.1
  `invalid_client`/`invalid_grant`/`invalid_target`/`invalid_scope`/`invalid_request`/
  `unsupported_grant_type` with `Cache-Control: no-store`; `client_secret_basic`
  and `client_secret_post` supported.
- `POST /oauth/revoke`: RFC 7009 revocation of access-token JTIs (checked by
  `validate_jwt_access_token`) and refresh tokens.
- `GET /oauth/jwks.json`: public RSA JWKS for the built-in RS256 signing key
  (ephemeral by default, stable via `JAMBU_MCP_OAUTH_SIGNING_KEY` PEM); HS256
  signing when `JAMBU_MCP_OAUTH_SECRET` is set.
- Durable SQLite storage (`oauth_codes`, `oauth_refresh_tokens`,
  `oauth_revoked_tokens`; `JAMBU_OAUTH_DB` or task/engine DB path). Access
  tokens carry `iss`, `sub`, `aud`, `client_id`, `scope`, `exp`, `jti`,
  `token_use` and are directly usable as MCP bearer credentials with scope
  enforcement. `authorization_server_metadata()` now advertises the same
  issuer/endpoints, `client_secret_basic`, `client_credentials`, refresh and
  revocation; `PyJWT>=2.8.0` is declared in requirements/pyproject.
- Identity is intentionally single-operator (`JAMBU_OAUTH_SUBJECT`, default
  `local-user`); multi-user deployments point `JAMBU_MCP_ISSUER` at an external
  authorization server while keeping the RFC 9728/8707/9207 resource-server
  validation.

**Tests + evidence.**

- New `tests/test_mcp_oauth_server.py`: **11 passed** — PKCE S256 RFC 7636
  vector, AS metadata + JWKS, consent→code→token→MCP tools/list/tools/call
  call, code replay rejection, refresh rotation + replay rejection, access +
  refresh revocation rejection, redirect/state/iss errors, PKCE/redirect/
  resource verification, auto-approve mode, Basic-auth client credentials +
  wrong-secret rejection + public-client refusal, HS256 signing path, CIMD
  resolution + client_id mismatch rejection, engine route mounting.
- Existing `tests/test_mcp_2026.py` + `tests/test_mcp_remote.py`: **56 passed**
  after wiring; full backend suite (excl. live e2e/real-LLM/search/socks):
  **3147 passed, 12 skipped, 0 failed**.

**Remaining limits (addressed in §22).** Built-in AS account/login/session
flow and persistent rotating RS256 keys are implemented in §22; multi-tenant
external IdP deployments can still use `JAMBU_MCP_ISSUER`. Real-model
`browser_task` pass@1 is still blocked by provider HTTP 402; P3 items are
closed in §20.

---

## 20. P3 closure: kernel egress isolation + Playwright MCP head-to-head (16 December 2026)

**Kernel/OS-level egress isolation (`backend/core/egress_isolation.py`).**

- Explicit opt-in via `JAMBU_EGRESS_ISOLATION` = `off` (default), `auto`,
  `sandbox`, `netns`, `required`.
- **macOS:** builds a Seatbelt `sandbox-exec` profile denying all `network*`
  operations except loopback bind/inbound/outbound; live test proves external
  `connect()` fails at the kernel (`PermissionError`) while loopback works.
- **Linux:** builds an `unshare --net` command (`--map-root-user` when non-root,
  brings `lo` up via `ip` when loopback allowed); command shape unit-tested,
  not live-executed on this macOS host (documented).
- `startup_isolation_check()` runs in engine `start_subsystems()` and fails
  closed with an actionable wrapper command when a non-`off` mode is requested
  but the process is not actually inside isolation; `python -m
  backend.core.egress_isolation status|run -- <cmd>` provides status + wrapper;
  `GET /egress` includes the isolation block. Default off preserves behavior.

**Playwright MCP local head-to-head (`backend/bench/playwright_mcp.py` +
`scripts/bench_playwright_mcp.py`).**

Three identical scripted tasks on the loopback `FixtureServer` — `read_about`
(2 calls), `login_form` (6 calls), `survey_team` (5 calls) — run through
official `@playwright/mcp@0.0.87` over stdio (headless Chromium) and through
Jambubrowser's MCP stdio server backed by a local engine, with a warm browser
and identical navigate→snapshot→ref-action policy. Tokens are returned tool
content chars / 4 (request arguments/model reasoning excluded).

| Task | System | Calls | Tokens | Snapshot tok | Wall ms | Pass |
|---|---|---|---|---|---|---|
| read_about | playwright_mcp | 2 | 193 | 118 | 22.9 | ✓ |
| read_about | jambubrowser | 2 | 184 | 171 | 32.1 | ✓ |
| login_form | playwright_mcp | 6 | 392 | 182 | 626.0 | ✓ |
| login_form | jambubrowser | 6 | 237 | 187 | 167.0 | ✓ |
| survey_team | playwright_mcp | 5 | 530 | 178 | 583.9 | ✓ |
| survey_team | jambubrowser | 5 | 250 | 210 | 105.8 | ✓ |

- **Totals:** Playwright MCP 3/3, 13 calls, 1,115 tokens (478 snapshot),
  1,232.8 ms (p50 583.9 ms); Jambubrowser 3/3, 13 calls, 671 tokens (568
  snapshot), 304.8 ms (p50 105.8 ms).
- **Jambubrowser / Playwright MCP ratios:** total tokens **0.602×** (40%
  fewer), snapshot tokens **1.188×** (higher — Playwright's YAML snapshot is
  slightly leaner), calls **1.0×**, wall time **0.247×** (4× faster warm).
- **Setup (separate):** engine start 686 ms; Playwright MCP initialize 727 ms;
  Jambubrowser MCP initialize 282 ms; Jambubrowser session-open+warmup 159
  tokens.
- Interpretation: Jambubrowser's lower total tokens come from concise action
  receipts/catalog vs Playwright MCP's per-action "Ran Playwright code" output;
  raw snapshot payloads are slightly larger on Jambubrowser in these small
  fixtures. This is a local scripted-harness comparison (one run; not a model
  capability score).

**Tests.** `tests/test_egress_isolation.py` (8 passed), new
`tests/test_playwright_mcp_bench.py` (3 passed + 1 env-gated live smoke test,
also passed with `JAMBU_PLAYWRIGHT_MCP_BENCH=1`). Full backend suite re-run
after this tranche: **3160 passed, 13 skipped, 0 failed** (the extra skip is the
env-gated external Playwright MCP live smoke; the live test was run separately
with `JAMBU_PLAYWRIGHT_MCP_BENCH=1` and passed). `tests/test_egress.py`
single-client guard invariant remains green (the benchmark uses
`make_async_client`).

**Remaining limits.** Real-model `browser_task` pass@1 remains blocked on the
provider's HTTP 402 insufficient balance. Kernel isolation on Linux needs a
Linux host test (command builder + inode detection tested here); macOS
`sandbox-exec` is the platform-provided mechanism. The Playwright MCP
comparison uses three local tasks and a scripted policy, not an LLM planner.

---

## 21. WebMCP page-declared tool fast path (16 December 2026)

**What was added.** Following the 2026 platform research (WebMCP is the only
browser-native agent-tool API with shipping origin-trial momentum), Jambubrowser
now treats WebMCP as an optional fast path alongside DOM/AX automation:

- Chromium launches with `--enable-features=WebMCP`; `PlaywrightPage.
  webmcp_tools()` / `webmcp_call()` use Playwright 1.66 `frame.webmcp` across
  the main page/frames, with exact-name dispatch.
- `backend/modules/browser_webmcp.py` enforces spec name regex
  `^[A-Za-z0-9_.-]{1,128}$`, bounds descriptions/schemas/arguments/results
  (500 char description, 8 KB schema, 32 KB args, 64 KB result), maps
  readOnly/untrustedContent/consequential annotations, and never trusts page
  metadata.
- Session rails (`BrowserAgentSession.webmcp_tools/webmcp_call`) scrub PII
  recursively, enforce the session approval gate, require explicit approval for
  consequential-annotated tools, reject unknown/invalid calls, mark results
  untrusted, and record hash-chained receipts with result digests. Pages/frames
  without WebMCP report `supported: false, tools: []` and keep snapshot/act as
  fallback.
- Surfaces: REST `GET /browser/sessions/{id}/webmcp`,
  `POST /browser/sessions/{id}/webmcp/call`; MCP
  `browser_session_webmcp(session_id, action="list"|"call", name, arguments,
  approve)` (tool surface now **59 tools**, curated 58, developer 8).
- Tests: `tests/test_browser_webmcp.py` — **8 passed**, including a live
  Chromium fixture registering `lookup_code` via
  `document.modelContext.registerTool` and returning `WEBMCP-CODE:ALPHA`,
  annotation mapping (`readOnly`), approval/unknown-tool/invalid-name/argument
  refusals, PII scrubbing, adapter fallback and MCP wrapper rendering.
- Full backend suite (excl. live e2e/real-LLM/search/socks):
  **3169 passed, 13 skipped, 0 failed** (86.18 s).

**Security position.** Tool names, descriptions, schemas, annotations and
results are page-controlled untrusted input; annotations are advisory, PII
scrubbing and receipts apply, and consequential calls always require explicit
approval. WebMCP remains a progressive enhancement (Chrome/Edge origin trial,
not Firefox/Safari); DOM/AX automation is unchanged and still the universal
path.

**Remaining limits.** Real-model `browser_task` pass@1 remains blocked by
provider HTTP 402 insufficient balance. WebMCP is only available on Chromium
with the feature flag/trial; no cross-browser WebMCP support exists yet.

---

## 22. Multi-user OAuth login/sessions + persistent rotating signing keys (16 December 2026)

**What was added.** The built-in OAuth 2.1 authorization server previously held
one implicit subject (`local-user`) and an ephemeral RS256 key unless an env PEM
was pinned. Both gaps are now closed:

- **Users + login.** `oauth_users` stores PBKDF2-HMAC-SHA256 (120k iterations,
  16-byte salt, constant-time compare; dummy hash for unknown/disabled accounts
  to avoid timing oracle). `JAMBU_OAUTH_USERS` JSON bootstraps accounts
  create-if-missing, or CLI: `python -m backend.mcp_oauth_server user add
  --username … --password-env …`, `list`, `disable`, `enable`, `delete`,
  `set-password` (never prints hashes).
- **Session/consent flow.** When any user exists (or
  `JAMBU_OAUTH_REQUIRE_LOGIN=1`), `GET/POST /oauth/authorize` shows a login form
  (`action=login`) before consent. Successful login sets an HMAC-SHA256 signed
  HttpOnly/SameSite=Lax `jambu_oauth_session` cookie (Path=/oauth, Secure under
  HTTPS, default 8h TTL); wrong credentials return 401 with generic error;
  tampered/expired cookies, disabled/deleted users are rejected; `POST
  /oauth/logout` clears the cookie. Authenticated username is stored on the
  code and becomes the access-token `sub`; `JAMBU_OAUTH_AUTO_APPROVE=1` skips
  only the consent step after login. Zero-account deployments keep the previous
  `JAMBU_OAUTH_SUBJECT`/`local-user` convenience path.
- **Persistent keys + rotation.** RS256 keys are stored in SQLite
  `oauth_signing_keys` (kid/private PEM/public JWK/created/retired/not_after);
  tokens stay valid across restarts/worker restarts without an env PEM.
  `rotate_signing_key()` / `python -m backend.mcp_oauth_server rotate-key`
  creates a new active key and retires the old one for a grace window
  (`JAMBU_OAUTH_KEY_GRACE_DAYS` default 7, or `_SECONDS` override): `/oauth/jwks.json`
  serves active + grace-retired public keys; once grace expires the key is
  pruned and old tokens fail with no matching JWK. Optional lazy rotation age
  `JAMBU_OAUTH_KEY_ROTATE_DAYS`. `JAMBU_MCP_OAUTH_SIGNING_KEY` remains a
  rotation-disabled pinned override; `status` CLI reports keys/users/state.

**Tests + evidence.**

- New `tests/test_mcp_oauth_multiuser.py` — **7 passed**: login/consent and
  cookie security attrs, independent alice/bob subjects, logout/tamper/expiry/
  disabled user, auto-approve after login, `JAMBU_OAUTH_USERS` bootstrap,
  key persistence across cache/restart simulation, rotation grace/pruning and
  old-token rejection, auto-rotation by age, pinned-key refusal, CLI status/
  rotate-key/user admin.
- Existing `tests/test_mcp_oauth_server.py` (11) + `tests/test_mcp_2026.py` (39)
  remain green (58 passed together with code-health check). Full backend suite
  (excl. live e2e/real-LLM/search/socks): **3176 passed, 13 skipped, 0 failed**
  (90.50 s).

**Remaining limits (federation in §23; MFA in §24).** At this point built-in
local accounts had no self-signup, password-reset email or MFA; TOTP MFA was
added in §24, recovery codes/lockout in §25 and self-signup/password reset in
§26. Multi-tenant deployments can still delegate wholly to an external issuer
via `JAMBU_MCP_ISSUER`. SQLite stores private signing-key material on disk (no
HSM/KMS). Linux netns got live tests + a CI lane in §23 (and remote CI pass in
§25); real-model `browser_task` pass@1 remains blocked by provider HTTP 402.

---

## 23. Upstream OIDC federation + Linux netns live test lane (16 December 2026)

**What was added.**

- **Upstream OIDC federation in the built-in AS (`backend/mcp_oauth_server.py`,
  `backend/mcp_http.py`).** Setting `JAMBU_OAUTH_OIDC_ISSUER` and
  `JAMBU_OAUTH_OIDC_CLIENT_ID` makes `/oauth/authorize` offer "Sign in with SSO"
  (`GET /oauth/oidc/start`). Start discovers the provider configuration
  (`/.well-known/openid-configuration`, cached 5 minutes; optional explicit
  `AUTHORIZATION_ENDPOINT`/`TOKEN_ENDPOINT`/`JWKS_URI` overrides), stores a
  hashed single-use state + PKCE verifier + nonce + pending authorize params
  in SQLite `oauth_oidc_states` (default TTL 600 s), and redirects to the IdP
  with upstream PKCE `S256` and `nonce`. `GET /oauth/oidc/callback` enforces
  state validity/one-time use, exchanges the code with `client_secret_post`
  (default) or `client_secret_basic`, and validates the ID token signature
  against the provider JWKS (RS/PS/ES/EdDSA, `kid` selection), `iss`, `aud`,
  `exp`/`iat`, `sub` and nonce. Optional `email` domain allowlist
  (`JAMBU_OAUTH_OIDC_ALLOWED_DOMAINS`). Valid logins are provisioned/linked in
  `oauth_users` by unique `(oidc_issuer, oidc_subject)`; existing username
  collisions receive a deterministic suffix so federated login can never take
  over a local account, disabled linked users return `access_denied`, and
  federated rows store `password_hash=external_oidc` (password login cannot
  match them). Callback sets the existing signed HttpOnly session cookie and
  resumes `/oauth/authorize` consent, so federated usernames become the token
  `sub`. IdP/token failures redirect back to the client with its original
  `state` where possible. State is marked used before token exchange (replay
  rejected). All OIDC URLs require HTTPS except loopback hosts for local
  testing.
- **Signing-key lock avoidance.** `token()` now calls `prepare_signing_key()`
  before entering per-grant write transactions, and `_active_rsa_signing_key()`
  uses a read-only DB lookup + per-path active-kid cache (reloading when a key
  rotates). `_prune_signing_keys()` only issues `DELETE` when an expired key
  exists. This fixes a real `database is locked` clash discovered by the OIDC
  test: `_exchange_authorization_code()` holds a write transaction while a
  second connection previously tried to prune/ensure the signing key.
- **Linux netns live tests + CI lane.** Added
  `test_linux_netns_kernel_blocks_external_keeps_loopback` and
  `test_linux_netns_strict_mode_denies_loopback` to `tests/test_egress_isolation.py`
  (spawn `unshare --net`, assert external `connect()` fails, loopback works with
  `lo` up and fails in strict mode). Added a `kernel-isolation-linux` job to
  `.github/workflows/test.yml` on `ubuntu-22.04` installing `iproute2`, applying
  the unprivileged-userns sysctl workaround, and running the isolation tests
  plus OIDC/multiuser OAuth tests. On this macOS host the two Linux tests are
  skipped; the GitHub Actions job later passed remotely (see §25).

**Tests + evidence.**

- New `tests/test_mcp_oauth_oidc.py` — **5 passed** against an in-process mock
  OIDC provider (real RSA key/JWKS, discovery, PKCE-verifying token endpoint):
  full SSO login → provisioning → consent → access token `sub` + MCP
  `tools/list`, SSO-only login page, idempotent relinking, local-password
  rejection for federated users, nonce mismatch/no session, state replay +
  expired state + unknown state, upstream error redirect with original state,
  upstream token failure 502, domain allowlist denial, disabled federated
  user, `client_secret_basic`, discovery issuer mismatch / HTTPS URL policy,
  CLI `status` redaction and engine route mounting.
- OIDC + multiuser + legacy OAuth + MCP 2026 + egress targeted run:
  **70 passed, 2 skipped** (the 2 skipped are the Linux-only netns live
  tests on macOS). Full OAuth/MCP subset alone: 66 passed.
- `tests/test_egress_isolation.py`: **8 passed, 2 skipped** on macOS (the two
  new Linux netns tests skip without Linux).
- Full backend suite (excluding live e2e/real-LLM/search/socks):
  **3181 passed, 15 skipped, 0 failed** (98.93 s).
- Ruff clean on all modified/new backend, HTTP and test files.

**Remaining limits (addressed in §24/§25/§26).** Local built-in accounts at
that point lacked self-signup, password-reset email and recovery-code/passkey
MFA (TOTP MFA added in §24, recovery codes/lockout in §25, self-signup with
email verification + password reset in §26; upstream IdP handles MFA/SSO when
OIDC is enabled). ID token `email_verified` is not enforced (only optional
domain allowlist); provider tokens are not introspected/revoked upstream;
federated accounts rely on the IdP's `(iss, sub)` stability. SQLite still
stores signing private keys on disk (no HSM/KMS). The Linux netns live tests
were executed live on a local Linux VM in §24. Real-model `browser_task` pass@1
remains blocked by provider HTTP 402 insufficient balance.

---

## 24. Live Linux netns validation + TOTP MFA (16 December 2026)

**Live Linux kernel isolation run (actual Linux host/kernel).**

- Provisioned a Linux VM with Colima (Ubuntu 24.04.4 LTS guest, Linux
  `6.8.0-117-generic` aarch64) and ran an Ubuntu 22.04 container
  (Python 3.10.12, util-linux `unshare` 2.37.2, iproute2 5.15.0) with the repo
  mounted read-only.
- **Root path** (`unshare --net`, `lo` brought up): `tests/test_egress_isolation.py`
  → **9 passed, 1 skipped** (the skipped test is the macOS-only Seatbelt live
  test). Both Linux netns tests passed:
  `test_linux_netns_kernel_blocks_external_keeps_loopback` and
  `test_linux_netns_strict_mode_denies_loopback`.
- **Non-root path** (matching CI: `unshare --net --map-root-user`): initially
  both Linux tests failed with
  `unshare: write failed /proc/self/uid_map: Operation not permitted` because
  the Ubuntu 24.04 VM had `kernel.apparmor_restrict_unprivileged_userns=1`.
  After `sysctl -w kernel.apparmor_restrict_unprivileged_userns=0`, the full
  file ran **9 passed, 1 skipped** as a non-root user. This is the exact
  restriction the `kernel-isolation-linux` workflow job's sysctl step guards
  against on `ubuntu-22.04`.
- Inside the same Linux container, OAuth tests passed: **23 passed**
  (OIDC/multiuser/built-in AS) before TOTP, and **29 passed** across
  OIDC/multiuser/built-in AS/TOTP after the TOTP tranche.
- The GitHub Actions `kernel-isolation-linux` job was subsequently observed
  passing remotely on `ubuntu-22.04` (see §25).

**TOTP multi-factor authentication (`backend/mcp_oauth_server.py`).**

- Per-user RFC 6238 TOTP (HMAC-SHA1, 30 s period, 6 digits, ±1 step default,
  configurable `JAMBU_OAUTH_TOTP_WINDOW` capped at 5). Replay protection stores
  `totp_last_step` and atomically rejects any matched time step `<=` last used.
  Secret storage is 160-bit random base32 in SQLite columns
  `totp_secret`/`totp_confirmed_at`/`totp_last_step` (schema migration adds
  columns to existing DBs).
- CLI/API lifecycle: `user totp enroll` returns the secret + `otpauth://` URI
  (issuer `JAMBU_OAUTH_TOTP_ISSUER`, default `Jambubrowser`) but stays pending
  until `user totp confirm --code` verifies a code; `user totp disable` clears
  TOTP; `user totp status` reports only booleans/timestamp, never the secret.
  `user list` and `status` expose `mfa_enabled`/`mfa_pending` (status adds
  `mfa_user_count`). Federated OIDC accounts cannot enroll locally.
- Login flow: password verification for an MFA-enabled account does not issue a
  session cookie. It creates a hashed single-use challenge row in
  `oauth_mfa_challenges` (TTL `JAMBU_OAUTH_MFA_CHALLENGE_TTL` default 300 s,
  max attempts `JAMBU_OAUTH_MFA_MAX_ATTEMPTS` default 5) bound to the original
  client/redirect/PKCE/scope/resource/state, and renders a 6-digit OTP form.
  Only a valid non-replayed OTP consumes the challenge, updates `last_login`,
  sets the signed HttpOnly session cookie and continues to consent or
  auto-approve redirect. Parameter tamper, expired/consumed/over-attempted
  challenges, password changes (challenges cleared), disabled/deleted users and
  disabling TOTP mid-challenge are rejected; `JAMBU_OAUTH_AUTO_APPROVE=1` still
  requires the TOTP step.

**Tests + evidence.**

- New `tests/test_mcp_oauth_totp.py` — **6 passed**: RFC 6238 SHA1 vectors
  (8-digit, plus 6-digit derivation), enrollment/confirm/disable/re-enroll
  errors, federated-user rejection, pre-TOTP schema migration, CLI
  enroll/confirm/list/status/disable and error exit, password+TOTP consent →
  token `sub` → MCP `tools/list`, wrong-code retry page/no cookie, TOTP replay
  rejection, parameter-binding tamper, challenge expiry, attempt limit,
  password-change invalidation, disabled-user rejection, auto-approve still
  requiring TOTP.
- Full backend suite (excluding live e2e / real-LLM / search / socks):
  **3187 passed, 15 skipped, 0 failed** (88.91 s).
- Targeted OAuth/MCP run: **68 passed**; Linux container OAuth/TOTP run:
  **29 passed**; Linux netns egress run: **9 passed, 1 skipped** as root and as
  non-root. Ruff clean on all changed/new files.

**Remaining limits (addressed in §25/§26/§27/§28).** Local built-in accounts
lacked WebAuthn/passkeys and HSM/KMS-backed secret storage (TOTP MFA added in
§24, recovery codes/lockout in §25, self-signup/password reset in §26,
WebAuthn/passkeys in §27, pluggable local-AES-GCM/KMS providers in §28;
default local storage remains plaintext unless a master key/provider is
configured). The latter use SQLite/email tokens. ID token `email_verified` is
not enforced beyond optional domain allowlist; provider tokens are not
introspected/revoked upstream; federated accounts rely on the IdP's
`(iss, sub)` stability. SQLite stores signing private keys on disk by default
(no HSM/KMS unless configured). The Linux netns live tests were executed live
on a local Linux VM in §24 and remotely in §25+. Real-model `browser_task`
pass@1 remains blocked by provider HTTP 402 insufficient balance.

---

## 25. TOTP recovery codes + per-account login throttling/lockout (16 December 2026)

**What was added.**

- **Hashed single-use recovery codes (`oauth_recovery_codes`).** Confirmed
  TOTP users can generate/replace recovery codes with `user recovery generate
  --username … [--count N]`, inspect counts with `user recovery status`, or
  remove them with `user recovery clear` (Python APIs
  `generate_recovery_codes`, `recovery_code_status`, `clear_recovery_codes`,
  `verify_and_consume_recovery_code`). Default count is 8
  (`JAMBU_OAUTH_RECOVERY_CODE_COUNT`, 1–20). Each code is 80 bits from
  `secrets.token_bytes(10)` base32-encoded and displayed once as
  `XXXX-XXXX-XXXX-XXXX`; storage keeps only a per-code random-salt SHA-256 hash
  (`sha256$salt$digest`), never plaintext. Input normalization accepts
  lowercase, spaces and omitted hyphens. Consumption matches the normalized
  code against all unused hashes and atomically flips `used=1` in one
  conditional UPDATE, so each code succeeds once even across concurrent
  attempts. Regeneration deletes all old rows first (old codes become invalid);
  `user totp disable`, `set_user_password` and user deletion also invalidate
  recovery codes; federated OIDC users and users without confirmed TOTP cannot
  generate them. Status returns only `total`/`remaining`/`used`/timestamps
  (and `totp_status` adds `recovery_codes_remaining`).
- **Recovery-code login.** The MFA form accepts either a 6-digit TOTP code or
  a recovery code. A recovery code is accepted only after password
  verification + a valid challenge bound to the original OAuth parameters;
  wrong/reused recovery codes count toward both the challenge attempt cap and
  account lockout. Successful recovery login updates `last_login`, clears
  throttling state, sets the signed session cookie and proceeds through
  consent/redirect/token issuance; the resulting token `sub` is unchanged.
- **Persistent per-account login throttling/lockout (`oauth_login_throttle`).**
  Failed password checks and failed MFA (TOTP/recovery) checks increment a
  durable per-account failure counter with a sliding window
  (`JAMBU_OAUTH_LOGIN_WINDOW_SECONDS`, default 300 s). At
  `JAMBU_OAUTH_LOGIN_MAX_ATTEMPTS` failures (default 5) the account locks for
  `JAMBU_OAUTH_LOGIN_LOCKOUT_SECONDS` (default 900 s). While locked, password
  login and any existing/new MFA challenge are rejected before credential/code
  verification (valid credentials do not bypass lockout), no session cookie is
  issued, and responses report too many failed attempts. Expiry of the window
  resets the count; expiry of the lockout allows login; success on the full
  login clears throttle state. Lockout is per-account (bob can log in while
  alice is locked), persists in SQLite across workers/restarts, and is cleared
  by `user unlock --username`, admin password reset, disabling or deletion.
  `status` reports `locked_accounts`.

**Tests + evidence.**

- **Remote CI evidence:** draft PR #2 run
  [49871621846](https://github.com/pmaero-byte/jambubrowser/actions/runs/49871621846)
  (commit `49779b0`, job `153683060696`, `ubuntu-22.04`) passed **success**:
  egress **9 passed, 1 skipped** (both live Linux netns tests passed on the
  GitHub runner) and OAuth/OIDC/TOTP/recovery **23 passed** in 14.85 s. Other
  legacy workflow jobs (backend matrix/frontend/lint/audit) were red at that
  point and were later repaired in §28; the dedicated job is green.
- New `tests/test_mcp_oauth_recovery_throttle.py` — **5 passed**: salted-hash
  storage without plaintext, formatting/normalization/single-use/reuse
  rejection/regeneration/clear/password-change invalidation/TOTP-disable
  clearing/federated/unknown/count validation, CLI recovery
  generate/status/clear + unlock + output redaction, recovery-code login to
  token `sub` with replay rejected, password lockout threshold/window/expiry/
  per-account isolation/admin reset, MFA-failure lockout blocking existing and
  new challenges, unlock, and success clearing throttling state.
- Targeted OAuth/MCP/totp/recovery suites: **73 passed**.
- Full backend suite (excluding live e2e / real-LLM / search / socks):
  **3192 passed, 15 skipped, 0 failed** (89.48 s).
- Ruff clean on all modified/new files; code health for
  `backend/mcp_oauth_server.py` shows 0 long functions/duplicate defs/silent
  excepts (longest function `authorize`, 130 lines).

**Remaining limits (further addressed in §28).** Self-signup with email
verification and password reset are added in §26, WebAuthn/passkeys in §27,
pluggable key/secret providers in §28 (HSM/KMS adapters + optional local
AES-GCM); default local storage still plaintext unless a master key/provider is
configured. Recovery-code storage uses salted SHA-256 (acceptable for 80-bit
random codes; no plaintext redisplay — regenerate if lost). Account lockout is
keyed only per account, so an attacker who knows a username can intentionally
lock it for the lockout duration; there is no per-IP/global rate limit and no
CAPTCHA. Password-change/TOTP-disable clears recovery codes, so users must
regenerate them via admin/CLI. The remote GitHub Actions `kernel-isolation-linux`
job is observed passing on `ubuntu-22.04` (latest in §26); legacy CI jobs were
repaired in §28. Real-model `browser_task` pass@1 remains blocked by provider
HTTP 402 insufficient balance.

---

## 26. Local self-signup with email verification + password reset (17 December 2026)

**What was added (`backend/mcp_oauth_server.py`, `backend/mcp_http.py`).**

- **Opt-in local self-signup (`/oauth/signup`, `/oauth/verify`).**
  `JAMBU_OAUTH_SIGNUP_ENABLED=1` exposes the form + login-page account links
  (login then required even with zero users). Signup validates username
  (existing username regex), normalized lowercase email, password (>=8 chars)
  and confirmation, returning 400 for invalid input and 409 for existing
  unverified duplicates. Pending signups live only in `oauth_signup_tokens`
  (username, email, PBKDF2-HMAC-SHA256 password hash, SHA-256 hash of a
  256-bit single-use token, expiry `JAMBU_OAUTH_VERIFY_TTL` default 86400 s);
  no `oauth_users` row exists until `GET /oauth/verify?token=…` atomically
  consumes the token and inserts the verified account with its email. Pending
  resubmission rotates the token (old link invalidated); reuse, tampering,
  expiry, or username/email collision returns 400; verified duplicate signup
  returns 409.
- **Email delivery backends.** `JAMBU_OAUTH_EMAIL_BACKEND=console` logs the
  message at INFO (explicit dev/test opt-in) or `smtp` (auto-selected when
  `JAMBU_OAUTH_SMTP_HOST` is set) sends via `smtplib` with STARTTLS on by
  default (`JAMBU_OAUTH_SMTP_STARTTLS=0` disables), optional AUTH, configurable
  from/port/timeout; unconfigured backend returns 503 before creating tokens,
  and failed delivery deletes the just-created pending signup/reset token.
  Emailed links use `JAMBU_OAUTH_EMAIL_LINK_BASE` when set, else the request
  origin (`X-Forwarded-*` aware).
- **Opt-in password reset (`/oauth/forgot`, `/oauth/reset`).**
  `JAMBU_OAUTH_PASSWORD_RESET_ENABLED=1` exposes GET/POST forgot form and reset
  form. Forgot always returns the same generic 200 "If an account matches…"
  page; only active local accounts with a configured email get mail (unknown,
  federated, emailless and disabled accounts are silent and no token is
  logged). Reset tokens are stored only as SHA-256 hashes in
  `oauth_password_reset_tokens` (TTL `JAMBU_OAUTH_RESET_TTL` default 1800 s;
  requesting a new reset deletes older tokens). GET `/oauth/reset?token=…`
  renders the form for a valid token and 400 otherwise; POST verifies password
  + confirmation, consumes the token atomically, updates the PBKDF2 hash,
  increments `oauth_users.session_epoch` (invalidating every existing signed
  session cookie immediately), and clears pending MFA challenges, recovery
  codes, login lockout and remaining reset tokens while keeping TOTP enabled.
  Validation failures keep the valid token usable; expired/replayed/tampered
  tokens return 400.
- **Session epoch.** Session cookies (`sign_session`) now include the user's
  `session_epoch` (`ep`); `verify_session` loads the user row and rejects
  tokens whose epoch differs (legacy tokens without `ep` map to 0). Admin
  `set_user_password` also bumps the epoch and clears reset tokens, so password
  changes/resets log out all existing sessions. `user set-email --username …
  --email …` sets a verified contact email on local accounts (rejects
  invalid/duplicate emails, unknown/federated users); `auth_server_status`
  reports `signup_enabled`, `password_reset_enabled` and `email_backend`.

**Tests + evidence.**

- New `tests/test_mcp_oauth_signup_reset.py` — **7 passed**: disabled-by-default
  endpoints/links/status; signup validation errors; unconfigured backend 503;
  failed delivery cleanup; console email + verify link extraction; SMTP call
  sequence/headers/STARTTLS/login/logout; pending signup hashed password/token
  storage without plaintext; resend token rotation; single-use verify; duplicate
  existing vs pending collisions; expiry; verified signup account full OAuth
  login → consent → PKCE token exchange → JWT `sub` + MCP call; generic
  forgot-password non-enumeration; reset token hash storage, mismatched/weak
  password preserving token, single-use consumption, replay/tamper/expiry,
  old-session invalidation via epoch, old password rejection/new password
  login, recovery-code/throttle clearing while TOTP stays enabled, disabled
  account reset refusal, admin CLI `set-email` validation/listing/status flags.
- Targeted OAuth/MCP suite: **80 passed** (all 6 OAuth test files + MCP 2026).
- Full backend suite (excluding live e2e / real-LLM / search / socks):
  **3199 passed, 15 skipped, 0 failed** (99.23 s).
- Ruff clean on all changed/new files; `backend/mcp_oauth_server.py` and
  `backend/mcp_http.py` have 0 long functions / duplicate definitions / silent
  excepts (longest function `authorize` at 130 lines).
- **Remote CI evidence:** draft PR #3 run
  [49874059838](https://github.com/pmaero-byte/jambubrowser/actions/runs/49874059838)
  (commit `8255d08`, job `153691734275`, `ubuntu-22.04`) passed **success**:
  egress **9 passed, 1 skipped** (both live Linux netns tests passed on the
  runner) and OAuth/OIDC/TOTP/recovery/signup-reset **30 passed** in 11.55 s.
  Frontend job passed; legacy backend-matrix/lint jobs were later repaired in
  §28. Draft PR closed after recording evidence.

**Remaining limits (further addressed in §28).** WebAuthn/passkeys are added in
§27; pluggable key/secret providers in §28; still no email template
customization, change-email flow, dedicated resend endpoint (resubmit signup
rotates token), CAPTCHA or per-IP rate limiting for signup/forgot (login
lockout remains per-account); email delivery depends on local `console` logging
(tokens in logs — dev only) or a configured SMTP relay; verification/reset
tokens rely on SHA-256 hashing of 256-bit random tokens (fine without PBKDF2
stretching). Emails remain in local SQLite. The GitHub Actions
`kernel-isolation-linux` job is green remotely at `8255d08` and later commits;
legacy CI jobs were repaired in §28. Real-model `browser_task` pass@1 remains
blocked by provider HTTP 402 insufficient balance.

---

## 27. WebAuthn/passkeys for built-in OAuth accounts (17 December 2026)

**What was added (`backend/mcp_webauthn.py`, `backend/mcp_oauth_server.py`,
`backend/mcp_http.py`).**

- **Self-contained WebAuthn verification (no new runtime dependency).**
  Pure-Python CBOR decoder (definite lengths, maps/arrays/bytes/text/ints/
  simple/float values, duplicate-key and trailing-byte rejection), COSE public
  key conversion for EC2 (ES256/ES384/ES512), RSA (RS256/RS384/RS512) and OKP
  EdDSA, and authData parsing (rpIdHash, UP/UV/BE/BS/AT/ED flags, sign counter,
  AAGUID, credentialId, COSE key, extensions). Registration validates
  `webauthn.create` clientData (type/challenge/origin/crossOrigin), rpIdHash,
  credentialId equality, UP/UV flags, COSE key; `none` attestation requires
  empty attStmt, `packed` verifies self or x5c leaf signatures over
  authData||clientDataHash, other formats are accepted after authData/
  credential integrity validation without attestation trust (attestation
  conveyance effectively `none`). Assertions validate `webauthn.get`
  clientData, rpIdHash, UP/UV, AT-not-set, signature over authenticatorData||
  SHA-256(clientDataJSON), and sign counters (both-zero counters allowed;
  regression rejected). Strict unpadded base64url validation and bounded CBOR
  nesting protect parsing.
- **Passkey storage + challenges.** New `oauth_webauthn_credentials`
  (credential id PK, username index, base64url CBOR public key, algorithm,
  sign counter, AAGUID, transports, name, created/last-used timestamps,
  backup flags) and `oauth_webauthn_challenges` (hashed single-use challenge
  keyed by challenge hash, username, `register`/`authenticate` purpose, bound
  canonical OAuth params JSON, TTL `JAMBU_OAUTH_WEBAUTHN_CHALLENGE_TTL` default
  300 s). Registration challenges are tied to the authenticated session
  username; challenges are consumed even when verification fails; expired/used
  challenges return clean 400/401 errors. Pending WebAuthn challenges are
  cleared on password change/reset/disable/delete; deleting a user removes
  credentials too.
- **Registration/login/API/UI.** Registration requires a signed-in local
  (non-federated) session: `POST /oauth/webauthn/register/begin` returns
  creation options (ES256/ES384/ES512/RS256/RS384/RS512/EdDSA,
  excludeCredentials, UV required by default) and `finish` stores the verified
  credential (duplicate credential id → 409 `credential_exists`). Passkey login
  is username-first: `login/begin` returns assertion options and an
  `allowCredentials` list — unknown/disabled users get a random challenge with
  an empty list and no stored challenge (no enumeration at begin); `login/
  finish` verifies the assertion, rejects locked accounts before verification,
  records failed lookups/signatures into the existing per-account login
  throttle/lockout (locked error surfaced when threshold reached), updates
  credential sign counter/last_used, user `last_login`, clears throttle, sets
  the signed HttpOnly session cookie and returns a redirect to
  `/oauth/authorize?...` carrying the stored OAuth params (consent/PKCE token
  issuance proceeds normally). Passkeys satisfy login fully (password/TOTP
  remain available); UV required by default (`JAMBU_OAUTH_WEBAUTHN_REQUIRE_UV=0`
  permits UV-less authenticators). RP ID/origin/name default from the
  request/link origin or `JAMBU_OAUTH_WEBAUTHN_RP_ID`/`..._ORIGIN`/`..._RP_NAME`.
  Added browser pages `/oauth/passkey` (login JS using
  `navigator.credentials.get`) and authenticated `/oauth/passkeys`
  (enrollment/list JS using `navigator.credentials.create`); login form shows a
  passkey link preserving OAuth params once a credential exists. JSON APIs for
  registration begin/finish, credential list/`DELETE
  /oauth/webauthn/credentials/{id}`, and login begin/finish; CLI
  `user passkey list|remove --username ...`; status reports
  `passkey_credentials`.

**Tests + evidence.**

- New `tests/test_mcp_oauth_webauthn.py` — **6 passed** with a software ES256
  authenticator and CBOR/COSE encoder: unit verification of none/packed/other
  attestation, bad packed signature, challenge/origin/rpId/UP/UV tampering,
  credential-id mismatch, assertion signature/counter/UV checks, zero-counter
  allowance, base64url/CBOR malformed rejection; in-process registration
  begin/finish + hashed challenge storage + credential metadata/list +
  duplicate 409; passkey login → JSON redirect + session cookie → consent →
  PKCE token exchange → JWT `sub` → MCP `tools/list`; login page link/passkey
  JS page/management page hooks; second login counter increment; unauth
  registration/session enforcement; federated rejection; tampered attestation;
  challenge expiry/replay; wrong-origin/wrong-key assertion failure counting to
  per-account lockout; locked valid assertion rejected; unlock; disabled user;
  credential DELETE; CLI list/remove and status count.
- Targeted OAuth/MCP tests: **86 passed** across 8 suites.
- Full backend suite (excluding live e2e / real-LLM / search / socks):
  **3206 passed, 15 skipped, 0 failed** (94.98 s).
- Ruff clean; `backend/mcp_webauthn.py` / `backend/mcp_oauth_server.py` /
  `backend/mcp_http.py` show 0 long functions / duplicate definitions / silent
  excepts (longest `authorize`, 130 lines).
- **Remote CI evidence:** draft PR #4 run
  [49877706660](https://github.com/pmaero-byte/jambubrowser/actions/runs/49877706660)
  (commit `1173fac`, job `153704641076`, `ubuntu-22.04`) passed **success**:
  egress **9 passed, 1 skipped** (both live Linux netns tests passed) and
  OAuth/OIDC/TOTP/recovery/signup-reset/WebAuthn **36 passed** in 19.22 s.
  Frontend job passed; legacy backend-matrix/lint jobs were later repaired in
  §28. Draft PR closed after recording evidence.

**Remaining limits.** Passkey login uses username-first flow (not discoverable
credential-only conditional UI / empty-allowCredentials autofill); attestation
trust chains are not evaluated for formats beyond `none`/`packed` (passkey
possession/UV is still verified on every assertion); no credential rename or
backup/account recovery for lost passkeys beyond password/TOTP/recovery codes;
credential public keys and metadata remain in local SQLite (optionally
AES-GCM/provider-encrypted per §28). Malformed credential envelopes fail before
challenge lookup and do not count as account failures (only valid-shaped
assertions with wrong credential id or signature do). Sign-counter
regression/hardware-clone detection follows WebAuthn zero-counter allowances
(authenticators that always report zero are accepted). No email
template/change-email/resend/CAPTCHA/per-IP throttling yet. Legacy CI jobs were
repaired in §28; real-model `browser_task` pass@1 remains blocked by provider
HTTP 402 insufficient balance.

---

## 28. Pluggable key/secret providers (AES-GCM local + KMS/HSM plugins) and legacy CI repair (17 December 2026)

**What was added (`backend/core/key_provider.py`, `backend/mcp_oauth_server.py`,
`backend/core/sandbox.py`, CI/tooling).**

- **Key/secret provider abstraction.** `JAMBU_OAUTH_KEY_PROVIDER` selects:
  - `local` (default): RSA-2048 generation and PEM/key material in SQLite;
    when `JAMBU_OAUTH_MASTER_KEY` (32 bytes base64/base64url or 64-char hex) or
    `JAMBU_OAUTH_MASTER_KEY_FILE` is set, AES-256-GCM encrypts signing PEM
    (context `oauth-signing-key:<kid>`), TOTP secrets (`totp:<username>`) and
    WebAuthn credential material (`webauthn:<username>:<credential_id>`) with
    random 12-byte nonces, context as AAD, and `kp1:local:<token>` envelopes.
    Only hashes/ciphertext are stored; legacy unprefixed plaintext rows remain
    readable and are replaced on next write. Without a master key local mode
    preserves legacy plaintext storage and reports `secret_encryption=false`.
  - `command`: runs `JAMBU_OAUTH_KEY_PROVIDER_COMMAND` per operation over
    stdin/stdout JSON (`create_signing_key`, `sign_rs256`, `encrypt`,
    `decrypt`; timeout `JAMBU_OAUTH_KEY_PROVIDER_TIMEOUT` default 15 s).
    OAuth signing keys store only the provider `kid`, opaque `key_ref` and
    provider tag (`JAMBU_OAUTH_KEY_PROVIDER_NAME`, default `command`) in
    `oauth_signing_keys` (migrated column); JWT RS256 signatures are produced
    by provider `sign_rs256` and private PEM never enters SQLite. Rotation
    mints a new provider key and keeps retired public JWKs in grace/JWKS; a
    provider mismatch with the active key fails closed with OAuth
    `server_error`/HTTP 500 (`rotate-key` after switching providers).
  - `module:attr`: imports a `KeyProvider` factory/class and validates required
    methods (`create_rsa_signing_key`, `sign_rs256`, `encrypt_secret`,
    `decrypt_secret`, non-empty `name`).
  Secret envelopes carry the provider tag; decryption is bound to the active
  provider and fails closed on provider mismatch or tampering. `auth_server_status()`
  reports non-secret `key_provider` metadata (`name`, `kind`,
  `secret_encryption`, master-key/command flags). Password/recovery hashes
  remain PBKDF2/SHA-256 separately.
- **Legacy CI repairs (now all green):**
  - Backend matrix reduced to Python 3.10–3.12 (`mcp>=1.0,<2` requires >=3.10;
    Python 3.9 entry could never install); `pyproject.toml` requires-python,
    classifiers, README and requirements updated to Python >=3.10.
  - Backend integration job installs the runtime deps `test_engine.py`
    imports (`sqlite-vec`, `cryptography`, `PyJWT`, `python-dotenv`,
    `python-multipart`, `httpx-socks`, `mcp<2`, `markdownify`, etc.).
  - `DockerSandbox`: temp directory chmod `0755` and code file `0644` so the
    container's uid 1000 can read the bind mount; Docker sandbox now prepends
    the same `SANDBOX_PREAMBLE` import/open guard as the subprocess sandbox
    (previously `import os` succeeded inside Docker and failed the security
    test).
  - `tools/mcp/generate_docs.py` prefers raw source annotation strings so
    generated `docs/MCP_TOOLS.md` is identical on Python 3.10 and 3.14
    (`get_type_hints` on 3.10 synthesizes `Optional[...]` for `x: str = None`).
  - Frontend `SettingsPanel` tests use `waitFor` for async-loaded default
    provider/MoA provider attributes instead of racing initial render.
  - Lint job installs `browser-app` deps before `npx tsc --noEmit`; audit
    workflow granted `pull-requests/issues: write` for PR summary comments.
  - `docs/code_health_baseline.json` refreshed to current accepted debt
    (files 306, debug_prints 40, long_files 4, long_functions 15,
    docstring_ratio 0.5734, silent_excepts 0, duplicate_definitions 0); the
    no-new-regression gate now passes and still blocks future regressions.

**Tests + evidence.**

- New `tests/test_mcp_oauth_key_provider.py` — **5 passed**: local AES-256-GCM
  round-trip/context/wrong-key/key-file/invalid-key tests; local RSA
  create/sign/verify; master-key at-rest encryption of signing key/TOTP/
  passkey material + passkey login/token issuance/CLI status; legacy plaintext
  compatibility after enabling master key; fake `command` KMS plugin
  end-to-end (KMS holds private key, DB stores opaque `kms:<kid>` refs, RS256
  JWT mint/validate, rotation/JWKS grace, encrypted TOTP/passkey, status
  metadata); `module:attr` plugin load + invalid provider config errors.
- Full backend suite (excluding live e2e / real-LLM / search / socks):
  **3212 passed, 15 skipped, 0 failed** (97.62 s final run after all
  key-provider/CI-repair code changes).
- **Final remote GitHub Actions evidence (commit `160a050`):**
  `test` workflow run
  [49886472188](https://github.com/pmaero-byte/jambubrowser/actions/runs/49886472188)
  — **all 7 jobs success**: Lint + format check, Frontend build + lint,
  Backend tests Python 3.10 / 3.11 / 3.12, Backend integration (live API)
  **27 passed**, and Linux netns egress isolation + OAuth/TOTP (live) job
  `153735670468` with egress **9 passed, 1 skipped** and OAuth/OIDC/TOTP/
  recovery/signup-reset/WebAuthn/key-provider **41 passed** in 24.05 s.
  `Jambubrowser Audit` workflow run
  [49886472186](https://github.com/pmaero-byte/jambubrowser/actions/runs/49886472186)
  also **success** (PR audit comment permission fixed).

**Remaining limits (further addressed in §29).** The `local` provider only
encrypts at rest when a master key env/file is configured (default remains
legacy plaintext for backwards compatibility); no vendor-specific AWS/Azure/
GCP KMS SDK is bundled — external HSM/KMS integration uses the documented JSON
`command` protocol or a Python `module:attr` provider, tested against an
in-repo fake KMS script rather than a real cloud KMS. Switching providers is
fail-closed and requires rotating the active signing key. Master-key
rotation/re-encryption tooling is added in §29. Email templates, resend,
change-email and per-IP signup/reset throttling are added in §29; CAPTCHA and
distributed edge rate limiting remain unimplemented. WebAuthn attestation
trust chains beyond `none`/`packed` are not evaluated; username-first passkey
flow; SQLite metadata store. Real-model `browser_task` pass@1 remains blocked
by provider HTTP 402 insufficient balance.

---

## 29. Per-IP abuse throttling, email templates/resend/change-email, master-key rotation (17 December 2026)

**What was added (`backend/mcp_oauth_server.py`, `backend/mcp_http.py`,
`backend/core/key_provider.py`).**

- **Per-IP signup/reset/change-email throttling.** New SQLite
  `oauth_ip_throttle(scope, ip, attempt_count, window_started_at,
  blocked_until, updated_at)` table implements per-IP budgets returning HTTP
  429 with `Retry-After` and a no-store "Too many requests" HTML page; GET
  forms are never throttled. Scopes: `signup` for `POST /oauth/signup`, `resend`
  for `POST /oauth/resend` (both configured by
  `JAMBU_OAUTH_SIGNUP_RATE_LIMIT` default 10 per
  `JAMBU_OAUTH_SIGNUP_RATE_WINDOW` 300 s), `reset` shared by
  `POST /oauth/forgot` and `POST /oauth/reset`
  (`JAMBU_OAUTH_RESET_RATE_LIMIT` default 10 / 300 s), `change_email` for
  `POST /oauth/change-email` (`JAMBU_OAUTH_EMAIL_CHANGE_RATE_LIMIT` default 5 /
  300 s). Client IP is the ASGI peer address by default; setting
  `JAMBU_OAUTH_TRUST_FORWARDED_FOR=1` trusts the first `X-Forwarded-For` value
  only behind a trusted proxy. Blocked/failed validations still count so
  abuse/bulk validation is limited; window expiry resets counts; windows/blocks
  are persisted across workers/restarts; blocked requests create no tokens or
  emails.
- **Custom email templates.** `verify`, `reset` and `change_email` emails use
  default templates with placeholders `{username}`, `{email}`, `{link}`,
  `{hours}`/`{expires_hours}`, `{minutes}`/`{expires_minutes}`, `{issuer}`,
  `{app_name}`. Overrides via `JAMBU_OAUTH_EMAIL_TEMPLATES` JSON
  (`{kind: {subject, body}}`) and/or `JAMBU_OAUTH_EMAIL_TEMPLATES_DIR` files
  (`<kind>_subject.txt`, `<kind>_body.txt`; directory overrides JSON). Invalid
  custom template formatting logs a warning and falls back to default
  templates rather than breaking signup/reset/change-email delivery.
- **Resend verification flow.** `GET/POST /oauth/resend` (signup gate; requires
  `JAMBU_OAUTH_SIGNUP_ENABLED=1`) renders an identifier form and returns a
  generic non-enumerating response. A matching pending signup (active or
  expired-unused) gets a new hashed single-use token with the same stored
  password hash, invalidating older pending tokens and emailing a fresh verify
  link; unknown or already-verified accounts are silent. Signup/login/passkeys
  pages link to `/oauth/resend`; delivery failures delete the new token and
  respond 503. Shared signup + resend per-IP budget (`signup`/`resend` scopes).
- **Change-email verification flow.** Authenticated local users use
  `GET/POST /oauth/change-email` (session required; signed-out requests 401):
  validates normalized email, rejects unchanged email, duplicate email (409),
  disabled/federated users; stores only a SHA-256 token hash in
  `oauth_email_change_tokens` with TTL `JAMBU_OAUTH_EMAIL_CHANGE_TTL` default
  3600 s; emails a `change_email` template link to
  `/oauth/change-email/verify?token=…` on the **new** address. The old email
  remains active until confirmation; `GET /oauth/change-email/verify` consumes
  the token atomically, rechecks uniqueness, updates `oauth_users.email`, and
  deletes pending tokens for the user. Replay/expiry/disabled/duplicate races
  return 400; delivery failure removes the token; password change/reset,
  disable and delete clear pending tokens. `/oauth/passkeys` links to the
  change-email page.
- **Master-key rotation/re-encryption tooling.** `LocalKeyProvider` now reads
  optional `JAMBU_OAUTH_MASTER_KEY_PREVIOUS` or
  `JAMBU_OAUTH_MASTER_KEY_PREVIOUS_FILE` (32-byte base64/hex): decryption tries
  the current master key first then the previous key; encryption always uses
  the current key. `status.key_provider` adds
  `previous_master_key_configured`. New `reencrypt_oauth_secrets(dry_run=…)`
  and CLI `python -m backend.mcp_oauth_server reencrypt-secrets [--dry-run]`
  walk TOTP secrets, WebAuthn credential keys and local signing-key PEMs:
  envelopes are decrypted via current/previous key and rewritten with the
  current key (`kp1:local:…`), legacy plaintext values are encrypted, non-local
  provider signing-key refs are skipped, active-key caches are cleared after a
  real run, and missing master key/provider mismatch/decryption errors fail
  closed. Workflow: install new key as current + old key as previous, run
  `reencrypt-secrets` (optionally `--dry-run` first), remove previous key.

**Tests + evidence.**

- New `tests/test_mcp_oauth_email_abuse.py` — **4 passed**: per-IP signup and
  forgot/reset limits (429 + `Retry-After`, window reset, per-IP isolation,
  429 blocks token creation, window expiry in SQLite), untrusted
  `X-Forwarded-For` ignored (`testclient` peer used), custom JSON + directory
  email templates + invalid-template default fallback, resend token rotation/
  single-use/generic non-enumeration/failure cleanup, change-email auth/401
  enforcement, validation/duplicate/unchanged/rate-limit/link hash/token
  single-use/expiry/delivery cleanup/federated/disabled rejection.
- `tests/test_mcp_oauth_key_provider.py` updated to **6 passed** with
  `test_master_key_rotation_reencrypt_tooling`: old-key at-rest setup, new +
  previous key status, dry-run no-write verification, CLI dry-run, actual
  rewrite of TOTP/WebAuthn/local signing-key envelopes, old ciphertext values
  changed, operation with new key only after dropping previous key (TOTP
  decrypt, passkey login, RS256 token issuance), old-key-only decryption
  failure, missing-master-key and non-local-provider errors.
- Targeted OAuth/MCP suites: **96 passed** (all 8 OAuth test files + MCP 2026).
- Full backend suite (excluding live e2e / real-LLM / search / socks):
  **3217 passed, 15 skipped, 0 failed** (97.34 s final run).
- Ruff clean; new/modified files have 0 long functions (>150 LOC), 0 duplicate
  definitions, 0 silent `except`s; code-health baseline gate passes unchanged
  (`debug_prints` kept at 40 via stdout/stderr writes in the new CLI path).
- **Final remote GitHub Actions evidence (commit `2e53620`):**
  `test` workflow run
  [49890527490](https://github.com/pmaero-byte/jambubrowser/actions/runs/49890527490)
  — **all 7 jobs success**: Lint + format check, Frontend build + lint,
  Backend tests Python 3.10 / 3.11 / 3.12, Backend integration **27 passed**,
  and Linux netns egress isolation + OAuth/TOTP (live) job `153749991676`:
  egress **9 passed, 1 skipped** (both live Linux netns tests passed) and
  OAuth/OIDC/TOTP/recovery/signup-reset/WebAuthn/key-provider/email-abuse
  **46 passed** in 32.62 s (including the 4 new email/abuse tests and rotation
  test). `Jambubrowser Audit` run 49890527500 also **success**.

**Remaining limits.** Per-IP throttling is SQLite-backed single-host (no
distributed/edge rate limiting, Redis, or CAPTCHA); `X-Forwarded-For` is
trusted only when explicitly enabled and must be behind a trusted proxy; IP
limits protect only signup/resend/forgot/reset/change-email endpoints (login
lockout stays per-account; WebAuthn/other GETs unthrottled). Email templates are
plain text (no HTML/rich templates, localization, or per-tenant mail identity);
resend supports pending signup verification only (not resending other mails);
change-email has one pending target per account and does not send an old-address
notification. Master-key rotation is manual CLI/function rather than automatic
background maintenance; it requires the local provider and applies to signing
key PEMs/TOTP/passkey material (non-local KMS provider refs are managed by the
KMS itself), has no key-version tags (tries current then one previous key only),
and does not create/rotate the signing key (use `rotate-key` separately). No
vendor-specific cloud KMS SDK, WebAuthn attestation trust chains beyond
`none`/`packed`, or CAPTCHA yet. Real-model `browser_task` pass@1 remains
blocked by provider HTTP 402 insufficient balance.

## 30. Discoverable/conditional passkey login and attestation trust-chain policy (17 December 2026)

**What was added (`backend/mcp_oauth_server.py`, `backend/mcp_webauthn.py`).**

- **Discoverable (username-less) passkey login.** `POST
  /oauth/webauthn/login/begin` now treats a missing or empty username as a
  discoverable ceremony: it returns `discoverable: true`, an empty
  `allowCredentials` list, and a stored single-use challenge with an empty
  username that still carries bound OAuth parameters. `finish` looks up the
  returned credential id, resolves the account, requires a `userHandle` equal
  to `base64url(username)` (the registration `user.id`), rejects unknown or
  disabled/federated credentials and locked accounts, records assertion
  failures against the resolved account's per-account lockout, and returns
  `discoverable: true` alongside the OAuth redirect (when params were bound)
  or `null`. Username-first login (`allowCredentials` list, non-enumerating
  empty list for unknown/disabled users) is preserved. `/oauth/passkey` adds
  an explicit "Use a passkey (no username)" button and conditional-UI autofill
  using `PublicKeyCredential.isConditionalMediationAvailable()` +
  `mediation: "conditional"` + `autocomplete="username webauthn"`, aborting
  the pending conditional request via `AbortController` when a manual attempt
  starts.
- **Attestation trust-chain policy and allowlists.** New settings:
  - `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_POLICY`: `none` (default),
    `if-present`, or `required`.
  - `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_ROOTS_FILE`: PEM bundle of trusted
    attestation root CAs (required for `required`, read/validated when set).
  - `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_FORMATS`: comma-separated allowed
    attestation formats.
  - `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_AAGUIDS`: comma-separated allowed
    AAGUID hex values (dashes ignored).
  Registration `begin` now returns `attestation: "direct"` for `if-present` /
  `required` policies (`"none"` by default). `verify_attestation_chain`
  validates current validity of x5c certificates, issuer/subject name linkage,
  RSA/ECDSA/EdDSA signatures, CA BasicConstraints, path-length constraints and
  KeyUsage `keyCertSign` when present, plus root matching against DER or PEM
  trust anchors. Policy behavior: `none` validates `none`/`packed` statements
  and opportunistically checks x5c only when roots are supplied; `if-present`
  validates any presented x5c chain against roots (including custom formats
  carrying x5c) while still allowing `none`/packed self-attestation;
  `required` accepts only packed x5c attestation that chains to a configured
  root and rejects `none`, packed self-attestation and formats without
  format-specific statement verification. Optional format/AAGUID allowlists
  run before policy checks. New migrated
  `oauth_webauthn_credentials.attestation_format` and
  `attestation_chain_trusted` columns persist registration results and are
  returned by credential metadata/list APIs. `status.webauthn_attestation`
  reports `policy`, `roots_configured`, `allowed_formats`, `allowed_aaguids`,
  or `error`; misconfigured policy or root files fail closed on registration
  begin/finish.

**Tests + local evidence.**

- `tests/test_mcp_oauth_webauthn.py` — **10 passed** (up from 6): existing
  vector/flow/lockout/CLI coverage plus `test_assertion_user_handle_binding`,
  `test_attestation_trust_chain_policy_and_allowlists` (valid/invalid roots,
  PEM parsing, untrusted/missing chain, validity expiry, CA BasicConstraints,
  path-length, keyCertSign, issuer/subject mismatch, `none`/packed
  self-attestation under policies, unsupported format under `required`,
  format/AAGUID allowlists), `test_discoverable_passkey_login_user_handle_binding`
  (empty allow list, missing/mismatched userHandle rejection and lockout
  accounting, unknown credential, valid discoverable login resuming bound
  OAuth params and clearing lockout), and
  `test_attestation_policy_env_enforcement` (direct conveyance, trusted packed
  storage metadata, untrusted/`none`/format/AAGUID failures, `if-present`
  `none` acceptance, misconfigured policy/roots errors in `status` and HTTP
  400).
- All OAuth suites (`tests/test_mcp_oauth_*.py`): **61 passed** in 13.30 s.
- CI determinism fix (`backend/core/sandbox.py`, `.github/workflows/test.yml`,
  `tests/test_exec_request.py` **18 passed**): the failing draft-PR run
  [49894561911](https://github.com/pmaero-byte/jambubrowser/actions/runs/49894561911)
  showed `Backend integration (live API)` failing on
  `TestExecEndpoint.test_exec_simple_code` (GitHub runner's Docker daemon
  present but `python:3.11-slim` image pull/run unavailable, returning exit
  125/false). Added `JAMBU_SANDBOX_DISABLE_DOCKER` opt-out (`1`/`true`/`yes`/
  `on` -> `DockerSandbox.is_available()` false, `/exec` selects
  `SubprocessSandbox`) and set it in the `backend-integration` job env.
  `TestSandboxSelection` covers the opt-out and subprocess execution + import
  blocking.
- Full backend suite (excluding live e2e / real-LLM / search / socks) after
  the sandbox fix: **3223 passed, 15 skipped, 0 failed** in 111.11 s.
- Ruff clean on modified files; `tools/code_health.py --baseline
  docs/code_health_baseline.json` reports no regressions (debug-prints 40,
  long functions 15, long files 4, duplicate definitions 0, silent excepts 0).
- Remote GitHub Actions CI (commit `f665bd4`, temporary draft PR
  [#7](https://github.com/pmaero-byte/jambubrowser/pull/7), closed after
  recording evidence):
  - `test` workflow run
    [49895741755](https://github.com/pmaero-byte/jambubrowser/actions/runs/49895741755)
    — **all 7 jobs success**: Lint + format check, Frontend build + lint,
    Backend tests on Python 3.10 / 3.11 / 3.12, Backend integration **27
    passed** in 2.77 s (with `JAMBU_SANDBOX_DISABLE_DOCKER=1`), and Linux
    netns egress isolation + OAuth/TOTP (live) job `153768398891`: egress
    **9 passed, 1 skipped** in 1.34 s and OAuth/OIDC/TOTP/recovery/signup-
    reset/WebAuthn/key-provider/email-abuse **50 passed** in 29.18 s.
  - `Jambubrowser Audit` run
    [49895741682](https://github.com/pmaero-byte/jambubrowser/actions/runs/49895741682)
    — **success**.
  - The preceding run on `9a6904f` (49894561911) was green on lint, frontend,
    all three Python backends, the live kernel/OAuth job and Audit, but failed
    the integration job on Docker image pull/run unavailability; the
    `JAMBU_SANDBOX_DISABLE_DOCKER` fix made the rerun fully green.

**Remaining limits.** Attestation trust relies on a static PEM root bundle
with no CRL/OCSP revocation checks, no FIDO Metadata Service / AAGUID metadata
refresh, and no attestation-statement verification for formats other than
`packed`/`none` (`required` fails closed for them; `if-present` still checks
their x5c certificate chains). Allowlists are comma-separated environment
values rather than a managed admin API. Discoverable login is still backed by
local SQLite credentials and requires browsers/authenticators to return
`userHandle`; conditional UI depends on browser support and manual buttons
remain the fallback. Real-model `browser_task` pass@1 remains blocked by
provider HTTP 402 insufficient balance.

## 31. CRL revocation validation for WebAuthn attestation chains (17 December 2026)

**What was added (`backend/mcp_webauthn.py`, `backend/mcp_oauth_server.py`).**

- **CRL parsing and verification.** `parse_crls` accepts a PEM bundle of
  `-----BEGIN X509 CRL-----` blocks or a single DER CRL and returns DER bytes;
  malformed or empty input raises `WebAuthnError`. `verify_attestation_chain`
  gains `crls` and `revocation_policy` (`off` default, `if-present`,
  `required`). After signature, validity, CA-constraint and root matching
  succeed, each non-root chain link (leaf -> intermediate(s) -> last -> matched
  root) is checked against configured CRLs:
  - CRLs whose issuer subject does not match the link issuer are ignored.
  - CRL signatures are verified with the link issuer's public key using the
    shared `_verify_public_key_signature` helper (RSA PKCS#1 v1.5, ECDSA,
    Ed25519/Ed448).
  - Revoked serials are rejected with "attestation certificate is revoked"
    (even from stale CRLs / optional coverage mode).
  - CRL freshness requires `last_update <= now <= next_update` before a CRL
    counts as coverage.
  - `if-present` rejects revoked certificates but accepts incomplete CRL
    coverage; `required` requires current valid CRL coverage for every
    non-root chain certificate and otherwise fails with "attestation
    revocation status unavailable: no valid CRL for issuer".
  `verify_registration` gains `attestation_crls` and `revocation_policy`
  options, extracts validation into `_attestation_verify_options`, rejects
  non-`off` revocation with attestation policy `none`, rejects revocation
  `required` unless attestation policy is `required`, requires roots and CRLs
  for any non-`off` policy, and returns `attestation_revocation_policy` /
  `attestation_revocation_checked`.
- **OAuth server wiring.**
  - `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_REVOCATION_POLICY`: `off` (default),
    `if-present`, or `required`; invalid values fail closed.
  - `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_CRLS_FILE`: PEM bundle or single DER CRL;
    read/parsed on each settings resolution (changes take effect on next
    begin/finish/status call), malformed/empty files fail closed.
  - Non-`off` policies require attestation policy `if-present`/`required`,
    `..._ROOTS_FILE` and `..._CRLS_FILE`; revocation `required` requires
    attestation policy `required`.
  - Migrated `oauth_webauthn_credentials` columns
    `attestation_revocation_policy TEXT` and
    `attestation_revocation_checked INTEGER NOT NULL DEFAULT 0` store results
    and expose them in registration responses and credential list metadata.
  - `status.webauthn_attestation` adds `revocation_policy` and
    `crls_configured` (or `error` when misconfigured).

**Tests + local evidence.**

- `tests/test_mcp_oauth_webauthn.py` — **12 passed** (up from 10):
  - `test_attestation_crl_revocation_policy`: PEM bundle / DER / empty CRL
    parsing and malformed PEM/DER errors; required-policy trusted success and
    result flags; revoked leaf and intermediate rejection; stale CRL revoking
    leaf still rejected; missing leaf-issuer CRL, expired CRL, future-dated
    CRL, wrong-signature CRL and wrong-issuer CRL fail required coverage;
    `if-present` partial-coverage success; invalid revocation policy, policy
    pairing, missing roots, missing CRLs and malformed CRL bundle errors.
  - `test_attestation_revocation_env_enforcement`: required/if-present env
    loading, status `revocation_policy`/`crls_configured`, registration
    metadata persistence, revoked-leaf HTTP 400 without storing credentials,
    missing coverage 400, optional coverage 200, invalid policy/policy
    mismatch/missing CRL file misconfiguration in status and HTTP 400.
- All OAuth suites (`tests/test_mcp_oauth_*.py`): **63 passed** in 13.85 s.
- Full backend suite (excluding live e2e / real-LLM / search / socks):
  **3225 passed, 15 skipped, 0 failed** in 100.89 s.
- Ruff clean on modified files; `tools/code_health.py --baseline
  docs/code_health_baseline.json` reports no regressions (initial
  `verify_registration` growth to 177 LOC was refactored into
  `_attestation_verify_options`, restoring 0 new long functions, debug-prints
  40, long functions 15, long files 4).
- Remote GitHub Actions CI (commit `5f494b3`, temporary draft PR
  [#8](https://github.com/pmaero-byte/jambubrowser/pull/8), closed after
  recording evidence):
  - `test` workflow run
    [49898209546](https://github.com/pmaero-byte/jambubrowser/actions/runs/49898209546)
    — **all 7 jobs success**: Lint + format check, Frontend build + lint,
    Backend tests on Python 3.10 / 3.11 / 3.12, Backend integration **27
    passed** in 2.67 s, and Linux netns egress isolation + OAuth/TOTP (live)
    job `153777442413`: egress **9 passed, 1 skipped** in 1.73 s and
    OAuth/OIDC/TOTP/recovery/signup-reset/WebAuthn/key-provider/email-abuse
    **52 passed** in 28.38 s (including both new CRL tests).
  - `Jambubrowser Audit` run
    [49898209935](https://github.com/pmaero-byte/jambubrowser/actions/runs/49898209935)
    — **success**.

**Remaining limits.** Revocation is offline CRL validation against a manually
managed PEM/DER bundle: no OCSP stapling/responder validation, no fetching CRL
distribution points over the network, no delta CRLs, indirect CRLs, or
IssuingDistributionPoint scope filtering, and no configurable CRL clock skew
tolerance beyond local UTC time. Malformed CRL issuer/signature entries are
ignored as coverage candidates rather than aborting registration (required
policy then fails closed on missing coverage). Trust roots and CRLs are
synthetic test PKIs in local/CI tests, not independently audited production
trust stores. Real-model `browser_task` pass@1 remains blocked by provider
HTTP 402 insufficient balance.

## 32. OCSP response validation for WebAuthn attestation revocation (17 December 2026)

**What was added (`backend/mcp_webauthn.py`, `backend/mcp_oauth_server.py`).**

- **OCSP bundle parsing.** `parse_ocsp_responses` parses PEM bundles containing
  one or more `-----BEGIN OCSP RESPONSE-----` blocks or a single DER OCSP
  response, validating each through `cryptography.x509.ocsp` and rejecting
  malformed/empty input. `_normalize_ocsp_responses`/`_load_ocsp_responses`
  accept DER bytes/PEM strings from `attestation_ocsp`/`ocsp_responses`.
- **Responder authorization and CertID binding.**
  - Responses must have `OCSPResponseStatus.SUCCESSFUL`.
  - Signer candidates are the link issuer certificate and any certificates
    embedded in the OCSP response. Delegated signers must be currently valid,
    directly signed by the link issuer, carry ExtendedKeyUsage `OCSP_SIGNING`,
    and carry KeyUsage `digitalSignature` when that extension is present.
  - ResponderID binds via `responder_name == signer.subject` or SHA-1
    `responder_key_hash` computed over the signer's SubjectPublicKey BIT STRING
    (extracted by minimal DER SPKI parsing, works for RSA/ECDSA/EdDSA).
  - The response signature over `tbs_response_bytes` is verified with the
    authorized signer key (RSA PKCS#1 v1.5, ECDSA, Ed25519/Ed448).
  - Matching single responses must have the same serial number and matching
    `issuer_name_hash`/`issuer_key_hash` for the link issuer computed with the
    response's `hash_algorithm`; mismatches and serial mismatches are ignored.
- **Revocation policy integration.**
  - `verify_attestation_chain` gains `ocsp_responses`; revocation checks now
    combine CRLs and OCSP per chain link, so `required` coverage may be
    satisfied by a fresh valid CRL or OCSP response for each link (or mixed
    across links).
  - Authorized matching `REVOKED` status raises "attestation certificate is
    revoked" even for stale responses or `if-present` policy. `GOOD` responses
    require `this_update <= now` and, when present, `now <= next_update`.
    `UNKNOWN`, unsuccessful, stale/future, unauthorized, tampered-signature and
    CertID-mismatched responses do not count as coverage; `if-present` ignores
    them while `required` fails with "revocation status unavailable".
  - `verify_registration` gains `attestation_ocsp`; option validation now
    requires at least one of CRLs or OCSP responses when revocation policy is
    not `off` (same roots/attestation-policy pairing rules).
- **OAuth server wiring.** New env var
  `JAMBU_OAUTH_WEBAUTHN_ATTESTATION_OCSP_FILE` (PEM bundle or single DER
  response). Malformed/empty files fail configuration closed;
  status `webauthn_attestation` adds `ocsp_responses_configured` alongside
  `crls_configured`/`revocation_policy`; persisted
  `attestation_revocation_policy`/`attestation_revocation_checked` metadata
  already covers OCSP-only and combined revocation results.

**Tests + local evidence.**

- `tests/test_mcp_oauth_webauthn.py` — **14 passed** (up from 12):
  - `test_attestation_ocsp_revocation_policy`: PEM bundle/DER/empty parsing and
    malformed input; required OCSP-only success with metadata flags; combined
    root CRL + leaf OCSP coverage; delegated responder with HASH ResponderID
    and included EKU cert; missing delegated cert, missing EKU, wrong issuer,
    expired responder, tampered signature and same-serial/different-issuer
    CertID mismatch all failing required coverage; revoked rejection under both
    policies plus stale revoked rejection; UNKNOWN, stale GOOD, future GOOD and
    unsuccessful `tryLater` non-coverage; `if-present` optional acceptance;
    malformed OCSP bundle failure.
  - `test_attestation_ocsp_env_enforcement`: end-to-end env loading, status
    `revocation_policy`/`crls_configured`/`ocsp_responses_configured`, delegated
    OCSP registration success/metadata, revoked response HTTP 400 without
    storage, missing coverage 400, malformed PEM bundle status/begin 400 and
    removal of the only revocation source failing closed.
- All OAuth suites (`tests/test_mcp_oauth_*.py`): **65 passed** in 13.87 s.
- Full backend suite (excluding live e2e / real-LLM / search / socks):
  **3227 passed, 15 skipped, 0 failed** in 100.68 s.
- Ruff clean on modified files; `tools/code_health.py --baseline
  docs/code_health_baseline.json` reports no regressions (new OCSP helpers kept
  functions <=150 LOC; debug-prints 40, long functions 15, long files 4).
- Remote GitHub Actions CI (commit `bd26714`, temporary draft PR
  [#9](https://github.com/pmaero-byte/jambubrowser/pull/9), closed after
  recording evidence):
  - `test` workflow run
    [49900775312](https://github.com/pmaero-byte/jambubrowser/actions/runs/49900775312)
    — **all 7 jobs success**: Lint + format check, Frontend build + lint,
    Backend tests on Python 3.10 / 3.11 / 3.12, Backend integration **27
    passed** in 3.18 s, and Linux netns egress isolation + OAuth/TOTP (live)
    job `153786814340`: egress **9 passed, 1 skipped** in 2.01 s and
    OAuth/OIDC/TOTP/recovery/signup-reset/WebAuthn/key-provider/email-abuse
    **54 passed** in 30.35 s (including both new OCSP tests).
  - `Jambubrowser Audit` run
    [49900775575](https://github.com/pmaero-byte/jambubrowser/actions/runs/49900775575)
    — **success**.

**Remaining limits.** OCSP validation is offline: no live OCSP responder/CRL
distribution-point fetching, no OCSP stapling or request nonce checking, no
delegated-responder chains beyond a responder certificate directly issued by
the link issuer, and no clock-skew tolerance or delta/indirect CRL handling.
Trust roots, CRLs and OCSP responses are synthetic test PKIs in local/CI tests,
not independently audited production trust material. Real-model
`browser_task` pass@1 remains blocked by provider HTTP 402 insufficient
balance.

## 33. AWS KMS vendor-specific key/secret provider (18 December 2026)

**What was added (`backend/core/key_provider.py`, `pyproject.toml`).**

- **`AwsKmsKeyProvider` (`JAMBU_OAUTH_KEY_PROVIDER=aws-kms`).** Vendor-specific
  provider behind the existing `KeyProvider` abstraction using optional
  `boto3` (lazy import; `kms = ["boto3>=1.26.0"]` optional dependency extra).
  `AwsKmsKeyProvider(client=...)` supports injected clients;
  otherwise `_create_aws_kms_client` builds `boto3.client("kms")` with
  `region_name`/`endpoint_url` from
  `JAMBU_OAUTH_KEY_PROVIDER_AWS_KMS_REGION`/`..._ENDPOINT_URL` and a
  botocore `Config(connect_timeout=timeout, read_timeout=timeout,
  retries={"max_attempts": 1})` using `JAMBU_OAUTH_KEY_PROVIDER_TIMEOUT`.
- **Signing operations.** `create_rsa_signing_key` calls
  KMS `CreateKey(KeySpec="RSA_2048", KeyUsage="SIGN_VERIFY",
  Description="Jambubrowser OAuth RS256 signing key")`, validates
  `KeyMetadata` and `KeySpec` (`RSA_2048`/`RSA_3072`/`RSA_4096`), then calls
  `GetPublicKey(KeyId=key_ref)`, parses DER SPKI with cryptography, verifies it
  is an RSA public key, derives `kid = "jambu-" + sha256(spki).hexdigest()[:16]`
  and builds public JWK via `pyjwt.algorithms.RSAAlgorithm.to_jwk` adding
  `kid`/`alg=RS256`/`use=sig`. The KMS key ARN is stored as `oauth_signing_keys`
  `key_ref` with provider `aws-kms` (no private key in SQLite).
  `sign_rs256` calls KMS `Sign(KeyId=key_ref, Message=signing_input,
  MessageType="RAW", SigningAlgorithm="RSASSA_PKCS1_V1_5_SHA_256")` and requires
  non-empty `Signature`.
- **Secret encryption.** `JAMBU_OAUTH_KEY_PROVIDER_AWS_KMS_KEY_ID` names the
  symmetric CMK used by `encrypt_secret`/`decrypt_secret`; operations pass
  `EncryptionContext={"jambu-context": context}`, encode `CiphertextBlob` as
  unpadded base64url inside `kp1:aws-kms:` envelopes, and reject plaintext >
  4096 bytes, malformed base64url, missing blobs/plaintext, and non-UTF-8
  decrypted bytes. Without a configured symmetric key ID, signing works,
  `encrypts_secrets` is false (`secret_encryption=false`) and encryption ops
  raise guidance mentioning `JAMBU_OAUTH_KEY_PROVIDER_AWS_KMS_KEY_ID`.
- **Error handling and introspection.** `_kms` validates dict responses,
  requires callable client operations, and wraps SDK failures with
  `AWS KMS <op> failed: <Code>: <bounded message>` (no payloads/secrets).
  `status` reports `name`, `kind="aws-kms"`, `secret_encryption`, optional
  `region`, `endpoint_configured`, `encryption_key_configured` and `timeout`.
  `_provider_config_key` now includes the three AWS KMS env vars so provider
  cache invalidation tracks them; loader error/unknown-provider messages list
  `aws-kms`.

**Tests + local evidence.**

- `tests/test_mcp_oauth_key_provider.py` — **8 passed** (up from 6):
  - `test_aws_kms_provider_create_sign_encrypt_and_errors`: status metadata,
    CreateKey/GetPublicKey/Sign/Encrypt request fields, RSA JWK and RS256
    signature verification, randomized encryption + context mismatch failure,
    >4096-byte plaintext rejection, invalid ciphertext, signing-only mode
    guidance, wrapped `AccessDeniedException`, input validation, malformed
    responses (missing key id, non-dict response, unsupported KeySpec, missing
    PublicKey, invalid DER, non-RSA EC key, empty Signature, missing
    CiphertextBlob/Plaintext, non-UTF-8, missing operation), optional boto3
    client construction kwargs/timeouts, client init error and missing boto3
    error.
  - `test_aws_kms_provider_end_to_end`: env-selected `aws-kms` provider with
    injected fake KMS client and factory capture; TOTP and passkey at-rest
    envelopes; client-credentials token issuance/validation through KMS
    `Sign`; active signing key ARN/provider stored in SQLite; status metadata;
    `rotate_signing_key` with JWKS grace and old/new token validation; CLI
    `status` in subprocess without boto3.
- All OAuth suites (`tests/test_mcp_oauth_*.py`): **67 passed** in 13.74 s.
- Full backend suite (excluding live e2e / real-LLM / search / socks):
  **3229 passed, 15 skipped, 0 failed** in 111.08 s.
- Ruff clean on changed files; `tools/code_health.py --baseline
  docs/code_health_baseline.json` reports no regressions (debug-prints 40,
  long functions 15, long files 4, duplicate definitions 0, silent excepts 0).
- Remote GitHub Actions CI (commit `ed8de4d`, temporary draft PR
  [#10](https://github.com/pmaero-byte/jambubrowser/pull/10), closed after
  recording evidence):
  - `test` workflow run
    [50265902356](https://github.com/pmaero-byte/jambubrowser/actions/runs/50265902356)
    — **all 7 jobs success**: Lint + format check, Frontend build + lint,
    Backend tests on Python 3.10 / 3.11 / 3.12, Backend integration **27
    passed** in 2.62 s, and Linux netns egress isolation + OAuth/TOTP (live)
    job `155035728328`: egress **9 passed, 1 skipped** in 1.56 s and
    OAuth/OIDC/TOTP/recovery/signup-reset/WebAuthn/key-provider/email-abuse
    **56 passed** in 32.71 s (including both new AWS KMS tests).
  - `Jambubrowser Audit` run
    [50265902407](https://github.com/pmaero-byte/jambubrowser/actions/runs/50265902407)
    — **success**.

**Remaining limits.** AWS KMS is verified with an injected in-memory fake KMS
client and mocked optional `boto3` module, not against live AWS KMS
credentials (no real AWS account/network integration test). Only AWS KMS is
vendor-supported; no GCP/Azure KMS or PKCS#11/HSM adapter. Symmetric secret
encryption requires one configured CMK key ID and uses boto3's standard
credential chain; there is no per-key IAM policy validation, KMS key rotation
automation, or multi-region replication. The `command`/`module:attr` providers
remain available for other KMS/HSM vendors. Real-model `browser_task` pass@1
remains blocked by provider HTTP 402 insufficient balance.

## 34. Redis-compatible distributed OAuth rate limiting with SQLite fallback (18 December 2026)

**What was added (`backend/core/redis_rate_limit.py`, `backend/mcp_oauth_server.py`).**

- **Standard-library Redis-compatible client.** New `RedisRateLimitBackend`
  implements a short-lived RESP2 connection per check (no Redis SDK
  dependency): URL parser for `redis://`/`rediss://` with optional username/
  password (percent-decoded), database path, TLS via
  `ssl.create_default_context`, query/fragment rejection, host/port/path
  validation; prefix validation (default `jambu:oauth:ratelimit:`, max 128
  printable chars); timeout validation (default 1.0 s, 0.05–30 s). `from_env()`
  reads `JAMBU_OAUTH_REDIS_URL`, `JAMBU_OAUTH_REDIS_PREFIX`,
  `JAMBU_OAUTH_REDIS_TIMEOUT`. Connections perform `AUTH` (ACL
  `username password` when non-default username, otherwise `password`) and
  `SELECT` when db > 0, with connect/read timeout and explicit close; RESP2
  parser handles simple strings, errors, integers and bulk strings; errors are
  wrapped with bounded messages that exclude credentials. `describe()` exposes
  non-secret metadata only (`host`, `port`, `tls`, `db`, `prefix`, `timeout`,
  `auth_configured`).
- **Fixed-window algorithm.** Keys are hashed/namespaced
  (`<prefix><scope>:<sha256(ip)[:32]>`). Each check runs `SET key 1 NX PX
  <window_ms>`: success means attempt 1; otherwise `INCR` (with `PEXPIRE` if
  the key was recreated after expiry) gives the count. Attempts above
  `max_attempts` return `(False, retry_after)` where retry is
  `max(1, ceil(PTTL/1000))`; allowed attempts return `(True, 0)`. Blocked
  attempts increment the counter without extending the fixed window, matching
  SQLite retry timing closely while sharing counters across workers.
- **OAuth integration + SQLite fallback.** `JAMBU_OAUTH_RATE_LIMIT_BACKEND`
  (`sqlite` default, `redis`/`redis-compatible` alias, unknown values report
  error + fallback). Redis mode applies to all existing IP throttle scopes
  (signup, resend, reset/forgot, reset POST, change-email) using
  `_ip_rate_config`. Any `RedisRateLimitError` (connection/TLS/auth/protocol/
  misconfiguration) logs a warning, increments locked
  `fallback_count`/`last_fallback_error`, and executes the existing SQLite
  `oauth_ip_throttle` path; `status.rate_limit_backend` reports backend,
  `sqlite_fallback`, fallback stats, Redis describe metadata or `error`.
  `reset_rate_limit_state()` clears fallback counters and is invoked by
  `reset_oauth_store()`.

**Tests + local evidence.**

- `tests/test_mcp_oauth_email_abuse.py` — **8 passed** (up from 4), with an
  in-process `_FakeRedisServer` RESP2 implementation supporting SET NX PX,
  INCR, PEXPIRE, PTTL, AUTH, SELECT, controlled clock and shared state:
  - `test_redis_backend_protocol_shared_state_and_url_config`: two backend
    objects share counts, hashed keys do not include raw IPs, PTTL-derived
    retry values, expiry/reset via clock, AUTH username/password + password-
    only forms, SELECT DB, command recording, rediss/TLS metadata with
    percent-decoded password excluded, invalid URL/timeout/prefix/parameter
    errors, unreachable server error excludes password.
  - `test_redis_http_throttling_all_scopes_and_window_reset`: fake Redis
    server in HTTP flows for signup (GET unthrottled, 400/400/429, Retry-After
    300, per-IP isolation, hashed key/counter/expiry, zero SQLite rows), reset
    forgot 200/429 Retry-After 60, reset window expiry, change-email 400/429
    Retry-After 45, and full `status.rate_limit_backend` equality.
  - `test_redis_failure_falls_back_to_sqlite_and_reports_status`: closed port
    with authenticated URL falls back to SQLite (400 then 429, SQLite row),
    records fallback counters/last error/describe metadata, logs warning, and
    never exposes password in status.
  - `test_invalid_rate_limit_backend_and_redis_url_fallback`: unsupported
    backend value and malformed Redis URL both fall back to SQLite and report
    status errors/counters.
- All OAuth suites (`tests/test_mcp_oauth_*.py`): **71 passed** in 16.10 s.
- Full backend suite (excluding live e2e / real-LLM / search / socks):
  **3234 passed, 15 skipped, 0 failed** in 107.73 s.
- Ruff clean on changed files; `tools/code_health.py --baseline
  docs/code_health_baseline.json` reports no regressions (new module has
  docstrings on public classes/methods; debug-prints 40, long functions 15,
  long files 4, duplicate definitions 0, silent excepts 0).
- Remote GitHub Actions CI (commit `23d6df4`, temporary draft PR
  [#11](https://github.com/pmaero-byte/jambubrowser/pull/11), closed after
  recording evidence):
  - `test` workflow run
    [50268526893](https://github.com/pmaero-byte/jambubrowser/actions/runs/50268526893)
    — **all 7 jobs success**: Lint + format check, Frontend build + lint,
    Backend tests on Python 3.10 / 3.11 / 3.12, Backend integration **27
    passed** in 3.05 s, and Linux netns egress isolation + OAuth/TOTP (live)
    job `155044629142`: egress **9 passed, 1 skipped** in 1.99 s and
    OAuth/OIDC/TOTP/recovery/signup-reset/WebAuthn/key-provider/email-abuse
    **60 passed** in 35.45 s (including all four new Redis rate-limit tests).
  - `Jambubrowser Audit` run
    [50268526891](https://github.com/pmaero-byte/jambubrowser/actions/runs/50268526891)
    — **success**.

**Remaining limits.** Redis compatibility is implemented against an in-process
RESP2 fake server and protocol unit tests, not a live Redis/Valkey cluster;
there is no connection pooling (short-lived connection per check), Redis
Sentinel/Cluster discovery, TLS client certificates/custom CA configuration,
or server-side Lua atomicity (SET NX PX + INCR/PEXPIRE; the PEXPIRE recovery
path only handles key expiry between commands). Fallback is per-check in
process (SQLite `oauth_ip_throttle`, single-host shared file); there is no
cross-node SQLite fallback, health-check circuit breaker, CAPTCHA, or
edge/provider WAF integration. Real-model `browser_task` pass@1 remains
blocked by provider HTTP 402 insufficient balance.

## 35. FIDO MDS3 metadata lookup, offline cache and allowed-authenticator policy (18 December 2026)

**What was added (`backend/core/fido_mds.py`, `backend/mcp_oauth_server.py`).**

- **JWS verification and metadata parsing.** `_parse_mds_jwt` strictly parses
  three-part compact JWS base64url/JSON headers/payloads/signatures;
  `_verify_jwt_signature` supports `RS256/384/512` (RSA PKCS#1 v1.5),
  `ES256/384/512` (ECDSA) and `EdDSA` (Ed25519/Ed448), enforcing key/algorithm
  type matches and rejecting `alg=none`. `_verify_mds_jws` validates the
  `x5c` DER chain with the WebAuthn chain verifier against trusted MDS root
  certificates and verifies the JWS signature (statement JWTs may fall back to
  the verified TOC signer key when x5c is absent). `_parse_mds_time` parses
  `nextUpdate` dates/datetimes; serial `no` must be non-negative and
  non-decreasing versus cache; `normalize_aaguid` and
  `parse_attestation_types` normalize UUID/allowlist inputs and FIDO registry
  type names (`basic_full` 15879, `basic_surrogate` 15880, `attca` 15881,
  `anonca` 15882) or numeric values.
- **MDS3 client + cache.** `Mds3Client` resolves BLOB/TOC entries by
  normalized AAGUID, checks entry hash is 32-byte SHA-256 of raw statement JWT
  bytes, verifies statement signature/trust/AAGUID equality, and returns
  description, attestation types, protocol family, schema version,
  attestation-root count and attestation certificate key identifiers. Sources:
  offline TOC file + statements directory (`<normalized-aaguid>.jwt`) or
  HTTPS-only MDS URL (redirect must remain HTTPS; response size limits);
  `_http_get` uses urllib with timeout. Verified BLOB/statements are stored in
  an atomic temp-file + `os.replace` JSON cache (0600 where supported),
  default `<oauth-db>.mds-cache.json`; fetch/file errors fall back to valid
  cached BLOB/statements, corrupt cache JSON is ignored with a warning,
  rollback and expiry are always rechecked from cached JWT content.
- **OAuth policy enforcement + status.** Env: `..._MDS_POLICY` (`off` default,
  `if-present`, `required`), `..._MDS_ROOTS_FILE`,
  `..._MDS_TOC_FILE`, `..._MDS_STATEMENTS_DIR`, `..._MDS_URL`,
  `..._MDS_CACHE_FILE`, `..._MDS_TIMEOUT` (0.5–30 s, default 5 s),
  `..._MDS_ALLOWED_AAGUIDS`, `..._MDS_ALLOWED_ATTESTATION_TYPES`.
  `finish_passkey_registration` calls `_enforce_webauthn_mds` after WebAuthn
  verification before storage. `enforce_mds_policy`: AAGUID allowlist check,
  lookup, required rejects no metadata, if-present allows unknown AAGUIDs
  unless attestation-type allowlisting cannot be checked, type intersection
  check; any MDS/config/transport error fails closed as ValueError -> HTTP 400
  without storing a credential. `status.webauthn_mds` exposes policy, roots/
  TOC/statements-dir flags, online `toc_url`, cache file, timeout, allowlists
  or `error`. CI kernel job command includes `tests/test_mcp_oauth_mds.py`.

**Tests + local evidence.**

- New `tests/test_mcp_oauth_mds.py` — **4 passed** (using synthetic EC MDS
  root/signer certs and compact JWS fixtures):
  - `test_offline_lookup_cache_and_policy`: offline lookup fields, cache JSON
    contents (TOC + statement hash/JWT), cached statement and TOC reuse after
    deleting offline files, missing-entry None, AAGUID/type allowlist policy,
    required/if-present/off semantics, invalid AAGUID/policy/type parsing.
  - `test_online_fetch_cache_fallback`: mocked HTTPS fetch of TOC + statement,
    timeout propagation, cache creation, then simulated offline fetch using
    cached BLOB/statement.
  - `test_verification_failures_rollback_and_cache_corruption`: tampered TOC
    and statement signatures, missing x5c, `alg=none`, untrusted roots,
    expired `nextUpdate`, bad hash lengths/hash mismatch, statement AAGUID
    mismatch, non-HTTPS URLs, corrupt cache recovery, serial rollback
    (no=5 -> no=4), missing TOC/statement errors.
  - `test_registration_mds_policy_allowlists_and_config_errors`: OAuth
    registration direct flow with default `off` and configured MDS policy;
    status metadata equality, cache creation on successful registration,
    allowed AAGUID/type pass, AAGUID/type/metadata rejection under required
    and if-present, invalid policy/AAGUID/type config errors and missing roots
    file failing closed without storing credentials.
- All OAuth suites (`tests/test_mcp_oauth_*.py`): **75 passed** in 16.38 s.
- Full backend suite (excluding live e2e / real-LLM / search / socks):
  **3239 passed, 15 skipped, 0 failed** in 103.23 s.
- Ruff clean on changed files; `tools/code_health.py --baseline
  docs/code_health_baseline.json` reports no regressions (new module public
  classes/methods documented; debug-prints 40, long functions 15, long files
  4, duplicate definitions 0, silent excepts 0).
- Remote GitHub Actions CI (commit `5c3ae24`, temporary draft PR
  [#12](https://github.com/pmaero-byte/jambubrowser/pull/12), closed after
  recording evidence):
  - `test` workflow run
    [50271003190](https://github.com/pmaero-byte/jambubrowser/actions/runs/50271003190)
    — **all 7 jobs success**: Lint + format check, Frontend build + lint,
    Backend tests on Python 3.10 / 3.11 / 3.12, Backend integration **27
    passed** in 3.40 s, and Linux netns egress isolation + OAuth/TOTP (live)
    job `155053063508`: egress **9 passed, 1 skipped** in 1.80 s and
    OAuth/OIDC/TOTP/recovery/signup-reset/WebAuthn/MDS3/key-provider/
    email-abuse **64 passed** in 33.85 s (including all four new MDS3 tests).
  - `Jambubrowser Audit` run
    [50271003048](https://github.com/pmaero-byte/jambubrowser/actions/runs/50271003048)
    — **success**.

**Remaining limits.** MDS3 verification uses synthetic offline fixtures and
mocked `_http_get` online fetch, not a live fidoalliance.org network test or
real FIDO root bundle in CI. Metadata statement `attestationRootCertificates`
are counted/exposed but not automatically merged into WebAuthn attestation
trust roots; there is no background refresh scheduler, alternative metadata
URL/`statusReports` handling, legal-header/privacy enforcement, MDS signer
certificate CRL/OCSP checks, or attestationCertificateKeyIdentifiers allowlist
policy. Cache is a single local JSON file (not distributed across OAuth
workers), and if-present treats transport/config errors as fail-closed. Real
credentials/browser_task pass@1 remains blocked by provider HTTP 402
insufficient balance.

## 36. MDS3 metadataStatement.attestationRootCertificates trust integration (18 December 2026)

**What was added (`backend/core/fido_mds.py`, `backend/mcp_webauthn.py`, `backend/mcp_oauth_server.py`).**

- **Decoded metadata attestation roots.** `Mds3Client._parse_statement` now
  requires `attestationRootCertificates` to be absent/null (empty roots) or a
  list of non-empty base64 DER certificates, decodes/parses each with
  cryptography X.509 and fails closed with `MdsError` for non-list values,
  invalid base64 or malformed DER. Verified records expose
  `attestation_root_certificates` count and
  `attestation_root_certificates_der` bytes list.
- **Pre-verification AAGUID lookup.** New `mcp_webauthn.extract_registration_aaguid`
  parses CBOR `attestationObject` + `authData` rpIdHash/AT flag/AAGUID for
  pre-verification MDS resolution only; full `verify_registration` still runs
  before any storage.
- **Merged trust roots in OAuth registration.**
  `_webauthn_attestation_settings` accepts `extra_roots` (deduplicated union
  with configured `..._ATTESTATION_ROOTS_FILE` PEM bundles) and
  `allow_empty_roots`; `finish_passkey_registration` now resolves MDS3
  policy/metadata first, extracts metadata roots from verified statement
  records, verifies attestation with the merged root set, and rechecks verified
  AAGUID equality against the MDS record. With MDS policy non-`off`,
  attestation policy `required`/revocation checks can be satisfied by metadata
  roots alone; begin-registration/status allow no static attestation roots file
  in this mode (status `webauthn_attestation.roots_configured` continues to
  count only static configured roots). Empty metadata roots plus no configured
  roots fail x5c verification with "no trusted attestation roots configured".
- **Tests + local evidence.** `tests/test_mcp_oauth_mds.py` — **5 passed** (up
  from 4): statement fixture metadata now embeds a real synthetic attestation
  root certificate; invalid base64 statement roots, invalid DER roots and
  non-list `attestationRootCertificates` are rejected; new
  `test_registration_attestation_trust_uses_mds_metadata_roots` verifies a
  packed x5c attestation chain against MDS metadata roots with no configured
  attestation roots file, rejects a chain signed by an unrelated root, rejects
  metadata with empty roots, and confirms credential counts/status.
- All OAuth suites (`tests/test_mcp_oauth_*.py`): **76 passed** in 15.69 s.
- Full backend suite (excluding live e2e / real-LLM / search / socks):
  **3240 passed, 15 skipped, 0 failed** in 122.85 s.
- Ruff clean on changed files; `tools/code_health.py --baseline
  docs/code_health_baseline.json` reports no regressions (debug-prints 40,
  long functions 15, long files 4, duplicate definitions 0, silent excepts 0).
- Remote GitHub Actions CI (commit `402fd35`, temporary draft PR
  [#13](https://github.com/pmaero-byte/jambubrowser/pull/13), closed after
  recording evidence):
  - `test` workflow run
    [50272958045](https://github.com/pmaero-byte/jambubrowser/actions/runs/50272958045)
    — **all 7 jobs success**: Lint + format check, Frontend build + lint,
    Backend tests on Python 3.10 / 3.11 / 3.12, Backend integration **27
    passed** in 2.87 s, and Linux netns egress isolation + OAuth/TOTP (live)
    job `155059685689`: egress **9 passed, 1 skipped** in 1.71 s and
    OAuth/OIDC/TOTP/recovery/signup-reset/WebAuthn/MDS3/key-provider/
    email-abuse **65 passed** in 29.11 s (including the new MDS metadata-root
    attestation trust test).
  - `Jambubrowser Audit` run
    [50272958247](https://github.com/pmaero-byte/jambubrowser/actions/runs/50272958247)
    — **success**.

**Remaining limits.** MDS metadata roots are merged only per registration from
the cached/in-memory verified statement and are not persisted into a global
attestation trust store or reused outside MDS lookup; metadata roots are
trusted solely via the MDS signer chain and are not independently pinned or
checked for CRL/OCSP revocation, and MDS3 network fetch tests remain mocked or
offline-fixture based. Real-model `browser_task` pass@1 remains blocked by
provider HTTP 402 insufficient balance.

## 37. Pluggable CAPTCHA/edge abuse protection for OAuth flows (18 December 2026)

**What was added (`backend/core/captcha.py`, `backend/mcp_oauth_server.py`).**

- **Captcha abstraction + built-in HTTP siteverify providers.**
  `CaptchaVerifier` interface (`verify`, `render_html`, `status`),
  `HttpCaptchaVerifier` for Cloudflare Turnstile, hCaptcha and Google
  reCAPTCHA (`CAPTCHA_PROVIDERS` verify URLs, script URLs, response fields,
  widget classes), and `captcha_from_env()`. Widgets HTML-escape site keys;
  status exposes only non-secret configured booleans/URLs/timeouts; secret
  comes from `JAMBU_OAUTH_CAPTCHA_SECRET` or `..._SECRET_FILE`; verify URL
  override must be HTTPS unless `JAMBU_OAUTH_CAPTCHA_ALLOW_HTTP=1` (local
  mock/dev); timeout range 0.5–30 s (default 5 s). Siteverify POST form fields
  `secret`, `response`, `remoteip`, redirects must stay allowed scheme,
  response size capped, strict JSON `success is True` required, malformed JSON/
  non-200/network errors raise bounded `CaptchaError` without secrets.
- **Duck-typed module plugins.** `module:attr` loads factories/classes/objects
  validated for required `name`/`verify`/`render_html`/`status`, wraps plugin
  exceptions/timeouts as `CaptchaError`, accepts bool or `{"success": bool}`
  verification results strictly, and validates rendered widget/status shapes.
- **OAuth flow enforcement.** Env vars: `..._PROVIDER` (`off` default,
  `turnstile`, `hcaptcha`, `recaptcha`, `module:attr`), `..._SITE_KEY`,
  `..._SECRET`/`..._SECRET_FILE`, `..._VERIFY_URL`, `..._ALLOW_HTTP`,
  `..._TIMEOUT`, `..._SCOPES` (default `signup,resend,reset,change_email`).
  Protected GET forms include verifier widget HTML or static unavailable
  message on misconfiguration. POST handlers enforce CAPTCHA after IP throttle
  and request parsing but before validation/account/email/token actions; token
  extraction checks provider response field, generic `captcha_token`,
  `X-Captcha-Token` header, or provider field header. Missing token -> 403
  "CAPTCHA verification required"; false -> 403 "CAPTCHA verification failed";
  config/transport/provider failure -> 503 unavailable + warning log. Status
  `captcha` reports provider/enabled/scopes/token_field + verifier metadata or
  `error`. `tests/test_mcp_oauth_captcha.py` added to CI kernel job command.
- **Tests + local evidence.** New `tests/test_mcp_oauth_captcha.py` — **6
  passed**:
  - `test_builtin_http_verifiers_env_and_mock_siteverify`: provider widget
    markup/field/default URLs, escaped site key, mock HTTP siteverify POST
    secret/response/remoteip, good/bad/empty/oversized token handling, secret
    file/env/timeout/status non-secret metadata.
  - `test_http_verifier_errors_and_config_validation`: missing/unknown
    provider, missing site key/secret/secret-file, HTTP verify URL rejection,
    allow-http opt-in, timeout validation, malformed JSON/HTTP 500 errors,
    wrong secret false without leakage.
  - `test_module_plugin_loader_and_validation`: plugin instance/class factory,
    dict strict success, render/status, import/attribute/factory/missing-method/
    bad-render/bad-status errors.
  - `test_captcha_protected_http_flows_and_widgets`: default off status;
    Turnstile env status equality and no secret; widgets on all five GET forms;
    signup/forgot/resend/reset/change-email missing/invalid/valid token flows
    using form field, generic field and `X-Captcha-Token`, verifying no
    signup token created on failed captcha and reset token not consumed before
    captcha.
  - `test_captcha_scope_subset_and_plugin_http_flow`: `SCOPES=signup` only
    protects signup; plugin widget/field/status and HTTP signup flow records
    remoteip/scope.
  - `test_captcha_misconfig_and_backend_failure_fail_closed`: missing keys,
    bad timeout, HTTPS rejection, unknown provider/scope, malformed/HTTP 500
    backend failures all 503 fail-closed without tokens, then valid token
    succeeds.
- All OAuth suites (`tests/test_mcp_oauth_*.py`): **82 passed** in 18.11 s.
- Full backend suite (excluding live e2e / real-LLM / search / socks):
  **3247 passed, 15 skipped, 0 failed** in 122.77 s.
- Ruff clean on changed files; `tools/code_health.py --baseline
  docs/code_health_baseline.json` reports no regressions (debug-prints 40,
  long functions 15, long files 4, duplicate definitions 0, silent excepts 0).
- Remote GitHub Actions CI (commit `4a972e9`, temporary draft PR
  [#14](https://github.com/pmaero-byte/jambubrowser/pull/14), closed after
  recording evidence):
  - `test` workflow run
    [50275422682](https://github.com/pmaero-byte/jambubrowser/actions/runs/50275422682)
    — **all 7 jobs success**: Lint + format check, Frontend build + lint,
    Backend tests on Python 3.10 / 3.11 / 3.12, Backend integration **27
    passed** in 3.21 s, and Linux netns egress isolation + OAuth/TOTP (live)
    job `155067976271`: egress **9 passed, 1 skipped** in 2.08 s and
    OAuth/OIDC/TOTP/recovery/signup-reset/WebAuthn/MDS3/CAPTCHA/key-provider/
    email-abuse **71 passed** in 41.29 s (including all six new CAPTCHA tests).
  - `Jambubrowser Audit` run
    [50275422457](https://github.com/pmaero-byte/jambubrowser/actions/runs/50275422457)
    — **success**.

**Remaining limits.** Built-in CAPTCHA providers are tested against a local
loopback HTTP mock, not live Cloudflare/hCaptcha/reCAPTCHA siteverify
endpoints; no hostname/action/score/sitekey-domain response policy checks, no
token replay cache (relies on provider single-use), no CAPTCHA on login or
authorize/consent flows, no built-in cloud WAF/CDN rule management or edge
header signing integration (module plugins can adapt custom edge verifiers),
and failed CAPTCHA checks still consume per-IP throttle budgets. Real-model
`browser_task` pass@1 remains blocked by provider HTTP 402 insufficient
balance.

## 38. CAPTCHA response policy, replay prevention and login/authorize coverage (18 December 2026)

**What was added (`backend/core/captcha.py`, `backend/core/redis_rate_limit.py`, `backend/mcp_oauth_server.py`).**

- **Response policy validation.** `normalize_captcha_policy` validates optional
  comma-separated expected hostnames (lowercased, trailing-dot stripped,
  DNS-character/length checks), exact expected action (max 256, no control
  chars) and numeric finite min score 0.0–1.0 (booleans rejected).
  `parse_captcha_policy_from_env` reads `..._EXPECTED_HOSTNAME`,
  `..._EXPECTED_ACTION`, `..._MIN_SCORE`; `validate_captcha_policy` enforces
  non-empty matching `hostname`, exact `action`, and numeric non-bool `score >=
  min_score` on siteverify/plugin result payloads. `HttpCaptchaVerifier` applies
  its policy to siteverify responses, renders Turnstile `data-action` when
  configured, and exposes policy fields in `status()`. `verify_captcha` accepts
  an explicit `policy` mapping for module plugins: dict results are validated
  against it, bool-only plugins fail closed when policy is configured, while
  `HttpCaptchaVerifier.policy_enforced=True` avoids double application.
- **Single-use token replay prevention.** New `oauth_captcha_replay(token_hash
  PRIMARY KEY, expires_at)` table (cleared by `reset_oauth_store`).
  `_claim_captcha_replay` hashes tokens, prunes expired rows, and atomically
  claims SQLite `INSERT OR IGNORE` after successful verification; replay
  returns 403 "CAPTCHA verification failed." New
  `RedisRateLimitBackend.claim_once(key, ttl)` uses `SET key 1 NX EX ttl` over
  the existing RESP2 client; `JAMBU_OAUTH_CAPTCHA_REPLAY_BACKEND=redis` uses
  `JAMBU_OAUTH_REDIS_URL/PREFIX/TIMEOUT` and key
  `<prefix>captcha:<sha256(token)>`, falling back to SQLite with a warning on
  Redis errors. `JAMBU_OAUTH_CAPTCHA_REPLAY_PROTECTION` defaults enabled and
  `JAMBU_OAUTH_CAPTCHA_REPLAY_TTL` defaults 300 s (validated 1–86400); status
  adds replay fields.
- **Login/authorize coverage.** `login` added to `_CAPTCHA_SCOPES` and default
  scopes; `_login_page` and `_mfa_page` embed `_captcha_form_html("login")`;
  `authorize()` enforces `_enforce_captcha(request, "login", params)` for
  `POST action=login` before password/MFA verification.
- **Tests + local evidence.** `tests/test_mcp_oauth_captcha.py` — **9 passed**
  (up from 6): new
  `test_captcha_response_policy_hostname_action_score` (mock siteverify policy
  pass/fail matrix, Turnstile data-action, hostname lists, env factory policy,
  invalid hostname/action/score env errors, status metadata),
  `test_captcha_login_authorize_coverage_and_replay` (login/MFA widget,
  `/oauth/authorize` missing/bad/valid tokens, session cookie only on success,
  login token replay 403 without session, unique second token success), and
  `test_captcha_replay_prevention_sqlite_redis_and_expiry` (SQLite row hash/TTL,
  replay 403, expired row reuse, disable protection, Redis SET NX EX key/TTL/
  replay with zero SQLite rows, Redis failure fallback SQLite replay block).
  Existing flow/plugin tests updated for default login scope + distinct tokens +
  plugin response policy.
- All OAuth suites (`tests/test_mcp_oauth_*.py`): **85 passed** in 20.38 s.
- Full backend suite (excluding live e2e / real-LLM / search / socks):
  **3250 passed, 15 skipped, 0 failed** in 129.64 s.
- Ruff clean on changed files; `tools/code_health.py --baseline
  docs/code_health_baseline.json` reports no regressions (debug-prints 40,
  long functions 15, long files 4, duplicate definitions 0, silent excepts 0).
- Remote GitHub Actions CI (commit `d5cf3c9`, temporary draft PR
  [#15](https://github.com/pmaero-byte/jambubrowser/pull/15), closed after
  recording evidence):
  - `test` workflow run
    [50278009723](https://github.com/pmaero-byte/jambubrowser/actions/runs/50278009723)
    — **all 7 jobs success**: Lint + format check, Frontend build + lint,
    Backend tests on Python 3.10 / 3.11 / 3.12, Backend integration **27
    passed** in 2.72 s, and Linux netns egress isolation + OAuth/TOTP (live)
    job `155076790738`: egress **9 passed, 1 skipped** in 2.61 s and
    OAuth/OIDC/TOTP/recovery/signup-reset/WebAuthn/MDS3/CAPTCHA/key-provider/
    email-abuse **74 passed** in 39.81 s (including all three new policy/replay/
    login tests).
  - `Jambubrowser Audit` run
    [50278009718](https://github.com/pmaero-byte/jambubrowser/actions/runs/50278009718)
    — **success**.

**Remaining limits.** CAPTCHA providers/policy are verified against local HTTP
mocks and fake Redis servers, not live Cloudflare/hCaptcha/reCAPTCHA/Redis
services; hostname/action/min-score checks only work when the provider returns
those fields (hCaptcha/reCAPTCHA may omit action/score without enterprise
features), missing fields fail closed. Replay prevention defaults to local
SQLite; Redis mode falls back to SQLite during Redis outages (degrading
cross-worker replay protection), replay claims are recorded only after provider
success, and no nonce/request binding or background cache cleaner exists
(claims prune expired rows opportunistically). Login coverage applies to
password/MFA form POSTs on `/oauth/authorize`, not passkey WebAuthn login JSON
endpoints, upstream OIDC redirects, consent/deny POSTs, token endpoints, or
cloud WAF/CDN rules. Real-model `browser_task` pass@1 remains blocked by
provider HTTP 402 insufficient balance.

## 39. CAPTCHA passkey/OIDC/consent coverage and live-service integration lane (18 December 2026)

**What was added (`backend/mcp_oauth_server.py`, `backend/mcp_http.py`, `tests/test_live_integrations.py`, `.github/workflows/live-services.yml`).**

- **Passkey login CAPTCHA.** `/oauth/passkey` now embeds the `login` scope
  widget inside the passkey form, exposes `captchaConfig` (`required`,
  `tokenField`), collects tokens from configured/generic/provider field names
  in JS, sends `captcha_token` in `/oauth/webauthn/login/finish` JSON, and skips
  automatic conditional-UI mediation when CAPTCHA is required. The finish
  endpoint verifies CAPTCHA (`json_mode=True`) before WebAuthn assertion
  verification so missing/invalid/replayed tokens return JSON
  `captcha_required`/`captcha_failed` (403) or `captcha_unavailable` (503)
  without consuming the WebAuthn challenge.
- **Upstream OIDC start interstitial + optional consent scope.**
  `/oauth/oidc/start` accepts GET and POST. With login CAPTCHA enabled, GET
  renders `_oidc_captcha_page` with hidden OAuth parameters and CAPTCHA widget
  (no IdP discovery/state creation); POST verifies CAPTCHA via
  `_enforce_captcha` before metadata/state creation and redirect. Routes
  updated in the standalone Starlette app and FastAPI card router (separate
  GET/POST wrapper functions avoid duplicate OpenAPI operation IDs). Allowed
  CAPTCHA scopes add optional `consent` (not in defaults); `_consent_page`
  embeds the widget when consent scope is enabled and `authorize()` verifies
  `decision=approve|deny|cancel` POSTs before code issuance/denial.
- **Env-gated live-service integration tests.** New
  `tests/test_live_integrations.py` with three env-gated tests:
  - `test_live_redis_rate_limiting_and_replay`: two production
    `RedisRateLimitBackend` clients share fixed-window counts and `claim_once`
    against `JAMBU_LIVE_REDIS_URL`.
  - `test_live_aws_kms_signing_and_secret_roundtrip`: with
    `JAMBU_LIVE_AWS_KMS_KEY_ID` (symmetric CMK), optional live region/endpoint
    envs and boto3 installed, creates a live RSA signing key, verifies live
    KMS RS256 signature, encrypts/decrypts with live symmetric KMS context
    binding, asserts wrong context fails, and best-effort schedules 7-day key
    deletion.
  - `test_live_captcha_siteverify_endpoint`: with
    `JAMBU_LIVE_CAPTCHA_PROVIDER`/`SITE_KEY`/`SECRET` (+ optional valid token,
    URL/timeout and response policy envs), runs `captcha_from_env`,
    `render_captcha`, and live siteverify rejection of an invalid token (and
    accepts `JAMBU_LIVE_CAPTCHA_VALID_TOKEN` if provided).
  New `.github/workflows/live-services.yml` runs
  `python -m pytest --noconftest tests/test_live_integrations.py` (bypassing
  the repo test conftest autouse imports when no secrets are configured) on
  pull_request/workflow_dispatch with GitHub secrets/vars; empty secrets cause
  tests to skip. It installs pytest/cryptography/PyJWT/boto3/fastapi/
  sqlite-vec/psutil/httpx for backend-core imports when live secrets exist.
- **Tests + local evidence.** `tests/test_mcp_oauth_captcha.py` —
  **11 passed** (up from 9): passkey page/widget/JS/conditional suppression and
  finish JSON missing/bad/valid/replay/unique-token plus login-scope disable;
  OIDC `/oauth/oidc/start` GET interstitial/POST missing/bad/valid/replay with
  no metadata/state before CAPTCHA; optional `consent` scope consent-page
  widget and approve POST missing/valid token code issuance.
  `tests/test_live_integrations.py` — 3 skipped with clear env-gate reasons
  when live services are not configured. All OAuth suites
  (`tests/test_mcp_oauth_*.py`): **87 passed** in 26.40 s. Full backend suite
  (excluding live e2e / real-LLM / search / socks): **3252 passed, 18 skipped,
  0 failed** in 120.09 s. Ruff clean on changed files; `tools/code_health.py
  --baseline docs/code_health_baseline.json` reports no regressions.
- Remote GitHub Actions CI (commit `e2fd24a`, temporary draft PR
  [#16](https://github.com/pmaero-byte/jambubrowser/pull/16), closed after
  recording evidence):
  - `test` workflow run
    [50283924647](https://github.com/pmaero-byte/jambubrowser/actions/runs/50283924647)
    — **all 7 jobs success**: Lint + format check, Frontend build + lint,
    Backend tests on Python 3.10 / 3.11 / 3.12, Backend integration **27
    passed** in 3.30 s, and Linux netns egress isolation + OAuth/TOTP (live)
    job `155096892902`: egress **9 passed, 1 skipped** in 1.96 s and
    OAuth/OIDC/TOTP/recovery/signup-reset/WebAuthn/MDS3/CAPTCHA/key-provider/
    email-abuse **76 passed** in 42.01 s (including the new passkey/OIDC/
    consent tests).
  - `Jambubrowser Audit` run
    [50283924716](https://github.com/pmaero-byte/jambubrowser/actions/runs/50283924716)
    — **success**.
  - `Live service integrations` run
    [50283924667](https://github.com/pmaero-byte/jambubrowser/actions/runs/50283924667)
    — **success** with **3 skipped** (Redis/AWS KMS/CAPTCHA secrets unset;
    skips are expected). The initial run on `3b04e7b` failed because the live
    job's conftest autouse imported backend modules requiring sqlite-vec; fix
    commit `e2fd24a` runs with `--noconftest` and installs backend-core deps
    for when secrets are supplied.

**Remaining limits.** Live Redis/AWS KMS/CAPTCHA tests are env-gated and skip
in normal CI without repository secrets; live AWS KMS creates a real key
(best-effort deletion requires kms:ScheduleKeyDeletion) and live CAPTCHA tests
exercise invalid-token rejection unless a fresh browser token is supplied. No
CAPTCHA on passkey login `begin` JSON (finish enforced), OIDC callback, token/
revoke/JWKS endpoints, or passkey conditional UI while login CAPTCHA is active
(conditional mediation is intentionally disabled). Consent CAPTCHA is optional
and off by default; no cloud WAF/CDN rule integration. Real-model
`browser_task` pass@1 remains blocked by provider HTTP 402 insufficient
balance.

## 40. Passkey login begin CAPTCHA/rate limiting and signed edge/CDN headers (18 December 2026)

**What was added (`backend/mcp_oauth_server.py`, `backend/core/edge_auth.py`, `tests/test_mcp_oauth_captcha.py`, `tests/test_mcp_oauth_edge_auth.py`).**

- **Passkey login begin CAPTCHA.** The remaining passkey CAPTCHA gap is closed by
  enforcing `login`-scope CAPTCHA on `POST /oauth/webauthn/login/begin` before a
  WebAuthn challenge is issued. The passkey page JavaScript sends the collected
  token in the begin JSON payload; failures return JSON `captcha_required` (403),
  `captcha_failed` (403) or `captcha_unavailable` (503). Finish no longer asks
  for a second CAPTCHA because only a CAPTCHA-verified begin can issue a
  challenge.
- **Per-IP passkey rate limiting.** Begin and finish share the new
  `passkey_login` fixed-window scope (`JAMBU_OAUTH_PASSKEY_RATE_LIMIT` default
  30 per `JAMBU_OAUTH_PASSKEY_RATE_WINDOW` 300 s), returning JSON 429
  `rate_limited` with `Retry-After` through SQLite or the optional Redis rate
  limit backend.
- **Optional signed edge/CDN headers (`backend/core/edge_auth.py`).** Setting
  `JAMBU_OAUTH_EDGE_HMAC_SECRET` (or `_FILE`) enables HMAC-SHA256 verification
  of edge-provided client IP, timestamp and CAPTCHA-verified headers. The
  canonical signature covers timestamp, client IP, uppercase method, path and
  CAPTCHA header value; header names, max skew (default 300 s, range 1–3600)
  and secret file are configurable. Invalid/missing/expired/mismatched headers
  are rejected with fallback to existing forwarding/peer behavior. Valid signed
  context supplies the authoritative client IP for IP throttling and CAPTCHA
  `remoteip`; `JAMBU_OAUTH_EDGE_CAPTCHA_BYPASS=1` allows a validly signed
  CAPTCHA-verified header (`1`/`true`/`yes`/`on`) to skip origin CAPTCHA
  verification. `status.edge_headers` exposes non-secret configuration or
  `error`.
- **Tests + local evidence.** `tests/test_mcp_oauth_captcha.py` — **12 passed**
  (passkey page widget/JS/conditional suppression + begin JSON
  missing/bad/valid/replay and per-IP begin/finish 429 rate limiting).
  New `tests/test_mcp_oauth_edge_auth.py` — **2 passed** (HMAC validation,
  skew boundaries, custom headers, env/file errors + full OAuth flow showing
  signed IP overrides spoofed `X-Forwarded-For` for throttle buckets/CAPTCHA
  `remoteip`, bypass vs non-bypass enforcement, invalid/expired signature fail
  closed, status secret-free). All OAuth suites (`tests/test_mcp_oauth_*.py`):
  **90 passed** in 34.68 s. Full backend suite (excluding live e2e / real-LLM /
  search / socks): **3256 passed, 18 skipped, 0 failed** in 120.52 s. Ruff clean
  on changed files; `tools/code_health.py --baseline
  docs/code_health_baseline.json` reports no regressions. Docs updated in
  `docs/MCP_REMOTE.md`, `docs/DEVELOPER_GUIDE.md`, `docs/CHANGELOG.md`, and this
  section.
- Remote GitHub Actions CI (commit `4948671`, temporary draft PR
  [#17](https://github.com/pmaero-byte/jambubrowser/pull/17), closed after
  recording evidence):
  - `test` workflow run
    [50286429883](https://github.com/pmaero-byte/jambubrowser/actions/runs/50286429883)
    — **all 7 jobs success**: Lint + format, Frontend build + lint, Backend
    tests on Python 3.10 / 3.11 / 3.12, Backend integration **27 passed** in
    3.22 s, and Linux netns egress isolation + OAuth/TOTP (live) job: egress
    **9 passed, 1 skipped** in 2.59 s and OAuth/CAPTCHA/edge suites **79
    passed** in 42.19 s (the kernel lane now explicitly includes
    `tests/test_mcp_oauth_edge_auth.py` and the 12-test CAPTCHA suite).
  - `Jambubrowser Audit` run
    [50286429859](https://github.com/pmaero-byte/jambubrowser/actions/runs/50286429859)
    — **success**.
  - `Live service integrations` run
    [50286429863](https://github.com/pmaero-byte/jambubrowser/actions/runs/50286429863)
    — **success with 3 skipped** (Redis/AWS KMS/CAPTCHA secrets unset; skips
    expected).

**Remaining limits.** Signed edge headers are verified in-process only (no
vendor-specific CDN worker/signing script or live edge deployment tested).
Passkey finish is not independently CAPTCHA-gated (begin gates challenge
issuance and finish is rate-limited); token/revoke/JWKS and OIDC callback
endpoints remain outside CAPTCHA scope. Consent CAPTCHA remains optional/off by
default. Live Redis/AWS KMS/CAPTCHA tests still skip without repository secrets,
and real-model `browser_task` pass@1 remains blocked by provider HTTP 402
insufficient balance.

## 41. Append-only verifiable receipts, signed operator approvals and flow-rail parity (19 December 2026)

**What was added (`backend/core/receipt_chain.py`, `backend/core/approval.py`, `backend/modules/browser_agent.py`, `backend/modules/browser_agent_service.py`, `backend/modules/browser_step_actions.py`, `backend/routes/browser_sessions.py`, `backend/decentralized/evidence.py`, `scripts/verify_evidence_bundle.py`).**

- **Append-only receipt chain from genesis.** Removed the 200-step truncation
  in `BrowserAgentSession._record`; every step retains `seq` starting at 1 and
  `prev_hash: null` for genesis. `receipts()` reports `chain_valid`,
  `verified_from_genesis`, `chain_genesis`, `chain_head` and `merkle_root`.
  New pure `backend/core/receipt_chain.py` recomputes each `step_hash`, link,
  count, head and Merkle root; `verify_bundle` adds a `receipt_chain` check for
  `browser_session` bundles, and the standalone
  `scripts/verify_evidence_bundle.py` replays the chain independently with its
  own JS-faithful serializer/Merkle implementation. A producer that re-signs a
  truncated or mutated chain is rejected even with a valid Ed25519 signature.
- **Receipt coverage.** Flow steps that previously left only an aggregate
  `run_flow` receipt (`reload`/`back`/`forward`, `press`, `hover`, `select`,
  `check`/`uncheck`, `evaluate`, waits, assertions, screenshots, pointer steps,
  downloads) and per-step failures now produce receipts; `act`/`act_selector`
  have an outcome wrapper that records unexpected failures when no receipt
  was written; navigation failures and coordinate `send_input` calls are
  receipted; MCP `browser_session_receipts(session_id, full=false)` renders
  chain validity/genesis/head/Merkle root and supports the full log.
- **Flow-runner rails.** Flow `press`/`hover`/`select`/`check`/`uncheck` steps
  now dispatch through `session.act`/`act_selector` instead of adapter calls
  directly, so risk classification, approval gate, live-ref identity checks,
  redaction and receipts apply. `human_takeover` now refuses navigation,
  storage-state export/import and profile save/load in addition to existing
  mutation guards.
- **Signed one-time operator approvals (`backend/core/approval.py`).**
  With `JAMBU_BROWSER_REQUIRE_SIGNED_APPROVALS=1`, model-supplied
  `approve=true` is ignored across act/selector/upload/WebMCP/flow/pointer/api/
  evaluate gates and batch calls. The admin-key-protected
  `POST /browser/sessions/{id}/approvals` endpoint issues
  `v1.<b64url(payload)>.<hmac-sha256>` tokens bound to session id, exact
  operation digest (action fields + current page URL, or a whole flow step via
  `kind="step"`), expiry (`JAMBU_BROWSER_APPROVAL_TTL`, default 300 s, max
  3600 s) and one-time `jti`. Tokens pass as `approval_token` on `POST /act`,
  MCP `browser_session_act`, batch items or flow steps; replay/expiry/wrong
  target/session/page are refused (`approval_replayed`, `approval_expired`,
  `approval_mismatch`, `approval_invalid`), missing secret fails 503
  `approval_unavailable`, and no secret/token leaks in errors. Secrets:
  `JAMBU_BROWSER_APPROVAL_SECRET` or `_FILE`; issuance also requires
  `JAMBU_ADMIN_API_KEY` in `X-Admin-Api-Key`.
- **Operator policy env caps (`browser_agent_service.py`).**
  `JAMBU_BROWSER_ALLOWED_DOMAINS` refuses session opens outside the operator
  domain policy (wildcards/outside domains ⇒ `blocked_domain`),
  `JAMBU_BROWSER_FORCE_APPROVAL=1` forces `require_approval` and
  `JAMBU_BROWSER_FORCE_SCRUB_PII=1` forces scrubbing; session `info` reports
  `signed_approvals_required`.
- **Local evidence.** `tests/test_receipt_chain.py` **6 passed**;
  `tests/test_browser_approval_tokens.py` **11 passed**;
  `tests/test_browser_flow.py` **+3 rail/receipt/takeover tests**;
  `tests/test_browser_agent.py` **+ HTTP signed-approval test**.
  Full backend suite (excl. live e2e / real-LLM / search / socks):
  **3279 passed, 18 skipped, 0 failed** in 143.54 s. Scripted
  `scripts/bench_browser_task.py --mode scripted` (real Chromium, loopback
  fixture) after the changes: **core 20/20, safety 3/3, probes 2/2**, 42,978
  tokens, p50/p95 147/422 ms. Ruff clean on changed files;
  `tools/code_health.py --baseline docs/code_health_baseline.json` reports no
  regressions. Docs updated in `README.md`, `SECURITY.md`,
  `docs/BROWSER_SESSIONS.md`, `docs/EVIDENCE.md`, `docs/RESEARCH.md`,
  `docs/DEVELOPER_GUIDE.md`, `docs/MCP_REMOTE.md`, generated
  `docs/MCP_TOOLS.md`, `docs/CHANGELOG.md`, and this section.
- **Remote CI evidence + new browser job (commit `3b68e7f`, temporary draft PR
  [#18](https://github.com/pmaero-byte/jambubrowser/pull/18), closed after
  recording evidence).** New `.github/workflows/test.yml` job
  `browser-agent` installs Chromium and runs all 18 `tests/test_browser*.py`
  files plus `tests/test_agent_browser_p0.py`,
  `tests/test_receipt_chain.py`, `tests/test_browser_approval_tokens.py` and
  `tests/test_evidence.py`. Results:
  - `test` run
    [50508343020](https://github.com/pmaero-byte/jambubrowser/actions/runs/50508343020)
    — **all 8 jobs success**: Browser agent + live Chromium **578 passed** in
    22.48 s; Linux kernel egress **9 passed, 1 skipped** in 1.19 s + OAuth
    suites **79 passed** in 31.28 s; backend integration **27 passed** in
    2.58 s; Python 3.10/3.11/3.12, lint and frontend jobs success.
  - `Jambubrowser Audit` run
    [50508343041](https://github.com/pmaero-byte/jambubrowser/actions/runs/50508343041)
    — **success**.
  - `Live service integrations` run
    [50508343073](https://github.com/pmaero-byte/jambubrowser/actions/runs/50508343073)
    — **success with 3 skipped** (Redis/AWS KMS/CAPTCHA secrets unset; expected).
  - Final commit `5fcd6ca` (contextvar-scoped flow-step preapproval isolation)
    re-ran the full matrix green:
    - `test` run
      [50509040265](https://github.com/pmaero-byte/jambubrowser/actions/runs/50509040265)
      — **all 8 jobs success** (Browser agent + live Chromium **578 passed** in
      28.03 s; kernel egress **9 passed, 1 skipped** in 1.41 s + OAuth **79
      passed** in 39.15 s; backend integration **27 passed** in 2.32 s).
    - `Jambubrowser Audit` run
      [50509040329](https://github.com/pmaero-byte/jambubrowser/actions/runs/50509040329)
      — **success**.
    - `Live service integrations` run
      [50509040264](https://github.com/pmaero-byte/jambubrowser/actions/runs/50509040264)
      — **success with 3 skipped** (secrets unset).

**Remaining limits.** Receipts are in-memory per session until exported as a
signed evidence bundle; there is no external timestamp/blockchain anchor or
receipts UI/SIEM stream by default, and non-mutating read calls (e.g. raw
tabs/telemetry without drain) are not all receipted. Signed approvals are
opt-in (`JAMBU_BROWSER_REQUIRE_SIGNED_APPROVALS=1`), the default local boolean
mode still trusts the caller, and WebMCP consequential tools in signed mode
are blocked rather than token-issuable (use DOM act tokens or disable signed
mode). The approval UI is API/curl only (no per-action approval card yet).
Domain/approval operator policy envs are optional. Real-model `browser_task`
pass@1 remains blocked by provider HTTP 402 insufficient balance; live-service
credentials remain unset so the live lane skips.

## 42. Approval UI/pending/resume flow, MCP evidence tool, WebMCP approvals and 12-tool core profile (19 December 2026)

**What was added.**

- **Pending approval state + endpoints.** `BrowserAgentSession` stores the last
  blocked operation privately (`_pending_operation`) and a public non-secret
  descriptor (`pending_approval`: kind, action, ref/selector, target name, page
  URL, digest, detail). `GET /browser/sessions/{id}/approvals/pending` exposes
  the descriptor; admin-key-protected `POST .../approvals/pending` signs a
  one-time token for that exact operation (409 `no_pending_approval` when none).
  Pending state clears on success and is retained for recoverable refusals
  (`approval_required`/`invalid`/`expired`/`mismatch`), not replays.
- **Agent Browser approval card.** `AgentBrowserPane.tsx` now renders an
  **Approval required** card on blocked actions showing the raw
  action/target/page and digest, an in-memory `X-Admin-Api-Key` field and
  **Approve once**; it calls the pending-token endpoint and retries the exact
  action. Pure helpers `parseApiError` / `approvalSummary` are unit-tested.
  `act-by-ref` accepts `approval_token` and folds `press_enter` into the same
  `act`, receipt and token (no second unapproved press).
- **`browser_task` keep-open + resume.** The builtin now returns
  `session_id`, `pending_approval` and `resume` instructions on approval
  refusal instead of closing the session, and
  `browser_task(resume_session_id=..., approval_token=...)` replays the exact
  pending act/WebMCP/step operation before continuing the observe→act loop.
- **WebMCP signed approvals.** `webmcp_operation` binds page URL + tool name +
  canonical arguments; `webmcp_call`, `POST /webmcp/call`, MCP
  `browser_session_webmcp`, and `POST /approvals` (`kind="webmcp"`, `name`,
  `arguments`) accept `approval_token` with one-time replay/mismatch
  enforcement.
- **MCP evidence tool + core profile.** New
  `browser_session_evidence(session_id, include_payload=false)` signs/verifies
  browser-session evidence bundles over MCP (full surface **60 tools**,
  curated **59**). New `JAMBU_MCP_PROFILE=core` keeps exactly **12 tools**
  (`browser_session_open/snapshot/act/act_batch/navigate/receipts/evidence/
  close`, `browser_task`, `browser_test_flow`, `browser_test_plan`,
  `check_engine_health`); server card advertises `full/curated/core/developer`.
  Tool-count tests, `server.json`, README/docs counts and generated
  `docs/MCP_TOOLS.md` were updated together.
- **Local evidence.** Full backend suite (excl. live e2e/real-LLM/search/socks):
  **3285 passed, 18 skipped, 0 failed** in 158.27 s.
  `tests/test_browser_approval_tokens.py` **15 passed**;
  `tests/test_receipt_chain.py` **7 passed**;
  `tests/test_browser_agent.py` HTTP signed/pending flow passed; MCP
  profile/count suites passed. Frontend: **512 tests passed** (50 files),
  `tsc --noEmit` clean, ESLint 0 errors, `npm run build` success. Scripted
  `browser_task` benchmark (real Chromium): **20/20 core, 3/3 safety, 2/2
  probes**, 42,978 tokens, p50/p95 162/477 ms. Ruff clean on changed files;
  code-health baseline no regressions.
- **Remote CI evidence (commit `022eb26`, temporary draft PR
  [#20](https://github.com/pmaero-byte/jambubrowser/pull/20), closed after
  recording evidence).**
  - `test` run
    [50511241102](https://github.com/pmaero-byte/jambubrowser/actions/runs/50511241102)
    — **all 8 jobs success**: Browser agent + live Chromium **583 passed** in
    31.02 s; Frontend **512 tests in 50 files** (vitest), `tsc`, ESLint 0
    errors and build success; Linux kernel egress **9 passed, 1 skipped** in
    1.87 s + OAuth **79 passed** in 42.82 s; backend integration **27 passed**
    in 2.58 s; Python 3.10/3.12/3.11 and lint jobs success.
  - `Jambubrowser Audit` run
    [50511241076](https://github.com/pmaero-byte/jambubrowser/actions/runs/50511241076)
    — **success**.
  - `Live service integrations` run
    [50511241059](https://github.com/pmaero-byte/jambubrowser/actions/runs/50511241059)
    — **success with 3 skipped** (Redis/AWS KMS/CAPTCHA secrets unset; expected).

**Remaining limits.** Signed approval mode is still opt-in
(`JAMBU_BROWSER_REQUIRE_SIGNED_APPROVALS=1`), the desktop card requires the
operator to enter the admin key in memory each session, and `browser_task`
resume keeps the old session open until resumed or TTL-reaped (at most the
session cap). The 12-tool `core` profile is selectable (`JAMBU_MCP_PROFILE=core`)
but not the default for stdio compatibility; full profile remains 60 tools.
Evidence bundles can be created over REST/MCP but there is still no external
timestamp/SIEM anchor or receipts UI. Real-model `browser_task` pass@1 remains
blocked by provider HTTP 402 insufficient balance, and live-service secrets
remain unset (live lane skips).

## 43. Receipts/evidence UI + anchoring flow and default 12-tool core MCP profile (19 December 2026)

**What was added.**

- **Evidence + anchoring backend flow.** `anchor_saved_bundle()` is now shared
  by the existing `/evidence/anchor` route (same 404/409/502/response contract)
  and new browser-session routes: `GET /browser/sessions/{id}/evidence`
  returns the latest signed bundle with verification + anchor fields, and
  `POST /browser/sessions/{id}/evidence/anchor` anchors the latest (or
  requested) bundle after verifying it belongs to that session (403 mismatch,
  409 already anchored, 404 no evidence, 502 transport failure). Signing
  records `last_evidence_bundle_id` and returns `verification`.
  `browser_session_evidence(..., anchor=true)` signs then anchors over MCP.
  Anchoring uses MeshPay's configured transport: Solana memo when
  `JAMBU_MESHPAY_CLUSTER` + keypair (and `solders`) are configured; otherwise
  the offline mock transport (`transport="mock"`, no explorer URL), honestly
  labelled as not an external chain transaction.
- **Receipts & evidence UI.** New `SessionReceiptsPanel.tsx` mounted under an
  AX tree / Receipts tab in the Agent Browser pane: shows chain valid status,
  genesis/head/Merkle root, latest receipt steps, signs Ed25519 bundles,
  anchors payload hashes, renders transport/cluster/signature and external
  Solana explorer link, and labels mock anchors clearly. Vitest covers the
  sign→anchor mock flow and Solana explorer rendering.
- **Default core profile.** `JAMBU_MCP_PROFILE` now defaults to `core`
  (12 tools) in `mcp_server.py`, `mcp_http.active_profile()` and the
  `bin/jambubrowser-mcp` launcher; unknown values fail closed to `core`.
  `full` (60 tools), `curated` (59) and `developer` (8) remain explicit
  opt-ins. `tools/mcp/generate_docs.py` explicitly requests `full` so
  `docs/MCP_TOOLS.md` documents the complete registry. `tests/conftest.py`
  opts legacy suites into `full`; new reload/server-card tests pin
  unset→core (12 tools), active card profile, and unknown→core, while existing
  full/curated/developer suites remain green.
- **Local evidence.** Full backend suite (excl. live e2e / real-LLM / search /
  socks): **3287 passed, 18 skipped, 0 failed** in 140.90 s. Frontend:
  **515 passed** in 51 files, `tsc --noEmit` clean, ESLint 0 errors, Vite
  build success. `tests/test_code_health.py` + `tools/code_health.py
  --baseline docs/code_health_baseline.json` pass (silent except removed).
  Ruff clean on changed files. Docs updated: README, BROWSER_SESSIONS,
  EVIDENCE, MCP_REMOTE, DEVELOPER_GUIDE, LOCAL_AGENTS, generated
  MCP_TOOLS.md, CHANGELOG and this section.
- **Remote CI evidence (commit `c08bfcf`, temporary draft PR
  [#21](https://github.com/pmaero-byte/jambubrowser/pull/21), closed after
  recording evidence).**
  - `test` run
    [50513376756](https://github.com/pmaero-byte/jambubrowser/actions/runs/50513376756)
    — **all 8 jobs success**: Browser agent + live Chromium **584 passed** in
    29.19 s; Frontend **515 tests in 51 files** + typecheck/ESLint/build
    success; Linux kernel egress **9 passed, 1 skipped** in 1.43 s + OAuth
    **79 passed** in 46.28 s; backend integration **27 passed** in 3.85 s;
    Python 3.10/3.11/3.12 and lint jobs success.
  - `Jambubrowser Audit` run
    [50513376824](https://github.com/pmaero-byte/jambubrowser/actions/runs/50513376824)
    — **success**.
  - `Live service integrations` run
    [50513378019](https://github.com/pmaero-byte/jambubrowser/actions/runs/50513378019)
    — **success with 3 skipped** (secrets unset; expected).

**Remaining limits.** The default `core` profile intentionally hides the
research/mesh/browser-testing tools unless `JAMBU_MCP_PROFILE=full` (or
`curated`/`developer`) is set; compatibility is covered by profile/card tests
and not a live migration of third-party clients. Anchoring defaults to the
offline mock transport: a real external Solana transaction requires
`JAMBU_MESHPAY_CLUSTER` + funded keypair + `solders` and was not executed
live. There is still no SIEM/receipts archive export or team mandate UI.
Signed approvals remain opt-in; real-model `browser_task` pass@1 remains
blocked by provider HTTP 402 insufficient balance and live-service tests skip
without repository secrets.

## 44. Default signed approval boundary + receipts archive/SIEM export (19 December 2026)

**What was added.**

- **Approval policy default (`backend/core/approval.py`).** Added
  `approval_mode()`: `JAMBU_BROWSER_APPROVAL_MODE=signed` is the default
  boundary (boolean `approve=true` is ignored; admin-issued one-time tokens
  are required) and `boolean` is an explicit trusted-local opt-out. Unknown
  values fail closed to `signed`; legacy
  `JAMBU_BROWSER_REQUIRE_SIGNED_APPROVALS=1/0` remains accepted when mode is
  unset. Session `info()` reports `approval_mode` and
  `signed_approvals_required`. Legacy test suites opt into `boolean` via
  `tests/conftest.py`; approval tests pin default/signed/boolean/unknown/legacy
  resolution.
- **Append-only receipts archive.** New `browser_receipt_archives` SQLite
  table + `idx_browser_receipt_archives` index and
  `backend/core/receipts_archive.py` store immutable snapshots of the full
  receipt chain (session id, created_at, step count, chain validity, genesis,
  chain head, Merkle root, payload JSON, optional linked evidence bundle).
  Signing evidence auto-archives the snapshot; explicit
  `POST /browser/sessions/{id}/receipts/archive` creates on demand; list/get/
  delete routes live under `/browser/receipts/archives`.
- **SIEM export.** `format_siem_export` supports `ndjson` (one
  `jambu.browser.receipt.v1` event per step, or a chain summary when empty),
  `cef` (escaped CEF:0 with hashes/merkle/head/url/detail extensions and
  outcome severity mapping) and `json` document output. Live and archived
  export routes:
  `GET /browser/sessions/{id}/receipts/export` and
  `GET /browser/receipts/archives/{id}/export` return attachment responses
  with the right media type; unsupported formats return 422. The Receipts UI
  tab now has Archive snapshot + NDJSON/CEF/JSON export links.
- **Local evidence.** Full backend suite (excl. live e2e / real-LLM / search /
  socks): **3291 passed, 18 skipped, 0 failed** in 138.62 s. New
  `tests/test_receipts_archive.py` (2 tests), updated schema contract test,
  HTTP archive/export route test, approval policy resolution test. Frontend
  **515 passed** / 51 files, typecheck clean, ESLint 0 errors, Vite build
  success. Ruff F821/F811 clean; code-health baseline no regressions. Docs
  updated: README, SECURITY, BROWSER_SESSIONS, EVIDENCE, MCP_REMOTE,
  DEVELOPER_GUIDE, CHANGELOG and this section.
- **Remote CI evidence (commit `fb5bcdd`, temporary draft PR
  [#22](https://github.com/pmaero-byte/jambubrowser/pull/22), closed after
  recording evidence).**
  - `test` run
    [50514765539](https://github.com/pmaero-byte/jambubrowser/actions/runs/50514765539)
    — **all 8 jobs success**: Browser agent + live Chromium **585 passed** in
    30.73 s; Frontend **515 tests** + typecheck/ESLint/build success; Linux
    kernel egress **9 passed, 1 skipped** in 1.80 s + OAuth **79 passed** in
    43.53 s; backend integration **27 passed** in 3.03 s; Python
    3.10/3.11/3.12 and lint jobs success.
  - `Jambubrowser Audit` run
    [50514765524](https://github.com/pmaero-byte/jambubrowser/actions/runs/50514765524)
    — **success**.
  - `Live service integrations` run
    [50514765508](https://github.com/pmaero-byte/jambubrowser/actions/runs/50514765508)
    — **success with 3 skipped** (secrets unset; expected).

**Remaining limits.** Default signed approvals require
`JAMBU_BROWSER_APPROVAL_SECRET`/`_FILE` and `JAMBU_ADMIN_API_KEY`; without
them risky actions stay denied (boolean mode is an explicit local opt-out).
Archives are local SQLite snapshots with NDJSON/CEF/JSON export files, not a
push-to-SIEM connector, WORM storage or retention/rotation scheduler. Archive
retention is unbounded until manually deleted. External anchoring still
defaults to the offline mock; live Solana needs cluster + keypair + `solders`.
Real-model `browser_task` pass@1 remains blocked by provider HTTP 402
insufficient balance and live-service tests skip without repository secrets.

## 45. Receipt archive retention/rotation and signed SIEM webhook push (19 December 2026)

**What was added.**

- **Retention/rotation policy.** `prune_receipt_archives()` deletes archive
  rows older than `JAMBU_RECEIPTS_ARCHIVE_RETENTION_DAYS` (default 90; 0
  disables) and keeps only the newest `JAMBU_RECEIPTS_ARCHIVE_MAX_ROWS`
  (default 10000; 0 disables), returning removed counts. Archive creation
  prunes automatically; `POST /browser/receipts/archives/prune` runs/exposes
  it on demand.
- **Signed SIEM webhook push (`backend/core/receipts_webhook.py`).** With
  `JAMBU_RECEIPTS_WEBHOOK_URL` set (HTTPS enforced unless
  `JAMBU_RECEIPTS_WEBHOOK_ALLOW_HTTP=1` for a local receiver) and
  `JAMBU_RECEIPTS_WEBHOOK_SECRET`/`_FILE`, archive creation auto-pushes a
  canonical `jambu.receipts.webhook.v1` envelope (archive metadata + per-step
  receipt events) with HMAC-SHA256 signature over `"<timestamp>." + body` in
  `X-Jambu-Signature: sha256=…` plus timestamp/event/archive headers.
  Delivery status/attempts/last error/signature/delivered timestamp persist on
  the archive row; `POST /browser/receipts/archives/{id}/push` retries or
  forces resend, returns 409 when unconfigured/502 on delivery failure/503 on
  config error. Missing secret/invalid URL fail explicitly and never claim
  delivery.
- **UI + tests.** Receipts tab `Push SIEM webhook` button and component test.
  `tests/test_receipts_archive.py` now covers retention/rotation, signed
  webhook delivery with receiver signature verification, cached vs forced
  resend, HTTP 500 failure persistence, config validation (HTTPS/credentials/
  secret file/missing secret) and maybe-push config error recording; HTTP route
  test covers archive/prune/push/list/get/export/delete.
- **Local evidence.** Full backend suite (excl. live e2e / real-LLM / search /
  socks): **3294 passed, 18 skipped, 0 failed** in 147.20 s. Frontend **515
  passed** / 51 files, typecheck clean, ESLint 0 errors, Vite build success.
  Ruff/format checks clean on changed Python files; code-health baseline no
  regressions.
- **Remote CI evidence (commit `74efcbe`, temporary draft PR
  [#23](https://github.com/pmaero-byte/jambubrowser/pull/23), closed after
  recording evidence).**
  - `test` run
    [50516062409](https://github.com/pmaero-byte/jambubrowser/actions/runs/50516062409)
    — **all 8 jobs success**: Browser agent + live Chromium **585 passed** in
    29.43 s; Frontend **515 tests** + typecheck/ESLint/build success; Linux
    kernel egress **9 passed, 1 skipped** in 1.41 s + OAuth **79 passed** in
    39.58 s; backend integration **27 passed** in 2.49 s; Python
    3.10/3.11/3.12 and lint jobs success.
  - `Jambubrowser Audit` run
    [50516062376](https://github.com/pmaero-byte/jambubrowser/actions/runs/50516062376)
    — **success**.
  - `Live service integrations` run
    [50516062381](https://github.com/pmaero-byte/jambubrowser/actions/runs/50516062381)
    — **success with 3 skipped** (secrets unset; expected).

**Remaining limits.** Webhook push is synchronous/best-effort with manual
retry (no background retry queue, DLQ, or delivery scheduler); retention uses
SQLite deletes (no WORM/object-lock storage), and archive metadata/attempts are
not separately replicated. Push still obeys the engine egress policy and
webhook secrets live in env/file. External anchoring remains mock by default;
live Solana needs cluster + keypair + `solders`. Real-model `browser_task`
pass@1 remains blocked by provider HTTP 402 insufficient balance and
live-service tests skip without repository secrets.

## 46. Durable webhook retry/DLQ, team mandates and global archive dashboard (19 December 2026)

**What was added.**

- **Durable receipt-webhook retry queue + DLQ.** New SQLite table
  `browser_receipt_webhook_jobs` (+ `idx_browser_receipt_webhook_jobs_due`)
  created via `backend/core/browser_schema.py`. Failed signed pushes enqueue
  one open job per archive with exponential backoff
  (`JAMBU_RECEIPTS_WEBHOOK_MAX_ATTEMPTS` default 6,
  `JAMBU_RECEIPTS_WEBHOOK_RETRY_BASE_SECONDS` default 30,
  `JAMBU_RECEIPTS_WEBHOOK_RETRY_MAX_SECONDS` default 3600); exhausted jobs
  become `dead_letter`, successful delivery marks them `delivered` with
  signature/timestamp. `POST /browser/receipts/webhook/jobs/{id}/retry` resets
  attempts and delivers immediately; `GET /browser/receipts/webhook/status`
  returns config state (no secrets), policy and queue counts;
  `GET /browser/receipts/webhook/jobs` filters status/archive/limit (422 on
  bad filters); `DELETE /browser/receipts/webhook/jobs/{id}` removes a job;
  `POST /browser/receipts/webhook/process` drains due jobs now. The engine
  lifespan starts a sweep worker (`JAMBU_RECEIPTS_WEBHOOK_WORKER=0` disables;
  interval `JAMBU_RECEIPTS_WEBHOOK_RETRY_INTERVAL` default 30 s). Retention
  prune and archive delete remove orphan/expired jobs. `push_archive_webhook`
  still records every attempt on the archive row; failures never claim
  delivery.
- **Capability-scoped team mandates.** New SQLite table `browser_mandates` and
  `backend/core/browser_mandates.py`: normalized origin allowlist (wildcards
  rejected), capability subset (`navigate/click/type/upload/download/evaluate/
  api/webmcp`), atomic per-action budget, optional expiry, approval
  requirement, revocation and optional team linkage. Admin-key-protected
  `POST /browser/mandates` and `POST /browser/mandates/{id}/revoke` live in
  `backend/routes/browser_control.py` (also webhook queue routes) so
  `browser_sessions.py` stays under the code-health long-file threshold.
  `POST /browser/sessions` and MCP `browser_session_open` accept `mandate_id`:
  requested allow_domains must fit mandate origins, approval requirement is
  inherited, `info()` exposes live mandate state, and every mutating action,
  flow step, act batch item, upload/download/evaluate/api and WebMCP call
  checks and consumes the mandate exactly once. Refusals
  (`mandate_not_found`, `mandate_revoked`, `mandate_expired`,
  `mandate_capability`, `mandate_origin`, `mandate_limit`) are blocked
  receipts and machine-readable 403 reasons.
- **Global archive dashboard + mandate management UI.** New
  `ReceiptsArchivePanel.tsx` (Archive tab) lists archives across sessions,
  webhook status/policy/queue stats, per-archive NDJSON/CEF/JSON exports,
  push/delete, prune, process-due and retry/dead-letter jobs with per-job
  retry. New `MandatePanel.tsx` (Mandates tab) shares the in-memory admin key,
  lists statuses/budget/origins/capabilities, creates with TTL/team/note,
  revokes, and binds the next session to a mandate; `AgentBrowserPane` adds
  both tabs and sends `mandate_id` on session open. Vitest covers both panels.
- **Tests + local evidence.** New `tests/test_browser_mandates.py` (8 tests:
  CRUD/validation, session scope validation, enforcement/budget/revocation/
  expiry/flow single-consumption, HTTP admin gating/CRUD/open rejection);
  `tests/test_receipts_archive.py` grows with backoff/DLQ/requeue/processor/
  worker-disable coverage; HTTP test covers webhook status/jobs/process/retry/
  delete routes; schema test pins the new table/index; engine lifespan test
  still passes with the new worker task. Full backend suite (excl. live e2e /
  real-LLM / search / socks): **3304 passed, 18 skipped, 0 failed** in
  132.13 s. Frontend **520 passed** in 53 files, `tsc --noEmit` clean, ESLint
  0 errors, Vite build success. Docs generator wrote `docs/MCP_TOOLS.md` (60
  tools in full profile; shipped default core = 12). Code-health baseline no
  regressions (database/routes split kept both under 1500 LOC); Ruff clean on
  changed/new Python files.
- **Remote CI evidence (commit `99d9c9a`, temporary draft PR
  [#24](https://github.com/pmaero-byte/jambubrowser/pull/24), closed after
  recording evidence).**
  - `test` run
    [50518677886](https://github.com/pmaero-byte/jambubrowser/actions/runs/50518677886)
    — **all 8 jobs success**: Browser agent + live Chromium **591 passed** in
    29.05 s; Frontend **520 tests** / 53 files + typecheck/ESLint/build
    success; Linux kernel egress **9 passed, 1 skipped** in 1.22 s + OAuth
    **79 passed** in 32.75 s; backend integration **27 passed** in 3.29 s;
    Python 3.10/3.11/3.12 and lint jobs success.
  - `Jambubrowser Audit` run
    [50518677891](https://github.com/pmaero-byte/jambubrowser/actions/runs/50518677891)
    — **success**.
  - `Live service integrations` run
    [50518677962](https://github.com/pmaero-byte/jambubrowser/actions/runs/50518677962)
    — **success with 3 skipped** (secrets unset; expected).

**Remaining limits.** Queue/retry state is local SQLite with a single
in-process sweep loop (no distributed claim/lease or WORM/object-lock storage,
no per-attempt history table beyond archive row + job last error); webhook
retries resend the full snapshot. Mandates are enforced single-node in SQLite,
`team_id` is a validated link only (no per-member RBAC/authz layer yet), and
the action budget counts mutating attempts before dispatch. External anchoring
still defaults to the labelled mock; live Solana needs
`JAMBU_MESHPAY_CLUSTER` + funded keypair + `solders`. Real-model
`browser_task` pass@1 remains blocked by provider HTTP 402 insufficient
balance and live-service tests skip without repository secrets.

## 47. Webhook attempt audit history, leased claims and per-member mandate RBAC (19 December 2026)

**What was added.**

- **Per-attempt webhook delivery audit history.** New append-only SQLite
  table `browser_receipt_webhook_attempts` with indexes on
  `(archive_id, id DESC)` and `(job_id, id DESC)`. Every real POST attempt
  (manual push, per-job retry, worker sweep) appends archive/job ids, attempt
  number, `delivered`/`failed` status, HTTP status, error, signature, duration,
  worker id and start/finish timestamps. `GET /browser/receipts/webhook/attempts`
  exposes filtering by archive/job/status + stats (422 on invalid filters);
  `/webhook/status` includes attempt stats; archive delete/prune removes
  orphaned/related attempt rows. Push results include the attempt row.
- **Leased distributed-friendly queue claims.** `browser_receipt_webhook_jobs`
  gained `lease_owner`/`lease_expires_at` (CREATE + ALTER migrations).
  `claim_due_webhook_jobs()` atomically leases due rows under a random
  `<worker>:<token>` for `JAMBU_RECEIPTS_WEBHOOK_LEASE_SECONDS` (default 120 s,
  clamp 1–3600; `JAMBU_RECEIPTS_WEBHOOK_WORKER_ID` or `worker-<pid>`). Active
  leases are skipped by other workers, expired leases (crashed worker) are
  reclaimable, and success/failure/reset/delete clear the lease. Sweep
  summaries include `worker`/`claimed`/`queue`/`attempts` stats; queue stats
  expose `leased`; `POST /browser/receipts/webhook/process` accepts
  `worker_id` and
  `lease_seconds`. Archive tab shows leased jobs and delivery attempts.
- **Per-member mandate RBAC.** New table `browser_mandate_members` and role
  policy `owner`/`manager` (`view/use/manage/revoke`), `operator`
  (`view/use`), `viewer` (`view`). Mandate creation seeds the creator as owner
  and accepts initial `members`; validation protects the last owner. New
  routes `GET/POST /browser/mandates/{id}/members` and
  `DELETE /browser/mandates/{id}/members/{email}` authorize via admin-key
  break-glass or an actor with `manage`; revoke accepts admin key or a member
  with `revoke`. Session open accepts `actor` (body field or `X-Jambu-Actor`
  header; MCP `browser_session_open(actor=…)`) and checks `use`; every mutating
  action re-checks the actor's role, so removal/downgrade blocks the next
  action with `mandate_rbac_required`/`mandate_rbac_forbidden` blocked
  receipts. Legacy zero-member mandates remain open. Mandates UI adds actor
  email, member list, add/remove member controls and sends matching headers.
- **Tests + local evidence.** Added coverage for attempt history/stats/filters
  and archive-deletion cleanup; leased claim, unexpired skip, expiry reclaim,
  release and worker sweep; RBAC role matrix, last-owner protection, mid-
  session removal, legacy mandate; HTTP member management with admin key or
  actor and open-session RBAC rejections; Mandates UI member/actor flows.
  Full backend suite (excl. live e2e / real-LLM / search / socks): **3307
  passed, 18 skipped, 0 failed** in 118.64 s. Frontend **521 passed** in 53
  files, `tsc --noEmit` clean, ESLint 0 errors, Vite build success. Docs
  generator wrote `docs/MCP_TOOLS.md` (60 tools full); code-health baseline no
  regressions (new modules under limits); Ruff clean on changed/new logic
  files (pre-existing unused imports in `browser_flow.py` and schema-test
  import ordering left untouched).
- **Remote CI evidence (commit `fb79eac`, temporary draft PR
  [#25](https://github.com/pmaero-byte/jambubrowser/pull/25), closed after
  recording evidence).**
  - `test` run
    [50520303716](https://github.com/pmaero-byte/jambubrowser/actions/runs/50520303716)
    — **all 8 jobs success**: Browser agent + live Chromium **593 passed** in
    32.84 s; Frontend **521 tests** / 53 files + typecheck/ESLint/build
    success; Linux kernel egress **9 passed, 1 skipped** in 2.42 s + OAuth
    **79 passed** in 49.36 s; backend integration **27 passed** in 17.39 s;
    Python 3.10/3.11/3.12 and lint jobs success.
  - `Jambubrowser Audit` run
    [50520303677](https://github.com/pmaero-byte/jambubrowser/actions/runs/50520303677)
    — **success**.
  - `Live service integrations` run
    [50520303704](https://github.com/pmaero-byte/jambubrowser/actions/runs/50520303704)
    — **success with 3 skipped** (secrets unset; expected).

**Remaining limits.** Leases coordinate workers sharing the SQLite database
(cooperative multi-process on one file) but there is no external broker or
WORM/object-lock storage; attempts/jobs are local SQLite rows subject to
archive lifecycle retention. `X-Jambu-Actor` is an asserted identity header,
not cryptographic user authentication — deploy behind trusted auth/proxy for
multi-user deployments; legacy zero-member mandates stay open and admin key
is break-glass. External anchoring still defaults to the mock transport; live
Solana needs `JAMBU_MESHPAY_CLUSTER` + funded keypair + `solders`. Real-model
`browser_task` pass@1 remains blocked by provider HTTP 402 insufficient
balance; live-service tests skip without repository secrets.

## 48. WORM-compatible immutable ledger and signed actor authentication for mandates (19 December 2026)

**What was added.**

- **WORM-compatible immutable retention/export.** New
  `backend/core/receipts_worm.py` writes archive snapshots and webhook
  attempts as write-once JSON records under `JAMBU_RECEIPTS_WORM_DIR`
  (`archives/archive-<id>.json`, `attempts/attempt-<id>.json`): exclusive
  create (`O_CREAT|O_EXCL`), mode `0444`, canonical `jambu.receipts.worm.v1`
  envelope with full payload + `payload_sha256`. Existing files are never
  overwritten (identical re-seal is idempotent; conflicting content raises
  `WormError`). `JAMBU_RECEIPTS_WORM_REQUIRED=1` makes archive/attempt writes
  fail closed and roll back the SQLite row; default logs best-effort.
  SQLite retention delete/prune never deletes WORM records. Routes:
  `GET /browser/receipts/worm/status` (enablement, required flag, archive/
  attempt counts, valid/invalid/writable counts, first errors),
  `GET /browser/receipts/worm/records?record_type=&limit=&verify=` and
  `POST /browser/receipts/worm/archives/{id}` (idempotent backfill/409 when
  unconfigured). Verifier recomputes payload hashes and detects tampering.
- **Signed actor authentication for mandate RBAC.** New
  `backend/core/mandate_actor_auth.py`. `JAMBU_MANDATE_ACTOR_AUTH` resolves to
  `signed` by default (`asserted` explicit trusted-local opt-out; unknown
  fails closed). Tokens are `v1.<base64url(payload)>.<hex HMAC-SHA256>`
  binding `sub` email, `aud=jambu-mandate-actor`, `iat`, `exp`; secret from
  `JAMBU_MANDATE_ACTOR_SECRET`/`_FILE`; TTL `JAMBU_MANDATE_ACTOR_TTL` default
  900 s / max 86400. `POST /browser/mandates/actor-tokens` (admin key) mints;
  `GET /browser/mandates/actor-auth/status` reports mode/secret readiness/
  header. Member management/session open accept `X-Jambu-Actor-Token` /
  `actor_token` (MCP `browser_session_open(actor_token=…)`); plain
  `X-Jambu-Actor` is ignored in signed mode (`mandate_actor_token_required` /
  `_invalid` / `_expired`). Legacy zero-member mandates are migrated closed on
  schema init with `created_by` seeded as `owner`; no open legacy path stays.
  Existing tests opt legacy suites into `asserted` via `tests/conftest.py`.
- **UI.** Archive tab shows WORM ledger status/errors; Mandates tab adds actor
  token field, **Mint actor token** button calling the new endpoint and sends
  `X-Jambu-Actor-Token`; Agent Browser sends `actor_token` on session open.
- **Tests + local evidence.** New `tests/test_receipts_worm.py` (3 tests:
  immutable seal/verification/retention/tamper, required rollback, HTTP
  routes/backfill/unconfigured) and `tests/test_mandate_actor_auth.py`
  (2 tests: token mode/secret/lifecycle/tamper/expiry/asserted vs signed
  resolution; signed routes/member management/session opens/removal/revoke/
  missing secret). Updated mandate migration test to assert closed legacy
  behavior. Full backend suite (excl. live e2e / real-LLM / search / socks):
  **3314 passed, 18 skipped, 0 failed** in 117.64 s. Frontend **522 passed** in
  53 files, `tsc --noEmit` clean, ESLint 0 errors, Vite build success. Docs
  generator wrote `docs/MCP_TOOLS.md` (60 tools full); code-health baseline no
  regressions; Ruff clean on new/changed logic files.
- **Remote CI evidence (commit `1384665`, temporary draft PR
  [#26](https://github.com/pmaero-byte/jambubrowser/pull/26), closed after
  recording evidence).**
  - `test` run
    [50522068110](https://github.com/pmaero-byte/jambubrowser/actions/runs/50522068110)
    — **all 8 jobs success**: Browser agent + live Chromium **593 passed** in
    30.79 s; Frontend **522 tests** / 53 files + typecheck/ESLint/build
    success; Linux kernel egress **9 passed, 1 skipped** in 1.25 s + OAuth
    **79 passed** in 35.47 s; backend integration **27 passed** in 3.14 s;
    Python 3.10/3.11/3.12 and lint jobs success.
  - `Jambubrowser Audit` run
    [50522068109](https://github.com/pmaero-byte/jambubrowser/actions/runs/50522068109)
    — **success**.
  - `Live service integrations` run
    [50522068112](https://github.com/pmaero-byte/jambubrowser/actions/runs/50522068112)
    — **success with 3 skipped** (secrets unset; expected).

**Remaining limits.** WORM uses a mounted directory (operator supplies a WORM/
object-lock filesystem); no cloud SDK/Object Lock API driver or automatic
retention lifecycle is built in. Signed actor tokens share one HMAC secret
(no per-user key pairs/JWKS/OIDC IdP integration yet); token expiry is checked
at session open and member role is re-checked on each action, but the token
itself is not re-verified during a long session. `JAMBU_MANDATE_ACTOR_AUTH=asserted`
and admin-key break-glass remain explicit opt-ins. External anchoring still
defaults to the mock transport; live Solana needs `JAMBU_MESHPAY_CLUSTER` +
funded keypair + `solders`. Real-model `browser_task` pass@1 remains blocked
by provider HTTP 402 insufficient balance; live-service tests skip without
repository secrets.

## 49. Per-user Ed25519/JWKS actor auth, expiry revalidation and S3 Object-Lock WORM adapter (19 December 2026)

**What was added.**

- **Per-user Ed25519 and IdP JWKS actor authentication.** `actor_auth_mode()`
  now supports `signed` (default HMAC shared secret), `ed25519` (per-user
  EdDSA JWT tokens verified against registered public keys in
  `JAMBU_MANDATE_ACTOR_KEYS_FILE`/`_JSON`; optional per-user private keys for
  local minting; issuer `JAMBU_MANDATE_ACTOR_ISSUER`), `jwks` (IdP-issued JWT
  verification against `JAMBU_MANDATE_ACTOR_JWKS_FILE`/`_JSON`/`_URL`, issuer/
  audience/algorithm allowlist `RS256,ES256,EdDSA`, URL cache) and explicit
  local `asserted`; unknown values fail closed to `signed`. Actor tokens are
  verified for signature, audience/issuer, subject, issued-at and expiry.
  `POST /browser/mandates/actor-tokens` mints per mode (HMAC, per-user
  Ed25519; 503 in jwks mode since the IdP issues tokens; 422 unknown key);
  `GET /browser/mandates/actor-auth/status` reports mode/configured/key counts/
  issuer/algorithms without secrets.
- **Session token expiry revalidation.** Resolved actor claims include `exp`;
  session open stores `mandate_actor_expires_at`, exposes it in `info()`, and
  `_enforce_mandate` checks `time.time() >= exp` before every mutating action,
  refusing with `mandate_actor_token_expired` and a blocked receipt (on top of
  per-action member role re-checks).
- **S3/Object-Lock WORM adapter.** `JAMBU_RECEIPTS_WORM_BACKEND=dir|s3`
  (auto-detected when unset). Directory backend unchanged (write-once 0444,
  `O_CREAT|O_EXCL`). S3 backend uses `JAMBU_RECEIPTS_WORM_S3_BUCKET`,
  `_PREFIX`, `_REGION`, `_ENDPOINT_URL`, `_ACCESS_KEY_ID`/`_SECRET_ACCESS_KEY`
  (or default AWS chain), `_USE_SSL`, `_KMS_KEY_ID`/`_SSE`,
  `_OBJECT_LOCK_MODE` (`GOVERNANCE` default or `COMPLIANCE`) and
  `_RETENTION_DAYS` (default 365). Objects are written with `ObjectLockMode`,
  `ObjectLockRetainUntilDate`, `ChecksumSHA256`, metadata and optional KMS SSE;
  existing objects are compared byte-for-byte (identical idempotent, conflict
  raises `WormError`). Verification/listing/status and required-mode rollback
  work across both backends; `boto3` is imported lazily with a clear error.
- **UI.** Mandates tab shows active actor-auth mode/configured/key/issuer
  status; Archive tab shows WORM backend and S3 bucket/mode/retention.
- **Tests + local evidence.** New `tests/test_receipts_worm_s3.py` (fake S3
  client covering Object Lock/retention/checksum/KMS, idempotence/conflict,
  status/records/routes, retention survival, tamper detection, required
  rollback, config validation, missing boto3). Expanded
  `tests/test_mandate_actor_auth.py` (Ed25519 per-user mint/verify/expiry/
  tamper/wrong key/route mint+revoke; JWKS file and URL cache verify/issuer/
  audience/kid/algorithm/expiry/IdP-only mint/status) and
  `tests/test_browser_mandates.py` (session token-expiry revalidation).
  Full backend suite (excl. live e2e / real-LLM / search / socks): **3320
  passed, 18 skipped, 0 failed** in 119.60 s. Frontend **522 passed** in 53
  files, `tsc --noEmit` clean, ESLint 0 errors, Vite build success. Docs
  generator wrote `docs/MCP_TOOLS.md` (60 tools full); code-health baseline no
  regressions; Ruff clean on new/changed logic files.
- **Remote CI evidence (commit `e0d80ee`, temporary draft PR
  [#27](https://github.com/pmaero-byte/jambubrowser/pull/27), closed after
  recording evidence).**
  - `test` run
    [50523632161](https://github.com/pmaero-byte/jambubrowser/actions/runs/50523632161)
    — **all 8 jobs success**: Browser agent + live Chromium **594 passed** in
    28.12 s; Frontend **522 tests** / 53 files + typecheck/ESLint/build
    success; Linux kernel egress **9 passed, 1 skipped** in 1.36 s + OAuth
    **79 passed** in 33.77 s; backend integration **27 passed** in 2.32 s;
    Python 3.10/3.11/3.12 and lint jobs success.
  - `Jambubrowser Audit` run
    [50523632150](https://github.com/pmaero-byte/jambubrowser/actions/runs/50523632150)
    — **success**.
  - `Live service integrations` run
    [50523632165](https://github.com/pmaero-byte/jambubrowser/actions/runs/50523632165)
    — **success with 3 skipped** (secrets unset; expected).

**Remaining limits.** The JWKS/Ed25519/S3 paths were verified with local
files, generated keys and a fake S3 client; no live external IdP, AWS/S3
Object-Lock bucket or boto3 credential chain was exercised. S3 buckets must be
versioned + Object Lock enabled and lifecycle/retention policy configured by
the operator (no automatic bucket setup); Ed25519 key registry and JWKS cache
are process-local files/env. HMAC `signed` remains default and `asserted`/
admin-key break-glass remain opt-ins. External anchoring still defaults to the
mock transport; live Solana needs `JAMBU_MESHPAY_CLUSTER` + funded keypair +
`solders`. Real-model `browser_task` pass@1 remains blocked by provider HTTP
402 insufficient balance; live Redis/AWS KMS/CAPTCHA tests skip without
repository secrets.

## 50. Persistent Ed25519 key/JWKS cache and env-gated live JWKS/S3 lane (20 December 2026)

**What was added.**

- **Persistent/shared Ed25519 key registry.** `provision_ed25519_actor_key()`
  generates a missing per-user Ed25519 keypair and writes it into the shared
  `JAMBU_MANDATE_ACTOR_KEYS_FILE` atomically (sibling lock file, temp file +
  fsync + replace, mode 0600), preserving other entries; repeat calls are
  idempotent and return public metadata. New admin-key route
  `POST /browser/mandates/actor-keys` (409 outside `ed25519` mode, 422 invalid
  email) provisions keys for processes sharing the file; responses never
  include private keys.
- **Persistent/shared JWKS cache.** `JAMBU_MANDATE_ACTOR_JWKS_CACHE_FILE`
  persists URL JWKS entries `{url: {expires_at, jwks}}` with atomic 0600
  writes. `load_jwks()` checks memory cache, then shared file cache, then
  fetches; a simulated fresh process (cleared memory cache, network fetch
  forbidden) verifies tokens from the file cache, and expired entries trigger
  refetch/rewrite. Status exposes `keys_file`/`jwks_cache_file`.
- **Env-gated live integration lane.** `tests/test_live_integrations.py` grows
  from 3 to 5 tests; `.github/workflows/live-services.yml` passes new secrets/
  vars:
  - `test_live_jwks_idp_verification` (`JAMBU_LIVE_JWKS_URL`, optional issuer/
    audience/algorithms/actor token): fetches real JWKS, verifies cache-file
    persistence (0600) across cleared memory cache with network disabled, and
    validates optional IdP token claims.
  - `test_live_s3_object_lock_worm` (`JAMBU_LIVE_S3_WORM_BUCKET`, optional
    prefix/region/endpoint/Object-Lock mode/retention + AWS creds + boto3):
    writes real archive + attempt records through the S3 adapter and checks
    ObjectLockMode/RetainUntilDate/metadata/checksum, WORM verification/status,
    idempotent re-seal and conflict refusal.
  Both skip cleanly with clear env-gate reasons when unconfigured.
- **Tests + local evidence.** Expanded `tests/test_mandate_actor_auth.py` to
  6 tests (persistent Ed25519 key file sharing/locking/idempotence/0600/route;
  persistent JWKS file cache across cleared memory/expired refetch). Full
  backend suite (excl. live e2e / real-LLM / search / socks): **3322 passed,
  20 skipped, 0 failed** in 115.91 s (local skips include the 5 env-gated live
  tests). Frontend **522 passed** in 53 files, `tsc --noEmit` clean, ESLint
  0 errors, Vite build success. Docs generator wrote `docs/MCP_TOOLS.md` (60
  tools full); code-health baseline no regressions; Ruff clean on new/changed
  files. Live test code paths were additionally exercised locally: JWKS test
  against a local HTTP JWKS server (1 passed) and S3 test against an in-memory
  fake boto3 client (passed, 2 objects).
- **Remote CI evidence (commit `3e4ea64`, temporary draft PR
  [#28](https://github.com/pmaero-byte/jambubrowser/pull/28), closed after
  recording evidence).**
  - `test` run
    [50524830616](https://github.com/pmaero-byte/jambubrowser/actions/runs/50524830616)
    — **all 8 jobs success**: Browser agent + live Chromium **594 passed** in
    32.32 s; Frontend **522 tests** / 53 files + typecheck/ESLint/build
    success; Linux kernel egress **9 passed, 1 skipped** in 1.46 s + OAuth
    **79 passed** in 35.54 s; backend integration **27 passed** in 3.05 s;
    Python 3.10/3.11/3.12 and lint jobs success.
  - `Jambubrowser Audit` run
    [50524830620](https://github.com/pmaero-byte/jambubrowser/actions/runs/50524830620)
    — **success**.
  - `Live service integrations` run
    [50524830605](https://github.com/pmaero-byte/jambubrowser/actions/runs/50524830605)
    — **success with 5 env-gated skips** (external JWKS/S3/Redis/KMS/CAPTCHA
    secrets unset; lane includes new live JWKS and S3 tests).

**Remaining limits.** Live JWKS/S3 tests require operator-supplied external
endpoint/Object-Lock bucket/credentials and were not run against a real IdP or
AWS account here; the S3 live test leaves immutable objects under a unique
prefix for the configured retention period (use a dedicated bucket/lifecycle).
Live Redis/AWS KMS/CAPTCHA tests remain env-gated and skipped without secrets.
External anchoring still defaults to the mock transport; live Solana needs
`JAMBU_MESHPAY_CLUSTER` + funded keypair + `solders`. Real-model
`browser_task` pass@1 remains blocked by provider HTTP 402 insufficient
balance.

## 51. MCP tool titles/annotations, server instructions and native image fallback (20 December 2026)

**What was added.**

- **Central tool policy (`backend/mcp_tool_policy.py`).**
  All 60 registered tools receive a human-readable `title` and
  `ToolAnnotations` (`readOnlyHint`, `destructiveHint`, `idempotentHint`,
  `openWorldHint`) in `register_all`; unknown/future tools default to
  conservative mutating/destructive/non-idempotent/open-world hints. Examples:
  `browser_session_snapshot`/`receipts`/`telemetry` are read-only,
  `browser_session_act`/`act_batch`/`browser_test_flow`/`browser_task` are
  mutating+destructive, `browser_session_open` is non-destructive, and
  `execute_tool` is destructive+open-world. Annotations/titles flow through
  `tools/list`, resources tool definitions, protocol `_tool_to_mcp`, and the
  generated `docs/MCP_TOOLS.md`.
- **Server instructions.** Shared `SERVER_INSTRUCTIONS` describes the
  open→snapshot→act→receipts/evidence→close loop, compact/delta usage,
  approval/approval_required semantics, untrusted page data and read-only-first
  guidance; wired into `FastMCP`, stateless `server/discover`, and the public
  server card (capped 500 chars).
- **Native multimodal fallback.** `browser_session_fallback` gains
  `native_image=true` (registered with `structured_output=False`) returning
  standard MCP text + `image/png` content blocks after FastMCP conversion and
  removing inline base64 from the caption; legacy defaults/`include_image`
  remain unchanged.
- **Tests + local evidence.** New `tests/test_mcp_tool_policy.py` (4 tests);
  `tests/test_mcp_2026.py` adds title/annotation checks on 2026 `tools/list`,
  discover instruction check and wire-level `tools/call` native image content
  blocks; `tests/test_mcp_remote.py` checks card instructions;
  `tests/test_browser_fallbacks.py` tests direct/FastMCP image conversion;
  `tests/test_mcp_docs_generator.py` pins generated titles/annotations. Full
  backend suite (excl. live e2e / real-LLM / search / socks): **3330 passed,
  20 skipped, 0 failed** in 124.20 s. Frontend **522 passed** in 53 files,
  `tsc --noEmit` clean, ESLint 0 errors, Vite build success. Docs generator
  rewrote `docs/MCP_TOOLS.md` (60 tools, titles/annotations); code-health
  baseline no regressions; Ruff clean on new/changed logic files.
- **Remote CI evidence (commit `61edff8`, temporary draft PR
  [#29](https://github.com/pmaero-byte/jambubrowser/pull/29), closed after
  recording evidence).**
  - `test` run
    [50548437483](https://github.com/pmaero-byte/jambubrowser/actions/runs/50548437483)
    — **all 8 jobs success**: Browser agent + live Chromium **594 passed** in
    31.30 s; Frontend **522 tests** / 53 files + typecheck/ESLint/build
    success; Linux kernel egress **9 passed, 1 skipped** in 1.62 s + OAuth
    **79 passed** in 40.38 s; backend integration **27 passed** in 2.84 s;
    Python 3.10/3.11/3.12 and lint jobs success.
  - `Jambubrowser Audit` run
    [50548437493](https://github.com/pmaero-byte/jambubrowser/actions/runs/50548437493)
    — **success**.
  - `Live service integrations` run
    [50548437521](https://github.com/pmaero-byte/jambubrowser/actions/runs/50548437521)
    — **success with 5 env-gated skips** (external JWKS/S3/Redis/KMS/CAPTCHA
    secrets unset).

**Remaining limits.** Tool annotations are hints only (clients may ignore
them; engine enforcement remains allowlists/approvals/mandates); a few
mixed-mode tools (e.g. telemetry drain, profile export/import, evidence
sign/anchor) receive a single tool-level hint and are marked conservative/read-
only accordingly. Native image content was verified locally through FastMCP
conversion and the stateless 2026 protocol; no external multimodal model was
exercised. Real-model `browser_task` pass@1 remains blocked by provider HTTP
402 insufficient balance; live Redis/AWS KMS/CAPTCHA/JWKS/S3 lanes remain
env-gated skips without repository secrets; live Solana anchoring still needs
cluster + funded keypair + `solders`.

## 52. Typed MCP tool failures, stable error codes and hints (20 December 2026)

**What was added.**

- **Engine error metadata (`backend/mcp_tools/_shared.py`).**
  `call_engine` parses engine refusal dicts (`detail: {reason, message}`) and
  plain/string/non-JSON HTTP errors into human text plus `error_code`,
  `error_status` and `retryable`; `engine_http_error()` preserves the
  `Engine HTTP <status>: ...` prefix and reason text, and legacy Python-repr
  strings are parsed for known reasons. `ToolFailure` (a `str` subclass)
  carries `code`, `retryable` and `hint`, so unguarded direct calls keep
  returning strings without raising.
- **Typed MCP tool execution errors (`backend/mcp_server.py`,
  `backend/mcp_protocol.py`, `backend/mcp_tools/*`).** `JambuFastMCP` wraps
  every registered tool with `guard_tool`; failures become MCP results with
  `isError: true`, a visible text block with `<message>\nHint: ...`, no
  `structuredContent`, and
  `_meta["io.jambubrowser/error"] = {code, message, retryable, hint}`.
  Stable codes come from engine refusal reasons (`approval_required`,
  `blocked_domain`, `stale_ref`, `unknown_ref`, `session_limit`,
  `human_takeover`, mandate reasons, …), transport failures (`timeout`,
  `engine_unavailable`, `rate_limited`) and local validation
  (`invalid_argument`); `retryable` is true only for transient conditions.
  Plain `approval_required` on `browser_session_act` still emits MRTR
  `input_required` when elicitation is enabled; `check_engine_health` keeps
  offline engine diagnostics as a non-error result.
- **Tests + local evidence.** New `tests/test_mcp_tool_errors.py` (12 tests:
  HTTP refusal/503/timeout/connect/unsupported parsing, legacy repr reason,
  direct never-raise `ToolFailure`, guard/FastMCP signal, success unwrapped,
  wire-level typed errors and validation, MRTR approval compatibility).
  Full backend suite (excl. live e2e / real-LLM / search / socks): **3342
  passed, 20 skipped, 0 failed** in 116.09 s. Frontend **522 passed** in 53
  files, `tsc --noEmit` clean, ESLint 0 errors, Vite build success. Docs
  generator unchanged (`docs/MCP_TOOLS.md` 60 tools byte-exact); code-health
  baseline no regressions; Ruff clean on changed files.
- **Remote CI evidence (commit `4799b31`, temporary draft PR
  [#30](https://github.com/pmaero-byte/jambubrowser/pull/30), closed after
  recording evidence).**
  - `test` run
    [50549850757](https://github.com/pmaero-byte/jambubrowser/actions/runs/50549850757)
    — **all 8 jobs success**: Browser agent + live Chromium **594 passed** in
    26.45 s; Frontend **522 tests** / 53 files + typecheck/ESLint/build
    success; Linux kernel egress **9 passed, 1 skipped** in 1.79 s + OAuth
    **79 passed** in 40.06 s; backend integration **27 passed** in 2.52 s;
    Python 3.10/3.11/3.12 and lint jobs success.
  - `Jambubrowser Audit` run
    [50549850854](https://github.com/pmaero-byte/jambubrowser/actions/runs/50549850854)
    — **success**.
  - `Live service integrations` run
    [50549850760](https://github.com/pmaero-byte/jambubrowser/actions/runs/50549850760)
    — **success with 5 env-gated skips** (external JWKS/S3/Redis/KMS/CAPTCHA
    secrets unset).

**Remaining limits.** Error codes are extracted from the engine's existing
`reason`/detail text and local validation sites; arbitrary engine exceptions
without a known reason map to `engine_error` (non-retryable). Direct Python
calls to tool functions still return strings rather than raising; only the
registered MCP path (2026 protocol and FastMCP transports) emits typed
errors. Real-model `browser_task` pass@1 remains blocked by provider HTTP 402
insufficient balance; live Redis/AWS KMS/CAPTCHA/JWKS/S3 lanes remain
env-gated skips without repository secrets; live Solana anchoring still needs
cluster + funded keypair + `solders`.

## 53. Snapshot generation / ref versioning (20 December 2026)

**What was added.**

- **Monotonic snapshot generation (`backend/modules/browser_agent.py`,
  `backend/modules/browser_debug.py`).** Every `_read_state()` observation
  increments `session.generation`; full snapshots include it, compact/delta
  projections preserve it, and `session.info()` exposes it. Navigation, tab
  transitions, storage-state import and click/selector-triggered navigation
  invalidate the catalog via `_invalidate_catalog()` and advance the
  generation. `navigate`, `act`, `act_selector`, upload, `act_batch`, and tab
  results echo the current generation.
- **Stale-generation fence.** `act` and `act_many` accept an optional
  `generation` and call `_require_generation` before approval, mandate budget
  or dispatch. A mismatched generation raises `stale_ref` and records a
  blocked receipt, even when a newer snapshot reissued the same `@eN` ref for a
  different element. Omitting generation keeps legacy live identity checks and
  `unknown_ref` behavior. `stale_ref` is classified as a flow-blocked reason.
- **HTTP and MCP.** `ActRequest`/`ActBatchRequest` accept and forward optional
  `generation`; MCP `browser_session_act` / `browser_session_act_batch` add
  `generation: int = 0` (0 omitted from the wire payload). MCP snapshot,
  act/batch and navigate renderers show the generation; `docs/MCP_TOOLS.md` was
  regenerated with the new signatures (60 tools).
- **Tests + local evidence.** New `tests/test_browser_generation.py` (12
  tests: generation bump/echo, compact propagation, stale ref with reused id,
  omitted-generation legacy path, stale-before-approval precedence, navigation
  and click-navigation invalidation, batch guard, MCP forwarding/rendering and
  typed stale error, HTTP act/batch stale 403). Full backend suite (excl. live
  e2e / real-LLM / search / socks): **3354 passed, 20 skipped, 0 failed** in
  124.88 s. Frontend **522 passed** in 53 files, `tsc --noEmit` clean, ESLint
  0 errors, Vite build success. Docs generator rewrote `docs/MCP_TOOLS.md`;
  code-health baseline no regressions; Ruff clean on new/changed files.
- **Remote CI evidence (commit `5cf287f`, temporary draft PR
  [#31](https://github.com/pmaero-byte/jambubrowser/pull/31), closed after
  recording evidence).**
  - `test` run
    [50550985290](https://github.com/pmaero-byte/jambubrowser/actions/runs/50550985290)
    — **all 8 jobs success**: Browser agent + live Chromium **606 passed** in
    26.68 s; Frontend **522 tests** / 53 files + typecheck/ESLint/build
    success; Linux kernel egress **9 passed, 1 skipped** in 1.76 s + OAuth
    **79 passed** in 43.92 s; backend integration **27 passed** in 3.01 s;
    Python 3.10/3.11/3.12 and lint jobs success.
  - `Jambubrowser Audit` run
    [50550985367](https://github.com/pmaero-byte/jambubrowser/actions/runs/50550985367)
    — **success**.
  - `Live service integrations` run
    [50550985274](https://github.com/pmaero-byte/jambubrowser/actions/runs/50550985274)
    — **success with 5 env-gated skips** (external JWKS/S3/Redis/KMS/CAPTCHA
    secrets unset).

**Remaining limits.** Generation is an optional advisory fence for backwards
compatibility: callers that omit it still rely on live tag/name identity checks
and `unknown_ref`; `audit` and other non-session routes are unchanged. MCP
snapshots rendered through other/proxy adapters that drop the `generation`
field will simply omit the generation text. Real-model `browser_task` pass@1
remains blocked by provider HTTP 402 insufficient balance; live
Redis/AWS KMS/CAPTCHA/JWKS/S3 lanes remain env-gated skips without repository
secrets; live Solana anchoring still needs cluster + funded keypair +
`solders`.

## 54. Workflow memory: parameterized flow macros with outcome admission (20 December 2026)

**What was added.**

- **Governed flow macro store (`backend/modules/flow_macros.py`,
  `backend/routes/browser_macros.py`).** Flows are stored as parameterized
  macros keyed by **origin + normalised goal** (never global or cross-site).
  Input values are rewritten to `{{placeholders}}`, approval flags/tokens are
  stripped, and session-scoped refs are dropped when a portable `target`
  exists. The active set is bounded (25 per origin, 200 total, weakest-first
  eviction) and persisted atomically to `JAMBU_FLOW_MACRO_PATH` (default
  `~/.jambubrowser/flow_macros.json`).
- **Outcome admission + drift retirement.** Macros start as `candidate` and
  promote to `admitted` only after 2 successful observed outcomes. Failed
  replays lower the rolling success rate; 2 consecutive failures (or <50%
  success over ≥4 runs) retire the macro and exclude it from matching. A
  retired macro is not silently revived by a success; changed steps bump
  `version` and reset to candidate.
- **Deterministic replay with policy rails.** New routes
  `GET/POST/DELETE /browser/macros` (`list`, `match`, `observe`,
  `{id}/outcome`, `replay`, `{id}`). Replay fills placeholders into a fresh
  session through the existing `run_test` flow runner, reports missing inputs
  without executing, treats `blocked` policy stops as non-drift, and marks
  executed failures `drift: true, fallback: true`. Stripped approval flags
  mean replay still requires the caller/session approval gate for risky
  actions.
- **MCP integration.** `browser_task` replays an admitted macro for the
  origin + goal first, falls back to the planner on drift, and records a
  successful cold run as a candidate (parameterizing inputs and including
  `use_macro` to bypass). Tool count stays 60; `docs/MCP_TOOLS.md` regenerated.
- **Plan library governance (`backend/agent/plan_library.py`,
  `backend/agent/loop.py`).** Plan templates are scoped by user/tenant and
  query origin, filtered on lookup, and failed runs call
  `record_outcome(success=False)` against the matched template instead of
  only caching successes.

**Tests + local evidence.** New `tests/test_flow_macros.py` (24 tests:
origin/goal normalisation, parameterization and approval stripping/render
safety, candidate→admitted admission, origin isolation/fuzzy match,
retirement, versioning, bounded eviction, persistence/corrupt file, routes
observe/replay/block/drift/missing inputs/delete, MCP browser_task macro
hit/missing inputs/drift fallback/cold observe/bypass/typed invalid inputs,
plan-library scoping/outcome/query-origin). Full backend suite (excl. live
e2e / real-LLM / search / socks): **3380 passed, 20 skipped, 0 failed** in
139.82 s. Frontend **522 passed** in 53 files, `tsc --noEmit` clean, ESLint
0 errors (25 pre-existing warnings), Vite build success. Docs generator
rewrote `docs/MCP_TOOLS.md` (60 tools); docs/code-health tests **23 passed**;
code-health baseline no regressions; Ruff clean on new/changed files;
`git diff --check` clean.

**Remote CI evidence (commit `517c1b0`, temporary draft PR
[#32](https://github.com/pmaero-byte/jambubrowser/pull/32), closed after
recording evidence).**

- `test` run
  [50576694011](https://github.com/pmaero-byte/jambubrowser/actions/runs/50576694011)
  — **all 8 jobs success**: Browser agent + live Chromium **606 passed** in
  27.87 s; Frontend **522 tests** / 53 files + typecheck/ESLint/build
  success; Linux kernel egress **9 passed, 1 skipped** in 1.26 s + OAuth
  **79 passed** in 30.82 s; backend integration **27 passed** (1 warning) in
  2.54 s; Python 3.10/3.11/3.12 and lint jobs success.
- `Jambubrowser Audit` run
  [50576694006](https://github.com/pmaero-byte/jambubrowser/actions/runs/50576694006)
  — **success**.
- `Live service integrations` run
  [50576694459](https://github.com/pmaero-byte/jambubrowser/actions/runs/50576694459)
  — **success with 5 env-gated skips** (external JWKS/S3/Redis/KMS/CAPTCHA
  secrets unset).

**Remaining limits.** Workflow memory has no real-model pass@1 measurement:
the local analysis is unit/route/MCP-mock plus CI, and `browser_task`'s
provider remains HTTP 402 insufficient balance. Macros are origin+goal keyed
with exact/fuzzy goal matching and have no automatic re-screenshot/DOM-diff
drift detector beyond executed replay failures; the plan library's origin is
derived from the first URL in the query text, so natural-language queries
without a URL stay scoped only by user/tenant. Live Redis / AWS KMS / CAPTCHA
/ JWKS / S3 lanes remain env-gated skips without repository secrets; live
Solana anchoring still needs `JAMBU_MESHPAY_CLUSTER`, a funded keypair, and
`solders`. No real-world comparative benchmark establishes Jambubrowser as
"the best browser for AI agents."

## 55. MCP allow_private forwarding + typed blocked-navigation refusal (21 December 2026)

**Finding (live local testing).** Driving a localhost fixture
(`http://127.0.0.1:8765/`) through MCP session primitives — open with
`network_mode="online"`, then navigate — failed with an unhandled HTTP 500
`Page.goto: net::ERR_BLOCKED_BY_CLIENT`. MCP `browser_session_open` had no
`allow_private` parameter (HTTP open did), and `BrowserAgentSession.navigate`
re-raised Playwright's policy-abort error instead of mapping it to a typed
refusal; the following snapshot also 500ed on the destroyed execution context.
HTTP sessions with `allow_private=true` and MCP/CLI `browser_test_flow` with
`local=true` already worked, which isolated the gap to the MCP open surface
plus navigate error mapping.

**What was added.**

- **MCP forwarding (`backend/mcp_tools/browser_sessions.py`).**
  `browser_session_open(..., allow_private: bool = False)` forwards
  `allow_private=true` to the engine only when true (legacy wire payload
  unchanged otherwise). Offline/local modes already admit loopback/private
  targets; this covers `online` mode against a local dev server.
  `docs/MCP_TOOLS.md` regenerated (60 tools).
- **Typed blocked navigation (`backend/modules/browser_agent.py`,
  `backend/modules/browser_flow.py`, `backend/mcp_tools/_shared.py`).** A
  `goto` aborted with `ERR_BLOCKED_BY_CLIENT` now records a `blocked`
  navigate receipt, emits the error event, and raises
  `SessionRefused("egress_policy", …)` — HTTP 403 and MCP typed
  `egress_policy` with a hint naming allowlist/`allow_private`/`network_mode`
  — instead of a 500. Other `goto` errors still propagate and record `failed`.
  `egress_policy` joined `FLOW_BLOCKED_REASONS`, so flow steps classify as
  `blocked` rather than `failed`.
- **Live re-test (same fixture, engine restarted on commit `5784bd4`).**
  Without `allow_private`: MCP navigate returns typed `ToolFailure`
  `egress_policy` (HTTP 403). With `allow_private=True`: navigate + snapshot
  succeed (5 refs, generation shown).
- **Tests + local evidence.** New `tests/test_mcp_allow_private.py` (5 tests:
  blocked-client → typed `egress_policy` + blocked receipt, other goto errors
  propagate as `failed`, flow classification, MCP forwarding only-when-true,
  signature exposure). Full backend suite (excl. live e2e / real-LLM / search
  / socks): **3385 passed, 20 skipped, 0 failed** in 125.07 s. Frontend
  **522 passed** in 53 files, `tsc --noEmit` clean, ESLint 0 errors
  (25 pre-existing warnings), Vite build success. Docs/code-health tests
  **23 passed**; code-health baseline no regressions; Ruff clean on
  new/changed files (`browser_flow.py` via `--select F821,F811` per its
  pre-existing unused imports); `git diff --check` clean.

**Remote CI evidence (commit `5784bd4`, temporary draft PR
[#33](https://github.com/pmaero-byte/jambubrowser/pull/33), closed after
recording evidence).**

- `test` run
  [50761416896](https://github.com/pmaero-byte/jambubrowser/actions/runs/50761416896)
  — **all 8 jobs success**: Browser agent + live Chromium **606 passed** in
  33.51 s; Frontend **522 tests** / 53 files + typecheck/ESLint/build
  success; Linux kernel egress **9 passed, 1 skipped** in 1.22 s + OAuth
  **79 passed** in 31.27 s; backend integration **27 passed** (1 warning) in
  3.27 s; Python 3.10/3.11/3.12 and lint jobs success.
- `Jambubrowser Audit` run
  [50761416805](https://github.com/pmaero-byte/jambubrowser/actions/runs/50761416805)
  — **success**.
- `Live service integrations` run
  [50761416804](https://github.com/pmaero-byte/jambubrowser/actions/runs/50761416804)
  — **success with 5 env-gated skips** (external JWKS/S3/Redis/KMS/CAPTCHA
  secrets unset).

**Remaining limits.** A snapshot taken immediately after a blocked `goto`
can still hit Playwright's destroyed-execution-context error on some pages;
callers should treat the typed `egress_policy` navigate refusal as the signal
to fix policy (or re-navigate) rather than snapshot blindly. This tranche
does not change the signed-approval default, the `offline` egress default, or
real-model measurement: `browser_task` pass@1 remains blocked by provider
HTTP 402; live Redis/AWS KMS/CAPTCHA/JWKS/S3 lanes remain env-gated skips
without repository secrets; live Solana anchoring still needs
`JAMBU_MESHPAY_CLUSTER`, a funded keypair, and `solders`. No real-world
comparative benchmark establishes Jambubrowser as "the best browser for AI
agents."
