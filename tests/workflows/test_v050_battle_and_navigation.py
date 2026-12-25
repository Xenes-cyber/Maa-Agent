"""Regression tests for v0.5.0 static lint, match --avoid/--pin-groups, stall watchdog, cancel --exit-battle, navigate, guarded tap, and expiring potions."""
import io
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

from maa_agent.accounts import account as account_mod
from maa_agent.artifacts import retention
from maa_agent.battle import copilot, intel, navigation, potions, workflow
from maa_agent.config import Settings, read_json
from maa_agent.device import ui
from maa_agent.device.state import interpret
from maa_agent.execution import leases, runner

from tests.regression_helpers import CliTest, chain_settings, word

_TEST_CHARS = {
    '年': {
        'id': 'char_2014_nian',
        'name': '年',
        'profession': 'TANK',
        'subProfessionId': 'protector',
        'phases': [{'maxLevel': 50}, {'maxLevel': 80}, {'maxLevel': 90}],
        'skills': [{'skillId': 'sk1'}, {'skillId': 'sk2'}, {'skillId': 'sk3'}],
    },
    '星熊': {
        'id': 'char_136_hsguma',
        'name': '星熊',
        'profession': 'TANK',
        'subProfessionId': 'protector',
        'phases': [{'maxLevel': 50}, {'maxLevel': 80}, {'maxLevel': 90}],
        'skills': [{'skillId': 'sk1'}, {'skillId': 'sk2'}, {'skillId': 'sk3'}],
    },
    '望': {
        'id': 'char_2025_wang',
        'name': '望',
        'profession': 'CASTER',
        'subProfessionId': 'corecaster',
        'phases': [{'maxLevel': 50}, {'maxLevel': 80}, {'maxLevel': 90}],
        'skills': [{'skillId': 'sk1'}, {'skillId': 'sk2'}, {'skillId': 'sk3'}],
    },
    '桃金娘': {
        'id': 'char_151_myrtle',
        'name': '桃金娘',
        'profession': 'PIONEER',
        'subProfessionId': 'standardbearer',
        'phases': [{'maxLevel': 45}, {'maxLevel': 60}, {'maxLevel': 70}],
        'skills': [{'skillId': 'sk1'}, {'skillId': 'sk2'}],
    },
    '凛御银灰': {
        'id': 'char_1044_svash2',
        'name': '凛御银灰',
        'profession': 'PIONEER',
        'subProfessionId': 'strategist',
        'phases': [{'maxLevel': 50}, {'maxLevel': 80}, {'maxLevel': 90}],
        'skills': [{'skillId': 'sk1'}, {'skillId': 'sk2'}, {'skillId': 'sk3'}],
    },
}


