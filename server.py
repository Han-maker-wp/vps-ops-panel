#!/usr/bin/env python3
"""
OPS://VPS-CLUSTER — Lightweight Self-Hosted VPS & Proxy Operations Panel (Python 3 stdlib + SQLite3).
Features:
- Zero third-party Python dependencies & zero runtime CDNs (<35MB RSS idle).
- Dynamic SQLite Node & Proxy Registry (Add / Edit / Enable / Disable / Delete VPS & Proxy endpoints via UI).
- Role-Based Access Control (RBAC) Token Manager:
    * super_admin: Full dashboard + WebSSH Terminal + VPS/Proxy CRUD + Token Management + Benchmark trigger.
    * viewer:      Dashboard telemetry + 6-site matrix + Leaderboard + Node Import/Subscriptions (own token only).
- 5-second live telemetry ingestion & 7-day trend history.
- Optional real proxy-tunnel end-to-end Leaderboard via ephemeral mihomo binary (0MB idle RAM).
- Native RFC 6455 WebSocket + POSIX PTY WebSSH Terminal (dedicated keypair, strict known_hosts, idle timeout, audit).
- Dynamic Clash YAML & Base64 universal subscription generation + 1-click Agent Onboarding Script.
- Runs effortlessly on a Linux VPS (HTTP/HTTPS), Docker Compose, or locally on macOS/Linux/Windows.
"""
import base64
import concurrent.futures
import datetime
import hashlib
import hmac
import http.cookies
import json
import os
import re
import secrets
import select
import shutil
import signal
import socket
import sqlite3
import ssl
import struct
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    import fcntl
    import pty
    import termios
    HAS_PTY = True
except ImportError:
    HAS_PTY = False

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

DB_PATH = os.environ.get("MONITOR_DB", os.path.join(BASE_DIR, "data", "monitor.db"))
STATIC_DIR = os.environ.get("MONITOR_STATIC", BASE_DIR)
ACME_WEBROOT = os.environ.get("MONITOR_ACME_WEBROOT", "/var/www/acme")
AGENT_SCRIPT_PATH = os.environ.get("MONITOR_AGENT_SCRIPT", os.path.join(BASE_DIR, "agent.py"))
AGENT_TOKEN = os.environ.get("MONITOR_AGENT_TOKEN", "").strip()
PANEL_TOKEN = os.environ.get("MONITOR_PANEL_TOKEN", "").strip()

BIND_HOST = os.environ.get("MONITOR_BIND", "0.0.0.0")
HTTP_PORT = int(os.environ.get("MONITOR_HTTP_PORT", "8080"))
HTTPS_PORT = int(os.environ.get("MONITOR_HTTPS_PORT", "0"))
TLS_CERT = os.environ.get("MONITOR_TLS_CERT", "")
TLS_KEY = os.environ.get("MONITOR_TLS_KEY", "")

PUBLIC_PANEL_URL = os.environ.get("MONITOR_PUBLIC_URL", "").strip().rstrip("/")
PUBLIC_PANEL_DOMAIN = os.environ.get("MONITOR_PUBLIC_DOMAIN", "").strip()
PUBLIC_PANEL_IP = os.environ.get("MONITOR_PUBLIC_IP", "").strip()

MIHOMO_BIN = os.environ.get("MONITOR_MIHOMO_BIN", "/usr/local/bin/mihomo-probe")
BENCH_INTERVAL = int(os.environ.get("MONITOR_BENCH_INTERVAL", "300"))
SSH_DIR_DEFAULT = os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), "ssh")
SSH_KEY_PATH = os.environ.get("MONITOR_SSH_KEY", os.path.join(SSH_DIR_DEFAULT, "id_ed25519"))
SSH_PUB_PATH = os.environ.get("MONITOR_SSH_PUB", SSH_KEY_PATH + ".pub")
SSH_KNOWN_HOSTS = os.environ.get("MONITOR_SSH_KNOWN_HOSTS", os.path.join(os.path.dirname(SSH_KEY_PATH), "known_hosts"))
MAX_SSH_SESSIONS = int(os.environ.get("MONITOR_MAX_SSH_SESSIONS", "6"))
SSH_IDLE_TIMEOUT = int(os.environ.get("MONITOR_SSH_IDLE_TIMEOUT", "1800"))

SEED_LOCAL_HOST = os.environ.get("MONITOR_SEED_LOCAL_HOST", "0").strip() in ("1", "true", "yes")
HOST_NODE_ID = os.environ.get("MONITOR_HOST_NODE_ID", "host1").strip()
HOST_NODE_NAME = os.environ.get("MONITOR_HOST_NAME", f"{socket.gethostname()} (Panel Host)").strip()
HOST_PROVIDER = os.environ.get("MONITOR_HOST_PROVIDER", "VPS / Local").strip()
HOST_REGION = os.environ.get("MONITOR_HOST_REGION", "").strip()
HOST_SSH_USER = os.environ.get("MONITOR_HOST_SSH_USER", os.environ.get("USER", "root")).strip() or "root"
HOST_SSH_PORT = int(os.environ.get("MONITOR_HOST_SSH_PORT", "22"))
HOST_SERVICES = os.environ.get("MONITOR_HOST_SERVICES", "vps-monitor,sshd").strip()

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
SITE_ORDER = ["github", "google", "youtube", "x", "chatgpt", "gemini"]
PALETTE = [
    "#10b981", "#22d3ee", "#6366f1", "#c084fc", "#f59e0b",
    "#ec4899", "#14b8a6", "#3b82f6", "#f97316", "#84cc16", "#a78bfa", "#38bdf8",
]

BENCH_SITES = [
    ("github",  "https://github.com",                     (200, 301, 302)),
    ("google",  "https://www.google.com/generate_204",    (200, 204)),
    ("youtube", "https://www.youtube.com/generate_204",   (200, 204)),
    ("x",       "https://x.com",                          (200, 301, 302, 400)),
    ("chatgpt", "https://chatgpt.com/cdn-cgi/trace",      (200,)),
    ("gemini",  "https://gemini.google.com/app",          (200, 302)),
]

DB_LOCK = threading.Lock()
BENCH_LOCK = threading.Lock()
_ssh_lock = threading.Lock()
_ssh_active = 0
_https_active = False
_bench_state = {"running": False, "last_ts": 0, "last_duration_s": 0.0, "last_error": ""}
_last_sample_ts = {}
_last_site_hist_ts = {}


def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=15, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=15000;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


@contextmanager
def db_conn():
    with DB_LOCK:
        conn = get_db()
        try:
            yield conn
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise
        finally:
            conn.close()


def _pick_color(idx):
    return PALETTE[idx % len(PALETTE)]


def _fmt_port_url(scheme, host, port):
    default_p = 443 if scheme == "https" else 80
    if int(port) == default_p:
        return f"{scheme}://{host}"
    return f"{scheme}://{host}:{int(port)}"


def resolve_base_urls(req_headers=None):
    """Resolve primary & HTTP-fallback base URLs cleanly for VPS, Docker, reverse proxy, or local laptop runs."""
    http_host = PUBLIC_PANEL_IP or ""
    if not http_host and req_headers:
        raw_host = (req_headers.get("X-Forwarded-Host") or req_headers.get("Host") or "").strip()
        if raw_host:
            http_host = raw_host
    if not http_host:
        http_host = f"127.0.0.1:{HTTP_PORT}"

    if ":" in http_host and not http_host.endswith("]"):
        http_base = f"http://{http_host}"
    else:
        http_base = _fmt_port_url("http", http_host, HTTP_PORT)

    if PUBLIC_PANEL_URL:
        return PUBLIC_PANEL_URL, http_base

    if _https_active and PUBLIC_PANEL_DOMAIN and HTTPS_PORT > 0:
        https_base = _fmt_port_url("https", PUBLIC_PANEL_DOMAIN, HTTPS_PORT)
        return https_base, http_base

    if req_headers:
        xfp = (req_headers.get("X-Forwarded-Proto") or "").strip().lower()
        raw_host = (req_headers.get("X-Forwarded-Host") or req_headers.get("Host") or "").strip()
        if raw_host:
            scheme = xfp if xfp in ("http", "https") else ("https" if _https_active and str(HTTPS_PORT) in raw_host else "http")
            primary = f"{scheme}://{raw_host}"
            return primary, http_base

    return http_base, http_base


def ensure_ssh_keypair():
    """Auto-generate a dedicated ed25519 WebSSH keypair on first run if missing."""
    if os.path.isfile(SSH_KEY_PATH):
        return
    if not shutil.which("ssh-keygen"):
        return
    try:
        ssh_dir = os.path.dirname(os.path.abspath(SSH_KEY_PATH))
        os.makedirs(ssh_dir, exist_ok=True)
        try:
            os.chmod(ssh_dir, 0o700)
        except Exception:
            pass
        subprocess.run(
            ["ssh-keygen", "-t", "ed25519", "-N", "", "-C", "vps-ops-panel-webssh", "-f", SSH_KEY_PATH],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=10,
        )
        try:
            os.chmod(SSH_KEY_PATH, 0o600)
            os.chmod(SSH_PUB_PATH, 0o644)
        except Exception:
            pass
        print(f"[ssh] Generated dedicated WebSSH keypair at {SSH_KEY_PATH}", flush=True)
    except Exception as e:
        print(f"[ssh] Auto keygen skipped: {e}", flush=True)


_YAML_SAFE_RE = re.compile(r"^[A-Za-z0-9._/@+\-\u4e00-\u9fff() ]+$")
_YAML_RESERVED = {"true", "false", "null", "yes", "no", "on", "off", "~"}
_AUTO_CLASH_SCHEMES = ("vless://", "hysteria2://", "hy2://", "trojan://", "ss://", "tuic://")


def _yaml_scalar(val):
    s = str(val if val is not None else "")
    if not s:
        return '""'
    if (
        s != s.strip()
        or s.lower() in _YAML_RESERVED
        or not _YAML_SAFE_RE.match(s)
        or s.startswith("-")
        or s.startswith("?")
    ):
        return json.dumps(s, ensure_ascii=False)
    try:
        float(s)
        return json.dumps(s, ensure_ascii=False)
    except ValueError:
        pass
    return s


def _b64_decode_text(s):
    s = (s or "").strip()
    if not s:
        return ""
    s += "=" * (-len(s) % 4)
    try:
        return base64.urlsafe_b64decode(s.encode("ascii")).decode("utf-8")
    except Exception:
        return base64.b64decode(s.encode("ascii")).decode("utf-8")


def _split_host_port(hostport, default_port=443):
    hp = (hostport or "").strip()
    if hp.startswith("["):
        end = hp.find("]")
        if end != -1:
            host = hp[1:end]
            rest = hp[end + 1:]
            port = int(rest[1:]) if rest.startswith(":") and rest[1:].isdigit() else default_port
            return host, port
    if ":" in hp:
        host, pstr = hp.rsplit(":", 1)
        if pstr.isdigit():
            return host, int(pstr)
    return hp, default_port


def _sync_clash_snippet_name(snippet, name):
    """Ensure the top-level proxy name inside a Clash YAML snippet matches the managed proxy name."""
    raw_lines = [l.rstrip() for l in (snippet or "").splitlines() if l.strip()]
    if not raw_lines:
        return ""
    if raw_lines[0].strip() == "proxies:":
        raw_lines = raw_lines[1:]
    if not raw_lines:
        return ""

    # Normalize common leading indentation so snippets copied from full configs remain valid YAML
    first_indent = len(raw_lines[0]) - len(raw_lines[0].lstrip(" "))
    if first_indent > 0 and all(len(l) - len(l.lstrip(" ")) >= first_indent for l in raw_lines):
        raw_lines = [l[first_indent:] for l in raw_lines]

    safe_name = _yaml_scalar(name)
    first = raw_lines[0]

    # Single-line flow style: - {name: foo, type: ...} or {name: foo, ...}
    flow_m = re.match(r"^(\s*(?:-\s+)?\{)(.*)(\}\s*)$", first)
    if flow_m:
        prefix, inner, suffix = flow_m.groups()
        if not prefix.lstrip().startswith("-"):
            prefix = "- " + prefix.lstrip()
        name_pat = r'(\bname\s*:\s*)(?:"(?:\\.|[^"])*"|\'(?:\'\'|[^\'])*\'|[^,}]+)'
        if re.search(name_pat, inner):
            inner = re.sub(name_pat, lambda m: m.group(1) + safe_name, inner, count=1)
        else:
            inner = f"name: {safe_name}, " + inner.lstrip()
        raw_lines[0] = f"{prefix}{inner}{suffix}"
        return "\n".join(raw_lines)

    # Standard block style: ensure list item prefix and sync first top-level name: field
    if not first.startswith("- "):
        if re.match(r"^name\s*:", first):
            raw_lines[0] = f"- name: {safe_name}"
            for i in range(1, len(raw_lines)):
                raw_lines[i] = "  " + raw_lines[i]
            return "\n".join(raw_lines)
        raw_lines = [f"- name: {safe_name}"] + ["  " + l for l in raw_lines]
        return "\n".join(raw_lines)

    for i, line in enumerate(raw_lines):
        if i == 0 and re.match(r"^-\s+name\s*:", line):
            raw_lines[i] = f"- name: {safe_name}"
            return "\n".join(raw_lines)
        if i > 0 and re.match(r"^  name\s*:", line):
            raw_lines[i] = f"  name: {safe_name}"
            return "\n".join(raw_lines)

    # List item without a name field (e.g. "- type: vless\n  server: ...")
    raw_lines[0] = "  " + first[2:]
    raw_lines.insert(0, f"- name: {safe_name}")
    return "\n".join(raw_lines)


