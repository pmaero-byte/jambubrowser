"""Head-to-head local MCP browser benchmark: Playwright MCP vs Jambubrowser.

Runs three identical deterministic fixture tasks (read article, login form,
select+continue survey) through:

* the official ``@playwright/mcp`` server over stdio (headless Chromium), and
* Jambubrowser's MCP stdio server backed by a local engine on a free port.

Both use the same scripted policy (navigate → snapshot → ref actions → verify),
so per-task tool call counts are directly comparable. Recorded metrics:
tool calls, returned-content characters/tokens (~4 chars/token estimator),
snapshot tokens specifically, wall latency, and task success. Engine/session
setup and browser warm-up are recorded separately so per-task numbers are warm.
No external network is used beyond localhost; the Playwright MCP package must
be available via npx (or cached).
"""
from __future__ import annotations

import asyncio
import math
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from backend.bench.browser_tasks import FixtureServer

PLAYWRIGHT_MCP_CMD = ["npx", "-y", "@playwright/mcp@0.0.87"]
VAULT_KEY = "test-key-do-not-use-in-production-32bytes!"

_PW_REF_RE = re.compile(
    r"^\s*-\s+([A-Za-z][\w-]*)(?:\s+\"([^\"]*)\")?.*?\[ref=([^\]]+)\]",
)
_JAMBU_REF_RE = re.compile(r"^\s*-\s+`(@\w+)`\s+(\S+)\s*(.*)$")


def estimate_tokens(text: str) -> int:
    """Same ~4 chars/token accounting used by the web-extract benchmark."""
    if not text:
        return 0
    return int(math.ceil(len(text) / 4.0))


def pw_find_ref(text: str, role: str, name_contains: str) -> Optional[str]:
    """Find a Playwright MCP snapshot ref by role and accessible-name substring."""
    role_l = (role or "").lower()
    needle = (name_contains or "").lower()
    for line in (text or "").splitlines():
        m = _PW_REF_RE.match(line)
        if not m:
            continue
        found_role, found_name, ref = m.groups()
        if role_l and found_role.lower() != role_l:
            continue
        if needle and needle not in (found_name or "").lower():
            continue
        return ref
    return None


def jambu_find_ref(text: str, role: str, name_contains: str) -> Optional[str]:
    """Find a Jambubrowser snapshot ref by catalog role/tag and name substring."""
    role_l = (role or "").lower()
    needle = (name_contains or "").lower()
    for line in (text or "").splitlines():
        m = _JAMBU_REF_RE.match(line)
        if not m:
            continue
        ref, found_role, rest = m.groups()
        name = re.sub(r"\([^)]*\)\s*$", "", rest or "").strip()
        if role_l and found_role.lower() != role_l:
            continue
        if needle and needle not in name.lower():
            continue
        return ref
    return None


def _tool_text(result: Any) -> str:
    parts: List[str] = []
    for block in getattr(result, "content", None) or []:
        text = getattr(block, "text", None)
        if text:
            parts.append(str(text))
    return "\n".join(parts)


@dataclass
class CallRecord:
    tool: str
    ms: float
    chars: int
    tokens: int
    snapshot: bool = False
    is_error: bool = False


@dataclass
class Recorder:
    session: Any
    calls: List[CallRecord] = field(default_factory=list)

    async def call(
        self, tool: str, arguments: Optional[dict[str, Any]] = None,
        *, snapshot: bool = False,
    ) -> tuple[str, Any]:
        t0 = time.perf_counter()
        result = await self.session.call_tool(tool, arguments or {})
        ms = (time.perf_counter() - t0) * 1000.0
        text = _tool_text(result)
        self.calls.append(CallRecord(
            tool=tool, ms=ms, chars=len(text), tokens=estimate_tokens(text),
            snapshot=snapshot, is_error=bool(getattr(result, "isError", False)),
        ))
        return text, result


@dataclass
class BenchTask:
    id: str
    path: str
    goal: str
    verify: Callable[[dict[str, Any], str], bool]


TASKS: List[BenchTask] = [
    BenchTask(
        id="read_about", path="/about",
        goal="Who is the chief executive officer of Northstar Systems?",
        verify=lambda state, text: "Maya Chen" in text,
    ),
    BenchTask(
        id="login_form", path="/login",
        goal="Sign in as alice@example.test / coral-otter-42 and confirm welcome.",
        verify=lambda state, text: (
            "Welcome back" in text
            and bool(state.get("logins"))
            and state["logins"][-1].get("email") == "alice@example.test"
            and state["logins"][-1].get("password") == "coral-otter-42"
        ),
    ),
    BenchTask(
        id="survey_team", path="/survey",
        goal="Choose the Team plan, click Continue, confirm the picked plan.",
        verify=lambda state, text: "Picked: Team" in text,
    ),
]


