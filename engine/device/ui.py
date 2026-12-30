"""Read-only page waits and batches of screen operations on one connection."""
import time
from contextlib import nullcontext
from uuid import uuid4

from ..artifacts.observations import (
    compact,
    public_frame,
    save_public_observation,
    write_compact_result,
)
from ..artifacts.retention import retention_scope
from ..config import RUNS, Settings, read_json, write_json
from ..errors import InterventionRequired, task_error
from ..execution.cancellation import check_cancel
from ..execution.ownership import device_lock
from ..execution.runner import process_owner
from .actions import (
    attach_label_evidence,
    coordinate_action,
    screen_action,
    tap_text,
    validate_screen_action,
)
from .labels import assertions
from .ui_session import condition_met, expected_states, wait_seconds, wait_with_cancel


def wait_state_timeout(request, result):
    """Report the latest completed read even when SDK setup or a capture blocks."""
    result.update(executor='timed_out', error_code='timeout', error='wait_state_timeout: reached the target page wait limit',
                  matched=False, input_status='not_sent', target_states=request['values'],
                  last_state=result.get('last_state'), seen_states=result.get('seen_states', []),
                  attempts=result.get('attempts', 0), elapsed_seconds=round(time.monotonic() - request['started'], 3))


def wait_state(vision, folder, request, result, publish):
    """Poll one read-only controller and save only the frame that matched."""
    targets, started = request['values'], request['started']
    deadline = started + request['timeout']
    paths = (folder / 'cancel',)
    result.update(phase='observing', matched=False, target_states=targets, attempts=0, seen_states=[])
    publish()
    while time.monotonic() < deadline:
        check_cancel(paths)
        frame = vision.observe(save=False, detail='state')
        check_cancel(paths)
        state = frame['state']
        result['attempts'] += 1
        result['last_state'] = state
        if state not in result['seen_states']:
            result['seen_states'].append(state)
        now = time.monotonic()
        if state in targets and now <= deadline:
            public, image = public_frame(vision, frame, include_image=request['save_last'])
            if request['save_last']:
                save_public_observation(image, public, folder, vision.settings.data / 'debug', name='after')
            result.update(executor='completed', phase='completed', matched=True, state=state, observation=public,
                          elapsed_seconds=round(now - started, 3))
            return
        publish()
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(request['interval'], remaining))
    wait_state_timeout(request, result)


_GUARDED_BLOCKED_STATES = ('android_desktop', 'sanity_prompt', 'auto_deploy_save_prompt')


def enforce_ui_input_guard(observation: object, action: str) -> None:
    """Refuse raw UI inputs on desktop, sanity-refill, and proxy-save modals."""
    if not isinstance(observation, dict):
        return
    state = observation.get('state')
    if state in _GUARDED_BLOCKED_STATES:
        raise InterventionRequired(
            f'guarded_input_blocked: raw {action} is refused on {state}; '
            'use dedicated workflow commands instead'
        )


