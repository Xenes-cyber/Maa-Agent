"""Evaluate operator requirements against one account snapshot per search."""
from collections import Counter

from .assignment import assign
from .intel import system_entity

MODULE_BRANCHES = {1: 'X', 2: 'Y', 3: 'A', 4: 'D', 5: 'B'}


def index_roster(roster):
    """Keep detailed observations when the same name is also marked as owned."""
    owned = {operator['name']: operator for operator in roster['operators']}
    for operator in roster.get('owned_without_details', []):
        if operator.get('own') is True:
            owned.setdefault(operator['name'], {'name': operator['name']})
    return owned


def _module_difference(requirements, actual):
    number = requirements.get('module', -1)
    level = requirements.get('module_level', 0)
    if number <= 0 and level <= 0:
        return None
    branch = MODULE_BRANCHES.get(number)
    modules = (actual or {}).get('modules') or {}
    observed = {value for code, value in modules.items()
                if branch and code.upper().split('-')[-1] == branch
                and type(value) is int and 0 <= value <= 3}
    # An absent branch, or conflicting short and full codes, needs a new observation.
    if len(observed) != 1:
        return {'field': 'module', 'required': number, 'branch': branch,
                'actual': modules, 'status': 'review_branch'}
    value = observed.pop()
    if level > 3 or value < max(level, 1):
        return {'field': 'module_level' if level > 0 else 'module', 'branch': branch,
                'required': level if level > 0 else number, 'actual': value if level > 0 else modules,
                'status': 'unknown' if level > 3 else 'below_requirement'}
    return None


def _mastery_level(actual, index):
    if not actual or not 0 <= index < 3:
        return None
    if actual.get('skill_level') is not None and actual['skill_level'] < 7:
        return actual['skill_level']
    if actual.get('elite') in (0, 1):
        return 7  # Known upper bound, not a stored skill reading.
    mastery = actual.get('masteries') or []
    if index < len(mastery) and mastery[index] is not None:
        return 7 + mastery[index]
    return None


def is_summon(spec, char, owned=()):
    """An action's skill slot is not evidence of an obtainable operator."""
    name = spec.get('name', '')
    if name in owned or not system_entity(char or {'id': name}):
        return False
    defaults = {'elite': 0, 'level': 1, 'skill_level': 1, 'module': 0, 'module_level': 0,
                'potential': 1, 'potentiality': 1}
    training = spec.get('requirements') or {}
    return not any(training.get(field, 0) > minimum for field, minimum in defaults.items())


def skill_unlock_elite(spec, char=None) -> int:
    """Return the promotion phase required to unlock the operator's selected skill."""
    skill = spec.get('skill', 1)
    if type(skill) is not int or skill <= 1:
        return 0
    if is_summon(spec, char):
        return 0
    index = skill - 1
    if char and not system_entity(char) and 0 <= index < len(char.get('skills') or []):
        phase = (char['skills'][index].get('unlockCond') or {}).get('phase')
        if isinstance(phase, str) and phase.startswith('PHASE_') and phase[-1].isdigit():
            return int(phase[-1])
    if skill == 2:
        return 1
    if skill == 3:
        return 2
    return 0


