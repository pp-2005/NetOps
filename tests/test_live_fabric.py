"""Live checks for a deployed NetOps Lab.

Run:
    make up
    make test-live

or:
    RUN_LIVE=1 python -m pytest -q -m live -s

Without RUN_LIVE=1 every test in this module is skipped.

The suite is split into two layers:
1. Read-only baseline checks parameterized per adjacency, ping and route so a
   failure names the exact router, peer or prefix.
2. Stateful fault-injection scenarios (primary WAN, backup WAN and both WANs).
   Each scenario shuts interfaces inside a context manager and restores them in
   finally, then waits for the baseline to converge again.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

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

SITES = {
    "r1": "site-a",
    "r2": "site-a",
    "r3": "site-b",
    "r4": "site-b",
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

# Directed loopback-to-loopback pings: 4 routers x 3 other routers = 12.
ALL_PING_PAIRS: list[tuple[str, str]] = [
    (src, dst) for src in LOOPBACKS for dst in LOOPBACKS if src != dst
]
INTER_SITE_PING_PAIRS = [
    (src, dst) for src, dst in ALL_PING_PAIRS if SITES[src] != SITES[dst]
]
INTRA_SITE_PING_PAIRS = [
    (src, dst) for src, dst in ALL_PING_PAIRS if SITES[src] == SITES[dst]
]

# router -> destination loopback -> (FIB next hop, outgoing interface)
BASELINE_PATHS: dict[str, dict[str, tuple[str, str]]] = {
    "r1": {"10.255.0.3": ("192.0.2.2", "eth2"), "10.255.0.4": ("192.0.2.2", "eth2")},
    "r2": {"10.255.0.3": ("192.0.2.6", "eth2"), "10.255.0.4": ("192.0.2.6", "eth2")},
    "r3": {"10.255.0.1": ("192.0.2.1", "eth1"), "10.255.0.2": ("192.0.2.1", "eth1")},
    "r4": {"10.255.0.1": ("192.0.2.5", "eth1"), "10.255.0.2": ("192.0.2.5", "eth1")},
}

# Primary path r1:eth2 (r1<->r3) is shut down.
# r1 and r3 lose their eBGP routes and fall back to iBGP through the same-site
# peer. The BGP next hop is that peer's loopback (10.255.0.2 on r1, 10.255.0.4
# on r3); OSPF resolves that loopback to the directly connected FIB next hop.
# r2 and r4 keep using their directly connected backup eBGP paths.
PRIMARY_DOWN_PATHS: dict[str, dict[str, tuple[str, str]]] = {
    "r1": {"10.255.0.3": ("10.0.1.2", "eth1"), "10.255.0.4": ("10.0.1.2", "eth1")},
    "r2": BASELINE_PATHS["r2"],
    "r3": {"10.255.0.1": ("10.0.2.2", "eth2"), "10.255.0.2": ("10.0.2.2", "eth2")},
    "r4": BASELINE_PATHS["r4"],
}

# Backup path r2:eth2 (r2<->r4) is shut down.
# r2 and r4 lose their eBGP routes and fall back to iBGP through their
# same-site primary peer. r1 and r3 keep using the primary eBGP path directly.
# r2 resolves r1's loopback over OSPF (via 10.0.1.1 on eth1).
# r4 resolves r3's loopback over OSPF (via 10.0.2.1 on eth2).
BACKUP_DOWN_PATHS: dict[str, dict[str, tuple[str, str]]] = {
    "r1": BASELINE_PATHS["r1"],
    "r2": {"10.255.0.3": ("10.0.1.1", "eth1"), "10.255.0.4": ("10.0.1.1", "eth1")},
    "r3": BASELINE_PATHS["r3"],
    "r4": {"10.255.0.1": ("10.0.2.1", "eth2"), "10.255.0.2": ("10.0.2.1", "eth2")},
}

BGP_CASES = [
    pytest.param(router, neighbor, id=f"{router}-to-{neighbor}")
    for router, expected in EXPECTED_BGP.items()
    for neighbor in expected
]

PING_CASES = [pytest.param(src, dst, id=f"{src}-to-{dst}") for src, dst in ALL_PING_PAIRS]

PATH_CASES = [
    pytest.param(router, destination, expected, id=f"{router}-to-{destination}")
    for router, destinations in BASELINE_PATHS.items()
    for destination, expected in destinations.items()
]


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


def _pings_pass(pairs: list[tuple[str, str]]) -> bool:
    for src, dst in pairs:
        if not _ping(src, dst):
            return False
    return True


def _all_pings_fail(pairs: list[tuple[str, str]]) -> bool:
    failed = False
    for src, dst in pairs:
        if _ping(src, dst):
            return False
        failed = True
    return failed


def _wait_for_baseline(timeout: float = 90) -> None:
    """Wait until control plane, forwarding table and data plane match baseline."""
    _wait_until(_all_bgp_sessions_established, "all iBGP and eBGP sessions to become Established", timeout=timeout)
    _wait_until(lambda: _paths_match(BASELINE_PATHS), "baseline FIB paths to be selected", timeout=timeout)
    _wait_until(lambda: _pings_pass(ALL_PING_PAIRS), "all 12 directed loopback pings to pass", timeout=45)


@contextmanager
def _interfaces_shutdown(targets: list[tuple[str, str]]) -> Iterator[None]:
    """Administratively shut interfaces and always restore them on exit.

    The shutdown is real (vtysh 'shutdown'), not a mocked route change. If a
    test raises or times out, every interface that was successfully shut down
    is restored with 'no shutdown' before the exception leaves this block.
    """
    shut_down: list[tuple[str, str]] = []
    try:
        for router_name, interface_name in targets:
            completed = _vtysh(
                router_name,
                "configure terminal",
                f"interface {interface_name}",
                "shutdown",
            )
            if completed.returncode != 0:
                raise AssertionError(
                    f"Could not shut down {router_name}:{interface_name}: "
                    f"{completed.stderr.strip() or completed.stdout.strip()}"
                )
            shut_down.append((router_name, interface_name))
        yield
    finally:
        restore_failures: list[str] = []
        for router_name, interface_name in reversed(shut_down):
            completed = _vtysh(
                router_name,
                "configure terminal",
                f"interface {interface_name}",
                "no shutdown",
            )
            if completed.returncode != 0:
                restore_failures.append(
                    f"{router_name}:{interface_name}: {completed.stderr.strip() or completed.stdout.strip()}"
                )
        if restore_failures:
            raise AssertionError("Failed to restore lab interfaces: " + "; ".join(restore_failures))


# ---------------------------------------------------------------------------
# Baseline control plane: one case per directed adjacency.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("router_name", "neighbor"), BGP_CASES)
def test_bgp_peer_is_established(router_name: str, neighbor: str) -> None:
    def peer_is_established() -> bool:
        return str(_bgp_peer_states(router_name).get(neighbor, "")).lower() == "established"

    _wait_until(peer_is_established, f"{router_name}: BGP neighbor {neighbor} to become Established")
    states = _bgp_peer_states(router_name)
    assert str(states.get(neighbor, "")).lower() == "established", (
        f"{router_name}: BGP neighbor {neighbor} is {states.get(neighbor)!r}, peers seen: {states}"
    )


@pytest.mark.parametrize("router_name", sorted(OSPF_NEIGHBOR_ID), ids=sorted(OSPF_NEIGHBOR_ID))
def test_ospf_adjacency_is_full(router_name: str) -> None:
    neighbor_id = OSPF_NEIGHBOR_ID[router_name]
    _wait_until(lambda: _ospf_full(router_name), f"{router_name}: OSPF neighbor {neighbor_id} to reach Full")
    assert _ospf_full(router_name), f"{router_name}: no Full OSPF adjacency with {neighbor_id}"


# ---------------------------------------------------------------------------
# Baseline data plane: one case per directed ping and per forwarding entry.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("src", "dst"), PING_CASES)
def test_loopback_ping(src: str, dst: str) -> None:
    _wait_until(lambda: _ping(src, dst), f"loopback ping {src} ({LOOPBACKS[src]}) -> {dst} ({LOOPBACKS[dst]})")


@pytest.mark.parametrize(("router_name", "destination", "expected"), PATH_CASES)
def test_baseline_forwarding_path(router_name: str, destination: str, expected: tuple[str, str]) -> None:
    _wait_until(
        lambda: _route_via(router_name, destination) == expected,
        f"{router_name}: route to {destination} via {expected[0]} dev {expected[1]}",
    )
    actual = _route_via(router_name, destination)
    assert actual == expected, f"{router_name}: route to {destination} is {actual}, expected {expected}"


# ---------------------------------------------------------------------------
# Fault injection scenarios. Each restores the lab and re-verifies baseline.
# ---------------------------------------------------------------------------


def test_primary_wan_failure_fails_over_to_backup_path(record_property) -> None:
    _wait_for_baseline()
    started = time.monotonic()
    with _interfaces_shutdown([("r1", "eth2")]):
        _wait_until(
            lambda: _paths_match(PRIMARY_DOWN_PATHS),
            "all routers to move to the expected primary-WAN-down forwarding paths",
            timeout=60,
        )
        _wait_until(
            lambda: _pings_pass(ALL_PING_PAIRS),
            "all 12 directed loopback pings to pass over the backup path",
            timeout=60,
        )
        failover_seconds = time.monotonic() - started

    _wait_for_baseline(timeout=90)
    record_property("failover_seconds", round(failover_seconds, 2))
    print(f"\nObserved primary-WAN failover time: {failover_seconds:.2f}s")


def test_backup_wan_failure_switches_to_primary_via_ibgp(record_property) -> None:
    _wait_for_baseline()
    started = time.monotonic()
    with _interfaces_shutdown([("r2", "eth2")]):
        _wait_until(
            lambda: _paths_match(BACKUP_DOWN_PATHS),
            "all routers to move to the expected backup-WAN-down forwarding paths",
            timeout=60,
        )
        _wait_until(
            lambda: _pings_pass(ALL_PING_PAIRS),
            "all 12 directed loopback pings to pass over the primary path",
            timeout=60,
        )
        switchover_seconds = time.monotonic() - started

    _wait_for_baseline(timeout=90)
    record_property("backup_switchover_seconds", round(switchover_seconds, 2))
    print(f"\nObserved backup-WAN switchover time: {switchover_seconds:.2f}s")


def test_dual_wan_outage_isolates_sites_but_keeps_intra_site_reachability() -> None:
    _wait_for_baseline()
    with _interfaces_shutdown([("r1", "eth2"), ("r2", "eth2")]):
        _wait_until(
            lambda: _all_pings_fail(INTER_SITE_PING_PAIRS),
            "all 8 inter-site pings to fail while both WANs are down",
            timeout=75,
        )
        assert _pings_pass(INTRA_SITE_PING_PAIRS), (
            "Intra-site reachability broke during a WAN outage; "
            "only inter-site traffic should be isolated."
        )

    _wait_for_baseline(timeout=120)
