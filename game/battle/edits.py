"""Small, auditable changes to an in-memory strategy before validation."""

import json
import re

_MAX_INT = 2**31 - 1
_TIMING = {'pre_delay', 'post_delay', 'costs', 'kills'}
_DIRECTIONS = {'left': 'Left', 'right': 'Right', 'up': 'Up', 'down': 'Down', 'none': 'None',
               '左': 'Left', '右': 'Right', '上': 'Up', '下': 'Down', '无': 'None'}


def replace_operator(specs, actions, value, *, keep, relax):
    matched = re.fullmatch(r'([^=]+)=([^=:]+)(?::([123]))?', value)
    if not matched:
        raise ValueError('Operator replacements use OLD=NEW or OLD=NEW:1..3')
    old, new, slot = matched.groups()
    old, new = old.strip(), new.strip()
    if not old or not new:
        raise ValueError('Both operator names are required')
    definitions = [row for row in specs if row.get('name') == old]
    uses = [row for row in actions if row.get('name') == old]
    if not definitions and not uses:
        raise ValueError(f'Replacement source {old} is absent from this copilot; output stays unwritten')
    if slot and not definitions:
        raise ValueError('Choosing a skill requires an operator definition')
    change = {'replace': [old, new], 'hits': len(definitions) + len(uses)}
    previous = []
    for row in definitions:
        saved = {}
        if old != new and not keep:
            # A global relaxation is recorded separately after all replacements.
            if not relax and 'requirements' in row:
                saved['requirements'] = row.pop('requirements')
            if 'skill' in row:
                saved['skill'] = row.pop('skill')
        if slot:
            if 'skill' in row:
                saved['skill'] = row['skill']
            row['skill'] = int(slot)
        if saved:
            previous.append(saved)
    for row in definitions + uses:
        row['name'] = new
    if slot:
        change['skill'] = int(slot)
    if previous:
        change['previous'] = previous
    return change


def _field_value(kind, field, raw):
    if field in _TIMING and re.fullmatch(r'[0-9]{1,10}', raw) and int(raw) <= _MAX_INT:
        return int(raw)
    if field == 'direction' and kind == 'Deploy' and raw.lower() in _DIRECTIONS:
        return _DIRECTIONS[raw.lower()]
    if field == 'location' and kind in ('Deploy', 'Skill', 'Retreat', 'BulletTime'):
        point = json.loads(raw)
        if isinstance(point, list) and len(point) == 2 and all(type(n) is int and 0 <= n <= _MAX_INT for n in point):
            return point
    raise ValueError(f'Invalid action patch for {kind}.{field}')


def patch_actions(actions, patches):
    """Edit one-based actions in order, rejecting ambiguous duplicate assignments."""
    changed = set()
    for patch in patches:
        matched = re.fullmatch(r'([1-9][0-9]*)\.([a-z_]+)=(.+)', patch)
        if not matched:
            raise ValueError('Action patches use N.FIELD=VALUE. Actions start at 1')
        number, field, raw = matched.groups()
        number = int(number)
        if number > len(actions) or (number, field) in changed:
            raise ValueError(f'Action {number}.{field} is out of range or patched twice')
        changed.add((number, field))
        action = actions[number - 1]
        value = _field_value(action.get('type', 'Deploy'), field, raw.strip())
        before = action.get(field)
        action[field] = value
        yield {'action': number, 'field': field, 'before': before, 'after': value}
