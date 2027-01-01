"""Security, secrets, and public-repository hygiene tests for Bench Deck."""
from __future__ import annotations

import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LIB_DIR = REPO_ROOT / "lib"
if str(LIB_DIR) not in sys.path:
    sys.path.insert(0, str(LIB_DIR))

from bench_actions import load_config, public_manifest  # noqa: E402

# High-confidence secret patterns that must never appear in tracked files.
SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("GitHub personal/OAuth token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("GitHub fine-grained PAT", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("AWS Access Key ID", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z\-_]{30,}\b")),
    ("Slack token", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b")),
    ("Stripe live key", re.compile(r"\b[rs]k_live_[0-9A-Za-z]{16,}\b")),
    ("OpenAI / Anthropic style secret key", re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{24,}\b")),
    (
        "PEM private key header",
        re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"),
    ),
    (
        "Hardcoded JWT / Bearer token",
        re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    ),
    (
        "Hardcoded inline secret assignment",
        re.compile(
            r"(?i)\b(?:api_key|secret_key|access_token|auth_token|private_key|password)\s*[:=]\s*['\"][^'\"\s]{12,}['\"]"
        ),
    ),
]

HARDCODED_HOME_PATTERN = re.compile(r"(?:/home/[a-zA-Z0-9._-]+|/Users/[a-zA-Z0-9._-]+)")

FORBIDDEN_FILENAME_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"(?:^|/)\.env(?:\..+)?$"),
    re.compile(r"\.(?:pem|key|p12|pfx)$", re.IGNORECASE),
    re.compile(r"(?:^|/)secrets?\.(?:json|ya?ml|toml|txt|ini)$", re.IGNORECASE),
    re.compile(r"(?:^|/)tokens?\.(?:json|ya?ml|toml|txt|ini)$", re.IGNORECASE),
    re.compile(r"(?:^|/)(?:zones|macropad)\.local\.json$", re.IGNORECASE),
]

REQUIRED_GITIGNORE_PROBES = [
    ".env",
    ".env.local",
    "secrets.json",
    "auth-token.txt",
    "server.key",
    "server.pem",
    "zones.local.json",
    "macropad.local.json",
]


def scan_text_for_secrets(text: str) -> list[str]:
    findings: list[str] = []
    for name, pattern in SECRET_PATTERNS:
        if pattern.search(text):
            findings.append(name)
    return findings


def list_repo_files() -> list[Path]:
    git_dir = REPO_ROOT / ".git"
    if git_dir.exists():
        res = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "ls-files", "-z"],
            capture_output=True,
            check=True,
        )
        rel_paths = [p.decode("utf-8") for p in res.stdout.split(b"\x00") if p]
        # Include untracked non-ignored files too so new files are scanned before commit.
        res_untracked = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "ls-files", "--others", "--exclude-standard", "-z"],
            capture_output=True,
            check=True,
        )
        rel_paths.extend(p.decode("utf-8") for p in res_untracked.stdout.split(b"\x00") if p)
        return sorted({REPO_ROOT / p for p in rel_paths if (REPO_ROOT / p).is_file()})

    files: list[Path] = []
    for path in REPO_ROOT.rglob("*"):
        if any(part in (".git", "__pycache__", ".venv", "venv") for part in path.parts):
            continue
        if path.is_file():
            files.append(path)
    return sorted(files)


class SecretsAndHygieneTests(unittest.TestCase):
    def test_secret_scanner_detects_synthetic_secrets(self) -> None:
        """Self-test: prove our secret scanner catches common credential formats."""
        samples = [
            "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6",
            "github_pat_" + "11ABCDEFG0123456789_abcdefghijklmnop",
            "AKIA" + "IOSFODNN7EXAMPLE",
            "AIza" + "SyD-ExampleKeyValue1234567890abcdef",
            "xoxb-" + "1234567890-1234567890-abcdef123456",
            "sk-proj-" + "AbCdEfGhIjKlMnOpQrStUvWxYz012345",
            "-----BEGIN " + "PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0BAQEF",
            "eyJhbGciOiJIUzI1NiJ9." + "eyJzdWIiOiIxMjM0NTY3ODkwIn0." + "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c",
            'auth_token = "' + 'super-secret-value-12345"',
        ]
        for sample in samples:
            with self.subTest(sample=sample[:16]):
                self.assertTrue(
                    scan_text_for_secrets(sample),
                    f"Scanner failed to catch synthetic secret starting with {sample[:12]!r}",
                )

    def test_secret_scanner_ignores_benign_text(self) -> None:
        benign = [
            "BENCH_WORKDIR=${HOME}/workbench",
            "bench-run exec voice",
            '{"id": "swap-canvas", "label": "Swap Canvas"}',
        ]
        for sample in benign:
            with self.subTest(sample=sample):
                self.assertEqual(scan_text_for_secrets(sample), [])

    def test_no_secrets_in_repository_files(self) -> None:
        violations: list[str] = []
        for path in list_repo_files():
            rel = path.relative_to(REPO_ROOT).as_posix()
            try:
                content = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for finding in scan_text_for_secrets(content):
                violations.append(f"{rel}: matched {finding}")
        self.assertEqual(violations, [], "Potential secret(s) detected:\n" + "\n".join(violations))

    def test_no_forbidden_secret_filenames_in_repo(self) -> None:
        violations: list[str] = []
        for path in list_repo_files():
            rel = path.relative_to(REPO_ROOT).as_posix()
            for pattern in FORBIDDEN_FILENAME_PATTERNS:
                if pattern.search(rel):
                    violations.append(rel)
                    break
        self.assertEqual(violations, [], f"Forbidden secret/local files present: {violations}")

    def test_gitignore_blocks_secret_files(self) -> None:
        if not (REPO_ROOT / ".git").exists():
            self.skipTest("Not a git checkout")
        for probe in REQUIRED_GITIGNORE_PROBES:
            with self.subTest(probe=probe):
                res = subprocess.run(
                    ["git", "-C", str(REPO_ROOT), "check-ignore", "-q", probe],
                    capture_output=True,
                )
                self.assertEqual(
                    res.returncode,
                    0,
                    f".gitignore must ignore '{probe}' so secrets are never accidentally committed",
                )

    def test_no_hardcoded_user_home_paths(self) -> None:
        violations: list[str] = []
        for path in list_repo_files():
            rel = path.relative_to(REPO_ROOT).as_posix()
            if rel == "tests/test_secrets_and_hygiene.py":
                continue
            try:
                content = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            matches = HARDCODED_HOME_PATTERN.findall(content)
            if matches:
                violations.append(f"{rel}: {sorted(set(matches))}")
        self.assertEqual(
            violations,
            [],
            "Hardcoded user home path(s) found:\n" + "\n".join(violations),
        )

    def test_public_manifest_never_exposes_raw_commands(self) -> None:
        """PWA / remote clients receive only sanitized action IDs and labels, never shell cmds."""
        cfg = load_config(REPO_ROOT / "config" / "macropad.json")
        manifest = public_manifest(cfg)
        serialized = json.dumps(manifest)
        self.assertNotIn('"cmd"', serialized)
        self.assertNotIn("systemd-run", serialized)
        self.assertNotIn("BENCH_WORKDIR", serialized)
        self.assertNotIn("bench-send", serialized)
        self.assertNotIn("bench-place", serialized)
        for group in ("buttons", "session_bar", "quick_bar", "menu"):
            for item in manifest[group]:
                self.assertIn("id", item)
                self.assertIn("label", item)
                self.assertNotIn("cmd", item)


if __name__ == "__main__":
    unittest.main()
