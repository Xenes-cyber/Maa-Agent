"""Community strategies remain editable data; execution uses one validator."""
from copy import deepcopy
import json
import math
import re
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from .. import __version__
from ..config import DATA, write_json
from ..operations.resources import metadata

ALLOWED = {'Deploy', 'Retreat', 'Skill', 'SkillUsage', 'SpeedUp', 'SwitchSpeed',
           'BulletTime', 'Output', 'SkillDaemon', 'Click', 'Swipe', 'MoveCamera'}


def validate_screen_action(action):
    for field in (('rect',) if action.get('type') == 'Click' else ('begin', 'end')):
        rect = action.get(field)
        if not isinstance(rect, list) or len(rect) != 4 or any(type(n) is not int for n in rect):
            raise ValueError(f'{field} must be four integers [x, y, width, height]')
        x, y, width, height = rect
        if not (x >= 0 and y >= 0 and width > 0 and height > 0 and x + width <= 1280 and y + height <= 720):
            raise ValueError(f'{field} must stay within the normalized 1280x720 game capture')
    if action.get('type') == 'Swipe' and 'duration' in action:
        if type(action['duration']) is not int or action['duration'] <= 0:
            raise ValueError('Swipe duration must be a positive integer in milliseconds')


def validate(content):
    if not isinstance(content, dict) or not isinstance(content.get('stage_name'), str) or not content['stage_name'].strip():
        raise ValueError('A copilot stage_name and actions are required')
    if not isinstance(content.get('actions'), list) or not content['actions']:
        raise ValueError('A copilot stage_name and actions are required')
    for field in ('opers', 'groups'):
        if field in content and content[field] is None:
            content = {**content, field: []}
    for action in content['actions']:
        if not isinstance(action, dict) or action.get('type', 'Deploy') not in ALLOWED:
            raise ValueError('Unsupported action type; review this copilot before execution')
        if action.get('type') in ('Click', 'Swipe'):
            validate_screen_action(action)
        if action.get('type') == 'MoveCamera':
            distance = action.get('distance')
            if not isinstance(distance, list) or len(distance) != 2 or any(
                    type(value) not in (int, float) or (type(value) is float and not math.isfinite(value))
                    for value in distance):
                raise ValueError('MoveCamera distance requires two finite numbers in game-grid units')
    return content


class CopilotTask(dict):
    """Carry the validated document in memory until the job owns its copy."""

    def __init__(self, value, document):
        super().__init__(value)
        self.document = deepcopy(document)


def copilot_request(path, formation=True, formation_index=4, document=None, *, borrow_missing=False):
    if type(borrow_missing) is not bool:
        raise ValueError('borrow_missing requires an explicit boolean')
    if borrow_missing and not formation:
        raise ValueError('Borrowing missing operators uses native automatic formation')
    path = Path(path).resolve()
    content = validate(document if document is not None else json.loads(path.read_text(encoding='utf-8-sig')))
    task = {'tasks': [{'name': 'AgentCopilot', 'type': 'Copilot', 'params': {
        'filename': str(path), 'formation': formation, 'formation_index': formation_index,
        'support_unit_usage': 1 if borrow_missing else 0, 'ignore_requirements': False, 'use_sanity_potion': False}}]}
    return CopilotTask(task, content), content['stage_name']


