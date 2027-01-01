"""Unit tests for lib/bench_actions.py and config/macropad.json."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
LIB_DIR = REPO_ROOT / "lib"
if str(LIB_DIR) not in sys.path:
    sys.path.insert(0, str(LIB_DIR))

import bench_actions  # noqa: E402


class BenchActionsTests(unittest.TestCase):
    def test_default_macropad_config_schema_and_unique_ids(self) -> None:
        cfg = bench_actions.load_config(REPO_ROOT / "config" / "macropad.json")
        self.assertEqual(cfg.get("schema_version"), 1)
        self.assertGreaterEqual(int(cfg.get("columns", 0)), 1)

        seen_ids: set[str] = set()
        action_count = 0
        for group, _idx, item in bench_actions.iter_actions(cfg):
            action_count += 1
            action_id = item["id"]
            self.assertRegex(action_id, r"^[a-z0-9][a-z0-9-]*$", f"Bad ID in {group}: {action_id}")
            self.assertNotIn(action_id, seen_ids, f"Duplicate action ID: {action_id}")
            seen_ids.add(action_id)
            self.assertTrue(item.get("label"), f"Missing label for {action_id}")
            self.assertIsInstance(item.get("cmd"), list)
            self.assertTrue(item["cmd"], f"Empty cmd for {action_id}")

        self.assertGreaterEqual(action_count, 10)
        for core_id in ("voice", "approve", "stop", "swap-canvas", "toggle-full"):
            self.assertIsNotNone(bench_actions.find_action(cfg, core_id), f"Missing core action {core_id}")

    def test_expand_arg_supports_home_and_workdir_vars(self) -> None:
        fake_env = {
            "HOME": "/tmp/fake-home",
            "BENCH_WORKDIR": "/tmp/fake-bench",
        }
        with mock.patch.dict(os.environ, fake_env, clear=False):
            self.assertEqual(bench_actions.expand_arg("${BENCH_WORKDIR}/docs", fake_env), "/tmp/fake-bench/docs")
            self.assertEqual(bench_actions.expand_arg("$BENCH_WORKDIR", fake_env), "/tmp/fake-bench")
            self.assertEqual(bench_actions.expand_arg("$HOME/notes", fake_env), "/tmp/fake-home/notes")
            self.assertEqual(bench_actions.expand_arg("~/projects", fake_env), "/tmp/fake-home/projects")
            self.assertEqual(bench_actions.expand_arg("${UNSET_VAR}", fake_env), "${UNSET_VAR}")

    def test_env_overrides_for_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            custom_cfg = Path(tmp) / "custom-pad.json"
            custom_cfg.write_text('{"columns": 2, "buttons": []}', encoding="utf-8")
            overrides = {
                "BENCH_WORKDIR": tmp,
                "BENCH_DECK_CONFIG": str(custom_cfg),
                "BENCH_AGY_SOCK": str(Path(tmp) / "agy.sock"),
            }
            with mock.patch.dict(os.environ, overrides, clear=False):
                self.assertEqual(bench_actions.get_workdir(), Path(tmp))
                self.assertEqual(bench_actions.get_config_path(), custom_cfg)
                self.assertEqual(bench_actions.get_sock_path(), str(Path(tmp) / "agy.sock"))

    def test_iter_actions_generates_fallback_id_when_omitted(self) -> None:
        cfg = {
            "buttons": [
                {"label": "🎙️  Voice Note!", "cmd": ["echo", "hi"]},
                {"label": "!!!", "cmd": ["echo", "fallback"]},
            ]
        }
        items = [item for _g, _i, item in bench_actions.iter_actions(cfg)]
        self.assertEqual(items[0]["id"], "voice-note")
        self.assertEqual(items[1]["id"], "buttons-2")

    def test_execute_action_expands_env_and_captures_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"BENCH_WORKDIR": tmp}, clear=False):
                rc, out, err = bench_actions.execute_action(
                    {
                        "id": "print-workdir",
                        "cmd": [sys.executable, "-c", "import sys; print(sys.argv[1])", "${BENCH_WORKDIR}"],
                    }
                )
        self.assertEqual(rc, 0)
        self.assertEqual(out, tmp)
        self.assertEqual(err, "")

    def test_execute_action_handles_missing_cmd(self) -> None:
        rc, out, err = bench_actions.execute_action({"id": "broken"})
        self.assertNotEqual(rc, 0)
        self.assertEqual(out, "")
        self.assertIn("broken", err)

    def test_public_manifest_theme_and_layout_validation(self) -> None:
        valid = bench_actions.public_manifest({"theme": "pedalboard", "layout": "compact", "buttons": []})
        self.assertEqual(valid["theme"], "pedalboard")
        self.assertEqual(valid["themes"], ["flat", "line", "hardware", "pedalboard"])
        self.assertEqual(valid["layout"], "compact")
        self.assertEqual(valid["layouts"], ["auto", "compact", "tablet", "surface"])

        fallback = bench_actions.public_manifest({"theme": "nonexistent", "layout": "weird", "buttons": []})
        self.assertEqual(fallback["theme"], "hardware")
        self.assertEqual(fallback["layout"], "auto")


if __name__ == "__main__":
    unittest.main()
