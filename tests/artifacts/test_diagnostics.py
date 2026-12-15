import io
import json
import tempfile
import unittest
from contextlib import nullcontext, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from maa_agent.artifacts import diagnostics
from maa_agent.device import vision as device_vision
from maa_agent.execution import runner
from maa_agent.operations import doctor

from maa_agent import cli


class DiagnosticsTests(unittest.TestCase):
    def test_poll_observe_uses_saved_request_goal_and_normalized_context(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / 'request.json').write_text('{"context":{"expected_kills":80}}')
            for fields, expected in (({}, 'full_clear'), ({'context': None}, 'full_clear'),
                                     ({'context': ['bad']}, 'partial_clear')):
                (folder / 'result.json').write_text(json.dumps({'executor': 'failed', **fields}))
                output = io.StringIO()
                with patch('sys.argv', ['maa-agent', 'poll', 'abc', '--observe']), redirect_stdout(output), \
                        patch.object(runner, 'run_folder', return_value=folder), patch.object(cli.Settings, 'load'), \
                        patch.object(device_vision, 'Vision') as vision:
                    vision.return_value.observe.return_value = {'state': 'battle_report', 'kills': 80, 'leaks': 0}
                    cli.main()
                result = json.loads(output.getvalue())
                self.assertEqual(result['current_observation']['outcome'], expected)
                self.assertEqual(result['executor'], 'failed')
                self.assertTrue(vision.call_args.kwargs['readonly'])

    def test_why_keeps_later_process_steps_after_malformed_events(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            rows = [{'message': 20001, 'body': None}, {'observed_at': 42, 'message': 20001,
                    'body': {'class': 'ProcessTask', 'details': ['bad']}},
                    {'message': 20001, 'body': {'subtask': 'ProcessTask', 'details': {
                        'task': 'RA1-FinishConstruction', 'result': {'text': '完成建设'}}}}]
            (folder / 'events.jsonl').write_text('\n'.join(json.dumps(row) for row in rows))
            result = diagnostics.explain(log_dir=folder)
            self.assertEqual(result['facts']['last_match']['task'], 'RA1-FinishConstruction')
            self.assertEqual(result['totals']['steps'], 1)
            self.assertTrue(result['truncated'])

    def test_equal_timestamps_preserve_step_order_and_limits_only_trim_reported_lists(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'events.jsonl'
            tasks = ['LoadingMap', 'LoadingMap', 'Enter', 'LoadingMap']
            rows = [{'observed_at': '2026-12-10T12:00:00Z', 'message': 20001, 'body': {
                'subtask': 'ProcessTask', 'details': {'task': name, 'result': {'text': str(index)}},
            }} for index, name in enumerate(tasks)]
            path.write_text('\n'.join(json.dumps(row) for row in rows), encoding='utf-8-sig')
            result = diagnostics.explain(log_dir=path.parent, limit=2)
        self.assertEqual(result['totals']['steps'], 4)
        self.assertEqual([step['task'] for step in result['facts']['steps']], tasks[-2:])
        self.assertEqual([wait['count'] for wait in result['facts']['waits']], [2, 1])
        self.assertEqual(result['facts']['last_match']['matched'], '3')
        self.assertTrue(result['truncated'])

    def test_frame_review_checks_only_returned_images(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            frames = [{'path': str(folder / f'{i}.png'), 'elapsed_seconds': i} for i in range(100)]
            (folder / 'frames.json').write_text(json.dumps({'frames': frames}))
            (folder / '50.png').touch()
            visited = []
            original = Path.is_file
            def is_file(path):
                if path.suffix == '.png':
                    visited.append(path.name)
                return original(path)
            with patch.object(runner, 'run_folder', return_value=folder), patch.object(Path, 'is_file', is_file):
                result = diagnostics.review_frames('abc', since=10, until=90, limit=3)
            self.assertEqual(result['frames_total'], 81)
            self.assertEqual(visited, ['10.png', '50.png', '90.png'])
            self.assertEqual([row['screenshot_available'] for row in result['frames']], [False, True, False])

    def test_doctor_observe_uses_read_only_observer(self):
        observation = {'state': 'in_battle', 'screenshot': 'capture.png'}
        settings = doctor.Settings(Path('maa'), Path('data'), Path('adb'), 'test-device', resources=Path('data/resource'))
        with patch.object(doctor.Settings, 'load', return_value=settings), \
             patch.object(Path, 'is_file', return_value=True), \
             patch.object(doctor.subprocess, 'run') as run, \
             patch.dict('sys.modules', {'maa.library': Mock(Library=Mock(version=Mock(return_value='5.14.3')))}), \
             patch.object(doctor.importlib.metadata, 'version', return_value='11.0'), \
             patch.object(device_vision, 'Vision') as vision:
            run.return_value.returncode = 0
            run.return_value.stdout = 'device'
            vision.return_value.observe.return_value = observation
            vision.return_value.last_image.max.return_value = 192
            result = doctor.diagnose(observe=True)
        self.assertTrue(result['ok'])
        self.assertEqual(result['checks'][-1]['detail'], observation)
        vision.return_value.observe.assert_called_once_with()
        vision.return_value.home.assert_not_called()

    def test_direct_numpy_dependency_is_checked_even_if_configuration_fails(self):
        import tomllib
        project = tomllib.loads((Path(__file__).resolve().parents[2] / 'pyproject.toml').read_text('utf8'))
        self.assertIn('numpy>=1.26,<3', project['project']['dependencies'])
        with patch.object(doctor.Settings, 'load', side_effect=ValueError('missing profile')), \
                patch.object(doctor, '_framework_version', return_value='test'), \
                patch('importlib.metadata.version', side_effect=lambda name: {'numpy': '2.0', 'Pillow': '12'}[name]):
            checks = {c['name']: c for c in doctor.diagnose()['checks']}
        self.assertEqual(checks['numpy']['detail'], '2.0')

    def test_doctor_cli_continues_checks_after_configuration_failure(self):
        output = io.StringIO()
        with patch.object(doctor.Settings, 'load', side_effect=ValueError('missing profile')), \
             patch.dict('sys.modules', {'maa.library': Mock(Library=Mock(version=Mock(return_value='5.14.3')))}), \
             patch.object(doctor.importlib.metadata, 'version', side_effect=ValueError('missing package')), \
             patch('sys.argv', ['maa-agent', 'doctor', '--observe']), \
             patch.object(device_vision, 'Vision') as vision, redirect_stdout(output):
            with self.assertRaises(SystemExit) as stopped:
                cli.main()
        self.assertEqual(stopped.exception.code, 1)
        result = json.loads(output.getvalue())
        failed = {item['name'] for item in result['checks'] if item['status'] == 'failed'}
        self.assertEqual(failed, {'configuration', 'pillow', 'numpy'})
        self.assertTrue(all(item.get('fix') for item in result['checks'] if item['status'] == 'failed'))
        self.assertEqual(result['checks'][-1]['status'], 'skipped')
        vision.assert_not_called()

    def test_poll_old_run_recovers_context_without_rewriting_result(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            stored = {'run_id': 'abc', 'executor': 'cancelled', 'game_result': 'unknown'}
            (folder / 'result.json').write_text(json.dumps(stored), encoding='utf-8')
            context = {'parent': 'def', 'expected_stage': 'JT8-3'}
            (folder / 'request.json').write_text(json.dumps({'context': context}), encoding='utf-8')
            (folder / 'cli.log').write_text('\n'.join(str(i) for i in range(20)), encoding='utf-8')
            with patch.object(runner, 'run_folder', return_value=folder):
                result = runner.poll('abc')
            self.assertEqual(result['handoff']['context'], context)
            self.assertEqual(result['handoff']['next'], 'observe_or_verify')
            self.assertEqual(result['recent_events'], [str(i) for i in range(8, 20)])
            self.assertEqual(json.loads((folder / 'result.json').read_text()), stored)
            (folder / 'request.json').write_text('broken', encoding='utf-8')
            with patch.object(runner, 'run_folder', return_value=folder):
                self.assertTrue(runner.poll('abc')['handoff']['warnings'])

    def test_worker_retains_last_observation_when_later_capture_fails(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            source = folder / 'copilot.json'
            source.write_text(json.dumps({'stage_name': 'map', 'actions': [{'type': 'SkillDaemon'}]}), encoding='utf-8')
            request = {'context': {'kind': 'copilot', 'expected_stage': 'JT8-3'},
                       'task': cli.copilot_request(source)[0], 'timeout': 30}
            (folder / 'request.json').write_text(json.dumps(request), encoding='utf-8')
            before = {'state': 'stage_ready', 'stage_text': ['JT8-3']}
            transition = {'state': 'unknown', 'screenshot': 'transition.png', 'observed_at': 'saved-time'}
            with patch.object(runner, 'run_folder', return_value=folder), \
                 patch.object(runner.Settings, 'load'), \
                 patch.object(runner, 'device_lock', return_value=nullcontext()), \
                 patch('maa_agent.battle.copilot.metadata', return_value=[{'code': 'JT8-3', 'stageId': 'map'}]), \
                 patch.object(device_vision, 'Vision') as vision, \
                 patch.object(runner, 'execute', return_value={'executor': 'completed'}), \
                 patch.object(runner.time, 'sleep'):
                vision.return_value.observe.side_effect = [before, transition, RuntimeError('disconnected')]
                runner.worker('abc')
                result = runner.poll('abc')
            self.assertEqual(result['executor'], 'error')
            self.assertEqual(result['game_result'], 'unknown')
            self.assertEqual(result['after'], transition)
            self.assertEqual(result['handoff']['last_observation']['phase'], 'after')
            self.assertEqual(result['handoff']['evidence']['screenshot'], 'transition.png')
