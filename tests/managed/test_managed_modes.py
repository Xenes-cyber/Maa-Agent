import argparse
import io
import json
from unittest.mock import Mock, patch

from maa_agent.execution import native as native_core
from maa_agent.execution.events import completion_event
from maa_agent.managed import daemon, recovery, roguelike
from maa_agent.managed.progress import Progress

from maa_agent import commands, schema
from tests.regression_helpers import IsolatedTest, settlement


class ManagedModeTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.stack.enter_context(patch.object(roguelike, 'prepare_entry', return_value={'verified': True}))

    def task_file(self, mode):
        params = {'theme': 'Sarkaz', 'mode': mode, 'starts_count': 150, 'difficulty': 2,
                  'monthly_squad_auto_iterate': True, 'monthly_squad_check_comms': True,
                  'deep_exploration_auto_iterate': True, 'use_support': False}
        return self.save(self.root / 'task.json', {'tasks': [{'type': 'Roguelike', 'params': params}]}), params

    def test_direct_and_managed_launch_share_plan_and_keep_distinct_budgets(self):
        source, _ = self.task_file(0)
        parser = argparse.ArgumentParser()
        commands.add_commands(parser.add_subparsers(dest='command'))
        options = [str(source), '--mode', '6', '--resume', '--stop-after-battle']
        with patch.object(commands.Settings, 'load', return_value=self.settings), \
                patch.object(roguelike, 'run') as run, patch.object(daemon, 'start') as start:
            commands.dispatch(parser.parse_args(['roguelike', *options]))
            commands.dispatch(parser.parse_args(['daemon', 'start', *options]))
        self.assertEqual(run.call_args.args[1], start.call_args.args[1])
        self.assertEqual(run.call_args.args[1]['params']['mode'], 6)
        self.assertEqual(run.call_args.args[3], 86400)
        self.assertEqual(start.call_args.args[3], 604800)
        for call in (run.call_args, start.call_args):
            self.assertTrue(call.kwargs['stop_battle'])

    def test_modes_preserve_original_native_goal_parameters(self):
        for mode in (0, 6, 7):
            source, params = self.task_file(mode)
            for resume in (False, True):
                with self.subTest(mode=mode, resume=resume):
                    plan = roguelike.task_plan(source, resume=resume)
                    self.assertEqual(plan['params'], params)
                    self.assertEqual(plan['requested_runs'], 150)

    def test_deep_warning_threshold_is_shared_by_foreground_and_daemon_but_not_sent_to_core(self):
        source, params = self.task_file(7)
        parser = argparse.ArgumentParser()
        commands.add_commands(parser.add_subparsers(dest='command'))
        with patch.object(commands.Settings, 'load', return_value=self.settings), \
                patch.object(roguelike, 'run') as launch, patch.object(daemon, 'start') as start, \
                patch.dict('os.environ', {'MAA_AGENT_DEEP_EXPLORATION_WARN_AFTER': '5'}):
            self.assertEqual(roguelike.task_plan(source)['deep_warn_after'], 5)
            for prefix in (['roguelike'], ['daemon', 'start']):
                commands.dispatch(parser.parse_args([*prefix, str(source), '--deep-warn-after', '2']))
            for call in (launch.call_args, start.call_args):
                self.assertEqual(call.args[1]['deep_warn_after'], 2)
                self.assertEqual(call.args[1]['params'], params)
        for invalid in (True, 0, -1, 'two', 1.5):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, 'positive integer'):
                roguelike.task_plan(source, deep_warn_after=invalid)
        with self.assertRaisesRegex(ValueError, 'mode 7'):
            roguelike.task_plan(mode=6, deep_warn_after=1)

    def test_managed_recovery_passes_the_counter_to_the_next_worker_and_archives_the_last_state(self):
        prior = {'threshold': 2, 'consecutive_passes': 1, 'max_skipped_rewards': 1, 'warning': None}
        latest = {**prior, 'consecutive_passes': 2, 'warning': 'deep_exploration_progress_unconfirmed'}
        plan = roguelike.task_plan(mode=7, times=2, deep_warn_after=2)
        phases = [{'executor': 'failed', 'deep_exploration': prior, 'roguelike_settlements': [settlement()]},
                  {'executor': 'completed', 'deep_exploration': latest, 'roguelike_settlements': [settlement()]}]
        with patch.object(roguelike, 'execute_core', side_effect=phases) as execute, \
                patch.object(roguelike, 'resume_overlay', return_value=self.root / 'overlay'), \
                patch.object(recovery, 'recover', return_value={'executor': 'completed', 'recovered': True}):
            result = roguelike.run(self.settings, plan, folder=self.root / 'run', owns_lock=True)
        first, second = [call.kwargs['control'] for call in execute.call_args_list]
        self.assertEqual(first['deep_warn_after'], 2)
        self.assertEqual(second['deep_exploration'], prior)
        self.assertEqual(result['deep_exploration'], latest)
        self.assertEqual(json.loads((self.root / 'run/result.json').read_text())['deep_exploration'], latest)

    def test_explicit_mode_override_keeps_other_file_options(self):
        source, params = self.task_file(0)
        self.assertEqual(roguelike.task_plan(source, mode=6)['params'], {**params, 'mode': 6})

    def test_unsupported_modes_and_boolean_values_remain_parameter_errors(self):
        for mode in (True, -1, 1, 2, 3, 4, 5, 8, '6'):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                roguelike.task_plan(mode=mode)

    def test_resume_forwards_mode_and_goal_options_after_recovery(self):
        source, params = self.task_file(6)
        plan = roguelike.task_plan(source, times=1, resume=True)
        calls = []
        def execute(settings, tasks, folder, timeout, **options):
            calls.append((tasks[0]['params'], options['control']))
            return {'executor': 'failed'} if len(calls) == 1 else {'executor': 'completed', 'roguelike_settlements': [settlement()]}
        with patch.object(roguelike, 'execute_core', side_effect=execute), \
                patch.object(roguelike, 'resume_overlay', return_value=self.root / 'overlay'), \
                patch.object(recovery, 'recover', return_value={'executor': 'completed', 'recovered': True}):
            result = roguelike.run(self.settings, plan, folder=self.root / 'run', owns_lock=True)
        self.assertEqual(result['context']['mode'], 6)
        self.assertEqual(len(calls), 2)
        for forwarded, control in calls:
            self.assertEqual(forwarded, {**params, 'starts_count': 0})
            self.assertEqual(control['max_runs'], 1)
            self.assertIn('resource_overlay', control)

    def test_all_entries_complete_is_distinct_from_one_exploration_finishing(self):
        for mode, what in ((6, 'MonthlySquadCompleted'), (7, 'DeepExplorationCompleted')):
            source, _ = self.task_file(mode)
            event = {'message': 20003, 'body': {'what': what, 'details': {}}}
            with patch.object(roguelike, 'execute_core', return_value={'executor': 'completed', 'mode_completion': event}), \
                    patch.object(recovery, 'recover') as recover:
                result = roguelike.run(self.settings, roguelike.task_plan(source), folder=self.root / str(mode), owns_lock=True)
            self.assertEqual(result['goal_status'], 'native_objectives_completed')
            self.assertEqual(result['settlements'], [])
            self.assertEqual(result['game_result'], 'unknown')
            recover.assert_not_called()


class ModeBoundaryTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.session = native_core.NativeSession(self.settings, self.root)
        self.session.log = io.StringIO()
        self.session.connection_log = Mock()

    def feed(self, task, message=20001, **extra):
        body = {'subtask': 'ProcessTask', 'taskchain': 'Roguelike', 'details': {'task': task},
                'first': ['Sami@Roguelike@Begin'], 'pre_task': 'Sami@Roguelike@ClickToStartPoint', **extra}
        self.session._receive(message, json.dumps(body).encode(), None)

    @patch('maa_agent.managed.progress.time')
    def test_blackflow_floor_loop_after_battle_has_its_own_watchdog_interval(self, clock):
        clock.monotonic.return_value = 0
        self.session.progress = Progress()
        for i, task in enumerate(['BattlePause'] * 30 + ['BattleCancelSelection'] * 30):
            clock.monotonic.return_value = i * 4
            self.feed('BlackFlow@Roguelike@' + task)
            self.assertFalse(self.session.progress.state()['stalled'])

        for _ in range(30):
            self.feed('NextLevel', pre_task='BlackFlow@Roguelike@NextLevel')
        self.assertFalse(self.session.progress.state()['stalled'])
        clock.monotonic.return_value += 90
        status = self.session.progress.state()
        self.assertEqual(status['stall_reason'], 'repeated_task_cycle')
        self.assertEqual(status['repeated_cycle'], {'period': 1, 'tasks': ['NextLevel'], 'repeats': 30})

    def test_recorded_mode_six_gamepass_counts_once_and_arms_boundary_stop(self):
        self.session.roguelike_mode = 6
        self.session.boundary_marker = self.root / 'stop'
        self.session.boundary_marker.touch()
        self.feed('GamePass')
        self.feed('GamePass', 20002)
        self.feed('GamePass')
        self.assertEqual(len(self.session.roguelike_settlements), 1)
        fact = self.session.roguelike_settlements[0]
        self.assertEqual(fact['body']['details']['task'], 'GamePass')
        self.assertTrue(fact['boundary']['game_pass'])
        self.assertEqual(fact['source'], 'native_process_boundary')
        self.assertTrue(self.session.boundary_stop.is_set())

    def test_new_start_releases_boundary_deduplication_for_the_next_run(self):
        self.session.roguelike_mode = 7
        self.feed('MissionFailedFlag2')
        self.feed('StartExplore')
        self.feed('GamePass')
        self.assertEqual(len(self.session.roguelike_settlements), 2)
        self.assertFalse(self.session.roguelike_settlements[0]['boundary']['game_pass'])

    def test_finite_run_limit_stops_mode_seven_without_a_standard_settlement_event(self):
        self.session.roguelike_mode, self.session.max_runs = 7, 1
        self.feed('MissionFailedFlag2')
        self.assertTrue(self.session.boundary_stop.is_set())
        self.session._publish_settlements(self.root)
        self.assertEqual(json.loads((self.root / 'settlements.json').read_text())['completed_runs'], 1)

    def test_mode_zero_still_uses_its_standard_settlement_plugin(self):
        self.feed('GamePass')
        self.assertEqual(self.session.roguelike_settlements, [])
        self.session._receive(20003, json.dumps(settlement()['body']).encode(), None)
        self.assertEqual(len(self.session.roguelike_settlements), 1)

    def test_mode_completion_is_retained_separately_and_survives_diagnostic_truncation(self):
        self.session.roguelike_mode = 6
        self.session._receive(20003, b'{"what":"MonthlySquadCompleted","details":{}}', None)
        self.assertIsNotNone(self.session.mode_completion)
        self.assertTrue(completion_event(self.session.mode_completion))
        self.assertEqual(self.session.roguelike_settlements, [])

    def test_private_monthly_navigation_stop_is_separate_from_all_entries_completion(self):
        self.session.roguelike_mode = 6
        self.feed('RoguelikeControlTaskPlugin-Stop')
        self.assertIsNone(self.session.mode_completion)
        self.assertEqual(self.session.roguelike_settlements, [])

    def execute_callbacks(self, mode, tasks, **control):
        self.api = api = Mock()
        api.AsstAppendTask.return_value = 1
        api.AsstGetVersion.return_value = b'fixture'
        api.AsstRunning.return_value = False
        self.session.lib, self.session.handle = api, 1
        def started(handle):
            for task in tasks:
                if task == 'DeepExplorationCompleted':
                    self.feed('', 20003, what=task)
                else:
                    self.feed('Mizuki@Roguelike@' + task)
                    self.feed('Mizuki@Roguelike@' + task, 20002)
            self.session._receive(3, b'{"finished_tasks":[1]}', None)
            return True
        api.AsstStart.side_effect = started
        return self.session.execute([{'type': 'Roguelike', 'params': {'mode': mode}}], self.root,
                                    control={'max_runs': 100, **control})

    def test_deep_exploration_warns_without_claiming_a_stall_or_stopping(self):
        result = self.execute_callbacks(7, ['StartExplore', 'GamePass', 'GamePass'] * 5)
        snapshot = result['deep_exploration']
        self.assertEqual(snapshot['threshold'], 3)
        self.assertEqual(snapshot['consecutive_passes'], 5)
        self.assertEqual(snapshot['consecutive_attempts'], 5)
        self.assertEqual(snapshot['warning'], 'deep_exploration_progress_unconfirmed')
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual(len(result['roguelike_settlements']), 5)
        self.assertFalse(result['stopped_after_current'] or result['stopped_after_battle'])
        self.api.AsstStop.assert_not_called()
        saved = json.loads((self.root / 'settlements.json').read_text())
        self.assertEqual(saved['deep_exploration'], snapshot)

    def test_revisiting_already_claimed_rewards_does_not_mask_a_warning(self):
        # Core runs its selection plugin before forwarding StartExplore to the host.
        entry = ['DeepExploration', 'DeepExplorationRewardMiss', 'StartExplore', 'GamePass']
        result = self.execute_callbacks(7, entry * 3)
        self.assertEqual(result['deep_exploration']['max_skipped_rewards'], 1)
        self.assertEqual(result['deep_exploration']['consecutive_passes'], 3)
        self.assertIsNotNone(result['deep_exploration']['warning'])

    def test_an_additional_skipped_reward_clears_the_streak_once(self):
        entry = ['DeepExploration', 'DeepExplorationRewardMiss', 'StartExplore', 'GamePass']
        result = self.execute_callbacks(7, entry * 3 + entry[:2] + entry[1:])
        self.assertEqual(result['deep_exploration']['max_skipped_rewards'], 2)
        self.assertEqual(result['deep_exploration']['consecutive_passes'], 1)
        self.assertEqual(result['deep_exploration']['consecutive_attempts'], 1)
        self.assertIsNone(result['deep_exploration']['warning'])

    def test_failure_resets_only_the_clear_streak(self):
        result = self.execute_callbacks(7, ['StartExplore', 'GamePass'] * 3 + ['StartExplore', 'MissionFailedFlag2'])
        self.assertEqual(result['deep_exploration']['consecutive_passes'], 0)
        self.assertEqual(result['deep_exploration']['consecutive_attempts'], 4)
        self.assertEqual(result['deep_exploration']['warning'], 'deep_exploration_progress_unconfirmed')

    def test_three_failed_attempts_warn_across_workers_without_double_counting(self):
        entry = ['DeepExploration', 'DeepExplorationRewardMiss', 'StartExplore', 'MissionFailedFlag2', 'MissionFailedFlag2']
        previous = self.execute_callbacks(7, entry * 2)['deep_exploration']
        self.assertEqual(previous['consecutive_attempts'], 2)
        self.assertIsNone(previous['warning'])
        result = self.execute_callbacks(7, entry, deep_exploration=previous)
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual(result['deep_exploration']['consecutive_passes'], 0)
        self.assertEqual(result['deep_exploration']['consecutive_attempts'], 3)
        self.assertEqual(result['deep_exploration']['warning'], 'deep_exploration_progress_unconfirmed')

    def test_attempts_are_nonnegative_and_legacy_snapshots_remain_valid(self):
        for name in ('result', 'poll', 'daemon-status'):
            deep = schema.schema(name)['properties']['deep_exploration']
            self.assertEqual(deep['properties']['consecutive_attempts'], {'type': 'integer', 'minimum': 0})
            self.assertNotIn('consecutive_attempts', deep['required'])

    def test_all_objectives_completed_is_not_a_progress_warning(self):
        result = self.execute_callbacks(7, ['StartExplore', 'GamePass'] * 3 + ['DeepExplorationCompleted'])
        self.assertEqual(result['mode_completion']['body']['what'], 'DeepExplorationCompleted')
        self.assertEqual(result['deep_exploration']['consecutive_attempts'], 0)
        self.assertIsNone(result['deep_exploration']['warning'])
        self.assertIsNone(json.loads((self.root / 'settlements.json').read_text())['deep_exploration']['warning'])

    def test_monthly_squad_never_reports_investigation_progress(self):
        result = self.execute_callbacks(6, ['StartExplore', 'GamePass'] * 4)
        self.assertNotIn('deep_exploration', result)
        self.assertNotIn('deep_exploration', json.loads((self.root / 'settlements.json').read_text()))

    def test_preserved_boundary_and_counters_survive_a_change_of_worker(self):
        prior = {'threshold': 2, 'consecutive_passes': 1, 'max_skipped_rewards': 1, 'warning': None}
        result = self.execute_callbacks(
            7, ['GamePass', 'DeepExploration', 'DeepExplorationRewardMiss', 'StartExplore', 'GamePass'],
            deep_warn_after=2, deep_exploration=prior, at_exploration_boundary=True)
        self.assertEqual(len(result['roguelike_settlements']), 1)
        self.assertEqual(result['deep_exploration']['consecutive_passes'], 2)
        self.assertEqual(result['deep_exploration']['consecutive_attempts'], 2)
        self.assertEqual(result['deep_exploration']['threshold'], 2)
        self.assertIsNotNone(result['deep_exploration']['warning'])

    def test_execute_loads_mode_before_receiving_synchronous_native_callbacks(self):
        api = Mock()
        api.AsstAppendTask.return_value = 1
        api.AsstGetVersion.return_value = b'fixture'
        api.AsstRunning.return_value = False
        self.session.lib, self.session.handle = api, 1
        def started(handle):
            self.feed('GamePass')
            self.session._receive(3, b'{"finished_tasks":[1]}', None)
            return True
        api.AsstStart.side_effect = started
        result = self.session.execute([{'type': 'Roguelike', 'params': {'mode': 6}}], self.root,
                                       control={'max_runs': 1})
        self.assertEqual(result['roguelike_settlements'][0]['boundary']['mode'], 6)
        self.assertTrue(result['stopped_after_current'])

    def test_recovery_terminal_page_is_counted_once_across_native_phases(self):
        api = Mock()
        api.AsstAppendTask.return_value = 1
        api.AsstGetVersion.return_value = b'fixture'
        api.AsstRunning.return_value = False
        self.session.lib, self.session.handle = api, 1
        def started(handle):
            self.feed('GamePass')
            self.feed('StartExplore')
            self.feed('GamePass')
            self.session._receive(3, b'{"finished_tasks":[1]}', None)
            return True
        api.AsstStart.side_effect = started
        result = self.session.execute([{'type': 'Roguelike', 'params': {'mode': 6}}], self.root,
                                       control={'max_runs': 1, 'at_exploration_boundary': True})
        self.assertEqual(len(result['roguelike_settlements']), 1)
        self.assertTrue(result['at_exploration_boundary'])
