# Tailscale scripts

Mullvad exit-node selection and a Waybar controller, backed by a shared Python
implementation. Route changes use one nonblocking lock so the user session and
system service cannot change routes at the same time.

Commands below run from the repository root.

## Files

| File | Purpose |
| --- | --- |
| `waybar-tailscale.sh` | Waybar status, toggle, random selection, and menu entry point. |
| `random-exit-node.sh` | Synchronous exit-node selector for terminal or service use. |
| `tailscale-route.py` | Discovery, ranking, verification, locking, and recovery. |
| `provision-tailscale-lock.sh` | Install runtime configuration and check root/operator lock access. |
| `tailscale-route.tmpfiles.conf` | Recreate the shared runtime directory and lock at boot. |
| `random-exit-node.service` | Optional oneshot service using Cloudflare checks. |
| `tests/` | Isolated backend tests and a fake Tailscale command. |
| `preview/` | Fixture-only Waybar config, styles, and GTK inspection helper. |

## Setup

Requires Linux, Python 3, Bash, Tailscale, GNU `timeout`, and curl for HTTPS
verification. The desktop integration uses Waybar, fuzzel, `notify-send`,
`pkill`, and `setsid`. Provisioning requires systemd tmpfiles, `flock`, and
`runuser`; the optional service also uses NetworkManager's `nm-online`.

The unit and preview config use `/home/ishdeshpa/.dotfiles`. Provisioning and
tmpfiles configuration designate `ishdeshpa` as the operator/group. Adjust these
values when using another account or checkout. The operator group should contain
only trusted users, and the user session needs Tailscale operator authorization
before it can change routes.

Provision the shared lock once:

```sh
sudo scripts/tailscale/provision-tailscale-lock.sh
```

This installs `/etc/tmpfiles.d/tailscale-route.conf` and creates
`/run/tailscale-route` with mode `2770` and `mutation.lock` with mode `0660`,
owned by `root:ishdeshpa`. It checks that the operator observes root's lock and
can acquire it after release. It preserves an existing lock inode and does not
deploy a service or change routes. Do not delete or replace the lock while a
controller may be running.

Host provisioning and service deployment were not confirmed in the previous
setup notes; a passing isolated test suite does not establish either.

## Usage

```sh
scripts/tailscale/waybar-tailscale.sh --status
scripts/tailscale/waybar-tailscale.sh --toggle
scripts/tailscale/waybar-tailscale.sh --random
scripts/tailscale/waybar-tailscale.sh --menu

scripts/tailscale/random-exit-node.sh --internet
scripts/tailscale/random-exit-node.sh --internet --region=us
scripts/tailscale/random-exit-node.sh --internet --region=non-us
scripts/tailscale/random-exit-node.sh --cloudflare
```

- `--status` emits Waybar JSON. It may launch a separate background verification.
- `--toggle` disconnects a running daemon, or starts a stopped daemon and selects
  an exit node. Disconnect never selects a node or reconnects.
- `--random` selects an exit node only while Tailscale is running.
- `--menu` offers a random US node, random non-US node, or no exit node. Regional
  choices may start Tailscale; clearing the exit node does not start it. Dismissing
  the menu makes no route change.
- The selector can start a stopped daemon. Its default mode is `--cloudflare`,
  and its default region is `all`.

Waybar actions launch in the background so the bar can display progress. Their
shell exit status reports launch, not completion; outcomes appear in notifications
and stderr. To wait for a controller action and obtain its result, use Python
directly, for example:

```sh
python3 scripts/tailscale/tailscale-route.py controller --toggle
```

Synchronous exit codes are `0` for success, `1` for failure, `2` for invalid
invocation, and `124` for timeout. Busy UI actions are ignored and return `0`
without a success notification; a busy selector returns `1`.

## Selection and routing behavior

Candidates must advertise an exit-node option, stable ID, IP address, and a DNS
name under `.mullvad.ts.net`. Country filtering uses `Location.CountryCode`;
unknown country is excluded from non-US selection.

Internet mode ranks candidates with up to eight concurrent Tailscale pings,
shuffles the fastest measured shortlist, and tries candidates until one passes.
If ranking produces no usable measurements, it uses a bounded shuffled fallback.
Partial rankings use only measured peers.

