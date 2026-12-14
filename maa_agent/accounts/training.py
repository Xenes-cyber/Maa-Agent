"""Native promotion/skills and observation-driven level/module operations."""
import json
from pathlib import Path
import time
from uuid import uuid4
from .account import account_folder, update_operator_facts
from ..config import RUNS, write_json
from ..execution.core import execute_core, CoreSession
from contextlib import ExitStack
from ..battle.copilot import validate_screen_action
from ..execution.runner import device_lock
from ..artifacts.retention import retain_observation
from ..artifacts.retention import retention_scope
from ..execution.cancellation import check_cancel as ensure_active


def matching_words(observation, text, roi, threshold=.9):
    from ..device.labels import matching
    return matching(observation, [text], roi, threshold)


def check_labels(observation, labels):
    from ..device.labels import assertions
    return assertions(observation, labels)


def confirm_identity(vision, observation, name, roi, *, native_selected=None, metadata=None):
    if matching_words(observation, name, roi, threshold=.75):
        return {'method': 'complete_name', 'name': name}
    regional = []
    for contrast in (False, True):
        words = vision.read_words(roi, contrast=contrast)
        regional.extend(words)
        if matching_words({'words': words}, name, roi, threshold=.6):
            return {'method': 'regional_name', 'name': name}
    preprocess = getattr(type(vision), 'identity_words', None)
    if callable(preprocess):
        words = vision.identity_words(roi)
        regional.extend(words)
        if matching_words({'words': words}, name, roi, threshold=.6):
            return {'method': 'preprocessed_name', 'name': name}
    from ..battle.intel import table
    from .roster import CATALOG
    from ..device.labels import matching
    characters = table('character_table', required=False)
    candidates = {key: char for key, char in characters.items() if key.startswith('char_')
                  and isinstance(char, dict) and char.get('name') == name}
    catalog = json.loads(CATALOG.read_text(encoding='utf-8-sig')) if CATALOG.is_file() else {}
    entries = [entry for entry in catalog.get('operators', {}).values() if entry.get('name') == name]
    aliases = [name, *{char['appellation'] for char in candidates.values() if char.get('appellation')},
               *{entry['english_name'] for entry in entries if entry.get('english_name')}]
    if metadata and metadata.get('name') == name and metadata.get('english_name'):
        aliases.append(metadata['english_name'])
    def unique_alias(alias):
        owners = {char.get('name') for char in characters.values() if isinstance(char, dict)
                  and char.get('appellation') == alias}
        owners.update(entry.get('name') for entry in catalog.get('operators', {}).values()
                      if entry.get('english_name') == alias)
        return owners == {name}
    aliases = [alias for alias in aliases if alias == name or unique_alias(alias)]
    if matching({'words': list(observation.get('words', [])) + regional}, aliases, roi, .6):
        return {'method': 'complete_name', 'name': name}
    # A native-selected detail page can also bind its branch and unique talent.
    if native_selected == name and len(candidates) == 1:
        operator_id, character = next(iter(candidates.items()))
        branch = (metadata or {}).get('branch') or catalog.get('operators', {}).get(operator_id, {}).get('branch')
        def talent_names(char):
            return {candidate['name'] for talent in (char.get('talents') or []) if talent
                    for candidate in (talent.get('candidates') or []) if candidate and candidate.get('name')}
        talents = talent_names(character)
        others = set().union(*(talent_names(char) for key, char in characters.items()
                               if key != operator_id and isinstance(char, dict)
                               and char.get('subProfessionId') == character.get('subProfessionId')))
        unique = talents - others
        detail_roi = [650, 100, 630, 620]
        words = list(observation.get('words', []))
        for contrast in (False, True):
            words.extend(vision.read_words(detail_roi, contrast=contrast))
        details = {'words': words}
        branch_hit = matching(details, [branch], detail_roi, .85) if branch else []
        talent_hits = matching(details, sorted(unique), detail_roi, .85) if unique else []
        if branch_hit and talent_hits:
            return {'method': 'native_branch_talent', 'name': name, 'operator_id': operator_id,
                    'branch': branch_hit[0], 'talent': talent_hits[0]}
    raise ValueError(f'Operator identity remains unknown: expected the complete name {name} in {roi}')


