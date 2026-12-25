"""Bounded native daily harvest with one device owner and home summaries."""
import math
from copy import deepcopy
from uuid import uuid4

from ..artifacts.evidence import copy_evidence
from ..artifacts.observations import write_compact_result
from ..artifacts.retention import retain_observation, retention_scope
from ..config import ROOT, RUNS, Settings, project_path, read_json, write_json
from ..execution.cancellation import check_cancel
from ..execution.core import execute_core
from ..execution.events import completion_events
from ..execution.ownership import device_lock

DEFAULT_TASKS = [
    {'type': 'Recruit', 'params': {'refresh': True, 'select': [4], 'confirm': [3, 4], 'times': 4,
                                 'expedite': False, 'skip_robot': True}},
    {'type': 'Infrast', 'params': {'mode': 0, 'facility': ['Mfg', 'Trade', 'Power', 'Control', 'Reception', 'Office', 'Dorm'],
                                 'drones': '_NotUse', 'threshold': .3, 'replenish': True}},
    {'type': 'Mall', 'params': {'shopping': True}},
    {'type': 'Award', 'params': {'award': True}}]


def task_plan(source=None, *, skip_infrast=False, infrast_file=None, plan_index=None):
    if type(skip_infrast) is not bool:
        raise ValueError('skip_infrast requires an explicit boolean')
    if skip_infrast and (infrast_file is not None or plan_index is not None):
        raise ValueError('Choose either skip-infrast or a custom infrastructure plan')
    if infrast_file is not None and plan_index is None:
        raise ValueError('infrast-file requires an explicit zero-based plan-index')
    if source is None and (ROOT / 'config/tasks/daily-no-fight.json').is_file():
        source = ROOT / 'config/tasks/daily-no-fight.json'
    if source is None:
        tasks = deepcopy(DEFAULT_TASKS)
    else:
        content = read_json(source)
        tasks = content.get('tasks') if isinstance(content, dict) else None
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
        if task['type'] == 'Infrast' and skip_infrast:
            continue
        params = task.setdefault('params', {})
        if task['type'] == 'Mall':
            params['credit_fight'] = False
        if task['type'] == 'Infrast':
            if infrast_file is not None:
                params.update(mode=10000, filename=str(project_path(infrast_file)), plan_index=plan_index)
            elif plan_index is not None:
                params['plan_index'] = plan_index
            if type(params.get('mode', 0)) is not int or params.get('mode', 0) not in (0, 10000) \
                    or not isinstance(params.get('facility'), list) \
                    or not all(isinstance(name, str) for name in params['facility']):
                raise ValueError('daily Infrast supports modes 0/10000 and an explicit facility array')
            if 'Training' in params['facility']:
                raise ValueError('daily harvest leaves the training room under its current owner')
            if params.get('mode', 0) == 10000:
                if not isinstance(params.get('filename'), str) or not params['filename'].strip():
                    raise ValueError('Custom Infrast requires a filename')
                index = params.get('plan_index')
                if type(index) is not int or index < 0:
                    raise ValueError('Custom Infrast requires an explicit nonnegative plan_index')
                path = project_path(params['filename'])
                document = read_json(path)
                plans = document.get('plans') if isinstance(document, dict) else None
                if not isinstance(plans, list) or index >= len(plans) or not isinstance(plans[index], dict) \
                        or not isinstance(plans[index].get('rooms'), dict):
                    raise ValueError('Custom Infrast plan_index must select a plan with rooms')
                params['filename'] = str(path)
            elif plan_index is not None:
                raise ValueError('plan-index requires a custom mode-10000 infrastructure task')
            params['continue_training'] = False
        selected.append({'type': task['type'], 'params': params})
    if not selected:
        raise ValueError('daily requires at least one enabled harvest task')
    if (infrast_file is not None or plan_index is not None) and not any(t['type'] == 'Infrast' for t in selected):
        raise ValueError('Custom infrastructure options require an enabled Infrast task')
    return selected


def home_summary(observation):
    if observation is None:
        return None
    return {key: observation.get(key) for key in ('observed_at', 'sanity', 'sanity_capacity', 'currencies', 'screenshot')}


def daily(settings, source=None, timeout=1800, *, skip_infrast=False, infrast_file=None, plan_index=None,
          dry_run=False, confirm=None):
    from ..artifacts.diagnostics import failure_evidence, now
    from ..device.vision import Vision
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError('daily timeout requires finite positive seconds')
    tasks = task_plan(source, skip_infrast=skip_infrast, infrast_file=infrast_file, plan_index=plan_index)
    from .spending import review_daily
    preview = review_daily(tasks, dry_run=dry_run, confirm=confirm)
    if preview is not None:
        return preview
    if settings is None:
        settings = Settings.load()
    folder = RUNS / uuid4().hex
    paths = (folder / 'cancel',)
    context = {'kind': 'daily', 'tasks': [task['type'] for task in tasks]}
    for task in tasks:
        if task['type'] == 'Infrast' and task['params'].get('mode') == 10000:
            context['infrastructure'] = {key: task['params'][key] for key in ('mode', 'filename', 'plan_index')}
    result = {'run_id': folder.name, 'context': context, 'executor': 'running', 'evidence_dir': str(folder),
              'resource_limits': {'medicine': 0, 'stone': 0, 'credit_fight': False, 'training': False}}
    with device_lock(settings), retention_scope(settings.data / 'debug'):
        write_json(folder / 'request.json', {'context': context, 'tasks': tasks, 'timeout': timeout})
        write_compact_result(folder, result)
        vision, started = None, now()
        try:
            check_cancel(paths)
            vision = Vision(settings, recovery=True)
            result['before'] = retain_observation(vision.home(evidence_dir=folder, name='before', cancel_paths=paths), folder, 'before')
            check_cancel(paths)
            native = execute_core(settings, tasks, folder / 'native', timeout, cancel_paths=paths)
            result.update(executor=native['executor'],
                          native={key: value for key, value in native.items()
                                  if key in ('executor', 'core_version', 'event_count', 'evidence_dir', 'log_capture_complete')}, native_result_file=str(folder / 'native/native-result.json'))
            result['completed_taskchains'] = [event.get('body', {}).get('taskchain') for event in completion_events(native)
                                             if event.get('message') == 10002]
            copy_evidence(result, native)
            if failure := native.get('error'):
                result['error'] = failure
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
            write_compact_result(folder, result)
    return result
