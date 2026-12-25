"""Select an operator natively, then verify every level-selection and spending step."""
import re
import time
from pathlib import Path
from uuid import uuid4

from ..artifacts.observations import write_compact_result
from ..artifacts.retention import retention_scope
from ..config import RUNS, read_json, write_json
from ..device.labels import joined_words, matching
from ..errors import InterventionRequired
from ..execution.cancellation import check_cancel
from ..execution.core import execute_core
from ..execution.ownership import device_lock
from .account import account_folder, update_operator_facts
from .training import confirm_identity

TARGET_ROI = [620, 380, 150, 80]
NAME_ROI = [0, 380, 550, 300]
WHEEL_ROI = [830, 245, 190, 165]


def target_level(value):
    if value == 'max':
        return value
    if isinstance(value, str) and value.isdecimal():
        value = int(value)
    if type(value) is not int or not 1 <= value <= 90:
        raise ValueError('level target uses max or an integer in 1..90')
    return value


def selection_values(observation, roi):
    return {int(match[1]) for word in joined_words(observation.get('words', []), roi, .75)
              for match in [re.fullmatch(r'(?:LV[.\s]*)?(\d{1,2})', word['text'].replace(' ', ''), re.I)] if match}


def _selection_readings(observation):
    return selection_values(observation, TARGET_ROI) | selection_values(observation, WHEEL_ROI)


def selected_level(observation):
    values = _selection_readings(observation)
    return next(iter(values)) if len(values) == 1 else None


def maximum_level(observation):
    values = {int(match[1]) for word in joined_words(observation.get('words', []), [1020, 110, 250, 140], .75)
              for match in [re.fullmatch(r'MAX\s*(\d{1,2})', word['text'], re.I)] if match}
    return values.pop() if len(values) == 1 else None


def current_level(observation):
    words = joined_words(observation.get('words', []), [880, 80, 180, 120], .75)
    labeled = {int(match[1]) for word in words for match in [re.fullmatch(r'LV[.\s]*(\d{1,2})', word['text'], re.I)] if match}
    plain = {int(word['text']) for word in words if word['text'].isdecimal() and 1 <= int(word['text']) <= 90
             and word['box'][3] >= 35 and word['box'][0] + word['box'][2] / 2 < 980}
    values = labeled or plain
    return values.pop() if len(values) == 1 else None


def text_target(observation, text, roi):
    found = matching(observation, [text], roi, .75)
    return max(found, key=lambda word: word['score']) if found else None


def read_selection(vision, observation):
    readings = _selection_readings(observation)
    if len(readings) == 1:
        return next(iter(readings))
    # Missing text can be filled in. Contradictory text needs two agreeing regional reads.
    options = {'image': vision.last_image} if getattr(vision, 'last_image', None) is not None else {}
    for contrast in (False, True):
        words = vision.read_words(TARGET_ROI, contrast=contrast, **options)
        target = selection_values({'words': words}, TARGET_ROI)
        if len(target) != 1:
            continue
        if len(readings) > 1:
            center = vision.read_words(WHEEL_ROI, contrast=contrast, **options)
            if selection_values({'words': center}, WHEEL_ROI) != target:
                continue
        return next(iter(target))
    raise InterventionRequired('level_selection_not_verified: inspect the target-level field before confirming')


def settled_selection(vision, observation, cancellations):
    previous, stable = None, 0
    for _ in range(12):
        check_cancel(cancellations)
        try:
            value = read_selection(vision, observation)
        except ValueError as error:
            if not str(error).startswith('level_selection_not_verified'):
                raise
            value = None
        stable = stable + 1 if value is not None and value == previous else 1 if value is not None else 0
        if stable >= 3:
            return observation, value
        previous = value
        time.sleep(.25)
        observation = vision.observe(save=False, detail='state')
    raise InterventionRequired('level_selection_not_verified: wait for matching target and wheel readings to settle')


def adjacent_level(vision, observation, value, step):
    roi = [820, 90, 200, 155] if step > 0 else [820, 420, 200, 160]
    choices = matching(observation, [str(value + step)], roi, .75)
    if len(choices) != 1:
        options = {'image': vision.last_image} if getattr(vision, 'last_image', None) is not None else {}
        words = vision.read_words(roi, **options)
        choices = matching({'words': words}, [str(value + step)], roi, .75)
    if len(choices) != 1:
        raise InterventionRequired('level_wheel_target_not_verified: inspect the adjacent level before input')
    return choices[0]


