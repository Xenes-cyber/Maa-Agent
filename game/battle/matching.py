"""Account-first strategy matching. This module never starts a battle unless --practice is explicit."""
import json
from copy import deepcopy
from uuid import uuid4

from .. import config
from ..accounts.account import checked_roster
from ..operations.policy import load_policy, parse_operator_names
from . import copilot, intel, match_sources, requirements, substitution
from .assignment import alternatives, assign, short_positions
from .hard_stages import field_notes
from .practice import blockers, practice_only


def _slots(document, report):
    for spec, checked in zip(document.get('opers', []), report['operators'], strict=True):
        yield spec['name'], [(spec, checked)]
    for group, checked in zip(document.get('groups', []), report['groups'], strict=True):
        yield group['name'], list(zip(group['opers'], checked['alternatives'], strict=True))


def _author_options(choices, avoid_set=frozenset()):
    return [{'name': spec['name'], 'spec': spec, 'unchecked': not checked['requirements_checked']}
            for spec, checked in choices
            if spec.get('name') not in avoid_set and (checked['owned'] or checked['summon']) and not checked['differences']]


def _training_quality(selected, owned, min_elite: int, min_level: int, borrow_name: str | None = None):
    """Compute account training score and flag owned operators below high-pressure thresholds."""
    score = 0
    low_warnings = []
    for item in selected:
        name = item['name']
        if name == borrow_name:
            score += 220  # Borrowed max-investment support unit
            continue
        row = owned.get(name)
        if not row:
            continue
        elite = row.get('elite') if type(row.get('elite')) is int else 0
        level = row.get('level') if type(row.get('level')) is int else 1
        skill_slot = (item.get('spec') or {}).get('skill', 1) - 1
        mastery = 0
        mastery_list = row.get('masteries') if isinstance(row.get('masteries'), list) else row.get('skill_mastery')
        if isinstance(mastery_list, list) and 0 <= skill_slot < len(mastery_list):
            val = mastery_list[skill_slot]
            if type(val) is int:
                mastery = val
        modules = row.get('modules') if isinstance(row.get('modules'), dict) else {}
        mod_lv = max((v for v in modules.values() if type(v) is int), default=0)
        score += elite * 100 + level + mastery * 25 + mod_lv * 15
        rarity = row.get('rarity')
        # 1★-3★ cannot reach E2; only flag E2-capable operators (or unknown rarity with min_elite <= 2).
        can_reach_min_elite = rarity is None or (type(rarity) is int and rarity >= 4) or min_elite <= 1
        if can_reach_min_elite and (elite < min_elite or (elite == min_elite and level < min_level)):
            low_warnings.append({
                'name': name,
                'elite': elite,
                'level': level,
                'threshold': {'elite': min_elite, 'level': min_level},
            })
    return score, low_warnings


def _group_expansions(document, selected):
    fixed = len(document.get('opers', []))
    expansions = []
    for group, choice in zip(document.get('groups', []), selected[fixed:], strict=True):
        expansions.append({
            'group': group['name'],
            'selected': choice['name'],
            'skill': choice['spec'].get('skill', 1),
        })
    return expansions


def _choose(document, report, owned, data, complete, top, avoid_set=frozenset()):
    original = list(_slots(document, report))
    rows = [_author_options(choices, avoid_set) for _, choices in original]
    short = short_positions(rows, substitution.rank)
    slots = []
    for index, (name, choices) in enumerate(original):
        reason = 'author'
        substitutes = []
        avoided_here = [spec['name'] for spec, _ in choices if spec.get('name') in avoid_set]
        gaps = [(spec, op) for spec, op in choices
                if not op['summon'] and (spec.get('name') in avoid_set or not op['owned'] or op['differences'])]
        if index in short and gaps:
            if avoided_here and all(spec.get('name') in avoid_set for spec, _ in choices):
                reason = 'avoided'
            else:
                reason = substitution.reason(gaps, complete)
            if reason in ('missing', 'below_requirement', 'avoided'):
                substitutes = substitution.evaluate(
                    document, name, gaps, owned, data,
                    excluded={spec['name'] for spec, _ in choices} | set(avoid_set),
                )
                rows[index].extend(op for op in substitutes if op['status'] == 'candidate')
        slots.append({'name': name, 'authors': [s['name'] for s, _ in choices],
                      'reason': reason, 'substitutes': substitutes,
                      **({'avoided': avoided_here} if avoided_here else {})})
    return slots, list(alternatives(rows, substitution.rank, top))


