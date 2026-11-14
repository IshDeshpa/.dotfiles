#!/bin/bash
SCRIPT_PATH="$(readlink -f "$0")"
SCRIPT_DIR="$(dirname "$SCRIPT_PATH")"
REPO_ROOT="$(git -C "$SCRIPT_DIR" rev-parse --show-toplevel)"
DEST="$HOME/.config"
mkdir -p "$DEST"

sudo systemctl enable ly.service
sudo systemctl enable NetworkManager.service

# Remove links to retired repo directories so they do not dangle in ~/.config.
for retired in spotifast; do
    target="$DEST/$retired"
    if [ -L "$target" ] && [[ "$(readlink "$target")" == "$REPO_ROOT"/* ]]; then
        rm "$target" && echo "Removed retired link $target"
    fi
done

for dir in "$REPO_ROOT"/*; do
    [ -d "$dir" ] || continue

    name="$(basename "$dir")"
    target="$DEST/$name"

    # Not config read from ~/.config: ly reads /etc/ly, ollama and waterfox
    # link their own files, and packages and scripts are not config.
    # Keep in sync with scripts/health-check.sh.
    case "$name" in
        ly|ollama|packages|scripts|themes|waterfox) continue ;;
    esac

    # Never nest links inside an existing directory or directory symlink.
    if [ -e "$target" ] && [ ! -L "$target" ]; then
        echo "Skipped $name: $target already exists and is not a symlink" >&2
        continue
    fi

    if ln -sfnT "$dir" "$target"; then
        echo "Linked $name → $target"
    else
        exit 1
    fi
done

ln -sf "$REPO_ROOT/.bashrc" "$HOME/.bashrc"
