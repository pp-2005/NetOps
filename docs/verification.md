# Live verification record

Recorded from the first WSL2 run on 2026-12-22 (Asia/Bangkok). Values are from the actual pytest output.

## Environment

| Item | Value |
|---|---|
| Date (Asia/Bangkok) | 2026-12-22 |
| Windows / WSL | WSL2 Ubuntu, with Docker Engine inside the WSL distro |
| Docker | 27.5.1 |
| Containerlab | 0.83.0 |
| FRR image | `quay.io/frrouting/frr:containerlab-10.7.1` |
| Python | 3.12 (Ubuntu); unit tests also verified on Python 3.13 during development |

## Results

| Evidence | Result |
|---|---|
| `make test` (unit tests) | 23 passed (development run, Python 3.13; no Docker required) |
| `make test-live` (5 live tests) | **5 passed**, 23 deselected — 65.01 s |
| BGP sessions Established | 8 / 8 directed peer adjacencies |
| OSPF adjacencies Full | 2 / 2 |
| Directed loopback pings passing | 12 / 12 |
| Primary WAN failover time (measured by `test_primary_wan_failure_fails_over_to_backup_path`) | **7.34 s** observed: from immediately after `shutdown` returned until all four `FAILOVER_PATHS` matched and loopback pings succeeded; includes pytest polling |
| Primary path restored after `no shutdown` | Yes |

Failover behavior confirmed by the run: `r1` falls back to iBGP next hop `10.255.0.2` (FIB via `10.0.1.2`, egress `eth1`) and `r3` falls back to iBGP next hop `10.255.0.4` (FIB via `10.0.2.2`, egress `eth2`). After restoring `r1:eth2`, the baseline primary-WAN paths are selected again.

## Commands to capture evidence

```bash
make test
make test-live
RUN_LIVE=1 python -m pytest -q -m live -s  # prints failover time
docker exec clab-netops-lab-r1 vtysh -c 'show bgp summary'
docker exec clab-netops-lab-r1 vtysh -c 'show ip route'
docker exec clab-netops-lab-r1 ip route get 10.255.0.3
```

## Screenshots / recordings to add

- [ ] `containerlab inspect --format json -t build/netops.clab.yml` or the deploy summary
- [ ] `show ip bgp summary` on `r1` after convergence
- [ ] `show ip route 10.255.0.3/32` before/after failover
- [ ] 2–3 minute demo video: deploy → all loopback pings → shut primary WAN → backup path → restore
