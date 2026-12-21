"""Load and validate the lab intent (inventory/netops.yml)."""

from __future__ import annotations

import re
from ipaddress import IPv4Interface, IPv4Network, ip_address, ip_interface, ip_network
from pathlib import Path
from typing import Any

import yaml

LAB_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")


class InventoryError(ValueError):
    """The inventory file cannot be loaded or fails validation."""


def parse_endpoint(raw: Any) -> tuple[str, str]:
    """Parse an endpoint such as 'r1:eth1' into (router, interface)."""

    if not isinstance(raw, str) or raw.count(":") != 1:
        raise ValueError(f"endpoint must look like router:interface, got {raw!r}")
    router, interface = raw.split(":", 1)
    if not router or not interface:
        raise ValueError(f"endpoint must look like router:interface, got {raw!r}")
    return router, interface


def load_inventory(path: str | Path) -> dict[str, Any]:
    """Read YAML and raise InventoryError with every validation problem."""

    path = Path(path)
    if not path.is_file():
        raise InventoryError(f"Inventory file not found: {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise InventoryError(f"Could not parse YAML in {path}: {exc}") from exc

    errors = validate_inventory(data)
    if errors:
        lines = "\n".join(f"  - {error}" for error in errors)
        raise InventoryError(f"Invalid inventory {path}:\n{lines}")
    return data


def validate_inventory(data: Any) -> list[str]:
    """Return a list of human-readable problems; an empty list means valid."""

    errors: list[str] = []
    if not isinstance(data, dict):
        return ["inventory root must be a mapping"]

    lab = data.get("lab")
    sites = data.get("sites")
    routers = data.get("routers")
    links = data.get("links")

    for key, value in (("lab", lab), ("sites", sites), ("routers", routers), ("links", links)):
        if not isinstance(value, dict) or not value:
            errors.append(f"'{key}' must be a non-empty mapping")

    # ---- lab -------------------------------------------------------------
    if isinstance(lab, dict):
        name = lab.get("name")
        if not isinstance(name, str) or not LAB_NAME_RE.match(name):
            errors.append("lab.name must contain only lowercase letters, digits, and hyphens")
        if not isinstance(lab.get("image"), str) or not lab.get("image"):
            errors.append("lab.image is required")
        daemons = lab.get("daemons")
        if not isinstance(daemons, list) or not {"bgpd", "ospfd"}.issubset(set(daemons)):
            errors.append("lab.daemons must include both 'bgpd' and 'ospfd'")
        mgmt = lab.get("mgmt")
        if not isinstance(mgmt, dict):
            errors.append("lab.mgmt must be a mapping")
        else:
            if not isinstance(mgmt.get("network"), str) or not mgmt.get("network"):
                errors.append("lab.mgmt.network is required")
            try:
                mgmt_net = ip_network(str(mgmt.get("ipv4_subnet")), strict=True)
                if mgmt_net.version != 4:
                    errors.append("lab.mgmt.ipv4_subnet must be IPv4")
            except ValueError:
                errors.append("lab.mgmt.ipv4_subnet must be a valid IPv4 network")

    # ---- sites -----------------------------------------------------------
    site_asn: dict[str, int] = {}
    if isinstance(sites, dict):
        seen_asn: dict[int, str] = {}
        for site_name, site_spec in sites.items():
            if not isinstance(site_spec, dict):
                errors.append(f"site '{site_name}' must be a mapping")
                continue
            asn = site_spec.get("asn")
            if not isinstance(asn, int) or isinstance(asn, bool) or not 1 <= asn <= 4_294_967_295:
                errors.append(f"site '{site_name}' needs a valid ASN")
                continue
            if asn in seen_asn:
                errors.append(f"sites '{seen_asn[asn]}' and '{site_name}' share ASN {asn}")
                continue
            seen_asn[asn] = site_name
            site_asn[site_name] = asn

    # ---- routers ---------------------------------------------------------
    router_interfaces: dict[str, dict[str, IPv4Interface]] = {}
    router_site: dict[str, str] = {}
    seen_ips: dict[str, str] = {}

    if isinstance(routers, dict):
        for router_name, router_spec in routers.items():
            if not isinstance(router_spec, dict):
                errors.append(f"router '{router_name}' must be a mapping")
                continue

            site_name = router_spec.get("site")
            if site_name not in site_asn:
                errors.append(f"router '{router_name}' refers to unknown site '{site_name}'")
            else:
                router_site[router_name] = site_name

            router_id = None
            try:
                router_id = ip_address(str(router_spec.get("router_id")))
                if router_id.version != 4:
                    raise ValueError
            except ValueError:
                errors.append(f"router '{router_name}' needs a valid IPv4 router_id")
                router_id = None

            loopback = None
            try:
                loopback = ip_interface(str(router_spec.get("loopback")))
                if loopback.version != 4 or loopback.network.prefixlen != 32:
                    raise ValueError
            except ValueError:
                errors.append(f"router '{router_name}' loopback must be an IPv4 /32 address")
                loopback = None

            if loopback is not None:
                key = str(loopback.ip)
                if key in seen_ips:
                    errors.append(f"IP address {key} is reused by {seen_ips[key]} and router '{router_name}'")
                else:
                    seen_ips[key] = f"router '{router_name}' loopback"
                if router_id is not None and loopback.ip != router_id:
                    errors.append(f"router '{router_name}' router_id must equal its loopback address")

            interfaces = router_spec.get("interfaces")
            if not isinstance(interfaces, dict) or not interfaces:
                errors.append(f"router '{router_name}' needs at least one interface")
                continue

            parsed_interfaces: dict[str, IPv4Interface] = {}
            for interface_name, interface_spec in interfaces.items():
                if not isinstance(interface_spec, dict):
                    errors.append(f"{router_name}:{interface_name} must be a mapping")
                    continue
                try:
                    iface = ip_interface(str(interface_spec.get("address")))
                    if iface.version != 4:
                        raise ValueError
                except ValueError:
                    errors.append(f"{router_name}:{interface_name} needs a valid IPv4 address")
                    continue
                parsed_interfaces[interface_name] = iface
                key = str(iface.ip)
                if key in seen_ips:
                    errors.append(f"IP address {key} is reused by {seen_ips[key]} and {router_name}:{interface_name}")
                else:
                    seen_ips[key] = f"{router_name}:{interface_name}"
            router_interfaces[router_name] = parsed_interfaces

    # ---- links -----------------------------------------------------------
    used_endpoints: dict[tuple[str, str], str] = {}
    valid_links: dict[str, tuple[dict[str, Any], tuple[str, str], tuple[str, str], IPv4Network]] = {}

    if isinstance(links, dict):
        for link_name, link_spec in links.items():
            if not isinstance(link_spec, dict):
                errors.append(f"link '{link_name}' must be a mapping")
                continue

            kind = link_spec.get("kind")
            if kind not in {"ospf", "ebgp"}:
                errors.append(f"link '{link_name}' kind must be 'ospf' or 'ebgp'")
                continue
            if kind == "ebgp" and link_spec.get("role") not in {"primary", "backup"}:
                errors.append(f"eBGP link '{link_name}' needs role 'primary' or 'backup'")

            raw_endpoints = link_spec.get("endpoints")
            if not isinstance(raw_endpoints, list) or len(raw_endpoints) != 2:
                errors.append(f"link '{link_name}' needs exactly two endpoints")
                continue

            endpoints: list[tuple[str, str]] = []
            for raw_endpoint in raw_endpoints:
                try:
                    endpoint = parse_endpoint(raw_endpoint)
                except ValueError as exc:
                    errors.append(f"link '{link_name}': {exc}")
                    continue
                router_name, interface_name = endpoint
                if router_name not in router_interfaces or interface_name not in router_interfaces.get(router_name, {}):
                    errors.append(f"link '{link_name}' references unknown endpoint {raw_endpoint}")
                    continue
                if endpoint in used_endpoints:
                    errors.append(
                        f"endpoint {raw_endpoint} is used by both '{used_endpoints[endpoint]}' and '{link_name}'"
                    )
                else:
                    used_endpoints[endpoint] = link_name
                endpoints.append(endpoint)

            if len(endpoints) != 2:
                continue

            try:
                subnet = ip_network(str(link_spec.get("subnet")), strict=True)
                if subnet.version != 4 or subnet.prefixlen > 30:
                    raise ValueError
            except ValueError:
                errors.append(f"link '{link_name}' needs a valid IPv4 subnet (/30 or larger)")
                continue

            both_in_subnet = True
            for router_name, interface_name in endpoints:
                addr = router_interfaces[router_name][interface_name]
                if addr.network != subnet:
                    errors.append(
                        f"{router_name}:{interface_name} address {addr.with_prefixlen} is not in link '{link_name}' subnet {subnet}"
                    )
                    both_in_subnet = False
                elif addr.ip in (subnet.network_address, subnet.broadcast_address):
                    errors.append(f"{router_name}:{interface_name} uses a network or broadcast address in '{link_name}'")
                    both_in_subnet = False
            if not both_in_subnet:
                continue

            a, b = endpoints
            site_a = router_site.get(a[0])
            site_b = router_site.get(b[0])
            if kind == "ospf" and site_a != site_b:
                errors.append(f"OSPF link '{link_name}' must stay inside one site")
            if kind == "ebgp" and site_a == site_b:
                errors.append(f"eBGP link '{link_name}' must connect different sites")
            if site_a in site_asn and site_b in site_asn and site_a != site_b and site_asn[site_a] == site_asn[site_b]:
                errors.append(f"eBGP link '{link_name}' connects sites with the same ASN")

            valid_links[link_name] = (link_spec, a, b, subnet)

    # Every physical interface must be attached to exactly one link.
    for router_name, interfaces in router_interfaces.items():
        for interface_name in interfaces:
            if (router_name, interface_name) not in used_endpoints:
                errors.append(f"interface {router_name}:{interface_name} is not connected by any link")

    return errors