def screen_action(vision, action):
    from .guard import assert_clear
    assert_clear()
    from ..device.vision import wait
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


def _exact_label(label, value):
    choices = label.get('any_of', [label.get('text')])
    return (label.get('match', 'exact') == 'exact' and isinstance(choices, list) and bool(choices)
            and all(str(choice) == str(value) for choice in choices))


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
    if 'level' in plan:
        from .leveling import target_level
        target_level(plan['level'])
    if not (set(native) - {'role'}) and not plan.get('steps') and 'level' not in plan:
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
            if (not isinstance(step.get('module'), str) or not step['module'].strip()
                    or not any(_exact_label(x, step['module']) for x in step['selected'])):
                raise ValueError('Module consumption requires the exact module code among selected labels')
        low, high = {'level': (1, 90), 'skill': (1, 7), 'module': (0, 3)}[step['kind']]
        if type(step.get('target')) is not int or not low <= step['target'] <= high:
            raise ValueError(f'{step["kind"]} target requires an integer in {low}..{high}')
        if not any(_exact_label(x, step['target']) for x in step['selected']):
            raise ValueError('The exact numeric target must appear among selected labels before confirmation')
        if not any(_exact_label(x, step['target']) for x in step['after']):
            raise ValueError('The final observation must confirm the exact target value')
    return plan


def collect_native_results(result, plan, execution):
    """Keep observed facts distinct from goals and newly started training."""
    if execution.get('evidence'):
        result['evidence'] = execution['evidence']
    if execution.get('diagnostic_evidence'):
        result['diagnostic_evidence'] = execution['diagnostic_evidence']
    native = plan.get('native', {})
    details = [e.get('body', {}).get('details', {}) for e in
               execution.get('completion_events', execution.get('events', []))]
    details = [d for d in details if d.get('name') == plan['operator']]
    missing = []
    for field in ('elite', 'skill_level'):
        if field not in native:
            continue
        matches = [d for d in details if d.get('result') == 'Success'
                   and d.get('result_detail') in ('Completed', 'AlreadySatisfied')
                   and type(d.get(field)) is int and d[field] >= native[field]]
        if not matches:
            missing.append(field)
            continue
        result['verified'][field] = native[field]
        if matches[-1]['result_detail'] == 'Completed':
            result['confirmed_facts'][field] = matches[-1][field]
            if field == 'elite':
                result['confirmed_facts']['level'] = 1
    if 'skill_mastery' in native:
        verified, pending, facts = [0] * 3, [0] * 3, [None] * 3
        progress = []
        for index, target in enumerate(native['skill_mastery']):
            if target == 0:
                continue
            matches = [d for d in details if d.get('result') == 'Success'
                       and isinstance(d.get('skill_mastery'), list) and len(d['skill_mastery']) == 3
                       and type(d['skill_mastery'][index]) is int and d['skill_mastery'][index] > 0]
            entry = {'skill': index + 1, 'target': target, 'status': 'unconfirmed'}
            if matches:
                latest = matches[-1]
                level = latest['skill_mastery'][index]
                entry['detail'] = latest.get('result_detail')
                if latest.get('result_detail') == 'AlreadySatisfied' and level >= target:
                    verified[index], facts[index] = target, level
                    entry.update(status='verified', observed_level=level)
                elif latest.get('result_detail') in ('Completed', 'PrerequisiteTraining'):
                    pending[index] = target
                    entry.update(status='training', training_level=level)
            progress.append(entry)
        started = any(pending)
        for entry in progress:
            if entry['status'] == 'unconfirmed':
                if started:
                    entry['status'] = 'deferred'
                else:
                    missing.append(f'skill_mastery[{entry["skill"]}]')
        result['mastery_progress'] = progress
        if any(verified) or not progress:
            result['verified']['skill_mastery'] = verified
        if any(v is not None for v in facts):
            result['confirmed_facts']['masteries'] = facts
        if started:
            result['pending']['skill_mastery'] = pending
    result['native_executor'] = execution['executor']
    if execution['executor'] == 'cancelled':
        raise InterruptedError('cancelled')
    if execution['executor'] != 'completed':
        result['executor'] = execution['executor']
        raise ValueError(f'Native training {execution["executor"]}: {execution.get("error", "inspect native/events.jsonl")}')
    if missing:
        reasons = sorted({str(d.get('result_detail')) for d in details if d.get('result') != 'Success'})
        raise ValueError(f'Native result has yet to confirm {missing}; details={reasons}')


