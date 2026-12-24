"""Offline callback and OCR fixtures for managed roguelike boundaries."""
import json
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from maa_agent.device.state import interpret
from maa_agent.errors import InterventionRequired
from maa_agent.execution import core, native
from maa_agent.managed import progress, recovery, roguelike
from maa_agent.managed import roguelike_safety as safety

from tests.regression_helpers import IsolatedTest, settlement, word

EXIT = ('GamePass', 'ClickToStartPoint')


def event(task, counter=1, y=24):
    result = {'template': 'Sarkaz@Roguelike@GamePass.png', 'rect': [543, y, 185, 120]} if task.endswith('GamePass') else {}
    return {'taskchain': 'Roguelike', 'details': {'task': task, 'exec_times': counter, 'result': result}}


class CycleTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.elapsed = 0
        self.replace(progress, 'time', SimpleNamespace(monotonic=lambda: self.elapsed))

    def test_long_battle_polling_does_not_stall_or_mask_a_later_settlement_loop(self):
        monitor = progress.Progress()
        monitor.feed(20003, {'what': 'RoguelikeBattleStart'})
        polls = ('BattlePause', 'BattlePause', 'BattleCancelSelection')
        for i, task in enumerate(polls * 40):
            self.elapsed = i
            body = event(task, i + 1)
            body['details']['result'] = {'rect': [], 'template': ''}
            monitor.feed(20001, body)
            status = monitor.state()
            self.assertFalse(status['stalled'])
            self.assertIsNone(status['repeated_cycle'])
            self.assertEqual(status['last_progress_seconds_ago'], 0)

        # A missing CombatEnd callback must not disable the next watchdog interval.
        for task in EXIT * 30:
            self.elapsed += 2
            monitor.feed(20001, event(task))
        self.assertEqual(monitor.state()['stall_reason'], 'settlement_exit_loop')

    def test_recorded_sarkaz_loop_ignores_debug_callbacks_and_cumulative_counts(self):
        monitor = progress.Progress()
        for i in range(31):
            self.elapsed = 4 * i
            monitor.feed(20001, {'subtask': 'RoguelikeDebugTask', 'details': {}})
            monitor.feed(20001, event('GamePass', i + 1, 18 if not i else 24))
            monitor.feed(20002, event('GamePass', i + 1))
            monitor.feed(20001, event('ClickToStartPoint', i + 13))
            monitor.feed(2, {'what': 'ScreencapCost'})
            if i < 30:
                self.assertFalse(monitor.state()['stalled'])
        status = monitor.state()
        self.assertTrue(status['stalled'])
        self.assertEqual(status['stall_reason'], 'settlement_exit_loop')
        self.assertEqual(status['repeated_cycle']['period'], 2)
        self.assertCountEqual(status['repeated_cycle']['tasks'], EXIT)
        self.assertEqual(status['repeated_cycle']['repeats'], 30)
        self.assertEqual(status['repeated_step']['task'], 'ClickToStartPoint')

    def test_periods_one_to_three_need_both_limits_and_match_stable_targets(self):
        for pattern in [('GetDrop',), ('ClickToStartPoint',), ('A', 'B'), ('A', 'B', 'C'), ('A', 'A', 'B'),
                        EXIT, (*EXIT, 'ClickToStartPoint')]:
            with self.subTest(pattern=pattern):
                self.elapsed = 0
                monitor = progress.Progress(repeats=3, seconds=10)
                for i, task in enumerate(pattern * 3):
                    monitor.feed(20001, event('Sarkaz@Roguelike@' + task, i * 100, 24 + i % 5))
                self.assertFalse(monitor.state()['stalled'])
                self.elapsed = 10
                status = monitor.state()
                self.assertTrue(status['stalled'])
                self.assertEqual(status['repeated_cycle'], {'period': len(pattern), 'tasks': list(pattern), 'repeats': 3})
                reason = 'settlement_exit_loop' if 'GamePass' in pattern else 'repeated_task_cycle'
                self.assertEqual(status['stall_reason'], reason)
                monitor.feed(20001, event('NewTask'))
                self.assertIsNone(monitor.state()['repeated_cycle'])
                self.assertFalse(monitor.state()['stalled'])

    def test_zero_disables_both_generic_and_settlement_watchdogs(self):
        for repeats, seconds in ((0, 1), (2, 0)):
            monitor = progress.Progress(repeats, seconds)
            for task in EXIT * 50:
                monitor.feed(20001, event(task))
                self.elapsed += 3
            self.assertFalse(monitor.state()['stalled'])

    def test_distinct_targets_and_an_unrelated_task_chain_cannot_confirm_an_exit(self):
        monitor = progress.Progress(repeats=3, seconds=1)
        for i in range(20):
            monitor.feed(20001, event('GamePass', i, 20 + 5 * i))
            monitor.feed(20001, event('ClickToStartPoint', 700 + i))
            self.elapsed += 10
            self.assertFalse(monitor.state()['stalled'])
        for task in EXIT * 10:
            monitor.feed(20001, {**event(task), 'taskchain': 'Fight'})
        self.assertFalse(monitor.state()['stalled'])

    def test_progress_signals_and_new_explorations_break_cycles(self):
        monitor = progress.Progress(repeats=3, seconds=1)
        signals = ('RoguelikeStageInfo', 'StageInfo', 'RoguelikeSettlement', 'RoguelikeFloorChange',
                   'RoguelikeBattleStart', 'RoguelikeCombatEnd', 'RoguelikeEvent', 'RoguelikeEventSelected', 'RoguelikeRecruit')
        for signal in signals:
            for _ in range(3):
                for task in EXIT * 2:
                    monitor.feed(20001, event(task))
                    self.elapsed += 5
                    self.assertFalse(monitor.state()['stalled'])
                monitor.feed(20003, {'what': signal, 'details': {'stage': '5'}})
                self.assertIsNone(monitor.state()['repeated_step'])
        for task in ('StartExplore', 'GamePass', 'ClickToStartPoint') * 10:
            monitor.feed(20001, event(task))
            self.assertFalse(monitor.state()['stalled'])


