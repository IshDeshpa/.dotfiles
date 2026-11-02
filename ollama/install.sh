#!/usr/bin/env bash
# Install the on-demand Ollama units (user level) and pull the embedding model.
# Ollama only runs while something is using it: a connection to :11434 starts it, and it is
# stopped again after 5 idle minutes. Run once: ./install.sh [model]
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
unit_dir="$HOME/.config/systemd/user"

if systemctl is-active --quiet ollama.service 2>/dev/null && [ ! -L "$unit_dir/ollama.service" ]; then
  echo "System-wide ollama.service is running on :11434 and would conflict."
  echo "Stop it first: sudo systemctl disable --now ollama.service" >&2
  exit 1
fi

# Migrate from the old always-on setup: ollama.service used to be enabled directly.
systemctl --user disable --now ollama.service 2>/dev/null || true

mkdir -p "$unit_dir"
for u in ollama.service ollama-proxy.service ollama-proxy.socket; do
  ln -sf "$here/$u" "$unit_dir/$u"
done
systemctl --user daemon-reload
systemctl --user enable --now ollama-proxy.socket

# The first request starts Ollama (and waits for it), so this also warms it up.
"$here/pull-model.sh" "${1:-qwen3-embedding:0.6b}"