def lint(content, intel=None, game_data=None):
    content = validate(content)
    warnings = []
    requirements = []
    for operator in (content.get('opers') or []) + [o for g in (content.get('groups') or []) for o in (g.get('opers') or [])]:
        if operator.get('requirements'):
            requirements.append({'name': operator.get('name'), 'requirements': operator['requirements']})
    for index, action in enumerate(content['actions']):
        if action.get('type') == 'Skill' and 'location' in action and not any(k in action for k in ('costs', 'pre_delay')):
            warnings.append({'action': index, 'message': 'Review device charge and skill timing for this location-based Skill'})
        if action.get('cost_changes', 0) >= 90:
            warnings.append({'action': index, 'message': 'Review the DP wait against the 99 DP cap'})
    result = {'valid': True, 'stage_id': content['stage_name'], 'requirements': requirements,
              'difficulty': content.get('difficulty'), 'warnings': warnings}
    from .intel import root, lint_map
    local = root(game_data) / 'intel' / f'{content["stage_name"]}.json'
    if intel is not None or local.resolve().is_relative_to((root(game_data) / 'intel').resolve()) and local.is_file():
        result['map_check'] = lint_map(content, intel if intel is not None else local, game_data)
        result['valid'] = result['map_check']['valid']
    return result


def stage_ids(settings, code, activity=None, stage_id=None, observation=None, difficulty=None):
    expected = ''.join(code.split()).upper()
    rows = [m for m in metadata(settings) if m.get('stageId') and expected in
            (''.join((m.get('code') or '').split()).upper(), ''.join((m.get('name') or '').split()).upper())]
    if activity:
        rows = [m for m in rows if m['stageId'] == activity or m['stageId'].startswith(activity + '_')]
    if stage_id:
        rows = [m for m in rows if m['stageId'] == stage_id]
    if not stage_id:
        modes = {m['stageId'].split('_', 1)[0] for m in rows} & {'easy', 'main', 'tough'}
        if len(modes) > 1:
            selected = difficulty or (observation or {}).get('difficulty') or 'standard'
            prefix = {'standard': 'main', 'adverse': 'tough'}.get(selected)
            rows = [m for m in rows if m['stageId'].split('_', 1)[0] not in modes
                    or (prefix and m['stageId'].startswith(prefix + '_'))]
    ids = {m['stageId'] for m in rows}
    if not ids:
        raise ValueError(f'Stage {code} is absent from installed MAA map metadata')
    if len(ids) > 1 and observation:
        title = ''.join(observation.get('stage_text', [])).replace(' ', '')
        named = {m['stageId'] for m in rows if len(m.get('name', '')) > 1
                 and m['name'].replace(' ', '') in title}
        if len(named) == 1:
            ids = named
    families = {(m['stageId'].split('#', 1)[0], m.get('levelId')) for m in rows if m['stageId'] in ids}
    if len(families) > 1:
        choices = [{'id': m['stageId'], 'name': m.get('name')} for m in rows]
        raise ValueError(f'Ambiguous stage {code}: {choices}; select --activity or --stage-id')
    return ids


def verify_stage_id(settings, code, internal, observation=None, **selection):
    candidates = stage_ids(settings, code, observation=observation, **selection)
    if internal not in candidates:
        raise ValueError(f'Copilot stage {internal} differs from the selected activity/stage ID for {code}')
    return {'stage_id': internal, 'allowed_stage_ids': sorted(candidates)}


def request(endpoint, params=None):
    url = 'https://prts.maa.plus/copilot/' + endpoint
    if params:
        url += '?' + urlencode(params)
    with urlopen(Request(url, headers={'User-Agent': f'Maa-Agent/{__version__}'}), timeout=30) as response:
        try:
            result = json.load(response)
        except (ValueError, UnicodeError) as error:
            raise ValueError(f'upstream_format: PRTS response JSON failed: {error}') from error
    if not isinstance(result, dict) or 'status_code' not in result:
        raise ValueError('upstream_format: PRTS response requires status_code and data')
    if result.get('status_code') == 404:
        raise ValueError('not_found: PRTS item is absent')
    if result.get('status_code') != 200:
        raise ValueError(f'PRTS request failed: {result.get("status_code")}')
    if 'data' not in result:
        raise ValueError('upstream_format: PRTS response has no data field')
    return result['data']


