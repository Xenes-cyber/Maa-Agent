"""Waiting is an optional read budget, independent of job timeouts."""
from datetime import UTC, datetime
from unittest.mock import patch

from maa_agent.execution import runner
from maa_agent.managed import daemon

from tests.regression_helpers import CliTest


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
