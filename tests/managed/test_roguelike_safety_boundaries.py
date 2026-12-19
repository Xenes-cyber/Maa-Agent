import io
import json
from unittest.mock import Mock, patch

from maa_agent.device.state import interpret
from maa_agent.device.templates import recovery_assets
from maa_agent.execution import native as native_core
from maa_agent.execution.events import completion_event
from maa_agent.managed import daemon, recovery, roguelike
from maa_agent.managed import roguelike_safety as safety

from maa_agent import errors
from tests.regression_helpers import IsolatedTest, settlement, word


def frame(state, words=None, matches=None):
    return {'state': state, 'words': words or [], 'matches': matches or {}}


def final_words(archive=False):
    words = [word('查看数据回溯', (62, 27, 159, 27)), word('风雪蔽目', (525, 64, 220, 71))]
    if archive:
        words.append(word('通讯记录已收录（3/3）', (808, 207, 202, 27), score=.9409))
    return words


def formation_frame(*, squad=False, missing=(), extra=(), labels=()):
    matches = {'roguelike_return': {'box': [19, 13, 142, 45]}}
    if squad:
        matches.update(roguelike_quick_formation={'box': [850, 40, 290, 46]},
                       roguelike_start_action={'box': [927, 625, 325, 77]})
        words = [word('快捷编队', (932, 40, 115, 40)), word('开始行动', (943, 631, 177, 60))]
    else:
        matches.update(roguelike_formation_confirm={'box': [1040, 630, 190, 48]},
                       roguelike_formation_clear={'box': [856, 640, 39, 38]})
        words = [word('快捷编队', (890, 31, 123, 38)), word('确认', (1110, 643, 72, 32))]
    words.extend(word(label) for label in labels)
    matches.update({key: {'box': [111, 111, 48, 48]} for key in extra})
    for key in missing:
        matches.pop(key)
    return {**interpret(words, {key: True for key in matches}), 'words': words, 'matches': matches}


class FormationHandoffTests(IsolatedTest):
    def test_recovery_assets_use_the_return_arrow_and_the_native_formation_regions(self):
        resource = self.root / 'resource'
        self.save(resource / 'tasks/Roguelike/base.json', {'Roguelike@ReturnToMap': {'template': 'Return.png'}})
        assets = recovery_assets(resource, 'Mizuki')
        self.assertEqual(assets['roguelike_return'], ('Return.png', [0, 0, 180, 80]))
        self.assertEqual(assets['roguelike_formation_clear'], ('RoguelikeQuickFormationClearAndReselect.png', [821, 608, 139, 112]))
        self.assertEqual(assets['roguelike_formation_confirm'][0], 'Roguelike@FormationConfirm.png')
        self.assertEqual(assets['roguelike_quick_formation'][0], 'Roguelike@QuickFormation.png')
        self.assertEqual(assets['roguelike_start_action'][0], 'Roguelike@StartAction.png')

    def test_each_page_needs_its_own_controls_and_no_conflicting_evidence(self):
        self.assertEqual(formation_frame()['state'], 'roguelike_operator_list')
        self.assertEqual(formation_frame(squad=True)['state'], 'roguelike_formation')
        for squad in (False, True):
            for control in formation_frame(squad=squad)['matches']:
                weak = formation_frame(squad=squad, missing=[control], extra=['menu'], labels=['干员'])
                self.assertNotIn(weak['state'], ('roguelike_operator_list', 'roguelike_formation', 'roguelike_map'))
            for extra in ('battle', 'battle_support', 'battle_formation_clear'):
                conflict = formation_frame(squad=squad, extra=[extra])
                self.assertNotIn(conflict['state'], ('roguelike_operator_list', 'roguelike_formation'))
            normal = formation_frame(squad=squad, labels=['助战干员', '编队1'])
            self.assertEqual(normal['state'], 'formation')
        self.assertNotEqual(formation_frame(extra=['roguelike_start_action'])['state'], 'roguelike_operator_list')

    def test_pause_requires_two_consecutive_matching_screens_and_never_sends_input(self):
        page = formation_frame()
        shots = [page, PermissionError('busy'), page, formation_frame(squad=True), page, page]
        with patch('maa_agent.device.ui_worker.single', side_effect=shots) as single, patch.object(safety.time, 'sleep'):
            pause = safety.verify_battle_pause(self.settings, self.root, 'Mizuki')
        self.assertTrue(pause['verified'])
        self.assertTrue(pause['requires_map_return'])
        self.assertEqual(pause['next'], 'return_to_map_before_resume')
        self.assertEqual(pause['observation']['state'], 'roguelike_operator_list')
        self.assertEqual(single.call_count, len(shots))
        self.assertTrue(all(call.args[1:3] == ('shot', []) and call.kwargs['recovery'] for call in single.call_args_list))

    def test_pause_rejects_an_ordinary_or_partially_visible_formation(self):
        clock = [0.]
        def shot(*args, **kwargs):
            clock[0] += 1
            return formation_frame(squad=True, labels=['助战干员']) if clock[0] == 1 else formation_frame(
                missing=['roguelike_formation_clear'], extra=['menu'], labels=['干员'])
        with patch('maa_agent.device.ui_worker.single', side_effect=shot), patch.object(safety.time, 'sleep'), \
                patch.object(safety.time, 'monotonic', side_effect=lambda: clock[0]):
            result = safety.verify_battle_pause(self.settings, self.root, 'Mizuki', timeout=3)
        self.assertFalse(result['verified'])

    def test_generic_home_navigation_never_uses_a_menu_behind_roguelike_formation(self):
        from maa_agent.device.vision import Vision
        observer = Vision.__new__(Vision)
        observer.observe = Mock(side_effect=[formation_frame(extra=['menu']), frame('home')])
        observer.click_match = Mock()
        with patch.object(safety.time, 'sleep'), self.assertRaisesRegex(ValueError, 'formation'):
            observer.home()
        observer.click_match.assert_not_called()


class EntrySafetyTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.observer = Mock()
        self.factory = self.stack.enter_context(patch.object(safety, 'capture', side_effect=lambda *args, **kwargs: self.observer.observe()))
        self.native = self.stack.enter_context(patch.object(safety, 'execute_core', return_value={'executor': 'completed'}))
        self.finalize = self.stack.enter_context(patch.object(safety, 'recover'))
        self.stack.enter_context(patch('maa_agent.accounts.guard.assert_clear'))
        self.plan = {'params': {'theme': 'Phantom', 'mode': 6, 'monthly_squad_check_comms': True}, 'resume': False}

    def prepare(self, *frames, **options):
        self.observer.observe.side_effect = frames
        return safety.prepare_entry(self.settings, self.plan, self.root / 'entry', **options)

    def test_existing_map_reward_and_hall_require_resume_without_inputs(self):
        for state in ('roguelike_map', 'roguelike_rewards', 'roguelike_battle_report', 'roguelike_hall_active'):
            with self.subTest(state=state), self.assertRaisesRegex(ValueError, 'resume_required'):
                self.prepare(frame(state))
        self.native.assert_not_called()
        self.finalize.assert_not_called()
        self.observer.controller.post_click.assert_not_called()

    def test_active_battle_retains_the_existing_controller_context(self):
        for resume in (True, False):
            self.plan['resume'] = resume
            with self.subTest(resume=resume), self.assertRaisesRegex(ValueError, 'battle_context_required'):
                self.prepare(frame('in_battle'))
        self.native.assert_not_called()

    def test_fresh_hall_keeps_the_native_goal_mode(self):
        original = json.loads(json.dumps(self.plan))
        result = self.prepare(frame('roguelike_hall_fresh'))
        self.assertEqual(result['route'], 'fresh_exploration')
        self.assertEqual(self.plan, original)
        self.native.assert_not_called()
        self.assertEqual(self.factory.call_args.args[2], 'Phantom')

    def test_home_navigation_uses_a_zero_start_guard_before_the_goal(self):
        result = self.prepare(frame('home'), frame('roguelike_hall_fresh'))
        self.assertTrue(result['verified'])
        params = self.native.call_args.args[1][0]['params']
        self.assertEqual((params['mode'], params['starts_count']), (0, 0))
        self.assertEqual(self.plan['params']['mode'], 6)
        overlay = self.native.call_args.kwargs['control']['resource_overlay']
        tasks = json.loads((self.root / 'entry/entry-resources/resource/tasks.json').read_text())
        self.assertIn('entry-resources', overlay)
        for name in ('Continue', 'StartExplore', 'ExitThenAbandon', 'Abandon'):
            guard = tasks['Phantom@Roguelike@' + name]
            self.assertEqual(guard['action'], 'DoNothing')
            self.assertNotIn('algorithm', guard)
        self.assertFalse(any('Stages' in name or 'GetDrops' in name for name in tasks['Phantom@Roguelike@Begin']['next']))

    def test_navigation_to_an_existing_exploration_stops_before_continue(self):
        with self.assertRaisesRegex(ValueError, 'resume_required'):
            self.prepare(frame('home'), frame('roguelike_hall_active'))
        self.finalize.assert_not_called()

    def test_completed_context_opens_and_commits_the_retained_settlement(self):
        self.finalize.return_value = {'executor': 'completed', 'settlement_committed': True,
                                     'after': frame('roguelike_hall_fresh')}
        result = self.prepare(frame('home'), frame('roguelike_hall_active'), finished_exploration=True)
        self.assertTrue(self.finalize.call_args.kwargs['finished_exploration'])
        self.assertNotIn('previous_completion', result)

    def test_uncommitted_collection_stops_before_any_new_goal(self):
        self.finalize.return_value = {'executor': 'error', 'settlement_committed': False}
        with self.assertRaisesRegex(ValueError, 'settlement_not_verified'):
            self.prepare(frame('roguelike_settlement_overview'))
        self.native.assert_not_called()

    def test_resume_of_a_finished_exploration_only_closes_that_exploration(self):
        self.plan.update(resume=True, requested_runs=1, startup=[])
        self.finalize.return_value = {'executor': 'completed', 'settlement_committed': True,
                                     'after': frame('roguelike_hall_fresh')}
        self.observer.observe.return_value = frame('roguelike_settlement_overview')
        with patch.object(roguelike, 'execute_core') as goal:
            result = roguelike.run(self.settings, self.plan, folder=self.root / 'run', owns_lock=True)
        self.assertEqual(result['goal_status'], 'existing_exploration_settled')
        self.assertEqual(len(result['settlements']), 1)
        goal.assert_not_called()

    def test_other_theme_progress_is_an_intervention_result(self):
        with self.assertRaisesRegex(ValueError, 'theme_entry_blocked'):
            self.prepare(frame('roguelike_theme_blocked'))
        self.native.assert_not_called()

    def test_explicit_resume_requires_fresh_map_after_return_from_formation(self):
        self.plan['resume'] = True
        self.finalize.return_value = {'executor': 'completed', 'recovered': True, 'after': frame('roguelike_map')}
        result = self.prepare(formation_frame())
        self.assertEqual(result['route'], 'preserved_exploration')
        self.assertEqual(result['after']['state'], 'roguelike_map')
        self.assertEqual(self.finalize.call_args.kwargs['expected_formation'], 'roguelike_operator_list')
        self.assertTrue(self.finalize.call_args.kwargs['allow_formation_return'])
        self.finalize.return_value['after'] = frame('unknown')
        with self.assertRaisesRegex(ValueError, 'formation_not_verified'):
            self.prepare(formation_frame())
        self.native.assert_not_called()

    def test_fresh_automatic_and_ordinary_formation_entries_never_go_back(self):
        with self.assertRaisesRegex(ValueError, 'resume_required'):
            self.prepare(formation_frame())
        self.plan['resume'] = True
        with self.assertRaisesRegex(ValueError, 'formation'):
            self.prepare(formation_frame(), automatic=True)
        for page in (formation_frame(squad=True, labels=['助战干员']), formation_frame(missing=['roguelike_return'])):
            with self.assertRaisesRegex(ValueError, 'formation'):
                self.prepare(page)
        self.finalize.assert_not_called()
        self.native.assert_not_called()

    def test_preserved_map_uses_the_original_mode(self):
        self.plan['resume'] = True
        result = self.prepare(frame('roguelike_map'))
        self.assertEqual(result['mode'], 6)
        self.assertEqual(result['route'], 'preserved_exploration')

    def test_recorded_hall_markers_precede_a_conflicting_start_template(self):
        words = [word('探索', (1052, 574, 68, 104)), word('放弃本次探索', (1060, 350, 162, 32)),
                 word('始于', (1028, 395, 46, 27)), word('驻足于', (1028, 431, 65, 25))]
        self.assertEqual(interpret(words, {'roguelike_start': True})['state'], 'roguelike_hall_active')

    def test_recorded_mizuki_vertical_start_label_is_a_fresh_hall(self):
        words = [word('开始', (1098, 536, 88, 46)), word('探索', (1081, 587, 141, 53))]
        self.assertEqual(interpret(words)['state'], 'roguelike_hall_fresh')


