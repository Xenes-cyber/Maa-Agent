"""User-visible contracts for legacy scripts, task records and the CLI."""
import io
import json
import sys
from importlib import import_module
from unittest.mock import patch

from maa_agent import cli
from maa_agent.execution import runner
from regression_helpers import IsolatedTest


class CompatibilityTests(IsolatedTest):
    def test_legacy_imports_share_module_state(self):
        groups = {
            'accounts': 'account currency daily guard leveling roster training',
            'artifacts': 'diagnostics',
            'battle': 'battle_exit copilot farming formation intel navigation workflow',
            'device': 'labels state ui ui_session ui_worker vision',
            'execution': 'cancellation core logio runner runs',
            'managed': 'boss_override daemon progress reclamation recovery roguelike roguelike_safety',
            'operations': 'doctor policy resources',
        }
        aliases = {name: f'{group}.{name}' for group, names in groups.items() for name in names.split()}
        aliases['storage'] = 'artifacts.retention'
        for old, current in aliases.items():
            with self.subTest(old=old):
                self.assertIs(import_module(f'maa_agent.{old}'), import_module(f'maa_agent.{current}'))

    def invoke(self, *args):
        output = io.StringIO()
        with patch.object(sys, 'argv', ['maa-agent', *args]), patch.object(sys, 'stdout', output):
            try:
                cli.main()
            except SystemExit as error:
                return error.code, json.loads(output.getvalue())
        return 0, json.loads(output.getvalue())

    def test_legacy_failure_is_queryable_until_a_current_record_takes_precedence(self):
        self.replace(runner, 'RUNTIME', self.root / '.runtime')
        self.replace(runner, 'RUNS', self.root / 'data' / 'runs')
        legacy = runner.RUNTIME / 'runs' / 'abc'
        self.save(legacy / 'request.json', {'context': {'kind': 'copilot'}})
        self.save(legacy / 'result.json', {'executor': 'failed', 'game_result': 'unknown'})
        status, result = self.invoke('poll', 'abc')
        self.assertEqual((status, result['executor'], result['game_result']), (0, 'failed', 'unknown'))
        self.assertEqual(result['handoff']['context'], {'kind': 'copilot'})
        self.assertNotIn('error_code', result)
        self.save(runner.RUNS / 'abc' / 'request.json', {'context': {}})
        self.save(runner.RUNS / 'abc' / 'result.json', {'executor': 'running'})
        self.assertEqual(self.invoke('poll', 'abc')[1]['executor'], 'running')
        self.assertEqual(self.invoke('cancel', 'abc'), (0, {
            'executor': 'cancellation_requested', 'game_stopped': False, 'next': 'poll_then_observe',
        }))
        self.assertTrue((runner.RUNS / 'abc' / 'cancel').is_file())
        self.assertFalse((legacy / 'cancel').exists())

    def test_read_only_observation_keeps_output_modes_and_never_takes_control(self):
        raw = {'state': 'home', 'words': ['首页'], 'nested': [{'matches': {}, 'value': 0, 'recognized_text': '首页'}]}
        with patch.object(cli.Settings, 'load', return_value=self.settings), patch.object(cli, 'device_lock') as lock, \
                patch('maa_agent.device.vision.Vision') as vision:
            vision.return_value.observe.return_value = raw
            self.assertEqual(self.invoke('observe', '--no-save'), (0, {'state': 'home', 'nested': [{'value': 0}]}))
            vision.assert_called_once_with(self.settings, readonly=True)
            vision.return_value.observe.assert_called_once_with(save=False)
            self.assertEqual(self.invoke('observe', '--full'), (0, raw))
            lock.assert_not_called()

    def test_unknown_run_returns_structured_error_without_creating_a_cancel_marker(self):
        self.replace(runner, 'RUNTIME', self.root / '.runtime')
        self.replace(runner, 'RUNS', self.root / 'runs')
        self.assertEqual(self.invoke('cancel', 'abc'), (2, {
            'error': 'Unknown run', 'error_code': 'bad_arguments', 'next': 'inspect_evidence',
        }))
        self.assertFalse(runner.RUNS.exists())
