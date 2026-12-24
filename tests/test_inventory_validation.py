from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from netops.inventory import InventoryError, load_inventory, parse_endpoint, validate_inventory


def _set(data: dict, path: str, value: Any) -> None:
    *parents, leaf = path.split(".")
    target: Any = data
    for key in parents:
        target = target[key]
    target[leaf] = value


def _delete(data: dict, path: str) -> None:
    *parents, leaf = path.split(".")
    target: Any = data
    for key in parents:
        target = target[key]
    del target[leaf]


def _errors_text(data: Any) -> str:
    return "\n".join(validate_inventory(data))


@pytest.mark.parametrize("root", [None, [], "lab", 42], ids=["none", "list", "string", "int"])
def test_inventory_root_must_be_a_mapping(root: Any) -> None:
    assert validate_inventory(root) == ["inventory root must be a mapping"]


def test_empty_inventory_reports_every_missing_section() -> None:
    errors = _errors_text({})
    for section in ("lab", "sites", "routers", "links"):
        assert f"'{section}' must be a non-empty mapping" in errors


@pytest.mark.parametrize("section", ["lab", "sites", "routers", "links"])
@pytest.mark.parametrize("bad_value", [{}, None], ids=["empty", "none"])
def test_missing_or_empty_section_is_reported(editable_inventory: dict, section: str, bad_value: Any) -> None:
    _set(editable_inventory, section, bad_value)
    assert f"'{section}' must be a non-empty mapping" in _errors_text(editable_inventory)


@pytest.mark.parametrize("asn", [0, 4_294_967_296, True, "65001"], ids=["zero", "too-large", "bool", "string"])
def test_invalid_site_asn_is_reported(editable_inventory: dict, asn: Any) -> None:
    _set(editable_inventory, "sites.site-a.asn", asn)
    assert "site 'site-a' needs a valid ASN" in _errors_text(editable_inventory)


def test_duplicate_asn_across_sites_is_reported(editable_inventory: dict) -> None:
    _set(editable_inventory, "sites.site-b.asn", 65001)
    assert "sites 'site-a' and 'site-b' share ASN 65001" in _errors_text(editable_inventory)


def _ebgp_link_inside_one_site(editable_inventory: dict) -> None:
    # Move r2:eth2 into the primary WAN subnet and attach it to r1:eth2.
    _set(editable_inventory, "routers.r2.interfaces.eth2.address", "192.0.2.2/30")
    _set(editable_inventory, "links.wan-primary.endpoints", ["r1:eth2", "r2:eth2"])


def _dup_loopback(editable_inventory: dict) -> None:
    _set(editable_inventory, "routers.r2.router_id", "10.255.0.1")
    _set(editable_inventory, "routers.r2.loopback", "10.255.0.1/32")


