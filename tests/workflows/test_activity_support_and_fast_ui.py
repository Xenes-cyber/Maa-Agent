import io
import json
import sys
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import MagicMock, Mock, call, patch

from maa_agent.accounts import account
from maa_agent.artifacts import retention
from maa_agent.battle import copilot, farming, workflow
from maa_agent.device import ui, ui_worker
from maa_agent.device.state import interpret, verdict
from maa_agent.execution import runner

from maa_agent import cli, errors
from tests.regression_helpers import CliTest, IsolatedTest, chain_settings, word


def proxy_prompt():
    words = [word('行动结束', (48, 168, 312, 94)),
             word('是否将此阵容保存为代理指挥阵容？', (904, 190, 345, 27), score=.971276)]
    return {**interpret(words, {'stars_3': True}), 'words': words}


class CurrentStageFarmTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.replace(farming, 'RUNS', self.root / 'runs')
        self.stack.enter_context(patch.object(farming, 'device_lock', side_effect=lambda settings: nullcontext()))
        self.stack.enter_context(patch.object(farming, 'retention_scope', side_effect=lambda *args: nullcontext()))
        self.stack.enter_context(patch.object(retention, 'retention_checkpoint'))
        self.stack.enter_context(patch('maa_agent.accounts.guard.assert_clear'))
        self.vision = Mock()
        self.vision.home.return_value = {'state': 'home'}
        self.vision.observe.side_effect = [{'state': 'stage_ready', 'stage_text': ['OPERATIONDS-8'], 'auto_deploy_unlocked': None},
                                         {'state': 'stage_ready', 'stage_text': ['DS-8']}]
        self.stack.enter_context(patch('maa_agent.device.vision.Vision', return_value=self.vision))

    def native(self, code='DS-8'):
        return {'executor': 'completed', 'completion_events': [
            {'body': {'what': 'FightTimes', 'details': {'times_finished': 3}}},
            {'body': {'what': 'StageDrops', 'details': {'stage': {'stageCode': code}, 'cur_times': 3, 'stars': 3,
                                                        'stats': [{'itemId': '3001', 'quantity': 3}]}}}]}

    def test_current_activity_uses_empty_native_stage_and_preserves_zero_resources(self):
        with patch.object(farming, 'execute_core', return_value=self.native()) as execute:
            result = farming.fight(self.settings, 'DS-8', 3, series=3, from_current_stage=True)
        self.assertEqual(result['executor'], 'completed', result.get('error'))
        params = execute.call_args.args[1][0]['params']
        self.assertEqual(params['stage'], '')
        for key in ('medicine', 'medicine_expire_days', 'expiring_medicine', 'stone'):
            self.assertEqual(params[key], 0)
        self.assertEqual(result['progress']['completed_times'], 3)
        self.assertEqual(result['context']['expected_stage'], 'DS-8')
        self.vision.home.assert_not_called()

    def test_wrong_current_page_stops_before_native_fight(self):
        self.vision.observe.side_effect = None
        for observation in ({'state': 'home', 'stage_text': ['DS-8']},
                            {'state': 'stage_ready', 'stage_text': ['DS-7']},
                            {'state': 'stage_ready', 'stage_text': ['DS-8'], 'auto_deploy_unlocked': False}):
            self.vision.observe.return_value = observation
            with patch.object(farming, 'execute_core') as execute:
                result = farming.fight(self.settings, 'DS-8', 3, from_current_stage=True)
            self.assertEqual(result['executor'], 'error')
            execute.assert_not_called()

    def test_current_stage_suffix_stops_before_native_fight(self):
        with patch.object(farming, 'execute_core', return_value=self.native()) as execute:
            result = farming.fight(self.settings, 'S-8', 3, from_current_stage=True)
        execute.assert_not_called()
        self.assertIn('current_stage_not_verified', result['error'])

    def test_normal_farming_keeps_its_home_navigation_and_stage_name(self):
        with patch.object(farming, 'execute_core', return_value=self.native('PR-D-1')) as execute:
            result = farming.fight(self.settings, 'PR-D-1', 3)
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual(execute.call_args.args[1][0]['params']['stage'], 'PR-D-1')
        self.vision.home.assert_called_once()

    def test_other_stage_receipts_cannot_satisfy_current_stage_goal(self):
        with patch.object(farming, 'execute_core', return_value=self.native('1-7')):
            result = farming.fight(self.settings, 'DS-8', 3, from_current_stage=True)
        self.assertEqual(result['executor'], 'error')
        self.assertEqual(result['progress']['goal_status'], 'unknown')
        self.assertIn('stage_result_not_verified', result['error'])

    def test_counter_without_stage_receipts_keeps_goal_unverified(self):
        native = {'executor': 'completed', 'completion_events': [self.native()['completion_events'][0]]}
        with patch.object(farming, 'execute_core', return_value=native):
            result = farming.fight(self.settings, 'DS-8', 3, from_current_stage=True)
        self.assertEqual(result['progress']['goal_status'], 'unknown')
        self.assertEqual(result['executor'], 'error')

    def test_a_wrong_receipt_overrides_counters_and_matching_drops_in_both_modes(self):
        self.vision.observe.side_effect = None
        self.vision.observe.return_value = {'state': 'stage_ready', 'stage_text': ['DS-8']}
        for current in (False, True):
            for mixed in (False, True):
                native = self.native('DS-7')
                if mixed:
                    native['completion_events'].append(self.native()['completion_events'][-1])
                with self.subTest(current=current, mixed=mixed), patch.object(farming, 'execute_core', return_value=native):
                    result = farming.fight(self.settings, 'DS-8', 3, drops=['3001=3'], from_current_stage=current)
                    progress = result['progress']
                    self.assertEqual((result['executor'], result['native_executor']), ('error', 'completed'))
                    self.assertEqual((progress['goal_status'], progress['completed_times']), ('unknown', 3))
                    self.assertEqual(progress['settlements_observed'], int(mixed))
                    self.assertIn('DS-7', progress['reason'])
                    self.assertIn('stage_result_not_verified', result['error'])

    def test_ordinary_fight_retains_the_counter_fallback_and_matching_receipts(self):
        for receipt in (None, '', 'ds-8'):
            native = self.native(receipt)
            if receipt is None:
                native['completion_events'].pop()
            with self.subTest(receipt=receipt), patch.object(farming, 'execute_core', return_value=native):
                self.vision.observe.side_effect = None
                self.vision.observe.return_value = {'state': 'stage_ready'}
                result = farming.fight(self.settings, 'DS-8', 3)
                self.assertEqual(result['executor'], 'completed')
                self.assertEqual(result['progress']['goal_status'], 'reached')
                self.assertEqual(result['progress']['settlements_observed'], int(bool(receipt)))

    def test_current_stage_permission_is_an_explicit_boolean(self):
        with self.assertRaises(ValueError):
            farming.fight(self.settings, 'DS-8', 3, from_current_stage='false')


class SupportAndFactsTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.file = self.save(self.root / 'copilot.json', {'stage_name': 'main_01-07', 'opers': [{'name': 'Missing'}],
                                                        'actions': [{'type': 'SkillDaemon'}]})

    def test_support_defaults_off_and_uses_when_needed_only_on_explicit_request(self):
        original = self.file.read_bytes()
        normal = copilot.copilot_request(self.file)[0]
        support = copilot.copilot_request(self.file, borrow_missing=True)[0]
        self.assertEqual(normal['tasks'][0]['params']['support_unit_usage'], 0)
        self.assertEqual(support['tasks'][0]['params']['support_unit_usage'], 1)
        self.assertFalse(support['tasks'][0]['params']['use_sanity_potion'])
        self.assertEqual(self.file.read_bytes(), original)

    def test_support_requires_automatic_formation(self):
        with self.assertRaises(ValueError):
            copilot.copilot_request(self.file, formation=False, borrow_missing=True)
        with self.assertRaises(ValueError):
            copilot.copilot_request(self.file, borrow_missing='false')

    def test_cli_borrow_permission_reaches_executable_task_and_context(self):
        argv = ['maa-agent', 'run-copilot', str(self.file), '--expected-stage', '1-7', '--borrow-missing']
        with patch.object(sys, 'argv', argv), patch.object(sys, 'stdout', io.StringIO()), \
                patch.object(cli, 'start_job', return_value={'executor': 'queued'}) as start:
            cli.main()
        self.assertEqual(start.call_args.args[0]['tasks'][0]['params']['support_unit_usage'], 1)
        self.assertTrue(start.call_args.args[1]['borrow_missing'])

    def test_run_copilot_records_only_explicit_kill_targets(self):
        self.replace(runner, 'RUNS', self.root / 'runs')
        self.replace(runner.Settings, 'load', Mock(return_value=self.settings))
        self.replace(runner, 'device_lock', Mock(return_value=nullcontext()))
        self.replace(runner, 'retention_scope', Mock(return_value=nullcontext()))
        self.replace(retention, 'retention_checkpoint', Mock())
        self.replace(copilot, 'verify_stage_id', Mock(return_value={}))
        self.replace(runner, 'execute', Mock(return_value={'executor': 'completed'}))
        vision = self.stack.enter_context(patch('maa_agent.device.vision.Vision')).return_value
        parser = cli._parser()
        command = ['run-copilot', str(self.file), '--expected-stage', '1-7', '--sync']
        for target in (None, 400, 80):
            options = [] if target is None else ['--expected-kills', str(target)]
            with self.subTest(target=target):
                after = ({'state': 'settlement', 'stars': 3} if target is None else
                         {'state': 'battle_report', 'kills': target, 'leaks': 0})
                vision.observe.side_effect = [{'state': 'stage_ready', 'stage_text': ['1-7']}, after]
                result = cli._run_copilot(parser.parse_args([*command, *options]))
                self.assertEqual(result['game_result'], 'full_clear', result)
                for filename in ('request.json', 'result.json'):
                    path = Path(result['evidence_dir']) / filename
                    context = json.loads(path.read_text('utf8'))['context']
                    if target is None:
                        self.assertNotIn('expected_kills', context)
                    else:
                        self.assertEqual(context['expected_kills'], target)

    def test_worker_and_poll_use_report_default_for_missing_or_null_kill_target(self):
        report = {'state': 'battle_report', 'kills': 400, 'leaks': 0}
        args = cli._parser().parse_args(['poll', 'abc', '--observe'])
        for context in ({}, {'expected_kills': None}, {'expected_kills': 80}):
            expected = 'partial_clear' if context.get('expected_kills') == 80 else 'full_clear'
            with self.subTest(context=context), patch.object(runner, '_observe_after_execution', return_value=report):
                result = {'executor': 'completed'}
                runner._finish_battle(Mock(), self.root, result, context)
                self.assertEqual(result['game_result'], expected)
                with patch.object(cli, 'poll', return_value={'handoff': {'context': context}}), \
                        patch.object(cli.Settings, 'load'), patch('maa_agent.device.vision.Vision') as vision:
                    vision.return_value.observe.return_value = dict(report)
                    observed = cli._entry_command(args)
                    self.assertEqual(observed['current_observation']['outcome'], expected)

    def test_worker_story_hook_keeps_explicit_proxy_permission(self):
        folder = self.root / 'worker'
        task = copilot.copilot_request(self.file)[0]
        self.save(folder / 'request.json', {'task': task, 'timeout': 30, 'context': {
            'kind': 'copilot', 'expected_stage': '1-7', 'stage_id': 'main_01-07',
            'skip_story': True, 'save_auto_deploy': True}})
        current = Mock()
        current.observe.return_value = {'state': 'stage_ready', 'stage_text': ['1-7']}
        with patch.object(runner, 'run_folder', return_value=folder), patch.object(runner.Settings, 'load', return_value=self.settings), \
                patch.object(runner, 'device_lock', side_effect=lambda settings: nullcontext()), \
                patch.object(runner, 'retention_scope', side_effect=lambda *args: nullcontext()), \
                patch.object(retention, 'retention_checkpoint'), patch('maa_agent.device.vision.Vision', return_value=current), \
                patch.object(copilot, 'verify_stage_id', return_value={}), \
                patch.object(runner, 'execute', return_value={'executor': 'completed'}), \
                patch.object(workflow, 'settle', return_value={'state': 'settlement', 'stars': 3}) as settle, \
                patch.object(workflow, 'dismiss_settlement', return_value={'state': 'stage_ready'}):
            runner.worker('a' * 32)
        self.assertTrue(settle.call_args.kwargs['save_auto_deploy'])
        self.assertEqual(json.loads((folder / 'result.json').read_text())['game_result'], 'full_clear')

    def test_proxy_recording_and_support_permission_are_separate_goals(self):
        with patch.object(workflow, 'device_lock', side_effect=AssertionError('device acquired')):
            with self.assertRaises(ValueError):
                workflow.advance_stage(self.settings, '1-7', self.file, borrow_missing=True, save_auto_deploy=True)
            with self.assertRaises(ValueError):
                workflow.advance_stage(self.settings, '1-7', self.file, formation=False, borrow_missing=True)
            with self.assertRaises(ValueError):
                workflow.advance_stage(self.settings, '1-7', self.file, save_auto_deploy='false')

    def test_chain_support_permission_is_forwarded_per_stage(self):
        self.replace(workflow, 'RUNS', self.root / 'runs')
        source = self.save(self.root / 'chain.json', [{'stage': '1-7', 'file': str(self.file), 'borrow_missing': True}])
        result = {'executor': 'completed', 'game_result': 'full_clear', 'evidence_dir': str(self.root / 'stage')}
        with patch.object(workflow, 'device_lock', side_effect=lambda settings: nullcontext()), \
                patch.object(workflow, 'retention_scope', side_effect=lambda *args: nullcontext()), \
                patch('maa_agent.device.vision.Vision'), patch.object(workflow, 'advance_stage', return_value=result) as advance, \
                patch.object(workflow, 'dismiss_settlement'):
            workflow.advance_chain(chain_settings(self.root, {'main_01-07': '1-7'}), source)
        self.assertTrue(advance.call_args.kwargs['borrow_missing'])

    def test_support_permission_reaches_the_native_phase_task(self):
        with patch.object(workflow, 'execute', return_value={'executor': 'completed'}) as execute, \
                patch.object(workflow, 'settle', return_value={'state': 'settlement', 'stars': 3}):
            workflow.run_phase(self.settings, Mock(), {'stage_name': 'fixture', 'actions': [{'type': 'SkillDaemon'}]},
                               self.root / 'phase', 30, True, False, borrow_missing=True)
        self.assertEqual(execute.call_args.args[1]['tasks'][0]['params']['support_unit_usage'], 1)

    def test_inline_facts_keep_file_and_evidence_contracts(self):
        self.replace(account, 'DATA', self.root / 'data')
        target = account.account_folder()
        self.save(target / 'roster.json', {'observed_at': 'fixture', 'operators': [
            {'id': 'target', 'name': 'Target', 'elite': 2, 'level': 60, 'rarity': 6}]})
        evidence = self.root / 'evidence.png'
        evidence.write_bytes(b'fixture')
        account.record_operator('Target', {'skill_level': 7}, evidence)
        source = self.save(self.root / 'facts.json', {'masteries': [1, None, None]})
        account.record_operator('Target', source, evidence)
        result = json.loads((target / 'roster.json').read_text())['operators'][0]
        self.assertEqual(result['skill_level'], 7)
        self.assertEqual(result['masteries'], [1, None, None])
        with self.assertRaises(ValueError):
            account.record_operator('Target', {'level': 60}, self.root / 'missing.png')

    def test_inline_json_cli_is_explicit_and_object_typed(self):
        base = ['maa-agent', 'record-operator', 'Target', '--evidence', 'frame.png', '--facts-json']
        with patch.object(sys, 'argv', [*base, '{"skill_level":7}']), patch.object(sys, 'stdout', io.StringIO()), \
                patch.object(account, 'record_operator', return_value={'status': 'updated'}) as record:
            cli.main()
        self.assertEqual(record.call_args.args[1], {'skill_level': 7})
        with patch.object(sys, 'argv', [*base, '[]']), patch.object(sys, 'stdout', io.StringIO()), self.assertRaises(SystemExit) as raised:
            cli.main()
        self.assertEqual(raised.exception.code, 2)

    def test_facts_file_and_inline_forms_are_mutually_exclusive(self):
        argv = ['maa-agent', 'record-operator', 'Target', '--evidence', 'frame.png',
                '--facts', 'facts.json', '--facts-json', '{"skill_level":7}']
        with patch.object(sys, 'argv', argv), patch.object(sys, 'stdout', io.StringIO()), self.assertRaises(SystemExit) as raised:
            cli.main()
        self.assertEqual(raised.exception.code, 2)

    def test_facts_json_stdin_avoids_native_shell_quote_parsing(self):
        argv = ['maa-agent', 'record-operator', 'Target', '--evidence', 'frame.png', '--facts-json', '-']
        with patch.object(sys, 'argv', argv), patch.object(sys, 'stdout', io.StringIO()), \
                patch.object(sys, 'stdin', io.StringIO('{"skill_level":7}')), \
                patch.object(account, 'record_operator', return_value={'status': 'updated'}) as record:
            cli.main()
        self.assertEqual(record.call_args.args[1], {'skill_level': 7})

    def test_stdin_mode_reports_a_missing_input_stream_as_parameter_error(self):
        argv = ['maa-agent', 'record-operator', 'Target', '--evidence', 'frame.png', '--facts-json', '-']
        with patch.object(sys, 'argv', argv), patch.object(sys, 'stdout', io.StringIO()), \
                patch.object(sys, 'stdin', None), self.assertRaises(SystemExit) as raised:
            cli.main()
        self.assertEqual(raised.exception.code, 2)


