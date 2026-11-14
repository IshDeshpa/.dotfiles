#!/usr/bin/env bash
# Read-only checks; never source configs or start applications/services.
set -uo pipefail

usage() {
    cat <<'EOF'
Usage: health-check.sh [--repo-only] [--strict] [--packages PROFILE]

  --repo-only         Check syntax only, without installed links, services, or hardware
  --packages PROFILE Check installed server/full packages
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
                server|full) profile=$1 ;;
                *) echo 'Expected package profile: server|full' >&2; exit 2 ;;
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

read_sysfs() {
    [[ -r $1 ]] || return 1
    local value
    value=$(<"$1") || return 1
    printf '%s' "$value"
}
hardware_check() {
    local path name base input fan ctrl dev disk aer class driver output value
    local label temp crit hottest=0 count critical media problems=0
    printf '\nHardware\n'
    for path in /sys/class/power_supply/BAT*; do
        [[ -d $path ]] || continue
        name=${path##*/}
        if [[ $(read_sysfs "$path/present") != 1 ]]; then
            report FAIL "$name is not present"
            continue
        fi
        report PASS "$name is present"
        value=$(read_sysfs "$path/charge_full" || read_sysfs "$path/energy_full")
        crit=$(read_sysfs "$path/charge_full_design" || read_sysfs "$path/energy_full_design")
        if [[ $value =~ ^[0-9]+$ && $crit =~ ^[0-9]+$ ]] && ((crit > 0)); then
            count=$((value * 100 / crit))
            if ((count >= 80)); then
                report PASS "$name holds ${count}% of design capacity"
            elif ((count >= 60)); then
                report WARN "$name holds ${count}% of design capacity; battery is aging"
            else
                report FAIL "$name holds only ${count}% of design capacity"
            fi
        else
            report WARN "$name capacity data is unavailable"
        fi
    done

    for input in /sys/class/hwmon/hwmon*/temp*_input; do
        [[ -r $input ]] || continue
        base=${input%_input}
        temp=$(read_sysfs "$input") || continue
        [[ $temp =~ ^-?[0-9]+$ ]] || continue
        ((temp > hottest)) && hottest=$temp
        crit=$(read_sysfs "${base}_crit") || continue
        name=$(read_sysfs "${input%/*}/name") || name=hwmon
        label=$(read_sysfs "${base}_label") || label=${base##*/}
        label="$name $label"
        if ((temp >= crit)); then
            report FAIL "$label is $((temp / 1000))°C, at or above critical $((crit / 1000))°C"
        elif ((temp >= crit - 10000)); then
            report WARN "$label is $((temp / 1000))°C, within 10°C of critical $((crit / 1000))°C"
        else
            report PASS "$label is $((temp / 1000))°C (critical $((crit / 1000))°C)"
        fi
    done

    for fan in /sys/class/hwmon/hwmon*/fan*_input; do
        [[ -r $fan ]] || continue
        value=$(read_sysfs "$fan") || continue
        label="$(read_sysfs "${fan%/*}/name" || echo hwmon) ${fan##*/}"
        if [[ $value == 0 ]] && ((hottest >= 60000)); then
            report WARN "$label is stopped while the hottest sensor reads $((hottest / 1000))°C"
        else
            report PASS "$label reports ${value} RPM"
        fi
    done

    for ctrl in /sys/class/nvme/nvme*; do
        [[ -d $ctrl ]] || continue
        value=$(read_sysfs "$ctrl/state")
        if [[ $value == live ]]; then
            report PASS "${ctrl##*/} controller is live"
        else
            report FAIL "${ctrl##*/} controller state is ${value:-unknown}"
        fi
    done
    if command -v smartctl >/dev/null 2>&1; then
        for dev in /dev/nvme[0-9]; do
            [[ -e $dev ]] || continue
            output=$(sudo -n smartctl -a "$dev" 2>&1)
            if [[ $output == *'password is required'* || $output == *'Permission denied'* || $output == *'sudo:'* ]]; then
                report WARN "${dev##*/} SMART needs sudo; run sudo -v, then rerun the check"
            elif [[ $output != *'PASSED'* && $output != *'SMART Health Status: OK'* ]]; then
                report FAIL "${dev##*/} SMART health is not passing"
                printf '%s\n' "$output"
            else
                critical=$(awk '/^Critical Warning:/ {print $3}' <<<"$output")
                media=$(awk -F: '/^Media and Data Integrity Errors:/ {gsub(/[ \t]/, "", $2); print $2}' <<<"$output")
                if [[ -n $critical && $critical != 0x00 ]]; then
                    report FAIL "${dev##*/} critical warning is $critical"
                elif [[ -n $media && $media != 0 ]]; then
                    report FAIL "${dev##*/} has $media media/data integrity errors"
                else
                    report PASS "${dev##*/} SMART health passed with no critical warnings"
                fi
            fi
        done
    else
        report WARN 'smartctl is unavailable; drive SMART check skipped'
    fi

    for dev in /sys/bus/pci/devices/*; do
        class=$(read_sysfs "$dev/class") || continue
        case ${class:0:4} in
            0x01|0x02|0x03|0x04) ;;
            *) continue ;;
        esac
        if [[ -e $dev/driver ]]; then
            driver=$(basename "$(readlink "$dev/driver")")
            report PASS "PCI ${dev##*/} is bound to $driver"
        else
            report WARN "PCI ${dev##*/} (class $class) has no driver bound"
        fi
    done
    for aer in /sys/bus/pci/devices/*/aer_dev_{correctable,nonfatal,fatal}; do
        [[ -r $aer ]] || continue
        count=$(awk '/^TOTAL_ERR_/ {total += $2} END {print total + 0}' "$aer")
        ((count == 0)) && continue
        problems=$((problems + 1))
        dev=${aer%/*}
        if [[ $aer == *fatal ]]; then
            report FAIL "PCI ${dev##*/} reports $count fatal ${aer##*aer_dev_} error(s)"
        else
            report WARN "PCI ${dev##*/} reports $count ${aer##*aer_dev_} error(s)"
        fi
    done
    ((problems == 0)) && report PASS 'PCI error counters are zero'

    for disk in /sys/block/nvme*n* /sys/block/sd*; do
        [[ -r $disk/ro ]] || continue
        if [[ $(read_sysfs "$disk/ro") == 1 ]]; then
            report FAIL "${disk##*/} is write-protected"
        else
            report PASS "${disk##*/} is writable"
        fi
    done

    if command -v rfkill >/dev/null 2>&1; then
        if ! output=$(rfkill list 2>&1); then
            report WARN "Cannot query rfkill: $output"
        elif grep -q 'blocked: yes' <<<"$output"; then
            report WARN 'A wireless radio is blocked; inspect with rfkill list'
        else
            report PASS 'Wireless and Bluetooth radios are not blocked'
        fi
    else
        report WARN 'rfkill is unavailable; radio block check skipped'
    fi
    if command -v bluetoothctl >/dev/null 2>&1; then
        output=$(timeout 5s bluetoothctl show 2>&1)
        if grep -q 'Powered: yes' <<<"$output"; then
            report PASS 'Bluetooth controller is powered'
        else
            report WARN 'Bluetooth controller is not powered or unavailable'
        fi
    fi

    if command -v pactl >/dev/null 2>&1; then
        if ! output=$(timeout 5s pactl list short sinks 2>&1); then
            report WARN "Cannot query audio server: $output"
        elif [[ -z $output ]]; then
            report FAIL 'No audio output devices are available'
        else
            report PASS "$(wc -l <<<"$output") audio output(s) available"
        fi
    fi

    if kernel_log=$(sudo -n dmesg --level=warn,err,crit,alert,emerg 2>&1); then
        count=$(grep -Eic 'I/O error|Hardware Error|Machine check|mce:|EDAC|PCIe Bus Error|nvme.*(controller is down|timed out)' <<<"$kernel_log")
        if ((count > 0)); then
            report FAIL "Kernel log has $count hardware error line(s) this boot"
            grep -Ei 'I/O error|Hardware Error|Machine check|mce:|EDAC|PCIe Bus Error|nvme.*(controller is down|timed out)' <<<"$kernel_log" | head -5
        else
            report PASS 'Kernel log has no hardware error lines this boot'
        fi
        count=$(grep -Eic 'iwlwifi.*(error|firmware crash)|amdgpu.*(GPU reset|ring .* timeout)|xhci.*(died|error)|AER:|thermal.*(throttl|critical)|over-current' <<<"$kernel_log")
        if ((count > 0)); then
            report WARN "Kernel log has $count hardware warning line(s) this boot"
        fi
    else
        report WARN "Kernel log unreadable without sudo; run sudo -v, then rerun the check: $kernel_log"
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
    # These directories are not linked whole into ~/.config: their files are
    # linked individually, they are read from /etc, or they are not config.
    # Only a link that exists is checked, so broken links still fail.
    not_dir_linked=' ly ollama packages scripts themes waterfox fish kitty nirinit systemd '
    for dir in "$repo_root"/*; do
        [[ -d $dir ]] || continue
        name=${dir##*/}
        if [[ $not_dir_linked == *" $name "* && ! -L $HOME/.config/$name ]]; then
            continue
        fi
        check_link "$HOME/.config/$name" "$dir"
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

    hardware_check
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