INVALID_CASES: list[tuple[str, Any, str]] = [
    ("lab-name-uppercase", lambda inv: _set(inv, "lab.name", "NetOps-Lab"), "lab.name must contain only lowercase letters, digits, and hyphens"),
    ("lab-name-missing", lambda inv: _delete(inv, "lab.name"), "lab.name must contain only lowercase letters, digits, and hyphens"),
    ("lab-image-missing", lambda inv: _delete(inv, "lab.image"), "lab.image is required"),
    ("lab-image-empty", lambda inv: _set(inv, "lab.image", ""), "lab.image is required"),
    ("daemons-missing-ospfd", lambda inv: _set(inv, "lab.daemons", ["bgpd"]), "lab.daemons must include both 'bgpd' and 'ospfd'"),
    ("daemons-not-list", lambda inv: _set(inv, "lab.daemons", "bgpd,ospfd"), "lab.daemons must include both 'bgpd' and 'ospfd'"),
    ("mgmt-not-mapping", lambda inv: _set(inv, "lab.mgmt", []), "lab.mgmt must be a mapping"),
    ("mgmt-network-missing", lambda inv: _delete(inv, "lab.mgmt.network"), "lab.mgmt.network is required"),
    ("mgmt-subnet-invalid", lambda inv: _set(inv, "lab.mgmt.ipv4_subnet", "not-a-network"), "lab.mgmt.ipv4_subnet must be a valid IPv4 network"),
    ("mgmt-subnet-ipv6", lambda inv: _set(inv, "lab.mgmt.ipv4_subnet", "2001:db8::/64"), "lab.mgmt.ipv4_subnet must be IPv4"),
    ("site-not-mapping", lambda inv: _set(inv, "sites.site-c", "oops"), "site 'site-c' must be a mapping"),
    ("router-not-mapping", lambda inv: _set(inv, "routers.r5", "oops"), "router 'r5' must be a mapping"),
    ("router-id-invalid", lambda inv: _set(inv, "routers.r1.router_id", "not-an-ip"), "router 'r1' needs a valid IPv4 router_id"),
    ("router-id-ipv6", lambda inv: _set(inv, "routers.r1.router_id", "2001:db8::1"), "router 'r1' needs a valid IPv4 router_id"),
    ("router-id-not-loopback", lambda inv: _set(inv, "routers.r1.router_id", "10.255.0.9"), "router 'r1' router_id must equal its loopback address"),
    ("loopback-ipv6", lambda inv: _set(inv, "routers.r1.loopback", "2001:db8::1/128"), "loopback must be an IPv4 /32 address"),
    ("loopback-duplicated", _dup_loopback, "IP address 10.255.0.1 is reused by router 'r1' loopback and router 'r2'"),
    ("interfaces-missing", lambda inv: _delete(inv, "routers.r1.interfaces"), "router 'r1' needs at least one interface"),
    ("interfaces-empty", lambda inv: _set(inv, "routers.r1.interfaces", {}), "router 'r1' needs at least one interface"),
    ("interface-not-mapping", lambda inv: _set(inv, "routers.r4.interfaces.eth1", "oops"), "r4:eth1 must be a mapping"),
    ("interface-address-invalid", lambda inv: _set(inv, "routers.r1.interfaces.eth1.address", "300.1.1.1/30"), "r1:eth1 needs a valid IPv4 address"),
    ("interface-address-ipv6", lambda inv: _set(inv, "routers.r1.interfaces.eth1.address", "2001:db8::1/126"), "r1:eth1 needs a valid IPv4 address"),
    ("link-not-mapping", lambda inv: _set(inv, "links.extra-link", "oops"), "link 'extra-link' must be a mapping"),
    ("link-kind-invalid", lambda inv: _set(inv, "links.site-a-core.kind", "static"), "link 'site-a-core' kind must be 'ospf' or 'ebgp'"),
    ("ebgp-role-invalid", lambda inv: _set(inv, "links.wan-primary.role", "standby"), "eBGP link 'wan-primary' needs role 'primary' or 'backup'"),
    ("link-endpoints-too-few", lambda inv: _set(inv, "links.wan-primary.endpoints", ["r1:eth2"]), "link 'wan-primary' needs exactly two endpoints"),
    ("link-endpoint-malformed", lambda inv: _set(inv, "links.wan-primary.endpoints", ["r1", "r3:eth1"]), "endpoint must look like router:interface"),
    ("link-endpoint-unknown-router", lambda inv: _set(inv, "links.wan-primary.endpoints", ["r9:eth2", "r3:eth1"]), "references unknown endpoint r9:eth2"),
    ("link-endpoint-unknown-interface", lambda inv: _set(inv, "links.wan-primary.endpoints", ["r1:eth9", "r3:eth1"]), "references unknown endpoint r1:eth9"),
    ("link-endpoint-reused", lambda inv: _set(inv, "links.wan-backup.endpoints", ["r1:eth2", "r4:eth1"]), "endpoint r1:eth2 is used by both 'wan-primary' and 'wan-backup'"),
    ("link-subnet-invalid", lambda inv: _set(inv, "links.wan-primary.subnet", "192.0.2.0/33"), "link 'wan-primary' needs a valid IPv4 subnet (/30 or larger)"),
    ("link-subnet-too-small", lambda inv: _set(inv, "links.wan-primary.subnet", "192.0.2.0/31"), "link 'wan-primary' needs a valid IPv4 subnet (/30 or larger)"),
    ("link-subnet-host-bits", lambda inv: _set(inv, "links.wan-primary.subnet", "192.0.2.1/30"), "link 'wan-primary' needs a valid IPv4 subnet (/30 or larger)"),
    ("link-subnet-ipv6", lambda inv: _set(inv, "links.wan-primary.subnet", "2001:db8::/126"), "link 'wan-primary' needs a valid IPv4 subnet (/30 or larger)"),
    ("interface-network-address", lambda inv: _set(inv, "routers.r2.interfaces.eth2.address", "192.0.2.4/30"), "r2:eth2 uses a network or broadcast address in 'wan-backup'"),
    ("interface-broadcast-address", lambda inv: _set(inv, "routers.r4.interfaces.eth1.address", "192.0.2.7/30"), "r4:eth1 uses a network or broadcast address in 'wan-backup'"),
    ("ebgp-same-site", _ebgp_link_inside_one_site, "eBGP link 'wan-primary' must connect different sites"),
]
@pytest.mark.parametrize(("case_id", "mutate", "expected"), INVALID_CASES, ids=[case[0] for case in INVALID_CASES])
def test_invalid_inventory_mutation_is_rejected(
    editable_inventory: dict, case_id: str, mutate: Any, expected: str
) -> None:
    mutate(editable_inventory)
    errors = _errors_text(editable_inventory)
    assert errors, f"Mutation {case_id!r} should make the inventory invalid"
    assert expected in errors, f"Mutation {case_id!r} errors did not contain {expected!r}: {errors}"


def test_valid_inventory_edits_are_accepted(editable_inventory: dict) -> None:
    _set(editable_inventory, "sites.site-b.asn", 65012)
    _set(editable_inventory, "routers.r1.loopback", "10.255.1.1/32")
    _set(editable_inventory, "routers.r1.router_id", "10.255.1.1")
    assert validate_inventory(editable_inventory) == []


@pytest.mark.parametrize("raw", [None, 42, ["r1:eth1"]], ids=["none", "int", "list"])
def test_parse_endpoint_rejects_non_strings(raw: Any) -> None:
    with pytest.raises(ValueError, match="endpoint must look like router:interface"):
        parse_endpoint(raw)


def test_load_inventory_wraps_malformed_yaml(scratch_dir: Path) -> None:
    malformed = scratch_dir / "malformed.yml"
    malformed.write_text("lab: [unterminated\n", encoding="utf-8")
    with pytest.raises(InventoryError, match="Could not parse YAML"):
        load_inventory(malformed)


def test_load_inventory_rejects_yaml_list_root(scratch_dir: Path) -> None:
    root_list = scratch_dir / "root-list.yml"
    root_list.write_text("- just\n- a list\n", encoding="utf-8")
    with pytest.raises(InventoryError, match="inventory root must be a mapping"):
        load_inventory(root_list)
