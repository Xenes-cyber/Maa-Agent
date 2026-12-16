"""Compare base attributes at the observed and required training, without trust or potential."""
from .intel import range_cells

# Same class alone says very little about the job. Unlisted branches still
# get an assessment, but their particular mechanics need human review.
COMMON = {
    'MEDIC': {'physician', 'ringhealer', 'healer', 'wandermedic', 'chainhealer'},
    'SNIPER': {'fastshot', 'aoesniper', 'longrange', 'closerange', 'siegesniper', 'reaperrange'},
    'TANK': {'protector', 'guardian', 'artsprotector', 'shotprotector', 'fortress'},
    'PIONEER': {'pioneer', 'charger', 'bearer'},
    'WARRIOR': {'fearless', 'centurion', 'lord', 'artsfghter', 'fighter', 'sword', 'instructor'},
    'CASTER': {'corecaster', 'splashcaster', 'blastcaster', 'funnel', 'chain'},
    'SUPPORT': {'slower'},
}
_SPECIAL_TAGS = {'召唤', '支援机械', '快速复活', '位移', '削弱'}
_ATTRIBUTES = ('atk', 'maxHp', 'def', 'magicResistance', 'attackSpeed', 'baseAttackTime',
               'cost', 'blockCnt', 'respawnTime')
MIN_RATIO = .80


def matches_role(role, char):
    aliases = {'WARRIOR': 'guard', 'PIONEER': 'vanguard', 'TANK': 'defender',
               'SUPPORT': 'supporter', 'SPECIAL': 'specialist'}
    profession = char.get('profession') or ''
    return isinstance(role, str) and role.lower() in {profession.lower(), aliases.get(profession)}


def same_branch(source, other):
    return bool(source and other and source.get('subProfessionId')
                and source.get('profession') == other.get('profession')
                and source['subProfessionId'] == other.get('subProfessionId'))


def special(char):
    return (char.get('subProfessionId') not in COMMON.get(char.get('profession'), ())
            or char.get('isNotObtainable') or char.get('rarity') in ('TIER_1', 0)
            or char.get('tokenKey') or _SPECIAL_TAGS.intersection(char.get('tagList') or ()))


def _profile(char, elite, level):
    phases = char.get('phases') or []
    if not isinstance(elite, int) or not isinstance(level, int) or not 0 <= elite < len(phases):
        return {}
    phase = phases[elite]
    keys = phase.get('attributesKeyFrames') or []
    if not keys or not keys[0]['level'] <= level <= keys[-1]['level']:
        return {}
    low = max((k for k in keys if k['level'] <= level), key=lambda k: k['level'])
    high = min((k for k in keys if k['level'] >= level), key=lambda k: k['level'])
    offset = (level - low['level']) / max(high['level'] - low['level'], 1)
    profile = {'elite': elite, 'level': level, 'range_id': phase.get('rangeId')}
    for field in _ATTRIBUTES:
        first, last = low['data'].get(field), high['data'].get(field)
        if first is not None and last is not None:
            profile[field] = round(first + (last - first) * offset, 3)
    if profile.get('baseAttackTime') and profile.get('attackSpeed') and profile.get('atk'):
        profile['base_rate'] = round(profile['atk'] * profile['attackSpeed'] / (100 * profile['baseAttackTime']), 2)
    return profile


def _reference(char, spec, row):
    # With no minimum stated, compare at equal investment, capped at the author's maximum.
    req = spec.get('requirements', {})
    phases = char.get('phases') or []
    if not phases:
        return {}
    minimum = max(0, req.get('elite', 0), 2 if req.get('skill_level', 0) > 7 else 0)
    slot = spec.get('skill', 0)
    if 1 <= slot <= len(char.get('skills') or []):
        cond = char['skills'][slot - 1].get('unlockCond') or {}
        minimum = max(minimum, int(str(cond.get('phase', 0)).removeprefix('PHASE_')))
    elite = minimum or min(row['elite'], len(phases) - 1)
    if elite >= len(phases):
        return {}
    level = req.get('level', 0)
    if level < 1:
        level = min(row['level'], phases[elite].get('maxLevel', row['level']))
    return _profile(char, elite, level)


def coverage(before, after, ranges):
    if not before or not after:
        return 'range_unknown'
    if before == after:
        return None
    if before not in ranges or after not in ranges:
        return 'range_unknown'
    # The adapted strategy retains tile and direction. Inclusion is invariant under rotation.
    if not range_cells(ranges[before], (0, 0), 'RIGHT') <= range_cells(ranges[after], (0, 0), 'RIGHT'):
        return 'range_gap'
    return None


def compare(source, spec, target, row, deployments, data):
    before, after = _reference(source, spec, row), _profile(target, row['elite'], row['level'])
    reasons = []
    if source.get('position') not in ('MELEE', 'RANGED') or source['position'] != target.get('position'):
        reasons.append('position_mismatch')
    if special(source) or special(target):
        reasons.append('special_mechanism')
    if spec.get('role') and not matches_role(spec['role'], source):
        reasons.append('explicit_role')
    if not before or not after:
        return {'expected': before, 'actual': after}, [*reasons, 'attributes_unknown'], 10000
    gap = coverage(before['range_id'], after['range_id'], data.ranges)
    if gap:
        reasons.append(gap)
    defensive = source['profession'] == 'TANK'
    stats = ['maxHp', 'def'] if defensive else ['atk', 'base_rate']
    if source['position'] == 'MELEE':
        stats.extend(['maxHp', 'def'])
        if before.get('blockCnt', 0) > after.get('blockCnt', 0):
            reasons.append('block_gap')
    if defensive and after.get('magicResistance', 0) < before.get('magicResistance', 0):
        reasons.append('resistance_gap')
    if len(deployments) > 1 and after.get('respawnTime', 999) > before.get('respawnTime', 0):
        reasons.append('redeploy_time')
    ratios = {key: round(after[key] / before[key], 3) for key in stats if before.get(key) and key in after}
    if any(key not in before or key not in after for key in [*stats, 'cost', 'blockCnt']):
        reasons.append('attributes_unknown')
    if any(value < MIN_RATIO for value in ratios.values()):
        reasons.append('stat_gap')
    if ('cost' in before and 'cost' in after and after['cost'] > before['cost']
            and (not deployments or any((act.get('costs') or 0) < after['cost'] for act in deployments))):
        reasons.append('deployment_cost')
    score = round(10000 / (1 + min(ratios.values(), default=0)))
    return {'expected': before, 'actual': after, 'ratios': ratios}, reasons, score
