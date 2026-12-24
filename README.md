# VPS Cluster Console — Google Material 3 & Apple Liquid Glass 双风格 VPS 运维监控中心

<p align="center">
  <img src="https://img.shields.io/badge/UI-Google%20M3%20%2B%20Apple%20Liquid%20Glass-007aff?style=flat-square" alt="Google M3 & Apple Liquid Glass">
  <img src="https://img.shields.io/badge/Python-3.6%2B%20Stdlib%20Only-34a853?style=flat-square&logo=python&logoColor=white" alt="Python Stdlib">
  <img src="https://img.shields.io/badge/Frontend-Zero%20CDN%20%7C%20xterm.js-4285f4?style=flat-square" alt="Zero CDN">
  <img src="https://img.shields.io/badge/Database-SQLite3%20WAL-9334e6?style=flat-square&logo=sqlite&logoColor=white" alt="SQLite3">
  <img src="https://img.shields.io/badge/Memory-~30MB%20Panel%20%7C%20~12MB%20Agent-fbbc04?style=flat-square" alt="Lightweight">
  <img src="https://img.shields.io/badge/License-MIT-34a853?style=flat-square" alt="MIT License">
</p>

> **Google Material 3 × Apple HIG Liquid Glass 双设计系统（4 套主题一键秒切，支持 `?style=apple&theme=dark` 直达） · 零第三方 Python 依赖 · 零外部 CDN · 常驻内存 ~30 MB · 10 秒开箱即用**

一个同时内置 **Google Cloud / Material Design 3** 与 **Apple macOS Sequoia / Liquid Glass** 双设计语言的个人多云 VPS 与代理集群运维控制台（设计规范见 [`DESIGN.md`](DESIGN.md)）：支持 **5 秒实时遥测**、**WebSSH 终端**、**动态增删 VPS 与一键接入脚本**、**六大常用网站出站实测与 AI 解锁检测**、**全代理节点真通道实测排行榜**、**动态 Clash/Base64 订阅中心**，以及 **RBAC 分级令牌权限管理（超级管理员 / 普通只读令牌）**。

<p align="center">
  <img src="docs/screenshots/01-dashboard-overview.png" alt="VPS Cluster Console — Google Material 3 浅色主面板总览" width="100%">
</p>

<details>
<summary><b>🍎 点击展开查看 Apple Liquid Glass 风格（浅色 &amp; 深空黑毛玻璃一键切换）与 Google 深色模式</b></summary>
<br>
<table>
  <tr>
    <td width="50%" align="center">
      <b> Apple Liquid Glass 浅色</b><br><br>
      <img src="docs/screenshots/09-apple-light.png" alt="Apple Liquid Glass 浅色模式">
    </td>
    <td width="50%" align="center">
      <b> Apple Liquid Glass 深空黑</b><br><br>
      <img src="docs/screenshots/10-apple-dark.png" alt="Apple Liquid Glass 深色模式">
    </td>
  </tr>
</table>
<br>
<p align="center">
  <b>🌙 Google Gemini 风格深色模式</b><br><br>
  <img src="docs/screenshots/08-dark-mode.png" alt="VPS Cluster Console — Google Material 3 深色模式" width="100%">
</p>
</details>

---

## 🖼 界面与功能预览

> 以下截图均由本地隔离演示环境生成（全部使用 RFC 5737 示例保留 IP 与模拟数据）。

### 1. 全代理节点真通道实测排行榜 & 六大网站出站解锁矩阵
<p align="center">
  <img src="docs/screenshots/02-leaderboard-sites.png" alt="全代理节点真通道实测排行榜与六站解锁矩阵" width="100%">
</p>

### 2. 内置交互式 WebSSH 终端（多节点秒切 + 运维快捷指令 + 全屏）
<p align="center">
  <img src="docs/screenshots/06-webssh-terminal.png" alt="WebSSH 交互终端" width="100%">
</p>

