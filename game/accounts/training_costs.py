"""Price explicit operator targets without executing or modifying training plans."""

from collections import Counter
from dataclasses import dataclass, field

from .leveling import target_level
from .materials import LMD, amount, cost_list


def _rank(value, prefix):
    if isinstance(value, str) and value.startswith(prefix):
        value = int(value.removeprefix(prefix))
    return amount(value)


def _minimum(condition):
    return _rank(condition.get('phase', 0), 'PHASE_'), amount(condition.get('level', 1))


def _module_index(equipment, operator_id):
    index = {}
    for uid, row in equipment.items():
        if row.get('charId') != operator_id or not row.get('itemCost'):
            continue
        labels = {uid, row['typeName2'], f"{row['typeName1']}-{row['typeName2']}"}
        for label in labels:
            # Different branches of one operator can both have an X module.
            index[label] = None if label in index else (row, labels)
    return index


@dataclass
class Requirements:
    materials: Counter[str] = field(default_factory=Counter)
    experience: int = 0
    partial_exp: int = 0
    partial_lmd: int = 0
    unresolved: list = field(default_factory=list)
    limited: set = field(default_factory=set)

    def unknown(self, name, key, reason='inspection_needed'):
        detail = {'operator': name, 'field': key, 'reason': reason}
        if detail not in self.unresolved:
            self.unresolved.append(detail)


class OperatorCosts:
    """A private projection of one owned operator across successive plan entries."""

    def __init__(self, observed, character, constants, modules, needs):
        self.name = observed['name']
        self.character = character
        self.constants = constants
        self.equipment = _module_index(modules, observed['id'])
        self.needs = needs
        self.phase = observed['elite']
        self.level = observed['level']
        self.at_level_start = False
        self.skill = observed.get('skill_level')
        self.masteries = list(observed.get('masteries') or [None] * 3)
        self.modules = dict(observed.get('modules') or {})
        if (type(self.phase) is not int or not 0 <= self.phase < len(character['phases'])
                or type(self.level) is not int or not 1 <= self.level <= self.cap):
            raise ValueError(f'Check the observed promotion and level of {self.name}')
        # Unlock evidence comes from the snapshot, before any target in the batch.
        self.initial = self.phase, self.level
        if self.phase < 2 or (self.skill is not None and self.skill < 7):
            self.masteries = [0 if rank is None else rank for rank in self.masteries]

    @property
    def cap(self):
        return amount(self.character['phases'][self.phase]['maxLevel'], 1)

    def _level(self, target):
        target = self.cap if target == 'max' else target
        if target > self.cap:
            raise ValueError(f'{self.name} cannot reach level {target} at elite {self.phase}')
        if target <= self.level:
            return
        for index in range(self.level - 1, target - 1):
            experience = amount(self.constants['characterExpMap'][self.phase][index], 1)
            gold = amount(self.constants['characterUpgradeCostMap'][self.phase][index])
            if not self.at_level_start:
                # Only the first level of an observed operator can be partially filled.
                self.needs.limited.add('current_exp')
                self.needs.partial_exp += experience - 1
                self.needs.partial_lmd += gold
                self.at_level_start = True
            self.needs.experience += experience
            self.needs.materials[LMD] += gold
        self.level = target

    def _promote(self, target):
        phases = self.character['phases']
        if target >= len(phases):
            raise ValueError(f'{self.name} cannot reach elite {target}')
        while self.phase < target:
            costs = phases[self.phase + 1].get('evolveCost')
            if costs is None:
                self.needs.unknown(self.name, 'elite', 'unavailable_promotion')
                return False
            rarity = self.character['rarity']
            tier = _rank(rarity, 'TIER_') - 1 if isinstance(rarity, str) else amount(rarity)
            self._level(self.cap)
            self.needs.materials.update(cost_list(costs))
            self.needs.materials[LMD] += amount(self.constants['evolveGoldCost'][amount(tier)][self.phase])
            self.phase += 1
            self.level = 1
            self.at_level_start = True
        return True

    def _require(self, condition, key):
        minimum = _minimum(condition)
        if (self.phase, self.level) < minimum:
            self.needs.unknown(self.name, key, f'requires_elite_{minimum[0]}_level_{minimum[1]}')

    def _skill(self, target):
        if self.skill is None:
            self.needs.unknown(self.name, 'skill_level')
            # Only the cap fixes the projected rank. A lower target may
            # already have been exceeded, so it cannot price a later upgrade.
            if target == 7:
                self.skill = target
            return
        rows = self.character['allSkillLvlup']
        if target > len(rows) + 1:
            raise ValueError(f'{self.name} cannot reach skill level {target}')
        for rank in range(self.skill, target):
            row = rows[rank - 1]
            self._require(row.get('unlockCond', {}), 'skill_level')
            self.needs.materials.update(cost_list(row['lvlUpCost']))
        self.skill = max(target, self.skill)

    def _mastery(self, index, target):
        key = f'masteries.{index + 1}'
        current = self.masteries[index]
        if current is None:
            self.needs.unknown(self.name, key)
            return
        if current >= target:
            return
        if self.skill != 7:
            self.needs.unknown(self.name, key, 'requires_skill_level_7')
        skills = self.character['skills']
        if index >= len(skills) or target > len(skills[index]['levelUpCostCond']):
            raise ValueError(f'{self.name} cannot reach {key} rank {target}')
        for row in skills[index]['levelUpCostCond'][current:target]:
            self._require(row.get('unlockCond', {}), key)
            self.needs.materials.update(cost_list(row['levelUpCost']))
        self.masteries[index] = target

    def _module(self, code, target):
        if target == 0:
            return
        key = f'modules.{code}'
        match = self.equipment.get(code)
        if not match:
            self.needs.unknown(self.name, key, 'module_selection')
            return
        row, aliases = match
        labels = {label for label in aliases if self.equipment[label] is not None}
        unlock = {'phase': row['unlockEvolvePhase'], 'level': row['unlockLevel']}
        observed = {self.modules[label] for label in labels if label in self.modules}
        if not observed and self.initial < _minimum(unlock):
            current = 0
        elif len(observed) == 1:
            current = observed.pop()
        else:
            self.needs.unknown(self.name, key)
            return
        if current >= target:
            return
        self._require(unlock, key)
        for rank in range(current + 1, target + 1):
            self.needs.materials.update(cost_list(row['itemCost'][str(rank)]))
        self.modules.update(dict.fromkeys(labels, target))

    def apply(self, plan):
        native = plan.get('native', {})
        if not self._promote(native.get('elite', self.phase)):
            return
        if 'skill_level' in native:
            self._skill(native['skill_level'])
        for index, rank in enumerate(native.get('skill_mastery', [])):
            if rank:
                self._mastery(index, rank)
        if 'level' in plan:
            self._level(target_level(plan['level']))
        for step in plan.get('steps', []):
            if step['kind'] == 'level':
                self._level(step['target'])
            elif step['kind'] == 'skill':
                self._skill(step['target'])
            else:
                self._module(step['module'], step['target'])
        for code, target in plan.get('modules', {}).items():
            self._module(code, target)