class LintAndMatchEnhancementTests(CliTest):
    def setUp(self):
        super().setUp()
        self.replace(account_mod, 'DATA', self.root / 'data')
        self.replace(intel, 'DATA', self.root / 'data')
        self.save(self.root / 'data/game-data/character_table.json', {v['id']: v for v in _TEST_CHARS.values()})

    def test_lint_catches_top_row_up_swipe_kills_block_missing_target_long_delay_and_12_slot_risk(self):
        opers = [{'name': f'干员{i}', 'skill': 1, 'skill_usage': 1 if i == 0 else 0} for i in range(11)]
        doc = {
            'stage_name': 'tough_16-15',
            'opers': opers,
            'actions': [
                {'type': 'Deploy', 'name': '干员0', 'location': [8, 3], 'direction': 'Up'},
                {'type': 'Deploy', 'location': [4, 4]},
                {'type': 'Skill', 'kills': 35, 'post_delay': 8000},
                {'type': 'SkillDaemon'},
            ],
        }
        report = copilot.lint(doc, game_data=self.root / 'data/game-data')
        kinds = {w['kind'] for w in report['warnings'] if 'kind' in w}
        self.assertIn('rightmost_card_prts_lock_risk', kinds)
        self.assertIn('top_row_up_swipe_risk', kinds)
        self.assertIn('missing_action_target', kinds)
        self.assertIn('kills_wait_blocks_auto_skill', kinds)
        self.assertIn('pre_daemon_long_delay', kinds)

    def test_match_supports_avoid_borrow_recommendation_low_training_warning_and_pin_groups(self):
        self.save(self.root / 'data/accounts/current/roster.json', {
            'scan_complete': True,
            'operators': [
                {'id': 'char_2014_nian', 'name': '年', 'elite': 2, 'level': 80, 'rarity': 6,
                 'skill_level': 7, 'masteries': [0, 3, 0]},
                {'id': 'char_2025_wang', 'name': '望', 'elite': 2, 'level': 90, 'rarity': 6},
                {'id': 'char_151_myrtle', 'name': '桃金娘', 'elite': 1, 'level': 60, 'rarity': 4},
                {'id': 'char_1044_svash2', 'name': '凛御银灰', 'elite': 1, 'level': 80, 'rarity': 6},
            ],
        })
        plan = self.save(self.root / 'h17.json', {
            'stage_name': 'main_17-04#f#',
            'opers': [
                {'name': '桃金娘', 'skill': 1},
                {'name': '凛御银灰', 'skill': 3},
            ],
            'groups': [
                {'name': '主盾', 'opers': [{'name': '望', 'skill': 2}, {'name': '年', 'skill': 2}]},
            ],
            'actions': [
                {'type': 'Deploy', 'name': '桃金娘', 'location': [2, 2]},
                {'type': 'Deploy', 'name': '主盾', 'location': [3, 2]},
                {'type': 'Deploy', 'name': '凛御银灰', 'location': [4, 2]},
                {'type': 'SkillDaemon'},
            ],
        })
        avoided_plan = self.save(self.root / 'h17_avoided.json', {
            'stage_name': 'main_17-04#f#',
            'opers': [
                {'name': '桃金娘', 'skill': 1},
                {'name': '望', 'skill': 2},
            ],
            'actions': [
                {'type': 'Deploy', 'name': '桃金娘', 'location': [2, 2]},
                {'type': 'Deploy', 'name': '望', 'location': [3, 2]},
                {'type': 'SkillDaemon'},
            ],
        })
        status, out = self.invoke(
            'copilot', 'match', 'H17-4',
            '--file', plan,
            '--file', avoided_plan,
            '--game-data', self.root / 'data/game-data',
            '--output-dir', self.root / 'matches',
            '--avoid', '望',
            '--allow-borrow',
            '--pin-groups',
            '--full',
        )
        self.assertEqual(status, 0, out)
        self.assertEqual(out['status'], 'matched')
        self.assertEqual(len(out['candidates']), 1)
        cand = out['candidates'][0]
        self.assertEqual(cand['recommended_borrow'], '凛御银灰')
        self.assertEqual(cand['group_expansions'], [{'group': '主盾', 'selected': '年', 'skill': 2}])
        self.assertEqual([w['name'] for w in cand['low_training_warnings']], ['桃金娘'])

        pinned_doc = read_json(cand['file'])
        self.assertEqual(pinned_doc['groups'], [])
        self.assertEqual([op['name'] for op in pinned_doc['opers']], ['桃金娘', '凛御银灰', '年'])
        self.assertEqual(pinned_doc['actions'][1]['name'], '年')


class StallWatchdogAndCancelExitTests(CliTest):
    def setUp(self):
        super().setUp()
        self.replace(runner, 'RUNS', self.root / 'runs')
        self.stack.enter_context(patch.object(retention, 'retention_checkpoint'))

    def test_stall_timeout_stops_stalled_executor_and_captures_failure_frame(self):
        folder = self.root / 'stall-run'
        clock = [10.0]

        def fake_monotonic():
            return clock[0]

        def fake_sleep(seconds):
            clock[0] += 5.0

        proc = Mock()
        proc.pid = 8888
        proc.returncode = 1
        proc.stdout = io.BytesIO(b'')
        polls = iter([None, None, None, None, None, 1])
        proc.poll.side_effect = lambda: next(polls, 1)

        capture = Mock(return_value={'path': str(folder / 'failure.png'), 'observed_at': '2026-12-25T10:00:30+00:00'})
        with patch('subprocess.Popen', return_value=proc), \
                patch.object(runner.time, 'monotonic', side_effect=fake_monotonic), \
                patch.object(runner.time, 'sleep', side_effect=fake_sleep), \
                patch.object(leases, 'foreground_caller', return_value=None):
            result = runner.execute(self.settings, {'tasks': []}, folder, timeout=600,
                                    capture=capture, stall_timeout=12)

        self.assertEqual(result['executor'], 'stalled')
        self.assertEqual(result['error_code'], 'no_progress')
        proc.terminate.assert_called_once()
        capture.assert_called_once()

    def test_cancel_with_exit_battle_stops_run_and_abandons_combat_in_one_step(self):
        run_id = 'c3' * 16
        self.assertEqual(self.invoke('cancel', run_id, '--expected-stage', '16-16')[0], 2)

        vision = Mock()
        vision.open_stage.return_value = {'state': 'stage_ready', 'stage_verified': True}
        with patch.object(Settings, 'load', return_value=self.settings), \
                patch('maa_agent.cli.device_lock', return_value=nullcontext()), \
                patch('maa_agent.device.vision.Vision', return_value=vision), \
                patch('maa_agent.execution.runner.cancel_and_wait', return_value='cancelled') as wait_stop, \
                patch('maa_agent.battle.battle_exit.exit_battle',
                      return_value={'game_stopped': True, 'exit_verified': True, 'steps': []}) as leave:
            status, out = self.invoke('cancel', run_id, '--exit-battle', '--expected-stage', '16-16')

        self.assertEqual(status, 0, out)
        wait_stop.assert_called_once_with(run_id)
        leave.assert_called_once_with(vision)
        self.assertEqual(out['cancelled_run_id'], run_id)
        self.assertTrue(out['exit_verified'])
        self.assertTrue(out['stage']['stage_verified'])


