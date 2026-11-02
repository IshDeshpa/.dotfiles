#!/usr/bin/env python3
"""Executable fixture for CLI/process integration tests; no real networking."""
import json
import os
from pathlib import Path
import signal
import sys
import time

root = Path(os.environ['TAILSCALE_TEST_DIR'])
command = Path(sys.argv[0]).name
args = sys.argv[1:]
with (root / 'commands').open('a') as log:
    log.write(json.dumps([command, *args]) + '\n')
control = json.loads((root / 'control').read_text())
value = json.loads((root / 'daemon').read_text())
if command == 'tailscale':
    if args == ['status', '--json']:
        print(control.get('status_output', json.dumps(value)))
    elif args and args[0] == 'ping':
        print(control.get('ping_output', 'pong from fixture in 1ms'))
    elif args and args[0] in ('down', 'up'):
        time.sleep(control.get('mutation_delay', 0))
        if control.get('fail_down') and args[0] == 'down':
            sys.exit(1)
        value['BackendState'] = 'Stopped' if args[0] == 'down' else 'Running'
        value.pop('ExitNodeStatus', None)
        (root / 'daemon').write_text(json.dumps(value))
    elif args and args[0] == 'set':
        target = args[1].split('=', 1)[1]
        if not target:
            if control.get('fail_clear'):
                sys.exit(1)
            value.pop('ExitNodeStatus', None)
        else:
            if control.get('hang_set'):
                signal.signal(signal.SIGTERM, signal.SIG_IGN)
                if control.get('fork_child'):
                    os.fork()
                with (root / 'workers').open('a') as pids:
                    pids.write(str(os.getpid()) + '\n')
                time.sleep(120)
            if not control.get('wrong_peer'):
                node = next(p for p in value['Peer'].values() if target in p['TailscaleIPs'])
                value['ExitNodeStatus'] = {'ID': node['ID'], 'Online': True}
        (root / 'daemon').write_text(json.dumps(value))
    else:
        sys.exit(2)
elif command == 'curl':
    print(control.get('http_code', '204'), end='')
elif command == 'fuzzel':
    if control.get('choice'):
        print(control['choice'])
    else:
        sys.exit(1)
# notify-send, pkill and systemctl are log-only fixtures.
