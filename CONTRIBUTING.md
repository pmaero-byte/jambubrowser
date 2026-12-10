# Contributing to Jambubrowser

Thanks for your interest. This is a small-team project; keeping the
tree clean and the gates green matters more than change size.

## Setup

Requirements: Python 3.9+, Node.js 20+, and Chrome/Chromium for the
desktop shell.

```bash
make install     # creates .venv, installs dev deps, npm ci
make test        # backend core tests + frontend gates
```

`pyproject.toml` is the canonical Python dependency source.
`requirements.txt` mirrors it for runtime installs;
`requirements-dev.txt` adds the test toolchain. Do not edit the
mirrors by hand without updating `pyproject.toml`.

## Project layout

| Path | What lives there |
|---|---|
| `backend/` | FastAPI engine, agent loop, LLM providers, MCP tools |
| `browser-app/` | React + Tauri desktop/web frontend (canonical UI) |
| `cli/` | `jambu` command-line interface |
| `ios-app/` | Swift gateway app (not a browser) |
| `tests/` | Python test suite (run `pytest --collect-only` for the current inventory) |
| `docs/` | Architecture, research agenda, API/MCP references, evidence, release guides |
| `docs/research/` | Readiness report and supporting research notes |
| `scripts/` | Build and verification scripts |

Generated output is never committed: `node_modules/`,
`browser-app/dist/`, `browser-app/src-tauri/target/`, the frozen
engine sidecar in `browser-app/src-tauri/binaries/` (rebuild with
`scripts/build_engine_sidecar.sh`), and Python caches are all
gitignored.

## Before you push

```bash
make test-backend    # pytest core suite (mock providers)
make test-browser    # typecheck + lint + vitest
cargo test --lib     # in browser-app/src-tauri, desktop changes only
```

Keep changes focused, name files explicitly when committing, and
update `docs/CHANGELOG.md` for user-visible changes. Release process:
`docs/RELEASE.md`. Security reports: `SECURITY.md`.

## Research contributions

This repository is also a research harness. A change that claims a
capability improvement should say which research question it addresses
and what would falsify the claim.

- State the **hypothesis**, the **condition** being changed, the
  **metric**, and the **falsifier**. The protocol is in
  `docs/RESEARCH.md`.
- Do not report a success rate from a single run, a self-graded
  harness, or a live site without a date stamp. Use the evaluation
  protocol and publish seeds, prompts and per-task artifacts.
- Negative results are welcome. A mechanism that does not improve
  success or safety is a result, not a failure.
- Safety tests run against local fixtures and authorized accounts
  only. Do not test injection payloads against third-party sites.

## Public repository hygiene

- No personal filesystem paths, API keys, tokens, vault keys, or
  `.env` contents in committed files. Use `$HOME` or `/path/to/...`
  placeholders in examples.
- No customer data, private URLs, or internal hostnames in tests,
  screenshots, fixtures or research notes.
- Generated artifacts (traces, HAR files, videos, downloaded pages)
  belong under a gitignored directory, not in `docs/`.

## Licence

By contributing you agree your work is distributed under the
project licence in `LICENSE`.
