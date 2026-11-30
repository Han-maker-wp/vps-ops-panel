#!/usr/bin/env bash
# OPS://VPS-CLUSTER Linux VPS 一键生产部署脚本
# 用法:
#   curl -fsSL https://raw.githubusercontent.com/Han-maker-wp/vps-ops-panel/main/install.sh | sudo bash
#   curl -fsSL https://raw.githubusercontent.com/Han-maker-wp/vps-ops-panel/main/install.sh | sudo bash -s -- --port 8080 --with-mihomo
#   sudo bash install.sh --uninstall
set -euo pipefail

REPO="${VPS_OPS_REPO:-Han-maker-wp/vps-ops-panel}"
BRANCH="${VPS_OPS_BRANCH:-main}"
RAW_BASE="https://raw.githubusercontent.com/${REPO}/${BRANCH}"
INSTALL_DIR="/opt/vps-monitor"
DATA_DIR="/var/lib/vps-monitor"
SSH_DIR="/etc/vps-monitor-ssh"
ENV_FILE="/etc/vps-monitor.env"

HTTP_PORT="8080"
HTTPS_PORT="0"
PUBLIC_URL=""
PUBLIC_DOMAIN=""
PUBLIC_IP=""
TLS_CERT=""
TLS_KEY=""
SSH_USER="${SUDO_USER:-root}"
WITH_MIHOMO="0"
UNINSTALL="0"

while [ $# -gt 0 ]; do
  case "$1" in
    --port) HTTP_PORT="$2"; shift 2 ;;
    --https-port) HTTPS_PORT="$2"; shift 2 ;;
    --domain) PUBLIC_DOMAIN="$2"; shift 2 ;;
    --public-url) PUBLIC_URL="$2"; shift 2 ;;
    --public-ip) PUBLIC_IP="$2"; shift 2 ;;
    --tls-cert) TLS_CERT="$2"; shift 2 ;;
    --tls-key) TLS_KEY="$2"; shift 2 ;;
    --ssh-user) SSH_USER="$2"; shift 2 ;;
    --with-mihomo) WITH_MIHOMO="1"; shift ;;
    --uninstall) UNINSTALL="1"; shift ;;
    -h|--help)
      cat <<'HELP'
OPS://VPS-CLUSTER 一键部署脚本参数:
  --port <PORT>          HTTP 监听端口 (默认: 8080)
  --public-url <URL>     反代后的公网完整地址 (如 https://ops.example.com)
  --public-ip <IP>       手动指定公网 IP (默认自动探测)
  --domain <DOMAIN>      启用内置 HTTPS 时的域名
  --https-port <PORT>    内置 HTTPS 端口 (需配合 --tls-cert 与 --tls-key)
  --tls-cert <PATH>      TLS 证书链路径 (fullchain.pem)
  --tls-key <PATH>       TLS 私钥路径 (privkey.pem)
  --ssh-user <USER>      本机 WebSSH 登录用户名 (默认当前 sudo 用户或 root)
  --with-mihomo          额外下载 mihomo 二进制以开启全代理节点真通道测速排行
  --uninstall            卸载服务与程序文件 (保留 SQLite 数据目录供手动清理)
HELP
      exit 0
      ;;
    *) echo "[WARN] 忽略未知参数: $1"; shift ;;
  esac
done

SUDO=""
if [ "$(id -u)" -ne 0 ]; then
  SUDO="sudo"
fi

if [ "$UNINSTALL" = "1" ]; then
  echo "[*] 正在卸载 OPS://VPS-CLUSTER..."
  $SUDO systemctl disable --now vps-monitor.service vps-monitor-agent.service 2>/dev/null || true
  $SUDO rm -f /etc/systemd/system/vps-monitor.service /etc/systemd/system/vps-monitor-agent.service
  $SUDO systemctl daemon-reload
  $SUDO rm -rf "$INSTALL_DIR" /etc/vps-monitor-agent.env /usr/local/bin/mihomo-probe
  echo "[OK] 服务已停止并移除。如需彻底删除数据与密钥，请手动执行："
  echo "     sudo rm -rf $DATA_DIR $SSH_DIR $ENV_FILE"
  exit 0
