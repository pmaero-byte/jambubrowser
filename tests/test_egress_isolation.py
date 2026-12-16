"""Tests for kernel/OS-level egress isolation option."""
from __future__ import annotations

import json
import os
import shutil
import sys

import pytest


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv("JAMBU_EGRESS_ISOLATION", raising=False)
    monkeypatch.delenv("JAMBU_SANDBOX_ACTIVE", raising=False)
    yield


def test_default_status_off_and_egress_status_includes_it():
    from backend.core import egress
    from backend.core.egress_isolation import isolation_status

    status = isolation_status()
    assert status["mode"] == "off"
    assert status["mechanism"] == "none"
    assert status["active"] is False
    combined = egress.status()
    assert combined["isolation"]["mode"] == "off"


def test_platform_mechanism_selection_and_fail_closed():
    from backend.core.egress_isolation import (
        EgressIsolationUnavailable,
        build_isolated_command,
        isolation_status,
    )

    assert isolation_status(platform="darwin")["mechanism"] == "none"
    assert build_isolated_command(
        ["echo", "hi"], mode="off", platform="darwin",
    ) == ["echo", "hi"]

    # sandbox mode on a non-macOS platform is explicitly unavailable.
    with pytest.raises(EgressIsolationUnavailable):
        build_isolated_command(
            ["true"], mode="sandbox", platform="linux",
        )
    # netns mode on macOS is explicitly unavailable.
    with pytest.raises(EgressIsolationUnavailable):
        build_isolated_command(
            ["true"], mode="netns", platform="darwin",
        )


def test_seatbelt_profile_denies_network_except_loopback():
    from backend.core.egress_isolation import seatbelt_profile

    profile = seatbelt_profile(allow_loopback=True)
    assert "(deny network*)" in profile
    assert 'network-bind (local ip "localhost:*")' in profile
    assert 'network-inbound (local ip "localhost:*")' in profile
    assert 'network-outbound (remote ip "localhost:*")' in profile

    strict = seatbelt_profile(allow_loopback=False)
    assert "(deny network*)" in strict
    assert "network-outbound" not in strict


def test_build_commands_for_both_mechanisms(monkeypatch):
    from backend.core import egress_isolation as ei

    monkeypatch.setattr(ei.shutil, "which", lambda name: f"/bin/{name}")
    sandbox_cmd = ei.build_isolated_command(
        ["python", "-V"], mode="sandbox", platform="darwin",
    )
    assert sandbox_cmd[0] == "/bin/sandbox-exec"
    assert sandbox_cmd[1] == "-p"
    assert "JAMBU_SANDBOX_ACTIVE=1" in sandbox_cmd
    assert sandbox_cmd[-2:] == ["python", "-V"]

    monkeypatch.setattr(ei.os, "geteuid", lambda: 501)
    netns_cmd = ei.build_isolated_command(
        ["python", "-V"], mode="netns", platform="linux",
    )
    assert netns_cmd[0] == "/bin/unshare"
    assert "--net" in netns_cmd and "--map-root-user" in netns_cmd
    assert "ip link set lo up" in " ".join(netns_cmd)
    assert netns_cmd[-2:] == ["python", "-V"]

    no_lo = ei.build_isolated_command(
        ["python", "-V"], mode="netns", platform="linux", allow_loopback=False,
    )
    assert "ip link set lo up" not in " ".join(no_lo)


def test_startup_check_requires_active_wrapper(monkeypatch):
    from backend.core.egress_isolation import (
        EgressIsolationUnavailable,
        startup_isolation_check,
    )

    # Explicit mode without wrapper fails with actionable message.
    monkeypatch.setenv("JAMBU_EGRESS_ISOLATION", "required")
    if shutil.which("sandbox-exec") or shutil.which("unshare"):
        with pytest.raises(EgressIsolationUnavailable) as exc:
            startup_isolation_check()
        assert "egress_isolation run" in str(exc.value)
    else:
        with pytest.raises(EgressIsolationUnavailable):
            startup_isolation_check()

    # Wrapper marker satisfies the sandbox self-check.
    monkeypatch.setenv("JAMBU_EGRESS_ISOLATION", "sandbox")
    monkeypatch.setenv("JAMBU_SANDBOX_ACTIVE", "1")
    status = startup_isolation_check(platform="darwin")
    assert status["active"] is True
    assert status["mechanism"] == "sandbox"

    # Default off always passes.
    monkeypatch.setenv("JAMBU_EGRESS_ISOLATION", "off")
    assert startup_isolation_check()["mode"] == "off"


