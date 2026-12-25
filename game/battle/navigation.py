"""Separate login, stopped executor, inspected map navigation and Copilot phases."""
import math
import re
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..artifacts.observations import write_compact_result
from ..artifacts.retention import retention_scope
from ..config import RUNS, read_json, startup_client, write_json
from ..device.actions import coordinate_action, screen_action, tap_text
from ..device.labels import assertions
from ..device.recognition.prompts import ModalDismissals
from ..device.state import STAGE_CODE, extract_stage_codes, stage_matches
from ..device.vision import try_recover_non_battle
from ..errors import InterventionRequired, task_error
from ..execution.cancellation import check_cancel
from ..execution.ownership import device_lock


def parse_main_chapter(code: str) -> int | None:
    """Return main-story chapter number (0..20) for codes like 1-7, 16-16, H13-4, S3-1, TR-1."""
    cleaned = code.strip().upper()
    if re.fullmatch(r'TR-\d+', cleaned):
        return 0
    match = re.fullmatch(r'(?:H|S)?(\d{1,2})-(?:[A-Z]+-)?\d+', cleaned)
    if not match:
        return None
    chapter = int(match[1])
    return chapter if 0 <= chapter <= 25 else None


def _chapter_visible_on_map(observation: Mapping[str, Any], chapter: int) -> bool:
    for w in observation.get('words', []):
        if w.get('score', 0) < .8:
            continue
        for found in extract_stage_codes(w.get('text', '')):
            if parse_main_chapter(found) == chapter:
                return True
    return False


def _select_main_chapter(settings, vision, chapter: int, folder: Path, cancellations):
    from ..device.vision import wait
    from ..execution.runner import execute

    vision.home(cancel_paths=cancellations)
    terminal = execute(settings, {'tasks': [{'type': 'Custom', 'params': {'task_names': ['Terminal-Entry']}}]},
                       folder / 'terminal', 90, capture=vision.capture, cancel_paths=cancellations)
    if terminal['executor'] == 'cancelled':
        raise InterruptedError('cancelled')
    if terminal['executor'] == 'timed_out':
        raise TimeoutError('terminal_navigation_timeout: inspect terminal evidence')
    if terminal['executor'] != 'completed':
        raise ValueError('terminal_navigation_failed: inspect native terminal evidence')

    _label(vision, '主题曲', folder, cancel_paths=cancellations)
    time.sleep(.8)

    ep_patterns = (f'EPISODE{chapter:02d}', f'EPISODE{chapter}', f'EP{chapter:02d}', f'{chapter:02d}')
    dismissals = ModalDismissals([])
    for attempt in range(18):
        check_cancel(cancellations)
        obs = vision.observe(save=False, detail='state')
        check_cancel(cancellations)
        if try_recover_non_battle(vision, obs, dismissals, cancel_paths=cancellations):
            continue
        if _chapter_visible_on_map(obs, chapter):
            return
        words = [w for w in obs.get('words', []) if w.get('score', 0) >= .78]
        enter = next((w for w in words if w.get('text', '').replace(' ', '') == '前往章节'), None)
        ep_hit = None
        for w in words:
            norm = re.sub(r'[^A-Z0-9]', '', (w.get('text') or '').upper())
            if norm in ep_patterns[:3] or (norm == f'{chapter:02d}' and 120 <= w['box'][1] <= 640):
                ep_hit = w
                break
        if ep_hit is not None:
            check_cancel(cancellations)
            vision.click_match(ep_hit)
            time.sleep(1.0)
            after_ep = vision.observe(save=False, detail='state')
            if _chapter_visible_on_map(after_ep, chapter):
                return
            go_btn = next((w for w in after_ep.get('words', [])
                           if w.get('score', 0) >= .8 and '前往章节' in (w.get('text') or '').replace(' ', '')), None)
            if go_btn is not None:
                check_cancel(cancellations)
                vision.click_match(go_btn)
                time.sleep(1.0)
                return
        elif enter is not None and attempt > 0:
            check_cancel(cancellations)
            vision.click_match(enter)
            time.sleep(1.0)
            return
        else:
            # Scroll episode list / act selector to expose earlier or later episodes.
            check_cancel(cancellations)
            sx, ex = (980, 340) if attempt < 9 else (340, 980)
            wait(vision.controller.post_swipe(sx, 360, ex, 360, 500))
            time.sleep(.7)
    raise InterventionRequired(f'chapter_entry_not_verified: could not locate main chapter {chapter} in Terminal')


