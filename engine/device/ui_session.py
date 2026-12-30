"""One connection for inspected, conditional JSONL game operations."""
import json
import math
import sys
import time
from uuid import uuid4

from ..artifacts.observations import compact
from ..artifacts.retention import retention_scope
from ..config import RUNS, write_json
from ..errors import InterventionRequired
from ..execution.cancellation import check_cancel
from ..execution.ownership import device_lock
from ..execution.runner import process_owner
from .actions import coordinate_action, screen_action, tap_text, validate_screen_action
from .labels import LabelMismatch, assertions, matching
from .regions import connected_regions


def color_targets(image, condition):
    import numpy as np
    roi = condition.get('roi')
    validate_screen_action({'type': 'Click', 'rect': roi})
    if roi == [0, 0, 1280, 720]:
        raise ValueError('Color recognition requires a control-specific ROI')
    x, y, width, height = roi
    crop = np.asarray(image)[y:y + height, x:x + width].astype('int16')
    b, g, r = crop[:, :, 0], crop[:, :, 1], crop[:, :, 2]
    if condition.get('color') == 'orange':
        mask = (r >= 190) & (g >= 70) & (g <= 215) & (b <= 120) & (r - g >= 20) & (g - b >= 25)
    elif condition.get('color') == 'blue':
        mask = (b >= 150) & (g >= 90) & (r <= 145) & (b - r >= 45)
    else:
        raise ValueError('Color recognition supports orange or blue')
    minimum, maximum = condition.get('min_area', 6), condition.get('max_area', 15000 if condition.get('color') == 'blue' else 300)
    if type(minimum) is not int or type(maximum) is not int or not 1 <= minimum <= maximum:
        raise ValueError('Color area bounds require positive integers')
    result = []
    for left, top, w, h, area in connected_regions(mask):
        if not minimum <= area <= maximum:
            continue
        ratio = area / (w * h)
        shape = condition.get('shape', 'rectangle' if condition.get('color') == 'blue' else 'diamond')
        if shape not in ('diamond', 'rectangle', 'any'):
            raise ValueError('Color shape uses diamond, rectangle or any')
        if shape == 'diamond' and not (.5 <= w / h <= 1.8 and .25 <= ratio <= .85):
            continue
        if shape == 'rectangle' and not (w / h >= 1.5 and ratio >= .6):
            continue
        result.append({'box': [x + left, y + top, w, h], 'area': area, 'fill_ratio': round(ratio, 3), 'color': condition['color']})
    return sorted(result, key=lambda value: (value['box'][1], value['box'][0]))


def condition_met(vision, observation, condition):
    if isinstance(condition, list):
        if not condition:
            raise ValueError('Visual conditions require at least one item')
        return all(condition_met(vision, observation, item) for item in condition)
    if not isinstance(condition, dict):
        raise ValueError('Visual conditions require an object or array')
    if 'all' in condition:
        if not condition['all']:
            raise ValueError('all requires visual conditions')
        return all(condition_met(vision, observation, item) for item in condition['all'])
    if 'any' in condition:
        if not condition['any']:
            raise ValueError('any requires visual conditions')
        return any(condition_met(vision, observation, item) for item in condition['any'])
    if 'state' in condition:
        return observation['state'] == condition['state']
    if 'color' in condition:
        return bool(color_targets(vision.last_image, condition))
    try:
        assertions(observation, [condition])
        return True
    except LabelMismatch:
        return False


def wait_seconds(value):
    if type(value) not in (int, float) or not 0 <= value <= 2**31 - 1 or not math.isfinite(value):
        raise ValueError('wait uses nonnegative seconds')
    return value


def wait_with_cancel(seconds, folder):
    """Keep the device owner responsive to cancellation during explicit UI delays."""
    paths = (folder / 'cancel',)
    check_cancel(paths)
    while seconds > 0:
        interval = min(.2, seconds)
        time.sleep(interval)
        check_cancel(paths)
        seconds -= interval


_INPUT_ACTIONS = ('click', 'swipe', 'clickword')


def _stop_policy(value):
    if type(value) is not bool:
        raise ValueError('stop_on_error uses true or false')
    return value


