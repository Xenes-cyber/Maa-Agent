import json
from unittest.mock import Mock, patch

from maa_agent.accounts import account, leveling
from maa_agent.device.recognition.sanity import home_sanity, home_sanity_extended_roi
from maa_agent.device.state import interpret
from maa_agent.execution import runs
from maa_agent.managed import recovery, roguelike

from maa_agent import errors
from tests.regression_helpers import IsolatedTest, settlement, word


def battle_result_words():
    return [word('成功通过', (18, 505, 306, 87)), word('目标生命值', (657, 136, 96, 24)),
            word('指挥等级', (652, 259, 82, 28))]


def special_exp_words():
    return [word('特勤经验转化已达上限', (844, 124, 186, 26)), word('特勤干员升级', (841, 232, 107, 24)),
            word('前往训练', (1068, 639, 114, 33))]


class PhaseAndRecoveryTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.folder = self.root / 'runs' / ('a' * 32)
        self.replace(runs, 'RUNS', self.root / 'runs')
        self.replace(runs, 'RUNTIME', self.root / 'runtime')
        self.stack.enter_context(patch.object(roguelike, 'resume_overlay', return_value=self.root / 'overlay'))
        self.stack.enter_context(patch.object(roguelike, 'prepare_entry', return_value={'verified': True}))
        self.stack.enter_context(patch.object(recovery.time, 'sleep'))
        self.stack.enter_context(patch('maa_agent.accounts.guard.assert_clear'))

    def plan(self, resume=False, times=1, attempts=0):
        return {'params': {'theme': 'JieGarden'}, 'resume': resume, 'requested_runs': times,
                'startup': [], 'recovery_attempts': attempts}

    def test_every_native_phase_is_visible_as_running_before_execution(self):
        self.save(self.folder / 'host.json', {'task_name': 'Maa-Agent-fixture'})
        observed = []
        def execute(settings, tasks, folder, timeout, **options):
            parent = json.loads((folder.parent / 'result.json').read_text())
            observed.append((parent['executor'], parent['active_phase_dir']))
            self.assertEqual(runs.list_runs(active=True, managed=True)['runs'][0]['executor'], 'running')
            return {'executor': 'completed', 'roguelike_settlements': [settlement(len(observed))]}
        with patch.object(roguelike, 'execute_core', side_effect=execute):
            result = roguelike.run(self.settings, self.plan(resume=True, times=2), folder=self.folder, owns_lock=True)
        self.assertEqual([state for state, path in observed], ['running', 'running'])
        self.assertTrue(observed[1][1].endswith('roguelike-1'))
        self.assertEqual(result['executor'], 'completed')

    def test_recovered_failed_phase_also_resets_public_executor(self):
        states = []
        def execute(settings, tasks, folder, timeout, **options):
            states.append(json.loads((folder.parent / 'result.json').read_text())['executor'])
            return {'executor': 'failed'} if len(states) == 1 else {'executor': 'completed', 'roguelike_settlements': [settlement()]}
        with patch.object(roguelike, 'execute_core', side_effect=execute), \
                patch.object(recovery, 'recover', return_value={'executor': 'completed', 'recovered': True}):
            result = roguelike.run(self.settings, self.plan(attempts=1), folder=self.folder, owns_lock=True)
        self.assertEqual(states, ['running', 'running'])
        self.assertEqual(result['executor'], 'completed')

    def test_battle_result_composite_beats_generic_final_settlement_template(self):
        result = interpret(battle_result_words(), {'roguelike_pass': True, 'roguelike_back': True})
        self.assertEqual(result['state'], 'roguelike_battle_report')

    def test_battle_result_requires_all_three_context_labels(self):
        words = battle_result_words()
        for index in range(3):
            with self.subTest(index=index):
                self.assertNotEqual(interpret(words[:index] + words[index + 1:])['state'], 'roguelike_battle_report')
        self.assertEqual(interpret(words, {'battle': True})['state'], 'in_battle')

    def test_resume_dismisses_single_battle_result_then_hands_rewards_to_core(self):
        frame = {'state': 'roguelike_battle_report', 'words': battle_result_words(), 'matches': {'roguelike_back': {'box': [21, 9, 48, 49]}}}
        current = Mock()
        current.controller.post_click.return_value = Mock(done=True, succeeded=True)
        current.observe.side_effect = [frame, frame, {'state': 'reward', 'words': [word('获得物资')]}]
        result = recovery.recover(self.settings, 'resume', vision=current, owns_lock=True, folder=self.folder)
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual(result['actions'], ['dismiss_battle_report'])
        self.assertTrue(result['recovered'])
        current.controller.post_click.assert_called_once_with(900, 600)
        current.click_match.assert_not_called()

    def test_home_goal_preserves_in_exploration_result_for_explicit_resume(self):
        current = Mock()
        current.observe.return_value = {'state': 'roguelike_battle_report', 'words': battle_result_words()}
        result = recovery.recover(self.settings, 'home', vision=current, owns_lock=True, folder=self.folder)
        self.assertEqual(result['executor'], 'error')
        self.assertIn('battle_context_required', result['error'])
        current.controller.post_click.assert_not_called()

    def test_special_experience_overlay_uses_its_confirmed_background_target(self):
        words = special_exp_words()
        self.assertEqual(interpret(words)['state'], 'roguelike_special_exp')
        current = Mock()
        current.controller.post_click.return_value = Mock(done=True, succeeded=True)
        current.observe.side_effect = [{'state': 'roguelike_settlement', 'words': []},
                                      {'state': 'roguelike_settlement', 'words': []},
                                      {'state': 'roguelike_special_exp', 'words': words},
                                      {'state': 'home', 'words': []}]
        result = recovery.recover(self.settings, 'home', vision=current, owns_lock=True, folder=self.folder)
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual([call.args for call in current.controller.post_click.call_args_list], [(276, 656), (200, 100)])
        current.click_match.assert_not_called()

    def test_special_training_label_alone_is_a_separate_page(self):
        self.assertNotEqual(interpret([special_exp_words()[1]])['state'], 'roguelike_special_exp')
        self.assertEqual(interpret(special_exp_words(), {'battle': True})['state'], 'in_battle')

    def test_recovery_cancellation_after_recognition_prevents_safe_background_click(self):
        current = Mock()
        def observe(**options):
            (self.folder / 'cancel').touch()
            return {'state': 'roguelike_special_exp', 'words': special_exp_words()}
        current.observe.side_effect = observe
        result = recovery.recover(self.settings, 'home', vision=current, owns_lock=True, folder=self.folder)
        self.assertEqual(result['executor'], 'cancelled')
        current.controller.post_click.assert_not_called()

    def limit_event(self, task='SelectTheme'):
        return {'message': 20003, 'body': {'what': 'ExceededLimit', 'taskchain': 'Roguelike',
                'pre_task': 'BlackFlow@Roguelike@' + task, 'details': {'task': task, 'exec_times': 20, 'max_times': 20}}}

    def test_native_theme_entry_limit_is_an_intervention_goal_not_success(self):
        execution = {'executor': 'completed', 'events': [self.limit_event()]}
        plan = self.plan()
        plan['params']['theme'] = 'BlackFlow'
        with patch.object(roguelike, 'execute_core', return_value=execution):
            result = roguelike.run(self.settings, plan, folder=self.folder, owns_lock=True)
        self.assertEqual(result['executor'], 'error')
        self.assertEqual(result['goal_status'], 'theme_entry_blocked')
        self.assertEqual(result['theme_entry']['exec_times'], 20)
        self.assertEqual(errors.result_exit(result, 'roguelike'), 3)

    def test_explicit_other_theme_footer_is_reported_and_preserves_scene(self):
        words = [word('正在游玩其他主题，无法进入', (648, 635, 208, 18))]
        self.assertEqual(interpret(words)['state'], 'roguelike_theme_blocked')
        current = Mock()
        current.observe.return_value = {'state': 'roguelike_theme_blocked', 'words': words}
        result = recovery.recover(self.settings, 'resume', 'BlackFlow', vision=current, owns_lock=True, folder=self.folder)
        self.assertEqual(result['goal_status'], 'theme_entry_blocked')
        current.controller.post_click.assert_not_called()

    def test_other_native_stop_conditions_keep_their_original_contract(self):
        self.assertIsNone(roguelike.theme_entry_limit({'events': [self.limit_event('StageGuidance')]}))
        with patch.object(roguelike, 'execute_core', return_value={'executor': 'completed'}):
            result = roguelike.run(self.settings, self.plan(), folder=self.folder, owns_lock=True)
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual(result['goal_status'], 'native_stopped_before_requested_count')

    def test_recovery_theme_conflict_is_propagated_to_the_parent_goal(self):
        blocked = {'executor': 'error', 'goal_status': 'theme_entry_blocked', 'error': 'theme_entry_blocked: another theme active'}
        with patch.object(roguelike, 'execute_core', return_value={'executor': 'completed'}), \
                patch.object(recovery, 'recover', return_value=blocked):
            result = roguelike.run(self.settings, self.plan(attempts=1), folder=self.folder, owns_lock=True)
        self.assertEqual(result['executor'], 'error')
        self.assertEqual(errors.result_exit(result, 'roguelike'), 3)

    def test_theme_intervention_exit_precedes_a_previous_game_loss(self):
        result = {'executor': 'error', 'goal_status': 'theme_entry_blocked', 'game_result': 'failed'}
        self.assertEqual(errors.result_exit(result, 'roguelike'), 3)


