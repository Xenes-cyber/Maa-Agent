"""Explicitly fetched game data, stage facts and conservative static checks."""
import hashlib
import json
import re
from datetime import UTC, datetime
from functools import cached_property
from pathlib import Path
from urllib.request import urlopen

from ..config import DATA, option, project_path, write_bytes, write_json
from ..config import read_json as read
from ..errors import ConfigurationError, InterventionRequired, NotFound, UpstreamFormat
from ..operations.downloads import fetch_bytes, public_url

BASE = 'https://raw.githubusercontent.com/Kengxxiao/ArknightsGameData/master/zh_CN/gamedata/'
TABLES = {name: f'excel/{name}.json' for name in
          ('character_table', 'range_table', 'skill_table', 'stage_table', 'zone_table')}
TABLES['enemy_database'] = 'levels/enemydata/enemy_database.json'
TRAINING_TABLES = ('item_table', 'building_data', 'gamedata_const', 'uniequip_table')
TABLES.update({name: f'excel/{name}.json' for name in TRAINING_TABLES})


def root(directory=None):
    return project_path(directory or option('MAA_AGENT_GAME_DATA_DIR', DATA / 'game-data'))


def table(name, directory=None, required=True):
    folder = root(directory)
    for path in (folder / TABLES[name], folder / f'{name}.json'):
        if path.is_file():
            value = read(path)
            if not isinstance(value, dict):
                raise UpstreamFormat(f'upstream_format: {path} requires a JSON object')
            return value
    if required:
        raise ConfigurationError(f'game_data_missing: run intel sync or set MAA_AGENT_GAME_DATA_DIR; table={name}')
    return {}


class CombatData:
    """One lazy snapshot per match, shared by roster, skill and tile checks."""

    def __init__(self, directory=None):
        self.directory = directory

    @cached_property
    def characters(self):
        return character_index(self.directory)

    @cached_property
    def ranges(self):
        return table('range_table', self.directory, False)

    @cached_property
    def skills(self):
        return table('skill_table', self.directory, False)


def _digest(path):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def _cached(target, metadata, url):
    try:
        info = read(metadata)
        if (isinstance(info, dict) and info.get('url') == url
                and info.get('sha256') == _digest(target)):
            return info
    except (OSError, ValueError):
        pass
    return {}


def download(relative, target, *, resume=False, report=None):
    url = public_url(BASE + relative)
    metadata = target.with_suffix(target.suffix + '.http.json')
    cache = _cached(target, metadata, url)
    etag = cache.get('etag')
    if not isinstance(etag, str) or not re.fullmatch(r'(?:W/)?"[!-~]{0,512}"', etag):
        etag = None
    if resume and cache:
        data, method = None, 'resumed'
    else:
        data, etag = fetch_bytes(url, urlopen, etag=etag)
        method = 'not_modified' if data is None else 'downloaded'
    if report is not None:
        report.update(retrieval=method, source=url)
    if data is None:
        data = target.read_bytes()
        if hashlib.sha256(data).hexdigest() != cache['sha256']:
            raise UpstreamFormat('upstream_format: cached table changed during synchronization, retry sync')
    try:
        value = json.loads(data.decode('utf-8-sig'))
    except (ValueError, UnicodeError) as error:
        raise UpstreamFormat(f'upstream_format: game table JSON failed: {relative}: {error}') from error
    if not isinstance(value, dict):
        raise UpstreamFormat(f'upstream_format: game table {relative} requires a JSON object')
    if method == 'downloaded':
        # Bind the validator to our verified bytes, even if another writer
        # replaces the table before the independent metadata write completes.
        digest = hashlib.sha256(data).hexdigest()
        write_bytes(target, data)
        write_json(metadata, {'url': url, 'sha256': digest, 'etag': etag})
    return value


def sync(source=None, directory=None, *, resume=False):
    if source and resume:
        raise ValueError('--resume applies to remote sync only')
    target = root(directory)
    rows, skipped = [], []
    if source:
        source = Path(source).expanduser().resolve()
        nested = source / 'zh_CN/gamedata'
        source = nested if nested.is_dir() else source
    for name, relative in TABLES.items():
        path = target / relative
        report = {}
        if source:
            candidate = source / relative
            candidate = candidate if candidate.is_file() else source / f'{name}.json'
            if name in TRAINING_TABLES and not candidate.is_file():
                skipped.append(name)
                continue  # Older offline stage bundles do not contain training tables.
            value = read(candidate)
            if not isinstance(value, dict):
                raise UpstreamFormat(f'upstream_format: {candidate} requires a JSON object')
            write_json(path, value)
            report.update(source=str(candidate), retrieval='local')
        else:
            value = download(relative, path, resume=resume, report=report)
        rows.append({'table': name, **report, 'path': str(path), 'entries': len(value)})
    result = {'fetched_at': datetime.now(UTC).isoformat(), 'tables': rows,
              'rights': 'Game data and assets remain with their respective rights holders'}
    if skipped:
        result['skipped_tables'] = skipped
    write_json(target / 'sources.json', result)
    return result


