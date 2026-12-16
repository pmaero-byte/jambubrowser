"""Kernel/OS-level egress isolation option (complement to application policy).

``backend/core/egress.py`` enforces the runtime policy at every Python/browser
hop, but it is still an application-layer guard: a subprocess or a compromised
renderer that opens its own socket can bypass it. This module adds an explicit
opt-in **kernel-level** isolation path:

* **macOS (Seatbelt / ``sandbox-exec``):** launches a child under a profile
  that denies all network operations except loopback (``localhost`` bind/
  inbound/outbound). Kernel returns ``EPERM`` for any external socket/connect.
* **Linux (network namespace / ``unshare --net``):** launches a child inside a
  fresh network namespace, optionally bringing ``lo`` up for local app tests.
* **Current-process verification:** ``startup_isolation_check()`` refuses to
  start the engine when ``JAMBU_EGRESS_ISOLATION`` asks for kernel isolation
  but the process was not launched inside the isolated wrapper (macOS detects
  ``JAMBU_SANDBOX_ACTIVE=1``; Linux compares the process netns inode with
  ``/proc/1/ns/net``). Platforms without either mechanism fail closed.

Enable via:
    python -m backend.core.egress_isolation run -- python -m uvicorn backend.engine:app ...

or launch the process yourself under the platform tool and set
``JAMBU_EGRESS_ISOLATION=required``. Default is ``off`` (application-layer
policy unchanged). The loopback allowance lets local-app testing work; if the
application policy is also ``offline``/``local`` the two layers stack.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from typing import Any, Optional, Sequence

ISOLATION_ENV = "JAMBU_EGRESS_ISOLATION"
SANDBOX_ACTIVE_ENV = "JAMBU_SANDBOX_ACTIVE"
VALID_MODES = ("off", "auto", "sandbox", "netns", "required")


class EgressIsolationUnavailable(RuntimeError):
    """Requested kernel isolation mechanism is unavailable on this host."""


def desired_mode() -> str:
    raw = (os.environ.get(ISOLATION_ENV) or "").strip().lower()
    return raw if raw in VALID_MODES else "off"


def seatbelt_profile(*, allow_loopback: bool = True) -> str:
    """Seatbelt profile denying all network I/O except loopback."""
    rules = [
        "(version 1)",
        "(allow default)",
        "(deny network*)",
    ]
    if allow_loopback:
        rules.extend([
            '(allow network-bind (local ip "localhost:*"))',
            '(allow network-inbound (local ip "localhost:*"))',
            '(allow network-outbound (remote ip "localhost:*"))',
        ])
    return "\n".join(rules)


def _netns_inode(path: str = "/proc/self/ns/net") -> Optional[int]:
    try:
        return os.stat(path).st_ino
    except OSError:
        return None


def is_in_isolated_netns() -> bool:
    """Linux: True when this process is not in the init PID's netns."""
    current = _netns_inode("/proc/self/ns/net")
    if current is None:
        return False
    init_ns = _netns_inode("/proc/1/ns/net")
    if init_ns is None:
        # Without a comparison point, /proc/self/ns/net existence alone is
        # not proof of isolation; fail closed for the active check.
        return False
    return current != init_ns


def _sandbox_exec(platform: Optional[str] = None) -> Optional[str]:
    plat = platform or sys.platform
    if plat != "darwin":
        return None
    return shutil.which("sandbox-exec")


def _unshare(platform: Optional[str] = None) -> Optional[str]:
    plat = platform or sys.platform
    if not plat.startswith("linux"):
        return None
    return shutil.which("unshare")


def isolation_status(platform: Optional[str] = None) -> dict[str, Any]:
    plat = platform or sys.platform
    mode = desired_mode()
    sandbox = _sandbox_exec(plat)
    unshare = _unshare(plat)
    mechanism = "none"
    available = True
    detail = "application-layer policy only (isolation off)"
    if mode == "sandbox":
        mechanism, available = "sandbox", bool(sandbox)
        detail = (
            "macOS Seatbelt sandbox-exec available" if available
            else "sandbox-exec is only available on macOS"
        )
    elif mode == "netns":
        mechanism, available = "netns", bool(unshare)
        detail = (
            "Linux unshare --net available" if available
            else "unshare (Linux network namespaces) is not available"
        )
    elif mode in ("auto", "required"):
        if unshare:
            mechanism, available = "netns", True
            detail = "Linux unshare --net selected automatically"
        elif sandbox:
            mechanism, available = "sandbox", True
            detail = "macOS Seatbelt sandbox-exec selected automatically"
        else:
            mechanism, available = "none", False
            detail = "no kernel egress isolation mechanism on this platform"
    active = (
        (os.environ.get(SANDBOX_ACTIVE_ENV) or "").strip() == "1"
        or is_in_isolated_netns()
    )
    return {
        "mode": mode,
        "platform": plat,
        "mechanism": mechanism,
        "available": available,
        "active": active,
        "loopback_allowed": True,
        "detail": detail,
    }


