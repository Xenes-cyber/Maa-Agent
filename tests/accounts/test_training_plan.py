from unittest.mock import patch

from maa_agent.accounts import account
from maa_agent.battle import intel
from maa_agent.config import Settings

from tests.regression_helpers import CliTest


def cost(item, count):
    return {'id': item, 'count': count}


class TrainingPlanTests(CliTest):
    def setUp(self):
        super().setUp()
        self.replace(account, 'DATA', self.root)
        self.folder = self.root / 'accounts/current'
        self.data = self.root / 'game-data'
        self.plan = self.root / 'plan.json'
        self.owned = {'id': 'char_a', 'name': '甲', 'elite': 1, 'level': 2, 'skill_level': 6,
                      'masteries': [0, 0, 1], 'modules': {'MAR-X': 0}}
        self.operator = {'name': '甲', 'rarity': 'TIER_6', 'profession': 'SNIPER',
                         'phases': [{'maxLevel': 2}, {'maxLevel': 2, 'evolveCost': [cost('a', 1)]},
                                    {'maxLevel': 3, 'evolveCost': [cost('dual', 4), cost('top', 2)]}],
                         'allSkillLvlup': [{}] * 5 + [{'lvlUpCost': [cost('mid', 2)]}],
                         'skills': [{}, {}, {'levelUpCostCond': [{}, {'levelUpCost': [cost('top', 1)]}]}]}
        self.characters = {'char_a': self.operator, 'char_b': {**self.operator, 'name': '乙'}}
        self.depot = {'account': 'current', 'scan_complete': True, 'observed_at': '2026-11-01',
                      'items': {'top': 1, 'mid': 1, 'raw': 3, 'pack': 3, 'catalyst': 1,
                                '4001': 100000, '2001': 2}}
        self.roster = {'account': {'key': 'current'}, 'scan_complete': True, 'observed_at': '2026-11-01',
                       'operators': [self.owned]}
        self.items = {k: {'name': k} for k in ['dual', 'pack', 'catalyst', 'a', 'top', 'mid', 'raw', '4001', '2001']}
        self.building = {'workshopFormulas': {}, 'manufactFormulas': {}}
        self.recipe('top', 'F_EVOLVE', [cost('mid', 4)], 300)
        self.recipe('mid', 'F_EVOLVE', [cost('raw', 2)], 100)
        self.recipe('dual', 'F_ASC', [cost('pack', 2), cost('catalyst', 1)], factory=True)
        self.recipe('pack', 'F_ASC', [cost('other_chip_pack', 3)], 100)
        self.constants = {'characterExpMap': [[100], [500], [800, 900]],
                          'characterUpgradeCostMap': [[30], [100], [200, 300]],
                          'evolveGoldCost': [[-1, -1]] * 5 + [[30000, 180000]]}
        self.modules = {'equipDict': {'mod': {'charId': 'char_a', 'typeName1': 'MAR', 'typeName2': 'X',
                                             'unlockEvolvePhase': 'PHASE_2', 'unlockLevel': 1,
                                             'itemCost': {'1': [cost('top', 2), cost('4001', 500)]}}}}

    def recipe(self, item, kind, costs, gold=0, factory=False, count=1):
        room, group = ('MANUFACTURE', 'manufactFormulas') if factory else ('WORKSHOP', 'workshopFormulas')
        self.items[item]['buildingProductList'] = [{'roomType': room, 'formulaId': item}]
        self.building[group][item] = {'itemId': item, 'formulaType': kind, 'costs': costs,
                                      'count': count, 'goldCost': gold}

    def calculate(self, plan):
        self.save(self.folder / 'roster.json', self.roster)
        self.save(self.folder / 'depot.json', self.depot)
        self.save(self.data / 'character_table.json', self.characters)
        self.save(self.data / 'item_table.json', {'items': self.items, 'expItems': {'2001': {'gainExp': 200}}})
        self.save(self.data / 'building_data.json', self.building)
        self.save(self.data / 'gamedata_const.json', self.constants)
        self.save(self.data / 'uniequip_table.json', self.modules)
        self.save(self.plan, plan)
        before = {p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        with patch.object(Settings, 'load', side_effect=AssertionError('no device')), \
                patch.object(intel, 'download', side_effect=AssertionError('no network')):
            reply = self.invoke('plan-training', self.plan, '--account', 'current', '--game-data', self.data)
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()})
        return reply

    def test_execution_preview_reuses_the_budget_and_requires_approval_after_inventory_changes(self):
        from maa_agent import config
        self.replace(config, 'RUNTIME', self.root / 'runtime')
        self.replace(intel, 'DATA', self.root)
        request = {'operator': '甲', 'native': {'elite': 2, 'skill_level': 7}, 'level': 2}
        status, report = self.calculate(request)
        self.assertEqual(status, 0)
        with patch.object(Settings, 'load', side_effect=AssertionError('no device')):
            code, preview = self.invoke('raise-operator', self.plan, '--dry-run')
            self.assertEqual(code, 0, preview)
            self.assertEqual(preview['estimate'], report)
            self.depot['items']['4001'] += 500
            self.save(self.folder / 'depot.json', self.depot)
            code, result = self.invoke('raise-operator', self.plan, '--confirm', preview['confirmation_token'])
            self.assertEqual(code, 3, result)

    def test_chips_and_multilevel_materials_share_one_stock_ledger(self):
        status, report = self.calculate({'operator': '甲', 'native': {'elite': 2, 'skill_level': 7}, 'level': 2})
        self.assertEqual(status, 0, report)
        self.assertEqual(report['shortages'], {'pack': 5, 'catalyst': 3, 'raw': 7, '4001': 81000})
        self.assertEqual(report['experience']['missing'], 400)
        self.assertEqual(report['lmd']['required'], 181000)
        self.assertEqual(report['materials']['top']['credited'], 1)
        self.assertEqual(report['materials']['mid']['required'], 6)
        self.assertEqual(report['materials']['mid']['credited'], 1)
        self.assertNotIn('other_chip_pack', report['materials'])
        self.assertEqual(report['status'], 'shortage')
        self.assertEqual([c['id'] for c in report['crafts'] if c['room'] == 'WORKSHOP'], ['mid', 'top'])
        self.assertEqual(next(c for c in report['crafts'] if c['id'] == 'dual')['craftable_now'], 1)
        self.assertIn('lmd', report['precision_limited'])
        self.assertFalse(report['game_input'])

    def test_batch_credits_shared_inventory_once_and_accounts_for_formula_yield(self):
        self.owned.update(elite=2, skill_level=7)
        self.roster['operators'].append({**self.owned, 'id': 'char_b', 'name': '乙'})
        self.recipe('top', 'F_EVOLVE', [cost('mid', 4)], 300, count=2)
        self.depot['items'].update(top=0, raw=10)
        plan = [{'operator': name, 'native': {'skill_mastery': [0, 0, 2]}} for name in ('甲', '乙')]
        status, report = self.calculate(plan)
        self.assertEqual(status, 0, report)
        self.assertEqual(report['materials']['top']['required'], 2)
        self.assertEqual(report['materials']['raw']['required'], 6)
        self.assertEqual(report['lmd']['required'], 600)
        self.assertEqual(report['shortages'], {})
        self.assertEqual(report['crafts'][-1]['craftable_now'], 1)
        self.assertEqual(report['crafts'][-1]['batches'], 1)

    def test_missing_details_and_special_routes_do_not_become_free_upgrades(self):
        self.owned.update(elite=2, skill_level=None, masteries=[None] * 3)
        status, report = self.calculate({'operator': '甲', 'native': {'skill_level': 7, 'skill_mastery': [0, 0, 3]}})
        self.assertEqual(status, 0, report)
        self.assertEqual(report['status'], 'incomplete')
        self.assertEqual({r['field'] for r in report['unresolved']}, {'skill_level', 'masteries.3'})
        self.owned['special_training'] = {'theme': 'JieGarden'}
        status, report = self.calculate({'operator': '甲', 'level': 3})
        self.assertEqual(report['unresolved'][0]['reason'], 'special_training')

    def test_leveling_credits_exp_records_and_exact_lmd_without_changing_existing_ranks(self):
        self.owned.update(elite=2, level=1)
        self.depot['currency_observations'] = {'after': {'lmd': {'precision': 'exact_home_ocr', 'value': 310,
                                                                 'observed_at': '2026-11-01T01:00:00Z'}}}
        status, report = self.calculate({'operator': '甲', 'native': {'elite': 1}, 'level': 'max'})
        self.assertEqual(status, 0, report)
        self.assertEqual(report['experience']['required'], 1700)
        self.assertEqual(report['experience']['missing'], 1300)
        self.assertEqual(report['experience']['minimum_missing'], 501)
        self.assertEqual(report['lmd']['minimum_required'], 300)
        self.assertEqual(report['lmd']['credited'], 310)
        self.assertEqual(report['shortages'], {'4001': 190})
        self.assertIn('current_exp', report['precision_limited'])
        self.assertEqual(report['lmd']['source'], 'exact_home_ocr')

    def test_uncertain_xp_alone_does_not_prove_a_shortage(self):
        self.owned.update(elite=2, level=1)
        self.depot['items']['4001'] = 920
        status, report = self.calculate({'operator': '甲', 'level': 2})
        self.assertEqual(status, 0, report)
        self.assertEqual(report['experience']['minimum_missing'], 0)
        self.assertEqual(report['experience']['missing'], 400)
        self.assertEqual(report['status'], 'estimate')

    def test_complete_stock_is_deducted_before_counting_any_recipe_or_fee(self):
        self.depot['items'].update(dual=4, top=2)
        self.depot['items']['4001'] = 180100
        status, report = self.calculate({'operator': '甲', 'native': {'elite': 2}})
        self.assertEqual(status, 0, report)
        self.assertEqual(report['status'], 'covered')
        self.assertFalse(report['crafts'])
        self.assertFalse(report['shortages'])
        self.assertEqual(report['lmd']['required'], 180000)

    def test_skill_prerequisites_and_missing_operators_are_explicit(self):
        self.operator['allSkillLvlup'][-1]['unlockCond'] = {'phase': 'PHASE_2', 'level': 1}
        status, report = self.calculate([{'operator': '甲', 'native': {'skill_level': 7}},
                                         {'operator': '陌生', 'level': 'max'}])
        self.assertEqual(status, 0, report)
        self.assertEqual(report['status'], 'incomplete')
        self.assertEqual([r['field'] for r in report['unresolved']], ['skill_level', 'operator'])

    def test_non_numeric_costs_and_missing_formulas_never_claim_success(self):
        plan = {'operator': '甲', 'native': {'elite': 2}}
        with patch.dict(self.building['manufactFormulas'], {}, clear=True):
            self.assertEqual(self.calculate(plan)[0], 5)
        self.operator['phases'][2]['evolveCost'][0]['count'] = True
        self.assertEqual(self.calculate(plan)[0], 5)

    def test_screen_step_uses_the_explicit_module_and_starts_at_its_confirmed_level(self):
        self.owned.update(elite=2)
        action = {'type': 'Click', 'rect': [100, 100, 30, 30]}
        labels = [{'text': v, 'roi': [100, 100, 30, 30]} for v in ('X', '1')]
        plan = {'operator': '甲', 'steps': [{'kind': 'module', 'module': 'X', 'target': 1,
                'before': labels, 'selected': labels, 'after': labels, 'action': action, 'confirm': action}]}
        status, report = self.calculate(plan)
        self.assertEqual(status, 0, report)
        self.assertEqual(report['materials']['top']['direct'], 2)
        self.assertEqual(report['lmd']['required'], 1100)
        self.owned['modules'] = {'MAR-X': 1}
        self.assertEqual(self.calculate(plan)[1]['materials'], {})
        self.owned['modules'] = None
        self.assertEqual(self.calculate(plan)[1]['status'], 'incomplete')

    def test_locked_mastery_and_module_are_priced_from_initial_state_once(self):
        self.owned.update(level=1, masteries=None, modules=None)
        self.operator['skills'][1] = {'levelUpCostCond': [
            {'unlockCond': {'phase': 'PHASE_2', 'level': 1}, 'levelUpCost': [cost('a', n)]}
            for n in (1, 2, 3)]}
        module = self.modules['equipDict']['mod']
        module['unlockLevel'] = 2
        module['itemCost'].update({'2': [cost('a', 4)], '3': [cost('a', 5)]})
        plan = {'operator': '甲', 'native': {'elite': 2, 'skill_level': 7, 'skill_mastery': [0, 3, 0]},
                'level': 2, 'modules': {'MAR-X': 3}}
        status, report = self.calculate(plan)
        self.assertEqual(status, 0, report)
        self.assertEqual(report['unresolved'], [])
        self.assertEqual(report['status'], 'shortage')
        self.assertEqual(report['materials']['a']['direct'], 15)
        self.assertEqual(report['materials']['top']['direct'], 4)
        self.assertEqual(report['materials']['4001']['direct'], 180800)
        self.assertEqual(report['experience']['required'], 1300)
        first = {'operator': '甲', 'native': {'elite': 2, 'skill_level': 7}, 'level': 2}
        next_rank = {'operator': '甲', 'native': {'skill_mastery': [0, 1, 0]}, 'modules': {'X': 2}}
        status, batch = self.calculate([first, next_rank, plan, plan])
        self.assertEqual(status, 0, batch)
        self.assertFalse(batch['unresolved'])
        self.assertEqual(batch['materials'], report['materials'])

    def test_only_known_mastery_prerequisites_justify_inference(self):
        self.operator['skills'][0] = {'levelUpCostCond': [{'levelUpCost': [cost('a', 1)]}]}
        self.owned.update(masteries=[None, None, None])
        plan = {'operator': '甲', 'native': {'elite': 2, 'skill_level': 7, 'skill_mastery': [1, 0, 0]}}
        for elite, skill in [(1, 7), (2, 6)]:
            with self.subTest(elite=elite, skill=skill):
                self.owned.update(elite=elite, skill_level=skill)
                status, report = self.calculate(plan)
                self.assertEqual(status, 0, report)
                self.assertFalse(report['unresolved'])
                self.assertEqual(report['materials']['a']['direct'], 1)
        self.owned.update(skill_level=7)
        report = self.calculate(plan)[1]
        self.assertEqual(report['unresolved'][0]['field'], 'masteries.1')
        self.owned.update(elite=1, skill_level=None)
        report = self.calculate(plan)[1]
        self.assertEqual(report['status'], 'incomplete')
        self.assertEqual(report['materials']['a']['direct'], 1)
        self.assertEqual(report['unresolved'], [
            {'operator': '甲', 'field': 'skill_level', 'reason': 'inspection_needed'}])

    def test_unknown_skill_in_a_batch_can_meet_mastery_gate_without_guessing_upgrade_costs(self):
        self.owned.update(elite=2, skill_level=None, masteries=[None, 0, None])
        self.operator['skills'][1] = {'levelUpCostCond': [{'levelUpCost': [cost('a', 2)]}]}
        six = {'operator': '甲', 'native': {'skill_level': 6}}
        seven = {'operator': '甲', 'native': {'skill_level': 7}}
        mastery = {'operator': '甲', 'native': {'skill_mastery': [0, 1, 0]}}
        status, report = self.calculate([six, seven, mastery, seven, mastery])
        self.assertEqual(status, 0, report)
        self.assertEqual(report['status'], 'incomplete')
        self.assertEqual(report['unresolved'], [
            {'operator': '甲', 'field': 'skill_level', 'reason': 'inspection_needed'}])
        self.assertEqual(set(report['materials']), {'a'})
        self.assertEqual(report['materials']['a']['direct'], 2)
        partial = self.calculate([six, mastery])[1]
        self.assertIn('requires_skill_level_7', {row['reason'] for row in partial['unresolved']})

    def test_module_unlock_boundary_uses_initial_level_and_preserves_unknowns(self):
        self.owned.update(elite=2, level=1, modules=None)
        self.modules['equipDict']['mod']['unlockLevel'] = 2
        plan = {'operator': '甲', 'modules': {'X': 1}}
        status, report = self.calculate(plan)
        self.assertEqual(status, 0, report)
        self.assertEqual(report['unresolved'][0]['reason'], 'requires_elite_2_level_2')
        report = self.calculate({**plan, 'level': 2})[1]
        self.assertFalse(report['unresolved'])
        self.assertEqual(report['materials']['top']['direct'], 2)
        self.owned.update(level=2)
        self.assertEqual(self.calculate(plan)[1]['unresolved'][0]['reason'], 'inspection_needed')
        self.owned.update(modules={'MAR-X': 1})
        self.assertEqual(self.calculate(plan)[1]['materials'], {})
        self.owned.update(modules={'MAR-X': 1, 'X': 0})
        self.assertEqual(self.calculate(plan)[1]['status'], 'incomplete')
        self.assertEqual(self.calculate({**plan, 'modules': {'Y': 1}})[1]['unresolved'][0]['reason'],
                         'module_selection')

    def test_shared_module_suffix_does_not_share_progress_across_branches(self):
        self.owned.update(elite=1, modules=None)
        equipment = self.modules['equipDict']
        equipment['other'] = {**equipment['mod'], 'typeName1': 'ALT'}
        plan = {'operator': '甲', 'native': {'elite': 2}, 'modules': {'MAR-X': 1, 'ALT-X': 1}}
        status, report = self.calculate(plan)
        self.assertEqual(status, 0, report)
        self.assertFalse(report['unresolved'])
        self.assertEqual(report['materials']['top']['direct'], 6)
        self.owned.update(elite=2, modules={'X': 1})
        self.assertEqual(len(self.calculate(plan)[1]['unresolved']), 2)
        report = self.calculate({**plan, 'modules': {'X': 1}})[1]
        self.assertEqual(report['unresolved'][0]['reason'], 'module_selection')

    def test_declarative_modules_are_strict_and_cannot_start_even_a_partial_batch(self):
        for modules in ({}, None, [], {'': 1}, {'X': True}, {'X': 0}, {'X': 4}, {'X': '3'}):
            with self.subTest(modules=modules):
                self.assertEqual(self.calculate({'operator': '甲', 'level': 2, 'modules': modules})[0], 2)
        self.save(self.plan, [{'operator': '甲', 'level': 2},
                              {'operator': '甲', 'native': {'elite': 2}, 'modules': {'MAR-X': 1}}])
        with patch.object(Settings, 'load', side_effect=AssertionError('no device setup')):
            status, report = self.invoke('raise-operator', self.plan)
        self.assertEqual(status, 2, report)
        self.assertIn('plan-training', report['error'])

    def test_repeated_steps_reuse_confirmed_simulated_progress(self):
        first = {'operator': '甲', 'native': {'elite': 2}}
        status, report = self.calculate([first, first, {'operator': '甲', 'level': 2}])
        self.assertEqual(status, 0, report)
        self.assertEqual(report['materials']['dual']['direct'], 4)
        self.assertEqual(report['experience']['required'], 800)

    def test_rejects_wrong_account_unfinished_scans_and_invalid_targets(self):
        plan = {'operator': '甲', 'native': {'elite': 2}}
        for field, value in [('account', 'other'), ('scan_complete', False), ('items', {'top': -1})]:
            with patch.dict(self.depot, {field: value}):
                self.assertNotEqual(self.calculate(plan)[0], 0)
        self.assertNotEqual(self.calculate({'operator': '甲', 'level': 99})[0], 0)
        self.assertNotEqual(self.calculate({'operator': '甲', 'level': 3})[0], 0)
        self.assertNotEqual(self.calculate([])[0], 0)

    def test_cyclic_recipe_and_broken_yield_are_upstream_errors(self):
        plan = {'operator': '甲', 'native': {'elite': 2}}
        for materials, count in [([cost('top', 1)], 1), ([cost('raw', 1)], 0)]:
            self.recipe('mid', 'F_EVOLVE', materials, count=count)
            status, report = self.calculate(plan)
            self.assertEqual((status, report['error_code']), (5, 'upstream_format'), report)

    def test_existing_local_intel_bundles_remain_usable(self):
        for name in ('character_table', 'range_table', 'skill_table', 'stage_table', 'zone_table', 'enemy_database'):
            self.save(self.data / (name + '.json'), {})
        target = self.root / 'synced'
        summary = intel.sync(self.data, target)
        self.assertIn('building_data', summary['skipped_tables'])
        self.assertTrue((target / 'excel/stage_table.json').exists())
        additions = ('item_table', 'building_data', 'gamedata_const', 'uniequip_table')
        for name in additions:
            self.save(self.data / (name + '.json'), {'table': name})
        intel.sync(self.data, target)
        for name in additions:
            self.assertEqual(intel.table(name, target), {'table': name})
