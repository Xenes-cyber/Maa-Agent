"""Community strategies remain editable data; execution uses one validator."""
import json
import math
import re
import time
from copy import deepcopy
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .. import __version__
from ..config import DATA, read_json, write_json
from ..device.actions import validate_screen_action
from ..errors import InterventionRequired, NotFound, UpstreamFormat
from ..operations.resources import metadata

ALLOWED = {'Deploy', 'Retreat', 'Skill', 'SkillUsage', 'SpeedUp', 'SwitchSpeed',
           'BulletTime', 'Output', 'SkillDaemon', 'Click', 'Swipe', 'MoveCamera'}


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


_LEVEL_CAPS_BY_RARITY = {
    1: (30,),
    2: (30,),
    3: (40, 55),
    4: (45, 60, 70),
    5: (50, 70, 80),
    6: (50, 80, 90),
}


def _operator_caps(name: str, char: dict | None, actual: dict | None) -> tuple[int, tuple[int, ...]]:
    if char and isinstance(char.get('phases'), list) and char['phases']:
        caps = tuple(int(p['maxLevel']) for p in char['phases'] if isinstance(p, dict) and type(p.get('maxLevel')) is int)
        if caps:
            return len(caps) - 1, caps
    if actual and isinstance(actual.get('level_caps'), list) and actual['level_caps']:
        caps = tuple(int(v) for v in actual['level_caps'] if type(v) is int)
        if caps:
            return len(caps) - 1, caps
    rarity = (actual or {}).get('rarity')
    if type(rarity) is int and rarity in _LEVEL_CAPS_BY_RARITY:
        caps = _LEVEL_CAPS_BY_RARITY[rarity]
        return len(caps) - 1, caps
    return 2, (50, 80, 90)


def _load_optional_roster(account: str | None, *, default_current: bool = False) -> dict | None:
    from ..accounts.account import account_folder, checked_roster
    if account is not None:
        return checked_roster(account)
    if default_current:
        path = account_folder('current') / 'roster.json'
        if path.is_file():
            try:
                return checked_roster('current')
            except (OSError, ValueError):
                return None
    return None


def _raise_spec_above_owned(spec: dict, char: dict | None, actual: dict | None) -> None:
    from .requirements import _mastery_level, skill_unlock_elite
    req = dict(spec.get('requirements') or {})
    max_elite, caps = _operator_caps(spec['name'], char, actual)
    unlock = skill_unlock_elite(spec, char)
    if unlock > 0:
        req['elite'] = max(req.get('elite', 0), unlock)
    if actual is None:
        if max_elite > 0:
            req['elite'] = max(req.get('elite', 0), max_elite)
    else:
        own_elite = actual.get('elite')
        own_level = actual.get('level')
        if type(own_elite) is not int or own_elite < max_elite:
            if max_elite > 0:
                req['elite'] = max(req.get('elite', 0), max_elite)
        else:
            req['elite'] = max_elite
            cap = caps[min(own_elite, len(caps) - 1)]
            if type(own_level) is int and own_level < cap:
                req['level'] = max(req.get('level', 0), own_level + 1)
            else:
                index = spec.get('skill', 1) - 1
                actual_skill = _mastery_level(actual, index)
                if actual_skill is None and type(actual.get('skill_level')) is int and actual['skill_level'] < 7:
                    actual_skill = actual['skill_level']
                if type(actual_skill) is int and actual_skill < 10:
                    req['skill_level'] = max(req.get('skill_level', 0), actual_skill + 1)
                elif max_elite == 2 and req.get('skill_level', 0) < 8:
                    req['skill_level'] = 8
    if req:
        spec['requirements'] = req


