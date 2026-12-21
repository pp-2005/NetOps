from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from netops.inventory import InventoryError, load_inventory, parse_endpoint, validate_inventory


def _errors_text(data: dict) -> str:
    return "\n".join(validate_inventory(data))


def test_shipped_inventory_is_valid(inventory: dict) -> None:
    assert validate_inventory(inventory) == []


def test_two_sites_four_routers_and_four_links(inventory: dict) -> None:
    assert set(inventory["sites"]) == {"site-a", "site-b"}
    assert list(inventory["routers"]) == ["r1", "r2", "r3", "r4"]
    assert len(inventory["links"]) == 4

    kinds = {name: link["kind"] for name, link in inventory["links"].items()}
    assert kinds == {
        "site-a-core": "ospf",
        "site-b-core": "ospf",
        "wan-primary": "ebgp",
        "wan-backup": "ebgp",
    }
    assert inventory["links"]["wan-primary"]["role"] == "primary"
    assert inventory["links"]["wan-backup"]["role"] == "backup"
    assert inventory["links"]["wan-primary"]["endpoints"] == ["r1:eth2", "r3:eth1"]
    assert inventory["links"]["wan-backup"]["endpoints"] == ["r2:eth2", "r4:eth1"]


def test_expected_address_plan(inventory: dict) -> None:
    expected_loopbacks = {
        "r1": "10.255.0.1/32",
        "r2": "10.255.0.2/32",
        "r3": "10.255.0.3/32",
        "r4": "10.255.0.4/32",
    }
    expected_interfaces = {
        "r1": {"eth1": "10.0.1.1/30", "eth2": "192.0.2.1/30"},
        "r2": {"eth1": "10.0.1.2/30", "eth2": "192.0.2.5/30"},
        "r3": {"eth1": "192.0.2.2/30", "eth2": "10.0.2.1/30"},
        "r4": {"eth1": "192.0.2.6/30", "eth2": "10.0.2.2/30"},
    }
    for router, spec in inventory["routers"].items():
        assert spec["loopback"] == expected_loopbacks[router]
        assert spec["router_id"] == expected_loopbacks[router].split("/")[0]
        assert {name: iface["address"] for name, iface in spec["interfaces"].items()} == expected_interfaces[router]


def test_parse_endpoint_accepts_only_router_interface_pairs() -> None:
    assert parse_endpoint("r1:eth1") == ("r1", "eth1")
    for bad in ("r1", "r1:eth1:extra", ":eth1", "r1:"):
        with pytest.raises(ValueError):
            parse_endpoint(bad)


def test_unknown_router_site_is_reported(editable_inventory: dict) -> None:
    editable_inventory["routers"]["r1"]["site"] = "site-z"
    assert "unknown site" in _errors_text(editable_inventory)


def test_link_subnet_mismatch_is_reported(editable_inventory: dict) -> None:
    editable_inventory["links"]["wan-primary"]["subnet"] = "192.0.2.4/30"
    errors = _errors_text(editable_inventory)
    assert "wan-primary" in errors
    assert "is not in link" in errors


def test_ebgp_link_requires_primary_or_backup_role(editable_inventory: dict) -> None:
    del editable_inventory["links"]["wan-primary"]["role"]
    assert "needs role 'primary' or 'backup'" in _errors_text(editable_inventory)


def test_ospf_link_cannot_cross_sites(editable_inventory: dict) -> None:
    editable_inventory["links"]["wan-primary"]["kind"] = "ospf"
    assert "OSPF link 'wan-primary' must stay inside one site" in _errors_text(editable_inventory)


def test_reused_ip_address_is_reported(editable_inventory: dict) -> None:
    editable_inventory["routers"]["r3"]["interfaces"]["eth1"]["address"] = "10.0.1.1/30"
    errors = _errors_text(editable_inventory)
    assert "is reused" in errors
    assert "r3:eth1" in errors


def test_disconnected_interface_is_reported(editable_inventory: dict) -> None:
    editable_inventory["routers"]["r4"]["interfaces"]["eth3"] = {"address": "10.99.0.1/30"}
    errors = _errors_text(editable_inventory)
    assert "r4:eth3" in errors
    assert "is not connected" in errors


def test_load_inventory_raises_for_invalid_file(scratch_dir: Path, editable_inventory: dict) -> None:
    editable_inventory["routers"]["r1"]["loopback"] = "10.255.0.1/24"
    bad_file = scratch_dir / "bad.yml"
    bad_file.write_text(yaml.safe_dump(editable_inventory, sort_keys=False), encoding="utf-8")

    with pytest.raises(InventoryError, match="loopback must be an IPv4 /32"):
        load_inventory(bad_file)


def test_load_inventory_raises_for_missing_file(scratch_dir: Path) -> None:
    with pytest.raises(InventoryError, match="Inventory file not found"):
        load_inventory(scratch_dir / "missing.yml")
