"""No device or scheduler. Replay exploration boundaries, deposits and day changes."""
import io
from datetime import UTC, datetime
from unittest.mock import Mock, patch

from maa_agent.config import read_json
from maa_agent.execution import native, runner
from maa_agent.managed import daemon, recovery, roguelike, roguelike_safety

from tests.regression_helpers import CliTest, settlement


def event(task, message=20001):
    return {'message': message, 'body': {'taskchain': 'Roguelike', 'subtask': 'ProcessTask',
                                         'details': {'task': task}}}


def interrupted():
    events = [{'message': 10001, 'body': {'taskchain': 'Roguelike'}}]
    for step in ('Begin', 'ChooseDifficultyEnter', 'ChooseDifficultyConfirm', 'StartExplore'):
        events.extend([event(step), event(step, 20002)])
    events += [{'message': 2, 'body': {'what': 'ScreencapCost'}},
               {'message': 20000, 'body': {'taskchain': 'Roguelike', 'subtask': 'ProcessTask'}},
               {'message': 10000, 'body': {'taskchain': 'Roguelike'}},
               {'message': 3, 'body': {'taskchain': 'Roguelike'}}]
    return {'executor': 'failed', 'events': events, 'event_count': len(events),
            'events_truncated': False, 'log_capture_complete': True, 'roguelike_settlements': []}


def completed(n, total):
    return {'executor': 'completed', 'roguelike_settlements': [settlement(i + 1) for i in range(n)],
            'at_exploration_boundary': True, 'stopped_after_current': True,
            'investment': {'count': 1, 'total': total, 'deposit': 50 + total}}


def plan(count=23, theme='Phantom', **kwargs):
    return roguelike.task_plan({'tasks': [{'type': 'Roguelike', 'params': {
        'theme': theme, 'mode': 1, 'starts_count': count, 'investments_count': 100}}]}, **kwargs)


CLOSED = {'executor': 'completed', 'settlement_committed': True, 'recovered': True,
          'after': {'state': 'roguelike_hall_fresh'}}