def _train_locked(settings, plan, key='current', timeout=1800, parent=None, core_executor=None):
    from ..device.vision import Vision
    plan = validate_plan(plan)
    target = account_folder(key)
    folder = RUNS / uuid4().hex
    context = {'kind': 'training', 'operator': plan['operator'], 'account': key}
    if parent is not None:
        context['parent'] = parent.name
    cancellations = (folder / 'cancel',) + ((parent / 'cancel',) if parent is not None else ())
    def check_cancel():
        ensure_active(cancellations)
    write_json(folder / 'request.json', {'context': context, 'plan': plan, 'timeout': timeout})
    write_json(folder / 'plan.json', plan)
    write_json(target / 'last-training-plan.json', plan)
    result = {'run_id': folder.name, 'context': context, 'operator': plan['operator'], 'account': key, 'executor': 'running',
              'evidence_dir': str(folder), 'verified': {}, 'confirmed_facts': {}, 'pending': {}, 'steps': []}
    write_json(folder / 'result.json', result)
    try:
        check_cancel()
        native = plan.get('native', {})
        if set(native) - {'role'}:
            roster_file = target / 'roster.json'
            if roster_file.is_file():
                roster = json.loads(roster_file.read_text(encoding='utf-8-sig'))
                if any(operator.get('special_training') for operator in roster.get('operators', []) if operator['name'] == plan['operator']):
                    raise ValueError('special_training_required: use the JieGarden special-operator training page and record observed facts')
            core = (core_executor or execute_core)(settings, [{'type': 'OperProgress', 'params': {
                'plans': [{'name': plan['operator'], **native}]}}], folder / 'native', timeout,
                cancel_paths=cancellations)
            collect_native_results(result, plan, core)
        check_cancel()
        if 'level' in plan:
            from .leveling import level_operator
            level = level_operator(settings, plan['operator'], plan['level'], key, native.get('role'), timeout=timeout,
                                   owns_lock=True, cancel_paths=cancellations, record=False)
            result['level_execution'] = level
            facts = level.get('confirmed_facts', {})
            if 'elite' in facts or 'elite' in result['confirmed_facts']:
                result['confirmed_facts'].update(facts)
            elif facts:
                result['level_facts_pending_phase'] = facts
            if level['executor'] != 'completed':
                result['executor'] = level['executor']
                raise ValueError(level.get('error', 'level_result_not_verified'))
            result['verified']['level'] = level['actual_level']
        if plan.get('steps'):
            vision = Vision(settings)
            identity_roi = plan.get('identity_roi', [0, 380, 550, 300])
            for index, step in enumerate(plan['steps']):
                check_cancel()
                observation = vision.observe(save=False)
                confirm_identity(vision, observation, plan['operator'], identity_roi)
                check_labels(observation, step['before'])
                check_cancel()
                screen_action(vision, step['action'])
                selected = vision.observe(save=False)
                check_labels(selected, step['selected'])
                check_cancel()
                screen_action(vision, step['confirm'])
                after = vision.observe(evidence_dir=folder, name=f'step-{index}')
                check_labels(after, step['after'])
                retain_observation(after, folder, f'step-{index}')
                result['steps'].append({'kind': step.get('kind'), 'target': step.get('target'),
                                        'module': step.get('module'), 'verified': True})
                write_json(folder / 'result.json', result)
        result['executor'] = 'completed'
        result['training_status'] = 'waiting_for_training' if result['pending'] else 'verified'
    except InterruptedError:
        result.update(executor='cancelled', game_stopped=False)
    except Exception as error:
        if result['executor'] == 'running':
            result['executor'] = 'error'
        result['error'] = str(error)
    finally:
        result.setdefault('training_status', 'waiting_for_training' if result['pending'] else
                          'partial' if result['verified'] or result['steps'] else 'unverified')
        write_json(folder / 'result.json', result)
        try:
            facts = dict(result['confirmed_facts'])
            for step in result['steps']:
                if step['kind'] == 'module':
                    facts.setdefault('modules', {})[step['module']] = step['target']
                else:
                    facts['level' if step['kind'] == 'level' else 'skill_level'] = step['target']
            result['account_update'] = update_operator_facts(
                key, plan['operator'], facts, str(folder), plan.get('operator_id'), training=True) if facts else {'status': 'unchanged'}
        except Exception as error:
            result['account_update'] = {'status': 'failed', 'error': str(error),
                                        'next': 'Repair account JSON and record the confirmed facts; retain the completed game action'}
            result.setdefault('error', f'Account refresh failed after executor {result["executor"]}: {error}')
        finally:
            write_json(folder / 'result.json', result)
    return result


