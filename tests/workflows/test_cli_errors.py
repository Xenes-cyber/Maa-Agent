from subprocess import TimeoutExpired
from unittest.mock import patch

from maa_agent.battle import copilot
from maa_agent.device.vision import wait

from maa_agent import errors
from tests.regression_helpers import CliTest


class ErrorContractTests(CliTest):
    def test_invalid_ui_action_lists_valid_actions_and_read_only_alternatives(self):
        with patch('maa_agent.config.Settings.load') as load:
            for action in ('status', 'observe', 'tap'):
                with self.subTest(action=action):
                    status, result = self.invoke('ui', action)
                    self.assertEqual((status, result['error_code'], result['next']), (2, 'bad_arguments', 'check_command_help'))
                    for hint in ('maa-agent observe --no-save', 'maa-agent ui shot', 'shot', 'clickword', 'click',
                                 'swipe', 'batch', 'session'):
                        self.assertIn(hint, result['error'])
            load.assert_not_called()

    def test_ui_guidance_stays_local_and_valid_actions_keep_their_arguments(self):
        from maa_agent.cli import _parser
        parser = _parser()
        for action in ('shot', 'clickword', 'click', 'swipe', 'batch', 'session'):
            with self.subTest(action=action):
                args = parser.parse_args(['ui', action, '--timeout', '12'])
                self.assertEqual((args.command, args.action, args.timeout), ('ui', action, 12))
        status, result = self.invoke('copilot', 'status')
        self.assertEqual((status, result['error_code']), (2, 'bad_arguments'))
        self.assertNotIn('maa-agent ui shot', result['error'])

    def test_missing_input_name_cannot_change_the_failure_category(self):
        for name in ('missing.json', 'device_busy.json', 'configuration.json'):
            status, output = self.invoke('copilot', 'lint', self.root / name)
            self.assertEqual((status, output['error_code']), (2, 'not_found'))
        self.assertEqual(errors.error_code(PermissionError('access denied')), ('environment', 5))
        self.assertEqual(errors.error_code(ValueError('ADB not found: adb.exe')), ('environment', 5))

    def test_only_an_error_identifier_can_select_an_exit_category(self):
        for text in (r'Invalid path C:\configure\not_verified\file.json', 'stage: no_progress',
                     'operator: ADB not found: null', 'Choose a setting for --reconfigure',
                     'upstream name: currency_guard_stopped', 'device_busy.json', 'unknown_page.config'):
            with self.subTest(text=text):
                self.assertEqual(errors.error_code(ValueError(text)), ('bad_arguments', 2))
                self.assertEqual(errors.saved_error_code({'error': text}), 'execution_failed')
        self.assertEqual(errors.error_code(ValueError('stage_not_verified: configuration')), ('intervention_required', 3))
        self.assertEqual(errors.error_code(OSError('device_busy: disk')), ('environment', 5))
        self.assertEqual(errors.error_code(errors.UpstreamFormat('unknown_page')), ('upstream_format', 5))

    def test_persisted_error_category_wins_over_free_text_without_affecting_poll(self):
        from maa_agent.execution import record_task_exception
        result = {'executor': 'running'}
        record_task_exception(result, errors.InterventionRequired('device_busy: copied OCR text'))
        self.assertEqual(result['error_code'], 'intervention_required')
        self.assertEqual(errors.result_exit(result, 'advance-stage'), 3)
        self.assertEqual(errors.result_exit(result, 'poll'), 0)

    def test_domain_exceptions_retain_their_category_without_the_message(self):
        from maa_agent.accounts.materials import cost_list
        from maa_agent.battle.intel import table
        from maa_agent.config import executable
        from maa_agent.execution.ownership import DeviceBusy
        for expected, action in [
                (errors.UpstreamFormat, lambda: cost_list({})),
                (errors.ConfigurationError, lambda: table('stage_table', self.root)),
                (errors.ConfigurationError, lambda: executable(self.root / 'missing.exe', 'ADB'))]:
            with self.assertRaises(expected) as caught:
                action()
            caught.exception.args = ('unknown_page: user-supplied text',)
            self.assertEqual(errors.error_code(caught.exception), (expected.code, expected.exit_status))
        self.assertEqual(errors.error_code(DeviceBusy('other owner')), ('device_busy', 4))

    def test_worker_and_chain_preserve_the_original_category_after_persistence(self):
        from types import SimpleNamespace

        from maa_agent.battle import progress
        from maa_agent.config import read_json
        from maa_agent.execution import runner
        self.replace(runner, 'RUNS', self.root)
        self.save(self.root / 'abc/request.json', {'context': {'kind': 'copilot'}})
        with patch.object(runner.Settings, 'load', side_effect=errors.ConfigurationError('no_progress: copied label')):
            runner.worker('abc')
        result = read_json(self.root / 'abc/result.json')
        self.assertEqual(result['error_code'], 'environment')
        self.assertEqual(self.invoke('poll', 'abc')[1]['error_code'], 'environment')
        plan = SimpleNamespace(stages=[], scope={}, report=lambda: {})
        chain = progress.ChainProgress(self.root, self.root / 'manifest.json', plan, folder=self.root / 'def')
        chain.finish(result)
        self.assertEqual(read_json(chain.folder / 'result.json')['error_code'], 'environment')

    def test_timeouts_and_pending_input_have_different_next_steps(self):
        for error in (TimeoutError('File lock wait exceeded'), TimeoutExpired('worker', 5)):
            self.assertEqual(errors.error_code(error), ('timeout', 1))
        with self.assertRaises(TimeoutError) as exc:
            wait(type('Pending', (), {'done': False})(), seconds=0)
        self.assertEqual(errors.error_code(exc.exception), ('intervention_required', 3))
        self.assertEqual(errors.error_code(TimeoutError('daemon_stop_pending: retained')), ('intervention_required', 3))
        record = {'executor': 'timed_out'}
        self.assertEqual(errors.result_exit(record, 'advance-stage'), 1)
        self.assertEqual(record['error_code'], 'timeout')
        self.assertEqual(errors.result_exit(record, 'poll'), 0)

    def test_both_stage_selectors_require_choice_only_for_multiple_matches(self):
        values = {'one': {'code': 'EX-1'}, 'two': {'code': 'EX-1'}}
        self.save(self.root / 'stage_table.json', {'stages': values})
        with patch('maa_agent.config.Settings.load', return_value=self.settings), \
                patch.object(copilot, 'metadata', return_value=[dict(row, stageId=k) for k, row in values.items()]):
            for command in (('intel', 'stage', 'EX-1', '--game-data', self.root), ('copilot', 'search', 'EX-1')):
                status, output = self.invoke(*command)
                self.assertEqual((status, output['error_code']), (3, 'intervention_required'), output)
        status, output = self.invoke('intel', 'stage', 'EX-2', '--game-data', self.root)
        self.assertEqual((status, output['error_code']), (2, 'not_found'))
