"""Bound large terminal replies without mutating the full records."""
import json
from collections import Counter

from .. import config
from ..contracts import SearchSummary, StageSummary


def _text(value, length=96):
    if not isinstance(value, str):
        return None
    return value if len(value) <= length else value[:length - 1] + '…'


def _fields(row, names):
    return {key: _text(row[key]) if isinstance(row[key], str) else row[key]
            for key in names if key in row and type(row[key]) in (int, bool, float, str, type(None))}


def _preview(rows, render, budget=22 * 1024):
    """Budget whole JSON values so multibyte names and escaped text stay valid."""
    items = []
    for row in rows:
        short = render(row)
        budget -= len(json.dumps(short, ensure_ascii=False).encode('utf-8')) + 2
        if budget < 0:
            break
        items.append(short)
    return items


def _enemy(row):
    facts = _fields(row['database'], ('name', 'description', 'levelType', 'lifePointReduce', 'notCountInTotal'))
    return {**_fields(row, ('id', 'level')), **facts, 'has_overrides': bool(row.get('level_overrides'))}


def stage_summary(record) -> StageSummary:
    tiles = record['tiles']
    positions = {1: 'ground', 'MELEE': 'ground', 2: 'high_ground', 'RANGED': 'high_ground',
                 3: 'both', 'ALL': 'both'}
    counts = Counter(positions.get(cell.get('buildableType'), 'other') for cell in tiles['cells'])
    enemies = _preview(record['enemies'], _enemy, 12 * 1024)
    runes = record.get('runes') or []
    keys = [_text(r.get('key'), 48) for r in runes if isinstance(r, dict) and isinstance(r.get('key'), str)]
    presets = record.get('predefines') or {}
    groups = {str(k)[:48]: len(v) for k, v in list(presets.items())[:12] if isinstance(v, list)} if isinstance(presets, dict) else {}
    return {'file': record['file'], 'stage': _fields(record['stage'], ('stageId', 'code', 'name', 'levelId', 'apCost')),
            'tiles': {'width': tiles['width'], 'height': tiles['height'],
                      'deployable': {key: counts[key] for key in ('ground', 'high_ground', 'both', 'other')}},
            'route_count': len(record['routes']), 'unavailable_route_count': len(record['unavailable_routes']),
            'wave_count': len(record.get('waves') or []), 'enemy_count': len(record['enemies']), 'enemies': enemies,
            'mechanics': {'runes': keys[:12], 'rune_count': len(runes), 'predefined_groups': groups},
            'truncated': len(enemies) < len(record['enemies']) or len(keys) > 12 or len(presets) > 12}


def _candidate(row):
    out = _fields(row, ('id', 'stage_id', 'difficulty'))
    doc = row.get('doc')
    if isinstance(doc, dict):
        out['doc'] = _fields(doc, ('title', 'details'))
    else:
        out['doc'] = _text(doc)
    out['doc_truncated'] = doc != out['doc']
    out['operator_count'] = len(row['opers'])
    out['group_count'] = len(row['groups'])
    if 'account' in row:
        account = row['account']
        decision = _fields(account, ('band', 'all_owned', 'gap_count', 'unknown_count', 'meets_requirements',
                                     'support_candidate', 'support_requires_authorization'))
        missing, needed = account['missing'], account['inspection_needed']
        decision.update(missing=[_text(name, 32) for name in missing[:6]], missing_count=len(missing),
                        inspection_needed=[{'name': _text(item['name'], 32), 'fields': item['fields']}
                                           for item in needed[:3]], inspection_count=len(needed))
        out['account'] = decision
    return out


def search_summary(record) -> SearchSummary:
    # Use one replaceable file, independent of the user's saved strategy copies.
    path = config.RUNTIME / 'last-copilot-search.json'
    file, failure = None, None
    try:
        config.write_json(path, record)
        file = str(path)
    except OSError as error:
        failure = _text(str(error))
    rows, rejected = record['candidates'], record['rejected']
    preview = _preview(rows, _candidate)
    problems = _preview(rejected, lambda row: _fields(row, ('id', 'error')), 2048)
    summary: SearchSummary = {'file': file, 'candidates': preview, 'candidate_count': len(rows),
                              'rejected': problems, 'rejected_count': len(rejected),
                              'truncated': len(preview) < len(rows) or len(problems) < len(rejected)}
    if 'stage' in record:
        summary['stage'] = _text(record['stage'])
    if 'keyword' in record:
        summary['keyword'] = _text(record['keyword'])
    if 'page' in record:
        summary['page'] = record['page']
    if file is None:
        summary.update(cache_error=failure, next='retry_with_full')
    return summary


def inspection_summary(result):
    """Keep progress and whole jobs. Dry runs stay completely write-free."""
    out = {**result, 'truncated': False}
    for key in ('pending', 'inspected', 'deferred'):
        rows = result[key]
        out[key] = _preview(rows, lambda row: row, 6000)
        out[key + '_count'] = len(rows)
        out['truncated'] |= len(rows) > len(out[key])
    return out


def _match_candidate(candidate):
    out = {'file': candidate['file'], 'source_index': candidate['source_index'],
           'operators': candidate['operators'], 'band': candidate['account']['band'],
           'practice_blockers': candidate['practice_blockers'],
           'map_checked': 'map_check' in candidate['checks'], 'replacements': candidate['replacements']}
    for extra in ('recommended_borrow', 'low_training_warnings', 'group_expansions', 'training_score'):
        if candidate.get(extra):
            out[extra] = candidate[extra]
    return out


def match_summary(result):
    candidates = _preview(result['candidates'], _match_candidate, 12000)
    missing = _preview(result['inspection_needed'], lambda row: row, 3200)
    issues = Counter()
    for source in result['sources']:
        for slot in source['slots']:
            if slot['reason'] != 'author':
                issues[slot['reason']] += 1
        if 'failed_checks' in source:
            issues['validation_failed'] += 1
        if source['account']['assignment_conflicts']:
            issues['assignment_conflict'] += 1
    out = {key: result[key] for key in ('stage', 'account', 'difficulty', 'report_file', 'status', 'field_notes',
                                       'avoid_operators', 'borrow_recommendations',
                                       'executor', 'game_result', 'error_code', 'run_id', 'next') if key in result}
    out.update(source_count=len(result['sources']), rejected_count=len(result['rejected']),
               candidates=candidates, candidate_count=len(result['candidates']),
               inspection_needed=missing, inspection_needed_count=len(result['inspection_needed']),
               issues=dict(issues), truncated=(len(missing) < len(result['inspection_needed'])
                                               or len(candidates) < len(result['candidates'])))
    if result.get('error'):
        out['error'] = _text(result['error'], 300)
    if 'practice' in result:
        out['practice'] = result['practice']
    if 'inspection' in result:
        brief = inspection_summary(result['inspection'])
        out['inspection'] = _fields(brief, ('run_id', 'status', 'executor', 'inspected_count', 'pending_count', 'deferred_count'))
    return out
