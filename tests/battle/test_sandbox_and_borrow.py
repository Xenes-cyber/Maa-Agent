"""Regression tests for owned-underleveled borrowing, 13th support slot counting, and Sandbox Simulation."""
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

from maa_agent.accounts import account as account_mod
from maa_agent.artifacts import retention
from maa_agent.battle import copilot, intel, workflow
from maa_agent.battle.formation import support_occupied
from maa_agent.battle.preflight import prepare_chain
from maa_agent.battle.sandbox import (
    apply_sandbox_after,
    choose_assumption_side,
    prepare_sandbox_stage,
    validate_sandbox_options,
)
from maa_agent.config import read_json
from maa_agent.device.state import interpret, verdict
from maa_agent.device.vision import Vision
from maa_agent.execution import runner
from maa_agent.operations import policy

from tests.regression_helpers import CliTest, chain_settings, word

_CHARS = {
    '凛御银灰': {
        'id': 'char_1044_svash2',
        'name': '凛御银灰',
        'profession': 'PIONEER',
        'subProfessionId': 'strategist',
        'phases': [{'maxLevel': 50}, {'maxLevel': 80}, {'maxLevel': 90}],
        'skills': [{'skillId': 'sk1'}, {'skillId': 'sk2'}, {'skillId': 'sk3'}],
    },
    '德克萨斯': {
        'id': 'char_102_texas',
        'name': '德克萨斯',
        'profession': 'PIONEER',
        'subProfessionId': 'pioneer',
        'phases': [{'maxLevel': 50}, {'maxLevel': 70}, {'maxLevel': 80}],
        'skills': [{'skillId': 'sk1'}, {'skillId': 'sk2'}],
    },
    '桃金娘': {
        'id': 'char_151_myrtle',
        'name': '桃金娘',
        'profession': 'PIONEER',
        'subProfessionId': 'standardbearer',
        'phases': [{'maxLevel': 45}, {'maxLevel': 60}, {'maxLevel': 70}],
        'skills': [{'skillId': 'sk1'}, {'skillId': 'sk2'}],
    },
    'Mon3tr': {
        'id': 'token_10002_kalts_mon3tr',
        'name': 'Mon3tr',
        'profession': 'TOKEN',
        'subProfessionId': 'notchar1',
        'phases': [{'maxLevel': 90}],
        'skills': [],
    },
}


class _SupportFrame:
    shape = (720, 1280, 3)

    def __init__(self, *, badge: bool = False, border: bool = False):
        self.badge = badge
        self.border = border

    def __getitem__(self, position):
        y, x = position
        if 675 <= y <= 715 and 920 <= x < 1180:
            return (190, 130, 10)
        if self.border and 90 <= y < 270 and 1029 <= x <= 1031:
            return (15, 115, 235)
        if self.badge and 78 <= y < 108 and 1148 <= x < 1178:
            if abs((y - 93) - (x - 1163)) == 0 and abs(y - 93) <= 7:
                return (20, 110, 240)
            if abs((y - 93) + (x - 1163)) == 0 and abs(y - 93) <= 7:
                return (20, 110, 240)
            return (20, 22, 26)
        if (self.badge or self.border) and 90 <= y < 290 and 1040 <= x < 1175:
            return (65, 95, 145)
        return (130, 130, 130)