### 3. 动态管理控制台：VPS / 代理节点增删改 & RBAC 令牌权限管理
<table>
  <tr>
    <td width="50%" align="center">
      <b>🖥 动态 VPS 与代理管理（一键接入脚本 + SSH 指纹同步）</b><br><br>
      <img src="docs/screenshots/05-admin-nodes.png" alt="动态 VPS 与代理管理">
    </td>
    <td width="50%" align="center">
      <b>🔑 RBAC 令牌权限管理（超管 / 普通只读 / QR 扫码 / 秒级停用）</b><br><br>
      <img src="docs/screenshots/04-admin-rbac.png" alt="RBAC 令牌权限管理">
    </td>
  </tr>
</table>

### 4. 多维资源趋势图、实时访问审计与移动端完美适配
<table>
  <tr>
    <td width="72%" align="center" valign="top">
      <b>📈 7 天 / 24H / 1H 多维趋势曲线 + 代理/WebSSH 访问活动审计</b><br><br>
      <img src="docs/screenshots/03-charts-activity.png" alt="趋势图与历史访问活动审计">
    </td>
    <td width="28%" align="center" valign="top">
      <b>📱 手机端零溢出自适应</b><br><br>
      <img src="docs/screenshots/07-mobile-view.png" alt="手机端自适应预览">
    </td>
  </tr>
</table>

---

## ✨ 核心特性

- **⚡ 极致轻量与零外部依赖**
  - 服务端（`server.py`）与采集端（`agent.py`）均仅依赖 **Python 3 标准库**（采集端兼容 **Python 3.6+**，支持 Ubuntu / Debian / Alibaba Cloud Linux / CentOS / Rocky）。
  - 前端（`index.html`）内置纯 Canvas 图表与本地托管的 `xterm.js`（MIT），**完全不依赖任何外部 CDN**，国内与海外网络均可秒开。
  - 面板端常驻内存约 **30 MB**，被控机 Agent 常驻仅约 **12 MB**。
- **🖥 动态 VPS 与代理注册表（告别写死配置）**
  - 面板内直接**新增、编辑、停用、删除**任意 VPS 主机与代理端点；内置 **「代理节点预设」** 与 **「普通主机 / 仅 SSH 预设」**，纯 Linux 服务器也能统一纳管且绝不污染代理订阅。
  - 新增 VPS 后自动生成**一行式接入脚本**（`curl ... | sudo bash`），在目标机运行即可自动完成：安装 5s Agent + 注册 systemd 守护 + 授权 WebSSH 专用公钥 + 启用 `sysstat`。
- **>_ 内置交互式 WebSSH 终端（RFC 6455 原生实现）**
  - 基于原生 WebSocket + POSIX PTY + `xterm.js`，支持全屏、多节点秒切、常用运维快捷指令、独立 `ed25519` 密钥对、严格 `known_hosts` 校验（面板内一键 `ssh-keyscan`）、30 分钟空闲自动断开与完整审计日志。
- **🔑 RBAC 分级令牌权限管理**
  - **👑 超级管理员（`super_admin`）**：拥有完整监控、订阅导入、**WebSSH 终端操控**、**VPS/代理增删管理**、**令牌全生命周期管理（新增 / 停用 / 启用 / 升降权 / 删除 / QR 扫码登录）**与手动测速权限。
  - **👁 普通令牌（`viewer`）**：最小权限原则——**仅可查看面板与复制/扫码导入绑定自身令牌的订阅**，严禁访问 WebSSH 与后台管理接口（服务端强制返回 `HTTP 403`）；停用或删除后浏览器会话与客户端订阅**立即失效（`HTTP 401`）**，且绝不向普通令牌泄露超管令牌。