class WaitStateTests(CliTest):
    def setUp(self):
        super().setUp()
        self.replace(ui_worker, 'RUNS', self.root / 'runs')
        self.load = self.replace(cli.Settings, 'load', Mock(return_value=self.settings))
        self.replace(ui_worker.Settings, 'resource_root', Mock(return_value=self.root / 'resource'))
        self.replace(ui_worker, 'device_lock', Mock(side_effect=AssertionError('input lock requested')))
        self.replace(ui_worker.leases, 'inherit', Mock(side_effect=AssertionError('input lease requested')))
        self.replace(ui_worker, 'retention_scope', Mock(return_value=nullcontext()))
        self.replace(ui_worker, 'ProcessLog', MagicMock())
        self.stack.enter_context(patch('maa_agent.accounts.guard.assert_clear'))
        self.current = Mock(settings=self.settings)
        self.current.tasker.post_stop.return_value = Mock(done=True, succeeded=True)
        self.vision = self.stack.enter_context(patch('maa_agent.device.vision.Vision', return_value=self.current))
        self.process = self.replace(ui_worker.subprocess, 'Popen', Mock(side_effect=self.run_inline))
        self.clock = 0.
        self.replace(ui.time, 'monotonic', lambda: self.clock)
        self.sleep = self.replace(ui.time, 'sleep', Mock(side_effect=self.advance))

    def advance(self, seconds):
        self.clock += seconds

    def run_inline(self, command, **kwargs):
        self.folder = Path(command[-1])
        ui_worker.worker(self.folder)
        return Mock(poll=Mock(return_value=0))

    def wait_for(self, *args, status=0):
        code, result = self.invoke('ui', 'wait-state', *args)
        self.assertEqual(code, status, result)
        self.assertEqual(result['input_status'], 'not_sent')
        self.process.assert_called_once()
        ui_worker.device_lock.assert_not_called()
        ui_worker.leases.inherit.assert_not_called()
        self.assertEqual(self.current.controller.mock_calls, [])
        self.current.click_match.assert_not_called()
        return result

    def test_immediate_match_is_compact_and_uses_one_readonly_connection(self):
        self.current.observe.return_value = {'state': 'formation', 'words': [word('开始行动')], 'screenshot': None}
        result = self.wait_for('home', 'formation', '--compact')
        self.assertTrue(result['matched'])
        self.assertEqual((result['state'], result['attempts'], result['elapsed_seconds']), ('formation', 1, 0))
        self.assertEqual(result['target_states'], ['home', 'formation'])
        self.assertEqual(result['observation'], {'state': 'formation', 'screenshot': None})
        self.vision.assert_called_once()
        self.assertIs(self.vision.call_args.kwargs['readonly'], True)
        self.current.observe.assert_called_once_with(save=False, detail='state')
        self.current.tasker.post_stop.assert_called_once()
        self.sleep.assert_not_called()
        request = json.loads((self.folder / 'request.json').read_text('utf8'))
        self.assertEqual((request['timeout'], request['interval'], request['save_last']), (15, .5, False))

    def test_black_transition_waits_for_stage_ready_on_the_same_connection(self):
        self.current.observe.side_effect = [{'state': 'unknown'}] * 12 + [{'state': 'stage_ready'}]
        result = self.wait_for('stage_ready', 'navigable_page', '--timeout', '15')
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual((result['state'], result['observation']['state']), ('stage_ready', 'stage_ready'))
        self.assertEqual((result['attempts'], result['elapsed_seconds']), (13, 6))
        self.vision.assert_called_once()
        self.assertEqual(self.current.observe.call_args_list, [call(save=False, detail='state')] * 13)
        self.assertEqual(self.sleep.call_args_list, [call(.5)] * 12)

    def test_timeout_reports_distinct_states_and_limits_the_last_sleep(self):
        self.current.observe.side_effect = [{'state': state} for state in ('unknown', 'settlement', 'unknown')]
        with patch.object(ui, 'save_public_observation') as save:
            result = self.wait_for('home', '--timeout', '1', '--interval', '.4', '--save-last', status=1)
        self.assertFalse(result['matched'])
        self.assertEqual((result['executor'], result['error_code']), ('timed_out', 'timeout'))
        self.assertEqual((result['last_state'], result['seen_states']), ('unknown', ['unknown', 'settlement']))
        self.assertEqual((result['attempts'], result['elapsed_seconds']), (3, 1))
        self.assertAlmostEqual(self.sleep.call_args.args[0], .2)
        save.assert_not_called()

    def test_save_last_masks_uid_on_the_exact_matching_frame(self):
        self.current.observe.side_effect = [{'state': 'unknown'},
                                            {'state': 'home', 'words': [word('UID:12345678', (32, 617, 160, 30))]}]
        self.current.last_image = MagicMock()
        with patch.dict(sys.modules, {'PIL': Mock()}), patch.object(retention, 'retention_checkpoint'):
            result = self.wait_for('home', '--save-last', '--full')
        self.assertEqual(self.current.observe.call_count, 2)
        self.current.last_image.copy.return_value.__setitem__.assert_any_call((slice(610, 662), slice(20, 300)), 0)
        self.assertEqual(result['observation']['screenshot'], str(self.folder / 'after.png'))
        from maa_agent.artifacts.observations import compact
        self.assertEqual(json.loads((self.folder / 'after.json').read_text('utf8')), compact(result['observation']))
        self.assertIn('after', json.loads((self.folder / 'ocr_raw.json').read_text('utf8')))
        self.assertNotIn('12345678', json.dumps(result))

    def test_invalid_states_and_timing_fail_before_loading_the_device(self):
        for args in ((), ('',), ('home', '  '), ('home', '--timeout', '0'), ('home', '--timeout', '-2'),
                     ('home', '--interval', '0'), ('home', '--interval', '-1'), ('home', '--interval', 'nan'),
                     ('home', '--interval', 'inf'), ('home', '--wait', '1')):
            with self.subTest(args=args):
                status, result = self.invoke('ui', 'wait-state', *args)
                self.assertEqual((status, result['error_code']), (2, 'bad_arguments'))
        self.assertEqual(self.invoke('ui', 'shot', '--interval', '1')[0], 2)
        self.load.assert_not_called()
        self.process.assert_not_called()
        self.vision.assert_not_called()

    def test_cancellation_during_capture_stops_before_saving_or_matching(self):
        def cancel(**kwargs):
            (self.folder / 'cancel').touch()
            return {'state': 'home'}
        self.current.observe.side_effect = cancel
        with patch.object(ui, 'save_public_observation') as save:
            result = self.wait_for('home', '--save-last', status=1)
        self.assertEqual(result['executor'], 'cancelled')
        self.assertFalse(result['matched'])
        save.assert_not_called()
        self.sleep.assert_not_called()

    def test_parent_timeout_preserves_progress_when_a_capture_blocks(self):
        blocked = Mock(poll=Mock(return_value=None))
        def start(command, **kwargs):
            self.save(Path(command[-1]) / 'result.json', {'executor': 'running', 'last_state': 'unknown',
                                                         'seen_states': ['failure', 'unknown'], 'attempts': 2})
            return blocked
        self.process.side_effect = start
        result = self.wait_for('stage_ready', '--timeout', '1', status=1)
        self.assertEqual((result['executor'], result['error_code']), ('timed_out', 'timeout'))
        self.assertEqual((result['last_state'], result['seen_states']), ('unknown', ['failure', 'unknown']))
        self.assertEqual((result['attempts'], result['elapsed_seconds']), (2, 1))
        blocked.terminate.assert_called_once()


