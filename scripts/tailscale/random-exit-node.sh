#!/usr/bin/env bash
exec python3 "${BASH_SOURCE[0]%/*}/tailscale-route.py" selector "$@"
