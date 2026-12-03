"""Direct official MaaCore C API for tasks absent from the maa-cli schema.

Interface: MaaAssistantArknights src/Python/asst/asst.py and include/AsstCaller.h.
The caller owns device_lock, and all task callbacks remain local.
"""
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import threading
from contextlib import ExitStack
from .config import ROOT, Settings, option, project_path, write_json
from .logio import ProcessLog, text_log
from .storage import retention_scope


def execute_core(settings, tasks, folder, timeout=1800, cancel_paths=(), *, control=None):
    """Keep native stdout and library lifetime inside a foreground child."""
    folder.mkdir(parents=True, exist_ok=True)
    fields = {name: str(getattr(settings, name)) for name in ('cli', 'data', 'adb', 'device', 'profile')}
    fields['config'] = str(settings.config) if settings.config is not None else None
    resolved = settings.resources or settings.__dict__.get('_discovered_resources')
    fields['resources'] = str(resolved) if resolved is not None else None
    cancel_paths = tuple(Path(path) for path in cancel_paths)
    write_json(folder / 'core-request.json', {'settings': fields, 'tasks': tasks, 'timeout': timeout,
                                            'cancel_paths': [str(path) for path in cancel_paths], 'control': control})
    (folder / 'native-result.json').unlink(missing_ok=True)
    if any(path.exists() for path in (folder / 'cancel', *cancel_paths)):
        return {'executor': 'cancelled', 'events': [], 'evidence_dir': str(folder)}
    reason, guard_error = None, None
    with retention_scope(settings.data / 'debug'), ProcessLog(folder / 'core.log') as log:
        process = subprocess.Popen([sys.executable, '-m', 'maa_agent', '_core-worker', str(folder)],
                                   cwd=str(ROOT), env=settings.cli_environment(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        log.attach(process.stdout)
        try:
            deadline = time.monotonic() + timeout + 30
            while True:
                from .guard import assert_clear
                try:
                    assert_clear()
                except ValueError as error:
                    guard_error = str(error)
                cancelled = any(path.exists() for path in (folder / 'cancel', *cancel_paths))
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
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
    result = _read_execution(folder, reason, process.returncode, not log.drain_incomplete)
    if guard_error:
        result['error'] = guard_error
    return result


def _read_execution(folder, reason=None, returncode=None, log_capture_complete=True):
    result_path = folder / 'native-result.json'
    if result_path.is_file():
        result = json.loads(result_path.read_text(encoding='utf-8-sig'))
    else:
        result = {'executor': reason or 'error', 'evidence_dir': str(folder)}
        if reason is None:
            result['error'] = f'MaaCore worker exited {returncode}; inspect {folder / "core.log"}'
    if reason:
        result['executor'] = reason
    result['log_capture_complete'] = log_capture_complete
    evidence = folder / 'failure-evidence.json'
    if evidence.is_file():
        result['evidence'] = json.loads(evidence.read_text(encoding='utf-8-sig'))
    result['events'] = []
    partial = not result_path.is_file()
    segments = sorted(folder.glob('events.*.jsonl'))
    if (folder / 'events.jsonl').is_file():
        segments.append(folder / 'events.jsonl')
    for path in segments:
        try:
            with path.open(encoding='utf-8-sig', errors='replace') as events:
                for line in events:
                    try:
                        result['events'].append(json.loads(line))
                    except ValueError:
                        partial = True
        except FileNotFoundError:
            partial = True
    result['events_truncated'] = partial or len(result['events']) != result.get('event_count', len(result['events']))
    return result


def core_worker(folder):
    folder = Path(folder)
    request = json.loads((folder / 'core-request.json').read_text(encoding='utf-8-sig'))
    fields = request['settings']
    for name in ('cli', 'data', 'adb', 'config', 'resources'):
        if name not in fields:
            continue
        fields[name] = Path(fields[name]) if fields[name] is not None else None
    try:
        options = {'control': request['control']} if request.get('control') else {}
        result = _execute_native(Settings(**fields), request['tasks'], folder, request['timeout'],
                                 cancel_paths=request.get('cancel_paths', ()), **options)
        events = result.pop('events', [])
        result['event_count'] = len(events)
        result['completion_events'] = [e for e in events if
            (e.get('body', {}).get('what') in ('OperBoxInfo', 'DepotInfo')
             and e['body'].get('details', {}).get('done') is True)
            or e.get('body', {}).get('what') in ('OperProgressDetail', 'StageDrops', 'FightTimes', 'SanityBeforeStage', 'RoguelikeSettlement')
            or e.get('message') in (0, 1, 10000)]
    except Exception as error:
        events = getattr(error, 'native_events', [])
        result = {'executor': 'error', 'error': str(error), 'evidence_dir': str(folder),
                  'event_count': len(events), 'completion_events': [e for e in events if
                    e.get('body', {}).get('what') in ('OperProgressDetail', 'OperBoxInfo', 'DepotInfo', 'StageDrops', 'FightTimes', 'RoguelikeSettlement')
                    or e.get('message') in (0, 1, 10000)]}
    write_json(folder / 'native-result.json', result)


class CoreSession:
    """A batch-scoped native worker; the caller retains per-operator decisions."""
    def __init__(self, settings, folder):
        self.settings, self.folder = settings, Path(folder)
        self.stack = ExitStack()

    def __enter__(self):
        fields = {name: str(getattr(self.settings, name)) for name in ('cli', 'data', 'adb', 'device', 'profile')}
        fields['config'] = str(self.settings.config) if self.settings.config is not None else None
        resource = self.settings.resources or self.settings.__dict__.get('_discovered_resources')
        fields['resources'] = str(resource) if resource is not None else None
        self.fields = fields
        write_json(self.folder / 'session-request.json', {'settings': fields})
        try:
            self.stack.enter_context(retention_scope(self.settings.data / 'debug'))
            self.log = self.stack.enter_context(ProcessLog(self.folder / 'core.log'))
            self.process = subprocess.Popen([sys.executable, '-m', 'maa_agent', '_core-session', str(self.folder)],
                                            cwd=str(ROOT), env=self.settings.cli_environment(), stdin=subprocess.PIPE,
                                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.stack.callback(self._stop)
            self.log.attach(self.process.stdout)
            return self
        except BaseException:
            self.stack.close()
            raise

    def execute(self, settings, tasks, folder, timeout=1800, cancel_paths=()):
        folder = Path(folder)
        cancellations = (folder / 'cancel', *(Path(path) for path in cancel_paths))
        write_json(folder / 'core-request.json', {'settings': self.fields, 'tasks': tasks, 'timeout': timeout,
                                                'cancel_paths': [str(path) for path in cancellations]})
        (folder / 'native-result.json').unlink(missing_ok=True)
        if any(path.exists() for path in cancellations):
            return {'executor': 'cancelled', 'events': [], 'evidence_dir': str(folder)}
        try:
            self.process.stdin.write((json.dumps({'folder': str(folder)}) + '\n').encode('utf-8'))
            self.process.stdin.flush()
        except OSError as error:
            return {'executor': 'error', 'error': f'Native session input closed: {error}; inspect {self.folder}', 'events': []}
        deadline, grace, reason = time.monotonic() + timeout + 30, None, None
        while True:
            if (folder / 'native-result.json').is_file() or self.process.poll() is not None:
                result = _read_execution(folder, reason, self.process.returncode, None)
                result['session_directory'] = str(self.folder)
                error_file = self.folder / 'session-error.json'
                if result['executor'] == 'error' and error_file.is_file():
                    result['error'] = json.loads(error_file.read_text(encoding='utf-8-sig'))['error']
                return result
            cancelled = any(path.exists() for path in cancellations)
            if reason is None and (cancelled or time.monotonic() >= deadline):
                reason = 'cancelled' if cancelled else 'timed_out'
                (folder / 'cancel').touch()
                grace = time.monotonic() + 10
            if grace is not None and time.monotonic() >= grace:
                self._stop()
                return _read_execution(folder, reason, self.process.returncode, None)
            time.sleep(.05)

    def _stop(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()

    def __exit__(self, *args):
        try:
            try:
                self.process.stdin.close()
            except OSError:
                pass
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                self._stop()
        finally:
            self.stack.__exit__(*args)


def core_session_worker(folder):
    folder = Path(folder)
    try:
        fields = json.loads((folder / 'session-request.json').read_text(encoding='utf-8-sig'))['settings']
        for name in ('cli', 'data', 'adb', 'config', 'resources'):
            if name in fields:
                fields[name] = Path(fields[name]) if fields[name] is not None else None
        with _NativeSession(Settings(**fields), folder) as session:
            for line in sys.stdin.buffer:
                target = Path(json.loads(line)['folder'])
                request = json.loads((target / 'core-request.json').read_text(encoding='utf-8-sig'))
                try:
                    result = session.execute(request['tasks'], target, request['timeout'], request['cancel_paths'])
                except Exception as error:
                    result = {'executor': 'error', 'error': str(error), 'events': session.events, 'evidence_dir': str(target)}
                events = result.pop('events', [])
                result['event_count'] = len(events)
                result['completion_events'] = [e for e in events if
                    e.get('body', {}).get('what') == 'OperProgressDetail' or e.get('message') in (0, 1, 10000)]
                write_json(target / 'native-result.json', result)
                if result['executor'] != 'completed':
                    break
    except Exception as error:
        write_json(folder / 'session-error.json', {'executor': 'error', 'error': str(error)})


class _NativeSession:
    """One connected MaaCore instance, owned by a foreground worker."""
    def __init__(self, settings, folder, *, connect=True):
        self.settings, self.folder = settings, folder
        self.connect = connect
        self.handle = None
        self.log = None
        self.events, self.errors = [], []
        self.task_ids = set()
        self.terminal = threading.Event()
        self.failure_requested = threading.Event()
        self.boundary_stop = threading.Event()
        self.boundary_marker = None
        self.at_settlement = False
        self.roguelike_settlements = []
        self.lock = threading.RLock()
        self.stack = ExitStack()

    def __enter__(self):
        settings, folder = self.settings, self.folder
        folder.mkdir(parents=True, exist_ok=True)
        lib_dir = project_path(option('MAA_AGENT_CORE_DIR', settings.data / 'lib'))
        path = lib_dir / 'MaaCore.dll'
        if not path.is_file():
            raise ValueError(f'Set core_dir in config/agent.toml to the installed MaaCore directory: {path}')
        try:
            self.connection_log = self.stack.enter_context(text_log(folder / 'connection-events.jsonl'))
            directory = os.add_dll_directory(str(lib_dir))
            self.stack.callback(directory.close)
            self.lib = ctypes.WinDLL(str(path))
            ptr, string = ctypes.c_void_p, ctypes.c_char_p
            callback_type = ctypes.CFUNCTYPE(None, ctypes.c_int, string, ptr)
            definitions = {
                'AsstSetUserDir': (ctypes.c_bool, [string]),
                'AsstLoadResource': (ctypes.c_bool, [string]),
                'AsstCreateEx': (ptr, [callback_type, ptr]),
                'AsstDestroy': (None, [ptr]),
                'AsstSetInstanceOption': (ctypes.c_bool, [ptr, ctypes.c_int, string]),
                'AsstConnect': (ctypes.c_bool, [ptr, string, string, string]),
                'AsstAppendTask': (ctypes.c_int, [ptr, string, string]),
                'AsstStart': (ctypes.c_bool, [ptr]),
                'AsstRunning': (ctypes.c_bool, [ptr]),
                'AsstStop': (ctypes.c_bool, [ptr]),
                'AsstGetVersion': (string, []),
                'AsstGetImage': (ctypes.c_size_t, [ptr, ctypes.c_void_p, ctypes.c_size_t]),
            }
            for name, (restype, argtypes) in definitions.items():
                function = getattr(self.lib, name)
                function.restype, function.argtypes = restype, argtypes
            self.callback = callback_type(self._receive)
            if not self.lib.AsstSetUserDir(str(folder).encode()):
                raise RuntimeError('MaaCore rejected its local log directory')
            if not self.lib.AsstLoadResource(str(settings.resource_root().parent).encode()):
                raise RuntimeError('MaaCore resource load failed')
            self.handle = self.lib.AsstCreateEx(self.callback, None)
            if not self.handle:
                raise RuntimeError('MaaCore instance creation failed')
            self.stack.callback(self._destroy)
            profile = settings.profile_content()
            touch = profile.get('instance_options', {}).get('touch_mode', 'MaaTouch')
            touch = {'MaaTouch': 'maatouch', 'Minitouch': 'minitouch', 'Adb': 'adb', 'ADB': 'adb'}.get(touch, touch)
            if not self.lib.AsstSetInstanceOption(self.handle, 2, str(touch).encode()):
                raise RuntimeError('MaaCore rejected touch_mode')
            connection = profile.get('connection', {}).get('config', 'General')
            if self.connect and not self.lib.AsstConnect(self.handle, str(settings.adb).encode(), settings.device.encode(), connection.encode()):
                raise RuntimeError('MaaCore ADB connection failed')
            return self
        except BaseException:
            self.stack.close()
            raise

    def _receive(self, message, details, custom):
        try:
            body = json.loads(details.decode('utf-8')) if details else {}
            from .diagnostics import now
            event = {'message': message, 'body': body, 'observed_at': now()}
            with self.lock:
                task_id = body.get('taskid')
                active = self.log is not None and (task_id is None or not self.task_ids or task_id in self.task_ids)
                output = self.log if active else self.connection_log
                output.write(json.dumps(event, ensure_ascii=False) + '\n')
                output.flush()
                if not active:
                    return
                self.events.append(event)
                if body.get('what') == 'RoguelikeSettlement':
                    self.roguelike_settlements.append(event)
                    self.at_settlement = True
                    if self.boundary_marker is not None and self.boundary_marker.is_file():
                        self.boundary_stop.set()
                elif message == 20002 and body.get('subtask') == 'RoguelikeSettlementTask':
                    self.at_settlement = True
                    if self.boundary_marker is not None and self.boundary_marker.is_file():
                        self.boundary_stop.set()
                elif message == 20001 and body.get('details', {}).get('task', '').rsplit('@', 1)[-1] == 'StartExplore':
                    self.at_settlement = False
                if message in (0, 1, 10000, 20000):
                    self.failure_requested.set()
                if message in (0, 1, 10000):
                    self.errors.append(event)
                if message in (0, 1, 10004) or (message == 3 and self.task_ids <= set(body.get('finished_tasks', []))):
                    self.terminal.set()
        except (ValueError, UnicodeError, OSError) as error:
            with self.lock:
                self.errors.append({'callback_error': str(error)})
                self.terminal.set()

    def execute(self, tasks, folder, timeout=1800, cancel_paths=(), *, control=None):
        folder.mkdir(parents=True, exist_ok=True)
        write_json(folder / 'task.json', {'tasks': tasks})
        from .diagnostics import now
        window = {'started_at': now(), 'debug_dir': str(self.folder / 'debug')}
        write_json(folder / 'execution-window.json', window)
        self.failure_requested.clear()
        self.failure_capture = None
        control = control or {}
        self.boundary_marker = Path(control['stop_after_current']) if control.get('stop_after_current') else None
        self.boundary_stop.clear()
        self.at_settlement = False
        self.roguelike_settlements = []
        cancellations = (folder / 'cancel', *(Path(path) for path in cancel_paths))
        with text_log(folder / 'events.jsonl') as output:
            with self.lock:
                self.events, self.errors, self.task_ids = [], [], set()
                self.terminal.clear()
                self.log = None
            executor = 'completed'
            try:
                if any(path.exists() for path in cancellations):
                    executor = 'cancelled'
                else:
                    if control.get('resource_overlay') and not self.lib.AsstLoadResource(str(control['resource_overlay']).encode()):
                        raise ValueError('resource_overlay_rejected: current run remains preserved')
                    for task in tasks:
                        task_id = self.lib.AsstAppendTask(self.handle, task['type'].encode(),
                                                          json.dumps(task.get('params', {}), ensure_ascii=False).encode())
                        if not task_id:
                            raise ValueError(f'Installed MaaCore rejected task {task["type"]}; inspect events.jsonl')
                        self.task_ids.add(task_id)
                    with self.lock:
                        self.log = output
                    if not self.lib.AsstStart(self.handle):
                        raise RuntimeError('MaaCore task start failed')
                    deadline = time.monotonic() + timeout
                    while self.lib.AsstRunning(self.handle) or (bool(tasks) and not self.terminal.is_set()):
                        from .guard import assert_clear
                        assert_clear()
                        if self.boundary_marker is not None and self.at_settlement and self.boundary_marker.is_file():
                            self.boundary_stop.set()
                        if self.boundary_stop.is_set():
                            self.lib.AsstStop(self.handle)
                            self.terminal.wait(1)
                            break
                        if self.failure_requested.is_set() and self.failure_capture is None:
                            self.failure_capture = self._capture_failure(folder, window['started_at'])
                        cancelled = any(path.exists() for path in cancellations)
                        if cancelled or time.monotonic() > deadline:
                            executor = 'cancelled' if cancelled else 'timed_out'
                            if executor == 'timed_out' and self.failure_capture is None:
                                self.failure_capture = self._capture_failure(folder, window['started_at'])
                            self.lib.AsstStop(self.handle)
                            self.terminal.wait(1)
                            break
                        time.sleep(.05)
                if self.failure_requested.is_set() and self.failure_capture is None:
                    self.failure_capture = self._capture_failure(folder, window['started_at'])
                if self.errors and executor == 'completed':
                    executor = 'failed'
            except Exception as error:
                self.lib.AsstStop(self.handle)
                error.native_events = list(self.events)
                if self.failure_capture is None:
                    self.failure_capture = self._capture_failure(folder, window['started_at'])
                raise
            finally:
                with self.lock:
                    self.log = None
                window['ended_at'] = now()
                write_json(folder / 'execution-window.json', window)
            result = {'executor': executor, 'core_version': self.lib.AsstGetVersion().decode(),
                    'events': self.events, 'evidence_dir': str(folder), 'session_directory': str(self.folder)}
            if self.failure_capture is not None:
                result['evidence'] = self.failure_capture
            if control:
                result.update(roguelike_settlements=self.roguelike_settlements,
                              stopped_after_current=self.boundary_stop.is_set())
            return result

    def _capture_failure(self, folder, since):
        from .diagnostics import failure_evidence, now
        def capture(path):
            buffer = ctypes.create_string_buffer(4 * 1280 * 720)
            size = self.lib.AsstGetImage(self.handle, buffer, len(buffer))
            if type(size) is not int or not 0 < size <= len(buffer):
                raise ValueError('MaaCore cached screenshot is unavailable')
            data = buffer.raw[:size]
            if not data.startswith(b'\x89PNG\r\n\x1a\n'):
                raise ValueError('MaaCore cached screenshot format requires inspection')
            path.write_bytes(data)
            return {'path': str(path.resolve()), 'observed_at': now(), 'source': 'maacore_cached_frame'}
        result = failure_evidence(self.settings, folder, since, capture)
        if folder != self.folder:
            from .diagnostics import maa_shots
            result['maa_shots'].extend(maa_shots(self.folder / 'debug', since, now()))
            try:
                write_json(folder / 'failure-evidence.json', result)
            except OSError as error:
                result['evidence_write_error'] = str(error)
        return result

    def _destroy(self):
        if self.handle:
            self.lib.AsstStop(self.handle)
            self.lib.AsstDestroy(self.handle)
            self.handle = None

    def __exit__(self, *args):
        return self.stack.__exit__(*args)


def _execute_native(settings, tasks, folder, timeout=1800, cancel_paths=(), *, control=None):
    with _NativeSession(settings, folder) as session:
        return session.execute(tasks, folder, timeout, cancel_paths, **({'control': control} if control else {}))