class CaptureWorkerContractTests(IsolatedTest):
    def test_capture_reuses_the_bounded_readonly_worker_with_theme_assets(self):
        with patch('maa_agent.device.ui_worker.single', return_value={'state': 'roguelike_hall_fresh'}) as single:
            safety.capture(self.settings, self.root, 'Sami', 14.2)
        self.assertEqual(single.call_args.args[1], 'shot')
        self.assertEqual(single.call_args.kwargs['timeout'], 15)
        self.assertTrue(single.call_args.kwargs['recovery'])
        self.assertEqual(single.call_args.kwargs['theme'], 'Sami')


class SettlementRecoveryTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.current = Mock()
        self.current.controller.post_click.return_value = Mock(done=True, succeeded=True)
        self.stack.enter_context(patch('maa_agent.accounts.guard.assert_clear'))
        self.stack.enter_context(patch.object(recovery.time, 'sleep'))

    def recover(self, *frames, **options):
        self.current.observe.side_effect = frames
        return recovery.recover(self.settings, options.pop('goal', 'settlement'), 'Sami', vision=self.current,
                                owns_lock=True, folder=self.root / 'recover', **options)

    def test_explicit_resume_recovery_returns_once_per_verified_page(self):
        operators, squad = formation_frame(), formation_frame(squad=True)
        squad['matches']['roguelike_return'] = {'box': [12, 12, 142, 45]}
        result = self.recover(operators, operators, operators, squad, squad, squad, frame('roguelike_map'),
                              goal='resume', allow_formation_return=True)
        self.assertTrue(result['recovered'], result)
        self.assertEqual(result['after']['state'], 'roguelike_map')
        self.assertEqual(result['actions'], ['back_from_operator_list', 'back_from_formation'])
        self.assertEqual([call.args[0]['box'] for call in self.current.click_match.call_args_list],
                         [[19, 13, 142, 45], [12, 12, 142, 45]])
        self.current.controller.post_click.assert_not_called()

    def test_formation_return_never_acts_automatically_or_on_weak_evidence(self):
        offscreen = formation_frame()
        offscreen['matches']['roguelike_return']['box'] = [920, 640, 145, 45]
        for initial, options in [(formation_frame(), {}), (formation_frame(), {'goal': 'home'}),
                                 (formation_frame(), {'goal': 'settlement'}),
                                 (offscreen, {'allow_formation_return': True}),
                                 (formation_frame(squad=True, labels=['助战干员']), {'allow_formation_return': True}),
                                 (formation_frame(missing=['roguelike_formation_clear']), {'allow_formation_return': True})]:
            result = self.recover(initial, initial, **{'goal': 'resume', **options})
            self.assertEqual(result['executor'], 'error')
            self.assertIn('formation', result['error'])
            self.assertFalse(result['recovered'])
        self.current.click_match.assert_not_called()

    def test_formation_return_stops_on_unexpected_page_or_reversed_sequence(self):
        operators, squad = formation_frame(), formation_frame(squad=True)
        for unexpected in (frame('unknown'), frame('roguelike_battle_report'), frame('in_battle'),
                           frame('daily_supplies'), operators):
            self.current.reset_mock()
            result = self.recover(operators, operators, squad, squad, unexpected, goal='resume', allow_formation_return=True)
            self.assertFalse(result['recovered'])
            self.assertIn('formation', result['error'])
            self.assertEqual(self.current.click_match.call_count, 2)
            self.current.controller.post_click.assert_not_called()

    def test_recorded_overview_and_archive_are_distinct_pages(self):
        self.assertEqual(interpret(final_words())['state'], 'roguelike_settlement_overview')
        self.assertEqual(interpret(final_words(True))['state'], 'roguelike_archive_settlement')
        self.assertEqual(interpret(final_words(), {'battle': True})['state'], 'in_battle')

    def test_recorded_right_arrow_and_final_check_commit_before_new_start(self):
        first = frame('roguelike_settlement_overview', final_words())
        last = frame('roguelike_archive_settlement', final_words(True))
        result = self.recover(first, first, last, last, frame('roguelike_hall_fresh'))
        self.assertTrue(result['settlement_committed'])
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual([call.args for call in self.current.controller.post_click.call_args_list], [(1225, 360), (640, 650)])
        self.assertEqual(result['collection_observation']['words'][-1]['text'], '通讯记录已收录（3/3）')
        self.assertEqual(result['collection_record']['collected'], 3)
        self.assertEqual(result['collection_record']['total'], 3)

    def test_sami_clear_ending_credits_confirm_and_overview_recognition(self):
        skip = word('SKIP >>', (1135, 34, 96, 34))
        self.assertEqual(interpret([skip])['state'], 'roguelike_ending_credits')
        self.assertEqual(interpret([skip], {'battle': True})['state'], 'in_battle')
        self.assertEqual(interpret([word('LOG', (40, 30, 60, 28)), skip])['state'], 'story_dialogue')
        self.assertEqual(interpret([word('HYPERGRYPH', (520, 340, 240, 40))])['state'], 'roguelike_ending_credits')
        self.assertNotEqual(interpret([word('HYPERGRYPH', (520, 340, 240, 40)), word('开始唤醒', (580, 520, 120, 40))])['state'],
                            'roguelike_ending_credits')
        self.assertEqual(interpret([word('探索结束', (540, 290, 200, 56))])['state'], 'roguelike_ending_confirm')
        self.assertEqual(interpret([word('查看数据回溯', (62, 27, 159, 27)), word('短暂光芒', (525, 64, 220, 71))])['state'],
                         'roguelike_settlement_overview')
        self.assertEqual(interpret([word('短暂光芒', (525, 64, 220, 71)), word('>>', (1210, 340, 45, 40))])['state'],
                         'roguelike_settlement_overview')
        self.assertEqual(interpret([word('查看数据回溯', (62, 27, 159, 27)), word('未知新结局', (525, 64, 220, 71)),
                                    word('>>', (1210, 340, 45, 40))])['state'],
                         'roguelike_settlement_overview')

    def test_sami_clear_ending_chain_recovers_credits_confirm_overview_and_archive(self):
        skip = word('SKIP >>', (1135, 34, 96, 34))
        credits = frame('roguelike_ending_credits', [skip])
        confirm = frame('roguelike_ending_confirm', [word('探索结束', (540, 290, 200, 56))])
        overview = frame('roguelike_settlement_overview',
                         [word('查看数据回溯', (62, 27, 159, 27)), word('短暂光芒', (525, 64, 220, 71))])
        archive = frame('roguelike_archive_settlement', final_words(True))
        for goal in ('settlement', 'resume'):
            self.current.reset_mock()
            with self.subTest(goal=goal):
                result = self.recover(credits, credits, confirm, overview, archive, frame('roguelike_hall_fresh'), goal=goal)
                self.assertEqual(result['executor'], 'completed')
                self.assertTrue(result['recovered'])
                self.assertTrue(result['settlement_committed'])
                self.assertEqual(result['actions'], [
                    'skip_ending_credits', 'confirm_ending_banner', 'advance_settlement_summary', 'confirm_final_settlement',
                ])
                self.current.click_match.assert_called_once_with(skip)
                self.assertEqual([call.args for call in self.current.controller.post_click.call_args_list],
                                 [(640, 650), (1225, 360), (640, 650)])

    def test_faded_ending_credits_wakes_skip_once_then_commits_to_hall(self):
        faded = frame('roguelike_ending_credits', [word('HYPERGRYPH', (520, 340, 240, 40))])
        skip = word('SKIP >>', (1135, 34, 96, 34))
        visible = frame('roguelike_ending_credits', [skip])
        confirm = frame('roguelike_ending_confirm', [word('探索结束', (540, 290, 200, 56))])
        result = self.recover(faded, visible, confirm, frame('roguelike_hall_fresh'), goal='resume')
        self.assertEqual(result['executor'], 'completed')
        self.assertTrue(result['settlement_committed'])
        self.assertEqual(result['actions'], ['wake_ending_skip', 'skip_ending_credits', 'confirm_ending_banner'])
        self.assertEqual([call.args for call in self.current.controller.post_click.call_args_list], [(640, 360), (640, 650)])
        self.current.click_match.assert_called_once_with(skip)

    def test_normal_score_page_uses_its_native_confirm_template(self):
        target = {'box': [620, 620, 40, 40], 'score': .99}
        result = self.recover(frame('roguelike_settlement', matches={'roguelike_score': target}), frame('roguelike_hall_fresh'))
        self.assertTrue(result['settlement_committed'])
        self.current.click_match.assert_called_once_with(target)
        self.current.controller.post_click.assert_not_called()

    def test_current_hall_requires_a_terminal_receipt_before_continue(self):
        result = self.recover(frame('roguelike_hall_active', [word('继续探索', (1052, 587, 164, 50))]))
        self.assertEqual(result['executor'], 'error')
        self.assertIn('resume_required', result['error'])
        self.current.click_match.assert_not_called()

    def test_retained_terminal_context_reopens_then_commits_the_archive(self):
        hall = frame('roguelike_hall_active', [word('继续探索', (1052, 587, 164, 50))])
        result = self.recover(hall, frame('roguelike_settlement_overview', final_words()),
                              frame('roguelike_archive_settlement', final_words(True)), frame('roguelike_hall_fresh'),
                              finished_exploration=True)
        self.assertTrue(result['settlement_committed'])
        self.assertEqual(self.current.click_match.call_count, 1)
        self.assertIn('open_completed_exploration', result['actions'])

    def test_home_without_terminal_context_keeps_hidden_exploration_untouched(self):
        result = self.recover(frame('home'))
        self.assertIn('settlement_context_required', result['error'])
        self.current.controller.post_click.assert_not_called()

    def test_sync_home_uses_the_retained_finished_context_for_guarded_entry(self):
        with patch.object(safety, 'prepare_entry', return_value={'verified': True, 'after': frame('roguelike_hall_fresh')}) as entry:
            result = self.recover(frame('home'), finished_exploration=True)
        self.assertTrue(result['settlement_committed'])
        self.assertTrue(entry.call_args.kwargs['finished_exploration'])

    def test_missing_final_confirmation_is_an_intervention_result(self):
        result = self.recover(frame('roguelike_settlement_overview', final_words()),
                              *[frame('unknown', [word('unclassified')])] * 3)
        self.assertFalse(result['settlement_committed'])
        self.assertEqual(result['executor'], 'error')
        self.assertEqual(errors.result_exit(result, 'recover'), 3)

    def test_cancel_during_home_recognition_precedes_success(self):
        def observed(**kwargs):
            (self.root / 'cancel').touch()
            return frame('home')
        self.current.observe.side_effect = observed
        result = recovery.recover(self.settings, 'home', vision=self.current, owns_lock=True,
                                  folder=self.root / 'recover', cancel_paths=(self.root / 'cancel',))
        self.assertEqual(result['executor'], 'cancelled')
        self.assertFalse(result['recovered'])

    def test_expired_observation_preserves_announcement(self):
        clock = [0]
        def observed(**kwargs):
            clock[0] = 12
            return frame('announcement', matches={'announcement_close': {'box': [1175, 40, 58, 58]}})
        self.current.observe.side_effect = observed
        with patch.object(recovery.time, 'monotonic', side_effect=lambda: clock[0]):
            result = recovery.recover(self.settings, 'home', vision=self.current, owns_lock=True,
                                      folder=self.root / 'recover', timeout=10)
        self.assertIn('recovery_transition_timeout', result['error'])
        self.assertEqual(result['after']['state'], 'announcement')
        self.current.click_match.assert_not_called()

    def test_cancel_after_observation_precedes_final_confirmation(self):
        def observed(**kwargs):
            (self.root / 'cancel').touch()
            return frame('roguelike_archive_settlement', final_words(True))
        self.current.observe.side_effect = observed
        result = recovery.recover(self.settings, 'settlement', 'Sami', vision=self.current, owns_lock=True,
                                  folder=self.root / 'recover', cancel_paths=(self.root / 'cancel',))
        self.assertEqual(result['executor'], 'cancelled')
        self.current.controller.post_click.assert_not_called()

    def test_native_confirm_filename_follows_the_theme_resource_definition(self):
        resource = self.root / 'resource'
        self.save(resource / 'tasks/Roguelike/Sami.json', {'Sami@RoguelikeSettlementConfirm': {'template': 'RoguelikeSettlementConfirm.png'}})
        self.save(resource / 'tasks/Roguelike/Phantom.json', {'Phantom@Roguelike@GamePass': {'template': ['ending1.png', 'ending4.png']}})
        self.assertEqual(recovery_assets(resource, 'Sami')['roguelike_score'][0], 'RoguelikeSettlementConfirm.png')
        self.assertEqual(recovery_assets(resource, 'Phantom')['roguelike_pass'][0], ['ending1.png', 'ending4.png'])

    def test_retained_old_boundary_does_not_turn_a_live_map_into_a_final_page(self):
        result = self.recover(frame('roguelike_map', matches={'roguelike_back': {'box': [21, 9, 48, 49]}}),
                              finished_exploration=True)
        self.assertFalse(result['settlement_committed'])
        self.assertEqual(result['executor'], 'error')
        self.current.click_match.assert_not_called()
        self.current.home.assert_not_called()

    def test_from_run_uses_the_last_boundary_instead_of_an_earlier_success(self):
        folder = self.root / ('a' * 32)
        self.save(folder / 'request.json', {'context': {'kind': 'roguelike', 'theme': 'Sami'}})
        self.save(folder / 'result.json', {'phases': [{'execution': {'at_exploration_boundary': True}},
                                                    {'execution': {'at_exploration_boundary': False}}]})
        with patch('maa_agent.execution.runner.run_folder', return_value=folder), self.assertRaisesRegex(ValueError, 'settlement_context_required'):
            recovery.finished_context(folder.name)
        self.save(folder / 'result.json', {'phases': [{'execution': {'at_exploration_boundary': True}}]})
        with patch('maa_agent.execution.runner.run_folder', return_value=folder):
            self.assertEqual(recovery.finished_context(folder.name), 'Sami')

    def test_visual_final_page_after_battle_is_also_a_retained_terminal_context(self):
        folder = self.root / ('a' * 32)
        self.save(folder / 'request.json', {'context': {'kind': 'roguelike', 'theme': 'Sami'}})
        self.save(folder / 'result.json', {'battle_pause': {'verified': True,
                                                           'observation': frame('roguelike_settlement_overview')}})
        with patch('maa_agent.execution.runner.run_folder', return_value=folder):
            self.assertEqual(recovery.finished_context(folder.name), 'Sami')


class BattleBoundaryTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.session = native_core.NativeSession(self.settings, self.root)
        self.session.log = io.StringIO()
        self.session.connection_log = io.StringIO()
        self.session.lib = Mock()

    def combat_end(self):
        self.session._receive(20003, json.dumps({'what': 'RoguelikeCombatEnd', 'taskchain': 'Roguelike',
                              'class': 'asst::RoguelikeBattleTaskPlugin', 'subtask': 'RoguelikeBattleTask', 'details': {}}).encode(), None)

    def test_native_combat_end_arms_battle_pause_without_stopping_inside_callback(self):
        marker = self.root / 'stop-after-battle'
        marker.touch()
        self.session.battle_marker = marker
        self.combat_end()
        self.assertTrue(self.session.battle_stop.is_set())
        self.assertEqual(self.session.roguelike_settlements, [])
        self.assertTrue(completion_event(self.session.last_combat_end))
        self.session.lib.AsstStop.assert_not_called()

    def test_exploration_stop_still_waits_beyond_an_individual_battle(self):
        self.session.boundary_marker = self.root / 'stop-after-current'
        self.session.boundary_marker.touch()
        self.combat_end()
        self.assertFalse(self.session.boundary_stop.is_set())
        self.assertFalse(self.session.battle_stop.is_set())

    def test_next_battle_clears_the_previous_safe_window(self):
        self.combat_end()
        self.session._receive(20001, b'{"details":{"task":"StartAction"}}', None)
        self.assertFalse(self.session.at_battle_boundary)

    def test_visual_handoff_uses_readonly_capture_and_requires_a_postbattle_page(self):
        current = Mock()
        current.observe.side_effect = [frame('in_battle'), frame('roguelike_battle_report')]
        with patch.object(safety, 'capture', side_effect=lambda *args, **kwargs: current.observe()) as factory, \
                patch.object(safety.time, 'sleep'), patch('maa_agent.accounts.guard.assert_clear'):
            result = safety.verify_battle_pause(self.settings, self.root, 'Phantom')
        self.assertTrue(result['verified'])
        self.assertEqual(factory.call_args.args[2], 'Phantom')
        current.controller.post_click.assert_not_called()

    def test_pause_retries_cold_shots_in_separate_directories(self):
        clock = [0.]
        shots = iter([PermissionError(13, 'locked'), {'error': 'worker timed out'}, frame('roguelike_rewards')])
        def shot(*args, **kwargs):
            clock[0] += 13
            result = next(shots)
            if isinstance(result, Exception):
                raise result
            return result
        with patch('maa_agent.device.ui_worker.single', side_effect=shot) as single, patch('maa_agent.accounts.guard.assert_clear'), \
                patch.object(safety.time, 'monotonic', side_effect=lambda: clock[0]), patch.object(safety.time, 'sleep'):
            result = safety.verify_battle_pause(self.settings, self.root, 'Sami')
        self.assertTrue(result['verified'])
        self.assertEqual(len({call.kwargs['folder'] for call in single.call_args_list}), 3)
        self.assertTrue(all(call.args[1] == 'shot' for call in single.call_args_list))

    def test_pause_exhaustion_preserves_error_and_cancellation(self):
        clock = [0.]
        with patch.object(safety, 'capture', side_effect=PermissionError(13, 'result locked')), \
                patch.object(safety.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch.object(safety.time, 'sleep', side_effect=lambda t: clock.__setitem__(0, clock[0] + t)), \
                patch('maa_agent.accounts.guard.assert_clear'):
            result = safety.verify_battle_pause(self.settings, self.root, 'Sami', timeout=1)
            self.assertFalse(result['verified'])
            self.assertIn('result locked', result['error'])
            marker = self.root / 'cancel'
            marker.touch()
            with self.assertRaises(InterruptedError):
                safety.verify_battle_pause(self.settings, self.root, 'Sami', cancel_paths=(marker,))

    def test_latest_stop_boundary_replaces_the_previous_request(self):
        folder = self.root / ('a' * 32)
        self.save(folder / 'request.json', {'context': {'kind': 'roguelike'}, 'plan': {}})
        self.save(folder / 'result.json', {'executor': 'running'})
        self.save(folder / 'host.json', {})
        with patch.object(roguelike, 'run_folder', return_value=folder), patch.object(daemon, 'run_folder', return_value=folder):
            roguelike.stop_after_current(folder.name)
            result = daemon.stop(folder.name, after_battle=True)
        self.assertEqual(result['stop_after_battle'], 'armed')
        self.assertTrue((folder / 'stop-after-battle').is_file())
        self.assertFalse((folder / 'stop-after-current').exists())
        self.assertEqual(errors.result_exit(result, 'daemon', 'stop'), 0)

    def test_raw_core_task_requires_a_managed_owner_for_new_pause_requests(self):
        folder = self.root / ('a' * 32)
        self.save(folder / 'request.json', {'context': {'kind': 'roguelike'}})
        with patch.object(roguelike, 'run_folder', return_value=folder), self.assertRaisesRegex(ValueError, 'managed_run_required'):
            roguelike.stop_after_battle(folder.name)

    def test_parent_returns_after_verified_pause_and_preserves_prior_exploration_facts(self):
        plan = {'params': {'theme': 'Phantom', 'mode': 6}, 'resume': True, 'requested_runs': 20, 'startup': []}
        native = {'executor': 'completed', 'stopped_after_battle': True, 'roguelike_settlements': [settlement()]}
        with patch.object(roguelike, 'prepare_entry', return_value={'verified': True}), \
                patch.object(roguelike, 'resume_overlay', return_value=self.root / 'overlay'), \
                patch.object(roguelike, 'execute_core', return_value=native) as execute, \
                patch.object(roguelike, 'verify_battle_pause', return_value={'verified': True}), \
                patch.object(recovery, 'recover') as recover:
            result = roguelike.run(self.settings, plan, folder=self.root / 'run', owns_lock=True, stop_battle=True)
        self.assertTrue(result['stopped_after_battle'])
        self.assertEqual(len(result['settlements']), 1)
        self.assertIn('stop_after_battle', execute.call_args.kwargs['control'])
        self.assertTrue((self.root / 'run/stop-after-battle').is_file())
        recover.assert_not_called()

    def test_main_loop_stops_native_execution_after_the_callback_returns(self):
        api = self.session.lib
        api.AsstAppendTask.return_value = 1
        api.AsstGetVersion.return_value = b'fixture'
        api.AsstRunning.return_value = True
        self.session.handle = 1
        marker = self.root / 'stop-after-battle'
        marker.touch()
        def start(handle):
            self.combat_end()
            api.AsstStop.assert_not_called()
            return True
        def stop(handle):
            api.AsstRunning.return_value = False
            self.session._receive(10004, b'{"taskchain":"Roguelike"}', None)
            return True
        api.AsstStart.side_effect, api.AsstStop.side_effect = start, stop
        result = self.session.execute([{'type': 'Roguelike', 'params': {'mode': 6}}], self.root,
                                       control={'stop_after_battle': str(marker)})
        api.AsstStop.assert_called_once()
        self.assertTrue(result['stopped_after_battle'])
        self.assertEqual(result['last_combat_end']['body']['what'], 'RoguelikeCombatEnd')
        self.assertEqual(result['executor'], 'completed')

    def test_unverified_battle_pause_is_reported_without_attempting_recovery(self):
        plan = {'params': {'theme': 'Phantom'}, 'resume': True, 'requested_runs': 1, 'startup': []}
        with patch.object(roguelike, 'prepare_entry', return_value={'verified': True}), \
                patch.object(roguelike, 'resume_overlay', return_value=self.root / 'overlay'), \
                patch.object(roguelike, 'execute_core', return_value={'executor': 'completed', 'stopped_after_battle': True}), \
                patch.object(roguelike, 'verify_battle_pause', return_value={'verified': False, 'error': 'battle_pause_not_verified'}), \
                patch.object(recovery, 'recover') as recover:
            result = roguelike.run(self.settings, plan, folder=self.root / 'run', owns_lock=True)
        self.assertEqual(errors.result_exit(result, 'roguelike'), 3)
        recover.assert_not_called()

    def test_postbattle_home_handoff_uses_only_verified_back_controls(self):
        from maa_agent.device.vision import Vision
        current = Vision.__new__(Vision)
        current.settings = self.settings
        back = {'box': [21, 9, 48, 49]}
        current.observe = Mock(side_effect=[frame('roguelike_rewards', matches={'roguelike_back': back}),
                                            frame('roguelike_hall_active', matches={'roguelike_back': back}), frame('home')])
        current.click_match = Mock()
        with patch('maa_agent.accounts.guard.assert_clear'), patch('maa_agent.device.vision.time.sleep'):
            result = current.home()
        self.assertEqual(result['state'], 'home')
        self.assertEqual(current.click_match.call_count, 2)
        self.assertTrue(all(call.args[0] == back for call in current.click_match.call_args_list))

    def test_recovered_ending_settlement_counts_completed_run_and_continues_unattended(self):
        plan = {'params': {'theme': 'Sami', 'mode': 0}, 'resume': False, 'requested_runs': 2, 'startup': []}
        entries = []
        def fake_entry(settings, step_plan, folder, **kwargs):
            entries.append((step_plan['resume'], kwargs.get('finished_exploration')))
            return {'verified': True, 'after': frame('roguelike_hall_fresh')}
        executions = [
            {'executor': 'completed', 'roguelike_settlements': [], 'at_exploration_boundary': False},
            {'executor': 'completed', 'roguelike_settlements': [settlement()], 'at_exploration_boundary': True},
        ]
        recovered = {'executor': 'completed', 'recovered': True, 'settlement_committed': True,
                     'actions': ['skip_ending_credits', 'confirm_ending_banner', 'advance_settlement_summary',
                                 'confirm_final_settlement'],
                     'after': frame('roguelike_hall_fresh')}
        with patch.object(roguelike, 'prepare_entry', side_effect=fake_entry), \
                patch.object(roguelike, 'execute_core', side_effect=executions), \
                patch.object(recovery, 'recover', return_value=recovered) as recover:
            result = roguelike.run(self.settings, plan, folder=self.root / 'run', owns_lock=True)
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual(len(result['settlements']), 2)
        self.assertEqual(result['settlements'][0]['source'], 'recovered_settlement')
        self.assertEqual(entries, [(False, False), (False, True)])
        recover.assert_called_once()