def select_target(vision, observation, target, maximum, cancellations):
    observation, value = settled_selection(vision, observation, cancellations)
    if target > maximum:
        raise ValueError(f'level_target_above_current_phase: target={target}, phase_max={maximum}; request promotion explicitly')
    if abs(maximum - target) < abs(value - target):
        button = text_target(observation, f'MAX {maximum}', [1020, 110, 250, 140])
        if button:
            check_cancel(cancellations)
            vision.click_match(button)
            time.sleep(1)
            observation = vision.observe(save=False, detail='state')
            observation, value = settled_selection(vision, observation, cancellations)
    previous, stagnant = value, 0
    for _ in range(100):
        check_cancel(cancellations)
        if value == target:
            return observation
        button = adjacent_level(vision, observation, value, 1 if target > value else -1)
        check_cancel(cancellations)
        vision.click_match(button)
        time.sleep(.3)
        observation = vision.observe(save=False, detail='state')
        observation, value = settled_selection(vision, observation, cancellations)
        stagnant = stagnant + 1 if value == previous else 0
        if stagnant >= 3:
            raise ValueError('level_wheel_not_advancing: current selection retained; inspect the wheel before spending')
        previous = value
    raise ValueError('level_selection_limit: target remains unconfirmed; experience and LMD stay unspent')


def _confirmed_level(result, actual, elite, status):
    facts = {'level': actual}
    if elite is not None:
        facts['elite'] = elite
    result.update(executor='completed', status=status, actual_level=actual, confirmed_facts=facts)


def _already_satisfied(result, before, known, target, elite):
    initial = current_level(before)
    if target != 'max' and initial is not None and initial >= target:
        status = 'already_satisfied' if initial == target else 'already_above_target'
        _confirmed_level(result, initial, elite, status)
        return True
    if not before.get('matches', {}).get('level_max'):
        return False
    caps = known.get('level_caps', [])
    actual = initial or (caps[elite] if elite is not None and elite < len(caps) else None)
    if actual is None:
        raise InterventionRequired('level_max_value_not_verified: inspect current level and phase')
    if target == 'max' or actual >= target:
        _confirmed_level(result, actual, elite, 'already_satisfied')
        return True
    return False


def _open_level_panel(vision, before):
    enter = before.get('matches', {}).get('level_enter')
    if not enter:
        label = text_target(before, 'LV', [880, 70, 200, 150])
        if label:
            enter = {'box': [label['box'][0] + 10, label['box'][1] + 50, 20, 20]}
    if not enter:
        raise InterventionRequired('level_entry_not_verified: inspect the operator level button')
    vision.click_match(enter)
    time.sleep(.5)
    panel = vision.observe(save=False, detail='state')
    maximum = maximum_level(panel)
    if maximum is None or not text_target(panel, '目标等级', [300, 360, 240, 110]):
        raise InterventionRequired('level_panel_not_verified: target label and phase maximum are required')
    return panel, maximum


def _confirm_selection(vision, folder, desired, cancellations):
    # Always reread the target on a fresh frame before each confirmation.
    selected = vision.observe(evidence_dir=folder, name='selected', detail='state')
    if read_selection(vision, selected) != desired:
        raise ValueError('level_changed_before_confirmation: inspect the fresh target reading')
    book_confirm = text_target(selected, '确定', [1080, 400, 200, 150]) or selected.get('matches', {}).get('level_book_confirm')
    if book_confirm:
        check_cancel(cancellations)
        vision.click_match(book_confirm)
        time.sleep(.8)
        selected = vision.observe(save=False, detail='state')
    elif not (text_target(selected, '提升等级', [1040, 530, 240, 170]) or selected.get('matches', {}).get('level_confirm')):
        raise InterventionRequired('level_book_confirm_not_verified: inspect the level-selection confirm button')
    settled_selection(vision, selected, cancellations)
    selected = vision.observe(evidence_dir=folder, name='before-spend', detail='state')
    if read_selection(vision, selected) != desired:
        raise ValueError('level_changed_before_confirmation: inspect selection before spending')
    confirm = text_target(selected, '提升等级', [1040, 530, 240, 170]) or selected.get('matches', {}).get('level_confirm')
    if not confirm:
        raise InterventionRequired('level_confirm_not_verified: inspect selected experience records')
    check_cancel(cancellations)
    vision.click_match(confirm)


