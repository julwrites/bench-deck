"""Shared configuration, path expansion, and action dispatch for Bench Deck.

Used by the GTK4 touchscreen UI (bench-deck), the CLI runner (bench-run),
and designed to back future control surfaces (PWA web remote, hardware macropads).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Iterator

ACTION_GROUPS = ("buttons", "session_bar", "quick_bar", "menu")
VALID_THEMES = ("flat", "line", "hardware", "pedalboard")
DEFAULT_THEME = "hardware"
VALID_LAYOUTS = ("auto", "compact", "tablet", "surface")
DEFAULT_LAYOUT = "auto"
REPO_ROOT = Path(__file__).resolve().parent.parent


def get_workdir() -> Path:
    env_dir = os.environ.get("BENCH_WORKDIR")
    if env_dir:
        return Path(os.path.expanduser(env_dir))
    return Path.home() / "workbench"


def get_config_dir() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(os.path.expanduser(xdg)) if xdg else Path.home() / ".config"
    return base / "bench-deck"


def get_config_path() -> Path:
    env_cfg = os.environ.get("BENCH_DECK_CONFIG")
    if env_cfg:
        return Path(os.path.expanduser(env_cfg))

    candidates = [
        get_workdir() / "macropad.json",
        get_config_dir() / "macropad.json",
        REPO_ROOT / "config" / "macropad.json",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]


def get_sock_path() -> str:
    env_sock = os.environ.get("BENCH_AGY_SOCK")
    if env_sock:
        return os.path.expanduser(env_sock)
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return str(Path(runtime_dir) / "bench-agy.sock")


def resolve_bin(name: str, env_var: str | None = None) -> str:
    if env_var:
        override = os.environ.get(env_var)
        if override:
            return os.path.expanduser(override)
    local_candidate = Path.home() / ".local" / "bin" / name
    if local_candidate.exists():
        return str(local_candidate)
    repo_candidate = REPO_ROOT / "bin" / name
    if repo_candidate.exists():
        return str(repo_candidate)
    found = shutil.which(name)
    if found:
        return found
    return str(local_candidate)


def build_env() -> dict[str, str]:
    env = os.environ.copy()
    local_bin = str(Path.home() / ".local" / "bin")
    repo_bin = str(REPO_ROOT / "bin")
    path_parts = [p for p in env.get("PATH", "").split(os.pathsep) if p]
    for extra in (local_bin, repo_bin):
        if extra not in path_parts:
            path_parts.insert(0, extra)
    env["PATH"] = os.pathsep.join(path_parts)
    env.setdefault("BENCH_WORKDIR", str(get_workdir()))
    env.setdefault("BENCH_AGY_SOCK", get_sock_path())
    return env


def expand_arg(arg: str, env: dict[str, str] | None = None) -> str:
    active_env = env if env is not None else build_env()
    expanded = os.path.expanduser(str(arg))

    def replace_var(match: re.Match[str]) -> str:
        key = match.group(1) or match.group(2)
        return active_env.get(key, match.group(0))

    return re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)", replace_var, expanded)


def slugify(text: str, fallback: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return cleaned or fallback


def load_config(path: Path | str | None = None) -> dict[str, Any]:
    cfg_path = Path(path) if path is not None else get_config_path()
    with open(cfg_path, "r", encoding="utf-8") as f:
        return json.load(f)


def iter_actions(cfg: dict[str, Any]) -> Iterator[tuple[str, int, dict[str, Any]]]:
    for group in ACTION_GROUPS:
        items = cfg.get(group, [])
        if not isinstance(items, list):
            continue
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            normalized = dict(item)
            if not normalized.get("id"):
                normalized["id"] = slugify(
                    str(normalized.get("label", "")),
                    f"{group}-{idx + 1}",
                )
            yield group, idx, normalized


def find_action(cfg: dict[str, Any], action_id: str) -> dict[str, Any] | None:
    target = action_id.strip().lower()
    for _group, _idx, item in iter_actions(cfg):
        if str(item["id"]).lower() == target:
            return item
    return None


def public_manifest(cfg: dict[str, Any]) -> dict[str, Any]:
    """Return a client-safe UI/action manifest without exposing raw shell commands."""
    raw_theme = str(cfg.get("theme", DEFAULT_THEME)).strip().lower()
    theme = raw_theme if raw_theme in VALID_THEMES else DEFAULT_THEME
    raw_layout = str(cfg.get("layout", DEFAULT_LAYOUT)).strip().lower()
    layout = raw_layout if raw_layout in VALID_LAYOUTS else DEFAULT_LAYOUT
    manifest: dict[str, Any] = {
        "schema_version": cfg.get("schema_version", 1),
        "columns": max(1, int(cfg.get("columns", 3))),
        "theme": theme,
        "themes": list(VALID_THEMES),
        "layout": layout,
        "layouts": list(VALID_LAYOUTS),
    }
    for group in ACTION_GROUPS:
        manifest[group] = []
    for group, _idx, item in iter_actions(cfg):
        entry: dict[str, Any] = {
            "id": item["id"],
            "label": item.get("label", item["id"]),
        }
        if item.get("subtitle"):
            entry["subtitle"] = item["subtitle"]
        if item.get("style"):
            entry["style"] = item["style"]
        if item.get("hw_key") is not None:
            entry["hw_key"] = item["hw_key"]
        manifest[group].append(entry)
    return manifest


def execute_cmd(cmd: list[str], timeout: int = 10) -> tuple[int, str, str]:
    if not cmd:
        return 1, "", "Empty command"
    env = build_env()
    expanded_cmd = [expand_arg(part, env) for part in cmd]
    try:
        res = subprocess.run(
            expanded_cmd,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return res.returncode, res.stdout.strip(), res.stderr.strip()
    except Exception as exc:
        return 1, "", str(exc)


def execute_action(action: dict[str, Any], timeout: int = 10) -> tuple[int, str, str]:
    cmd = action.get("cmd", [])
    if not isinstance(cmd, list) or not cmd:
        return 1, "", f"Action '{action.get('id', '?')}' has no command"
    return execute_cmd([str(c) for c in cmd], timeout=timeout)
