"""Separate login, stopped executor, inspected map navigation and Copilot phases."""
import json
from pathlib import Path
import time
from uuid import uuid4
from ..config import RUNS, write_json
from ..execution.cancellation import check_cancel
from ..execution.runner import device_lock
from ..artifacts.retention import retention_scope


def navigate(settings, code, route=None, startup=False, *, event=None, vision=None, owns_lock=False, cancel_paths=()):
    from ..device.vision import Vision, wait
    from .workflow import tap_text
    from ..accounts.training import check_labels, screen_action
    from ..device.ui import coordinate_action
    if not owns_lock:
        with device_lock(), retention_scope(settings.data / 'debug'):
            return navigate(settings, code, route, startup, event=event, vision=vision or Vision(settings), owns_lock=True, cancel_paths=cancel_paths)
    folder = RUNS / uuid4().hex
    cancellations = (folder / 'cancel', *(Path(path) for path in cancel_paths))
    phases = []
    result = {'run_id': folder.name, 'executor': 'running', 'context': {'kind': 'navigation', 'expected_stage': code},
              'phases': phases, 'evidence_dir': str(folder)}
    write_json(folder / 'request.json', {'context': result['context'], 'route': str(route) if route else None, 'startup': startup})
    write_json(folder / 'result.json', result)
    try:
        check_cancel(cancellations)
        if startup:
            from ..execution.core import execute_core
            execution = execute_core(settings, [{'type': 'StartUp', 'params': {'start_game_enabled': True}}], folder / 'startup', 180,
                                     cancel_paths=cancellations)
            phases.append({'phase': 'startup', 'execution': execution, 'core_session': 'stopped_before_navigation'})
            if execution['executor'] == 'cancelled':
                raise InterruptedError('cancelled')
            if execution['executor'] != 'completed':
                raise ValueError('startup_failed: inspect startup evidence before navigation')
        vision = vision or Vision(settings)
        if event and route:
            raise ValueError('Choose an event-name navigator or an inspected route')
        if event:
            from ..execution.runner import execute
            vision.home(cancel_paths=cancellations)
            terminal = execute(settings, {'tasks': [{'type': 'Custom', 'params': {'task_names': ['Terminal-Entry']}}]},
                               folder / 'terminal', 90, capture=vision.capture, cancel_paths=cancellations)
            if terminal['executor'] == 'cancelled':
                raise InterruptedError('cancelled')
            if terminal['executor'] != 'completed':
                raise ValueError('terminal_navigation_failed: inspect native terminal evidence')
            for label in ('曲谱', '乐章收录'):
                _label(vision, label, folder, cancel_paths=cancellations)
            found = False
            for attempt in range(40):
                check_cancel(cancellations)
                observation = vision.observe(save=False, detail='state')
                words = [w for w in observation.get('words', []) if w.get('score', 0) >= .8
                         and event.replace(' ', '') == w['text'].replace(' ', '')]
                if len(words) == 1:
                    check_cancel(cancellations)
                    vision.click_match(words[0])
                    found = True
                    break
                if any(w['text'].replace(' ', '') in ('乐章收录', '默认进度') for w in observation.get('words', [])):
                    check_cancel(cancellations)
                    begin, end = (570, 220) if attempt < 20 else (220, 570)
                    wait(vision.controller.post_swipe(640, begin, 640, end, 500))
                time.sleep(.5)
            if not found:
                raise ValueError('event_card_not_verified: supply an inspected --route for this event layout')
            _label(vision, '进入活动', folder, cancel_paths=cancellations)
            phases.append({'phase': 'event_navigation', 'event': event, 'route': 'terminal_score_collection'})
        if route:
            steps = json.loads(Path(route).read_text(encoding='utf-8-sig'))
            if not isinstance(steps, list) or not steps:
                raise ValueError('Navigation route requires a JSON array of observed screen steps')
            for index, step in enumerate(steps):
                check_cancel(cancellations)
                if step.get('action') not in ('clickword', 'click', 'swipe', 'home'):
                    raise ValueError('Navigation actions use home, clickword, click or swipe')
                if step['action'] != 'home' and not (step.get('expect_state') or step.get('before')):
                    raise ValueError('Navigation clicks/swipes require expect_state or before labels from the inspected page')
                deadline = time.monotonic() + step.get('timeout', 20)
                while True:
                    check_cancel(cancellations)
                    observation = vision.observe(save=False, detail='state')
                    ready = not step.get('expect_state') or observation['state'] == step['expect_state']
                    try:
                        check_labels(observation, step.get('before', []))
                    except ValueError:
                        ready = False
                    if ready:
                        break
                    if time.monotonic() >= deadline:
                        raise ValueError(f'navigation_page_unverified: route step {index}; state={observation["state"]}')
                    time.sleep(.5)
                check_cancel(cancellations)
                if step['action'] == 'home':
                    vision.home(cancel_paths=cancellations)
                elif step['action'] == 'clickword':
                    tap_text(vision, observation, step['text'])
                else:
                    screen_action(vision, coordinate_action(step['action'], step.get('values', [])))
                phases.append({'phase': 'navigation_step', 'index': index, 'action': step['action'], 'before': observation})
                write_json(folder / 'result.json', result)
                time.sleep(.5)
        check_cancel(cancellations)
        after = vision.open_stage(code, cancel_paths=cancellations)
        result.update(executor='completed', after=after, stage_verified=True)
    except InterruptedError:
        result.update(executor='cancelled', game_stopped=False)
    except Exception as error:
        result.update(executor='error', error=str(error), next='inspect_route_and_current_page')
        if vision is not None:
            from ..artifacts.diagnostics import failure_evidence, now
            result['evidence'] = failure_evidence(settings, folder, now(), vision.capture)
    write_json(folder / 'result.json', result)
    return result


def _label(vision, label, folder, timeout=20, cancel_paths=()):
    from .workflow import tap_text
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        check_cancel((folder / 'cancel', *cancel_paths))
        observation = vision.observe(save=False, detail='state')
        if any(w['text'].replace(' ', '') == label and w.get('score', 0) >= .85 for w in observation.get('words', [])):
            check_cancel((folder / 'cancel', *cancel_paths))
            tap_text(vision, observation, label)
            return
        if observation['state'] in ('story', 'story_confirm', 'story_dialogue', 'video_resource_prompt'):
            vision.story_step(cancel_paths=(folder / 'cancel', *cancel_paths))
        time.sleep(.5)
    raise ValueError(f'navigation_label_not_verified: {label}; inspect current page or provide --route')