def _prepare_borrow_document(content: dict, *, borrow_operator: str | None = None,
                             account: str | None = None) -> tuple[dict, str | None]:
    from .intel import character_index
    from .requirements import assess, index_roster, is_summon, skill_unlock_elite

    prepared = deepcopy(content)
    characters = character_index()
    for spec in operator_specs(prepared):
        char = characters.get(spec.get('name'))
        if is_summon(spec, char):
            continue
        unlock = skill_unlock_elite(spec, char)
        if unlock > 0:
            req = dict(spec.get('requirements') or {})
            if req.get('elite', 0) < unlock:
                req['elite'] = unlock
                spec['requirements'] = req

    roster = _load_optional_roster(account, default_current=borrow_operator is not None)
    owned = index_roster(roster) if roster is not None else {}

    target = borrow_operator
    if target is not None:
        matched = [spec for spec in operator_specs(prepared)
                   if spec.get('name') == target and not is_summon(spec, characters.get(target), owned)]
        if not matched:
            raise ValueError(f'Borrowed operator {target} is not declared in this strategy')
        for spec in matched:
            _raise_spec_above_owned(spec, characters.get(target), owned.get(target))
        return prepared, target

    if roster is not None:
        report = assess(prepared, owned, characters)
        if not report['assignment_conflicts'] and not report['missing']:
            selected = list(report['operators'])
            for group in report['groups']:
                chosen = next((op for op in group['alternatives'] if op['name'] == group['selected']), None)
                if chosen is not None:
                    selected.append(chosen)
            under = [op['name'] for op in selected if op.get('owned')
                     and any(d['status'] == 'below_requirement' for d in op['differences'])]
            if len(under) == 1:
                target = under[0]
    return prepared, target


def filter_avoided_groups(content, report):
    """Prune the private execution snapshot, keeping group names and order."""
    if not report['filtered_groups']:
        return
    avoided = set(report['avoid_operators'])
    for group in content['groups']:
        if members := group.get('opers'):
            group['opers'] = [op for op in members if op['name'].strip() not in avoided]


def execution_document(document, *, borrow_operator=None, allow_avoid=False):
    """Apply player constraints to a private copy before choosing any support."""
    from ..operations.policy import enforce_strategy_policy
    if type(allow_avoid) is not bool:
        raise ValueError('allow_avoid requires an explicit boolean')
    content = deepcopy(decode_content({'content': validate(document)}))
    if not allow_avoid:
        report = enforce_strategy_policy(content, borrow_operator=borrow_operator)
        filter_avoided_groups(content, report)
    return content


def copilot_request(path, formation=True, formation_index=4, document=None, *,
                    borrow_missing=False, borrow_operator=None, account=None, sandbox=False,
                    allow_avoid=False):
    if type(borrow_missing) is not bool:
        raise ValueError('borrow_missing requires an explicit boolean')
    if borrow_operator is not None:
        if not isinstance(borrow_operator, str) or not borrow_operator.strip():
            raise ValueError('borrow_operator requires a non-empty operator name')
        borrow_operator = borrow_operator.strip()
        borrow_missing = True
    if borrow_missing and not formation:
        raise ValueError('Borrowing missing operators uses native automatic formation')
    path = Path(path).resolve()
    content = execution_document(document if document is not None else read_json(path),
                                 borrow_operator=borrow_operator, allow_avoid=allow_avoid)
    specific_support = None
    if borrow_missing:
        content, specific_support = _prepare_borrow_document(
            content, borrow_operator=borrow_operator, account=account)
    if sandbox:
        # Prevent MaaCore from toggling difficulty switches on an already-enabled sandbox stage drawer.
        content.pop('difficulty', None)
    params = {
        'filename': str(path), 'formation': formation, 'formation_index': formation_index,
        'support_unit_usage': 2 if specific_support else (1 if borrow_missing else 0),
        'ignore_requirements': False, 'use_sanity_potion': False,
    }
    if specific_support:
        params['support_unit_name'] = specific_support
    task = {'tasks': [{'name': 'AgentCopilot', 'type': 'Copilot', 'params': params}]}
    return CopilotTask(task, content), content['stage_name']


def operator_specs(content):
    yield from content.get('opers') or []
    for group in content.get('groups') or []:
        yield from group.get('opers') or []


def valid_grid(point):
    return isinstance(point, list) and len(point) == 2 and all(type(n) is int and n >= 0 for n in point)


def _practice_banner_risk(actions, index, specs):
    deploy = actions[index]
    point = deploy.get('location')
    if not valid_grid(point) or point[1] > 1:
        return False
    if any(type(spec.get('skill_usage')) is not int or spec['skill_usage'] != 0 for spec in specs):
        return True
    # A later manual trigger or usage change can override a zero on the operator.
    for later in actions[index + 1:]:
        if later.get('name') != deploy['name'] and later.get('location') != point:
            continue
        kind = later.get('type', 'Deploy')
        if kind in ('Retreat', 'Deploy'):
            break
        if kind == 'Skill' or kind == 'SkillUsage' and later.get('skill_usage') != 0:
            return True
    return False