def train(settings, source, key='current', timeout=1800):
    plan = json.loads(Path(source).read_text(encoding='utf-8-sig'))
    plans = plan if isinstance(plan, list) else [plan]
    if not plans:
        raise ValueError('A training batch requires at least one operator plan')
    for entry in plans:
        validate_plan(entry)
    with device_lock(), retention_scope(settings.data / 'debug'):
        batch_folder = RUNS / uuid4().hex if isinstance(plan, list) else None
        if batch_folder is not None:
            write_json(batch_folder / 'request.json', {'context': {'kind': 'training-batch', 'account': key}, 'plans': plans})
            write_json(batch_folder / 'result.json', {'run_id': batch_folder.name, 'executor': 'running', 'operators': []})
        results = []
        reuse = batch_folder is not None and len(plans) > 1 and all(not entry.get('steps') and 'level' not in entry for entry in plans)
        session_error = None
        session = None
        try:
            with ExitStack() as native_stack:
                def execute_batch(settings, tasks, folder, timeout, cancel_paths=()):
                    nonlocal session
                    if session is None:
                        session = native_stack.enter_context(CoreSession(settings, batch_folder / 'native-session'))
                    return session.execute(settings, tasks, folder, timeout, cancel_paths)
                for entry in plans:
                    if batch_folder is not None and (batch_folder / 'cancel').exists():
                        break
                    result = _train_locked(settings, entry, key, timeout, parent=batch_folder,
                                           core_executor=execute_batch if reuse else None)
                    results.append(result)
                    if batch_folder is not None:
                        write_json(batch_folder / 'result.json', {'run_id': batch_folder.name, 'executor': 'running', 'operators': results})
                    if result.get('error') or result['executor'] == 'cancelled':
                        break
        except Exception as error:
            if batch_folder is None:
                raise
            session_error = str(error)
        if isinstance(plan, list):
            target = account_folder(key)
            write_json(target / 'last-training-plan.json', plan)
            cancelled = (batch_folder / 'cancel').exists() or any(r['executor'] == 'cancelled' for r in results)
            batch = {'run_id': batch_folder.name, 'evidence_dir': str(batch_folder),
                     'executor': 'cancelled' if cancelled else 'error' if session_error or any(r.get('error') for r in results) else 'completed',
                     'native_session': str(batch_folder / 'native-session') if session is not None else None,
                     'session_log_capture_complete': not (session.log.drain_incomplete or session.log.error) if session is not None else None,
                     'operators': results, 'completed': session_error is None and len(results) == len(plans)
                     and all(r.get('training_status') == 'verified' and not r.get('error') for r in results)}
            if session_error or any(r.get('error') for r in results):
                batch['error'] = session_error or 'Training batch stopped; inspect the last operator result'
            write_json(batch_folder / 'result.json', batch)
            return batch
        return results[0]
