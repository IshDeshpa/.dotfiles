#!/usr/bin/env bash
# Provision only the shared lock; this does not enable/restart any service or change routes.
set -euo pipefail
if [[ $EUID != 0 ]]; then
    printf 'Run this provisioning script as root. No interactive sudo is used internally.\n' >&2
    exit 1
fi
if (($#)); then
    printf 'Usage: %s\n' "$0" >&2
    exit 2
fi
operator=ishdeshpa
timeout -k 1 3 id "$operator" >/dev/null
timeout -k 1 3 install -m 0644 "${BASH_SOURCE[0]%/*}/tailscale-route.tmpfiles.conf" /etc/tmpfiles.d/tailscale-route.conf
timeout -k 1 5 systemd-tmpfiles --create /etc/tmpfiles.d/tailscale-route.conf
# Both identities must open and exclusively lock the SAME inode. Never recreate it.
exec 9<>/run/tailscale-route/mutation.lock
timeout -k 1 3 flock -n 9
timeout -k 1 3 runuser -u "$operator" -- python3 -c '
import fcntl, os
fd = os.open("/run/tailscale-route/mutation.lock", os.O_RDWR)
try:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    print("Operator can open the shared lock and observes the root owner.")
else:
    raise SystemExit("ERROR: operator did not observe root lock contention")
'
timeout -k 1 3 flock -u 9
timeout -k 1 3 runuser -u "$operator" -- python3 -c '
import fcntl, os
fd = os.open("/run/tailscale-route/mutation.lock", os.O_RDWR)
fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
print("Operator acquired the root-provisioned lock after root released it.")
'
printf 'Root/operator lock access verified. No service was deployed.\n'
