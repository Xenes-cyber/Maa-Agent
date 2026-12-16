"""Conservative checks for skill-dependent deployments, never a combat simulation."""
from .attributes import MIN_RATIO, coverage

_SIMPLE_EFFECTS = {'atk', 'attack_speed', 'atk_scale', 'heal_scale', 'def', 'max_hp', 'times', 'ct', 'cost'}
_SPECIAL = ('眩晕', '晕眩', '位移', '停顿', '召唤', '无人机', '沉默', '迷彩', '束缚', '隐匿', '冻结',
            '护盾', '隐形', '复活', '不死', '退场', '撤退', '换位', '晦明', '只能使用', '无敌', '闪避')


def skill_actions(document, label, deployments):
    locations = [a['location'] for a in deployments if a.get('location') is not None]
    return [action for action in document['actions'] if action.get('type') in ('Skill', 'SkillUsage')
            and (action.get('name') == label or action.get('location') in locations)]


def _skill(char, slot, level, data):
    skills = char.get('skills') or []
    if not 1 <= slot <= len(skills):
        return None
    spec = skills[slot - 1]
    levels = data.skills.get(spec.get('skillId'), {}).get('levels') or []
    if not 1 <= level <= len(levels):
        return None
    skill = levels[level - 1]
    sp = skill.get('spData') or {}
    effects = {item['key']: item['value'] for item in skill.get('blackboard') or []}
    text = skill.get('description') or ''
    return {'slot': slot, 'name': skill.get('name'), 'level': level, 'trigger': skill.get('skillType'),
            'recovery': sp.get('spType'), 'sp': sp.get('spCost'), 'initial': sp.get('initSp'),
            'duration': skill.get('duration'), 'range': skill.get('rangeId'), 'effects': effects,
            'damage': [kind for kind in ('物理', '法术', '真实', '元素') if kind + '伤害' in text],
            'special': bool(spec.get('overrideTokenKey') or 'skill_max_trigger_time' in effects
                            or any(word in text for word in _SPECIAL))}


def _timing(before, after, timed):
    if not before['trigger'] or before['trigger'] != after['trigger'] or before['recovery'] != after['recovery']:
        return 'skill_trigger'
    if timed and before['trigger'] != 'MANUAL':
        return 'skill_trigger'
    if before['trigger'] == 'PASSIVE':
        return None
    fields = ('sp', 'initial', 'duration')
    if any(skill[key] is None for key in fields for skill in (before, after)) or not before['recovery']:
        return 'skill_timing_unknown'
    if (before['sp'] - before['initial'] < after['sp'] - after['initial'] or after['sp'] > before['sp']
            or after['duration'] != before['duration']):
        return 'skill_timing'
    return None


def _flexible_cycle(before, after):
    # No scripted trigger or use count: compare time to first readiness and sustained benefit.
    if before['sp'] - before['initial'] < after['sp'] - after['initial']:
        return False
    if before['duration'] > 0:
        return (after['duration'] >= before['duration']
                and after['duration'] * before['sp'] >= before['duration'] * after['sp'])
    if before['effects'].keys() == after['effects'].keys() == {'cost'}:
        return after['effects']['cost'] * before['sp'] >= before['effects']['cost'] * after['sp']
    return False


def _effects(before, after):
    expected, actual = before['effects'], after['effects']
    if before['damage'] != after['damage']:
        return 'damage_type'
    if not expected or set(expected) != set(actual) or not expected.keys() <= _SIMPLE_EFFECTS:
        return 'skill_effect_unknown'
    for field, value in expected.items():
        if not isinstance(value, (int, float)) or value < 0 or not isinstance(actual[field], (int, float)):
            return 'skill_effect_unknown'
        if actual[field] < value * (1 if field in ('cost', 'times', 'ct') else MIN_RATIO):
            return 'skill_effect_gap'
    return None


def compare(source, spec, target, slot, row, actions, data):
    requested = spec.get('skill', 0)
    required = spec.get('requirements', {}).get('skill_level', 0)
    actual = row.get('skill_level')
    mastery = row.get('masteries') or []
    if actual == 7 and len(mastery) >= slot:
        actual += mastery[slot - 1] or 0
    before = _skill(source, requested, required if required > 0 else 7, data)
    after = _skill(target, slot, actual or 7, data)
    used = bool(actions or spec.get('skill_usage') or required > 7)
    # The ordinary healing role can rely on base heals alone. A script using
    # a skill, a named mechanism or a mastery threshold needs a much closer fit.
    if before and before['trigger'] in ('AUTO', 'PASSIVE') and source['profession'] != 'MEDIC':
        used = True
    review = {'used': used, 'expected': before, 'actual': after, 'level_observed': actual is not None}
    reasons = []
    if not after or (requested or used) and not before:
        return review, ['skill_data_missing']
    if (before and before['special']) or after['special']:
        reasons.append('special_mechanism')
    if not used:
        if after['trigger'] in ('AUTO', 'PASSIVE') and target['profession'] != 'MEDIC':
            reasons.append('skill_trigger')
        return review, reasons
    if not before:
        return review, ['skill_data_missing']
    if actual is None:
        reasons.append('training_unknown')
    if spec.get('skill_usage') == 3:
        reasons.append('skill_usage_unknown')
    for reason in (_timing(before, after, bool(actions)), _effects(before, after)):
        if (reason == 'skill_timing' and not actions and spec.get('skill_usage', 0) < 2
                and _flexible_cycle(before, after)):
            review['different_cycle'] = True
        elif reason:
            reasons.append(reason)
    if before['range'] or after['range']:
        gap = coverage(before['range'], after['range'], data.ranges)
        if gap:
            reasons.append(gap)
    return review, reasons
