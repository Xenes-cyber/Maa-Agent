"""Inspect one selected operator without issuing training or equipment commands."""
import time
from contextlib import ExitStack
from uuid import uuid4

from .. import config
from ..artifacts import retention
from ..device.recognition.operator import (
    ModulePageNotVerified,
    management_button,
    module_inventory,
    operator_details,
)
from ..errors import InterventionRequired
from ..execution import ownership
from ..execution.cancellation import check_cancel
from .account import checked_roster, update_operator_facts
from .leveling import NAME_ROI, locate_operator
from .training import confirm_identity


def _known_operator(key, name):
    roster = checked_roster(key)
    found = [row for row in roster['operators'] if row.get('name') == name]
    if len(found) != 1:
        raise ValueError('Inspection needs one matching operator in the selected account')
    return found[0]


def _read_detail(vision, known, folder, index, cancellations):
    check_cancel(cancellations)
    observation = vision.observe(evidence_dir=folder, name=f'detail-{index}', detail='state')
    identity = confirm_identity(vision, observation, known['name'], NAME_ROI, metadata=known, image=vision.last_image)
    facts = operator_details(observation, vision.last_image)
    return {'identity': identity, 'facts': facts, 'manage': management_button(observation),
            'screenshot': observation.get('screenshot'),
            'observed_at': observation.get('observed_at')}


def _confirmed(first, second, conflicts):
    def agree(field, a, b):
        if a is None or b is None:
            return False
        if a != b:
            conflicts.append(field)
            return False
        return True

    facts = {}
    if agree('skill_level', first.get('skill_level'), second.get('skill_level')):
        facts['skill_level'] = first['skill_level']
    if 'masteries' in first and 'masteries' in second:
        levels = [a if agree(f'masteries.{i}', a, b) else None
                  for i, (a, b) in enumerate(zip(first['masteries'], second['masteries'], strict=False), 1)]
        if any(value is not None for value in levels):
            facts['masteries'] = levels
    modules = {code: value for code, value in first.get('modules', {}).items()
               if agree('modules.' + code, value, second.get('modules', {}).get(code))}
    if modules:
        facts['modules'] = modules
    return facts


def _module_frames(vision, folder, cancellations):
    """Allow a short transition, then require two consecutive verified frames."""
    deadline = time.monotonic() + 2.5
    pair = []
    for attempt in range(1, 12):
        check_cancel(cancellations)
        time.sleep(.25)
        check_cancel(cancellations)
        obs = vision.observe(evidence_dir=folder, name=f'modules-{attempt}', detail='state')
        check_cancel(cancellations)
        try:
            modules = module_inventory(obs, vision.last_image, getattr(vision, 'identity_words', None))
        except ModulePageNotVerified:
            pair.clear()
            if time.monotonic() >= deadline:
                raise
            continue
        pair.append({'facts': {'modules': modules}, 'screenshot': obs.get('screenshot'),
                     'observed_at': obs.get('observed_at')})
        if len(pair) == 2:
            return pair
    raise ModulePageNotVerified('module_page_not_verified: no stable pair of module frames')


def _read_cards(vision, known, folder, frames, cancellations):
    from ..device.vision import wait
    a, b = (row['manage'] for row in frames)
    if not a or not b or any(abs(x - y) > 6 for x, y in zip(a['box'], b['box'], strict=False)):
        raise InterventionRequired('module_entry_not_verified: expected a stable management button')
    check_cancel(cancellations)
    vision.click_match(b)
    frames.extend(_module_frames(vision, folder, cancellations))
    check_cancel(cancellations)
    wait(vision.controller.post_click_key(4))  # Android Back, only on two verified module screens.
    time.sleep(.7)
    check_cancel(cancellations)
    returned = vision.observe(evidence_dir=folder, name='returned', detail='state')
    confirm_identity(vision, returned, known['name'], NAME_ROI, metadata=known, image=vision.last_image)


def _merge_cards(frames, facts, conflicts):
    cards = _confirmed(frames[-2]['facts'], frames[-1]['facts'], conflicts).get('modules', {})
    equipped = facts.pop('modules', {})
    for code, level in cards.items():
        if code in equipped and equipped[code] != level:
            conflicts.append('modules.' + code)
    accepted = {code: level for code, level in (equipped | cards).items() if 'modules.' + code not in conflicts}
    if accepted:
        facts['modules'] = accepted
    if not cards:
        raise InterventionRequired('module_levels_not_verified: no consistent module levels')


