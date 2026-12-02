"""Native promotion/skills and observation-driven level/module operations."""
import json
from datetime import datetime, timezone
from pathlib import Path
import time
from uuid import uuid4
from .account import account_folder
from .config import RUNS, write_json
from .core import execute_core
from .copilot import validate_screen_action
from .runner import device_lock
from .storage import retain_observation
from .storage import retention_scope
from .roster import write_summary


def matching_words(observation, text, roi, threshold=.9):
    x, y, width, height = roi
    return [w for w in observation.get('words', []) if w.get('score', 0) >= threshold
            and w.get('text', '').replace(' ', '') == str(text).replace(' ', '')
            and x <= w['box'][0] < x + width and y <= w['box'][1] < y + height]


def check_labels(observation, labels):
    for label in labels:
        if not matching_words(observation, label['text'], label['roi']):
            raise ValueError(f'Expected exact label {label["text"]} in region {label["roi"]}')


def confirm_identity(vision, observation, name, roi):
    if matching_words(observation, name, roi, threshold=.75):
        return
    for contrast in (False, True):
        words = vision.read_words(roi, contrast=contrast)
        if matching_words({'words': words}, name, roi, threshold=.6):
            return
    raise ValueError(f'Operator identity remains unknown: expected the complete name {name} in {roi}')


