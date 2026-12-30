"""Offline reproductions of investment, interrupted starts and special-mode failures."""
import io
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

from maa_agent.execution import native, runner
from maa_agent.execution.events import completion_event
from maa_agent.managed import daemon, overlays, recovery, roguelike, roguelike_safety

from tests.regression_helpers import CliTest, settlement, word


class FieldFeedback(CliTest):
    def setUp(self):
        super().setUp()
        self.folder = self.root / 'run'
        self.session = native.NativeSession(self.settings, self.folder)
        self.session.log = io.StringIO()
        self.session.connection_log = Mock()

    def feed(self, task='', what=None, **details):
        body = {'taskchain': 'Roguelike', 'details': details}
        if what:
            body['what'] = what
        else:
            details['task'] = 'JieGarden@Roguelike@' + task
        self.session._receive(20003 if what else 20001, json.dumps(body).encode(), None)

    def test_investment_cli_and_file_use_native_mode_one(self):
        params = {'theme': 'Phantom', 'mode': 1, 'investments_count': 25, 'starts_count': 6}
        source = self.save(self.root / 'task.json', {'tasks': [{'type': 'Roguelike', 'params': params}]})
        with patch('maa_agent.command_groups.managed.Settings.load', return_value=self.settings), \
                patch.object(daemon, 'start', return_value={}) as start, \
                patch.object(roguelike, 'run', return_value={}) as run:
            self.assertEqual(self.invoke('daemon', 'start', source)[0], 0)
            self.assertEqual(self.invoke('roguelike', '--theme', 'Phantom', '--mode', 1)[0], 0)
        self.assertEqual(start.call_args.args[1]['params'], {**params, 'investment_enabled': True,
                                                            'stop_when_investment_full': True})
        self.assertTrue(run.call_args.args[1]['params']['investment_enabled'])
        for invalid in ({'investments_count': False}, {'investments_count': 0}, {'investment_enabled': False},
                        {'stop_when_investment_full': 'yes'}, {'investment_with_more_score': 1}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                roguelike.task_plan({'tasks': [{'type': 'Roguelike', 'params': {**params, **invalid}}]})

    def test_unsupported_theme_options_are_rejected_before_loading_a_device(self):
        with patch('maa_agent.command_groups.managed.Settings.load') as load, patch.object(daemon, 'start') as start:
            for params in ({'theme': 'BlackFlow', 'mode': 6}, {'theme': 'BlackFlow', 'mode': 7},
                           {'theme': 'Phantom', 'stop_at_final_boss': True},
                           {'theme': 'JieGarden', 'stop_at_final_boss': 'false'}, {'theme': []}):
                source = self.save(self.root / 'task.json', {'tasks': [{'type': 'Roguelike', 'params': params}]})
                with self.subTest(params=params):
                    code, result = self.invoke('daemon', 'start', source)
                    self.assertEqual((code, result['error_code']), (2, 'bad_arguments'))
            load.assert_not_called()
            start.assert_not_called()
        for mode in (0, 1):
            self.assertEqual(roguelike.task_plan(theme='BlackFlow', mode=mode)['params']['mode'], mode)

    def test_resume_stop_current_on_existing_settlement_does_not_start_another_run(self):
        for mode in (0, 1, 6, 7):
            plan = roguelike.task_plan(mode=mode, resume=True, times=3)
            entry = {'previous_completion': settlement(), 'verified': True}
            with self.subTest(mode=mode), patch.object(roguelike, 'prepare_entry', return_value=entry), \
                    patch.object(roguelike, 'execute_core', return_value={'executor': 'cancelled'}) as run:
                result = roguelike.run(self.settings, plan, stop_current=True, folder=self.folder, owns_lock=True)
                run.assert_not_called()
                self.assertTrue(result['stopped_after_current'])
                self.assertEqual(result['executor'], 'completed')
                self.assertEqual(result['settlements'], [settlement()])

    def test_stop_requested_during_entry_after_native_completion_prevents_next_start(self):
        plan = roguelike.task_plan(mode=7, resume=True, times=2)
        def entry(*args, **kwargs):
            if self.folder.joinpath('result.json').exists() and not args[1]['resume']:
                self.folder.joinpath('stop-after-current').touch()
            return {'verified': True}

        with patch.object(roguelike, 'prepare_entry', side_effect=entry), \
                patch.object(roguelike, 'resume_overlay', return_value=self.root), \
                patch.object(roguelike, 'execute_core', return_value={
                    'executor': 'completed', 'roguelike_settlements': [settlement()],
                    'at_exploration_boundary': True}) as run:
            result = roguelike.run(self.settings, plan, folder=self.folder, owns_lock=True)
        run.assert_called_once()
        self.assertTrue(result['stopped_after_current'])
        self.assertEqual(len(result['settlements']), 1)

    def test_monthly_mode_uses_its_native_squad_instead_of_inheriting_a_locked_plan_squad(self):
        plan = roguelike.task_plan(theme='Sarkaz', mode=6, resume=True)
        plan['params']['squad'] = '远程战术分队'
        frame = {'state': 'roguelike_setup', 'matches': {'menu': True}, 'words': [
            word('选择分队', (622, 18, 92, 29)), word('远程战术分队', (742, 443, 160, 32)),
            word('解锁条件', (781, 491, 87, 23))]}
        with patch.object(roguelike_safety, 'capture', return_value=frame):
            self.assertEqual(roguelike_safety.prepare_entry(self.settings, plan, self.folder)['setup'], 'squad')

    def test_investment_callback_is_live_and_distinct_from_a_clear(self):
        self.session._configure_run([{'type': 'Roguelike', 'params': {'mode': 1}}], {'max_runs': 1})
        self.feed(what='RoguelikeInvestment', count=4, total=4, deposit=233)
        self.assertFalse(self.session.roguelike_settlements)
        self.assertTrue(completion_event(self.session.events[-1]))
        self.session._publish_settlements(self.folder)
        self.save(self.root / 'result.json', {'context': {'kind': 'roguelike', 'mode': 1},
                  'active_phase_dir': str(self.folder), 'executor': 'running'})
        self.assertEqual(runner._poll_snapshot(self.root)['investment']['total'], 4)
        self.assertEqual(daemon._snapshot(self.root, 'test', {'task_name': 'test'})['investment']['deposit'], 233)
        self.feed('MissionFailedFlag2')
        self.feed('MissionFailedFlag2')
        self.assertEqual(len(self.session.roguelike_settlements), 1)
        self.assertTrue(self.session.boundary_stop.is_set())

    def test_inconsistent_investment_stops_worker_without_retrying_or_claiming_full(self):
        plan = roguelike.task_plan(theme='Phantom', mode=1, times=2)
        plan['params']['investments_count'] = 10
        for invalid in ({'count': -1, 'total': 3, 'deposit': 101},
                        {'count': 1, 'total': 2, 'deposit': 110},
                        {'count': 7, 'total': 11, 'deposit': 116},
                        {'count': 1, 'total': 5, 'deposit': 9999}):
            with self.subTest(incorrect=invalid):
                api = Mock()
                api.AsstGetVersion.return_value = b'6.23.3'
                api.AsstAppendTask.return_value = 1
                api.AsstRunning.side_effect = [True, False]
                self.session.lib, self.session.handle = api, 1

                def start(handle, invalid=invalid):
                    self.feed(what='RoguelikeInvestment', count=4, total=4, deposit=109)
                    self.feed(what='RoguelikeInvestment', **invalid)
                    self.feed(what='RoguelikeInvestmentReachFull')
                    self.session.terminal.set()
                    return True

                api.AsstStart.side_effect = start
                def execute(settings, tasks, folder, timeout, **options):
                    return self.session.execute(tasks, folder, timeout, **options)

                with patch.object(roguelike, 'prepare_entry', return_value={'verified': True}), \
                        patch.object(roguelike, 'execute_core', side_effect=execute), \
                        patch.object(recovery, 'recover') as recover:
                    result = roguelike.run(self.settings, plan, folder=self.folder, owns_lock=True)
                api.AsstStop.assert_called_once()
                self.assertEqual(result['executor'], 'error')
                self.assertEqual(result['goal_status'], 'investment_budget_unverified')
                self.assertEqual(result['investment'], {'count': 4, 'total': 4, 'deposit': 109})
                self.assertNotIn('mode_completion', result)
                recover.assert_not_called()

    def test_investment_worker_failure_is_reported_even_on_final_settlement(self):
        plan = roguelike.task_plan(mode=1, times=1)
        plan['params']['investments_count'] = 20
        with patch.object(roguelike, 'prepare_entry', return_value={'verified': True}), \
                patch.object(roguelike, 'execute_core', return_value={
                    'executor': 'failed', 'roguelike_settlements': [settlement()]}), \
                patch.object(recovery, 'recover') as recover:
            result = roguelike.run(self.settings, plan, folder=self.folder, owns_lock=True)
        self.assertEqual(result['goal_status'], 'investment_budget_unverified')
        self.assertEqual(result['next'], 'check_deposit')
        self.assertEqual(result['executor'], 'failed')
        recover.assert_not_called()

    def test_native_and_standard_receipts_cannot_double_count_one_special_mode_run(self):
        for mode in (1, 6, 7):
            with self.subTest(mode=mode):
                self.session._configure_run([{'type': 'Roguelike', 'params': {'mode': mode}}], {'max_runs': 2})
                self.feed('GamePass')
                self.feed(what='RoguelikeSettlement', game_pass=True)
                self.assertEqual(len(self.session.roguelike_settlements), 1)
                self.assertFalse(self.session.boundary_stop.is_set())
                self.feed('StartExplore')
                self.feed(what='RoguelikeSettlement', game_pass=False)
                self.feed('MissionFailedFlag2')
                self.assertTrue(self.session.boundary_stop.is_set())
                self.assertEqual(len(self.session.roguelike_settlements), 2)
                if mode == 7:
                    self.assertEqual(self.session.deep_exploration.attempts, 2)

    def test_investment_limit_and_full_do_not_trigger_recovery_or_claim_a_clear(self):
        for what in ('RoguelikeInvestmentReachLimit', 'RoguelikeInvestmentReachFull'):
            self.session._configure_run([{'type': 'Roguelike', 'params': {'mode': 1}}], {})
            self.feed(what=what)
            self.assertTrue(completion_event(self.session.mode_completion))
            with patch.object(roguelike, 'prepare_entry', return_value={'verified': True}), \
                    patch.object(roguelike, 'execute_core', return_value={
                        'executor': 'completed', 'mode_completion': self.session.mode_completion}), \
                    patch.object(recovery, 'recover') as recover:
                result = roguelike.run(self.settings, roguelike.task_plan(mode=1, times=3),
                                       folder=self.folder, owns_lock=True)
            self.assertEqual(result['game_result'], 'unknown')
            self.assertIn(result['goal_status'], ('investment_limit_reached', 'investment_full'))
            recover.assert_not_called()

    def test_resume_requires_setup_evidence_and_only_routes_to_recognizers(self):
        resource = self.root / 'resource'
        self.save(resource / 'tasks.json', {
            'Roguelike@Begin': {'next': ['Roguelike@StartExplore', 'Roguelike@Stages#next']},
            'Roguelike@Squad-EnterPoint': {'algorithm': 'OcrDetect', 'text': ['分队']},
            'BlackFlow@Roguelike@RolesDefault': {'template': 'roles.png'},
            'BlackFlow@Roguelike@RecruitMain': {'template': 'main.png'},
            'BlackFlow@StartExplore@Roguelike@RecruitOther': {'template': 'other.png'},
            'BlackFlow@Roguelike@EnterAfterRecruit': {'template': 'enter.png'},
        })
        settings = SimpleNamespace(data=self.root, resource_root=lambda: resource)
        plan = roguelike.task_plan(theme='BlackFlow', resume=True)
        for label, suffix in (('选择分队', 'Squad-EnterPoint'), ('选择招募组合', 'RolesDefault'),
                              ('初始招募', 'RecruitMain')):
            frame = {'state': 'roguelike_setup', 'words': [word(label, (620, 18, 90, 28))], 'matches': {'menu': True}}
            with patch.object(roguelike_safety, 'capture', return_value=frame), \
                    patch.object(roguelike, 'execute_core', return_value={
                        'executor': 'completed', 'roguelike_settlements': [settlement()]}) as execute:
                result = roguelike.run(settings, plan, folder=self.folder, owns_lock=True)
            self.assertEqual(result['executor'], 'completed', result)
            self.assertEqual(execute.call_args.args[1][0]['params']['starts_count'], 0)
            tasks = json.loads((self.folder / 'resume/resume-resources/resource/tasks.json').read_text())
            order = tasks['BlackFlow@Roguelike@Begin']['next']
            self.assertIn('BlackFlow@Roguelike@' + suffix, order)
            self.assertNotIn('BlackFlow@Roguelike@StartExplore', order)
            self.assertNotIn('BlackFlow@StartExplore@Roguelike@RecruitWithoutButton', order)
            self.assertEqual(tasks['BlackFlow@Roguelike@Abandon']['action'], 'DoNothing')
        with patch.object(roguelike_safety, 'capture', return_value=frame), self.assertRaisesRegex(
                ValueError, 'resume_required'):
            roguelike_safety.prepare_entry(settings, {**plan, 'resume': False}, self.folder)

    def test_locked_squad_is_bound_to_its_own_card(self):
        plan = roguelike.task_plan(theme='Sarkaz', mode=7, resume=True)
        plan['params']['squad'] = '远程战术分队'
        frame = {'state': 'roguelike_setup', 'matches': {'roguelike_back': True}, 'words': [
            word('选择分队', (622, 18, 92, 29)), word('远程战术分队', (742, 443, 160, 32)),
            word('解锁条件', (781, 491, 87, 23))]}
        with patch.object(roguelike_safety, 'capture', return_value=frame), \
                patch.object(roguelike, 'execute_core') as execute:
            result = roguelike.run(self.settings, plan, folder=self.folder, owns_lock=True)
            self.assertIn('squad_locked', result['error'])
            execute.assert_not_called()
            frame['words'][-1] = word('解锁条件', (497, 491, 85, 23))
            self.assertTrue(roguelike_safety.prepare_entry(self.settings, plan, self.folder)['verified'])

    def test_jiegarden_only_tightens_known_monthly_arrow(self):
        src = self.root / 'resource'
        settings = SimpleNamespace(resource_root=lambda: src)
        key = 'JieGarden@Roguelike@MonthlySquadRewardCompleted'
        original = {key: {'specificRect': [490, 530, 45, 55], 'template': 'Roguelike@RewardCompleted.png'}}
        path = self.save(src / 'tasks.json', original)
        overlay = overlays.monthly_overlay(settings, self.folder)
        tasks = json.loads((overlay / 'resource/tasks.json').read_text())
        self.assertEqual(set(tasks), {key})
        self.assertNotIn('algorithm', tasks[key])
        self.assertNotIn('template', tasks[key])
        # Upstream PR #19567 changed only the click rectangle (confirmed in v6.23.5).
        self.assertEqual(tasks[key], {'specificRect': [500, 536, 25, 45]})
        self.assertEqual(json.loads(path.read_text()), original)
        for changed in ({'specificRect': [500, 536, 25, 45]}, {'postDelay': 750},
                        {'specificRect': [100, 200, 10, 10]}, {'template': 'custom.png'}):
            self.save(path, {key: {**original[key], **changed}})
            self.assertIsNone(overlays.monthly_overlay(settings, self.folder))

    def test_deep_failure_stop_at_boundary_and_reset_after_progress(self):
        self.session._configure_run([{'type': 'Roguelike', 'params': {'mode': 7, 'theme': 'JieGarden'}}],
                                    {'deep_stop_after': 2})
        for i in range(2):
            self.feed('StartExplore')
            self.feed(what='StageInfo', name='破岁阵祀')
            self.feed('MissionFailedFlag2')
            self.assertEqual(self.session.boundary_stop.is_set(), i == 1)
        progress = self.session.deep_exploration.state()
        self.assertEqual(progress['last_failed_stage'], '破岁阵祀')
        self.assertEqual(progress['same_stage_failures'], 2)
        self.assertIn('boss', progress['next'])
        self.session.deep_exploration.selection('DeepExplorationRewardMiss')
        self.assertNotIn('last_failed_stage', self.session.deep_exploration.state())

    def test_investment_budget_survives_worker_change(self):
        plan = roguelike.task_plan({'tasks': [{'type': 'Roguelike', 'params': {
            'mode': 1, 'theme': 'Phantom', 'investments_count': 10}}]}, resume=True, times=2)
        first = {'executor': 'completed', 'roguelike_settlements': [settlement()],
                 'investment': {'count': 4, 'total': 4, 'deposit': 90}}
        with patch.object(roguelike, 'prepare_entry', return_value={'verified': True}), \
                patch.object(roguelike, 'resume_overlay', return_value=self.root), \
                patch.object(roguelike, 'execute_core', side_effect=[first, first]) as execute:
            roguelike.run(self.settings, plan, folder=self.folder, owns_lock=True)
        self.assertEqual(execute.call_args.args[1][0]['params']['investments_count'], 6)
        self.session._configure_run(execute.call_args.args[1], execute.call_args.kwargs['control'])
        self.feed(what='RoguelikeInvestment', count=5, total=5, deposit=-1)
        self.assertEqual(self.session.investment, {'count': 5, 'total': 9, 'deposit': None})

    def test_native_final_boss_stop_is_not_recovered_automatically(self):
        plan = roguelike.task_plan({'tasks': [{'type': 'Roguelike', 'params': {
            'mode': 7, 'theme': 'JieGarden', 'stop_at_final_boss': True}}]})
        event = {'message': 20003, 'body': {'what': 'ExceededLimit', 'taskchain': 'Roguelike',
                 'details': {'task': 'JieGarden@Roguelike@StageDreadfulFoe-5'}}}
        with patch.object(roguelike, 'prepare_entry', return_value={'verified': True}), \
                patch.object(roguelike, 'execute_core', return_value={'executor': 'completed', 'events': [event]}), \
                patch.object(recovery, 'recover') as recover:
            result = roguelike.run(self.settings, plan, folder=self.folder, owns_lock=True)
        self.assertEqual(result['goal_status'], 'stopped_before_final_boss')
        self.assertEqual(result['game_result'], 'unknown')
        recover.assert_not_called()

    def test_sarkaz_special_objective_reports_only_verified_title(self):
        plan = roguelike.task_plan(theme='Sarkaz', mode=7, deep_stop_after=2)
        frame = {'state': 'roguelike_hall_fresh', 'words': [word('机械降门'), word('探索条件')]}
        with patch.object(roguelike_safety, 'capture', return_value=frame), \
                patch.object(roguelike, 'execute_core', return_value={'executor': 'completed',
                    'roguelike_settlements': [settlement()]}) as execute:
            result = roguelike.run(self.settings, plan, folder=self.folder, owns_lock=True)
        self.assertEqual(execute.call_args.kwargs['control']['deep_stop_after'], 2)
        self.assertNotIn('deep_stop_after', execute.call_args.args[1][0]['params'])
        self.assertIn('巫术', result['actionable_hint'])

    def test_failed_worker_finds_locked_squad_and_preview_without_retry(self):
        for theme, mode, frame, task, reason in (
            ('Sarkaz', 7, {'state': 'roguelike_setup', 'words': [word('远程战术分队', (742, 443, 160, 32)),
             word('解锁条件', (781, 491, 87, 23))]}, 'SquadSlowlySwipeToTheRight', 'squad_locked'),
            ('JieGarden', 6, {'state': 'unknown', 'recognized_text': '此页面展示内容为干员在集成战略玩法内进阶后的状态'},
             'MonthlySquadRewardCompleted', 'monthly_operator_preview'),
        ):
            plan = roguelike.task_plan(theme=theme, mode=mode)
            plan['params']['squad'] = '远程战术分队'
            event = {'message': 20001, 'body': {'details': {'task': task}}}
            with patch.object(roguelike, 'prepare_entry', return_value={'verified': True}), \
                    patch.object(roguelike, 'execute_core', return_value={'executor': 'failed', 'events': [event]}) as run, \
                    patch.object(recovery, 'recover', return_value={'executor': 'completed', 'after': frame}):
                result = roguelike.run(self.settings, plan, folder=self.folder, owns_lock=True)
            self.assertEqual(result['goal_status'], reason)
            run.assert_called_once()
