#!/usr/bin/env python3
"""Bounded, fail-open Tailscale operations shared by the service and Waybar UI."""
import argparse
import concurrent.futures
from contextlib import contextmanager
import ctypes
import fcntl
import ipaddress
import json
import math
import os
from pathlib import Path
import random
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid

ROOT = Path(os.environ.get('TAILSCALE_ROUTE_RUNTIME', '/run/tailscale-route'))
CACHE = Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache') / 'tailscale-route'
RANKING_TTL = 300
RANKING_RETRY = 60
DISCOVERY_WAIT = 20
BOOT = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
CANCEL = threading.Event()
TEXT = {'stopped': 'VPN off', 'connecting': 'VPN switching…', 'us': 'VPN US',
        'non-us': 'VPN non-US', 'unverified': 'VPN unverified', 'direct': 'VPN direct',
        'error': 'VPN unavailable'}


class Failure(Exception):
    def __init__(self, message, code=1, returncode=None):
        super().__init__(message)
        self.code = code
        self.returncode = returncode


def identity(pid):
    try:
        return Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def read(name, root=None):
    try:
        value = json.loads(((ROOT if root is None else root) / name).read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def write(name, value, root=None):
    root = ROOT if root is None else root
    fd, path = tempfile.mkstemp(prefix='.', dir=root)
    try:
        os.fchmod(fd, 0o660)
        with os.fdopen(fd, 'w') as stream:
            json.dump(value, stream)
        os.replace(path, root / name)
    finally:
        if os.path.exists(path):
            os.unlink(path)


def live(record):
    return (record.get('boot') == BOOT and record.get('deadline', 0) > time.monotonic()
            and identity(record.get('pid')) == record.get('start') and bool(record.get('start')))


def kill_group(pid, sig):
    try:
        os.killpg(pid, sig)
    except ProcessLookupError:
        pass


class Runner:
    def __init__(self, seconds=120, record=None):
        self.deadline = time.monotonic() + seconds
        self.record = record
        self.mutex = threading.Lock()
        self.children = {}

    def check(self):
        if CANCEL.is_set():
            raise Failure('Operation cancelled')
        if time.monotonic() >= self.deadline:
            raise Failure('Operation timed out', 124)

    def run(self, args, seconds, data=None):
        self.check()
        end = min(self.deadline, time.monotonic() + seconds)
        # A file avoids pipe deadlocks and unbounded in-memory diagnostic output.
        with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
            try:
                # The independent watchdog also bounds children if this owner is SIGKILLed
                # before it can journal or reap them. Its process group includes descendants.
                watchdog = ['timeout', '--kill-after=0.2s',
                            f'{max(0.001, end - time.monotonic()):.3f}s', *args]
                proc = subprocess.Popen(watchdog, stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL,
                                        stdout=output, stderr=errors,
                                        start_new_session=True, close_fds=True)
            except OSError as exc:
                raise Failure(f'Cannot run {args[0]}: {exc}') from exc
            try:
                with self.mutex:
                    self.children[proc.pid] = identity(proc.pid)
                    self.save()
                if data is not None:
                    proc.stdin.write(data.encode())
                    proc.stdin.close()
                while proc.poll() is None:
                    self.check()
                    if time.monotonic() >= end:
                        raise Failure(f'{args[0]} timed out', 124)
                    time.sleep(0.025)
                output.seek(0)
                result = output.read(4 * 1024 * 1024).decode(errors='replace')
                if proc.returncode:
                    raise Failure(f'{args[0]} failed ({proc.returncode})',
                                  124 if proc.returncode in (124, 137, -9) else 1, proc.returncode)
                return result
            except Failure as exc:
                # Keep stderr separate so warnings cannot corrupt JSON/stdout.
                # Include a bounded tail, including output emitted before timeout.
                errors.seek(0, os.SEEK_END)
                errors.seek(max(0, errors.tell() - 2048))
                detail = errors.read().decode(errors='replace').strip()
                if not detail:
                    output.seek(0, os.SEEK_END)
                    output.seek(max(0, output.tell() - 2048))
                    detail = output.read().decode(errors='replace').strip()
                message = f'{exc}: {detail}' if detail else str(exc)
                raise Failure(message, exc.code, exc.returncode) from exc
            finally:
                # Kill descendants even if their leader already exited. Reap before unlocking.
                kill_group(proc.pid, signal.SIGTERM)
                time.sleep(0.05)
                kill_group(proc.pid, signal.SIGKILL)
                proc.wait()
                with self.mutex:
                    self.children.pop(proc.pid, None)
                    self.save()
                try:
                    while os.waitpid(-proc.pid, 0)[0]:
                        pass
                except ChildProcessError:
                    pass

    def save(self):
        if self.record is not None:
            self.record['children'] = {str(k): v for k, v in self.children.items()}
            write('operation.json', self.record)

    def status(self):
        try:
            value = json.loads(self.run(['tailscale', 'status', '--json'], 2))
        except ValueError as exc:
            raise Failure('Malformed Tailscale status') from exc
        if not isinstance(value, dict) or value.get('BackendState') not in ('Running', 'Stopped'):
            raise Failure('Tailscale state unavailable or transitional')
        return value

    @contextmanager
    def budget(self, seconds):
        outer = self.deadline
        self.deadline = min(outer, time.monotonic() + seconds)
        try:
            yield
        finally:
            self.deadline = outer

    def wait_state(self, expected, seconds):
        with self.budget(seconds):
            while True:
                self.check()
                try:
                    if self.status()['BackendState'] == expected:
                        return
                except Failure:
                    self.check()
                time.sleep(0.1)

    def wait_active(self, peer):
        with self.budget(10):
            while not active(self.status(), peer):
                self.check()
                time.sleep(0.1)


def peers(status, region='all'):
    result = {}
    values = status.get('Peer')
    if not isinstance(values, dict):
        return []
    for peer in values.values():
        if not isinstance(peer, dict):
            continue
        # Tailscale advertises provider nodes with this DNS namespace. Never match
        # a free-text row/hostname or infer country from a failed regional query.
        dns = peer.get('DNSName', '')
        loc = peer.get('Location') or {}
        country = loc.get('CountryCode', '') if isinstance(loc, dict) else ''
        country = country.upper() if isinstance(country, str) else ''
        if not re.fullmatch('[A-Z]{2}', country):
            country = ''
        stable = peer.get('ID')
        ips = peer.get('TailscaleIPs') or []
        if not (isinstance(dns, str) and dns.rstrip('.').lower().endswith('.mullvad.ts.net')
                and peer.get('ExitNodeOption') is True and isinstance(stable, str) and stable
                and isinstance(ips, list) and ips):
            continue
        try:
            address = str(ipaddress.ip_address(ips[0]))
        except (ValueError, TypeError):
            continue
        if region == 'us' and country != 'US':
            continue
        if region == 'non-us' and (not country or country == 'US'):
            continue
        result[stable] = {'id': stable, 'address': address, 'country': country}
    return list(result.values())


def active(status, peer):
    node = status.get('ExitNodeStatus')
    return (status.get('BackendState') == 'Running' and isinstance(node, dict)
            and bool(peer.get('id')) and node.get('ID') == peer['id'] and node.get('Online') is True)


def probe(runner, peer, mode):
    if not active(runner.status(), peer):
        return False
    ok = False
    timed_out = False
    if mode == 'internet':
        endpoints = [('https://www.google.com/generate_204', '204'),
                     ('https://cp.cloudflare.com/generate_204', '204')]
        for url, expected in endpoints:
            try:
                # -q ignores ~/.curlrc (including insecure/proxy settings). TLS verification is default.
                answer = runner.run(['curl', '-q', '--noproxy', '*', '--proto', '=https',
                                     '--silent', '--show-error', '--connect-timeout', '3', '--max-time', '5',
                                     '--output', '/dev/null', '--write-out', '%{http_code}', url], 5)
                ok = answer.strip() == expected
                if not ok:
                    report('VPN probe failed', f'{url}: expected HTTP {expected}, got {answer.strip()[:80]}', False)
            except Failure as exc:
                report('VPN probe failed', f'{url}: {exc}', False)
                timed_out |= exc.code == 124
                runner.check()
            if ok:
                break
    else:
        for host in ('region1.v2.argotunnel.com', 'region2.v2.argotunnel.com'):
            try:
                runner.run(['bash', '-c', 'exec 3<>/dev/tcp/"$1"/7844', 'bash', host], 5)
                ok = True
                break
            except Failure as exc:
                report('VPN probe failed', f'{host}: {exc}', False)
                timed_out |= exc.code == 124
                runner.check()
    if not ok and timed_out:
        raise Failure('Reachability checks timed out', 124)
    return ok and active(runner.status(), peer)


def ranking_cache(region, candidates):
    record = read(f'ranking-{region}.json', CACHE)
    try:
        age = time.monotonic() - record['measured']
        ttl = RANKING_RETRY if record.get('unavailable') is True else RANKING_TTL
        if record.get('boot') != BOOT or not 0 <= age < ttl:
            return None
        if record.get('unavailable') is True:
            # Retry immediately if the eligible fleet changed since the failed scan.
            signature = sorted([peer['id'], peer['address']] for peer in candidates)
            return [] if signature and record.get('eligible') == signature else None
        eligible = {peer['id']: peer for peer in candidates}
        measured = {}
        for entry in record['peers']:
            peer = eligible.get(entry['id'])
            latency = float(entry['latency_ms'])
            if (peer and peer['address'] == entry['address']
                    and math.isfinite(latency) and latency >= 0):
                measured[peer['id']] = (latency, peer)
        return list(measured.values()) or None
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def save_ranking(region, measured, candidates=()):
    # An incomplete network map is not a measurement of node reachability.
    if not measured and not candidates:
        return
    try:
        CACHE.mkdir(mode=0o700, parents=True, exist_ok=True)
        write(f'ranking-{region}.json', {
            'boot': BOOT, 'measured': time.monotonic(),
            'peers': [dict(peer, latency_ms=latency) for latency, peer in measured],
            'unavailable': not measured,
            'eligible': sorted([peer['id'], peer['address']] for peer in candidates) if not measured else [],
        }, CACHE)
    except OSError:
        pass  # Cache availability must not affect route selection.


def forget_ranking(peer):
    # A failed activation/probe must not stay a preferred cached candidate.
    for region in ('all', 'us', 'non-us'):
        record = read(f'ranking-{region}.json', CACHE)
        entries = record.get('peers')
        if isinstance(entries, list):
            record['peers'] = [entry for entry in entries
                               if isinstance(entry, dict) and entry.get('id') != peer['id']]
            try:
                write(f'ranking-{region}.json', record, CACHE)
            except OSError:
                pass


def shortlist(runner, candidates, mode, top, attempts, region='all', use_cache=True):
    measured = ranking_cache(region, candidates) if mode == 'internet' and use_cache else None
    if measured is not None:
        selected = ([peer for _, peer in sorted(measured, key=lambda item: item[0])[:top]]
                    if measured else list(candidates))
        random.shuffle(selected)
        return selected if measured else selected[:attempts]
    rank_end = min(runner.deadline, time.monotonic() + 30)

    def ping(peer):
        try:
            answer = runner.run(['tailscale', 'ping', '--c=1', '--timeout=2s',
                                 '--until-direct=false', peer['address']], min(3, max(0, rank_end - time.monotonic())))
            match = re.search(r'^pong from .*?\bin\s+(\d+(?:\.\d+)?)\s*ms\b', answer, re.M)
            return (float(match[1]), peer) if match else None
        except Failure as exc:
            report('VPN ranking probe failed', f"{peer['address']}: {exc}", False)
            return None
    measured = []
    if mode == 'internet':
        # Submit batches: neither running work nor the pending queue grows with the fleet.
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            for offset in range(0, len(candidates), 8):
                runner.check()
                if time.monotonic() >= rank_end:
                    break
                for score in pool.map(ping, candidates[offset:offset + 8]):
                    if score:
                        measured.append(score)
        runner.check()
        if use_cache:
            save_ranking(region, measured, candidates)
    selected = ([peer for _, peer in sorted(measured, key=lambda item: item[0])[:top]]
                if measured else list(candidates))
    random.shuffle(selected)
    return selected if measured else selected[:attempts]


def clear(runner):
    runner.run(['tailscale', 'set', '--exit-node='], 8)
    while True:
        status = runner.status()
        if status.get('ExitNodeStatus') is None:
            return
        runner.check()
        time.sleep(0.1)


def discover(runner, region):
    end = min(runner.deadline, time.monotonic() + DISCOVERY_WAIT)
    last_error = ''
    while True:
        runner.check()
        try:
            candidates = peers(runner.status(), region)
            if candidates:
                return candidates
            last_error = f'No eligible Mullvad nodes in the current network map (region: {region})'
        except Failure as exc:
            last_error = f'Cannot read current network map: {exc}'
            report('VPN discovery retry', last_error, False)
        if time.monotonic() >= end:
            raise Failure(f'{last_error}; discovery wait expired', 124)
        time.sleep(min(0.25, max(0, end - time.monotonic())))


def select(runner, mode, region, top, attempts):
    candidates = discover(runner, region)
    saw_timeout = False
    last_error = ''
    for peer in shortlist(runner, candidates, mode, top, attempts, region):
        runner.check()
        try:
            runner.run(['tailscale', 'set', '--exit-node=' + peer['address']], 10)
            runner.wait_active(peer)
            if probe(runner, peer, mode):
                if mode == 'internet':
                    write('verified.json', dict(peer, boot=BOOT, verified=time.monotonic()))
                return peer
            last_error = f"{peer['address']}: reachability or active-peer verification failed"
            report('VPN candidate failed', last_error, False)
        except Failure as exc:
            last_error = f"{peer['address']}: {exc}"
            report('VPN candidate failed', last_error, False)
            saw_timeout |= exc.code == 124
            runner.check()
        if mode == 'internet':
            forget_ranking(peer)
    raise Failure('No working eligible Mullvad exit node; last failure: ' + last_error,
                  124 if saw_timeout else 1)


def best_effort(args):
    try:
        Runner(2).run(args, 2)
    except (Failure, OSError, ValueError):
        pass


def refresh():
    best_effort(['pkill', '-RTMIN+9', '-u', str(os.getuid()), '-x', 'waybar'])


def report(title, message, ui):
    try:
        print(f'{title}: {message}', file=sys.stderr)
    except OSError:
        pass
    if ui:
        best_effort(['notify-send', title, message])


def acquire():
    # Provisioned by tmpfiles. Never create/unlink/replace the shared lock inode.
    try:
        fd = os.open(ROOT / 'mutation.lock', os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except BlockingIOError:
        os.close(fd)
        return None
    except OSError as exc:
        raise Failure(f'Shared lock unavailable; install tailscale-route.tmpfiles.conf: {exc}') from exc


def recovery():
    previous = read('operation.json')
    if not previous:
        return False
    if previous.get('boot') == BOOT:
        owner = previous.get('pid')
        if identity(owner) == previous.get('start') and owner != os.getpid():
            # An expired owner still holding the lock cannot reach this branch.
            raise Failure('Previous operation owner is still alive')
        for pid, start in previous.get('children', {}).items():
            if start and identity(pid) in (start, None):
                kill_group(int(pid), signal.SIGKILL)
    return True


def operation(action, mode='internet', region='all', top=10, attempts=12, ui=True):
    try:
        fd = acquire()
    except Failure as exc:
        report('VPN unavailable', str(exc), ui and action != 'verify')
        return exc.code
    if fd is None:
        return 0 if ui else 1
    selection = action in ('select', 'random', 'region')
    cleanup_needed = selection
    record = None
    try:
        dirty = recovery()
        record = {'id': uuid.uuid4().hex, 'pid': os.getpid(), 'start': identity(os.getpid()),
                  'boot': BOOT, 'deadline': time.monotonic() + 195, 'children': {},
                  'loading': action not in ('verify', 'menu')}
        write('operation.json', record)
        # Publish the loading state before any status query or daemon command.
        # Waybar's signal handler can therefore render “VPN switching…” while
        # the mutation is still being prepared.
        refresh()
        if action == 'menu':
            # Hold the same lock while the menu is open: repeated clicks cannot open extras.
            try:
                choice = Runner(30, record).run(['fuzzel', '--dmenu', '--prompt=Tailscale: '], 30,
                                        'Random US node\nRandom non-US node\nNo exit node\n').strip()
            except Failure as exc:
                if exc.returncode == 1 and not CANCEL.is_set():
                    return 0  # fuzzel uses a nonzero exit code for dismissal.
                raise
            mapping = {'Random US node': ('region', 'us'),
                       'Random non-US node': ('region', 'non-us'), 'No exit node': ('clear', 'all')}
            if choice not in mapping:
                return 0
            action, region = mapping[choice]
            selection = action == 'region'
            cleanup_needed = selection
            # Lock remains owned through submission and subsequent state re-read.
        status_runner = Runner(2, record)
        status = status_runner.status()  # State is always re-read after acquiring lock.
        if action == 'toggle':
            action = 'down' if status['BackendState'] == 'Running' else 'region'
            selection = action == 'region'
            cleanup_needed = selection
        record.update(deadline=time.monotonic() + 165, loading=action != 'verify')
        write('operation.json', record)
        write('verified.json', {})
        refresh()
        runner = Runner(150, record)
        if dirty and action != 'down':
            clear(Runner(10, record))
        if action == 'down':
            runner.run(['tailscale', 'down'], 10)
            runner.wait_state('Stopped', 10)
            report('VPN disconnected', 'Tailscale is stopped.', ui)
        elif action == 'clear':
            clear(Runner(10, record))
            report('VPN exit node disabled', 'Direct routing confirmed.', ui)
        elif action == 'verify':
            write('check.json', {'boot': BOOT, 'attempted': time.monotonic()})
            runner.deadline = time.monotonic() + 20
            peer = next((p for p in peers(status) if active(status, p)), None)
            if not peer or not probe(runner, peer, 'internet'):
                raise Failure('Current exit node is unverified')
            write('verified.json', dict(peer, boot=BOOT, verified=time.monotonic()))
        else:
            if status['BackendState'] == 'Stopped':
                if action == 'random':
                    raise Failure('Tailscale is stopped; random selection will not start it')
                with runner.budget(30):
                    # Clear the saved exit preference first; bare up preserves other
                    # nondefault daemon settings instead of requiring --reset/all flags.
                    runner.run(['tailscale', 'set', '--exit-node='], 10)
                    runner.run(['tailscale', 'up'], 10)
                    runner.wait_state('Running', 30)
            runner.deadline = time.monotonic() + 120
            selected = select(runner, mode, region, top, attempts)
            report('VPN connected' if mode == 'internet' else 'Tunnel route verified',
                   f"Exit peer {selected['id']}; " + ('HTTPS reachability verified.' if mode == 'internet'
                   else 'Cloudflare TCP/7844 reachable; general internet not verified.'), ui)
        return 0
    except (Failure, OSError, ValueError, TypeError) as exc:
        code = getattr(exc, 'code', 1)
        message = str(exc)
        if cleanup_needed:
            CANCEL.clear()
            # Do not allow repeated cancellation to interrupt the separate cleanup budget.
            old = {s: signal.signal(s, signal.SIG_IGN) for s in (signal.SIGINT, signal.SIGTERM)}
            try:
                clear(Runner(10, record))
                message += '; direct routing confirmed.'
            except (Failure, OSError, ValueError, TypeError) as cleanup:
                message += f'; CLEANUP FAILED: routing unconfirmed ({cleanup}).'
            finally:
                for sig, handler in old.items():
                    signal.signal(sig, handler)
        elif action == 'clear':
            message += '; routing unconfirmed.'
        elif action == 'down':
            try:
                message += '; actual state: ' + Runner(2).status()['BackendState']
            except Failure:
                message += '; actual state unavailable'
        if action != 'verify':
            report('VPN timed out' if code == 124 else 'VPN failed', message, ui)
        return code
    finally:
        if record is not None:
            write('operation.json', {})
        refresh()
        if not ui and mode == 'cloudflare' and os.geteuid() == 0:
            best_effort(['systemctl', 'reset-failed', 'cloudflared.service'])
            best_effort(['systemctl', 'restart', '--no-block', 'cloudflared.service'])
        os.close(fd)


def invalidate_cache():
    try:
        fd = acquire()
        if fd is not None:
            try:
                write('verified.json', {})
            finally:
                os.close(fd)
    except (Failure, OSError):
        pass


def status_json(background=True):
    kind = 'error'
    try:
        record = read('operation.json')
        # Render progress without waiting for a slow or transitional daemon.
        if record.get('loading') and live(record):
            return {'text': TEXT['connecting'], 'class': 'connecting', 'alt': 'connecting'}
        status = Runner(2).status()
        cached = read('verified.json')
        valid = (cached.get('boot') == BOOT and 0 <= time.monotonic() - cached.get('verified', 0) < 60
                 and active(status, cached))
        if not valid and cached:
            invalidate_cache()
        if status['BackendState'] == 'Stopped':
            kind = 'stopped'
        elif not status.get('ExitNodeStatus'):
            kind = 'direct'
        elif valid:
            kind = 'us' if cached.get('country') == 'US' else ('non-us' if cached.get('country') else 'unverified')
        else:
            kind = 'unverified'
        check = read('check.json')
        retry = check.get('boot') != BOOT or time.monotonic() - check.get('attempted', 0) >= 15
        if background and kind == 'unverified' and not valid and retry:
            subprocess.Popen([sys.executable, str(Path(__file__).resolve()), 'controller', '--verify'],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             close_fds=True, start_new_session=True)
    except (Failure, OSError, TypeError, ValueError):
        invalidate_cache()
        kind = 'error'
    return {'text': TEXT[kind], 'class': kind, 'alt': kind}


def positive(value):
    if not re.fullmatch(r'[1-9][0-9]*', value):
        raise argparse.ArgumentTypeError('must be a positive integer')
    return int(value)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('role', choices=['selector', 'controller'])
    group = parser.add_mutually_exclusive_group()
    for name in ('internet', 'cloudflare', 'status', 'toggle', 'random', 'menu', 'verify'):
        group.add_argument('--' + name, action='store_true')
    parser.add_argument('--region', choices=['all', 'us', 'non-us'], default='all')
    args = parser.parse_args()
    if args.role == 'controller' and (args.internet or args.cloudflare or args.region != 'all'):
        parser.error('invalid controller invocation')
    if args.role == 'controller' and args.status:
        print(json.dumps(status_json(), ensure_ascii=False))
        return 0
    try:
        top = min(10, positive(os.environ.get('TOP_N', '10')))
        attempts = positive(os.environ.get('MAX_EXIT_NODE_ATTEMPTS', '12'))
    except argparse.ArgumentTypeError as exc:
        parser.error(str(exc))
    if args.role == 'selector':
        if any((args.status, args.toggle, args.random, args.menu, args.verify)):
            parser.error('selector accepts only --internet/--cloudflare and --region')
        return operation('select', 'internet' if args.internet else 'cloudflare', args.region, top, attempts, False)
    action = next((name for name in ('toggle', 'random', 'menu', 'verify') if getattr(args, name)), None)
    if action is None:
        parser.error('a controller action is required')
    return operation(action, top=top, attempts=attempts)


if __name__ == '__main__':
    # Adopt orphaned grandchildren so command groups can be killed AND reaped.
    ctypes.CDLL(None).prctl(36, 1, 0, 0, 0)  # Linux PR_SET_CHILD_SUBREAPER
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: CANCEL.set())
    try:
        sys.exit(main())
    except (Failure, OSError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(getattr(exc, 'code', 1))
