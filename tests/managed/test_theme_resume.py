import io
import json
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

from maa_agent.device import ui_session
from maa_agent.device.recognition.prompts import modal_target
from maa_agent.device.state import interpret
from maa_agent.managed import overlays, recovery, roguelike, roguelike_safety
from maa_agent.managed.progress import Progress

from tests.regression_helpers import IsolatedTest, settlement, word

BASE_ORDER = ['Roguelike@ChooseDifficulty', 'Roguelike@StartExplore', 'Roguelike@Stages#next',
              'Roguelike@GetDrops#next', 'Roguelike@NextLevel', 'Roguelike@NextLevel#next',
              'Roguelike@ExitThenAbandon', 'Roguelike@Abandon', 'Roguelike@Continue',
              'Roguelike@StartExploreCD', '(Roguelike@IntegratedStrategies)@QuickSwitch@ToTerminal#next']
BLACKFLOW_ORDER = ['BlackFlow@Roguelike@ChooseDifficulty', 'BlackFlow@Roguelike@StartExplore',
                   'BlackFlow@Roguelike@MapPrepare-FloorEnterZoom', 'BlackFlow@Roguelike@NextLevel',
                   'BlackFlow@Roguelike@Stages#next', 'BlackFlow@Roguelike@GetDrops#next',
                   'BlackFlow@Roguelike@NextLevel#next', 'BlackFlow@Roguelike@ExitThenAbandon',
                   'BlackFlow@Roguelike@Abandon', 'BlackFlow@Roguelike@Continue',
                   'BlackFlow@Roguelike@StartExploreCD',
                   '(BlackFlow@Roguelike@IntegratedStrategies)@QuickSwitch@ToTerminal#next']


class ThemeResumeTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.resource = self.root / 'resource'
        self.save(self.resource / 'tasks/Roguelike/base.json', {'Roguelike@Begin': {'next': BASE_ORDER}})
        self.save(self.resource / 'tasks/Roguelike/BlackFlow.json', {
            'BlackFlow@Roguelike@Begin': {'baseTask': 'Roguelike@Begin', 'next': BLACKFLOW_ORDER}})
        self.settings = SimpleNamespace(resource_root=lambda: self.resource, data=self.root / 'data')

    def overlay(self, theme='BlackFlow'):
        overlay = overlays.resume_overlay(self.settings, self.root / theme, theme)
        return json.loads((overlay / 'resource/tasks.json').read_text(encoding='utf-8'))

    def test_blackflow_preserves_zoom_floor_stage_order_and_native_expressions(self):
        tasks = self.overlay()
        for name in ('BlackFlow@Roguelike@Begin', 'BlackFlow@Roguelike@Continue'):
            order = tasks[name]['next']
            self.assertLess(order.index('BlackFlow@Roguelike@MapPrepare-FloorEnterZoom'),
                            order.index('BlackFlow@Roguelike@NextLevel'))
            self.assertLess(order.index('BlackFlow@Roguelike@NextLevel'), order.index('BlackFlow@Roguelike@Stages#next'))
            self.assertIn(BLACKFLOW_ORDER[-1], order)
            self.assertFalse(any(node.startswith('BlackFlow@BlackFlow@') for node in order))

    def test_resume_filters_fresh_starts_and_preserves_conditional_abandonment_guards(self):
        tasks = self.overlay()
        for name in ('BlackFlow@Roguelike@Begin', 'BlackFlow@Roguelike@Continue'):
            for suffix in ('StartExplore', 'StartExploreCD', 'ChooseDifficulty', 'Abandon', 'ExitThenAbandon'):
                self.assertNotIn('BlackFlow@Roguelike@' + suffix, tasks[name]['next'])
        self.assertNotIn('BlackFlow@Roguelike@Continue', tasks['BlackFlow@Roguelike@Continue']['next'])
        for scope in ('', 'BlackFlow@'):
            for suffix in ('Abandon', 'ExitThenAbandon', 'ExitThenAbandon_ToHardest'):
                guard = tasks[scope + 'Roguelike@' + suffix]
                self.assertNotIn('algorithm', guard)
                self.assertEqual(guard['action'], 'DoNothing')

    def test_jiegarden_inherits_the_generic_order_with_native_prefix_semantics(self):
        self.save(self.resource / 'tasks/Roguelike/JieGarden.json', {'JieGarden@Roguelike@Begin': {}})
        order = self.overlay('JieGarden')['JieGarden@Roguelike@Begin']['next']
        self.assertLess(order.index('JieGarden@Roguelike@Stages#next'), order.index('JieGarden@Roguelike@NextLevel'))
        self.assertIn('JieGarden@' + BASE_ORDER[-1], order)
        self.assertEqual(order[:3], ['JieGarden@Roguelike@GamePass', 'JieGarden@Roguelike@MissionFailedFlag2',
                                     'JieGarden@Roguelike@Continue'])

    def test_task_directory_takes_precedence_over_retired_flat_resource(self):
        self.save(self.resource / 'tasks.json', {'BlackFlow@Roguelike@Begin': {'next': ['OldStage']}})
        self.assertEqual(overlays.resume_routes(self.resource, 'BlackFlow'), BLACKFLOW_ORDER)

    def test_legacy_flat_resources_keep_their_theme_order(self):
        legacy = self.root / 'legacy'
        self.save(legacy / 'tasks.json', {'Roguelike@Begin': {'next': BASE_ORDER},
                                        'BlackFlow@Roguelike@Begin': {'next': BLACKFLOW_ORDER}})
        self.assertEqual(overlays.resume_routes(legacy, 'BlackFlow'), BLACKFLOW_ORDER)

    def test_explicit_base_alias_uses_its_routes_without_an_extra_theme_prefix(self):
        self.save(self.resource / 'tasks/Roguelike/BlackFlow.json', {
            'BlackFlow@Roguelike@Begin': {'baseTask': 'CustomBegin'}, 'CustomBegin': {'next': BLACKFLOW_ORDER}})
        self.assertEqual(overlays.resume_routes(self.resource, 'BlackFlow'), BLACKFLOW_ORDER)

    def test_native_source_files_remain_unchanged(self):
        before = {p: p.read_bytes() for p in self.resource.rglob('*.json')}
        self.overlay()
        self.assertEqual(before, {p: p.read_bytes() for p in before})

    def test_hall_resume_uses_one_resource_snapshot_and_skips_non_recognizing_nodes(self):
        self.save(self.resource / 'tasks/Roguelike/JieGarden.json', {
            'Roguelike@Squad-EnterPoint': {'algorithm': 'OcrDetect', 'text': ['分队']},
            'Roguelike@RolesDefault': {'template': 'empty.png'},
            'JieGarden@Roguelike@RolesDefault': {},
            'Roguelike@RecruitMain': {'template': 'usable.png'},
            'JieGarden@Roguelike@RecruitMain': {'baseTask': 'UnconditionalClick'},
            'UnconditionalClick': {'algorithm': 'JustReturn', 'action': 'ClickRect'},
            'JieGarden@StartExplore@Roguelike@RecruitOther': {'algorithm': 'JustReturn'},
            'JieGarden@Roguelike@EnterAfterRecruit': {'template': 'empty.png'},
        })
        with patch.object(overlays, 'task_definitions', wraps=overlays.task_definitions) as definitions:
            overlay = overlays.resume_overlay(self.settings, self.root, 'JieGarden', from_hall=True)
        tasks = json.loads((overlay / 'resource/tasks.json').read_text())
        continuing = tasks['JieGarden@Roguelike@Continue']['next']
        self.assertIn('JieGarden@Roguelike@Squad-EnterPoint', continuing)
        self.assertIn('JieGarden@Roguelike@RolesDefault', continuing)
        self.assertFalse(any('Recruit' in task for task in continuing))
        definitions.assert_called_once()
        with self.assertRaisesRegex(ValueError, 'upstream_format'):
            overlays.resume_overlay(self.settings, self.root, 'JieGarden', setup='recruit')


class ResumeBoundaryTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.plan = roguelike.task_plan(theme='Sami', resume=True)
        self.plan['recovery_attempts'] = 0
        self.stack.enter_context(patch('maa_agent.accounts.guard.assert_clear'))
        self.capture = self.stack.enter_context(patch.object(roguelike_safety, 'capture'))
        self.entry_recovery = self.stack.enter_context(patch.object(roguelike_safety, 'recover'))
        self.recover = self.stack.enter_context(patch.object(recovery, 'recover'))
        self.overlay = self.stack.enter_context(patch.object(roguelike, 'resume_overlay', return_value=self.root / 'overlay'))
        self.native = self.stack.enter_context(patch.object(roguelike, 'execute_core', return_value={'executor': 'completed'}))

    def resume(self):
        result = roguelike.run(self.settings, self.plan, folder=self.root / 'run', owns_lock=True)
        self.assertEqual(json.loads((self.root / 'run/result.json').read_text('utf8')), result)
        return result

    def assert_boundary(self, result, state):
        self.assertTrue(result['error'].startswith('resume_boundary_unverified:'), result)
        self.assertEqual(result['next'], 'inspect_then_resume')
        self.assertEqual(result['observed_state'], state)
        self.assertEqual(result['game_result'], 'unknown')
        for phrase in ('--resume', 'roguelike map', 'theme lobby', 'loot', 'relics', 'recruit tickets',
                       'autonomously', 'maa-agent recover --goal resume --theme Sami'):
            self.assertIn(phrase, result['actionable_hint'])

    def test_unverified_and_setup_pages_stop_at_readonly_entry_for_agent_judgment(self):
        self.plan['recovery_attempts'] = 2
        for state in ('settlement', 'reward', 'roguelike_setup', 'unknown'):
            with self.subTest(state=state):
                self.capture.return_value = {'state': state, 'words': [word('收藏品'), word('招募券')]}
                result = self.resume()
                self.assertEqual(result['executor'], 'error')
                self.assertEqual(result['error_code'], 'intervention_required')
                self.assertEqual(result['observed_state'], state)
                self.assertFalse(result['entry_checks'][-1]['verified'])
                self.assertEqual(result['entry_checks'][-1]['after'], self.capture.return_value)
                self.assertEqual(result['phases'], [])
                self.assertIn('autonomously', result['actionable_hint'])
                self.assertNotIn('manually', result['actionable_hint'])
                if state != 'roguelike_setup':
                    self.assert_boundary(result, state)
        self.native.assert_not_called()
        self.overlay.assert_not_called()
        self.entry_recovery.assert_not_called()
        self.recover.assert_not_called()

    def test_verified_map_lobby_and_reward_pages_resume_with_maa_first_then_fallback_to_agent(self):
        self.native.return_value = {'executor': 'completed', 'roguelike_settlements': [settlement()]}
        for state in ('roguelike_map', 'roguelike_hall_active', 'roguelike_rewards', 'roguelike_battle_report'):
            with self.subTest(state=state):
                self.capture.return_value = {'state': state}
                result = self.resume()
                self.assertEqual(result['game_result'], 'full_clear')
                self.assertEqual(self.native.call_args.args[1][0]['params']['starts_count'], 0)
                self.assertNotIn('actionable_hint', result)
        self.entry_recovery.assert_not_called()

        # If native MAA stops without resolving rewards, hand off to the agent instead of looping.
        self.plan['recovery_attempts'] = 1
        self.capture.return_value = {'state': 'roguelike_rewards'}
        self.native.return_value = {'executor': 'completed'}
        self.recover.return_value = {'executor': 'completed', 'recovered': False, 'after': {'state': 'roguelike_rewards'}}
        fallback = self.resume()
        self.assert_boundary(fallback, 'roguelike_rewards')
        self.assertEqual(len(fallback['phases']), 1)

    def test_verified_exploration_settlement_keeps_the_existing_finalization_path(self):
        self.capture.return_value = {'state': 'roguelike_settlement_overview'}
        self.entry_recovery.return_value = {'executor': 'completed', 'settlement_committed': True,
                                            'after': {'state': 'roguelike_hall_fresh'}}
        result = self.resume()
        self.assertEqual(result['goal_status'], 'existing_exploration_settled')
        self.assertEqual(self.entry_recovery.call_args.args[1], 'settlement')
        self.assertNotIn('actionable_hint', result)
        self.native.assert_not_called()

    def test_incomplete_phase_uses_latest_available_state_without_guessing(self):
        for entry, expected in (({'before': {'state': 'reward'}, 'after': {'state': 'settlement'}}, 'settlement'),
                                ({'before': {'state': 'reward'}, 'after': {}}, 'reward'), ({}, 'unknown')):
            with self.subTest(entry=entry), patch.object(roguelike, 'prepare_entry', return_value={'verified': True, **entry}):
                self.assert_boundary(self.resume(), expected)

    def test_newer_recovery_observation_takes_precedence_over_entry(self):
        self.plan['recovery_attempts'] = 1
        self.capture.return_value = {'state': 'roguelike_map'}
        self.recover.return_value = {'executor': 'completed', 'recovered': False, 'after': {'state': 'reward'}}
        self.assert_boundary(self.resume(), 'reward')
        self.native.assert_called_once()

    def test_explicit_native_boundary_error_keeps_its_detail_and_other_errors_stay_distinct(self):
        self.plan['recovery_attempts'] = 1
        self.capture.return_value = {'state': 'roguelike_map'}
        error = 'resume_boundary_unverified: native handoff incomplete'
        self.native.return_value = {'executor': 'error', 'error': error, 'after': {'state': 'settlement'}}
        result = self.resume()
        self.assert_boundary(result, 'settlement')
        self.assertEqual(result['error'], error)
        self.recover.assert_not_called()
        self.plan['recovery_attempts'] = 0
        self.native.return_value = {'executor': 'error', 'error': 'no_progress'}
        result = self.resume()
        self.assertEqual(result['error'], 'no_progress')
        self.assertNotIn('actionable_hint', result)