class FastClickTests(CliTest):
    def setUp(self):
        super().setUp()
        self.replace(ui, 'RUNS', self.root / 'runs')
        self.stack.enter_context(patch.object(ui, 'device_lock', side_effect=lambda settings: nullcontext()))
        self.stack.enter_context(patch.object(ui, 'retention_scope', side_effect=lambda *args: nullcontext()))
        self.stack.enter_context(patch('maa_agent.accounts.guard.assert_clear'))
        self.stack.enter_context(patch('time.sleep'))
        self.vision = Mock()
        self.vision.controller.post_click.return_value = Mock(done=True, succeeded=True)
        self.before = {'state': 'navigable_page', 'words': [word('Quick formation')]}
        self.after = {'state': 'formation', 'words': [word('Start')]}
        self.vision.observe.side_effect = [self.before, self.after]
        self.stack.enter_context(patch('maa_agent.device.vision.Vision', return_value=self.vision))

    def plan(self):
        return [{'action': 'click', 'values': [100, 300], 'before': [{'text': 'Quick formation'}]},
                {'action': 'click', 'values': [200, 300]},
                {'action': 'click', 'values': [1100, 600], 'after': [{'text': 'Start'}]}]

    def test_fast_group_observes_only_at_boundaries_and_clicks_in_order(self):
        source = self.save(self.root / 'group.json', self.plan())
        result = ui.batch(self.settings, source, fast_clicks=True)
        self.assertEqual(result['executor'], 'completed', result.get('error'))
        self.assertEqual(self.vision.observe.call_count, 2)
        self.assertEqual([call.args for call in self.vision.controller.post_click.call_args_list], [(100, 300), (200, 300), (1100, 600)])
        self.assertEqual(ui.compact_batch(result)['last_observation']['state'], 'formation')

    def test_starting_assertion_failure_sends_zero_inputs(self):
        self.vision.observe.side_effect = [{'state': 'navigable_page', 'words': [word('Wrong page')]}]
        result = ui.batch(self.settings, self.save(self.root / 'group.json', self.plan()), fast_clicks=True)
        self.assertEqual(result['executor'], 'error')
        self.vision.controller.post_click.assert_not_called()
        self.assertEqual(result['last_observation']['state'], 'navigable_page')

    def test_intermediate_checks_are_preserved_by_rejecting_fast_mode(self):
        plan = self.plan()
        plan[1]['before'] = [{'text': 'Different page'}]
        with self.assertRaises(ValueError):
            ui.batch(self.settings, self.save(self.root / 'group.json', plan), fast_clicks=True)
        self.vision.observe.assert_not_called()

    def test_fast_group_requires_a_page_guard(self):
        plan = [{'action': 'click', 'values': [100, 300]}]
        with self.assertRaises(ValueError):
            ui.batch(self.settings, self.save(self.root / 'group.json', plan), fast_clicks=True)

    def test_every_coordinate_is_checked_before_any_input(self):
        plan = self.plan()
        plan[-1]['values'] = [1280, 900]
        with self.assertRaises(ValueError):
            ui.batch(self.settings, self.save(self.root / 'group.json', plan), fast_clicks=True)
        self.vision.observe.assert_not_called()

    def test_cancellation_between_clicks_stops_the_remaining_group(self):
        def click(*coordinates):
            folder = next((self.root / 'runs').iterdir())
            (folder / 'cancel').touch()
            return Mock(done=True, succeeded=True)
        self.vision.controller.post_click.side_effect = click
        result = ui.batch(self.settings, self.save(self.root / 'group.json', self.plan()), fast_clicks=True)
        self.assertEqual(result['executor'], 'cancelled')
        self.assertEqual(self.vision.controller.post_click.call_count, 1)
        self.assertEqual(self.vision.observe.call_count, 1)

    def test_resource_modal_is_not_a_fast_group_start_page(self):
        self.vision.observe.side_effect = [{'state': 'sanity_prompt', 'words': [word('Quick formation')]}]
        result = ui.batch(self.settings, self.save(self.root / 'group.json', self.plan()), fast_clicks=True)
        self.assertEqual(result['executor'], 'error')
        self.vision.controller.post_click.assert_not_called()

    def test_normal_batch_keeps_its_per_step_recognition(self):
        self.vision.observe.side_effect = [self.before, self.after]
        source = self.save(self.root / 'normal.json', [{'action': 'click', 'values': [100, 300]}])
        result = ui.batch(self.settings, source)
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual(self.vision.observe.call_count, 2)
        self.vision.observe.assert_called_with(save=False)
        self.assertNotIn('last_observation', result)

    def test_sleep_has_no_input_or_extra_capture_and_can_save_the_final_frame(self):
        source = self.save(self.root / 'sleep.json', [
            {'action': 'sleep', 'seconds': .5}, {'action': 'sleep', 'values': [.1]}])
        with patch('time.sleep') as pause:
            result = ui.batch(self.settings, source, save_last=True)
        self.assertEqual(result['executor'], 'completed')
        self.assertAlmostEqual(sum(c.args[0] for c in pause.call_args_list), .6)
        self.assertEqual(result['last_observation'], self.before)
        self.vision.observe.assert_called_once()
        self.assertTrue(self.vision.observe.call_args.kwargs['save'])
        self.vision.controller.post_click.assert_not_called()

    def test_sleep_only_is_local_and_does_not_open_a_controller_or_device_lock(self):
        source = self.save(self.root / 'sleep.json', [{'action': 'sleep', 'seconds': .1}])
        with patch.object(cli.Settings, 'load') as settings, patch.object(ui, 'device_lock') as lock, \
                patch('maa_agent.device.vision.Vision') as connect:
            status, result = self.invoke('ui', 'batch', source, '--compact')
        self.assertEqual(status, 0, result)
        self.assertEqual(result['steps'], [{'index': 0, 'action': 'sleep', 'seconds': .1}])
        self.assertNotIn('last_observation', result)
        settings.assert_not_called()
        lock.assert_not_called()
        connect.assert_not_called()

    def test_sleep_with_capture_and_shot_only_batches_use_read_only_connection(self):
        for action in ({'action': 'sleep', 'seconds': .1}, {'action': 'shot'}):
            source = self.save(self.root / 'batch.json', [action])
            with self.subTest(action=action), patch.object(ui, 'device_lock') as lock, \
                    patch('maa_agent.device.vision.Vision', return_value=self.vision) as connect:
                result = ui.batch(self.settings, source, save_last=True)
                self.assertEqual(result['executor'], 'completed')
                connect.assert_called_once_with(self.settings, readonly=True)
                lock.assert_not_called()

    def test_long_post_input_wait_can_be_cancelled_before_a_new_capture(self):
        source = self.save(self.root / 'waiting.json', [{'action': 'click', 'values': [10, 20], 'wait': 8}])
        def stop(_interval):
            (next(ui.RUNS.iterdir()) / 'cancel').touch()
        with patch('time.sleep', side_effect=stop) as pause, patch.object(ui, 'screen_action') as click:
            result = ui.batch(self.settings, source)
        self.assertEqual(result['executor'], 'cancelled')
        self.assertLessEqual(pause.call_args.args[0], .25)
        click.assert_called_once()
        self.vision.observe.assert_called_once()

    def test_invalid_state_guard_rejected_before_other_batch_inputs(self):
        for bad in (False, [], '', {'state': 'home'}, ['home', None]):
            source = self.save(self.root / 'guard.json', [
                {'action': 'click', 'values': [10, 20]},
                {'action': 'click', 'values': [100, 200], 'expect_state': bad}])
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ui.batch(self.settings, source)
        self.vision.observe.assert_not_called()

    def test_sleep_cancel_stops_before_next_input(self):
        source = self.save(self.root / 'sleep.json', [
            {'action': 'sleep', 'wait': 8}, {'action': 'click', 'values': [10, 20]}])
        def stop(seconds):
            self.assertLessEqual(seconds, .25)
            (next(ui.RUNS.iterdir()) / 'cancel').touch()
        with patch('time.sleep', side_effect=stop):
            self.assertEqual(ui.batch(self.settings, source)['executor'], 'cancelled')
        self.vision.controller.post_click.assert_not_called()

    def test_invalid_sleep_rejects_entire_batch_before_input(self):
        for args in ({}, {'seconds': True}, {'seconds': -1}, {'seconds': float('inf')},
                     {'values': [1, 2]}, {'seconds': 1, 'wait': 1}, {'seconds': 1, 'when': {'state': 'home'}}):
            source = self.save(self.root / 'sleep.json', [
                {'action': 'click', 'values': [10, 20]}, {'action': 'sleep', **args}])
            with self.assertRaises(ValueError):
                ui.batch(self.settings, source)
        self.vision.observe.assert_not_called()

    def test_compact_save_last_saves_only_the_final_post_input_observation(self):
        def observe(*, save, evidence_dir=None, name=None):
            return {**self.after, 'screenshot': str(evidence_dir / f'{name}.png') if save else None}
        self.vision.observe.side_effect = observe
        source = self.save(self.root / 'batch.json', [
            {'action': 'click', 'values': [10, 20]},
            {'action': 'clickword', 'text': 'Start', 'when': {'state': 'formation'}}])
        with patch.object(cli.Settings, 'load', return_value=self.settings):
            status, result = self.invoke('ui', 'batch', source, '--compact', '--save-last')
        self.assertEqual(status, 0, result)
        folder = ui.RUNS / result['run_id']
        self.assertEqual(self.vision.observe.call_args_list, [
            call(save=False, evidence_dir=folder, name='step-0'), call(save=False),
            call(save=False, evidence_dir=folder, name='step-1'), call(save=True, evidence_dir=folder, name='step-1-after')])
        self.vision.click_match.assert_called_once_with(self.after['words'][0])
        self.assertEqual(result['last_observation']['screenshot'], str(folder / 'step-1-after.png'))
        self.assertEqual(result['last_observation']['words'], self.after['words'])
        self.assertNotIn('words', result['steps'][-1]['observation'])
        self.assertTrue(json.loads((folder / 'request.json').read_text('utf8'))['save_last'])

    def test_skipped_final_click_saves_the_same_masked_frame_without_an_input_or_recapture(self):
        frame = {'state': 'home', 'words': [word('UID:12345678', (32, 617, 160, 30))]}
        self.vision.observe.side_effect = [frame]
        self.vision.last_image = MagicMock()
        source = self.save(self.root / 'batch.json', [
            {'action': 'click', 'values': [10, 20], 'when': {'state': 'formation'}}])
        with patch.dict(sys.modules, {'PIL': Mock()}), patch.object(retention, 'retention_checkpoint'):
            result = ui.batch(self.settings, source, save_last=True)
        self.assertEqual(result['executor'], 'completed', result)
        self.assertTrue(result['steps'][0]['skipped'])
        self.assertEqual(self.vision.observe.call_count, 1)
        self.vision.controller.post_click.assert_not_called()
        self.vision.last_image.copy.return_value.__setitem__.assert_any_call((slice(610, 662), slice(20, 300)), 0)
        folder = ui.RUNS / result['run_id']
        last = ui.compact_batch(result)['last_observation']
        self.assertEqual(last['screenshot'], str(folder / 'step-0-after.png'))
        from maa_agent.artifacts.observations import compact
        self.assertEqual(json.loads((folder / 'step-0-after.json').read_text('utf8')), compact(last))
        self.assertIn('step-0-after', json.loads((folder / 'ocr_raw.json').read_text('utf8')))
        self.assertNotIn('12345678', json.dumps(result))

    def test_save_last_reuses_existing_shot_and_fast_group_captures(self):
        source = self.save(self.root / 'batch.json', [{'action': 'shot'}])
        result = ui.batch(self.settings, source, save_last=True)
        self.assertEqual(result['executor'], 'completed', result)
        self.vision.observe.assert_called_once_with(save=True, evidence_dir=ui.RUNS / result['run_id'], name='step-0')
        self.vision.observe.reset_mock()
        self.vision.observe.side_effect = [self.before, self.after]
        source = self.save(self.root / 'group.json', self.plan())
        result = ui.batch(self.settings, source, fast_clicks=True, save_last=True)
        self.assertEqual(result['executor'], 'completed', result)
        folder = ui.RUNS / result['run_id']
        self.assertEqual(self.vision.observe.call_args_list, [
            call(evidence_dir=folder, name='before'), call(evidence_dir=folder, name='after')])

    def test_save_last_requires_explicit_boolean_and_supported_action(self):
        for value in (1, 'false', None):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'save_last'):
                ui.batch(self.settings, self.root / 'absent.json', save_last=value)
        with patch.object(cli.Settings, 'load') as load:
            for action in ('shot', 'clickword', 'click', 'swipe', 'session'):
                with self.subTest(action=action):
                    status, result = self.invoke('ui', action, '--save-last')
                    self.assertEqual(status, 2)
                    self.assertEqual(result['error'], '--save-last requires ui batch or ui wait-state')
            load.assert_not_called()

    def test_batch_clickword_and_fast_assertion_misses_publish_redacted_candidates(self):
        for fast in (False, True):
            self.vision.observe.side_effect = [{'state': 'home', 'words': [word('UID:12345678')]}]
            step = ({'action': 'click', 'values': [10, 20], 'before': [{'text': 'UID'}]} if fast
                    else {'action': 'clickword', 'text': 'UID'})
            with self.subTest(fast=fast):
                result = ui.batch(self.settings, self.save(self.root / 'batch.json', [step]), fast_clicks=fast)
                self.assertEqual(result['executor'], 'error')
                self.assertEqual(result['failed_step'], 0)
                self.assertEqual(result['label_evidence']['expected'], ['UID'])
                self.assertEqual(result['candidates'], result['label_evidence']['candidates'])
                self.assertIn('****', result['candidates'][0]['text'])
                self.assertNotIn('12345678', json.dumps(result))
                saved = json.loads((ui.RUNS / result['run_id'] / 'result.json').read_text('utf8'))
                self.assertEqual(saved, result)
        self.vision.click_match.assert_not_called()
        self.vision.controller.post_click.assert_not_called()

    def test_single_clickword_returns_worker_evidence_without_sending_input(self):
        folder = self.root / 'single'
        self.vision.observe.side_effect = [{'state': 'home', 'words': [word('领取全部'), word('领取 UID:12345678')]}]
        def run_inline(*args, **kwargs):
            ui_worker.worker(folder)
            return Mock(poll=Mock(return_value=0))
        with patch.object(ui_worker.Settings, 'resource_root', return_value=self.root / 'resource'), \
                patch.object(ui_worker, 'device_lock', return_value=nullcontext()), \
                patch.object(ui_worker, 'retention_scope', return_value=nullcontext()), \
                patch.object(ui_worker.leases, 'inherit', return_value=nullcontext()), \
                patch.object(ui_worker, 'ProcessLog'), patch.object(ui_worker.subprocess, 'Popen', side_effect=run_inline):
            result = ui_worker.single(self.settings, 'clickword', ['领取'], folder=folder)
        self.assertEqual(result['executor'], 'error', result)
        self.assertEqual(result['label_evidence']['observed_count'], 0)
        self.assertEqual(result['candidates'], result['label_evidence']['candidates'])
        self.assertIn('领取全部', [item['text'] for item in result['candidates']])
        self.assertNotIn('12345678', json.dumps(result))
        self.assertEqual(json.loads((folder / 'result.json').read_text('utf8')), result)
        self.vision.click_match.assert_not_called()

    def test_batch_coordinate_errors_show_values_json_example(self):
        bad_steps = [
            {'action': 'click', 'x': 640, 'y': 360},
            {'action': 'click', 'point': [640, 360]},
            {'action': 'swipe', 'values': [100, 200]},
            {'action': 'click 640 360'},
        ]
        for step in bad_steps:
            with self.subTest(step=step):
                source = self.save(self.root / 'bad-batch.json', [step])
                with self.assertRaises(ValueError) as caught:
                    ui.batch(self.settings, source)
                self.assertIn('"values"', str(caught.exception))
                self.assertIn('{"action": "click", "values": [640, 360]}', str(caught.exception))
        self.vision.observe.assert_not_called()


class ProxySaveTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.stack.enter_context(patch('time.sleep'))
        self.stack.enter_context(patch('maa_agent.accounts.guard.assert_clear'))
        self.replace(workflow, 'RUNS', self.root / 'runs')

    def test_popup_preserves_verified_three_star_result(self):
        observation = proxy_prompt()
        self.assertEqual(observation['state'], 'auto_deploy_save_prompt')
        self.assertEqual(verdict(observation), 'full_clear')

    def test_standalone_confirmation_resolves_pending_choice_without_replaying_battle(self):
        current = Mock()
        after = {'state': 'settlement', 'stars': 3, 'words': []}
        current.observe.side_effect = [proxy_prompt(), after, after]
        with patch.object(workflow, 'device_lock', side_effect=lambda settings: nullcontext()), \
                patch.object(workflow, 'retention_scope', side_effect=lambda *args: nullcontext()), \
                patch.object(retention, 'retention_checkpoint'), patch('maa_agent.device.vision.Vision', return_value=current), \
                patch.object(workflow, 'execute') as execute:
            result = workflow.save_auto_deploy(self.settings)
        self.assertEqual(result['executor'], 'completed', result.get('error'))
        self.assertEqual(result['auto_deploy_save'], 'confirmed')
        current.click_match.assert_called_once()
        execute.assert_not_called()

    def test_ascii_and_full_width_question_marks_share_detection(self):
        observation = proxy_prompt()
        observation['words'][-1]['text'] = '是否将此阵容保存为代理指挥阵容?'
        self.assertEqual(interpret(observation['words'], {'stars_3': True})['state'], 'auto_deploy_save_prompt')

    def test_absent_explicit_permission_keeps_popup_untouched(self):
        current = Mock()
        for approval in (False, None, 'false'):
            with self.subTest(approval=approval), self.assertRaises(workflow.ProxySaveWaiting):
                workflow.confirm_proxy_save(current, proxy_prompt(), approval)
        current.click_match.assert_not_called()
        self.assertEqual(errors.error_code(workflow.ProxySaveWaiting(proxy_prompt()))[1], 3)

    def test_approved_save_uses_verified_glyph_position_and_waits_for_disappearance(self):
        current = Mock()
        current.observe.side_effect = [{'state': 'unknown', 'words': []}, {'state': 'settlement', 'words': []}]
        result = workflow.confirm_proxy_save(current, proxy_prompt(), True)
        self.assertEqual(current.click_match.call_args.args[0]['box'], [1167, 250, 25, 24])
        self.assertEqual(result['auto_deploy_save'], 'confirmed')
        self.assertEqual(current.observe.call_count, 2)

    def test_wrong_scene_stops_before_proxy_input(self):
        current = Mock()
        with self.assertRaises(ValueError):
            workflow.confirm_proxy_save(current, {'state': 'stage_ready', 'words': []}, True)
        current.click_match.assert_not_called()

    def test_popup_persistence_reports_pending_with_a_single_confirmation_input(self):
        current = Mock()
        current.observe.return_value = proxy_prompt()
        with self.assertRaises(ValueError):
            workflow.confirm_proxy_save(current, proxy_prompt(), True)
        current.click_match.assert_called_once()

    def test_cancellation_prevents_even_an_approved_save(self):
        current = Mock()
        marker = self.root / 'cancel'
        marker.touch()
        with self.assertRaises(InterruptedError):
            workflow.confirm_proxy_save(current, proxy_prompt(), True, (marker,))
        current.click_match.assert_not_called()

    def test_settlement_waiting_never_blindly_clicks_the_result_area(self):
        current = Mock()
        current.observe.return_value = proxy_prompt()
        with self.assertRaises(workflow.ProxySaveWaiting):
            workflow.dismiss_settlement(current, self.root / 'phase', True)
        current.controller.post_click.assert_not_called()

    def test_pending_save_preserves_execution_receipt_in_run_phase(self):
        with patch.object(workflow, 'execute', return_value={'executor': 'completed', 'exit_code': 0}), \
                patch.object(workflow, 'settle', side_effect=workflow.ProxySaveWaiting(proxy_prompt())):
            result = workflow.run_phase(self.settings, Mock(), {'stage_name': 'fixture', 'actions': [{'type': 'SkillDaemon'}]},
                                        self.root / 'phase', 30, True, False)
        self.assertEqual(result['native_executor'], 'completed')
        self.assertEqual(result['game_result'], 'full_clear')
        self.assertEqual(result['executor'], 'error')
        self.assertEqual(result['next'], 'save-auto-deploy')

    def test_pending_save_at_last_chain_stage_is_not_reported_as_complete(self):
        file = self.save(self.root / 'stage.json', {'stage_name': 'fixture', 'actions': [{'type': 'SkillDaemon'}]})
        manifest = self.save(self.root / 'chain.json', [{'stage': '1-7', 'file': str(file)}])
        folder = self.root / 'phase'
        folder.mkdir()
        completed = {'executor': 'completed', 'game_result': 'full_clear', 'evidence_dir': str(folder)}
        with patch.object(workflow, 'device_lock', side_effect=lambda settings: nullcontext()), \
                patch.object(workflow, 'retention_scope', side_effect=lambda *args: nullcontext()), patch('maa_agent.device.vision.Vision'), \
                patch.object(workflow, 'advance_stage', return_value=completed), \
                patch.object(workflow, 'dismiss_settlement', side_effect=workflow.ProxySaveWaiting(proxy_prompt())):
            result = workflow.advance_chain(chain_settings(self.root, {'fixture': '1-7'}), manifest)
        self.assertFalse(result['completed'])
        self.assertEqual(errors.result_exit(result, 'advance-chain'), 3)
        self.assertEqual(result['stages'][0]['game_result'], 'full_clear')