- **🚀 全代理节点真通道实测排行榜 & 动态订阅**
  - 粘贴 `vless://` / `hysteria2://` / `hy2://` / `trojan://` / `ss://` / `tuic://` 链接自动生成 Clash/Mihomo YAML 片段，实时合成 `/sub/clash` 与 `/sub/v2ray` 动态订阅，支持服务端离线生成 SVG 二维码（`qrencode`）。
  - 搭配可选的 `mihomo` 核心（按需拉起、测完即退出，**空闲 0 MB 内存**），定期通过每个代理真实通道测试 6 站联通率、吞吐带宽、净延迟与抖动并综合评分排行。
- **🌐 六大网站直测矩阵 & 历史访问活动审计**
  - 每 45 秒自动检测各主机对 **GitHub / Google / YouTube / X / ChatGPT / Gemini** 的 DNS/TCP/TLS/TTFB 耗时及 AI 区域解锁状态。
  - 实时采集 Xray / Hysteria2 / sing-box / WireGuard 活动日志与 WebSSH/管理操作审计，支持按节点、协议、域名搜索与高频排行筛选。

---

## 🚀 快速部署（三种极简方式任选）

### 方式一：本地电脑 10 秒运行（无需 Docker、无需 root、无需 pip）

适合直接在自己的 Linux / macOS / WSL / Windows 电脑上跑起来统一管理多台远程 VPS：

```bash
git clone https://github.com/Han-maker-wp/vps-ops-panel.git
cd vps-ops-panel

# Linux / macOS / WSL 一键启动（默认监听 8080，自动生成随机超管令牌与 WebSSH 密钥）
./start.sh
```

> **Windows 用户**：直接双击 `start.bat` 或在终端运行 `start.bat` 即可启动（注：Windows 原生 Python 缺少 POSIX PTY，如需完整交互式 WebSSH 终端，推荐使用下方 Docker Compose 或 WSL2）。

启动后终端会直接打印首次自动生成的**超级管理员登录链接**，复制打开即可：

```text
====================================================================
  OPS://VPS-CLUSTER Monitoring & WebSSH Control Plane Started!
  HTTP  Listen : http://0.0.0.0:8080
  SQLite DB    : ./data/monitor.db
  Super Admin  : http://127.0.0.1:8080/?token=<自动生成的随机令牌>
====================================================================
```

---

### 方式二：Docker Compose 一键启动（跨平台最省心，内置 WebSSH + QR + Mihomo）

```bash
git clone https://github.com/Han-maker-wp/vps-ops-panel.git
cd vps-ops-panel

# 可选：复制配置模板填写你的公网地址（如部署在公网 VPS 上，建议设置 MONITOR_PUBLIC_URL 或 MONITOR_PUBLIC_IP）
cp .env.example .env

# 构建并后台启动
docker compose up -d --build

# 查看首次自动生成的超级管理员登录链接
docker compose logs -f vps-ops-panel
```

- 数据持久化在 `./data`（SQLite 数据库）与 `./ssh`（WebSSH 密钥与 `known_hosts`）。
- 若只需纯主机监控 + WebSSH（无需代理节点测速），可在 `docker-compose.yml` 中将 `INSTALL_MIHOMO: "0"` 以加快构建速度。

---

### 方式三：Linux VPS 生产环境一行脚本部署（systemd 开机自启）

在任意一台空闲 Linux VPS（Ubuntu / Debian / CentOS / Rocky / Alibaba Cloud Linux）上执行：

```bash
# 基础版（默认监听 8080，自动部署面板 + 本机 5s 监控 Agent + WebSSH 密钥）
curl -fsSL https://raw.githubusercontent.com/Han-maker-wp/vps-ops-panel/main/install.sh | sudo bash

# 完整版（同时安装 mihomo 二进制，开启代理节点真通道实测排行榜）
curl -fsSL https://raw.githubusercontent.com/Han-maker-wp/vps-ops-panel/main/install.sh | sudo bash -s -- --port 8080 --with-mihomo
```

常用参数说明：
- `--port 8080`：指定 HTTP 端口（若使用 Nginx/Caddy 反代并配 HTTPS，建议监听 `8080` 并加上 `--public-url https://ops.example.com`）。
- `--domain <域名> --https-port 8443 --tls-cert <证书> --tls-key <私钥>`：直接开启内置 HTTPS 监听。
- `--uninstall`：卸载 systemd 服务与程序目录。

