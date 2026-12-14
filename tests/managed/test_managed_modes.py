import argparse
import io
import json
from unittest.mock import Mock, patch

from maa_agent.execution import native as native_core
from maa_agent.execution.events import completion_event
from maa_agent.managed import daemon, recovery, roguelike

from maa_agent import commands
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
        self.session.connection_log = io.StringIO()

    def feed(self, task, message=20001, **extra):
        body = {'subtask': 'ProcessTask', 'taskchain': 'Roguelike', 'details': {'task': task},
                'first': ['Sami@Roguelike@Begin'], 'pre_task': 'Sami@Roguelike@ClickToStartPoint', **extra}
        self.session._receive(message, json.dumps(body).encode(), None)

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
