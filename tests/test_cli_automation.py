from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

import pytest

from netops import cli

FRR_IMAGE = "quay.io/frrouting/frr:containerlab-10.7.1"


def _completed(command: list[str], returncode: int = 0, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(command, returncode, stdout, stderr)


def _install_runtime_fakes(
    monkeypatch: pytest.MonkeyPatch,
    *,
    present: tuple[str, ...] = ("containerlab", "docker"),
    clab_version: str | None = "0.83.0",
    docker_info_rc: int = 0,
    image_rc: int = 0,
) -> list[list[str]]:
    """Replace only the external commands used by _check_preflight."""
    calls: list[list[str]] = []
    present_set = set(present)

    def fake_which(name: str) -> str | None:
        return f"/usr/bin/{name}" if name in present_set else None

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(list(command))
        if command[:2] == ["containerlab", "version"]:
            if clab_version is None:
                return _completed(command, 1, "", "unrecognized version output")
            return _completed(command, 0, f"containerlab version {clab_version}\n")
        if command[:2] == ["docker", "info"]:
            if docker_info_rc == 0:
                return _completed(command, 0, "27.5.1\n")
            return _completed(command, 1, "", "Cannot connect to the Docker daemon\n")
        if command[:3] == ["docker", "image", "inspect"]:
            if image_rc == 0:
                return _completed(command, 0, "[]\n")
            return _completed(command, 1, "", "Error response from daemon: No such image\n")
        raise AssertionError(f"Unexpected external command: {command}")

    monkeypatch.setattr(cli.shutil, "which", fake_which)
    monkeypatch.setattr(cli.subprocess, "run", fake_run)
    return calls


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("0.83.0", (0, 83, 0)),
        ("containerlab version 0.83.0 built by ...", (0, 83, 0)),
        ("v0.71.0", (0, 71, 0)),
        ("1.2.3-rc1", (1, 2, 3)),
        ("development", None),
        ("0.71", None),
        ("", None),
    ],
)
def test_parse_semver(text: str, expected: tuple[int, ...] | None) -> None:
    assert cli._parse_semver(text) == expected


# ---------------------------------------------------------------------------
# Preflight: guard rails that run before touching the lab
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("version", ["0.71.0", "0.83.0"])
def test_preflight_passes_when_prerequisites_are_ready(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], inventory_path: Path, version: str
) -> None:
    calls = _install_runtime_fakes(monkeypatch, clab_version=version)

    rc = cli.main(["preflight", "--inventory", str(inventory_path)])

    output = capsys.readouterr().out
    assert rc == 0
    assert "[ OK ] Inventory valid" in output
    assert f"[ OK ] containerlab {version}" in output
    assert "[ OK ] Docker daemon reachable (server 27.5.1)" in output
    assert f"[ OK ] FRR image present: {FRR_IMAGE}" in output
    assert "Preflight passed. Next: make up" in output
    assert ["containerlab", "version"] in calls
    assert ["docker", "image", "inspect", FRR_IMAGE] in calls


def test_preflight_rejects_invalid_inventory_before_running_commands(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], scratch_dir: Path
) -> None:
    calls = _install_runtime_fakes(monkeypatch)

    rc = cli.main(["preflight", "--inventory", str(scratch_dir / "missing.yml")])

    captured = capsys.readouterr()
    assert rc == 1
    assert "Inventory file not found" in captured.err
    assert calls == []


def test_preflight_fails_when_containerlab_is_missing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], inventory_path: Path
) -> None:
    calls = _install_runtime_fakes(monkeypatch, present=("docker",))

    rc = cli.main(["preflight", "--inventory", str(inventory_path)])

    output = capsys.readouterr().out
    assert rc == 1
    assert "[FAIL] containerlab is not on PATH." in output
    assert "Preflight passed" not in output
    assert ["containerlab", "version"] not in calls


def test_preflight_fails_when_containerlab_version_is_unreadable(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], inventory_path: Path
) -> None:
    _install_runtime_fakes(monkeypatch, clab_version=None)

    rc = cli.main(["preflight", "--inventory", str(inventory_path)])

    output = capsys.readouterr().out
    assert rc == 1
    assert "[FAIL] Could not read the containerlab version." in output


