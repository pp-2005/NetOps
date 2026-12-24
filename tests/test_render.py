from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from netops.inventory import validate_inventory
from netops.render import render_inventory, render_text

EXPECTED_PEERS: dict[str, dict[str, tuple[int, str]]] = {
    "r1": {"10.255.0.2": (65001, "ibgp"), "192.0.2.2": (65002, "ebgp")},
    "r2": {"10.255.0.1": (65001, "ibgp"), "192.0.2.6": (65002, "ebgp")},
    "r3": {"10.255.0.4": (65002, "ibgp"), "192.0.2.1": (65001, "ebgp")},
    "r4": {"10.255.0.3": (65002, "ibgp"), "192.0.2.5": (65001, "ebgp")},
}

OSPF_NETWORKS = {
    "r1": {"10.255.0.1/32", "10.0.1.0/30"},
    "r2": {"10.255.0.2/32", "10.0.1.0/30"},
    "r3": {"10.255.0.3/32", "10.0.2.0/30"},
    "r4": {"10.255.0.4/32", "10.0.2.0/30"},
}

LOOPBACKS = {"r1": "10.255.0.1", "r2": "10.255.0.2", "r3": "10.255.0.3", "r4": "10.255.0.4"}


def _neighbors(config: str) -> list[tuple[str, int]]:
    return [
        (match.group(1), int(match.group(2)))
        for match in re.finditer(r"^\s*neighbor (\S+) remote-as (\d+)\s*$", config, re.MULTILINE)
    ]


def _ospf_networks(config: str) -> set[str]:
    return set(re.findall(r"^\s*network (\S+) area 0\.0\.0\.0\s*$", config, re.MULTILINE))


@pytest.fixture(scope="module")
def rendered(inventory: dict, scratch_root: Path) -> tuple[object, dict[str, str]]:
    output = scratch_root / "rendered"
    result = render_inventory(inventory, output_dir=output)
    return result, {name: path.read_text(encoding="utf-8") for name, path in zip(inventory["routers"], result.config_files)}


def test_render_creates_all_files(rendered) -> None:
    result, _ = rendered
    assert result.topology_file.is_file()
    assert len(result.config_files) == 4
    assert {path.parent.name for path in result.config_files} == {"r1", "r2", "r3", "r4"}


def test_generated_topology_matches_inventory(rendered, inventory: dict) -> None:
    result, configs = rendered
    topology = yaml.safe_load(result.topology_file.read_text(encoding="utf-8"))
    assert topology["name"] == "netops-lab"
    assert topology["mgmt"] == {"network": "netops-lab-mgmt", "ipv4-subnet": "172.20.20.0/24"}
    group = topology["topology"]["groups"]["frr"]
    assert group["kind"] == "frr"
    assert group["image"] == "quay.io/frrouting/frr:containerlab-10.7.1"
    assert group["daemons"] == ["bgpd", "ospfd"]

    nodes = topology["topology"]["nodes"]
    assert set(nodes) == {"r1", "r2", "r3", "r4"}
    assert {node["group"] for node in nodes.values()} == {"frr"}
    for name, node in nodes.items():
        assert (result.output_dir / node["startup-config"]).is_file()
        assert node["startup-config"] == f"configs/{name}/frr.conf"

    generated_links = [tuple(link["endpoints"]) for link in topology["topology"]["links"]]
    expected_links = [tuple(link["endpoints"]) for link in inventory["links"].values()]
    assert generated_links == expected_links


def test_interfaces_and_loopbacks_are_rendered(rendered, inventory: dict) -> None:
    _, configs = rendered
    for router, spec in inventory["routers"].items():
        text = configs[router]
        assert f"hostname {router}" in text
        assert "ip address " + spec["loopback"] in text
        for interface, iface_spec in spec["interfaces"].items():
            assert f"interface {interface}" in text
            assert "ip address " + iface_spec["address"] in text
        for other, loopback in LOOPBACKS.items():
            if other == router:
                assert f"interface lo" in text
            else:
                assert "ip address " + loopback not in text


def test_ospf_only_advertises_loopback_and_site_link(rendered) -> None:
    _, configs = rendered
    for router, config in configs.items():
        assert _ospf_networks(config) == OSPF_NETWORKS[router]
        # The stock FRR image runs ospfd in single-instance mode: no instance number.
        assert len(re.findall(r"^router ospf$", config, re.MULTILINE)) == 1
        assert "router ospf 1" not in config
        assert f"ospf router-id {LOOPBACKS[router]}" in config
        # WAN subnets must not be pulled into the IGP.
        for wan in ("192.0.2.0/30", "192.0.2.4/30"):
            assert f"network {wan} area" not in config


def test_bgp_neighbors_are_exactly_the_expected_ibgp_and_ebgp_peers(rendered) -> None:
    _, configs = rendered
    for router, expected in EXPECTED_PEERS.items():
        found = _neighbors(configs[router])
        assert len(found) == len(expected), f"{router}: duplicated or unexpected neighbor lines: {found}"
        assert dict(found) == {address: asn for address, (asn, _) in expected.items()}


