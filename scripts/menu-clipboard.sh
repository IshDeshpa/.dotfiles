#!/bin/bash
# Clipboard history picker backed by cliphist and fuzzel.
#
#   menu-clipboard.sh          pick an entry and copy it
#   menu-clipboard.sh delete   remove the picked entry from history
#   menu-clipboard.sh wipe     clear all history (asks first)

set -e

mode="${1:-pick}"

if ! command -v cliphist >/dev/null 2>&1; then
    notify-send "Clipboard history" "cliphist is not installed" 2>/dev/null || true
    exit 1
fi

case "$mode" in
    pick)
        cliphist list | fuzzel --dmenu --with-nth 2 | cliphist decode | wl-copy
        ;;
    delete)
        cliphist list | fuzzel --dmenu --with-nth 2 | cliphist delete
        ;;
    wipe)
        answer="$(printf 'No\nYes\n' | fuzzel --dmenu -p 'Wipe clipboard history? ')"
        if [ "$answer" = "Yes" ]; then
            cliphist wipe
        fi
        ;;
    *)
        echo "Usage: $0 [pick|delete|wipe]" >&2
        exit 2
        ;;
esac
