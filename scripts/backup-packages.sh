#!/bin/bash

set -e

SCRIPT_PATH="$(readlink -f "$0")"
SCRIPT_DIR="$(dirname "$SCRIPT_PATH")"
REPO_ROOT="$(git -C "$SCRIPT_DIR" rev-parse --show-toplevel)"

PKG_DIR="$REPO_ROOT/packages"
mkdir -p "$PKG_DIR"

# Explicitly installed packages from the official repositories.
pacman -Qqen > "$PKG_DIR/repo.txt"
echo "Saved $(wc -l < "$PKG_DIR/repo.txt") repository packages to $PKG_DIR/repo.txt"

# Explicitly installed foreign packages (normally AUR).
pacman -Qqem > "$PKG_DIR/aur.txt"
echo "Saved $(wc -l < "$PKG_DIR/aur.txt") AUR packages to $PKG_DIR/aur.txt"

# Flatpak apps are not pacman packages, so they are recorded separately.
if command -v flatpak >/dev/null 2>&1; then
    flatpak list --app --columns=application | sort -u > "$PKG_DIR/flatpak.txt"
    echo "Saved $(wc -l < "$PKG_DIR/flatpak.txt") Flatpak apps to $PKG_DIR/flatpak.txt"
else
    echo "flatpak not installed; skipped $PKG_DIR/flatpak.txt"
fi

# Keep the combined profile list that restore-packages.sh full expects.
yay -Qqe > "$REPO_ROOT/package-list-full.txt"
echo "Saved combined list to $REPO_ROOT/package-list-full.txt"
