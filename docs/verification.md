# Live verification record

This file keeps the original five-case baseline run (2026-12-22) and the expanded 35-case suite run (2026-12-25). Values are copied from actual pytest output unless marked as an observation.

## Expanded suite verified (2026-12-25)

Run inside WSL2 Ubuntu in `~/netops-lab` with the project virtualenv active and the lab deployed:

```bash
make test-live
# expands to: RUN_LIVE=1 python3 -m pytest -q -m live -s
```

Captured output:

```text
................................
Observed primary-WAN failover time: 10.08s
.
Observed backup-WAN switchover time: 10.05s
..
35 passed, 111 deselected in 112.66s (0:01:52)
```

| Evidence | Result |
|---|---|
| Date (Asia/Bangkok) | 2026-12-25 |
| Live command | `make test-live` (`RUN_LIVE=1 python3 -m pytest -q -m live -s`) |
| Live suite | **35 passed**, 111 deselected — 112.66 s |
| Baseline matrix | 32/32 passed: BGP peer checks 8, OSPF router checks 4, directed loopback pings 12, baseline FIB path checks 8 |
| Primary-WAN failure (`r1:eth2` shut down) | **10.08 s** observed; expected primary-down FIB paths matched and all 12 directed loopback pings passed; baseline restored afterwards |
| Backup-WAN failure (`r2:eth2` shut down) | **10.05 s** observed; `r2` and `r4` reached the opposite site through iBGP fallback over the primary path and all 12 directed loopback pings passed; baseline restored afterwards |
| Dual-WAN outage (`r1:eth2` and `r2:eth2` shut down) | Negative isolation checks passed: all 8 inter-site pings failed as expected and all 4 intra-site pings still passed; baseline restored afterwards |
| Restoration | Each scenario's `finally` issued `no shutdown`; the following baseline wait verified all 8 BGP sessions Established, all 8 FIB entries back to baseline and all 12 pings passing before the scenario test finished |
| Unit suite | **111 passed**, 35 deselected on Python 3.13 (local run, 2026-12-25; no Docker needed) |

The 35 live cases are 8 BGP + 4 OSPF + 12 directed pings + 8 FIB paths + 3 stateful fault scenarios. See the [test matrix](test-matrix.md) for every case and expected next hop.

### How the observed switchover times are defined

- The timer starts just before `vtysh ... shutdown` is dispatched and stops when both the expected FIB paths and all 12 directed loopback pings have passed.
- Therefore each value includes `vtysh` command overhead, control-plane convergence, forwarding/data-plane readiness and pytest polling granularity. It is an observation from this run, not a pure hardware convergence benchmark.
- Timings vary with load: an earlier partial run on the same day measured backup-WAN switchover at **10.84 s**; the complete suite run measured **10.05 s**.
- These timings are not directly comparable with the 2026-12-22 baseline's 7.34 s: the rewrite starts the timer slightly earlier (before the shutdown command), checks all 12 pings instead of four, and asserts all eight expected FIB entries.
- Full raw log is not checked into the repo; the captured summary above is the authoritative evidence supplied from the WSL run, and the reproducible command is retained below.

## Original baseline environment (2026-12-22)

The following records the first WSL2 run of the original five-case suite. The 2026-12-25 expanded-suite run used the same WSL2 Ubuntu lab workflow; Docker, Containerlab and FRR versions were not re-probed for this record.

| Item | Value |
|---|---|
| Date (Asia/Bangkok) | 2026-12-22 |
| Windows / WSL | WSL2 Ubuntu, with Docker Engine inside the WSL distro |
| Docker | 27.5.1 |
| Containerlab | 0.83.0 |
| FRR image | `quay.io/frrouting/frr:containerlab-10.7.1` |
| Python | 3.12 (Ubuntu); unit tests also verified on Python 3.13 during development |

## Original five-case results (2026-12-22)

| Evidence | Result |
|---|---|
| `make test` (unit tests at that revision) | 23 passed (development run, Python 3.13; no Docker required) |
| `make test-live` (5 live tests at that revision) | **5 passed**, 23 deselected — 65.01 s |
| BGP sessions Established | 8 / 8 directed peer adjacencies |
| OSPF adjacencies Full | 2 / 2 |
| Directed loopback pings passing | 12 / 12 |
| Primary WAN failover time (measured by old `test_primary_wan_failure_fails_over_to_backup_path`) | **7.34 s** observed: from immediately after `shutdown` returned until all four old `FAILOVER_PATHS` matched and loopback pings succeeded; includes pytest polling |
| Primary path restored after `no shutdown` | Yes |

Failover behavior confirmed by the original run: `r1` falls back to iBGP next hop `10.255.0.2` (FIB via `10.0.1.2`, egress `eth1`) and `r3` falls back to iBGP next hop `10.255.0.4` (FIB via `10.0.2.2`, egress `eth2`). After restoring `r1:eth2`, the baseline primary-WAN paths are selected again. This record is kept as historical evidence at baseline commit `c25fd7f`.

## Commands to reproduce evidence

```bash
# Inside ~/netops-lab (WSL2 Ubuntu) with the virtualenv active and Docker Engine running
make test          # expects 111 passed, 35 deselected
make up            # deploy the lab if it is not already running
make test-live     # expects 35 passed, 111 deselected; prints both switchover times

# Equivalent direct command
RUN_LIVE=1 python -m pytest -q -m live -s

# Useful diagnostics if a live assertion fails
docker exec clab-netops-lab-r1 vtysh -c 'show bgp summary'
docker exec clab-netops-lab-r1 vtysh -c 'show ip route'
docker exec clab-netops-lab-r1 ip route get 10.255.0.3
```

Live tests mutate interface state and must run sequentially. If a run is interrupted hard and leaves an interface down, reset the lab with `make down && make up` before retrying.

## Screenshots / recordings to add

- [ ] `containerlab inspect --format json -t build/netops.clab.yml` or the deploy summary
- [ ] `show ip bgp summary` on `r1` after convergence
- [ ] `show ip route 10.255.0.3/32` before/after failover
- [ ] 2–3 minute demo video: deploy → all loopback pings → shut primary WAN → backup path → restore
