"""Public CLI preflight and approval boundaries, without a device."""
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from maa_agent.accounts import account, daily
from maa_agent.config import Settings

from maa_agent import config
from tests.regression_helpers import CliTest


class SpendingTests(CliTest):
    def setUp(self):
        super().setUp()
        self.replace(config, 'ROOT', self.root)
        self.replace(config, 'RUNTIME', self.root / 'runtime')
        self.replace(account, 'DATA', self.root / 'data')
        self.replace(daily, 'ROOT', self.root)
        self.plan = self.save(self.root / 'plan.json', [
            {'operator': '巫恋', 'native': {'elite': 2, 'skill_mastery': [0, 3, 0]}},
            {'operator': '芬', 'level': 50}])
        self.train = ['raise-operator', self.plan, '--account', 'one']

    def test_offline_batch_preview_exposes_the_whole_plan_without_loading_a_device(self):
        with patch.object(Settings, 'load', side_effect=AssertionError('device setup')):
            code, result = self.invoke(*self.train, '--dry-run')
        self.assertEqual(code, 0, result)
        self.assertFalse(result['game_input'])
        self.assertTrue(result['confirmation_required'])
        self.assertEqual(result['account'], 'one')
        self.assertEqual(result['changes'], [
            {'operator': '巫恋', 'native': {'elite': 2, 'skill_mastery': [0, 3, 0]}},
            {'operator': '芬', 'level': 50}])
        self.assertEqual(result['estimate']['status'], 'unavailable')
        self.assertTrue(result['confirmation_token'])
        self.assertGreater(result['expires_in_seconds'], 0)

    def test_training_requires_positive_approval_before_environment_checks(self):
        with patch.object(Settings, 'load', side_effect=FileNotFoundError('offline')):
            for flags in ([], ['--confirm', 'bogus']):
                code, result = self.invoke(*self.train, *flags)
                self.assertEqual((code, result['error_code']), (3, 'intervention_required'))
                self.assertIn('--dry-run', result['error'])
        self.assertFalse(config.RUNTIME.exists())

    def test_token_is_bound_to_the_account_complete_plan_and_active_profile(self):
        command = [*self.train, '--confirm']
        with patch.object(Settings, 'load', side_effect=AssertionError('unapproved')):
            for changed in ('account', 'profile', 'second_operator'):
                key = self.invoke(*self.train, '--dry-run')[1]['confirmation_token']
                with self.subTest(changed=changed), patch.dict('os.environ', {}):
                    request = command.copy()
                    if changed == 'account':
                        request[3] = 'two'
                    elif changed == 'profile':
                        os.environ['MAA_AGENT_PROFILE'] = 'another'
                    else:
                        plans = config.read_json(self.plan)
                        plans[-1]['level'] = 60
                        self.save(self.plan, plans)
                    status, result = self.invoke(*request, key)
                    self.assertEqual(status, 3, result)
                    self.assertNotIn(key, str(result))

    def test_level_approvals_are_short_lived_and_one_use_even_if_environment_setup_fails(self):
        command = ['level-operator', '巫恋', '--to', '60', '--role', 'SUPPORT', '--from-current']
        with patch.object(Settings, 'load', side_effect=FileNotFoundError('offline')):
            self.assertEqual(self.invoke(*command)[0], 3)
            code, preview = self.invoke(*command, '--dry-run')
            self.assertEqual(code, 0, preview)
            self.assertEqual(preview['changes'], [{'operator': '巫恋', 'level': 60, 'native': {'role': 'SUPPORT'}}])
            self.assertTrue(preview['from_current'])
            token = preview['confirmation_token']
            self.assertEqual(self.invoke(*command, '--confirm', token)[0], 2)
            self.assertEqual(self.invoke(*command, '--confirm', token)[0], 3)
            token = self.invoke(*command, '--dry-run')[1]['confirmation_token']
            self.assertEqual(self.invoke(*command[:-1], '--confirm', token)[0], 3)
            with patch('time.time', return_value=1000):
                preview = self.invoke(*command, '--dry-run')[1]
            with patch('time.time', return_value=1000 + preview['expires_in_seconds']):
                self.assertEqual(self.invoke(*command, '--confirm', preview['confirmation_token'])[0], 3)

    def test_ordinary_daily_preview_lists_effective_tasks_and_needs_no_confirmation(self):
        with patch.object(Settings, 'load', side_effect=FileNotFoundError('offline')):
            status, preview = self.invoke('daily', '--skip-infrast', '--dry-run')
            self.assertEqual(status, 0, preview)
            self.assertFalse(preview['confirmation_required'])
            self.assertNotIn('confirmation_token', preview)
            self.assertEqual([task['type'] for task in preview['changes']], ['Recruit', 'Mall', 'Award'])
            self.assertEqual(preview['changes'][0]['params']['confirm'], [3, 4])
            self.assertFalse(preview['game_input'])
            self.assertEqual(self.invoke('daily')[0], 2)
            self.assertFalse(config.RUNTIME.exists())

    def test_custom_recruitment_checks_effective_defaults_and_consumes_only_a_matching_token(self):
        params = {'select': [4], 'confirm': [3, 4, 6], 'times': 1, 'penguin_id': 'private-id'}
        source = self.save(self.root / 'config/tasks/daily-no-fight.json',
                           {'tasks': [{'type': 'Recruit', 'params': params}]})
        with patch.object(Settings, 'load', side_effect=FileNotFoundError('offline')):
            self.assertEqual(self.invoke('daily')[0], 3)
            preview = self.invoke('daily', '--dry-run')[1]
            self.assertTrue(preview['confirmation_required'])
            self.assertTrue(preview['risks'])
            self.assertNotIn('private-id', str(preview))
            token = preview['confirmation_token']
            params['times'] = 2
            self.save(source, {'tasks': [{'type': 'Recruit', 'params': params}]})
            self.assertEqual(self.invoke('daily', '--confirm', token)[0], 3)
            token = self.invoke('daily', source, '--dry-run')[1]['confirmation_token']
            self.assertEqual(self.invoke('daily', source, '--confirm', token)[0], 2)
            self.assertEqual(self.invoke('daily', source, '--confirm', token)[0], 3)

    def test_recruitment_risk_is_based_on_enabled_tasks_in_the_entire_plan(self):
        ordinary = {'type': 'Recruit', 'params': {'select': [4], 'confirm': [3, 4], 'times': 3}}
        def preview(tasks):
            source = self.save(self.root / 'daily.json', {'tasks': tasks})
            status, data = self.invoke('daily', source, '--dry-run')
            self.assertEqual(status, 0, data)
            return data['confirmation_required']
        self.assertFalse(preview([ordinary, {**ordinary, 'enabled': False}]))
        self.assertTrue(preview([ordinary, ordinary]))
        for edit in ({'select': [5]}, {'confirm': [5]}, {'times': 5}, {'times': True},
                     {'times': -1}, {'expedite': True}, {'skip_robot': False},
                     {'preserve_tags': []}, {'confirm': '3,4'}):
            with self.subTest(edit=edit):
                self.assertTrue(preview([{**ordinary, 'params': {**ordinary['params'], **edit}}]))

    def test_one_token_admits_exactly_one_process(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith('MAA_')}
        env.update(MAA_AGENT_ROOT=str(self.root), MAA_AGENT_CLI=str(self.root / 'missing.exe'), PYTHONUTF8='1')
        command = [sys.executable, '-B', '-m', 'maa_agent', *map(str, self.train)]

        def run(*flags):
            proc = subprocess.run([*command, *flags], env=env, capture_output=True, timeout=25,
                                  text=True, encoding='utf-8', check=False)
            return proc.returncode, json.loads(proc.stdout)

        token = run('--dry-run')[1]['confirmation_token']
        with ThreadPoolExecutor(max_workers=4) as thread_pool:
            replies = list(thread_pool.map(lambda _: run('--confirm', token), range(4)))
        self.assertEqual(sorted(code for code, _ in replies), [3, 3, 3, 5], replies)
        self.assertEqual([result['next'] for code, result in replies if code == 3], ['preview_and_ask_user'] * 3)
        self.assertFalse((self.root / 'data/runs').exists())

    def test_replacing_the_infrastructure_schedule_invalidates_the_approved_daily_plan(self):
        schedule = self.save(self.root / 'schedule.json', {'plans': [{'rooms': {}}]})
        daily_file = self.save(self.root / 'daily.json', {'tasks': [
            {'type': 'Recruit', 'params': {'times': 1, 'select': [5], 'confirm': [5]}},
            {'type': 'Infrast', 'params': {'facility': ['Mfg']}}]})
        command = ['daily', daily_file, '--infrast-file', schedule, '--plan-index', '0']
        code, preview = self.invoke(*command, '--dry-run')
        self.assertEqual(code, 0, preview)
        self.save(schedule, {'plans': [{'rooms': {'Mfg': []}}]})
        with patch.object(Settings, 'load', side_effect=AssertionError('changed plan')):
            self.assertEqual(self.invoke(*command, '--confirm', preview['confirmation_token'])[0], 3)
