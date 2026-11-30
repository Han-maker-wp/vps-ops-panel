#!/usr/bin/env bash
# OPS://VPS-CLUSTER 本地一键启动脚本（Linux / macOS / WSL，无需 root、无需 pip）
set -euo pipefail
cd "$(dirname "$0")"

if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

export MONITOR_HTTP_PORT="${MONITOR_HTTP_PORT:-8080}"
export MONITOR_DB="${MONITOR_DB:-$(pwd)/data/monitor.db}"
export MONITOR_SSH_KEY="${MONITOR_SSH_KEY:-$(pwd)/data/ssh/id_ed25519}"
export MONITOR_SSH_KNOWN_HOSTS="${MONITOR_SSH_KNOWN_HOSTS:-$(pwd)/data/ssh/known_hosts}"
export MONITOR_STATIC="$(pwd)"
export MONITOR_AGENT_SCRIPT="$(pwd)/agent.py"

if ! command -v python3 >/dev/null 2>&1; then
  echo "[ERROR] 未找到 python3，请先安装 Python 3.7+ 后重试。"
  exit 1
fi

mkdir -p "$(dirname "$MONITOR_DB")" "$(dirname "$MONITOR_SSH_KEY")"
exec python3 server.py
