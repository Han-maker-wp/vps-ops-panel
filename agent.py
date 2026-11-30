#!/usr/bin/env python3
"""
Lightweight VPS & Proxy Telemetry Push Agent (Python 3.6+ stdlib only, ~12MB RSS).
- Pushes live CPU / Memory / Swap / Disk / Network / Services / Access Activity every 5s.
- Runs asynchronous 6-site connectivity & AI unlock checks (GitHub, Google, YouTube, X, ChatGPT, Gemini) every 45s.
- Incrementally tails proxy access logs in tmpfs (/run/*) and auto-truncates >2MB.
"""
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

NODE_ID = os.environ.get("MONITOR_NODE_ID", socket.gethostname())
NODE_NAME = os.environ.get("MONITOR_NODE_NAME", NODE_ID)
PROVIDER = os.environ.get("MONITOR_PROVIDER", "VPS")
REGION = os.environ.get("MONITOR_REGION", "")
PUBLIC_IP = os.environ.get("MONITOR_PUBLIC_IP", "")
ROLE = os.environ.get("MONITOR_ROLE", "Managed Host")
SERVER_URL = os.environ.get("MONITOR_SERVER_URL", "http://127.0.0.1:8080/api/report")
AGENT_TOKEN = os.environ.get("MONITOR_AGENT_TOKEN", "")
INTERVAL = int(os.environ.get("MONITOR_INTERVAL", "5"))
SITE_PROBE_INTERVAL = int(os.environ.get("MONITOR_SITE_PROBE_INTERVAL", "45"))
SERVICES = [s.strip() for s in os.environ.get("MONITOR_SERVICES", "").split(",") if s.strip()]

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

_prev_cpu = None
_prev_net = None
_prev_disk = None
_prev_ts = None

_probe_lock = threading.Lock()
_cached_sites = {}
_cached_probes = {}
_log_offsets = {}
_prev_wg_peers = {}
_sb_conn_ip = {}
_last_speed_ts = 0.0
_cached_speed_mbps = None
_static_cache = {"ts": 0, "tuning": {}, "static": {}}


def _build_self_probe_ips():
    ips = {"127.0.0.1", "::1"}
    extra = os.environ.get("MONITOR_SELF_PROBE_IPS", "")
    for ip in extra.split(","):
        if ip.strip():
            ips.add(ip.strip())
    try:
        host = urllib.parse.urlparse(SERVER_URL).hostname
        if host:
            ips.add(host)
            try:
                ips.add(socket.gethostbyname(host))
            except Exception:
                pass
    except Exception:
        pass
    return ips


SELF_PROBE_IPS = _build_self_probe_ips()


def run_cmd(cmd, timeout=4):
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=timeout)
        return (r.stdout or "").strip()
    except Exception:
        return ""


def read_cpu():
    global _prev_cpu
    with open("/proc/stat", "r") as f:
        parts = f.readline().split()
    vals = [int(x) for x in parts[1:11]]
    total = sum(vals)
    idle = vals[3] + vals[4]
    iowait = vals[4]
    steal = vals[7] if len(vals) > 7 else 0
    if _prev_cpu is None:
        _prev_cpu = (total, idle, iowait, steal)
        time.sleep(0.2)
        with open("/proc/stat", "r") as f:
            parts = f.readline().split()
        vals = [int(x) for x in parts[1:11]]
        total = sum(vals)
        idle = vals[3] + vals[4]
        iowait = vals[4]
        steal = vals[7] if len(vals) > 7 else 0
    pt, pi, pio, pst = _prev_cpu
    _prev_cpu = (total, idle, iowait, steal)
    dt = max(total - pt, 1)
    busy = max(0.0, min(100.0, 100.0 * (dt - (idle - pi)) / dt))
    iow_pct = max(0.0, 100.0 * (iowait - pio) / dt)
    stl_pct = max(0.0, 100.0 * (steal - pst) / dt)
    return round(busy, 2), round(iow_pct, 2), round(stl_pct, 2)


def read_mem():
    info = {}
    with open("/proc/meminfo", "r") as f:
        for line in f:
            k, v = line.split(":", 1)
            info[k.strip()] = int(v.strip().split()[0])
    tot = info.get("MemTotal", 1)
    avail = info.get("MemAvailable", info.get("MemFree", 0))
    used = max(0, tot - avail)
    sw_tot = info.get("SwapTotal", 0)
    sw_free = info.get("SwapFree", 0)
    sw_used = max(0, sw_tot - sw_free)
    return {
        "total_mb": round(tot / 1024, 1),
        "used_mb": round(used / 1024, 1),
        "avail_mb": round(avail / 1024, 1),
        "used_pct": round(100.0 * used / max(tot, 1), 2),
        "swap_total_mb": round(sw_tot / 1024, 1),
        "swap_used_mb": round(sw_used / 1024, 1),
        "swap_pct": round(100.0 * sw_used / sw_tot, 2) if sw_tot > 0 else 0.0,
    }


