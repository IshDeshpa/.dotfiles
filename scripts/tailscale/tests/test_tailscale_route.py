import concurrent.futures
import ctypes
import importlib.util
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / 'tailscale-route.py'
spec = importlib.util.spec_from_file_location('route', SOURCE)
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)


def peer(index=1, country='US', **extra):
    return dict(ID=f'id{index}', DNSName=f'node{index}.mullvad.ts.net.',
                TailscaleIPs=[f'100.64.0.{index}'], Location={'CountryCode': country},
                ExitNodeOption=True, **extra)


def status(state='Running', active='id1', online=True, nodes=None):
    value = {'BackendState': state, 'Peer': {str(i): p for i, p in enumerate(nodes or [peer()])}}
    if active:
        value['ExitNodeStatus'] = {'ID': active, 'Online': online}
    return value


class FixtureRunner:
    def __init__(self, value=None, pings=None):
        self.value = value or status()
        self.pings = pings or {}
        self.calls = []
        self.deadline = time.monotonic() + 120

    def run(self, args, seconds, data=None):
        self.calls.append(args)
        if args[1] == 'ping':
            return self.pings.get(args[-1], 'changed format')
        if args[0] == 'curl':
            return '204'
        if args[:2] == ['tailscale', 'set']:
            if args[-1] == '--exit-node=':
                self.value.pop('ExitNodeStatus', None)
            else:
                idx = args[-1].split('.')[-1]
                self.value['ExitNodeStatus'] = {'ID': 'id' + idx, 'Online': True}
        return ''

    def status(self):
        return self.value

    def check(self):
        pass

    def wait_active(self, peer):
        if not r.active(self.value, peer):
            raise r.Failure("wrong peer", 124)


