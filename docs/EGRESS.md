# Single egress and air-gapped local testing

**Status:** implemented 13 November 2026 · default mode: `offline`
**Code:** [`backend/core/egress.py`](../backend/core/egress.py),
[`backend/modules/security_gaps.py`](../backend/modules/security_gaps.py)

This document defines the strongest network claim the project makes and the
checks behind it. The claim is deliberately narrow enough to be testable:

> **In `offline` mode, no browser request or engine HTTP request can reach a
> destination other than loopback. In `local` mode, private-LAN destinations are
> added. Public internet requires an explicit `online` opt-in.**

A clean report is not proof that a machine is air-gapped. The default policy
is enforced at the application layer, in the last hop the runtime controls. An
opt-in **kernel/OS isolation** wrapper (`backend/core/egress_isolation.py`,
macOS Seatbelt `sandbox-exec` or Linux `unshare --net`) adds a second layer
that denies non-loopback network syscalls/packets even for subprocesses and a
compromised renderer; see §6 below.

---

## 1. Modes

| Mode | Browser | Engine HTTP (LLM, search, scrape) | Use |
|---|---|---|---|
| `offline` (default) | Loopback only: `localhost`, `127.0.0.0/8`, `::1` | Same | Test a local web app with no outbound network. |
| `local` | Loopback + RFC1918/ULA private addresses | Same | A local Docker network, VM, or LAN service. |
| `online` | Public + private, subject to each caller's allowlist | Public + private | Explicit internet opt-in. |

Link-local/metadata addresses (`169.254.0.0/16`, `fd00:ec2::254`,
`metadata.google.internal`) are blocked in **every** mode. Reserved,
multicast and unspecified addresses are blocked. A hostname that resolves to a
mixture of public and private addresses is treated as untrusted.

The engine's own HTTP surface is separately denied to browser sessions
(`is_engine_url`), even in `local` mode. That is what closes the credential
oracle path described in the readiness report.

---

## 2. How to select a mode

### Process default

```bash
export JAMBU_EGRESS_MODE=offline   # or local / online
# shorthand for online:
export JAMBU_ALLOW_INTERNET=1
```

`JAMBU_EGRESS_MODE` is read at request time, so a restart is not required when
it is changed through the API.

### API

```bash
curl -s http://127.0.0.1:8001/egress
# {"mode":"offline","offline":true,"allow_internet":false,...}

curl -s -X POST http://127.0.0.1:8001/egress/mode \
  -H 'Content-Type: application/json' \
  -d '{"mode":"local"}'
```

### Per browser session

A session can be **stricter** than the process mode, never looser:

```json
POST /browser/sessions
{
  "allow_domains": ["127.0.0.1"],
  "network_mode": "offline",
  "require_approval": true,
  "scrub_pii": true
}
```

`network_mode` is also accepted by `POST /browser/sessions/run` and
`POST /browser/sessions/matrix`, and by the MCP tools
`browser_session_open`, `browser_test_flow` and the native `browser_task`.
The Agent Browser pane exposes the same switch (`Offline`, `Local LAN`,
`Online`) and keeps it fixed for the lifetime of a session.

### Native agent

```python
await browser_task(
    url="http://localhost:3000",
    goal="sign in and report the dashboard total",
    network_mode="offline",
)
```

`network_mode` defaults to `offline`; pass `local` explicitly for a private-LAN
or Docker service (the process policy must also be `local` or `online`).
Risky actions still stop at `approval_required`.

---

## 3. One path, not a checker per caller

Three layers call one policy:

```
browser page request ──▶ NetworkPolicy.decide ─┐
browser navigation  ──▶ _check_navigation    ─┼──▶ EgressPolicy.check_url
engine HTTP client  ──▶ GuardedAsyncTransport ┘
```

- **`EgressPolicy`** parses the URL, resolves the host when necessary, and
  returns a typed `EgressDecision` (`offline`, `local_only`, `link_local`,
  `metadata_service`, `unresolvable`, …).