class SanityFragmentTests(IsolatedTest):
    def test_region_conflict_triggers_wide_read_even_with_a_missing_full_frame_number(self):
        words = [word('理智/210', (777, 227, 104, 36)), word('0', source='home_sanity_value_ocr'),
                 word('90', source='home_sanity_value_ocr')]
        self.assertIsNotNone(home_sanity_extended_roi(words))

    def readings(self, passes=True):
        words = [word('理智/210', (777, 227, 104, 36)), word('4', (825, 145, 55, 61), score=.999994)]
        for box, score, mode in (([805, 128, 79, 92], .981542, 'normal'), ([805, 122, 79, 98], .997689, 'contrast')):
            words.append(word('94', box, score=score, source='home_sanity_value_ocr', **({'read_pass': mode} if passes else {})))
        return words

    def test_contained_fragment_yields_to_two_full_regional_reads(self):
        self.assertEqual(home_sanity(self.readings(), checked=True), (94, 210))

    def test_legacy_regional_records_keep_their_meaning(self):
        self.assertEqual(home_sanity(self.readings(passes=False), checked=True), (94, 210))

    def test_independent_full_value_conflict_stays_unknown(self):
        words = self.readings() + [word('84', (805, 122, 79, 98))]
        self.assertEqual(home_sanity(words, checked=True), (None, 210))

    def test_single_region_read_keeps_the_conflict_unconfirmed(self):
        self.assertEqual(home_sanity(self.readings()[:-1], checked=True), (None, 210))

    def test_spatially_separate_single_digit_is_not_silently_removed(self):
        words = self.readings()
        words[1]['box'] = [760, 145, 40, 60]
        self.assertEqual(home_sanity(words, checked=True), (None, 210))