async def _run_playwright_task(
    rec: Recorder, task: BenchTask, base_url: str,
) -> str:
    url = base_url + task.path
    await rec.call("browser_navigate", {"url": url})
    snap, _ = await rec.call("browser_snapshot", {}, snapshot=True)
    if task.id == "read_about":
        return snap
    if task.id == "login_form":
        email_ref = pw_find_ref(snap, "textbox", "email")
        pass_ref = pw_find_ref(snap, "textbox", "password")
        signin_ref = pw_find_ref(snap, "button", "sign in")
        if not (email_ref and pass_ref and signin_ref):
            return snap
        await rec.call("browser_type", {
            "target": email_ref, "text": "alice@example.test",
        })
        await rec.call("browser_type", {
            "target": pass_ref, "text": "coral-otter-42",
        })
        await rec.call("browser_click", {"target": signin_ref})
        snap, _ = await rec.call("browser_snapshot", {}, snapshot=True)
        return snap
    if task.id == "survey_team":
        plan_ref = pw_find_ref(snap, "combobox", "plan")
        cont_ref = pw_find_ref(snap, "button", "continue")
        if not (plan_ref and cont_ref):
            return snap
        await rec.call("browser_select_option", {
            "target": plan_ref, "values": ["Team"],
        })
        await rec.call("browser_click", {"target": cont_ref})
        snap, _ = await rec.call("browser_snapshot", {}, snapshot=True)
        return snap
    return snap


async def _run_jambu_task(
    rec: Recorder, task: BenchTask, base_url: str, session_id: str,
) -> str:
    url = base_url + task.path
    await rec.call("browser_session_navigate", {
        "session_id": session_id, "url": url,
    })
    snap, _ = await rec.call("browser_session_snapshot", {
        "session_id": session_id,
    }, snapshot=True)
    if task.id == "read_about":
        return snap
    if task.id == "login_form":
        email_ref = jambu_find_ref(snap, "input", "email")
        pass_ref = jambu_find_ref(snap, "input", "password")
        signin_ref = jambu_find_ref(snap, "button", "sign in")
        if not (email_ref and pass_ref and signin_ref):
            return snap
        await rec.call("browser_session_act", {
            "session_id": session_id, "action": "type",
            "ref": email_ref, "text": "alice@example.test",
        })
        await rec.call("browser_session_act", {
            "session_id": session_id, "action": "type",
            "ref": pass_ref, "text": "coral-otter-42",
        })
        await rec.call("browser_session_act", {
            "session_id": session_id, "action": "click", "ref": signin_ref,
        })
        snap, _ = await rec.call("browser_session_snapshot", {
            "session_id": session_id,
        }, snapshot=True)
        return snap
    if task.id == "survey_team":
        plan_ref = jambu_find_ref(snap, "select", "plan")
        cont_ref = jambu_find_ref(snap, "button", "continue")
        if not (plan_ref and cont_ref):
            return snap
        await rec.call("browser_session_act", {
            "session_id": session_id, "action": "select",
            "ref": plan_ref, "value": "Team",
        })
        await rec.call("browser_session_act", {
            "session_id": session_id, "action": "click", "ref": cont_ref,
        })
        snap, _ = await rec.call("browser_session_snapshot", {
            "session_id": session_id,
        }, snapshot=True)
        return snap
    return snap


def _summary(calls: List[CallRecord]) -> Dict[str, Any]:
    tokens = sum(c.tokens for c in calls)
    snap_tokens = sum(c.tokens for c in calls if c.snapshot)
    return {
        "calls": len(calls),
        "tokens": tokens,
        "snapshot_tokens": snap_tokens,
        "chars": sum(c.chars for c in calls),
        "errors": sum(1 for c in calls if c.is_error),
    }


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def _start_engine() -> tuple[subprocess.Popen, str]:
    port = _free_port()
    env = {
        **os.environ,
        "JAMBU_DB_PATH": ":memory:",
        "JAMBU_EGRESS_MODE": "offline",
        "JAMBU_LLM_PROVIDER": "mock",
        "JAMBU_VAULT_KEY": VAULT_KEY,
    }
    proc = subprocess.Popen(
        [
            sys.executable, "-m", "uvicorn", "backend.engine:app",
            "--host", "127.0.0.1", "--port", str(port),
            "--log-level", "warning",
        ],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    from backend.core.socks import make_async_client

    url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 30.0
    last_error = ""
    async with make_async_client(timeout=1.0) as client:
        while time.time() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"engine exited early: {proc.returncode}")
            try:
                resp = await client.get(f"{url}/health")
                if resp.status_code == 200:
                    return proc, url
                last_error = f"health HTTP {resp.status_code}"
            except Exception as exc:  # noqa: BLE001 - startup polling
                last_error = f"{type(exc).__name__}: {exc}"
            await asyncio.sleep(0.2)
    proc.terminate()
    raise RuntimeError(f"engine did not become healthy in 30s ({last_error})")