def search(settings, code, page=1, limit=20, activity=None, stage_id=None, account=None, owned_only=False, difficulty='standard', keyword=None):
    from ..device.state import STAGE_CODE
    if page < 1 or not 1 <= limit <= 100:
        raise ValueError('page requires a positive value; limit uses 1..100')
    parts = re.findall(r'(?<![A-Za-z0-9-])' + STAGE_CODE + r'(?![A-Za-z0-9-])', code.upper())
    if len(parts) == 1 and code.strip().upper() != parts[0]:
        embedded = parts[0]
        keyword = ' '.join(filter(None, (keyword, re.sub(re.escape(embedded), '', code, count=1, flags=re.I).strip())))
        code = embedded
    ids = stage_ids(settings, code, activity=activity, stage_id=stage_id, difficulty=difficulty)
    roster = None
    if account is not None or owned_only:
        from ..accounts.account import account_folder
        key = account or 'current'
        roster = json.loads((account_folder(key) / 'roster.json').read_text(encoding='utf-8-sig'))
        if owned_only and roster.get('scan_complete') is not True:
            raise ValueError('owned-only requires a complete roster scan for the selected account')
    candidates, seen, rejected = [], set(), []
    from .intel import character_index
    characters = character_index()
    for internal in sorted(ids):
        params = {'levelKeyword': internal, 'page': page, 'limit': limit}
        if keyword:
            params['document'] = keyword
        result = request('query', params)
        if not isinstance(result, dict) or not isinstance(result.get('data'), list):
            raise ValueError('upstream_format: PRTS query.data requires an array')
        for row in result['data']:
            try:
                content = decode_content(row)
            except ValueError as error:
                rejected.append({'id': row.get('id') if isinstance(row, dict) else None, 'error': str(error)})
                continue
            if content.get('stage_name') in ids and row['id'] not in seen:
                seen.add(row['id'])
                candidate = {'id': row['id'], 'stage_id': content['stage_name'],
                                   'doc': content.get('doc'), 'opers': content.get('opers', []),
                                   'groups': content.get('groups', []), 'difficulty': content.get('difficulty')}
                if roster is not None:
                    candidate['account'] = assess_roster(content, roster, characters)
                    if owned_only and not candidate['account']['all_owned']:
                        continue
                candidates.append(candidate)
    if rejected and not candidates:
        raise ValueError(f'upstream_format: PRTS returned unreadable strategies: {rejected}')
    if roster is not None:
        order = {'ready': 0, 'unchecked': 1, 'train': 2, 'borrow_candidate': 3, 'missing': 4}
        candidates.sort(key=lambda row: (order[row['account']['band']], row['account']['gap_count'], row['account']['unknown_count']))
    return {'stage': code, 'keyword': keyword, 'page': page, 'candidates': candidates, 'rejected': rejected}


def decode_content(row):
    try:
        value = row['content']
        content = json.loads(value) if isinstance(value, str) else value
        if not isinstance(content, dict) or not isinstance(content.get('stage_name'), str):
            raise ValueError('stage_name requires a string')
        if not isinstance(content.get('opers', []), list) or not isinstance(content.get('groups', []), list):
            raise ValueError('opers and groups require arrays')
        groups = content.get('groups', [])
        if any(not isinstance(g, dict) or not isinstance(g.get('opers', []), list) for g in groups):
            raise ValueError('groups require operator arrays')
        specs = content.get('opers', []) + [o for g in groups for o in g.get('opers', [])]
        if any(not isinstance(o, dict) or not isinstance(o.get('name'), str) or
               not isinstance(o.get('requirements', {}), dict) for o in specs):
            raise ValueError('operator names and requirements need review')
        if any(type(required) is not int for spec in specs for field, required in spec.get('requirements', {}).items()
               if field in ('elite', 'level', 'skill_level', 'module', 'potentiality')):
            raise ValueError('training requirements require integer values')
        if any(type(spec.get('skill', 1)) is not int for spec in specs):
            raise ValueError('skill indices require integers')
        return content
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(f'upstream_format: invalid Copilot content: {error}') from error