def read_disk():
    global _prev_disk, _prev_ts
    du = shutil.disk_usage("/")
    io_tps = 0.0
    wr_kbps = 0.0
    now = time.monotonic()
    try:
        reads = writes = w_sec = 0
        with open("/proc/diskstats", "r") as f:
            for line in f:
                p = line.split()
                if len(p) >= 14 and re.match(r"^(sd[a-z]|vd[a-z]|xvd[a-z]|nvme\d+n\d+)$", p[2]):
                    reads += int(p[3])
                    writes += int(p[7])
                    w_sec += int(p[9])
        if _prev_disk is not None and _prev_ts is not None:
            dt = max(now - _prev_ts, 0.5)
            pr, pw, pws = _prev_disk
            io_tps = round(max(0, (reads - pr) + (writes - pw)) / dt, 2)
            wr_kbps = round(max(0, (w_sec - pws) * 0.5) / dt, 2)
        _prev_disk = (reads, writes, w_sec)
    except Exception:
        pass
    return {
        "total_gb": round(du.total / (1024 ** 3), 2),
        "used_gb": round(du.used / (1024 ** 3), 2),
        "free_gb": round(du.free / (1024 ** 3), 2),
        "used_pct": round(100.0 * du.used / max(du.total, 1), 2),
        "io_tps": io_tps,
        "wr_kbps": wr_kbps,
    }


def primary_nic():
    out = run_cmd(["ip", "-4", "route", "show", "default"])
    m = re.search(r"\bdev\s+(\S+)", out)
    if m:
        return m.group(1)
    try:
        with open("/proc/net/dev", "r") as f:
            for line in f:
                if ":" in line:
                    iface = line.split(":", 1)[0].strip()
                    if iface not in ("lo", "docker0") and not iface.startswith(("veth", "br-")):
                        return iface
    except Exception:
        pass
    return "eth0"


def read_net(nic):
    global _prev_net, _prev_ts
    rx_b = tx_b = rx_err = tx_err = rx_drop = tx_drop = 0
    with open("/proc/net/dev", "r") as f:
        for line in f:
            if ":" not in line:
                continue
            iface, data = line.split(":", 1)
            if iface.strip() == nic:
                cols = [int(x) for x in data.split()]
                rx_b, rx_err, rx_drop = cols[0], cols[2], cols[3]
                tx_b, tx_err, tx_drop = cols[8], cols[10], cols[11]
                break
    now = time.monotonic()
    rx_kbps = tx_kbps = 0.0
    if _prev_net is not None and _prev_ts is not None:
        dt = max(now - _prev_ts, 0.5)
        rx_kbps = round(max(0, rx_b - _prev_net[0]) / 1024.0 / dt, 2)
        tx_kbps = round(max(0, tx_b - _prev_net[1]) / 1024.0 / dt, 2)
    _prev_net = (rx_b, tx_b)
    _prev_ts = now
    return {
        "nic": nic,
        "rx_bytes_total": rx_b,
        "tx_bytes_total": tx_b,
        "rx_kbps": rx_kbps,
        "tx_kbps": tx_kbps,
        "errors": rx_err + tx_err,
        "drops": rx_drop + tx_drop,
    }


def read_net_tuning_cached(nic):
    now = time.monotonic()
    if now - _static_cache["ts"] < 30 and _static_cache["tuning"]:
        return _static_cache["tuning"]
    cc = run_cmd(["sysctl", "-n", "net.ipv4.tcp_congestion_control"])
    qdisc_raw = run_cmd(["tc", "qdisc", "show", "dev", nic])
    if "qdisc fq " in qdisc_raw:
        qdisc = "fq"
    elif "qdisc fq_codel " in qdisc_raw:
        qdisc = "fq_codel"
    else:
        qdisc = qdisc_raw.split()[1] if len(qdisc_raw.split()) > 1 else "unknown"
    rmem = run_cmd(["sysctl", "-n", "net.core.rmem_max"])
    tfo = run_cmd(["sysctl", "-n", "net.ipv4.tcp_fastopen"])
    route = run_cmd(["ip", "-4", "route", "show", "default"])
    cwnd_m = re.search(r"initcwnd\s+(\d+)", route)
    mtu_m = re.search(r"mtu\s+(\d+)", run_cmd(["ip", "link", "show", "dev", nic]))
    tun = {
        "cc": cc or "unknown",
        "qdisc": qdisc,
        "rmem_max_mb": round(int(rmem) / (1024 * 1024), 1) if rmem.isdigit() else 0,
        "tfo": tfo,
        "initcwnd": int(cwnd_m.group(1)) if cwnd_m else 10,
        "mtu": int(mtu_m.group(1)) if mtu_m else 1500,
    }
    _static_cache["tuning"] = tun
    _static_cache["ts"] = now
    return tun


