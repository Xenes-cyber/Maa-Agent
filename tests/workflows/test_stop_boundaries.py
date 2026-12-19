import json
from contextlib import nullcontext
from unittest.mock import Mock, patch

from maa_agent.battle import workflow
from maa_agent.managed import recovery, roguelike, roguelike_safety

from tests.regression_helpers import IsolatedTest, chain_settings, word


class BattleCancellationTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.replace(workflow, 'RUNS', self.root / 'runs')
        self.stack.enter_context(patch.object(workflow, 'retain_observation', side_effect=lambda observation, *args: observation))
        self.document = {'stage_name': 'main_01-01', 'actions': [{'type': 'Output'}]}
        self.copilot = self.save(self.root / 'copilot.json', self.document)

    def test_real_executor_failure_keeps_native_status_and_evidence(self):
        vision = Mock()
        vision.open_stage.return_value = {'state': 'stage_ready', 'stage_text': ['1-1'],
                                         'sanity': 10, 'ap_cost': 1, 'words': [word('开始行动', (1090, 630, 150, 44))]}
        vision.observe.return_value = vision.open_stage.return_value
        for executor in ('failed', 'timed_out', 'cancelled'):
            native = {'executor': executor, 'error': 'native stopped', 'evidence': {'screenshot': 'native.png'}}
            with self.subTest(executor=executor), \
                    patch.object(workflow, 'stage_ids', return_value={'main_01-01'}), \
                    patch.object(workflow, 'tap_text'), patch.object(workflow, 'prepared_page'), \
                    patch.object(workflow, 'run_phase', return_value=native):
                result = workflow.advance_stage(self.settings, '1-1', self.copilot, practice_first=False,
                                                skip_story=False, vision=vision, owns_lock=True)
                self.assertEqual(result['executor'], executor)
                self.assertEqual(result['game_result'], 'unknown')
                self.assertEqual(result['real'], native)
                self.assertEqual(result['error'], 'native stopped')
                saved = json.loads((workflow.RUNS / result['run_id'] / 'result.json').read_text())
                self.assertEqual(saved['executor'], executor)

    def test_chain_return_failures_stop_the_suffix_and_publish_result(self):
        settings = chain_settings(self.root, {'main_01-01': '1-1', 'main_01-02': '1-2'})
        self.save(self.root / 'next.json', {**self.document, 'stage_name': 'main_01-02'})
        manifest = self.save(self.root / 'chain.json', [
            {'stage': '1-1', 'file': 'copilot.json'}, {'stage': '1-2', 'file': 'next.json'}])
        cases = [(ValueError('return_page_not_verified'), 'error'),
                 (TimeoutError('return_timeout'), 'timed_out'), (InterruptedError('cancelled'), 'cancelled')]
        for error, executor in cases:
            folder = self.root / executor
            stage = {'run_id': executor, 'executor': 'completed', 'game_result': 'full_clear',
                     'evidence_dir': str(folder)}
            with self.subTest(executor=executor), \
                    patch.object(workflow, 'device_lock', return_value=nullcontext()), \
                    patch.object(workflow, 'retention_scope', return_value=nullcontext()), \
                    patch('maa_agent.device.vision.Vision'), \
                    patch.object(workflow, 'advance_stage', return_value=stage) as advance, \
                    patch.object(workflow, 'dismiss_settlement', side_effect=error):
                result = workflow.advance_chain(settings, manifest)
                self.assertFalse(result['completed'])
                self.assertEqual(len(result['stages']), 1)
                self.assertEqual(result['stages'][0]['executor'], executor)
                self.assertEqual(result['stages'][0]['game_result'], 'full_clear')
                advance.assert_called_once()
                saved = json.loads((folder / 'result.json').read_text())
                self.assertEqual(saved['executor'], executor)
                self.assertEqual(saved['game_result'], 'full_clear')

    def test_cancel_during_final_settlement_capture_is_retained(self):
        folder = self.root / 'settlement'
        folder.mkdir()
        vision = Mock()
        def final_capture(**kwargs):
            if kwargs.get('name') == 'after':
                (folder / 'cancel').touch()
            return {'state': 'settlement'}
        vision.observe.side_effect = final_capture
        with self.assertRaises(InterruptedError):
            workflow.settle(vision, folder, False)
        vision.click_match.assert_not_called()


class ExplorationDeadlineTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.plan = roguelike.task_plan(resume=True)
        self.clock = [0]

    def test_disabled_or_malformed_roguelike_tasks_are_rejected(self):
        tasks = [None, [], 'Roguelike']
        tasks += [{'type': 'Roguelike', 'params': params} for params in (None, [], 'params')]
        tasks += [{'type': 'Roguelike', 'params': {}, flag: value}
                  for flag in ('enable', 'enabled') for value in (False, None, 0, 'false')]
        for task in tasks:
            with self.subTest(task=task), self.assertRaises(ValueError):
                roguelike.task_plan({'tasks': [task]})
        plan = roguelike.task_plan({'tasks': [{'type': 'Roguelike', 'params': {}, 'enabled': True}]})
        self.assertEqual(plan['params']['theme'], 'JieGarden')

    def test_expired_entry_capture_never_starts_navigation_or_settlement(self):
        for state in ('home', 'roguelike_settlement_overview'):
            self.clock[0] = 0
            def late_capture(*args, state=state):
                self.clock[0] = 11
                return {'state': state}
            with self.subTest(state=state), \
                    patch.object(roguelike_safety.time, 'monotonic', side_effect=lambda: self.clock[0]), \
                    patch.object(roguelike_safety, 'capture', side_effect=late_capture), \
                    patch.object(roguelike_safety, 'execute_core') as native, \
                    patch.object(roguelike_safety, 'recover') as recover_entry, \
                    patch.object(roguelike_safety, 'entry_overlay'):
                with self.assertRaises(TimeoutError):
                    roguelike_safety.prepare_entry(self.settings, {**self.plan, 'resume': False},
                                                   self.root / 'entry', timeout=10)
                native.assert_not_called()
                recover_entry.assert_not_called()

    def test_cancelled_entry_navigation_does_not_reobserve_or_resume(self):
        with patch.object(roguelike_safety, 'capture', return_value={'state': 'home'}) as capture, \
                patch.object(roguelike_safety, 'execute_core', return_value={'executor': 'cancelled'}), \
                patch.object(roguelike_safety, 'entry_overlay'), \
                self.assertRaises(InterruptedError):
            roguelike_safety.prepare_entry(self.settings, {**self.plan, 'resume': False}, self.root / 'entry')
        capture.assert_called_once()

    def test_cancelled_settlement_recovery_keeps_the_cancelled_status(self):
        with patch.object(roguelike_safety, 'capture', return_value={'state': 'roguelike_settlement_overview'}), \
                patch.object(roguelike_safety, 'recover', return_value={'executor': 'cancelled'}), \
                self.assertRaises(InterruptedError):
            roguelike_safety.prepare_entry(self.settings, self.plan, self.root / 'entry')

    def run_with_recovery(self, recover_result, elapsed=10, timeout=30):
        def native(*args, **kwargs):
            self.clock[0] = elapsed
            return {'executor': 'failed', 'error': 'native stopped'}
        with patch.object(roguelike.time, 'monotonic', side_effect=lambda: self.clock[0]), \
                patch.object(roguelike, 'prepare_entry', return_value={'verified': True}), \
                patch.object(roguelike, 'resume_overlay'), \
                patch.object(roguelike, 'execute_core', side_effect=native), \
                patch.object(recovery, 'recover', return_value=recover_result) as recover_entry:
            result = roguelike.run(self.settings, self.plan, timeout=timeout, folder=self.root / 'run', owns_lock=True)
        return result, recover_entry

    def test_automatic_recovery_uses_only_the_remaining_run_budget(self):
        result, recover_entry = self.run_with_recovery({'executor': 'error', 'recovered': False})
        self.assertEqual(result['executor'], 'failed')
        self.assertEqual(recover_entry.call_args.kwargs['timeout'], 20)

    def test_automatic_recovery_allows_ninety_seconds_for_stacked_daily_prompts(self):
        _, recover_entry = self.run_with_recovery({'executor': 'error', 'recovered': False}, timeout=600)
        self.assertEqual(recover_entry.call_args.kwargs['timeout'], 90)

    def test_expired_run_never_starts_automatic_recovery(self):
        result, recover_entry = self.run_with_recovery({'executor': 'error'}, elapsed=31)
        self.assertEqual(result['executor'], 'timed_out')
        self.assertEqual(result['phases'][0]['execution']['executor'], 'failed')
        recover_entry.assert_not_called()

    def test_cancelled_automatic_recovery_keeps_the_cancelled_status(self):
        result, recover_entry = self.run_with_recovery({'executor': 'cancelled'})
        self.assertEqual(result['executor'], 'cancelled')
        self.assertFalse(result['game_stopped'])
        recover_entry.assert_called_once()

    def test_startup_recovery_is_bounded_by_the_run_budget(self):
        self.plan['startup'] = [{'type': 'StartUp', 'params': {}}]
        with patch.object(roguelike.time, 'monotonic', return_value=0), \
                patch.object(recovery, 'recover', return_value={'executor': 'error'}) as recover_entry, \
                patch.object(roguelike, 'execute_core') as native:
            result = roguelike.run(self.settings, self.plan, timeout=10, folder=self.root / 'startup', owns_lock=True)
        self.assertEqual(result['executor'], 'error')
        self.assertEqual(recover_entry.call_args.kwargs['timeout'], 10)
        native.assert_not_called()