def _capture_request(vision, request, folder):
    action = request.get('action')
    if (folder / 'cancel').exists():
        raise InterruptedError('cancelled')
    if action not in ('observe', 'shot', 'targets', *_INPUT_ACTIONS):
        raise ValueError('Session actions use observe, shot, click, swipe, clickword, targets or close')
    if action == 'clickword' and (not isinstance(request.get('text'), str) or not request['text'].strip()):
        raise ValueError('clickword requires a nonempty text label')
    if action == 'click' and ('x' in request or 'y' in request):
        raise ValueError('Session click coordinates use "values": [x, y]')
    if action in _INPUT_ACTIONS:
        check_cancel((folder / 'cancel',))

    detail = request.get('detail', 'full' if request.get('full') else 'state')
    if detail not in ('full', 'state', 'pixels'):
        raise ValueError('Session detail uses full, state or pixels')
    if (action in _INPUT_ACTIONS or 'expect_state' in request) and detail == 'pixels':
        detail = 'state'
    if action == 'targets' and 'color' in request and not any(
            request.get(key) for key in ('before', 'when', 'expect_state', 'full', 'detail')):
        detail = 'pixels'
    if detail == 'pixels' and callable(getattr(vision, 'pixels', None)):
        return vision.pixels(save=action == 'shot', evidence_dir=folder), True
    frame = vision.observe(save=action == 'shot', evidence_dir=folder, detail='full' if detail == 'full' else 'state')
    return frame, False


def _text_targets(before, request, labels):
    validate_screen_action({'type': 'Click', 'rect': request.get('roi')})
    return matching(before, labels, request['roi'], request.get('min_score', .85), request.get('match', 'exact'))


def expected_states(request):
    """An omitted assertion is allowed. An empty or malformed assertion is not."""
    if 'expect_state' not in request:
        return ()
    expected = request['expect_state']
    states = expected if isinstance(expected, list) else [expected]
    if not states or any(not isinstance(state, str) or not state.strip() for state in states):
        raise ValueError('expect_state requires a state name or a nonempty list of names')
    return tuple(states)


def _apply_request(vision, request, before, folder):
    """Validate visual evidence before any input. Only a target query returns matches."""
    action = request['action']
    checked = assertions(before, request.get('before', []))
    if action in _INPUT_ACTIONS and not any(request.get(key) for key in ('before', 'expect_state', 'when')):
        raise ValueError('Session input requires before, expect_state or when visual evidence')
    delay = wait_seconds(request.get('wait', 0))
    if action in _INPUT_ACTIONS:
        check_cancel((folder / 'cancel',))
    targets = None
    if action == 'targets':
        if 'color' in request:
            targets = color_targets(vision.last_image, request)
        else:
            targets = _text_targets(before, request, request.get('any_of', [request.get('text', '')]))
    elif action == 'clickword':
        if request.get('roi') is None:
            tap_text(vision, before, request['text'])
        else:
            found = sorted(_text_targets(before, request, [request['text']]), key=lambda w: (w['box'][1], w['box'][0]))
            index = request.get('index', 0)
            if type(index) is not int or not 0 <= index < len(found):
                raise InterventionRequired('word_target_not_verified: select an existing text target in the ROI')
            check_cancel((folder / 'cancel',))
            vision.click_match(found[index])
    elif action in ('click', 'swipe'):
        screen_action(vision, coordinate_action(action, request.get('values', [])))
    if delay:
        wait_with_cancel(delay, folder)
    return checked, targets


def _request_error(request, error, latest, halt_on_error, result):
    from ..errors import error_code
    code, status = error_code(error)
    request = request if isinstance(request, dict) else {}
    summary = compact(latest) if latest else None
    response = {'request_id': request.get('request_id'), 'error': str(error), 'error_code': code,
                'exit_code': status, 'observation': latest if latest and request.get('full') else summary}
    if isinstance(error, LabelMismatch):
        response['assertion'] = error.evidence
    if halt_on_error:
        result.update(executor='error', error=str(error), error_code=code, exit_code=status,
                      stopped_after_error=True, last_observation=summary)
        response.update(closed=True, stopped_after_error=True)
    return response


