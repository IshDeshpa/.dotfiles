#!/usr/bin/env bash
# Read-only checks; never source configs or start applications/services.
set -uo pipefail

usage() {
    cat <<'EOF'
Usage: health-check.sh [--repo-only] [--strict] [--packages PROFILE]

  --repo-only         Check syntax only, without installed links or services
  --packages PROFILE Check installed server/minimal/base/full packages
  --strict           Exit unsuccessfully on warnings as well as failures
  -h, --help         Show this help

Exit codes: 0 = no failures, 1 = failed checks (or strict warnings), 2 = usage error.
EOF
}

repo_only=false
strict=false
profile=
while (($#)); do
    case "$1" in
        --repo-only) repo_only=true ;;
        --strict) strict=true ;;
        --packages)
            shift
            case "${1:-}" in
                server|minimal|base|full) profile=$1 ;;
                *) echo 'Expected package profile: server|minimal|base|full' >&2; exit 2 ;;
            esac ;;
        -h|--help) usage; exit 0 ;;
        *) printf 'Unknown option: %s\n' "$1" >&2; usage >&2; exit 2 ;;
    esac
    shift
done
if $repo_only && [[ -n $profile ]]; then
    echo '--repo-only cannot be combined with --packages' >&2
    exit 2
fi

script_path=$(readlink -f -- "${BASH_SOURCE[0]}") || exit 1
repo_root=$(cd -- "$(dirname -- "$script_path")/.." && pwd -P) || exit 1
passes=0 warnings=0 failures=0
report() {
    local level=$1
    shift
    printf '[%s] %s\n' "$level" "$*"
    case "$level" in
        PASS) passes=$((passes + 1)) ;;
        WARN) warnings=$((warnings + 1)) ;;
        FAIL) failures=$((failures + 1)) ;;
    esac
}
check() {
    local label=$1 output
    shift
    if output=$("$@" 2>&1); then
        report PASS "$label"
    else
        report FAIL "$label"
        printf '%s\n' "$output"
    fi
}
check_link() {
    local target=$1 expected=$2
    if [[ -L $target && ! -e $target ]]; then
        report FAIL "$target is a broken symlink"
    elif [[ ! -e $target ]]; then
        report WARN "$target is missing; expected a link to $expected"
    elif [[ ! -L $target ]]; then
        report WARN "$target is not a symlink; config.sh skips existing directories"
    elif [[ $(readlink -f -- "$target") != "$(readlink -f -- "$expected")" ]]; then
        report FAIL "$target points elsewhere; expected $expected"
    else
        report PASS "$target links to this checkout"
    fi
}

printf 'Dotfiles health check: %s\n\n' "$repo_root"
check '.bashrc syntax' bash -n "$repo_root/.bashrc"
# Exclude vendored plugins and assets; include nested first-party scripts.
while IFS= read -r -d '' file; do
    IFS= read -r shebang < "$file"
    parser=bash
    [[ $shebang == '#!/bin/sh' || $shebang == '#!/usr/bin/env sh' ]] && parser=sh
    check "${file#"$repo_root/"} syntax" "$parser" -n "$file"
done < <(
    for source_dir in scripts niri ollama waterfox; do
        [[ -d $repo_root/$source_dir ]] || continue
        find "$repo_root/$source_dir" -type f -name '*.sh' -print0
    done
)

if command -v fish >/dev/null 2>&1; then
    for file in "$repo_root"/fish/*.fish; do
        [[ -f $file ]] || continue
        check "${file#"$repo_root/"} syntax" fish --no-config --no-execute "$file"
    done
else
    report WARN 'fish is unavailable; Fish syntax check skipped'
fi
if command -v niri >/dev/null 2>&1; then
    check 'Niri configuration' niri validate --config "$repo_root/niri/config.kdl"
else
    report WARN 'niri is unavailable; Niri validation skipped'
fi

if ! $repo_only; then
    # Match scripts/config.sh, which currently installs into ~/.config even if
    # XDG_CONFIG_HOME is set.
    if [[ ${XDG_CONFIG_HOME:-$HOME/.config} != "$HOME/.config" ]]; then
        report WARN 'XDG_CONFIG_HOME differs from ~/.config, where config.sh installs links'
    fi
    for dir in "$repo_root"/*; do
        [[ -d $dir ]] || continue
        check_link "$HOME/.config/${dir##*/}" "$dir"
    done
    check_link "$HOME/.bashrc" "$repo_root/.bashrc"
    while IFS= read -r -d '' file; do
        [[ -e $file ]] || report FAIL "Broken service link: ${file#"$repo_root/"} -> $(readlink -- "$file")"
    done < <(find "$repo_root/systemd" -type l -print0)

    if command -v systemctl >/dev/null 2>&1 && command -v timeout >/dev/null 2>&1; then
        if output=$(timeout 10s systemctl --user --failed --no-legend --plain --no-pager 2>&1); then
            if [[ -n $output ]]; then
                report FAIL 'Failed user services (inspect with systemctl --user status UNIT)'
                printf '%s\n' "$output"
            else
                report PASS 'No failed user services'
            fi
        else
            report WARN "Cannot query user services: $output"
        fi
    else
        report WARN 'systemctl or timeout is unavailable; user service check skipped'
    fi
fi

if [[ -n $profile ]]; then
    if command -v pacman >/dev/null 2>&1; then
        package_file="$repo_root/package-list-$profile.txt"
        if [[ ! -r $package_file ]]; then
            report FAIL "Cannot read $package_file"
        else
            while IFS= read -r package || [[ -n $package ]]; do
                [[ -z $package || $package == \#* ]] && continue
                if pacman -Q -- "$package" >/dev/null 2>&1; then
                    report PASS "Package installed: $package"
                else
                    report WARN "Package missing: $package (profile: $profile)"
                fi
            done < "$package_file"
        fi
    else
        report WARN 'pacman is unavailable; package check skipped'
    fi
fi

printf '\nSummary: %d passed, %d warnings, %d failures\n' "$passes" "$warnings" "$failures"
if ((failures > 0)) || { $strict && ((warnings > 0)); }; then
    exit 1
fi
exit 0