| Setting | Default | Meaning |
| --- | --- | --- |
| `TOP_N` | `10` | Ranked shortlist size, capped at 10. Must be a positive integer. |
| `MAX_EXIT_NODE_ATTEMPTS` | `12` | Unranked attempt limit. Must be a positive integer. |
| `XDG_CACHE_HOME` | `~/.cache` | Parent directory for `tailscale-route/ranking-*.json`. |
| `TAILSCALE_ROUTE_RUNTIME` | `/run/tailscale-route` | Runtime override for isolated tests; production callers must share one lock. |

Latency rankings are cached per region for five minutes; failed scans have a
60-second retry cooldown. Reboots, expiry, malformed records, and changed peer
addresses invalidate reuse as appropriate. Failed activation or probing evicts
the peer from regional rankings. Cache reads do not extend expiry, and every
selection still verifies the selected route. Cloudflare mode skips ranking.

Internet verification requires the exact requested exit peer to be active and
online before and after an HTTPS probe returning HTTP 204. Curl bypasses proxies
and `.curlrc` and validates certificates. This checks activation and reachability;
it does not independently verify the public egress IP. Cloudflare mode checks TCP
port 7844 on a Tunnel edge and does not establish general HTTPS connectivity.

Selection is **fail-open**: a failed selection attempts to clear the exit-node
setting, allowing direct traffic through the normal public IP. Only confirmed
clearing reports direct routing; failed cleanup reports routing as unconfirmed.

Commands have bounded timeouts and process-group cleanup. Ranking has a
30-second budget, selection has 120 seconds after startup, and failure cleanup
has a separate 10-second budget. Stale operation records are ignored for display
and recovered by the next action that acquires the lock.

## Waybar and service integration

The repository's `waybar/config.jsonc` uses left click to toggle and right click
to open the menu. Tooltips are disabled; signal 9 and five-second polling refresh
status. Labels distinguish off, switching, US, non-US, on without an exit node, unverified, and
unavailable states. Connected labels require HTTPS verification less than
60 seconds old; expired verification triggers a bounded background check.

The optional `random-exit-node.service` waits for network startup, runs the
selector in its default Cloudflare mode, and does not restart automatically on
failure. Its startup timeout is 240 seconds, including the network precondition
and cleanup; its stop allowance is 15 seconds. Root Cloudflare operations also
request a bounded, nonblocking restart of `cloudflared.service`.

After provisioning the lock and reviewing the unit's account-specific path,
install and enable it if boot-time selection is wanted:

```sh
sudo install -m 0644 scripts/tailscale/random-exit-node.service /etc/systemd/system/random-exit-node.service
sudo systemctl daemon-reload
sudo systemctl enable random-exit-node.service
```

Enabling schedules it for future boots. Starting it immediately with
`sudo systemctl start random-exit-node.service` changes the live route.

## Validation and preview

Run isolated tests and configuration checks without changing Tailscale routes:

```sh
python3 -m unittest discover -s scripts/tailscale/tests -v
bash -n scripts/tailscale/random-exit-node.sh scripts/tailscale/waybar-tailscale.sh scripts/tailscale/provision-tailscale-lock.sh
systemd-analyze verify scripts/tailscale/random-exit-node.service
```

Tests cover discovery, ranking/cache behavior, activation identity, cleanup,
timeouts, process termination, lock contention, recovery, asynchronous launch,
and disconnect behavior. They use temporary runtime/cache directories and fake
commands.

Open the separate fixture preview for up to 30 seconds:

```sh
timeout -k 1 30 waybar -c scripts/tailscale/preview/preview.jsonc -s scripts/tailscale/preview/preview.css
```

Its handlers only write fixture state and never invoke Tailscale or the route
controller. State and click logs use `/tmp/tailscale-waybar-preview`; set
`TAILSCALE_PREVIEW_RUNTIME` to isolate another preview session.

The optional GTK inspection helper requires GCC, pkg-config, and GTK 3 development
files. It logs labels, CSS classes, tooltip settings, and synthetic click results:

```sh
gcc -Wall -Wextra -shared -fPIC scripts/tailscale/preview/inspect-waybar.c -o /tmp/inspect-waybar.so $(pkg-config --cflags --libs gtk+-3.0)
TAILSCALE_FIXTURE_INSPECT=1 LD_PRELOAD=/tmp/inspect-waybar.so timeout -k 1 20 waybar -c scripts/tailscale/preview/preview.jsonc -s scripts/tailscale/preview/preview.css
```

Use this helper only with the fixture configuration: it emits synthetic clicks.
