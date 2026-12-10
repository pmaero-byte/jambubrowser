# Research artifacts

This directory contains the empirical and design work behind the project's
claims. It is deliberately separated from the product documentation so that a
reader can distinguish **what the system does** from **what we have shown**.

## Read first

- **[Browser science and gaps, November 2026](browser-science-gaps-2026.md)** —
  the current gap report: 2026 benchmark, observation, architecture, platform,
  security and product advances, followed by 24 evidence-backed gaps in
  Jambubrowser and a 90-day plan.
- **[Agent-browser readiness report, November 2026](agent-browser-readiness-2026.md)** —
  the baseline code audit and external literature review that preceded the
  current P0/egress/gap tranche.
- **[Research agenda](../RESEARCH.md)** — the protocol: hypotheses, conditions,
  metrics, baselines, falsifiers, statistics, threats to validity, and the
  publication policy.

## Supporting notes

| Note | Stream |
|---|---|
| [`notes/academic-sota.md`](notes/academic-sota.md) | Benchmarks, observation formats, planning, cost/accuracy, local models |
| [`notes/agentic-browser-products.md`](notes/agentic-browser-products.md) | Agentic browsers and hosted browser infrastructure, 2025–2026 |
| [`notes/standards-protocols.md`](notes/standards-protocols.md) | MCP, WebDriver BiDi, WebMCP, ARIA, agent identity |
| [`notes/security-prompt-injection.md`](notes/security-prompt-injection.md) | Threat model, demonstrated exploits, deterministic controls |
| [`notes/production-engineering.md`](notes/production-engineering.md) | Observation contracts, context economy, reliability, observability |
| [`notes/code-browser-engine.md`](notes/code-browser-engine.md) | Audit of the browser session engine and Playwright adapter |
| [`notes/code-agent-mcp.md`](notes/code-agent-mcp.md) | Audit of the agent loop and MCP tool surface |
| [`notes/code-security-trust.md`](notes/code-security-trust.md) | Audit of allowlists, approvals, isolation and evidence |
| [`notes/code-evals.md`](notes/code-evals.md) | Audit of the evaluation and benchmark infrastructure |
| [`notes/code-product-ux.md`](notes/code-product-ux.md) | Audit of the agent-browsing journey and desktop UX |

## Evidence standard

Notes label claims as **verified** (code or primary document), **vendor claim**
(self-reported), **unverified** (credible secondary source), or **inference**
(our judgement). Code references are to the commit named in each note. Where
documentation and code disagree, the note records the disagreement rather than
resolving it silently.

## What is not here

- No standard web-agent benchmark result is published yet. The protocol in
  [`../RESEARCH.md`](../RESEARCH.md) specifies the runs, metrics and artifacts
  that will accompany one.
- No claim of prompt-injection immunity. The security notes document bypasses
  and residual risk.
- No customer data, credentials, or private URLs. Examples use placeholders.

## Citing

See [`../../CITATION.cff`](../../CITATION.cff). If you cite a specific finding,
cite the note or report by title and date; the commit hash is the version.
