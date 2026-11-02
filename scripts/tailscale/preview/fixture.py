#!/usr/bin/env python3
"""Safe Waybar preview: never invokes Tailscale or the route controller."""
import json
import os
from pathlib import Path
import sys

states = {'stopped': 'VPN off', 'connecting': 'VPN switching…', 'us': 'VPN US',
          'non-us': 'VPN non-US', 'direct': 'VPN direct',
          'unverified': 'VPN unverified', 'error': 'VPN unavailable'}
root = Path(os.environ.get('TAILSCALE_PREVIEW_RUNTIME', '/tmp/tailscale-waybar-preview'))
root.mkdir(mode=0o700, exist_ok=True)
arg = sys.argv[1]
if arg in ('--toggle', '--menu'):
    with (root / 'clicks').open('a') as log:
        log.write(arg + '\n')
    (root / 'state').write_text('connecting' if arg == '--toggle' else 'us')
else:
    if arg == 'cycle':
        arg = (root / 'state').read_text().strip() if (root / 'state').exists() else 'stopped'
    if arg not in states:
        arg = 'error'
    print(json.dumps({'text': states[arg], 'class': arg, 'alt': arg}, ensure_ascii=False))
