"""Integration and security tests for Bench Deck PWA remote server (bench_web)."""
from __future__ import annotations

import http.client
import json
import os
import socket
import stat
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
LIB_DIR = REPO_ROOT / "lib"
if str(LIB_DIR) not in sys.path:
    sys.path.insert(0, str(LIB_DIR))

from bench_web import BenchWebServer, load_or_create_token  # noqa: E402


class BenchWebRemoteTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmpdir.name)
        self.secrets_path = self.tmp / "secrets.json"
        self.config_path = self.tmp / "macropad.json"
        self.sock_path = str(self.tmp / "test-agy.sock")

        self.config_path.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "columns": 2,
                    "buttons": [
                        {
                            "id": "ping",
                            "label": "Ping",
                            "subtitle": "Test action",
                            "style": "approve",
                            "cmd": [sys.executable, "-c", "print('pong')"],
                        },
                        {
                            "id": "fail-cmd",
                            "label": "Fail",
                            "style": "stop",
                            "cmd": [sys.executable, "-c", "import sys; print('boom', file=sys.stderr); sys.exit(2)"],
                        },
                    ],
                    "quick_bar": [],
                    "menu": [],
                }
            ),
            encoding="utf-8",
        )

        self.token = load_or_create_token(self.secrets_path)
        self._env_patch = mock.patch.dict(
            os.environ,
            {
                "BENCH_WEB_QUIET": "1",
                "BENCH_AGY_SOCK": self.sock_path,
                "BENCH_DECK_CONFIG": str(self.config_path),
                "BENCH_SECRETS_FILE": str(self.secrets_path),
            },
            clear=False,
        )
        self._env_patch.start()

        self.server = BenchWebServer(
            ("127.0.0.1", 0),
            token=self.token,
            config_path=self.config_path,
        )
        self.port = self.server.server_address[1]
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=3.0)
        self._env_patch.stop()
        self._tmpdir.cleanup()

    def request(
        self,
        method: str,
        path: str,
        headers: dict[str, str] | None = None,
        body: bytes | str | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            req_headers = dict(headers or {})
            if isinstance(body, str):
                body = body.encode("utf-8")
            conn.request(method, path, body=body, headers=req_headers)
            resp = conn.getresponse()
            data = resp.read()
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, resp_headers, data
        finally:
            conn.close()

    def test_token_storage_permissions_and_rotation(self) -> None:
        mode = stat.S_IMODE(self.secrets_path.stat().st_mode)
        self.assertEqual(mode, 0o600, "secrets.json must be owner read/write only (0600)")
        self.assertGreaterEqual(len(self.token), 32)
        self.assertEqual(load_or_create_token(self.secrets_path), self.token)

        rotated = load_or_create_token(self.secrets_path, rotate=True)
        self.assertNotEqual(rotated, self.token)
        self.assertEqual(stat.S_IMODE(self.secrets_path.stat().st_mode), 0o600)

    def test_unauthenticated_api_endpoints_are_rejected(self) -> None:
        for method, path in (
            ("GET", "/api/manifest"),
            ("GET", "/api/pair"),
            ("GET", "/api/pair/qr.svg"),
            ("GET", "/api/events"),
            ("POST", "/api/actions/ping"),
            ("POST", "/api/text"),
        ):
            with self.subTest(method=method, path=path):
                status, _headers, _body = self.request(method, path, body=b"{}")
                self.assertEqual(status, 401)

        bad_session, _, _ = self.request(
            "POST",
            "/api/session",
            headers={"Authorization": "Bearer wrong-token-value"},
            body=b"{}",
        )
        self.assertEqual(bad_session, 401)

        health_status, _, health_body = self.request("GET", "/api/health")
        self.assertEqual(health_status, 200)
        self.assertEqual(json.loads(health_body), {"status": "ok"})
        self.assertNotIn(self.token.encode("utf-8"), health_body)

    def test_session_cookie_csrf_protection_and_action_execution(self) -> None:
        status, headers, body = self.request(
            "POST",
            "/api/session",
            headers={"Authorization": f"Bearer {self.token}"},
            body=b"{}",
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"authenticated": True})
        cookie_hdr = headers.get("set-cookie", "")
        self.assertIn("HttpOnly", cookie_hdr)
        self.assertIn("SameSite=Strict", cookie_hdr)
        session_cookie = cookie_hdr.split(";", 1)[0]

        # GET /api/manifest works with session cookie and strips raw commands
        m_status, _, m_body = self.request("GET", "/api/manifest", headers={"Cookie": session_cookie})
        self.assertEqual(m_status, 200)
        manifest = json.loads(m_body)
        self.assertEqual(manifest["columns"], 2)
        self.assertNotIn(b'"cmd"', m_body)

        # Cookie POST without X-Bench-Client header must be blocked (CSRF protection)
        csrf_status, _, _ = self.request(
            "POST",
            "/api/actions/ping",
            headers={"Cookie": session_cookie},
            body=b"{}",
        )
        self.assertEqual(csrf_status, 403)

        # Cookie POST with X-Bench-Client executes allowlisted action
        ok_status, _, ok_body = self.request(
            "POST",
            "/api/actions/ping",
            headers={"Cookie": session_cookie, "X-Bench-Client": "pwa"},
            body=b"{}",
        )
        self.assertEqual(ok_status, 200)
        res = json.loads(ok_body)
        self.assertTrue(res["ok"])
        self.assertEqual(res["output"], "pong")

        # Failing action returns 502 with error output
        fail_status, _, fail_body = self.request(
            "POST",
            "/api/actions/fail-cmd",
            headers={"Cookie": session_cookie, "X-Bench-Client": "pwa"},
            body=b"{}",
        )
        self.assertEqual(fail_status, 502)
        self.assertIn("boom", json.loads(fail_body)["error"])

        # Logout clears cookie
        del_status, del_headers, _ = self.request("DELETE", "/api/session")
        self.assertEqual(del_status, 200)
        self.assertIn("Max-Age=0", del_headers.get("set-cookie", ""))

    def test_unknown_action_and_path_traversal_blocked(self) -> None:
        auth = {"Authorization": f"Bearer {self.token}", "X-Bench-Client": "pwa"}
        for path in ("/api/actions/unknown", "/api/actions/..%2Fetc%2Fpasswd", "/api/actions/"):
            with self.subTest(path=path):
                status, _, _ = self.request("POST", path, headers=auth, body=b"{}")
                self.assertEqual(status, 404)

        for static_path in ("/../config/macropad.json", "/%2e%2e/secrets.json", "/secrets.json"):
            with self.subTest(static_path=static_path):
                status, _, _ = self.request("GET", static_path)
                self.assertEqual(status, 404)

    def test_text_endpoint_unix_socket_roundtrip_and_validation(self) -> None:
        auth = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "X-Bench-Client": "pwa",
        }
        empty_status, _, _ = self.request("POST", "/api/text", headers=auth, body=json.dumps({"text": "   "}))
        self.assertEqual(empty_status, 400)

        long_status, _, _ = self.request("POST", "/api/text", headers=auth, body=json.dumps({"text": "a" * 2001}))
        self.assertEqual(long_status, 400)

        received: list[bytes] = []
        ready = threading.Event()
        stop = threading.Event()

        def sock_server() -> None:
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(self.sock_path)
            srv.listen(4)
            srv.settimeout(0.2)
            ready.set()
            try:
                while not stop.is_set():
                    try:
                        conn, _ = srv.accept()
                    except socket.timeout:
                        continue
                    with conn:
                        chunks = []
                        while chunk := conn.recv(4096):
                            chunks.append(chunk)
                        received.append(b"".join(chunks))
            finally:
                srv.close()

        t = threading.Thread(target=sock_server, daemon=True)
        t.start()
        ready.wait(timeout=2.0)
        try:
            ok_status, _, ok_body = self.request(
                "POST",
                "/api/text",
                headers=auth,
                body=json.dumps({"text": "/model\n"}),
            )
            self.assertEqual(ok_status, 200, ok_body)
            self.assertEqual(received, [b"/model", b"\r"])
        finally:
            stop.set()
            t.join(timeout=2.0)

    def test_pwa_static_assets_and_security_headers(self) -> None:
        for path, expected_ctype in (
            ("/", "text/html"),
            ("/style.css", "text/css"),
            ("/app.js", "application/javascript"),
            ("/manifest.webmanifest", "application/manifest+json"),
            ("/sw.js", "application/javascript"),
            ("/icon.svg", "image/svg+xml"),
            ("/icon-maskable.svg", "image/svg+xml"),
            ("/alu-grain.svg", "image/svg+xml"),
            ("/pbt-grain.svg", "image/svg+xml"),
        ):
            with self.subTest(path=path):
                status, headers, body = self.request("GET", path)
                self.assertEqual(status, 200)
                self.assertIn(expected_ctype, headers.get("content-type", ""))
                self.assertEqual(headers.get("x-content-type-options"), "nosniff")
                self.assertEqual(headers.get("x-frame-options"), "DENY")
                self.assertTrue(len(body) > 20)
                if path == "/manifest.webmanifest":
                    pwa = json.loads(body)
                    self.assertEqual(pwa["display"], "standalone")
                if path == "/style.css":
                    css_text = body.decode("utf-8")
                    for theme_name in ("flat", "line", "hardware", "pedalboard"):
                        self.assertIn(f'data-theme="{theme_name}"', css_text)

    def test_pairing_info_and_qr_svg_endpoints(self) -> None:
        auth = {"Authorization": f"Bearer {self.token}"}

        # When accessed from localhost, prefer detected LAN IP for phone scanning
        with mock.patch("bench_web.detect_lan_ip", return_value="192.168.1.42"):
            status, headers, body = self.request("GET", "/api/pair", headers=auth)
            self.assertEqual(status, 200)
            self.assertEqual(headers.get("cache-control"), "no-store")
            info = json.loads(body)
            self.assertEqual(info["lan_ip"], "192.168.1.42")
            self.assertEqual(info["pairing_url"], f"http://192.168.1.42:{self.port}/?pair={self.token}")

            svg_status, svg_headers, svg_body = self.request("GET", "/api/pair/qr.svg", headers=auth)
            self.assertEqual(svg_status, 200)
            self.assertIn("image/svg+xml", svg_headers.get("content-type", ""))
            self.assertEqual(svg_headers.get("cache-control"), "no-store")
            self.assertTrue(svg_body.startswith(b"<svg "))

        # When accessed via a non-loopback Host (e.g. Tailscale HTTPS), preserve that origin
        ts_headers = {
            **auth,
            "Host": "bench.tailnet.ts.net",
            "X-Forwarded-Proto": "https",
        }
        ts_status, _, ts_body = self.request("GET", "/api/pair", headers=ts_headers)
        self.assertEqual(ts_status, 200)
        ts_info = json.loads(ts_body)
        self.assertEqual(ts_info["pairing_url"], f"https://bench.tailnet.ts.net/?pair={self.token}")

    def test_http11_keepalive_connection_reuse_after_post_body(self) -> None:
        """Regression test: POST endpoints with JSON bodies must drain rfile on keep-alive sockets."""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(
                "POST",
                "/api/session",
                body=b"{}",
                headers={
                    "Authorization": f"Bearer {self.token}",
                    "Content-Type": "application/json",
                },
            )
            r1 = conn.getresponse()
            r1.read()
            self.assertEqual(r1.status, 200)
            cookie = r1.getheader("Set-Cookie", "").split(";", 1)[0]

            # Reuse the exact same TCP connection immediately for GET /api/manifest
            conn.request("GET", "/api/manifest", headers={"Cookie": cookie})
            r2 = conn.getresponse()
            r2.read()
            self.assertEqual(r2.status, 200)

            # Reuse again for POST /api/actions/ping with body="{}" followed by GET /api/pair
            conn.request(
                "POST",
                "/api/actions/ping",
                body=b"{}",
                headers={
                    "Cookie": cookie,
                    "X-Bench-Client": "pwa",
                    "Content-Type": "application/json",
                },
            )
            r3 = conn.getresponse()
            self.assertEqual(r3.status, 200)
            self.assertEqual(json.loads(r3.read())["output"], "pong")

            conn.request("GET", "/api/pair", headers={"Cookie": cookie})
            r4 = conn.getresponse()
            self.assertEqual(r4.status, 200)
            self.assertIn("pairing_url", json.loads(r4.read()))
        finally:
            conn.close()

    def test_sse_events_hello_handshake(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("GET", "/api/events", headers={"Authorization": f"Bearer {self.token}"})
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            self.assertIn("text/event-stream", resp.getheader("Content-Type", ""))
            first_line = resp.readline().decode("utf-8").strip()
            second_line = resp.readline().decode("utf-8").strip()
            self.assertEqual(first_line, "event: hello")
            self.assertTrue(second_line.startswith("data: "))
            payload = json.loads(second_line[len("data: "):])
            self.assertIn("agy_connected", payload)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
