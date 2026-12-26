"""File snapshots and an injected clock exercise the watchdog without a device."""
import io
from unittest.mock import Mock, patch

from maa_agent.artifacts import retention
from maa_agent.execution import leases, runner

from tests.regression_helpers import IsolatedTest

ACTION = b'{"what":"CopilotAction"}\n'


class StallTrackerTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.now = 0
        self.stack.enter_context(patch.object(runner.time, 'monotonic', side_effect=lambda: self.now))
        self.debug = self.settings.data / 'debug'
        self.asst = self.debug / 'asst.log'

    def test_late_creation_replacement_truncation_and_no_stale_replay(self):
        tracker = runner._StallTracker(self.root, self.debug, 5)
        self.debug.mkdir(parents=True)
        self.now = 5
        self.asst.write_bytes(ACTION)
        self.assertFalse(tracker.poll_logs())
        self.assertEqual(tracker.action_count, 1)
        self.asst.rename(self.debug / 'asst.log.1')
        self.asst.write_bytes(ACTION + b'unrelated line\n')
        self.now = 10
        self.assertFalse(tracker.poll_logs())
        self.assertEqual(tracker.action_count, 2)
        self.asst.write_bytes(ACTION)
        self.now = 15
        self.assertFalse(tracker.poll_logs())
        self.assertEqual(tracker.action_count, 3)
        second = runner._StallTracker(self.root, self.debug, 5)
        self.now = 20
        self.assertTrue(second.poll_logs())
        self.assertTrue(tracker.poll_logs())
        self.assertEqual(second.action_count, 0)

    def test_split_lines_survive_chunk_and_poll_boundaries_but_not_rotation(self):
        tracker = runner._StallTracker(self.root, self.debug, 5)
        cli = self.root / 'cli.log'
        cli.write_bytes(b'x' * (512 * 1024 - 16) + b'\n' + ACTION + ACTION[:15])
        tracker.poll_logs()
        tracker.poll_logs()
        self.assertEqual(tracker.action_count, 1)
        with cli.open('ab') as out:
            out.write(ACTION[15:] + ACTION[:15])
        tracker.poll_logs()
        self.assertEqual(tracker.action_count, 2)
        cli.rename(self.root / 'cli.1.log')
        cli.write_bytes(ACTION[15:] + b'\n')
        tracker.poll_logs()
        self.assertEqual(tracker.action_count, 2)

    def test_rewrite_past_the_old_offset_on_the_same_file(self):
        self.debug.mkdir(parents=True)
        self.asst.write_bytes(b'old unrelated log data\n' * 5)
        tracker = runner._StallTracker(self.root, self.debug, 5)
        self.asst.write_bytes(ACTION + b'new unrelated log data\n' * 5)
        self.now = 6
        self.assertFalse(tracker.poll_logs())
        self.assertEqual(tracker.action_count, 1)
        self.now = 12
        self.assertTrue(tracker.poll_logs())
        self.assertEqual(tracker.action_count, 1)

    def test_top_center_enemy_counts_are_progress_but_squad_and_impossible_counts_are_not(self):
        tracker = runner._StallTracker(self.root, self.debug, 5)
        with (self.root / 'cli.log').open('wb') as out:
            for total in (12, 13):
                self.now += 5
                out.write(f'text: {total - 2}/{total}, rect: [455, 23, 78, 27]\n'.encode())
                out.flush()
                self.assertFalse(tracker.poll_logs())
                self.assertEqual(tracker.max_kills, total - 2)
            self.now += 5
            out.write(b'text: 13/13, rect: [1060, 32, 82, 24]\ntext: 42/23, rect: [420, 22, 80, 28]\n')
            out.flush()
            self.assertTrue(tracker.poll_logs())
            self.assertEqual(tracker.max_kills, 11)

    def test_story_progress_resets_stall_timer_only_when_acted(self):
        proc = Mock(pid=555, returncode=1, stdout=io.BytesIO(b''))
        proc.poll.return_value = None
        def advance(seconds):
            self.now += 1
        def story():
            if self.now < 8:
                return True
            return False if self.now == 8 else {'acted': False}
        with patch('subprocess.Popen', return_value=proc), patch.object(runner.time, 'sleep', side_effect=advance), \
                patch.object(leases, 'foreground_caller', return_value=None), \
                patch.object(retention, 'retention_checkpoint'), patch('maa_agent.device.vision.ReadOnlyCapture'), \
                patch('maa_agent.artifacts.diagnostics.failure_evidence', return_value={}):
            result = runner.execute(self.settings, {'tasks': []}, self.root, timeout=20, on_tick=story,
                                    capture=Mock(), stall_timeout=4)
        self.assertEqual(result['executor'], 'stalled')
        self.assertEqual(self.now, 11)
