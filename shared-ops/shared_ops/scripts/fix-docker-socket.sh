#!/bin/bash
# Restore /var/run/docker.sock when Docker Desktop WSL integration did not finish.
#
# The canonical copy is shared-ops/shared_ops/scripts/fix-docker-socket.sh in
# github.com/bwmatson/shared-packages. Change it there, not in a copy. A copy is
# committed so that it can be run by hand without a Python environment; refresh it
# with `uv run python -m shared_ops sync <dir> fix-docker-socket.sh`.
set -euo pipefail

if [ -S /var/run/docker.sock ]; then
  echo "docker.sock already exists."
  docker ps
  exit 0
fi

PROXY=/mnt/wsl/docker-desktop/docker-desktop-user-distro
if [ ! -x "$PROXY" ]; then
  echo "Docker Desktop WSL integration is not mounted. Start Docker Desktop, then retry."
  exit 1
fi

echo "Starting Docker Desktop WSL proxy (requires sudo)..."
sudo "$PROXY" proxy --distro-name Ubuntu-20.04 /var/run/docker.sock

if [ -S /var/run/docker.sock ]; then
  echo "docker.sock is ready."
  docker ps
else
  echo "Proxy did not create docker.sock."
  echo "Try Docker Desktop → Settings → Resources → WSL Integration:"
  echo "  toggle Ubuntu-20.04 off, Apply, then on again, Apply & Restart"
  exit 1
fi
