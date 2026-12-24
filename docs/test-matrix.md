# Test matrix

NetOps Lab separates fast deterministic checks from live integration and fault-injection checks so that configuration mistakes fail early and network behaviour is still proven against real FRR processes.

## Suite at a glance

| Layer | File | Collected cases | Needs Docker? |
|---|---|---:|---|
| Inventory and address-plan invariants | `tests/test_inventory.py` | 12 | No |
| Inventory validation boundaries | `tests/test_inventory_validation.py` | 61 | No |
| Rendering and data-driven behaviour | `tests/test_render.py` | 12 | No |
| Render CLI smoke tests | `tests/test_cli.py` | 2 | No |
| CLI automation (preflight/deploy/destroy/backup) | `tests/test_cli_automation.py` | 24 | No, external commands are faked |
| Live fabric and fault injection | `tests/test_live_fabric.py` | 35 | Yes, running Containerlab |
| **Total** | | **146** | |

The fast suite is **111 unit cases**. The live suite is **35 cases** built from 32 read-only baseline checks and 3 stateful fault scenarios.

## Unit and automation coverage

| Area | What is asserted |
|---|---|
| Shipped intent | Two sites, four routers, four links, exact expected addressing and loopback/router-id mapping |
| Validation boundaries | Missing/empty sections, bad lab names/images/daemons, invalid or duplicate ASNs, bad router IDs, non-/32 loopbacks, duplicate IPs, missing/empty interfaces, invalid interface addresses, unknown/malformed/reused endpoints, invalid link kind/role, invalid or too-small subnets, IPv6 where IPv4 is required, network/broadcast addresses used by hosts, OSPF crossing sites, eBGP inside one site |
| Malformed input | Invalid YAML syntax, non-mapping inventory root, missing files, malformed endpoints |
| Rendered config contract | Interfaces and loopbacks, OSPF only on loopback plus intra-site /30, exact BGP peers and ASNs, iBGP update-source and next-hop-self, explicit ALLOW-ALL in both directions, route-map ordering, `no bgp network import-check`, each router originates only its own /32 |
| Determinism | Same inventory renders byte-identical files, LF line endings, no unrendered Jinja |
| Data-driven rendering | Changing a site ASN or a router loopback/router-id changes the generated FRR config accordingly |
| Preflight | Missing/old/unreadable Containerlab, missing Docker, unreachable daemon, missing image warning, invalid inventory short-circuit |
| Lifecycle CLI | Deploy renders first and passes the right command/exit code, missing executable is reported, destroy requires topology and passes `--cleanup`, backup writes all four configs, reports partial failures, and fails cleanly without Docker |

## Live baseline matrix

Each row is a separately reported test case, so a fault identifies the exact adjacency, ping or prefix instead of only saying that a whole group failed.

| Check | Cases | Expected baseline |
|---|---:|---|
| BGP peer established | 8 | Each router has its same-site iBGP peer and opposite-site eBGP peer in `Established` state |
| OSPF adjacency Full | 4 | Each router has a Full adjacency with its same-site loopback peer |
| Directed loopback pings | 12 | Every router reaches the three other routers' loopbacks from its own loopback source address |
| Baseline forwarding paths | 8 | Each router reaches both opposite-site loopbacks through the expected next hop and egress interface |

The expected forwarding entries are:

| Router | Destination | FIB next hop | Egress | Path |
|---|---|---|---|---|
| `r1` | Site B loopbacks | `192.0.2.2` | `eth2` | primary eBGP directly to `r3` |
| `r2` | Site B loopbacks | `192.0.2.6` | `eth2` | backup eBGP directly to `r4` |
| `r3` | Site A loopbacks | `192.0.2.1` | `eth1` | primary eBGP directly to `r1` |
| `r4` | Site A loopbacks | `192.0.2.5` | `eth1` | backup eBGP directly to `r2` |

## Live fault-injection scenarios

Interfaces are really shut with `vtysh` and restored with `no shutdown` in a context manager's `finally`. No static route is changed to fake a result. Each scenario starts from a verified baseline and waits for baseline convergence after restoration.

| Scenario | Injected fault | Expected forwarding while faulty | Data-plane assertion | Restore assertion |
|---|---|---|---|---|
| Primary WAN failure | Shut `r1:eth2` | `r1` uses FIB `10.0.1.2` via `eth1` (OSPF resolves iBGP next hop `10.255.0.2`); `r3` uses `10.0.2.2` via `eth2` (iBGP next hop `10.255.0.4`); `r2` and `r4` keep their baseline backup-eBGP paths | All 12 directed loopback pings pass | All 8 BGP sessions Established, all 8 FIB entries back to baseline, all 12 pings pass; prints and records `failover_seconds` |
| Backup WAN failure | Shut `r2:eth2` | `r2` uses FIB `10.0.1.1` via `eth1` (iBGP next hop `10.255.0.1` resolved by OSPF); `r4` uses `10.0.2.1` via `eth2` (iBGP next hop `10.255.0.3`); `r1` and `r3` keep their baseline primary-eBGP paths | All 12 directed loopback pings pass | Same full baseline check; prints and records `backup_switchover_seconds` |
| Dual-WAN outage | Shut `r1:eth2` and `r2:eth2` | No inter-site route remains | All 8 inter-site pings fail, while all 4 intra-site pings still pass | Restoring both WAN interfaces returns all baseline control-plane, FIB and ping checks |

The backup-WAN scenario is a control-plane/forwarding failover test from `r2` and `r4`; it verifies that the "backup" link is a normal eBGP path whose loss is also survivable. The dual-WAN scenario is a negative test: it proves the test harness can observe isolation through the actual data plane, not only observe success pings.

## Commands

```bash
# Fast suite, no Docker or running lab required
make test

# Or directly inside the activated venv
python -m pytest -q -m "not live"

# Live matrix against a deployed lab (run inside WSL2 Ubuntu)
make up
RUN_LIVE=1 python -m pytest -q -m live -s
```

`-s` lets the two fault scenarios print their measured switchover times. Live tests mutate interface state and must run sequentially against one lab; do not run multiple live pytest processes against the same topology at once.

## Verification status (2026-12-25)

- **Unit suite:** **111 passed**, 35 deselected on Python 3.13, including all new inventory validation, rendering and CLI automation cases.
- **Live suite:** **35 passed**, 111 deselected in **112.66 s** on WSL2 Ubuntu using `make test-live`. The 32 baseline checks and all three fault scenarios passed, and every scenario finished with baseline control plane, FIB and pings restored.
- **Observed switchover times:** primary-WAN failover **10.08 s**; backup-WAN switchover **10.05 s**. Both are wall-clock observations including shutdown command overhead and pytest polling, not deterministic benchmarks. See [verification.md](verification.md) for the captured output and measurement boundaries.
- **Earlier baseline:** the original five-case suite at commit `c25fd7f` recorded 5 passed in 65.01 s and a 7.34 s primary-WAN failover on 2026-12-22. That historical result is preserved in [verification.md](verification.md) and is not directly comparable with the new timings.