def page(words, **matches):
    return {**interpret(words, matches), 'words': words, 'matches': matches}


HEADER = word('查看数据回溯', (99, 33, 120, 20))
TITLE = word('憧憬未来', (551, 98, 180, 46))
OBJECTIVE = word('探索目标已完成', (748, 219, 166, 24))
REWARD = word('获得物资', (585, 137, 108, 33), score=.999811)
FRESH = {'state': 'roguelike_hall_fresh'}


class SarkazSettlementTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.stack.enter_context(patch('maa_agent.accounts.guard.assert_clear'))
        self.stack.enter_context(patch.object(recovery.time, 'sleep'))
        self.vision = Mock()
        self.vision.controller.post_click.return_value = Mock(done=True, succeeded=True)

    def recover(self, *frames, goal='settlement', **options):
        self.vision.observe.side_effect = frames
        return recovery.recover(self.settings, goal, 'Sarkaz', vision=self.vision, owns_lock=True,
                                folder=self.root / 'recover', **options)

    def test_objective_and_reward_anchors_survive_partial_ocr_and_conflicting_templates(self):
        for words in ([HEADER, TITLE, OBJECTIVE], [HEADER, word('探索目标未完成', (747, 218, 166, 23))],
                      [TITLE, OBJECTIVE]):
            self.assertEqual(interpret(words)['state'], 'roguelike_settlement')
        self.assertEqual(interpret([HEADER, TITLE])['state'], 'roguelike_settlement_overview')
        for words in ([REWARD], [word('获得', (585, 137, 52, 33)), word('物资', (639, 137, 54, 33))]):
            self.assertEqual(interpret(words, {'roguelike_pass': True, 'roguelike_score': True})['state'], 'reward')
        self.assertEqual(interpret([TITLE])['state'], 'unknown')
        self.assertEqual(interpret([TITLE, OBJECTIVE, REWARD], {'battle': True})['state'], 'in_battle')
        for label, state in (('开始探索', 'roguelike_hall_fresh'), ('继续探索', 'roguelike_hall_active')):
            words = [HEADER, TITLE, OBJECTIVE, word(label, (1020, 550, 160, 48))]
            self.assertEqual(interpret(words, {'roguelike_pass': True})['state'], state)

    def test_confirm_then_dismiss_once_and_wait_for_verified_exit(self):
        for goal in ('settlement', 'resume'):
            self.vision.reset_mock()
            ending = page([HEADER, TITLE, OBJECTIVE])
            popup = page([REWARD], roguelike_pass=True)
            result = self.recover(ending, ending, *([popup] * 8), {'state': 'roguelike_hall_active'}, FRESH, goal=goal)
            self.assertEqual(result['executor'], 'completed', result)
            self.assertTrue(result['settlement_committed'])
            self.assertEqual(result['after'], FRESH)
            self.assertEqual(self.vision.controller.post_click.call_args_list, [call(640, 665), call(640, 640)])

    def test_unfinished_objective_without_reward_and_true_overview_with_arrow(self):
        overview = page([HEADER, TITLE, word('>>', (1202, 340, 45, 40))])
        unfinished = page([HEADER, word('探索目标未完成', (747, 218, 166, 23))])
        result = self.recover(overview, unfinished, FRESH)
        self.assertTrue(result['settlement_committed'])
        self.assertEqual(self.vision.controller.post_click.call_args_list, [call(1225, 360), call(640, 665)])

    def test_reward_after_six_verified_ending_actions_has_its_own_single_dismissal(self):
        hall = page([word('继续探索', (1052, 587, 164, 50))])
        faded = page([word('HYPERGRYPH', (520, 340, 240, 40))])
        credits = page([word('SKIP >>', (1135, 34, 96, 34))])
        banner = page([word('探索结束', (540, 290, 200, 56))])
        overview = page([HEADER, TITLE, word('>>', (1202, 340, 45, 40))])
        result = self.recover(hall, faded, credits, banner, overview, page([HEADER, TITLE, OBJECTIVE]),
                              page([REWARD]), page([REWARD]), FRESH, finished_exploration=True)
        self.assertTrue(result['settlement_committed'], result)
        self.assertEqual(len(result['actions']), 7)
        self.assertEqual(self.vision.controller.post_click.call_args_list[-2:], [call(640, 665), call(640, 640)])

    def test_objective_uses_the_fixed_check_and_ordinary_scores_keep_the_native_target(self):
        target = {'box': [611, 634, 58, 58]}
        result = self.recover(page([HEADER, TITLE, OBJECTIVE], roguelike_score=target), FRESH)
        self.assertTrue(result['settlement_committed'])
        self.vision.controller.post_click.assert_called_once_with(640, 665)
        self.vision.click_match.assert_not_called()
        self.vision.reset_mock()
        result = self.recover(page([], roguelike_score=target), FRESH)
        self.assertTrue(result['settlement_committed'])
        self.vision.click_match.assert_called_once_with(target)
        self.vision.controller.post_click.assert_not_called()

    def test_a_reward_alone_requires_terminal_context(self):
        popup = page([REWARD])
        self.assertFalse(self.recover(popup, goal='resume')['recovered'])
        self.vision.controller.post_click.assert_not_called()
        result = self.recover(popup, FRESH, finished_exploration=True)
        self.assertTrue(result['settlement_committed'])
        self.vision.controller.post_click.assert_called_once_with(640, 640)

    def test_cancel_after_popup_recognition_prevents_confirmation_and_commit(self):
        cancel = self.root / 'cancel'
        def observed(**kwargs):
            if self.vision.observe.call_count == 1:
                return page([HEADER, TITLE])
            cancel.touch()
            return page([REWARD])
        self.vision.observe.side_effect = observed
        result = recovery.recover(self.settings, 'settlement', 'Sarkaz', vision=self.vision,
                                  owns_lock=True, folder=self.root / 'recover', cancel_paths=(cancel,))
        self.assertEqual(result['executor'], 'cancelled')
        self.assertFalse(result['settlement_committed'])
        self.vision.controller.post_click.assert_called_once_with(640, 665)


class SettlementHandoffTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.stack.enter_context(patch('maa_agent.accounts.guard.assert_clear'))
        self.entry = self.stack.enter_context(patch.object(roguelike, 'prepare_entry', return_value={'verified': True}))
        self.execute = self.stack.enter_context(patch.object(roguelike, 'execute_core'))
        self.recover = self.stack.enter_context(patch.object(recovery, 'recover', return_value={
            'executor': 'completed', 'recovered': True, 'settlement_committed': True, 'after': FRESH}))

    def test_native_monitor_stops_before_handoff_and_preserves_trigger_across_late_callback(self):
        plan = roguelike.task_plan(theme='Sarkaz')
        plan['watchdog'] = {'repeats': 3, 'seconds': 10}
        elapsed = [0]
        self.replace(progress, 'time', SimpleNamespace(monotonic=lambda: elapsed[0]))
        session = native.NativeSession(self.settings, self.root, connect=False)
        api = Mock()
        api.AsstGetVersion.return_value = b'fixture'
        api.AsstAppendTask.return_value = 1
        api.AsstRunning.return_value = True
        session.lib, session.handle = api, 1
        self.replace(session, '_capture_failure', Mock(return_value=None))
        def start(handle):
            for task in EXIT * 3:
                session._receive(20001, json.dumps(event(task)).encode(), None)
                elapsed[0] += 2
            return True
        def stop(handle):
            self.recover.assert_not_called()
            session._receive(20003, b'{"what":"RoguelikeEvent","details":{}}', None)
            session.terminal.set()
            return True
        api.AsstStart.side_effect = start
        api.AsstStop.side_effect = stop
        def execute(settings, tasks, folder, timeout, **options):
            receipt = session.execute(tasks, folder, timeout, **options)
            api.AsstStop.assert_called_once()
            self.assertEqual(receipt['executor'], 'stalled')
            self.save(folder / 'native-result.json', receipt)
            return core._read_execution(folder)
        self.execute.side_effect = execute
        result = roguelike.run(self.settings, plan, folder=self.root / 'run', owns_lock=True)
        self.assertEqual(result['executor'], 'completed', result)
        self.assertEqual(result['game_result'], 'unknown')
        self.assertEqual(result['settlements'][0]['source'], 'recovered_settlement')
        self.assertTrue(result['phases'][0]['execution']['at_exploration_boundary'])
        self.recover.assert_called_once()
        self.assertEqual(self.recover.call_args.args[1:], ('settlement', 'Sarkaz'))
        self.assertTrue(self.recover.call_args.kwargs['finished_exploration'])
        self.assertTrue(self.recover.call_args.kwargs['owns_lock'])

    def stalled(self, **fields):
        return {'executor': 'stalled', 'error': 'no_progress',
                'progress': {'stalled': True, 'stall_reason': 'settlement_exit_loop'}, **fields}

    def test_last_native_boundary_is_closed_without_double_counting(self):
        plan = roguelike.task_plan(mode=7, theme='Sarkaz')
        self.execute.return_value = self.stalled(at_exploration_boundary=True, roguelike_settlements=[settlement()])
        self.recover.return_value.update(recovered=False, status='already_closed')
        result = roguelike.run(self.settings, plan, folder=self.root / 'run', owns_lock=True)
        self.recover.assert_called_once()
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual(result['settlements'], [settlement()])
        self.assertEqual(result['game_result'], 'full_clear')

    def test_recovery_keeps_previous_mode_zero_receipts_and_counts_the_current_exit_once(self):
        plan = roguelike.task_plan(theme='Sarkaz', times=2)
        self.execute.return_value = self.stalled(at_exploration_boundary=False, roguelike_settlements=[settlement()])
        result = roguelike.run(self.settings, plan, folder=self.root / 'run', owns_lock=True)
        self.execute.assert_called_once()
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual(len(result['settlements']), 2)
        self.assertEqual(result['game_result'], 'unknown')

    def test_next_phase_needs_a_committed_exit_and_only_runs_the_remaining_count(self):
        plan = roguelike.task_plan(theme='Sarkaz', mode=7, times=2)
        self.execute.side_effect = [self.stalled(at_exploration_boundary=True, roguelike_settlements=[settlement()]),
                                    {'executor': 'completed', 'roguelike_settlements': [settlement(2)]}]
        result = roguelike.run(self.settings, plan, folder=self.root / 'run', owns_lock=True)
        self.assertEqual(result['settlements'], [settlement(), settlement(2)])
        self.assertTrue(self.entry.call_args.kwargs['finished_exploration'])
        self.assertFalse(self.entry.call_args.args[1]['resume'])
        self.assertEqual(self.execute.call_args.args[1][0]['params']['starts_count'], 1)
        self.assertTrue(self.execute.call_args.kwargs['control']['at_exploration_boundary'])

    def test_unverified_exit_preserves_the_stall_even_if_a_prompt_was_dismissed(self):
        plan = roguelike.task_plan(theme='Sarkaz', times=2)
        self.execute.return_value = self.stalled()
        self.recover.return_value.update(settlement_committed=False, after={'state': 'unknown'})
        result = roguelike.run(self.settings, plan, folder=self.root / 'run', owns_lock=True)
        self.execute.assert_called_once()
        self.assertEqual(result['executor'], 'stalled')
        self.assertEqual(result['settlements'], [])

    def test_cancel_while_native_stops_prevents_recovery(self):
        plan = roguelike.task_plan(theme='Sarkaz')
        def stop(*args, **kwargs):
            kwargs['cancel_paths'][0].touch()
            return self.stalled()
        self.execute.side_effect = stop
        result = roguelike.run(self.settings, plan, folder=self.root / 'run', owns_lock=True)
        self.assertEqual(result['executor'], 'cancelled')
        self.recover.assert_not_called()


class GuardedResumeTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.stack.enter_context(patch('maa_agent.accounts.guard.assert_clear'))
        self.capture = self.stack.enter_context(patch.object(safety, 'capture'))
        self.navigate = self.stack.enter_context(patch.object(safety, 'execute_core', return_value={'executor': 'completed'}))
        self.finalize = self.stack.enter_context(patch.object(safety, 'recover'))
        self.plan = roguelike.task_plan(theme='Sarkaz', mode=7, resume=True)

    def prepare(self, initial, after):
        self.capture.side_effect = [{'state': initial}, {'state': after}]
        return safety.prepare_entry(self.settings, self.plan, self.root / 'entry')

    def test_home_and_terminal_navigate_with_all_start_and_abandon_controls_disabled(self):
        for initial in ('home', 'terminal'):
            with self.subTest(initial=initial):
                entry = self.prepare(initial, 'roguelike_hall_active')
                self.assertEqual(entry['route'], 'preserved_exploration')
                self.assertEqual(entry['mode'], 7)
                self.assertEqual(self.navigate.call_args.args[1][0]['params'],
                                 {'theme': 'Sarkaz', 'mode': 0, 'starts_count': 0, 'investment_enabled': False})
                tasks = json.loads((self.root / 'entry/entry-resources/resource/tasks.json').read_text('utf8'))
                for prefix in ('', 'Sarkaz@'):
                    for name in ('Continue', 'StartExplore', 'ChooseDifficulty', 'ExitThenAbandon', 'Abandon'):
                        self.assertEqual(tasks[prefix + 'Roguelike@' + name],
                                         {'action': 'DoNothing', 'next': ['Sarkaz@RoguelikeControlTaskPlugin-Stop']})
        self.finalize.assert_not_called()

    def test_fresh_blocked_and_unexpected_navigation_never_start_or_recover(self):
        for initial in ('home', 'terminal'):
            with self.subTest(initial=initial):
                with self.assertRaisesRegex(InterventionRequired, 'resume_not_verified: the theme hall has no current exploration'):
                    self.prepare(initial, 'roguelike_hall_fresh')
                with self.assertRaisesRegex(InterventionRequired, 'theme_entry_blocked'):
                    self.prepare(initial, 'roguelike_theme_blocked')
                for unexpected in ('terminal', 'roguelike_map', 'roguelike_settlement', 'reward'):
                    with self.assertRaises(safety.ResumeBoundaryUnverified) as failure:
                        self.prepare(initial, unexpected)
                    self.assertEqual(failure.exception.entry['before']['state'], initial)
                    self.assertEqual(failure.exception.entry['after']['state'], unexpected)
                    self.assertFalse(failure.exception.entry['verified'])
        self.assertEqual(self.navigate.call_count, 12)
        self.finalize.assert_not_called()
