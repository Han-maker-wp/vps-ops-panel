#!/usr/bin/env bash
set -euo pipefail

mkdir -p /var/lib/vps-monitor /etc/vps-monitor-ssh
chmod 700 /etc/vps-monitor-ssh || true

if [ ! -f "${MONITOR_SSH_KEY:-/etc/vps-monitor-ssh/id_ed25519}" ]; then
  ssh-keygen -t ed25519 -N "" -C "vps-ops-panel-webssh" -f "${MONITOR_SSH_KEY:-/etc/vps-monitor-ssh/id_ed25519}" >/dev/null
  chmod 600 "${MONITOR_SSH_KEY:-/etc/vps-monitor-ssh/id_ed25519}"
  chmod 644 "${MONITOR_SSH_KEY:-/etc/vps-monitor-ssh/id_ed25519}.pub"
fi

touch "${MONITOR_SSH_KNOWN_HOSTS:-/etc/vps-monitor-ssh/known_hosts}"
exec python3 /app/server.py
