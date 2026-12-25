"""Run a local Stationary Security Service strategy through the shared MaaCore worker."""
from pathlib import Path
from uuid import uuid4

from ..artifacts.evidence import copy_evidence
from ..artifacts.observations import write_compact_result
from ..artifacts.retention import retain_observation, retention_scope
from ..config import RUNS, read_json, write_json
from ..execution import record_task_exception
from ..execution.cancellation import check_cancel
from ..execution.core import execute_core
from ..execution.events import completion_events
from ..execution.ownership import device_lock
from ..execution.runner import process_owner

_STRATEGY_FIELDS = {'stage_name', 'opers', 'equipment', 'actions', 'type', 'stages'}


def validate_sss(file_path):
    path = Path(file_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f'SSS strategy file not found: {path}')
    document = read_json(path)
    if not isinstance(document, dict) or _STRATEGY_FIELDS.isdisjoint(document):
        raise ValueError('Expected an SSS strategy JSON object with a strategy field such as stage_name, opers or equipment')
    return path


def sss_parameters(file_path, loop_times=1, timeout=3600):
    if type(loop_times) is not int or loop_times < 1:
        raise ValueError('loop_times must be a positive integer')
    if type(timeout) is not int or timeout <= 0:
        raise ValueError('timeout must be a positive integer')
    return {'filename': str(validate_sss(file_path)), 'loop_times': loop_times}


def _sss_summary(native, loop_times):
    # TaskChainCompleted covers all loops. SSSStageManagerTask reports each outcome
    # separately via SubTaskExtraInfo, retained in the diagnostic event stream.
    receipts = completion_events(native)
    task_completed = any(event.get('message') == 10002 and event.get('body', {}).get('taskchain') == 'SSSCopilot'
                         for event in receipts)
    cleared = settled = 0
    last_stage = reason = None
    for event in native.get('events') or receipts:
        body = event.get('body', {})
        if body.get('taskchain', 'SSSCopilot') != 'SSSCopilot':
            continue
        what = body.get('what')
        if what == 'SSSStage':
            last_stage = body.get('details', {}).get('stage')
        elif what == 'SSSGamePass':
            cleared += 1
        elif what == 'SSSSettlement':
            settled += 1
            reason = body.get('why')
    completed = cleared + settled
    game_result = 'unknown'
    if completed == loop_times:
        game_result = 'full_clear' if cleared == loop_times else 'partial_clear' if cleared else 'failed'
    progress = {'requested_runs': loop_times, 'completed_runs': completed, 'cleared_runs': cleared,
                'task_completed': task_completed, 'last_stage': last_stage}
    if reason:
        progress['last_settlement_reason'] = reason
    if native.get('events_truncated'):
        progress['events_truncated'] = True
    return game_result, progress


def run_sss(settings, file_path, loop_times=1, timeout=3600, *, folder=None):
    from ..device.vision import Vision

    params = sss_parameters(file_path, loop_times, timeout)
    tasks = [{'type': 'SSSCopilot', 'params': params}]
    folder = Path(folder) if folder is not None else RUNS / uuid4().hex
    context = {'kind': 'sss', **params}
    result = {'run_id': folder.name, 'executor': 'running', 'game_result': 'unknown',
              'context': context, 'evidence_dir': str(folder)}
    cancellations = (folder / 'cancel',)
    with device_lock(settings), retention_scope(settings.data / 'debug'):
        write_json(folder / 'request.json', {'context': context, 'tasks': tasks, 'timeout': timeout, 'owner': process_owner()})
        write_compact_result(folder, result)
        try:
            check_cancel(cancellations)
            vision = Vision(settings, readonly=True)
            before = vision.observe(evidence_dir=folder, name='before')
            result['before'] = retain_observation(before, folder, 'before')
            write_compact_result(folder, result)
            check_cancel(cancellations)
            native = execute_core(settings, tasks, folder, timeout)
            result['executor'] = native['executor']
            copy_evidence(result, native)
            result['game_result'], result['progress'] = _sss_summary(native, loop_times)
            for key in ('core_version', 'error', 'error_code'):
                if key in native:
                    result[key] = native.get(key)
            if native['executor'] == 'cancelled':
                result['game_stopped'] = False
            elif native['executor'] != 'completed' and not result.get('error'):
                result['error'] = f'SSSCopilot executor {native["executor"]}; inspect native-result.json'
            after = vision.observe(evidence_dir=folder, name='after')
            result['after'] = retain_observation(after, folder, 'after')
        except Exception as error:
            record_task_exception(result, error)
        finally:
            write_compact_result(folder, result)
    return result