def character_index(directory=None):
    # For example, the stage trap named 阿米娅 must never hide the recruitable operator.
    result = {}
    for key, char in table('character_table', directory, False).items():
        if not isinstance(char, dict) or not char.get('name'):
            continue
        entry = {**char, 'id': key}
        previous = result.get(char['name'])
        if previous is None or _character_rank(entry) < _character_rank(previous):
            result[char['name']] = entry
    return result


def _character_rank(char):
    return system_entity(char), bool(char.get('isNotObtainable')), char['id']


def system_entity(char):
    return bool(char and (char.get('profession') in ('TOKEN', 'TRAP') or
                         char.get('id', '').startswith(('token_', 'trap_'))))


def stage(code, *, activity=None, stage_id=None, directory=None, refresh=False):
    rows = table('stage_table', directory).get('stages')
    if not isinstance(rows, dict):
        raise UpstreamFormat('upstream_format: stage_table.stages requires an object')
    found = [dict(value, stageId=key) for key, value in rows.items()
             if (value.get('code') or '').upper() == code.upper() or key == code]
    if activity:
        found = [s for s in found if s['stageId'].startswith(activity + '_') or s.get('zoneId', '').startswith(activity + '_')]
    if stage_id:
        found = [s for s in found if s['stageId'] == stage_id]
    if not found:
        raise NotFound(f'Stage {code} is absent from the selected game data')
    if len(found) > 1:
        raise InterventionRequired(f'stage_selection: select one --stage-id; candidates={[(s["stageId"], s.get("name")) for s in found]}')
    selected = found[0]
    if not re.fullmatch(r'[A-Za-z0-9_#-]+', selected['stageId']):
        raise UpstreamFormat('upstream_format: stageId requires a game stage identifier')
    level_id = selected.get('levelId')
    if not isinstance(level_id, str) or any(part in ('.', '..') for part in level_id.replace('\\', '/').split('/')) or level_id.startswith(('/', '\\')):
        raise UpstreamFormat('upstream_format: stage levelId requires a relative game-data path')
    relative = 'levels/' + level_id.lower() + '.json'
    path = root(directory) / relative
    level = download(relative, path) if refresh or not path.is_file() else read(path)
    result = build_stage(selected, level, directory)
    output = root(directory) / 'intel' / f'{selected["stageId"]}.json'
    write_json(output, result)
    return {'file': str(output), **result}


def _value(value):
    if isinstance(value, dict) and 'm_value' in value:
        return value['m_value'] if value.get('m_defined') else None
    return value


def build_stage(selected, level, directory=None):
    grid, tiles = level['mapData']['map'], level['mapData']['tiles']
    height, width = len(grid), len(grid[0])
    cells = [{'x': x, 'y': y, **tiles[index]} for y, row in enumerate(grid) for x, index in enumerate(row)]
    routes, unavailable = [], []
    for index, route in enumerate(level.get('routes') or []):
        if route is None:
            unavailable.append({'index': index, 'reason': 'null_route'})
            continue
        if not route.get('startPosition') or not route.get('endPosition'):
            unavailable.append({'index': index, 'reason': 'endpoint_unavailable', 'route': route})
            continue
        def point(value):
            return [value['col'], height - 1 - value['row']]
        routes.append({'index': index, 'motion_mode': route.get('motionMode'),
                       'start': point(route['startPosition']), 'end': point(route['endPosition']),
                       'checkpoints': [point(c['position']) for c in (route.get('checkpoints') or [])
                                        if c and c.get('type') == 'MOVE' and c.get('position')],
                       'checkpoints_are_full_path': False})
    enemy_db = table('enemy_database', directory, False)
    enemy_rows = enemy_db.get('enemies', [])
    by_id = {row['Key']: row['Value'] for row in enemy_rows} if isinstance(enemy_rows, list) else enemy_rows
    enemies = []
    for ref in level.get('enemyDbRefs', []):
        variants = by_id.get(ref['id'], [])
        facts = {}
        for variant in variants:
            if variant.get('level', 0) <= ref.get('level', 0):
                data = variant.get('enemyData', {})
                for key in ('name', 'description', 'levelType', 'lifePointReduce', 'notCountInTotal'):
                    value = _value(data.get(key))
                    if value is not None:
                        facts[key] = value
                facts.setdefault('attributes', {}).update({k: _value(v) for k, v in data.get('attributes', {}).items()
                                                          if _value(v) is not None})
        enemies.append({'id': ref['id'], 'level': ref.get('level'), 'database': facts,
                        'level_overrides': ref.get('overwrittenData'), 'source_reference': ref})
    return {'stage': selected, 'coordinate_system': 'MAA: x right, y down; origin top-left',
            'tiles': {'width': width, 'height': height, 'cells': cells}, 'routes': routes,
            'unavailable_routes': unavailable,
            'waves': level.get('waves', []), 'enemies': enemies, 'options': level.get('options', {}),
            'runes': level.get('runes', []), 'predefines': level.get('predefines', {}),
            'enemyDbRefs': level.get('enemyDbRefs', []),
            'source': BASE + 'levels/' + selected['levelId'].lower() + '.json'}


