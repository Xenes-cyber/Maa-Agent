from subprocess import TimeoutExpired
from unittest.mock import patch

from maa_agent.battle import copilot
from maa_agent.device.vision import wait

from maa_agent import errors
from tests.regression_helpers import CliTest


class ErrorContractTests(CliTest):
    def test_missing_input_name_cannot_change_the_failure_category(self):
        for name in ('missing.json', 'device_busy.json', 'configuration.json'):
            status, output = self.invoke('copilot', 'lint', self.root / name)
            self.assertEqual((status, output['error_code']), (2, 'not_found'))
        self.assertEqual(errors.error_code(PermissionError('access denied')), ('environment', 5))
        self.assertEqual(errors.error_code(ValueError('ADB not found: adb.exe')), ('environment', 5))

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
