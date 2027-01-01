# Bench Deck Architecture & Multi-Client Roadmap

Bench Deck separates **what actions exist** from **which surface triggers them**. That allows the same workbench workflow (`config/macropad.json` + `agy` PTY control + window placement) to be operated interchangeably from:

1. **Local Linux Touchscreen** (`bin/bench-deck`, GTK4 + Libadwaita) — *Implemented*
2. **Tablet / iPad / Phone PWA Remote Control** (`bin/bench-web` + `web/`) — *Implemented*
3. **Physical Hardware Macropad** (`bench-hid` / USB HID / QMK / Serial MCU) — *Planned*

---

## 1. Layered Architecture

```
┌─────────────────────────┐  ┌─────────────────────────┐  ┌─────────────────────────┐
│  GTK4 Touchscreen App   │  │  Tablet / Phone PWA     │  │  Hardware Macropad      │
│  (bin/bench-deck)       │  │  (iPadOS / Android)     │  │  (USB HID / QMK / MCU)  │
└────────────┬────────────┘  └────────────┬────────────┘  └────────────┬────────────┘
             │ direct Python              │ HTTPS + Bearer Token       │ evdev / serial
             │ import                     │ (LAN / Tailscale)          │ line protocol
             ▼                            ▼                            ▼
┌───────────────────────────────────────────────────────────────────────────────────┐
│                Shared Action Layer: lib/bench_actions.py + bin/bench-run          │
│  • Loads config/macropad.json (single source of truth with stable action IDs)     │
│  • Publishes client-safe manifest (bench-run list --json, strips raw shell cmds)  │
│  • Dispatches actions strictly by ID (bench-run exec <id>) with portable env      │
└───────────────────────────────┬───────────────────────────────┬───────────────────┘
                                │                               │
                                ▼                               ▼
┌───────────────────────────────────────────────┐ ┌─────────────────────────────────┐
│  Session Control (bin/bench-agy, bench-send)  │ │  Window Control (bin/bench-place)│
│  • Transparent PTY around `agy --remote-control`│ • GNOME Window Calls D-Bus API   │
│  • Local Unix socket ($XDG_RUNTIME_DIR/...)   │ │  • Configurable display zones    │
└───────────────────────────────────────────────┘ └─────────────────────────────────┘
```

---

## 2. Single Source of Truth: `config/macropad.json`

Every button in `buttons`, `session_bar`, `quick_bar`, and `menu` carries a stable `"id"` (for example, `voice`, `approve`, `stop`, `swap-canvas`).

- **Portable commands:** Commands use binary names resolved from `~/.local/bin` and `$PATH`, plus `${BENCH_WORKDIR}` / `$HOME` expansion handled by `lib/bench_actions.py`.
- **Safe public manifest (`bench-run list --json`):** Strips raw `cmd` arrays and emits only UI/action metadata (`id`, `label`, `subtitle`, `style`, optional `hw_key`). Remote clients never construct or send arbitrary shell commands.
- **Live reload:** Editing `macropad.json` updates the GTK4 UI immediately, and future PWA clients will receive a WebSocket reload event.

---

## 3. Tablet / iPad / Phone PWA Remote Control (`bench-web`) — Implemented

Lets an iPad, Android tablet, or phone act as a full-screen wireless Bench Deck alongside `agy --remote-control`, with zero external Python or JS dependencies.

### Implemented Components
- **Local API + Static Server (`bin/bench-web`, `lib/bench_web.py`, `web/`):**
  - `GET /` + `/manifest.webmanifest` + `/sw.js` — Installable PWA ("Add to Home Screen") with dark high-contrast touch buttons, responsive grid for portrait/landscape tablets & phones, safe-area insets, and zero zoom/scroll bounce.
  - `POST /api/session` / `DELETE /api/session` — Exchanges the pairing Bearer token for an `HttpOnly; SameSite=Strict` session cookie (with `Secure` behind HTTPS proxies).
  - `GET /api/manifest` — Returns `public_manifest()` from `lib/bench_actions.py` (never exposes raw shell commands) plus `agy` socket liveness.
  - `POST /api/actions/{id}` — Calls `execute_action()` for a known allowlisted `id` only (enforcing `X-Bench-Client: pwa` CSRF header on cookie sessions).
  - `POST /api/text` — Sends typed or keyboard-dictated prompts directly to `bench-send text`.
  - `GET /api/events` (SSE) — Streams live status updates (`✓` / `✗`), `macropad.json` live-reload notices, and `agy` socket connection status.
- **Network & Auth Model (No Secrets in Git):**
  - Generates a 256-bit random token on first run stored strictly outside the repository at `~/.config/bench-deck/secrets.json` (`chmod 0600`).
  - Supports `--show-token`, `--rotate-token` (revokes all paired devices immediately), `--local-only`, `--host`, and `--port`.
  - Pairing links (`/?pair=<token>`) immediately scrub the query string via `history.replaceState` after authenticating.
  - HTTPS via Tailscale Serve (`tailscale serve`) or a local reverse proxy is recommended so iPadOS Safari supports standalone PWA installation cleanly.

---

## 4. Planned Provision: Physical Hardware Macropad (`bench-hid`)

Goal: Drive the exact same action IDs from a dedicated physical macropad (rotary encoders + mechanical switches).

### Supported Integration Paths
1. **Standard USB HID / QMK / VIA Macropad (`evdev` bridge):**
   - A small systemd user service grabs only the dedicated macropad input device (`/dev/input/by-id/...`) via Linux `evdev`.
   - Maps keycodes/encoder turns from `~/.config/bench-deck/hardware.json` (or optional `"hw_key"` fields in `macropad.json`) directly to `bench-run exec <action_id>`.
   - Because the bridge grabs the specific device exclusively, keypresses don't leak into whatever window currently has focus.
2. **Custom MCU Macropad (RP2040 / ESP32 over USB-CDC Serial):**
   - Sends simple newline-delimited commands such as `EXEC voice\n` or `EXEC approve\n` over `/dev/serial/by-id/...`.
   - Host daemon validates the ID against `macropad.json`, dispatches via `bench_actions`, and replies `OK\n` / `ERR\n` (allowing LED/OLED feedback on the pad).

---

## 5. Configuration & Secret Boundaries

To keep this public repository clean and safe for any user:

| Data | Location | Tracked in Git? |
| --- | --- | --- |
| Default layout & action catalog | `config/macropad.json` | Yes |
| Machine-specific display zones | `~/.config/bench-deck/zones.json` | No |
| Hardware macropad device/key map | `~/.config/bench-deck/hardware.json` | No |
| PWA auth tokens, TLS keys, `.env` | `~/.config/bench-deck/secrets.json` | **Never** (enforced by `.gitignore`) |

### Environment Variables
- `BENCH_WORKDIR` — Workbench root directory (default: `~/workbench`)
- `BENCH_DECK_CONFIG` — Path to `macropad.json` (default: `$BENCH_WORKDIR/macropad.json`, falling back to `~/.config/bench-deck/macropad.json` or repo `config/macropad.json`)
- `BENCH_ZONES_CONFIG` — Path to custom `zones.json` for `bench-place` (default: `~/.config/bench-deck/zones.json`)
- `BENCH_AGY_SOCK` — Unix socket path for `bench-agy` / `bench-send` (default: `$XDG_RUNTIME_DIR/bench-agy.sock`)
- `BENCH_AGY_BIN` / `BENCH_PLACE_BIN` / `BENCH_TERMINAL` — Optional executable overrides