class Contracts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old_root = r.ROOT
        self.old_cache = r.CACHE
        r.ROOT = Path(self.temp.name)
        r.CACHE = r.ROOT / 'cache'
        (r.ROOT / 'mutation.lock').touch()
        r.CANCEL.clear()
        self.quiet = patch.object(r, 'best_effort')
        self.quiet.start()

    def tearDown(self):
        self.quiet.stop()
        r.ROOT = self.old_root
        r.CACHE = self.old_cache
        r.CANCEL.clear()
        self.temp.cleanup()

    def test_identity_must_match_and_be_online(self):
        expected = {'id': 'id2'}
        for value in (status(), status(active='id2', online=False), status(state='Stopped', active='id2'),
                      {'BackendState': 'Running', 'ExitNodeStatus': {'ID': 'id2'}}):
            self.assertFalse(r.active(value, expected))
        self.assertTrue(r.active(status(active='id2'), expected))
        self.assertFalse(r.active(status(), {}))

    def test_structured_provider_country_and_deduplication(self):
        fake = peer(3)
        fake['DNSName'] = 'mullvad.attacker.example.'
        nodes = [peer(), peer(), peer(2, 'DE'), peer(4, ''), fake]
        self.assertEqual([p['id'] for p in r.peers(status(nodes=nodes), 'non-us')], ['id2'])
        self.assertEqual(len(r.peers(status(nodes=nodes))), 3)
        self.assertEqual([p['id'] for p in r.peers(status(nodes=nodes), 'us')], ['id1'])

    def test_ranked_shortlist_partial_and_unparseable(self):
        candidates = r.peers(status(nodes=[peer(i) for i in range(1, 31)]))
        runner = FixtureRunner(pings={p['address']: f'pong from x in {i}ms' for i, p in enumerate(candidates)})
        chosen = r.shortlist(runner, candidates, 'internet', 10, 12, use_cache=False)
        self.assertEqual({p['id'] for p in chosen}, {f'id{i}' for i in range(1, 11)})
        runner.pings = {candidates[20]['address']: 'pong from node via DERP in 1.5ms'}
        self.assertEqual(r.shortlist(runner, candidates, 'internet', 10, 12, use_cache=False), [candidates[20]])
        runner.pings = {}
        self.assertEqual(len(r.shortlist(runner, candidates, 'internet', 10, 12, use_cache=False)), 12)

    def test_rankings_reused_without_pings_until_expiry(self):
        candidates = r.peers(status(nodes=[peer(i) for i in range(1, 21)]))
        runner = FixtureRunner(pings={p['address']: f'pong from node in {i}ms'
                                     for i, p in enumerate(candidates)})
        first = r.shortlist(runner, candidates, 'internet', 10, 12)
        self.assertEqual(len(runner.calls), 20)
        record = r.read('ranking-all.json', r.CACHE)
        runner.calls.clear()
        second = r.shortlist(runner, candidates, 'internet', 10, 12)
        self.assertEqual({p['id'] for p in first}, {p['id'] for p in second})
        self.assertEqual(runner.calls, [])
        self.assertEqual(r.read('ranking-all.json', r.CACHE)['measured'], record['measured'])
        for changes in ({'measured': time.monotonic() - r.RANKING_TTL - 1},
                        {'boot': 'previous-boot'}, {'measured': time.monotonic() + 60},
                        {'peers': None}):
            r.write('ranking-all.json', dict(record, **changes), r.CACHE)
            runner.calls.clear()
            r.shortlist(runner, candidates, 'internet', 10, 12)
            self.assertEqual(len(runner.calls), 20)

    def test_rank_cache_respects_current_eligibility_address_and_region(self):
        candidates = r.peers(status(nodes=[peer(), peer(2, 'DE'), peer(3)]))
        r.save_ranking('all', [(1, candidates[0]), (2, candidates[1]), (3, candidates[2])])
        changed = dict(candidates[2], address='100.64.0.99')
        self.assertEqual(r.ranking_cache('all', [candidates[1], changed]), [(2, candidates[1])])
        self.assertIsNone(r.ranking_cache('us', candidates))
        self.assertIsNone(r.ranking_cache('non-us', candidates))
        r.forget_ranking(candidates[0])
        self.assertEqual([p['id'] for _, p in r.ranking_cache('all', candidates)], ['id2', 'id3'])

    def test_cached_selection_still_verifies_and_evicts_failed_peers(self):
        runner = FixtureRunner(status(nodes=[peer(), peer(2)]))
        candidates = r.peers(runner.status())
        r.save_ranking('all', [(1, candidates[0]), (2, candidates[1])])
        with patch.object(r.random, 'shuffle'), patch.object(r, 'probe', side_effect=[False, True]) as probe:
            self.assertEqual(r.select(runner, 'internet', 'all', 10, 12)['id'], 'id2')
            self.assertEqual(probe.call_count, 2)
        self.assertEqual([c[-1] for c in runner.calls],
                         ['--exit-node=100.64.0.1', '--exit-node=100.64.0.2'])
        self.assertEqual([p['id'] for _, p in r.ranking_cache('all', candidates)], ['id2'])

    def test_unwritable_or_corrupt_cache_does_not_break_ranking(self):
        candidates = r.peers(status())
        runner = FixtureRunner(pings={candidates[0]['address']: 'pong from node in 1ms'})
        r.CACHE.write_text('not a directory')
        self.assertEqual(r.shortlist(runner, candidates, 'internet', 10, 12), candidates)
        r.CACHE.unlink()
        r.CACHE.mkdir()
        (r.CACHE / 'ranking-all.json').write_text('{broken')
        runner.calls.clear()
        self.assertEqual(r.shortlist(runner, candidates, 'internet', 10, 12), candidates)
        self.assertEqual(len(runner.calls), 1)

    def test_unavailable_ranking_is_cached_briefly_and_fallback_stays_bounded(self):
        candidates = r.peers(status(nodes=[peer(i) for i in range(1, 21)]))
        runner = FixtureRunner()
        self.assertEqual(len(r.shortlist(runner, candidates, 'internet', 10, 12)), 12)
        self.assertEqual(len(runner.calls), 20)
        record = r.read('ranking-all.json', r.CACHE)
        runner.calls.clear()
        self.assertEqual(len(r.shortlist(runner, candidates, 'internet', 10, 12)), 12)
        self.assertEqual(runner.calls, [])
        self.assertIsNone(r.ranking_cache('all', candidates[:-1]))
        r.write('ranking-all.json', dict(record, measured=time.monotonic() - r.RANKING_RETRY - 1), r.CACHE)
        r.shortlist(runner, candidates, 'internet', 10, 12)
        self.assertEqual(len(runner.calls), 20)

    def test_evicted_rankings_trigger_rescan_and_cloudflare_does_not_use_cache(self):
        candidates = r.peers(status())
        r.save_ranking('all', [(1, candidates[0])])
        r.forget_ranking(candidates[0])
        self.assertIsNone(r.ranking_cache('all', candidates))
        runner = FixtureRunner(pings={candidates[0]['address']: 'pong from node in 1ms'})
        r.shortlist(runner, candidates, 'internet', 10, 12)
        self.assertEqual(len(runner.calls), 1)
        runner.calls.clear()
        with patch.object(r, 'ranking_cache') as cache:
            self.assertEqual(r.shortlist(runner, candidates, 'cloudflare', 10, 12), candidates)
            cache.assert_not_called()
        self.assertEqual(runner.calls, [])

    def test_probe_identity_before_and_after_and_curl_security(self):
        runner = FixtureRunner()
        p = r.peers(runner.status())[0]
        self.assertTrue(r.probe(runner, p, 'internet'))
        command = runner.calls[0]
        self.assertEqual(command[:4], ['curl', '-q', '--noproxy', '*'])
        self.assertNotIn('--insecure', command)
        with patch.object(runner, 'status', side_effect=[status(), status(active='id2')]):
            self.assertFalse(r.probe(runner, p, 'internet'))
        with patch.object(runner, 'run', return_value='200'):
            self.assertFalse(r.probe(runner, p, 'internet'))

    def test_status_is_one_object_for_invalid_input(self):
        for value in ('', '{', 'null', '[]', '{}', '{"BackendState":"NeedsLogin"}'):
            with patch.object(r.Runner, 'run', return_value=value):
                self.assertEqual(r.status_json(False)['class'], 'error')

    def test_status_cache_expiry_change_offline_and_stopped(self):
        p = r.peers(status())[0]
        def cache(age=0):
            r.write('verified.json', dict(p, boot=r.BOOT, verified=time.monotonic() - age))
        cache()
        with patch.object(r.Runner, 'status', return_value=status()):
            self.assertEqual(r.status_json(False)['class'], 'us')
            cache(61)
            self.assertEqual(r.status_json(False)['class'], 'unverified')
        for value, expected in ((status(active='id2'), 'unverified'), (status(online=False), 'unverified'),
                                (status(state='Stopped'), 'stopped'), (status(active=None), 'direct')):
            cache()
            with patch.object(r.Runner, 'status', return_value=value):
                self.assertEqual(r.status_json(False)['class'], expected)
                self.assertEqual(r.read('verified.json'), {})

    def test_running_without_exit_node_is_shown_as_vpn_on(self):
        with patch.object(r.Runner, 'status', return_value=status(active=None)):
            self.assertEqual(r.status_json(False),
                             {'text': 'VPN on', 'class': 'direct', 'alt': 'direct'})

    def test_loading_records_require_identity_and_deadline(self):
        record = dict(pid=os.getpid(), start=r.identity(os.getpid()), boot=r.BOOT,
                      deadline=time.monotonic() + 10, loading=True)
        with patch.object(r.Runner, 'status', return_value=status()):
            r.write('operation.json', record)
            self.assertEqual(r.status_json(False)['class'], 'connecting')
            for changes in ({'deadline': 0}, {'start': 'reused'}, {'pid': 99999999},
                            {'boot': 'previous-boot'}, {'loading': False}):
                r.write('operation.json', dict(record, **changes))
                self.assertEqual(r.status_json(False)['class'], 'unverified')

    def test_loading_status_does_not_query_daemon(self):
        r.write('operation.json', dict(pid=os.getpid(), start=r.identity(os.getpid()),
                                      boot=r.BOOT, deadline=time.monotonic() + 10, loading=True))
        with patch.object(r.Runner, 'status', side_effect=r.Failure('daemon unavailable')) as query, \
             patch.object(r.subprocess, 'Popen') as spawn:
            self.assertEqual(r.status_json(),
                             {'text': 'VPN switching…', 'class': 'connecting', 'alt': 'connecting'})
            query.assert_not_called()
            spawn.assert_not_called()

    def test_toggle_disconnect_isolated(self):
        with patch.object(r.Runner, 'status', return_value=status()), patch.object(r.Runner, 'run') as cmd, \
             patch.object(r.Runner, 'wait_state') as wait, patch.object(r, 'select') as select:
            self.assertEqual(r.operation('toggle'), 0)
            self.assertEqual(cmd.call_args.args[0], ['tailscale', 'down'])
            wait.assert_called_once_with('Stopped', 10)
            select.assert_not_called()

    def test_toggle_publishes_switching_before_status_query(self):
        observed = []

        def refresh_and_observe():
            observed.append(r.read('operation.json').get('loading'))

        with patch.object(r, 'refresh', side_effect=refresh_and_observe), \
             patch.object(r.Runner, 'status', return_value=status()), \
             patch.object(r.Runner, 'run'), patch.object(r.Runner, 'wait_state'):
            self.assertEqual(r.operation('toggle'), 0)

        self.assertTrue(observed[0])

    def test_unknown_toggle_never_mutates(self):
        with patch.object(r.Runner, 'status', side_effect=r.Failure('unknown')), patch.object(r.Runner, 'run') as cmd:
            self.assertEqual(r.operation('toggle'), 1)
            cmd.assert_not_called()

    def test_random_stopped_never_up_and_cleans(self):
        with patch.object(r.Runner, 'status', return_value=status(state='Stopped')), \
             patch.object(r, 'clear') as clear, patch.object(r.Runner, 'run') as cmd:
            self.assertEqual(r.operation('random'), 1)
            clear.assert_called_once()
            cmd.assert_not_called()

    def test_selection_failures_always_cleanup_and_preserve_code(self):
        for failure in (r.Failure('empty'), r.Failure('timeout', 124), r.Failure('cancelled')):
            with patch.object(r.Runner, 'status', return_value=status()), \
                 patch.object(r, 'select', side_effect=failure), patch.object(r, 'clear') as clear:
                self.assertEqual(r.operation('random'), failure.code)
                clear.assert_called_once()
        with patch.object(r.Runner, 'status', return_value=status()), \
             patch.object(r, 'select', side_effect=r.Failure('empty')), \
             patch.object(r, 'clear', side_effect=r.Failure('denied')), patch.object(r, 'report') as report:
            self.assertEqual(r.operation('random'), 1)
            message = report.call_args.args[1]
            self.assertIn('CLEANUP FAILED', message)
            self.assertNotIn('direct routing confirmed', message)

    def test_empty_discovery_and_attempt_caps(self):
        runner = FixtureRunner({'BackendState': 'Running', 'Peer': {}})
        with patch.object(r, 'DISCOVERY_WAIT', 0), self.assertRaises(r.Failure):
            r.select(runner, 'internet', 'all', 10, 12)
        runner = FixtureRunner(status(nodes=[peer(i) for i in range(1, 31)]))
        with patch.object(r, 'probe', return_value=False), self.assertRaises(r.Failure):
            r.select(runner, 'internet', 'all', 10, 12)
        self.assertEqual(len([c for c in runner.calls if c[1] == 'set']), 12)

    def test_discovery_waits_for_live_nodes_despite_empty_cache(self):
        r.CACHE.mkdir()
        r.write('ranking-all.json', dict(boot=r.BOOT, measured=time.monotonic(),
                                        peers=[], eligible=[], unavailable=True), r.CACHE)
        runner = FixtureRunner()
        empty = {'BackendState': 'Running', 'Peer': {}}
        with patch.object(runner, 'status', side_effect=[empty, empty, status()]), \
             patch.object(r.time, 'sleep'):
            candidates = r.discover(runner, 'all')
        self.assertEqual(candidates, r.peers(status()))
        self.assertIsNone(r.ranking_cache('all', candidates))
        self.assertIsNone(r.ranking_cache('all', []))

    def test_empty_discovery_does_not_cache_or_mutate_routes(self):
        runner = FixtureRunner({'BackendState': 'Running', 'Peer': {}})
        with patch.object(r, 'DISCOVERY_WAIT', 0), self.assertRaisesRegex(r.Failure, 'discovery wait expired'):
            r.select(runner, 'internet', 'us', 10, 12)
        self.assertEqual(runner.calls, [])
        r.save_ranking('us', [], [])
        self.assertFalse(r.CACHE.exists())

    def test_discovery_retries_query_errors_and_respects_region(self):
        runner = FixtureRunner()
        with patch.object(runner, 'status', side_effect=[r.Failure('daemon busy'),
                                                       status(nodes=[peer(2, 'DE')]), status()]), \
             patch.object(r.time, 'sleep'):
            self.assertEqual(r.discover(runner, 'us'), r.peers(status()))

    def test_command_stderr_preserved_without_corrupting_stdout(self):
        command = [sys.executable, '-c', 'import sys; print("{}", flush=True); '
                   'print("permission denied", file=sys.stderr, flush=True)']
        self.assertEqual(r.Runner(2).run(command, 1).strip(), '{}')
        with self.assertRaisesRegex(r.Failure, 'permission denied') as failure:
            r.Runner(2).run([*command[:-1], command[-1] + '; sys.exit(7)'], 1)
        self.assertEqual(failure.exception.returncode, 7)
        with self.assertRaisesRegex(r.Failure, 'permission denied') as failure:
            r.Runner(2).run([*command[:-1], command[-1] + '; import time; time.sleep(5)'], .2)
        self.assertEqual(failure.exception.code, 124)

    def test_selection_reports_underlying_failure(self):
        runner = FixtureRunner()
        with patch.object(r, 'shortlist', return_value=r.peers(status())), \
             patch.object(runner, 'run', side_effect=r.Failure('tailscale failed: access denied')), \
             patch.object(r, 'report') as report, \
             self.assertRaisesRegex(r.Failure, 'access denied'):
            r.select(runner, 'internet', 'all', 10, 12)
        self.assertIn('access denied', report.call_args.args[1])

    def test_busy_clicks_do_not_queue_or_open_menu(self):
        fd = r.acquire()
        try:
            with patch.object(r.Runner, 'run') as cmd, patch.object(r, 'report') as report:
                for action in ('toggle', 'menu', 'random'):
                    self.assertEqual(r.operation(action), 0)
                cmd.assert_not_called()
                report.assert_not_called()
        finally:
            os.close(fd)

    def test_menu_dismissal_and_clear_stopped(self):
        with patch.object(r.Runner, 'run', side_effect=r.Failure('dismissed', returncode=1)), patch.object(r, 'select') as select:
            self.assertEqual(r.operation('menu'), 0)
            select.assert_not_called()
        with patch.object(r.Runner, 'status', return_value=status(state='Stopped')), \
             patch.object(r, 'clear') as clear, patch.object(r.Runner, 'run') as cmd:
            self.assertEqual(r.operation('clear'), 0)
            clear.assert_called_once()
            cmd.assert_not_called()

    def test_probe_timeouts_preserve_public_code(self):
        runner = FixtureRunner()
        with patch.object(runner, 'run', side_effect=r.Failure('killed', 124)):
            with self.assertRaises(r.Failure) as failure:
                r.probe(runner, r.peers(status())[0], 'internet')
            self.assertEqual(failure.exception.code, 124)

    def test_wait_for_observed_state_has_its_own_deadline(self):
        runner = r.Runner(2)
        with patch.object(runner, 'status', return_value=status()):
            with self.assertRaises(r.Failure) as failure:
                runner.wait_state('Stopped', .05)
            self.assertEqual(failure.exception.code, 124)

    def test_missing_menu_command_is_failure_not_dismissal(self):
        with patch.object(r.Runner, 'run', side_effect=r.Failure('missing executable', returncode=127)):
            self.assertEqual(r.operation('menu'), 1)

    def test_notification_errors_cannot_change_result(self):
        # Bypass setUp's suppression to exercise the real best-effort helper.
        self.quiet.stop()
        try:
            for error in (r.Failure('notification timed out', 124), OSError('temporary storage unavailable')):
                with patch.object(r.Runner, 'run', side_effect=error):
                    r.report('VPN connected', 'verified', True)
        finally:
            self.quiet.start()

    def test_limits_and_cli(self):
        for value in ('0', '-1', '1.5', '', 'abc'):
            with self.assertRaises(Exception):
                r.positive(value)
        env = dict(os.environ, TAILSCALE_ROUTE_RUNTIME=str(r.ROOT))
        for args in (['selector', '--wat'], ['controller'], ['selector', '--toggle']):
            result = subprocess.run([sys.executable, str(SOURCE), *args], env=env, capture_output=True, timeout=3)
            self.assertEqual(result.returncode, 2)

    def test_real_force_kill_and_reap_descendants(self):
        ctypes.CDLL(None).prctl(36, 1, 0, 0, 0)
        pidfile = r.ROOT / 'pids'
        worker = ('import os,signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); '
                  'child=os.fork(); '
                  f'open({str(pidfile)!r},"a").write(str(os.getpid())+"\\n"); time.sleep(60)')
        start = time.monotonic()
        with self.assertRaises(r.Failure) as failure:
            r.Runner(2).run([sys.executable, '-c', worker], 0.2)
        self.assertEqual(failure.exception.code, 124)
        self.assertLess(time.monotonic() - start, 2)
        for pid in pidfile.read_text().split():
            self.assertIsNone(r.identity(pid))

    def test_real_lock_not_inherited_and_worker_cancelled(self):
        fd = r.acquire()
        ready = r.ROOT / 'ready'
        worker = f'import pathlib,time; pathlib.Path({str(ready)!r}).touch(); time.sleep(60)'
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            future = pool.submit(r.Runner(3).run, [sys.executable, '-c', worker], 3)
            end = time.monotonic() + 2
            while not ready.exists() and time.monotonic() < end:
                time.sleep(0.01)
            os.close(fd)
            second = r.acquire()
            self.assertIsNotNone(second)
            os.close(second)
            r.CANCEL.set()
            with self.assertRaises(r.Failure):
                future.result(timeout=2)

    def test_ranking_concurrency_at_most_eight(self):
        current = maximum = 0
        lock = threading.Lock()
        runner = FixtureRunner()
        def ping(*args, **kwargs):
            nonlocal current, maximum
            with lock:
                current += 1
                maximum = max(current, maximum)
            time.sleep(0.01)
            with lock:
                current -= 1
            return 'pong from node in 2ms'
        with patch.object(runner, 'run', side_effect=ping):
            r.shortlist(runner, r.peers(status(nodes=[peer(i) for i in range(1, 30)])), 'internet', 10, 12)
        self.assertGreater(maximum, 1)
        self.assertLessEqual(maximum, 8)