def read_services():
    res = []
    ss_tcp = run_cmd(["ss", "-Htn", "state", "established"])
    ss_udp = run_cmd(["ss", "-Hun"])
    tcp_est = len([l for l in ss_tcp.splitlines() if l.strip()])
    port_443_conns = len([l for l in ss_tcp.splitlines() if ":443 " in l or ":443\t" in l])
    for svc in SERVICES:
        state = run_cmd(["systemctl", "is-active", svc]) or "unknown"
        res.append({"name": svc, "status": state})
    wg_info = None
    if any("wg" in s for s in SERVICES):
        wg_out = run_cmd(["wg", "show", "wg0"])
        if wg_out:
            peers = wg_out.count("peer:")
            handshakes = len(re.findall(r"latest handshake:", wg_out))
            wg_mtu_m = re.search(r"mtu\s+(\d+)", run_cmd(["ip", "link", "show", "dev", "wg0"]))
            wg_info = {
                "peers": peers,
                "active_handshakes": handshakes,
                "mtu": int(wg_mtu_m.group(1)) if wg_mtu_m else 0,
            }
    return {
        "units": res,
        "tcp_established": tcp_est,
        "port_443_conns": port_443_conns,
        "udp_sockets": len([l for l in ss_udp.splitlines() if l.strip()]),
        "wg": wg_info,
    }


def curl_probe(url, timeout=6, want_body=False):
    cmd = [
        "curl", "-4", "-sS", "--max-time", str(timeout),
        "-A", UA,
        "-w", "\n__META__ %{http_code} %{time_namelookup} %{time_connect} %{time_appconnect} %{time_starttransfer} %{time_total}",
        url,
    ]
    if not want_body:
        cmd.extend(["-o", "/dev/null"])
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=timeout + 2)
        out = r.stdout or ""
        if "__META__ " not in out:
            return {"ok": False, "code": 0, "ttfb_ms": None, "status": "TIMEOUT"}
        body, meta = out.rsplit("__META__ ", 1)
        p = meta.strip().split()
        code = int(p[0])
        dns_ms = round(float(p[1]) * 1000, 1)
        conn_ms = round(float(p[2]) * 1000, 1)
        tls_ms = round(float(p[3]) * 1000, 1)
        ttfb_ms = round(float(p[4]) * 1000, 1)
        total_ms = round(float(p[5]) * 1000, 1)
        return {
            "ok": code > 0,
            "code": code,
            "dns_ms": dns_ms,
            "tcp_ms": round(max(0.0, conn_ms - dns_ms), 1),
            "tls_ms": round(max(0.0, tls_ms - conn_ms), 1),
            "ttfb_ms": ttfb_ms,
            "total_ms": total_ms,
            "body": body[:4096] if want_body else "",
        }
    except Exception:
        return {"ok": False, "code": 0, "ttfb_ms": None, "status": "ERROR", "body": ""}