class InvestmentReceipts(CliTest):
    def setUp(self):
        super().setUp()
        self.folder = self.root / 'active'
        self.session = native.NativeSession(self.settings, self.root, connect=False)
        self.session.log = io.StringIO()
        self.session.connection_log = Mock()
        self.configure()

    def configure(self, **controls):
        self.session._configure_run([{'type': 'Roguelike', 'params': {'mode': 1, 'theme': 'Phantom'}}],
                                    {'investment_warn_after': 2, 'investment_stop_after': 4, **controls})

    def feed(self, step):
        self.session._observe_boundaries(event(step))

    def deposit(self, count, total):
        self.session._observe_boundaries({'message': 20003, 'body': {
            'what': 'RoguelikeInvestment', 'details': {'count': count, 'total': total, 'deposit': 50 + total}}})

    def finish(self):
        self.feed('MissionFailedFlag2')
        self.feed('MissionFailedFlag2')
        self.session._observe_boundaries(settlement())
        self.session._publish_settlements(self.folder)
        return read_json(self.folder / 'settlements.json')

    def test_true_deposits_reset_streak_and_repeated_boundary_or_total_never_counts_twice(self):
        self.feed('StartExplore')
        self.deposit(2, 2)
        self.deposit(3, 5)
        self.assertEqual(self.finish()['investment_progress']['last_run_invested'], 5)
        for index in range(1, 5):
            self.feed('StartExplore')
            self.feed('TraderRandomShopping')
            if index == 2:
                self.deposit(0, 5)
            snapshot = self.finish()
            progress = snapshot['investment_progress']
            self.assertEqual(progress['consecutive_empty_runs'], index)
            self.assertEqual(progress['last_run_invested'], 0)
            self.assertEqual(progress['warning'], 'investment_no_progress' if index >= 2 else None)
            self.assertEqual(self.session.boundary_stop.is_set(), index == 4)
        self.assertEqual(len(self.session.roguelike_settlements), 5)
        self.assertEqual(snapshot['investment']['total'], 5)

    def test_empty_streak_crosses_sessions_and_clears_on_payment(self):
        self.feed('StartExplore')
        first = self.finish()
        self.assertNotIn('investment', first)
        self.configure(investment_progress=first['investment_progress'])
        self.feed('StartExplore')
        self.assertEqual(self.finish()['investment_progress']['warning'], 'investment_no_progress')
        self.feed('StartExplore')
        self.deposit(4, 4)
        published = self.finish()['investment_progress']
        self.assertEqual(published['consecutive_empty_runs'], 0)
        self.assertIsNone(published['warning'])
        self.configure(investment_progress=published, investment={'count': 4, 'total': 4, 'deposit': 54})
        self.feed('StartExplore')
        self.deposit(1, 1)
        self.assertEqual(self.finish()['investment_progress']['last_run_invested'], 1)

    def test_progress_and_warning_are_visible_even_without_any_deposit(self):
        progress = self.save(self.folder / 'progress.json', {
            'status': 'progressing', 'observed_at': datetime.now(UTC).isoformat(),
            'last_event_seconds_ago': 0, 'last_progress_seconds_ago': 0})
        self.save(self.root / 'result.json', {'context': {'kind': 'roguelike', 'mode': 1},
                  'executor': 'running', 'active_phase_dir': str(self.folder), 'progress_file': str(progress)})
        for _ in range(2):
            self.feed('StartExplore')
            self.finish()
        for result in (runner._poll_snapshot(self.root), daemon._snapshot(self.root, 'run', {'task_name': 'local'})):
            self.assertEqual(result['investment_progress']['consecutive_empty_runs'], 2)
            self.assertEqual(result['investment_progress']['warning'], 'investment_no_progress')
            self.assertNotIn('investment', result)
        status = daemon._snapshot(self.root, 'run', {'task_name': 'local'})
        self.assertEqual(status['progress']['status'], 'investment_no_progress')
        self.assertEqual(read_json(progress)['status'], 'progressing')

    def test_no_deposit_warning_is_cleared_as_soon_as_a_positive_receipt_arrives(self):
        for _ in range(2):
            self.feed('StartExplore')
            self.finish()
        self.feed('StartExplore')
        self.deposit(3, 3)
        self.session._publish_settlements(self.folder)
        state = read_json(self.folder / 'settlements.json')['investment_progress']
        self.assertIsNone(state['warning'])
        self.assertEqual(state['consecutive_empty_runs'], 0)
        self.assertEqual(self.finish()['investment_progress']['last_run_invested'], 3)

    def test_mode_zero_never_gets_an_investment_streak(self):
        self.session._configure_run([{'type': 'Roguelike', 'params': {'mode': 0}}], {})
        self.assertNotIn('investment_progress', self.finish())

    def test_mode_one_cli_controls_are_local_and_validated_before_device_access(self):
        source = self.save(self.root / 'invest.json', {'tasks': [{'type': 'Roguelike', 'params': {
            'theme': 'Phantom', 'mode': 1}}]})
        with patch('maa_agent.command_groups.managed.Settings.load', return_value=self.settings) as load, \
                patch.object(roguelike, 'run', return_value={}) as run, patch.object(daemon, 'start', return_value={}) as start:
            for prefix in (('roguelike',), ('daemon', 'start')):
                self.assertEqual(self.invoke(*prefix, source, '--investment-warn-after', 3,
                                             '--investment-stop-after', 6)[0], 0)
            for call in (run.call_args, start.call_args):
                self.assertEqual(call.args[1]['investment_warn_after'], 3)
                self.assertEqual(call.args[1]['investment_stop_after'], 6)
                self.assertNotIn('investment_warn_after', call.args[1]['params'])
            load.reset_mock()
            for args in (('--mode', 0, '--investment-warn-after', 2), ('--investment-stop-after', 0),
                         ('--investment-warn-after', -1)):
                self.assertEqual(self.invoke('roguelike', source, *args)[0], 2)
            load.assert_not_called()


