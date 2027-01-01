#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

mkdir -p "$HOME/.local/bin" "$HOME/.local/share/applications" "$HOME/workbench"

for f in "$REPO_DIR"/bin/bench-*; do
  chmod +x "$f"
  ln -sfn "$f" "$HOME/.local/bin/$(basename "$f")"
done

ln -sfn "$REPO_DIR/config/macropad.json" "$HOME/workbench/macropad.json"
ln -sfn "$REPO_DIR/desktop/bench-deck.desktop" "$HOME/.local/share/applications/bench-deck.desktop"

echo "✓ Symlinked bench-deck scripts, config, and desktop launcher from $REPO_DIR"
