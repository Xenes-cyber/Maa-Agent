from unittest.mock import patch

from maa_agent.accounts import account
from maa_agent.battle import copilot, intel, requirements

from tests.regression_helpers import IsolatedTest


class StrategyRequirementsTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.replace(account, 'DATA', self.root)
        self.replace(copilot, 'metadata', lambda settings: [{'code': '1-7', 'stageId': 'main_01-07'}])
        self.roster = {'scan_complete': True, 'operators': [{'name': 'A', 'level': 50, 'elite': 2}],
                       'owned_without_details': [{'name': 'A', 'own': True}, {'name': 'B', 'own': True}]}
        self.save(account.account_folder() / 'roster.json', self.roster)
        self.documents = [{'stage_name': 'main_01-07', 'opers': [{'name': name, 'requirements': {'level': 50}}]}
                          for name in ('C', 'B', 'A')]
        rows = [{'id': i, 'content': doc} for i, doc in enumerate(self.documents)]
        self.replace(copilot, 'request', lambda *args: {'data': rows})

    def test_only_account_search_loads_character_data(self):
        with patch.object(intel, 'character_index') as load:
            rows = copilot.search(self.settings, '1-7')['candidates']
        load.assert_not_called()
        self.assertEqual([row['id'] for row in rows], [0, 1, 2])
        self.assertTrue(all('account' not in row for row in rows))

    def test_one_index_per_search_preserves_order_and_unknown_details(self):
        with patch.object(intel, 'character_index', return_value={}) as load, \
                patch.object(requirements, 'index_roster', wraps=requirements.index_roster) as index:
            rows = copilot.search(self.settings, '1-7', owned_only=True)['candidates']
        load.assert_called_once()
        index.assert_called_once()
        self.assertEqual([row['id'] for row in rows], [2, 1])
        self.assertEqual([row['account']['band'] for row in rows], ['ready', 'unchecked'])
        for row in rows:
            expected = copilot.assess_roster(self.documents[row['id']], self.roster, {})
            self.assertEqual(row['account'], expected)

    def test_group_ranking_keeps_stable_ties_and_excludes_summons(self):
        doc = {'opers': [{'name': 'token'}], 'groups': [
            {'name': 'first', 'opers': [{'name': 'B'}, {'name': 'A'}]},
            {'name': 'second', 'opers': [{'name': 'A'}, {'name': 'A', 'requirements': {'elite': 2}}]},
            {'name': 'empty', 'opers': []}]}
        result = copilot.assess_roster(doc, self.roster, {'token': {'profession': 'TOKEN'}})
        self.assertEqual([group['selected'] for group in result['groups']], ['B', 'A', None])
        self.assertEqual(result['system_entities'], ['token'])
        self.assertEqual(result['missing'], ['empty'])
        self.assertEqual((result['band'], result['unknown_count']), ('borrow_candidate', 1))

    def test_owned_operators_override_same_name_token_and_trap_records(self):
        characters = {'Mon3tr': {'id': 'token_mon3tr', 'skills': []}, '阿米娅': {'id': 'trap_amiya'}}
        roster = {'operators': [{'name': 'Mon3tr', 'id': 'char_medic', 'elite': 2},
                                {'name': '阿米娅', 'id': 'char_amiya', 'level': 30}]}
        doc = {'opers': [{'name': 'Mon3tr', 'skill': 3, 'requirements': {'elite': 2}},
                         {'name': '阿米娅', 'requirements': {'level': 40}}]}
        result = copilot.assess_roster(doc, roster, characters)
        self.assertEqual(result['system_entities'], [])
        self.assertEqual(result['operators'][0]['differences'], [])
        self.assertEqual([d['field'] for d in result['operators'][1]['differences']], ['level'])
        self.assertEqual(result['band'], 'train')
        for name in characters:
            self.assertTrue(requirements.inspect_spec({'name': name}, {name: {'name': name}}, characters)['owned'])

    def test_token_needs_real_training_or_ownership_evidence_to_count_as_missing(self):
        characters = {'阿米娅': {'id': 'trap_amiya'}, 'Mon3tr': {'profession': 'TOKEN'}}
        defaults = {'elite': 0, 'level': 1, 'skill_level': 1, 'module': 0, 'module_level': 0,
                    'potential': 1, 'potentiality': 1}
        for field, value in defaults.items():
            with self.subTest(field=field):
                spec = {'name': '阿米娅', 'requirements': {field: value + 1}}
                result = requirements.inspect_spec(spec, {}, characters)
                self.assertIs(result['summon'], False)
                self.assertIs(result['owned'], False)
        for skill in (1, 2, 3):
            doc = {'opers': [{'name': 'Mon3tr', 'skill': skill}, {'name': '阿米娅', 'requirements': defaults}]}
            self.assertEqual(copilot.assess_roster(doc, self.roster, characters)['missing'], [])
        real = {'Mon3tr': {'id': 'char_medic', 'profession': 'MEDIC'}}
        self.assertEqual(copilot.assess_roster(doc, self.roster, real | {'阿米娅': characters['阿米娅']})['missing'], ['Mon3tr'])

    def test_lint_reports_undeclared_actions_and_suggests_the_actual_groups(self):
        doc = {'stage_name': 'main_01-07', 'opers': [{'name': '芬'}],
               'groups': [{'name': name, 'opers': [{'name': '克洛丝'}]} for name in ('狙击甲', '狙击乙')],
               'actions': [{'name': '克洛丝'}, {'type': 'Retreat', 'name': '未声明'},
                           {'type': 'Skill', 'name': '未声明'}, {'type': 'SkillUsage', 'name': '未声明'},
                           {'type': 'Deploy', 'name': '芬'}, {'type': 'Skill', 'name': '狙击甲'},
                           {'type': 'Retreat', 'location': [1, 2]}, {'type': 'Output', 'name': '备注'},
                           {'type': 'SkillDaemon'}]}
        result = copilot.lint(doc, game_data=self.root)
        self.assertTrue(result['valid'])
        references = [w for w in result['warnings'] if w['kind'] != 'unlocated_action']
        self.assertEqual([w['action'] for w in references], [0, 1, 2, 3])
        self.assertEqual([w['action'] for w in result['warnings'] if w['kind'] == 'unlocated_action'], [1, 2, 5])
        mismatch, *unknown = references
        self.assertEqual(mismatch['kind'], 'group_member_reference')
        self.assertEqual(mismatch['groups'], ['狙击甲', '狙击乙'])
        self.assertIn('克洛丝', mismatch['message'])
        self.assertIn('狙击甲', mismatch['message'])
        self.assertTrue(all(w['kind'] == 'undeclared_operator' and w['name'] == '未声明' for w in unknown))

    def test_unlocated_skill_and_retreat_are_advisory_for_named_targets_only(self):
        doc = {'stage_name': 'main_01-07', 'opers': [{'name': '芬'}],
               'groups': [{'name': '狙击', 'opers': [{'name': '克洛丝'}]}],
               'actions': [{'name': '芬'}, {'type': 'Skill', 'name': '芬', 'pre_delay': 250},
                           {'type': 'Retreat', 'name': '狙击'}, {'type': 'SkillUsage', 'name': '芬'},
                           {'type': 'Skill', 'name': '芬', 'location': [1, 2], 'costs': 10},
                           {'type': 'Retreat', 'name': '芬', 'location': [1, 2]},
                           {'type': 'Skill', 'name': ''}, {'type': 'Retreat'}, {'type': 'SkillDaemon'}]}
        result = copilot.lint(doc, game_data=self.root)
        self.assertTrue(result['valid'])
        self.assertEqual(result['warnings'], [
            {'kind': 'unlocated_action', 'action': index, 'name': name, 'type': kind,
             'message': f'Add explicit location coordinates to {kind} for {name} to reduce targeting delay and timing jitter'}
            for index, kind, name in ((1, 'Skill', '芬'), (2, 'Retreat', '狙击'))])

    def test_located_operator_and_group_skills_need_no_device_timing_review(self):
        action = {'type': 'Skill', 'name': '山', 'location': [6, 6]}
        for declaration in ({'opers': [{'name': '山'}]},
                            {'groups': [{'name': '山', 'opers': [{'name': '芬'}]}]}):
            with self.subTest(declaration=declaration):
                doc = {'stage_name': 'main_01-07', **declaration, 'actions': [action, {'type': 'SkillDaemon'}]}
                self.assertEqual(copilot.lint(doc, game_data=self.root)['warnings'], [])

    def test_located_devices_still_need_timing_unless_costs_or_delay_are_explicit(self):
        device = {'type': 'Skill', 'location': [4, 3]}
        doc = {'stage_name': 'main_01-07',
               'actions': [device, {**device, 'name': '装置'}, {**device, 'costs': 10},
                           {**device, 'pre_delay': 250}, {'type': 'SkillDaemon'}]}
        warnings = copilot.lint(doc, game_data=self.root)['warnings']
        self.assertEqual([w['action'] for w in warnings if 'Review device charge' in w['message']], [0, 1])

    def test_practice_banner_warning_checks_each_deployment_and_all_group_choices(self):
        safe = {'name': '芬', 'skill_usage': 0}
        auto = {'name': '克洛丝', 'skill_usage': 1}
        doc = {'stage_name': 'main_01-07', 'opers': [safe, auto, {'name': '米格鲁'}],
               'groups': [{'name': '混合组', 'opers': [{**safe, 'name': '香草'}, {**auto, 'name': '翎羽'}]},
                          {'name': '普攻组', 'opers': [{**safe, 'name': '巡林者'}]}],
               'actions': [{'name': '米格鲁', 'location': [3, 0]},
                           {'type': 'Deploy', 'name': '克洛丝', 'location': [2, 1]},
                           {'name': '混合组', 'location': [0, 1]}, {'name': '普攻组', 'location': [4, 0]},
                           {'name': '芬', 'location': [1, 0]}, {'name': '克洛丝', 'location': [1, 2]},
                           {'type': 'Retreat', 'name': '克洛丝', 'location': [2, 1]},
                           *({'name': '米格鲁', 'location': p} for p in ([1], [-1, 1], [2, False], [3, -1], '1,0')),
                           {'type': 'SkillDaemon'}]}
        result = copilot.lint(doc, game_data=self.root)
        self.assertTrue(result['valid'])
        self.assertEqual([(row['kind'], row['action']) for row in result['warnings']],
                         [('practice_top_row_banner', i) for i in (0, 1, 2)])
        self.assertIn('skill_usage: 0', result['warnings'][0]['message'])

    def test_practice_banner_warning_includes_scripted_skill_after_zero_usage_deploy(self):
        doc = {'stage_name': 'main_01-07', 'opers': [{'name': '芬', 'skill_usage': 0}],
               'actions': [{'name': '芬', 'location': [1, 0]}, {'type': 'Retreat', 'location': [1, 0]},
                           {'name': '芬', 'location': [3, 1]}, {'type': 'Skill', 'location': [3, 1], 'costs': 20},
                           {'name': '芬', 'location': [2, 1]}, {'type': 'SkillUsage', 'name': '芬', 'skill_usage': 1},
                           {'type': 'SkillDaemon'}]}
        result = copilot.lint(doc, game_data=self.root)
        self.assertTrue(result['valid'])
        self.assertEqual([row['action'] for row in result['warnings']], [2, 4])

    def test_lint_uses_local_entities_and_warns_once_about_missing_skill_daemon(self):
        self.save(self.root / 'character_table.json', {
            'token_drone': {'name': '医疗无人机'}, 'trap_device': {'name': '装置', 'profession': 'TRAP'}})
        doc = {'stage_name': 'main_01-07',
               'actions': [{'type': 'Deploy', 'name': name} for name in ('医疗无人机', '装置', 'trap_device')]}
        result = copilot.lint(doc, game_data=self.root)
        self.assertTrue(result['valid'])
        self.assertEqual([w['kind'] for w in result['warnings']], ['missing_skill_daemon'])
        self.assertIn('SkillDaemon', result['warnings'][0]['message'])

    def test_lint_group_member_reference_precedes_old_token_table(self):
        self.save(self.root / 'character_table.json', {'token_mon3tr': {'name': 'Mon3tr', 'profession': 'TOKEN'}})
        doc = {'stage_name': 'main_01-07', 'groups': [{'name': '医疗', 'opers': [{'name': 'Mon3tr'}]}],
               'actions': [{'name': 'Mon3tr'}, {'name': '医疗'}, {'type': 'SkillDaemon'}]}
        warning, = copilot.lint(doc, game_data=self.root)['warnings']
        self.assertEqual((warning['kind'], warning['groups']), ('group_member_reference', ['医疗']))

    def test_adaptation_preserves_original_and_reports_sequential_changes(self):
        source = self.save(self.root / 'original.json', {'stage_name': 'main_01-07', 'difficulty': 2,
                           'opers': [{'name': 'A'}], 'groups': [{'opers': [{'name': 'A', 'requirements': {'elite': 1}}]}],
                           'actions': [{'type': 'Deploy', 'name': 'A'}]})
        before = source.read_bytes()
        result = copilot.adapt(source, self.root / 'adapted.json', ['A=B', 'B=C'], difficulty=3, relax=True)
        self.assertEqual(source.read_bytes(), before)
        self.assertEqual(result['changes'], [
            {'replace': ['A', 'B'], 'hits': 3}, {'replace': ['B', 'C'], 'hits': 3},
            {'difficulty': [2, 3]}, {'relaxed_requirements': [{'name': 'C', 'requirements': {'elite': 1}}]}])