def lint(content, intel=None, game_data=None, *, tables=None):
    from .intel import CombatData, lint_map, root
    from .requirements import is_summon
    content = validate(content)
    warnings = []
    requirements = []
    for operator in operator_specs(content):
        if operator.get('requirements'):
            requirements.append({'name': operator.get('name'), 'requirements': operator['requirements']})
    declared_opers = {op.get('name'): [op] for op in content.get('opers', [])}
    declared_groups = {}
    group_members = {}
    for group in content.get('groups', []):
        if group.get('name'):
            declared_groups[group['name']] = group.get('opers') or []
            for name in {member.get('name') for member in group.get('opers') or []}:
                group_members.setdefault(name, []).append(group['name'])
    squad_slots = len(content.get('opers', [])) + len(content.get('groups', []))
    if squad_slots >= 11:
        warnings.append({
            'kind': 'rightmost_card_prts_lock_risk',
            'squad_slots': squad_slots,
            'message': ('Squad uses 11–12 slots; on PRTS-glitch stages (such as H15-4) diagonal bars can occlude '
                        'the rightmost 2 cards and trigger oper_role_analyze unknown role. '
                        'Keep high-cost key operators out of the rightmost slots or trim unused slots.'),
        })
    auto_skill_names = {
        spec.get('name') for spec in operator_specs(content)
        if spec.get('skill_usage') == 1 and isinstance(spec.get('name'), str)
    }
    for g_name, members in declared_groups.items():
        if any(member.get('skill_usage') == 1 for member in members):
            auto_skill_names.add(g_name)
    deployed_auto: list[str] = []
    seen_daemon = False
    for index, action in enumerate(content['actions']):
        kind = action.get('type', 'Deploy')
        name = action.get('name')
        named_target = isinstance(name, str) and bool(name.strip())
        point = action.get('location')
        if kind == 'SkillDaemon':
            seen_daemon = True
            if index > 0:
                prev = content['actions'][index - 1]
                long_delay = max(
                    (int(prev.get(field) or 0) for field in ('post_delay', 'rear_delay') if type(prev.get(field)) is int),
                    default=0,
                )
                daemon_pre = int(action.get('pre_delay') or 0) if type(action.get('pre_delay')) is int else 0
                cooling = prev.get('cooling') if type(prev.get('cooling')) is int else action.get('cooling')
                if long_delay >= 5000 or daemon_pre >= 5000 or (type(cooling) is int and cooling >= 2):
                    warnings.append({
                        'kind': 'pre_daemon_long_delay',
                        'action': index,
                        'delay_ms': max(long_delay, daemon_pre),
                        'cooling': cooling if type(cooling) is int else None,
                        'message': ('Long delay or cooling gate right before SkillDaemon freezes automatic skills '
                                    'until SkillDaemon starts; verify auto-skill timing during this window.'),
                    })
        if not seen_daemon and type(action.get('kills')) is int and action['kills'] > 0 and deployed_auto:
            warnings.append({
                'kind': 'kills_wait_blocks_auto_skill',
                'action': index,
                'kills': action['kills'],
                'blocked_operators': list(deployed_auto),
                'message': (f"Waiting for kills={action['kills']} before SkillDaemon blocks skill_usage=1 "
                            f"auto-triggers on already deployed {deployed_auto}."),
            })
        if kind == 'Deploy' and not named_target:
            warnings.append({
                'kind': 'missing_action_target',
                'action': index,
                'type': kind,
                'message': 'Deploy action is missing operator/group name; MaaCore cannot select a card.',
            })
        elif kind == 'SkillUsage' and not named_target:
            warnings.append({
                'kind': 'missing_action_target',
                'action': index,
                'type': kind,
                'message': 'SkillUsage action requires an operator or group name.',
            })
        if kind == 'Deploy' and valid_grid(point) and point[1] <= 3 and str(action.get('direction', '')).upper() == 'UP':
            warnings.append({
                'kind': 'top_row_up_swipe_risk',
                'action': index,
                'name': name,
                'location': point,
                'direction': action.get('direction'),
                'message': ('Deploying with direction Up near the top edge (y <= 3) can drag above y=0 '
                            'and silently cancel deployment; verify screen margin or adjust camera/direction.'),
            })
        if not seen_daemon:
            if kind == 'Deploy' and named_target and name in auto_skill_names and name not in deployed_auto:
                deployed_auto.append(name)
            elif kind == 'SkillUsage' and named_target:
                if action.get('skill_usage') == 1 and name not in deployed_auto:
                    deployed_auto.append(name)
                elif action.get('skill_usage') != 1 and name in deployed_auto:
                    deployed_auto.remove(name)
            elif kind == 'Retreat' and named_target and name in deployed_auto:
                deployed_auto.remove(name)
        if action.get('type', 'Deploy') == 'Deploy' and isinstance(name, str):
            specs = declared_groups.get(name) or declared_opers.get(name)
            if specs and _practice_banner_risk(content['actions'], index, specs):
                warnings.append({'kind': 'practice_top_row_banner', 'action': index, 'name': name,
                                 'location': action['location'],
                                 'message': 'The practice 演习中 banner can cover skill buttons on rows 0–1. '
                                            'Set skill_usage: 0 for unused skills or verify timing against real runs.'})
        if (action.get('type', 'Deploy') in ('Deploy', 'Retreat', 'Skill', 'SkillUsage')
                and isinstance(name, str) and name and name not in declared_groups):
            if groups := group_members.get(name):
                warnings.append({'kind': 'group_member_reference', 'action': index, 'name': name, 'groups': groups,
                                 'message': f'Reference the group ({", ".join(groups)}) instead of its member {name}'})
            elif name not in declared_opers:
                tables = tables or CombatData(game_data)
                if not is_summon(action, tables.characters.get(name)):
                    warnings.append({'kind': 'undeclared_operator', 'action': index, 'name': name,
                                     'message': f'Declare {name} in opers or groups, or correct the action target'})
        named = isinstance(name, str) and bool(name.strip())
        if action.get('type') in ('Skill', 'Retreat') and 'location' not in action and named:
            warnings.append({'kind': 'unlocated_action', 'action': index, 'name': name, 'type': action['type'],
                             'message': f'Add explicit location coordinates to {action["type"]} for {name} '
                                        'to reduce targeting delay and timing jitter'})
        if (action.get('type') == 'Skill' and 'location' in action
                and not (named and (name in declared_opers or name in declared_groups))
                and 'costs' not in action and 'pre_delay' not in action):
            warnings.append({'action': index, 'message': 'Review device charge and skill timing for this location-based Skill'})
        if action.get('cost_changes', 0) >= 90:
            warnings.append({'action': index, 'message': 'Review the DP wait against the 99 DP cap'})
    if not any(action.get('type') == 'SkillDaemon' for action in content['actions']):
        warnings.append({'kind': 'missing_skill_daemon',
                         'message': 'Add SkillDaemon to keep managing skills until battle ends; the executor may exit early'})
    result = {'valid': True, 'stage_id': content['stage_name'], 'requirements': requirements,
              'difficulty': content.get('difficulty'), 'warnings': warnings}
    directory = root(game_data) / 'intel'
    local = directory / f'{content["stage_name"]}.json'
    if intel is not None or local.resolve().is_relative_to(directory.resolve()) and local.is_file():
        result['map_check'] = lint_map(content, intel if intel is not None else local, tables or game_data)
        result['valid'] = result['map_check']['valid']
    return result