class BorrowAndFormationSupportTests(CliTest):
    def setUp(self):
        super().setUp()
        self.replace(account_mod, 'DATA', self.root / 'data')
        self.stack.enter_context(patch.object(intel, 'character_index', return_value=_CHARS))

    def test_avoid_policy_applies_to_support_and_entire_chain_roster(self):
        self.replace(policy, 'load_policy', Mock(return_value={**policy.DEFAULT_POLICY, 'avoid_operators': ['德克萨斯']}))
        settings = chain_settings(self.root, {'main_01-07': '1-7'})
        self.replace(workflow, 'device_lock', Mock(side_effect=AssertionError('device touched')))
        self.stack.enter_context(patch('maa_agent.operations.resources.overview_path',
                                      return_value=settings.resource_root() / 'Arknights-Tile-Pos/overview.json'))
        avoided, permitted = {'name': '德克萨斯'}, {'name': '桃金娘'}
        for fixed, members, support in [([avoided], [], '德克萨斯'), ([], [avoided, permitted], '德克萨斯'),
                                        ([avoided, permitted], [], '桃金娘'), ([], [avoided], None)]:
            with self.subTest(fixed=fixed, members=members, support=support):
                plan = self.save(self.root / 'plan.json', {
                    'stage_name': 'main_01-07', 'opers': fixed, 'actions': [{'type': 'SkillDaemon'}],
                    'groups': [{'name': '先锋', 'opers': members}] if members else [],
                })
                with self.assertRaisesRegex(ValueError, 'policy_blocked'):
                    copilot.copilot_request(plan, borrow_operator=support)
                entry = {'stage': '1-7', 'file': plan.name}
                if support:
                    entry['borrow_operator'] = support
                chain = self.save(self.root / 'chain.json', [entry])
                status, report = self.invoke('advance-chain', chain, '--check-only')
                self.assertNotEqual(status, 0, report)
                self.assertIn('policy_avoid_operator', [i['code'] for i in report['stages'][0]['issues']])
                status, report = self.invoke('advance-chain', chain, '--check-only', '--allow-avoid')
                self.assertEqual(status, 0, report)

    def test_avoid_filters_execution_copy_before_borrow_and_respects_override_in_worker(self):
        self.replace(policy, 'load_policy', Mock(return_value={**policy.DEFAULT_POLICY, 'avoid_operators': ['德克萨斯']}))
        members = [{'name': '德克萨斯', 'skill': 2}, {'name': '桃金娘', 'skill': 1}]
        document = {'stage_name': 'main_01-07', 'actions': [{'type': 'SkillDaemon'}],
                    'groups': [{'name': '先锋', 'opers': members}]}
        plan = self.save(self.root / 'plan.json', document)
        task, _ = copilot.copilot_request(plan, document=document, borrow_missing=True)
        self.assertEqual(task.document['groups'][0]['opers'], [members[1]])
        self.assertEqual(read_json(plan), document)
        self.assertEqual(len(document['groups'][0]['opers']), 2)
        manifest = self.save(self.root / 'manifest.json', [{'stage': '1-7', 'file': plan.name}])
        plan_snapshot = prepare_chain(chain_settings(self.root, {'main_01-07': '1-7'}), manifest, None, {})
        self.assertEqual(plan_snapshot.stages[0].status, 'ready')
        self.assertEqual(plan_snapshot.stages[0].document['groups'][0]['opers'], [members[1]])
        self.assertEqual(read_json(plan), document)
        task, _ = copilot.copilot_request(plan, borrow_operator='德克萨斯', allow_avoid=True)
        self.assertEqual(len(task.document['groups'][0]['opers']), 2)
        context = {'kind': 'copilot', 'expected_stage': '1-7', 'allow_avoid': True, 'borrow_operator': '德克萨斯'}
        before = {'state': 'stage_ready', 'stage_text': ['1-7']}
        with patch.object(copilot, 'verify_stage_id', return_value={}):
            runner._preflight(self.settings, {'task': task, 'context': context}, {'before': before})
            context['allow_avoid'] = False
            with self.assertRaisesRegex(ValueError, 'policy_blocked'):
                runner._preflight(self.settings, {'task': task, 'context': context}, {'before': before})

    def test_foreground_stage_rejects_avoided_support_before_device_claim(self):
        policy_file = self.root / 'policy.toml'
        policy_file.write_text('avoid_operators = ["德克萨斯"]\n', encoding='utf8')
        self.replace(policy, 'policy_path', lambda: policy_file)
        plan = self.save(self.root / 'one.json', {'stage_name': 'main_01-07', 'actions': [{'type': 'SkillDaemon'}],
                                                   'opers': [{'name': '德克萨斯'}]})
        with patch.object(workflow, 'device_lock', side_effect=AssertionError('device touched')) as lock, \
                patch('maa_agent.config.Settings.load', return_value=self.settings):
            status, result = self.invoke('advance-stage', '1-7', plan, '--borrow-operator', '德克萨斯')
        lock.assert_not_called()
        self.assertEqual(status, 2, result)
        self.assertIn('policy_blocked', result['error'])

    def test_malformed_group_member_cannot_bypass_filter_or_crash_execution(self):
        self.replace(policy, 'load_policy', Mock(return_value={**policy.DEFAULT_POLICY, 'avoid_operators': ['德克萨斯']}))
        members = [{'name': '德克萨斯'}, {'name': '桃金娘'}, {}]
        document = {'stage_name': 'main_01-07', 'actions': [{'type': 'SkillDaemon'}],
                    'groups': [{'name': '先锋', 'opers': members}]}
        with self.assertRaisesRegex(ValueError, 'operator names'):
            copilot.execution_document(document)
        self.assertEqual(len(document['groups'][0]['opers']), 3)
        report = policy.check_strategy_avoid(document, borrow_operator=' 德克萨斯 ')
        self.assertEqual(report['blocked_borrow_operator'], '德克萨斯')
        self.assertFalse(report['allowed'])

    def test_borrow_missing_adds_skill_unlock_elite_floor_without_mutating_source(self):
        plan = {
            'stage_name': 'tough_17-04',
            'opers': [
                {'name': '凛御银灰', 'skill': 3, 'skill_usage': 1},
                {'name': '德克萨斯', 'skill': 2, 'skill_usage': 1},
                {'name': '桃金娘', 'skill': 1, 'skill_usage': 1},
                {'name': 'Mon3tr', 'skill': 3, 'skill_usage': 0},
            ],
            'actions': [{'type': 'SkillDaemon'}],
        }
        source = self.save(self.root / 'h17-4.json', plan)
        original_bytes = source.read_bytes()

        task, stage_id = copilot.copilot_request(source, borrow_missing=True)
        self.assertEqual(stage_id, 'tough_17-04')
        self.assertEqual(source.read_bytes(), original_bytes)
        params = task['tasks'][0]['params']
        self.assertEqual(params['support_unit_usage'], 1)
        self.assertNotIn('support_unit_name', params)

        opers = {op['name']: op for op in task.document['opers']}
        self.assertEqual(opers['凛御银灰']['requirements'], {'elite': 2})
        self.assertEqual(opers['德克萨斯']['requirements'], {'elite': 1})
        self.assertNotIn('requirements', opers['桃金娘'])
        self.assertNotIn('requirements', opers['Mon3tr'])

    def test_borrow_operator_forces_support_unit_and_raises_requirements_above_owned(self):
        plan = {
            'stage_name': 'tough_16-04',
            'opers': [
                {'name': '凛御银灰', 'skill': 3, 'skill_usage': 1},
                {'name': '桃金娘', 'skill': 1, 'skill_usage': 1},
            ],
            'actions': [{'type': 'SkillDaemon'}],
        }
        source = self.save(self.root / 'h16-4.json', plan)
        roster_path = self.root / 'data/accounts/current/roster.json'

        # Owned E1 Lv80 -> raised to E2 and forced via support_unit_usage=2.
        self.save(roster_path, {
            'scan_complete': True,
            'operators': [{'id': 'char_1044_svash2', 'name': '凛御银灰', 'elite': 1, 'level': 80}],
        })
        task, _ = copilot.copilot_request(source, borrow_operator='凛御银灰')
        params = task['tasks'][0]['params']
        self.assertEqual(params['support_unit_usage'], 2)
        self.assertEqual(params['support_unit_name'], '凛御银灰')
        self.assertEqual(task.document['opers'][0]['requirements']['elite'], 2)

        # Owned E2 Lv60 -> raised to E2 Lv61 so MaaCore skips own E2 Lv60 copy.
        self.save(roster_path, {
            'scan_complete': True,
            'operators': [{'id': 'char_1044_svash2', 'name': '凛御银灰', 'elite': 2, 'level': 60}],
        })
        task_e2, _ = copilot.copilot_request(source, borrow_operator='凛御银灰')
        self.assertEqual(task_e2.document['opers'][0]['requirements'], {'elite': 2, 'level': 61})

        # Owned E2 Lv90 SL7 (M0) -> raised to skill_level 8 (M1+).
        self.save(roster_path, {
            'scan_complete': True,
            'operators': [{'id': 'char_1044_svash2', 'name': '凛御银灰', 'elite': 2, 'level': 90,
                           'skill_level': 7, 'skill_mastery': [0, 0, 0]}],
        })
        task_m0, _ = copilot.copilot_request(source, borrow_operator='凛御银灰')
        self.assertEqual(task_m0.document['opers'][0]['requirements'], {'elite': 2, 'skill_level': 8})

        with self.assertRaisesRegex(ValueError, 'not declared'):
            copilot.copilot_request(source, borrow_operator='维什戴尔')

    def test_borrow_missing_with_account_auto_targets_single_underleveled_owned_operator(self):
        plan = {
            'stage_name': 'tough_17-04',
            'opers': [
                {'name': '凛御银灰', 'skill': 3, 'requirements': {'elite': 2, 'level': 90}},
                {'name': '桃金娘', 'skill': 1, 'requirements': {'elite': 1, 'level': 60}},
            ],
            'actions': [{'type': 'SkillDaemon'}],
        }
        source = self.save(self.root / 'auto-borrow.json', plan)
        self.save(self.root / 'data/accounts/current/roster.json', {
            'scan_complete': True,
            'operators': [
                {'id': 'char_1044_svash2', 'name': '凛御银灰', 'elite': 2, 'level': 60},
                {'id': 'char_151_myrtle', 'name': '桃金娘', 'elite': 2, 'level': 70},
            ],
        })
        task, _ = copilot.copilot_request(source, borrow_missing=True, account='current')
        params = task['tasks'][0]['params']
        self.assertEqual(params['support_unit_usage'], 2)
        self.assertEqual(params['support_unit_name'], '凛御银灰')

    @patch.dict('sys.modules', {'maa.pipeline': SimpleNamespace(JTemplateMatch=dict, JOCR=dict)})
    def test_support_slot_counts_thirteenth_card_and_reconciles_12_denominator(self):
        self.assertFalse(support_occupied(_SupportFrame()))
        self.assertFalse(support_occupied(_SupportFrame(badge=True, border=False)))
        frame = _SupportFrame(badge=True, border=True)
        self.assertTrue(support_occupied(frame))

        vision = Vision.__new__(Vision)
        vision.templates = {'formation_card': 'lv'}
        vision.controller = Mock()
        vision.controller.post_screencap.return_value = Mock(done=True, succeeded=True, get=lambda: frame)
        bar = [word(t, (900, 50, 140, 35)) for t in ('快捷编队', '助战干员', '7/12')]
        occupied_slots = {0, 1, 2, 3, 6, 7, 8}
        vision.recognize = Mock(side_effect=[SimpleNamespace(raw_detail={'all': bar})] +
                                [SimpleNamespace(hit=n in occupied_slots) for n in range(12)])
        names = ['桃金娘', '德克萨斯', '黍', '闪灵', '星熊', '华法琳', '白面鸮']
        vision.read_words = Mock(side_effect=[[word(name, (120, 320, 100, 30))] for name in names])
        with patch('maa_agent.device.vision.empty_card', side_effect=lambda _, n: n not in occupied_slots):
            page = vision.observe(save=False, maintain_cache=False)

        self.assertEqual(page['formation_own_count'], 7)
        self.assertTrue(page['formation_support_occupied'])
        self.assertEqual(page['formation_count'], 8)
        self.assertNotIn('conflict', page['formation_count_source'])
        doc = {'opers': [{'name': name} for name in names]}
        self.assertFalse(workflow.formation_reusable(doc, page)['verified'])


