#!/bin/bash

# Sound file for warnings
SOUND="/usr/share/sounds/freedesktop/stereo/alarm-clock-elapsed.oga"

# Minimum battery threshold
THRESHOLD=15
HIBERNATE_THRESHOLD=5  # Strictly below 5% (0–4% with integer sysfs readings)

# Notification cooldown (in seconds)
WARN_INTERVAL=300   # 5 minutes
HIBERNATE_RETRY_INTERVAL=60

last_warn=0
last_hibernate=0

play_sound() {
    if command -v paplay &>/dev/null; then
        paplay "$SOUND" &
    elif command -v aplay &>/dev/null; then
        aplay "$SOUND" &
    fi
}

check_battery() {
    local power_supply=${1:-/sys/class/power_supply}
    local supply bat_path='' bat_lvl status now

    # Never hibernate while an external power supply is online.
    for supply in "$power_supply"/*; do
        if [[ $(cat "$supply/type" 2>/dev/null) != Battery ]] &&
            [[ $(cat "$supply/online" 2>/dev/null) == 1 ]]; then
            last_hibernate=0
            return
        fi
    done

    # Rediscover the first system battery so missing devices can recover.
    for supply in "$power_supply"/BAT*; do
        if [[ -d $supply ]]; then
            bat_path=$supply
            break
        fi
    done
    [[ -n $bat_path ]] || return 0
    bat_lvl=$(cat "$bat_path/capacity" 2>/dev/null)
    status=$(cat "$bat_path/status" 2>/dev/null)
    [[ $bat_lvl =~ ^[0-9]{1,3}$ ]] || return 0
    bat_lvl=$((10#$bat_lvl))
    (( bat_lvl <= 100 )) || return 0
    now=$(date +%s)

    if [[ $status == Discharging ]] && (( bat_lvl < HIBERNATE_THRESHOLD )); then
        if (( now - last_hibernate >= HIBERNATE_RETRY_INTERVAL )); then
            last_hibernate=$now
            # Notifications must not delay the emergency action.
            notify-send --urgency=critical "Battery Critical" "Level: ${bat_lvl}%. Hibernating now." &
            if ! systemctl --no-ask-password hibernate; then
                printf 'Battery: hibernation failed at %s%%; retrying in %ss.\n' \
                    "$bat_lvl" "$HIBERNATE_RETRY_INTERVAL" >&2
            fi
        fi
        return 0
    fi
    last_hibernate=0

    if [ "$status" = "Discharging" ] && [ "$bat_lvl" -le "$THRESHOLD" ]; then
        if (( now - last_warn >= WARN_INTERVAL )); then
            notify-send --urgency=critical "Battery Low" "Level: ${bat_lvl}%" &
            play_sound
            last_warn=$now
        fi
    fi

}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
    # Waybar invokes this once per update; share cooldowns across bar outputs.
    state_dir="${XDG_RUNTIME_DIR:?}/waybar-battery"
    mkdir -p -m 700 "$state_dir" || exit 1
    exec 9>"$state_dir/lock"
    flock -n 9 || exit 0
    if [[ -r $state_dir/state ]]; then
        read -r last_warn last_hibernate < "$state_dir/state"
        [[ $last_warn =~ ^[0-9]+$ ]] || last_warn=0
        [[ $last_hibernate =~ ^[0-9]+$ ]] || last_hibernate=0
    fi
    check_battery
    printf '%s %s\n' "$last_warn" "$last_hibernate" > "$state_dir/state"
fi
