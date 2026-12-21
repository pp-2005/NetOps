"""Command-line entry points for NetOps Lab."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from .inventory import InventoryError, load_inventory
from .render import DEFAULT_OUTPUT, REPO_ROOT, render_all

DEFAULT_INVENTORY = REPO_ROOT / "inventory" / "netops.yml"
DEFAULT_BACKUPS = REPO_ROOT / "backups"
MIN_CONTAINERLAB = (0, 71, 0)


def _error(message: str) -> None:
    print(f"[ERROR] {message}", file=sys.stderr)


def _render(inventory: Path, output: Path):
    result = render_all(inventory, output_dir=output)
    print(f"Rendered {len(result.config_files)} router configs and topology -> {result.output_dir}")
    print(f"Topology: {result.topology_file}")
    return result


def _cmd_render(args: argparse.Namespace) -> int:
    try:
        _render(args.inventory, args.output)
    except InventoryError as exc:
        _error(str(exc))
        return 2
    print(f"Next: containerlab deploy -t {args.output / 'netops.clab.yml'}")
    return 0


def _containerlab_command(verb: str, topology: Path) -> list[str]:
    executable = os.environ.get("NETOPS_CONTAINERLAB", "containerlab")
    return [executable, verb, "-t", str(topology)]


def _run_containerlab(verb: str, topology: Path, *, destroy: bool = False) -> int:
    command = _containerlab_command(verb, topology)
    if destroy:
        command.append("--cleanup")
    try:
        completed = subprocess.run(command, cwd=REPO_ROOT)
    except FileNotFoundError:
        _error(
            "Containerlab was not found. Install it inside WSL2 Ubuntu "
            "(see docs/setup-wsl.md), then run: make preflight"
        )
        return 127
    return completed.returncode


def _cmd_deploy(args: argparse.Namespace) -> int:
    try:
        result = _render(args.inventory, args.output)
    except InventoryError as exc:
        _error(str(exc))
        return 2
    return _run_containerlab("deploy", result.topology_file)


def _cmd_destroy(args: argparse.Namespace) -> int:
    topology = args.output / "netops.clab.yml"
    if not topology.is_file():
        _error(f"Topology not found: {topology}. Run 'netops render' first.")
        return 2
    return _run_containerlab("destroy", topology, destroy=True)


def _cmd_backup(args: argparse.Namespace) -> int:
    try:
        data = load_inventory(args.inventory)
    except InventoryError as exc:
        _error(str(exc))
        return 2

    if shutil.which("docker") is None:
        _error("docker was not found on PATH.")
        return 127

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target_dir = args.output_dir / stamp
    target_dir.mkdir(parents=True, exist_ok=True)
    lab_name = data["lab"]["name"]
    failures = 0
    for router_name in data["routers"]:
        container = f"clab-{lab_name}-{router_name}"
        completed = subprocess.run(
            ["docker", "exec", container, "vtysh", "-c", "show running-config"],
            capture_output=True,
            text=True,
        )
        if completed.returncode != 0:
            failures += 1
            _error(f"Could not back up {router_name} from {container}: {completed.stderr.strip()}")
            continue
        destination = target_dir / f"{router_name}.conf"
        destination.write_text(completed.stdout, encoding="utf-8", newline="\n")
        print(f"Saved {router_name} -> {destination}")
    if failures:
        _error(f"Backup completed with {failures} failure(s): {target_dir}")
        return 1
    print(f"Backup complete: {target_dir}")
    return 0


def _parse_semver(text: str) -> tuple[int, ...] | None:
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", text)
    if not match:
        return None
    return tuple(int(part) for part in match.groups())


def _check_preflight(inventory: Path) -> int:
    ok = True

    try:
        data = load_inventory(inventory)
    except InventoryError as exc:
        _error(str(exc))
        return 1
    print(f"[ OK ] Inventory valid: {inventory} ({len(data['routers'])} routers, {len(data['links'])} links)")

    clab_path = shutil.which("containerlab")
    if clab_path is None:
        print("[FAIL] containerlab is not on PATH.")
        print("       Install it inside WSL2 Ubuntu (see docs/setup-wsl.md), not PowerShell.")
        ok = False
    else:
        completed = subprocess.run(["containerlab", "version"], capture_output=True, text=True)
        version = _parse_semver((completed.stdout or "") + (completed.stderr or ""))
        if completed.returncode != 0 or version is None:
            print("[FAIL] Could not read the containerlab version. Run: containerlab version")
            ok = False
        elif version < MIN_CONTAINERLAB:
            wanted = ".".join(str(x) for x in MIN_CONTAINERLAB)
            found = ".".join(str(x) for x in version)
            print(f"[FAIL] containerlab {found} is too old for the native FRR kind; need >= {wanted}.")
            print("       Upgrade: sudo -E containerlab version upgrade")
            ok = False
        else:
            found = ".".join(str(x) for x in version)
            print(f"[ OK ] containerlab {found}")

    docker_ok = False
    docker_path = shutil.which("docker")
    if docker_path is None:
        print("[FAIL] docker is not on PATH.")
        ok = False
    else:
        completed = subprocess.run(
            ["docker", "info", "--format", "{{.ServerVersion}}"], capture_output=True, text=True
        )
        if completed.returncode != 0:
            print("[FAIL] Docker daemon is not reachable.")
            print("       Open Docker Desktop, enable WSL integration for Ubuntu, or start Docker Engine.")
            message = (completed.stderr or completed.stdout or "").strip().splitlines()
            if message:
                print(f"       {message[-1]}")
            ok = False
        else:
            docker_ok = True
            print(f"[ OK ] Docker daemon reachable (server {completed.stdout.strip()})")

    if docker_ok:
        image = data["lab"]["image"]
        completed = subprocess.run(
            ["docker", "image", "inspect", image], capture_output=True, text=True
        )
        if completed.returncode == 0:
            print(f"[ OK ] FRR image present: {image}")
        else:
            print(f"[WARN] FRR image not pulled yet: {image}")
            print(f"       Run: docker pull {image}")

    if ok:
        print("Preflight passed. Next: make up")
        return 0
    print("Preflight failed. Fix the [FAIL] items above and run 'make preflight' again.")
    return 1


def _cmd_preflight(args: argparse.Namespace) -> int:
    return _check_preflight(args.inventory)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="netops",
        description="NetOps Lab: inventory-driven FRRouting lab automation.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    for name, summary in (
        ("render", "render FRR configs and the Containerlab topology"),
        ("deploy", "render, then deploy the topology with Containerlab"),
        ("destroy", "destroy the running Containerlab topology"),
    ):
        command = subparsers.add_parser(name, help=summary)
        command.add_argument("--inventory", type=Path, default=DEFAULT_INVENTORY)
        command.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
        if name == "render":
            command.set_defaults(func=_cmd_render)
        elif name == "deploy":
            command.set_defaults(func=_cmd_deploy)
        else:
            command.set_defaults(func=_cmd_destroy)

    preflight = subparsers.add_parser("preflight", help="check prerequisites before deploying")
    preflight.add_argument("--inventory", type=Path, default=DEFAULT_INVENTORY)
    preflight.set_defaults(func=_cmd_preflight)

    backup = subparsers.add_parser("backup", help="save running configs from the live lab")
    backup.add_argument("--inventory", type=Path, default=DEFAULT_INVENTORY)
    backup.add_argument("--output-dir", type=Path, default=DEFAULT_BACKUPS)
    backup.set_defaults(func=_cmd_backup)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