class ManagedInvestment(CliTest):
    def setUp(self):
        super().setUp()
        self.folder = self.root / 'run'
        self.core = self.stack.enter_context(patch.object(roguelike, 'execute_core'))
        self.entry = self.stack.enter_context(patch.object(roguelike, 'prepare_entry',
            return_value={'route': 'fresh_exploration', 'verified': True, 'after': {'state': 'roguelike_hall_fresh'}}))
        self.recover = self.stack.enter_context(patch.object(recovery, 'recover', return_value=CLOSED))
        self.capture = self.stack.enter_context(patch.object(roguelike_safety, 'capture',
                                                              return_value={'state': 'data_sync_prompt'}))
        self.stack.enter_context(patch.object(roguelike, 'resume_overlay', return_value=self.root / 'overlay'))

    def execute(self, task, **options):
        return roguelike.run(self.settings, task, folder=self.folder, owns_lock=True, **options)

    def test_automatic_batches_retain_total_budget_and_wait_for_the_hall(self):
        self.core.side_effect = [completed(10, 15), completed(10, 28), completed(3, 31)]
        result = self.execute(plan())
        self.assertEqual(result['executor'], 'completed', result.get('error'))
        tasks = [c.args[1][0]['params'] for c in self.core.call_args_list]
        self.assertEqual([t['starts_count'] for t in tasks], [10, 10, 3])
        self.assertEqual([t['investments_count'] for t in tasks], [100, 85, 72])
        self.assertEqual([c.kwargs['control']['max_runs'] for c in self.core.call_args_list], [10, 10, 3])
        self.assertEqual(self.recover.call_count, 3)
        self.assertTrue(all(c.args[1] == 'settlement' and c.kwargs['finished_exploration']
                            for c in self.recover.call_args_list))
        self.assertEqual(len(result['settlements']), 23)
        self.assertEqual(result['investment']['total'], 31)
        self.assertEqual(len({c.args[2] for c in self.core.call_args_list}), 3)
        self.assertEqual(result['settlement_return']['after']['state'], 'roguelike_hall_fresh')

    def test_live_daemon_reports_settlement_and_sync_instead_of_previous_core_progress(self):
        self.core.side_effect = [interrupted(), completed(1, 4)]
        observed = []
        def recover_step(*args, **kwargs):
            current = daemon._snapshot(self.folder, 'running', {'task_name': 'local'})
            observed.append((current['active_phase'], current['executor'], current['progress']['status']))
            if args[1] == 'resume':
                return {'executor': 'completed', 'actions': ['data_sync_prompt'], 'recovered': True,
                        'after': {'state': 'roguelike_hall_fresh'}}
            return CLOSED
        self.recover.side_effect = recover_step
        result = self.execute(plan(1))
        self.assertEqual(result['executor'], 'completed', result.get('error'))
        self.assertEqual(observed, [('sync_recovery', 'running', 'sync_recovery'),
                                    ('settlement', 'running', 'returning_to_lobby')])

    def test_no_batch_after_cancel_or_unverified_landing(self):
        self.core.return_value = completed(10, 9)
        self.recover.return_value = {'executor': 'completed', 'settlement_committed': True,
                                     'after': {'state': 'roguelike_hall_active'}}
        result = self.execute(plan())
        self.assertEqual(result['executor'], 'error')
        self.assertEqual(result['next'], 'inspect_settlement')
        self.core.assert_called_once()

    def test_one_worker_until_an_earlier_full_or_limit_signal(self):
        for what, goal in (('RoguelikeInvestmentReachFull', 'investment_full'),
                           ('RoguelikeInvestmentReachLimit', 'investment_limit_reached')):
            self.core.reset_mock()
            self.core.return_value = {**completed(2, 7), 'mode_completion': {'body': {'what': what}}}
            result = self.execute(plan())
            self.assertEqual(result['goal_status'], goal)
            self.core.assert_called_once()
            self.recover.assert_not_called()

    def test_zero_progress_across_batch_change_does_not_reset_the_streak(self):
        previous = {'consecutive_empty_runs': 3, 'warn_after': 5, 'stop_after': 10,
                    'last_run_invested': 0, 'warning': None}
        self.core.side_effect = [{**completed(10, 12), 'investment_progress': previous}, completed(1, 15)]
        self.execute(plan(11))
        self.assertEqual(self.core.call_args.kwargs['control']['investment_progress'], previous)

    def test_stop_arriving_at_automatic_batch_handoff_prevents_an_extra_worker(self):
        self.core.return_value = completed(10, 9)
        def closed(*args, **kwargs):
            (self.folder / 'stop-after-current').touch()
            return CLOSED
        self.recover.side_effect = closed
        result = self.execute(plan())
        self.assertTrue(result['stopped_after_current'])
        self.core.assert_called_once()

    def test_user_stop_at_boundary_prevents_cleanup_and_restart(self):
        self.core.return_value = completed(1, 5)
        result = self.execute(plan(), stop_current=True)
        self.assertTrue(result['stopped_after_current'])
        self.core.assert_called_once()
        self.recover.assert_not_called()

    def test_cancel_during_cleanup_cannot_start_next_batch(self):
        self.core.return_value = completed(10, 9)
        def cancelled(*args, **kwargs):
            (self.folder / 'cancel').touch()
            return CLOSED
        self.recover.side_effect = cancelled
        self.assertEqual(self.execute(plan())['executor'], 'cancelled')
        self.core.assert_called_once()

    def test_manual_boundary_stop_during_cleanup_is_not_reported_as_cancellation(self):
        self.core.return_value = completed(10, 9)
        def stop(*args, **kwargs):
            (self.folder / 'stop-after-current').touch()
            return {'executor': 'cancelled', 'actions': []}
        self.recover.side_effect = stop
        result = self.execute(plan())
        self.assertEqual(result['executor'], 'completed')
        self.assertTrue(result['stopped_after_current'])
        self.core.assert_called_once()

    def test_landing_from_previous_batch_is_not_reported_as_current_after_later_interruption(self):
        self.core.side_effect = [completed(10, 9), {'executor': 'failed', 'events_truncated': True}]
        result = self.execute(plan())
        self.assertEqual(result['goal_status'], 'investment_budget_unverified')
        self.assertNotIn('observed_state', result)
        self.assertNotIn('settlement_return', result)
        self.assertEqual(result['phases'][0]['settlement_return']['after']['state'], 'roguelike_hall_fresh')

    def test_zero_income_stop_is_distinct_from_a_successful_target(self):
        self.core.return_value = {**completed(6, 4), 'investment_progress': {
            'warning': 'investment_no_progress', 'consecutive_empty_runs': 5, 'last_run_invested': 0,
            'warn_after': 3, 'stop_after': 5}}
        result = self.execute(plan(investment_warn_after=3, investment_stop_after=5))
        self.assertEqual(result['goal_status'], 'investment_no_progress')
        self.assertEqual(result['executor'], 'stalled')
        self.core.assert_called_once()

    def test_other_themes_keep_their_native_run_limit_and_finish(self):
        self.core.return_value = completed(23, 10)
        self.execute(plan(theme='Sami'))
        self.assertEqual(self.core.call_args.args[1][0]['params']['starts_count'], 23)
        self.recover.assert_not_called()

    def test_verified_sync_before_shop_retries_with_original_allowance(self):
        self.core.side_effect = [interrupted(), completed(1, 6)]
        self.recover.side_effect = [{'executor': 'completed', 'actions': ['data_sync_prompt'],
                                     'recovered': True, 'after': {'state': 'home'}}, CLOSED]
        result = self.execute(plan(1))
        self.assertEqual(result['executor'], 'completed', result)
        self.assertNotEqual(result.get('goal_status'), 'investment_budget_unverified')
        self.assertEqual(len(result['settlements']), 1)
        self.assertEqual(self.core.call_count, 2)
        self.assertEqual(self.core.call_args.args[1][0]['params']['investments_count'], 100)
        self.assertEqual(self.recover.call_args_list[0].args[1], 'resume')

    def test_interrupted_or_truncated_investment_never_retries(self):
        for change in ({'events_truncated': True}, {'log_capture_complete': False},
                       {'events': [event('Begin'), event('StageTraderInvestConfirm')], 'event_count': 2},
                       {'events': []}, {'investment': {'count': 1, 'total': 1, 'deposit': 55}}):
            self.core.return_value = {**interrupted(), **change}
            result = self.execute(plan(1))
            self.assertEqual(result['goal_status'], 'investment_budget_unverified')
            self.recover.assert_not_called()
            self.capture.assert_not_called()

    def test_resume_cannot_be_downgraded_to_a_fresh_run_after_sync(self):
        self.core.side_effect = [interrupted(), completed(1, 6)]
        self.recover.return_value = {'executor': 'completed', 'actions': ['data_sync_prompt'],
                                     'recovered': True, 'after': {'state': 'roguelike_hall_active'}}
        self.entry.side_effect = [{'route': 'fresh_exploration'}, {'route': 'fresh_exploration'}]
        result = self.execute(plan(1))
        self.assertEqual(result['executor'], 'error')
        self.core.assert_called_once()

    def test_sync_rechecks_active_lobby_under_resume_overlay_with_zero_starts(self):
        self.core.side_effect = [interrupted(), completed(1, 6)]
        self.recover.return_value = {'executor': 'completed', 'actions': ['data_sync_prompt'],
                                     'recovered': True, 'after': {'state': 'home'}}
        self.entry.side_effect = [{'route': 'fresh_exploration'}, {'route': 'preserved_exploration',
                                   'after': {'state': 'roguelike_hall_active'}}]
        result = self.execute(plan(1))
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual(self.core.call_args.args[1][0]['params']['starts_count'], 0)
        self.assertIn('resource_overlay', self.core.call_args.kwargs['control'])

    def test_limited_sync_retries_preserve_the_interruption_without_spinning(self):
        self.core.side_effect = [interrupted(), interrupted()]
        self.recover.return_value = {'executor': 'completed', 'actions': ['data_sync_prompt'],
                                     'recovered': True, 'after': {'state': 'home'}}
        result = self.execute({**plan(1), 'recovery_attempts': 1})
        self.assertEqual(result['goal_status'], 'investment_entry_interrupted')
        self.assertEqual(self.core.call_count, 2)
        self.recover.assert_called_once()

    def test_stop_during_sync_prevents_restarting_in_a_fresh_hall(self):
        self.core.return_value = interrupted()
        def stop(*args, **kwargs):
            (self.folder / 'stop-after-current').touch()
            return {'executor': 'completed', 'actions': ['data_sync_prompt'],
                    'recovered': True, 'after': {'state': 'roguelike_hall_fresh'}}
        self.recover.side_effect = stop
        result = self.execute(plan())
        self.assertTrue(result.get('stopped_after_current'))
        self.core.assert_called_once()

    def test_unrelated_screen_or_failed_sync_does_not_claim_an_investment_discrepancy(self):
        self.core.return_value = interrupted()
        self.capture.return_value = {'state': 'unknown'}
        result = self.execute(plan(1))
        self.assertEqual(result['goal_status'], 'investment_entry_interrupted')
        self.recover.assert_not_called()
        self.core.assert_called_once()
        self.capture.return_value = {'state': 'data_sync_prompt'}
        self.recover.return_value = {'executor': 'error', 'error': 'sync_not_verified'}
        result = self.execute(plan(1))
        self.assertEqual(result['goal_status'], 'investment_entry_interrupted')
        self.assertEqual(result['error'], 'sync_not_verified')
        self.assertEqual(self.core.call_count, 2)


