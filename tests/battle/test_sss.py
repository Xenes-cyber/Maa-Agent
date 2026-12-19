"""Exercise the SSS command and replay MaaCore callbacks without a device."""
import json
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import call, patch

from maa_agent.artifacts import retention
from maa_agent.battle import sss
from maa_agent.config import Settings, read_json, write_json
from maa_agent.execution import core, runner, runs
from maa_agent.execution.events import retain_completion
from maa_agent.operations.policy import COMMANDS

from tests.regression_helpers import CliTest


def callback(what, **fields):
    return {'message': 20003, 'body': {'taskchain': 'SSSCopilot', 'what': what, **fields}}


class SssTests(CliTest):
    def setUp(self):
        super().setUp()
        self.file = self.save(self.root / '保全作业.json', {'type': 'SSS', 'stage_name': 'LT-1'})
        for module in (sss, runner, runs):
            self.replace(module, 'RUNS', self.root / 'runs')
        self.replace(runs, 'RUNTIME', self.root / 'runtime')
        self.load = self.stack.enter_context(patch.object(Settings, 'load', return_value=self.settings))
        self.lock = self.stack.enter_context(patch.object(sss, 'device_lock', return_value=nullcontext()))
        self.scope = self.stack.enter_context(patch.object(sss, 'retention_scope', return_value=nullcontext()))
        self.stack.enter_context(patch.object(retention, 'retention_checkpoint'))
        self.stack.enter_context(patch('maa_agent.accounts.guard.assert_clear'))
        self.vision = self.stack.enter_context(patch('maa_agent.device.vision.Vision'))
        self.observe = self.vision.return_value.observe
        self.observe.return_value = {'state': 'navigable_page'}
        self.execute = self.stack.enter_context(patch.object(sss, 'execute_core'))

    def test_strategy_fields_bom_and_resolved_filename(self):
        for key in ('stage_name', 'opers', 'equipment', 'actions', 'type', 'stages'):
            with self.subTest(key=key):
                self.file.write_text(json.dumps({key: []}), encoding='utf-8-sig')
                self.assertEqual(sss.validate_sss(str(self.file)), self.file.resolve())
                self.assertEqual(sss.sss_parameters(self.file), {'filename': str(self.file.resolve()), 'loop_times': 1})

    def test_invalid_or_unreadable_file_stops_before_lock(self):
        for path in (self.root, self.root / 'missing.json'):
            with self.subTest(path=path), self.assertRaises(FileNotFoundError):
                sss.run_sss(self.settings, path)
        with patch.object(sss, 'read_json', side_effect=PermissionError('denied')), self.assertRaises(PermissionError):
            sss.run_sss(self.settings, self.file)
        for text in ('{', '[]', 'null', '"SSS"', '{}', '{"note": "missing strategy"}'):
            self.file.write_text(text, encoding='utf-8')
            with self.subTest(text=text), self.assertRaises(ValueError):
                sss.run_sss(self.settings, self.file)
        self.lock.assert_not_called()
        self.vision.assert_not_called()
        self.execute.assert_not_called()

    def test_counts_and_timeouts_require_positive_integers_before_device_access(self):
        for field in ('loop_times', 'timeout'):
            for value in (0, -1, True, False, 1.5, '2'):
                with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, field):
                    sss.run_sss(self.settings, self.file, **{field: value})
            for value in ('0', '-1', '1.5', 'many'):
                with self.subTest(field=field, cli=value):
                    status, result = self.invoke('sss', self.file, '--' + field.replace('_', '-'), value)
                    self.assertEqual((status, result['error_code']), (2, 'bad_arguments'))
        self.load.assert_not_called()
        self.lock.assert_not_called()
        self.execute.assert_not_called()

    def test_native_dispatch_receipts_and_run_queries(self):
        def replay(settings, tasks, folder, timeout):
            active = runs.list_runs(kind='sss', active=True)['runs']
            self.assertEqual([row['run_id'] for row in active], [folder.name])
            self.assertEqual(runner.poll(folder.name)['before']['state'], 'navigable_page')
            events = [callback('SSSStage', details={'stage': 'LT-1'}), callback('SSSGamePass'),
                      callback('SSSStage', details={'stage': 'LT-6'}), callback('SSSGamePass'),
                      {'message': 10002, 'body': {'taskchain': 'SSSCopilot'}}]
            (folder / 'events.jsonl').write_text(''.join(json.dumps(e) + '\n' for e in events), encoding='utf-8')
            native = {'executor': 'completed', 'core_version': 'fixture', 'events': events}
            retain_completion(native)
            write_json(folder / 'native-result.json', native)
            return core._read_execution(folder)

        self.execute.side_effect = replay
        self.observe.side_effect = [{'state': 'navigable_page'}, {'state': 'home'}]
        status, result = self.invoke('sss', self.file, '--loop-times', 2, '--timeout', 600)
        self.assertEqual(status, 0, result)
        folder = Path(result['evidence_dir'])
        self.assertEqual(folder, self.root / 'runs' / result['run_id'])
        tasks = [{'type': 'SSSCopilot', 'params': {'filename': str(self.file.resolve()), 'loop_times': 2}}]
        self.lock.assert_called_once_with(self.settings)
        self.scope.assert_called_once_with(self.settings.data / 'debug')
        self.vision.assert_called_once_with(self.settings, readonly=True)
        self.execute.assert_called_once_with(self.settings, tasks, folder, 600)
        self.assertEqual(self.observe.call_args_list, [call(evidence_dir=folder, name=key) for key in ('before', 'after')])
        for key in ('before', 'after'):
            self.assertEqual(read_json(folder / f'{key}.json'), result[key])
        saved_request = read_json(folder / 'request.json')
        self.assertEqual({k: v for k, v in saved_request.items() if k != 'owner'},
                         {'context': result['context'], 'tasks': tasks, 'timeout': 600})
        self.assertIsInstance(saved_request['owner']['pid'], int)
        self.assertEqual(read_json(folder / 'result.json'), result)
        self.assertEqual((result['executor'], result['game_result'], result['core_version']), ('completed', 'full_clear', 'fixture'))
        self.assertEqual(result['progress'], {'requested_runs': 2, 'completed_runs': 2, 'cleared_runs': 2,
                                              'last_stage': 'LT-6', 'task_completed': True})
        self.assertEqual(self.invoke('poll', folder.name)[1]['handoff']['context']['kind'], 'sss')
        self.assertEqual(self.invoke('why', folder.name)[1]['totals']['taskchains'], 1)
        self.assertIn(('sss',), COMMANDS['prompt'])
        self.assertNotIn(('sss',), COMMANDS['allow'])

    def test_chain_completion_alone_leaves_game_outcome_unknown(self):
        self.execute.return_value = {'executor': 'completed', 'completion_events': [
            {'message': 10002, 'body': {'taskchain': 'SSSCopilot'}}]}
        status, result = self.invoke('sss', self.file)
        self.assertEqual(status, 0, result)
        self.assertEqual(self.execute.call_args.args[1][0]['params']['loop_times'], 1)
        self.assertEqual(self.execute.call_args.args[3], 3600)
        self.assertEqual(result['game_result'], 'unknown')
        self.assertEqual(result['progress']['cleared_runs'], 0)

    def test_early_settlements_and_truncated_history_are_distinct_from_clears(self):
        stopped = callback('SSSSettlement', why='retry limit')
        for outcomes, game_result in (([stopped, stopped], 'failed'), ([stopped, callback('SSSGamePass')], 'partial_clear'),
                                      ([stopped], 'unknown')):
            with self.subTest(outcomes=outcomes):
                self.execute.return_value = {'executor': 'completed', 'events': outcomes, 'events_truncated': len(outcomes) < 2}
                result = sss.run_sss(self.settings, self.file, 2)
                self.assertEqual(result['game_result'], game_result)
                self.assertEqual(result['progress']['last_settlement_reason'], 'retry limit')
                self.assertEqual(result['progress'].get('events_truncated', False), len(outcomes) < 2)

    def test_cancel_before_connection_or_during_observation_skips_native_execution(self):
        folder = self.root / 'cancelled'
        folder.mkdir()
        (folder / 'cancel').touch()
        result = sss.run_sss(self.settings, self.file, folder=folder)
        self.assertEqual(result['executor'], 'cancelled')
        self.vision.assert_not_called()

        def stop(evidence_dir, name):
            runner.request_cancel(evidence_dir)
            return {'state': 'navigable_page'}

        self.observe.side_effect = stop
        result = sss.run_sss(self.settings, self.file)
        self.assertEqual(result['executor'], 'cancelled')
        self.assertFalse(result['game_stopped'])
        self.assertEqual(runner.poll(result['run_id'])['executor'], 'cancelled')
        self.execute.assert_not_called()

    def test_native_error_and_evidence_survive_in_the_task_record(self):
        self.execute.return_value = {'executor': 'error', 'error': 'resource load failed', 'error_code': 'environment',
                                     'evidence': {'status': 'captured'}}
        status, result = self.invoke('sss', self.file)
        self.assertEqual((status, result['error_code']), (5, 'environment'))
        self.assertEqual(result['after']['state'], 'navigable_page')
        self.assertEqual(runner.poll(result['run_id'])['evidence'], {'status': 'captured'})

    def test_after_capture_failure_preserves_native_timeout(self):
        self.execute.return_value = {'executor': 'timed_out'}
        self.observe.side_effect = [{'state': 'navigable_page'}, OSError('capture failed')]
        result = sss.run_sss(self.settings, self.file)
        self.assertEqual(result['executor'], 'timed_out')
        self.assertEqual(result['error'], 'capture failed')
        self.assertEqual(read_json(Path(result['evidence_dir']) / 'result.json'), result)
