# WSL2 setup for NetOps Lab

Run the lab in **WSL2 Ubuntu**. Containerlab creates Linux network namespaces and veth pairs; the Windows PowerShell environment is not the right place for `containerlab deploy`.

## 1. Check WSL2 and Ubuntu

In an elevated PowerShell:

```powershell
wsl --status
wsl -l -v
```

You need an Ubuntu distro with WSL **VERSION 2**. If WSL is not installed yet:

```powershell
wsl --install -d Ubuntu-24.04
```

A reboot may be required the first time. If an existing distro is WSL 1, convert it:

```powershell
wsl --set-version Ubuntu-24.04 2
```

## 2. Docker

The easiest path on this Windows machine is Docker Desktop:

1. Start **Docker Desktop** and wait until it says the engine is running.
2. Go to **Settings → Resources → WSL Integration**.
3. Enable integration for **Ubuntu-24.04** and apply/restart.
4. Open the Ubuntu terminal and verify:

```bash
docker info --format '{{.ServerVersion}}'
docker run --rm hello-world
```

If Docker Desktop is not available, install Docker Engine inside Ubuntu using Docker's official instructions for Ubuntu, then add your user to the `docker` group and log out/in.

Containerlab's prerequisites: a Linux host, Docker, and the ability to run privileged network operations. The official Containerlab package sets itself up for sudo-less use.

## 3. Install Containerlab inside Ubuntu

```bash
bash -c "$(curl -sL https://get.containerlab.dev)"
containerlab version
```

This repository uses the native `frr` Containerlab node kind, so **Containerlab 0.71.0 or newer** is required. If you already have an older version:

```bash
sudo -E containerlab version upgrade
```

The pinned FRR image is `quay.io/frrouting/frr:containerlab-10.7.1`. Pull it once:

```bash
docker pull quay.io/frrouting/frr:containerlab-10.7.1
```

Official references: <https://containerlab.dev/install/> and <https://containerlab.dev/manual/kinds/frr/>.

## 4. Move the project into the Linux filesystem and install Python dependencies

Windows drives are visible in WSL under `/mnt/c/...`, but for bind mounts and predictable permissions, work from the Ubuntu home directory. Example:

```bash
cp -r "/mnt/c/path/to/netops-lab" ~/netops-lab
cd ~/netops-lab
```

Then:

```bash
sudo apt-get update && sudo apt-get install -y make python3-venv
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
make preflight
```

`make preflight` checks the inventory, Containerlab version, Docker daemon, and the FRR image. A warning that the image is not pulled yet is harmless after you run `docker pull` above.

## 5. Deploy, test, and clean up

```bash
make up          # render + containerlab deploy
make test        # fast tests; no Docker required
make test-live   # live BGP / OSPF / reachability / failover tests
make backup      # save running configs under backups/<UTC timestamp>/
make down        # containerlab destroy --cleanup
```

## Troubleshooting

| Symptom | Fix |
|---|---|
| `docker: command not found` | Enable Docker Desktop's WSL integration for your Ubuntu distro (or install Docker Engine inside Ubuntu). |
| `Cannot connect to the Docker daemon` | Start Docker Desktop / start `docker` inside Ubuntu, then retry `docker info`. |
| `unknown node kind: frr` or similar | Upgrade Containerlab to ≥ 0.71.0: `sudo -E containerlab version upgrade`. |
| `No such file: build/netops.clab.yml` | Run `make render` (or just `make up`, which renders first). |
| BGP neighbors stay Active/Idle | Run `docker exec -it clab-netops-lab-r1 vtysh -c "show bgp summary"` and check `docker logs clab-netops-lab-r1`. Confirm the rendered configs were deployed with `make up`. |
| Live tests say Docker is unreachable | The tests run `docker` from WSL; make sure they are being run in the same Ubuntu environment as `containerlab`. |

To inspect a router manually:

```bash
docker exec -it clab-netops-lab-r1 vtysh
show ip ospf neighbor
show bgp summary
show ip route
```