def assess_roster(content, roster, characters=None):
    from .intel import character_index, system_entity
    characters = character_index() if characters is None else characters
    owned = {o['name']: o for o in roster['operators']}
    for operator in roster.get('owned_without_details', []):
        if operator.get('own') is True:
            owned.setdefault(operator['name'], {'name': operator['name']})

    def inspect(spec):
        if system_entity(characters.get(spec.get('name'))):
            return {'name': spec['name'], 'owned': None, 'summon': True, 'differences': [], 'requirements_checked': True}
        actual = owned.get(spec.get('name'))
        differences = []
        for field, required in spec.get('requirements', {}).items():
            if field in ('elite', 'level', 'skill_level'):
                value = actual.get(field) if actual else None
                if field == 'level' and actual and spec.get('requirements', {}).get('elite') is not None:
                    required_elite = spec['requirements']['elite']
                    if actual.get('elite') is not None and actual['elite'] > required_elite:
                        continue
                if field == 'skill_level' and required > 7:
                    mastery = actual.get('masteries') if actual else None
                    index = spec.get('skill', 1) - 1
                    value = 7 + mastery[index] if isinstance(mastery, list) and 0 <= index < len(mastery) and mastery[index] is not None else None
                if value is None or value < required:
                    differences.append({'field': field, 'required': required, 'actual': value,
                                        'status': 'unknown' if value is None else 'below_requirement'})
            elif field == 'module' and required > 0:
                branch = {1: 'X', 2: 'Y', 3: 'A', 4: 'D'}.get(required)
                modules = actual.get('modules') if actual else None
                observed = [value for code, value in (modules or {}).items()
                            if branch and (code == branch or code.endswith('-' + branch))]
                if not observed or max(observed) < 1:
                    differences.append({'field': field, 'required': required, 'branch': branch,
                                        'actual': modules, 'status': 'below_requirement' if observed else 'review_branch'})
            elif field == 'potentiality' and required > 1:
                value = actual.get('potentiality') if actual else None
                if value is None or value < required:
                    differences.append({'field': field, 'required': required, 'actual': value,
                                        'status': 'unknown' if value is None else 'below_requirement'})
            elif field not in ('module', 'potentiality', 'elite', 'level', 'skill_level'):
                differences.append({'field': field, 'required': required, 'actual': None, 'status': 'unknown'})
        char = characters.get(spec.get('name'))
        index = spec.get('skill', 1) - 1
        if char and 0 <= index < len(char.get('skills') or []):
            phase = char['skills'][index].get('unlockCond', {}).get('phase')
            required_elite = int(phase[-1]) if isinstance(phase, str) and phase.startswith('PHASE_') else None
            if required_elite is not None and actual and actual.get('elite') is not None and actual['elite'] < required_elite:
                differences.append({'field': 'skill_unlock', 'required': required_elite, 'actual': actual['elite'], 'status': 'below_requirement'})
        meaningful = any(type(value) is int and value > (1 if field == 'potentiality' else 0)
                         for field, value in spec.get('requirements', {}).items())
        return {'name': spec.get('name'), 'owned': actual is not None,
                'elite': actual.get('elite') if actual else None, 'level': actual.get('level') if actual else None,
                'differences': differences, 'summon': False,
                'requirements_checked': meaningful and not any(d['status'] != 'below_requirement' for d in differences)}

    operators = [inspect(spec) for spec in (content.get('opers') or [])]
    groups = [{'name': group.get('name'), 'alternatives': [inspect(spec) for spec in (group.get('opers') or [])]}
              for group in (content.get('groups') or [])]
    def rank(o):
        return (0 if o.get('summon') or o['owned'] else 1,
                sum(d['status'] == 'below_requirement' for d in o['differences']),
                sum(d['status'] != 'below_requirement' for d in o['differences'])
                + (0 if o.get('requirements_checked') or o['differences'] else 1))
    selected = list(operators)
    for group in groups:
        best = min(group['alternatives'], key=rank, default=None)
        group['selected'] = best['name'] if best else None
        if best:
            selected.append(best)
        else:
            selected.append({'name': group['name'], 'owned': False, 'differences': [], 'requirements_checked': False})
    real = [o for o in selected if not o.get('summon')]
    missing = [o['name'] for o in real if not o['owned']]
    gap_count = sum(d['status'] == 'below_requirement' for o in real if o['owned'] for d in o['differences'])
    unknown_count = sum(sum(d['status'] != 'below_requirement' for d in o['differences']) +
                        (0 if o.get('requirements_checked') or o['differences'] else 1) for o in real if o['owned'])
    meets = False if missing or gap_count else None if unknown_count or not real else True
    support = len(missing) == 1 and len(real) <= 13
    band = 'borrow_candidate' if support else 'missing' if missing else 'train' if gap_count else 'ready' if meets else 'unchecked'
    return {'all_owned': not missing, 'operators': operators, 'groups': groups,
            'missing': missing, 'gap_count': gap_count, 'unknown_count': unknown_count,
            'meets_requirements': meets, 'band': band, 'support_candidate': support,
            'support_requires_authorization': support, 'system_entities': [o['name'] for o in selected if o.get('summon')]}