def notes_words():
    return [word('探索笔记已更新', (537, 366, 229, 36), score=.999811),
            word('血色空脉', (593, 5, 97, 28)), word('她决定申请一笔特殊的经费', (521, 416, 236, 19))]


class NotesRecoveryTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.stack.enter_context(patch.object(roguelike, 'prepare_entry', return_value={'verified': True}))
        self.replace(recovery.time, 'sleep', Mock())
        self.stack.enter_context(patch('maa_agent.accounts.guard.assert_clear'))
        self.frame = {**interpret(notes_words()), 'words': notes_words()}
        self.vision = Mock()

    def recover(self, *frames, **options):
        self.vision.observe.side_effect = frames
        return recovery.recover(self.settings, vision=self.vision, owns_lock=True,
                                folder=self.root / 'recovery', theme=options.pop('theme', 'BlackFlow'), **options)

    def test_notes_title_is_a_modal_ahead_of_underlying_settlement(self):
        self.assertEqual(interpret(notes_words(), {'roguelike_pass': True})['state'], 'exploration_notes')
        self.assertEqual(interpret(notes_words(), {'battle': True})['state'], 'in_battle')
        self.assertEqual(modal_target(self.frame)['box'], [633, 501, 40, 42])

    def test_same_row_split_title_uses_the_same_matcher(self):
        words = [word('探索笔记', (537, 366, 130, 36)), word('已更新', (671, 366, 95, 36))]
        frame = {**interpret(words), 'words': words}
        self.assertEqual(frame['state'], 'exploration_notes')
        self.assertEqual(modal_target(frame)['source'], 'verified_blackflow_notes_layout')

    def test_title_outside_verified_region_and_low_confidence_stay_unclassified(self):
        for sample in (word('探索笔记已更新', (40, 40, 220, 36)), word('探索笔记已更新', (537, 366, 229, 36), score=.6)):
            self.assertNotEqual(interpret([sample])['state'], 'exploration_notes')
            self.assertIsNone(modal_target({'state': 'exploration_notes', 'words': [sample]}))

    def test_confirm_once_then_wait_through_transition_and_return_to_core(self):
        result = self.recover(self.frame, self.frame, {'state': 'unknown', 'words': [word('地图')]})
        self.assertEqual(result['executor'], 'completed')
        self.assertTrue(result['recovered'])
        self.assertEqual(result['actions'], ['exploration_notes'])
        self.vision.click_match.assert_called_once_with(modal_target(self.frame))
        self.vision.controller.post_click.assert_not_called()

    def test_other_theme_keeps_the_modal_for_inspection(self):
        result = self.recover(self.frame, theme='JieGarden')
        self.assertEqual(result['executor'], 'error')
        self.vision.click_match.assert_not_called()

    def test_cancellation_after_observation_precedes_confirmation(self):
        def observed(**kwargs):
            (self.root / 'cancel').touch()
            return self.frame
        self.vision.observe.side_effect = observed
        result = recovery.recover(self.settings, vision=self.vision, owns_lock=True,
                                  folder=self.root / 'recovery', theme='BlackFlow', cancel_paths=(self.root / 'cancel',))
        self.assertEqual(result['executor'], 'cancelled')
        self.vision.click_match.assert_not_called()

    def test_stalled_native_owner_exits_before_notes_recovery_and_preserved_resume(self):
        plan = {'params': {'theme': 'BlackFlow'}, 'resume': False, 'requested_runs': 1,
                'startup': [], 'recovery_attempts': 1}
        order = []
        def native(settings, tasks, folder, timeout, **options):
            order.append(('native', folder.name))
            if len(order) == 1:
                return {'executor': 'stalled', 'error': 'no_progress'}
            self.assertIn('resource_overlay', options['control'])
            return {'executor': 'completed', 'roguelike_settlements': [settlement()]}
        def stopped_recovery(*args, **kwargs):
            order.append(('recovery', kwargs['owns_lock']))
            return {'executor': 'completed', 'recovered': True}
        with patch.object(roguelike, 'execute_core', side_effect=native), \
                patch.object(roguelike, 'resume_overlay', return_value=self.root / 'overlay'), \
                patch.object(recovery, 'recover', side_effect=stopped_recovery):
            result = roguelike.run(self.settings, plan, folder=self.root / 'run', owns_lock=True)
        self.assertEqual(order, [('native', 'roguelike'), ('recovery', True), ('native', 'resume-1')])
        self.assertEqual(result['executor'], 'completed')