class ProcessContracts(unittest.TestCase):
    def setUp(self):
        ctypes.CDLL(None).prctl(36, 1, 0, 0, 0)
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.runtime = self.root / 'runtime'
        self.runtime.mkdir()
        (self.runtime / 'mutation.lock').touch()
        (self.root / 'control').write_text('{}')
        (self.root / 'daemon').write_text(json.dumps(status(active=None)))
        binary = self.root / 'bin'
        binary.mkdir()
        fixture = Path(__file__).with_name('fake-tailscale-command.py').resolve()
        for name in ('tailscale', 'curl', 'notify-send', 'pkill', 'fuzzel', 'systemctl'):
            (binary / name).symlink_to(fixture)
        self.env = dict(os.environ, PATH=str(binary) + os.pathsep + os.environ['PATH'],
                        XDG_CACHE_HOME=str(self.root / 'cache'),
                        TAILSCALE_TEST_DIR=str(self.root), TAILSCALE_ROUTE_RUNTIME=str(self.runtime))
        self.processes = []

    def tearDown(self):
        for process in self.processes:
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=3)
        # Test fixture cleanup even if an assertion failed before recovery.
        if (self.root / 'workers').exists():
            for pid in (self.root / 'workers').read_text().split():
                try:
                    os.kill(int(pid), signal.SIGKILL)
                except ProcessLookupError:
                    pass
                try:
                    os.waitpid(int(pid), 0)
                except ChildProcessError:
                    pass
        self.temp.cleanup()

    def launch(self, *args):
        process = subprocess.Popen([sys.executable, str(SOURCE), *args], env=self.env,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.processes.append(process)
        return process

    def finish(self, process, expected, timeout=5):
        output, errors = process.communicate(timeout=timeout)
        self.assertEqual(process.returncode, expected, errors)
        return output, errors

    def calls(self):
        return [json.loads(line) for line in (self.root / 'commands').read_text().splitlines()]

    def wait_workers(self):
        end = time.monotonic() + 4
        while time.monotonic() < end:
            path = self.root / 'workers'
            if path.exists() and len(path.read_text().split()) == 2:
                return
            time.sleep(.02)
        self.fail('fixture workers did not start')

    def test_waybar_click_returns_while_switching_is_visible(self):
        (self.root / 'control').write_text(json.dumps({'mutation_delay': 2}))
        wrapper = SOURCE.with_name('waybar-tailscale.sh')
        process = subprocess.Popen([str(wrapper), '--toggle'], env=self.env,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.processes.append(process)
        owner = None
        try:
            # Model Waybar's waitpid before its next --status execution.
            output, _ = process.communicate(timeout=1)
            self.assertEqual(process.returncode, 0)
            self.assertEqual(output, '')
            deadline = time.monotonic() + 1
            while time.monotonic() < deadline:
                path = self.runtime / 'operation.json'
                record = json.loads(path.read_text()) if path.exists() else {}
                if record.get('loading'):
                    owner = record['pid']
                    break
                time.sleep(.02)
            self.assertIsNotNone(owner, 'background controller did not publish loading')
            self.assertEqual(os.getsid(owner), owner)
            output, _ = self.finish(self.launch('controller', '--status'), 0)
            self.assertEqual(json.loads(output)['class'], 'connecting')
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                pid, code = os.waitpid(owner, os.WNOHANG)
                if pid:
                    owner = None
                    self.assertEqual(os.waitstatus_to_exitcode(code), 0)
                    break
                time.sleep(.02)
            self.assertIsNone(owner, 'background controller did not finish')
            output, _ = self.finish(self.launch('controller', '--status'), 0)
            self.assertEqual(json.loads(output)['class'], 'stopped')
        finally:
            if owner is not None:
                os.kill(owner, signal.SIGTERM)
                os.waitpid(owner, 0)

    def test_cli_success_then_disconnect_only_down(self):
        self.finish(self.launch('selector', '--internet'), 0)
        output, _ = self.finish(self.launch('controller', '--status'), 0)
        self.assertEqual(json.loads(output)['class'], 'us')
        count = len(self.calls())
        self.finish(self.launch('controller', '--toggle'), 0)
        mutations = [call for call in self.calls()[count:] if call[0] == 'tailscale' and call[1] != 'status']
        self.assertEqual(mutations, [['tailscale', 'down']])
        self.assertEqual(json.loads((self.runtime / 'verified.json').read_text()), {})

    def test_ranking_cache_survives_processes_and_still_checks_https(self):
        self.finish(self.launch('selector', '--internet'), 0)
        self.assertTrue((self.root / 'cache/tailscale-route/ranking-all.json').exists())
        self.assertTrue(any(call[:2] == ['tailscale', 'ping'] for call in self.calls()))
        count = len(self.calls())
        self.finish(self.launch('selector', '--internet'), 0)
        repeated = self.calls()[count:]
        self.assertFalse(any(call[:2] == ['tailscale', 'ping'] for call in repeated))
        self.assertTrue(any(call[:2] == ['tailscale', 'set'] for call in repeated))
        self.assertTrue(any(call[0] == 'curl' for call in repeated))

    def test_real_cancellation_cleans_and_busy_click_is_ignored(self):
        (self.root / 'control').write_text(json.dumps({'hang_set': True, 'fork_child': True}))
        process = self.launch('controller', '--random')
        self.wait_workers()
        self.finish(self.launch('controller', '--menu'), 0)
        self.assertFalse(any(call[0] == 'fuzzel' for call in self.calls()))
        process.send_signal(signal.SIGTERM)
        _, errors = self.finish(process, 1)
        self.assertIn('direct routing confirmed', errors)
        self.assertIn(['tailscale', 'set', '--exit-node='], self.calls())
        for pid in (self.root / 'workers').read_text().split():
            self.assertIsNone(r.identity(pid))
        self.assertEqual(json.loads((self.runtime / 'operation.json').read_text()), {})

    def test_uncatchable_kill_recovers_workers_before_disconnect(self):
        (self.root / 'control').write_text(json.dumps({'hang_set': True, 'fork_child': True}))
        process = self.launch('controller', '--random')
        self.wait_workers()
        process.kill()
        process.communicate(timeout=2)
        self.finish(self.launch('controller', '--toggle'), 0)
        for pid in (self.root / 'workers').read_text().split():
            os.waitpid(int(pid), 0)  # adopted by this test's subreaper
            self.assertIsNone(r.identity(pid))
        self.assertIn(['tailscale', 'down'], self.calls())

    def test_stopped_toggle_starts_then_verifies(self):
        (self.root / 'daemon').write_text(json.dumps(status(state='Stopped', active=None)))
        self.finish(self.launch('controller', '--toggle'), 0)
        self.assertIn(['tailscale', 'up'], self.calls())
        self.assertLess(self.calls().index(['tailscale', 'set', '--exit-node=']),
                        self.calls().index(['tailscale', 'up']))
        self.assertIn(['tailscale', 'set', '--exit-node=100.64.0.1'], self.calls())

    def test_failed_disconnect_reports_actual_state_without_selection(self):
        (self.root / 'control').write_text(json.dumps({'fail_down': True}))
        _, errors = self.finish(self.launch('controller', '--toggle'), 1)
        self.assertIn('actual state: Running', errors)
        mutations = [call for call in self.calls() if call[0] == 'tailscale' and call[1] != 'status']
        self.assertEqual(mutations, [['tailscale', 'down']])

    def test_unknown_backend_does_not_start_selection(self):
        for value in ('null', '[]', '{}', '{"BackendState":"NeedsLogin"}'):
            (self.root / 'control').write_text(json.dumps({'status_output': value}))
            self.finish(self.launch('controller', '--toggle'), 1)
        self.assertFalse(any(call[0] == 'tailscale' and call[1] != 'status' for call in self.calls()))

    def test_empty_service_discovery_returns_failure(self):
        (self.root / 'daemon').write_text(json.dumps({'BackendState': 'Running', 'Peer': {}}))
        _, errors = self.finish(self.launch('selector'), 124, timeout=25)
        self.assertIn('discovery wait expired', errors)
        self.assertIn('direct routing confirmed', errors)
        self.assertIn(['tailscale', 'set', '--exit-node='], self.calls())

    def test_cleanup_failure_is_explicit(self):
        (self.root / 'control').write_text(json.dumps({'fail_clear': True}))
        (self.root / 'daemon').write_text(json.dumps({'BackendState': 'Running', 'Peer': {}}))
        _, errors = self.finish(self.launch('selector', '--internet'), 124, timeout=25)
        self.assertIn('CLEANUP FAILED', errors)
        self.assertNotIn('direct routing confirmed', errors)

    def test_nodes_appearing_after_startup_are_selected(self):
        (self.root / 'daemon').write_text(json.dumps({'BackendState': 'Running', 'Peer': {}}))
        process = self.launch('selector', '--internet')
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if (self.root / 'commands').exists() and len(self.calls()) >= 3:
                break
            time.sleep(.02)
        self.assertIsNone(process.poll())
        replacement = self.root / 'new-daemon'
        replacement.write_text(json.dumps(status(active=None)))
        replacement.replace(self.root / 'daemon')
        self.finish(process, 0)
        self.assertIn(['tailscale', 'set', '--exit-node=100.64.0.1'], self.calls())

    def test_status_refreshes_expired_verification_in_background(self):
        self.finish(self.launch('selector', '--internet'), 0)
        cache = json.loads((self.runtime / 'verified.json').read_text())
        cache['verified'] -= 61
        (self.runtime / 'verified.json').write_text(json.dumps(cache))
        output, _ = self.finish(self.launch('controller', '--status'), 0)
        self.assertEqual(json.loads(output)['class'], 'unverified')
        end = time.monotonic() + 4
        while time.monotonic() < end:
            latest = json.loads((self.runtime / 'verified.json').read_text())
            if latest.get('verified', 0) > cache['verified']:
                break
            time.sleep(.02)
        else:
            self.fail('background verification did not complete')
        # Wait for lock release so temporary fixtures outlive the background process.
        while json.loads((self.runtime / 'operation.json').read_text()) and time.monotonic() < end:
            time.sleep(.02)
        output, _ = self.finish(self.launch('controller', '--status'), 0)
        self.assertEqual(json.loads(output)['class'], 'us')


if __name__ == '__main__':
    unittest.main()
