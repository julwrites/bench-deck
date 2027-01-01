# Bench Deck

Touch-friendly GTK4 + Libadwaita software macropad and GNOME 50 Wayland display controller for a dual-screen Linux electronics workbench (**Surface Go 3** touchscreen + **Portrait 2K Dell P2421D** + **`agy` CLI**).

## Layout
- **Dell Top Half (`4,4`, `1144×1016`):** Reference canvas (datasheets, KiCad, browser, images, serial monitor).
- **Dell Bottom Half (`4,1028`, `1144×1016`):** `agy` CLI (`bench-agy`) with `--remote-control` and voice (`F5`).
- **Surface Go 3 (`67,2088`, `1085×728`):** Human control plane running **Bench Deck** (`bench-deck`), browsing, and Xournal++.

## Contents
- `bin/bench-deck` — GTK4/Libadwaita touch macropad UI (auto-reloads `config/macropad.json` on save).
- `bin/bench-agy` — Transparent PTY wrapper around `agy --remote-control` exposing `/run/user/$UID/bench-agy.sock`.
- `bin/bench-send` — Injects keys (`f5`, `enter`, `esc`, `up`, `down`, `tab`, `shift+tab`, etc.) or text into `bench-agy`.
- `bin/bench-place` — Moves/resizes/focuses windows via the GNOME **Window Calls** D-Bus extension (`top`, `bottom`, `full`, `surface`, `pull-top`, `push-surface`, `toggle-full`, `close-top`, `focus`, `list`).
- `bin/bench-restart` — Restarts the `bench-agy-terminal.service` unit and re-snaps it to Dell Bottom Half.
- `config/macropad.json` — Declarative button grid, session bar, and quick bar layout.
- `desktop/bench-deck.desktop` — Application launcher entry.
- `install.sh` — Symlinks all scripts, config, and launcher into `~/.local/` and `~/workbench/`.

## Usage
```bash
./install.sh
bench-deck
```
