"""Render FRR configurations and the Containerlab topology from the inventory."""

from __future__ import annotations

from dataclasses import dataclass
from ipaddress import ip_address, ip_interface
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from .inventory import load_inventory, parse_endpoint

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TEMPLATES = REPO_ROOT / "templates"
DEFAULT_OUTPUT = REPO_ROOT / "build"


@dataclass(frozen=True)
class RenderResult:
    output_dir: Path
    topology_file: Path
    config_files: tuple[Path, ...]


def _environment(templates_dir: Path) -> Environment:
    return Environment(
        loader=FileSystemLoader(str(templates_dir)),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
        autoescape=False,
    )


def _links_by_endpoint(data: dict[str, Any]) -> dict[tuple[str, str], tuple[str, dict[str, Any], tuple[str, str]]]:
    lookup: dict[tuple[str, str], tuple[str, dict[str, Any], tuple[str, str]]] = {}
    for link_name, link in data["links"].items():
        endpoints = [parse_endpoint(raw) for raw in link["endpoints"]]
        lookup[endpoints[0]] = (link_name, link, endpoints[1])
        lookup[endpoints[1]] = (link_name, link, endpoints[0])
    return lookup


def topology_context(data: dict[str, Any]) -> dict[str, Any]:
    """Context for templates/netops.clab.yml.j2."""

    links = []
    for link_name, link in data["links"].items():
        a, b = (parse_endpoint(raw) for raw in link["endpoints"])
        links.append(
            {
                "name": link_name,
                "kind": link["kind"],
                "role": link.get("role", ""),
                "a": {"router": a[0], "interface": a[1]},
                "b": {"router": b[0], "interface": b[1]},
            }
        )
    return {"lab": data["lab"], "routers": list(data["routers"]), "links": links}


def router_context(data: dict[str, Any], router_name: str) -> dict[str, Any]:
    """Build the per-router view consumed by templates/frr.conf.j2."""

    spec = data["routers"][router_name]
    site = data["sites"][spec["site"]]
    local_asn = int(site["asn"])
    loopback = ip_interface(spec["loopback"])
    loopback_ip = str(loopback.ip)
    lookup = _links_by_endpoint(data)

    interfaces: list[dict[str, str]] = []
    ospf_networks: list[str] = [str(loopback.network)]
    neighbors: list[dict[str, Any]] = []

    for interface_name, interface_spec in spec["interfaces"].items():
        link_name, link, peer_endpoint = lookup[(router_name, interface_name)]
        peer_router, peer_interface = peer_endpoint
        iface = ip_interface(interface_spec["address"])
        interfaces.append(
            {
                "name": interface_name,
                "address": iface.with_prefixlen,
                "description": f"to {peer_router}:{peer_interface} via {link_name} {link['kind']}",
                "link_name": link_name,
                "link_kind": link["kind"],
            }
        )
        if link["kind"] == "ospf":
            ospf_networks.append(str(iface.network))

        peer_spec = data["routers"][peer_router]
        peer_site = data["sites"][peer_spec["site"]]
        peer_asn = int(peer_site["asn"])
        if peer_asn == local_asn:
            neighbor_address = str(ip_interface(peer_spec["loopback"]).ip)
            neighbor_kind = "ibgp"
        else:
            neighbor_address = str(ip_interface(peer_spec["interfaces"][peer_interface]["address"]).ip)
            neighbor_kind = "ebgp"
        neighbors.append(
            {
                "address": neighbor_address,
                "remote_as": peer_asn,
                "kind": neighbor_kind,
                "description": f"to {peer_router} {neighbor_kind} via {link_name}",
                "update_source": loopback_ip if neighbor_kind == "ibgp" else None,
            }
        )

    # Stable output: neighbor order follows the numeric IP address.
    neighbors.sort(key=lambda item: (ip_address(item["address"]).version, ip_address(item["address"])))
    # OSPF statements: loopback first, then internal link networks in a stable order.
    ospf_networks = [ospf_networks[0]] + sorted(ospf_networks[1:])

    return {
        "lab": data["lab"],
        "sites": data["sites"],
        "router": {"name": router_name, **spec},
        "interfaces": interfaces,
        "ospf_networks": ospf_networks,
        "neighbors": neighbors,
        "bgp": {
            "asn": local_asn,
            "router_id": spec["router_id"],
            "loopback_ip": loopback_ip,
            "loopback_network": str(loopback.network),
        },
    }


def render_text(data: dict[str, Any], templates_dir: Path = DEFAULT_TEMPLATES) -> tuple[dict[str, str], str]:
    """Return ({router_name: frr.conf}, topology_yaml). Pure render; writes nothing."""

    env = _environment(templates_dir)
    config_template = env.get_template("frr.conf.j2")
    topology_template = env.get_template("netops.clab.yml.j2")

    configs = {
        router_name: config_template.render(**router_context(data, router_name))
        for router_name in data["routers"]
    }
    topology = topology_template.render(**topology_context(data))
    return configs, topology


def render_inventory(
    data: dict[str, Any],
    output_dir: str | Path = DEFAULT_OUTPUT,
    templates_dir: Path = DEFAULT_TEMPLATES,
) -> RenderResult:
    """Render all configs and topology into output_dir."""

    output_dir = Path(output_dir)
    configs, topology = render_text(data, templates_dir=templates_dir)

    config_dir = output_dir / "configs"
    config_files: list[Path] = []
    for router_name, config in configs.items():
        router_dir = config_dir / router_name
        router_dir.mkdir(parents=True, exist_ok=True)
        path = router_dir / "frr.conf"
        path.write_text(config, encoding="utf-8", newline="\n")
        config_files.append(path)

    topo_path = output_dir / "netops.clab.yml"
    topo_path.write_text(topology, encoding="utf-8", newline="\n")
    return RenderResult(output_dir=output_dir, topology_file=topo_path, config_files=tuple(config_files))


def render_all(
    inventory_path: str | Path,
    output_dir: str | Path = DEFAULT_OUTPUT,
    templates_dir: Path = DEFAULT_TEMPLATES,
) -> RenderResult:
    """Load and validate the inventory, then render everything."""

    return render_inventory(load_inventory(inventory_path), output_dir=output_dir, templates_dir=templates_dir)
