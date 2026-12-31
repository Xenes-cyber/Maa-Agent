"""User-visible contracts for saved task records and the CLI."""
from unittest.mock import patch

from maa_agent.device.state import interpret, verdict
from maa_agent.execution import runner

from maa_agent import __version__, cli
from tests.regression_helpers import CliTest, word


class CompatibilityTests(CliTest):
    def test_top_level_version_does_not_require_a_command_or_device(self):
        with patch.object(cli.Settings, 'load') as load, patch('maa_agent.commands.dispatch') as dispatch:
            for option in ('--version', '-V'):
                code, output = self.invoke_raw(option)
                self.assertEqual((code, output.strip()), (0, f'maa-agent {__version__}'))
            load.assert_not_called()
            dispatch.assert_not_called()

    def test_zero_star_loss_fails_a_sync_run_but_succeeds_as_a_query(self):
        page = interpret([word('行动结束')], {'stars_0': True})
        with patch.object(cli.Settings, 'load', return_value=self.settings), \
                patch('maa_agent.device.vision.Vision') as vision:
            vision.return_value.observe.return_value = page
            for command in ('observe', 'verify'):
                status, result = self.invoke(command, '--no-save')
                self.assertEqual((status, result['state'], result['stars'], result['outcome']),
                                 (0, 'settlement', 0, 'failed'))
        completed = {'executor': 'completed', 'exit_code': 0, 'after': page, 'game_result': verdict(page)}
        with patch.object(cli, 'copilot_request', return_value=({}, 'main_01-07')), \
                patch.object(cli, 'start_job', return_value=completed):
            status, result = self.invoke('run-copilot', 'plan.json', '--expected-stage', '1-7', '--sync')
        self.assertEqual((status, result['game_result'], result['error_code']), (1, 'failed', 'execution_failed'))
        self.assertEqual(result['exit_code'], 0)  # The native process completed normally.

    def test_workers_do_not_append_cli_output(self):
        workers = {
            '_core-worker': 'maa_agent.execution.core.core_worker',
            '_core-session': 'maa_agent.execution.core.core_session_worker',
            '_ui-worker': 'maa_agent.device.ui_worker.worker',
            '_daemon-worker': 'maa_agent.managed.daemon.worker',
        }
        for command, target in workers.items():
            with self.subTest(command=command), patch(target, return_value={'executor': 'failed'}) as worker:
                status = 1 if command == '_daemon-worker' else 0
                self.assertEqual(self.invoke_raw(command, str(self.root)), (status, ''))
                worker.assert_called_once_with(str(self.root))

    def test_ui_session_owns_stdout_and_preserves_its_exit_code(self):
        def session(*args, **kwargs):
            print('{"closed": true}')
            return {'executor': 'error', 'exit_code': 3}

        with patch.object(cli.Settings, 'load', return_value=self.settings), \
                patch('maa_agent.device.ui_session.session', side_effect=session):
            self.assertEqual(self.invoke_raw('ui', 'session'), (3, '{"closed": true}\n'))

    def test_resume_uses_parent_stage_and_rejects_non_battle_input_before_submission(self):
        self.replace(runner, 'RUNTIME', self.root / '.runtime')
        self.replace(runner, 'RUNS', self.root / 'runs')
        parent = {'kind': 'copilot', 'stage_id': 'main_01-07', 'expected_stage': '1-7'}
        self.save(runner.RUNS / 'abc' / 'request.json', {'context': parent})
        path = self.save(self.root / 'actions.json', [{'type': 'Click'}])
        args = ('resume', '--parent', 'abc', '--actions', str(path))
        with patch.object(cli, 'start_job', return_value={'executor': 'queued'}) as start:
            self.assertEqual(self.invoke(*args)[0], 2)
            start.assert_not_called()
            actions = [{'type': 'Skill', 'name': '测试'}]
            self.save(path, actions)
            self.assertEqual(self.invoke(*args), (0, {'executor': 'queued'}))
            task, context, timeout = start.call_args.args
            self.assertEqual(context, {**parent, 'kind': 'resume', 'parent': 'abc'})
            self.assertEqual(timeout, 1200)
            self.assertEqual([step['params']['details'] for step in task['tasks']],
                             [{'stage_name': parent['stage_id']}, {'actions': actions}])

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
