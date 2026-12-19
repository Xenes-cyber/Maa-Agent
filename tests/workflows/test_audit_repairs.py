import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack, nullcontext, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from maa_agent.accounts import account, training
from maa_agent.artifacts import retention
from maa_agent.battle import copilot, workflow
from maa_agent.config import Settings, write_json
from maa_agent.device.vision import Vision
from maa_agent.execution import core, ownership, runner
from maa_agent.execution import native as native_core

from maa_agent import cli
from tests.regression_helpers import word


class AuditRepairTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        stack = ExitStack()
        self.addCleanup(stack.close)
        for module, key, path in ((account, 'DATA', 'data'), (training, 'RUNS', 'runs'),
                                   (runner, 'RUNS', 'runs'), (runner, 'RUNTIME', 'runtime'),
                                   (ownership, 'LOCK_DIRECTORY', 'shared-locks'), (ownership, 'RUNTIME', 'runtime'),
                                   (workflow, 'RUNS', 'runs'),
                                   (retention, 'ROOT', 'project'), (retention, 'RUNTIME', 'runtime'),
                                   (retention, 'RUNS', 'runs'), (retention, 'DATA', 'data')):
            stack.enter_context(patch.object(module, key, self.root / path))
        self.settings = Settings(self.root / 'maa', self.root / 'maa-data', self.root / 'adb', 'device')
        self.target = account.account_folder()
        self.roster_path = self.target / 'roster.json'
        self.original = {'id': 'one', 'name': 'Operator', 'elite': 1, 'level': 80, 'rarity': 6,
                         'skill_level': 4, 'masteries': [1, 2, 2], 'modules': {'X': 1}}
        write_json(self.roster_path, {'observed_at': 'scan', 'operators': [self.original]})
        self.plan = {'operator': 'Operator', 'native': {'skill_mastery': [0, 0, 3]}}

    def event(self, **details):
        return {'message': 20003, 'body': {'what': 'OperProgressDetail', 'details': {
            'name': 'Operator', 'result': 'Success', 'result_detail': 'Completed', **details}}}

    def execution(self, *events, executor='completed'):
        return {'executor': executor, 'events': list(events), 'completion_events': list(events)}

    def operator(self):
        return json.loads(self.roster_path.read_text(encoding='utf-8'))['operators'][0]

    def test_final_mastery_start_stays_pending_and_retains_observed_level(self):
        with patch.object(training, 'execute_core', return_value=self.execution(self.event(skill_mastery=[0, 0, 3]))):
            result = training._train_locked(self.settings, self.plan)
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual(result['training_status'], 'waiting_for_training')
        self.assertEqual(result['pending'], {'skill_mastery': [0, 0, 3]})
        self.assertNotIn('skill_mastery', result['verified'])
        self.assertEqual(self.operator()['masteries'], [1, 2, 2])
        self.assertEqual(result['mastery_progress'][0]['training_level'], 3)

    def test_already_satisfied_mastery_is_an_observed_value_above_target(self):
        self.plan['native']['skill_mastery'] = [0, 0, 1]
        event = self.event(result_detail='AlreadySatisfied', skill_mastery=[0, 0, 3])
        with patch.object(training, 'execute_core', return_value=self.execution(event)):
            result = training._train_locked(self.settings, self.plan)
        self.assertEqual(result['training_status'], 'verified')
        self.assertEqual(result['verified']['skill_mastery'], [0, 0, 1])
        self.assertEqual(self.operator()['masteries'], [1, 2, 3])

    def test_three_masteries_combine_individual_callback_vectors(self):
        self.plan['native']['skill_mastery'] = [3, 3, 3]
        events = [self.event(result_detail='AlreadySatisfied', skill_mastery=levels)
                  for levels in ([3, 0, 0], [0, 3, 0], [0, 0, 3])]
        with patch.object(training, 'execute_core', return_value=self.execution(*events)):
            result = training._train_locked(self.settings, self.plan)
        self.assertEqual(result['verified']['skill_mastery'], [3, 3, 3])
        self.assertEqual(self.operator()['masteries'], [3, 3, 3])
        self.assertEqual(result['training_status'], 'verified')

    def test_remaining_masteries_are_deferred_after_one_training_starts(self):
        self.plan['native']['skill_mastery'] = [3, 3, 3]
        events = [self.event(result_detail='AlreadySatisfied', skill_mastery=[3, 0, 0]),
                  self.event(result_detail='PrerequisiteTraining', skill_mastery=[0, 2, 0])]
        with patch.object(training, 'execute_core', return_value=self.execution(*events)):
            result = training._train_locked(self.settings, self.plan)
        self.assertNotIn('error', result)
        self.assertEqual([p['status'] for p in result['mastery_progress']], ['verified', 'training', 'deferred'])
        self.assertEqual(result['pending']['skill_mastery'], [0, 3, 0])
        self.assertEqual(self.operator()['masteries'], [3, 2, 2])

    def test_later_failure_keeps_completed_skill_regardless_of_plan_key_order(self):
        events = [self.event(skill_level=7), self.event(result='Failed', result_detail='ResourceInsufficient')]
        for native in ({'skill_mastery': [0, 0, 3], 'skill_level': 7},
                       {'skill_level': 7, 'skill_mastery': [0, 0, 3]}):
            with patch.object(training, 'execute_core', return_value=self.execution(*events)):
                result = training._train_locked(self.settings, {'operator': 'Operator', 'native': native})
            self.assertEqual(result['executor'], 'error')
            self.assertEqual(result['confirmed_facts'], {'skill_level': 7})
            self.assertEqual(self.operator()['skill_level'], 7)

    def test_native_failure_also_keeps_confirmed_partial_results(self):
        with patch.object(training, 'execute_core', return_value=self.execution(self.event(skill_level=7), executor='failed')):
            result = training._train_locked(self.settings, {'operator': 'Operator', 'native': {'skill_level': 7}})
        self.assertEqual(result['executor'], 'failed')
        self.assertEqual(self.operator()['skill_level'], 7)

    def test_cancelled_executor_retains_started_training_as_pending(self):
        event = self.event(skill_mastery=[0, 0, 3])
        with patch.object(training, 'execute_core', return_value=self.execution(event, executor='cancelled')):
            result = training._train_locked(self.settings, self.plan)
        self.assertEqual(result['executor'], 'cancelled')
        self.assertEqual(result['training_status'], 'waiting_for_training')
        self.assertEqual(result['pending']['skill_mastery'], [0, 0, 3])
        self.assertEqual(self.operator()['masteries'], [1, 2, 2])

    def test_promotion_resets_level_while_already_satisfied_preserves_level(self):
        for detail, expected in (('AlreadySatisfied', 80), ('Completed', 1)):
            with patch.object(training, 'execute_core', return_value=self.execution(self.event(elite=2, result_detail=detail))):
                result = training._train_locked(self.settings, {'operator': 'Operator', 'native': {'elite': 2}})
            self.assertNotIn('error', result)
            self.assertEqual(self.operator()['level'], expected)
        self.assertEqual(self.operator()['elite'], 2)

    def test_single_training_cancel_request_reaches_native_and_keeps_completed_facts(self):
        def native(settings, tasks, folder, timeout, cancel_paths):
            run_id = folder.parent.name
            output = io.StringIO()
            with patch.object(sys, 'argv', ['maa-agent', 'cancel', run_id]), redirect_stdout(output):
                cli.main()
            self.assertEqual(json.loads(output.getvalue())['executor'], 'cancellation_requested')
            self.assertTrue(any(path.exists() for path in cancel_paths))
            return self.execution(self.event(skill_level=7), executor='cancelled')
        with patch.object(training, 'execute_core', side_effect=native):
            result = training._train_locked(self.settings, {'operator': 'Operator', 'native': {'skill_level': 7}})
        self.assertEqual(result['executor'], 'cancelled')
        self.assertEqual(self.operator()['skill_level'], 7)
        self.assertEqual(runner.poll(result['run_id'])['executor'], 'cancelled')

    def test_batch_cancel_stops_remaining_operators(self):
        source = self.root / 'batch.json'
        write_json(source, [{'operator': 'Operator', 'native': {'skill_level': 7}}] * 2)
        def native(settings, tasks, folder, timeout, cancel_paths):
            cancel_paths[-1].touch()
            return self.execution(self.event(skill_level=7), executor='cancelled')
        with patch.object(training, 'device_lock', return_value=nullcontext()), \
             patch.object(training, 'CoreSession') as factory:
            execute = factory.return_value.__enter__.return_value.execute
            execute.side_effect = native
            result = training.train(self.settings, source)
        self.assertEqual(execute.call_count, 1)
        self.assertEqual(result['executor'], 'cancelled')
        self.assertFalse(result['completed'])
        self.assertEqual(runner.poll(result['run_id'])['executor'], 'cancelled')

    def test_parent_core_cancellation_keeps_native_completion_records(self):
        folder = self.root / 'native'
        cancel = self.root / 'cancel-request'
        event = self.event(skill_level=7)
        process = Mock(stdout=io.BytesIO(), returncode=0)
        process.poll.return_value = 0
        def wait(timeout):
            if timeout == .25:
                cancel.touch()
                raise subprocess.TimeoutExpired('native', timeout)
            write_json(folder / 'native-result.json', {'executor': 'cancelled', 'completion_events': [event]})
        process.wait.side_effect = wait
        with patch.object(core.subprocess, 'Popen', return_value=process):
            result = core.execute_core(self.settings, [], folder, cancel_paths=(cancel,))
        self.assertEqual(result['executor'], 'cancelled')
        self.assertEqual(result['completion_events'], [event])
        self.assertEqual(process.wait.call_count, 2)

    def test_already_cancelled_core_launches_zero_workers(self):
        cancel = self.root / 'cancel-request'
        cancel.touch()
        with patch.object(core.subprocess, 'Popen') as launch:
            result = core.execute_core(self.settings, [], self.root / 'native', cancel_paths=(cancel,))
        self.assertEqual(result['executor'], 'cancelled')
        launch.assert_not_called()

    def test_native_api_observes_the_parent_cancel_and_stops(self):
        folder, library = self.root / 'native', self.root / 'lib'
        library.mkdir()
        (library / 'MaaCore.dll').touch()
        cancel = self.root / 'parent-cancel'
        api = Mock()
        api.AsstCreateEx.return_value = 1
        api.AsstRunning.return_value = True
        api.AsstGetVersion.return_value = b'fixture'
        api.AsstStart.side_effect = lambda handle: (cancel.touch() or True)
        settings = Mock(data=self.root, adb=self.root / 'adb', device='device')
        settings.profile_content.return_value = {'connection': {}, 'instance_options': {}}
        with patch.object(native_core, 'option', return_value=library), patch.object(native_core.ctypes, 'WinDLL', return_value=api):
            result = native_core.execute_native(settings, [], folder, cancel_paths=(cancel,))
        self.assertEqual(result['executor'], 'cancelled')
        api.AsstStop.assert_called_with(1)
        api.AsstDestroy.assert_called_once_with(1)

    def test_map_variants_share_a_family_while_modes_remain_distinct(self):
        rows = [{'stageId': 'main_17-16' + suffix, 'code': '17-17', 'levelId': 'level_main_17-16'} for suffix in ('', '#s')]
        rows += [{'stageId': mode + '_12-01', 'code': '12-2', 'levelId': 'level_' + mode + '_12-01'}
                 for mode in ('easy', 'main', 'tough')]
        with patch.object(copilot, 'metadata', return_value=rows):
            self.assertEqual(copilot.stage_ids(self.settings, '17-17'), {'main_17-16', 'main_17-16#s'})
            self.assertEqual(copilot.stage_ids(self.settings, '12-2'), {'main_12-01'})
            self.assertEqual(copilot.stage_ids(self.settings, '12-2', difficulty='adverse'), {'tough_12-01'})
            self.assertEqual(copilot.stage_ids(self.settings, '12-2', stage_id='easy_12-01'), {'easy_12-01'})

    def test_same_display_code_in_distinct_activities_still_requires_selection(self):
        rows = [{'stageId': activity + '_01', 'code': 'DS-1', 'name': 'Shared title', 'levelId': activity}
                for activity in ('act1dp', 'act56side')]
        with patch.object(copilot, 'metadata', return_value=rows):
            with self.assertRaisesRegex(ValueError, 'Ambiguous'):
                copilot.stage_ids(self.settings, 'DS-1', observation={'stage_text': ['DS-1', 'Shared title']})
            self.assertEqual(copilot.stage_ids(self.settings, 'DS-1', activity='act56side'), {'act56side_01'})

    def test_named_stage_entry_keeps_its_original_contract(self):
        with patch.object(copilot, 'metadata', return_value=[{'stageId': 'main_x', 'code': '1-7', 'name': 'Stage title'}]):
            result = copilot.verify_stage_id(self.settings, 'Stage title', 'main_x')
        self.assertEqual(result['stage_id'], 'main_x')

    def test_variant_ids_for_distinct_level_resources_keep_their_selection_boundary(self):
        rows = [{'stageId': 'map' + suffix, 'code': 'ST-1', 'levelId': level}
                for suffix, level in (('', 'first-map'), ('#s', 'second-map'))]
        with patch.object(copilot, 'metadata', return_value=rows), self.assertRaisesRegex(ValueError, 'Ambiguous'):
            copilot.stage_ids(self.settings, 'ST-1')

    def test_worker_rejects_wrong_copilot_map_before_starting_from_either_entry(self):
        folder = self.root / 'runs/abc'
        source = folder / 'copilot.json'
        write_json(source, {'stage_name': 'other_map', 'actions': [{'type': 'SkillDaemon'}]})
        for formation in (False, True):
            context = {'kind': 'copilot', 'expected_stage': '17-18', 'stage_id': 'other_map', 'from_formation': formation}
            write_json(folder / 'request.json', {'context': context, 'task': copilot.copilot_request(source)[0], 'timeout': 1})
            before = {'state': 'formation' if formation else 'stage_ready', 'stage_text': ['17-18']}
            with patch.object(runner.Settings, 'load', return_value=self.settings), \
                 patch.object(runner, 'device_lock', return_value=nullcontext()), patch('maa_agent.device.vision.Vision') as vision, \
                 patch.object(copilot, 'metadata', return_value=[{'code': '17-18', 'stageId': 'main_17-17'}]), \
                 patch.object(runner, 'execute') as execute:
                vision.return_value.observe.return_value = before
                runner.worker('abc')
            execute.assert_not_called()
            result = runner.poll('abc')
            self.assertFalse(result['preflight_passed'])
            self.assertIn('differs', result['error'])

    def test_numeric_episode_label_is_skipped_in_favor_of_map_swiping(self):
        vision = Vision.__new__(Vision)
        vision.controller = Mock()
        vision.controller.post_swipe.return_value = Mock(done=True, succeeded=True)
        vision.click_match = Mock()
        target = {'text': '17-18', 'score': .99, 'box': [500, 350, 90, 30]}
        vision.observe = Mock(side_effect=[{'state': 'navigable_page', 'words': [
            {'text': '17', 'score': .99, 'box': [30, 30, 70, 50]},
            {'text': '17-2', 'score': .99, 'box': [400, 350, 90, 30]}]},
            {'state': 'navigable_page', 'words': [target]}, {'state': 'stage_ready', 'stage_text': ['17-18']}])
        with patch('maa_agent.device.vision.time.sleep'):
            self.assertTrue(vision.open_stage('17-18')['stage_verified'])
        vision.controller.post_swipe.assert_called_once()
        vision.click_match.assert_called_once_with(target)

    def test_failed_real_battle_reaches_shell_as_a_failure(self):
        source = self.root / 'copilot.json'
        write_json(source, {'stage_name': 'map', 'actions': [{'type': 'SkillDaemon'}]})
        vision = Mock()
        vision.open_stage.return_value = {'state': 'stage_ready', 'stage_text': ['1-7'], 'ap_cost': 6, 'sanity': 60,
                                          'words': [word('开始行动', (1090, 630, 150, 44))]}
        vision.observe.return_value = vision.open_stage.return_value
        with patch.object(workflow, 'stage_ids', return_value={'map'}), patch.object(workflow, 'tap_text'), \
             patch.object(workflow, 'prepared_page', return_value={'state': 'formation'}), \
             patch.object(workflow, 'run_phase', return_value={'executor': 'completed', 'game_result': 'failed', 'after': {'state': 'failure'}}):
            result = workflow.advance_stage(self.settings, '1-7', source, practice_first=False, vision=vision, owns_lock=True)
        with patch('maa_agent.commands.dispatch', return_value=(True, result)), \
             patch.object(sys, 'argv', ['maa-agent', 'advance-stage', '1-7', str(source)]), \
             redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as stopped:
            cli.main()
        self.assertEqual(stopped.exception.code, 1)
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual(result['game_result'], 'failed')

    def test_cancelled_task_exit_code_changes_while_poll_remains_a_query(self):
        for arguments, expected in ((['ui', 'batch', 'steps.json'], 1), (['poll', 'abc'], 0)):
            with patch('maa_agent.commands.dispatch', return_value=(True, {'executor': 'cancelled'})), \
                 patch.object(sys, 'argv', ['maa-agent'] + arguments), redirect_stdout(io.StringIO()):
                try:
                    cli.main()
                    code = 0
                except SystemExit as stopped:
                    code = stopped.code
            self.assertEqual(code, expected)

    def test_shared_lock_blocks_another_runtime_directory(self):
        with patch.object(ownership.subprocess, 'check_output', return_value=''), ownership.device_lock():
            with patch.object(ownership, 'RUNTIME', self.root / 'second-copy/runtime'):
                with self.assertRaisesRegex(ValueError, 'device_busy'):
                    with ownership.device_lock():
                        self.fail('The second runtime acquired the same-user controller lock')

    def test_shared_lock_is_also_enforced_across_processes(self):
        code = ('from pathlib import Path; from unittest.mock import patch; from maa_agent.execution import ownership; import sys\n'
                'ownership.LOCK_DIRECTORY=Path(sys.argv[1]); ownership.RUNTIME=Path(sys.argv[2])\n'
                'try:\n'
                ' with patch.object(ownership.subprocess,"check_output",return_value=""), ownership.device_lock(): pass\n'
                'except ValueError: raise SystemExit(3)\n')
        with patch.object(ownership.subprocess, 'check_output', return_value=''), ownership.device_lock():
            process = subprocess.run([sys.executable, '-c', code, str(ownership.LOCK_DIRECTORY), str(self.root / 'second-copy')],
                                     capture_output=True, timeout=10,
                                     creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.assertEqual(process.returncode, 3, process.stderr)
