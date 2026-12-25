"""Bound SDK work in a child process, leasing the device only for input."""
import subprocess
import sys
import time
from contextlib import ExitStack, nullcontext
from pathlib import Path
from uuid import uuid4

from ..artifacts.retention import retention_scope
from ..config import (
    RUNS,
    Settings,
    read_json,
    restore_worker_paths,
    worker_directory,
    worker_fields,
    write_json,
)
from ..contracts import Object
from ..execution import TERMINAL_EXECUTORS, leases
from ..execution.logio import ProcessLog
from ..execution.ownership import device_lock
from ..execution.runner import process_owner
from .actions import attach_label_evidence, coordinate_action, screen_action, tap_text

_READ_ONLY = ('shot', 'wait-state')


def _clear_result(path):
    deadline = time.monotonic() + 2
    while True:
        try:
            path.unlink(missing_ok=True)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(.02)


def _read_result(path, previous, *, final=False, terminated=False):
    """Poll once during execution; after exit allow a short file sharing delay."""
    deadline = time.monotonic() + 2 if final else None
    while True:
        try:
            result = read_json(path)
            if not isinstance(result, dict):
                raise ValueError('UI worker result requires a JSON object')
            return result
        except (FileNotFoundError, PermissionError, ValueError) as error:
            if deadline is None or (terminated and isinstance(error, FileNotFoundError) and not previous):
                return previous
            if time.monotonic() >= deadline:
                return {**previous, 'result_read_error': str(error)}
            time.sleep(.02)


def single(settings, action, values, delay=0, timeout=60, *, recovery=False, theme='JieGarden', detail='full', folder=None,
           interval=.5, save_last=False):
    from .ui_session import wait_seconds
    wait_seconds(delay)
    if type(timeout) is not int or timeout <= 0:
        raise ValueError('UI timeout requires positive seconds')
    if action in ('click', 'swipe'):
        values = [int(value) for value in values]
        coordinate_action(action, values)
    elif action == 'clickword':
        if len(values) != 1 or not str(values[0]).strip():
            raise ValueError('ui clickword requires one exact word')
    elif action not in _READ_ONLY or (action == 'shot' and values):
        raise ValueError('Single UI operations use shot, wait-state, click, swipe or clickword')
    folder = Path(folder) if folder is not None else RUNS / uuid4().hex
    fields = worker_fields(settings)
    with nullcontext() if action in _READ_ONLY else device_lock(settings), retention_scope(settings.data / 'debug'):
        request: Object = {'context': {'kind': 'ui', 'action': action, 'recovery': recovery, 'theme': theme},
                           'settings': fields, 'values': values, 'delay': delay, 'detail': detail,
                           'owner': process_owner()}
        if action == 'wait-state':
            request.update(started=time.monotonic(), timeout=timeout, interval=interval, save_last=save_last, detail='state')
        write_json(folder / 'request.json', request)
        path = folder / 'result.json'
        _clear_result(path)
        with ExitStack() as claims, ProcessLog(folder / 'worker.log') as log:
            process = subprocess.Popen([sys.executable, '-m', 'maa_agent', '_ui-worker', str(folder)], cwd=worker_directory(),
                                       env=settings.cli_environment(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            claims.enter_context(leases.kill_on_close_job(process))
            try:
                log.attach(process.stdout)
                deadline = request.get('started', time.monotonic()) + timeout
                finished, cancelled = None, False
                result = {}
                caller = leases.foreground_caller()
                while process.poll() is None:
                    cancelled = (folder / 'cancel').exists() or not leases.caller_alive(caller)
                    if cancelled:
                        break
                    result = _read_result(path, result)
                    if result.get('executor') in TERMINAL_EXECUTORS and finished is None:
                        finished = time.monotonic()
                    if time.monotonic() >= deadline or (finished is not None and time.monotonic() - finished >= 5):
                        break
                    time.sleep(.05)
            finally:
                terminated = process.poll() is None
                if terminated:
                    process.terminate()
                    try:
                        process.wait(2)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(2)
            result = _read_result(path, result, final=True, terminated=terminated)
            if result.get('executor') not in TERMINAL_EXECUTORS:
                if action == 'wait-state' and terminated and not cancelled:
                    from .ui import wait_state_timeout
                    wait_state_timeout(request, result)
                else:
                    if action not in _READ_ONLY and result.get('result_read_error') and result.get('input_status') != 'completed':
                        result['input_status'] = 'uncertain'
                    result.update(executor='cancelled' if cancelled else 'error',
                                  error='cancelled' if cancelled else 'ui_operation_not_verified: inspect the current game before another input',
                                  input_status=result.get('input_status', 'not_sent'))
            result.update(run_id=folder.name, evidence_dir=str(folder), worker_terminated=terminated,
                          worker_exited=True, next='observe_before_next_input' if result.get('error') else 'inspect_result')
            write_json(path, result)
            return result


def worker(folder):
    from ..execution.cancellation import check_cancel
    from .vision import Vision, wait
    folder = Path(folder)
    request = read_json(folder / 'request.json')
    lease = ExitStack()
    result: Object = {'executor': 'running', 'phase': 'initializing', 'input_status': 'not_sent'}
    current = None
    def publish():
        write_json(folder / 'result.json', result)
    publish()
    try:
        options = {'recovery': True, 'theme': request['context']['theme']} if request['context'].get('recovery') else {}
        settings = Settings(**restore_worker_paths(request['settings']))
        action, values = request['context']['action'], request['values']
        readonly = action in _READ_ONLY
        if not readonly:
            lease.enter_context(leases.inherit(settings))
        current = Vision(settings, readonly=readonly, **options)
        if action == 'wait-state':
            from .ui import wait_state
            try:
                wait_state(current, folder, request, result, publish)
            except InterruptedError:
                result.update(executor='cancelled', error='cancelled')
            return
        check_cancel((folder / 'cancel',))
        if not readonly:
            from .ui import enforce_ui_input_guard
            before = current.observe(save=False) if action == 'clickword' else current.observe(save=False, detail='state')
            if isinstance(before, dict):
                result['before'] = before
            enforce_ui_input_guard(before, action)
            result.update(phase='input', input_status='uncertain')
            publish()
            check_cancel((folder / 'cancel',))
            if action == 'clickword':
                tap_text(current, before, values[0])
            else:
                screen_action(current, coordinate_action(action, values))
            result['input_status'] = 'completed'
        result['phase'] = 'observing'
        publish()
        if request['delay']:
            time.sleep(request['delay'])
        observation = current.observe(evidence_dir=folder, name='after', detail=request.get('detail', 'full'))
        result.update(observation, executor='completed', phase='completed')
    except Exception as error:
        message = f'ui_operation_not_verified: {error}' if result['input_status'] == 'uncertain' else str(error)
        result.update(executor='error', error=message)
        attach_label_evidence(result, error)
    finally:
        lease.close()
        publish()
        if current is not None:
            try:
                wait(current.tasker.post_stop(), seconds=3)
                result['sdk_stopped'] = True
            except Exception as error:
                result['sdk_stop_error'] = str(error)
            publish()