fi

echo "================================================================"
echo "  OPS://VPS-CLUSTER 极客运维与代理监控面板 — 一键安装程序"
echo "================================================================"

echo "[1/6] 检查并安装基础依赖 (python3 / curl / openssh / qrencode / sysstat)..."
if command -v apt-get >/dev/null 2>&1; then
  DEBIAN_FRONTEND=noninteractive $SUDO apt-get update -qq
  DEBIAN_FRONTEND=noninteractive $SUDO apt-get install -y -qq python3 curl ca-certificates openssh-client qrencode sysstat gzip >/dev/null || true
  [ -f /etc/default/sysstat ] && $SUDO sed -i 's/ENABLED="false"/ENABLED="true"/' /etc/default/sysstat
  $SUDO systemctl enable --now sysstat sysstat-collect.timer 2>/dev/null || true
elif command -v dnf >/dev/null 2>&1; then
  $SUDO dnf install -y -q python3 curl ca-certificates openssh-clients qrencode sysstat gzip >/dev/null 2>&1 || true
  $SUDO systemctl enable --now sysstat sysstat-collect.timer 2>/dev/null || true
elif command -v yum >/dev/null 2>&1; then
  $SUDO yum install -y -q python3 curl ca-certificates openssh-clients sysstat gzip >/dev/null 2>&1 || true
  $SUDO systemctl enable --now sysstat 2>/dev/null || true
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "[ERROR] 未检测到 python3，请先安装 Python 3.7+ 后重试。"
  exit 1
fi

echo "[2/6] 部署面板程序与本地静态资源到 $INSTALL_DIR..."
$SUDO mkdir -p "$INSTALL_DIR/static" "$DATA_DIR" "$SSH_DIR"
$SUDO chmod 700 "$SSH_DIR"

SCRIPT_DIR=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi

if [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/server.py" ] && [ -f "$SCRIPT_DIR/index.html" ]; then
  echo "  -> 使用本地仓库源码安装 ($SCRIPT_DIR)"
  $SUDO cp -f "$SCRIPT_DIR/server.py" "$SCRIPT_DIR/agent.py" "$SCRIPT_DIR/index.html" "$INSTALL_DIR/"
  $SUDO cp -f "$SCRIPT_DIR/static/"* "$INSTALL_DIR/static/"
else
  echo "  -> 从 GitHub (${REPO}@${BRANCH}) 拉取程序文件..."
  for f in server.py agent.py index.html static/xterm.js static/xterm.css static/addon-fit.js; do
    curl -fsSL "${RAW_BASE}/${f}" | $SUDO tee "${INSTALL_DIR}/${f}" >/dev/null
  done
fi
$SUDO chmod 755 "$INSTALL_DIR/server.py" "$INSTALL_DIR/agent.py"
$SUDO chmod 644 "$INSTALL_DIR/index.html" "$INSTALL_DIR/static/"*

if [ "$WITH_MIHOMO" = "1" ] && [ ! -f /usr/local/bin/mihomo-probe ]; then
  echo "[2.5/6] 安装 mihomo-probe 用于全代理节点真通道测速..."
  ARCH=$(uname -m)
  case "$ARCH" in
    x86_64|amd64) M_ARCH="linux-amd64-compatible" ;;
    aarch64|arm64) M_ARCH="linux-arm64" ;;
    *) M_ARCH="" ;;
  esac
  if [ -n "$M_ARCH" ]; then
    VER=$(curl -fsSL https://api.github.com/repos/MetaCubeX/mihomo/releases/latest \
      | python3 -c "import sys,json; print(json.load(sys.stdin).get('tag_name',''))" 2>/dev/null || true)
    if [ -n "$VER" ]; then
      curl -fsSL "https://github.com/MetaCubeX/mihomo/releases/download/${VER}/mihomo-${M_ARCH}-${VER}.gz" \
        | gzip -dc | $SUDO tee /usr/local/bin/mihomo-probe >/dev/null
      $SUDO chmod 755 /usr/local/bin/mihomo-probe
      echo "  -> 已安装 mihomo-probe (${VER}, ${M_ARCH})"
    else
      echo "  -> [WARN] 获取 mihomo 最新版本失败，可稍后手动放置到 /usr/local/bin/mihomo-probe"
    fi
  fi
