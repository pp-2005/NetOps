#!/usr/bin/env bash
# Bootstrap the NetOps Lab Python, Containerlab, and FRR image prerequisites.
# Run this from inside WSL2 Ubuntu: bash scripts/wsl-bootstrap.sh
set -euo pipefail

rscript_dir="$(cd "$(dirname "$BASH_SOURCE")" && pwd)"
cd "$rscript_dir/.."

step() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
fail() { printf '\n[ERROR] %s\n' "$*" >&2; exit 1; }

if [[ ! -r /proc/version ]] || ! grep -qi microsoft /proc/version 2>/dev/null; then
  printf '[WARN] This script is meant for WSL2 Ubuntu. Continuing if Docker works.\n'
fi

step "Checking Docker"
command -v docker >/dev/null 2>&1 || fail "docker was not found. Open Docker Desktop and enable WSL integration for Ubuntu first."
if ! docker info >/dev/null 2>&1; then
  cat >&2 <<'EOF'
Docker daemon is not reachable.
  1. Open Docker Desktop on Windows.
  2. Wait until it says the engine is running.
  3. Settings -> Resources -> WSL Integration -> enable Ubuntu -> Apply & Restart.
  4. Run this script again from the Ubuntu terminal: bash scripts/wsl-bootstrap.sh
EOF
  exit 1
fi
echo "Docker OK: $(docker info --format '{{.ServerVersion}}')"

step "Installing small Ubuntu prerequisites (sudo may ask for your WSL password)"
sudo apt-get update -qq
sudo apt-get install -y -qq make python3-venv curl

if ! python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)'; then
  fail "Python 3.10 or newer is required. Install a newer python3 package and run this script again."
fi

if ! command -v containerlab >/dev/null 2>&1; then
  step "Installing Containerlab with the official installer"
  bash -c "$(curl -fsSL https://get.containerlab.dev)"
  command -v containerlab >/dev/null 2>&1 || fail "Containerlab installation did not put 'containerlab' on PATH. Open a new Ubuntu terminal and run this script again."
fi

clab_version="$(containerlab version 2>&1 | grep -Eo '[0-9]+\.[0-9]+\.[0-9]+' | head -n1 || true)"
if [[ -z "$clab_version" ]]; then
  fail "Could not determine the Containerlab version. Run: containerlab version"
fi
if [[ "$(printf '%s\n' '0.71.0' "$clab_version" | sort -V | head -n1)" != "0.71.0" ]]; then
  fail "Containerlab $clab_version is too old (need >= 0.71.0 for the native FRR kind). Run: sudo -E containerlab version upgrade"
fi
echo "Containerlab OK: $clab_version"

step "Creating the Python virtual environment"
if [[ ! -d .venv ]]; then
  python3 -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"

step "Pulling the pinned FRR containerlab image"
docker pull quay.io/frrouting/frr:containerlab-10.7.1

step "Running preflight"
make preflight

cat <<'EOF'

Bootstrap complete.
Next:
  make up          # render + deploy the lab
  make test-live   # BGP / OSPF / ping / primary path / failover checks

If something fails, copy the last 15-20 lines from this terminal.
EOF
