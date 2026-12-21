from __future__ import annotations

from pathlib import Path

from netops.cli import main


def test_render_subcommand_writes_artifacts(scratch_dir: Path, inventory_path: Path, capsys) -> None:
    output = scratch_dir / "build"
    assert main(["render", "--inventory", str(inventory_path), "--output", str(output)]) == 0
    captured = capsys.readouterr()
    assert "Rendered 4 router configs" in captured.out
    assert (output / "netops.clab.yml").is_file()
    assert (output / "configs" / "r4" / "frr.conf").is_file()


def test_render_subcommand_reports_invalid_inventory(scratch_dir: Path, capsys) -> None:
    assert main(["render", "--inventory", str(scratch_dir / "missing.yml"), "--output", str(scratch_dir / "build")]) == 2
    captured = capsys.readouterr()
    assert "Inventory file not found" in captured.err