fi

echo "[3/6] 生成安全令牌与专用 WebSSH 密钥对..."
if [ -z "$PUBLIC_IP" ]; then
  PUBLIC_IP=$(curl -4 -fsSL --max-time 4 https://api.ipify.org 2>/dev/null || curl -4 -fsSL --max-time 4 https://ifconfig.me 2>/dev/null || hostname -I | awk '{print $1}')
fi

if [ -f "$ENV_FILE" ]; then
  echo "  -> 检测到已有 $ENV_FILE，保留原有令牌配置"
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  PANEL_TOKEN="${MONITOR_PANEL_TOKEN:-}"
  AGENT_TOKEN="${MONITOR_AGENT_TOKEN:-}"
else
  PANEL_TOKEN=$(python3 -c "import secrets; print(secrets.token_urlsafe(18))")
  AGENT_TOKEN=$(python3 -c "import secrets; print(secrets.token_urlsafe(24))")
  $SUDO tee "$ENV_FILE" >/dev/null <<EOF
MONITOR_DB=${DATA_DIR}/monitor.db
MONITOR_STATIC=${INSTALL_DIR}
MONITOR_AGENT_SCRIPT=${INSTALL_DIR}/agent.py
MONITOR_SSH_KEY=${SSH_DIR}/id_ed25519
MONITOR_SSH_KNOWN_HOSTS=${SSH_DIR}/known_hosts
MONITOR_HTTP_PORT=${HTTP_PORT}
MONITOR_HTTPS_PORT=${HTTPS_PORT}
MONITOR_TLS_CERT=${TLS_CERT}
MONITOR_TLS_KEY=${TLS_KEY}
MONITOR_PUBLIC_URL=${PUBLIC_URL}
MONITOR_PUBLIC_DOMAIN=${PUBLIC_DOMAIN}
MONITOR_PUBLIC_IP=${PUBLIC_IP}
MONITOR_PANEL_TOKEN=${PANEL_TOKEN}
MONITOR_AGENT_TOKEN=${AGENT_TOKEN}
MONITOR_SEED_LOCAL_HOST=1
MONITOR_HOST_NODE_ID=host1
MONITOR_HOST_NAME=$(hostname) (Panel Host)
MONITOR_HOST_SSH_USER=${SSH_USER}
MONITOR_HOST_SERVICES=vps-monitor,sshd
EOF
  $SUDO chmod 600 "$ENV_FILE"
fi

if [ ! -f "$SSH_DIR/id_ed25519" ]; then
  $SUDO ssh-keygen -t ed25519 -N "" -C "vps-ops-panel-webssh" -f "$SSH_DIR/id_ed25519" >/dev/null
  $SUDO chmod 600 "$SSH_DIR/id_ed25519"
  $SUDO chmod 644 "$SSH_DIR/id_ed25519.pub"
fi

# 授权本机 WebSSH 登录 & 同步本机指纹
PUB_KEY=$($SUDO cat "$SSH_DIR/id_ed25519.pub")
SSH_HOME=$(eval echo "~${SSH_USER}")
if [ -d "$SSH_HOME" ] && [ -n "$PUB_KEY" ]; then
  $SUDO mkdir -p "$SSH_HOME/.ssh"
  $SUDO chmod 700 "$SSH_HOME/.ssh"
  if ! $SUDO grep -Fq "$PUB_KEY" "$SSH_HOME/.ssh/authorized_keys" 2>/dev/null; then
    echo "$PUB_KEY" | $SUDO tee -a "$SSH_HOME/.ssh/authorized_keys" >/dev/null
  fi
  $SUDO chmod 600 "$SSH_HOME/.ssh/authorized_keys"
  $SUDO chown -R "${SSH_USER}:${SSH_USER}" "$SSH_HOME/.ssh" 2>/dev/null || true
fi
$SUDO ssh-keyscan -T 5 -H 127.0.0.1 2>/dev/null | $SUDO tee -a "$SSH_DIR/known_hosts" >/dev/null || true
$SUDO chmod 644 "$SSH_DIR/known_hosts" 2>/dev/null || true

echo "[4/6] 注册 systemd 面板服务 (vps-monitor.service)..."
$SUDO tee /etc/systemd/system/vps-monitor.service >/dev/null <<EOF
[Unit]
Description=OPS://VPS-CLUSTER Monitoring & WebSSH Control Plane
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
EnvironmentFile=${ENV_FILE}
ExecStart=/usr/bin/python3 ${INSTALL_DIR}/server.py
Restart=always
RestartSec=3
MemoryMax=256M

[Install]
WantedBy=multi-user.target
EOF

echo "[5/6] 注册本机 5 秒采集 Agent (vps-monitor-agent.service)..."
$SUDO tee /etc/vps-monitor-agent.env >/dev/null <<EOF
MONITOR_NODE_ID=host1
MONITOR_NODE_NAME=$(hostname) (Panel Host)
MONITOR_PROVIDER=VPS / Local
MONITOR_REGION=
MONITOR_PUBLIC_IP=${PUBLIC_IP}
MONITOR_ROLE=Panel Host
MONITOR_SERVER_URL=http://127.0.0.1:${HTTP_PORT}/api/report
MONITOR_AGENT_TOKEN=${AGENT_TOKEN}
MONITOR_INTERVAL=5
MONITOR_SITE_PROBE_INTERVAL=45
MONITOR_SERVICES=vps-monitor,sshd
EOF
$SUDO chmod 600 /etc/vps-monitor-agent.env

$SUDO tee /etc/systemd/system/vps-monitor-agent.service >/dev/null <<EOF
[Unit]
Description=VPS & Proxy Telemetry Push Agent
After=network-online.target vps-monitor.service
Wants=network-online.target

[Service]
Type=simple
EnvironmentFile=/etc/vps-monitor-agent.env
ExecStart=/usr/bin/python3 ${INSTALL_DIR}/agent.py
Restart=always
RestartSec=5
MemoryMax=64M

[Install]
WantedBy=multi-user.target
EOF

echo "[6/6] 启动服务并校验健康状态..."
$SUDO systemctl daemon-reload
$SUDO systemctl enable --now vps-monitor.service vps-monitor-agent.service
$SUDO systemctl restart vps-monitor.service vps-monitor-agent.service
sleep 2

HEALTH=$(curl -fsSL "http://127.0.0.1:${HTTP_PORT}/healthz" 2>/dev/null || echo "FAILED")
ACCESS_BASE="${PUBLIC_URL:-http://${PUBLIC_IP}:${HTTP_PORT}}"
[ "$HTTP_PORT" = "80" ] && [ -z "$PUBLIC_URL" ] && ACCESS_BASE="http://${PUBLIC_IP}"

echo ""
echo "================================================================"
echo "  ✅ OPS://VPS-CLUSTER 部署完成！"
echo "  服务状态 : vps-monitor=$(systemctl is-active vps-monitor.service) | agent=$(systemctl is-active vps-monitor-agent.service)"
echo "  健康检查 : ${HEALTH}"
echo "  访问地址 : ${ACCESS_BASE}/?token=${PANEL_TOKEN}"
echo "  超管令牌 : ${PANEL_TOKEN}"
echo "================================================================"
echo "  下一步："
echo "  1. 在防火墙 / 安全组放行 TCP ${HTTP_PORT}（或使用 Nginx/Caddy 反代到 127.0.0.1:${HTTP_PORT} 并启用 HTTPS）"
echo "  2. 浏览器打开上方链接，点击「⚙ 管理控制台 → + 新增 VPS 节点」"
echo "  3. 复制自动生成的一键脚本，在任意其他 VPS 上运行，5 秒即可亮灯上线 + WebSSH 直连！"
echo ""