def uri_to_clash_snippet(name, uri):
    """Auto-generate a Clash/Mihomo YAML proxy snippet from vless/hysteria2/hy2/trojan/ss/tuic URI."""
    uri = (uri or "").strip()
    if not uri:
        return ""
    safe_name = _yaml_scalar(name)
    try:
        lower_uri = uri.lower()
        if lower_uri.startswith("ss://"):
            body = uri[5:].split("#", 1)[0]
            body, _, _query = body.partition("?")
            if "@" in body:
                userinfo, hostport = body.rsplit("@", 1)
                if ":" in userinfo:
                    method, pw = urllib.parse.unquote(userinfo).split(":", 1)
                else:
                    dec = _b64_decode_text(userinfo)
                    if ":" not in dec:
                        return ""
                    method, pw = dec.split(":", 1)
            else:
                dec = _b64_decode_text(body)
                if "@" not in dec:
                    return ""
                userinfo, hostport = dec.rsplit("@", 1)
                if ":" not in userinfo:
                    return ""
                method, pw = userinfo.split(":", 1)
            host, port = _split_host_port(hostport, 8388)
            if not host or not method:
                return ""
            return "\n".join([
                f"- name: {safe_name}",
                "  type: ss",
                f"  server: {_yaml_scalar(host)}",
                f"  port: {port}",
                f"  cipher: {_yaml_scalar(method)}",
                f"  password: {json.dumps(pw, ensure_ascii=False)}",
                "  udp: true",
            ])

        p = urllib.parse.urlparse(uri)
        scheme = (p.scheme or "").lower()
        qs = {k: v[0] for k, v in urllib.parse.parse_qs(p.query).items()}
        host = p.hostname or ""
        port = p.port or 443
        if not host:
            return ""

        if scheme in ("hysteria2", "hy2"):
            pw = urllib.parse.unquote(p.username or "")
            if p.password is not None:
                pw = f"{pw}:{urllib.parse.unquote(p.password)}"
            sni = qs.get("sni") or host
            insec = qs.get("insecure", qs.get("allowInsecure", "0")).lower() in ("1", "true")
            lines = [
                f"- name: {safe_name}",
                "  type: hysteria2",
                f"  server: {_yaml_scalar(host)}",
                f"  port: {port}",
                f"  password: {json.dumps(pw, ensure_ascii=False)}",
                f"  sni: {_yaml_scalar(sni)}",
                f"  skip-cert-verify: {'true' if insec else 'false'}",
                "  up: 100 Mbps",
                "  down: 500 Mbps",
            ]
            if qs.get("obfs") and qs["obfs"].lower() != "none":
                lines.append(f"  obfs: {_yaml_scalar(qs['obfs'])}")
                if qs.get("obfs-password"):
                    lines.append(f"  obfs-password: {json.dumps(qs['obfs-password'], ensure_ascii=False)}")
            if qs.get("pinSHA256"):
                lines.append(f"  fingerprint: {_yaml_scalar(qs['pinSHA256'])}")
            if qs.get("alpn"):
                alpn_list = ", ".join(_yaml_scalar(x.strip()) for x in qs["alpn"].split(",") if x.strip())
                if alpn_list:
                    lines.append(f"  alpn: [{alpn_list}]")
            return "\n".join(lines)

        if scheme == "vless":
            uuid = urllib.parse.unquote(p.username or "")
            sec = (qs.get("security") or "tls").lower()
            sni = qs.get("sni") or host
            fp = qs.get("fp", "chrome")
            flow = qs.get("flow", "")
            net = qs.get("type", "tcp")
            insec = qs.get("allowInsecure", qs.get("insecure", "0")).lower() in ("1", "true")
            lines = [
                f"- name: {safe_name}",
                "  type: vless",
                f"  server: {_yaml_scalar(host)}",
                f"  port: {port}",
                f"  uuid: {_yaml_scalar(uuid)}",
                f"  network: {_yaml_scalar(net)}",
                "  udp: true",
                "  tfo: true",
                f"  tls: {'true' if sec in ('tls', 'reality') else 'false'}",
            ]
            if sec in ("tls", "reality"):
                lines.append(f"  servername: {_yaml_scalar(sni)}")
                lines.append(f"  client-fingerprint: {_yaml_scalar(fp)}")
                if insec:
                    lines.append("  skip-cert-verify: true")
            if flow:
                lines.append(f"  flow: {_yaml_scalar(flow)}")
            if qs.get("alpn"):
                alpn_list = ", ".join(_yaml_scalar(x.strip()) for x in qs["alpn"].split(",") if x.strip())
                if alpn_list:
                    lines.append(f"  alpn: [{alpn_list}]")
            if sec == "reality":
                lines.append("  reality-opts:")
                lines.append(f"    public-key: {_yaml_scalar(qs.get('pbk', ''))}")
                if qs.get("sid"):
                    lines.append(f"    short-id: {_yaml_scalar(qs['sid'])}")
            if net == "ws":
                lines.append("  ws-opts:")
                lines.append(f"    path: {_yaml_scalar(qs.get('path', '/'))}")
                if qs.get("host"):
                    lines.append("    headers:")
                    lines.append(f"      Host: {_yaml_scalar(qs['host'])}")
            elif net == "grpc":
                lines.append("  grpc-opts:")
                lines.append(f"    grpc-service-name: {_yaml_scalar(qs.get('serviceName', ''))}")
            return "\n".join(lines)

        if scheme == "trojan":
            pw = urllib.parse.unquote(p.username or "")
            if p.password is not None:
                pw = f"{pw}:{urllib.parse.unquote(p.password)}"
            sni = qs.get("sni") or qs.get("peer") or host
            insec = qs.get("allowInsecure", qs.get("insecure", "0")).lower() in ("1", "true")
            net = qs.get("type", "tcp")
            lines = [
                f"- name: {safe_name}",
                "  type: trojan",
                f"  server: {_yaml_scalar(host)}",
                f"  port: {port}",
                f"  password: {json.dumps(pw, ensure_ascii=False)}",
                "  udp: true",
                f"  sni: {_yaml_scalar(sni)}",
                f"  skip-cert-verify: {'true' if insec else 'false'}",
            ]
            if qs.get("fp"):
                lines.append(f"  client-fingerprint: {_yaml_scalar(qs['fp'])}")
            if qs.get("alpn"):
                alpn_list = ", ".join(_yaml_scalar(x.strip()) for x in qs["alpn"].split(",") if x.strip())
                if alpn_list:
                    lines.append(f"  alpn: [{alpn_list}]")
            if net and net != "tcp":
                lines.append(f"  network: {_yaml_scalar(net)}")
                if net == "ws":
                    lines.append("  ws-opts:")
                    lines.append(f"    path: {_yaml_scalar(qs.get('path', '/'))}")
                    if qs.get("host"):
                        lines.append("    headers:")
                        lines.append(f"      Host: {_yaml_scalar(qs['host'])}")
                elif net == "grpc":
                    lines.append("  grpc-opts:")
                    lines.append(f"    grpc-service-name: {_yaml_scalar(qs.get('serviceName', ''))}")
            return "\n".join(lines)

        if scheme == "tuic":
            uuid = urllib.parse.unquote(p.username or "")
            pw = urllib.parse.unquote(p.password or "")
            sni = qs.get("sni") or host
            cc = qs.get("congestion_control", "bbr")
            urm = qs.get("udp_relay_mode", "native")
            insec = qs.get("allow_insecure", qs.get("insecure", "0")).lower() in ("1", "true")
            lines = [
                f"- name: {safe_name}",
                "  type: tuic",
                f"  server: {_yaml_scalar(host)}",
                f"  port: {port}",
                f"  uuid: {_yaml_scalar(uuid)}",
                f"  password: {json.dumps(pw, ensure_ascii=False)}",
                f"  sni: {_yaml_scalar(sni)}",
                f"  congestion-controller: {_yaml_scalar(cc)}",
                f"  udp-relay-mode: {_yaml_scalar(urm)}",
                "  reduce-rtt: true",
                f"  skip-cert-verify: {'true' if insec else 'false'}",
            ]
            if qs.get("alpn"):
                alpn_list = ", ".join(_yaml_scalar(x.strip()) for x in qs["alpn"].split(",") if x.strip())
                if alpn_list:
                    lines.append(f"  alpn: [{alpn_list}]")
            return "\n".join(lines)
    except Exception:
        pass
    return ""


