from unittest.mock import patch

from maa_agent.accounts import account
from maa_agent.battle import copilot, intel

from maa_agent import config
from tests.regression_helpers import CliTest


def skill(name='强化', mode='MANUAL', *, cost=30, initial=10, values=None, kind='INCREASE_WITH_TIME'):
    return {'name': name, 'skillType': mode, 'spData': {'spCost': cost, 'initSp': initial, 'spType': kind},
            'duration': 20, 'blackboard': [{'key': key, 'value': value}
                                          for key, value in (values or {'atk': 0.5}).items()]}


class StrategyFixture(CliTest):
    def setUp(self):
        super().setUp()
        self.replace(account, 'DATA', self.root)
        self.replace(intel, 'DATA', self.root)
        self.replace(config, 'RUNS', self.root / 'runs')
        self.characters = {}
        self.skills = {}
        self.operators = []
        self.roster = account.account_folder() / 'roster.json'
        self.plan = self.root / 'source.json'
        self.output = self.root / 'copies'
        self.source = self.add('原奶', own=False)
        self.spec = {'name': '原奶', 'skill': 1, 'requirements': {'elite': 1, 'level': 40}}
        self.deploy = {'type': 'Deploy', 'name': '原奶', 'location': [3, 2], 'direction': 'Right', 'costs': 18}
        self.strategy()
        self.ranges = {'heal': {'grids': [{'row': 0, 'col': i} for i in range(3)]},
                       'short': {'grids': [{'row': 0, 'col': i} for i in range(2)]}}

    def add(self, name, *, own=True, role='MEDIC', branch='physician', position='RANGED', tags=None,
            attack=500, cost=18, block=1, range_id='heal', skills=None, **training):
        ident = 'char_' + name
        attrs = {'maxHp': 1500, 'atk': attack, 'def': 110, 'cost': cost, 'magicResistance': 0,
                 'blockCnt': block, 'attackSpeed': 100, 'baseAttackTime': 2.5, 'respawnTime': 70}
        phase = {'rangeId': range_id, 'maxLevel': 80,
                 'attributesKeyFrames': [{'level': 1, 'data': {**attrs, 'atk': attack - 100}},
                                         {'level': 80, 'data': attrs}]}
        entries = []
        for i, entry in enumerate(skills or [skill()]):
            key = f'{ident}-{i + 1}'
            self.skills[key] = {'levels': [entry] * 10}
            entries.append({'skillId': key, 'unlockCond': {'phase': f'PHASE_{i}', 'level': 1}})
        self.characters[ident] = {
            'name': name, 'profession': role, 'subProfessionId': branch, 'position': position, 'tagList': tags or [],
            'rarity': 'TIER_4', 'phases': [phase] * 3, 'skills': entries}
        row = {'id': ident, 'name': name, 'elite': 1, 'level': 50, 'skill_level': 7, **training}
        if own:
            self.operators.append(row)
        return row

    def strategy(self, opers=None, groups=(), actions=None):
        self.save(self.plan, {'stage_name': 'main_01-07', 'opers': [self.spec] if opers is None else opers,
                             'groups': list(groups), 'actions': actions or [self.deploy, {'type': 'SkillDaemon'}]})

    def prepare(self, complete=True):
        self.save(self.root / 'character_table.json', self.characters)
        self.save(self.root / 'skill_table.json', self.skills)
        self.save(self.root / 'range_table.json', self.ranges)
        self.save(self.roster, {'scan_complete': complete, 'operators': self.operators})

    def evaluate(self, *args, complete=True):
        self.prepare(complete)
        with patch.object(config.Settings, 'load', side_effect=AssertionError), patch.object(
                copilot, 'request', side_effect=AssertionError):
            code, report = self.invoke('copilot', 'match', '1-7', '--file', self.plan, '--output-dir', self.output,
                                       '--game-data', self.root, '--full', *args)
        self.assertEqual(code, 0, report)
        return report

    def options(self, report, position=0):
        return {op['name']: op for op in report['sources'][0]['slots'][position]['substitutes']}
