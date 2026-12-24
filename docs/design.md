# Design notes

## Objectives

1. Build a small network that is simple enough to explain end to end.
2. Make every configuration value come from a validated inventory.
3. Prove reachability and failover with executable checks, not just screenshots.
4. Leave a clean path for later work (Ansible, monitoring, VLANs, cloud) without making the MVP heavy.

## Topology

![NetOps Lab topology](topology.png)

## Sites and loopbacks

| Site | ASN | Routers | Loopbacks |
|---|---|---|---|
| Site A — Headquarters | 65001 | `r1` (primary-edge), `r2` (backup-edge) | `10.255.0.1/32`, `10.255.0.2/32` |
| Site B — Branch | 65002 | `r3` (primary-edge), `r4` (backup-edge) | `10.255.0.3/32`, `10.255.0.4/32` |

Router IDs equal the loopback IPv4 addresses.

## Link and address plan

| Link | Type | Endpoints | Subnet | Purpose |
|---|---|---|---|---|
| `site-a-core` | OSPF | `r1:eth1` ↔ `r2:eth1` | `10.0.1.0/30` | Site A internal underlay |
| `wan-primary` | eBGP | `r1:eth2` ↔ `r3:eth1` | `192.0.2.0/30` | Preferred inter-site path |
| `site-b-core` | OSPF | `r3:eth2` ↔ `r4:eth2` | `10.0.2.0/30` | Site B internal underlay |
| `wan-backup` | eBGP | `r2:eth2` ↔ `r4:eth1` | `192.0.2.4/30` | Backup inter-site path |

Management addresses are assigned by Containerlab from `172.20.20.0/24` and are not advertised into OSPF or BGP.

## Protocol design

### OSPF

- One OSPF process per router, area `0.0.0.0`, using the default single-instance mode. The stock FRR image does not enable multi-instance OSPF, so the template uses `router ospf` without an instance number.
- Enabled only on the loopback and the intra-site link of each site.
- WAN interfaces are not in OSPF. No mutual redistribution exists between OSPF and BGP.
- OSPF's job is to provide loopback reachability for iBGP (which uses `update-source lo`). It is not the inter-site transport.

### BGP

- `r1` and `r2` are in AS 65001; `r3` and `r4` are in AS 65002.
- **iBGP:** `r1↔r2` and `r3↔r4`, using loopback addresses, `update-source`, and `next-hop-self`.
- **eBGP:** `r1↔r3` over `wan-primary` and `r2↔r4` over `wan-backup`.
- Each router originates its own loopback with `network <loopback>/32`. No default route or summary is advertised.
- `next-hop-self` is applied to all BGP neighbors. For iBGP this avoids needing next-hop recursion; for eBGP it keeps the next hop on the directly connected WAN link.
- Every neighbor has `route-map ALLOW-ALL in` and `out`. This is an explicit permit-all lab policy; it also satisfies FRR 10's default requirement for eBGP policy. Real deployments should replace it with prefix filters.
- The route-map is defined before the `router bgp` stanza because FRR applies an integrated config file from top to bottom. A route-map referenced before it exists is rejected at startup.
- `no bgp network import-check` is required on FRR 10.7 for this design. Without it, an iBGP route whose prefix equals its next hop (the peer's loopback) is rejected as self-recursive, so the same-site loopback is never re-advertised to the eBGP peer. Disabling import-check keeps those iBGP routes valid; forwarding still follows OSPF inside the site.

### Why primary and backup work

- `r1` and `r3` prefer their direct eBGP session because eBGP is preferred over iBGP in the best-path selection.
- `r2` and `r4` use the backup eBGP path for the same reason.
- If `r1:eth2` fails, `r1` loses its eBGP route. Its same-site iBGP peer `r2` still has the routes learned from `r4` and advertises them with next hop `10.255.0.2`, which `r1` reaches over OSPF. The reverse applies at `r3` via `r4`.
- The test only shuts the interface; it never edits a static route to fake the result.

## Expected baseline forwarding state

| From | Destination | Next hop | Egress interface | Path |
|---|---|---|---|---|
| `r1` | Site B loopbacks | `192.0.2.2` | `eth2` | Primary WAN directly to `r3` |
| `r2` | Site B loopbacks | `192.0.2.6` | `eth2` | Backup WAN directly to `r4` |
| `r3` | Site A loopbacks | `192.0.2.1` | `eth1` | Primary WAN directly to `r1` |
| `r4` | Site A loopbacks | `192.0.2.5` | `eth1` | Backup WAN directly to `r2` |

After the primary WAN fails, the best paths are iBGP through the same-site peer. The BGP next hop is that peer's loopback (`10.255.0.2` on `r1`, `10.255.0.4` on `r3`); OSPF resolves it to a directly connected forwarding next hop. The live failure test therefore expects `r1` to use `10.0.1.2` via `eth1` and `r3` to use `10.0.2.2` via `eth2`.

### Backup-WAN failure and dual-WAN outage

- If the backup WAN (`r2:eth2`) fails, `r2` loses its eBGP routes and receives Site B loopbacks from iBGP peer `r1` with next hop `10.255.0.1`; OSPF resolves this to directly connected next hop `10.0.1.1` via `eth1`. `r4` gets Site A loopbacks from iBGP peer `r3` with next hop `10.255.0.3`, resolved by OSPF to `10.0.2.1` via `eth2`. `r1` and `r3` keep their primary eBGP routes. The backup WAN is therefore an active path for `r2`/`r4`, not an idle standby link.
- If both WAN links fail, no inter-site route remains: all 8 directed inter-site pings fail while the 4 directed intra-site pings continue to pass over the OSPF cores. This is a negative isolation test; restoring both links must return every baseline BGP session, FIB entry and ping.

## Verification layers

| Layer | Location | Requires Docker? |
|---|---|---|
| Inventory/address validation | `tests/test_inventory.py` | No |
| Rendered-config invariants and topology contract | `tests/test_render.py` | No |
| Render CLI smoke tests | `tests/test_cli.py` | No |
| Live BGP/OSPF/reachability and 3 fault scenarios | `tests/test_live_fabric.py` | Yes — running lab |

### Intentionally out of scope for the MVP

VLANs/trunking, ACL/firewall platforms, NAT, IPv6, MPLS/VXLAN, SDN controllers, Prometheus/Grafana, and Ansible are not included yet. Each would add surface area without improving the core evidence: an intent-driven, testable, redundant network.
