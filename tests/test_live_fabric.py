"""Live checks for a deployed NetOps Lab.

Run:
    make up
    make test-live

or:
    RUN_LIVE=1 python -m pytest -q -m live -s

Without RUN_LIVE=1 every test in this module is skipped.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

import pytest

from netops.inventory import load_inventory

pytestmark = pytest.mark.live

ROOT = Path(__file__).resolve().parents[1]
DATA = load_inventory(ROOT / "inventory" / "netops.yml")
LAB_NAME = DATA["lab"]["name"]

LOOPBACKS = {
    "r1": "10.255.0.1",
    "r2": "10.255.0.2",
    "r3": "10.255.0.3",
    "r4": "10.255.0.4",
}

EXPECTED_BGP = {
    "r1": {"10.255.0.2": 65001, "192.0.2.2": 65002},
    "r2": {"10.255.0.1": 65001, "192.0.2.6": 65002},
    "r3": {"10.255.0.4": 65002, "192.0.2.1": 65001},
    "r4": {"10.255.0.3": 65002, "192.0.2.5": 65001},
}

OSPF_NEIGHBOR_ID = {
    "r1": "10.255.0.2",
    "r2": "10.255.0.1",
    "r3": "10.255.0.4",
    "r4": "10.255.0.3",
}

# router -> destination loopback -> (next hop, outgoing interface)
BASELINE_PATHS = {
    "r1": {"10.255.0.3": ("192.0.2.2", "eth2"), "10.255.0.4": ("192.0.2.2", "eth2")},
    "r2": {"10.255.0.3": ("192.0.2.6", "eth2"), "10.255.0.4": ("192.0.2.6", "eth2")},
    "r3": {"10.255.0.1": ("192.0.2.1", "eth1"), "10.255.0.2": ("192.0.2.1", "eth1")},
    "r4": {"10.255.0.1": ("192.0.2.5", "eth1"), "10.255.0.2": ("192.0.2.5", "eth1")},
}

# After the primary WAN fails, the best paths are iBGP through the same-site peer:
# the BGP next hop is the peer loopback (10.255.0.2 for r1, 10.255.0.4 for r3).
# OSPF resolves that loopback to the directly connected next hop shown by `ip route get`:
# 10.0.1.2 on r1:eth1 and 10.0.2.2 on r3:eth2.
FAILOVER_PATHS = {
    "r1": {"10.255.0.3": ("10.0.1.2", "eth1"), "10.255.0.4": ("10.0.1.2", "eth1")},
    "r3": {"10.255.0.1": ("10.0.2.2", "eth2"), "10.255.0.2": ("10.0.2.2", "eth2")},
}


def _run(command: list[str], timeout: float = 20) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, timeout=timeout)


def _container(router_name: str) -> str:
    return f"clab-{LAB_NAME}-{router_name}"


def _vtysh(router_name: str, *commands: str, timeout: float = 20) -> subprocess.CompletedProcess[str]:
    command = ["docker", "exec", _container(router_name), "vtysh"]
    for item in commands:
        command.extend(["-c", item])
    return _run(command, timeout=timeout)


def _vtysh_json(router_name: str, command: str) -> dict[str, Any]:
    completed = _vtysh(router_name, command)
    if completed.returncode != 0:
        raise AssertionError(
            f"vtysh failed on {router_name} for {command!r}: {completed.stderr.strip() or completed.stdout.strip()}"
        )
    output = completed.stdout.strip()
    start, end = output.find("{"), output.rfind("}")
    if start == -1 or end == -1:
        raise AssertionError(f"Expected JSON from {router_name} {command!r}; got: {output[:400]!r}")
    try:
        return json.loads(output[start : end + 1])
    except json.JSONDecodeError as exc:
        raise AssertionError(f"Could not parse JSON from {router_name} {command!r}: {output[:400]!r}") from exc


def _wait_until(predicate: Callable[[], Any], what: str, timeout: float = 90, interval: float = 1.5) -> Any:
    deadline = time.monotonic() + timeout
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            result = predicate()
            if result:
                return result
        except Exception as exc:  # keep polling until timeout
            last_error = exc
        time.sleep(interval)
    suffix = f" Last error: {last_error!r}" if last_error is not None else ""
    raise AssertionError(f"Timed out after {timeout:.0f}s waiting for {what}.{suffix}")


@pytest.fixture(scope="module", autouse=True)
def live_lab_required() -> None:
    if os.environ.get("RUN_LIVE") != "1":
        pytest.skip("Set RUN_LIVE=1 and deploy the lab first: make up")
    if shutil.which("docker") is None:
        pytest.skip("docker is not on PATH")
    probe = _run(["docker", "info", "--format", "{{.ServerVersion}}"])
    if probe.returncode != 0:
        pytest.fail(
            "Docker daemon is not reachable. Start Docker Desktop/Engine before running live tests. "
            + (probe.stderr.strip() or probe.stdout.strip())
        )


def _bgp_peer_states(router_name: str) -> dict[str, str]:
    payload = _vtysh_json(router_name, "show bgp summary json")
    states: dict[str, str] = {}

    def visit(node: Any) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if isinstance(value, dict):
                    state = value.get("state")
                    has_remote_as = any(k in value for k in ("remoteAs", "remoteAS", "remote_as"))
                    if isinstance(state, str) and has_remote_as:
                        states.setdefault(key, state)
                    visit(value)
        elif isinstance(node, list):
            for item in node:
                visit(item)

    visit(payload)
    return states


def _all_bgp_sessions_established() -> bool:
    for router_name, expected in EXPECTED_BGP.items():
        states = _bgp_peer_states(router_name)
        for neighbor in expected:
            if str(states.get(neighbor, "")).lower() != "established":
                return False
    return True


def _ospf_full(router_name: str) -> bool:
    completed = _vtysh(router_name, "show ip ospf neighbor")
    if completed.returncode != 0:
        return False
    neighbor_id = OSPF_NEIGHBOR_ID[router_name]
    return any(neighbor_id in line and "Full" in line for line in completed.stdout.splitlines())


def _route_via(router_name: str, destination: str) -> tuple[str | None, str | None]:
    completed = _run(["docker", "exec", _container(router_name), "ip", "route", "get", destination])
    if completed.returncode != 0:
        raise AssertionError(
            f"ip route get {destination} failed on {router_name}: {completed.stderr.strip() or completed.stdout.strip()}"
        )
    output = completed.stdout.strip()
    via_match = re.search(r"\bvia (\S+)", output)
    dev_match = re.search(r"\bdev (\S+)", output)
    return (via_match.group(1) if via_match else None, dev_match.group(1) if dev_match else None)


def _paths_match(expected_paths: dict[str, dict[str, tuple[str, str]]]) -> bool:
    for router_name, destinations in expected_paths.items():
        for destination, expected in destinations.items():
            if _route_via(router_name, destination) != expected:
                return False
    return True


def _ping(src: str, dst: str) -> bool:
    completed = _run(
        ["docker", "exec", _container(src), "ping", "-c", "1", "-W", "2", "-I", LOOPBACKS[src], LOOPBACKS[dst]],
        timeout=15,
    )
    if completed.returncode != 0 and "not found" in ((completed.stderr or "") + (completed.stdout or "")).lower():
        raise AssertionError(
            "ping is not available inside the FRR container. Install iputils-ping in the image or adapt _ping()."
        )
    return completed.returncode == 0


def test_bgp_sessions_are_established() -> None:
    _wait_until(_all_bgp_sessions_established, "all iBGP and eBGP sessions to become Established")

    for router_name, expected in EXPECTED_BGP.items():
        states = _bgp_peer_states(router_name)
        for neighbor in expected:
            assert str(states.get(neighbor, "")).lower() == "established", (
                f"{router_name}: BGP neighbor {neighbor} is {states.get(neighbor)!r}, peers seen: {states}"
            )


def test_ospf_adjacencies_are_full() -> None:
    _wait_until(lambda: all(_ospf_full(router_name) for router_name in OSPF_NEIGHBOR_ID), "OSPF neighbors to reach Full state")

    for router_name, neighbor_id in OSPF_NEIGHBOR_ID.items():
        assert _ospf_full(router_name), f"{router_name}: no Full OSPF adjacency with {neighbor_id}"


def test_all_loopbacks_are_reachable() -> None:
    pairs = [(src, dst) for src in LOOPBACKS for dst in LOOPBACKS if src != dst]
    failures: list[str] = []

    def all_reachable() -> bool:
        failures.clear()
        for src, dst in pairs:
            if not _ping(src, dst):
                failures.append(f"{src} ({LOOPBACKS[src]}) -> {dst} ({LOOPBACKS[dst]})")
        return not failures

    _wait_until(all_reachable, "all 12 loopback-to-loopback pings to pass")
    assert not failures, "Unreachable loopback pairs: " + ", ".join(failures)


def test_primary_wan_paths_are_preferred() -> None:
    _wait_until(lambda: _paths_match(BASELINE_PATHS), "primary eBGP paths to be selected")
    for router_name, destinations in BASELINE_PATHS.items():
        for destination, expected in destinations.items():
            assert _route_via(router_name, destination) == expected


def test_primary_wan_failure_fails_over_to_backup_path(record_property) -> None:
    _wait_until(lambda: _paths_match(BASELINE_PATHS), "baseline paths before starting the failure test")
    _wait_until(lambda: _ping("r1", "r3") and _ping("r1", "r4"), "baseline pings before failure injection")

    shutdown = _vtysh("r1", "configure terminal", "interface eth2", "shutdown")
    assert shutdown.returncode == 0, f"Could not shut down r1:eth2: {shutdown.stderr.strip()}"
    started = time.monotonic()
    try:
        _wait_until(lambda: _paths_match(FAILOVER_PATHS), "traffic to move to the backup WAN path", timeout=45)

        def ping_after_failover() -> bool:
            return _ping("r1", "r3") and _ping("r1", "r4") and _ping("r3", "r1") and _ping("r4", "r1")
        _wait_until(ping_after_failover, "loopback reachability over the backup path", timeout=30)
        failover_seconds = time.monotonic() - started
    finally:
        restore = _vtysh("r1", "configure terminal", "interface eth2", "no shutdown")
        assert restore.returncode == 0, f"Could not restore r1:eth2: {restore.stderr.strip()}"

    _wait_until(lambda: _paths_match(BASELINE_PATHS), "primary WAN path to be restored", timeout=90)
    record_property("failover_seconds", round(failover_seconds, 2))
    print(f"\nObserved primary-WAN failover time: {failover_seconds:.2f}s")