def _stop_engine(proc: subprocess.Popen) -> None:
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


async def run_comparison(
    *,
    tasks: Optional[List[BenchTask]] = None,
    progress: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """Run scripted local tasks through both MCP servers and return metrics."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    selected = tasks or TASKS
    fixture = FixtureServer().start()
    engine_proc: Optional[subprocess.Popen] = None
    report: Dict[str, Any] = {
        "fixture": fixture.base_url,
        "rows": [],
        "setup": {},
        "summary": {},
    }
    try:
        engine_started = time.perf_counter()
        engine_proc, engine_url = await _start_engine()
        report["setup"]["jambu_engine_start_ms"] = round(
            (time.perf_counter() - engine_started) * 1000.0, 2,
        )

        with tempfile.TemporaryDirectory(prefix="pw-mcp-bench-") as outdir:
            pw_args = [
                *PLAYWRIGHT_MCP_CMD,
                "--headless", "--isolated", "--browser", "chrome",
                "--output-dir", outdir,
            ]
            pw_params = StdioServerParameters(
                command=pw_args[0], args=pw_args[1:], env=dict(os.environ),
            )
            jambu_env = {
                **os.environ,
                "JAMBU_ENGINE_URL": engine_url,
                "JAMBU_DB_PATH": ":memory:",
                "JAMBU_EGRESS_MODE": "offline",
            }
            jambu_params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "backend.mcp_server"],
                env=jambu_env,
            )

            async with stdio_client(pw_params) as (pwr, pww):
                async with ClientSession(pwr, pww) as pw_session:
                    t0 = time.perf_counter()
                    await pw_session.initialize()
                    report["setup"]["playwright_mcp_init_ms"] = round(
                        (time.perf_counter() - t0) * 1000.0, 2,
                    )
                    pw_rec = Recorder(pw_session)
                    # Warm browser launch before task measurements.
                    await pw_rec.call("browser_navigate", {
                        "url": fixture.base_url + "/",
                    })
                    await pw_rec.call("browser_snapshot", {}, snapshot=True)
                    report["setup"]["playwright_mcp_warmup"] = _summary(
                        pw_rec.calls,
                    )
                    pw_rec.calls.clear()

                    async with stdio_client(jambu_params) as (jr, jw):
                        async with ClientSession(jr, jw) as jambu_session:
                            t0 = time.perf_counter()
                            await jambu_session.initialize()
                            report["setup"]["jambubrowser_mcp_init_ms"] = round(
                                (time.perf_counter() - t0) * 1000.0, 2,
                            )
                            jambu_rec = Recorder(jambu_session)
                            opened, _ = await jambu_rec.call(
                                "browser_session_open", {
                                    "allow_domains": "127.0.0.1",
                                    "require_approval": False,
                                    "network_mode": "offline",
                                },
                            )
                            match = re.search(r"Session\s+(\S+)\s+open", opened)
                            if not match:
                                raise RuntimeError(
                                    f"could not open Jambubrowser session: {opened}",
                                )
                            session_id = match.group(1)
                            # Warm browser/session before task measurements.
                            await jambu_rec.call("browser_session_navigate", {
                                "session_id": session_id,
                                "url": fixture.base_url + "/",
                            })
                            await jambu_rec.call("browser_session_snapshot", {
                                "session_id": session_id,
                            }, snapshot=True)
                            report["setup"]["jambubrowser_open_warmup"] = _summary(
                                jambu_rec.calls,
                            )
                            jambu_rec.calls.clear()

                            for task in selected:
                                # --- Playwright MCP ---
                                fixture.reset()
                                a = Recorder(pw_session)
                                t0 = time.perf_counter()
                                try:
                                    final = await _run_playwright_task(
                                        a, task, fixture.base_url,
                                    )
                                    err = None
                                except Exception as exc:  # noqa: BLE001
                                    final, err = "", f"{type(exc).__name__}: {exc}"
                                wall = (time.perf_counter() - t0) * 1000.0
                                state = fixture.snapshot_state()
                                ok = err is None and task.verify(state, final)
                                row = {
                                    "task": task.id,
                                    "system": "playwright_mcp",
                                    "success": bool(ok),
                                    "wall_ms": round(wall, 2),
                                    "detail": err or (
                                        "ok" if ok else "verification failed / ref missing"
                                    ),
                                    **_summary(a.calls),
                                }
                                report["rows"].append(row)
                                if progress is not None:
                                    progress(row)

                                # --- Jambubrowser MCP ---
                                fixture.reset()
                                b = Recorder(jambu_session)
                                t0 = time.perf_counter()
                                try:
                                    final = await _run_jambu_task(
                                        b, task, fixture.base_url, session_id,
                                    )
                                    err = None
                                except Exception as exc:  # noqa: BLE001
                                    final, err = "", f"{type(exc).__name__}: {exc}"
                                wall = (time.perf_counter() - t0) * 1000.0
                                state = fixture.snapshot_state()
                                ok = err is None and task.verify(state, final)
                                row = {
                                    "task": task.id,
                                    "system": "jambubrowser",
                                    "success": bool(ok),
                                    "wall_ms": round(wall, 2),
                                    "detail": err or (
                                        "ok" if ok else "verification failed / ref missing"
                                    ),
                                    **_summary(b.calls),
                                }
                                report["rows"].append(row)
                                if progress is not None:
                                    progress(row)

                            await jambu_rec.call("browser_session_close", {
                                "session_id": session_id,
                            })
                            report["setup"]["jambubrowser_close"] = _summary(
                                jambu_rec.calls[-1:],
                            )
                    await pw_rec.call("browser_close", {})
    finally:
        if engine_proc is not None:
            _stop_engine(engine_proc)
        fixture.stop()

    report["summary"] = summarize(report["rows"])
    return report


def summarize(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for system in ("playwright_mcp", "jambubrowser"):
        subset = [r for r in rows if r.get("system") == system]
        if not subset:
            continue
        walls = sorted(float(r.get("wall_ms", 0)) for r in subset)
        out[system] = {
            "tasks": len(subset),
            "passed": sum(1 for r in subset if r.get("success")),
            "calls": sum(int(r.get("calls", 0)) for r in subset),
            "tokens": sum(int(r.get("tokens", 0)) for r in subset),
            "snapshot_tokens": sum(
                int(r.get("snapshot_tokens", 0)) for r in subset
            ),
            "wall_ms_total": round(sum(walls), 2),
            "wall_ms_p50": round(walls[len(walls) // 2], 2) if walls else 0.0,
        }
    pw = out.get("playwright_mcp")
    jb = out.get("jambubrowser")
    if pw and jb:
        out["ratios_jambu_over_playwright"] = {
            "tokens": round(jb["tokens"] / pw["tokens"], 3)
            if pw["tokens"] else None,
            "snapshot_tokens": round(
                jb["snapshot_tokens"] / pw["snapshot_tokens"], 3,
            ) if pw["snapshot_tokens"] else None,
            "calls": round(jb["calls"] / pw["calls"], 3)
            if pw["calls"] else None,
            "wall_ms_total": round(
                jb["wall_ms_total"] / pw["wall_ms_total"], 3,
            ) if pw["wall_ms_total"] else None,
        }
    return out


def format_report(report: Dict[str, Any]) -> str:
    lines = [
        "# Local MCP browser benchmark — Playwright MCP vs Jambubrowser",
        "",
        "| Task | System | Calls | Tokens | Snapshot tok | Wall ms | Pass |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in report.get("rows") or []:
        lines.append(
            f"| {row['task']} | {row['system']} | {row['calls']} | "
            f"{row['tokens']} | {row['snapshot_tokens']} | "
            f"{row['wall_ms']} | {'✓' if row['success'] else '✗'} |"
        )
    lines.append("")
    summary = report.get("summary") or {}
    for system in ("playwright_mcp", "jambubrowser"):
        s = summary.get(system)
        if not s:
            continue
        lines.append(
            f"- **{system}**: {s['passed']}/{s['tasks']} passed · "
            f"{s['calls']} calls · {s['tokens']} tokens "
            f"({s['snapshot_tokens']} snapshot) · "
            f"{s['wall_ms_total']} ms total (p50 {s['wall_ms_p50']} ms)"
        )
    ratios = summary.get("ratios_jambu_over_playwright") or {}
    if ratios:
        lines.append(
            f"- **Jambubrowser / Playwright MCP ratios**: "
            f"tokens={ratios['tokens']} · snapshot_tokens={ratios['snapshot_tokens']} · "
            f"calls={ratios['calls']} · wall={ratios['wall_ms_total']}"
        )
    setup = report.get("setup") or {}
    if setup:
        lines.append(
            f"- Setup: engine start {setup.get('jambu_engine_start_ms')} ms · "
            f"Playwright MCP init {setup.get('playwright_mcp_init_ms')} ms · "
            f"Jambubrowser MCP init {setup.get('jambubrowser_mcp_init_ms')} ms · "
            f"Jambu session-open+warmup tokens "
            f"{(setup.get('jambubrowser_open_warmup') or {}).get('tokens')}"
        )
    lines.append(
        "- Tokens are returned tool-content characters / 4; request arguments "
        "and model reasoning are excluded."
    )
    return "\n".join(lines)