def _requested_facts(facts, fields, known):
    """Do not change unrelated observations just because they appear in the same frame."""
    values = {}
    requested = set(fields)
    needs_rank = known.get('skill_level') is None and any(f.startswith('masteries.') for f in requested)
    if 'skill_level' in facts and (needs_rank or 'skill_level' in requested):
        values['skill_level'] = facts['skill_level']
    levels = [value if f'masteries.{i}' in requested else None
              for i, value in enumerate(facts.get('masteries', []), 1)]
    if any(value is not None for value in levels):
        values['masteries'] = levels
    modules = {code: value for code, value in facts.get('modules', {}).items()
               if 'modules.' + code.rsplit('-', 1)[-1].upper() in requested}
    if modules:
        values['modules'] = modules
    return values


def inspect_operator(settings, name, key='current', *, role=None, from_current=False, full=False, timeout=180,
                     parent=None, expected_id=None, fields=None):
    from ..device.vision import Vision
    if type(timeout) is not int or timeout < 1:
        raise ValueError('Inspection timeout must be positive')
    known = _known_operator(key, name)
    if expected_id is not None and known.get('id') != expected_id:
        raise InterventionRequired('identity_not_verified: roster changed since the batch was planned')
    if known.get('special_training') and not from_current:
        raise InterventionRequired('special_training_required: open the correct operator first')
    folder = config.RUNS / uuid4().hex
    cancellations = (folder / 'cancel',) + ((parent / 'cancel',) if parent else ())
    context = {'kind': 'inspect-operator', 'operator': name, 'account': key}
    result = {'run_id': folder.name, 'context': context, 'executor': 'running',
              'evidence_dir': str(folder), 'confirmed_facts': {}, 'conflicts': []}
    with ExitStack() as stack:
        if parent is None:  # A batch already holds both for the whole queue.
            stack.enter_context(ownership.device_lock(settings, account=key))
            stack.enter_context(retention.retention_scope(settings.data / 'debug'))
        config.write_json(folder / 'request.json', {'context': context, 'from_current': from_current, 'full': full})
        config.write_json(folder / 'result.json', result)
        try:
            check_cancel(cancellations)
            if not from_current:
                located = locate_operator(settings, name, role, folder, timeout, cancellations)
                result['locate'] = located
                if located['executor'] == 'cancelled':
                    raise InterruptedError
                if located['executor'] != 'completed':
                    raise InterventionRequired('operator_page_not_verified: native selection failed')
            check_cancel(cancellations)
            vision = Vision(settings, operator_level=True, readonly=not full and parent is None)
            first = _read_detail(vision, known, folder, 1, cancellations)
            time.sleep(.25)
            second = _read_detail(vision, known, folder, 2, cancellations)
            facts = _confirmed(first['facts'], second['facts'], result['conflicts'])
            frames = [first, second]
            if full:
                try:
                    _read_cards(vision, known, folder, frames, cancellations)
                    result['returned_to_operator'] = True
                    _merge_cards(frames, facts, result['conflicts'])
                except InterruptedError:
                    raise
                except Exception as error:
                    result.update(error=str(error), next='inspect_module_page')
            if fields is not None:
                facts = _requested_facts(facts, fields, known)
            evidence = folder / 'inspection.json'
            config.write_json(evidence, {'operator': name, 'frames': frames, 'confirmed': facts})
            check_cancel(cancellations)
            if facts:
                archive = update_operator_facts(key, name, facts, evidence, known.get('id'), inspection=True)
                result['archive'] = archive
                result['confirmed_facts'] = archive.get('facts', {})
                result['conflicts'].extend(archive.get('conflicts', []))
                if archive['status'] != 'updated':
                    raise ValueError('operator_details_not_verified: ' + archive['reason'])
            elif parent is None or result.get('error'):
                raise ValueError(result.get('error') or 'operator_details_not_verified: no consistent readings')
            if parent is not None and not result.get('error'):
                check_cancel(cancellations)
                vision.home(evidence_dir=folder, name='home', cancel_paths=cancellations)
                result['returned_home'] = True
            result.update(executor='error' if result.get('error') else 'completed')
        except InterruptedError:
            result.update(executor='cancelled', game_stopped=False)
        except Exception as error:
            result.update(executor='error', error=str(error), next='inspect_operator_evidence')
        finally:
            config.write_json(folder / 'result.json', result)
    return result