def init_db():
    global AGENT_TOKEN, PANEL_TOKEN
    os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
    ensure_ssh_keypair()
    now = int(time.time())
    boot_root_token = None

    with db_conn() as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS settings (
            k TEXT PRIMARY KEY,
            v TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS tokens (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            token TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'viewer',
            enabled INTEGER NOT NULL DEFAULT 1,
            protected INTEGER NOT NULL DEFAULT 0,
            created_at INTEGER NOT NULL,
            expires_at INTEGER,
            last_used_at INTEGER,
            use_count INTEGER NOT NULL DEFAULT 0,
            note TEXT DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS managed_nodes (
            node_id TEXT PRIMARY KEY,
            node_name TEXT NOT NULL,
            provider TEXT NOT NULL DEFAULT 'VPS',
            region TEXT NOT NULL DEFAULT '',
            public_ip TEXT NOT NULL,
            ssh_host TEXT NOT NULL,
            ssh_user TEXT NOT NULL DEFAULT 'root',
            ssh_port INTEGER NOT NULL DEFAULT 22,
            tcp_probe_port INTEGER NOT NULL DEFAULT 22,
            tls_sni TEXT DEFAULT '',
            role TEXT DEFAULT 'Managed Host',
            services TEXT DEFAULT '',
            is_panel_host INTEGER NOT NULL DEFAULT 0,
            enabled INTEGER NOT NULL DEFAULT 1,
            sort_order INTEGER NOT NULL DEFAULT 100,
            color TEXT DEFAULT '',
            created_at INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS managed_proxies (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            node_id TEXT NOT NULL,
            name TEXT UNIQUE NOT NULL,
            proto TEXT NOT NULL,
            port TEXT NOT NULL,
            uri TEXT NOT NULL,
            clash_snippet TEXT DEFAULT '',
            note TEXT DEFAULT '',
            benchmark_enabled INTEGER NOT NULL DEFAULT 1,
            enabled INTEGER NOT NULL DEFAULT 1,
            sort_order INTEGER NOT NULL DEFAULT 100
        );

        CREATE TABLE IF NOT EXISTS nodes (
            node_id TEXT PRIMARY KEY,
            node_name TEXT,
            provider TEXT,
            region TEXT,
            public_ip TEXT,
            role TEXT,
            last_seen INTEGER,
            payload_json TEXT
        );

        CREATE TABLE IF NOT EXISTS samples (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            node_id TEXT NOT NULL,
            ts INTEGER NOT NULL,
            cpu_pct REAL,
            mem_pct REAL,
            mem_used_mb REAL,
            swap_pct REAL,
            disk_pct REAL,
            io_tps REAL,
            rx_kbps REAL,
            tx_kbps REAL,
            google_ms REAL,
            cf_ms REAL,
            github_ms REAL,
            dns_ms REAL,
            proxy_ok INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_samples_node_ts ON samples(node_id, ts);
        CREATE INDEX IF NOT EXISTS idx_samples_ts ON samples(ts);

        CREATE TABLE IF NOT EXISTS daily_7d (
            node_id TEXT NOT NULL,
            day TEXT NOT NULL,
            cpu_avg REAL,
            cpu_peak REAL,
            mem_avg_pct REAL,
            mem_peak_pct REAL,
            mem_used_mb REAL,
            swap_mb REAL,
            rx_mb REAL,
            tx_mb REAL,
            disk_used_gb REAL,
            disk_total_gb REAL,
            io_tps REAL,
            source TEXT,
            PRIMARY KEY (node_id, day)
        );

        CREATE TABLE IF NOT EXISTS endpoint_probes (
            node_id TEXT PRIMARY KEY,
            ts INTEGER,
            tcp_ok INTEGER,
            tcp_ms REAL,
            tls_days_left REAL,
            tls_subject TEXT,
            protocols TEXT
        );

        CREATE TABLE IF NOT EXISTS probe_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            node_id TEXT NOT NULL,
            ts INTEGER NOT NULL,
            tcp_ok INTEGER,
            tcp_ms REAL
        );
        CREATE INDEX IF NOT EXISTS idx_probe_hist_ts ON probe_history(node_id, ts);

        CREATE TABLE IF NOT EXISTS site_probes (
            node_id TEXT NOT NULL,
            site_key TEXT NOT NULL,
            ts INTEGER,
            ok INTEGER,
            code INTEGER,
            ttfb_ms REAL,
            dns_ms REAL,
            tcp_ms REAL,
            tls_ms REAL,
            status TEXT,
            extra_json TEXT,
            PRIMARY KEY (node_id, site_key)
        );

        CREATE TABLE IF NOT EXISTS site_probe_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            node_id TEXT NOT NULL,
            site_key TEXT NOT NULL,
            ts INTEGER NOT NULL,
            ok INTEGER,
            ttfb_ms REAL
        );
        CREATE INDEX IF NOT EXISTS idx_sph_ts ON site_probe_history(node_id, site_key, ts);

        CREATE TABLE IF NOT EXISTS activity_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts INTEGER NOT NULL,
            node_id TEXT NOT NULL,
            proto TEXT,
            target TEXT,
            port INTEGER,
            client_ip TEXT,
            action TEXT,
            detail TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_act_ts ON activity_logs(ts DESC);
        CREATE INDEX IF NOT EXISTS idx_act_node_ts ON activity_logs(node_id, ts DESC);
        CREATE INDEX IF NOT EXISTS idx_act_target ON activity_logs(target);

        CREATE TABLE IF NOT EXISTS node_benchmarks (
            proxy_name TEXT PRIMARY KEY,
            host_node_id TEXT NOT NULL,
            proto TEXT,
            port TEXT,
            ts INTEGER,
            ok INTEGER,
            delay_avg_ms REAL,
            delay_min_ms REAL,
            jitter_ms REAL,
            net_latency_ms REAL,
            speed_mbps REAL,
            sites_ok INTEGER,
            sites_total INTEGER,
            sites_json TEXT,
            score REAL,
            mode TEXT
        );

        CREATE TABLE IF NOT EXISTS node_benchmark_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            proxy_name TEXT NOT NULL,
            ts INTEGER NOT NULL,
            ok INTEGER,
            delay_avg_ms REAL,
            speed_mbps REAL,
            score REAL
        );
        CREATE INDEX IF NOT EXISTS idx_nbh_ts ON node_benchmark_history(proxy_name, ts);
        """)

        # 1) Persist or auto-generate AGENT_TOKEN
        if not AGENT_TOKEN:
            srow = conn.execute("SELECT v FROM settings WHERE k='agent_token'").fetchone()
            if srow:
                AGENT_TOKEN = srow["v"]
            else:
                AGENT_TOKEN = secrets.token_urlsafe(24)
                conn.execute("INSERT OR REPLACE INTO settings(k, v) VALUES ('agent_token', ?)", (AGENT_TOKEN,))
        else:
            conn.execute("INSERT OR REPLACE INTO settings(k, v) VALUES ('agent_token', ?)", (AGENT_TOKEN,))

        # 2) Ensure at least one protected super_admin token exists
        if PANEL_TOKEN:
            ex = conn.execute("SELECT id FROM tokens WHERE token=?", (PANEL_TOKEN,)).fetchone()
            if not ex:
                conn.execute("""
                    INSERT INTO tokens(token, name, role, enabled, protected, created_at, note)
                    VALUES (?, '主超级管理员 (Root)', 'super_admin', 1, 1, ?, '系统初始超级管理员令牌，拥有终端与全部管理权限')
                """, (PANEL_TOKEN, now))
            boot_root_token = PANEL_TOKEN
        else:
            existing_root = conn.execute("SELECT token FROM tokens WHERE role='super_admin' AND enabled=1 ORDER BY protected DESC, id ASC LIMIT 1").fetchone()
            if existing_root:
                boot_root_token = existing_root["token"]
            else:
                boot_root_token = secrets.token_urlsafe(18)
                conn.execute("""
                    INSERT INTO tokens(token, name, role, enabled, protected, created_at, note)
                    VALUES (?, '主超级管理员 (Root)', 'super_admin', 1, 1, ?, '首次启动自动生成的超级管理员令牌')
                """, (boot_root_token, now))

        # 3) Optionally seed the local panel host node on first boot (enabled by install.sh)
        if SEED_LOCAL_HOST and conn.execute("SELECT COUNT(*) FROM managed_nodes").fetchone()[0] == 0:
            host_ip = PUBLIC_PANEL_IP or "127.0.0.1"
            conn.execute("""
                INSERT INTO managed_nodes(
                    node_id, node_name, provider, region, public_ip, ssh_host, ssh_user, ssh_port,
                    tcp_probe_port, tls_sni, role, services, is_panel_host, enabled, sort_order, color, created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,1,1,10,'#10b981',?)
            """, (
                HOST_NODE_ID, HOST_NODE_NAME, HOST_PROVIDER, HOST_REGION, host_ip,
                "127.0.0.1", HOST_SSH_USER, HOST_SSH_PORT, HOST_SSH_PORT,
                PUBLIC_PANEL_DOMAIN, "Panel Host", HOST_SERVICES, now,
            ))

        conn.commit()

    return boot_root_token


def record_audit(node_id, proto, target, port, client_ip, action, detail):
    try:
        with db_conn() as conn:
            conn.execute(
                "INSERT INTO activity_logs(ts, node_id, proto, target, port, client_ip, action, detail) VALUES (?,?,?,?,?,?,?,?)",
                (int(time.time()), node_id, proto[:40], target[:180], int(port or 0), client_ip[:64], action[:32], detail[:160]),
            )
            conn.commit()
    except Exception:
        pass


def verify_token_db(tok_val):
    if not tok_val:
        return None
    now = int(time.time())
    with db_conn() as conn:
        rows = conn.execute("SELECT * FROM tokens WHERE enabled=1").fetchall()
        matched = None
        for r in rows:
            if hmac.compare_digest(r["token"], tok_val):
                if r["expires_at"] is not None and r["expires_at"] <= now:
                    continue
                matched = dict(r)
                conn.execute(
                    "UPDATE tokens SET last_used_at=?, use_count=use_count+1 WHERE id=?",
                    (now, r["id"]),
                )
                conn.commit()
                break
    return matched


def get_managed_nodes(only_enabled=True):
    with db_conn() as conn:
        q = "SELECT * FROM managed_nodes" + (" WHERE enabled=1" if only_enabled else "") + " ORDER BY sort_order ASC, created_at ASC"
        rows = [dict(r) for r in conn.execute(q).fetchall()]
    return rows


def get_managed_proxies(only_enabled=True):
    with db_conn() as conn:
        q = "SELECT * FROM managed_proxies" + (" WHERE enabled=1" if only_enabled else "") + " ORDER BY sort_order ASC, id ASC"
        rows = [dict(r) for r in conn.execute(q).fetchall()]
    return rows


def check_tcp(ip, port, timeout=3.0):
    t0 = time.monotonic()
    try:
        with socket.create_connection((ip, int(port)), timeout=timeout):
            return 1, round((time.monotonic() - t0) * 1000.0, 1)
    except Exception:
        return 0, None


def check_tls_cert(ip, port, sni, timeout=4.0):
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((ip, int(port)), timeout=timeout) as sock:
            with ctx.wrap_socket(sock, server_hostname=sni) as ssock:
                cert = ssock.getpeercert()
                not_after = cert.get("notAfter")
                dt = datetime.datetime.strptime(not_after, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=datetime.timezone.utc)
                days_left = round((dt - datetime.datetime.now(datetime.timezone.utc)).total_seconds() / 86400.0, 1)
                cn = ""
                for tup in cert.get("subject", ()):
                    for k, v in tup:
                        if k == "commonName":
                            cn = v
                return days_left, cn
    except Exception:
        return None, ""


def active_prober_loop():
    while True:
        now = int(time.time())
        mnodes = get_managed_nodes(only_enabled=True)
        mproxies = get_managed_proxies(only_enabled=True)
        p_by_node = {}
        for p in mproxies:
            p_by_node.setdefault(p["node_id"], []).append(f"{p['proto']} :{p['port']}")
        rows = []
        for n in mnodes:
            nid = n["node_id"]
            ip = n["public_ip"]
            port = n["tcp_probe_port"] or 22
            ok, ms = check_tcp(ip, port)
            tls_days, tls_subj = (None, "")
            if ok and n.get("tls_sni"):
                tls_days, tls_subj = check_tls_cert(ip, port, n["tls_sni"])
            protos_str = " / ".join(p_by_node.get(nid, [])) or n.get("role", "")
            rows.append((nid, now, ok, ms, tls_days, tls_subj, protos_str))
        try:
            with db_conn() as conn:
                for r in rows:
                    conn.execute("""
                        INSERT INTO endpoint_probes(node_id, ts, tcp_ok, tcp_ms, tls_days_left, tls_subject, protocols)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(node_id) DO UPDATE SET
                            ts=excluded.ts, tcp_ok=excluded.tcp_ok, tcp_ms=excluded.tcp_ms,
                            tls_days_left=COALESCE(excluded.tls_days_left, endpoint_probes.tls_days_left),
                            tls_subject=CASE WHEN excluded.tls_subject != '' THEN excluded.tls_subject ELSE endpoint_probes.tls_subject END,
                            protocols=excluded.protocols
                    """, r)
                    conn.execute(
                        "INSERT INTO probe_history(node_id, ts, tcp_ok, tcp_ms) VALUES (?, ?, ?, ?)",
                        (r[0], r[1], r[2], r[3]),
                    )
                conn.execute("DELETE FROM samples WHERE ts < ?", (now - 3 * 86400,))
                conn.execute("DELETE FROM probe_history WHERE ts < ?", (now - 7 * 86400,))
                conn.execute("DELETE FROM site_probe_history WHERE ts < ?", (now - 7 * 86400,))
                conn.execute("DELETE FROM node_benchmark_history WHERE ts < ?", (now - 7 * 86400,))
                conn.execute("DELETE FROM activity_logs WHERE ts < ?", (now - 8 * 86400,))
                conn.execute("""
                    DELETE FROM activity_logs WHERE id NOT IN (
                        SELECT id FROM activity_logs ORDER BY ts DESC, id DESC LIMIT 15000
                    )
                """)
                conn.commit()
        except Exception as e:
            print(f"[prober] db error: {e}", flush=True)
        time.sleep(60)


def _compute_node_score(ok, sites_ok, speed_mbps, net_lat_ms, jitter_ms, host_payload):
    if not ok:
        return 0.0
    s_avail = 15.0 + 20.0 * (min(6, max(0, sites_ok)) / 6.0)
    sp = max(0.0, float(speed_mbps or 0.0))
    s_speed = min(30.0, 30.0 * ((sp / 180.0) ** 0.55)) if sp > 0 else 0.0
    lat = float(net_lat_ms if net_lat_ms is not None else 250.0)
    jit = float(jitter_ms if jitter_ms is not None else 40.0)
    s_lat = max(0.0, min(18.0, 18.0 - max(0.0, lat - 45.0) * 0.075))
    s_jit = max(0.0, min(7.0, 7.0 - max(0.0, jit - 5.0) * 0.14))
    s_host = 6.0
    if host_payload:
        cpu = float(host_payload.get("cpu", {}).get("busy_pct") or 0.0)
        mem = float(host_payload.get("memory", {}).get("used_pct") or 0.0)
        tun = host_payload.get("tuning", {})
        s_host = 4.0
        if tun.get("cc") == "bbr":
            s_host += 1.5
        if tun.get("qdisc") == "fq":
            s_host += 1.5
        if cpu < 30:
            s_host += 1.5
        if mem < 75:
            s_host += 1.5
    return round(min(100.0, s_avail + s_speed + s_lat + s_jit + s_host), 1)


def _indent_clash_snippet(snippet):
    lines = [l.rstrip() for l in (snippet or "").splitlines() if l.strip()]
    if not lines:
        return ""
    if lines[0].strip() == "proxies:":
        lines = lines[1:]
    if not lines:
        return ""
    first_indent = len(lines[0]) - len(lines[0].lstrip(" "))
    if first_indent > 0 and all(len(l) - len(l.lstrip(" ")) >= first_indent for l in lines):
        lines = [l[first_indent:] for l in lines]
    if lines[0].startswith("- "):
        return "\n".join("  " + l for l in lines)
    return "\n".join("  " + (("- " + l) if i == 0 else ("  " + l)) for i, l in enumerate(lines))


def build_dynamic_clash_yaml():
    enabled_nodes = {n["node_id"] for n in get_managed_nodes(only_enabled=True)}
    proxies = [
        p for p in get_managed_proxies(only_enabled=True)
        if p["node_id"] in enabled_nodes and (p.get("clash_snippet") or "").strip()
    ]
    blocks = []
    all_names = []
    hy2_names = []
    tcp_names = []
    for p in proxies:
        synced = _sync_clash_snippet_name(p["clash_snippet"], p["name"])
        blk = _indent_clash_snippet(synced)
        if not blk:
            continue
        blocks.append(blk)
        all_names.append(p["name"])
        if "hy2" in p["proto"].lower() or "hysteria" in p["proto"].lower():
            hy2_names.append(p["name"])
        else:
            tcp_names.append(p["name"])

    def yaml_list(items):
        return "\n".join(f"      - {_yaml_scalar(x)}" for x in items) if items else "      - DIRECT"

    parts = [
        "# Dynamic Clash / Mihomo Config (OPS://VPS-CLUSTER)",
        "mixed-port: 7890",
        "allow-lan: false",
        "mode: rule",
        "log-level: warning",
        "ipv6: false",
        "unified-delay: true",
        "tcp-concurrent: true",
        "keep-alive-interval: 15",
        "",
        "proxies:",
        "\n\n".join(blocks) if blocks else "  []",
        "",
        "proxy-groups:",
        "  - name: 节点选择",
        "    type: select",
        "    proxies:",
        "      - 极速优选 (Hy2)",
        "      - 稳定故障转移 (TCP)",
        "      - 全节点自动测速",
        yaml_list(all_names),
        "      - DIRECT",
        "",
        "  - name: 极速优选 (Hy2)",
        "    type: url-test",
        "    proxies:",
        yaml_list(hy2_names or all_names),
        "    url: http://www.gstatic.com/generate_204",
        "    interval: 180",
        "    tolerance: 30",
        "",
        "  - name: 稳定故障转移 (TCP)",
        "    type: fallback",
        "    proxies:",
        yaml_list(tcp_names or all_names),
        "    url: http://www.gstatic.com/generate_204",
        "    interval: 120",
        "",
        "  - name: 全节点自动测速",
        "    type: url-test",
        "    proxies:",
        yaml_list(all_names),
        "    url: http://www.gstatic.com/generate_204",
        "    interval: 180",
        "    tolerance: 40",
        "",
        "rules:",
        "  - GEOIP,LAN,DIRECT,no-resolve",
        "  - GEOSITE,cn,DIRECT",
        "  - GEOIP,CN,DIRECT",
        "  - MATCH,节点选择",
        "",
    ]
    return "\n".join(parts)


def _build_probe_clash_yaml():
    enabled_nodes = {n["node_id"] for n in get_managed_nodes(only_enabled=True)}
    proxies = [
        p for p in get_managed_proxies(only_enabled=True)
        if p["node_id"] in enabled_nodes and p.get("benchmark_enabled") and (p.get("clash_snippet") or "").strip()
    ]
    if not proxies:
        return None, []
    blocks = [_indent_clash_snippet(_sync_clash_snippet_name(p["clash_snippet"], p["name"])) for p in proxies]
    header = (
        "mixed-port: 17998\n"
        "external-controller: 127.0.0.1:19198\n"
        "allow-lan: false\n"
        "mode: global\n"
        "log-level: silent\n"
        "ipv6: false\n"
        "unified-delay: true\n"
        "proxies:\n"
    )
    out_path = os.path.join(os.environ.get("TMPDIR", "/tmp"), "vps_monitor_mihomo_probe.yaml")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(blocks) + "\n")
    return out_path, proxies


def _probe_site_via_proxy(site_key, url, ok_codes):
    cmd = [
        "curl", "-sS", "-o", "/dev/null", "-x", "http://127.0.0.1:17998",
        "--max-time", "6", "-A", UA,
        "-w", "%{http_code} %{time_starttransfer}", url,
    ]
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=7)
        p = (r.stdout or "").strip().split()
        if len(p) == 2:
            code = int(p[0])
            ttfb = round(float(p[1]) * 1000.0, 1)
            return site_key, {"ok": code in ok_codes, "code": code, "ttfb_ms": ttfb if code > 0 else None}
    except Exception:
        pass
    return site_key, {"ok": False, "code": 0, "ttfb_ms": None}


def run_proxy_benchmark_sweep():
    if not BENCH_LOCK.acquire(blocking=False):
        return False
    _bench_state["running"] = True
    _bench_state["last_error"] = ""
    t_start = time.monotonic()
    proc = None
    try:
        now = int(time.time())
        mnodes = get_managed_nodes(only_enabled=True)
        enabled_node_ids = {n["node_id"] for n in mnodes}
        panel_host_ids = {n["node_id"] for n in mnodes if n.get("is_panel_host")}

        with db_conn() as conn:
            host_map = {r["node_id"]: json.loads(r["payload_json"]) for r in conn.execute("SELECT node_id, payload_json FROM nodes").fetchall()}
            ep_rtt = {r["node_id"]: (r["tcp_ms"] or 0.0) for r in conn.execute("SELECT node_id, tcp_ms FROM endpoint_probes").fetchall()}
            host_sites = {}
            for r in conn.execute("SELECT * FROM site_probes").fetchall():
                host_sites.setdefault(r["node_id"], {})[r["site_key"]] = dict(r)

        results = []
        active_proxy_names = set()
        cfg_path, proxy_list = _build_probe_clash_yaml()
        mihomo_dir = os.path.join(os.environ.get("TMPDIR", "/tmp"), "vps_monitor_mihomo_dir")
        if os.path.isfile(MIHOMO_BIN) and cfg_path and proxy_list:
            os.makedirs(mihomo_dir, exist_ok=True)
            proc = subprocess.Popen(
                [MIHOMO_BIN, "-d", mihomo_dir, "-f", cfg_path],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            ready = False
            for _ in range(25):
                try:
                    with urllib.request.urlopen("http://127.0.0.1:19198/version", timeout=1) as r:
                        if r.status == 200:
                            ready = True
                            break
                except Exception:
                    time.sleep(0.25)

            if ready:
                for ep in proxy_list:
                    pname = ep["name"]
                    hid = ep["node_id"]
                    active_proxy_names.add(pname)
                    delays = []
                    for _ in range(3):
                        u = f"http://127.0.0.1:19198/proxies/{urllib.parse.quote(pname, safe='')}/delay?timeout=5000&url=http://www.gstatic.com/generate_204"
                        try:
                            with urllib.request.urlopen(u, timeout=6) as r:
                                d = json.loads(r.read()).get("delay")
                                if d and d > 0:
                                    delays.append(float(d))
                        except Exception:
                            pass

                    ok = 1 if delays else 0
                    delay_min = round(min(delays), 1) if delays else None
                    delay_avg = round(sum(delays) / len(delays), 1) if delays else None
                    jitter = round(max(delays) - min(delays), 1) if len(delays) >= 2 else (0.0 if delays else None)

                    sites_res = {}
                    speed_mbps = None
                    if ok:
                        req = urllib.request.Request(
                            "http://127.0.0.1:19198/proxies/GLOBAL",
                            data=json.dumps({"name": pname}).encode(),
                            method="PUT",
                            headers={"Content-Type": "application/json"},
                        )
                        urllib.request.urlopen(req, timeout=3).read()

                        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                            futs = [pool.submit(_probe_site_via_proxy, sk, su, sc) for sk, su, sc in BENCH_SITES]
                            for fut in concurrent.futures.as_completed(futs):
                                sk, sv = fut.result()
                                sites_res[sk] = sv

                        try:
                            sp = subprocess.run(
                                ["curl", "-sS", "-o", "/dev/null", "-x", "http://127.0.0.1:17998",
                                 "--max-time", "10", "-w", "%{http_code} %{speed_download}",
                                 "https://speed.cloudflare.com/__down?bytes=5000000"],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=11,
                            )
                            parts = (sp.stdout or "").strip().split()
                            if len(parts) == 2 and parts[0] == "200":
                                speed_mbps = round(float(parts[1]) * 8.0 / 1_000_000.0, 1)
                        except Exception:
                            pass

                    sites_ok = sum(1 for v in sites_res.values() if v.get("ok"))
                    inter_rtt = 0.0 if hid in panel_host_ids else ep_rtt.get(hid, 0.0)
                    proto_overhead = max(1.0, (delay_avg or 0.0) - inter_rtt) if delay_avg is not None else None
                    hs_vals = [v["ttfb_ms"] for v in host_sites.get(hid, {}).values() if v.get("ok") and v.get("ttfb_ms") is not None]
                    host_avg_6 = (sum(hs_vals) / len(hs_vals)) if hs_vals else 100.0
                    net_lat = round(host_avg_6 + proto_overhead, 1) if proto_overhead is not None else None
                    score = _compute_node_score(ok, sites_ok, speed_mbps, net_lat, jitter, host_map.get(hid))
                    results.append((
                        pname, hid, ep["proto"], ep["port"], now, ok,
                        delay_avg, delay_min, jitter, net_lat, speed_mbps,
                        sites_ok, 6, json.dumps(sites_res), score, "proxy_tunnel",
                    ))

        wg_proxies = [
            p for p in get_managed_proxies(only_enabled=True)
            if p["node_id"] in enabled_node_ids and "wireguard" in p["proto"].lower()
        ]
        wg_hosts_seen = set()
        for wp in wg_proxies:
            hid = wp["node_id"]
            if hid in wg_hosts_seen or hid not in host_map:
                continue
            wg_hosts_seen.add(hid)
            wg_host = host_map[hid]
            bname = f"{hid.upper()}-WG"
            active_proxy_names.add(bname)
            wg_sites_raw = host_sites.get(hid, {})
            wg_sites = {
                sk: {
                    "ok": bool(wg_sites_raw[sk]["ok"]),
                    "code": wg_sites_raw[sk]["code"],
                    "ttfb_ms": wg_sites_raw[sk]["ttfb_ms"],
                }
                for sk in SITE_ORDER if sk in wg_sites_raw
            }
            wg_ok_cnt = sum(1 for v in wg_sites.values() if v.get("ok"))
            wg_svcs = wg_host.get("services", {}).get("units", [])
            wg_up = 1 if any("wg" in u.get("name", "") and u.get("status") == "active" for u in wg_svcs) else 0
            wg_speed = wg_host.get("probes", {}).get("direct_speed_mbps") or 65.0
            wg_vals = [v["ttfb_ms"] for v in wg_sites.values() if v.get("ok") and v.get("ttfb_ms") is not None]
            wg_avg_6 = (sum(wg_vals) / len(wg_vals)) if wg_vals else 100.0
            wg_lat = round(wg_avg_6 + 4.0, 1)
            wg_score = _compute_node_score(wg_up, wg_ok_cnt, wg_speed, wg_lat, 4.0, wg_host)
            results.append((
                bname, hid, "WireGuard", wp["port"], now, wg_up,
                wg_lat, wg_lat, 4.0, wg_lat, wg_speed,
                wg_ok_cnt, 6, json.dumps(wg_sites), wg_score, "wg_host_bench",
            ))

        with db_conn() as conn:
            for r in results:
                conn.execute("""
                    INSERT INTO node_benchmarks(
                        proxy_name, host_node_id, proto, port, ts, ok,
                        delay_avg_ms, delay_min_ms, jitter_ms, net_latency_ms, speed_mbps,
                        sites_ok, sites_total, sites_json, score, mode
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(proxy_name) DO UPDATE SET
                        host_node_id=excluded.host_node_id, proto=excluded.proto, port=excluded.port,
                        ts=excluded.ts, ok=excluded.ok, delay_avg_ms=excluded.delay_avg_ms,
                        delay_min_ms=excluded.delay_min_ms, jitter_ms=excluded.jitter_ms,
                        net_latency_ms=excluded.net_latency_ms, speed_mbps=excluded.speed_mbps,
                        sites_ok=excluded.sites_ok, sites_total=excluded.sites_total,
                        sites_json=excluded.sites_json, score=excluded.score, mode=excluded.mode
                """, r)
                conn.execute(
                    "INSERT INTO node_benchmark_history(proxy_name, ts, ok, delay_avg_ms, speed_mbps, score) VALUES (?,?,?,?,?,?)",
                    (r[0], r[4], r[5], r[6], r[10], r[14]),
                )
            if active_proxy_names:
                ph = ",".join("?" for _ in active_proxy_names)
                conn.execute(f"DELETE FROM node_benchmarks WHERE proxy_name NOT IN ({ph})", tuple(active_proxy_names))
            else:
                conn.execute("DELETE FROM node_benchmarks")
            conn.commit()
        _bench_state["last_ts"] = now
        _bench_state["last_duration_s"] = round(time.monotonic() - t_start, 1)
        return True
    except Exception as e:
        _bench_state["last_error"] = str(e)
        print(f"[benchmark] error: {e}", flush=True)
        return False
    finally:
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        _bench_state["running"] = False
        BENCH_LOCK.release()


def benchmark_scheduler_loop():
    time.sleep(6)
    while True:
        run_proxy_benchmark_sweep()
        time.sleep(BENCH_INTERVAL)


def update_today_rollup(conn, payload):
    node_id = payload["node_id"]
    day = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    day_start = int(datetime.datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=datetime.timezone.utc).timestamp())
    row = conn.execute("""
        SELECT COUNT(*) as cnt,
               AVG(cpu_pct) as cpu_avg, MAX(cpu_pct) as cpu_peak,
               AVG(mem_pct) as mem_avg, MAX(mem_pct) as mem_peak,
               AVG(mem_used_mb) as mem_mb, AVG(io_tps) as io_tps,
               AVG(rx_kbps) as rx_avg, AVG(tx_kbps) as tx_avg,
               MIN(ts) as min_ts, MAX(ts) as max_ts
        FROM samples WHERE node_id=? AND ts >= ?
    """, (node_id, day_start)).fetchone()
    if not row or row["cnt"] < 2:
        return
    existing = conn.execute("SELECT rx_mb, tx_mb FROM daily_7d WHERE node_id=? AND day=?", (node_id, day)).fetchone()
    span_sec = max(row["max_ts"] - row["min_ts"], 30)
    live_rx_mb = round((row["rx_avg"] or 0.0) * span_sec / 1024.0, 2)
    live_tx_mb = round((row["tx_avg"] or 0.0) * span_sec / 1024.0, 2)
    rx_mb = max(live_rx_mb, existing["rx_mb"] or 0.0) if existing else live_rx_mb
    tx_mb = max(live_tx_mb, existing["tx_mb"] or 0.0) if existing else live_tx_mb
    mem = payload.get("memory", {})
    disk = payload.get("disk", {})
    conn.execute("""
        INSERT INTO daily_7d(node_id, day, cpu_avg, cpu_peak, mem_avg_pct, mem_peak_pct, mem_used_mb, swap_mb,
                             rx_mb, tx_mb, disk_used_gb, disk_total_gb, io_tps, source)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'live')
        ON CONFLICT(node_id, day) DO UPDATE SET
            cpu_avg=round(excluded.cpu_avg, 2),
            cpu_peak=MAX(COALESCE(daily_7d.cpu_peak, 0), round(excluded.cpu_peak, 2)),
            mem_avg_pct=round(excluded.mem_avg_pct, 2),
            mem_peak_pct=MAX(COALESCE(daily_7d.mem_peak_pct, 0), round(excluded.mem_peak_pct, 2)),
            mem_used_mb=round(excluded.mem_used_mb, 1),
            swap_mb=round(excluded.swap_mb, 1),
            rx_mb=MAX(COALESCE(daily_7d.rx_mb, 0), excluded.rx_mb),
            tx_mb=MAX(COALESCE(daily_7d.tx_mb, 0), excluded.tx_mb),
            disk_used_gb=excluded.disk_used_gb,
            disk_total_gb=excluded.disk_total_gb,
            io_tps=round(excluded.io_tps, 2)
    """, (
        node_id, day,
        round(row["cpu_avg"] or 0.0, 2), round(row["cpu_peak"] or 0.0, 2),
        round(row["mem_avg"] or 0.0, 2), round(row["mem_peak"] or 0.0, 2),
        round(row["mem_mb"] or 0.0, 1), round(mem.get("swap_used_mb", 0.0), 1),
        rx_mb, tx_mb,
        disk.get("used_gb", 0.0), disk.get("total_gb", 0.0),
        round(row["io_tps"] or 0.0, 2),
    ))


def build_overview(auth_info):
    now = int(time.time())
    mnodes = get_managed_nodes(only_enabled=True)
    mnode_set = {n["node_id"] for n in mnodes}

    with db_conn() as conn:
        live_rows = {r["node_id"]: dict(r) for r in conn.execute("SELECT * FROM nodes").fetchall()}
        probe_rows = {r["node_id"]: dict(r) for r in conn.execute("SELECT * FROM endpoint_probes").fetchall()}
        daily_rows = [
            dict(r) for r in conn.execute(
                "SELECT * FROM daily_7d WHERE day >= date('now', '-7 days') ORDER BY day ASC"
            ).fetchall()
            if r["node_id"] in mnode_set
        ]
        avail_rows = {
            r["node_id"]: round(100.0 * r["ok_cnt"] / max(r["tot_cnt"], 1), 2)
            for r in conn.execute("""
                SELECT node_id, SUM(tcp_ok) as ok_cnt, COUNT(*) as tot_cnt
                FROM probe_history WHERE ts >= ? GROUP BY node_id
            """, (now - 86400,)).fetchall()
        }
        site_rows = [dict(r) for r in conn.execute("SELECT * FROM site_probes").fetchall() if r["node_id"] in mnode_set]
        site_avail = {
            (r["node_id"], r["site_key"]): round(100.0 * r["ok_cnt"] / max(r["tot_cnt"], 1), 1)
            for r in conn.execute("""
                SELECT node_id, site_key, SUM(ok) as ok_cnt, COUNT(*) as tot_cnt
                FROM site_probe_history WHERE ts >= ? GROUP BY node_id, site_key
            """, (now - 86400,)).fetchall()
        }
        act_24h = conn.execute("SELECT COUNT(*) FROM activity_logs WHERE ts >= ?", (now - 86400,)).fetchone()[0]
        act_tot = conn.execute("SELECT COUNT(*) FROM activity_logs").fetchone()[0]
        bench_rows = [
            dict(r) for r in conn.execute("SELECT * FROM node_benchmarks ORDER BY score DESC, speed_mbps DESC").fetchall()
            if r["host_node_id"] in mnode_set
        ]
        bench_avail = {
            r["proxy_name"]: round(100.0 * r["ok_cnt"] / max(r["tot_cnt"], 1), 1)
            for r in conn.execute("""
                SELECT proxy_name, SUM(ok) as ok_cnt, COUNT(*) as tot_cnt
                FROM node_benchmark_history WHERE ts >= ? GROUP BY proxy_name
            """, (now - 86400,)).fetchall()
        }

    sites_by_node = {}
    best_per_site = {}
    for r in site_rows:
        extra = {}
        try:
            extra = json.loads(r.get("extra_json") or "{}")
        except Exception:
            pass
        item = {
            "site_key": r["site_key"],
            "ts": r["ts"],
            "ok": bool(r["ok"]),
            "code": r["code"],
            "ttfb_ms": r["ttfb_ms"],
            "dns_ms": r["dns_ms"],
            "tcp_ms": r["tcp_ms"],
            "tls_ms": r["tls_ms"],
            "status": r["status"],
            "avail_24h": site_avail.get((r["node_id"], r["site_key"]), 100.0 if r["ok"] else 0.0),
            "api_ms": extra.get("api_ms"),
            "loc": extra.get("loc"),
        }
        sites_by_node.setdefault(r["node_id"], {})[r["site_key"]] = item
        if item["ok"] and item["ttfb_ms"] is not None:
            cur_best = best_per_site.get(r["site_key"])
            if cur_best is None or item["ttfb_ms"] < cur_best["ttfb_ms"]:
                best_per_site[r["site_key"]] = {"node_id": r["node_id"], "ttfb_ms": item["ttfb_ms"], "status": item["status"]}

    leaderboard = []
    for idx, b in enumerate(bench_rows, 1):
        try:
            s_obj = json.loads(b.get("sites_json") or "{}")
        except Exception:
            s_obj = {}
        leaderboard.append({
            "rank": idx,
            "proxy_name": b["proxy_name"],
            "host_node_id": b["host_node_id"],
            "proto": b["proto"],
            "port": b["port"],
            "ts": b["ts"],
            "ok": bool(b["ok"]),
            "delay_avg_ms": b["delay_avg_ms"],
            "delay_min_ms": b["delay_min_ms"],
            "jitter_ms": b["jitter_ms"],
            "net_latency_ms": b["net_latency_ms"],
            "speed_mbps": b["speed_mbps"],
            "sites_ok": b["sites_ok"],
            "sites_total": b["sites_total"] or 6,
            "sites": s_obj,
            "avail_24h": bench_avail.get(b["proxy_name"], 100.0 if b["ok"] else 0.0),
            "score": b["score"],
            "mode": b["mode"],
        })

    ordered_nodes = []
    for idx, mn in enumerate(mnodes):
        nid = mn["node_id"]
        lr = live_rows.get(nid)
        payload = json.loads(lr["payload_json"]) if lr else {}
        age = (now - (lr["last_seen"] or 0)) if lr else None
        pinfo = probe_rows.get(nid, {})
        d7 = [d for d in daily_rows if d["node_id"] == nid]
        rx_7d_mb = round(sum(d.get("rx_mb") or 0.0 for d in d7), 1)
        tx_7d_mb = round(sum(d.get("tx_mb") or 0.0 for d in d7), 1)
        cpu_7d_avg = round(sum(d.get("cpu_avg") or 0.0 for d in d7) / len(d7), 2) if d7 else payload.get("cpu", {}).get("busy_pct", 0)
        cpu_7d_peak = round(max((d.get("cpu_peak") or 0.0 for d in d7), default=payload.get("cpu", {}).get("busy_pct", 0)), 2)
        mem_7d_avg = round(sum(d.get("mem_avg_pct") or 0.0 for d in d7) / len(d7), 1) if d7 else payload.get("memory", {}).get("used_pct", 0)
        mem_7d_peak = round(max((d.get("mem_peak_pct") or 0.0 for d in d7), default=payload.get("memory", {}).get("used_pct", 0)), 1)
        io_7d_avg = round(sum(d.get("io_tps") or 0.0 for d in d7) / len(d7), 2) if d7 else payload.get("disk", {}).get("io_tps", 0)

        ordered_nodes.append({
            "node_id": nid,
            "node_name": mn["node_name"],
            "short_name": mn["node_name"].split(" (")[0],
            "provider": mn["provider"],
            "region": mn["region"],
            "public_ip": mn["public_ip"],
            "ssh_user": mn["ssh_user"],
            "ssh_port": mn["ssh_port"],
            "role": mn["role"],
            "color": mn["color"] or _pick_color(idx),
            "is_panel_host": bool(mn["is_panel_host"]),
            "online": (age is not None and age < 30),
            "last_seen_sec_ago": age,
            "system": payload.get("system", {}),
            "cpu": payload.get("cpu", {}),
            "memory": payload.get("memory", {}),
            "disk": payload.get("disk", {}),
            "network": payload.get("network", {}),
            "tuning": payload.get("tuning", {}),
            "services": payload.get("services", {}),
            "probes": payload.get("probes", {}),
            "sites": sites_by_node.get(nid, {}),
            "panel_probe": {
                "tcp_ok": bool(pinfo.get("tcp_ok")),
                "tcp_ms": pinfo.get("tcp_ms"),
                "tls_days_left": pinfo.get("tls_days_left"),
                "tls_subject": pinfo.get("tls_subject"),
                "protocols": pinfo.get("protocols", ""),
                "avail_24h_pct": avail_rows.get(nid, 100.0 if pinfo.get("tcp_ok") else 0.0),
            },
            "summary_7d": {
                "days": len(d7),
                "cpu_avg_pct": cpu_7d_avg,
                "cpu_peak_pct": cpu_7d_peak,
                "mem_avg_pct": mem_7d_avg,
                "mem_peak_pct": mem_7d_peak,
                "rx_7d_gb": round(rx_7d_mb / 1024.0, 2),
                "tx_7d_gb": round(tx_7d_mb / 1024.0, 2),
                "total_7d_gb": round((rx_7d_mb + tx_7d_mb) / 1024.0, 2),
                "io_tps_avg": io_7d_avg,
                "source": d7[0]["source"] if d7 else "live",
            },
        })

    ph_node = next((n for n in mnodes if n.get("is_panel_host")), mnodes[0] if mnodes else None)
    return {
        "server_time": now,
        "server_time_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "refresh_sec": 5,
        "auth": {
            "role": auth_info["role"],
            "name": auth_info["name"],
            "is_admin": auth_info["role"] == "super_admin",
            "can_ssh": auth_info["role"] == "super_admin",
        },
        "panel_host": {
            "node_id": ph_node["node_id"] if ph_node else "panel",
            "node_name": ph_node["node_name"] if ph_node else socket.gethostname(),
            "ip": ph_node["public_ip"] if ph_node else (PUBLIC_PANEL_IP or "127.0.0.1"),
            "reason": "动态可扩展 VPS 运维与代理监控面板 • 支持多机 5s 实时遥测、WebSSH 交互终端、代理真通道排行与 RBAC 令牌权限管理。",
        },
        "site_order": SITE_ORDER,
        "best_per_site": best_per_site,
        "leaderboard": leaderboard,
        "benchmark_state": dict(_bench_state),
        "mihomo_available": os.path.isfile(MIHOMO_BIN),
        "activity_stats": {"count_24h": act_24h, "count_total": act_tot},
        "nodes": ordered_nodes,
        "daily_7d": daily_rows,
    }


def build_history(rng="7d"):
    now = int(time.time())
    enabled_set = {n["node_id"] for n in get_managed_nodes(only_enabled=True)}
    with db_conn() as conn:
        if rng == "7d":
            daily = [
                dict(r) for r in conn.execute(
                    "SELECT * FROM daily_7d WHERE day >= date('now', '-8 days') ORDER BY day ASC"
                ).fetchall()
                if r["node_id"] in enabled_set
            ]
            return {"range": "7d", "mode": "daily", "daily": daily}

        secs = 3600 if rng == "1h" else 86400
        bucket = 30 if rng == "1h" else 600
        rows = [
            dict(r) for r in conn.execute("""
                SELECT node_id, (ts / ?) * ? AS ts,
                       round(AVG(cpu_pct), 2) AS cpu_pct,
                       round(AVG(mem_pct), 2) AS mem_pct,
                       round(AVG(disk_pct), 2) AS disk_pct,
                       round(AVG(io_tps), 2) AS io_tps,
                       round(AVG(rx_kbps), 2) AS rx_kbps,
                       round(AVG(tx_kbps), 2) AS tx_kbps,
                       round(AVG(google_ms), 1) AS google_ms,
                       round(AVG(cf_ms), 1) AS cf_ms,
                       round(AVG(dns_ms), 1) AS dns_ms
                FROM samples WHERE ts >= ?
                GROUP BY node_id, (ts / ?)
                ORDER BY ts ASC
            """, (bucket, bucket, now - secs, bucket)).fetchall()
            if r["node_id"] in enabled_set
        ]
        return {"range": rng, "mode": "samples", "samples": rows}


def build_activity(node="all", proto="all", q="", limit=120, hide_noise=False):
    limit = max(10, min(300, limit))
    clauses = []
    params = []
    if node and node != "all":
        clauses.append("node_id = ?")
        params.append(node)
    if proto and proto != "all":
        clauses.append("proto LIKE ?")
        params.append(f"%{proto}%")
    if q:
        clauses.append("(target LIKE ? OR detail LIKE ? OR client_ip LIKE ?)")
        params.extend([f"%{q}%", f"%{q}%", f"%{q}%"])
    if hide_noise:
        clauses.append(
            "target NOT IN ('www.gstatic.com','cp.cloudflare.com','speed.cloudflare.com','会话上线 (QUIC Connected)') "
            "AND target NOT LIKE '%hihonorcloud.com' AND target NOT LIKE '%tencent-cloud.net' "
            "AND target NOT LIKE '%beacon.qq.com' AND target NOT LIKE '%amap.com' AND target NOT LIKE '%map.qq.com'"
        )
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""

    with db_conn() as conn:
        rows = [dict(r) for r in conn.execute(
            f"SELECT id, ts, node_id, proto, target, port, client_ip, action, detail FROM activity_logs {where} ORDER BY ts DESC, id DESC LIMIT ?",
            params + [limit],
        ).fetchall()]

        top_where = where + (" AND " if where else "WHERE ") + "target NOT LIKE '会话%' AND target NOT LIKE 'WG Peer%' AND proto NOT IN ('WebSSH','Admin')"
        top_domains = [dict(r) for r in conn.execute(f"""
            SELECT target, COUNT(*) AS hits,
                   GROUP_CONCAT(DISTINCT node_id) AS nodes,
                   MAX(ts) AS last_ts
            FROM activity_logs
            {top_where}
            GROUP BY target
            ORDER BY hits DESC
            LIMIT 14
        """, params).fetchall()]

        node_rank = [dict(r) for r in conn.execute(f"""
            SELECT node_id, COUNT(*) AS hits,
                   COUNT(DISTINCT target) AS unique_targets,
                   MAX(ts) AS last_ts
            FROM activity_logs
            {where}
            GROUP BY node_id
            ORDER BY hits DESC
        """, params).fetchall()]

        stats = conn.execute(f"""
            SELECT COUNT(*) AS total,
                   COUNT(DISTINCT target) AS unique_targets,
                   COUNT(DISTINCT node_id) AS active_nodes
            FROM activity_logs {where}
        """, params).fetchone()

    return {
        "events": rows,
        "top_domains": top_domains,
        "node_activity_rank": node_rank,
        "stats": dict(stats) if stats else {"total": 0, "unique_targets": 0, "active_nodes": 0},
    }


def load_configs(caller_token, req_headers=None):
    mnodes = get_managed_nodes(only_enabled=True)
    mproxies = get_managed_proxies(only_enabled=True)
    p_by_node = {}
    for p in mproxies:
        p_by_node.setdefault(p["node_id"], []).append({
            "id": p["id"],
            "name": p["name"],
            "proto": p["proto"],
            "port": p["port"],
            "note": p["note"] or "",
            "uri": p["uri"],
            "clash_snippet": p["clash_snippet"] or "",
        })

    primary_base, http_base = resolve_base_urls(req_headers)
    tok_q = urllib.parse.quote(caller_token)
    subs = [
        {
            "name": "全节点动态合并订阅 (Clash Verge / Mihomo)",
            "type": "Clash YAML",
            "url": f"{primary_base}/sub/clash?token={tok_q}",
            "http_url": f"{http_base}/sub/clash?token={tok_q}" if http_base != primary_base else "",
            "download_url": f"/sub/clash/download?token={tok_q}",
            "desc": "实时从数据库动态生成全部启用节点配置，增删 VPS 后自动同步，绑定当前令牌权限",
        },
        {
            "name": "通用 Base64 节点订阅 (NekoBox / v2rayN / Shadowrocket)",
            "type": "Base64 URI",
            "url": f"{primary_base}/sub/v2ray?token={tok_q}",
            "http_url": f"{http_base}/sub/v2ray?token={tok_q}" if http_base != primary_base else "",
            "desc": "实时动态 Base64 订阅列表，增删节点自动同步，停用当前令牌后立即失效",
        },
    ]

    nodes_out = []
    for n in mnodes:
        eps = p_by_node.get(n["node_id"], [])
        if eps:
            nodes_out.append({
                "node_id": n["node_id"],
                "node_name": n["node_name"],
                "provider": n["provider"],
                "region": n["region"],
                "public_ip": n["public_ip"],
                "endpoints": eps,
            })

    return {"subscriptions": subs, "nodes": nodes_out}


def build_base64_sub():
    enabled_nodes = {n["node_id"] for n in get_managed_nodes(only_enabled=True)}
    uris = [
        p["uri"].strip()
        for p in get_managed_proxies(only_enabled=True)
        if p["node_id"] in enabled_nodes
        and p["uri"].strip().lower().startswith(("vless://", "hysteria2://", "hy2://", "ss://", "trojan://", "vmess://", "tuic://"))
    ]
    return base64.b64encode(("\n".join(uris) + "\n").encode("utf-8")).decode("ascii")


def build_agent_install_script(node, req_headers=None):
    pub_key = ""
    if os.path.isfile(SSH_PUB_PATH):
        pub_key = open(SSH_PUB_PATH, "r", encoding="utf-8").read().strip()
    primary_base, http_base = resolve_base_urls(req_headers)
    at_q = urllib.parse.quote(AGENT_TOKEN)
    agent_url = f"{primary_base}/api/agent-script?agent_token={at_q}"
    agent_http_url = f"{http_base}/api/agent-script?agent_token={at_q}"
    report_url = f"http://127.0.0.1:{HTTP_PORT}/api/report" if node.get("is_panel_host") else f"{http_base}/api/report"
    ssh_user = node.get("ssh_user") or "root"

    return f"""#!/usr/bin/env bash
# OPS://VPS-CLUSTER 1-Click Agent & WebSSH Onboarding Script for {node['node_id']} ({node['public_ip']})
set -euo pipefail
SUDO=""
[ "$(id -u)" -ne 0 ] && SUDO="sudo"

echo "[1/3] Installing vps-monitor-agent on {node['node_id']}..."
$SUDO mkdir -p /opt/vps-monitor
(curl -fsSL "{agent_url}" || curl -fsSL "{agent_http_url}") | $SUDO tee /opt/vps-monitor/agent.py >/dev/null
$SUDO chmod 755 /opt/vps-monitor/agent.py

$SUDO tee /etc/vps-monitor-agent.env >/dev/null <<'EOF'
MONITOR_NODE_ID={node['node_id']}
MONITOR_NODE_NAME={node['node_name']}
MONITOR_PROVIDER={node['provider']}
MONITOR_REGION={node['region']}
MONITOR_PUBLIC_IP={node['public_ip']}
MONITOR_ROLE={node['role']}
MONITOR_SERVER_URL={report_url}
MONITOR_AGENT_TOKEN={AGENT_TOKEN}
MONITOR_INTERVAL=5
MONITOR_SITE_PROBE_INTERVAL=45
MONITOR_SERVICES={node['services']}
EOF
$SUDO chmod 600 /etc/vps-monitor-agent.env

$SUDO tee /etc/systemd/system/vps-monitor-agent.service >/dev/null <<'EOF'
[Unit]
Description=VPS & Proxy Telemetry Push Agent
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
EnvironmentFile=/etc/vps-monitor-agent.env
ExecStart=/usr/bin/python3 /opt/vps-monitor/agent.py
Restart=always
RestartSec=5
MemoryMax=64M

[Install]
WantedBy=multi-user.target
EOF

$SUDO systemctl daemon-reload
$SUDO systemctl enable --now vps-monitor-agent.service
$SUDO systemctl restart vps-monitor-agent.service
echo "  -> vps-monitor-agent: $(systemctl is-active vps-monitor-agent.service)"

echo "[2/3] Authorizing panel WebSSH dedicated public key for user '{ssh_user}'..."
SSH_HOME=$(eval echo "~{ssh_user}")
if [ -d "$SSH_HOME" ] && [ -n "{pub_key}" ]; then
  $SUDO mkdir -p "$SSH_HOME/.ssh"
  $SUDO chmod 700 "$SSH_HOME/.ssh"
  if ! $SUDO grep -Fq "{pub_key}" "$SSH_HOME/.ssh/authorized_keys" 2>/dev/null; then
    echo "{pub_key}" | $SUDO tee -a "$SSH_HOME/.ssh/authorized_keys" >/dev/null
  fi
  $SUDO chmod 600 "$SSH_HOME/.ssh/authorized_keys"
  $SUDO chown -R "{ssh_user}:{ssh_user}" "$SSH_HOME/.ssh" 2>/dev/null || true
  echo "  -> WebSSH key authorized!"
fi

echo "[3/3] Ensuring sysstat is enabled for 7-day history..."
if ! command -v sar >/dev/null 2>&1; then
  if command -v apt-get >/dev/null 2>&1; then
    DEBIAN_FRONTEND=noninteractive $SUDO apt-get update -qq && $SUDO apt-get install -y -qq sysstat >/dev/null || true
    [ -f /etc/default/sysstat ] && $SUDO sed -i 's/ENABLED="false"/ENABLED="true"/' /etc/default/sysstat
    $SUDO systemctl enable --now sysstat sysstat-collect.timer 2>/dev/null || true
  elif command -v dnf >/dev/null 2>&1; then
    $SUDO dnf install -y -q sysstat >/dev/null 2>&1 || true
    $SUDO systemctl enable --now sysstat sysstat-collect.timer 2>/dev/null || true
  elif command -v yum >/dev/null 2>&1; then
    $SUDO yum install -y -q sysstat >/dev/null 2>&1 || true
    $SUDO systemctl enable --now sysstat 2>/dev/null || true
  fi
fi
echo "DONE! Node '{node['node_id']}' is now reporting to OPS://VPS-CLUSTER every 5s."
"""


def sync_ssh_known_host(ssh_host, ssh_port=22):
    if not shutil.which("ssh-keyscan"):
        return False, "ssh-keyscan not installed"
    try:
        os.makedirs(os.path.dirname(os.path.abspath(SSH_KNOWN_HOSTS)), exist_ok=True)
        if os.path.isfile(SSH_KNOWN_HOSTS) and shutil.which("ssh-keygen"):
            target_spec = f"[{ssh_host}]:{ssh_port}" if int(ssh_port) != 22 else ssh_host
            subprocess.run(["ssh-keygen", "-R", target_spec, "-f", SSH_KNOWN_HOSTS], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        p = subprocess.run(
            ["ssh-keyscan", "-T", "5", "-p", str(int(ssh_port)), "-H", ssh_host],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=8,
        )
        if (p.stdout or "").strip():
            with open(SSH_KNOWN_HOSTS, "a", encoding="utf-8") as f:
                f.write(p.stdout)
            try:
                os.chmod(SSH_KNOWN_HOSTS, 0o644)
            except Exception:
                pass
            return True, len(p.stdout.splitlines())
        return False, 0
    except Exception as e:
        return False, str(e)


# ================= RFC 6455 WebSocket Helpers =================
def _ws_recv_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return None
        buf.extend(chunk)
    return bytes(buf)


def _ws_recv_frame(sock):
    hdr = _ws_recv_exact(sock, 2)
    if not hdr:
        return None, None
    b1, b2 = hdr[0], hdr[1]
    opcode = b1 & 0x0F
    masked = (b2 & 0x80) != 0
    length = b2 & 0x7F
    if length == 126:
        ext = _ws_recv_exact(sock, 2)
        if not ext:
            return None, None
        length = struct.unpack("!H", ext)[0]
    elif length == 127:
        ext = _ws_recv_exact(sock, 8)
        if not ext:
            return None, None
        length = struct.unpack("!Q", ext)[0]
    if length > 1024 * 1024:
        return 0x8, b""
    mask = _ws_recv_exact(sock, 4) if masked else None
    if masked and not mask:
        return None, None
    payload = _ws_recv_exact(sock, length) if length > 0 else b""
    if payload is None:
        return None, None
    if masked and mask:
        payload = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
    return opcode, payload


def _ws_send(sock, data, opcode=0x2):
    if isinstance(data, str):
        data = data.encode("utf-8")
    n = len(data)
    if n < 126:
        hdr = struct.pack("!BB", 0x80 | opcode, n)
    elif n < 65536:
        hdr = struct.pack("!BBH", 0x80 | opcode, 126, n)
    else:
        hdr = struct.pack("!BBQ", 0x80 | opcode, 127, n)
    sock.sendall(hdr + data)


LOGIN_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>登录 — VPS Cluster 控制台</title>
<script>
(function(){
  try{
    var sp = new URLSearchParams(location.search);
    var qsT = sp.get('theme'), qsS = sp.get('style');
    if(qsT === 'light' || qsT === 'dark') localStorage.setItem('vps_theme', qsT);
    if(qsS === 'google' || qsS === 'apple') localStorage.setItem('vps_style', qsS);
    var t = localStorage.getItem('vps_theme') || (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
    var s = localStorage.getItem('vps_style') || 'google';
    document.documentElement.setAttribute('data-theme', t);
    document.documentElement.setAttribute('data-style', s);
  }catch(e){}
})();
</script>
<style>
:root{
  --canvas:#f0f4f9;
  --surface:#ffffff;
  --surface-tonal:#f8fafd;
  --outline:#dde3ea;
  --outline-focus:#1a73e8;
  --text:#1f1f1f;
  --text-2:#444746;
  --muted:#5f6368;
  --primary:#1a73e8;
  --primary-hover:#1557b0;
  --primary-text:#ffffff;
  --primary-soft:#e8f0fe;
  --amber:#b06000;
  --amber-bg:#fef7e0;
  --blue-bg:#e8f0fe;
  --blue-fg:#1967d2;
  --shadow:0 1px 3px rgba(60,64,67,.08),0 8px 28px rgba(60,64,67,.08);
  --sans:"Google Sans","Google Sans Text","Product Sans",Inter,Roboto,system-ui,-apple-system,"PingFang SC","Noto Sans SC","Microsoft YaHei",sans-serif;
  --mono:"JetBrains Mono","Roboto Mono",ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
}
[data-theme="dark"]{
  --canvas:#131314;
  --surface:#1e1f20;
  --surface-tonal:#282a2c;
  --outline:#3c4043;
  --outline-focus:#8ab4f8;
  --text:#e3e3e3;
  --text-2:#c4c7c5;
  --muted:#9aa0a6;
  --primary:#8ab4f8;
  --primary-hover:#aecbfa;
  --primary-text:#062e6f;
  --primary-soft:rgba(138,180,248,.14);
  --amber:#fdd663;
  --amber-bg:rgba(253,214,99,.14);
  --blue-bg:rgba(138,180,248,.14);
  --blue-fg:#8ab4f8;
  --shadow:0 2px 6px rgba(0,0,0,.32),0 16px 40px rgba(0,0,0,.38);
}
[data-style="apple"]{
  --canvas:#f5f5f7;
  --surface:rgba(255,255,255,.78);
  --surface-tonal:rgba(118,118,128,.09);
  --outline:rgba(0,0,0,.09);
  --outline-focus:#007aff;
  --text:#1d1d1f;
  --text-2:#3a3a3c;
  --muted:#6e6e73;
  --primary:#007aff;
  --primary-hover:#0066d6;
  --primary-text:#ffffff;
  --primary-soft:rgba(0,122,255,.15);
  --amber:#b25000;
  --amber-bg:rgba(255,149,0,.14);
  --blue-bg:rgba(0,122,255,.12);
  --blue-fg:#0066cc;
  --shadow:0 20px 60px rgba(0,0,0,.08),0 2px 8px rgba(0,0,0,.04),inset 0 1px 0 rgba(255,255,255,.95);
  --sans:-apple-system,BlinkMacSystemFont,"SF Pro Display","SF Pro Text","Helvetica Neue","PingFang SC",sans-serif;
}
[data-style="apple"][data-theme="dark"]{
  --canvas:#000000;
  --surface:rgba(28,28,30,.76);
  --surface-tonal:rgba(118,118,128,.2);
  --outline:rgba(255,255,255,.12);
  --outline-focus:#0a84ff;
  --text:#f5f5f7;
  --text-2:#d1d1d6;
  --muted:#98989d;
  --primary:#0a84ff;
  --primary-hover:#409cff;
  --primary-text:#ffffff;
  --primary-soft:rgba(10,132,255,.22);
  --amber:#ff9f0a;
  --amber-bg:rgba(255,159,10,.18);
  --blue-bg:rgba(10,132,255,.18);
  --blue-fg:#64d2ff;
  --shadow:0 24px 72px rgba(0,0,0,.72),inset 0 1px 0 rgba(255,255,255,.14);
}
[data-style="apple"] body{
  background:
    radial-gradient(ellipse 80% 50% at 20% 0%,rgba(0,122,255,.12),transparent 62%),
    radial-gradient(ellipse 70% 50% at 85% 100%,rgba(175,82,222,.1),transparent 60%),
    var(--canvas);
}
[data-style="apple"][data-theme="dark"] body{
  background:
    radial-gradient(ellipse 80% 50% at 20% 0%,rgba(10,132,255,.22),transparent 60%),
    radial-gradient(ellipse 70% 50% at 85% 100%,rgba(191,90,242,.18),transparent 60%),
    #000000;
}
[data-style="apple"] .card{
  backdrop-filter:saturate(180%) blur(32px);
  -webkit-backdrop-filter:saturate(180%) blur(32px);
  border-radius:26px;
}
[data-style="apple"] .card::before{
  height:3px;
  background:linear-gradient(90deg,#007aff 0%,#5ac8fa 50%,#af52de 100%);
}
[data-style="apple"] .btn-primary{border-radius:12px;background:linear-gradient(180deg,color-mix(in srgb,var(--primary) 92%,#fff),var(--primary))}
[data-style="apple"] h1{font-weight:600;letter-spacing:-.03em}
[data-style="apple"] .logo-g{display:none}
:root:not([data-style="apple"]) .logo-a{display:none}
.top-tools{position:fixed;top:18px;right:18px;z-index:10;display:flex;align-items:center;gap:8px}
.style-seg{
  display:inline-flex;padding:3px;border-radius:9999px;background:var(--surface);border:1px solid var(--outline);
  box-shadow:0 1px 4px rgba(0,0,0,.08);backdrop-filter:blur(16px);
}
.style-seg button{
  border:0;background:transparent;color:var(--muted);padding:5px 11px;border-radius:9999px;
  font-family:var(--sans);font-size:12px;font-weight:600;cursor:pointer;
}
.style-seg button.active{background:var(--primary);color:var(--primary-text)}
.top-tools .theme-fab{position:static!important}
*,*::before,*::after{box-sizing:border-box}
html,body{
  margin:0;min-height:100dvh;background:var(--canvas);color:var(--text);
  font-family:var(--sans);-webkit-font-smoothing:antialiased;overflow-x:clip;
  transition:background-color .22s ease,color .22s ease;
}
body{
  display:flex;flex-direction:column;align-items:center;justify-content:center;
  padding:24px 16px;position:relative;
}
.theme-fab{
  position:fixed;top:18px;right:18px;z-index:10;
  width:40px;height:40px;border-radius:9999px;border:1px solid var(--outline);
  background:var(--surface);color:var(--text-2);cursor:pointer;
  display:grid;place-items:center;box-shadow:0 1px 4px rgba(0,0,0,.08);
  transition:background-color .18s ease,border-color .18s ease,transform .15s ease;
}
.theme-fab:hover{background:var(--surface-tonal);border-color:var(--outline-focus);color:var(--primary)}
.theme-fab:active{transform:scale(.95)}

.card{
  position:relative;overflow:hidden;
  width:min(448px,calc(100vw - 32px));
  background:var(--surface);
  border:1px solid var(--outline);
  border-radius:28px;
  padding:38px 36px 32px;
  box-shadow:var(--shadow);
}
.card::before{
  content:"";position:absolute;top:0;left:0;right:0;height:4px;
  background:linear-gradient(90deg,#4285f4 0%,#9b72cb 32%,#ea4335 58%,#fbbc04 78%,#34a853 100%);
}
.brand-row{display:flex;align-items:center;gap:12px;margin-bottom:22px}
.g-mark{
  width:42px;height:42px;border-radius:14px;background:var(--surface-tonal);
  border:1px solid var(--outline);display:grid;place-items:center;flex-shrink:0;
}
.brand-name{font-size:15px;font-weight:500;color:var(--text-2);letter-spacing:-.01em}
.brand-name strong{color:var(--text);font-weight:600}

h1{margin:0 0 8px;font-size:26px;font-weight:500;letter-spacing:-.02em;color:var(--text)}
.subtitle{margin:0 0 24px;font-size:14px;color:var(--muted);line-height:1.5}

.field-wrap{position:relative;margin-bottom:18px}
.field-label{
  display:flex;justify-content:space-between;align-items:center;
  font-size:12.5px;font-weight:500;color:var(--text-2);margin-bottom:8px;
}
.field-badge{
  font-size:11px;font-weight:500;padding:2px 9px;border-radius:9999px;
  background:var(--blue-bg);color:var(--blue-fg);
}
.input-box{position:relative}
input[type="password"],input[type="text"]{
  width:100%;height:50px;padding:0 46px 0 16px;
  border-radius:14px;border:1.5px solid var(--outline);
  background:var(--surface);color:var(--text);
  font-family:var(--mono);font-size:14px;outline:none;
  transition:border-color .16s ease,box-shadow .16s ease,background-color .16s ease;
}
input::placeholder{color:var(--muted);font-family:var(--sans)}
input:hover{border-color:var(--muted)}
input:focus{border-color:var(--outline-focus);box-shadow:0 0 0 3px var(--primary-soft)}
.eye-btn{
  position:absolute;right:8px;top:50%;transform:translateY(-50%);
  width:36px;height:36px;border:0;border-radius:9999px;background:transparent;
  color:var(--muted);cursor:pointer;display:grid;place-items:center;
  transition:background-color .15s ease,color .15s ease;
}
.eye-btn:hover{background:var(--surface-tonal);color:var(--text)}

.roles{
  display:grid;gap:8px;margin-bottom:24px;padding:14px 16px;
  border-radius:16px;background:var(--surface-tonal);
  font-size:12.5px;color:var(--text-2);line-height:1.5;
}
.role-item{display:flex;align-items:flex-start;gap:9px}
.role-pill{font-size:11px;font-weight:600;padding:2px 8px;border-radius:9999px;flex-shrink:0;margin-top:1px}
.role-pill.adm{background:var(--amber-bg);color:var(--amber)}
.role-pill.view{background:var(--blue-bg);color:var(--blue-fg)}

.actions{display:flex;align-items:center;justify-content:space-between;gap:12px}
.meta-note{font-size:12px;color:var(--muted);line-height:1.45}
.btn-primary{
  height:44px;padding:0 24px;border-radius:9999px;border:0;
  background:var(--primary);color:var(--primary-text);
  font-family:var(--sans);font-size:14px;font-weight:500;cursor:pointer;
  display:inline-flex;align-items:center;gap:8px;flex-shrink:0;
  transition:background-color .16s ease,box-shadow .16s ease,transform .14s ease;
}
.btn-primary:hover{background:var(--primary-hover);box-shadow:0 2px 8px rgba(26,115,232,.32)}
.btn-primary:active{transform:scale(.98)}

.foot{
  margin-top:20px;font-size:12px;color:var(--muted);
  display:flex;align-items:center;gap:14px;flex-wrap:wrap;justify-content:center;
}
@media(max-width:480px){
  .card{padding:28px 22px 24px;border-radius:24px}
  .actions{flex-direction:column-reverse;align-items:stretch}
  .btn-primary{justify-content:center}
  .meta-note{text-align:center}
}
</style>
</head>
<body>
<div class="top-tools">
  <div class="style-seg" id="styleSeg">
    <button type="button" data-s="google" class="active">Google</button>
    <button type="button" data-s="apple">Apple</button>
  </div>
  <button class="theme-fab" id="themeToggle" type="button" aria-label="切换浅色/深色主题" title="切换浅色 / 深色主题">
    <svg id="themeIcon" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"></svg>
  </button>
</div>

<form class="card" method="GET" action="/">
  <div class="brand-row">
    <div class="g-mark" aria-hidden="true">
      <svg class="logo-g" width="24" height="24" viewBox="0 0 24 24" fill="none">
        <rect x="3" y="4" width="11" height="11" rx="3.5" fill="#4285F4" fill-opacity="0.9"/>
        <rect x="10" y="9" width="11" height="11" rx="3.5" fill="#34A853" fill-opacity="0.88"/>
        <path d="M10 12.5C10 10.567 11.567 9 13.5 9H14V11.5C14 13.433 12.433 15 10.5 15H10V12.5Z" fill="#FBBC04"/>
        <circle cx="17.5" cy="6.5" r="2.2" fill="#EA4335"/>
      </svg>
      <svg class="logo-a" width="22" height="22" viewBox="0 0 24 24" fill="none">
        <defs><linearGradient id="la" x1="3" y1="2" x2="21" y2="22" gradientUnits="userSpaceOnUse"><stop offset="0%" stop-color="#5ac8fa"/><stop offset="50%" stop-color="#007aff"/><stop offset="100%" stop-color="#af52de"/></linearGradient></defs>
        <rect x="3" y="3" width="18" height="18" rx="5.5" fill="url(#la)" fill-opacity="0.16" stroke="url(#la)" stroke-width="1.7"/>
        <path d="M8.2 12.5L11 15.2L16.2 9.4" stroke="url(#la)" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"/>
      </svg>
    </div>
    <div class="brand-name"><strong>VPS Cluster</strong> Console</div>
  </div>

  <h1>使用令牌登录</h1>
  <p class="subtitle">前往多云节点监控、代理真通道测速与运维控制台</p>

  <div class="field-wrap">
    <label class="field-label" for="tokenInput">
      <span>访问令牌</span>
      <span class="field-badge">RBAC 会话认证</span>
    </label>
    <div class="input-box">
      <input id="tokenInput" type="password" name="token" placeholder="输入您的访问令牌" autocomplete="current-password" required autofocus>
      <button type="button" class="eye-btn" id="toggleVis" aria-label="显示或隐藏令牌" title="显示 / 隐藏">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
          <path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Z"/>
          <circle cx="12" cy="12" r="3"/>
        </svg>
      </button>
    </div>
  </div>

  <div class="roles">
    <div class="role-item">
      <span class="role-pill adm">超级管理员</span>
      <span>全量监控、WebSSH 终端、VPS 节点与令牌权限管理</span>
    </div>
    <div class="role-item">
      <span class="role-pill view">普通令牌</span>
      <span>只读监控大盘、测速排行与个人专属订阅导入</span>
    </div>
  </div>

  <div class="actions">
    <span class="meta-note">首次部署请查看启动日志中的 Root 令牌；若令牌已停用，请联系管理员重新签发</span>
    <button class="btn-primary" type="submit">
      <span>继续</span>
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14"/><path d="m13 6 6 6-6 6"/></svg>
    </button>
  </div>
</form>

<div class="foot">
  <span>VPS Cluster Operations Console</span>
  <span>•</span>
  <span>Google M3 &amp; Apple Liquid Glass • v3.3</span>
</div>

<script>
(function(){
  const inp = document.getElementById('tokenInput');
  const eye = document.getElementById('toggleVis');
  eye.addEventListener('click', () => {
    const show = inp.type === 'password';
    inp.type = show ? 'text' : 'password';
    eye.style.color = show ? 'var(--primary)' : '';
    inp.focus();
  });
  const icon = document.getElementById('themeIcon');
  const syncIcon = () => {
    const dark = document.documentElement.getAttribute('data-theme') === 'dark';
    icon.innerHTML = dark
      ? '<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M4.93 4.93l1.41 1.41m11.32 11.32 1.41 1.41M2 12h2m16 0h2M4.93 19.07l1.41-1.41m11.32-11.32 1.41-1.41"/>'
      : '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>';
  };
  syncIcon();
  document.getElementById('themeToggle').addEventListener('click', () => {
    const next = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', next);
    try{ localStorage.setItem('vps_theme', next); }catch(e){}
    syncIcon();
  });
  const syncStyle = () => {
    const cur = document.documentElement.getAttribute('data-style') === 'apple' ? 'apple' : 'google';
    document.querySelectorAll('#styleSeg button').forEach(b => b.classList.toggle('active', b.dataset.s === cur));
  };
  syncStyle();
  document.querySelectorAll('#styleSeg button').forEach(b => {
    b.addEventListener('click', () => {
      document.documentElement.setAttribute('data-style', b.dataset.s);
      try{ localStorage.setItem('vps_style', b.dataset.s); }catch(e){}
      syncStyle();
    });
  });
})();
</script>
</body>
</html>"""

QR_FALLBACK_SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="220" height="220" viewBox="0 0 220 220">
<rect width="220" height="220" fill="#ffffff"/>
<rect x="12" y="12" width="196" height="196" rx="8" fill="#f8fafc" stroke="#cbd5e1" stroke-width="2" stroke-dasharray="6,4"/>
<text x="110" y="96" text-anchor="middle" font-family="monospace" font-size="13" font-weight="bold" fill="#0f172a">qrencode 未安装</text>
<text x="110" y="118" text-anchor="middle" font-family="monospace" font-size="11" fill="#475569">请安装 qrencode 或使用</text>
<text x="110" y="136" text-anchor="middle" font-family="monospace" font-size="11" fill="#475569">下方按钮直接复制链接</text>
</svg>"""


class MonitorHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, content_type="application/json; charset=utf-8", extra_headers=None):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _read_json_body(self, max_len=262144):
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > max_len:
            return None
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def _authenticate(self, qs):
        tok = (qs.get("token") or [""])[0].strip()
        if tok:
            info = verify_token_db(tok)
            if info:
                return info, True
            return None, False
        hdr = self.headers.get("X-Panel-Token", "").strip()
        if hdr:
            return verify_token_db(hdr), False
        c_hdr = self.headers.get("Cookie", "")
        if c_hdr:
            c = http.cookies.SimpleCookie()
            try:
                c.load(c_hdr)
                if "vps_mon_session" in c:
                    return verify_token_db(c["vps_mon_session"].value), False
            except Exception:
                pass
        return None, False

    def _require_admin(self, auth_info):
        if not auth_info or auth_info.get("role") != "super_admin":
            self._send(403, '{"error":"super_admin required"}')
            return False
        return True

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path.startswith("/.well-known/acme-challenge/"):
            rel = path.lstrip("/")
            full = os.path.normpath(os.path.join(ACME_WEBROOT, rel))
            if full.startswith(os.path.normpath(ACME_WEBROOT)) and os.path.isfile(full):
                with open(full, "rb") as f:
                    self._send(200, f.read(), "text/plain")
            else:
                self._send(404, "not found", "text/plain")
            return

        if path == "/healthz":
            self._send(200, '{"status":"ok","version":"3.1"}')
            return

        if path == "/api/agent-script":
            at = (qs.get("agent_token") or [""])[0] or self.headers.get("X-Agent-Token", "")
            if AGENT_TOKEN and not hmac.compare_digest(at, AGENT_TOKEN):
                self._send(403, "forbidden", "text/plain")
                return
            if os.path.isfile(AGENT_SCRIPT_PATH):
                with open(AGENT_SCRIPT_PATH, "rb") as f:
                    self._send(200, f.read(), "text/x-python; charset=utf-8")
            else:
                self._send(404, "agent.py not found", "text/plain")
            return

        if path == "/logout":
            self.send_response(302)
            self.send_header("Set-Cookie", "vps_mon_session=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax")
            self.send_header("Location", "/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        auth_info, from_query = self._authenticate(qs)
        if not auth_info:
            if path.startswith("/api/") or path.startswith("/sub/") or path.startswith("/ws/"):
                self._send(401, '{"error":"unauthorized"}')
            else:
                extra = {"Set-Cookie": "vps_mon_session=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"} if "vps_mon_session" in self.headers.get("Cookie", "") else None
                self._send(200, LOGIN_HTML, "text/html; charset=utf-8", extra)
            return

        if from_query and path == "/":
            keep = []
            st = (qs.get("style") or [""])[0]
            th = (qs.get("theme") or [""])[0]
            if st in ("google", "apple"):
                keep.append(f"style={st}")
            if th in ("light", "dark"):
                keep.append(f"theme={th}")
            loc = "/?" + "&".join(keep) if keep else "/"
            self.send_response(302)
            self.send_header("Set-Cookie", f"vps_mon_session={auth_info['token']}; Path=/; Max-Age=2592000; HttpOnly; SameSite=Lax")
            self.send_header("Location", loc)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        if path == "/ws/ssh":
            if not self._require_admin(auth_info):
                return
            self._handle_ws_ssh(qs, auth_info)
            return

        if path.startswith("/static/"):
            fname = os.path.basename(path)
            if fname in ("xterm.js", "xterm.css", "addon-fit.js"):
                full = os.path.join(STATIC_DIR, "static", fname)
                if os.path.isfile(full):
                    ctype = "text/css; charset=utf-8" if fname.endswith(".css") else "application/javascript; charset=utf-8"
                    with open(full, "rb") as f:
                        self._send(200, f.read(), ctype, {"Cache-Control": "public, max-age=86400"})
                    return
            self._send(404, "not found", "text/plain")
            return

        if path in ("/", "/index.html"):
            idx = os.path.join(STATIC_DIR, "index.html")
            if os.path.isfile(idx):
                with open(idx, "rb") as f:
                    self._send(200, f.read(), "text/html; charset=utf-8")
            else:
                self._send(500, "index.html missing", "text/plain")
            return

        if path == "/api/overview":
            self._send(200, json.dumps(build_overview(auth_info), ensure_ascii=False))
            return

        if path == "/api/history":
            rng = (qs.get("range") or ["7d"])[0]
            if rng not in ("1h", "24h", "7d"):
                rng = "7d"
            self._send(200, json.dumps(build_history(rng), ensure_ascii=False))
            return

        if path == "/api/activity":
            node = (qs.get("node") or ["all"])[0]
            proto = (qs.get("proto") or ["all"])[0]
            q = (qs.get("q") or [""])[0].strip()
            hide_noise = (qs.get("hide_noise") or ["0"])[0] in ("1", "true")
            try:
                limit = int((qs.get("limit") or ["120"])[0])
            except Exception:
                limit = 120
            self._send(200, json.dumps(build_activity(node, proto, q, limit, hide_noise), ensure_ascii=False))
            return

        if path == "/api/configs":
            self._send(200, json.dumps(load_configs(auth_info["token"], self.headers), ensure_ascii=False))
            return

        if path in ("/sub/clash", "/sub/clash/download"):
            yml = build_dynamic_clash_yaml()
            hdrs = {"Profile-Update-Interval": "12"}
            if path.endswith("/download"):
                hdrs["Content-Disposition"] = 'attachment; filename="vps_all_nodes.yaml"'
            self._send(200, yml, "text/yaml; charset=utf-8", hdrs)
            return

        if path == "/sub/v2ray":
            self._send(200, build_base64_sub(), "text/plain; charset=utf-8")
            return

        if path == "/api/qr":
            txt = (qs.get("text") or [""])[0]
            if not txt or len(txt) > 1200:
                self._send(400, '{"error":"invalid text"}')
                return
            if not shutil.which("qrencode"):
                self._send(200, QR_FALLBACK_SVG, "image/svg+xml; charset=utf-8")
                return
            try:
                p = subprocess.run(
                    ["qrencode", "-t", "SVG", "-m", "2", "-l", "M", "-o", "-"],
                    input=txt.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=3, check=True,
                )
                self._send(200, p.stdout, "image/svg+xml; charset=utf-8")
            except Exception:
                self._send(200, QR_FALLBACK_SVG, "image/svg+xml; charset=utf-8")
            return

        # ================= SUPER_ADMIN GET ENDPOINTS =================
        if path == "/api/admin/tokens":
            if not self._require_admin(auth_info):
                return
            primary_base, http_base = resolve_base_urls(self.headers)
            with db_conn() as conn:
                rows = [dict(r) for r in conn.execute("SELECT * FROM tokens ORDER BY protected DESC, role ASC, id ASC").fetchall()]
            for r in rows:
                r["is_current"] = (r["id"] == auth_info["id"])
                r["login_url"] = f"{primary_base}/?token={urllib.parse.quote(r['token'])}"
                r["http_login_url"] = f"{http_base}/?token={urllib.parse.quote(r['token'])}"
            self._send(200, json.dumps({"tokens": rows}, ensure_ascii=False))
            return

        if path == "/api/admin/nodes":
            if not self._require_admin(auth_info):
                return
            primary_base, http_base = resolve_base_urls(self.headers)
            mnodes = get_managed_nodes(only_enabled=False)
            mproxies = get_managed_proxies(only_enabled=False)
            p_by_node = {}
            for p in mproxies:
                p_by_node.setdefault(p["node_id"], []).append(p)
            tok_q = urllib.parse.quote(auth_info["token"])
            for n in mnodes:
                n["proxies"] = p_by_node.get(n["node_id"], [])
                nid_q = urllib.parse.quote(n["node_id"])
                n["install_cmd"] = f'curl -fsSL "{primary_base}/api/admin/install-agent.sh?node={nid_q}&token={tok_q}" | sudo bash'
                n["http_install_cmd"] = f'curl -fsSL "{http_base}/api/admin/install-agent.sh?node={nid_q}&token={tok_q}" | sudo bash'
            pub_key = open(SSH_PUB_PATH, encoding="utf-8").read().strip() if os.path.isfile(SSH_PUB_PATH) else ""
            self._send(200, json.dumps({"nodes": mnodes, "webssh_pubkey": pub_key}, ensure_ascii=False))
            return

        if path == "/api/admin/install-agent.sh":
            if not self._require_admin(auth_info):
                return
            nid = (qs.get("node") or [""])[0].strip()
            with db_conn() as conn:
                row = conn.execute("SELECT * FROM managed_nodes WHERE node_id=?", (nid,)).fetchone()
            if not row:
                self._send(404, "# node not found\n", "text/plain")
                return
            self._send(200, build_agent_install_script(dict(row), self.headers), "text/x-shellscript; charset=utf-8")
            return

        self._send(404, '{"error":"not found"}')

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        client_ip = self.client_address[0] if self.client_address else ""

        if path == "/api/report":
            self._handle_agent_report()
            return

        auth_info, _ = self._authenticate(qs)
        if not auth_info:
            self._send(401, '{"error":"unauthorized"}')
            return
        if not self._require_admin(auth_info):
            return

        if path == "/api/benchmark/run":
            if _bench_state["running"]:
                self._send(200, '{"started":false,"running":true}')
                return
            if int(time.time()) - _bench_state["last_ts"] < 15:
                self._send(200, '{"started":false,"cooldown":true}')
                return
            threading.Thread(target=run_proxy_benchmark_sweep, daemon=True).start()
            self._send(200, '{"started":true,"running":true}')
            return

        if path == "/api/admin/tokens/create":
            body = self._read_json_body() or {}
            name = str(body.get("name") or "").strip()[:60]
            role = body.get("role") if body.get("role") in ("super_admin", "viewer") else "viewer"
            note = str(body.get("note") or "").strip()[:160]
            exp_days = body.get("expires_days")
            now = int(time.time())
            expires_at = (now + int(exp_days) * 86400) if (exp_days and str(exp_days).isdigit() and int(exp_days) > 0) else None
            if not name:
                self._send(400, '{"error":"令牌名称不能为空"}')
                return
            new_tok = (str(body.get("custom_token") or "").strip()) or secrets.token_urlsafe(18)
            if len(new_tok) < 8:
                self._send(400, '{"error":"自定义令牌长度至少 8 位"}')
                return
            try:
                with db_conn() as conn:
                    conn.execute(
                        "INSERT INTO tokens(token, name, role, enabled, protected, created_at, expires_at, note) VALUES (?,?,?,1,0,?,?,?)",
                        (new_tok, name, role, now, expires_at, note),
                    )
                    conn.commit()
                record_audit("panel", "Admin", f"新增令牌: {name} ({role})", 0, client_ip, "created", f"by {auth_info['name']}")
                self._send(200, json.dumps({"ok": True, "token": new_tok, "name": name, "role": role}, ensure_ascii=False))
            except sqlite3.IntegrityError:
                self._send(409, '{"error":"该令牌值已存在"}')
            return

        if path == "/api/admin/tokens/toggle":
            body = self._read_json_body() or {}
            tid = int(body.get("id") or 0)
            enabled = 1 if body.get("enabled") else 0
            with db_conn() as conn:
                row = conn.execute("SELECT * FROM tokens WHERE id=?", (tid,)).fetchone()
                if not row:
                    self._send(404, '{"error":"token not found"}')
                    return
                if enabled == 0 and row["role"] == "super_admin":
                    other_admins = conn.execute("SELECT COUNT(*) FROM tokens WHERE role='super_admin' AND enabled=1 AND id!=?", (tid,)).fetchone()[0]
                    if other_admins == 0:
                        self._send(400, '{"error":"不能停用最后一个有效的超级管理员令牌"}')
                        return
                conn.execute("UPDATE tokens SET enabled=? WHERE id=?", (enabled, tid))
                conn.commit()
            act = "enabled" if enabled else "disabled"
            record_audit("panel", "Admin", f"{'启用' if enabled else '停用'}令牌: {row['name']}", 0, client_ip, act, f"by {auth_info['name']}")
            self._send(200, '{"ok":true}')
            return

        if path == "/api/admin/tokens/role":
            body = self._read_json_body() or {}
            tid = int(body.get("id") or 0)
            new_role = body.get("role")
            if new_role not in ("super_admin", "viewer"):
                self._send(400, '{"error":"无效的角色类型"}')
                return
            with db_conn() as conn:
                row = conn.execute("SELECT * FROM tokens WHERE id=?", (tid,)).fetchone()
                if not row:
                    self._send(404, '{"error":"token not found"}')
                    return
                if row["protected"] and new_role != "super_admin":
                    self._send(400, '{"error":"主超级管理员保护令牌不可降权"}')
                    return
                if row["role"] == "super_admin" and new_role != "super_admin":
                    other_admins = conn.execute("SELECT COUNT(*) FROM tokens WHERE role='super_admin' AND enabled=1 AND id!=?", (tid,)).fetchone()[0]
                    if other_admins == 0:
                        self._send(400, '{"error":"不能降权最后一个有效的超级管理员令牌"}')
                        return
                conn.execute("UPDATE tokens SET role=? WHERE id=?", (new_role, tid))
                conn.commit()
            record_audit("panel", "Admin", f"变更令牌角色: {row['name']} -> {new_role}", 0, client_ip, "updated", f"by {auth_info['name']}")
            self._send(200, '{"ok":true}')
            return

        if path == "/api/admin/tokens/delete":
            body = self._read_json_body() or {}
            tid = int(body.get("id") or 0)
            with db_conn() as conn:
                row = conn.execute("SELECT * FROM tokens WHERE id=?", (tid,)).fetchone()
                if not row:
                    self._send(404, '{"error":"token not found"}')
                    return
                if row["protected"]:
                    self._send(400, '{"error":"主超级管理员保护令牌不可删除"}')
                    return
                if row["role"] == "super_admin":
                    other_admins = conn.execute("SELECT COUNT(*) FROM tokens WHERE role='super_admin' AND enabled=1 AND id!=?", (tid,)).fetchone()[0]
                    if other_admins == 0:
                        self._send(400, '{"error":"不能删除最后一个有效的超级管理员令牌"}')
                        return
                conn.execute("DELETE FROM tokens WHERE id=?", (tid,))
                conn.commit()
            record_audit("panel", "Admin", f"删除令牌: {row['name']}", 0, client_ip, "deleted", f"by {auth_info['name']}")
            self._send(200, '{"ok":true}')
            return

        if path == "/api/admin/nodes/save":
            body = self._read_json_body() or {}
            nid = re.sub(r"[^a-zA-Z0-9_-]", "", str(body.get("node_id") or "").strip())[:32]
            nname = str(body.get("node_name") or "").strip()[:80]
            pub_ip = str(body.get("public_ip") or "").strip()[:64]
            if not nid or not nname or not pub_ip:
                self._send(400, '{"error":"节点 ID、名称和公网 IP 均为必填"}')
                return
            provider = str(body.get("provider") or "VPS").strip()[:40]
            region = str(body.get("region") or "").strip()[:40]
            ssh_host = str(body.get("ssh_host") or pub_ip).strip()[:64]
            ssh_user = str(body.get("ssh_user") or "root").strip()[:32]
            try:
                ssh_port = max(1, min(65535, int(body.get("ssh_port") or 22)))
                tcp_port = max(1, min(65535, int(body.get("tcp_probe_port") or 22)))
                sort_order = int(body.get("sort_order") or 100)
            except Exception:
                self._send(400, '{"error":"端口或排序值必须为有效数字"}')
                return
            tls_sni = str(body.get("tls_sni") or "").strip()[:120]
            role = str(body.get("role") or "Managed Host").strip()[:60]
            services = str(body.get("services") or "").strip()[:160]
            enabled = 1 if body.get("enabled", True) else 0
            color = str(body.get("color") or "").strip()[:16]
            now = int(time.time())

            with db_conn() as conn:
                ex = conn.execute("SELECT node_id, color, is_panel_host FROM managed_nodes WHERE node_id=?", (nid,)).fetchone()
                if not color:
                    cnt = conn.execute("SELECT COUNT(*) FROM managed_nodes").fetchone()[0]
                    color = ex["color"] if (ex and ex["color"]) else _pick_color(cnt)
                is_ph = ex["is_panel_host"] if ex else 0
                if is_ph:
                    enabled = 1
                conn.execute("""
                    INSERT INTO managed_nodes(
                        node_id, node_name, provider, region, public_ip, ssh_host, ssh_user, ssh_port,
                        tcp_probe_port, tls_sni, role, services, is_panel_host, enabled, sort_order, color, created_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(node_id) DO UPDATE SET
                        node_name=excluded.node_name, provider=excluded.provider, region=excluded.region,
                        public_ip=excluded.public_ip, ssh_host=excluded.ssh_host, ssh_user=excluded.ssh_user,
                        ssh_port=excluded.ssh_port, tcp_probe_port=excluded.tcp_probe_port, tls_sni=excluded.tls_sni,
                        role=excluded.role, services=excluded.services, enabled=excluded.enabled,
                        sort_order=excluded.sort_order, color=excluded.color
                """, (nid, nname, provider, region, pub_ip, ssh_host, ssh_user, ssh_port, tcp_port, tls_sni, role, services, is_ph, enabled, sort_order, color, now))
                conn.commit()

            threading.Thread(target=sync_ssh_known_host, args=(ssh_host, ssh_port), daemon=True).start()
            record_audit(nid, "Admin", f"{'更新' if ex else '新增'} VPS 节点: {nname} ({pub_ip})", tcp_port, client_ip, "saved", f"by {auth_info['name']}")
            self._send(200, json.dumps({"ok": True, "node_id": nid}, ensure_ascii=False))
            return

        if path == "/api/admin/nodes/toggle":
            body = self._read_json_body() or {}
            nid = str(body.get("node_id") or "").strip()
            enabled = 1 if body.get("enabled") else 0
            with db_conn() as conn:
                row = conn.execute("SELECT * FROM managed_nodes WHERE node_id=?", (nid,)).fetchone()
                if not row:
                    self._send(404, '{"error":"node not found"}')
                    return
                if row["is_panel_host"] and enabled == 0:
                    self._send(400, '{"error":"当前面板宿主机不可停用"}')
                    return
                conn.execute("UPDATE managed_nodes SET enabled=? WHERE node_id=?", (enabled, nid))
                conn.commit()
            record_audit(nid, "Admin", f"{'启用' if enabled else '停用'} VPS 节点: {row['node_name']}", 0, client_ip, "enabled" if enabled else "disabled", f"by {auth_info['name']}")
            self._send(200, '{"ok":true}')
            return

        if path == "/api/admin/nodes/delete":
            body = self._read_json_body() or {}
            nid = str(body.get("node_id") or "").strip()
            purge_hist = bool(body.get("purge_history", False))
            with db_conn() as conn:
                row = conn.execute("SELECT * FROM managed_nodes WHERE node_id=?", (nid,)).fetchone()
                if not row:
                    self._send(404, '{"error":"node not found"}')
                    return
                if row["is_panel_host"]:
                    self._send(400, '{"error":"当前面板宿主机不可删除"}')
                    return
                conn.execute("DELETE FROM managed_nodes WHERE node_id=?", (nid,))
                conn.execute("DELETE FROM managed_proxies WHERE node_id=?", (nid,))
                conn.execute("DELETE FROM nodes WHERE node_id=?", (nid,))
                conn.execute("DELETE FROM endpoint_probes WHERE node_id=?", (nid,))
                conn.execute("DELETE FROM site_probes WHERE node_id=?", (nid,))
                conn.execute("DELETE FROM node_benchmarks WHERE host_node_id=?", (nid,))
                if purge_hist:
                    conn.execute("DELETE FROM samples WHERE node_id=?", (nid,))
                    conn.execute("DELETE FROM daily_7d WHERE node_id=?", (nid,))
                    conn.execute("DELETE FROM activity_logs WHERE node_id=?", (nid,))
                conn.commit()
            record_audit("panel", "Admin", f"删除 VPS 节点: {row['node_name']} ({nid})", 0, client_ip, "deleted", f"by {auth_info['name']}")
            self._send(200, '{"ok":true}')
            return

        if path == "/api/admin/nodes/keyscan":
            body = self._read_json_body() or {}
            nid = str(body.get("node_id") or "").strip()
            with db_conn() as conn:
                row = conn.execute("SELECT * FROM managed_nodes WHERE node_id=?", (nid,)).fetchone()
            if not row:
                self._send(404, '{"error":"node not found"}')
                return
            ok, info = sync_ssh_known_host(row["ssh_host"], row["ssh_port"])
            self._send(200, json.dumps({"ok": ok, "keys_added": info}, ensure_ascii=False))
            return

        if path == "/api/admin/proxies/save":
            body = self._read_json_body() or {}
            pid = body.get("id")
            nid = str(body.get("node_id") or "").strip()
            name = str(body.get("name") or "").strip()[:80]
            proto = str(body.get("proto") or "VLESS-Vision").strip()[:40]
            port = str(body.get("port") or "443/tcp").strip()[:24]
            uri = str(body.get("uri") or "").strip()
            snippet = str(body.get("clash_snippet") or "").strip()
            note = str(body.get("note") or "").strip()[:200]
            if not nid or not name or not uri:
                self._send(400, '{"error":"所属节点、代理名称、导入 URI 均为必填"}')
                return
            if not snippet and uri.lower().startswith(_AUTO_CLASH_SCHEMES):
                snippet = uri_to_clash_snippet(name, uri)
            elif snippet:
                snippet = _sync_clash_snippet_name(snippet, name)
            bench_en = 1 if (body.get("benchmark_enabled", True) and snippet and "wireguard" not in proto.lower()) else 0
            enabled = 1 if body.get("enabled", True) else 0
            try:
                with db_conn() as conn:
                    if not conn.execute("SELECT 1 FROM managed_nodes WHERE node_id=?", (nid,)).fetchone():
                        self._send(400, '{"error":"所属 VPS 节点不存在"}')
                        return
                    if pid is not None and str(pid).strip() != "":
                        try:
                            pid_int = int(pid)
                        except (TypeError, ValueError):
                            self._send(400, '{"error":"无效的代理端点 ID"}')
                            return
                        old = conn.execute("SELECT * FROM managed_proxies WHERE id=?", (pid_int,)).fetchone()
                        if not old:
                            self._send(404, '{"error":"proxy not found"}')
                            return
                        conn.execute("""
                            UPDATE managed_proxies SET node_id=?, name=?, proto=?, port=?, uri=?, clash_snippet=?, note=?, benchmark_enabled=?, enabled=?
                            WHERE id=?
                        """, (nid, name, proto, port, uri, snippet, note, bench_en, enabled, pid_int))
                        if old["name"] != name:
                            conn.execute("DELETE FROM node_benchmarks WHERE proxy_name=?", (name,))
                            conn.execute(
                                "UPDATE node_benchmarks SET proxy_name=?, host_node_id=?, proto=?, port=? WHERE proxy_name=?",
                                (name, nid, proto, port, old["name"]),
                            )
                            conn.execute(
                                "UPDATE node_benchmark_history SET proxy_name=? WHERE proxy_name=?",
                                (name, old["name"]),
                            )
                    else:
                        conn.execute("""
                            INSERT INTO managed_proxies(node_id, name, proto, port, uri, clash_snippet, note, benchmark_enabled, enabled)
                            VALUES (?,?,?,?,?,?,?,?,?)
                        """, (nid, name, proto, port, uri, snippet, note, bench_en, enabled))
                    conn.commit()
                record_audit(nid, "Admin", f"保存代理端点: {name} ({proto})", 0, client_ip, "saved", f"by {auth_info['name']}")
                self._send(200, json.dumps({"ok": True, "auto_clash": bool(snippet)}, ensure_ascii=False))
            except sqlite3.IntegrityError:
                self._send(409, '{"error":"代理名称重复，请更换名称"}')
            return

        if path == "/api/admin/proxies/delete":
            body = self._read_json_body() or {}
            pid = int(body.get("id") or 0)
            with db_conn() as conn:
                row = conn.execute("SELECT * FROM managed_proxies WHERE id=?", (pid,)).fetchone()
                if not row:
                    self._send(404, '{"error":"proxy not found"}')
                    return
                conn.execute("DELETE FROM managed_proxies WHERE id=?", (pid,))
                conn.execute("DELETE FROM node_benchmarks WHERE proxy_name=?", (row["name"],))
                conn.commit()
            record_audit(row["node_id"], "Admin", f"删除代理端点: {row['name']}", 0, client_ip, "deleted", f"by {auth_info['name']}")
            self._send(200, '{"ok":true}')
            return

        self._send(404, '{"error":"not found"}')

    def _handle_agent_report(self):
        tok = self.headers.get("X-Agent-Token", "")
        if AGENT_TOKEN and not hmac.compare_digest(tok, AGENT_TOKEN):
            self._send(403, '{"error":"forbidden"}')
            return
        try:
            payload = self._read_json_body(max_len=524288)
            if not payload:
                self._send(400, '{"error":"invalid payload"}')
                return
            nid = str(payload["node_id"])
            now = int(time.time())
            svcs = payload.get("services", {}).get("units", [])
            proxy_ok = 1 if (svcs and all(s.get("status") == "active" for s in svcs)) else 0
            cpu = payload.get("cpu", {})
            mem = payload.get("memory", {})
            disk = payload.get("disk", {})
            net = payload.get("network", {})
            prb = payload.get("probes", {})
            sites = payload.get("sites") or {}
            events = payload.get("events") or []

            slim_payload = dict(payload)
            slim_payload.pop("events", None)

            with db_conn() as conn:
                if not conn.execute("SELECT 1 FROM managed_nodes WHERE node_id=?", (nid,)).fetchone():
                    self._send(200, '{"ok":true,"ignored":"unmanaged"}')
                    return

                conn.execute("""
                    INSERT INTO nodes(node_id, node_name, provider, region, public_ip, role, last_seen, payload_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(node_id) DO UPDATE SET
                        node_name=excluded.node_name, provider=excluded.provider, region=excluded.region,
                        public_ip=excluded.public_ip, role=excluded.role, last_seen=excluded.last_seen,
                        payload_json=excluded.payload_json
                """, (
                    nid, payload.get("node_name", nid), payload.get("provider", ""),
                    payload.get("region", ""), payload.get("public_ip", ""),
                    payload.get("role", ""), now, json.dumps(slim_payload, ensure_ascii=False),
                ))

                if now - _last_sample_ts.get(nid, 0) >= 15:
                    _last_sample_ts[nid] = now
                    conn.execute("""
                        INSERT INTO samples(node_id, ts, cpu_pct, mem_pct, mem_used_mb, swap_pct, disk_pct, io_tps,
                                            rx_kbps, tx_kbps, google_ms, cf_ms, github_ms, dns_ms, proxy_ok)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        nid, now, cpu.get("busy_pct"), mem.get("used_pct"), mem.get("used_mb"),
                        mem.get("swap_pct"), disk.get("used_pct"), disk.get("io_tps"),
                        net.get("rx_kbps"), net.get("tx_kbps"),
                        prb.get("google_204_ms"), prb.get("cloudflare_ms"), prb.get("github_ms"), prb.get("dns_ms"),
                        proxy_ok,
                    ))
                    update_today_rollup(conn, payload)

                if sites:
                    write_hist = (now - _last_site_hist_ts.get(nid, 0) >= 40)
                    if write_hist:
                        _last_site_hist_ts[nid] = now
                    for skey, sinfo in sites.items():
                        extra = {"api_ms": sinfo.get("api_ms"), "loc": sinfo.get("loc")}
                        conn.execute("""
                            INSERT INTO site_probes(node_id, site_key, ts, ok, code, ttfb_ms, dns_ms, tcp_ms, tls_ms, status, extra_json)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(node_id, site_key) DO UPDATE SET
                                ts=excluded.ts, ok=excluded.ok, code=excluded.code, ttfb_ms=excluded.ttfb_ms,
                                dns_ms=excluded.dns_ms, tcp_ms=excluded.tcp_ms, tls_ms=excluded.tls_ms,
                                status=excluded.status, extra_json=excluded.extra_json
                        """, (
                            nid, skey, now, 1 if sinfo.get("ok") else 0, sinfo.get("code") or 0,
                            sinfo.get("ttfb_ms"), sinfo.get("dns_ms"), sinfo.get("tcp_ms"), sinfo.get("tls_ms"),
                            sinfo.get("status", ""), json.dumps(extra),
                        ))
                        if write_hist:
                            conn.execute(
                                "INSERT INTO site_probe_history(node_id, site_key, ts, ok, ttfb_ms) VALUES (?, ?, ?, ?, ?)",
                                (nid, skey, now, 1 if sinfo.get("ok") else 0, sinfo.get("ttfb_ms")),
                            )

                for ev in events[:50]:
                    conn.execute("""
                        INSERT INTO activity_logs(ts, node_id, proto, target, port, client_ip, action, detail)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        int(ev.get("ts") or now), nid, str(ev.get("proto", ""))[:40],
                        str(ev.get("target", ""))[:180], int(ev.get("port") or 0),
                        str(ev.get("client_ip", ""))[:64], str(ev.get("action", ""))[:32],
                        str(ev.get("detail", ""))[:160],
                    ))

                conn.commit()
            self._send(200, '{"ok":true}')
        except Exception as e:
            self._send(400, json.dumps({"error": str(e)}))

    def _handle_ws_ssh(self, qs, auth_info):
        global _ssh_active
        node_id = (qs.get("node") or [""])[0].strip()
        with db_conn() as conn:
            row = conn.execute("SELECT * FROM managed_nodes WHERE node_id=? AND enabled=1", (node_id,)).fetchone()
        if not row:
            self._send(404, '{"error":"unknown or disabled node"}')
            return
        target = dict(row)

        ws_key = self.headers.get("Sec-WebSocket-Key", "")
        if not ws_key or self.headers.get("Upgrade", "").lower() != "websocket":
            self._send(400, '{"error":"websocket upgrade required"}')
            return
        with _ssh_lock:
            if _ssh_active >= MAX_SSH_SESSIONS:
                self._send(429, '{"error":"too many terminal sessions"}')
                return
            _ssh_active += 1

        try:
            cols = max(40, min(300, int((qs.get("cols") or ["120"])[0])))
            rows = max(12, min(100, int((qs.get("rows") or ["32"])[0])))
        except Exception:
            cols, rows = 120, 32

        accept = base64.b64encode(
            hashlib.sha1((ws_key.strip() + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
        ).decode("ascii")

        sock = self.connection
        self.close_connection = True
        master_fd = None
        proc = None
        client_ip = self.client_address[0] if self.client_address else ""

        try:
            handshake = (
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
            )
            sock.sendall(handshake.encode("ascii"))
            sock.settimeout(30.0)

            if not HAS_PTY:
                _ws_send(sock, "\x1b[33m[OPS://WEB-SSH] Native Windows Python lacks POSIX PTY. Run via Docker Compose or WSL2/Linux to enable interactive WebSSH.\x1b[0m\r\n", opcode=0x2)
                _ws_send(sock, b"", opcode=0x8)
                return

            if not os.path.isfile(SSH_KEY_PATH):
                _ws_send(sock, f"\x1b[31m[OPS://WEB-SSH] SSH private key not found at {SSH_KEY_PATH}.\x1b[0m\r\n", opcode=0x2)
                _ws_send(sock, b"", opcode=0x8)
                return

            _ws_send(sock, f"\x1b[36m[OPS://WEB-SSH] Connecting to {target['node_name']} ({target['ssh_user']}@{target['ssh_host']}:{target['ssh_port']}) ...\x1b[0m\r\n", opcode=0x2)
            record_audit(node_id, "WebSSH", f"SSH 终端 ({target['public_ip']})", target["ssh_port"], client_ip, "connected", f"by {auth_info['name']}")

            os.makedirs(os.path.dirname(os.path.abspath(SSH_KNOWN_HOSTS)), exist_ok=True)
            if not os.path.isfile(SSH_KNOWN_HOSTS):
                open(SSH_KNOWN_HOSTS, "a").close()

            master_fd, slave_fd = pty.openpty()
            fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
            env = {
                "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
                "HOME": os.path.expanduser("~"),
                "TERM": "xterm-256color",
                "LANG": "C.UTF-8",
            }
            ssh_cmd = [
                "ssh", "-tt",
                "-p", str(int(target["ssh_port"] or 22)),
                "-o", "BatchMode=yes",
                "-o", "StrictHostKeyChecking=yes",
                "-o", f"UserKnownHostsFile={SSH_KNOWN_HOSTS}",
                "-o", "ConnectTimeout=8",
                "-o", "ServerAliveInterval=20",
                "-o", "ServerAliveCountMax=3",
                "-i", SSH_KEY_PATH,
                f"{target['ssh_user']}@{target['ssh_host']}",
            ]
            proc = subprocess.Popen(
                ssh_cmd,
                stdin=slave_fd, stdout=slave_fd, stderr=slave_fd,
                preexec_fn=os.setsid, close_fds=True, env=env,
            )
            os.close(slave_fd)
            os.set_blocking(master_fd, False)

            last_act = time.monotonic()
            while True:
                if time.monotonic() - last_act > SSH_IDLE_TIMEOUT:
                    _ws_send(sock, "\r\n\x1b[33m[OPS://WEB-SSH] Idle timeout, session closed.\x1b[0m\r\n", opcode=0x2)
                    break

                tls_pending = hasattr(sock, "pending") and sock.pending() > 0
                if tls_pending:
                    r_list = [sock]
                    try:
                        pr, _, _ = select.select([master_fd], [], [], 0)
                        r_list.extend(pr)
                    except Exception:
                        pass
                else:
                    r_list, _, _ = select.select([sock, master_fd], [], [], 1.0)

                if master_fd in r_list:
                    try:
                        out = os.read(master_fd, 8192)
                        if not out:
                            break
                        _ws_send(sock, out, opcode=0x2)
                        last_act = time.monotonic()
                    except BlockingIOError:
                        pass
                    except OSError:
                        break

                if sock in r_list:
                    opcode, payload = _ws_recv_frame(sock)
                    if opcode is None or opcode == 0x8:
                        break
                    if opcode == 0x9:
                        _ws_send(sock, payload or b"", opcode=0xA)
                        continue
                    if opcode in (0x1, 0x2) and payload:
                        last_act = time.monotonic()
                        try:
                            msg = json.loads(payload.decode("utf-8"))
                            mtype = msg.get("type")
                            if mtype == "input":
                                data_b = msg.get("data", "").encode("utf-8")
                                if data_b:
                                    os.write(master_fd, data_b)
                            elif mtype == "resize":
                                nc = max(20, min(300, int(msg.get("cols", 120))))
                                nr = max(8, min(100, int(msg.get("rows", 32))))
                                fcntl.ioctl(master_fd, termios.TIOCSWINSZ, struct.pack("HHHH", nr, nc, 0, 0))
                                if proc.poll() is None:
                                    try:
                                        os.killpg(proc.pid, signal.SIGWINCH)
                                    except Exception:
                                        pass
                            elif mtype == "ping":
                                _ws_send(sock, b"", opcode=0xA)
                        except Exception:
                            os.write(master_fd, payload)

                if proc.poll() is not None:
                    try:
                        while True:
                            rem = os.read(master_fd, 8192)
                            if not rem:
                                break
                            _ws_send(sock, rem, opcode=0x2)
                    except Exception:
                        pass
                    _ws_send(sock, f"\r\n\x1b[33m[OPS://WEB-SSH] Session exited (code {proc.returncode}).\x1b[0m\r\n", opcode=0x2)
                    if proc.returncode == 255:
                        _ws_send(sock, "\x1b[36m[Hint] 若首次连接报 Host key verification failed 或 Permission denied，请先在「管理控制台」点击「同步 SSH 指纹」并在目标机运行「一键接入脚本」。\x1b[0m\r\n", opcode=0x2)
                    break

            try:
                _ws_send(sock, b"", opcode=0x8)
            except Exception:
                pass
        except Exception as e:
            try:
                _ws_send(sock, f"\r\n\x1b[31m[OPS://WEB-SSH] Error: {e}\x1b[0m\r\n", opcode=0x2)
            except Exception:
                pass
        finally:
            if proc is not None and proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGHUP)
                    proc.wait(timeout=1.5)
                except Exception:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except Exception:
                        pass
            if master_fd is not None:
                try:
                    os.close(master_fd)
                except Exception:
                    pass
            record_audit(node_id, "WebSSH", f"SSH 终端 ({target['public_ip']})", target["ssh_port"], client_ip, "closed", f"by {auth_info['name']}")
            with _ssh_lock:
                _ssh_active = max(0, _ssh_active - 1)


def start_https():
    global _https_active
    if not (TLS_CERT and TLS_KEY and os.path.isfile(TLS_CERT) and os.path.isfile(TLS_KEY)):
        print("[https] TLS cert/key not configured, HTTPS listener disabled", flush=True)
        return
    try:
        httpd = ThreadingHTTPServer((BIND_HOST, HTTPS_PORT), MonitorHandler)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(certfile=TLS_CERT, keyfile=TLS_KEY)
        httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
        _https_active = True
        print(f"[https] Listening on {BIND_HOST}:{HTTPS_PORT}", flush=True)
        httpd.serve_forever()
    except Exception as e:
        print(f"[https] Failed to start on :{HTTPS_PORT}: {e}", flush=True)


def main():
    root_tok = init_db()
    threading.Thread(target=active_prober_loop, daemon=True).start()
    threading.Thread(target=benchmark_scheduler_loop, daemon=True).start()
    if HTTPS_PORT > 0 and TLS_CERT and TLS_KEY:
        threading.Thread(target=start_https, daemon=True).start()
        time.sleep(0.3)

    httpd = ThreadingHTTPServer((BIND_HOST, HTTP_PORT), MonitorHandler)
    primary_base, http_base = resolve_base_urls()
    print("=" * 68, flush=True)
    print("  OPS://VPS-CLUSTER Monitoring & WebSSH Control Plane Started!", flush=True)
    print(f"  HTTP  Listen : http://{BIND_HOST}:{HTTP_PORT}", flush=True)
    if _https_active:
        print(f"  HTTPS Listen : https://{BIND_HOST}:{HTTPS_PORT}", flush=True)
    print(f"  SQLite DB    : {DB_PATH}", flush=True)
    print(f"  Super Admin  : {primary_base}/?token={root_tok}", flush=True)
    if http_base != primary_base:
        print(f"  HTTP Fallback: {http_base}/?token={root_tok}", flush=True)
    print("=" * 68, flush=True)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
