#!/usr/bin/env bash
# 通用 Linux VPS 网络与代理性能优化脚本 (BBR + fq + initcwnd 30 + 25MB TCP/UDP 缓冲 + 1GB Swap + sysstat)
# 适配 Ubuntu / Debian / Rocky / AlmaLinux / Alibaba Cloud Linux / CentOS
set -euo pipefail

SUDO=""
[ "$(id -u)" -ne 0 ] && SUDO="sudo"

echo "[1/6] 配置内核网络参数 (BBR + fq + 25MB 高 BDP 缓冲区 + 低延迟优化)..."
$SUDO tee /etc/sysctl.d/99-vps-net-optimize.conf >/dev/null <<'EOF'
# High-BDP TCP & QUIC/UDP optimization
net.core.default_qdisc = fq
net.ipv4.tcp_congestion_control = bbr

net.core.rmem_max = 26214400
net.core.wmem_max = 26214400
net.core.rmem_default = 1048576
net.core.wmem_default = 1048576
net.core.optmem_max = 65536
net.ipv4.tcp_rmem = 4096 131072 16777216
net.ipv4.tcp_wmem = 4096 65536 16777216
net.ipv4.udp_rmem_min = 16384
net.ipv4.udp_wmem_min = 16384

net.ipv4.tcp_fastopen = 3
net.ipv4.tcp_slow_start_after_idle = 0
net.ipv4.tcp_mtu_probing = 1
net.ipv4.tcp_notsent_lowat = 131072
net.ipv4.tcp_tw_reuse = 1
net.ipv4.tcp_fin_timeout = 15
net.ipv4.tcp_keepalive_time = 120
net.ipv4.tcp_keepalive_intvl = 15
net.ipv4.tcp_keepalive_probes = 5
net.ipv4.tcp_max_syn_backlog = 8192
net.ipv4.tcp_max_tw_buckets = 65536
net.core.netdev_max_backlog = 16384
net.core.somaxconn = 8192

vm.swappiness = 10
EOF
$SUDO sysctl --system >/dev/null 2>&1 || $SUDO sysctl -p /etc/sysctl.d/99-vps-net-optimize.conf

echo "[2/6] 配置持久化 fq 队列与默认路由 initcwnd/initrwnd=30..."
$SUDO tee /usr/local/sbin/net-proxy-tune.sh >/dev/null <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
DEF_LINE=$(ip -4 route show default | head -n 1 || true)
DEV=$(echo "$DEF_LINE" | awk '{for(i=1;i<=NF;i++) if($i=="dev") {print $(i+1); exit}}')
if [ -n "${DEV:-}" ]; then
  if tc qdisc show dev "$DEV" 2>/dev/null | grep -q "qdisc mq "; then
    tc qdisc replace dev "$DEV" root mq 2>/dev/null || tc qdisc replace dev "$DEV" root fq 2>/dev/null || true
  else
    tc qdisc replace dev "$DEV" root fq 2>/dev/null || true
  fi
  CLEAN_ROUTE=$(echo "$DEF_LINE" | sed -E 's/ initcwnd [0-9]+//g; s/ initrwnd [0-9]+//g; s/ +$//')
  ip -4 route change $CLEAN_ROUTE initcwnd 30 initrwnd 30 2>/dev/null || true
fi
EOF
$SUDO chmod 755 /usr/local/sbin/net-proxy-tune.sh
$SUDO /usr/local/sbin/net-proxy-tune.sh || true

$SUDO tee /etc/systemd/system/net-proxy-tune.service >/dev/null <<'EOF'
[Unit]
Description=Apply fq qdisc and TCP initcwnd/initrwnd tuning
After=network-online.target systemd-sysctl.service
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/net-proxy-tune.sh
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
EOF
$SUDO systemctl daemon-reload
$SUDO systemctl enable net-proxy-tune.service >/dev/null 2>&1 || true

echo "[3/6] 优化 systemd-resolved 快速 Anycast DNS (仅在启用 resolved 时生效)..."
if systemctl is-active --quiet systemd-resolved 2>/dev/null; then
  $SUDO mkdir -p /etc/systemd/resolved.conf.d
  $SUDO tee /etc/systemd/resolved.conf.d/99-fast-dns.conf >/dev/null <<'EOF'
[Resolve]
DNS=1.1.1.1 8.8.8.8
FallbackDNS=1.0.0.1 9.9.9.9
Cache=yes
CacheFromLocalhost=no
DNSSEC=no
EOF
  $SUDO systemctl restart systemd-resolved 2>/dev/null || true
fi

echo "[4/6] 限制 systemd-journald 日志体积防止小盘撑爆..."
$SUDO mkdir -p /etc/systemd/journald.conf.d
$SUDO tee /etc/systemd/journald.conf.d/99-limit.conf >/dev/null <<'EOF'
[Journal]
SystemMaxUse=50M
RuntimeMaxUse=30M
MaxRetentionSec=14day
EOF
$SUDO systemctl restart systemd-journald 2>/dev/null || true
$SUDO journalctl --vacuum-size=50M >/dev/null 2>&1 || true

echo "[5/6] 检查 Swap（不足 512MB 时自动补齐 1GB /swapfile 防 OOM）..."
SWAP_MB=$(free -m | awk '/^Swap:/{print $2}')
if [ "${SWAP_MB:-0}" -lt 512 ]; then
  if [ ! -f /swapfile ]; then
    $SUDO fallocate -l 1G /swapfile 2>/dev/null || $SUDO dd if=/dev/zero of=/swapfile bs=1M count=1024 status=none
    $SUDO chmod 600 /swapfile
    $SUDO mkswap /swapfile >/dev/null
  fi
  $SUDO swapon /swapfile 2>/dev/null || true
  if ! grep -q '^/swapfile ' /etc/fstab; then
    echo '/swapfile none swap sw 0 0' | $SUDO tee -a /etc/fstab >/dev/null
  fi
  echo "  -> 已创建并启用 1GB /swapfile"
else
  echo "  -> Swap 已就绪 (${SWAP_MB}MB)"
fi

echo "[6/6] 确保 sysstat (sar) 已启用..."
if ! command -v sar >/dev/null 2>&1; then
  if command -v apt-get >/dev/null 2>&1; then
    DEBIAN_FRONTEND=noninteractive $SUDO apt-get update -qq && $SUDO apt-get install -y -qq sysstat >/dev/null || true
    [ -f /etc/default/sysstat ] && $SUDO sed -i 's/ENABLED="false"/ENABLED="true"/' /etc/default/sysstat
  elif command -v dnf >/dev/null 2>&1; then
    $SUDO dnf install -y -q sysstat >/dev/null 2>&1 || true
  elif command -v yum >/dev/null 2>&1; then
    $SUDO yum install -y -q sysstat >/dev/null 2>&1 || true
  fi
fi
$SUDO systemctl enable --now sysstat sysstat-collect.timer 2>/dev/null || $SUDO systemctl enable --now sysstat 2>/dev/null || true

echo "=== 优化校验 ==="
sysctl net.core.default_qdisc net.ipv4.tcp_congestion_control net.core.rmem_max net.ipv4.tcp_fastopen
free -m | grep -E "Mem:|Swap:"