def run_six_site_probes():
    results = {}

    r = curl_probe("https://github.com", timeout=6)
    results["github"] = {
        "name": "GitHub", "code": r["code"], "ttfb_ms": r["ttfb_ms"],
        "dns_ms": r.get("dns_ms"), "tcp_ms": r.get("tcp_ms"), "tls_ms": r.get("tls_ms"),
        "ok": r["code"] in (200, 301, 302),
        "status": "OK" if r["code"] in (200, 301, 302) else f"HTTP {r['code']}" if r["code"] else "TIMEOUT",
    }

    r = curl_probe("https://www.google.com/generate_204", timeout=5)
    results["google"] = {
        "name": "Google", "code": r["code"], "ttfb_ms": r["ttfb_ms"],
        "dns_ms": r.get("dns_ms"), "tcp_ms": r.get("tcp_ms"), "tls_ms": r.get("tls_ms"),
        "ok": r["code"] in (200, 204),
        "status": "OK" if r["code"] in (200, 204) else f"HTTP {r['code']}" if r["code"] else "TIMEOUT",
    }

    r = curl_probe("https://www.youtube.com/generate_204", timeout=5)
    results["youtube"] = {
        "name": "YouTube", "code": r["code"], "ttfb_ms": r["ttfb_ms"],
        "dns_ms": r.get("dns_ms"), "tcp_ms": r.get("tcp_ms"), "tls_ms": r.get("tls_ms"),
        "ok": r["code"] in (200, 204),
        "status": "OK" if r["code"] in (200, 204) else f"HTTP {r['code']}" if r["code"] else "TIMEOUT",
    }

    r = curl_probe("https://x.com", timeout=6)
    results["x"] = {
        "name": "X", "code": r["code"], "ttfb_ms": r["ttfb_ms"],
        "dns_ms": r.get("dns_ms"), "tcp_ms": r.get("tcp_ms"), "tls_ms": r.get("tls_ms"),
        "ok": r["code"] in (200, 301, 302, 400),
        "status": "OK" if r["code"] in (200, 301, 302) else f"HTTP {r['code']}" if r["code"] else "TIMEOUT",
    }

    tr = curl_probe("https://chatgpt.com/cdn-cgi/trace", timeout=6, want_body=True)
    api = curl_probe("https://api.openai.com/v1/models", timeout=6, want_body=True)
    loc_m = re.search(r"loc=([A-Z]{2})", tr.get("body", ""))
    loc = loc_m.group(1) if loc_m else ""
    api_body = api.get("body", "")
    if api["code"] == 401 and "unsupported_country" not in api_body.lower():
        cg_ok = True
        cg_status = f"UNLOCKED ({loc})" if loc else "UNLOCKED"
    elif tr["code"] == 200 and api["code"] == 403 and "unsupported_country" in api_body.lower():
        cg_ok = False
        cg_status = f"GEO-BLOCK ({loc})" if loc else "GEO-BLOCK"
    elif tr["code"] == 200:
        cg_ok = True
        cg_status = f"WEB OK ({loc})" if loc else "WEB OK"
    else:
        cg_ok = False
        cg_status = f"HTTP {api['code'] or tr['code']}" if (api["code"] or tr["code"]) else "TIMEOUT"
    results["chatgpt"] = {
        "name": "ChatGPT", "code": tr["code"] or api["code"], "ttfb_ms": tr["ttfb_ms"] or api["ttfb_ms"],
        "dns_ms": tr.get("dns_ms"), "tcp_ms": tr.get("tcp_ms"), "tls_ms": tr.get("tls_ms"),
        "api_ms": api.get("ttfb_ms"), "loc": loc,
        "ok": cg_ok, "status": cg_status,
    }

    gm = curl_probe("https://gemini.google.com/app", timeout=6, want_body=True)
    gbody = gm.get("body", "").lower()
    if gm["code"] in (200, 302) and "not available in your country" not in gbody:
        gm_ok = True
        gm_status = "UNLOCKED"
    elif gm["code"] > 0:
        gm_ok = False
        gm_status = "RESTRICTED" if "not available" in gbody else f"HTTP {gm['code']}"
    else:
        gm_ok = False
        gm_status = "TIMEOUT"
    results["gemini"] = {
        "name": "Gemini", "code": gm["code"], "ttfb_ms": gm["ttfb_ms"],
        "dns_ms": gm.get("dns_ms"), "tcp_ms": gm.get("tcp_ms"), "tls_ms": gm.get("tls_ms"),
        "ok": gm_ok, "status": gm_status,
    }

    return results


def dns_probe_ms(host="www.google.com"):
    t0 = time.monotonic()
    try:
        socket.getaddrinfo(host, 443, socket.AF_INET)
        return round((time.monotonic() - t0) * 1000.0, 1)
    except Exception:
        return None