def _find_single_borrow_variants(document, report, owned, data, top, avoid_set=frozenset()):
    """Identify squad assignments requiring exactly 1 borrowed operator (missing or underleveled)."""
    original = list(_slots(document, report))
    base_rows = [_author_options(choices, avoid_set) for _, choices in original]
    unfilled_count = sum(1 for chosen in assign(base_rows, substitution.rank) if chosen is None)
    if unfilled_count != 1:
        return []
    short = short_positions(base_rows, substitution.rank)
    results = []
    for borrow_idx in sorted(short):
        slot_name, choices = original[borrow_idx]
        # Prefer the first non-summon, non-avoided author choice for borrowing.
        borrow_specs = [spec for spec, checked in choices
                        if not checked['summon'] and spec.get('name') not in avoid_set]
        if not borrow_specs:
            continue
        chosen_spec = borrow_specs[0]
        rows = [list(opts) for opts in base_rows]
        rows[borrow_idx] = [{
            'name': chosen_spec['name'],
            'spec': chosen_spec,
            'unchecked': False,
            'borrowed': True,
        }]
        for variant in alternatives(rows, substitution.rank, top):
            results.append((chosen_spec['name'], slot_name, variant))
    return results


def _copy(document, selected, *, pin_groups=False):
    copy = deepcopy(document)
    fixed = len(copy.get('opers', []))
    renamed = {}
    for i, choice in enumerate(selected[:fixed]):
        if 'replaces' in choice:
            renamed[choice['replaces']] = choice['name']
            copy['opers'][i] = deepcopy(choice['spec'])
    if pin_groups and copy.get('groups'):
        pinned_opers = list(copy.get('opers', []))
        for group, choice in zip(copy.get('groups', []), selected[fixed:], strict=True):
            spec_copy = deepcopy(choice['spec'])
            pinned_opers.append(spec_copy)
            renamed[group['name']] = choice['name']
        copy['opers'] = pinned_opers
        copy['groups'] = []
    else:
        for group, choice in zip(copy.get('groups', []), selected[fixed:], strict=True):
            group['opers'] = [deepcopy(choice['spec'])]
    if renamed:
        for action in copy['actions']:
            if action.get('name') in renamed:
                action['name'] = renamed[action['name']]
    return copy


