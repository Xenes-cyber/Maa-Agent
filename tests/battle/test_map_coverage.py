from types import SimpleNamespace
from unittest.mock import patch

from maa_agent.battle.intel import range_cells
from maa_agent.config import read_json
from maa_agent.managed import boss_override

from tests.regression_helpers import IsolatedTest


class MapCoverageTests(IsolatedTest):
    def test_resource_rows_are_inverted_before_rotating_on_the_map(self):
        definition = {'grids': [{'col': 2, 'row': 1}, {'col': 2, 'row': 1}]}
        for direction, cell in [('RIGHT', (6, 2)), ('UP', (3, 1)), ('LEFT', (2, 4)), ('DOWN', (5, 5))]:
            with self.subTest(direction=direction):
                self.assertEqual(range_cells(definition, (4, 3), direction), {cell})

    def prepare(self, levels):
        resource = self.root / 'resource'
        theme = resource / 'roguelike/JieGarden'
        stage = boss_override.STAGE
        self.save(theme / f'autopilot/{stage}.json', {'deploy_plan': [{'groups': ['召唤']}], 'other': True})
        self.save(theme / 'recruitment.json', {'priority': []})
        self.save(self.root / 'frame.json', {})
        source = self.save(self.root / 'input.json', {
            'scope': 'current_exploration', 'stage': stage, 'evidence': 'frame.json',
            'operators': [{'name': 'A', 'elite': 2, 'skill': 1}],
        })
        tables = {
            'character_table': {'fixture': {
                'name': 'A', 'position': 'RANGED', 'profession': 'CASTER',
                'phases': [{}, {}, {'rangeId': 'base'}], 'skills': [{'skillId': 'skill'}],
            }},
            'skill_table': {'skill': {'levels': [{'rangeId': value} for value in levels]}},
            'range_table': {
                'base': {'grids': [{'col': 1, 'row': 0}, {'col': 3, 'row': 0}]},
                'narrow': {'grids': [{'col': 1, 'row': 0}]},
            },
        }
        settings = SimpleNamespace(resource_root=lambda: resource)
        with patch.object(boss_override, 'table', side_effect=lambda key, _: tables[key]):
            return boss_override.prepare(settings, source, self.root / 'candidate')

    def test_unknown_skill_level_keeps_only_shared_coverage(self):
        report = self.prepare(['base', 'narrow'])
        self.assertFalse(report['enabled'])
        self.assertEqual(report['core'][0]['coverage']['core'], [(5, 3)])
        path = self.root / 'candidate/resource/roguelike/JieGarden/autopilot' / f'{boss_override.STAGE}.json'
        plan = read_json(path)
        self.assertTrue(plan['other'])
        self.assertEqual(plan['deploy_plan'][1], {'groups': ['召唤']})

    def test_missing_range_cannot_confirm_a_candidate(self):
        with self.assertRaisesRegex(ValueError, 'boss_core_not_verified'):
            self.prepare(['base', 'missing'])
        self.assertFalse((self.root / 'candidate').exists())