def test_preflight_rejects_containerlab_older_than_minimum(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], inventory_path: Path
) -> None:
    _install_runtime_fakes(monkeypatch, clab_version="0.70.9")

    rc = cli.main(["preflight", "--inventory", str(inventory_path)])

    output = capsys.readouterr().out
    assert rc == 1
    assert "[FAIL] containerlab 0.70.9 is too old for the native FRR kind; need >= 0.71.0." in output
    assert "Preflight passed" not in output


def test_preflight_fails_when_docker_is_missing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], inventory_path: Path
) -> None:
    calls = _install_runtime_fakes(monkeypatch, present=("containerlab",))

    rc = cli.main(["preflight", "--inventory", str(inventory_path)])

    output = capsys.readouterr().out
    assert rc == 1
    assert "[FAIL] docker is not on PATH." in output
    assert not any(call[:1] == ["docker"] for call in calls)


def test_preflight_fails_when_docker_daemon_is_unreachable(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], inventory_path: Path
) -> None:
    calls = _install_runtime_fakes(monkeypatch, docker_info_rc=1)

    rc = cli.main(["preflight", "--inventory", str(inventory_path)])

    output = capsys.readouterr().out
    assert rc == 1
    assert "[FAIL] Docker daemon is not reachable." in output
    assert "Cannot connect to the Docker daemon" in output
    assert not any(call[:3] == ["docker", "image", "inspect"] for call in calls)


def test_preflight_warns_but_continues_when_frr_image_is_not_pulled(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], inventory_path: Path
) -> None:
    _install_runtime_fakes(monkeypatch, image_rc=1)

    rc = cli.main(["preflight", "--inventory", str(inventory_path)])

    output = capsys.readouterr().out
    assert rc == 0
    assert f"[WARN] FRR image not pulled yet: {FRR_IMAGE}" in output
    assert f"Run: docker pull {FRR_IMAGE}" in output
    assert "Preflight passed. Next: make up" in output


# ---------------------------------------------------------------------------
# Deploy / destroy: render artifacts first, then call the right Containerlab verb
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("containerlab_rc", [0, 7], ids=["success", "propagates-failure"])
def test_deploy_renders_then_calls_containerlab(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    scratch_dir: Path,
    inventory_path: Path,
    containerlab_rc: int,
) -> None:
    calls: list[tuple[list[str], Any]] = []

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append((list(command), kwargs.get("cwd")))
        return _completed(command, containerlab_rc)

    monkeypatch.setenv("NETOPS_CONTAINERLAB", "fake-clab")
    monkeypatch.setattr(cli.subprocess, "run", fake_run)
    output = scratch_dir / "build"

    rc = cli.main(["deploy", "--inventory", str(inventory_path), "--output", str(output)])

    assert rc == containerlab_rc
    topology = output / "netops.clab.yml"
    assert topology.is_file()
    assert (output / "configs" / "r4" / "frr.conf").is_file()
    assert calls == [(["fake-clab", "deploy", "-t", str(topology)], cli.REPO_ROOT)]
    assert "Rendered 4 router configs" in capsys.readouterr().out


def test_deploy_reports_missing_containerlab_executable(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], scratch_dir: Path, inventory_path: Path
) -> None:
    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError("containerlab")

    monkeypatch.setenv("NETOPS_CONTAINERLAB", "missing-clab")
    monkeypatch.setattr(cli.subprocess, "run", fake_run)
    output = scratch_dir / "build"

    rc = cli.main(["deploy", "--inventory", str(inventory_path), "--output", str(output)])

    captured = capsys.readouterr()
    assert rc == 127
    assert "Containerlab was not found" in captured.err
    assert (output / "netops.clab.yml").is_file()


def test_destroy_requires_rendered_topology(
    capsys: pytest.CaptureFixture[str], scratch_dir: Path
) -> None:
    rc = cli.main(["destroy", "--output", str(scratch_dir / "not-rendered")])

    captured = capsys.readouterr()
    assert rc == 2
    assert "Topology not found" in captured.err


