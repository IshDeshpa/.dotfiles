#!/usr/bin/env bash
case "${1-}" in
  --toggle|--random|--menu)
    # Waybar's interval worker waits for click handlers before refreshing.
    # Release that child immediately; the controller owns the lock and signals
    # progress/completion. Keep stderr for diagnostics in Waybar's log.
    setsid python3 "${BASH_SOURCE[0]%/*}/tailscale-route.py" controller "$@" </dev/null >/dev/null &
    ;;
  *)
    exec python3 "${BASH_SOURCE[0]%/*}/tailscale-route.py" controller "$@"
    ;;
esac
