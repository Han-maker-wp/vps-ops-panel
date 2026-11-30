@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not defined MONITOR_HTTP_PORT set MONITOR_HTTP_PORT=8080
if not defined MONITOR_DB set MONITOR_DB=%CD%\data\monitor.db
if not defined MONITOR_SSH_KEY set MONITOR_SSH_KEY=%CD%\data\ssh\id_ed25519
if not defined MONITOR_SSH_KNOWN_HOSTS set MONITOR_SSH_KNOWN_HOSTS=%CD%\data\ssh\known_hosts
set MONITOR_STATIC=%CD%
set MONITOR_AGENT_SCRIPT=%CD%\agent.py

where python >nul 2>nul
if errorlevel 1 (
  echo [ERROR] 未找到 python，请先安装 Python 3.8+ 并勾选 Add Python to PATH。
  echo         提示：如需完整 WebSSH 交互终端，推荐在 Windows 上使用 Docker Desktop 运行 docker compose up -d。
  pause
  exit /b 1
)

python server.py
pause