def _verify_level(vision, folder, result, desired, target, cancellations):
    for _ in range(12):
        check_cancel(cancellations)
        time.sleep(.4)
        after = vision.observe(evidence_dir=folder, name='after')
        result['after'] = after
        actual = current_level(after)
        if actual == desired:
            return actual
        if target == 'max' and after.get('matches', {}).get('level_max'):
            return desired
    raise InterventionRequired('level_result_not_verified: retain the submitted action and inspect current level before retrying')


def _record_level(result, key, name, folder):
    if 'elite' not in result['confirmed_facts']:
        result['account_update'] = {'status': 'pending', 'reason': 'Level observed; sync account to bind the current elite phase'}
        return
    try:
        result['account_update'] = update_operator_facts(key, name, result['confirmed_facts'], str(folder), training=True)
    except Exception as error:
        result['account_update'] = {'status': 'failed', 'error': str(error)}
        result.setdefault('error', 'Account refresh failed after the verified level action; retain the observed facts')


def locate_operator(settings, name, role, folder, timeout, cancellations):
    """A name-only OperProgress plan opens the operator without any training targets."""
    plan = {'name': name, **({'role': role} if role else {})}
    return execute_core(settings, [{'type': 'OperProgress', 'params': {'plans': [plan]}}], folder / 'locate',
                        timeout, cancel_paths=cancellations)


def level_operator(settings, name, to, key='current', role=None, from_current=False, timeout=600,
                   *, vision=None, owns_lock=False, cancel_paths=(), record=True):
    from ..device.vision import Vision
    target = target_level(to)
    if not owns_lock:
        with device_lock(settings, account=key), retention_scope(settings.data / 'debug'):
            return level_operator(settings, name, target, key, role, from_current, timeout,
                                  vision=vision, owns_lock=True, cancel_paths=cancel_paths, record=record)
    folder = RUNS / uuid4().hex
    cancellations = (folder / 'cancel', *(Path(path) for path in cancel_paths))
    result = {'run_id': folder.name, 'context': {'kind': 'level-operator', 'operator': name, 'account': key},
              'executor': 'running', 'target': target, 'evidence_dir': str(folder), 'confirmed_facts': {}}
    write_json(folder / 'request.json', {'context': result['context'], 'target': target, 'from_current': from_current})
    write_compact_result(folder, result)
    try:
        check_cancel(cancellations)
        roster_file = account_folder(key) / 'roster.json'
        roster = read_json(roster_file) if roster_file.is_file() else {}
        known = next((operator for operator in roster.get('operators', []) if operator['name'] == name), {})
        if known.get('special_training'):
            raise InterventionRequired('special_training_required: inspect the JieGarden special-operator training page')
        if not from_current:
            located = locate_operator(settings, name, role, folder, timeout, cancellations)
            result['locate'] = located
            if located['executor'] != 'completed':
                raise InterventionRequired('operator_page_not_verified: native operator selection failed')
        vision = vision or Vision(settings, operator_level=True)
        before = vision.observe(evidence_dir=folder, name='before')
        result['identity'] = confirm_identity(vision, before, name, NAME_ROI,
                                              native_selected=name if not from_current else None, metadata=known)
        check_cancel(cancellations)
        phases = [phase for phase in range(3) if before.get('matches', {}).get(f'elite_{phase}')]
        elite = phases[0] if len(phases) == 1 else None
        if _already_satisfied(result, before, known, target, elite):
            return result

        panel, maximum = _open_level_panel(vision, before)
        desired = maximum if target == 'max' else target
        select_target(vision, panel, desired, maximum, cancellations)
        _confirm_selection(vision, folder, desired, cancellations)
        result['upgrade_submitted'] = True
        actual = _verify_level(vision, folder, result, desired, target, cancellations)
        if elite is None:
            caps = known.get('level_caps', [])
            phases = [phase for phase, cap in enumerate(caps) if cap == maximum]
            elite = phases[0] if len(phases) == 1 else None
        _confirmed_level(result, actual, elite, 'verified')
    except InterruptedError:
        result.update(executor='cancelled', game_stopped=False)
    except Exception as error:
        result.update(executor='error', error=str(error))
    finally:
        try:
            if record and result['confirmed_facts']:
                _record_level(result, key, name, folder)
        finally:
            write_compact_result(folder, result)
    return result
