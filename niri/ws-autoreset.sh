#!/bin/bash
# Reset names of emptied workspaces (except config-declared ones).
niri msg -j event-stream | while read -r _; do
    niri msg -j workspaces | jq -r '.[] | select(.name != null and .name != "control-deck" and .active_window_id == null) | .name' |
        xargs -r -d "\n" -I{} niri msg action unset-workspace-name {}
done
