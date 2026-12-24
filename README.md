# NetOps Lab

**A reproducible two-site FRRouting lab with inventory-driven automation and automated failover tests.**

![NetOps Lab topology](docs/topology.png)

NetOps Lab turns network configuration into software: one YAML inventory generates every FRR configuration and the Containerlab topology. A Python/pytest harness then checks routing state and injects a real WAN failure instead of assuming the design works.

## Why this project exists

- **Network engineering:** OSPF, eBGP, iBGP, loopbacks, explicit BGP policy, forwarding and failover.
- **Network automation:** one source of truth, deterministic config generation, repeatable deploy/backup commands.
- **Software engineering:** small Python package, unit tests, live integration tests, GitHub Actions CI.

## Current status

- [x] Inventory, validator, Jinja2 templates, and deterministic renderer
- [x] Deterministic FRR config generation that can be tested without Docker
- [x] **111 unit tests passing locally** (Python 3.13, 2026-12-25): address-plan invariants, negative inventory validation, data-driven and deterministic rendering, and CLI preflight/deploy/destroy/backup behaviour
- [x] Live Containerlab verification on WSL2 Ubuntu — **original 5-case suite: 5/5 passed** on 2026-12-22 (recorded at baseline commit `c25fd7f`); **expanded 35-case suite: 35/35 passed** on 2026-12-25
- [x] Expanded live coverage: parameterized BGP/OSPF/ping/FIB baseline plus primary-WAN, backup-WAN and dual-WAN outage fault scenarios, with baseline restoration asserted after every scenario

## Measured results (2026-12-25, expanded suite)

| Check | Result |
|---|---|
| Unit tests | **111 passed** (Python 3.13, no Docker; 35 live deselected) |
| Live tests (`make test-live` in WSL2 Ubuntu `~/netops-lab`) | **35 passed**, 111 deselected in 112.66 s |
| Baseline matrix | 32/32 passed: BGP peers 8, OSPF router checks 4, directed loopback pings 12, FIB forwarding entries 8 |
| Primary-WAN failure (`r1:eth2`) | **10.08 s** observed; failover FIB paths and all 12 directed pings passed; baseline restored |
| Backup-WAN failure (`r2:eth2`) | **10.05 s** observed; iBGP fallback over the primary path and all 12 directed pings passed; baseline restored |
| Dual-WAN outage (`r1:eth2` + `r2:eth2`) | All 8 inter-site pings failed as expected while all 4 intra-site pings passed; baseline restored |

> The two timings are observations from just before `vtysh ... shutdown` until expected FIB paths and all 12 directed pings passed. They include `vtysh` command overhead and pytest polling, so they vary with machine and load (the backup scenario measured 10.84 s in an earlier partial run). They are lab observations, not deterministic convergence benchmarks.

Earlier baseline: the original 5-case suite at commit `c25fd7f` recorded 23 unit tests, 5 live tests and a 7.34 s primary-WAN failover on 2026-12-22. Those historical measurements remain in [docs/verification.md](docs/verification.md); old and new timings are not directly comparable because the test coverage and timing start point changed.

Full setup notes and capture checklist: [docs/verification.md](docs/verification.md).

## Architecture at a glance

| Item | Design |
|---|---|
| Sites / ASNs | Site A: AS 65001, Site B: AS 65002 |
| Routers | `r1`, `r2`, `r3`, `r4` — native Containerlab `frr` kind |
| Intra-site IGP | OSPF area 0 on `r1–r2` and `r3–r4` only |
| Inter-site routing | eBGP: `r1–r3` is the primary WAN; `r2–r4` is the backup |
| High availability | iBGP over site links; each router advertises only its own /32 loopback |
| Automation | `inventory/netops.yml` → Python + Jinja2 → `build/configs/<router>/frr.conf` + `build/netops.clab.yml` |
| Runtime | Containerlab ≥ 0.71.0, Docker, FRRouting 10.7.1 containerlab image, Python ≥ 3.10 |

The detailed addressing and protocol decisions are in [docs/design.md](docs/design.md).

## Quick start (WSL2 Ubuntu)

> Run these commands **inside WSL2 Ubuntu**, not PowerShell. If this is your first time, follow [docs/setup-wsl.md](docs/setup-wsl.md). Keep the working copy under your Linux home directory (for example `~/netops-lab`) so container bind mounts and file permissions are predictable.

**One-shot helper (after Docker Desktop is running):**

```bash
cd ~/netops-lab
bash scripts/wsl-bootstrap.sh
```

The helper checks Docker, installs Containerlab if needed, creates the virtual environment, pulls the FRR image, and runs `make preflight`. It stops before deploying. The manual steps below do the same thing one command at a time.

```bash
# 1) If needed: copy the repo into the Linux filesystem
cp -r "/mnt/c/path/to/netops-lab" ~/netops-lab
cd ~/netops-lab

# 2) Install the automation package in a virtual environment
sudo apt-get update && sudo apt-get install -y make python3-venv
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"

# 3) Pull the pinned FRR image, then check every prerequisite
docker pull quay.io/frrouting/frr:containerlab-10.7.1
make preflight

# 4) Deploy and validate
make up
make test
make test-live

# 5) Useful afterwards
make backup   # snapshot running configs into backups/<UTC-timestamp>/
make down     # destroy the lab and clean its files
```

