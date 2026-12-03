"""Native roguelike execution with a preserved current run and settlement stop."""
from copy import deepcopy
import json
from pathlib import Path
import time
from uuid import uuid4
from .config import RUNS, write_json
from .core import execute_core
from .runner import device_lock, run_folder
from .storage import retention_scope
from .cancellation import check_cancel

THEMES = {'Phantom', 'Mizuki', 'Sami', 'Sarkaz', 'JieGarden', 'BlackFlow'}


def task_plan(source=None, theme='JieGarden', times=None, startup=False, resume=False):
    if source:
        content = json.loads(Path(source).read_text(encoding='utf-8-sig'))
        tasks = content.get('tasks') if isinstance(content, dict) else None
        if not isinstance(tasks, list) or any(t.get('type') not in ('StartUp', 'Roguelike') for t in tasks):
            raise ValueError('Use a task file containing StartUp and one Roguelike task')
        rogues = [t for t in tasks if t['type'] == 'Roguelike']
        if len(rogues) != 1 or 'variants' in rogues[0]:
            raise ValueError('Select one concrete Roguelike params object before starting the task')
        params = deepcopy(rogues[0].get('params', {}))
        starts = [deepcopy(t) for t in tasks if t['type'] == 'StartUp']
    else:
        params = {'theme': theme, 'mode': 0, 'investment_enabled': False}
        starts = []
    params.setdefault('theme', theme)
    params.setdefault('mode', 0)
    if type(params['mode']) is not int or params['mode'] != 0:
        raise ValueError('The managed clear/resume workflow uses Roguelike mode 0')
    if params['theme'] not in THEMES:
        raise ValueError('Select a supported roguelike theme')
    count = times if times is not None else params.get('starts_count', 1)
    if type(count) is not int or count < 1:
        raise ValueError('times requires a positive integer')
    params['starts_count'] = count
    if startup and not starts:
        starts = [{'type': 'StartUp', 'params': {'client_type': 'Official', 'start_game_enabled': True}}]
    return {'params': params, 'startup': [] if resume else starts if startup else [],
            'resume': resume, 'requested_runs': count}


def resume_overlay(settings, folder, theme):
    """A resource overlay blocks abandonment and new starts during resumed play."""
    resource = settings.resource_root()
    candidates = [resource / 'tasks/Roguelike/base.json', resource / 'tasks/tasks.json', resource / 'tasks.json']
    begin = None
    for path in candidates:
        if path.is_file():
            begin = json.loads(path.read_text(encoding='utf-8-sig')).get('Roguelike@Begin')
            if begin:
                break
    if not isinstance(begin, dict) or not isinstance(begin.get('next'), list):
        raise ValueError('upstream_format: installed resources require Roguelike@Begin.next for safe resume')
    excluded = {'Roguelike@ExitThenAbandon', 'Roguelike@Abandon', 'Roguelike@StartExplore'}
    prefix = theme + '@'
    order = ['Roguelike@GamePass', 'Roguelike@MissionFailedFlag2', 'Roguelike@Continue']
    order += [node for node in begin['next'] if node not in excluded and node not in order
              and 'QuickSwitch' not in node and 'StartUp' not in node and 'ChooseDifficulty' not in node]
    tasks = {prefix + 'Roguelike@Begin': {'algorithm': 'JustReturn', 'next': [prefix + node for node in order]}}
    tasks[prefix + 'Roguelike@Continue'] = {'next': [prefix + node for node in order if node != 'Roguelike@Continue']}
    for name in ('Roguelike@ExitThenAbandon', 'Roguelike@ExitThenAbandon_ToHardest', 'Roguelike@Abandon'):
        tasks[prefix + name] = {'algorithm': 'JustReturn', 'action': 'DoNothing',
                                'next': [prefix + 'RoguelikeControlTaskPlugin-Stop']}
    overlay = Path(folder) / 'resume-resources'
    write_json(overlay / 'resource/tasks.json', tasks)
    return overlay