def measure_direct_speed_mbps():
    try:
        r = subprocess.run(
            ["curl", "-4", "-sS", "-o", "/dev/null", "--max-time", "8",
             "-w", "%{http_code} %{speed_download}",
             "https://speed.cloudflare.com/__down?bytes=2000000"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=10,
        )
        p = (r.stdout or "").strip().split()
        if len(p) == 2 and p[0] == "200":
            return round(float(p[1]) * 8.0 / 1_000_000.0, 1)
    except Exception:
        pass
    return None


def probe_thread_loop():
    global _last_speed_ts, _cached_speed_mbps
    has_wg = any("wg" in s for s in SERVICES)
    while True:
        try:
            sites = run_six_site_probes()
            dns_ms = dns_probe_ms()
            cf = curl_probe("https://1.1.1.1/cdn-cgi/trace", timeout=5)
            now_m = time.monotonic()
            if has_wg and (now_m - _last_speed_ts >= 300 or _cached_speed_mbps is None):
                sp = measure_direct_speed_mbps()
                if sp is not None:
                    _cached_speed_mbps = sp
                    _last_speed_ts = now_m
            probes = {
                "google_204_ms": sites["google"]["ttfb_ms"],
                "cloudflare_ms": cf["ttfb_ms"],
                "github_ms": sites["github"]["ttfb_ms"],
                "dns_ms": dns_ms,
                "direct_speed_mbps": _cached_speed_mbps,
                "ts": int(time.time()),
            }
            with _probe_lock:
                _cached_sites.clear()
                _cached_sites.update(sites)
                _cached_probes.clear()
                _cached_probes.update(probes)
        except Exception:
            pass
        time.sleep(SITE_PROBE_INTERVAL)


def _tail_new_lines(path, max_bytes=2 * 1024 * 1024):
    if not os.path.isfile(path):
        return []
    try:
        st = os.stat(path)
        off = _log_offsets.get(path)
        if off is None:
            _log_offsets[path] = st.st_size
            return []
        if st.st_size < off:
            off = 0
        lines = []
        if st.st_size > off:
            with open(path, "r", errors="replace") as f:
                f.seek(off)
                chunk = f.read(262144)
                _log_offsets[path] = f.tell()
                lines = chunk.splitlines()
        if st.st_size > max_bytes:
            try:
                os.truncate(path, 0)
                _log_offsets[path] = 0
            except Exception:
                pass
        return lines
    except Exception:
        return []


def _split_host_port(addr):
    addr = addr.strip()
    if addr.startswith("[") and "]:" in addr:
        h, p = addr.rsplit("]:", 1)
        return h.lstrip("["), int(p) if p.isdigit() else 0
    if ":" in addr:
        h, p = addr.rsplit(":", 1)
        return h, int(p) if p.isdigit() else 0
    return addr, 0


def collect_activity_events():
    events = []
    now = int(time.time())
    seen = set()

    def add_ev(proto, target, port, client_ip, action, detail=""):
        if not target:
            return
        key = (proto, target, port, action)
        if key in seen or len(events) >= 40:
            return
        seen.add(key)
        events.append({
            "ts": now,
            "proto": proto,
            "target": target[:180],
            "port": port,
            "client_ip": client_ip[:64],
            "action": action,
            "detail": detail[:160],
        })

    # 1. Xray tmpfs access log (/run/xray/access.log)
    for line in _tail_new_lines("/run/xray/access.log"):
        m = re.search(r"from\s+(?:tcp:|udp:)?([\d\.a-fA-F:]+?)(?::\d+)?\s+(accepted|rejected)\s+(?:tcp:|udp:)?(\S+)", line)
        if m:
            cip, act, dst = m.group(1), m.group(2), m.group(3)
            if cip in SELF_PROBE_IPS:
                continue
            if act == "rejected" and "invalid" in line:
                continue
            h, p = _split_host_port(dst)
            add_ev("VLESS-Vision", h, p, cip, act, "Xray")

    # 2. Hysteria2 tmpfs log (/run/hysteria-access.log)
    for line in _tail_new_lines("/run/hysteria-access.log"):
        if "TCP request" in line or "UDP request" in line:
            rm = re.search(r'"reqAddr":\s*"([^"]+)"', line)
            am = re.search(r'"addr":\s*"([^":]+)', line)
            cip = am.group(1) if am else ""
            if cip in SELF_PROBE_IPS:
                continue
            if rm:
                h, p = _split_host_port(rm.group(1))
                proto = "Hysteria2-UDP" if "UDP request" in line else "Hysteria2"
                add_ev(proto, h, p, cip, "accepted", "Hysteria2")
        elif "client connected" in line:
            am = re.search(r'"addr":\s*"([^":]+)', line)
            cip = am.group(1) if am else ""
            if cip in SELF_PROBE_IPS:
                continue
            add_ev("Hysteria2", "会话上线 (QUIC Connected)", 8443, cip, "connected", "Hy2 客户端接入")

    # 3. sing-box tmpfs log (/run/sing-box-access.log)
    for line in _tail_new_lines("/run/sing-box-access.log"):
        cm = re.search(r"\[(\d+)\s+[^\]]+\]\s+inbound/(vless|hysteria2)\[[^\]]+\]:.*inbound connection from\s+([^\s:]+)", line)
        if cm:
            if len(_sb_conn_ip) > 500:
                _sb_conn_ip.clear()
            _sb_conn_ip[cm.group(1)] = cm.group(3)
            continue
        if "inbound connection to " in line:
            m = re.search(r"\[(\d+)\s+[^\]]+\]\s+inbound/(vless|hysteria2)\[[^\]]+\]:.*inbound connection to\s+(\S+)", line)
            if m:
                cid, ptype, dst = m.group(1), m.group(2), m.group(3)
                cip = _sb_conn_ip.get(cid, "")
                if cip in SELF_PROBE_IPS:
                    continue
                proto = "VLESS-Reality" if ptype == "vless" else "Hysteria2"
                h, p = _split_host_port(dst)
                add_ev(proto, h, p, cip, "accepted", "sing-box")

    # 4. WireGuard peer traffic delta
    if any("wg" in s for s in SERVICES):
        dump = run_cmd(["wg", "show", "wg0", "dump"])
        for line in dump.splitlines()[1:]:
            cols = line.split("\t")
            if len(cols) >= 7:
                pk, ep, allow_ip, hs, rx, tx = cols[0][:10], cols[2], cols[3], int(cols[4]), int(cols[5]), int(cols[6])
                prev = _prev_wg_peers.get(pk)
                _prev_wg_peers[pk] = (hs, rx, tx)
                if prev is not None and (rx > prev[1] + 4096 or tx > prev[2] + 4096 or (hs > prev[0] and hs > 0)):
                    drx = round((rx - prev[1]) / 1024, 1)
                    dtx = round((tx - prev[2]) / 1024, 1)
                    cip = ep.split(":")[0] if ":" in ep else ep
                    add_ev("WireGuard", f"WG Peer {allow_ip}", 51820, cip, "traffic", f"↓{drx}KB ↑{dtx}KB")

    return events


def read_static_info():
    uptime_s = 0.0
    try:
        with open("/proc/uptime") as f:
            uptime_s = float(f.read().split()[0])
    except Exception:
        pass
    load1, load5, load15 = os.getloadavg()
    if not _static_cache["static"]:
        model = ""
        try:
            with open("/proc/cpuinfo") as f:
                for line in f:
                    if line.startswith("model name"):
                        model = line.split(":", 1)[1].strip()
                        break
        except Exception:
            pass
        _static_cache["static"] = {
            "hostname": socket.gethostname(),
            "cpus": os.cpu_count() or 1,
            "cpu_model": model,
            "kernel": os.uname().release,
        }
    st = dict(_static_cache["static"])
    st.update({
        "uptime_sec": int(uptime_s),
        "load1": round(load1, 2),
        "load5": round(load5, 2),
        "load15": round(load15, 2),
    })
    return st


def collect():
    nic = primary_nic()
    cpu_busy, cpu_iow, cpu_steal = read_cpu()
    with _probe_lock:
        probes = dict(_cached_probes)
        sites = dict(_cached_sites)
    return {
        "ts": int(time.time()),
        "node_id": NODE_ID,
        "node_name": NODE_NAME,
        "provider": PROVIDER,
        "region": REGION,
        "public_ip": PUBLIC_IP,
        "role": ROLE,
        "system": read_static_info(),
        "cpu": {"busy_pct": cpu_busy, "iowait_pct": cpu_iow, "steal_pct": cpu_steal},
        "memory": read_mem(),
        "disk": read_disk(),
        "network": read_net(nic),
        "tuning": read_net_tuning_cached(nic),
        "services": read_services(),
        "probes": probes,
        "sites": sites,
        "events": collect_activity_events(),
    }


def push(payload):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        SERVER_URL,
        data=data,
        headers={
            "Content-Type": "application/json",
            "X-Agent-Token": AGENT_TOKEN,
            "User-Agent": f"vps-agent/{NODE_ID}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=6) as r:
        return r.status


def main():
    threading.Thread(target=probe_thread_loop, daemon=True).start()
    collect()
    time.sleep(1)
    while True:
        t0 = time.monotonic()
        try:
            push(collect())
        except Exception as e:
            print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] push error: {e}", flush=True)
        elapsed = time.monotonic() - t0
        time.sleep(max(1.5, INTERVAL - elapsed))


if __name__ == "__main__":
    main()
