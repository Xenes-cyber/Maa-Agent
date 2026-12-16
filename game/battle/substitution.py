"""Evaluate owned operators only for a missing or provably undertrained position."""
from . import attributes, requirements, skill_fit


def reason(choices, complete):
    low = False
    for _, checked in choices:
        if not checked['owned']:
            if not complete:
                return 'ownership_unknown'
            continue
        if any(d['field'] == 'skill_slot' for d in checked['differences']):
            return 'skill_unavailable'
        if any(d['field'] == 'identity' for d in checked['differences']):
            return 'identity_not_verified'
        if not any(d['status'] == 'below_requirement' for d in checked['differences']):
            return 'inspection_needed'
        low = True
    return 'below_requirement' if low else 'missing'


def _one(spec, row, source, target, deployments, actions, data, owned, flexible):
    name = row['name']
    comparison, reasons, score = attributes.compare(source, spec, target, row, deployments, data)
    warnings = []
    if ('deployment_cost' in reasons and flexible and len(deployments) == 1
            and comparison['actual']['cost'] - comparison['expected']['cost'] <= 2):
        reasons.remove('deployment_cost')
        warnings.append('higher_deployment_cost')
    if row.get('id') != target['id'] or row.get('special_training'):
        reasons.append('identity_not_verified')
    req = spec.get('requirements', {})
    if any(req.get(field, 0) > 0 for field in ('module', 'module_level')):
        reasons.append('specific_equipment')
    if any(req.get(field, 0) > 1 for field in ('potential', 'potentiality')):
        reasons.append('specific_potential')
    choices = []
    for slot in range(1, min(3, len(target.get('skills') or [])) + 1):
        replacement = {key: spec[key] for key in ('skill_usage', 'skill_times', 'role') if key in spec}
        replacement.update(name=name, skill=slot, requirements=dict(req))
        checked = requirements.inspect_spec(replacement, owned, data.characters)
        review, issues = skill_fit.compare(source, spec, target, slot, row, actions, data)
        if any(diff['status'] == 'below_requirement' for diff in checked['differences']):
            issues.append('below_requirement')
        if any(diff['status'] != 'below_requirement' for diff in checked['differences']):
            issues.append('training_unknown')
        needs = requirements.inspection_needed([checked])
        fields = needs[0]['fields'] if needs else []
        if 'training_unknown' in issues and row.get('skill_level') is None:
            fields = sorted({*fields, 'skill_level'})
        problems = list(dict.fromkeys(reasons + issues))
        review_notes = warnings + (['different_skill_cycle'] if review.get('different_cycle') else [])
        choices.append({'name': name, 'replaces': spec['name'], 'spec': replacement, 'comparison': comparison,
                        'skill_check': review, 'status': 'manual_review' if problems else 'candidate',
                        'reasons': problems, 'inspection_fields': fields, 'warnings': review_notes, 'score_penalty': score + 10000 * len(review_notes),
                        'unchecked': not checked['requirements_checked']})
    if not choices:
        return {'name': name, 'replaces': spec['name'], 'status': 'manual_review', 'score_penalty': score,
                'reasons': [*reasons, 'no_skill'], 'comparison': comparison, 'unchecked': True}
    return min(choices, key=rank)


def evaluate(document, label, choices, owned, data, *, excluded):
    named = {action.get('name') for action in document['actions']}
    reserved = named | {group['name'] for group in document.get('groups', [])}
    reserved.update(spec['name'] for spec in document.get('opers', []))
    reserved.update(excluded)
    deployments = [a for a in document['actions'] if a.get('type', 'Deploy') == 'Deploy' and a.get('name') == label]
    actions = skill_fit.skill_actions(document, label, deployments)
    timing_fields = ('costs', 'cost_changes', 'pre_delay', 'post_delay', 'elapsed_time')
    flexible = not actions and not any(action.get(k) for action in document['actions'] for k in timing_fields)
    best = {}
    for spec, checked in choices:
        source = data.characters.get(spec['name'])
        if not source:
            continue
        for name, row in owned.items():
            target = data.characters.get(name)
            if name in reserved or not attributes.same_branch(source, target) or row.get('elite') is None:
                continue
            option = _one(spec, row, source, target, deployments, actions, data, owned, flexible)
            option['reason'] = 'below_requirement' if checked['owned'] else 'missing'
            if name not in best or rank(option) < rank(best[name]):
                best[name] = option
    return sorted(best.values(), key=rank)


def rank(option):
    return ('replaces' in option, len(option.get('reasons', [])), option['unchecked'], option.get('score_penalty', 0))
