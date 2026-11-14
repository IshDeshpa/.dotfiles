#!/bin/bash
set -euo pipefail

# Snapshot the focused workspace and its windows before closing anything.
workspace_id=$(niri msg -j workspaces | jq -er '.[] | select(.is_focused) | .id')
window_ids=$(niri msg -j windows | jq -r --argjson workspace_id "$workspace_id" \
    '.[] | select(.workspace_id == $workspace_id) | .id')

while IFS= read -r window_id; do
    [[ -n "$window_id" ]] || continue
    niri msg action close-window --id "$window_id" || true
done <<< "$window_ids"
