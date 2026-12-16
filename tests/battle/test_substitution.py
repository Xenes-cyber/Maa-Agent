"""Squad-wide matching, with no game, network or personal account required."""
from maa_agent import config

from .strategy_fixture import StrategyFixture, skill


class SubstitutionTests(StrategyFixture):
    def test_all_owned_single_target_medics_considered_but_not_area_or_mechanically_different_medics(self):
        self.add('良好', attack=525)
        self.add('普通', attack=490)
        self.add('群奶', branch='ringhealer')
        self.add('召唤治疗', tags=['召唤', '治疗'])
        self.add('低数值', attack=240)
        self.add('超费', cost=22)
        self.add('缩小范围', range_id='short')
        self.add('地面', position='MELEE')
        self.add('练度不足', elite=0)
        report = self.evaluate()
        options = self.options(report)
        self.assertEqual(set(options), {row['name'] for row in self.operators} - {'群奶'})
        self.assertEqual({op['name'] for op in options.values() if op['status'] == 'candidate'}, {'良好', '普通'})
        for name, reason in [('召唤治疗', 'special_mechanism'), ('低数值', 'stat_gap'), ('超费', 'deployment_cost'),
                             ('缩小范围', 'range_gap'), ('地面', 'position_mismatch'), ('练度不足', 'below_requirement')]:
            self.assertIn(reason, options[name]['reasons'], name)
        self.assertEqual([r['operators'] for r in report['candidates']], [['良好'], ['普通']])
        best = report['candidates'][0]
        self.assertEqual(best['replacements'][0]['from'], '原奶')
        self.assertEqual(best['replacements'][0]['to'], '良好')
        copy = config.read_json(best['file'])
        self.assertEqual(copy['opers'][0]['requirements'], self.spec['requirements'])
        self.assertEqual(copy['actions'][0], {**self.deploy, 'name': '良好'})
        self.assertEqual(config.read_json(self.plan)['actions'][0], self.deploy)

    def test_prefer_viable_author_even_when_lower_stats_and_do_not_guess_missing_from_partial_roster(self):
        self.add('更强', attack=800)
        partial = self.evaluate(complete=False)
        self.assertEqual(partial['candidates'], [])
        self.assertEqual(partial['sources'][0]['slots'][0]['reason'], 'ownership_unknown')
        self.operators.append(self.source)
        selected = self.evaluate()
        self.assertEqual(self.options(selected), {})
        self.assertEqual(selected['candidates'][0]['operators'], ['原奶'])
        self.source['level'] = 15
        result = self.evaluate()
        self.assertEqual(result['candidates'][0]['operators'], ['更强'])
        self.assertEqual(result['sources'][0]['slots'][0]['reason'], 'below_requirement')

    def test_eligible_group_member_beats_substitutes_and_group_alias_survives_an_actual_swap(self):
        self.add('更强', attack=700)
        alt = self.add('另一位奶')
        self.strategy(opers=[], groups=[{'name': '单奶组', 'opers': [self.spec, {**self.spec, 'name': alt['name']}]}],
                      actions=[{**self.deploy, 'name': '单奶组'}])
        report = self.evaluate()
        self.assertEqual(report['candidates'][0]['operators'], ['另一位奶'])
        self.assertEqual(self.options(report), {})
        alt['level'] = 1
        result = self.evaluate()
        candidate = result['candidates'][0]
        doc = config.read_json(candidate['file'])
        self.assertEqual(doc['actions'], [{**self.deploy, 'name': '单奶组'}])
        self.assertEqual(doc['groups'][0]['opers'][0]['name'], '更强')
        self.assertEqual(doc['opers'], [])

    def test_timed_skill_selects_a_compatible_slot_and_rejects_wrong_trigger_cost_or_special_effect(self):
        self.spec.update(skill_usage=2, skill_times=2)
        self.strategy(actions=[self.deploy, {'type': 'Skill', 'location': [3, 2], 'pre_delay': 1500}])
        self.add('可换技能', skills=[skill(mode='AUTO'), skill(cost=25)])
        self.add('充能慢', skills=[skill(cost=42)])
        self.add('攻击回复', skills=[skill(kind='INCREASE_WHEN_ATTACK')])
        self.add('限定次数', skills=[skill(values={'atk': .8, 'skill_max_trigger_time': 2})])
        self.add('微弱强化', skills=[skill(values={'atk': .01})])
        self.add('未解锁', skills=[skill(mode='AUTO'), skill()], elite=0)
        self.add('技能未知', skill_level=None)
        report = self.evaluate()
        options = self.options(report)
        for name, reason in [('充能慢', 'skill_timing'), ('攻击回复', 'skill_trigger'), ('限定次数', 'special_mechanism'),
                             ('微弱强化', 'skill_effect_gap'), ('技能未知', 'training_unknown')]:
            self.assertIn(reason, options[name]['reasons'], name)
        self.assertEqual([r['operators'] for r in report['candidates']], [['可换技能']])
        doc = config.read_json(report['candidates'][0]['file'])
        self.assertEqual(doc['opers'][0], {**self.spec, 'name': '可换技能', 'skill': 2})
        self.assertEqual(doc['actions'][1], {'type': 'Skill', 'location': [3, 2], 'pre_delay': 1500})

    def test_summon_or_specific_module_reference_cannot_silently_change_owner(self):
        self.add('可替换')
        self.characters['char_原奶']['tagList'] = ['召唤']
        report = self.evaluate()
        self.assertIn('special_mechanism', self.options(report)['可替换']['reasons'])
        self.assertEqual(report['candidates'], [])
        self.characters['char_原奶']['tagList'] = []
        self.spec['requirements'].update(module=1, module_level=1)
        self.strategy()
        self.assertIn('specific_equipment', self.options(self.evaluate())['可替换']['reasons'])

    def test_same_branch_defenders_must_block_and_survive_and_have_real_deployment_tiles(self):
        self.characters['char_原奶'].update(profession='TANK', subProfessionId='protector', position='MELEE')
        for k in self.characters['char_原奶']['phases'][0]['attributesKeyFrames']:
            k['data']['blockCnt'] = 3
        for name, block in [('二挡', 2), ('三挡', 3), ('纸盾', 3)]:
            self.add(name, role='TANK', branch='protector', position='MELEE', block=block)
        for k in self.characters['char_纸盾']['phases'][0]['attributesKeyFrames']:
            k['data']['def'] = 20
        stage = {'stage': {'stageId': 'main_01-07'}, 'tiles': {'cells': [{'x': 3, 'y': 2, 'buildableType': 1}]}}
        path = self.save(self.root / 'intel.json', stage)
        result = self.evaluate('--intel', path)
        self.assertEqual([r['operators'] for r in result['candidates']], [['三挡']])
        self.assertIn('stat_gap', self.options(result)['纸盾']['reasons'])
        self.assertIn('block_gap', self.options(result)['二挡']['reasons'])
        stage['tiles']['cells'][0]['buildableType'] = 2
        self.save(path, stage)
        blocked = self.evaluate('--intel', path)
        self.assertEqual(blocked['candidates'], [])
        self.assertFalse(blocked['sources'][0]['failed_checks']['valid'])

    def test_soft_cost_margin_is_lower_ranked_and_never_treated_as_identical_timing(self):
        self.add('同费', cost=18, attack=490)
        self.add('多一费', cost=19, attack=600)
        self.add('太贵', cost=24)
        self.strategy(actions=[{k: v for k, v in self.deploy.items() if k != 'costs'}])
        result = self.evaluate()
        self.assertEqual([c['operators'] for c in result['candidates']], [['同费'], ['多一费']])
        self.assertIn('higher_deployment_cost', self.options(result)['多一费']['warnings'])
        self.assertIn('deployment_cost', self.options(result)['太贵']['reasons'])
        self.strategy(actions=[{**self.deploy, 'costs': 0, 'pre_delay': 300}])
        self.assertEqual([c['operators'] for c in self.evaluate()['candidates']], [['同费']])

    def test_equivalent_simple_skill_with_a_different_cycle_requires_practice_but_timed_cast_stays_strict(self):
        self.spec.update(skill_usage=1)
        self.add('强化', skills=[skill(cost=32, initial=15) | {'duration': 30}])
        self.strategy()
        result = self.evaluate()
        self.assertEqual(result['candidates'][0]['operators'], ['强化'])
        self.assertIn('different_skill_cycle', self.options(result)['强化']['warnings'])
        self.strategy(actions=[self.deploy, {'type': 'Skill', 'name': '原奶'}])
        self.assertEqual(self.evaluate()['candidates'], [])

    def test_named_later_action_cannot_be_captured_by_a_new_operator_and_a_fixed_slot_never_duplicates(self):
        self.add('挂件', attack=700)
        self.add('保留引用', attack=600)
        self.add('可用', attack=500)
        self.strategy([self.spec, {'name': '挂件'}], actions=[self.deploy, {'type': 'Skill', 'name': '保留引用'}])
        report = self.evaluate()
        self.assertEqual([c['operators'] for c in report['candidates']], [['可用', '挂件']])
        self.assertEqual(config.read_json(report['candidates'][0]['file'])['actions'][1]['name'], '保留引用')

    def test_only_contender_needing_skill_observation_is_reported_without_silently_using_level_seven(self):
        self.spec['skill_usage'] = 1
        self.add('待巡检', skill_level=None)
        self.add('数值不足', attack=110, skill_level=None)
        self.strategy()
        report = self.evaluate()
        self.assertEqual(report['status'], 'inspection_needed')
        self.assertEqual(report['inspection_needed'], [{'name': '待巡检', 'fields': ['skill_level']}])
        self.assertEqual(report['candidates'], [])
        self.operators[0]['skill_level'] = 7
        self.assertEqual(self.evaluate()['candidates'][0]['operators'], ['待巡检'])

    def test_multiple_gaps_generate_distinct_whole_squads_and_keep_the_fixed_member(self):
        self.add('另一个缺口', own=False)
        for name in ['甲', '乙', '丙', '固定']:
            self.add(name)
        self.strategy([self.spec, {**self.spec, 'name': '另一个缺口'}, {'name': '固定'}],
                      actions=[self.deploy, {**self.deploy, 'name': '另一个缺口', 'location': [2, 3]}])
        report = self.evaluate('--top', '5')
        squads = [tuple(row['operators']) for row in report['candidates']]
        self.assertEqual(len(set(squads)), 5)
        for i, squad in enumerate(squads):
            self.assertEqual(len(set(squad)), 3)
            self.assertEqual(squad[-1], '固定')
            doc = config.read_json(report['candidates'][i]['file'])
            self.assertEqual(tuple(act['name'] for act in doc['actions']), squad[:2])

    def test_otherwise_ready_author_with_conflicting_id_must_not_be_replaced(self):
        self.operators.append({**self.source, 'id': 'char_conflict'})
        self.add('更强')
        report = self.evaluate()
        self.assertEqual(report['candidates'], [])
        self.assertEqual(report['sources'][0]['slots'][0]['reason'], 'identity_not_verified')

    def test_an_unavailable_alternative_can_be_replaced_if_two_groups_need_the_same_owned_person(self):
        self.add('固定人选')
        self.add('通用奶')
        first = {'name': '左路', 'opers': [{'name': '固定人选'}]}
        second = {'name': '右路', 'opers': [{'name': '固定人选'}, self.spec]}
        self.strategy(opers=[], groups=[first, second], actions=[
            {**self.deploy, 'name': '左路'}, {**self.deploy, 'name': '右路', 'location': [3, 5]}])
        result = self.evaluate()
        self.assertEqual([c['operators'] for c in result['candidates']], [['固定人选', '通用奶']])
        self.assertEqual(result['candidates'][0]['replacements'][0]['from'], '原奶')
        self.assertEqual(result['candidates'][0]['replacements'][0]['slot'], '右路')
        self.operators.append(self.source)
        complete = self.evaluate()
        self.assertEqual([c['operators'] for c in complete['candidates']], [['固定人选', '原奶']])
        self.assertEqual(self.options(complete, 1), {})

    def test_explicit_ordinary_role_is_checked_against_the_data_and_preserved(self):
        self.add('通用奶')
        self.spec['role'] = 'Medic'
        self.strategy()
        result = self.evaluate()
        self.assertEqual([c['operators'] for c in result['candidates']], [['通用奶']])
        self.assertEqual(config.read_json(result['candidates'][0]['file'])['opers'][0]['role'], 'Medic')
        self.spec['role'] = 'Guard'
        self.strategy()
        self.assertFalse(self.evaluate()['candidates'])