class AmbiguousStage(InterventionRequired):
    def __init__(self, code, choices):
        self.candidates = {row['id'] for row in choices}
        super().__init__(f'Ambiguous stage {code}: {choices}; select --activity or --stage-id')


def stage_ids(settings, code, activity=None, stage_id=None, observation=None, difficulty=None, *, maps=None, sandbox=False):
    expected = ''.join(code.split()).upper()
    rows = [m for m in (metadata(settings) if maps is None else maps) if m.get('stageId') and expected in
            (''.join((m.get('code') or '').split()).upper(), ''.join((m.get('name') or '').split()).upper())]
    if observation and observation.get('difficulty') == 'conflict':
        raise InterventionRequired('difficulty_not_verified: the stage header readings disagree')
    # Resolve screen evidence independently of the requested activity and internal ID.
    title = ''.join(''.join((observation or {}).get('stage_text', [])).split())
    named = {m['stageId'] for m in rows if len(name := ''.join((m.get('name') or '').split())) > 1
             and name in title}
    if activity:
        rows = [m for m in rows if m['stageId'] == activity or m['stageId'].startswith(activity + '_')]
    if stage_id:
        rows = [m for m in rows if m['stageId'] == stage_id]
    if not stage_id:
        modes = {m['stageId'].split('_', 1)[0] for m in rows} & {'easy', 'main', 'tough'}
        if len(modes) > 1:
            if sandbox:
                non_easy = [m for m in rows if m['stageId'].split('_', 1)[0] != 'easy']
                if non_easy:
                    rows = non_easy
            else:
                selected = difficulty or (observation or {}).get('difficulty') or 'standard'
                prefix = {'standard': 'main', 'adverse': 'tough'}.get(selected)
                rows = [m for m in rows if m['stageId'].split('_', 1)[0] not in modes
                        or (prefix and m['stageId'].startswith(prefix + '_'))]
    ids = {m['stageId'] for m in rows}
    if not ids:
        raise NotFound(f'Stage {code} is absent from installed MAA map metadata')
    if len(named) == 1:
        if not named <= ids:
            raise InterventionRequired(f'stage_id_not_verified: visible title for {code} identifies {next(iter(named))}, '
                                       'which differs from the selected stage')
        ids = named
    if sandbox:
        families = {re.sub(r'^(?:easy|main|tough)_', '', m['stageId'].split('#', 1)[0])
                    for m in rows if m['stageId'] in ids}
    else:
        families = {(m['stageId'].split('#', 1)[0], m.get('levelId')) for m in rows if m['stageId'] in ids}
    if len(families) > 1:
        choices = [{'id': m['stageId'], 'name': m.get('name')} for m in rows]
        raise AmbiguousStage(code, choices)
    return ids


