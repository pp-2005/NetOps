# Live verification record

> Fill this in after the first real `make up && make test-live` run. Keep the numbers real; they become resume and interview evidence.

## Environment

| Item | Value |
|---|---|
| Date (Asia/Bangkok) | TBD |
| Windows / WSL | TBD |
| Docker | TBD |
| Containerlab | TBD |
| FRR image | `quay.io/frrouting/frr:containerlab-10.7.1` |
| Python | TBD |

## Results

| Evidence | Result |
|---|---|
| `make test` (unit tests) | TBD |
| `make test-live` (5 live tests) | TBD |
| BGP sessions Established | TBD / 8 directed peers |
| OSPF adjacencies Full | TBD / 2 |
| Directed loopback pings passing | TBD / 12 |
| Primary WAN failover time (measured by `test_primary_wan_failure_fails_over_to_backup_path`) | TBD |
| Primary path restored after `no shutdown` | TBD |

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
