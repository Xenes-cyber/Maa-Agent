"""Launch and supervise one-shot or batch MaaCore workers under the caller's device lock."""
import json
import subprocess
import sys
import time
from contextlib import ExitStack, suppress
from pathlib import Path

from ..artifacts.evidence import restore_evidence
from ..artifacts.retention import retention_scope
from ..config import (
    Settings,
    read_json,
    restore_worker_paths,
    worker_directory,
    worker_fields,
    write_json,
)
from ..contracts import CoreExecution, Executor
from ..errors import task_error
from . import leases
from .events import completion_event, restore_events, retain_completion
from .logio import ProcessLog


def _stop_worker(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def execute_core(settings, tasks, folder, timeout: float = 1800, cancel_paths=(), *, control=None) -> CoreExecution:
    """Keep native stdout and library lifetime inside a foreground child."""
    folder.mkdir(parents=True, exist_ok=True)
    fields = worker_fields(settings, resolve_resources=False)
    cancel_paths = tuple(Path(path) for path in cancel_paths)
    write_json(folder / 'core-request.json', {'settings': fields, 'tasks': tasks, 'timeout': timeout,
                                            'cancel_paths': [str(path) for path in cancel_paths], 'control': control})
    (folder / 'native-result.json').unlink(missing_ok=True)
    cancellations = (folder / 'cancel', *cancel_paths)
    if any(path.exists() for path in cancellations):
        return {'executor': 'cancelled', 'events': [], 'evidence_dir': str(folder)}
    reason: Executor | None = None
    guard_error = None
    with (retention_scope(settings.data / 'debug'), ExitStack() as claims,
          ProcessLog(folder / 'core.log') as log):
        process = subprocess.Popen([sys.executable, '-m', 'maa_agent', '_core-worker', str(folder)],
                                   cwd=worker_directory(), env=settings.cli_environment(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        claims.enter_context(leases.kill_on_close_job(process))
        try:
            log.attach(process.stdout)
            deadline = time.monotonic() + timeout + 30
            caller = leases.foreground_caller()
            while True:
                from ..accounts.guard import assert_clear
                try:
                    assert_clear()
                except ValueError as error:
                    guard_error = str(error)
                cancelled = any(path.exists() for path in cancellations) or not leases.caller_alive(caller)
                if cancelled or guard_error or time.monotonic() >= deadline:
                    reason = 'cancelled' if cancelled or guard_error else 'timed_out'
                    (folder / 'cancel').touch()
                    try:
                        process.wait(10)
                    except subprocess.TimeoutExpired:
                        process.terminate()
                    break
                try:
                    process.wait(timeout=.25)
                    break
                except subprocess.TimeoutExpired:
                    continue
        finally:
            _stop_worker(process)
    result = _read_execution(folder, reason, process.returncode, not log.drain_incomplete)
    if guard_error:
        result['error'] = guard_error
    return result


def _read_execution(folder, reason: Executor | None = None, returncode=None,
                    log_capture_complete: bool | None = True) -> CoreExecution:
    result: CoreExecution
    result_path = folder / 'native-result.json'
    if result_path.is_file():
        result = read_json(result_path)
    else:
        result = {'executor': reason or 'error', 'evidence_dir': str(folder)}
        if reason is None:
            result['error'] = f'MaaCore worker exited {returncode}; inspect {folder / "core.log"}'
    if reason:
        result['executor'] = reason
    if result.get('executor') == 'stalled' and not (result.get('progress') or {}).get('stalled'):
        # The monitor publishes the triggering snapshot before AsstStop. A late
        # callback can reset the live tracker before the final receipt is built.
        with suppress(OSError, ValueError):
            progress = read_json(folder / 'progress.json')
            if isinstance(progress, dict) and progress.get('stalled'):
                result['progress'] = progress
    if result.get('executor') != 'completed':
        # The last publication may survive an interrupted worker. Never infer a completion.
        with suppress(OSError, ValueError):
            saved = read_json(folder / 'settlements.json')
            if isinstance(saved, dict):
                if isinstance(saved.get('deep_exploration'), dict):
                    result.setdefault('deep_exploration', saved['deep_exploration'])
                if isinstance(saved.get('investment'), dict):
                    result.setdefault('investment', saved['investment'])
                if isinstance(saved.get('investment_progress'), dict):
                    result.setdefault('investment_progress', saved['investment_progress'])
    result['log_capture_complete'] = log_capture_complete
    restore_evidence(result, folder)
    restore_events(result, folder, partial=not result_path.is_file())
    return result


def core_worker(folder):
    from .native import execute_native
    folder = Path(folder)
    request = read_json(folder / 'core-request.json')
    try:
        fields = restore_worker_paths(request['settings'])
        options = {'control': request['control']} if request.get('control') else {}
        settings = Settings(**fields)
        with leases.inherit(settings):
            result = execute_native(settings, request['tasks'], folder, request['timeout'],
                                    cancel_paths=request.get('cancel_paths', ()), **options)
        retain_completion(result)
    except Exception as error:
        events = getattr(error, 'native_events', [])
        result = {'executor': 'error', **task_error(error), 'evidence_dir': str(folder),
                  'event_count': getattr(error, 'native_event_count', len(events)),
                  'completion_events': [e for e in events if completion_event(e)]}
    write_json(folder / 'native-result.json', result)


class CoreSession:
    """A batch-scoped native worker; the caller retains per-operator decisions."""
    def __init__(self, settings, folder):
        self.settings, self.folder = settings, Path(folder)
        self.stack = ExitStack()

    def __enter__(self):
        self.fields = worker_fields(self.settings, resolve_resources=False)
        write_json(self.folder / 'session-request.json', {'settings': self.fields})
        try:
            self.stack.enter_context(retention_scope(self.settings.data / 'debug'))
            self.log = self.stack.enter_context(ProcessLog(self.folder / 'core.log'))
            self.process = subprocess.Popen([sys.executable, '-m', 'maa_agent', '_core-session', str(self.folder)],
                                            cwd=worker_directory(), env=self.settings.cli_environment(), stdin=subprocess.PIPE,
                                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.stack.enter_context(leases.kill_on_close_job(self.process))
            self.stack.callback(_stop_worker, self.process)
            self.log.attach(self.process.stdout)
            return self
        except BaseException:
            self.stack.close()
            raise

    def execute(self, settings, tasks, folder, timeout: float = 1800, cancel_paths=()) -> CoreExecution:
        folder = Path(folder)
        cancellations = (folder / 'cancel', *(Path(path) for path in cancel_paths))
        write_json(folder / 'core-request.json', {'settings': self.fields, 'tasks': tasks, 'timeout': timeout,
                                                'cancel_paths': [str(path) for path in cancellations]})
        (folder / 'native-result.json').unlink(missing_ok=True)
        if any(path.exists() for path in cancellations):
            return {'executor': 'cancelled', 'events': [], 'evidence_dir': str(folder)}
        try:
            if self.process.stdin is None:
                raise OSError('Native session has no input pipe')
            self.process.stdin.write((json.dumps({'folder': str(folder)}) + '\n').encode('utf-8'))
            self.process.stdin.flush()
        except OSError as error:
            return {'executor': 'error', 'error': f'Native session input closed: {error}; inspect {self.folder}', 'events': []}
        deadline, grace = time.monotonic() + timeout + 30, None
        reason: Executor | None = None
        caller = leases.foreground_caller()
        while True:
            if (folder / 'native-result.json').is_file() or self.process.poll() is not None:
                result = _read_execution(folder, reason, self.process.returncode, None)
                result['session_directory'] = str(self.folder)
                error_file = self.folder / 'session-error.json'
                if result['executor'] == 'error' and error_file.is_file():
                    result['error'] = read_json(error_file)['error']
                return result
            cancelled = any(path.exists() for path in cancellations) or not leases.caller_alive(caller)
            if reason is None and (cancelled or time.monotonic() >= deadline):
                reason = 'cancelled' if cancelled else 'timed_out'
                (folder / 'cancel').touch()
                grace = time.monotonic() + 10
            if grace is not None and time.monotonic() >= grace:
                _stop_worker(self.process)
                return _read_execution(folder, reason, self.process.returncode, None)
            time.sleep(.05)

    def __exit__(self, *args):
        try:
            try:
                if self.process.stdin is not None:
                    self.process.stdin.close()
            except OSError:
                pass
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                _stop_worker(self.process)
        finally:
            self.stack.__exit__(*args)


def core_session_worker(folder):
    from .native import NativeSession
    folder = Path(folder)
    try:
        fields = restore_worker_paths(read_json(folder / 'session-request.json')['settings'])
        settings = Settings(**fields)
        with leases.inherit(settings), NativeSession(settings, folder) as session:
            for line in sys.stdin.buffer:
                target = Path(json.loads(line)['folder'])
                request = read_json(target / 'core-request.json')
                try:
                    result = session.execute(request['tasks'], target, request['timeout'], request['cancel_paths'])
                except Exception as error:
                    result = {'executor': 'error', **task_error(error), 'events': session.events, 'evidence_dir': str(target)}
                retain_completion(result)
                write_json(target / 'native-result.json', result)
                if result['executor'] != 'completed':
                    break
    except Exception as error:
        write_json(folder / 'session-error.json', {'executor': 'error', **task_error(error)})
