#!/usr/bin/env python3
"""End-to-end regression tests for VPS/Proxy CRUD, Clash/Base64 subscriptions, and DB lock safety."""
import base64
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

try:
    import yaml
except ImportError:
    yaml = None

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER_PY = os.path.join(REPO_ROOT, "server.py")


class ProxyEndpointRegressionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp_dir = tempfile.mkdtemp(prefix="vps_ops_panel_test_")
        cls.db_path = os.path.join(cls.tmp_dir, "test.db")
        cls.admin_token = "test_super_admin_token_001"
        cls.agent_token = "test_agent_token_001"

        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        cls.port = sock.getsockname()[1]
        sock.close()

        env = os.environ.copy()
        env.update({
            "MONITOR_DB": cls.db_path,
            "MONITOR_STATIC": REPO_ROOT,
            "MONITOR_SSH_KEY": os.path.join(cls.tmp_dir, "ssh", "id_ed25519"),
            "MONITOR_HTTP_PORT": str(cls.port),
            "MONITOR_HTTPS_PORT": "0",
            "MONITOR_PANEL_TOKEN": cls.admin_token,
            "MONITOR_AGENT_TOKEN": cls.agent_token,
            "MONITOR_SEED_LOCAL_HOST": "0",
            "MONITOR_BENCH_INTERVAL": "86400",
        })
        cls.proc = subprocess.Popen(
            [sys.executable, SERVER_PY],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        cls.base = f"http://127.0.0.1:{cls.port}"

        ready = False
        for _ in range(50):
            try:
                urllib.request.urlopen(f"{cls.base}/api/admin/nodes?token={cls.admin_token}", timeout=1)
                ready = True
                break
            except Exception:
                time.sleep(0.1)
        if not ready:
            cls.tearDownClass()
            raise RuntimeError("Panel server did not become ready in time")

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, "proc", None):
            cls.proc.terminate()
            try:
                cls.proc.wait(timeout=3)
            except Exception:
                cls.proc.kill()
            if cls.proc.stdout:
                cls.proc.stdout.close()
        if getattr(cls, "tmp_dir", None):
            shutil.rmtree(cls.tmp_dir, ignore_errors=True)

    def api(self, path, data=None, token=None, timeout=3.0):
        tok = self.admin_token if token is None else token
        sep = "&" if "?" in path else "?"
        url = f"{self.base}{path}{sep}token={tok}"
        req = urllib.request.Request(url, method="POST" if data is not None else "GET")
        raw = None
        if data is not None:
            req.add_header("Content-Type", "application/json")
            raw = json.dumps(data).encode("utf-8")
        try:
            with urllib.request.urlopen(req, data=raw, timeout=timeout) as r:
                return r.status, r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8")
            e.close()
            return e.code, body

    def _assert_valid_clash_yaml(self, text):
        if yaml is None:
            return None
        parsed = yaml.safe_load(text)
        self.assertIsInstance(parsed, dict)
        proxy_names = {p["name"] for p in (parsed.get("proxies") or [])}
        group_names = {g["name"] for g in (parsed.get("proxy-groups") or [])}
        valid_targets = proxy_names | group_names | {"DIRECT", "REJECT"}
        for g in parsed.get("proxy-groups") or []:
            for member in g.get("proxies") or []:
                self.assertIn(
                    member,
                    valid_targets,
                    f"Group '{g['name']}' references missing proxy '{member}'. Defined proxies: {proxy_names}",
                )
        return parsed

    def test_full_proxy_lifecycle_and_regressions(self):
        # 1. Create a managed VPS node
        st, body = self.api("/api/admin/nodes/save", {
            "node_id": "jp_test",
            "node_name": "JP-Tokyo-Test",
            "public_ip": "198.51.100.10",
            "provider": "Vultr",
            "region": "ap-tokyo",
            "ssh_host": "127.0.0.1",
            "ssh_user": "ubuntu",
            "ssh_port": 22,
            "tcp_probe_port": 443,
            "services": "xray,hysteria-server",
            "enabled": True,
        })
        self.assertEqual(st, 200, body)

        # Verify onboarding script embeds dedicated public key and agent token
        st, script = self.api("/api/admin/install-agent.sh?node=jp_test")
        self.assertEqual(st, 200)
        self.assertIn(f"MONITOR_AGENT_TOKEN={self.agent_token}", script)
        self.assertIn("authorized_keys", script)

        # 2. Reject nonexistent node_id and nonexistent edit id
        st, body = self.api("/api/admin/proxies/save", {
            "node_id": "does_not_exist",
            "name": "Orphan-Proxy",
            "proto": "Hysteria2",
            "port": "8443/udp",
            "uri": "hysteria2://u:p@198.51.100.10:8443/?sni=jp.example.com",
        })
        self.assertEqual(st, 400, body)

        st, body = self.api("/api/admin/proxies/save", {
            "id": 999999,
            "node_id": "jp_test",
            "name": "Missing-ID",
            "proto": "Hysteria2",
            "port": "8443/udp",
            "uri": "hysteria2://u:p@198.51.100.10:8443/?sni=jp.example.com",
        })
        self.assertEqual(st, 404, body)

        # 3. Add multiple protocol endpoints with auto Clash YAML conversion
        ss_userinfo = base64.urlsafe_b64encode(b"aes-256-gcm:ss_secret!").decode().rstrip("=")
        ss_legacy = base64.urlsafe_b64encode(b"chacha20-ietf-poly1305:legacy_pw@198.51.100.10:8389").decode().rstrip("=")
        test_proxies = [
            {
                "name": "JP-Hy2",
                "proto": "Hysteria2",
                "port": "8443/udp",
                "uri": "hysteria2://u1:p%231@198.51.100.10:8443/?sni=jp.example.com&alpn=h3&obfs=salamander&obfs-password=obfspw#JP-Hy2",
            },
            {
                "name": "JP-Hy2-Alias",
                "proto": "Hysteria2",
                "port": "8444/udp",
                "uri": "hy2://singlepass@198.51.100.10:8444/?sni=jp.example.com&insecure=1#JP-Hy2-Alias",
            },
            {
                "name": "JP-VLESS-Reality",
                "proto": "VLESS-Reality",
                "port": "443/tcp",
                "uri": "vless://11111111-2222-3333-4444-555555555555@198.51.100.10:443?encryption=none&flow=xtls-rprx-vision&security=reality&sni=www.microsoft.com&fp=chrome&pbk=TESTPBK&sid=abcd&type=tcp#JP-VLESS-Reality",
            },
            {
                "name": "JP-VLESS-WS",
                "proto": "VLESS-Vision",
                "port": "443/tcp",
                "uri": "vless://11111111-2222-3333-4444-555555555555@198.51.100.10:443?security=tls&sni=ws.example.com&type=ws&path=/ws&host=ws.example.com#JP-VLESS-WS",
            },
            {
                "name": "JP-Trojan",
                "proto": "Trojan",
                "port": "443/tcp",
                "uri": "trojan://trojanpass@198.51.100.10:443?sni=jp.example.com&allowInsecure=0#JP-Trojan",
            },
            {
                "name": "JP-SS-SIP002",
                "proto": "Shadowsocks",
                "port": "8388/tcp",
                "uri": f"ss://{ss_userinfo}@198.51.100.10:8388#JP-SS-SIP002",
            },
            {
                "name": "JP-SS-Legacy",
                "proto": "Shadowsocks",
                "port": "8389/tcp",
                "uri": f"ss://{ss_legacy}#JP-SS-Legacy",
            },
            {
                "name": "JP-TUIC",
                "proto": "TUIC",
                "port": "9443/udp",
                "uri": "tuic://22222222-3333-4444-5555-666666666666:tuicpw@198.51.100.10:9443?sni=jp.example.com&alpn=h3&congestion_control=bbr#JP-TUIC",
            },
        ]
        for item in test_proxies:
            payload = dict(item, node_id="jp_test", clash_snippet="", benchmark_enabled=True, enabled=True)
            st, body = self.api("/api/admin/proxies/save", payload)
            self.assertEqual(st, 200, f"{item['name']}: {body}")
            self.assertTrue(json.loads(body)["auto_clash"], f"auto_clash should be True for {item['name']}")

        # 4. Regression: Duplicate proxy name returns 409 and MUST NOT lock subsequent DB requests
        st, body = self.api("/api/admin/proxies/save", {
            "node_id": "jp_test",
            "name": "JP-Hy2",
            "proto": "Hysteria2",
            "port": "8443/udp",
            "uri": "hysteria2://dup@198.51.100.10:8443/#dup",
        })
        self.assertEqual(st, 409, body)

        t0 = time.monotonic()
        st, nodes_body = self.api("/api/admin/nodes", timeout=2.0)
        self.assertEqual(st, 200, nodes_body)
        self.assertLess(time.monotonic() - t0, 1.5, "DB locked after 409 IntegrityError on proxy save")

        # 5. Regression: Duplicate token creation returns 409 and MUST NOT lock subsequent requests
        st, body = self.api("/api/admin/tokens/create", {
            "name": "Viewer-Test",
            "role": "viewer",
            "custom_token": "viewer_custom_tok_999",
        })
        self.assertEqual(st, 200, body)
        st, body = self.api("/api/admin/tokens/create", {
            "name": "Viewer-Dup",
            "role": "viewer",
            "custom_token": "viewer_custom_tok_999",
        })
        self.assertEqual(st, 409, body)
        st, tok_body = self.api("/api/admin/tokens", timeout=2.0)
        self.assertEqual(st, 200, tok_body)

        # RBAC check: viewer cannot save proxy, but can fetch subscription
        st, _ = self.api("/api/admin/proxies/save", {
            "node_id": "jp_test",
            "name": "Blocked-By-RBAC",
            "proto": "Hysteria2",
            "port": "8443/udp",
            "uri": "hysteria2://a@198.51.100.10:8443/",
        }, token="viewer_custom_tok_999")
        self.assertEqual(st, 403)
        st, _ = self.api("/sub/clash", token="viewer_custom_tok_999")
        self.assertEqual(st, 200)

        # 6. Regression: Rename proxy while keeping old clash_snippet + special YAML chars + benchmark migration
        proxies = json.loads(nodes_body)["nodes"][0]["proxies"]
        hy2 = [p for p in proxies if p["name"] == "JP-Hy2"][0]

        # Seed a benchmark row under the old proxy name
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "INSERT INTO node_benchmarks(proxy_name, host_node_id, proto, port, ts, ok, score) VALUES (?,?,?,?,?,?,?)",
            ("JP-Hy2", "jp_test", "Hysteria2", "8443/udp", int(time.time()), 1, 95.0),
        )
        conn.commit()
        conn.close()

        renamed = "HK #1: 极速 [Hy2] 'VIP'"
        st, body = self.api("/api/admin/proxies/save", {
            "id": hy2["id"],
            "node_id": "jp_test",
            "name": renamed,
            "proto": "Hysteria2",
            "port": "8443/udp",
            "uri": hy2["uri"],
            "clash_snippet": hy2["clash_snippet"],  # Intentionally still has old "- name: JP-Hy2"
            "note": "renamed with special chars",
            "benchmark_enabled": True,
            "enabled": True,
        })
        self.assertEqual(st, 200, body)

        # Verify benchmark record migrated cleanly
        conn = sqlite3.connect(self.db_path)
        b_names = [r[0] for r in conn.execute("SELECT proxy_name FROM node_benchmarks").fetchall()]
        conn.close()
        self.assertEqual(b_names, [renamed])

        # 7. Manual snippet with flow style & extra indentation must also sync name cleanly
        st, body = self.api("/api/admin/proxies/save", {
            "node_id": "jp_test",
            "name": "Manual-Flow-Proxy",
            "proto": "Shadowsocks",
            "port": "8390/tcp",
            "uri": f"ss://{ss_userinfo}@198.51.100.10:8390",
            "clash_snippet": "  - {name: Wrong-Old-Name, type: ss, server: 198.51.100.10, port: 8390, cipher: aes-256-gcm, password: 'pw'}",
            "benchmark_enabled": True,
            "enabled": True,
        })
        self.assertEqual(st, 200, body)

        # 8. Validate /sub/clash YAML integrity and proxy-group cross-references
        st, clash_yaml = self.api("/sub/clash")
        self.assertEqual(st, 200)
        parsed = self._assert_valid_clash_yaml(clash_yaml)
        if parsed is not None:
            names = [p["name"] for p in parsed["proxies"]]
            self.assertIn(renamed, names)
            self.assertNotIn("JP-Hy2", names)
            self.assertIn("Manual-Flow-Proxy", names)
            self.assertIn("JP-Trojan", names)
            self.assertIn("JP-SS-SIP002", names)
            self.assertIn("JP-SS-Legacy", names)
            self.assertIn("JP-TUIC", names)

        # 9. Validate /sub/v2ray contains all URIs including hy2://
        st, b64_sub = self.api("/sub/v2ray")
        self.assertEqual(st, 200)
        uris = base64.b64decode(b64_sub).decode("utf-8").strip().splitlines()
        self.assertTrue(any(u.startswith("hy2://") for u in uris))
        self.assertTrue(any(u.startswith("trojan://") for u in uris))
        self.assertTrue(any(u.startswith("ss://") for u in uris))
        self.assertTrue(any(u.startswith("tuic://") for u in uris))

        # 10. Delete renamed proxy and verify removal from subscription & benchmarks
        st, body = self.api("/api/admin/proxies/delete", {"id": hy2["id"]})
        self.assertEqual(st, 200, body)
        st, clash_after = self.api("/sub/clash")
        self.assertEqual(st, 200)
        parsed_after = self._assert_valid_clash_yaml(clash_after)
        if parsed_after is not None:
            self.assertNotIn(renamed, [p["name"] for p in parsed_after["proxies"]])


class ClashSnippetHelperUnitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if REPO_ROOT not in sys.path:
            sys.path.insert(0, REPO_ROOT)
        import server as srv
        cls.srv = srv

    def test_sync_name_preserves_nested_fields(self):
        snippet = """proxies:
  - name: OldName
    type: vless
    server: 198.51.100.10
    port: 443
    network: grpc
    grpc-opts:
      grpc-service-name: my-grpc-svc
"""
        synced = self.srv._sync_clash_snippet_name(snippet, "New: #1 [Node]")
        indented = self.srv._indent_clash_snippet(synced)
        self.assertIn("grpc-service-name: my-grpc-svc", indented)
        if yaml is not None:
            parsed = yaml.safe_load("proxies:\n" + indented + "\n")
            self.assertEqual(parsed["proxies"][0]["name"], "New: #1 [Node]")
            self.assertEqual(parsed["proxies"][0]["grpc-opts"]["grpc-service-name"], "my-grpc-svc")

    def test_sync_name_without_name_field_or_dash(self):
        snippet = "type: trojan\nserver: 198.51.100.10\nport: 443\npassword: secret"
        synced = self.srv._sync_clash_snippet_name(snippet, "AutoNamed")
        indented = self.srv._indent_clash_snippet(synced)
        if yaml is not None:
            parsed = yaml.safe_load("proxies:\n" + indented + "\n")
            self.assertEqual(parsed["proxies"][0]["name"], "AutoNamed")
            self.assertEqual(parsed["proxies"][0]["type"], "trojan")


if __name__ == "__main__":
    unittest.main(verbosity=2)
