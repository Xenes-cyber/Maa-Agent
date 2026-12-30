"""Saved activity, worker identity and read-only run ID lookup."""
import json
import os
from unittest.mock import Mock, patch
from zipfile import ZipFile

from maa_agent.artifacts import diagnostics
from maa_agent.config import read_json
from maa_agent.execution import runner, runs
from maa_agent.managed import daemon
from maa_agent.operations import mcp, support

from tests.regression_helpers import CliTest


class RunRecords(CliTest):
    def setUp(self):
        super().setUp()
        for module in (runner, runs, support.config):
            self.replace(module, 'RUNS', self.root / 'data' / 'runs')
            self.replace(module, 'RUNTIME', self.root / '.runtime')
        self.legacy = runner.RUNTIME / 'runs'


class RunLivenessTests(RunRecords):
    def test_partial_worker_identity_never_falls_back_to_an_exited_launcher(self):
        folder = runner.RUNS / ('a' * 32)
        self.save(folder / 'request.json', {'owner': {'pid': 10, 'process_creation_time': 123}})
        for owner in ({'pid': 11, 'process_creation_time': None}, {'pid': 11},
                      {'pid': 11, 'process_creation_time': 0}, {'pid': 2**32 + 11, 'process_creation_time': 124}):
            with self.subTest(owner=owner), patch.object(daemon, 'creation_time', return_value=None) as lookup:
                saved = {'executor': 'starting', 'owner': owner}
                path = self.save(folder / 'result.json', saved)
                self.assertIsNone(runs.worker_alive(folder, saved))
                row = runs.list_runs(active=True)['runs'][0]
                self.assertIsNone(row['process_alive'])
                self.assertEqual(runner.request_cancel(folder)['executor'], 'cancellation_requested')
                self.assertEqual(read_json(path), saved)
                lookup.assert_not_called()

    def test_recheck_pending_worker_handoff_before_hiding_a_run(self):
        folder = runner.RUNS / ('a' * 32)
        self.save(folder / 'request.json', {'owner': {'pid': 10, 'process_creation_time': 123}})
        path = self.save(folder / 'result.json', {'executor': 'queued'})

        def publish(pid):
            if pid == 10:
                self.save(path, {'executor': 'running', 'owner': {'pid': 11, 'process_creation_time': 456}})
                return None
            return 456

        with patch.object(daemon, 'creation_time', side_effect=publish):
            listing = runs.list_runs(active=True)
        self.assertEqual((listing['hidden_stale'], listing['total']), (0, 1))
        self.assertTrue(listing['runs'][0]['process_alive'])
        self.assertEqual(listing['runs'][0]['executor'], 'running')

    def test_managed_end_receipt_and_unknown_identity_are_distinct(self):
        folder = runner.RUNS / ('a' * 32)
        self.save(folder / 'host.json', {'task_name': 'fixture'})
        self.save(folder / 'result.json', {'executor': 'running'})
        state = {'pid': 42, 'process_creation_time': 47, 'ended_at': '2026-01-12T00:00:00+00:00'}
        self.save(folder / 'daemon-state.json', state)
        with patch.object(daemon, 'creation_time', return_value=47) as lookup:
            self.assertFalse(runs.daemon_alive(state))
            self.assertIsNone(runs.daemon_alive({}))
            self.assertIsNone(runs.daemon_alive({'ended_at': 'invalid'}))
            self.assertIsNone(runs.worker_alive(folder, {'executor': 'running'}))
            self.assertEqual(runs.list_runs(active=True, managed=True)['hidden_stale'], 1)
            lookup.assert_not_called()
        with patch.object(daemon, 'creation_time', side_effect=PermissionError):
            self.assertIsNone(runs.daemon_alive({'pid': 42, 'process_creation_time': 47}))

    def test_active_filter_does_not_deserialize_requests_and_archives_for_terminal_history(self):
        for index in range(30):
            folder = runner.RUNS / f'{index:032x}'
            self.save(folder / 'request.json', {'payload': 'x' * 2048})
            self.save(folder / 'result.json', {'executor': 'completed'})
            self.save(folder / 'archive.json', {'archived': True})
        with patch.object(runs, 'read_json', wraps=read_json) as load:
            self.assertEqual(runs.list_runs(active=True)['runs'], [])
            self.assertEqual({call.args[0].name for call in load.call_args_list}, {'result.json'})

    def test_cli_active_hides_dead_before_limit_but_preserves_unknown_and_history(self):
        for i, name in enumerate('abc', 1):
            owner = {'pid': i, 'process_creation_time': 50} if i != 2 else {}
            path = self.save(runner.RUNS / (name * 32) / 'result.json',
                             {'executor': 'running', 'owner': owner, 'context': {'kind': 'copilot'}})
            os.utime(path, (1000 + i, 1000 + i))
        with patch.object(daemon, 'creation_time', side_effect={1: 50, 3: None}.get):
            code, page = self.invoke('runs', '--active', '--limit', 1)
            self.assertEqual((code, page['total'], page['runs'][0]['run_id']), (0, 2, 'b' * 32))
            self.assertEqual(page['hidden_stale'], 1)
            self.assertEqual(self.invoke('runs', '--active', '--include-stale')[1]['total'], 3)
            self.assertEqual(self.invoke('runs', '--active', '--alive-only')[1]['total'], 1)
            self.assertEqual(self.invoke('runs')[1]['total'], 3)
        self.assertFalse(list(runner.RUNS.rglob('archive.json')))

    def test_detached_job_records_child_then_worker_identity_before_preflight(self):
        with patch.object(runner.subprocess, 'Popen', return_value=Mock(pid=42)), \
                patch.object(runner.leases, 'creation_time', return_value=100):
            job = runner.start_job({}, {'kind': 'resume'}, 10)
        if 'run_id' not in job:
            self.fail('Detached job must return its run ID')
        folder = runner.RUNS / job['run_id']
        self.assertEqual(read_json(folder / 'request.json')['owner'], {'pid': 42, 'process_creation_time': 100})
        self.assertEqual(read_json(folder / 'result.json')['executor'], 'queued')
        starting = []

        def interrupt():
            starting.append(read_json(folder / 'result.json'))
            raise InterruptedError

        with patch.object(runner.leases, 'creation_time', return_value=200), \
                patch.object(runner.Settings, 'load', side_effect=interrupt):
            runner.worker(job['run_id'])
        self.assertEqual(starting[0]['executor'], 'starting')
        self.assertEqual(starting[0]['owner'], {'pid': os.getpid(), 'process_creation_time': 200})
        self.assertEqual(runner.poll(job['run_id'])['executor'], 'cancelled')

    def test_sync_job_tolerates_unavailable_process_times(self):
        with patch.object(runner.leases, 'creation_time', side_effect=AttributeError('WinDLL')), \
                patch.object(runner.Settings, 'load', side_effect=InterruptedError):
            result = runner.start_job({}, {'kind': 'resume'}, 10, sync=True)
        self.assertEqual(result['executor'], 'cancelled')
        if 'run_id' not in result:
            self.fail('Synchronous job must return its run ID')
        request = read_json(runner.RUNS / result['run_id'] / 'request.json')
        self.assertEqual(request['owner'], {'pid': os.getpid(), 'process_creation_time': None})

    def test_saved_activity_is_preserved_for_exited_and_reused_pids(self):
        folder = runner.RUNS / ('a' * 32)
        self.save(folder / 'request.json', {'owner': {'pid': 12, 'process_creation_time': 1}})
        saved = {'executor': 'running', 'owner': {'pid': 34, 'process_creation_time': 2}}
        path = self.save(folder / 'result.json', saved)
        for created, alive in ((2, True), (3, False), (None, False)):
            with self.subTest(created=created), patch.object(daemon, 'creation_time', return_value=created) as lookup:
                row = runs.list_runs(active=True, include_stale=True)['runs'][0]
                lookup.assert_called_once_with(34)
                self.assertTrue(row['active'])
                self.assertEqual((row['process_alive'], row['stale']), (alive, not alive))
        self.assertEqual(read_json(path), saved)
        self.assertFalse((folder / 'archive.json').exists())

    def test_alive_filter_precedes_limit_and_requires_confirmed_liveness(self):
        code, help_text = self.invoke_raw('runs', '--help')
        self.assertEqual(code, 0)
        self.assertIn('confirmed live owner', ' '.join(help_text.split()))
        for index, name in enumerate('abc', 1):
            folder = (self.legacy if name == 'a' else runner.RUNS) / (name * 32)
            request: dict = {'context': {'kind': 'copilot'}}
            if name != 'a':
                request['owner'] = {'pid': index, 'process_creation_time': 90}
            self.save(folder / 'request.json', request)
            path = self.save(folder / 'result.json', {'executor': 'queued'})
            stamp = 1800000000 + index
            for record in (folder / 'request.json', path):
                os.utime(record, (stamp, stamp))
        with patch.object(daemon, 'creation_time', side_effect={2: 90, 3: None}.get) as lookup:
            page = runs.list_runs(active=True, limit=1, include_stale=True)
            lookup.assert_called_once_with(3)
            self.assertTrue(page['runs'][0]['stale'])
            code, filtered = self.invoke('runs', '--kind', 'copilot', '--active', '--alive-only', '--limit', 1)
            self.assertEqual((code, filtered['total']), (0, 1))
            self.assertEqual([row['run_id'] for row in filtered['runs']], ['b' * 32])
            self.assertIs(filtered['runs'][0]['process_alive'], True)
            legacy = runs.list_runs(active=True)['runs'][-1]
        self.assertEqual(legacy['run_id'], 'a' * 32)
        self.assertIsNone(legacy.get('process_alive'))
        self.assertFalse(legacy['stale'])

    def test_partial_metadata_and_unavailable_lookup_keep_activity_unknown(self):
        for name, owner in (('a', {'pid': 42}), ('b', {'pid': 42, 'process_creation_time': 1})):
            self.save(runner.RUNS / (name * 32) / 'result.json', {'executor': 'starting', 'owner': owner})
        with patch.object(daemon, 'creation_time', side_effect=PermissionError) as lookup:
            rows = runs.list_runs(active=True)['runs']
            lookup.assert_called_once_with(42)
            self.assertEqual(runs.list_runs(active=True, alive_only=True)['runs'], [])
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row.get('process_alive') is None and not row['stale'] for row in rows))

    def test_managed_state_is_authoritative_and_inactive_history_stays_inactive(self):
        owner = {'pid': 7, 'process_creation_time': 10}
        for name, executor in (('a', 'running'), ('b', 'completed'), ('c', 'running')):
            self.save(runner.RUNS / (name * 32) / 'result.json', {'executor': executor, 'owner': owner})
        folder = runner.RUNS / ('a' * 32)
        self.save(folder / 'host.json', {'task_name': 'fixture'})
        self.save(folder / 'daemon-state.json', {'pid': 8, 'process_creation_time': 11})
        self.save(runner.RUNS / ('c' * 32) / 'archive.json', {'archived': True})
        with patch.object(daemon, 'creation_time', return_value=10) as lookup:
            rows = runs.list_runs()['runs']
            lookup.assert_called_once_with(8)
            self.assertEqual([r['run_id'] for r in rows if r['stale']], ['a' * 32])
            self.assertEqual(runs.list_runs(managed=True, alive_only=True)['total'], 0)
            self.assertEqual(runs.list_runs(alive_only=True)['total'], 0)
            self.assertEqual(runs.list_runs(active=True, alive_only=True)['runs'], [])

    def test_chain_progress_records_owner_for_stale_detection(self):
        from maa_agent.battle.progress import ChainProgress
        plan = Mock(stages=[], scope={}, report=Mock(return_value={'stages': []}))
        with patch.object(runner.leases, 'creation_time', return_value=777):
            progress = ChainProgress(runner.RUNS, self.root / 'chain.json', plan)
        request = read_json(progress.folder / 'request.json')
        self.assertEqual(request['owner'], {'pid': os.getpid(), 'process_creation_time': 777})
        with patch.object(daemon, 'creation_time', return_value=None):
            listed = runs.list_runs(kind='advance-chain', active=True, include_stale=True)
            self.assertEqual(runs.list_runs(kind='advance-chain', active=True)['hidden_stale'], 1)
            filtered = runs.list_runs(kind='advance-chain', active=True, alive_only=True)
        self.assertEqual(len(listed['runs']), 1)
        self.assertEqual((listed['runs'][0]['process_alive'], listed['runs'][0]['stale']), (False, True))
        self.assertEqual(filtered['runs'], [])

    def test_dead_worker_cancel_finalizes_active_records_and_preserves_game_evidence(self):
        for name, state in zip('abc', ('queued', 'starting', 'running'), strict=True):
            folder = runner.RUNS / (name * 32)
            self.save(folder / 'request.json', {'context': {'kind': 'copilot'},
                                                'owner': {'pid': 12, 'process_creation_time': 90}})
            saved: dict = {'run_id': folder.name, 'executor': state, 'game_result': 'unknown'}
            if state != 'queued':
                saved['owner'] = {'pid': 34, 'process_creation_time': 95}
            path = self.save(folder / 'result.json', saved)
            with self.subTest(state=state), patch.object(daemon, 'creation_time', return_value=None) as lookup:
                _, stale = self.invoke('poll', folder.name)
                self.assertEqual((stale['executor'], stale['process_alive'], stale['stale']), (state, False, True))
                lookup.assert_called_once_with(12 if state == 'queued' else 34)
                self.assertEqual(read_json(path), saved)
                code, response = self.invoke('cancel', folder.name)
                self.assertEqual(code, 0, response)
                self.assertEqual(response, {'executor': 'cancelled', 'game_stopped': False,
                                            'next': 'observe_or_verify',
                                            'reason': 'worker_exited_before_acknowledging_cancellation'})
                self.assertTrue((folder / 'cancel').exists())
                self.assertEqual(read_json(path), {**saved, **response})
                self.assertEqual(runner.poll(folder.name)['handoff']['next'], 'observe_or_verify')
                self.assertEqual(runs.list_runs(active=True)['runs'], [])

    def test_live_unknown_and_managed_workers_keep_their_saved_state_on_cancel(self):
        for name, owner in (('a', {'pid': 12, 'process_creation_time': 90}),
                            ('b', {'pid': 12}), ('c', {}), ('d', {'pid': 12, 'process_creation_time': 91})):
            folder = runner.RUNS / (name * 32)
            self.save(folder / 'request.json', {'context': {'kind': 'copilot'}})
            if name == 'd':
                self.save(folder / 'host.json', {'task_name': 'managed'})
            saved = {'executor': 'starting', 'owner': owner}
            path = self.save(folder / 'result.json', saved)
            with self.subTest(name=name), patch.object(daemon, 'creation_time', return_value=90):
                self.assertEqual(runner.request_cancel(folder)['executor'], 'cancellation_requested')
                self.assertTrue((folder / 'cancel').exists())
                self.assertEqual(runner.poll(folder.name)['executor'], 'starting')
                self.assertEqual(read_json(path), saved)

    def test_read_only_poll_recognizes_exit_after_cancel_and_wakes_long_wait(self):
        folder = runner.RUNS / ('a' * 32)
        self.save(folder / 'request.json', {'owner': {'pid': 12, 'process_creation_time': 90}})
        saved = {'executor': 'running', 'owner': {'pid': 34, 'process_creation_time': 95}}
        path = self.save(folder / 'result.json', saved)
        with patch.object(daemon, 'creation_time', side_effect=[95, 95, 96]), patch('time.sleep') as sleep:
            self.assertEqual(runner.request_cancel(folder)['executor'], 'cancellation_requested')
            code, result = self.invoke('poll', folder.name, '--wait', '30')
        sleep.assert_called_once()
        self.assertEqual((code, result['executor'], result['game_stopped']), (0, 'cancelled', False))
        self.assertEqual((result['process_alive'], result['stale']), (False, True))
        self.assertEqual(result['handoff']['next'], 'observe_or_verify')
        self.assertEqual(read_json(path), saved)

    def test_worker_publication_during_owner_check_wins_over_cancel(self):
        folder = runner.RUNS / ('a' * 32)
        self.save(folder / 'request.json', {'owner': {'pid': 12, 'process_creation_time': 90}})
        path = self.save(folder / 'result.json', {'executor': 'running'})
        final = {'executor': 'completed', 'game_result': 'full_clear'}

        def publish(pid):
            self.save(path, final)
            return None

        with patch.object(daemon, 'creation_time', side_effect=publish):
            runner.request_cancel(folder)
            self.assertEqual(read_json(path), final)
            self.assertEqual(runner.poll(folder.name)['executor'], 'completed')


