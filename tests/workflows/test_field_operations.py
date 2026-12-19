import argparse
import json
import tempfile
import unittest
from contextlib import ExitStack, nullcontext
from pathlib import Path
from unittest.mock import Mock, call, patch

from maa_agent.accounts import account, training
from maa_agent.artifacts import retention
from maa_agent.battle import copilot, farming, workflow
from maa_agent.config import Settings, read_json, write_json
from maa_agent.device import ui
from maa_agent.device.state import interpret
from maa_agent.device.vision import Vision
from maa_agent.errors import InterventionRequired
from maa_agent.execution import core, ownership
from maa_agent.execution import native as native_core
from maa_agent.operations import resources

from maa_agent import commands
from tests.regression_helpers import CliTest, word


class FieldOperationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        stack = ExitStack()
        self.addCleanup(stack.close)
        for module, name, path in ((account, 'DATA', 'data'), (training, 'RUNS', 'runs'),
                                   (farming, 'RUNS', 'runs'), (ui, 'RUNS', 'runs'),
                                   (retention, 'ROOT', 'project'), (retention, 'DATA', 'data'),
                                   (retention, 'RUNS', 'runs'), (retention, 'RUNTIME', 'runtime')):
            stack.enter_context(patch.object(module, name, self.root / path))
        self.settings = Settings(self.root / 'maa', self.root / 'maa-data', self.root / 'adb', 'test-device')
        self.target = account.account_folder()
        self.target.mkdir(parents=True)
        self.operator = {'id': 'one', 'name': 'Fang', 'elite': 2, 'level': 60, 'rarity': 6,
                         'skill_level': 7, 'masteries': [2, None, 1], 'modules': {'X': 2}}
        self.roster = {'operators': [self.operator], 'observed_at': 'scan-time'}
        for name, value in (('roster.json', self.roster), ('depot.json', {'items': {'4001': 42}})):
            (self.target / name).write_text(json.dumps(value), encoding='utf-8-sig')
        (self.target / 'raising-plan.md').write_text('# Manual P0-P3 plan', encoding='utf-8')

    def native_training(self, detail='Completed', **facts):
        return {'executor': 'completed', 'events': [], 'completion_events': [
            {'body': {'what': 'OperProgressDetail', 'details': {
                'name': 'Fang', 'result': 'Success', 'result_detail': detail, **facts}}}]}

    def read_result(self, result):
        return json.loads((Path(result['evidence_dir']) / 'result.json').read_text(encoding='utf-8'))

    def test_bom_plan_roster_depot_complete_training_and_keep_manual_plan(self):
        source = self.root / 'plan.json'
        source.write_text(json.dumps({'operator': 'Fang', 'native': {'skill_level': 7}}), encoding='utf-8-sig')
        with patch.object(training, 'device_lock', return_value=nullcontext()), \
             patch.object(training, 'execute_core', return_value=self.native_training(skill_level=7)):
            result = training.train(self.settings, source)
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual(result['account_update']['status'], 'updated')
        self.assertEqual(self.read_result(result)['executor'], 'completed')
        self.assertEqual((self.target / 'raising-plan.md').read_text(), '# Manual P0-P3 plan')
        self.assertTrue((self.target / 'README.md').is_file())

    def test_summary_failure_keeps_game_terminal_result(self):
        with patch.object(training, 'execute_core', return_value=self.native_training(skill_level=7)), \
             patch.object(account.roster, 'write_summary', side_effect=OSError('summary busy')):
            result = training._train_locked(self.settings, {'operator': 'Fang', 'native': {'skill_level': 7}})
        saved = self.read_result(result)
        self.assertEqual(saved['executor'], 'completed')
        self.assertEqual(saved['verified'], {'skill_level': 7})
        self.assertEqual(saved['account_update']['status'], 'failed')
        self.assertIn('summary busy', saved['error'])

    def test_bom_copilot_and_effective_resource_indexes(self):
        source = self.root / 'copilot.json'
        source.write_text(json.dumps({'stage_name': 'map', 'actions': [{'type': 'SkillDaemon'}]}), encoding='utf-8-sig')
        self.assertEqual(copilot.copilot_request(source)[1], 'map')
        root = self.root / 'resources'
        write_json(root / 'Arknights-Tile-Pos/overview.json', {'map': {'code': '1-7'}})
        for path in (root / 'Arknights-Tile-Pos/overview.json', root / 'version.json'):
            text = path.read_text(encoding='utf-8') if path.is_file() else '{"last_updated":"today"}'
            path.write_text(text, encoding='utf-8-sig')
        settings = Settings(self.settings.cli, self.settings.data, self.settings.adb, 'device', resources=root)
        self.assertEqual(resources.metadata(settings)[0]['code'], '1-7')
        self.assertEqual(resources.summary(settings)['last_updated'], 'today')

    def test_already_satisfied_goal_retains_exact_existing_value(self):
        with patch.object(training, 'execute_core', return_value=self.native_training('AlreadySatisfied', skill_level=4)):
            result = training._train_locked(self.settings, {'operator': 'Fang', 'native': {'skill_level': 4}})
        self.assertEqual(result['verified'], {'skill_level': 4})
        self.assertEqual(result['confirmed_facts'], {})
        roster = json.loads((self.target / 'roster.json').read_text(encoding='utf-8-sig'))
        self.assertEqual(roster['operators'][0]['skill_level'], 7)

    def test_native_zero_mastery_goals_preserve_other_known_values(self):
        with patch.object(training, 'execute_core', return_value=self.native_training('AlreadySatisfied', skill_mastery=[0, 0, 3])):
            training._train_locked(self.settings, {'operator': 'Fang', 'native': {'skill_mastery': [0, 0, 3]}})
        roster = json.loads((self.target / 'roster.json').read_text(encoding='utf-8-sig'))
        self.assertEqual(roster['operators'][0]['masteries'], [2, None, 3])

    def test_explicit_inspection_merges_details_and_observation_source(self):
        facts = self.root / 'facts.json'
        facts.write_text(json.dumps({'masteries': [None, 3, None], 'modules': {'Y': 1}}), encoding='utf-8-sig')
        evidence = self.root / 'observed.json'
        evidence.write_text('{"state":"operator-detail"}')
        with patch.object(account, 'device_lock', return_value=nullcontext()):
            result = account.record_operator('Fang', facts, evidence)
        self.assertEqual(result['status'], 'updated')
        operator = json.loads((self.target / 'roster.json').read_text(encoding='utf-8'))['operators'][0]
        self.assertEqual(operator['masteries'], [2, 3, 1])
        self.assertEqual(operator['modules'], {'X': 2, 'Y': 1})
        self.assertEqual(operator['detail_observations'][-1]['evidence'], str(evidence.resolve()))

    def test_fight_uses_shared_lock_zero_resources_and_durable_results(self):
        event = {'body': {'what': 'StageDrops', 'details': {'stars': 3, 'cur_times': 2,
                 'stage': {'stageCode': 'PR-D-1'}, 'stats': [{'itemId': 'chip', 'quantity': 3}]}}}
        with patch.object(farming, 'device_lock', return_value=nullcontext()) as lock, \
             patch('maa_agent.device.vision.Vision') as vision, \
             patch.object(farming, 'execute_core', return_value={'executor': 'completed', 'completion_events': [event]}) as execute:
            vision.return_value.home.return_value = {'state': 'home'}
            vision.return_value.observe.return_value = {'state': 'stage_ready'}
            result = farming.fight(self.settings, 'PR-D-1', 5, drops=['chip=3'])
        lock.assert_called_once_with(self.settings)
        params = execute.call_args.args[1][0]['params']
        self.assertEqual([params[k] for k in ('medicine', 'medicine_expire_days', 'expiring_medicine', 'stone')], [0, 0, 0, 0])
        self.assertEqual(params['series'], 0)
        self.assertFalse(params['report_to_penguin'])
        self.assertEqual(result['progress']['completed_times'], 2)
        self.assertEqual(result['progress']['goal_status'], 'reached')
        self.assertEqual(self.read_result(result)['executor'], 'completed')

    def test_fight_progress_distinguishes_partial_unknown_and_any_drop_target(self):
        event = {'body': {'what': 'StageDrops', 'details': {'stars': 3, 'stage': {'stageCode': 'PR-D-1'},
                 'stats': [{'itemId': 'a', 'quantity': 2}]}}}
        self.assertEqual(farming.fight_summary([event], 'PR-D-1', 3, {})['goal_status'], 'partial')
        self.assertEqual(farming.fight_summary([], 'PR-D-1', 3, {})['goal_status'], 'unknown')
        self.assertEqual(farming.fight_summary([event], 'PR-D-1', 3, {'a': 2, 'b': 10})['goal_status'], 'reached')
        with self.assertRaises(ValueError):
            farming.fight(self.settings, 'PR-D-1', 0)
        with self.assertRaises(ValueError):
            farming.drop_targets(['chip=0'])

    def test_core_keeps_fight_callbacks_after_log_retention(self):
        folder = self.root / 'core'
        fields = {name: str(getattr(self.settings, name)) for name in ('cli', 'data', 'adb', 'device', 'profile')}
        write_json(folder / 'core-request.json', {'settings': fields, 'tasks': [], 'timeout': 1})
        events = [{'body': {'what': name, 'details': {}}} for name in ('StageDrops', 'FightTimes', 'SanityBeforeStage')]
        with patch.object(native_core, 'execute_native', return_value={'executor': 'completed', 'events': events}):
            core.core_worker(folder)
        saved = json.loads((folder / 'native-result.json').read_text())
        self.assertEqual(saved['completion_events'], events)

    def test_ui_batch_reuses_single_vision_and_stops_at_condition_failure(self):
        source = self.root / 'batch.json'
        source.write_text(json.dumps([{'action': 'click', 'values': [430, 50]}, {'action': 'shot'},
                                      {'action': 'click', 'values': [100, 200], 'expect_state': 'home'}]), encoding='utf-8-sig')
        with patch.object(ui, 'device_lock', return_value=nullcontext()), \
             patch('maa_agent.device.vision.Vision') as factory, patch.object(ui, 'screen_action') as click:
            factory.return_value.observe.return_value = {'state': 'navigable_page'}
            result = ui.batch(self.settings, source)
        factory.assert_called_once_with(self.settings)
        self.assertEqual(click.call_count, 1)
        self.assertEqual(len(result['steps']), 2)
        self.assertEqual(result['failed_step'], 2)
        self.assertEqual(self.read_result(result)['executor'], 'error')

    def test_batch_validates_all_coordinates_before_controller_start(self):
        source = self.root / 'batch.json'
        source.write_text('[{"action":"click","values":[430,50]},{"action":"click","values":[2000,50]}]')
        with patch('maa_agent.device.vision.Vision') as factory, self.assertRaises(ValueError):
            ui.batch(self.settings, source)
        factory.assert_not_called()

    def test_ui_batch_success_uses_one_capture_per_shot(self):
        source = self.root / 'batch.json'
        source.write_text('[{"action":"shot"},{"action":"click","values":[430,50]},{"action":"shot"}]')
        with patch.object(ui, 'device_lock', return_value=nullcontext()), \
             patch('maa_agent.device.vision.Vision') as factory, patch.object(ui, 'screen_action'):
            factory.return_value.observe.return_value = {'state': 'navigable_page'}
            result = ui.batch(self.settings, source)
        factory.assert_called_once_with(self.settings)
        self.assertEqual(factory.return_value.observe.call_count, 4)
        self.assertEqual([row['index'] for row in result['steps']], [0, 1, 2])
        self.assertEqual(result['executor'], 'completed')

    def test_home_waits_through_loading_and_confirms_only_the_base_prompt(self):
        words = [{'text': '确认离开基建？', 'score': .99, 'box': [400, 290, 400, 40]},
                 {'text': '确定', 'score': .99, 'box': [800, 470, 100, 40]}]
        self.assertEqual(interpret(words)['state'], 'base_exit_confirm')
        vision = Vision.__new__(Vision)
        vision.controller = Mock()
        vision.observe = Mock(side_effect=[{'state': 'base_exit_confirm', 'words': words},
                                          {'state': 'unknown'}, {'state': 'unknown'}, {'state': 'home'}])
        vision.click_match = Mock()
        with patch('maa_agent.device.vision.time.sleep'):
            self.assertEqual(vision.home()['state'], 'home')
        vision.click_match.assert_called_once_with(words[1])
        vision.controller.post_click.assert_not_called()

    def test_home_unknown_timeout_and_active_battle_send_zero_inputs(self):
        vision = Vision.__new__(Vision)
        vision.controller = Mock()
        vision.observe = Mock(return_value={'state': 'unknown'})
        with patch('maa_agent.device.vision.time.monotonic', side_effect=[0, 1, 31]), \
             patch('maa_agent.device.vision.time.sleep'), self.assertRaisesRegex(ValueError, 'home_transition_timeout'):
            vision.home()
        vision.observe.return_value = {'state': 'in_battle'}
        with self.assertRaisesRegex(ValueError, 'battle_active'):
            vision.home()
        vision.controller.post_click.assert_not_called()

    def test_adb_difference_is_reported_without_server_control(self):
        completed = Mock(returncode=0, stdout=json.dumps([{'ProcessId': 12, 'ExecutablePath': str(self.root / 'other/adb.exe')}]))
        with patch.object(ownership.os, 'name', 'nt'), patch.object(ownership.subprocess, 'run', return_value=completed) as run:
            result = ownership.adb_paths(self.root / 'adb.exe')
        self.assertEqual(result['status'], 'mismatch')
        self.assertIn('Get-CimInstance', run.call_args.args[0][-1])
        self.assertEqual(run.call_count, 1)

    def test_new_cli_commands_parse_and_keep_ui_full_output(self):
        parser = argparse.ArgumentParser()
        commands.add_commands(parser.add_subparsers(dest='command'))
        args = parser.parse_args(['fight', 'PR-D-1', '--times', '4', '--drops', 'chip=5'])
        self.assertEqual((args.times, args.series, args.drops), (4, 0, ['chip=5']))
        self.assertEqual(parser.parse_args(['farm', 'PR-D-1', '--times', '2']).command, 'farm')
        self.assertTrue(parser.parse_args(['ui', 'batch', 'steps.json', '--full']).full)


