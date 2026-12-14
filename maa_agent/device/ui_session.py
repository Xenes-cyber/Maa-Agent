"""One connection for inspected, conditional JSONL game operations."""
import json
import math
import sys
import time
from uuid import uuid4
from ..config import RUNS, write_json
from ..execution.runner import device_lock
from ..artifacts.retention import retention_scope
from ..execution.cancellation import check_cancel
from .labels import assertions, LabelMismatch, matching


def color_targets(image, condition):
    import numpy as np
    from ..battle.copilot import validate_screen_action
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
    seen, result = set(), []
    for cy, cx in zip(*np.nonzero(mask)):
        point = (int(cx), int(cy))
        if point in seen:
            continue
        stack, component = [point], []
        seen.add(point)
        while stack:
            px, py = stack.pop()
            component.append((px, py))
            for nx, ny in ((px - 1, py), (px + 1, py), (px, py - 1), (px, py + 1)):
                if 0 <= nx < width and 0 <= ny < height and mask[ny, nx] and (nx, ny) not in seen:
                    seen.add((nx, ny))
                    stack.append((nx, ny))
        if not minimum <= len(component) <= maximum:
            continue
        left, right = min(p[0] for p in component), max(p[0] for p in component)
        top, bottom = min(p[1] for p in component), max(p[1] for p in component)
        w, h = right - left + 1, bottom - top + 1
        ratio = len(component) / (w * h)
        shape = condition.get('shape', 'rectangle' if condition.get('color') == 'blue' else 'diamond')
        if shape not in ('diamond', 'rectangle', 'any'):
            raise ValueError('Color shape uses diamond, rectangle or any')
        if shape == 'diamond' and not (.5 <= w / h <= 1.8 and .25 <= ratio <= .85):
            continue
        if shape == 'rectangle' and not (w / h >= 1.5 and ratio >= .6):
            continue
        result.append({'box': [x + left, y + top, w, h], 'area': len(component), 'fill_ratio': round(ratio, 3), 'color': condition['color']})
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
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError('wait uses nonnegative seconds')
    return value