def _label(vision, label, folder, timeout=20, cancel_paths=()):
    deadline = time.monotonic() + timeout
    dismissals = ModalDismissals([])
    while time.monotonic() < deadline:
        check_cancel((folder / 'cancel', *cancel_paths))
        observation = vision.observe(save=False, detail='state')
        if try_recover_non_battle(vision, observation, dismissals, cancel_paths=(folder / 'cancel', *cancel_paths)):
            continue
        if any(w['text'].replace(' ', '') == label and w.get('score', 0) >= .85 for w in observation.get('words', [])):
            check_cancel((folder / 'cancel', *cancel_paths))
            tap_text(vision, observation, label)
            return
        if observation['state'] in ('story', 'story_confirm', 'story_dialogue', 'video_resource_prompt'):
            vision.story_step(cancel_paths=(folder / 'cancel', *cancel_paths))
        time.sleep(.5)
    raise InterventionRequired(f'navigation_label_not_verified: {label}; inspect current page or provide --route')


def _select_event(vision, event, cancellations):
    from ..device.vision import wait
    for attempt in range(40):
        check_cancel(cancellations)
        observation = vision.observe(save=False, detail='state')
        words = [w for w in observation.get('words', []) if w.get('score', 0) >= .8
                 and event.replace(' ', '') == w['text'].replace(' ', '')]
        if len(words) == 1:
            check_cancel(cancellations)
            vision.click_match(words[0])
            return
        if any(w['text'].replace(' ', '') in ('乐章收录', '默认进度') for w in observation.get('words', [])):
            check_cancel(cancellations)
            begin, end = (570, 220) if attempt < 20 else (220, 570)
            wait(vision.controller.post_swipe(640, begin, 640, end, 500))
        time.sleep(.5)
    raise InterventionRequired('event_card_not_verified: supply an inspected --route for this event layout')


def _open_event(settings, vision, event, folder, cancellations):
    from ..execution.runner import execute
    vision.home(cancel_paths=cancellations)
    terminal = execute(settings, {'tasks': [{'type': 'Custom', 'params': {'task_names': ['Terminal-Entry']}}]},
                       folder / 'terminal', 90, capture=vision.capture, cancel_paths=cancellations)
    if terminal['executor'] == 'cancelled':
        raise InterruptedError('cancelled')
    if terminal['executor'] == 'timed_out':
        raise TimeoutError('terminal_navigation_timeout: inspect terminal evidence')
    if terminal['executor'] != 'completed':
        raise ValueError('terminal_navigation_failed: inspect native terminal evidence')
    for label in ('曲谱', '乐章收录'):
        _label(vision, label, folder, cancel_paths=cancellations)
    _select_event(vision, event, cancellations)
    _label(vision, '进入活动', folder, cancel_paths=cancellations)


def _validate_step(step):
    if not isinstance(step, dict) or step.get('action') not in ('clickword', 'click', 'swipe', 'home'):
        raise ValueError('Navigation actions use home, clickword, click or swipe')
    timeout = step.get('timeout', 20)
    if type(timeout) not in (int, float) or timeout < 0 or not math.isfinite(timeout):
        raise ValueError('Navigation timeout requires finite nonnegative seconds')
    labels = step.get('before', [])
    if not isinstance(labels, list) or any(not isinstance(label, dict) for label in labels):
        raise ValueError('Navigation before requires a list of label assertions')
    if step['action'] != 'home' and not (step.get('expect_state') or step.get('before')):
        raise ValueError('Navigation clicks/swipes require expect_state or before labels from the inspected page')
    if step['action'] == 'clickword' and (not isinstance(step.get('text'), str) or not step['text'].strip()):
        raise ValueError('Navigation clickword requires text')
    if step['action'] in ('click', 'swipe'):
        coordinate_action(step['action'], step.get('values', []))


def _wait_for_step(vision, step, index, cancellations):
    deadline = time.monotonic() + step.get('timeout', 20)
    while True:
        check_cancel(cancellations)
        observation = vision.observe(save=False, detail='state')
        ready = not step.get('expect_state') or observation['state'] == step['expect_state']
        try:
            assertions(observation, step.get('before', []))
        except ValueError:
            ready = False
        if ready:
            return observation
        if time.monotonic() >= deadline:
            raise ValueError(f'navigation_page_unverified: route step {index}; state={observation["state"]}')
        time.sleep(.5)


def read_route(route):
    steps = read_json(route)
    if not isinstance(steps, list) or not steps:
        raise ValueError('Navigation route requires a JSON array of observed screen steps')
    for step in steps:
        _validate_step(step)
    return steps


def _follow_route(vision, route, folder, result, cancellations):
    steps = read_route(route)
    for index, step in enumerate(steps):
        check_cancel(cancellations)
        observation = _wait_for_step(vision, step, index, cancellations)
        check_cancel(cancellations)
        if step['action'] == 'home':
            vision.home(cancel_paths=cancellations)
        elif step['action'] == 'clickword':
            tap_text(vision, observation, step['text'])
        else:
            screen_action(vision, coordinate_action(step['action'], step.get('values', [])))
        result['phases'].append({'phase': 'navigation_step', 'index': index, 'action': step['action'], 'before': observation})
        write_json(folder / 'result.json', result)
        time.sleep(.5)