def test_destroy_calls_containerlab_with_cleanup(
    monkeypatch: pytest.MonkeyPatch, scratch_dir: Path, inventory_path: Path
) -> None:
    output = scratch_dir / "build"
    assert cli.main(["render", "--inventory", str(inventory_path), "--output", str(output)]) == 0
    topology = output / "netops.clab.yml"
    calls: list[list[str]] = []

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(list(command))
        return _completed(command, 0)

    monkeypatch.setenv("NETOPS_CONTAINERLAB", "fake-clab")
    monkeypatch.setattr(cli.subprocess, "run", fake_run)

    assert cli.main(["destroy", "--output", str(output)]) == 0
    assert calls == [["fake-clab", "destroy", "-t", str(topology), "--cleanup"]]


# ---------------------------------------------------------------------------
# Backup: capture every router or report partial failure explicitly
# ---------------------------------------------------------------------------


def _install_backup_fake(monkeypatch: pytest.MonkeyPatch, failing: set[str] | None = None) -> list[list[str]]:
    calls: list[list[str]] = []
    failing = failing or set()

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(list(command))
        container = command[2]
        router = container.rsplit("-", 1)[-1]
        if router in failing:
            return _completed(command, 1, "", "container is not running\n")
        return _completed(command, 0, f"hostname {router}\n", "")

    monkeypatch.setattr(cli.shutil, "which", lambda name: "/usr/bin/docker" if name == "docker" else None)
    monkeypatch.setattr(cli.subprocess, "run", fake_run)
    return calls


def test_backup_saves_every_routers_running_config(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], scratch_dir: Path, inventory_path: Path
) -> None:
    calls = _install_backup_fake(monkeypatch)
    output_dir = scratch_dir / "backups"

    rc = cli.main(["backup", "--inventory", str(inventory_path), "--output-dir", str(output_dir)])

    captured = capsys.readouterr()
    assert rc == 0
    snapshots = [path for path in output_dir.iterdir() if path.is_dir()]
    assert len(snapshots) == 1
    snapshot = snapshots[0]
    assert re.fullmatch(r"\d{8}T\d{6}Z", snapshot.name)
    assert {path.name for path in snapshot.iterdir()} == {"r1.conf", "r2.conf", "r3.conf", "r4.conf"}
    for router in ("r1", "r2", "r3", "r4"):
        assert (snapshot / f"{router}.conf").read_text(encoding="utf-8") == f"hostname {router}\n"
        assert f"Saved {router} ->" in captured.out
    assert len(calls) == 4
    assert all(call[:5] == ["docker", "exec", call[2], "vtysh", "-c"] for call in calls)
    assert all(call[-1] == "show running-config" for call in calls)
    assert [call[2] for call in calls] == [f"clab-netops-lab-{router}" for router in ("r1", "r2", "r3", "r4")]
    assert "Backup complete:" in captured.out


def test_backup_reports_partial_failure_but_keeps_successful_files(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], scratch_dir: Path, inventory_path: Path
) -> None:
    _install_backup_fake(monkeypatch, failing={"r3"})
    output_dir = scratch_dir / "backups"

    rc = cli.main(["backup", "--inventory", str(inventory_path), "--output-dir", str(output_dir)])

    captured = capsys.readouterr()
    assert rc == 1
    snapshot = next(path for path in output_dir.iterdir() if path.is_dir())
    assert {path.name for path in snapshot.iterdir()} == {"r1.conf", "r2.conf", "r4.conf"}
    assert "Could not back up r3" in captured.err
    assert "container is not running" in captured.err
    assert "Backup completed with 1 failure(s)" in captured.err
    assert not (snapshot / "r3.conf").exists()


def test_backup_fails_cleanly_when_docker_is_missing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], scratch_dir: Path, inventory_path: Path
) -> None:
    monkeypatch.setattr(cli.shutil, "which", lambda name: None)
    output_dir = scratch_dir / "backups"

    rc = cli.main(["backup", "--inventory", str(inventory_path), "--output-dir", str(output_dir)])

    captured = capsys.readouterr()
    assert rc == 127
    assert "docker was not found on PATH." in captured.err
    assert not output_dir.exists()