def _serve_requests(vision, folder, source, emit, stop_on_error, result):
    from .ui import enforce_ui_input_guard

    def skipped(request, frame, **extra):
        summary = compact(frame)
        result['last_observation'] = summary
        write_json(folder / 'result.json', result)
        emit({'request_id': request.get('request_id'), 'executor': 'completed', 'skipped': True,
              'observation': frame if request.get('full') else summary, **extra})

    for raw_line in source:
        line = raw_line.lstrip('\ufeff')
        if not line.strip():
            continue
        request = latest = None
        halt_on_error = stop_on_error
        try:
            request = json.loads(line)
            if not isinstance(request, dict):
                raise ValueError('Session requests require a JSON object')
            halt_on_error = _stop_policy(request.get('stop_on_error', False)) or stop_on_error
            if request.get('action') == 'close':
                emit({'request_id': request.get('request_id'), 'executor': 'completed', 'closed': True})
                break
            states = expected_states(request)
            latest, pixel_mode = _capture_request(vision, request, folder)
            check_cancel((folder / 'cancel',))
            if request.get('when') is not None and not condition_met(vision, latest, request['when']):
                skipped(request, latest)
                continue
            # A transient unknown page may have resolved between two requests. Never replay
            # the input on the new page. Explicit stop-on-error sessions retain strict checks.
            if request['action'] in _INPUT_ACTIONS:
                enforce_ui_input_guard(latest, request['action'])
            if states and latest['state'] not in states:
                if halt_on_error or states != ('unknown',):
                    raise InterventionRequired(
                        f"session_state_not_verified: observed {latest['state']}, inspect the current observation")
                skipped(request, latest, reason='state_mismatch', expect_state=request['expect_state'])
                continue
            checked, targets = _apply_request(vision, request, latest, folder)
            if request['action'] in _INPUT_ACTIONS:
                latest = vision.pixels() if pixel_mode else vision.observe(save=False, detail='state')
            check_cancel((folder / 'cancel',))
            assertions(latest, request.get('after', []))
            summary = compact(latest)
            response = {'request_id': request.get('request_id'), 'executor': 'completed', 'assertions': checked,
                        'observation': latest if request.get('full') else summary}
            if targets is not None:
                response['targets'] = targets
            emit(response)
            result['requests'] += 1
            result['last_observation'] = summary
            write_json(folder / 'result.json', result)
        except InterruptedError:
            raise
        except Exception as error:
            emit(_request_error(request, error, latest, halt_on_error, result))
            if halt_on_error:
                break


def session(settings, *, vision=None, input_stream=None, output_stream=None, stop_on_error=False):
    from .vision import Vision
    source, output = input_stream or sys.stdin, output_stream or sys.stdout
    _stop_policy(stop_on_error)
    if input_stream is None and (reconfigure := getattr(source, 'reconfigure', None)):
        reconfigure(encoding='utf-8')
    folder = RUNS / uuid4().hex
    result = {'run_id': folder.name, 'executor': 'running', 'requests': 0, 'evidence_dir': str(folder)}

    def emit(value):
        output.write(json.dumps(value, ensure_ascii=False) + '\n')
        output.flush()

    with device_lock(settings), retention_scope(settings.data / 'debug'):
        vision = vision or Vision(settings)
        write_json(folder / 'request.json', {'context': {'kind': 'ui-session'}, 'stop_on_error': stop_on_error,
                                             'owner': process_owner()})
        write_json(folder / 'result.json', result)
        emit({'protocol': 'maa-agent-ui/1', 'stop_on_error': stop_on_error, **result})
        try:
            _serve_requests(vision, folder, source, emit, stop_on_error, result)
            if result['executor'] == 'running':
                result['executor'] = 'completed'
        except InterruptedError:
            result.update(executor='cancelled', game_stopped=False)
            emit({'executor': 'cancelled', 'run_id': folder.name})
        except (OSError, ValueError) as error:
            result.update(executor='error', error=str(error), next='inspect_session_transport')
        finally:
            write_json(folder / 'result.json', result)
    return result
