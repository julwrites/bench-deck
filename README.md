# Bench Deck

Touch-friendly GTK4 + Libadwaita software macropad, action runner, and GNOME Wayland display controller for a dual-screen Linux workbench (**touchscreen tablet** + **portrait reference monitor** + **`agy --remote-control` CLI**).

Designed around a single declarative action catalog (`config/macropad.json`) so the same controls can be triggered from:
- **Local Linux Touchscreen** (`bench-deck`, GTK4/Libadwaita) — *available now*
- **Tablet / iPad / Phone PWA Remote Control** (`bench-web`, zero-dependency HTTP + SSE) — *available now*
- **Physical Hardware Macropad** (USB HID / QMK / serial MCU) — *planned*

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the full multi-client architecture and roadmap.

## Default Dual-Screen Layout
- **Top Canvas (`top`):** Reference canvas (datasheets, KiCad, browser, images, serial monitor).
- **Bottom Half (`bottom`):** `agy` CLI (`bench-agy`) with `--remote-control` and voice (`F5`).
- **Control Plane (`surface`):** Touchscreen running **Bench Deck** (`bench-deck`), browsing, and Xournal++.

Display coordinates default to a Surface Go 3 + portrait 2K Dell monitor and can be overridden per machine in `~/.config/bench-deck/zones.json` without editing code.

## Contents
- `lib/bench_actions.py` — Shared config loader, portable path/env expander, safe manifest generator, and action dispatcher.
- `lib/bench_web.py` — Zero-dependency HTTP + SSE remote server and token/session-cookie auth backend.
- `bin/bench-web` — Launches the installable PWA remote control server (`--port`, `--host`, `--local-only`, `--show-token`, `--rotate-token`).
- `bin/bench-pair` — Starts `bench-web` as a user service (if not running) and pops open the QR pairing dialog on the top canvas (wired to **☰ Menu → 📱 Pair Phone / Tablet (QR)**).
- `web/` — Installable touch-first PWA (`index.html`, `style.css`, `app.js`, `manifest.webmanifest`, `sw.js`, SVG icons).
- `bin/bench-run` — Shared CLI action runner (`list [--json]`, `exec <action_id>`, `config-path`) for scripts, PWA backend, and hardware macropads.
- `bin/bench-deck` — GTK4/Libadwaita touch macropad UI (auto-reloads `macropad.json` on save).
- `bin/bench-agy` — Transparent PTY wrapper around `agy --remote-control` exposing `$XDG_RUNTIME_DIR/bench-agy.sock`.
- `bin/bench-send` — Injects keys (`f5`, `enter`, `esc`, `up`, `down`, `tab`, `shift+tab`, `clear-draft`, `rewind`, etc.) or text into `bench-agy`.
- `bin/bench-place` — Moves/resizes/focuses windows via the GNOME **Window Calls** D-Bus extension (`top`, `bottom`, `full`, `surface`, `pull-top`, `push-surface`, `swap`, `toggle-full`, `close-top`, `close-canvas`, `reset-layout`, `focus`, `list`, `zones`).
- `bin/bench-restart` — Restarts the `bench-agy-terminal.service` unit and re-snaps it to the bottom zone.
- `config/macropad.json` — Declarative action catalog with stable IDs, button grid, quick bar, and menu.
- `desktop/bench-deck.desktop` — Portable freedesktop application launcher entry.
- `docs/ARCHITECTURE.md` — Architecture & roadmap for PWA remote control and hardware macropad support.
- `install.sh` — Symlinks scripts, config, and launcher into `~/.local/` and `$BENCH_WORKDIR` (default `~/workbench`).

## Usage
```bash
./install.sh
bench-deck
```

Start the wireless **PWA Remote Control** for an iPad, Android tablet, or phone:
```bash
bench-web
# Open the printed LAN/Tailscale pairing URL on your tablet/phone,
# then tap "Add to Home Screen" for full-screen standalone mode.

# Inspect or rotate the pairing token stored in ~/.config/bench-deck/secrets.json:
bench-web --show-token
bench-web --rotate-token
```

Trigger or inspect actions from any script or future bridge:
```bash
bench-run list
bench-run list --json
bench-run exec voice
```

## Machine-Local Overrides (Not Committed)
- Custom display zones: `~/.config/bench-deck/zones.json`
  ```json
  {
    "zones": {
      "top": [4, 4, 1144, 1016],
      "bottom": [4, 1028, 1144, 1016],
      "full": [4, 4, 1144, 2040],
      "surface": [67, 2088, 1085, 728]
    }
  }
  ```
- Environment overrides: `BENCH_WORKDIR`, `BENCH_DECK_CONFIG`, `BENCH_ZONES_CONFIG`, `BENCH_AGY_SOCK`, `BENCH_AGY_BIN`, `BENCH_TERMINAL`.
- Secrets/tokens (for future PWA pairing) live strictly outside the repository in `~/.config/bench-deck/` and are excluded by `.gitignore`.

## Testing
Run the full unit, CLI, and secrets/hygiene test suite (zero external dependencies):
```bash
python3 -m unittest discover -s tests -v
```
Tests also run automatically via GitHub Actions on every push and pull request (`.github/workflows/ci.yml`), including checks that no API keys, tokens, private keys, secret files, hardcoded home paths, or raw shell commands in `public_manifest` slip into the repository.