def _evaluate(inputs, roster, data, map_data, top, *, avoid_set=frozenset(),
              allow_borrow=False, pin_groups=False, min_elite=2, min_level=60):
    owned = requirements.index_roster(roster)
    characters = data.characters
    sources, candidates, borrow_plans, missing = [], [], [], {}
    for index, (source, document) in enumerate(inputs):
        account = requirements.assess(document, owned, characters)
        slots, variants = _choose(document, account, owned, data, roster.get('scan_complete') is True, top, avoid_set)
        info = {**source, 'stage_id': document['stage_name'], 'account': account, 'slots': slots}
        sources.append(info)
        for item in account['inspection_needed']:
            if item['name'] not in avoid_set:
                missing.setdefault(item['name'], set()).update(item['fields'])
        for slot in slots:
            if any(op['status'] == 'candidate' for op in slot['substitutes']):
                continue
            for op in slot['substitutes']:
                if op['reasons'] == ['training_unknown'] and op['inspection_fields']:
                    missing.setdefault(op['name'], set()).update(op['inspection_fields'])
        own_author_matched = False
        for selected in variants:
            if any(op['name'] in avoid_set for op in selected):
                continue
            expansions = _group_expansions(document, selected)
            copy = _copy(document, selected, pin_groups=pin_groups)
            checks = copilot.lint(copy, intel=map_data, game_data=data.directory, tables=data)
            verified = requirements.assess(copy, owned, characters)
            if not checks['valid'] or not verified['all_owned'] or verified['gap_count'] or verified['inspection_needed']:
                info['failed_checks'] = checks
                continue
            replacements = [{'from': op['replaces'], 'to': op['name'], 'skill': op['spec'].get('skill', 1),
                             'slot': slot['name'], 'reason': op['reason'], 'warnings': op['warnings']}
                            for slot, op in zip(slots, selected, strict=True) if 'replaces' in op]
            if not replacements:
                own_author_matched = True
            t_score, low_warn = _training_quality(selected, owned, min_elite, min_level)
            candidates.append(({
                'source_index': index,
                'account': verified,
                'checks': checks,
                'operators': [op['name'] for op in selected],
                'replacements': replacements,
                'recommended_borrow': None,
                'low_training_warnings': low_warn,
                'group_expansions': expansions,
                'training_score': t_score,
                'score_penalty': sum(op.get('score_penalty', 0) for op in selected),
            }, copy))

        # Also evaluate 1-borrow plans when own roster cannot directly satisfy all author slots.
        if not own_author_matched:
            for borrow_name, borrow_slot, b_selected in _find_single_borrow_variants(
                document, account, owned, data, top, avoid_set
            ):
                other_avoided = [op['name'] for i, op in enumerate(b_selected)
                                 if op['name'] in avoid_set and not op.get('borrowed')]
                if other_avoided:
                    continue
                expansions = _group_expansions(document, b_selected)
                copy = _copy(document, b_selected, pin_groups=pin_groups)
                # Verify all non-borrowed operators are owned and meet requirements without unknown gaps.
                own_only_doc = {
                    **copy,
                    'opers': [op for op in (copy.get('opers') or []) if op.get('name') != borrow_name],
                    'groups': [g for g in (copy.get('groups') or [])
                               if not all(op.get('name') == borrow_name for op in (g.get('opers') or []))],
                }
                own_verified = requirements.assess(own_only_doc, owned, characters)
                if not own_verified['all_owned'] or own_verified['gap_count'] or own_verified['inspection_needed']:
                    continue
                checks = {'valid': True}
                if allow_borrow:
                    checks = copilot.lint(copy, intel=map_data, game_data=data.directory, tables=data)
                    if not checks['valid']:
                        continue
                full_verified = requirements.assess(copy, owned, characters)
                t_score, low_warn = _training_quality(b_selected, owned, min_elite, min_level, borrow_name=borrow_name)
                entry = ({
                    'source_index': index,
                    'account': full_verified,
                    'checks': checks,
                    'operators': [op['name'] for op in b_selected],
                    'replacements': [],
                    'recommended_borrow': borrow_name,
                    'borrow_slot': borrow_slot,
                    'low_training_warnings': low_warn,
                    'group_expansions': expansions,
                    'training_score': t_score,
                    'score_penalty': 5000 + len(low_warn) * 500,
                }, copy)
                borrow_plans.append(entry)
                info['recommended_borrow'] = borrow_name
                if allow_borrow:
                    candidates.append(entry)

    candidates.sort(key=lambda item: (
        1 if item[0].get('recommended_borrow') else 0,
        len(item[0]['replacements']),
        item[0]['account']['unknown_count'],
        len(item[0].get('low_training_warnings', [])),
        item[0]['score_penalty'],
        -item[0].get('training_score', 0),
    ))
    borrow_plans.sort(key=lambda item: (
        len(item[0].get('low_training_warnings', [])),
        -item[0].get('training_score', 0),
    ))
    return sources, candidates, borrow_plans, missing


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
          inspect=False, inspect_limit=5, practice=False, attempts=None, timeout=2400, skip_story=False,
          avoid=None, allow_borrow=False, pin_groups=False):
    if skip_story and not practice:
        raise ValueError('--skip-story requires --practice')
    if attempts is not None and (not practice or not 1 <= attempts <= 3):
        raise ValueError('Use --practice --attempts 1..3')
    if allow_borrow and practice:
        raise ValueError('Practice-only matching does not borrow support units; run advance-stage --borrow-operator instead')
    if timeout <= 0 or inspect and practice:
        raise ValueError('Use a positive timeout and choose inspection or practice separately')
    if not 1 <= top <= 5:
        raise ValueError('Choose --top from 1 to 5')
    if inspect_limit < 1:
        raise ValueError('Inspection limit must be positive')
    policy = load_policy()
    avoid_names = sorted(set(policy.get('avoid_operators', [])) | set(parse_operator_names(avoid)))
    avoid_set = frozenset(avoid_names)
    min_elite = policy.get('high_pressure_min_elite', 2)
    min_level = policy.get('high_pressure_min_level', 60)

    roster = checked_roster(account)
    match_sources.verify_roster(roster)
    map_data = config.read_json(map_file) if map_file else None
    inputs, rejected = match_sources.collect(stage, files, directory, map_data, page, limit, keyword,
                                             activity=activity, stage_id=stage_id, difficulty=difficulty)
    data = intel.CombatData(directory)
    sources, candidates, borrow_plans, missing = _evaluate(
        inputs, roster, data, map_data, top, avoid_set=avoid_set,
        allow_borrow=allow_borrow, pin_groups=pin_groups, min_elite=min_elite, min_level=min_level,
    )
    inspection = None
    if inspect and missing:
        from ..accounts.inspection_batch import inspect_missing
        inspection = inspect_missing(account, directory=directory, requested=missing, limit=inspect_limit)
        roster = checked_roster(account)
        match_sources.verify_roster(roster)
        sources, candidates, borrow_plans, missing = _evaluate(
            inputs, roster, data, map_data, top, avoid_set=avoid_set,
            allow_borrow=allow_borrow, pin_groups=pin_groups, min_elite=min_elite, min_level=min_level,
        )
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
    borrow_recommendations = [
        {
            'source_index': item['source_index'],
            'operators': item['operators'],
            'recommended_borrow': item['recommended_borrow'],
            'borrow_slot': item.get('borrow_slot'),
            'low_training_warnings': item['low_training_warnings'],
            'group_expansions': item['group_expansions'],
            'training_score': item['training_score'],
        }
        for item, _ in list(_distinct(borrow_plans))[:top]
    ]
    report = {'stage': stage, 'account': account, 'difficulty': difficulty, 'sources': sources, 'rejected': rejected,
              'inspection_needed': [{'name': name, 'fields': sorted(fields)} for name, fields in missing.items()],
              'candidates': saved, 'report_file': str(folder / 'match.json'),
              'status': 'matched' if saved else 'inspection_needed' if missing else 'no_match'}
    if avoid_names:
        report['avoid_operators'] = avoid_names
    if borrow_recommendations:
        report['borrow_recommendations'] = borrow_recommendations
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
