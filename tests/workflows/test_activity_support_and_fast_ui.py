import io
import json
import sys
from contextlib import nullcontext
from unittest.mock import Mock, patch

from maa_agent.accounts import account
from maa_agent.artifacts import retention
from maa_agent.battle import copilot, farming, workflow
from maa_agent.device import ui
from maa_agent.device.state import interpret, verdict
from maa_agent.execution import runner

from maa_agent import cli, errors
from tests.regression_helpers import IsolatedTest, chain_settings, word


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


class FastClickTests(IsolatedTest):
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