def session(settings, *, vision=None, input_stream=None, output_stream=None, stop_on_error=False):
    from .vision import Vision
    from .ui import coordinate_action
    from ..accounts.training import screen_action
    from ..battle.workflow import tap_text
    from ..cli import compact
    from ..errors import error_code
    source, output = input_stream or sys.stdin, output_stream or sys.stdout
    if type(stop_on_error) is not bool:
        raise ValueError('stop_on_error uses true or false')
    if input_stream is None and hasattr(source, 'reconfigure'):
        source.reconfigure(encoding='utf-8')
    folder = RUNS / uuid4().hex
    result = {'run_id': folder.name, 'executor': 'running', 'requests': 0, 'evidence_dir': str(folder)}
    def emit(value):
        output.write(json.dumps(value, ensure_ascii=False) + '\n')
        output.flush()
    with device_lock(), retention_scope(settings.data / 'debug'):
        vision = vision or Vision(settings)
        write_json(folder / 'request.json', {'context': {'kind': 'ui-session'}, 'stop_on_error': stop_on_error})
        write_json(folder / 'result.json', result)
        emit({'protocol': 'maa-agent-ui/1', 'stop_on_error': stop_on_error, **result})
        try:
            for line in source:
                line = line.lstrip('\ufeff')
                if not line.strip():
                    continue
                request = None
                latest = None
                halt_on_error = stop_on_error
                try:
                    request = json.loads(line.lstrip('\ufeff'))
                    if not isinstance(request, dict):
                        raise ValueError('Session requests require a JSON object')
                    if 'stop_on_error' in request:
                        if type(request['stop_on_error']) is not bool:
                            raise ValueError('stop_on_error uses true or false')
                        halt_on_error = request['stop_on_error']
                    action = request.get('action')
                    if action == 'close':
                        emit({'request_id': request.get('request_id'), 'executor': 'completed', 'closed': True})
                        break
                    if (folder / 'cancel').exists():
                        raise InterruptedError('cancelled')
                    if action not in ('observe', 'shot', 'click', 'swipe', 'clickword', 'targets'):
                        raise ValueError('Session actions use observe, shot, click, swipe, clickword, targets or close')
                    if action == 'clickword' and (not isinstance(request.get('text'), str) or not request['text'].strip()):
                        raise ValueError('clickword requires a nonempty text label')
                    if action == 'click' and ('x' in request or 'y' in request):
                        raise ValueError('Session click coordinates use "values": [x, y]')
                    if action in ('click', 'swipe', 'clickword'):
                        check_cancel((folder / 'cancel',))
                    detail = request.get('detail', 'full' if request.get('full') else 'state')
                    if detail not in ('full', 'state', 'pixels'):
                        raise ValueError('Session detail uses full, state or pixels')
                    if action == 'targets' and 'color' in request and not any(request.get(key) for key in ('before', 'when', 'expect_state', 'full', 'detail')):
                        detail = 'pixels'
                    pixel_mode = detail == 'pixels' and callable(getattr(vision, 'pixels', None))
                    before = vision.pixels(save=action == 'shot', evidence_dir=folder) if pixel_mode else vision.observe(
                        save=action == 'shot', evidence_dir=folder, detail='full' if detail == 'full' else 'state')
                    latest = before
                    check_cancel((folder / 'cancel',))
                    if request.get('when') is not None and not condition_met(vision, before, request['when']):
                        emit({'request_id': request.get('request_id'), 'executor': 'completed', 'skipped': True, 'observation': compact(before)})
                        continue
                    if request.get('expect_state') and before['state'] != request['expect_state']:
                        raise ValueError('session_state_not_verified: inspect the current observation')
                    checked = assertions(before, request.get('before', []))
                    if action in ('click', 'swipe', 'clickword') and not any(request.get(key) for key in ('before', 'expect_state', 'when')):
                        raise ValueError('Session input requires before, expect_state or when visual evidence')
                    delay = wait_seconds(request.get('wait', 0))
                    if action in ('click', 'swipe', 'clickword'):
                        check_cancel((folder / 'cancel',))
                    targets = None
                    if action == 'targets':
                        if 'color' in request:
                            targets = color_targets(vision.last_image, request)
                        else:
                            from ..battle.copilot import validate_screen_action
                            validate_screen_action({'type': 'Click', 'rect': request.get('roi')})
                            targets = matching(before, request.get('any_of', [request.get('text', '')]), request['roi'],
                                               request.get('min_score', .85), request.get('match', 'exact'))
                    if action == 'clickword':
                        if request.get('roi') is not None:
                            from ..battle.copilot import validate_screen_action
                            validate_screen_action({'type': 'Click', 'rect': request['roi']})
                            found = sorted(matching(before, [request['text']], request['roi'],
                                                    request.get('min_score', .85), request.get('match', 'exact')),
                                           key=lambda word: (word['box'][1], word['box'][0]))
                            index = request.get('index', 0)
                            if type(index) is not int or not 0 <= index < len(found):
                                raise ValueError('word_target_not_verified: select an existing text target in the ROI')
                            vision.click_match(found[index])
                        else:
                            tap_text(vision, before, request['text'])
                    elif action in ('click', 'swipe'):
                        screen_action(vision, coordinate_action(action, request.get('values', [])))
                    if delay:
                        time.sleep(delay)
                    after = before if action in ('observe', 'shot', 'targets') else vision.pixels() if pixel_mode else vision.observe(save=False, detail='state')
                    latest = after
                    check_cancel((folder / 'cancel',))
                    assertions(after, request.get('after', []))
                    response = {'request_id': request.get('request_id'), 'executor': 'completed', 'assertions': checked,
                                'observation': after if request.get('full') else compact(after)}
                    if targets is not None:
                        response['targets'] = targets
                    emit(response)
                    result['requests'] += 1
                    result['last_observation'] = compact(after)
                    write_json(folder / 'result.json', result)
                except InterruptedError:
                    raise
                except Exception as error:
                    code, status = error_code(error)
                    response = {'request_id': request.get('request_id') if isinstance(request, dict) else None,
                          'error': str(error), 'error_code': code, 'exit_code': status,
                          'observation': (latest if isinstance(request, dict) and request.get('full') else compact(latest)) if latest else None}
                    if isinstance(error, LabelMismatch):
                        response['assertion'] = error.evidence
                    if halt_on_error:
                        result.update(executor='error', error=str(error), error_code=code, exit_code=status,
                                      stopped_after_error=True, last_observation=compact(latest) if latest else None)
                        response.update(closed=True, stopped_after_error=True)
                    emit(response)
                    if halt_on_error:
                        break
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