def _rotate(x, y, direction):
    return {'RIGHT': (x, y), 'DOWN': (-y, x), 'LEFT': (-x, -y), 'UP': (y, -x)}[direction]


def range_cells(definition, location, direction):
    """Convert a resource grid into map coordinates (x right, y down)."""
    offsets = (_rotate(point['col'], -point['row'], direction) for point in definition['grids'])
    return {(location[0] + dx, location[1] + dy) for dx, dy in offsets}


def lint_map(document, intel, directory=None):
    if isinstance(intel, (str, Path)):
        intel = read(intel)
    stage_id = intel['stage']['stageId']
    errors, warnings, rows = [], [], []
    if intel.get('unavailable_routes'):
        warnings.append({'kind': 'routes_incomplete', 'routes': intel['unavailable_routes'],
                         'basis': 'Static coverage uses only routes with known endpoints'})
    if document['stage_name'] != stage_id:
        errors.append({'kind': 'stage_mismatch', 'expected': stage_id, 'actual': document['stage_name']})
    tables = directory if isinstance(directory, CombatData) else CombatData(directory)
    characters, ranges, skills = tables.characters, tables.ranges, tables.skills
    cells = {(c['x'], c['y']): c for c in intel['tiles']['cells']}
    groups = {g['name']: (g.get('opers') or []) for g in (document.get('groups') or [])}
    specs = {s['name']: s for s in (document.get('opers') or [])}
    checkpoints = {tuple(point) for route in intel.get('routes', []) for point in
                   [route['start'], *route.get('checkpoints', []), route['end']]}
    for index, action in enumerate(document['actions']):
        if action.get('type', 'Deploy') != 'Deploy' or 'location' not in action:
            continue
        location = action['location']
        if not isinstance(location, list) or len(location) != 2 or any(type(n) is not int for n in location):
            errors.append({'action': index, 'kind': 'invalid_grid_location', 'location': location})
            continue
        candidates = groups.get(action.get('name'), [specs.get(action.get('name'), {'name': action.get('name')})])
        tile = cells.get(tuple(location))
        row = {'action': index, 'location': location, 'tile': tile, 'operators': []}
        if tile is None:
            errors.append({'action': index, 'kind': 'grid_out_of_bounds', 'location': location})
            rows.append(row)
            continue
        build = tile.get('buildableType')
        accepted = {1: {'MELEE'}, 2: {'RANGED'}, 3: {'MELEE', 'RANGED'},
                    'MELEE': {'MELEE'}, 'RANGED': {'RANGED'}, 'ALL': {'MELEE', 'RANGED'}}.get(build, set())
        valid_positions, unknown_positions = [], []
        for spec in candidates:
            name = spec.get('name')
            char = characters.get(name)
            if not char or system_entity(char):
                unknown_positions.append(name)
                row['operators'].append({'name': name, 'position_status': 'system_entity' if char else 'unknown'})
                continue
            position = char.get('position')
            valid_positions.append(position in accepted)
            entry = {'name': name, 'position': position, 'tile_compatible': position in accepted}
            range_ids = {phase['rangeId'] for phase in char.get('phases', []) if phase.get('rangeId')}
            skill_index = spec.get('skill', 1) - 1
            if 0 <= skill_index < len(char.get('skills') or []):
                skill = skills.get(char['skills'][skill_index]['skillId'], {})
                range_ids.update(level['rangeId'] for level in skill.get('levels', []) if level.get('rangeId'))
            direction = (action.get('direction') or 'Right').upper()
            if direction not in ('RIGHT', 'DOWN', 'LEFT', 'UP', 'NONE'):
                errors.append({'action': index, 'kind': 'invalid_direction', 'actual': direction})
            elif direction != 'NONE':
                coverage = []
                for range_id in sorted(range_ids):
                    if range_id not in ranges:
                        continue
                    area = range_cells(ranges[range_id], location, direction)
                    coverage.append({'range_id': range_id, 'cells': sorted(area),
                                     'route_checkpoint_hits': len(area & checkpoints)})
                entry['possible_ranges'] = coverage
                if coverage and checkpoints and all(c['route_checkpoint_hits'] == 0 for c in coverage):
                    warnings.append({'action': index, 'operator': name, 'kind': 'range_review',
                                     'basis': 'Base/selected-skill ranges miss known route checkpoints; routes, talents and timing require practice evidence'})
            row['operators'].append(entry)
        if valid_positions and not any(valid_positions) and not unknown_positions:
            errors.append({'action': index, 'kind': 'tile_position_mismatch', 'operators': [s.get('name') for s in candidates], 'buildableType': build})
        elif unknown_positions:
            warnings.append({'action': index, 'kind': 'position_unchecked', 'operators': unknown_positions})
        elif valid_positions and not all(valid_positions):
            warnings.append({'action': index, 'kind': 'group_position_depends_on_selection'})
        rows.append(row)
    return {'valid': not errors, 'stage_id': stage_id, 'errors': errors, 'warnings': warnings,
            'deployments': rows, 'range_scope': 'Possible phase and selected-skill ranges; checkpoint coverage is advisory'}
