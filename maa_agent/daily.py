"""Bounded native daily harvest with one device owner and home summaries."""
from copy import deepcopy
import json
import math
from pathlib import Path
from uuid import uuid4

from .config import ROOT, RUNS, write_json
from .core import execute_core
from .runner import device_lock
from .storage import retention_scope, retain_observation
from .cancellation import check_cancel

DEFAULT_TASKS = [
    {'type': 'Recruit', 'params': {'refresh': True, 'select': [4], 'confirm': [3, 4], 'times': 4,
                                 'expedite': False, 'skip_robot': True}},
    {'type': 'Infrast', 'params': {'mode': 0, 'facility': ['Mfg', 'Trade', 'Power', 'Control', 'Reception', 'Office', 'Dorm'],
                                 'drones': '_NotUse', 'threshold': .3, 'replenish': True}},
    {'type': 'Mall', 'params': {'shopping': True}},
    {'type': 'Award', 'params': {'award': True}}]


def task_plan(source=None):
    if source is None and (ROOT / 'config/tasks/daily-no-fight.json').is_file():
        source = ROOT / 'config/tasks/daily-no-fight.json'
    if source is None:
        tasks = deepcopy(DEFAULT_TASKS)
    else:
        content = json.loads(Path(source).read_text(encoding='utf-8-sig'))
        tasks = deepcopy(content.get('tasks')) if isinstance(content, dict) else None
    if not isinstance(tasks, list) or not tasks:
        raise ValueError('daily requires a nonempty tasks array')
    selected = []
    for task in tasks:
        if not isinstance(task, dict) or task.get('type') not in ('Recruit', 'Infrast', 'Mall', 'Award'):
            raise ValueError('daily supports Recruit, Infrast, Mall and Award only')
        if any(field in task for field in ('variants', 'condition')) or not isinstance(task.get('params', {}), dict):
            raise ValueError('daily requires concrete native task params')
        if any(field in task and type(task[field]) is not bool for field in ('enable', 'enabled')):
            raise ValueError('daily task enable flags require JSON booleans')
        if task.get('enable') is False or task.get('enabled') is False:
            continue
        params = task.setdefault('params', {})
        if task['type'] == 'Mall':
            params['credit_fight'] = False
        if task['type'] == 'Infrast':
            if type(params.get('mode', 0)) is not int or params.get('mode', 0) != 0 \
                    or not isinstance(params.get('facility'), list) \
                    or not all(isinstance(name, str) for name in params['facility']):
                raise ValueError('daily Infrast uses mode 0 and an explicit facility array')
            if 'Training' in params['facility']:
                raise ValueError('daily harvest leaves the training room under its current owner')
            params['continue_training'] = False
        selected.append({'type': task['type'], 'params': params})
    if not selected:
        raise ValueError('daily requires at least one enabled harvest task')
    return selected


def home_summary(observation):
    if observation is None:
        return None
    return {key: observation.get(key) for key in ('observed_at', 'sanity', 'sanity_capacity', 'currencies', 'screenshot')}


def daily(settings, source=None, timeout=1800):
    from .vision import Vision
    from .diagnostics import failure_evidence, now
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError('daily timeout requires finite positive seconds')
    tasks = task_plan(source)
    folder = RUNS / uuid4().hex
    paths = (folder / 'cancel',)
    context = {'kind': 'daily', 'tasks': [task['type'] for task in tasks]}
    result = {'run_id': folder.name, 'context': context, 'executor': 'running', 'evidence_dir': str(folder),
              'resource_limits': {'medicine': 0, 'stone': 0, 'credit_fight': False, 'training': False}}
    with device_lock(), retention_scope(settings.data / 'debug'):
        write_json(folder / 'request.json', {'context': context, 'tasks': tasks, 'timeout': timeout})
        write_json(folder / 'result.json', result)
        vision, started = None, now()
        try:
            check_cancel(paths)
            vision = Vision(settings, recovery=True)
            result['before'] = retain_observation(vision.home(evidence_dir=folder, name='before', cancel_paths=paths), folder, 'before')
            check_cancel(paths)
            native = execute_core(settings, tasks, folder / 'native', timeout, cancel_paths=paths)
            result.update(executor=native['executor'],
                          native={key: native[key] for key in ('executor', 'core_version', 'event_count', 'evidence_dir', 'log_capture_complete')
                                  if key in native}, native_result_file=str(folder / 'native/native-result.json'))
            result['completed_taskchains'] = [event.get('body', {}).get('taskchain') for event in
                                             native.get('completion_events', native.get('events', []))
                                             if event.get('message') == 10002]
            for key in ('evidence', 'diagnostic_evidence', 'error'):
                if native.get(key):
                    result[key] = native[key]
            if native['executor'] == 'completed':
                check_cancel(paths)
                result['after'] = retain_observation(vision.home(evidence_dir=folder, name='after', cancel_paths=paths), folder, 'after')
        except InterruptedError:
            result.update(executor='cancelled', game_stopped=False)
        except Exception as error:
            result.update(executor='error', error=str(error))
            result['evidence'] = failure_evidence(settings, folder, started, vision.capture if vision else None)
        finally:
            result['summary'] = {'before': home_summary(result.get('before')), 'after': home_summary(result.get('after'))}
            write_json(folder / 'result.json', result)
    return result
