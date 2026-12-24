"""Account-first strategy matching. This module never starts a battle."""
import json
from copy import deepcopy
from uuid import uuid4

from .. import config
from ..accounts.account import checked_roster
from . import copilot, intel, match_sources, requirements, substitution
from .assignment import alternatives, short_positions
from .hard_stages import field_notes
from .practice import blockers, practice_only


def _slots(document, report):
    for spec, checked in zip(document.get('opers', []), report['operators'], strict=True):
        yield spec['name'], [(spec, checked)]
    for group, checked in zip(document.get('groups', []), report['groups'], strict=True):
        yield group['name'], list(zip(group['opers'], checked['alternatives'], strict=True))


def _author_options(choices):
    return [{'name': spec['name'], 'spec': spec, 'unchecked': not checked['requirements_checked']}
            for spec, checked in choices if (checked['owned'] or checked['summon']) and not checked['differences']]


def _choose(document, report, owned, data, complete, top):
    original = list(_slots(document, report))
    rows = [_author_options(choices) for _, choices in original]
    short = short_positions(rows, substitution.rank)
    slots = []
    for index, (name, choices) in enumerate(original):
        reason = 'author'
        substitutes = []
        gaps = [(spec, op) for spec, op in choices if not op['summon'] and (not op['owned'] or op['differences'])]
        if index in short and gaps:
            reason = substitution.reason(gaps, complete)
            if reason in ('missing', 'below_requirement'):
                substitutes = substitution.evaluate(document, name, gaps, owned, data,
                                                    excluded={spec['name'] for spec, _ in choices})
                rows[index].extend(op for op in substitutes if op['status'] == 'candidate')
        slots.append({'name': name, 'authors': [s['name'] for s, _ in choices],
                      'reason': reason, 'substitutes': substitutes})
    return slots, alternatives(rows, substitution.rank, top)


def _copy(document, selected):
    copy = deepcopy(document)
    fixed = len(copy.get('opers', []))
    renamed = {}
    for i, choice in enumerate(selected[:fixed]):
        if 'replaces' in choice:
            renamed[choice['replaces']] = choice['name']
            copy['opers'][i] = deepcopy(choice['spec'])
    for action in copy['actions']:
        if action.get('name') in renamed:
            action['name'] = renamed[action['name']]
    for group, choice in zip(copy.get('groups', []), selected[fixed:], strict=True):
        group['opers'] = [deepcopy(choice['spec'])]
    return copy


def _evaluate(inputs, roster, data, map_data, top):
    owned = requirements.index_roster(roster)
    characters = data.characters
    sources, candidates, missing = [], [], {}
    for index, (source, document) in enumerate(inputs):
        account = requirements.assess(document, owned, characters)
        slots, variants = _choose(document, account, owned, data, roster.get('scan_complete') is True, top)
        info = {**source, 'stage_id': document['stage_name'], 'account': account, 'slots': slots}
        sources.append(info)
        for item in account['inspection_needed']:
            missing.setdefault(item['name'], set()).update(item['fields'])
        for slot in slots:
            if any(op['status'] == 'candidate' for op in slot['substitutes']):
                continue
            for op in slot['substitutes']:
                if op['reasons'] == ['training_unknown'] and op['inspection_fields']:
                    missing.setdefault(op['name'], set()).update(op['inspection_fields'])
        for selected in variants:
            copy = _copy(document, selected)
            checks = copilot.lint(copy, intel=map_data, game_data=data.directory, tables=data)
            verified = requirements.assess(copy, owned, characters)
            if not checks['valid'] or not verified['all_owned'] or verified['gap_count'] or verified['inspection_needed']:
                info['failed_checks'] = checks
                continue
            replacements = [{'from': op['replaces'], 'to': op['name'], 'skill': op['spec']['skill'],
                             'slot': slot['name'], 'reason': op['reason'], 'warnings': op['warnings']}
                            for slot, op in zip(slots, selected, strict=True) if 'replaces' in op]
            candidates.append(({'source_index': index, 'account': verified, 'checks': checks,
                                'operators': [op['name'] for op in selected], 'replacements': replacements,
                                'score_penalty': sum(op.get('score_penalty', 0) for op in selected)}, copy))
    candidates.sort(key=lambda item: (len(item[0]['replacements']), item[0]['account']['unknown_count'],
                                      item[0]['score_penalty']))
    return sources, candidates, missing


def _distinct(candidates):
    # Identical action plans with different PRTS notes must not consume another practice ticket.
    seen = set()
    for candidate, document in candidates:
        key = json.dumps({field: document.get(field) or [] for field in ('stage_name', 'opers', 'groups', 'actions')},
                         sort_keys=True, ensure_ascii=False)
        if key not in seen:
            seen.add(key)
            yield candidate, document


def match(stage, account='current', *, files=None, directory=None, output=None, map_file=None,
          top=3, page=1, limit=20, keyword=None, activity=None, stage_id=None, difficulty='standard',
          inspect=False, inspect_limit=5, practice=False, attempts=None, timeout=2400, skip_story=False):
    if skip_story and not practice:
        raise ValueError('--skip-story requires --practice')
    if attempts is not None and (not practice or not 1 <= attempts <= 3):
        raise ValueError('Use --practice --attempts 1..3')
    if timeout <= 0 or inspect and practice:
        raise ValueError('Use a positive timeout and choose inspection or practice separately')
    if not 1 <= top <= 5:
        raise ValueError('Choose --top from 1 to 5')
    if inspect_limit < 1:
        raise ValueError('Inspection limit must be positive')
    roster = checked_roster(account)
    match_sources.verify_roster(roster)
    map_data = config.read_json(map_file) if map_file else None
    inputs, rejected = match_sources.collect(stage, files, directory, map_data, page, limit, keyword,
                                             activity=activity, stage_id=stage_id, difficulty=difficulty)
    data = intel.CombatData(directory)
    sources, candidates, missing = _evaluate(inputs, roster, data, map_data, top)
    inspection = None
    if inspect and missing:
        from ..accounts.inspection_batch import inspect_missing
        inspection = inspect_missing(account, directory=directory, requested=missing, limit=inspect_limit)
        roster = checked_roster(account)
        match_sources.verify_roster(roster)
        sources, candidates, missing = _evaluate(inputs, roster, data, map_data, top)
    folder = (output or config.DATA / 'copilots' / 'matches').resolve() / uuid4().hex
    folder.mkdir(parents=True, exist_ok=False)
    saved, documents = [], []
    for number, (candidate, document) in enumerate(_distinct(candidates), 1):
        if number > top:
            break
        file = folder / f'candidate-{number}.json'
        config.write_json(file, document)
        documents.append(document)
        saved.append({**candidate, 'file': str(file), 'practice_blockers': blockers(document, roster)})
    report = {'stage': stage, 'account': account, 'difficulty': difficulty, 'sources': sources, 'rejected': rejected,
              'inspection_needed': [{'name': name, 'fields': sorted(fields)} for name, fields in missing.items()],
              'candidates': saved, 'report_file': str(folder / 'match.json'),
              'status': 'matched' if saved else 'inspection_needed' if missing else 'no_match'}
    if notes := field_notes(stage):
        report['field_notes'] = notes
    if inspection:
        report['inspection'] = inspection
        if inspection.get('executor') in ('error', 'cancelled'):
            report.update({key: inspection[key] for key in ('run_id', 'executor', 'error', 'error_code') if key in inspection})
    config.write_json(folder / 'match.json', report)
    if practice:
        report.update(practice_only(report, documents, roster, attempts or 1, timeout, skip_story=skip_story))
        config.write_json(folder / 'match.json', report)
    return report
