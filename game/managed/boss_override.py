"""Build a disabled-by-default, single-exploration boss candidate from local facts."""
from pathlib import Path

from ..battle.intel import range_cells, table
from ..config import read_json, write_json
from ..errors import InterventionRequired

STAGE = '破岁阵祀'
TARGETS = {(5, 1), (5, 3), (5, 5), (7, 1), (7, 3), (7, 5)}


def _coverage(operator, char, skill, ranges, skills):
    if operator.get('global_range') is True:
        return {'core': sorted(TARGETS), 'corner': sorted(TARGETS)}
    range_ids = {char['phases'][operator['elite']]['rangeId']}
    levels = skills.get(char['skills'][skill - 1]['skillId'], {}).get('levels', [])
    selected_level = operator.get('skill_level')
    if type(selected_level) is int and 1 <= selected_level <= len(levels):
        levels = [levels[selected_level - 1]]
    range_ids.update(level['rangeId'] for level in levels if level.get('rangeId'))
    # Only report cells covered for every plausible range, including the base range.
    result = {}
    for label, location, direction in (('core', (4, 3), 'RIGHT'), ('corner', (11, 6), 'UP')):
        common = TARGETS.copy()
        for range_id in range_ids:
            if range_id in ranges:
                common.intersection_update(range_cells(ranges[range_id], location, direction))
            else:
                common.clear()
        result[label] = sorted(common)
    return result


def _candidates(facts, game_data):
    ranges, skills = table('range_table', game_data), table('skill_table', game_data)
    by_id = table('character_table', game_data)
    accepted, excluded = [], []
    for operator in facts.get('operators', []):
        if operator.get('id') in by_id:
            char = by_id[operator['id']]
        else:
            matches = [item for item in by_id.values() if item.get('name') == operator.get('name')
                       and (not operator.get('role') or item.get('profession', '').casefold() == operator['role'].casefold())]
            char = matches[0] if len(matches) == 1 else None
        if char and char.get('name') != operator.get('name'):
            char = None
        if not char or type(operator.get('elite')) is not int or operator['elite'] != 2:
            excluded.append({'name': operator.get('name'), 'reason': 'current elite or character metadata remains below the candidate criterion'})
            continue
        item = {**operator, 'character': char}
        if char.get('position') == 'RANGED' and char.get('profession') in ('SNIPER', 'CASTER'):
            skill = operator.get('skill')
            if type(skill) is not int or not 1 <= skill <= len(char.get('skills', [])):
                excluded.append({'name': operator['name'], 'reason': 'current selected skill remains unconfirmed'})
                continue
            item['coverage'] = _coverage(operator, char, skill, ranges, skills)
            accepted.append(item)
        elif char.get('position') == 'MELEE':
            accepted.append(item)
    core = [item for item in accepted if item.get('coverage', {}).get('core')]
    core.sort(key=lambda item: (item['name'] != '维什戴尔', -(item.get('level') or 0), item.get('cost') or 999))
    if not core:
        raise InterventionRequired('boss_core_not_verified: provide a current elite-two damage operator with confirmed core-slot coverage')
    secondary = [item for item in accepted if item.get('coverage', {}).get('corner')]
    return accepted, excluded, core, secondary


def _deploy_plan(original, recruitment, accepted, core, secondary):
    groups, mapping = [], {}

    def group(label, members):
        if not members:
            return None
        name = 'MaaAgentBoss-' + label
        operators = []
        for item in members:
            entry = {'name': item['name'], 'role': item['character']['profession']}
            if 'skill' in item:
                entry.update(skill=item['skill'], alternate_skill=item['skill'])
            operators.append(entry)
        groups.append({'name': name, 'opers': operators})
        return name

    core_group, secondary_group = group('Core', core), group('Secondary', secondary)
    membership = {row['name']: {operator.get('name') for operator in row.get('opers', [])} for row in recruitment['priority']}
    for row in original['deploy_plan']:
        for name in row['groups']:
            if name in mapping:
                continue
            if name in ('益达', '高台输出', '召唤', '辅助', '奶', '鱼'):
                continue
            members = [item for item in accepted if item['character'].get('position') == 'MELEE' and item['name'] in membership.get(name, set())]
            mapping[name] = group(name, members)
    plan = [{'groups': [core_group], 'location': [4, 3], 'direction': 'right'}]
    plan.extend(row for row in original['deploy_plan'] if row['groups'] == ['召唤'])
    if secondary_group:
        plan.append({'groups': [secondary_group], 'location': [11, 6], 'direction': 'up'})
    for row in original['deploy_plan']:
        if row['groups'] in (['益达'], ['高台输出'], ['召唤']):
            continue
        names = list(dict.fromkeys(mapping.get(name, name) for name in row['groups'] if mapping.get(name, name)))
        if names:
            plan.append({**row, 'groups': names})
    recruitment['priority'].extend(groups)
    return plan


def prepare(settings, source, output, game_data=None):
    source, output = Path(source).resolve(), Path(output).resolve()
    facts = read_json(source)
    if facts.get('scope') != 'current_exploration' or facts.get('stage') != STAGE:
        raise ValueError('Boss overrides require current-exploration facts for the exact boss stage')
    evidence = Path(facts.get('evidence', ''))
    evidence = evidence if evidence.is_absolute() else source.parent / evidence
    if not evidence.is_file():
        raise ValueError('Provide the existing current-exploration frame or native observation used for the roster')
    if output.exists():
        raise ValueError('Choose a new output directory to retain local strategy edits')
    resource = settings.resource_root() / 'roguelike/JieGarden'
    original = read_json(resource / f'autopilot/{STAGE}.json')
    recruitment = read_json(resource / 'recruitment.json')
    accepted, excluded, core, secondary = _candidates(facts, game_data)
    plan = _deploy_plan(original, recruitment, accepted, core, secondary)
    candidate = {**original, 'deploy_plan': plan}
    write_json(output / f'resource/roguelike/JieGarden/autopilot/{STAGE}.json', candidate)
    write_json(output / 'resource/roguelike/JieGarden/recruitment.json', recruitment)
    report = {'stage': STAGE, 'theme': 'JieGarden', 'enabled': False, 'status': 'experimental_candidate',
              'scope': 'single_current_exploration', 'roster_evidence': str(evidence.resolve()),
              'observed_at': facts.get('observed_at'), 'core': [{'name': item['name'], 'coverage': item['coverage']} for item in core],
              'secondary': [item['name'] for item in secondary], 'excluded': excluded,
              'notes': ['Scripted frontline priority uses current elite-two facts; native fallback deployment remains active',
                        'Static range checks cover selected boss cells; survival and mechanics require a separate in-game trial']}
    write_json(output / 'report.json', report)
    return {'directory': str(output), **report}


def selected_overlay(path, plan, experimental=False):
    path = Path(path).resolve()
    report = read_json(path / 'report.json')
    if not experimental or not plan['resume'] or plan['requested_runs'] != 1:
        raise ValueError('Boss candidates require --experimental-boss, --resume and --times 1 for a separate trial')
    if report.get('stage') != STAGE or report.get('scope') != 'single_current_exploration' or plan['params']['theme'] != 'JieGarden':
        raise ValueError('Boss override stage/theme/scope differs from the selected exploration')
    return path