- **`GuardedAsyncTransport`** wraps every `make_async_client()` transport, so a
  provider, scraper, search client or route cannot bypass the check by creating
  its own `httpx.AsyncClient`.
- **`NetworkPolicy`** applies the same decision to page subresources, XHR,
  redirects, WebSockets and `api` steps, then applies the per-session domain
  allowlist and the engine-origin denylist.

`make_async_client()` is the canonical engine client. A regression test
(`tests/test_egress.py`) pins the guard to it. If a new caller creates a raw
`httpx` client, it is outside the guarantee; code review should reject it, and
the long-term goal is a lint rule that fails the build.

### What is not covered

- **OS-level traffic** (only when kernel isolation is off, the default):
  Chromium crash reporting, DNS, and any subprocess that opens its own socket.
  Background networking is disabled in the launch profile, but the application
  policy alone is not a kernel firewall. See §6 for the opt-in kernel wrapper.
- **A compromised renderer** that bypasses Playwright routing. The browser is
  launched with extensions disabled and site isolation disabled for automation
  compatibility; a hostile renderer is outside this threat model (unless kernel
  isolation is enabled).
- **The desktop shell's own updater** (if enabled) and any third-party binary
  the operator runs outside the engine.

For a hard guarantee, launch the engine through the kernel isolation wrapper
(§6) or a VM with no default route, and use `offline` mode as the
application-level second lock.

---

## 6. Kernel/OS-level egress isolation (opt-in)

`backend/core/egress_isolation.py` adds a kernel-enforced layer for operators
who want a guarantee beyond the application policy:

- **macOS Seatbelt (`sandbox-exec`)** — child launched with a profile that
  denies `network*` except loopback bind/inbound/outbound (`localhost`).
  External `connect()` returns `EPERM` at the kernel.
- **Linux network namespace (`unshare --net`)** — child runs in a fresh netns
  (uses `--map-root-user` when non-root) and brings `lo` up for local-app tests.
- **Fail closed on request** — set `JAMBU_EGRESS_ISOLATION` to `off` (default),
  `auto`, `sandbox`, `netns` or `required`. When a non-`off` mode is set, engine
  startup calls `startup_isolation_check()` and refuses to boot unless the
  process is actually inside the isolation wrapper (`JAMBU_SANDBOX_ACTIVE=1`
  on macOS, or a non-init `/proc/self/ns/net` on Linux). Unsupported platforms
  fail with an actionable error, never silently downgrade.

```bash
# Print platform/mechanism availability (also included in GET /egress)
python -m backend.core.egress_isolation status

# Wrap the engine (and therefore its browser/LLM/search subprocesses)
python -m backend.core.egress_isolation run -- \
  python -m uvicorn backend.engine:app --host 127.0.0.1 --port 8001
# -> child env gets JAMBU_EGRESS_ISOLATION=sandbox|netns and the active marker;
#    loopback stays reachable for local web apps. Use --no-loopback to deny it.
```

`GET /egress` now includes an `isolation` block (mode, platform, mechanism,
available, active, loopback_allowed, detail).

**Verification and limits.** `tests/test_egress_isolation.py` (10 tests) covers
profile/command construction for both mechanisms, platform fail-closed errors,
startup-wrapper refusal/acceptance, Linux netns inode detection, CLI status,
and a live macOS test proving loopback works while external `connect()` is
denied by the kernel. It also defines two live Linux tests
(`test_linux_netns_kernel_blocks_external_keeps_loopback` and
`test_linux_netns_strict_mode_denies_loopback`) that run `unshare --net` with
`lo` up / no loopback and assert external `connect()` fails. The Linux
`unshare --net` tests were also executed live on an actual Linux kernel
(Colima VM: Ubuntu 24.04 / Linux 6.8.0-117-generic aarch64, running an
Ubuntu 22.04 container): as root **9 passed, 1 skipped** (macOS-only test
skipped); as a non-root user after `sysctl -w
kernel.apparmor_restrict_unprivileged_userns=0` **9 passed, 1 skipped**.
Before that sysctl, non-root `unshare --net --map-root-user` failed with
`write failed /proc/self/uid_map: Operation not permitted` because Ubuntu
24.04's AppArmor restriction blocks unprivileged user namespaces; the CI job
uses `ubuntu-22.04` plus the same sysctl workaround. The dedicated
`kernel-isolation-linux` GitHub Actions job has also been observed passing
remotely on `ubuntu-22.04` (latest run 49890527490, job 153749991676): egress
**9 passed, 1 skipped** (both Linux netns tests passed live on the runner) and
OAuth/OIDC/TOTP/recovery/signup-reset/WebAuthn/key-provider/email-abuse
**46 passed**. On macOS they remain skipped (local macOS run: 8 passed, 2
skipped). `sandbox-exec` is the platform tool present on macOS. Default `off`
keeps existing behavior unchanged.

