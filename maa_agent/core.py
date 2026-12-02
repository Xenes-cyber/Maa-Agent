"""Direct official MaaCore C API for tasks absent from the maa-cli schema.

Interface: MaaAssistantArknights src/Python/asst/asst.py and include/AsstCaller.h.
The caller owns device_lock, and all task callbacks remain local.
"""
import ctypes
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time
from .config import ROOT, Settings, option, project_path, write_json
from .logio import ProcessLog, text_log
from .storage import retention_scope


def execute_core(settings, tasks, folder, timeout=1800, cancel_paths=()):
    """Keep native stdout and library lifetime inside a foreground child."""
    folder.mkdir(parents=True, exist_ok=True)
    fields = {name: str(getattr(settings, name)) for name in ('cli', 'data', 'adb', 'device', 'profile')}
    fields['config'] = str(settings.config) if settings.config is not None else None
    resolved = settings.resources or settings.__dict__.get('_discovered_resources')
    fields['resources'] = str(resolved) if resolved is not None else None
    cancel_paths = tuple(Path(path) for path in cancel_paths)
    write_json(folder / 'core-request.json', {'settings': fields, 'tasks': tasks, 'timeout': timeout,
                                            'cancel_paths': [str(path) for path in cancel_paths]})
    (folder / 'native-result.json').unlink(missing_ok=True)
    if any(path.exists() for path in (folder / 'cancel', *cancel_paths)):
        return {'executor': 'cancelled', 'events': [], 'evidence_dir': str(folder)}
    reason = None
    with retention_scope(settings.data / 'debug'), ProcessLog(folder / 'core.log') as log:
        process = subprocess.Popen([sys.executable, '-m', 'maa_agent', '_core-worker', str(folder)],
                                   cwd=str(ROOT), env=settings.cli_environment(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        log.attach(process.stdout)
        try:
            deadline = time.monotonic() + timeout + 30
            while True:
                cancelled = any(path.exists() for path in (folder / 'cancel', *cancel_paths))
                if cancelled or time.monotonic() >= deadline:
                    reason = 'cancelled' if cancelled else 'timed_out'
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
    result_path = folder / 'native-result.json'
    if result_path.is_file():
        result = json.loads(result_path.read_text(encoding='utf-8-sig'))
    else:
        result = {'executor': reason or 'error', 'evidence_dir': str(folder)}
        if reason is None:
            result['error'] = f'MaaCore worker exited {process.returncode}; inspect {folder / "core.log"}'
    if reason:
        result['executor'] = reason
    result['log_capture_complete'] = not log.drain_incomplete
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
        result = _execute_native(Settings(**fields), request['tasks'], folder, request['timeout'],
                                 cancel_paths=request.get('cancel_paths', ()))
        events = result.pop('events', [])
        result['event_count'] = len(events)
        result['completion_events'] = [e for e in events if
            (e.get('body', {}).get('what') in ('OperBoxInfo', 'DepotInfo')
             and e['body'].get('details', {}).get('done') is True)
            or e.get('body', {}).get('what') in ('OperProgressDetail', 'StageDrops', 'FightTimes', 'SanityBeforeStage')
            or e.get('message') in (0, 1, 10000)]
    except Exception as error:
        result = {'executor': 'error', 'error': str(error), 'evidence_dir': str(folder)}
    write_json(folder / 'native-result.json', result)


def _execute_native(settings, tasks, folder, timeout=1800, cancel_paths=()):
    folder.mkdir(parents=True, exist_ok=True)
    cancel_paths = tuple(Path(path) for path in cancel_paths)
    write_json(folder / 'task.json', {'tasks': tasks})
    lib_dir = project_path(option('MAA_AGENT_CORE_DIR', settings.data / 'lib'))
    name = {'Windows': 'MaaCore.dll', 'Darwin': 'libMaaCore.dylib', 'Linux': 'libMaaCore.so'}[platform.system()]
    path = lib_dir / name
    if not path.is_file():
        raise ValueError(f'Set core_dir in config/agent.toml to the installed MaaCore directory: {path}')
    directory_handle = os.add_dll_directory(str(lib_dir)) if os.name == 'nt' else None
    callback_type = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_char_p, ctypes.c_void_p)
    lib = (ctypes.WinDLL if os.name == 'nt' else ctypes.CDLL)(str(path))
    ptr = ctypes.c_void_p
    string = ctypes.c_char_p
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
    }
    for name, (restype, argtypes) in definitions.items():
        function = getattr(lib, name)
        function.restype, function.argtypes = restype, argtypes
    events = []
    errors = []
    handle = None
    with text_log(folder / 'events.jsonl') as log:
        @callback_type
        def callback(message, details, custom):
            try:
                body = json.loads(details.decode('utf-8')) if details else {}
                event = {'message': message, 'body': body}
                events.append(event)
                log.write(json.dumps(event, ensure_ascii=False) + '\n')
                log.flush()
                if message in (0, 1, 10000):
                    errors.append(event)
            except (ValueError, UnicodeError, OSError) as error:
                errors.append({'callback_error': str(error)})
        try:
            if not lib.AsstSetUserDir(str(folder).encode()):
                raise RuntimeError('MaaCore rejected its local log directory')
            roots = [settings.resource_root().parent]
            for root in roots:
                if not lib.AsstLoadResource(str(root).encode()):
                    raise RuntimeError(f'MaaCore resource load failed: {root}')
            handle = lib.AsstCreateEx(callback, None)
            if not handle:
                raise RuntimeError('MaaCore instance creation failed')
            profile = settings.profile_content()
            touch = profile.get('instance_options', {}).get('touch_mode', 'MaaTouch')
            touch = {'MaaTouch': 'maatouch', 'Minitouch': 'minitouch', 'Adb': 'adb', 'ADB': 'adb'}.get(touch, touch)
            if not lib.AsstSetInstanceOption(handle, 2, str(touch).encode()):
                raise RuntimeError('MaaCore rejected touch_mode')
            connection = profile.get('connection', {}).get('config', 'General')
            if not lib.AsstConnect(handle, str(settings.adb).encode(), settings.device.encode(), connection.encode()):
                raise RuntimeError('MaaCore ADB connection failed')
            for task in tasks:
                if not lib.AsstAppendTask(handle, task['type'].encode(), json.dumps(task.get('params', {}), ensure_ascii=False).encode()):
                    raise ValueError(f'Installed MaaCore rejected task {task["type"]}; inspect events.jsonl')
            if any(path.exists() for path in (folder / 'cancel', *cancel_paths)):
                return {'executor': 'cancelled', 'events': events, 'evidence_dir': str(folder)}
            if not lib.AsstStart(handle):
                raise RuntimeError('MaaCore task start failed')
            deadline = time.monotonic() + timeout
            executor = 'completed'
            while lib.AsstRunning(handle):
                cancelled = any(path.exists() for path in (folder / 'cancel', *cancel_paths))
                if cancelled or time.monotonic() > deadline:
                    executor = 'cancelled' if cancelled else 'timed_out'
                    lib.AsstStop(handle)
                    break
                time.sleep(.25)
            if errors and executor == 'completed':
                executor = 'failed'
            return {'executor': executor, 'core_version': lib.AsstGetVersion().decode(),
                    'events': events, 'evidence_dir': str(folder)}
        finally:
            if handle:
                lib.AsstStop(handle)
                lib.AsstDestroy(handle)
            if directory_handle:
                directory_handle.close()
