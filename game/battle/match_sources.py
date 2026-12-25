"""Resolve strategy inputs once. No game connection or account uploads."""
import re
from http.client import HTTPException

from .. import config
from ..errors import InterventionRequired
from . import copilot, intel


def _maps(directory):
    stages = intel.table('stage_table', directory, False).get('stages', {})
    return [{**row, 'stageId': key} for key, row in stages.items()] or None


def _local_ids(stage, maps, selection):
    if maps:
        return copilot.stage_ids(None, stage, maps=maps, **selection)
    explicit = selection['stage_id']
    if explicit:
        if selection['activity'] and not explicit.startswith(selection['activity'] + '_'):
            raise ValueError('The selected stage ID is outside the activity')
        return {explicit}
    # No index is required to compare a local file with its internal stage ID.
    # Conventional main story numbers are only hints. Practice verifies the installed index again.
    ids = {stage}
    numbers = re.fullmatch(r'(\d{1,2})-(\d{1,2})', stage)
    if numbers and not selection['activity']:
        prefix = 'tough' if selection['difficulty'] == 'adverse' else 'main'
        ids.add(f'{prefix}_{int(numbers[1]):02}-{int(numbers[2]):02}')
    hard = re.fullmatch(r'H(\d{1,2})-(\d{1,2})', stage.strip().upper())
    if hard and not selection['activity']:
        ids.add(f'main_{int(hard[1]):02}-{int(hard[2]):02}#f#')
    return ids


def _validate_slots(doc):
    slots = [*doc.get('opers', []), *doc.get('groups', [])]
    if not slots or len(slots) > 64:
        raise ValueError('Expected 1..64 operator or group slots')
    if any(not isinstance(slot.get('name'), str) or not slot['name'].strip() for slot in slots):
        raise ValueError('Each position needs a name')
    if len({slot['name'] for slot in slots}) != len(slots):
        raise ValueError('Duplicate operator or group name')
    if any(not group.get('opers') for group in doc.get('groups', [])):
        raise ValueError('Empty operator group')
    for spec in copilot.operator_specs(doc):
        if not spec['name'].strip() or spec.get('skill', 0) not in range(4):
            raise ValueError('Invalid operator or skill')
        if type(spec.get('skill_usage', 0)) is not int or spec.get('skill_usage', 0) not in range(4):
            raise ValueError('Invalid skill usage')


def _validate(document):
    doc = copilot.decode_content({'content': copilot.validate(document)})
    _validate_slots(doc)
    for action in doc['actions']:
        if not isinstance(action.get('name', ''), str) or not isinstance(action.get('direction', ''), str):
            raise ValueError('Action names and directions must be strings')
        if 'location' in action and not copilot.valid_grid(action['location']):
            raise ValueError('Invalid deployment grid')
        for key in ('pre_delay', 'post_delay', 'kills', 'costs', 'cost_changes', 'cooling', 'timeout'):
            if key in action and type(action[key]) is not int:
                raise ValueError(f'Invalid timing constraint: {key}')
    return doc


def collect(stage, files, directory, map_data, page, limit, keyword, **selection):
    if not stage.strip() or not (1 <= limit <= 100) or page < 1:
        raise ValueError('Expected a stage, a positive page and a limit of 1..100')
    rejected = []
    if files:
        if keyword or page != 1:
            raise ValueError('Search filters require PRTS')
        if len(files) > 100:
            raise ValueError('At most 100 local strategies per match')
        maps = _maps(directory)
        if not maps and map_data and map_data['stage'].get('code'):
            maps = [map_data['stage']]
        allowed = _local_ids(stage, maps, selection)
        inputs = [({'file': str(path.resolve())}, config.read_json(path), allowed) for path in files]
    else:
        result = copilot.search(None, stage, page, limit, keyword=keyword, **selection,
                                include_content=True, maps=_maps(directory))
        # Search decodes summaries, filters stage IDs and deduplicates strategies.
        # Substitution depends on deployment and skill actions, so load each valid ID at most once.
        inputs = [({'id': row['id']}, row['content'], {row['stage_id']}) for row in result['candidates'][:limit]]
        rejected.extend(result['rejected'])
    accepted = []
    for source, content, stage_ids in inputs:
        try:
            if map_data:
                stage_ids = stage_ids & {map_data['stage']['stageId']}
            if 'id' in source and 'actions' not in content:
                if content['stage_name'] not in stage_ids:
                    raise ValueError('stage_mismatch')
                _validate_slots(content)
                content = copilot.decode_content(copilot.request(f"get/{source['id']}"))
            doc = _validate(content)
            if doc['stage_name'] not in stage_ids:
                raise ValueError('stage_mismatch')
            accepted.append((source, doc))
        except (ValueError, TypeError, KeyError, OSError, HTTPException) as error:
            rejected.append({**source, 'error': str(error)})
    return accepted, rejected


def verify_roster(roster):
    names = [op['name'] for op in roster['operators']]
    if len(set(names)) != len(names) or any(op.get('own', True) is not True for op in roster['operators']):
        raise InterventionRequired('identity_not_verified: sync a unique roster for this account')
