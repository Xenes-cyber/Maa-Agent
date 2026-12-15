import json
import subprocess
import sys
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from maa_agent.config import write_json
from maa_agent.device import ui_worker
from maa_agent.device.recognition.prompts import modal_target
from maa_agent.device.state import interpret
from maa_agent.device.vision import Vision
from maa_agent.managed import recovery

from tests.regression_helpers import IsolatedTest, word

REAL_POPEN = subprocess.Popen


def tutorial(theme):
    return [word('× 关闭', (109, 95, 84, 28), score=.874299),
            word('在探险中可以收集到3种思绪，合理利用思绪可以提升小队实力' if theme == 'Sarkaz' else
                 '在集成战略探索者的银淞止境中，你的科考队深入探索萨米与冰原，携带勘察设备', (244, 174, 700, 23))]


def notes(theme):
    return [word('队员访谈录已更新' if theme == 'Sami' else '遐想交织录已更新',
                 (525, 322, 228, 32) if theme == 'Sami' else (545, 352, 228, 31))]


def interview():
    return [word('FILE', (156, 345, 40, 25)), word('2', (150, 367, 46, 57)),
            word('已收录', (404, 491, 62, 25)), word('2/3', (472, 473, 62, 44)), word('PART', (718, 211, 50, 27))]


def frame(words):
    return {**interpret(words), 'words': words}


class ThemeRecoveryTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.current = Mock()
        self.stack.enter_context(patch('maa_agent.accounts.guard.assert_clear'))
        self.stack.enter_context(patch.object(recovery.time, 'sleep'))

    def test_recorded_tutorials_require_both_theme_body_and_close_control(self):
        for theme in ('Sami', 'Sarkaz'):
            words = tutorial(theme)
            self.assertEqual(interpret(words)['state'], 'roguelike_tutorial')
            self.assertEqual(modal_target(frame(words))['theme'], theme)
            self.assertNotEqual(interpret(words[:1])['state'], 'roguelike_tutorial')
            self.assertNotEqual(interpret(words[1:])['state'], 'roguelike_tutorial')
            self.assertEqual(interpret(words, {'battle': True})['state'], 'in_battle')

    def test_notes_controls_follow_the_measured_title_alignment(self):
        for theme, center in (('Sami', 639), ('Sarkaz', 659)):
            observation = frame(notes(theme))
            self.assertEqual(observation['state'], 'roguelike_notes_update')
            target = modal_target(observation)
            self.assertEqual(target['box'], [center - 15, 507, 30, 30])
            self.assertEqual(target['theme'], theme)

    def test_tutorial_then_notes_close_once_each_before_native_resume(self):
        self.current.observe.side_effect = [frame(tutorial('Sami')), frame(tutorial('Sami')),
                                            frame(notes('Sami')), {'state': 'unknown', 'words': [word('地图')]}]
        result = recovery.recover(self.settings, theme='Sami', vision=self.current, owns_lock=True, folder=self.root / 'recover')
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual(result['actions'], ['roguelike_tutorial', 'roguelike_notes_update'])
        self.assertEqual(self.current.click_match.call_count, 2)

    def test_different_theme_keeps_modal_for_inspection(self):
        self.current.observe.return_value = frame(notes('Sami'))
        result = recovery.recover(self.settings, theme='Sarkaz', vision=self.current, owns_lock=True, folder=self.root / 'recover')
        self.assertEqual(result['executor'], 'error')
        self.current.click_match.assert_not_called()

    def test_interview_page_requires_the_whole_recorded_context(self):
        words = interview()
        self.assertEqual(interpret(words)['state'], 'roguelike_interview_subpage')
        for missing in (0, 2, 3, 4):
            self.assertNotEqual(interpret(words[:missing] + words[missing + 1:])['state'], 'roguelike_interview_subpage')
        self.assertEqual(interpret(words, {'battle': True})['state'], 'in_battle')

    def test_home_returns_from_the_verified_interview_subpage(self):
        current = Vision.__new__(Vision)
        current.observe = Mock(side_effect=[frame(interview()), {'state': 'home'}])
        current.click_match = Mock()
        result = current.home()
        self.assertEqual(result['state'], 'home')
        self.assertEqual(current.click_match.call_args.args[0]['box'], [55, 37, 10, 10])

    def test_home_waits_for_late_announcement_after_sync(self):
        clock = [0.0]
        sync = {'state': 'data_sync_prompt', 'words': [word('确定', (800, 470, 80, 40))]}
        anno = {'state': 'announcement', 'words': [], 'matches': {'announcement_close': {'box': [1175, 40, 58, 58]}}}
        steps = [sync, {'state': 'home'}, anno]
        def observe(**kwargs):
            return steps.pop(0) if steps else {'state': 'home', 'words': []}
        def sleep(seconds):
            clock[0] += seconds
        current = Vision.__new__(Vision)
        current.observe, current.click_match = Mock(side_effect=observe), Mock()
        with patch('maa_agent.device.vision.time.monotonic', side_effect=lambda: clock[0]), patch('maa_agent.device.vision.time.sleep', side_effect=sleep):
            result = current.home()
        self.assertEqual(result['state'], 'home')
        self.assertEqual(current.click_match.call_count, 2)
        self.assertGreaterEqual(clock[0], 4)

    def test_resume_recovery_also_waits_through_the_late_announcement(self):
        clock, steps = [0.0], [{'state': 'data_sync_prompt', 'words': [word('确定', (800, 470, 80, 40))]},
                                {'state': 'home'}, {'state': 'announcement', 'words': [],
                                 'matches': {'announcement_close': {'box': [1175, 40, 58, 58]}}}]
        self.current.observe.side_effect = lambda **kwargs: steps.pop(0) if steps else {'state': 'home', 'words': []}
        with patch.object(recovery.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch.object(recovery.time, 'sleep', side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)):
            result = recovery.recover(self.settings, theme='Sami', vision=self.current, owns_lock=True, folder=self.root / 'recover')
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual(result['actions'], ['data_sync_prompt', 'announcement'])
        self.assertGreaterEqual(clock[0], 3)


class UiWorkerTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.clock = [0.0]
        self.replace(ui_worker, 'RUNS', self.root / 'runs')
        self.replace(ui_worker, 'device_lock', Mock(side_effect=lambda settings: nullcontext()))
        self.replace(ui_worker, 'retention_scope', Mock(side_effect=lambda *args: nullcontext()))
        self.replace(ui_worker, 'ProcessLog', MagicMock())
        self.stack.enter_context(patch.object(ui_worker.time, 'monotonic', side_effect=lambda: self.clock[0]))
        self.stack.enter_context(patch.object(ui_worker.time, 'sleep', side_effect=lambda seconds: self.clock.__setitem__(0, self.clock[0] + seconds)))
        self.settings = SimpleNamespace(cli=self.root / 'maa.exe', data=self.root / 'data', adb=self.root / 'adb.exe',
                                        device='fixture', profile='default', config=None,
                                        resource_root=lambda: self.root / 'resource', cli_environment=lambda: {})
        self.process = Mock()
        self.process.poll.return_value = None
        self.process.wait.return_value = 0
        self.factory = self.stack.enter_context(patch.object(ui_worker.subprocess, 'Popen', return_value=self.process))

    def test_connection_destroy_hang_ends_only_the_owned_worker(self):
        result = ui_worker.single(self.settings, 'click', [1160, 180], timeout=1)
        self.assertEqual(result['executor'], 'error')
        self.assertEqual(result['input_status'], 'not_sent')
        self.assertTrue(result['worker_terminated'])
        self.process.terminate.assert_called_once()
        self.process.wait.assert_called_once_with(2)
        self.factory.assert_called_once()
        self.assertEqual(self.factory.call_args.args[0],
                         [sys.executable, '-m', 'maa_agent', '_ui-worker', result['evidence_dir']])
        self.assertLess(self.clock[0], 2)

    def test_terminal_result_is_returned_even_when_sdk_destructor_stays_blocked(self):
        def started(*args, **kwargs):
            folder = next((self.root / 'runs').iterdir())
            write_json(folder / 'result.json', {'executor': 'completed', 'state': 'home', 'input_status': 'completed'})
            return self.process
        self.factory.side_effect = started
        result = ui_worker.single(self.settings, 'click', [100, 100], timeout=60)
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual(result['input_status'], 'completed')
        self.assertTrue(result['worker_terminated'])
        self.assertLess(self.clock[0], 6)

    def test_locked_poll_and_incomplete_json_keep_one_input_worker(self):
        self.process.poll.side_effect = [None, None, None, 0, 0]
        completed = json.dumps({'executor': 'completed', 'input_status': 'completed', 'state': 'home'})
        with patch.object(ui_worker.Path, 'read_text', side_effect=[
                PermissionError(13, 'locked'), '{', completed, PermissionError(13, 'locked'), completed]):
            result = ui_worker.single(self.settings, 'click', [100, 100])
        self.assertEqual(result['state'], 'home')
        self.assertEqual(result['input_status'], 'completed')
        self.factory.assert_called_once()
        self.process.terminate.assert_not_called()

    def test_terminal_read_retries_after_fast_worker_exit(self):
        self.process.poll.return_value = 0
        with patch.object(ui_worker.Path, 'read_text', side_effect=[
                FileNotFoundError(), PermissionError(), '{', '{"executor":"completed","state":"home"}']):
            result = ui_worker.single(self.settings, 'shot', [])
        self.assertEqual(result['state'], 'home')
        self.assertLess(self.clock[0], 2)

    def test_persistent_read_conflict_keeps_last_terminal_observation(self):
        previous = {'executor': 'completed', 'state': 'roguelike_rewards'}
        with patch.object(ui_worker.Path, 'read_text', side_effect=PermissionError(13, 'locked')):
            result = ui_worker._read_result(self.root / 'result.json', previous, final=True)
        self.assertEqual(result['state'], 'roguelike_rewards')
        self.assertIn('locked', result['result_read_error'])
        self.assertLess(self.clock[0], 2.1)

    def test_old_result_cleanup_retries_before_start(self):
        path = self.save(self.root / 'capture/result.json', {'executor': 'completed'})
        original = ui_worker.Path.unlink
        attempts = []
        def unlink(current, **kwargs):
            if current == path:
                attempts.append(current)
                if len(attempts) == 1:
                    raise PermissionError(13, 'locked')
            return original(current, **kwargs)
        with patch.object(ui_worker.Path, 'unlink', unlink):
            result = ui_worker.single(self.settings, 'shot', [], timeout=1, folder=path.parent)
        self.assertEqual(len(attempts), 2)
        self.assertEqual(result['executor'], 'error')
        self.factory.assert_called_once()

    def test_force_end_stays_scoped_to_the_same_worker(self):
        self.process.wait.side_effect = [subprocess.TimeoutExpired('fixture', 2), 0]
        ui_worker.single(self.settings, 'click', [100, 100], timeout=1)
        self.process.kill.assert_called_once()

    def test_log_start_failure_reaps_the_worker_before_releasing_the_lock(self):
        failure = RuntimeError('fixture log startup')
        events = []
        @contextmanager
        def lease(settings):
            self.assertIs(settings, self.settings)
            events.append('acquired')
            try:
                yield
            finally:
                events.append('released')
        ui_worker.device_lock.side_effect = lease
        self.process.terminate.side_effect = lambda: events.append('terminated')
        self.process.wait.side_effect = lambda *args: events.append('reaped') or 0
        ui_worker.ProcessLog.return_value.__enter__.return_value.attach.side_effect = failure
        with self.assertRaisesRegex(RuntimeError, 'fixture log startup') as raised:
            ui_worker.single(self.settings, 'click', [100, 100])
        self.assertIs(raised.exception, failure)
        self.process.terminate.assert_called_once()
        self.process.wait.assert_called_once_with(2)
        ui_worker.device_lock.assert_called_once()
        self.assertEqual(events, ['acquired', 'terminated', 'reaped', 'released'])

    def test_log_start_failure_kills_a_worker_that_ignores_termination(self):
        ui_worker.ProcessLog.return_value.__enter__.return_value.attach.side_effect = KeyboardInterrupt()
        self.process.wait.side_effect = [subprocess.TimeoutExpired('fixture', 2), 0]
        with self.assertRaises(KeyboardInterrupt):
            ui_worker.single(self.settings, 'shot', [])
        self.process.terminate.assert_called_once()
        self.process.kill.assert_called_once()
        self.assertEqual(self.process.wait.call_count, 2)

    def test_non_object_result_keeps_last_observation_then_recovers(self):
        previous = {'executor': 'running', 'input_status': 'uncertain'}
        path = self.root / 'result.json'
        for value in (None, [], 'invalid', 7, True):
            with self.subTest(value=value), patch.object(ui_worker.Path, 'read_text', return_value=json.dumps(value)):
                self.assertEqual(ui_worker._read_result(path, previous), previous)
        with patch.object(ui_worker.Path, 'read_text', side_effect=['[]', '{"executor":"completed","state":"home"}']):
            self.assertEqual(ui_worker._read_result(path, previous, final=True)['state'], 'home')

    def test_persistent_non_object_result_records_read_error(self):
        previous = {'executor': 'running', 'input_status': 'uncertain'}
        with patch.object(ui_worker.Path, 'read_text', return_value='[]'):
            result = ui_worker._read_result(self.root / 'result.json', previous, final=True)
        self.assertEqual(result['input_status'], 'uncertain')
        self.assertIn('JSON object', result['result_read_error'])

    def test_real_blocked_child_is_reaped_before_the_device_lease_returns(self):
        from maa_agent.execution.logio import ProcessLog
        children = []
        def start(*args, **kwargs):
            child = REAL_POPEN([sys.executable, '-c', 'import time; time.sleep(30)'],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            children.append(child)
            return child
        self.factory.side_effect = start
        with patch.object(ui_worker, 'ProcessLog', ProcessLog):
            result = ui_worker.single(self.settings, 'click', [100, 100], timeout=1)
        self.assertTrue(result['worker_exited'])
        self.assertIsNotNone(children[0].poll())
        self.assertEqual(result['input_status'], 'not_sent')

    def test_read_only_shot_retains_its_lock_free_contract(self):
        ui_worker.single(self.settings, 'shot', [], timeout=1)
        ui_worker.device_lock.assert_not_called()

    def test_reused_capture_directory_clears_the_previous_terminal_result(self):
        folder = self.root / 'capture'
        self.save(folder / 'result.json', {'executor': 'completed', 'state': 'old_frame'})
        def started(*args, **kwargs):
            self.assertFalse((folder / 'result.json').exists())
            return self.process
        self.factory.side_effect = started
        result = ui_worker.single(self.settings, 'shot', [], timeout=1, folder=folder)
        self.assertEqual(result['executor'], 'error')
        self.assertNotEqual(result.get('state'), 'old_frame')

    def test_bad_coordinates_fail_before_acquiring_device_or_starting_sdk(self):
        with self.assertRaises(ValueError):
            ui_worker.single(self.settings, 'click', [2000, 2000])
        ui_worker.device_lock.assert_not_called()
        self.factory.assert_not_called()

    def test_worker_connection_error_records_initialization_without_claiming_input(self):
        folder = self.root / 'worker'
        fields = {'cli': str(self.root / 'maa'), 'data': str(self.root / 'data'), 'adb': str(self.root / 'adb'),
                  'device': 'fixture', 'profile': 'default', 'config': None, 'resources': None}
        self.save(folder / 'request.json', {'context': {'action': 'click'}, 'settings': fields, 'values': [100, 100], 'delay': 0})
        with patch('maa_agent.device.vision.Vision', side_effect=TimeoutError('SDK connection timeout')):
            ui_worker.worker(folder)
        result = json.loads((folder / 'result.json').read_text())
        self.assertEqual(result['phase'], 'initializing')
        self.assertEqual(result['input_status'], 'not_sent')
        self.assertEqual(result['executor'], 'error')

    def test_worker_retains_uncertain_input_and_requests_sdk_stop_after_an_action_timeout(self):
        folder = self.root / 'worker'
        fields = {'cli': str(self.root / 'maa'), 'data': str(self.root / 'data'), 'adb': str(self.root / 'adb'),
                  'device': 'fixture', 'profile': 'default', 'config': None, 'resources': None}
        self.save(folder / 'request.json', {'context': {'action': 'click'}, 'settings': fields, 'values': [100, 100], 'delay': 0})
        current = Mock()
        with patch('maa_agent.device.vision.Vision', return_value=current), \
                patch('maa_agent.device.ui_worker.screen_action', side_effect=TimeoutError('input job timeout')), \
                patch('maa_agent.accounts.guard.assert_clear'):
            ui_worker.worker(folder)
        result = json.loads((folder / 'result.json').read_text())
        self.assertEqual(result['input_status'], 'uncertain')
        self.assertIn('ui_operation_not_verified', result['error'])
        current.tasker.post_stop.assert_called_once()


class ActivityErrorHelpTests(IsolatedTest):
    def test_native_fight_rejection_explains_the_explicit_current_stage_route(self):
        from maa_agent.battle import farming
        current = Mock()
        current.home.return_value = {'state': 'home'}
        current.observe.return_value = {'state': 'home'}
        with patch.object(farming, 'RUNS', self.root / 'runs'), \
                patch.object(farming, 'device_lock', side_effect=lambda settings: nullcontext()), \
                patch.object(farming, 'retention_scope', side_effect=lambda *args: nullcontext()), \
                patch.object(farming, 'retain_observation', side_effect=lambda observation, *args: observation), \
                patch('maa_agent.device.vision.Vision', return_value=current), \
                patch.object(farming, 'execute_core', return_value={'executor': 'error',
                             'error': 'Installed MaaCore rejected task Fight; inspect events.jsonl'}) as execute:
            result = farming.fight(self.settings, 'DS-8', 9)
        self.assertIn('fight DS-8 --from-current-stage', result['error'])
        self.assertEqual(result['next'], 'open_expected_stage_then_use_from_current_stage')
        self.assertEqual(execute.call_count, 1)
        self.assertEqual(execute.call_args.args[1][0]['params']['stone'], 0)
