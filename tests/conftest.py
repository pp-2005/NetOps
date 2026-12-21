from __future__ import annotations

import copy
import os
import uuid
from pathlib import Path

import pytest

from netops.inventory import load_inventory

ROOT = Path(__file__).resolve().parents[1]
INVENTORY_PATH = ROOT / "inventory" / "netops.yml"


@pytest.fixture(scope="session")
def project_root() -> Path:
    return ROOT


@pytest.fixture(scope="session")
def inventory_path() -> Path:
    return INVENTORY_PATH


@pytest.fixture(scope="session")
def inventory() -> dict:
    return load_inventory(INVENTORY_PATH)


@pytest.fixture
def editable_inventory(inventory: dict) -> dict:
    return copy.deepcopy(inventory)


@pytest.fixture(scope="session")
def scratch_root() -> Path:
    """Workspace-local scratch space; avoids OS temp-dir restrictions."""

    root = Path(os.environ.get("NETOPS_TEST_TMP", ROOT / ".pytest_artifacts"))
    root.mkdir(parents=True, exist_ok=True)
    return root


@pytest.fixture
def scratch_dir(scratch_root: Path) -> Path:
    path = scratch_root / uuid.uuid4().hex[:10]
    path.mkdir(parents=True, exist_ok=False)
    return path
