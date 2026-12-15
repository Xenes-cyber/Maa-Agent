import argparse
import json
from contextlib import nullcontext
from unittest.mock import Mock, patch

from maa_agent.accounts import daily

from maa_agent import commands
from tests.regression_helpers import IsolatedTest


class DailyCustomInfrastructureTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.replace(daily, 'ROOT', self.root)
        self.schedule = self.save(self.root / 'schedule.json', {'plans': [
            {'name': 'Primary', 'rooms': {'manufacture': [{'operators': ['Fixture'], 'skip': False}]}},
            {'name': 'Relief', 'rooms': {'dormitory': [{'operators': [], 'skip': True}]}}]})

    def test_explicit_custom_shift_keeps_harvest_order_and_guards(self):
        tasks = daily.task_plan(infrast_file=self.schedule, plan_index=1)
        self.assertEqual([t['type'] for t in tasks], ['Recruit', 'Infrast', 'Mall', 'Award'])
        params = tasks[1]['params']
        self.assertEqual(params['mode'], 10000)
        self.assertEqual(params['filename'], str(self.schedule))
        self.assertEqual(params['plan_index'], 1)
        self.assertFalse(params['continue_training'])
        self.assertNotIn('Training', params['facility'])
        self.assertFalse(tasks[2]['params']['credit_fight'])

    def test_zero_index_remains_a_real_selected_shift(self):
        self.assertEqual(daily.task_plan(infrast_file=self.schedule, plan_index=0)[1]['params']['plan_index'], 0)

    def test_task_file_can_supply_its_custom_plan_without_cli_overrides(self):
        source = self.save(self.root / 'daily.json', {'tasks': [{'type': 'Infrast', 'params': {
            'mode': 10000, 'filename': str(self.schedule), 'plan_index': 1, 'facility': ['Mfg', 'Dorm']}}]})
        self.assertEqual(daily.task_plan(source)[0]['params']['facility'], ['Mfg', 'Dorm'])

    def test_skip_infrast_keeps_all_other_enabled_tasks_and_ignores_its_path(self):
        source = self.save(self.root / 'daily.json', {'tasks': [
            {'type': 'Recruit'}, {'type': 'Infrast', 'params': {'mode': 10000, 'filename': 'missing'}}, {'type': 'Award'}]})
        tasks = daily.task_plan(source, skip_infrast=True)
        self.assertEqual([t['type'] for t in tasks], ['Recruit', 'Award'])

    def test_legacy_default_stays_mode_zero(self):
        self.assertEqual(daily.task_plan()[1]['params']['mode'], 0)

    def test_custom_files_accept_bom_and_remain_unchanged(self):
        self.schedule.write_text(json.dumps({'plans': [{'rooms': {}}]}), encoding='utf-8-sig')
        original = self.schedule.read_bytes()
        daily.task_plan(infrast_file=self.schedule, plan_index=0)
        self.assertEqual(self.schedule.read_bytes(), original)

    def test_custom_index_and_skip_conflicts_fail_before_device_ownership(self):
        invalid = [dict(infrast_file=self.schedule), dict(infrast_file=self.schedule, plan_index=-1),
                   dict(infrast_file=self.schedule, plan_index=True), dict(infrast_file=self.schedule, plan_index=2),
                   dict(infrast_file=self.schedule, plan_index=0, skip_infrast=True), dict(plan_index=1)]
        for options in invalid:
            with self.subTest(options=options), patch.object(daily, 'device_lock') as lock, self.assertRaises(ValueError):
                daily.daily(self.settings, **options)
            lock.assert_not_called()

    def test_custom_training_facility_stays_under_its_existing_owner(self):
        source = self.save(self.root / 'daily.json', {'tasks': [{'type': 'Infrast', 'params': {
            'mode': 10000, 'filename': str(self.schedule), 'plan_index': 0, 'facility': ['Training']}}]})
        with self.assertRaises(ValueError):
            daily.task_plan(source)

    def test_explicit_custom_options_require_an_enabled_infrastructure_task(self):
        source = self.save(self.root / 'daily.json', {'tasks': [{'type': 'Award'}]})
        with self.assertRaises(ValueError):
            daily.task_plan(source, infrast_file=self.schedule, plan_index=0)

    def test_daily_executes_custom_shift_in_the_shared_native_path(self):
        current = Mock()
        current.home.return_value = {'state': 'home', 'sanity': 12}
        self.replace(daily, 'RUNS', self.root / 'runs')
        with patch.object(daily, 'device_lock', side_effect=lambda settings: nullcontext()), \
                patch.object(daily, 'retention_scope', side_effect=lambda *args: nullcontext()), \
                patch.object(daily, 'retain_observation', side_effect=lambda observation, *args: observation), \
                patch('maa_agent.device.vision.Vision', return_value=current), patch('maa_agent.accounts.guard.assert_clear'), \
                patch.object(daily, 'execute_core', return_value={'executor': 'completed'}) as execute:
            result = daily.daily(self.settings, infrast_file=self.schedule, plan_index=1)
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual(execute.call_args.args[1][1]['params']['mode'], 10000)
        self.assertEqual(execute.call_args.kwargs['cancel_paths'][0].name, 'cancel')
        self.assertEqual(current.home.call_count, 2)

    def test_cli_forwards_the_zero_shift_index(self):
        parser = argparse.ArgumentParser()
        commands.add_commands(parser.add_subparsers(dest='command'))
        args = parser.parse_args(['daily', '--infrast-file', str(self.schedule), '--plan-index', '0'])
        with patch.object(commands.Settings, 'load', return_value=self.settings), patch.object(daily, 'daily') as run:
            commands.dispatch(args)
        self.assertEqual(run.call_args.kwargs['plan_index'], 0)
        self.assertEqual(run.call_args.kwargs['infrast_file'], self.schedule)
