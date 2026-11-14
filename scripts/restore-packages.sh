#!/bin/bash

set -e

usage() {
    echo "Usage: $0 [--dry-run] {server|full|packages|/path/to/pkglist}"
    echo "  packages  restore packages/repo.txt, packages/aur.txt and packages/flatpak.txt"
    exit 1
}

DRY_RUN="no"
if [ "$1" = "--dry-run" ]; then
    DRY_RUN="yes"
    shift
fi

if [ -z "$1" ]; then
    usage
fi

SCRIPT_PATH="$(readlink -f "$0")"
SCRIPT_DIR="$(dirname "$SCRIPT_PATH")"
REPO_ROOT="$(git -C "$SCRIPT_DIR" rev-parse --show-toplevel)"
DEST="$HOME/.config"

case "$1" in
    server)   PKG_FILE="$REPO_ROOT/package-list-server.txt" ;;
    full)     PKG_FILE="$REPO_ROOT/package-list-full.txt" ;;
    packages) PKG_FILE="" ;;
    *)        PKG_FILE="$1" ;;  # direct file path
esac

if [ -n "$PKG_FILE" ] && [ ! -f "$PKG_FILE" ]; then
    echo "Package list not found: $PKG_FILE"
    exit 1
fi

# Preflight: report what would be installed and what is already present.
# Nothing is installed or linked in this mode.
dry_run_report() {
    local list="$1" label="$2" present missing
    present=0
    missing=()
    while read -r pkg; do
        [ -z "$pkg" ] && continue
        if pacman -Qq "$pkg" >/dev/null 2>&1; then
            present=$((present + 1))
        else
            missing+=("$pkg")
        fi
    done < "$list"

    echo "[$label] $present installed, ${#missing[@]} missing (from $list)"
    if [ "${#missing[@]}" -gt 0 ]; then
        printf '  missing: %s\n' "${missing[*]}"
    fi
}

# Preflight for repository packages: flag names the sync databases do not know.
dry_run_check_repo_names() {
    local list="$1" unknown
    unknown="$(comm -23 <(sort -u "$list") <(pacman -Slq | sort -u))"
    if [ -n "$unknown" ]; then
        echo "[repo] not found in official repositories (may be AUR):"
        echo "$unknown" | sed 's/^/  /'
    fi
}

if [ "$1" = "packages" ]; then
    REPO_LIST="$REPO_ROOT/packages/repo.txt"
    AUR_LIST="$REPO_ROOT/packages/aur.txt"
    FLATPAK_LIST="$REPO_ROOT/packages/flatpak.txt"

    for f in "$REPO_LIST" "$AUR_LIST"; do
        if [ ! -f "$f" ]; then
            echo "Missing $f. Run scripts/backup-packages.sh on a machine that has it."
            exit 1
        fi
    done

    if [ "$DRY_RUN" = "yes" ]; then
        dry_run_report "$REPO_LIST" repo
        dry_run_check_repo_names "$REPO_LIST"
        dry_run_report "$AUR_LIST" aur
        if [ -f "$FLATPAK_LIST" ]; then
            echo "[flatpak] $(wc -l < "$FLATPAK_LIST") apps recorded in $FLATPAK_LIST"
        fi
        echo "Dry run: no changes made."
        exit 0
    fi

    sudo pacman -Sy --needed - < "$REPO_LIST"
    yay -S --needed - < "$AUR_LIST"

    if [ -f "$FLATPAK_LIST" ] && command -v flatpak >/dev/null 2>&1; then
        xargs -r flatpak install -y --noninteractive flathub < "$FLATPAK_LIST"
    fi

    "$REPO_ROOT/scripts/cleanup.sh"
    exit 0
fi

if [ "$DRY_RUN" = "yes" ]; then
    dry_run_report "$PKG_FILE" profile
    dry_run_check_repo_names "$PKG_FILE"
    echo "Dry run: no changes made."
    exit 0
fi

yay -Sy rustup
rustup default stable

yay -Sy --needed - < "$PKG_FILE"

"$REPO_ROOT/scripts/cleanup.sh"