def verify_stage_id(settings, code, internal, observation=None, **selection):
    sandbox = bool(selection.pop('sandbox', False)) or str(internal).endswith('#s')
    candidates = stage_ids(settings, code, observation=observation, sandbox=sandbox, **selection)
    if internal not in candidates:
        raise ValueError(f'Copilot stage {internal} differs from the selected activity/stage ID for {code}')
    return {'stage_id': internal, 'allowed_stage_ids': sorted(candidates)}


def request(endpoint, params=None):
    url = 'https://prts.maa.plus/copilot/' + endpoint
    if params:
        url += '?' + urlencode(params)
    backoff = iter((.5, 1.5))
    while True:
        try:
            with urlopen(Request(url, headers={'User-Agent': f'Maa-Agent/{__version__}'}), timeout=30) as response:
                payload = response.read()
            break
        except HTTPError:
            raise
        except (OSError, HTTPException):
            # OSError covers TLS, socket timeouts and URLError; HTTPException covers interrupted reads.
            if (delay := next(backoff, None)) is None:
                raise
            time.sleep(delay)
    try:
        result = json.loads(payload)
    except (ValueError, UnicodeError) as error:
        raise UpstreamFormat(f'upstream_format: PRTS response JSON failed: {error}') from error
    if not isinstance(result, dict) or 'status_code' not in result:
        raise UpstreamFormat('upstream_format: PRTS response requires status_code and data')
    if result.get('status_code') == 404:
        raise NotFound('not_found: PRTS item is absent')
    if result.get('status_code') != 200:
        raise ValueError(f'PRTS request failed: {result.get("status_code")}')
    if 'data' not in result:
        raise UpstreamFormat('upstream_format: PRTS response has no data field')
    return result['data']