class WheelVision:
    def __init__(self, value=56, actual=1):
        self.value, self.actual, self.stage = value, actual, 'details'
        self.hide_confirm = False
        self.changed_after_book = False
        self.changed_before_book = False
        self.clicked = []
        self.controller = Mock()

    def selection(self):
        words = [word('目标等级', (378, 407, 87, 28)), word(f'LV {self.value}', (657, 408, 72, 24)),
                 word(str(self.value), (848, 276, 154, 114)), word(str(self.value + 1), (846, 100, 147, 127)),
                 word(str(self.value - 1), (849, 448, 149, 126)), word('MAX 90', (1100, 168, 108, 23))]
        if self.stage == 'select':
            words.append(word('取消', (1164, 407, 48, 27)))
            if not self.hide_confirm:
                words.append(word('确定', (1164, 477, 49, 25)))
        else:
            words.append(word('提升等级', (1156, 591, 84, 24)))
        return {'state': 'unknown', 'words': words, 'matches': {}}

    def observe(self, **options):
        if self.stage == 'details':
            return {'state': 'navigable_page', 'words': [word('Target', (20, 450, 150, 40)),
                    word(f'LV {self.actual}', (900, 110, 80, 60))],
                    'matches': {'elite_2': {'box': [878, 253, 92, 45]}, 'level_enter': {'box': [1188, 125, 43, 35]}}}
        if options.get('name') == 'selected' and self.changed_before_book:
            self.value = 56
        return self.selection()

    def read_words(self, roi, **options):
        return []

    def click_match(self, target):
        text = target.get('text')
        self.clicked.append(text or 'enter')
        if text is None:
            self.stage = 'select'
        elif text == 'MAX 90':
            self.value = 90
        elif text.isdecimal():
            self.value = int(text)
        elif text == '确定':
            self.stage = 'confirm'
            if self.changed_after_book:
                self.value = 59
        elif text == '提升等级':
            self.actual, self.stage = self.value, 'details'


class LevelWheelTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.replace(leveling, 'RUNS', self.root / 'runs')
        self.replace(account, 'DATA', self.root / 'data')
        self.stack.enter_context(patch.object(leveling.time, 'sleep'))
        self.stack.enter_context(patch('maa_agent.accounts.guard.assert_clear'))

    def train(self, current):
        return leveling.level_operator(self.settings, 'Target', 60, vision=current,
                                       from_current=True, owns_lock=True, record=False)

    def test_four_neighbor_taps_reach_sixty_with_zero_swipes(self):
        current = WheelVision(56)
        current.stage = 'select'
        result = leveling.select_target(current, current.selection(), 60, 90, ())
        self.assertEqual(current.clicked, ['57', '58', '59', '60'])
        self.assertEqual(leveling.selected_level(result), 60)
        current.controller.post_swipe.assert_not_called()

    def test_left_target_and_selected_wheel_disagreement_is_unconfirmed(self):
        current = WheelVision(56)
        current.stage = 'select'
        observation = current.selection()
        observation['words'][1]['text'] = 'LV 60'
        self.assertIsNone(leveling.selected_level(observation))

    def test_regional_target_read_preserves_a_conflicting_wheel_value(self):
        current = WheelVision(56)
        current.stage = 'select'
        observation = current.selection()
        observation['words'][1]['text'] = 'LV 60'
        current.read_words = lambda roi, **options: [word('LV 60', (657, 408, 72, 24))]
        with self.assertRaises(ValueError):
            leveling.read_selection(current, observation)

    def test_both_confirmations_require_two_sided_evidence_after_conflict(self):
        for gate, expected in (('selected', []), ('before-spend', ['确定'])):
            for visible in (None, leveling.TARGET_ROI, leveling.WHEEL_ROI):
                with self.subTest(gate=gate, visible=visible):
                    current = WheelVision(60)
                    current.stage = 'select'

                    def observe(*, stage=gate, vision=current, **options):
                        page = vision.selection()
                        if options.get('name') == stage:
                            page['words'][1]['text'] = 'LV 61'
                        return page

                    def regional(roi, *, region=visible, vision=current, **options):
                        if roi != region:
                            return []
                        return [vision.selection()['words'][1 if roi == leveling.TARGET_ROI else 2]]

                    current.observe, current.read_words = observe, regional
                    with self.assertRaisesRegex(errors.InterventionRequired, 'level_selection_not_verified'):
                        leveling._confirm_selection(current, self.root, 60, ())
                    self.assertEqual(current.clicked, expected)
                    self.assertEqual(current.actual, 1)

    def test_two_agreeing_regional_readings_resolve_a_conflict_on_the_same_image(self):
        current = WheelVision(60)
        current.stage = 'select'
        page = current.selection()
        page['words'][1]['text'] = 'LV 61'
        current.last_image = object()
        current.read_words = Mock(side_effect=[[current.selection()['words'][i]] for i in (1, 2)])
        self.assertEqual(leveling.read_selection(current, page), 60)
        self.assertEqual([call.args[0] for call in current.read_words.call_args_list],
                         [leveling.TARGET_ROI, leveling.WHEEL_ROI])
        self.assertTrue(all(call.kwargs['image'] is current.last_image for call in current.read_words.call_args_list))

    def test_a_missing_reading_can_still_be_filled_by_the_regional_target_alone(self):
        current = WheelVision(60)
        current.read_words = Mock(return_value=[current.selection()['words'][1]])
        self.assertEqual(leveling.read_selection(current, {'words': []}), 60)
        current.read_words.assert_called_once_with(leveling.TARGET_ROI, contrast=False)

    def test_transient_sixty_does_not_end_settling_at_fifty_six(self):
        current = WheelVision(60)
        current.stage = 'select'
        initial = current.selection()
        def observe(**options):
            current.value = 56
            return current.selection()
        current.observe = observe
        observation, value = leveling.settled_selection(current, initial, ())
        self.assertEqual(value, 56)
        self.assertEqual(leveling.selected_level(observation), 56)

    def test_real_two_page_confirmation_spends_at_exact_goal(self):
        current = WheelVision(56)
        result = self.train(current)
        self.assertEqual(result['executor'], 'completed', result.get('error'))
        self.assertEqual(result['confirmed_facts'], {'level': 60, 'elite': 2})
        self.assertEqual(current.clicked[-2:], ['确定', '提升等级'])
        self.assertEqual(current.actual, 60)

    def test_large_preview_target_is_not_an_already_satisfied_actual_level(self):
        current = WheelVision(90, actual=1)
        result = self.train(current)
        self.assertEqual(result['status'], 'verified', result.get('error'))
        self.assertEqual(current.actual, 60)
        self.assertIn('提升等级', current.clicked)

    def test_missing_first_confirm_never_falls_through_to_spending(self):
        current = WheelVision(60)
        current.hide_confirm = True
        result = self.train(current)
        self.assertIn('level_book_confirm_not_verified', result['error'])
        self.assertEqual(current.actual, 1)
        self.assertNotIn('提升等级', current.clicked)

    def test_new_frame_change_before_first_confirmation_is_detected(self):
        current = WheelVision(60)
        current.changed_before_book = True
        result = self.train(current)
        self.assertIn('level_changed_before_confirmation', result['error'])
        self.assertNotIn('确定', current.clicked)
        self.assertEqual(current.actual, 1)

    def test_new_frame_change_after_book_confirmation_blocks_payment(self):
        current = WheelVision(60)
        current.changed_after_book = True
        result = self.train(current)
        self.assertIn('level_changed_before_confirmation', result['error'])
        self.assertIn('确定', current.clicked)
        self.assertNotIn('提升等级', current.clicked)
        self.assertEqual(current.actual, 1)

    def test_phase_capacity_fragment_is_distinct_from_the_current_level(self):
        observation = {'words': [word('90', (968, 168, 50, 30)), word('0/191', (986, 136, 58, 20))]}
        self.assertIsNone(leveling.current_level(observation))
        observation['words'].append(word('60', (900, 110, 80, 60)))
        self.assertEqual(leveling.current_level(observation), 60)

    def test_actual_level_goal_can_complete_before_opening_selector(self):
        current = WheelVision(1, actual=60)
        result = self.train(current)
        self.assertEqual(result['status'], 'already_satisfied')
        self.assertEqual(current.clicked, [])

    def test_cancellation_before_adjustment_sends_zero_inputs(self):
        current = WheelVision(56)
        current.stage = 'select'
        marker = self.root / 'cancel'
        marker.touch()
        with self.assertRaises(InterruptedError):
            leveling.select_target(current, current.selection(), 60, 90, (marker,))
        self.assertEqual(current.clicked, [])
