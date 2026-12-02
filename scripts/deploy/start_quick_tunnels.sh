#!/usr/bin/env bash
set -euo pipefail
umask 077
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
STATE_DIR=/var/lib/ads-search
mkdir -p "${STATE_DIR}"
nohup flock -n "${STATE_DIR}/quick-tunnels.lock" \
  "${ROOT_DIR}/.venv/bin/python" "${ROOT_DIR}/scripts/deploy/quick_tunnels.py" \
  > "${STATE_DIR}/quick-tunnels.log" 2>&1 < /dev/null &
TUNNEL_PID=$!
echo "${TUNNEL_PID}" > "${STATE_DIR}/quick-tunnels.pid"
echo "Quick Tunnel supervisor launched with nohup; private state: ${STATE_DIR}"