def navigate(settings, code, route=None, startup=False, *, event=None, difficulty=None, vision=None, owns_lock=False,
             cancel_paths=(), progress=None):
    from ..device.vision import Vision
    if difficulty is not None and difficulty not in ('standard', 'adverse'):
        raise ValueError('difficulty must be standard or adverse')
    if (not isinstance(code, str) or not re.fullmatch(STAGE_CODE, code.strip().upper())) and not route and not event:
        raise ValueError('Supply a valid stage code such as 16-16 or H13-4')
    if not owns_lock:
        with device_lock(settings), retention_scope(settings.data / 'debug'):
            return navigate(settings, code, route, startup, event=event, difficulty=difficulty,
                            vision=vision or Vision(settings), owns_lock=True, cancel_paths=cancel_paths, progress=progress)
    folder = RUNS / uuid4().hex
    cancellations = (folder / 'cancel', *(Path(path) for path in cancel_paths))
    phases = []
    result = {'run_id': folder.name, 'executor': 'running',
              'context': {'kind': 'navigation', 'expected_stage': code,
                          **({'difficulty': difficulty} if difficulty else {})},
              'phases': phases, 'evidence_dir': str(folder)}
    if progress:
        result['context']['parent'] = progress.run_id
    write_json(folder / 'request.json', {'context': result['context'], 'route': str(route) if route else None, 'startup': startup})
    write_compact_result(folder, result)
    try:
        if progress:
            progress.phase('navigation', navigation_run_id=folder.name)
        check_cancel(cancellations)
        if startup:
            from ..execution.core import execute_core
            params: dict[str, str | bool] = {'start_game_enabled': True}
            if client := startup_client():
                params['client_type'] = client
            execution = execute_core(settings, [{'type': 'StartUp', 'params': params}], folder / 'startup', 180,
                                     cancel_paths=cancellations)
            phases.append({'phase': 'startup', 'execution': execution, 'core_session': 'stopped_before_navigation'})
            if execution['executor'] == 'cancelled':
                raise InterruptedError('cancelled')
            if execution['executor'] == 'timed_out':
                raise TimeoutError('startup_timeout: inspect startup evidence before navigation')
            if execution['executor'] != 'completed':
                raise ValueError('startup_failed: inspect startup evidence before navigation')
        vision = vision or Vision(settings)
        if event and route:
            raise ValueError('Choose an event-name navigator or an inspected route')
        if event:
            _open_event(settings, vision, event, folder, cancellations)
            phases.append({'phase': 'event_navigation', 'event': event, 'route': 'terminal_score_collection'})
        elif route:
            _follow_route(vision, route, folder, result, cancellations)
        else:
            chapter = parse_main_chapter(code)
            if chapter is not None and callable(getattr(vision, 'observe', None)):
                dismissals = ModalDismissals([])
                for _ in range(6):
                    probe = vision.observe(save=False, detail='state')
                    if not try_recover_non_battle(vision, probe, dismissals, cancel_paths=cancellations):
                        break
                if isinstance(probe, dict):
                    on_target_stage = (probe.get('state') in ('stage_ready', 'story_ready')
                                       and stage_matches(code, probe.get('stage_text', [])))
                    on_target_map = probe.get('state') == 'navigable_page' and _chapter_visible_on_map(probe, chapter)
                    if not on_target_stage and not on_target_map and probe.get('state') in ('home', 'terminal', 'quick_menu'):
                        _select_main_chapter(settings, vision, chapter, folder, cancellations)
                        phases.append({'phase': 'chapter_navigation', 'chapter': chapter})
        check_cancel(cancellations)
        open_kwargs = {'difficulty': difficulty} if difficulty is not None else {}
        try:
            after = vision.open_stage(code, cancel_paths=cancellations, **open_kwargs)
        except TypeError:
            after = vision.open_stage(code, cancel_paths=cancellations)
        except (InterventionRequired, ValueError):
            chapter = parse_main_chapter(code) if (not route and not event) else None
            if chapter is None or any(p.get('phase') == 'chapter_navigation' for p in phases):
                raise
            _select_main_chapter(settings, vision, chapter, folder, cancellations)
            phases.append({'phase': 'chapter_navigation', 'chapter': chapter})
            after = vision.open_stage(code, cancel_paths=cancellations, **open_kwargs)
        check_cancel(cancellations)
        result.update(executor='completed', after=after, stage_verified=True)
    except InterruptedError:
        result.update(executor='cancelled', game_stopped=False)
    except Exception as error:
        result.update(executor='timed_out' if isinstance(error, TimeoutError) else 'error',
                      **task_error(error), next='inspect_route_and_current_page')
        if vision is not None:
            from ..artifacts.diagnostics import failure_evidence, now
            result['evidence'] = failure_evidence(settings, folder, now(), vision.capture)
    write_compact_result(folder, result)
    return result
