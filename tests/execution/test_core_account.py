import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack, nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from maa_agent.accounts import account, roster
from maa_agent.artifacts import retention
from maa_agent.config import Settings
from maa_agent.execution import core, logio, runner
from maa_agent.execution import native as native_core


class CoreAccountTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        for module, name, path in ((retention, 'RUNTIME', 'runtime'), (retention, 'RUNS', 'runs'),
                                   (retention, 'ROOT', 'project'), (retention, 'DATA', 'data'),
                                   (account, 'DATA', 'data'), (account, 'RUNS', 'runs'),
                                   (roster, 'CATALOG', 'catalog.json')):
            self.stack.enter_context(patch.object(module, name, self.root / path))
        self.settings = Settings(self.root / 'maa', self.root / 'maa-data', self.root / 'adb', '127.0.0.1:16384')

    def test_core_worker_preserves_completion_facts_outside_rotating_logs(self):
        folder = self.root / 'native'
        folder.mkdir()
        fields = {name: str(getattr(self.settings, name)) for name in ('cli', 'data', 'adb', 'device', 'profile')}
        fields['config'] = None
        (folder / 'core-request.json').write_text(json.dumps({'settings': fields, 'tasks': [], 'timeout': 1}))
        complete = {'message': 20003, 'body': {'what': 'OperBoxInfo', 'details': {'done': True}}}
        progress = {'message': 20003, 'body': {'what': 'OperBoxInfo', 'details': {'done': False}}}
        with patch.object(native_core, 'execute_native', return_value={'executor': 'completed', 'events': [progress, complete]}):
            core.core_worker(folder)
        result = json.loads((folder / 'native-result.json').read_text())
        self.assertEqual(result['completion_events'], [complete])
        self.assertEqual(result['event_count'], 2)
        self.assertNotIn('events', result)

    def test_parent_reads_retained_segments_and_marks_truncation(self):
        folder = self.root / 'native'
        folder.mkdir()
        complete = {'message': 20003, 'body': {'what': 'DepotInfo', 'details': {'done': True, 'data': '{}'}}}
        payload = {'executor': 'completed', 'event_count': 3, 'completion_events': [complete]}
        (folder / 'native-result.json').write_text('{"executor":"stale"}')
        (folder / 'events.1.jsonl').write_text('partial json\n')
        (folder / 'events.jsonl').write_text(json.dumps(complete) + '\n')
        process = Mock(stdout=io.BytesIO(b'native diagnostics\n'), returncode=0)
        process.poll.return_value = 0
        process.wait.side_effect = lambda *a, **kw: (folder / 'native-result.json').write_text(json.dumps(payload))
        with patch.object(core.subprocess, 'Popen', return_value=process):
            result = core.execute_core(self.settings, [], folder, timeout=1)
        self.assertTrue(result['events_truncated'])
        self.assertEqual(result['completion_events'], [complete])
        self.assertIn('native diagnostics', (folder / 'core.log').read_text())

    def test_log_start_failure_reaps_core_and_cli_workers(self):
        for module, task in ((core, []), (runner, {'tasks': []})):
            with self.subTest(module=module.__name__):
                process = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'],
                                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                try:
                    with patch.object(module.subprocess, 'Popen', return_value=process), \
                         patch.object(module.ProcessLog, 'attach', side_effect=RuntimeError('fixture log startup')):
                        execute = core.execute_core if module is core else runner.execute
                        with self.assertRaisesRegex(RuntimeError, 'fixture log startup'):
                            execute(self.settings, task, self.root / module.__name__, timeout=1)
                    self.assertIsNotNone(process.poll())
                finally:
                    if process.poll() is None:
                        process.kill()
                    process.wait(5)
                    process.stdout.close()

    def test_core_log_start_failure_kills_a_worker_that_ignores_termination(self):
        process = Mock(stdout=io.BytesIO())
        process.poll.return_value = None
        process.wait.side_effect = [subprocess.TimeoutExpired('fixture', 10), 0]
        failure = KeyboardInterrupt()
        with patch.object(core.subprocess, 'Popen', return_value=process), \
             patch.object(core.ProcessLog, 'attach', side_effect=failure):
            with self.assertRaises(KeyboardInterrupt) as raised:
                core.execute_core(self.settings, [], self.root / 'native', timeout=1)
        self.assertIs(raised.exception, failure)
        process.terminate.assert_called_once()
        process.kill.assert_called_once()
        self.assertEqual(process.wait.call_count, 2)

    def test_parent_recovers_completion_after_non_object_event(self):
        folder = self.root / 'native'
        folder.mkdir()
        complete = {'message': 20003, 'body': {'what': 'DepotInfo', 'details': {'done': True}}}
        (folder / 'events.jsonl').write_text('[]\n' + json.dumps(complete) + '\n')
        result = core._read_execution(folder)
        self.assertEqual(result['events'], [complete])
        self.assertEqual(result['completion_events'], [complete])
        self.assertTrue(result['events_truncated'])

    def test_parent_keeps_valid_completion_events_with_optional_body_fields(self):
        folder = self.root / 'native'
        folder.mkdir()
        events = [{'message': 0}, {'message': 1, 'body': {}}, {'body': {'what': 'RoguelikeCombatEnd'}}]
        (folder / 'native-result.json').write_text(json.dumps({'executor': 'completed', 'event_count': len(events)}))
        (folder / 'events.jsonl').write_text('\n'.join(map(json.dumps, events)) + '\n', encoding='utf-8-sig')
        result = core._read_execution(folder)
        self.assertEqual(result['events'], events)
        self.assertEqual(result['completion_events'], events)
        self.assertFalse(result['events_truncated'])

    def test_parent_skips_malformed_shapes_and_reads_later_segments(self):
        folder = self.root / 'native'
        folder.mkdir()
        first = {'message': 20003, 'body': {'what': 'OperProgressDetail'}}
        last = {'message': 20003, 'body': {'what': 'DepotInfo', 'details': {'done': True}}}
        malformed = [None, True, 7, 'invalid', [], {'body': None}, {'body': []}, {'body': 'invalid'}]
        malformed += [{'body': {'details': value}} for value in (None, [], 'invalid', 7, False)]
        for event in malformed:
            for durable in (False, True):
                with self.subTest(event=event, durable=durable):
                    payload = {'executor': 'completed', 'event_count': 3}
                    if durable:
                        payload['completion_events'] = [first, last]
                    (folder / 'native-result.json').write_text(json.dumps(payload))
                    (folder / 'events.1.jsonl').write_text(json.dumps(event) + '\n' + json.dumps(first) + '\n')
                    (folder / 'events.jsonl').write_text(json.dumps(last) + '\n')
                    result = core._read_execution(folder)
                    self.assertEqual(result['events'], [first, last])
                    self.assertEqual(result['completion_events'], [first, last])
                    self.assertTrue(result['events_truncated'])

    def test_native_api_callback_contract_and_touch_mode(self):
        folder = self.root / 'native'
        library = self.root / 'lib'
        library.mkdir()
        (library / 'MaaCore.dll').touch()
        api = Mock()
        api.AsstCreateEx.return_value = 1
        api.AsstAppendTask.return_value = 1
        api.AsstRunning.return_value = False
        def start(handle):
            callback = api.AsstCreateEx.call_args.args[0]
            callback(3, b'{"finished_tasks":[1]}', None)
            return True
        api.AsstStart.side_effect = start
        api.AsstGetVersion.return_value = b'fixture'
        settings = Mock(data=self.root, adb=self.root / 'adb', device='device')
        settings.profile_content.return_value = {'connection': {'config': 'General'},
                                                 'instance_options': {'touch_mode': 'MaaTouch'}}
        with patch.object(native_core, 'option', return_value=library), patch.object(native_core.ctypes, 'WinDLL', return_value=api):
            result = native_core.execute_native(settings, [{'type': 'OperBox', 'params': {}}], folder, 1)
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual(api.AsstSetInstanceOption.call_args.args[2], b'maatouch')

    def test_sync_updates_summary_and_preserves_manual_facts_and_plan(self):
        target = account.account_folder('current')
        target.mkdir(parents=True)
        original = {'id': 'a', 'name': '芬', 'own': True, 'elite': 2, 'level': 30, 'rarity': 3,
                    'skill_level': 7, 'masteries': [0, 0, 0], 'modules': {'X': 1}}
        (target / 'roster.json').write_text(json.dumps({'operators': [original]}))
        (target / 'raising-plan.md').write_text('# P0-P3 manual plan')
        roster.CATALOG.write_text(json.dumps({'source': 'fixture', 'retrieved_at': 'now', 'operators': {}}))
        operator_event = {'body': {'what': 'OperBoxInfo', 'details': {'done': True,
                          'own_opers': [{**original, 'level': 40}], 'all_opers': []}}}
        depot_event = {'body': {'what': 'DepotInfo', 'details': {'done': True, 'data': '{"4001":42}'}}}
        execution = {'executor': 'completed', 'events': [], 'completion_events': [operator_event, depot_event]}
        with patch.object(account, 'device_lock', return_value=nullcontext()), \
             patch('maa_agent.device.vision.Vision') as vision, patch.object(account, 'execute_core', return_value=execution):
            vision.return_value.home.return_value = {'state': 'home'}
            result = account.sync_account(self.settings)
        self.assertEqual(result['owned'], 1)
        updated = json.loads((target / 'roster.json').read_text(encoding='utf-8'))['operators'][0]
        self.assertEqual(updated['level'], 40)
        self.assertEqual(updated['skill_level'], 7)
        self.assertEqual(updated['modules'], {'X': 1})
        summary = (target / 'README.md').read_text(encoding='utf-8')
        self.assertIn('精二 1', summary)
        self.assertIn('物品种类：1', summary)
        self.assertEqual((target / 'raising-plan.md').read_text(), '# P0-P3 manual plan')

    def test_cancelled_parent_prevents_cli_launch(self):
        marker = self.root / 'cancel'
        marker.touch()
        with patch.object(runner.subprocess, 'Popen') as launch, patch('maa_agent.device.vision.ReadOnlyCapture'), \
                self.assertRaises(InterruptedError):
            runner.execute(self.settings, {'tasks': []}, self.root / 'real', cancel_paths=(marker,))
        launch.assert_not_called()

    def test_cancellation_during_cli_setup_closes_window_before_launch(self):
        folder = self.root / 'real'
        def environment():
            (folder / 'cancel').touch()
            return {}
        with patch.object(Settings, 'cli_environment', side_effect=environment), \
                patch.object(runner.subprocess, 'Popen') as launch, self.assertRaises(InterruptedError):
            runner.execute(self.settings, {'tasks': []}, folder)
        launch.assert_not_called()
        self.assertIn('ended_at', json.loads((folder / 'execution-window.json').read_text()))

    def test_running_cli_cancellation_reaps_process_once(self):
        folder = self.root / 'real'
        process = Mock(stdout=io.BytesIO(), returncode=1)
        process.poll.return_value = None
        def launch(*args, **kwargs):
            (folder / 'cancel').touch()
            return process
        with patch.object(runner.subprocess, 'Popen', side_effect=launch), patch('maa_agent.device.vision.ReadOnlyCapture'):
            result = runner.execute(self.settings, {'tasks': []}, folder)
        self.assertEqual(result['executor'], 'cancelled')
        process.terminate.assert_called_once()
        process.wait.assert_called_with()

    def test_executor_captures_output_without_shell_interpolation(self):
        process = Mock(stdout=io.BytesIO(b'run complete\n'), returncode=0)
        process.poll.return_value = 0
        folder = self.root / 'runs/one'
        with patch.object(runner.subprocess, 'Popen', return_value=process) as launch:
            result = runner.execute(self.settings, {'tasks': []}, folder, timeout=1)
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual((folder / 'cli.log').read_text(), 'run complete\n')
        self.assertIsInstance(launch.call_args.args[0], list)

    def test_poll_includes_recent_lines_across_log_segments(self):
        folder = self.root / 'runs/one'
        folder.mkdir(parents=True)
        (folder / 'result.json').write_text('{"executor":"running","context":{},"game_result":"unknown"}')
        (folder / 'cli.100.log').write_text('\n'.join(str(i) for i in range(10)) + '\n')
        (folder / 'cli.log').write_text('10\n11\n')
        with patch.object(runner, 'run_folder', return_value=folder):
            result = runner.poll('abc')
        self.assertEqual(result['recent_events'], [str(i) for i in range(12)])

    def test_recent_logs_handle_rotation_bom_crlf_and_split_utf8_without_a_final_newline(self):
        (self.root / 'cli.9.log').write_bytes('早期\r\n'.encode('utf-8-sig'))
        (self.root / 'cli.10.log').write_bytes('第一行\r\n\r\n第二行'.encode('utf-8-sig'))
        with patch.object(logio, '_TAIL_CHUNK', 4):
            self.assertEqual(logio.recent_log_lines(self.root), ['早期', '第一行', '', '第二行'])
            (self.root / 'cli.log').write_bytes('\n'.join(f'行动 {n}' for n in range(14)).encode())
            self.assertEqual(logio.recent_log_lines(self.root), [f'行动 {n}' for n in range(2, 14)])

    def test_recent_logs_only_read_the_final_chunk_when_it_contains_twelve_lines(self):
        log = io.BytesIO(b'old\n' * 100000 + b'last\n' * 12)
        with patch.object(Path, 'open', return_value=log), patch.object(log, 'read', wraps=log.read) as read:
            self.assertEqual(logio.recent_log_lines(self.root), ['last'] * 12)
        read.assert_called_once_with(logio._TAIL_CHUNK)

    def test_log_tail_limits_each_record_and_the_combined_read_across_segments(self):
        sizes = []

        class MeasuredLog(io.BytesIO):
            def read(self, size=-1):
                sizes.append(size)
                return super().read(size)

        (self.root / 'cli.10.log').touch()
        active = MeasuredLog(b'x' * (logio._TAIL_LINE + 1) + b'\nlatest')
        rotated = MeasuredLog(b'y' * (2 * logio._TAIL_BUDGET) + b'\nprior\n')
        with patch.object(Path, 'open', side_effect=[active, rotated]):
            lines = logio.recent_log_lines(self.root)
        self.assertEqual(lines, [logio._OMITTED, 'prior', logio._OMITTED, 'latest'])
        self.assertEqual(sum(sizes), logio._TAIL_BUDGET)
        self.assertTrue(all(0 < n <= logio._TAIL_CHUNK for n in sizes))

    def test_missing_or_empty_log_has_no_recent_events(self):
        self.assertEqual(logio.recent_log_lines(self.root), [])
        (self.root / 'cli.log').touch()
        self.assertEqual(logio.recent_log_lines(self.root), [])