If `make test-live` passes, all live assertions passed; the failover test prints the measured switchover time. To see it directly:

```bash
RUN_LIVE=1 python -m pytest -q -m live -s
```

## Commands

| Command | What it does |
|---|---|
| `make render` | Generate FRR configs and the Containerlab topology into `build/` (no Docker needed) |
| `make preflight` | Check inventory, Containerlab ≥ 0.71.0, Docker daemon, and the FRR image |
| `make up` | Render, then run `containerlab deploy -t build/netops.clab.yml` |
| `make test` | Fast unit tests — no Docker or running lab needed |
| `make test-live` | Live checks against the running lab (`RUN_LIVE=1`) |
| `make backup` | Save each router's running configuration under `backups/<UTC timestamp>/` |
| `make down` | Destroy the lab and clean its Containerlab state |

The CLI is also available directly as `python -m netops <render\|deploy\|preflight\|backup\|destroy>`.

## What the live tests verify

The baseline checks compare normal operation with a real primary-WAN shutdown:

| Check | Baseline expectation | When primary WAN (`r1:eth2`) is shut down |
|---|---|---|
| BGP sessions | All 2 neighbors per router are `Established` | Remaining sessions carry traffic |
| OSPF adjacencies | `r1↔r2` and `r3↔r4` are `Full` | Unchanged |
| Loopback reachability | All 12 directed router-to-router pings pass | `r1` and `r3` still reach the other site |
| `r1 →` Site B loopbacks | via `192.0.2.2`, egress `eth2` | iBGP next hop `10.255.0.2`, resolved via `10.0.1.2`, egress `eth1` (through `r2`) |
| `r3 →` Site A loopbacks | via `192.0.2.1`, egress `eth1` | iBGP next hop `10.255.0.4`, resolved via `10.0.2.2`, egress `eth2` (through `r4`) |
| `r2 →` Site B and `r4 →` Site A | via the backup WAN | Unchanged |
| Restore | — | Primary eBGP path is selected again |

The primary-WAN test shuts the interface inside a context manager whose `finally` restores it with `no shutdown` even if an assertion fails. During the outage the suite checks all 8 expected forwarding entries across the 4 routers (not only the two changed paths) and all 12 directed loopback pings; after restoration it waits for all BGP sessions, baseline FIB entries and pings to return.

The expanded suite injects two more failures: shutting the backup WAN (`r2:eth2`) makes `r2` and `r4` fall back through iBGP to the primary WAN, and shutting both WANs isolates the sites (all 8 inter-site pings fail) while the 4 intra-site pings still pass. Every scenario finishes by restoring baseline and re-verifying control plane, forwarding and reachability. Full expected next hops and coverage counts are in the [test matrix](docs/test-matrix.md).

## Repository layout

```text
netops-lab/
├── inventory/netops.yml        # single source of truth
├── templates/
│   ├── frr.conf.j2             # FRR configuration template
│   └── netops.clab.yml.j2      # Containerlab topology template
├── netops/
│   ├── inventory.py            # load + validate intent
│   ├── render.py               # network config compiler
│   └── cli.py                  # render / deploy / preflight / backup / destroy
├── tests/
│   ├── test_inventory.py       # intent and address-plan checks
│   ├── test_inventory_validation.py  # negative/boundary validation matrix
│   ├── test_render.py          # generated config invariants
│   ├── test_cli.py             # render path smoke tests
│   ├── test_cli_automation.py  # preflight/deploy/destroy/backup contracts
│   └── test_live_fabric.py     # live BGP, OSPF, reachability, 3 fault scenarios
├── docs/
│   ├── design.md               # routing design + forwarding table
│   ├── test-matrix.md          # coverage map, expected fault paths, suite status
│   ├── setup-wsl.md            # Windows/WSL2/Docker/Containerlab setup
│   └── topology.png
├── scripts/wsl-bootstrap.sh    # one-shot WSL2 prerequisite installer
├── Makefile
├── pyproject.toml
└── .github/workflows/ci.yml    # unit tests + render, on every push
```

## Design highlights

- **The inventory is the source of truth.** Addresses, sites, ASNs, router IDs, and link intent are validated before anything is rendered.
- **OSPF stays local to each site.** WAN interfaces are deliberately excluded from OSPF; the WAN subnets are not advertised into the IGP and there is no redistribution.
- **BGP advertises only loopback /32s.** Each router originates its own loopback; there is no default route or aggregate to hide bad paths.
- **Explicit policy in both directions.** Every BGP neighbor has an explicit `ALLOW-ALL` route-map because FRR 10 enforces outbound eBGP policy by default.
- **Deterministic output.** Rendering the same inventory twice gives byte-identical configs, which makes code review and drift detection possible.
- **Failure behavior is testable.** Primary WAN comes down on `r1`; the same-site iBGP peer supplies the backup path without touching the test setup manually.

## Verification record

The first measured WSL2 run is recorded in [docs/verification.md](docs/verification.md): 23 unit tests, 5 live tests, and a 7.34 s observed primary-WAN failover. Current coverage and the verified expanded-suite results are tracked in the [test matrix](docs/test-matrix.md). Screenshots and a short demo video can be added to that checklist later.

## License

MIT — see [LICENSE](LICENSE).