def search(settings, code, page=1, limit=20, activity=None, stage_id=None, account=None, owned_only=False,
           difficulty='standard', keyword=None, *, include_content=False, maps=None):
    from ..device.state import STAGE_CODE
    if page < 1 or not 1 <= limit <= 100:
        raise ValueError('page requires a positive value; limit uses 1..100')
    parts = re.findall(r'(?<![A-Za-z0-9-])' + STAGE_CODE + r'(?![A-Za-z0-9-])', code.upper())
    if len(parts) == 1 and code.strip().upper() != parts[0]:
        embedded = parts[0]
        keyword = ' '.join(filter(None, (keyword, re.sub(re.escape(embedded), '', code, count=1, flags=re.I).strip())))
        code = embedded
    ids = stage_ids(settings, code, activity=activity, stage_id=stage_id, difficulty=difficulty, maps=maps)
    roster = None
    if account is not None or owned_only:
        from ..accounts.account import account_folder
        key = account or 'current'
        roster = read_json(account_folder(key) / 'roster.json')
        if owned_only and roster.get('scan_complete') is not True:
            raise ValueError('owned-only requires a complete roster scan for the selected account')
    candidates, seen, rejected = [], set(), []
    from .intel import character_index
    from .requirements import assess, index_roster
    characters = character_index() if roster is not None else None
    owned = None
    for internal in sorted(ids):
        params = {'levelKeyword': internal, 'page': page, 'limit': limit}
        if keyword:
            params['document'] = keyword
        result = request('query', params)
        if not isinstance(result, dict) or not isinstance(result.get('data'), list):
            raise UpstreamFormat('upstream_format: PRTS query.data requires an array')
        for row in result['data']:
            try:
                content = decode_content(row)
                if include_content and (type(row.get('id')) is not int or row['id'] < 1):
                    raise UpstreamFormat('Invalid strategy ID')
            except ValueError as error:
                rejected.append({'id': row.get('id') if isinstance(row, dict) else None, 'error': str(error)})
                continue
            if content.get('stage_name') in ids and row['id'] not in seen:
                seen.add(row['id'])
                candidate = {'id': row['id'], 'stage_id': content['stage_name'],
                                   'doc': content.get('doc'), 'opers': content.get('opers', []),
                                   'groups': content.get('groups', []), 'difficulty': content.get('difficulty')}
                if include_content:
                    candidate['content'] = content
                if roster is not None:
                    if owned is None:
                        owned = index_roster(roster)
                    candidate['account'] = assess(content, owned, characters)
                    if owned_only and not candidate['account']['all_owned']:
                        continue
                candidates.append(candidate)
    if rejected and not candidates:
        raise UpstreamFormat(f'upstream_format: PRTS returned unreadable strategies: {rejected}')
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
        specs = list(operator_specs(content))
        if any(not isinstance(o, dict) or not isinstance(o.get('name'), str) or
               not isinstance(o.get('requirements', {}), dict) for o in specs):
            raise ValueError('operator names and requirements need review')
        if any(type(required) is not int for spec in specs for field, required in spec.get('requirements', {}).items()
               if field in ('elite', 'level', 'skill_level', 'module', 'module_level', 'potentiality', 'potential')):
            raise ValueError('training requirements require integer values')
        if any(type(spec.get('skill', 1)) is not int for spec in specs):
            raise ValueError('skill indices require integers')
        return content
    except (KeyError, TypeError, ValueError) as error:
        raise UpstreamFormat(f'upstream_format: invalid Copilot content: {error}') from error


def assess_roster(content, roster, characters=None):
    from .intel import character_index
    from .requirements import assess, index_roster
    characters = character_index() if characters is None else characters
    return assess(content, index_roster(roster), characters)


def check_account(content, key, directory=None):
    from ..accounts.account import account_folder
    from .intel import character_index
    plan = decode_content({'content': validate(content)})
    return assess_roster(plan, read_json(account_folder(key) / 'roster.json'), character_index(directory))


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


def adapt(path, output, replacements=(), actions=None, difficulty=None, relax=False, note=None, *,
          patches=(), keep_settings=False):
    from .edits import patch_actions, replace_operator

    if Path(path).resolve() == Path(output).resolve():
        raise ValueError('Choose a separate output path to preserve the source strategy')
    if (keep_settings and relax) or (patches and actions is not None):
        raise ValueError('Conflicting operator or action editing options')
    content = validate(read_json(path))
    changes = [replace_operator(operator_specs(content), content['actions'], value,
                                keep=keep_settings, relax=relax) for value in replacements]
    if actions is not None:
        content['actions'] = actions
        changes.append({'actions': 'replaced'})
    changes.extend(patch_actions(content['actions'], patches))
    if difficulty is not None:
        changes.append({'difficulty': [content.get('difficulty'), difficulty]})
        content['difficulty'] = difficulty
    if relax:
        requirements = []
        for operator in operator_specs(content):
            if 'requirements' in operator:
                requirements.append({'name': operator.get('name'), 'requirements': operator.pop('requirements')})
        changes.append({'relaxed_requirements': requirements})
    content = validate(content)
    content.setdefault('maa_agent_adaptations', []).append({'source_file': str(Path(path).resolve()),
                                                           'changes': changes, 'note': note})
    checked = lint(content)
    write_json(Path(output), content)
    return {'file': str(Path(output).resolve()), 'changes': changes, **checked}


def strip(path, output, note=None):
    if Path(path).resolve() == Path(output).resolve() or Path(output).exists():
        raise ValueError('Choose a new output path for the stripped strategy')
    return adapt(path, output, relax=True, note=note or 'Author training requirements removed for deliberate practice evaluation')