---

## 4. Local web-app workflow

```bash
# 1. Start the app on localhost (Vite, Next, Flask, ...).
# 2. Keep the runtime in offline mode.
export JAMBU_EGRESS_MODE=offline

# 3. Ask the agent to test it. The browser can reach loopback only.
curl -s -X POST http://127.0.0.1:8001/browser/sessions/run \
  -H 'Content-Type: application/json' \
  -d '{
    "url": "http://127.0.0.1:3000",
    "network_mode": "offline",
    "steps": [
      {"action": "navigate", "url": "http://127.0.0.1:3000"},
      {"action": "assert_visible", "target": "Sign in"},
      {"action": "type", "target": "Email", "value": "test@example.com"}
    ]
  }'
```

A public URL in `offline` mode is refused with `blocked_domain` before the
request is issued:

```
destination is outside egress mode 'offline' (offline)
```

A local URL is allowed; a public subresource on that page is aborted by the
request policy and recorded in the session telemetry.

---

## 5. Security-gap report

Every `browser_task` result includes a `security` object. The scanner is
deterministic — no LLM — and is also available at:

```
GET /browser/sessions/{id}/gaps
GET /browser/sessions/{id}/snapshot?gaps=true
```

It reports **gaps** (missing controls) and **openings** (reachable paths that
should not be public), with evidence and remediation.

### Passive checks (always)

- Missing or weak CSP, HSTS, X-Frame-Options/frame-ancestors,
  X-Content-Type-Options, Referrer-Policy, Permissions-Policy.
- CORS wildcard, especially with credentials.
- Cookie flags: `Secure`, `HttpOnly`, `SameSite`.
- Password forms over HTTP; password forms using GET; missing CSRF-token
  heuristics; unusual password autocomplete.
- Mixed content on HTTPS.
- Inline event handlers, `javascript:` links, `target=_blank` without
  `noopener`, iframes without `sandbox`.
- Credential-like keys in `localStorage`/`sessionStorage` (keys only; values
  are never read).
- Technology-disclosure headers (`Server`, `X-Powered-By`).

### Active same-origin probes (offline/local default)

A fixed, bounded GET list — `/.env`, `/.git/config`, `/actuator/env`,
`/server-status`, `/swagger.json`, `/openapi.json`, `/api-docs`,
`/package.json` — checks for development artifacts left reachable. A hit is
recorded as an **opening** with the path, status, byte count and a short
sample. Probes are same-origin, never follow an external redirect, and never
submit a form.

`probe=true` forces probes; `probe=false` disables them. In `online` mode the
default is passive-only.

### Severity and score

| Severity | Weight |
|---|---|
| critical | 30 |
| high | 15 |
| medium | 7 |
| low | 3 |
| info | 0 |

`score = max(0, 100 − Σ weight)`. Grades: A ≥ 90, B ≥ 80, C ≥ 70, D ≥ 60,
F < 60. The score is a communication device, not a standard; the individual
findings and evidence are the report.

### What it does not do

- It does not exploit a finding, guess credentials, or brute-force a login.
- It does not test authenticated flows unless the session is already
  authenticated.
- It does not replace a professional penetration test, SAST/DAST, or a
  dependency audit.
- A clean report means "these checks did not find these gaps", not "the app is
  secure".