---

## 🧩 添加你的第一台远程 VPS（1 分钟完成）

1. 使用超级管理员链接登录面板，点击顶部 **`⚙ 管理控制台`** → **`+ 新增 VPS 节点`**。
2. 选择 **`⚡ 代理节点预设`** 或 **`🖥 普通主机 / 仅SSH预设`**，填入节点 ID、显示名称、公网 IP 与 SSH 用户名/端口并保存。
3. 弹窗会自动给出一条专属的**一键接入命令**，复制到目标 VPS 上执行：
   ```bash
   curl -fsSL "https://你的面板地址/api/admin/install-agent.sh?node=<id>&token=<token>" | sudo bash
   ```
4. 5 秒后目标机卡片自动亮灯上线；点击卡片上的 **`>_ 终端`**（首次连接前可点管理台的「同步 SSH 指纹」）即可直接在浏览器里 SSH 操控目标主机！

---

## 🔐 RBAC 令牌权限矩阵

在 **`⚙ 管理控制台 → 🔑 令牌权限管理 (RBAC)`** 中可手动签发、停用、启用、升降权或删除令牌：

| 权限项 | 👑 超级管理员 (`super_admin`) | 👁 普通令牌 (`viewer`) |
| :--- | :---: | :---: |
| 实时监控 / 趋势图 / 六站矩阵 / 排行榜 / 访问活动 | ✅ | ✅ |
| 查看、复制、扫码导入节点与专属动态订阅 | ✅ | ✅（仅绑定自身令牌） |
| **WebSSH 交互终端** (`/ws/ssh`) | ✅ | ❌ 隐藏 UI + 服务端 `403` |
| **管理控制台** (增删 VPS / 代理 / 令牌) | ✅ | ❌ 隐藏 UI + 服务端 `403` |
| **手动触发全节点测速** (`/api/benchmark/run`) | ✅ | ❌ 隐藏 UI + 服务端 `403` |

---

## 🛠 配套工具：通用 VPS 网络一键优化脚本

仓库附带了完全通用的 Linux 内核网络优化脚本 [`scripts/optimize_network.sh`](scripts/optimize_network.sh)，适用于代理节点或普通高延迟跨境 VPS：
- 开启 `BBR` 拥塞控制 + 持久化 `fq` 队列
- 调优默认路由 `initcwnd 30 / initrwnd 30`
- 扩容 TCP/UDP 套接字缓冲至 25 MB（大幅提升 QUIC / Hysteria2 吞吐）
- 自动限制 `journald` 日志体积、补齐 1 GB Swap、启用 `sysstat`

```bash
sudo bash scripts/optimize_network.sh
```

---

## ⚠️ 生产安全建议

1. **强烈建议启用 HTTPS**：公网部署时请通过 Nginx / Caddy / Cloudflare Tunnel 反向代理到本面板（记得开启 WebSocket 透传以支持 `/ws/ssh`），或通过 `--tls-cert` / `--tls-key` 开启内置 HTTPS。
2. **保护超级管理员令牌**：日常仅需看监控或客户端订阅时，请新建 **`viewer` 普通令牌**使用，避免在代理客户端配置文件中存放超管令牌。
3. **仅在可信环境托管面板**：面板持有被控机的专用 WebSSH 私钥（`chmod 600`），请务必保管好面板宿主机安全并开启防火墙最小端口暴露。

---

## 📄 开源协议与致谢

- 本项目基于 [MIT License](LICENSE) 开源。
- 网页终端组件基于 MIT 协议的 [`@xterm/xterm`](https://github.com/xtermjs/xterm.js) 与 `@xterm/addon-fit` 本地离线托管。
- 可选代理通道测速功能支持调用 [`MetaCubeX/mihomo`](https://github.com/MetaCubeX/mihomo)。
