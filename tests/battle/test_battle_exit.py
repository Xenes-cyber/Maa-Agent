import io
import json
import tempfile
import unittest
from contextlib import nullcontext, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from maa_agent.battle.battle_exit import exit_action, exit_battle
from maa_agent.device.vision import Vision
from maa_agent.execution import runner

from maa_agent import cli, errors


def word(text, x=500, y=300, score=.99):
    return {'text': text, 'score': score, 'box': [x, y, 100, 25]}


def observation(state='unknown', words=()):
    return {'state': state, 'words': list(words), 'screenshot': 'evidence.png'}


class ExitTests(unittest.TestCase):
    def run_exit(self, current, expected=None):
        argv = ['maa-agent', 'exit-battle', '--run-id', 'prior']
        if expected:
            argv.extend(['--expected-stage', expected])
        output = io.StringIO()
        vision = Vision.__new__(Vision)
        vision.controller = Mock()
        vision.observe = Mock(return_value={**current, 'stage_text': ['OPERATIONDS-8']})
        vision.open_stage = Mock(wraps=vision.open_stage)
        with tempfile.TemporaryDirectory() as directory, patch.object(cli, 'RUNS', Path(directory)), \
                patch('sys.argv', argv), redirect_stdout(output), patch.object(cli.Settings, 'load'), \
                patch.object(cli, 'device_lock', return_value=nullcontext()), \
                patch.object(runner, 'cancel_and_wait', return_value='cancelled') as stop, \
                patch('maa_agent.device.vision.Vision', return_value=vision), patch('maa_agent.accounts.guard.assert_clear'), \
                patch('maa_agent.device.vision.wait'), patch('maa_agent.device.vision.time.sleep'):
            status = 0
            try:
                cli.main()
            except SystemExit as error:
                status = error.code
            stop.assert_called_once_with('prior')
            result = json.loads(output.getvalue())
            saved = json.loads((Path(result['evidence_dir']) / 'exit.json').read_text(encoding='utf-8'))
            self.assertEqual(saved['executor'], 'cancelled')
            self.assertEqual(result['executor'], 'cancelled')
            self.assertEqual(saved['exit_verified'], result['exit_verified'])
            if expected and result['exit_verified']:
                vision.open_stage.assert_called_once_with(expected)
            else:
                vision.open_stage.assert_not_called()
            return status, result

    def test_verified_exit_succeeds_after_worker_cancellation(self):
        for expected in (None, 'DS-8'):
            with self.subTest(expected=expected):
                status, result = self.run_exit(observation('stage_ready'), expected)
                self.assertTrue(result['exit_verified'])
                self.assertEqual(status, 0)
                self.assertNotIn('error_code', result)
                if expected:
                    self.assertTrue(result['stage']['stage_verified'])

    def test_exit_and_reopen_failures_require_intervention(self):
        for page, verified, reason in [('unknown', False, 'exit_not_verified'),
                                       ('stage_ready', True, 'exit_succeeded_but_stage_not_verified')]:
            with self.subTest(page=page):
                status, result = self.run_exit(observation(page), 'S-8')
                self.assertEqual(result['exit_verified'], verified)
                self.assertEqual(status, 3)
                self.assertEqual(result['error_code'], 'intervention_required')
                self.assertIn(reason, result['error'])
                if verified:
                    self.assertIn('different_stage_open', result['error'])

    def test_exit_status_uses_its_own_goal_only(self):
        for previous in ('completed', 'failed', 'error', 'timed_out', 'stalled', 'cancelled', None):
            result = {'executor': previous, 'exit_verified': True}
            self.assertEqual(errors.result_exit(result, 'exit-battle'), 0)
        self.assertEqual(errors.result_exit({'exit_verified': True, 'stage': {'stage_verified': False}}, 'exit-battle'), 3)
        self.assertEqual(errors.result_exit({'executor': 'cancelled'}, 'run-copilot'), 1)

    def test_pause_needs_battle_counter(self):
        self.assertEqual(exit_action(observation(words=[word('PAUSE')]))[0], 'unknown')
        self.assertEqual(exit_action(observation(words=[word('PAUSE'), word('38/51', 540, 20)]))[0], 'open_quit')
        self.assertEqual(exit_action(observation(words=[word('暂停中'), word('38/5|', 540, 20)]))[0], 'open_quit')

    def test_confirmation_requires_dialog_and_button_region(self):
        prompt = [word('是否放弃行动？'), word('全部返还')]
        self.assertEqual(exit_action(observation(words=prompt + [word('放弃行动', 200, 550)]))[0], 'unknown')
        self.assertEqual(exit_action(observation(words=prompt + [word('放弃行动', 900, 560)]))[0], 'confirm_quit')
        self.assertEqual(exit_action(observation(words=[word('放弃行动', 900, 560)]))[0], 'unknown')

    def test_practice_and_sandbox_need_one_quit_button_but_no_refund_text(self):
        for question, label in [('是否放弃行动？', '放弃行动'), ('是否放弃本次演习？', '放弃演习'),
                                ('是否放弃沙盘推演？', '放弃行动'), ('是否放弃本次推演？', '放弃推演')]:
            with self.subTest(question=question):
                prompt = [word(question), word(label, 900, 560)]
                self.assertEqual(exit_action(observation(words=prompt)), ('confirm_quit', (950, 572)))
                for invalid in [prompt[:1], prompt[1:], [*prompt, word(label, 1100, 550)],
                                [word('是否放弃本次探索？'), prompt[1]]]:
                    self.assertEqual(exit_action(observation(words=invalid)), ('unknown', None))

    def test_exit_recognizes_complete_multi_segment_stage_labels_only_on_maps(self):
        for code in ('PR-D-1', 'UR-EX-8', 'A-B-C-1', 'H13-4'):
            self.assertEqual(exit_action(observation('navigable_page', [word(code)])), ('done', None))
            self.assertEqual(exit_action(observation(words=[word(code)])), ('unknown', None))
        for label in ('通关PR-D-1后解锁', 'PR-D-', '123', 'PR-D-1-2'):
            self.assertEqual(exit_action(observation('navigable_page', [word(label)])), ('unknown', None))

    def test_full_exit_with_loading_and_duplicate_frame(self):
        battle = observation('in_battle')
        confirm = observation(words=[word('是否放弃行动？'), word('全部返还'), word('放弃行动', 900, 560)])
        vision = Mock()
        vision.controller.post_click.return_value = Mock(done=True, succeeded=True)
        vision.observe.side_effect = [battle, battle, confirm, observation(), observation('failure'),
                                     observation('settlement'), observation('navigable_page', [word('H8-4')])]
        with patch('maa_agent.battle.battle_exit.time.sleep'):
            result = exit_battle(vision)
        self.assertTrue(result['exit_verified'])
        self.assertEqual(vision.controller.post_click.call_count, 4)

    def test_unknown_page_does_not_click_or_claim_stopped(self):
        vision = Mock()
        vision.observe.return_value = observation()
        result = exit_battle(vision)
        self.assertFalse(result['exit_verified'])
        self.assertIsNone(result['game_stopped'])
        vision.controller.post_click.assert_not_called()

    def test_already_at_stage_is_idempotent(self):
        vision = Mock()
        vision.observe.return_value = observation('stage_ready')
        self.assertTrue(exit_battle(vision)['exit_verified'])
        vision.controller.post_click.assert_not_called()

    def test_stuck_page_is_not_clicked_repeatedly(self):
        vision = Mock()
        vision.observe.return_value = observation('in_battle')
        vision.controller.post_click.return_value = Mock(done=True, succeeded=True)
        with patch('maa_agent.battle.battle_exit.wait'), patch('maa_agent.battle.battle_exit.time.sleep'), patch('maa_agent.battle.battle_exit.time.monotonic', side_effect=[0, 0, 0, 20, 20]):
            result = exit_battle(vision)
        self.assertFalse(result['exit_verified'])
        self.assertEqual(vision.controller.post_click.call_count, 1)

    def test_settlement_animation_retry_is_bounded(self):
        vision = Mock()
        vision.observe.return_value = observation('settlement')
        tick = iter(range(0, 200, 4))
        with patch('maa_agent.battle.battle_exit.wait'), patch('maa_agent.battle.battle_exit.time.sleep'), patch('maa_agent.battle.battle_exit.time.monotonic', side_effect=lambda: next(tick)):
            result = exit_battle(vision)
        self.assertFalse(result['exit_verified'])
        self.assertEqual(vision.controller.post_click.call_count, 3)

    def test_cancel_waits_for_worker_terminal_result(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / 'request.json').write_text('{}')
            with patch.object(runner, 'run_folder', return_value=folder), patch.object(runner, 'poll', side_effect=[{'executor':'running'}, {'executor':'cancelled'}]), patch.object(runner.time, 'sleep'):
                self.assertEqual(runner.cancel_and_wait('a'), 'cancelled')
            self.assertTrue((folder / 'cancel').exists())

    def test_cancelled_queued_worker_never_initializes_device(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / 'request.json').write_text('{}')
            (folder / 'cancel').touch()
            with patch.object(runner, 'run_folder', return_value=folder), patch.object(runner.Settings, 'load'), patch.object(runner, 'device_lock', return_value=nullcontext()), patch('maa_agent.device.vision.Vision') as vision:
                runner.worker('a')
            vision.assert_not_called()
            self.assertEqual(json.loads((folder / 'result.json').read_text())['executor'], 'cancelled')


if __name__ == '__main__':
    unittest.main()