class NavigationRecoveryTapAndPotionTests(CliTest):
    def setUp(self):
        super().setUp()
        self.settings = chain_settings(self.root, {'tough_16-15': '16-16', 'main_13-04#f#': 'H13-4'})
        for mod in (navigation, workflow, runner, ui):
            self.replace(mod, 'RUNS', self.root / 'runs')
        self.stack.enter_context(patch.object(retention, 'retention_checkpoint'))

    def test_adverse_start_operation_alias_and_cross_chapter_navigation_with_login_recovery(self):
        # EP16/17 Adverse Start button says 开始作战 instead of 开始行动.
        adverse_drawer = interpret([
            word('16-16', (920, 95, 110, 32)),
            word('标准作战', (820, 90, 110, 30)),
            word('敌方情报', (920, 420, 110, 28)),
            word('开始作战', (1095, 642, 140, 42)),
            word('-21', (1130, 625, 50, 24)),
        ])
        self.assertEqual(adverse_drawer['state'], 'stage_ready')
        self.assertEqual(adverse_drawer['difficulty'], 'adverse')
        self.assertEqual(adverse_drawer['ap_cost'], 21)

        self.assertEqual(navigation.parse_main_chapter('H13-4'), 13)
        self.assertEqual(navigation.parse_main_chapter('16-16'), 16)
        self.assertIsNone(navigation.parse_main_chapter('UR-EX-8'))

        vision = Mock()
        vision.home.return_value = {'state': 'home'}
        vision.recover_non_battle_interrupt = Mock(side_effect=[True, False, False, False, False])
        vision.observe.side_effect = [
            {'state': 'data_sync_prompt', 'words': []},
            {'state': 'home', 'words': []},
            {'state': 'terminal', 'words': [word('主题曲', (200, 660, 100, 32))]},
            {'state': 'navigable_page', 'words': [word('EPISODE 13', (640, 360, 160, 36))]},
            {'state': 'navigable_page', 'words': [word('13-2', (520, 350, 80, 28))]},
        ]
        vision.open_stage.return_value = {'state': 'stage_ready', 'stage_text': ['H13-4'], 'stage_verified': True}
        with patch.object(Settings, 'load', return_value=self.settings), \
                patch.object(navigation, 'device_lock', return_value=nullcontext()), \
                patch('maa_agent.device.vision.Vision', return_value=vision), \
                patch('maa_agent.execution.runner.execute', return_value={'executor': 'completed'}), \
                patch('maa_agent.battle.navigation.time.sleep'):
            status, nav = self.invoke('navigate', '--stage', 'H13-4', '--difficulty', 'adverse')

        self.assertEqual(status, 0, nav)
        self.assertTrue(nav['stage_verified'])
        self.assertEqual(nav['phases'][0], {'phase': 'chapter_navigation', 'chapter': 13})
        vision.open_stage.assert_called_once_with('H13-4', cancel_paths=unittest_any(), difficulty='adverse')

    def test_guarded_tap_allows_normal_popups_and_blocks_desktop_sanity_and_proxy_modals(self):
        vision = Mock()
        vision.controller.post_click.return_value = SimpleNamespace(done=True, succeeded=True)
        with patch.object(Settings, 'load', return_value=self.settings), \
                patch.object(ui, 'device_lock', return_value=nullcontext()), \
                patch('maa_agent.device.vision.Vision', return_value=vision):
            for blocked_state in ('android_desktop', 'sanity_prompt', 'auto_deploy_save_prompt'):
                vision.observe.return_value = {'state': blocked_state, 'words': []}
                code, err = self.invoke('tap', '640', '360')
                self.assertEqual(code, 3, err)
                vision.controller.post_click.assert_not_called()

            vision.observe.side_effect = [
                {'state': 'navigable_page', 'words': []},
                {'state': 'stage_ready', 'words': []},
            ]
            code, ok = self.invoke('tap', '640', '360', '--expect-state', 'navigable_page')
            self.assertEqual(code, 0, ok)
            self.assertEqual(ok['state'], 'stage_ready')

    def test_expiring_potion_guardrail_and_practice_failure_diagnosis(self):
        plan = self.save(self.root / 'cm.json', {
            'stage_name': 'tough_16-15',
            'opers': [{'name': '桃金娘', 'skill': 1}],
            'actions': [{'type': 'SkillDaemon'}],
        })

        # 1. Practice 2-star failure stops before real battle and outputs practice_diagnosis.
        stage_low_ap = {
            'state': 'stage_ready',
            'stage_text': ['16-16'],
            'difficulty': 'adverse',
            'sanity': 5,
            'ap_cost': 21,
            'words': [
                word('16-16', (920, 95, 110, 32)),
                word('演习', (965, 642, 95, 42)),
                word('开始作战', (1105, 642, 140, 42)),
            ],
        }
        vision = Mock()
        vision.story_step.return_value = False
        vision.open_stage.return_value = stage_low_ap
        vision.observe.side_effect = [stage_low_ap, {'state': 'formation', 'words': []}]
        fake_practice = {
            'executor': 'completed',
            'game_result': 'partial_clear',
            'after': {'state': 'settlement', 'stars': 2},
            'failure_frame_summary': {
                'first_life_drop': {'frame_index': 4, 'summary': 'LP 3->2'},
                'pitfalls': [{'kind': 'swipe_out_of_bounds', 'detail': 'oob'}],
                'timeline_file': str(self.root / 'timeline.json'),
            },
        }
        with patch.object(workflow, 'run_phase', return_value=fake_practice) as run_phase:
            failed_res = workflow.advance_stage(
                self.settings, '16-16', plan, difficulty='adverse',
                vision=vision, owns_lock=True, potion_max_expiry_days=3,
            )
        self.assertEqual(run_phase.call_count, 1)
        self.assertIn('practice_not_three_stars', failed_res['error'])
        self.assertEqual(failed_res['practice_diagnosis']['first_life_drop']['frame_index'], 4)
        self.assertEqual(failed_res['practice_diagnosis']['pitfalls'][0]['kind'], 'swipe_out_of_bounds')

        # 2. Expiring potion prompt inspection: accepts <=3 days / hours, rejects >3 days or stone tab.
        ok_prompt = [
            word('使用药剂恢复', (720, 95, 180, 32)),
            word('剩余 2 天', (680, 330, 110, 26)),
            word('确认', (1080, 565, 70, 30)),
        ]
        parsed_ok = potions.inspect_sanity_potion_prompt(ok_prompt)
        self.assertTrue(parsed_ok['medicine_tab_verified'] and parsed_ok['available'])
        self.assertEqual(parsed_ok['expiry_days'], 2)

        too_fresh = [
            word('使用药剂恢复', (720, 95, 180, 32)),
            word('剩余 7 天', (680, 330, 110, 26)),
        ]
        self.assertEqual(potions.inspect_sanity_potion_prompt(too_fresh)['expiry_days'], 7)

        stone_only = [word('使用源石恢复', (980, 95, 180, 32))]
        self.assertFalse(potions.inspect_sanity_potion_prompt(stone_only)['medicine_tab_verified'])

        # 3. End-to-end potion consumption drinks verified 2-day potion and enters formation with stone=0.
        p_vision = Mock()
        p_vision.controller.post_click.return_value = SimpleNamespace(done=True, succeeded=True)
        stage_refilled = {**stage_low_ap, 'sanity': 85}
        p_vision.observe.side_effect = [
            {'state': 'sanity_prompt', 'words': ok_prompt},
            stage_refilled,
            {'state': 'formation', 'words': []},
        ]
        with patch('maa_agent.battle.potions.time.sleep'):
            entered, used = potions.consume_expiring_potions_and_start(
                p_vision, self.root / 'pot-run', '16-16', stage_low_ap, max_expiry_days=3
            )
        self.assertEqual(entered['state'], 'formation')
        self.assertEqual(len(used), 1)
        self.assertEqual(used[0]['expiry_days'], 2)


def unittest_any():
    class _Any:
        def __eq__(self, other):
            return True
    return _Any()