def test_ibgp_peers_use_loopback_source_and_next_hop_self(rendered) -> None:
    _, configs = rendered
    for router, expected in EXPECTED_PEERS.items():
        text = configs[router]
        for address, (_, kind) in expected.items():
            if kind == "ibgp":
                assert f"neighbor {address} update-source {LOOPBACKS[router]}" in text
                assert f"neighbor {address} activate" in text
                assert f"neighbor {address} next-hop-self" in text
            else:
                assert f"neighbor {address} update-source" not in text
                assert f"neighbor {address} activate" in text
                assert f"neighbor {address} next-hop-self" in text


def test_all_bgp_neighbors_have_explicit_policy_in_both_directions(rendered) -> None:
    _, configs = rendered
    for router, expected in EXPECTED_PEERS.items():
        text = configs[router]
        assert text.count("route-map ALLOW-ALL permit 10") == 1
        # FRR reads the file top-to-bottom: the definition must precede BGP refs.
        definition_index = text.index("route-map ALLOW-ALL permit 10")
        first_reference = min(
            text.index(f"neighbor {address} route-map ALLOW-ALL") for address in expected
        )
        assert definition_index < first_reference
        assert "no bgp default ipv4-unicast" in text
        # FRR 10.7 otherwise rejects iBGP routes whose prefix == iBGP next hop
        # (the peer loopback), so those routes are never re-advertised to eBGP.
        assert "no bgp network import-check" in text
        for address in expected:
            assert f"neighbor {address} route-map ALLOW-ALL in" in text
            assert f"neighbor {address} route-map ALLOW-ALL out" in text


def test_each_router_only_originates_its_own_loopback(rendered) -> None:
    _, configs = rendered
    for router, text in configs.items():
        # Address-family network statements have no trailing 'area' keyword.
        bgp_networks = re.findall(r"^  network (\S+)\s*$", text, re.MULTILINE)
        assert bgp_networks == [f"{LOOPBACKS[router]}/32"]
        for other, other_loopback in LOOPBACKS.items():
            if other != router:
                assert f"network {other_loopback}/32" not in text


def test_render_is_deterministic_and_has_no_unrendered_jinja(inventory: dict) -> None:
    first_configs, first_topology = render_text(inventory)
    second_configs, second_topology = render_text(inventory)
    assert first_configs == second_configs
    assert first_topology == second_topology
    for text in [*first_configs.values(), first_topology]:
        assert "{{" not in text and "{%" not in text
        assert text.endswith("\n")


def test_rendered_files_are_byte_identical_across_runs(inventory: dict, scratch_dir: Path) -> None:
    first = render_inventory(inventory, output_dir=scratch_dir / "first")
    second = render_inventory(inventory, output_dir=scratch_dir / "second")

    def snapshot(result) -> dict[str, bytes]:
        files = {"netops.clab.yml": result.topology_file.read_bytes()}
        for path in result.config_files:
            files[f"{path.parent.name}/{path.name}"] = path.read_bytes()
        return files

    first_files = snapshot(first)
    assert first_files == snapshot(second)
    assert len(first_files) == 5
    for payload in first_files.values():
        assert payload.endswith(b"\n")
        assert b"\r\n" not in payload


def test_renderer_follows_changed_site_asn(editable_inventory: dict) -> None:
    editable_inventory["sites"]["site-b"]["asn"] = 65012
    assert validate_inventory(editable_inventory) == []

    configs, _ = render_text(editable_inventory)
    assert "router bgp 65001" in configs["r1"]
    assert "router bgp 65001" in configs["r2"]
    assert "router bgp 65012" in configs["r3"]
    assert "router bgp 65012" in configs["r4"]

    assert "neighbor 192.0.2.2 remote-as 65012" in configs["r1"]
    assert "neighbor 10.255.0.2 remote-as 65001" in configs["r1"]
    assert "neighbor 192.0.2.6 remote-as 65012" in configs["r2"]
    assert "neighbor 192.0.2.1 remote-as 65001" in configs["r3"]
    assert "neighbor 10.255.0.4 remote-as 65012" in configs["r3"]
    assert "neighbor 192.0.2.5 remote-as 65001" in configs["r4"]


def test_renderer_follows_changed_loopback_and_router_id(editable_inventory: dict) -> None:
    editable_inventory["routers"]["r1"]["loopback"] = "10.255.1.1/32"
    editable_inventory["routers"]["r1"]["router_id"] = "10.255.1.1"
    assert validate_inventory(editable_inventory) == []

    configs, _ = render_text(editable_inventory)
    r1_config = configs["r1"]
    r2_config = configs["r2"]

    assert "ip address 10.255.1.1/32" in r1_config
    assert "ospf router-id 10.255.1.1" in r1_config
    assert "network 10.255.1.1/32 area 0.0.0.0" in r1_config
    assert "  network 10.255.1.1/32\n" in r1_config
    assert "neighbor 10.255.0.2 update-source 10.255.1.1" in r1_config
    assert "10.255.0.1" not in r1_config

    assert "neighbor 10.255.1.1 remote-as 65001" in r2_config
    assert "neighbor 10.255.1.1 update-source 10.255.0.2" in r2_config
    assert "10.255.0.1" not in r2_config