class InvestmentEntryChecks(CliTest):
    def test_recovery_rechecks_the_lobby_with_zero_starts_without_a_device(self):
        task = {**plan(), 'recheck_investment_entry': True}
        for state, route in (('roguelike_hall_fresh', 'fresh_exploration'),
                             ('roguelike_hall_active', 'preserved_exploration')):
            frames = [{'state': 'home'}, {'state': state}]
            with patch.object(roguelike_safety, 'capture', side_effect=frames), \
                    patch.object(roguelike_safety, 'entry_overlay', return_value=self.root), \
                    patch.object(roguelike_safety, 'execute_core', return_value={'executor': 'completed'}) as navigate:
                entry = roguelike_safety.prepare_entry(self.settings, task, self.root, automatic=True)
            self.assertEqual(entry['route'], route)
            self.assertEqual(navigate.call_args.args[1][0]['params']['starts_count'], 0)
            self.assertFalse(navigate.call_args.args[1][0]['params']['investment_enabled'])
            self.assertFalse(task['resume'])

    def test_wrong_theme_or_battle_is_not_recovered_as_an_investment_start(self):
        for state in ('roguelike_theme_blocked', 'in_battle', 'android_desktop', 'story_dialogue'):
            with patch.object(roguelike_safety, 'capture', return_value={'state': state}), \
                    patch.object(roguelike_safety, 'execute_core') as run, self.assertRaises(ValueError):
                roguelike_safety.prepare_entry(self.settings, {**plan(), 'recheck_investment_entry': True},
                                               self.root, automatic=True)
            run.assert_not_called()