def fast_click_group(vision, steps, folder, result):
    from .vision import wait
    paths = (folder / 'cancel',)
    check_cancel(paths)
    before = vision.observe(evidence_dir=folder, name='before')
    result['before'] = before
    result['last_observation'] = before
    check_cancel(paths)
    if before['state'] in _GUARDED_BLOCKED_STATES:
        raise InterventionRequired('fast_click_page_not_verified: resolve this modal through its explicit workflow')
    if (states := expected_states(steps[0])) and before['state'] not in states:
        raise InterventionRequired('fast_click_page_not_verified: inspect the group starting page')
    result['before_assertions'] = assertions(before, steps[0].get('before', []))
    for index, step in enumerate(steps):
        check_cancel(paths)
        action = coordinate_action('click', step['values'])
        x, y, width, height = action['rect']
        wait(vision.controller.post_click(x + width // 2, y + height // 2))
        result['steps'].append({'index': index, 'action': 'click', 'values': step['values']})
        wait_with_cancel(step.get('wait', .1), folder)
    check_cancel(paths)
    after = vision.observe(evidence_dir=folder, name='after')
    result['last_observation'] = after
    check_cancel(paths)
    result['after_assertions'] = assertions(after, steps[-1].get('after', []))
    result['executor'] = 'completed'


def _validate_batch_coordinates(step):
    action = step['action']
    values = step.get('values')
    expected = (2,) if action == 'click' else (4, 5)
    if not isinstance(values, list) or len(values) not in expected:
        raise ValueError(
            'Batch click/swipe requires a "values" integer list, e.g. '
            '{"action": "click", "values": [640, 360]} or '
            '{"action": "swipe", "values": [1000, 360, 400, 360, 500]}'
        )
    coordinate_action(action, values)


def _sleep_seconds(step):
    fields = set(step) - {'action'}
    if fields == {'values'} and isinstance(step['values'], list) and len(step['values']) == 1:
        value = step['values'][0]
    elif fields in ({'wait'}, {'seconds'}):
        value = step.get('seconds', step.get('wait'))
    else:
        raise ValueError('Use {"action":"sleep","seconds":1} without extra fields')
    return wait_seconds(value)


def batch(settings, source, *, fast_clicks=False, save_last=False):
    from .vision import Vision
    if type(fast_clicks) is not bool:
        raise ValueError('fast_clicks requires an explicit boolean')
    if type(save_last) is not bool:
        raise ValueError('save_last requires an explicit boolean')
    steps = read_json(source)
    if not isinstance(steps, list) or not steps:
        raise ValueError('ui batch requires a JSON array of screen operations')
    for step in steps:
        if not isinstance(step, dict) or step.get('action') not in ('shot', 'click', 'swipe', 'clickword', 'sleep'):
            raise ValueError(
                'Batch actions support shot, click, swipe, clickword and sleep; '
                'for coordinates use {"action": "click", "values": [640, 360]}'
            )
        if step['action'] == 'sleep':
            _sleep_seconds(step)
            continue
        if step['action'] in ('click', 'swipe'):
            _validate_batch_coordinates(step)
        elif step['action'] == 'clickword' and (not isinstance(step.get('text'), str) or not step['text'].strip()):
            raise ValueError('clickword requires one exact text label')
        for label in step.get('before', []) + step.get('after', []):
            validate_screen_action({'type': 'Click', 'rect': label.get('roi', [0, 0, 1280, 720])})
        expected_states(step)
        wait_seconds(step.get('wait', 0))
    if fast_clicks:
        if not (steps[0].get('before') or steps[0].get('expect_state')):
            raise ValueError('Fast clicks require a starting-page assertion or expected state')
        for index, step in enumerate(steps):
            if step['action'] != 'click' or step.get('when') is not None:
                raise ValueError('Fast clicks support one same-page coordinate group')
            if index > 0 and (step.get('before') or step.get('expect_state')) or index < len(steps) - 1 and step.get('after'):
                raise ValueError('Per-step checks use normal ui batch; fast mode keeps group-start and group-end checks')
    needs_input = any(step['action'] not in ('shot', 'sleep') for step in steps)
    needs_capture = save_last or any(step['action'] != 'sleep' for step in steps)
    if needs_capture and settings is None:
        settings = Settings.load()
    folder = RUNS / uuid4().hex
    result = {'run_id': folder.name, 'executor': 'running', 'steps': [], 'evidence_dir': str(folder)}
    with (device_lock(settings) if needs_input else nullcontext(),
          retention_scope(settings.data / 'debug') if needs_capture else nullcontext()):
        request = {'context': {'kind': 'ui-batch'}, 'steps': steps, 'fast_clicks': fast_clicks, 'owner': process_owner()}
        if save_last:
            request['save_last'] = True
        write_json(folder / 'request.json', request)
        write_json(folder / 'result.json', result)
        latest = None
        try:
            if fast_clicks:
                fast_click_group(Vision(settings), steps, folder, result)
                return result
            vision = None
            for index, step in enumerate(steps):
                check_cancel((folder / 'cancel',))
                action = step['action']
                save_after = save_last and index == len(steps) - 1 and action != 'shot'
                if action == 'sleep':
                    duration = _sleep_seconds(step)
                    wait_with_cancel(duration, folder)
                    record = {'index': index, 'action': 'sleep', 'seconds': duration}
                    if save_after:
                        vision = vision or Vision(settings, readonly=True)
                        latest = vision.observe(save=True, evidence_dir=folder, name=f'step-{index}-after')
                        check_cancel((folder / 'cancel',))
                        record['observation'] = latest
                    result['steps'].append(record)
                    write_json(folder / 'result.json', result)
                    continue
                if vision is None:
                    vision = Vision(settings) if needs_input else Vision(settings, readonly=True)
                before = vision.observe(save=action == 'shot', evidence_dir=folder, name=f'step-{index}')
                latest = before
                check_cancel((folder / 'cancel',))
                if step.get('when') is not None and not condition_met(vision, before, step['when']):
                    if save_after:
                        # Keep the exact frame that failed the condition, including its UID masks.
                        before, image = public_frame(vision, before, include_image=True)
                        save_public_observation(image, before, folder, settings.data / 'debug', name=f'step-{index}-after')
                        latest = before
                    result['steps'].append({'index': index, 'action': action, 'skipped': True, 'observation': before})
                    continue
                if action != 'shot':
                    enforce_ui_input_guard(before, action)
                if (states := expected_states(step)) and before['state'] not in states:
                    raise ValueError(f'Step {index}: expected {step["expect_state"]}, observed {before["state"]}')
                before_assertions = assertions(before, step.get('before', []))
                check_cancel((folder / 'cancel',))
                if action == 'clickword':
                    tap_text(vision, before, step['text'])
                elif action in ('click', 'swipe'):
                    screen_action(vision, coordinate_action(action, step['values']))
                if step.get('wait'):
                    wait_with_cancel(step['wait'], folder)
                if action == 'shot':
                    after = before
                elif save_after:
                    after = vision.observe(save=True, evidence_dir=folder, name=f'step-{index}-after')
                else:
                    after = vision.observe(save=False)
                latest = after
                check_cancel((folder / 'cancel',))
                after_assertions = assertions(after, step.get('after', []))
                result['steps'].append({'index': index, 'action': action, 'observation': after,
                                        'assertions': {'before': before_assertions, 'after': after_assertions}})
                write_json(folder / 'result.json', result)
            if save_last:
                result['last_observation'] = latest
            result['executor'] = 'completed'
        except InterruptedError:
            result.update(executor='cancelled', last_observation=latest or result.get('last_observation'))
        except Exception as error:
            result.update(executor='error', **task_error(error), failed_step=len(result['steps']),
                          last_observation=latest or result.get('last_observation'))
            attach_label_evidence(result, error)
        finally:
            write_json(folder / 'result.json', result)
    return result


def guarded_input(settings, action: str, values: list[int], *, expect_state: str | None = None, delay: float = 0):
    """Guarded low-level tap/swipe for ad-hoc popups; blocks desktop, sanity refills, and proxy-save prompts."""
    from .vision import Vision

    wait_seconds(delay)
    kind = 'click' if action == 'tap' else action
    checked = coordinate_action(kind, values)
    folder = RUNS / uuid4().hex
    result: dict = {
        'run_id': folder.name,
        'executor': 'running',
        'context': {'kind': f'guarded-{action}', 'values': values,
                    **({'expect_state': expect_state} if expect_state else {})},
        'input_status': 'not_sent',
        'evidence_dir': str(folder),
    }
    with device_lock(settings), retention_scope(settings.data / 'debug'):
        write_json(folder / 'request.json', {'context': result['context'], 'owner': process_owner()})
        write_compact_result(folder, result)
        try:
            check_cancel((folder / 'cancel',))
            vision = Vision(settings)
            before = vision.observe(evidence_dir=folder, name='before')
            result['before'] = before
            check_cancel((folder / 'cancel',))
            enforce_ui_input_guard(before, action)
            if expect_state and before['state'] != expect_state:
                raise InterventionRequired(
                    f"guarded_input_state_mismatch: expected {expect_state}, observed {before['state']}"
                )
            result['input_status'] = 'uncertain'
            write_compact_result(folder, result)
            check_cancel((folder / 'cancel',))
            screen_action(vision, checked)
            result['input_status'] = 'completed'
            if delay:
                wait_with_cancel(delay, folder)
            after = vision.observe(evidence_dir=folder, name='after')
            check_cancel((folder / 'cancel',))
            result.update(executor='completed', after=after, before_state=before['state'], state=after['state'])
        except InterruptedError:
            result.update(executor='cancelled', game_stopped=False)
        except Exception as error:
            result.update(executor='error', **task_error(error))
        finally:
            write_compact_result(folder, result)
    return result


def compact_batch(result: dict) -> dict:
    value = compact(result)
    for step in value.get('steps', []):
        if 'observation' not in step:
            continue
        observation = step.get('observation', {})
        step['observation'] = {key: observation.get(key) for key in ('state', 'observed_at', 'screenshot')}
    latest = result.get('last_observation') or next(
        (step['observation'] for step in reversed(result.get('steps', [])) if 'observation' in step), None)
    if latest is not None:
        value['last_observation'] = latest
    return value