class RunPrefixTests(RunRecords):
    prefix = 'a1b2c3'
    run_id = prefix + 'd' * 26

    def test_read_only_queries_resolve_one_legacy_run_and_report_its_full_id(self):
        folder = self.legacy / self.run_id
        self.save(folder / 'result.json', {'executor': 'failed', 'context': {'kind': 'copilot'}})
        self.save(folder / 'frames.json', {'frames': [{'path': str(folder / 'fixture.png'), 'elapsed_seconds': 1}]})
        (folder / 'worker.log').write_text('ERROR fixture\n', encoding='utf-8')
        for command in ('poll', 'why', 'review-battle-frames'):
            with self.subTest(command=command):
                code, result = self.invoke(command, self.prefix)
                self.assertEqual((code, result.get('run_id')), (0, self.run_id), result)
        tools = mcp.ReadOnlyTools()
        for command in ('poll', 'why'):
            result, image = tools.call(command, {'run_id': self.prefix})
            self.assertEqual(result['run_id'], self.run_id)
            self.assertIsNone(image)
        target = self.root / 'support.zip'
        with patch.object(support, '_environment', return_value={'checks': {}}):
            code, result = self.invoke('support-bundle', self.prefix, '--output', target)
        self.assertEqual(code, 0, result)
        with ZipFile(target) as archive:
            task = json.loads(archive.read('why.json'))
        self.assertEqual((task['executor'], task['totals']['errors']), ('failed', 1))
        self.assertNotIn('run_id', task)

    def test_only_full_lowercase_hex_directories_count_and_current_copy_wins(self):
        folder = runner.RUNS / self.run_id
        folder.mkdir(parents=True)
        (self.legacy / self.run_id).mkdir(parents=True)
        for tail in ('e' * 25, 'e' * 27, 'F' * 26, 'z' * 26):
            (runner.RUNS / (self.prefix + tail)).mkdir()
        (runner.RUNS / (self.prefix + '0' * 26)).touch()
        for length in (6, 31, 32):
            self.assertEqual(runner.run_folder(self.run_id[:length], allow_prefix=True), folder)
        self.assertEqual(runner.run_folder(self.prefix), runner.RUNS / self.prefix)
        self.assertEqual(runner.run_folder(self.prefix[:5], allow_prefix=True), runner.RUNS / self.prefix[:5])

    def test_ambiguity_across_roots_requires_more_digits_and_exact_ids_win(self):
        other = self.prefix + 'e' * 26
        for root, name in ((runner.RUNS, self.run_id), (self.legacy, self.run_id), (self.legacy, other)):
            (root / name).mkdir(parents=True)
        error = f'Ambiguous run_id prefix {self.prefix}: matches 2 runs; supply a longer prefix or full run_id'
        for command in ('poll', 'why', 'review-battle-frames', 'support-bundle'):
            code, result = self.invoke(command, self.prefix)
            self.assertEqual((code, result['error']), (2, error))
        self.assertEqual(runner.run_folder(other[:7], allow_prefix=True), self.legacy / other)
        for root in (self.legacy, runner.RUNS):
            (root / self.prefix).mkdir()
            self.assertEqual(runner.run_folder(self.prefix, allow_prefix=True), root / self.prefix)

    def test_invalid_ids_and_absent_prefixes_preserve_lookup_errors(self):
        for invalid in ('', None, '../a1b2c3', 'A1B2C3', 'a1b2c3\n', 'f' * 65):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, '^Invalid run id$'):
                runner.run_folder(invalid, allow_prefix=True)
        self.assertEqual(runner.run_folder('f' * 64), runner.RUNS / ('f' * 64))
        with self.assertRaisesRegex(ValueError, '^Invalid run id$'):
            diagnostics.explain('')
        with self.assertRaises(FileNotFoundError):
            runner.poll(self.prefix)
        with self.assertRaisesRegex(ValueError, '^Unknown run$'):
            diagnostics.explain(self.prefix)

    def test_mutating_commands_require_an_exact_directory(self):
        folder = runner.RUNS / self.run_id
        self.save(folder / 'request.json', {'context': {'kind': 'copilot', 'stage_id': 'fixture'}})
        self.save(folder / 'result.json', {'executor': 'completed'})
        self.save(folder / 'host.json', {'task_name': 'fixture'})
        actions = self.save(self.root / 'actions.json', [{'type': 'Skill'}])
        with patch('maa_agent.cli.start_job') as start, patch.object(daemon, 'scheduler') as scheduler:
            for args in (('cancel', self.prefix), ('runs', 'archive', self.prefix), ('daemon', 'stop', self.prefix),
                         ('resume', '--parent', self.prefix, '--actions', actions)):
                with self.subTest(command=args[0]):
                    self.assertEqual(self.invoke(*args)[0], 2)
            start.assert_not_called()
            scheduler.assert_not_called()
        self.assertFalse((folder / 'cancel').exists())
        self.assertFalse((folder / 'archive.json').exists())