class SandboxSimulationTests(CliTest):
    def setUp(self):
        super().setUp()
        self.settings = chain_settings(self.root, {
            'easy_16-14': '16-15',
            'main_16-14': '16-15',
            'tough_16-14': '16-15',
            'main_16-14#s': '16-15',
        })
        self.replace(runner, 'RUNS', self.root / 'runs')
        self.replace(workflow, 'RUNS', self.root / 'runs')
        self.stack.enter_context(patch.object(retention, 'retention_checkpoint'))

    def test_sandbox_page_states_and_verdicts(self):
        ready = interpret([
            word('16-15', (920, 95, 110, 32)),
            word('标准作战', (820, 90, 110, 30)),
            word('沙盘推演', (1010, 185, 120, 30)),
            word('未选择假设', (980, 250, 140, 28)),
            word('开始推演', (1090, 640, 150, 45)),
        ])
        self.assertEqual(ready['state'], 'stage_ready')
        self.assertTrue(ready['sandbox_mode'])
        self.assertEqual(ready['ap_cost'], 0)
        self.assertTrue(ready['sandbox_assumptions_unselected'])

        picker = interpret([
            word('选择沙盘推演假设', (80, 100, 260, 36)),
            word('LV.1 已得分', (80, 210, 160, 30)),
            word('部分高台部署位不可部署', (120, 310, 320, 30)),
            word('敌方攻击力提升', (720, 310, 260, 30)),
            word('LV.2', (80, 425, 90, 30)),
            word('敌方生命值提升', (120, 515, 260, 30)),
            word('敌方移动速度提升', (720, 515, 260, 30)),
            word('确定', (1080, 635, 90, 36)),
        ])
        self.assertEqual(picker['state'], 'sandbox_assumptions')
        assumptions = picker['sandbox_assumptions']
        self.assertTrue(assumptions['lv1_scored'])
        self.assertFalse(assumptions['lv2_scored'])
        self.assertFalse(assumptions['all_scored'])
        self.assertEqual(choose_assumption_side(assumptions['lv1'], 'auto'), 'right')
        self.assertEqual(choose_assumption_side(assumptions['lv2'], 'auto'), 'left')

        clear = interpret([
            word('行动结束', (90, 240, 180, 40)),
            word('累计推演得分', (780, 585, 190, 36)),
            word('14', (985, 581, 87, 59)),
        ])
        self.assertEqual(clear['state'], 'settlement')
        self.assertTrue(clear['sandbox_settlement'])
        self.assertEqual(clear['sandbox_score'], 14)
        self.assertEqual(verdict(clear), 'full_clear')

        map_page = interpret([
            word('推演计分', (80, 630, 120, 28)),
            word('12', (210, 630, 45, 28)),
        ], {'menu': True})
        self.assertEqual(map_page['state'], 'navigable_page')
        self.assertEqual(map_page['sandbox_score'], 12)
        failed = apply_sandbox_after(map_page, executor='completed', sandbox=True)
        self.assertTrue(failed['failure_observed'])
        self.assertTrue(failed['sandbox_direct_map_return'])
        self.assertEqual(verdict(failed), 'failed')

    def test_validate_sandbox_options_and_chain_preflight(self):
        with self.assertRaisesRegex(ValueError, 'require --sandbox'):
            validate_sandbox_options(False, 'right', 'auto', True)
        with self.assertRaisesRegex(ValueError, 'Auto Deploy'):
            validate_sandbox_options(True, 'auto', 'auto', True, save_auto_deploy=True)

        sb_file = self.save(self.root / 'sb.json', {
            'stage_name': 'main_16-14#s',
            'difficulty': 2,
            'opers': [{'name': '凛御银灰', 'skill': 3}],
            'actions': [{'type': 'SkillDaemon'}],
        })
        task, _ = copilot.copilot_request(sb_file, sandbox=True)
        self.assertNotIn('difficulty', task.document)

        ids = copilot.stage_ids(self.settings, '16-15', difficulty='adverse', sandbox=True)
        self.assertEqual(ids, {'main_16-14', 'tough_16-14', 'main_16-14#s'})

        manifest = self.save(self.root / 'chain.json', [
            {'stage': '16-15', 'file': sb_file.name, 'sandbox': True,
             'sandbox_lv1': 'right', 'borrow_operator': '凛御银灰'},
        ])
        with patch.object(workflow, 'device_lock', side_effect=AssertionError('device touched')), \
                patch('maa_agent.operations.resources.overview_path',
                      return_value=self.settings.resource_root() / 'Arknights-Tile-Pos/overview.json'):
            status, report = self.invoke('advance-chain', manifest, '--check-only')
        self.assertEqual(status, 0, report)
        self.assertTrue(report['valid'])

    def test_prepare_sandbox_stage_toggles_modes_and_selects_non_ban_assumption(self):
        vision = Mock()
        vision.controller.post_click.return_value = SimpleNamespace(done=True, succeeded=True)
        initial = {
            'state': 'stage_ready',
            'stage_text': ['16-15'],
            'words': [
                word('16-15', (920, 95, 110, 32)),
                word('险地作战', (720, 640, 130, 40)),
                word('开始行动', (1090, 640, 150, 45)),
            ],
        }
        adverse_frame = {
            'state': 'stage_ready',
            'stage_text': ['16-15'],
            'words': [
                word('16-15', (920, 95, 110, 32)),
                word('沙盘推演', (1010, 185, 120, 30)),
                word('开始行动', (1090, 640, 150, 45)),
            ],
        }
        sandbox_unselected = {
            'state': 'stage_ready',
            'stage_text': ['16-15'],
            'sandbox_mode': True,
            'sandbox_assumptions_unselected': True,
            'words': [
                word('16-15', (920, 95, 110, 32)),
                word('沙盘推演', (1010, 185, 120, 30)),
                word('未选择假设', (980, 250, 140, 28)),
                word('未选择假设', (980, 350, 140, 28)),
                word('开始推演', (1090, 640, 150, 45)),
            ],
        }
        picker_frame = interpret([
            word('选择沙盘推演假设', (80, 100, 260, 36)),
            word('LV.1', (80, 210, 90, 30)),
            word('高台不可部署', (120, 310, 220, 30)),
            word('敌方攻击提升', (720, 310, 220, 30)),
            word('LV.2', (80, 425, 90, 30)),
            word('敌方生命提升', (120, 515, 220, 30)),
            word('敌方移速提升', (720, 515, 220, 30)),
            word('确定', (1080, 635, 90, 36)),
        ])
        picker_frame['words'] = [word('确定', (1080, 635, 90, 36))]
        ready_frame = {
            'state': 'stage_ready',
            'stage_text': ['16-15'],
            'sandbox_mode': True,
            'sandbox_assumptions_unselected': False,
            'words': [word('16-15', (920, 95, 110, 32)), word('开始推演', (1090, 640, 150, 45))],
        }
        vision.observe.side_effect = [adverse_frame, sandbox_unselected, picker_frame, ready_frame]
        with patch('maa_agent.battle.sandbox.time.sleep'):
            ready, info = prepare_sandbox_stage(vision, self.root / 'sb-run', '16-15', initial)

        self.assertEqual(ready['state'], 'stage_ready')
        self.assertEqual(info['status'], 'prepared')
        self.assertEqual(info['selected'], {'lv1': 'right', 'lv2': 'left'})
        clicked_coords = [call.args for call in vision.controller.post_click.call_args_list]
        self.assertEqual(clicked_coords, [(1225, 200), (940, 325), (300, 525)])

    def test_already_scored_short_circuits_without_executing_cli(self):
        sb_file = self.save(self.root / 'sb.json', {
            'stage_name': 'main_16-14#s',
            'opers': [{'name': '桃金娘', 'skill': 1}],
            'actions': [{'type': 'SkillDaemon'}],
        })
        stage_obs = {
            'state': 'stage_ready',
            'stage_text': ['16-15'],
            'difficulty': 'adverse',
            'sandbox_mode': True,
            'sandbox_assumptions_unselected': False,
            'words': [word('16-15', (920, 95, 110, 32)), word('开始推演', (1090, 640, 150, 45))],
        }
        picker_scored = {
            'state': 'sandbox_assumptions',
            'sandbox_assumptions': {
                'lv1_scored': True, 'lv2_scored': True, 'all_scored': True,
                'lv1': {'left': 'A', 'right': 'B'}, 'lv2': {'left': 'C', 'right': 'D'},
            },
            'words': [],
        }
        vision = Mock()
        vision.story_step.return_value = False
        vision.open_stage.return_value = stage_obs
        vision.controller.post_click.return_value = SimpleNamespace(done=True, succeeded=True)
        vision.observe.side_effect = [picker_scored, stage_obs]

        with patch('maa_agent.battle.sandbox.time.sleep'), \
                patch.object(workflow, 'execute', side_effect=AssertionError('maa.exe should not run')):
            result = workflow.advance_stage(self.settings, '16-15', sb_file, vision=vision,
                                            owns_lock=True, sandbox=True)

        self.assertEqual(result['executor'], 'completed')
        self.assertEqual(result['game_result'], 'full_clear')
        self.assertEqual(result['sandbox']['status'], 'already_scored')

    def test_sandbox_direct_map_return_marks_sync_run_failed_with_nonzero_exit(self):
        sb_file = self.save(self.root / 'sb.json', {
            'stage_name': 'main_16-14#s',
            'opers': [{'name': '桃金娘', 'skill': 1}],
            'actions': [{'type': 'SkillDaemon'}],
        })
        vision = Mock()
        vision.observe.side_effect = [
            {'state': 'formation', 'stage_text': [], 'words': []},
            {'state': 'navigable_page', 'outcome': 'unknown', 'sandbox_score': 12, 'words': []},
        ]
        with patch.object(runner.Settings, 'load', return_value=self.settings), \
                patch.object(runner, 'device_lock', return_value=nullcontext()), \
                patch.object(runner, 'retention_scope', return_value=nullcontext()), \
                patch('maa_agent.device.vision.Vision', return_value=vision), \
                patch.object(runner, 'execute', return_value={'executor': 'completed', 'exit_code': 0}):
            status, payload = self.invoke(
                'run-copilot', sb_file, '--expected-stage', '16-15', '--from-formation', '--sandbox', '--sync',
            )

        self.assertEqual(status, 1, payload)
        self.assertEqual(payload['executor'], 'completed')
        self.assertEqual(payload['game_result'], 'failed')
        self.assertTrue(payload['after']['sandbox_direct_map_return'])
        saved = read_json(self.root / 'runs' / payload['run_id'] / 'result.json')
        self.assertEqual(saved['game_result'], 'failed')