class SettlementTests(CliTest):
    def setUp(self):
        super().setUp()
        self.replace(workflow, 'RUNS', self.root / 'runs')
        self.stack.enter_context(patch.object(Settings, 'load', return_value=self.settings))
        self.stack.enter_context(patch.object(workflow, 'device_lock', return_value=nullcontext()))
        self.stack.enter_context(patch.object(workflow, 'retention_scope', return_value=nullcontext()))
        self.stack.enter_context(patch.object(retention, 'retention_checkpoint'))
        self.stack.enter_context(patch('maa_agent.accounts.guard.assert_clear'))
        self.stack.enter_context(patch('maa_agent.device.vision.wait'))
        self.vision = self.stack.enter_context(patch('maa_agent.device.vision.Vision')).return_value
        self.clock = 0
        self.replace(workflow.time, 'monotonic', lambda: self.clock)
        self.replace(workflow.time, 'sleep', self.advance_clock)
        words = [word('行动结束', (48, 168, 312, 94)),
                 word('是否将此阵容保存为代理指挥阵容？', (904, 190, 345, 27))]
        self.prompt = {**interpret(words, {'stars_3': True}), 'words': words}

    def advance_clock(self, seconds):
        self.clock += seconds

    def test_cancel_uses_only_the_left_x_and_waits_for_verified_disappearance(self):
        after = {'state': 'stage_ready', 'words': []}
        self.vision.observe.side_effect = [self.prompt, {'state': 'unknown'}, {'state': 'auto_deploy_save_prompt'},
                                           {'state': 'settlement', 'words': self.prompt['words']}, after, after]
        with patch.object(workflow, 'confirm_proxy_save') as confirm:
            status, result = self.invoke('save-auto-deploy', '--cancel')
        self.assertEqual(status, 0, result)
        self.assertEqual((result['executor'], result['auto_deploy_save'], result['game_result']),
                         ('completed', 'cancelled', 'full_clear'))
        self.assertEqual(result['after']['state'], 'stage_ready')
        folder = Path(result['evidence_dir'])
        self.assertTrue(read_json(folder / 'request.json')['context']['cancel'])
        self.assertEqual(read_json(folder / 'result.json')['auto_deploy_save'], 'cancelled')
        self.assertEqual(self.vision.observe.call_args_list, [
            call(evidence_dir=folder, name='before'), *[call(save=False, detail='state')] * 4,
            call(evidence_dir=folder, name='after')])
        self.vision.click_match.assert_called_once()
        self.assertEqual(self.vision.click_match.call_args.args[0]['box'], [966, 250, 25, 24])
        self.vision.controller.post_click.assert_not_called()
        confirm.assert_not_called()

    def test_default_save_still_uses_the_approved_right_hand_control(self):
        after = {'state': 'settlement', 'stars': 3}
        self.vision.observe.side_effect = [self.prompt, after, after]
        status, result = self.invoke('save-auto-deploy')
        self.assertEqual(status, 0, result)
        self.assertEqual(result['auto_deploy_save'], 'confirmed')
        self.assertEqual(result['context'], {'kind': 'save-auto-deploy'})
        self.vision.click_match.assert_called_once()
        self.assertEqual(self.vision.click_match.call_args.args[0]['box'], [1167, 250, 25, 24])

    def test_cancel_requires_current_prompt_words_in_the_right_region(self):
        for observation in ({'state': 'stage_ready'}, {'state': 'auto_deploy_save_prompt', 'words': []},
                            {**self.prompt, 'words': [word('是否将此阵容保存为代理指挥阵容？', (50, 195, 350, 30))]},
                            {**self.prompt, 'state': 'sanity_prompt'}):
            with self.subTest(observation=observation), self.assertRaises(InterventionRequired):
                workflow.dismiss_proxy_save(self.vision, observation)
        marker = self.root / 'cancel'
        marker.touch()
        with self.assertRaises(InterruptedError):
            workflow.dismiss_proxy_save(self.vision, self.prompt, (marker,))
        self.vision.click_match.assert_not_called()
        self.vision.observe.assert_not_called()

    def test_persistent_prompt_stops_after_one_cancel_and_bounded_read_only_checks(self):
        self.vision.observe.return_value = self.prompt
        status, result = self.invoke('save-auto-deploy', '--cancel')
        self.assertEqual((status, result['error_code']), (3, 'intervention_required'))
        self.assertNotIn('auto_deploy_save', result)
        self.vision.click_match.assert_called_once()
        self.assertEqual(self.vision.observe.call_count, 9)

    def test_cancel_rechecks_the_retained_screen_before_reporting_success(self):
        self.vision.observe.side_effect = [self.prompt, {'state': 'settlement'}, self.prompt]
        status, result = self.invoke('save-auto-deploy', '--cancel')
        self.assertEqual((status, result['error_code']), (3, 'intervention_required'))
        self.assertEqual(result['after']['state'], 'auto_deploy_save_prompt')
        self.assertNotIn('auto_deploy_save', result)
        self.vision.click_match.assert_called_once()

    def test_stacked_first_clear_rewards_are_dismissed_until_the_observed_return_page(self):
        for destination in ('stage_ready', 'navigable_page'):
            with self.subTest(destination=destination):
                self.vision.reset_mock()
                frames = [interpret([word('行动结束')], {'stars_3': True})]
                frames.extend(interpret([word(title, (520, 190, 240, 36))])
                              for title in ('首次通关奖励', '获得蚀刻章', '模组任务完成', '模组解锁'))
                frames.append({'state': destination})
                self.vision.observe.side_effect = lambda frames=frames, **kwargs: frames[0]
                self.vision.controller.post_click.side_effect = lambda *args, frames=frames: frames.pop(0)
                folder = self.root / destination
                after = workflow.dismiss_settlement(self.vision, folder, False, timeout=20)
                self.assertEqual(after['state'], destination)
                self.assertEqual(read_json(folder / 'return.json')['after'], after)
                self.assertEqual(self.vision.controller.post_click.call_args_list, [call(1200, 620)] + [call(640, 650)] * 4)

    def test_stuck_reward_stops_at_click_limit_and_never_claims_a_map_return(self):
        self.vision.observe.return_value = {'state': 'reward'}
        with self.assertRaisesRegex(TimeoutError, 'return_timeout'):
            workflow.dismiss_settlement(self.vision, self.root, False, timeout=24)
        self.assertEqual(self.vision.controller.post_click.call_count, 5)
        self.assertNotIn('after', read_json(self.root / 'return.json'))

    def test_reward_revealing_a_save_prompt_waits_for_the_users_choice(self):
        self.vision.observe.side_effect = [{'state': 'reward'}, self.prompt]
        with self.assertRaises(workflow.ProxySaveWaiting):
            workflow.dismiss_settlement(self.vision, self.root, True)
        self.vision.controller.post_click.assert_called_once_with(640, 650)
        self.vision.click_match.assert_not_called()
