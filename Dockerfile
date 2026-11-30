FROM python:3.11-slim

ARG INSTALL_MIHOMO=1

RUN apt-get update && apt-get install -y --no-install-recommends \
      curl ca-certificates openssh-client qrencode gzip \
    && rm -rf /var/lib/apt/lists/*

# Optional: install mihomo binary for real proxy-tunnel leaderboard benchmarking (0MB idle RAM)
RUN if [ "$INSTALL_MIHOMO" = "1" ]; then \
      ARCH=$(dpkg --print-architecture); \
      case "$ARCH" in \
        amd64) M_ARCH="linux-amd64-compatible" ;; \
        arm64) M_ARCH="linux-arm64" ;; \
        *) M_ARCH="" ;; \
      esac; \
      if [ -n "$M_ARCH" ]; then \
        VER=$(curl -fsSL https://api.github.com/repos/MetaCubeX/mihomo/releases/latest \
              | python3 -c "import sys,json; print(json.load(sys.stdin).get('tag_name',''))" 2>/dev/null || true); \
        if [ -n "$VER" ]; then \
          curl -fsSL "https://github.com/MetaCubeX/mihomo/releases/download/${VER}/mihomo-${M_ARCH}-${VER}.gz" \
            | gzip -dc > /usr/local/bin/mihomo-probe && chmod 755 /usr/local/bin/mihomo-probe || rm -f /usr/local/bin/mihomo-probe; \
        fi; \
      fi; \
    fi

WORKDIR /app
COPY server.py agent.py index.html docker-entrypoint.sh /app/
COPY static /app/static
RUN chmod 755 /app/server.py /app/agent.py /app/docker-entrypoint.sh \
    && mkdir -p /var/lib/vps-monitor /etc/vps-monitor-ssh

ENV MONITOR_DB=/var/lib/vps-monitor/monitor.db \
    MONITOR_STATIC=/app \
    MONITOR_AGENT_SCRIPT=/app/agent.py \
    MONITOR_SSH_KEY=/etc/vps-monitor-ssh/id_ed25519 \
    MONITOR_SSH_KNOWN_HOSTS=/etc/vps-monitor-ssh/known_hosts \
    MONITOR_HTTP_PORT=8080 \
    MONITOR_HTTPS_PORT=0 \
    PYTHONUNBUFFERED=1

EXPOSE 8080 8443
VOLUME ["/var/lib/vps-monitor", "/etc/vps-monitor-ssh"]

ENTRYPOINT ["/app/docker-entrypoint.sh"]