def stop_after_current(run_id):
    folder = run_folder(run_id)
    request = json.loads((folder / 'request.json').read_text(encoding='utf-8-sig'))
    if request.get('context', {}).get('kind') != 'roguelike':
        raise ValueError('Select an active managed Roguelike run')
    result = json.loads((folder / 'result.json').read_text(encoding='utf-8-sig'))
    if result.get('executor') not in ('queued', 'starting', 'running'):
        return {'run_id': run_id, 'executor': result.get('executor'), 'stop_after_current': 'already_stopped'}
    (folder / 'stop-after-current').touch()
    return {'run_id': run_id, 'stop_after_current': 'armed', 'next': 'poll'}


def run(settings, plan, stop_current=False, timeout=86400, *, folder=None, owns_lock=False):
    folder = Path(folder) if folder is not None else RUNS / uuid4().hex
    if not owns_lock:
        with device_lock(), retention_scope(settings.data / 'debug'):
            return run(settings, plan, stop_current, timeout, folder=folder, owns_lock=True)
    marker = folder / 'stop-after-current'
    cancellations = (folder / 'cancel',)
    result = {'run_id': folder.name, 'executor': 'running', 'game_result': 'unknown',
              'context': {'kind': 'roguelike', 'theme': plan['params']['theme'], 'resume': plan['resume']},
              'requested_runs': plan['requested_runs'], 'phases': [], 'evidence_dir': str(folder)}
    write_json(folder / 'request.json', {'context': result['context'], 'plan': plan, 'timeout': timeout})
    write_json(folder / 'result.json', result)
    deadline = time.monotonic() + timeout
    def remaining_time():
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise TimeoutError('roguelike_timeout: current game retained')
        return seconds
    if stop_current:
        marker.touch()
    try:
        check_cancel(cancellations)
        if plan['startup']:
            startup = execute_core(settings, plan['startup'], folder / 'startup', min(180, remaining_time()), cancel_paths=cancellations)
            result['phases'].append({'phase': 'startup', 'execution': startup})
            if startup['executor'] != 'completed':
                result.update(executor=startup['executor'], error='startup_failed: inspect the retained current game state')
                return result
        remaining = plan['requested_runs']
        if plan['resume']:
            params = {**plan['params'], 'starts_count': 0}
            overlay = resume_overlay(settings, folder, params['theme'])
            resumed = execute_core(settings, [{'type': 'Roguelike', 'params': params}], folder / 'resume', remaining_time(),
                                   cancel_paths=cancellations,
                                   control={'resource_overlay': str(overlay), 'stop_after_current': str(marker)})
            result['phases'].append({'phase': 'preserved_current_run', 'execution': resumed})
            result['executor'] = resumed['executor']
            facts = resumed.get('roguelike_settlements', [])
            if not facts or resumed['executor'] != 'completed':
                result['error'] = 'resume_boundary_unverified: current run preserved; inspect the last game frame'
                return result
            result['settlements'] = list(facts)
            remaining -= 1
            if marker.is_file() or remaining == 0:
                return result
        check_cancel(cancellations)
        params = {**plan['params'], 'starts_count': remaining}
        execution = execute_core(settings, [{'type': 'Roguelike', 'params': params}], folder / 'roguelike', remaining_time(),
                                 cancel_paths=cancellations, control={'stop_after_current': str(marker)})
        result['phases'].append({'phase': 'roguelike', 'execution': execution})
        result.update(executor=execution['executor'], stopped_after_current=execution.get('stopped_after_current', False))
        result.setdefault('settlements', []).extend(execution.get('roguelike_settlements', []))
        if execution.get('error'):
            result['error'] = execution['error']
    except InterruptedError:
        result.update(executor='cancelled', game_stopped=False)
    except TimeoutError as error:
        result.update(executor='timed_out', error=str(error))
    except Exception as error:
        result.update(executor='error', error=str(error))
    finally:
        if result.get('settlements'):
            passed = result['settlements'][-1]['body'].get('details', {}).get('game_pass')
            result['game_result'] = 'full_clear' if passed is True else 'failed' if passed is False else 'unknown'
        write_json(folder / 'result.json', result)
    return result