class FloorLoopTests(IsolatedTest):
    def event(self, count, text='受害者腐殖', task='NextLevel', previous='BlackFlow@Roguelike@NextLevel'):
        return {'pre_task': previous, 'details': {'task': task, 'exec_times': count,
                'result': {'rect': [582, 7, 115, 24], 'score': .999853, 'text': text}}}

    def progress(self):
        with patch('maa_agent.managed.progress.time.monotonic', return_value=0):
            progress = Progress()
            progress.feed(20001, self.event(1, previous='BlackFlow@Roguelike@Begin'))
        return progress

    def test_recorded_blackflow_floor_loop_reaches_existing_watchdog_budget(self):
        progress = self.progress()
        with patch('maa_agent.managed.progress.time.monotonic', return_value=91):
            progress.feed(20001, self.event(73))
            facts = progress.state()
        self.assertTrue(facts['stalled'])
        self.assertEqual(facts['repeated_seconds'], 91)
        self.assertEqual(facts['repeated_step']['text'], '受害者腐殖')
        self.assertEqual(facts['repeated_step']['attempts'], 73)

    def test_qualified_task_names_are_also_supported(self):
        with patch('maa_agent.managed.progress.time.monotonic', return_value=0):
            progress = Progress()
            progress.feed(20001, self.event(1, task='BlackFlow@Roguelike@NextLevel', previous=''))
        with patch('maa_agent.managed.progress.time.monotonic', return_value=91):
            progress.feed(20001, self.event(73, task='BlackFlow@Roguelike@NextLevel', previous=''))
            self.assertTrue(progress.state()['stalled'])

    def test_brief_floor_recognition_stays_progressing(self):
        progress = self.progress()
        with patch('maa_agent.managed.progress.time.monotonic', return_value=35):
            progress.feed(20001, self.event(30))
            self.assertFalse(progress.state()['stalled'])

    def test_loot_collection_resets_the_contiguous_floor_interval(self):
        progress = self.progress()
        with patch('maa_agent.managed.progress.time.monotonic', return_value=91):
            progress.feed(20001, {'details': {'task': 'GetDrop', 'exec_times': 2}})
            self.assertEqual(progress.state()['repeated_seconds'], 0)
            progress.feed(20001, self.event(73))
            self.assertFalse(progress.state()['stalled'])
            self.assertEqual(progress.state()['repeated_step']['attempts'], 1)

    def test_new_floor_name_resets_interval_even_without_a_floor_callback(self):
        progress = self.progress()
        with patch('maa_agent.managed.progress.time.monotonic', return_value=91):
            progress.feed(20001, self.event(73, text='卡德霍之颅'))
            self.assertFalse(progress.state()['stalled'])
            self.assertEqual(progress.state()['repeated_seconds'], 0)

    def test_other_themes_keep_their_native_floor_handling(self):
        with patch('maa_agent.managed.progress.time.monotonic', return_value=0):
            progress = Progress()
            progress.feed(20001, self.event(1, previous='JieGarden@Roguelike@Begin'))
        with patch('maa_agent.managed.progress.time.monotonic', return_value=300):
            progress.feed(20001, self.event(270, previous='JieGarden@Roguelike@NextLevel'))
            self.assertIsNone(progress.state()['repeated_step'])
            self.assertFalse(progress.state()['stalled'])


class SessionCoordinateHelpTests(IsolatedTest):
    def test_xy_keys_return_values_example_before_ocr_or_input(self):
        current, output = Mock(), io.StringIO()
        with patch.object(ui_session, 'RUNS', self.root / 'runs'), \
                patch.object(ui_session, 'device_lock', side_effect=lambda settings: nullcontext()), \
                patch.object(ui_session, 'retention_scope', side_effect=lambda *args: nullcontext()):
            result = ui_session.session(self.settings, vision=current, output_stream=output, stop_on_error=True,
                                        input_stream=io.StringIO('{"action":"click","x":640,"y":360}\n'))
        self.assertEqual(result['exit_code'], 2)
        self.assertIn('"values": [x, y]', json.loads(output.getvalue().splitlines()[-1])['error'])
        current.observe.assert_not_called()
        current.controller.post_click.assert_not_called()
