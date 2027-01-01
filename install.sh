#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKDIR="${BENCH_WORKDIR:-$HOME/workbench}"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/bench-deck"

mkdir -p "$HOME/.local/bin" "$HOME/.local/share/applications" "$WORKDIR" "$CONFIG_DIR"

for f in "$REPO_DIR"/bin/bench-*; do
  chmod +x "$f"
  ln -sfn "$f" "$HOME/.local/bin/$(basename "$f")"
done

ln -sfn "$REPO_DIR/config/macropad.json" "$WORKDIR/macropad.json"
ln -sfn "$REPO_DIR/desktop/bench-deck.desktop" "$HOME/.local/share/applications/bench-deck.desktop"

echo "✓ Symlinked bench-deck scripts, config, and desktop launcher from $REPO_DIR"
echo "  • Binaries: $HOME/.local/bin/bench-*"
echo "  • Config:   $WORKDIR/macropad.json (optional machine overrides in $CONFIG_DIR/)"