def build_isolated_command(
    argv: Sequence[str],
    *,
    allow_loopback: bool = True,
    mode: Optional[str] = None,
    platform: Optional[str] = None,
) -> list[str]:
    """Wrap *argv* in the requested/supported kernel isolation tool."""
    args = [str(a) for a in argv]
    if not args:
        raise ValueError("argv must not be empty")
    requested = (mode or desired_mode()).strip().lower()
    if requested not in VALID_MODES:
        raise ValueError(f"unknown isolation mode: {requested!r}")
    if requested == "off":
        return args
    plat = platform or sys.platform
    if requested in ("sandbox", "auto", "required"):
        sandbox = _sandbox_exec(plat)
        if sandbox:
            env_bin = shutil.which("env") or "/usr/bin/env"
            profile = seatbelt_profile(allow_loopback=allow_loopback)
            return [
                sandbox, "-p", profile, env_bin,
                f"{SANDBOX_ACTIVE_ENV}=1", *args,
            ]
        if requested == "sandbox":
            raise EgressIsolationUnavailable(
                "sandbox isolation requires macOS sandbox-exec",
            )
    if requested in ("netns", "auto", "required"):
        unshare = _unshare(plat)
        if unshare:
            uid = os.geteuid() if hasattr(os, "geteuid") else 1
            cmd = [unshare, "--net"]
            if uid != 0:
                # Unprivileged user namespaces let the child own/configure
                # its new netns; root can configure it directly.
                cmd.append("--map-root-user")
            if allow_loopback:
                script = 'ip link set lo up 2>/dev/null || true; exec "$@"'
            else:
                script = 'exec "$@"'
            cmd.extend(["/bin/sh", "-c", script, "sh", *args])
            return cmd
        if requested == "netns":
            raise EgressIsolationUnavailable(
                "netns isolation requires Linux unshare",
            )
    raise EgressIsolationUnavailable(
        f"no kernel egress isolation mechanism available for mode={requested!r} "
        f"on {plat}",
    )


def run_isolated_command(
    argv: Sequence[str],
    *,
    allow_loopback: bool = True,
    timeout: float = 30.0,
    capture_output: bool = True,
    text: bool = True,
    platform: Optional[str] = None,
) -> subprocess.CompletedProcess:
    """Run a command under kernel egress isolation (auto mechanism)."""
    mode = desired_mode()
    if mode == "off":
        mode = "auto"
    cmd = build_isolated_command(
        argv, allow_loopback=allow_loopback, mode=mode, platform=platform,
    )
    return subprocess.run(
        cmd, timeout=timeout, capture_output=capture_output, text=text,
        check=False,
    )


def startup_isolation_check(platform: Optional[str] = None) -> dict[str, Any]:
    """Refuse engine startup if kernel isolation was requested but not active."""
    status = isolation_status(platform=platform)
    mode = status["mode"]
    if mode == "off":
        return status
    if not status["available"] and not status["active"]:
        raise EgressIsolationUnavailable(
            f"JAMBU_EGRESS_ISOLATION={mode}: {status['detail']}",
        )
    if not status["active"]:
        mechanism = status["mechanism"]
        raise EgressIsolationUnavailable(
            f"JAMBU_EGRESS_ISOLATION={mode} requires the process to be launched "
            f"inside the {mechanism} isolation wrapper; run:\n"
            "  python -m backend.core.egress_isolation run -- <command...>\n"
            "or launch under the platform tool and set JAMBU_EGRESS_ISOLATION=required",
        )
    return status


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.core.egress_isolation",
        description="Kernel-level egress isolation wrapper/status",
    )
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("status", help="print isolation status JSON")
    run_p = sub.add_parser("run", help="exec a command under kernel isolation")
    run_p.add_argument(
        "--no-loopback", action="store_true",
        help="deny loopback as well as external network",
    )
    run_p.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.cmd == "status":
        print(json.dumps(isolation_status(), indent=2, sort_keys=True))
        return 0
    if args.cmd == "run":
        command = list(args.command or [])
        if command and command[0] == "--":
            command = command[1:]
        if not command:
            parser.error("run requires: -- <command...>")
        try:
            wrapped = build_isolated_command(
                command, allow_loopback=not args.no_loopback, mode="auto",
            )
        except EgressIsolationUnavailable as exc:
            print(f"egress isolation unavailable: {exc}", file=sys.stderr)
            return 2
        env = os.environ.copy()
        if env.get(ISOLATION_ENV, "").strip().lower() in ("", "off"):
            env[ISOLATION_ENV] = (
                "sandbox" if sys.platform == "darwin" else "netns"
            )
        os.execvpe(wrapped[0], wrapped, env)
    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