def screen_action(vision, action):
    from .vision import wait
    if action.get('type') not in ('Click', 'Swipe'):
        raise ValueError('Training screen actions support Click and Swipe')
    validate_screen_action(action)
    if action['type'] == 'Click':
        x, y, w, h = action['rect']
        wait(vision.controller.post_click(x + w // 2, y + h // 2))
    else:
        x, y, w, h = action['begin']
        xx, yy, ww, hh = action['end']
        wait(vision.controller.post_swipe(x + w // 2, y + h // 2, xx + ww // 2, yy + hh // 2,
                                         action.get('duration', 500)))
    time.sleep(1)


def validate_plan(plan):
    if not isinstance(plan.get('operator'), str) or not plan['operator'].strip():
        raise ValueError('Training requires an exact operator name')
    native = plan.get('native', {})
    allowed = {'role', 'elite', 'skill_level', 'skill_mastery'}
    if set(native) - allowed:
        raise ValueError('Native plans support role, elite, skill_level and skill_mastery; levels/modules use verified UI steps')
    for key, low, high in (('elite', 1, 2), ('skill_level', 2, 7)):
        if key in native and (type(native[key]) is not int or not low <= native[key] <= high):
            raise ValueError(f'{key} must be an integer in {low}..{high}')
    if 'skill_mastery' in native:
        levels = native['skill_mastery']
        if not isinstance(levels, list) or len(levels) != 3 or any(type(v) is not int or not 0 <= v <= 3 for v in levels):
            raise ValueError('skill_mastery requires three values in 0..3')
    if not (set(native) - {'role'}) and not plan.get('steps'):
        raise ValueError('Supply a native training target or explicit screen steps')
    validate_screen_action({'type': 'Click', 'rect': plan.get('identity_roi', [0, 380, 550, 300])})
    for step in plan.get('steps', []):
        if step.get('kind') not in ('level', 'skill', 'module'):
            raise ValueError('Screen training steps require kind level, skill or module')
        if not step.get('before') or not step.get('selected') or not step.get('after'):
            raise ValueError('Each screen step requires before, selected and after exact labels with regions')
        for action in (step['action'], step['confirm']):
            if action.get('type') not in ('Click', 'Swipe'):
                raise ValueError('Training actions support Click and Swipe')
            validate_screen_action(action)
        for label in step['before'] + step['selected'] + step['after']:
            validate_screen_action({'type': 'Click', 'rect': label['roi']})
        if step.get('kind') == 'module':
            if not step.get('module') or not any(str(step['module']) == str(x['text']) for x in step['selected']):
                raise ValueError('Module consumption requires the exact module code among selected labels')
        if step.get('kind') in ('level', 'skill', 'module'):
            if type(step.get('target')) is not int or not any(str(step['target']) == str(x['text']) for x in step['selected']):
                raise ValueError('The exact numeric target must appear among selected labels before confirmation')
            if not any(str(step['target']) == str(x['text']) for x in step['after']):
                raise ValueError('The final observation must confirm the exact target value')
    return plan


def _train_locked(settings, plan, key='current', timeout=1800):
    from .vision import Vision
    plan = validate_plan(plan)
    target = account_folder(key)
    folder = RUNS / uuid4().hex
    write_json(folder / 'plan.json', plan)
    write_json(target / 'last-training-plan.json', plan)
    result = {'operator': plan['operator'], 'account': key, 'executor': 'running',
              'evidence_dir': str(folder), 'verified': {}, 'pending': {}, 'steps': []}
    write_json(folder / 'result.json', result)
    try:
        native = plan.get('native', {})
        if set(native) - {'role'}:
            core = execute_core(settings, [{'type': 'OperProgress', 'params': {
                'plans': [{'name': plan['operator'], **native}]}}], folder / 'native', timeout)
            if core['executor'] != 'completed':
                raise ValueError(f'Native training {core["executor"]}: {core.get("error", "inspect native/events.jsonl")}')
            details = [e.get('body', {}).get('details', {}) for e in core.get('completion_events', core['events'])]
            for field, value in native.items():
                if field == 'role':
                    continue
                if any(d.get('name') == plan['operator'] and d.get(field) == value
                       and d.get('result') == 'Success'
                       and d.get('result_detail') in ('Completed', 'AlreadySatisfied') for d in details):
                    result['verified'][field] = value
                elif field == 'skill_mastery' and any(d.get('name') == plan['operator']
                        and d.get('result_detail') == 'PrerequisiteTraining' for d in details):
                    result['pending'][field] = value
                else:
                    raise ValueError(f'Native result has yet to confirm {field}={value}')
        if plan.get('steps'):
            vision = Vision(settings)
            identity_roi = plan.get('identity_roi', [0, 380, 550, 300])
            for index, step in enumerate(plan['steps']):
                observation = vision.observe(save=False)
                confirm_identity(vision, observation, plan['operator'], identity_roi)
                check_labels(observation, step['before'])
                screen_action(vision, step['action'])
                selected = vision.observe(save=False)
                check_labels(selected, step['selected'])
                screen_action(vision, step['confirm'])
                after = vision.observe(evidence_dir=folder)
                check_labels(after, step['after'])
                retain_observation(after, folder, f'step-{index}')
                result['steps'].append({'kind': step.get('kind'), 'target': step.get('target'),
                                        'module': step.get('module'), 'verified': True})
                write_json(folder / 'result.json', result)
        result['executor'] = 'completed'
        result['training_status'] = 'waiting_for_training' if result['pending'] else 'verified'
    except Exception as error:
        result.update(executor='error', error=str(error))
    finally:
        roster_path = target / 'roster.json'
        if roster_path.is_file():
            roster = json.loads(roster_path.read_text(encoding='utf-8'))
            operators = [o for o in roster['operators'] if o.get('name') == plan['operator']
                         and (not plan.get('operator_id') or o.get('id') == plan['operator_id'])]
            if len(operators) == 1:
                operator = operators[0]
                for field, value in result['verified'].items():
                    operator['masteries' if field == 'skill_mastery' else field] = value
                for step in result['steps']:
                    if step['kind'] == 'level':
                        operator['level'] = step['target']
                    elif step['kind'] == 'skill':
                        operator['skill_level'] = step['target']
                    elif step['kind'] == 'module' and isinstance(operator.get('modules'), (dict, type(None))):
                        operator.setdefault('modules', None)
                        operator['modules'] = {**(operator['modules'] or {}), step['module']: step['target']}
                if result['verified'] or result['steps']:
                    operator['training_verified_at'] = datetime.now(timezone.utc).isoformat()
                    operator['training_evidence'] = str(folder)
                write_json(roster_path, roster)
                write_json(target / 'elite2.json', {**roster, 'operators': [o for o in roster['operators'] if o['elite'] == 2]})
                depot_path = target / 'depot.json'
                depot = json.loads(depot_path.read_text(encoding='utf-8')) if depot_path.is_file() else None
                write_summary(target, roster, depot)
        write_json(folder / 'result.json', result)
    return result


def train(settings, source, key='current', timeout=1800):
    plan = json.loads(Path(source).read_text(encoding='utf-8'))
    plans = plan if isinstance(plan, list) else [plan]
    if not plans:
        raise ValueError('A training batch requires at least one operator plan')
    for entry in plans:
        validate_plan(entry)
    with device_lock(), retention_scope(settings.data / 'debug'):
        results = []
        for entry in plans:
            result = _train_locked(settings, entry, key, timeout)
            results.append(result)
            if result.get('error'):
                break
        if isinstance(plan, list):
            target = account_folder(key)
            write_json(target / 'last-training-plan.json', plan)
            batch = {'operators': results, 'completed': len(results) == len(plans)
                     and all(r.get('training_status') == 'verified' for r in results)}
            if any(r.get('error') for r in results):
                batch['error'] = 'Training batch stopped; inspect the last operator result'
            return batch
        return results[0]
