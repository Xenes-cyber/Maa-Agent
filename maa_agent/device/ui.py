"""Batch screen operations reuse one controller, OCR resource and device lock."""
import json
from pathlib import Path
from uuid import uuid4
from ..config import RUNS, write_json
from ..battle.copilot import validate_screen_action
from ..execution.runner import device_lock
from ..artifacts.retention import retention_scope
from ..accounts.training import screen_action, check_labels
from ..battle.workflow import tap_text
from ..execution.cancellation import check_cancel


def coordinate_action(action, values):
    if any(type(value) is not int for value in values):
        raise ValueError('Screen coordinates and duration require integers')
    if action == 'click' and len(values) == 2:
        result = {'type': 'Click', 'rect': values + [1, 1]}
    elif action == 'swipe' and len(values) in (4, 5):
        result = {'type': 'Swipe', 'begin': values[:2] + [1, 1], 'end': values[2:4] + [1, 1],
                  'duration': values[4] if len(values) == 5 else 500}
    else:
        raise ValueError('Use click X Y or swipe X1 Y1 X2 Y2 [MILLISECONDS]')
    validate_screen_action(result)
    return result


def fast_click_group(vision, steps, folder, result):
    import time
    from .vision import wait
    paths = (folder / 'cancel',)
    check_cancel(paths)
    before = vision.observe(evidence_dir=folder, name='before')
    result['before'] = before
    result['last_observation'] = before
    check_cancel(paths)
    if before['state'] in ('sanity_prompt', 'auto_deploy_save_prompt'):
        raise ValueError('fast_click_page_not_verified: resolve this modal through its explicit workflow')
    if steps[0].get('expect_state') and before['state'] != steps[0]['expect_state']:
        raise ValueError('fast_click_page_not_verified: inspect the group starting page')
    result['before_assertions'] = check_labels(before, steps[0].get('before', []))
    for index, step in enumerate(steps):
        check_cancel(paths)
        action = coordinate_action('click', step['values'])
        x, y, width, height = action['rect']
        wait(vision.controller.post_click(x + width // 2, y + height // 2))
        result['steps'].append({'index': index, 'action': 'click', 'values': step['values']})
        time.sleep(step.get('wait', .1))
    check_cancel(paths)
    after = vision.observe(evidence_dir=folder, name='after')
    result['last_observation'] = after
    check_cancel(paths)
    result['after_assertions'] = check_labels(after, steps[-1].get('after', []))
    result['executor'] = 'completed'


def batch(settings, source, *, fast_clicks=False):
    from .vision import Vision
    if type(fast_clicks) is not bool:
        raise ValueError('fast_clicks requires an explicit boolean')
    steps = json.loads(Path(source).read_text(encoding='utf-8-sig'))
    if not isinstance(steps, list) or not steps:
        raise ValueError('ui batch requires a JSON array of screen operations')
    for step in steps:
        if not isinstance(step, dict) or step.get('action') not in ('shot', 'click', 'swipe', 'clickword'):
            raise ValueError('Batch actions support shot, click, swipe and clickword')
        if step['action'] in ('click', 'swipe'):
            coordinate_action(step['action'], step.get('values', []))
        elif step['action'] == 'clickword' and (not isinstance(step.get('text'), str) or not step['text'].strip()):
            raise ValueError('clickword requires one exact text label')
        for label in step.get('before', []) + step.get('after', []):
            validate_screen_action({'type': 'Click', 'rect': label.get('roi', [0, 0, 1280, 720])})
        from .ui_session import wait_seconds
        wait_seconds(step.get('wait', 0))
    if fast_clicks:
        if not (steps[0].get('before') or steps[0].get('expect_state')):
            raise ValueError('Fast clicks require a starting-page assertion or expected state')
        for index, step in enumerate(steps):
            if step['action'] != 'click' or step.get('when') is not None:
                raise ValueError('Fast clicks support one same-page coordinate group')
            if index > 0 and (step.get('before') or step.get('expect_state')) or index < len(steps) - 1 and step.get('after'):
                raise ValueError('Per-step checks use normal ui batch; fast mode keeps group-start and group-end checks')
    folder = RUNS / uuid4().hex
    result = {'run_id': folder.name, 'executor': 'running', 'steps': [], 'evidence_dir': str(folder)}
    with device_lock(), retention_scope(settings.data / 'debug'):
        write_json(folder / 'request.json', {'context': {'kind': 'ui-batch'}, 'steps': steps, 'fast_clicks': fast_clicks})
        write_json(folder / 'result.json', result)
        latest = None
        try:
            vision = Vision(settings)
            if fast_clicks:
                fast_click_group(vision, steps, folder, result)
                return result
            for index, step in enumerate(steps):
                check_cancel((folder / 'cancel',))
                action = step['action']
                before = vision.observe(save=action == 'shot', evidence_dir=folder, name=f'step-{index}')
                latest = before
                check_cancel((folder / 'cancel',))
                if step.get('when') is not None:
                    from .ui_session import condition_met
                    if not condition_met(vision, before, step['when']):
                        result['steps'].append({'index': index, 'action': action, 'skipped': True, 'observation': before})
                        continue
                if step.get('expect_state') and before['state'] != step['expect_state']:
                    raise ValueError(f'Step {index}: expected {step["expect_state"]}, observed {before["state"]}')
                before_assertions = check_labels(before, step.get('before', []))
                check_cancel((folder / 'cancel',))
                if action == 'clickword':
                    tap_text(vision, before, step['text'])
                elif action in ('click', 'swipe'):
                    screen_action(vision, coordinate_action(action, step['values']))
                if step.get('wait'):
                    import time
                    time.sleep(step['wait'])
                after = before if action == 'shot' else vision.observe(save=False)
                latest = after
                check_cancel((folder / 'cancel',))
                after_assertions = check_labels(after, step.get('after', []))
                result['steps'].append({'index': index, 'action': action, 'observation': after,
                                        'assertions': {'before': before_assertions, 'after': after_assertions}})
                write_json(folder / 'result.json', result)
            else:
                result['executor'] = 'completed'
        except InterruptedError:
            result.update(executor='cancelled', last_observation=latest or result.get('last_observation'))
        except Exception as error:
            result.update(executor='error', error=str(error), failed_step=len(result['steps']),
                          last_observation=latest or result.get('last_observation'))
        finally:
            write_json(folder / 'result.json', result)
    return result


def compact_batch(result):
    from ..cli import compact
    value = compact(result)
    for step in value.get('steps', []):
        if 'observation' not in step:
            continue
        observation = step.get('observation', {})
        step['observation'] = {key: observation.get(key) for key in ('state', 'observed_at', 'screenshot')}
    latest = result.get('last_observation') or (result['steps'][-1]['observation'] if result.get('steps') else None)
    if latest is not None:
        value['last_observation'] = latest
    return value
