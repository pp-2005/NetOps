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

## Expanded suite pending re-verification (2026-12-25)

The original five coarse live tests above were expanded to **35 live cases** (see [test matrix](test-matrix.md)). The unit suite was also expanded: **111 unit cases passed** locally on Python 3.13 on 2026-12-25, including inventory validation boundaries, data-driven rendering, and CLI automation tests.

The 35 live cases collect successfully but have **not yet been run against a live lab**. The table under Results describes only the original 5-case suite at commit `c25fd7f`; it is kept as historical evidence. Run the commands below in WSL2 Ubuntu against a freshly deployed lab, then record the actual pytest summary, scenario timings and any failures here before updating the README's measured-results section.

```bash
# Inside ~/netops-lab with the lab deployed
make test
RUN_LIVE=1 python -m pytest -q -m live -s
```

Expected new evidence to capture:
- 111 passed for the unit suite (or the current count if tests are added).
- 35 passed for the live suite with no skips/failures; the two fault scenarios print their measured switchover times.
- Each of the three fault scenarios restores baseline: BGP 8/8, OSPF 2/2, FIB paths 8/8, directed pings 12/12.
- Output from the dual-WAN isolation case confirms all 8 inter-site pings fail while 4 intra-site pings pass; this is an expected negative result inside a passing test.
- Update README status/checklist and record the final output, date, Docker/Containerlab/FRR versions, and measured timings.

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
