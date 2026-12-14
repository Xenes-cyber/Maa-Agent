"""Inspect one selected operator without issuing training or equipment commands."""
import time
from uuid import uuid4

from .account import account_folder, update_operator_facts
from .leveling import NAME_ROI, locate_operator
from .training import confirm_identity
from .. import config
from ..artifacts import retention
from ..device.recognition.operator import management_button, module_inventory, operator_details
from ..execution import ownership
from ..execution.cancellation import check_cancel


def _known_operator(key, name):
    roster = config.read_json(account_folder(key) / 'roster.json')
    found = [row for row in roster['operators'] if row.get('name') == name]
    if len(found) != 1:
        raise ValueError('Inspection needs one matching operator in the selected account')
    return found[0]


def _read_detail(vision, known, folder, index, cancellations):
    check_cancel(cancellations)
    observation = vision.observe(evidence_dir=folder, name=f'detail-{index}', detail='state')
    identity = confirm_identity(vision, observation, known['name'], NAME_ROI, metadata=known)
    facts = operator_details(observation, vision.last_image)
    return {'identity': identity, 'facts': facts, 'manage': management_button(observation),
            'screenshot': observation.get('screenshot'),
            'observed_at': observation.get('observed_at')}


def _confirmed(first, second):
    facts = {}
    if first.get('skill_level') is not None and first['skill_level'] == second.get('skill_level'):
        facts['skill_level'] = first['skill_level']
    if 'masteries' in first and 'masteries' in second:
        levels = [a if a == b else None for a, b in zip(first['masteries'], second['masteries'])]
        if any(value is not None for value in levels):
            facts['masteries'] = levels
    modules = {code: value for code, value in first.get('modules', {}).items()
               if second.get('modules', {}).get(code) == value}
    if modules:
        facts['modules'] = modules
    return facts


def _read_cards(vision, known, folder, frames, cancellations):
    from ..device.vision import wait
    a, b = (row['manage'] for row in frames)
    if not a or not b or any(abs(x - y) > 6 for x, y in zip(a['box'], b['box'])):
        raise ValueError('module_entry_not_verified: expected a stable management button')
    check_cancel(cancellations)
    vision.click_match(b)
    for index, delay in enumerate((.8, .25), 1):
        time.sleep(delay)
        check_cancel(cancellations)
        obs = vision.observe(evidence_dir=folder, name=f'modules-{index}', detail='state')
        modules = module_inventory(obs, vision.last_image, getattr(vision, 'identity_words', None))
        frames.append({'facts': {'modules': modules}, 'screenshot': obs.get('screenshot'),
                       'observed_at': obs.get('observed_at')})
    check_cancel(cancellations)
    wait(vision.controller.post_click_key(4))  # Android Back, only on two verified module screens.
    time.sleep(.7)
    check_cancel(cancellations)
    returned = vision.observe(evidence_dir=folder, name='returned', detail='state')
    confirm_identity(vision, returned, known['name'], NAME_ROI, metadata=known)
    modules = _confirmed(frames[-2]['facts'], frames[-1]['facts']).get('modules', {})
    if not modules:
        raise ValueError('module_levels_not_verified: no consistent module levels')
    return modules


def inspect_operator(settings, name, key='current', *, role=None, from_current=False, full=False, timeout=180):
    from ..device.vision import Vision
    if type(timeout) is not int or timeout < 1:
        raise ValueError('Inspection timeout must be positive')
    known = _known_operator(key, name)
    if known.get('special_training') and not from_current:
        raise ValueError('special_training_required: open the correct operator first')
    folder = config.RUNS / uuid4().hex
    cancellations = (folder / 'cancel',)
    context = {'kind': 'inspect-operator', 'operator': name, 'account': key}
    result = {'run_id': folder.name, 'context': context, 'executor': 'running',
              'evidence_dir': str(folder), 'confirmed_facts': {}, 'conflicts': []}
    with ownership.device_lock(), retention.retention_scope(settings.data / 'debug'):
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
                    raise ValueError('operator_page_not_verified: native selection failed')
            check_cancel(cancellations)
            vision = Vision(settings, operator_level=True, readonly=not full)
            first = _read_detail(vision, known, folder, 1, cancellations)
            time.sleep(.25)
            second = _read_detail(vision, known, folder, 2, cancellations)
            facts = _confirmed(first['facts'], second['facts'])
            frames = [first, second]
            if full:
                try:
                    cards = _read_cards(vision, known, folder, frames, cancellations)
                    result['returned_to_operator'] = True
                    modules = facts.setdefault('modules', {})
                    for code, level in cards.items():
                        if code in modules and modules[code] != level:
                            result['conflicts'].append('modules.' + code)
                            del modules[code]
                        else:
                            modules[code] = level
                    if not modules:
                        del facts['modules']
                except InterruptedError:
                    raise
                except Exception as error:
                    result.update(error=str(error), next='inspect_module_page')
            evidence = folder / 'inspection.json'
            config.write_json(evidence, {'operator': name, 'frames': frames, 'confirmed': facts})
            check_cancel(cancellations)
            if not facts:
                raise ValueError(result.get('error') or 'operator_details_not_verified: no consistent readings')
            archive = update_operator_facts(key, name, facts, evidence, known.get('id'), inspection=True)
            result['archive'] = archive
            result['confirmed_facts'] = archive.get('facts', {})
            result['conflicts'].extend(archive.get('conflicts', []))
            if archive['status'] != 'updated':
                raise ValueError('operator_details_not_verified: ' + archive['reason'])
            result.update(executor='error' if result.get('error') else 'completed')
        except InterruptedError:
            result.update(executor='cancelled', game_stopped=False)
        except Exception as error:
            result.update(executor='error', error=str(error), next='inspect_operator_evidence')
        finally:
            config.write_json(folder / 'result.json', result)
    return result
