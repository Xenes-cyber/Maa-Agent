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


def completion_event(event):
    body = event.get('body', {})
    task = str(body.get('details', {}).get('task', '')).rsplit('@', 1)[-1]
    return ((body.get('what') in ('OperBoxInfo', 'DepotInfo') and body.get('details', {}).get('done') is True)
            or body.get('what') in ('OperProgressDetail', 'StageDrops', 'FightTimes', 'SanityBeforeStage', 'RoguelikeSettlement',
                                   'RoguelikeCombatEnd', 'MonthlySquadCompleted', 'DeepExplorationCompleted')
            or event.get('message') == 20002 and task == 'RA1-FinishConstruction'
            or event.get('message') == 20001 and task in ('GamePass', 'MissionFailedFlag2')
            or event.get('message') in (0, 1, 10000, 10002))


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
        try:
            log.attach(process.stdout)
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
    capture = result.get('evidence') or result.get('diagnostic_evidence')
    if evidence.is_file() and (not capture or capture.get('status') == 'pending'):
        capture = json.loads(evidence.read_text(encoding='utf-8-sig'))
    if capture:
        from .diagnostics import attach_evidence
        attach_evidence(result, capture)
    result['events'] = []
    recover_completion = 'completion_events' not in result
    logged_completion = []
    partial = not result_path.is_file()
    segments = sorted(folder.glob('events.*.jsonl'))
    if (folder / 'events.jsonl').is_file():
        segments.append(folder / 'events.jsonl')
    for path in segments:
        try:
            with path.open(encoding='utf-8-sig', errors='replace') as events:
                for line in events:
                    try:
                        event = json.loads(line)
                        if not isinstance(event, dict):
                            raise ValueError('Native events require JSON objects')
                        body = event.get('body', {})
                        if not isinstance(body, dict) or not isinstance(body.get('details', {}), dict):
                            raise ValueError('Native event body and details require JSON objects')
                        result['events'].append(event)
                        if len(result['events']) > 4096:
                            del result['events'][:1024]
                        if recover_completion and completion_event(event):
                            logged_completion.append(event)
                    except ValueError:
                        partial = True
        except FileNotFoundError:
            partial = True
    result['events_truncated'] = partial or len(result['events']) != result.get('event_count', len(result['events']))
    if recover_completion:
        result['completion_events'] = logged_completion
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
        result.setdefault('event_count', len(events))
        result.setdefault('completion_events', [e for e in events if completion_event(e)])
    except Exception as error:
        events = getattr(error, 'native_events', [])
        result = {'executor': 'error', 'error': str(error), 'evidence_dir': str(folder),
                  'event_count': getattr(error, 'native_event_count', len(events)),
                  'completion_events': [e for e in events if completion_event(e)]}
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
                result.setdefault('event_count', len(events))
                result.setdefault('completion_events', [e for e in events if completion_event(e)])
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
        self.battle_marker = None
        self.battle_stop = threading.Event()
        self.at_battle_boundary = False
        self.last_combat_end = None
        self.at_settlement = False
        self.roguelike_mode, self.max_runs, self.mode_completion = 0, None, None
        self.roguelike_settlements = []
        self.progress = None
        self.event_count = 0
        self.completion_events = []
        self.settlement_images = []
        self.settlements_dirty = threading.Event()
        self.settlement_progress_error = None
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
            if not isinstance(body, dict) or not isinstance(body.get('details', {}), dict):
                raise ValueError('Native callback details must be a JSON object')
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
                self.event_count += 1
                if completion_event(event):
                    self.completion_events.append(event)
                if len(self.events) > 4096:
                    del self.events[:1024]
                if self.progress is not None:
                    self.progress.feed(message, body)
                if body.get('what') == 'RoguelikeCombatEnd':
                    self.at_battle_boundary = True
                    self.last_combat_end = event
                    if self.battle_marker is not None and self.battle_marker.is_file():
                        self.battle_stop.set()
                elif body.get('what') in ('StageInfo', 'RoguelikeBattleStart') or (
                        message == 20001 and body.get('details', {}).get('task', '').rsplit('@', 1)[-1] == 'StartAction'):
                    self.at_battle_boundary = False
                task = str(body.get('details', {}).get('task', '')).rsplit('@', 1)[-1]
                mode_end = self.roguelike_mode in (6, 7) and message == 20001 and task in ('GamePass', 'MissionFailedFlag2')
                if mode_end and not self.at_settlement:
                    self.roguelike_settlements.append({**event, 'source': 'native_process_boundary',
                                                      'boundary': {'game_pass': task == 'GamePass', 'mode': self.roguelike_mode}})
                    self.settlements_dirty.set()
                    self.at_settlement = True
                    if (self.boundary_marker is not None and self.boundary_marker.is_file()) or (
                            self.max_runs and len(self.roguelike_settlements) >= self.max_runs):
                        self.boundary_stop.set()
                if body.get('what') == 'RoguelikeSettlement':
                    self.roguelike_settlements.append(event)
                    self.settlements_dirty.set()
                    self.at_settlement = True
                    if self.boundary_marker is not None and self.boundary_marker.is_file():
                        self.boundary_stop.set()
                elif message == 20002 and body.get('subtask') == 'RoguelikeSettlementTask':
                    self.at_settlement = True
                    if self.boundary_marker is not None and self.boundary_marker.is_file():
                        self.boundary_stop.set()
                elif message == 20001 and body.get('details', {}).get('task', '').rsplit('@', 1)[-1] == 'StartExplore':
                    self.at_settlement = False
                completed = {6: 'MonthlySquadCompleted', 7: 'DeepExplorationCompleted'}.get(self.roguelike_mode)
                if completed and body.get('what') == completed:
                    self.mode_completion = event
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

    def _publish_settlements(self, folder):
        with self.lock:
            if not self.settlements_dirty.is_set():
                return
            pending = {'completed_runs': len(self.roguelike_settlements),
                       'last_settlement': self.roguelike_settlements[-1] if self.roguelike_settlements else None}
            self.settlements_dirty.clear()
        try:
            write_json(folder / 'settlements.json', pending)
            self.settlement_progress_error = None
        except OSError as error:
            self.settlement_progress_error = str(error)
            self.settlements_dirty.set()

    def execute(self, tasks, folder, timeout=1800, cancel_paths=(), *, control=None):
        folder.mkdir(parents=True, exist_ok=True)
        write_json(folder / 'task.json', {'tasks': tasks})
        from .diagnostics import now
        window = {'started_at': now(), 'debug_dir': str(self.folder / 'debug')}
        write_json(folder / 'execution-window.json', window)
        self.failure_requested.clear()
        self.failure_capture = None
        control = control or {}
        from .progress import Progress, ReclamationProgress
        if control.get('reclamation'):
            self.progress = ReclamationProgress()
        else:
            self.progress = Progress(**control['watchdog']) if control.get('watchdog') else None
        self.boundary_marker = Path(control['stop_after_current']) if control.get('stop_after_current') else None
        self.battle_marker = Path(control['stop_after_battle']) if control.get('stop_after_battle') else None
        self.battle_stop.clear()
        self.at_battle_boundary, self.last_combat_end = False, None
        self.boundary_stop.clear()
        self.at_settlement = bool(control.get('at_exploration_boundary'))
        self.roguelike_mode = next((task.get('params', {}).get('mode', 0) for task in tasks if task['type'] == 'Roguelike'), 0)
        self.max_runs, self.mode_completion = control.get('max_runs'), None
        self.roguelike_settlements = []
        self.settlement_images = []
        self.settlements_dirty.set()
        self.settlement_progress_error = None
        cancellations = (folder / 'cancel', *(Path(path) for path in cancel_paths))
        with text_log(folder / 'events.jsonl') as output:
            with self.lock:
                self.events, self.errors, self.task_ids = [], [], set()
                self.event_count, self.completion_events = 0, []
                self.terminal.clear()
                self.log = None
            executor = 'completed'
            try:
                self._publish_settlements(folder)
                if any(path.exists() for path in cancellations):
                    executor = 'cancelled'
                else:
                    for overlay in [control.get('resource_overlay'), *control.get('resource_overlays', [])]:
                        if overlay and not self.lib.AsstLoadResource(str(overlay).encode()):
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
                    next_progress = 0
                    next_settlements = 0
                    while self.lib.AsstRunning(self.handle) or (bool(tasks) and not self.terminal.is_set()):
                        from .guard import assert_clear
                        assert_clear()
                        if self.battle_marker is not None and self.at_battle_boundary and self.battle_marker.is_file():
                            self.battle_stop.set()
                        if self.battle_stop.is_set():
                            self.lib.AsstStop(self.handle)
                            self.terminal.wait(1)
                            break
                        if self.progress is not None:
                            with self.lock:
                                progress = self.progress.state()
                            if self.settlement_progress_error:
                                progress['settlement_progress_error'] = self.settlement_progress_error
                            if time.monotonic() >= next_progress or progress['stalled']:
                                write_json(folder / 'progress.json', progress)
                                next_progress = time.monotonic() + 2
                            if progress['stalled']:
                                executor = 'stalled'
                                self.lib.AsstStop(self.handle)
                                self.terminal.wait(1)
                                self.failure_capture = self._capture_failure(folder, window['started_at'])
                                break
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
                        if time.monotonic() >= next_settlements:
                            self._publish_settlements(folder)
                            next_settlements = time.monotonic() + 2
                        time.sleep(.05)
                if self.failure_requested.is_set() and self.failure_capture is None:
                    self.failure_capture = self._capture_failure(folder, window['started_at'])
                if self.errors and executor == 'completed':
                    executor = 'failed'
                if control.get('capture_settlement') and self.roguelike_settlements:
                    try:
                        self.settlement_images.append(self._cached_frame(folder / 'settlement.png'))
                    except Exception as error:
                        self.settlement_images.append({'capture_error': str(error)})
            except Exception as error:
                self.lib.AsstStop(self.handle)
                error.native_events = list(self.completion_events) + [event for event in self.events if not completion_event(event)]
                error.native_event_count = self.event_count
                if self.failure_capture is None:
                    self.failure_capture = self._capture_failure(folder, window['started_at'])
                raise
            finally:
                with self.lock:
                    self.log = None
                self._publish_settlements(folder)
                window['ended_at'] = now()
                write_json(folder / 'execution-window.json', window)
            result = {'executor': executor, 'core_version': self.lib.AsstGetVersion().decode(),
                    'events': self.events, 'event_count': self.event_count, 'completion_events': self.completion_events,
                    'evidence_dir': str(folder), 'session_directory': str(self.folder)}
            if self.progress is not None:
                result['progress'] = self.progress.state()
            if executor == 'stalled' and control.get('reclamation'):
                result.update(error=f"no_progress: RA-1 stopped at {result['progress']['last_signal']}",
                              error_code='no_progress', next='inspect_reclamation')
            elif executor == 'stalled':
                repeated = result['progress'].get('repeated_step') or {}
                result.update(error=f'no_progress: repeated {repeated.get("task", "native")} target; current exploration retained',
                              error_code='no_progress', next='inspect_then_resume')
            if self.failure_capture is not None:
                from .diagnostics import attach_evidence
                attach_evidence(result, self.failure_capture)
            if self.settlement_progress_error:
                result['settlement_progress_error'] = self.settlement_progress_error
            if control and not control.get('reclamation'):
                result.update(roguelike_settlements=self.roguelike_settlements,
                              stopped_after_current=self.boundary_stop.is_set(), settlement_images=self.settlement_images)
                result.update(stopped_after_battle=self.battle_stop.is_set(), last_combat_end=self.last_combat_end)
                result['at_exploration_boundary'] = self.at_settlement
            if self.mode_completion:
                result['mode_completion'] = self.mode_completion
            return result

    def _cached_frame(self, path):
        from .diagnostics import now
        buffer = ctypes.create_string_buffer(4 * 1280 * 720)
        size = self.lib.AsstGetImage(self.handle, buffer, len(buffer))
        if type(size) is not int or not 0 < size <= len(buffer):
            raise ValueError('MaaCore cached screenshot is unavailable')
        data = buffer.raw[:size]
        if not data.startswith(b'\x89PNG\r\n\x1a\n'):
            raise ValueError('MaaCore cached screenshot format requires inspection')
        path.write_bytes(data)
        return {'path': str(path.resolve()), 'observed_at': now(), 'source': 'maacore_cached_frame'}

    def _capture_failure(self, folder, since):
        from .diagnostics import failure_evidence, now
        result = failure_evidence(self.settings, folder, since, self._cached_frame)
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