def fetch(copilot_id, output=None):
    if type(copilot_id) is not int or copilot_id <= 0:
        raise ValueError('Copilot ID must be a positive integer')
    row = request(f'get/{copilot_id}')
    content = validate(decode_content(row))
    output = Path(output) if output else DATA / 'copilots' / f'{copilot_id}.json'
    if output.exists():
        raise ValueError(f'Output already exists: {output}; choose a new path to retain local edits')
    write_json(output, content)
    return {'file': str(output.resolve()), 'source': f'https://prts.plus/copilot/{copilot_id}', **lint(content)}


def adapt(path, output, replacements=(), actions=None, difficulty=None, relax=False, note=None):
    original = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    content = deepcopy(original)
    changes = []
    for value in replacements:
        old, sep, new = value.partition('=')
        if not sep or not old or not new:
            raise ValueError('Operator replacements use OLD=NEW')
        hits = 0
        for operator in (content.get('opers') or []) + [o for g in (content.get('groups') or []) for o in (g.get('opers') or [])]:
            if operator.get('name') == old:
                operator['name'] = new
                hits += 1
        for action in content['actions']:
            if action.get('name') == old:
                action['name'] = new
                hits += 1
        if not hits:
            raise ValueError(f'Replacement source {old} is absent from this copilot; output stays unwritten')
        changes.append({'replace': [old, new], 'hits': hits})
    if actions is not None:
        content['actions'] = actions
        changes.append({'actions': 'replaced'})
    if difficulty is not None:
        content['difficulty'] = difficulty
        changes.append({'difficulty': [original.get('difficulty'), difficulty]})
    if relax:
        requirements = []
        for operator in (content.get('opers') or []) + [o for g in (content.get('groups') or []) for o in (g.get('opers') or [])]:
            if 'requirements' in operator:
                requirements.append({'name': operator.get('name'), 'requirements': operator.pop('requirements')})
        changes.append({'relaxed_requirements': requirements})
    content = validate(content)
    content.setdefault('maa_agent_adaptations', []).append({'source_file': str(Path(path).resolve()),
                                                           'changes': changes, 'note': note})
    write_json(Path(output), content)
    return {'file': str(Path(output).resolve()), 'changes': changes, **lint(content)}


def strip(path, output, note=None):
    if Path(path).resolve() == Path(output).resolve() or Path(output).exists():
        raise ValueError('Choose a new output path for the stripped strategy')
    return adapt(path, output, relax=True, note=note or 'Author training requirements removed for deliberate practice evaluation')