def inspect_spec(spec, owned, characters):
    name = spec.get('name')
    char = characters.get(name)
    requirements = spec.get('requirements', {})
    if is_summon(spec, char, owned):
        return {'name': name, 'owned': None, 'summon': True, 'differences': [], 'requirements_checked': True}
    if system_entity(char):
        # A namesake token or stage device has its own ID and skill list.
        char = None
    actual = owned.get(name)
    index = spec.get('skill', 0) - 1
    differences = []
    if char and actual and actual.get('id') and char.get('id') and actual['id'] != char['id']:
        differences.append({'field': 'identity', 'actual': actual['id'], 'required': char['id'], 'status': 'unknown'})
    for field, required in requirements.items():
        if field in ('elite', 'level', 'skill_level', 'potentiality', 'potential'):
            if required <= (1 if field in ('potentiality', 'potential') else 0):
                continue
            value = actual.get(field) if actual else None
            if actual and field in ('potential', 'potentiality'):
                value = actual.get('potentiality', actual.get('potential'))
            if field == 'level' and actual and requirements.get('elite', -1) >= 0:
                required_elite = requirements['elite']
                if actual.get('elite') is not None and actual['elite'] > required_elite:
                    continue
            if field == 'skill_level' and required > 7:
                value = _mastery_level(actual, index)
            if value is None or value < required:
                differences.append({'field': field, 'required': required, 'actual': value,
                                    'status': 'unknown' if value is None else 'below_requirement'})
                if field == 'skill_level' and required > 7:
                    differences[-1]['skill'] = index + 1 if 0 <= index < 3 else None
        elif field not in ('module', 'module_level', 'potentiality'):
            differences.append({'field': field, 'required': required, 'actual': None, 'status': 'unknown'})
    module = _module_difference(requirements, actual)
    if module:
        differences.append(module)
    if char and 'skills' in char and index >= len(char['skills'] or []):
        differences.append({'field': 'skill_slot', 'required': index + 1, 'actual': len(char['skills'] or []),
                            'status': 'unknown'})
    required_elite = skill_unlock_elite(spec, char)
    if required_elite > 0 and actual and actual.get('elite') is not None and actual['elite'] < required_elite:
        differences.append({'field': 'skill_unlock', 'required': required_elite, 'actual': actual['elite'], 'status': 'below_requirement'})
    meaningful = any(type(value) is int and value > (1 if field in ('potentiality', 'potential') else 0)
                     for field, value in requirements.items())
    return {'name': name, 'owned': actual is not None,
            'elite': actual.get('elite') if actual else None, 'level': actual.get('level') if actual else None,
            'differences': differences, 'summon': False,
            'requirements_checked': meaningful and all(d['status'] == 'below_requirement' for d in differences)}


def _counts(operator):
    differences = operator['differences']
    gaps = sum(d['status'] == 'below_requirement' for d in differences)
    unknown = len(differences) - gaps
    if not differences and not operator['requirements_checked']:
        unknown += 1
    return gaps, unknown


def _rank(operator):
    unavailable = not (operator['summon'] or operator['owned'])
    return unavailable, *_counts(operator)


def inspection_needed(operators):
    missing = {}
    for operator in operators:
        if not operator.get('owned'):
            continue
        for diff in operator['differences']:
            if diff['status'] == 'below_requirement':
                continue
            if diff.get('branch'):
                field = 'modules.' + diff['branch']
            elif diff['field'] == 'skill_level':
                if 'skill' in diff and not diff['skill']:
                    continue
                field = f"masteries.{diff['skill']}" if diff.get('skill') else 'skill_level'
            else:
                continue
            missing.setdefault(operator['name'], set()).add(field)
    return [{'name': name, 'fields': sorted(fields)} for name, fields in missing.items()]


def assess(content, owned, characters):
    operators = [inspect_spec(spec, owned, characters) for spec in content.get('opers') or []]
    selected = list(operators)
    groups = []
    for group in content.get('groups') or []:
        alternatives = [inspect_spec(spec, owned, characters) for spec in group.get('opers') or []]
        groups.append({'name': group.get('name'), 'alternatives': alternatives})
    reserved = Counter(op['name'] for op in operators if not op['summon'])
    conflicts = [name for name, count in reserved.items() if count > 1]
    options = [[op for op in group['alternatives'] if op['name'] not in reserved] for group in groups]
    for group, best in zip(groups, assign(options, _rank), strict=True):
        group['selected'] = best['name'] if best else None
        if best is None and group['alternatives']:
            conflicts.append(group['name'])
        else:
            selected.append(best or {'name': group.get('name'), 'owned': False})

    real = [op for op in selected if not op.get('summon')]
    missing = [op['name'] for op in real if not op['owned']]
    gap_count = unknown_count = 0
    for operator in real:
        if operator['owned']:
            gaps, unknown = _counts(operator)
            gap_count += gaps
            unknown_count += unknown
    support = not conflicts and len(missing) == 1 and len(real) <= 13
    if missing or conflicts:
        meets, band = False, 'borrow_candidate' if support else 'missing'
    elif gap_count:
        meets, band = False, 'train'
    elif unknown_count or not real:
        meets, band = None, 'unchecked'
    else:
        meets, band = True, 'ready'
    return {'all_owned': not (missing or conflicts), 'operators': operators, 'groups': groups,
            'assignment_conflicts': conflicts,
            'inspection_needed': inspection_needed(real),
            'missing': missing, 'gap_count': gap_count, 'unknown_count': unknown_count,
            'meets_requirements': meets, 'band': band, 'support_candidate': support,
            'support_requires_authorization': support, 'system_entities': [o['name'] for o in selected if o.get('summon')]}
