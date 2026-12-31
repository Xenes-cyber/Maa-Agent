"""Waiting is an optional read budget, independent of job timeouts."""
import os
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from maa_agent.execution import runner
from maa_agent.managed import daemon

from tests.regression_helpers import CliTest, settlement


class LongPollTests(CliTest):
    def setUp(self):
        super().setUp()
        self.replace(runner, 'RUNS', self.root)
        self.folder = self.root / 'abc'
        self.record = self.save(self.folder / 'result.json', {'executor': 'running', 'context': {}})
        self.save(self.folder / 'host.json', {'task_name': 'fixture'})
        self.scheduler = self.stack.enter_context(patch.object(daemon, 'scheduler', return_value={'state': 'running'}))

    def test_poll_returns_on_transition_and_does_not_cancel_or_change_exit_code(self):
        def finish(_):
            self.save(self.record, {'executor': 'failed', 'error': 'precondition_failed'})
        with patch('time.sleep', side_effect=finish):
            code, result = self.invoke('poll', 'abc', '--wait', '30')
        self.assertEqual(code, 0, result)
        self.assertEqual((result['executor'], result['error_code']), ('failed', 'intervention_required'))
        self.assertFalse((self.folder / 'cancel').exists())

    def test_terminal_and_default_queries_never_wait(self):
        for command in (('poll',), ('daemon', 'status')):
            with patch('time.sleep', side_effect=AssertionError('unexpected wait')):
                for executor, options in (('running', []), ('completed', ['--wait', '30'])):
                    self.save(self.record, {'executor': executor})
                    code, result = self.invoke(*command, 'abc', *options)
                    self.assertEqual((code, result.get('executor')), (0, executor), result)

    def test_exit_wait_ignores_progress_and_a_final_receipt_until_the_owner_exits(self):
        state = {'pid': 432, 'process_creation_time': 19}
        marker = self.save(self.folder / 'daemon-state.json', state)
        changes = iter([{'executor': 'running', 'progress': {'last_signal': 'RoguelikeEvent'}},
                        {'executor': 'running', 'investment': {'count': 4, 'total': 4, 'deposit': 12}},
                        {'executor': 'completed', 'settlements': [settlement()]}, None])
        alive = True
        def step(_):
            nonlocal alive
            if record := next(changes):
                self.save(self.record, record)
                if record['executor'] == 'completed':
                    self.save(marker, {**state, 'ended_at': datetime.now(UTC).isoformat()})
            else:
                alive = False
        with patch.object(daemon, 'creation_time', side_effect=lambda pid: 19 if alive else None), \
                patch('time.sleep', side_effect=step) as sleep:
            code, result = self.invoke('daemon', 'status', 'abc', '--wait-exit', 240)
        self.assertEqual(code, 0, result)
        self.assertEqual(sleep.call_count, 4)
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual(result['wait_reason'], 'process_exited')
        self.assertFalse(result['process_alive'])
        self.assertEqual(result['settlements']['completed_runs'], 1)
        self.scheduler.assert_called_once_with('status', self.folder)
        self.assertFalse((self.folder / 'cancel').exists())

    def test_exit_wait_timeout_returns_latest_observation_and_does_not_signal_stop(self):
        self.save(self.folder / 'daemon-state.json', {'pid': 42, 'process_creation_time': 7})
        with patch.object(daemon, 'creation_time', return_value=7):
            code, result = self.invoke('daemon', 'status', 'abc', '--wait-exit', .01)
        self.assertEqual((code, result.get('wait_reason')), (0, 'timeout'))
        self.assertTrue(result['process_alive'])
        self.assertEqual(result['executor'], 'running')
        self.assertFalse((self.folder / 'cancel').exists())
        self.assertFalse((self.folder / 'stop-after-current').exists())

    def test_exit_wait_queued_task_waits_for_worker_and_does_not_assume_exit_from_missing_identity(self):
        self.save(self.record, {'executor': 'queued'})
        def finished(_):
            self.save(self.record, {'executor': 'error', 'error': 'bootstrap failed'})
        with patch('time.sleep', side_effect=finished) as sleep:
            code, result = self.invoke('daemon', 'status', 'abc', '--wait-exit', 1)
        self.assertEqual(code, 0, result)
        self.assertEqual(sleep.call_count, 1)
        self.assertEqual(result['executor'], 'error')
        self.assertIsNone(result['process_alive'])
        self.assertEqual(result['wait_reason'], 'terminal_unverified')

    def test_exit_wait_rejects_ambiguous_and_non_finite_options(self):
        for options in (('--wait', 1, '--wait-exit', 1), ('--wait-exit', -1), ('--wait-exit', 'nan'),
                        ('--wait-exit', 'inf')):
            self.assertEqual(self.invoke('daemon', 'status', 'abc', *options)[0], 2)
        self.scheduler.assert_not_called()

    def test_exit_wait_preserves_owner_and_terminal_result_if_auxiliary_progress_unreadable(self):
        progress = self.folder / 'progress.json'
        self.save(self.folder / 'daemon-state.json', {'pid': 47, 'process_creation_time': 22})
        self.save(self.record, {'executor': 'completed', 'progress_file': str(progress),
                                'settlements': [settlement()], 'investment': {'count': 2, 'total': 8, 'deposit': 71}})
        for payload in ('{', '[]', '{"observed_at":"bad"}', '{"observed_at":"2026-12-23T10:00:00Z"}'):
            progress.write_text(payload, encoding='utf8')
            with self.subTest(record=payload), patch.object(daemon, 'creation_time', return_value=None):
                code, result = self.invoke('daemon', 'status', 'abc', '--wait-exit', 30)
                self.assertEqual(code, 0, result)
                self.assertEqual(result['wait_reason'], 'process_exited')
                self.assertEqual(result['progress']['status'], 'progress_unavailable')
                self.assertEqual(result['settlements']['completed_runs'], 1)
                self.assertEqual(result['investment']['total'], 8)
                self.assertEqual(progress.read_text(encoding='utf8'), payload)

    def test_rotating_logs_do_not_hide_terminal_status(self):
        log = self.folder / 'debug/asst.log'
        log.parent.mkdir()
        log.write_bytes(b'example')
        self.save(self.record, {'executor': 'completed', 'logs': {'native': str(log)}})
        original = Path.stat
        def rotating(path, *args, **kwargs):
            if path == log:
                raise FileNotFoundError('rotated')
            return original(path, *args, **kwargs)
        with patch.object(Path, 'stat', rotating), patch.object(Path, 'is_file', return_value=True):
            status = daemon.status('abc')
        self.assertEqual(status['executor'], 'completed')
        self.assertEqual(status['logs']['native_files'], [])

    def test_wait_expires_with_current_snapshot_and_validates_the_budget(self):
        for command in (('poll',), ('daemon', 'status')):
            for value in ('nan', 'inf', '-1'):
                self.assertEqual(self.invoke(*command, 'abc', '--wait', value)[0], 2)
            original = self.record.read_bytes()
            code, result = self.invoke(*command, 'abc', '--wait', '.01')
            self.assertEqual((code, result.get('executor')), (0, 'running'), result)
            self.assertEqual(self.record.read_bytes(), original)

    def test_daemon_ignores_age_ticks_but_returns_on_progress_without_restarting_scheduler_queries(self):
        progress = self.folder / 'progress.json'
        self.save(self.record, {'executor': 'running', 'progress_file': str(progress)})
        def publish(signal):
            self.save(progress, {'observed_at': datetime.now(UTC).isoformat(), 'status': 'progressing',
                                 'last_event_seconds_ago': 0, 'last_progress_seconds_ago': 0, 'last_signal': signal})
        publish('first')
        changes = iter(('first', 'next'))
        with patch('time.sleep', side_effect=lambda _: publish(next(changes))):
            code, result = self.invoke('daemon', 'status', 'abc', '--wait', '30')
        self.assertEqual(code, 0, result)
        self.assertEqual(result['progress']['last_signal'], 'next')
        self.scheduler.assert_called_once()

    def test_dead_controller_does_not_leave_waiters_polling_or_finalize_saved_status(self):
        owner = {'pid': 57, 'process_creation_time': 11}
        self.save(self.folder / 'daemon-state.json', owner)
        self.save(self.record, {'executor': 'running', 'owner': owner})
        original = self.record.read_bytes()
        with patch.object(daemon, 'creation_time', return_value=12), patch('time.sleep') as sleep:
            sleep.side_effect = AssertionError('A confirmed dead owner cannot publish another update')
            for command in (('daemon', 'status'), ('poll',), ('poll',)):
                code, data = self.invoke(*command, 'abc', '--wait', 30)
                self.assertEqual(code, 0, data)
                self.assertEqual(data['executor'], 'running')
                self.assertFalse(data['process_alive'])
                self.assertTrue(data['stale'])
                self.assertEqual(data['next'], 'observe_or_verify')
                if command == ('poll',):
                    self.assertEqual(data['handoff']['next'], 'observe_or_verify')
                    (self.folder / 'host.json').unlink(missing_ok=True)
        self.assertEqual(self.record.read_bytes(), original)
        self.assertFalse((self.folder / 'cancel').exists())

    def test_inconclusive_daemon_identity_keeps_waiting_and_never_implies_exit(self):
        for state in ({}, {'pid': 57}, {'pid': 57, 'process_creation_time': 11}):
            self.save(self.folder / 'daemon-state.json', state)
            with patch.object(daemon, 'creation_time', side_effect=PermissionError):
                status = daemon.status('abc')
                self.assertIsNone(status['process_alive'])
                self.assertFalse(status['stale'])
                self.assertFalse(runner.poll('abc').get('stale'))

    def test_active_exploration_receipts_wake_poll_and_status_without_double_counting(self):
        active = self.folder / 'roguelike-1'
        record = {'executor': 'running', 'context': {'kind': 'roguelike', 'mode': 0},
                  'requested_runs': 4, 'active_phase_dir': str(active),
                  'settlements': [settlement(1)], 'phases': [{'directory': str(self.folder / 'resume')}]}
        def publish(count):
            self.save(active / 'settlements.json', {'completed_runs': count, 'last_settlement': settlement(count + 1)})

        for command in (('poll',), ('daemon', 'status')):
            self.save(self.record, record)
            publish(1)
            changes = iter([2])
            with patch('time.sleep', side_effect=lambda _, updates=changes: publish(next(updates))):
                code, result = self.invoke(*command, 'abc', '--wait', 30)
            self.assertEqual(code, 0, result)
            key = 'settlement_summary' if command == ('poll',) else 'settlements'
            self.assertEqual(result[key]['completed_runs'], 3)
            self.assertEqual(result[key]['requested_runs'], 4)
            self.assertEqual(result[key]['last_settlement']['details']['score'], 3)
            if command == ('poll',):
                self.assertEqual(result['settlements'], record['settlements'])
                self.assertNotIn('game_pass', result)
            self.save(self.record, {**record, 'executor': 'completed', 'phases': [{'directory': str(active)}],
                                    'settlements': [settlement(1), settlement(2), settlement(3)]})
            self.assertEqual(self.invoke(*command, 'abc')[1][key]['completed_runs'], 3)

    def test_wait_reuses_unchanged_results_and_detects_atomic_same_size_replacement(self):
        for query in (daemon.status, runner.poll):
            loaded = []
            initial = {'executor': 'running', 'context': {}, 'progress': {'completed_runs': 1}}
            final = {**initial, 'executor': 'stalled'}
            self.save(self.record, initial)
            previous = self.record.stat()
            original = Path.read_text
            def track(path, *args, seen=loaded, read=original, **kwargs):
                if path == self.record:
                    seen.append(path)
                return read(path, *args, **kwargs)
            ticks = iter([False, False, False, True])
            def step(_, times=ticks, stamp=previous, replacement=final):
                if next(times):
                    self.save(self.record, replacement)
                    os.utime(self.record, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                    self.assertEqual(stamp.st_size, self.record.stat().st_size)
            with patch.object(Path, 'read_text', track), patch('time.sleep', side_effect=step):
                self.assertEqual(query('abc', wait=30)['executor'], 'stalled')
            self.assertEqual(len(loaded), 2)

    def test_status_preserves_saved_failure_if_scheduler_query_is_unavailable(self):
        self.save(self.record, {'executor': 'error', 'error_code': 'intervention_required',
                                'error': 'squad_locked: ID:123456789', 'next': 'choose_unlocked_squad_then_resume'})
        self.scheduler.side_effect = OSError('scheduler unavailable')
        code, result = self.invoke('daemon', 'status', 'abc')
        self.assertEqual((code, result.get('executor')), (0, 'error'))
        self.assertEqual(result['error_code'], 'intervention_required')
        self.assertNotIn('123456789', result['error'])
        self.assertEqual(result['scheduler']['state'], 'unavailable')
        self.scheduler.assert_called_once_with('status', self.folder)

    def test_invalid_managed_timeout_fails_before_creating_a_worker_or_sending_a_stop(self):
        job = self.save(self.root / 'plan.json', {'tasks': [{'type': 'Roguelike', 'params': {'theme': 'Phantom'}}]})
        with patch.object(daemon, 'start', return_value={}) as start, \
                patch('maa_agent.managed.roguelike.run', return_value={}) as run, \
                patch('maa_agent.command_groups.managed.Settings.load') as load:
            for args in (('roguelike',), ('daemon', 'start', job), ('daemon', 'stop', 'abc')):
                for value in ('0', '-1'):
                    code, result = self.invoke(*args, '--timeout', value)
                    self.assertEqual((code, result.get('error_code')), (2, 'bad_arguments'))
            load.assert_not_called()
            start.assert_not_called()
            run.assert_not_called()
        self.assertFalse((self.folder / 'cancel').exists())

    def test_both_queries_wake_for_live_investigation_warnings_and_prefer_archived_results(self):
        prior = {'threshold': 3, 'consecutive_passes': 2, 'max_skipped_rewards': 1, 'warning': None}
        warning = {**prior, 'consecutive_passes': 3, 'warning': 'deep_exploration_progress_unconfirmed'}
        active = self.folder / 'resume-1'
        record = {'executor': 'running', 'context': {'kind': 'roguelike', 'mode': 7},
                  'active_phase_dir': str(active), 'deep_exploration': prior}
        def publish(snapshot):
            self.save(active / 'settlements.json', {'completed_runs': 1, 'last_settlement': None, 'deep_exploration': snapshot})
        def update(_):
            publish(next(changes))
        for command in (('poll',), ('daemon', 'status')):
            self.save(self.record, record)
            publish(prior)
            changes = iter([warning])
            with patch('time.sleep', side_effect=update):
                code, result = self.invoke(*command, 'abc', '--wait', '30')
            self.assertEqual(code, 0, result)
            self.assertEqual(result['deep_exploration'], warning)
            self.assertEqual(result['executor'], 'running')
            self.save(self.record, {**record, 'executor': 'completed', 'phases': [{'directory': str(active)}]})
            code, result = self.invoke(*command, 'abc')
            self.assertEqual((code, result['deep_exploration']), (0, prior))
            self.assertFalse((self.folder / 'cancel').exists())