def test_netns_inode_detection(monkeypatch):
    from backend.core import egress_isolation as ei

    inodes = {"/proc/self/ns/net": 42, "/proc/1/ns/net": 41}
    monkeypatch.setattr(
        ei, "_netns_inode", lambda path="/proc/self/ns/net": inodes.get(path),
    )
    assert ei.is_in_isolated_netns() is True
    inodes["/proc/1/ns/net"] = 42
    assert ei.is_in_isolated_netns() is False
    inodes["/proc/1/ns/net"] = None
    assert ei.is_in_isolated_netns() is False


def test_cli_status_prints_json():
    import subprocess

    env = {**os.environ, "JAMBU_EGRESS_ISOLATION": "off"}
    res = subprocess.run(
        [sys.executable, "-m", "backend.core.egress_isolation", "status"],
        capture_output=True, text=True, timeout=15, env=env,
    )
    assert res.returncode == 0, res.stderr
    data = json.loads(res.stdout)
    assert data["mode"] == "off"
    assert data["platform"] == sys.platform


@pytest.mark.skipif(
    not (sys.platform == "darwin" and shutil.which("sandbox-exec")),
    reason="macOS sandbox-exec not available",
)
def test_sandbox_exec_kernel_blocks_external_keeps_loopback():
    from backend.core.egress_isolation import run_isolated_command

    script = """
import socket, sys
srv = socket.socket()
srv.bind(("127.0.0.1", 0))
srv.listen(1)
port = srv.getsockname()[1]
conn = socket.socket()
conn.settimeout(2)
conn.connect(("127.0.0.1", port))
print("loopback-ok")
ext = socket.socket()
ext.settimeout(2)
try:
    ext.connect(("1.1.1.1", 443))
except PermissionError:
    print("external-denied")
    sys.exit(0)
except OSError as exc:
    print("external-denied-" + type(exc).__name__)
    sys.exit(0)
print("external-allowed")
sys.exit(4)
"""
    res = run_isolated_command([sys.executable, "-c", script], timeout=20)
    assert res.returncode == 0, (res.stdout, res.stderr)
    assert "loopback-ok" in res.stdout
    assert "external-denied" in res.stdout
    assert "external-allowed" not in res.stdout


@pytest.mark.skipif(
    not (
        sys.platform.startswith("linux")
        and shutil.which("unshare")
        and shutil.which("ip")
    ),
    reason="Linux unshare/ip not available",
)
def test_linux_netns_kernel_blocks_external_keeps_loopback():
    """Live Linux verification: fresh netns has only loopback, no route out."""
    from backend.core.egress_isolation import run_isolated_command

    script = """
import socket, sys
srv = socket.socket()
srv.bind(("127.0.0.1", 0))
srv.listen(1)
port = srv.getsockname()[1]
conn = socket.socket()
conn.settimeout(2)
conn.connect(("127.0.0.1", port))
print("loopback-ok")
ext = socket.socket()
ext.settimeout(2)
try:
    ext.connect(("1.1.1.1", 443))
except OSError as exc:
    print("external-denied-" + type(exc).__name__)
    sys.exit(0)
print("external-allowed")
sys.exit(4)
"""
    res = run_isolated_command([sys.executable, "-c", script], timeout=20)
    assert res.returncode == 0, (res.stdout, res.stderr)
    assert "loopback-ok" in res.stdout
    assert "external-denied" in res.stdout
    assert "external-allowed" not in res.stdout


@pytest.mark.skipif(
    not (
        sys.platform.startswith("linux")
        and shutil.which("unshare")
        and shutil.which("ip")
    ),
    reason="Linux unshare/ip not available",
)
def test_linux_netns_strict_mode_denies_loopback():
    from backend.core.egress_isolation import run_isolated_command

    script = """
import socket, sys
probe = socket.socket()
probe.settimeout(1)
try:
    probe.connect(("127.0.0.1", 9))
except OSError as exc:
    print("loopback-denied-" + type(exc).__name__)
    sys.exit(0)
print("loopback-allowed")
sys.exit(4)
"""
    res = run_isolated_command(
        [sys.executable, "-c", script], allow_loopback=False, timeout=20,
    )
    assert res.returncode == 0, (res.stdout, res.stderr)
    assert "loopback-denied" in res.stdout
    assert "loopback-allowed" not in res.stdout
