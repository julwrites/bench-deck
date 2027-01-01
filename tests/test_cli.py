"""CLI integration tests for bench-run, bench-place, bench-send, and install.sh."""
from __future__ import annotations

import json
import os
import py_compile
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = REPO_ROOT / "bin"


class BenchCliTests(unittest.TestCase):
    def test_scripts_are_executable_and_syntactically_valid(self) -> None:
        py_scripts = [
            REPO_ROOT / "lib" / "bench_actions.py",
            REPO_ROOT / "lib" / "bench_qr.py",
            REPO_ROOT / "lib" / "bench_web.py",
            BIN_DIR / "bench-agy",
            BIN_DIR / "bench-deck",
            BIN_DIR / "bench-pair",
            BIN_DIR / "bench-place",
            BIN_DIR / "bench-restart",
            BIN_DIR / "bench-run",
            BIN_DIR / "bench-send",
            BIN_DIR / "bench-web",
        ]
        for script in py_scripts:
            with self.subTest(script=script.name):
                py_compile.compile(str(script), doraise=True)
                if script.parent == BIN_DIR:
                    mode = script.stat().st_mode
                    self.assertTrue(mode & stat.S_IXUSR, f"{script.name} should be executable")

        install_sh = REPO_ROOT / "install.sh"
        self.assertTrue(install_sh.stat().st_mode & stat.S_IXUSR, "install.sh should be executable")
        res = subprocess.run(["bash", "-n", str(install_sh)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_bench_run_list_and_json_manifest(self) -> None:
        env = os.environ.copy()
        env["BENCH_DECK_CONFIG"] = str(REPO_ROOT / "config" / "macropad.json")

        res_text = subprocess.run(
            [str(BIN_DIR / "bench-run"), "list"],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_text.returncode, 0, res_text.stderr)
        self.assertIn("voice", res_text.stdout)
        self.assertIn("swap-canvas", res_text.stdout)

        res_json = subprocess.run(
            [str(BIN_DIR / "bench-run"), "list", "--json"],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_json.returncode, 0, res_json.stderr)
        manifest = json.loads(res_json.stdout)
        self.assertEqual(manifest["schema_version"], 1)
        self.assertNotIn('"cmd"', res_json.stdout)

    def test_bench_run_exec_custom_action_and_unknown_action(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "macropad.json"
            cfg_path.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "columns": 1,
                        "buttons": [
                            {
                                "id": "ping",
                                "label": "Ping",
                                "cmd": [sys.executable, "-c", "print('pong')"],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            env = os.environ.copy()
            env["BENCH_DECK_CONFIG"] = str(cfg_path)

            ok = subprocess.run(
                [str(BIN_DIR / "bench-run"), "exec", "ping"],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertEqual(ok.stdout.strip(), "pong")

            missing = subprocess.run(
                [str(BIN_DIR / "bench-run"), "exec", "does-not-exist"],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(missing.returncode, 0)
            self.assertIn("Unknown action ID", missing.stderr)

    def test_bench_place_zones_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            zones_path = Path(tmp) / "zones.json"
            zones_path.write_text(
                json.dumps({"zones": {"top": [10, 20, 1920, 1080]}}),
                encoding="utf-8",
            )
            env = os.environ.copy()
            env["BENCH_ZONES_CONFIG"] = str(zones_path)

            res = subprocess.run(
                [str(BIN_DIR / "bench-place"), "zones"],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            zones = json.loads(res.stdout)
            self.assertEqual(zones["top"], [10, 20, 1920, 1080])
            self.assertIn("bottom", zones)

    def test_bench_send_unix_socket_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sock_path = str(Path(tmp) / "test-agy.sock")
            received: list[bytes] = []
            ready = threading.Event()
            stop = threading.Event()

            def server() -> None:
                srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                srv.bind(sock_path)
                srv.listen(8)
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
                            while data := conn.recv(4096):
                                chunks.append(data)
                            received.append(b"".join(chunks))
                finally:
                    srv.close()

            thread = threading.Thread(target=server, daemon=True)
            thread.start()
            ready.wait(timeout=2.0)

            env = os.environ.copy()
            env["BENCH_AGY_SOCK"] = sock_path
            try:
                cases = [
                    (["key", "f5"], [b"\x1b[15~"]),
                    (["key", "clear-draft"], [b"\x05\x15"]),
                    (["key", "rewind"], [b"\x1b", b"\x1b"]),
                    (["text", "/model"], [b"/model", b"\r"]),
                ]
                for args, expected in cases:
                    received.clear()
                    res = subprocess.run(
                        [str(BIN_DIR / "bench-send"), *args],
                        env=env,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(res.returncode, 0, res.stderr)
                    self.assertEqual(received, expected)

                bad = subprocess.run(
                    [str(BIN_DIR / "bench-send"), "key", "nonexistent-key"],
                    env=env,
                    capture_output=True,
                    text=True,
                )
                self.assertNotEqual(bad.returncode, 0)
            finally:
                stop.set()
                thread.join(timeout=2.0)


if __name__ == "__main__":
    unittest.main()
