"""Persistent jobs. Process completion and game completion are distinct."""
from contextlib import contextmanager
from collections import deque
import csv
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from uuid import uuid4
from .cancellation import check_cancel
from .config import RUNTIME, RUNS, Settings, child_environment, write_json
from .state import stage_matches
from .storage import retain_observation, retention_scope
from .logio import ProcessLog, worker_log

LOCK_DIRECTORY = Path(os.environ.get('LOCALAPPDATA', Path.home() / 'AppData/Local')) / 'Maa-Agent/locks'


class DeviceBusy(ValueError):
    def __init__(self, message, owners=None):
        super().__init__(message)
        self.owners = owners or []


def run_folder(run_id):
    if not run_id or any(c not in '0123456789abcdef' for c in run_id):
        raise ValueError('Invalid run id')
    current = RUNS / run_id
    legacy = RUNTIME / 'runs' / run_id
    return legacy if legacy.is_dir() and not current.exists() else current


def process_paths(owners):
    command = "[Console]::OutputEncoding=[Text.UTF8Encoding]::new(); Get-CimInstance Win32_Process -Filter \"Name='maa.exe'\" | Select-Object ProcessId,ExecutablePath | ConvertTo-Json -Compress"
    try:
        result = subprocess.run(['powershell.exe', '-NoProfile', '-Command', command],
                                capture_output=True, text=True, encoding='utf-8-sig', timeout=5,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if result.returncode:
            raise ValueError(result.stderr.strip())
        rows = json.loads(result.stdout or '[]')
        rows = rows if isinstance(rows, list) else [rows]
        paths = {str(row['ProcessId']): row.get('ExecutablePath') for row in rows}
        return [{**owner, 'path': paths.get(owner['pid'])} for owner in owners]
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return [{**owner, 'path_status': str(error)} for owner in owners]


def adb_paths(configured):
    detail = {'configured': str(configured), 'processes': [], 'status': 'unavailable'}
    if os.name != 'nt':
        detail['reason'] = 'Windows process-path query applies on Windows deployments'
        return detail
    command = "[Console]::OutputEncoding=[Text.UTF8Encoding]::new(); Get-CimInstance Win32_Process -Filter \"Name='adb.exe'\" | Select-Object ProcessId,ExecutablePath | ConvertTo-Json -Compress"
    try:
        result = subprocess.run(['powershell.exe', '-NoProfile', '-Command', command],
                                capture_output=True, text=True, encoding='utf-8-sig', timeout=5,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if result.returncode:
            raise ValueError(result.stderr.strip())
        rows = json.loads(result.stdout.strip() or '[]')
        rows = rows if isinstance(rows, list) else [rows]
        detail['processes'] = [{'pid': row['ProcessId'], 'path': row.get('ExecutablePath')} for row in rows]
        paths = [row.get('ExecutablePath') for row in rows if row.get('ExecutablePath')]
        detail['status'] = 'mismatch' if any(
            os.path.normcase(str(Path(path).resolve())) != os.path.normcase(str(Path(configured).resolve()))
            for path in paths) else 'aligned' if paths else 'unavailable'
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        detail['reason'] = str(error)
    return detail


@contextmanager
def device_lock():
    """One active controller per user, shared across checkout/runtime locations."""
    from .guard import assert_clear
    assert_clear()
    RUNTIME.mkdir(parents=True, exist_ok=True)
    LOCK_DIRECTORY.mkdir(parents=True, exist_ok=True)
    with (LOCK_DIRECTORY / 'device.lock').open('a+b') as file:
        import msvcrt
        file.seek(0)
        try:
            if file.read(1) == b'':
                file.write(b'0')
                file.flush()
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise DeviceBusy('device_busy: another harness operation owns the device') from error
        try:
            output = subprocess.check_output(['tasklist','/FI','IMAGENAME eq maa.exe','/FO','CSV','/NH'], encoding='utf-8', errors='replace', creationflags=subprocess.CREATE_NO_WINDOW)
            owners = [{'image': row[0], 'pid': row[1]} for row in csv.reader(output.splitlines())
                      if len(row) > 1 and row[0].lower() == 'maa.exe']
            if owners:
                owners = process_paths(owners)
                raise DeviceBusy(f'device_busy: external MAA/maa-cli processes: {owners}; close an idle desktop MAA window or stop the other controller first', owners)
            yield
        finally:
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)


def execute(settings, task, folder, timeout=180, on_tick=None, verbosity=1, *, capture=None, frame_interval=0, cancel_paths=()):
    """Caller owns device_lock. No shell interpolation and bounded cancellation."""
    folder.mkdir(parents=True, exist_ok=True)
    write_json(folder / 'task.json', task)
    from .diagnostics import now, failure_evidence
    if not math.isfinite(frame_interval) or (frame_interval != 0 and frame_interval < 2):
        raise ValueError('frame_interval requires at least two seconds')
    evidence, frames = None, []
    cancellations = (folder / 'cancel', *(Path(path) for path in cancel_paths))
    check_cancel(cancellations)
    prepared = {}
    def prepare_capture():
        try:
            from .vision import ReadOnlyCapture
            prepared['controller'] = ReadOnlyCapture(settings)
        except Exception as error:
            prepared['error'] = error
    capture_setup = threading.Thread(target=prepare_capture, name='maa-readonly-capture-setup', daemon=True)
    asynchronous = []
    def capture_failure():
        capture_setup.join(1.5)
        def snapshot(path):
            if 'controller' in prepared:
                return prepared['controller'].capture(path)
            raise RuntimeError(str(prepared.get('error', 'Read-only screenshot connection still initializing')))
        asynchronous.append(failure_evidence(settings, folder, window['started_at'], snapshot))
    with retention_scope(settings.data / 'debug'), ProcessLog(folder / 'cli.log', on_failure=capture_failure) as log:
        window = {'started_at': now(), 'debug_dir': str(settings.data / 'debug')}
        write_json(folder / 'execution-window.json', window)
        started, next_frame = time.monotonic(), 0
        process = None
        try:
            env = settings.cli_environment()
            check_cancel(cancellations)
            process = subprocess.Popen([str(settings.cli), 'run', str(folder / 'task.json'), '--batch',
                                        '-' + 'v' * verbosity, '-p', settings.profile, '-a', settings.device],
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            capture_setup.start()
            log.attach(process.stdout)
            deadline = time.monotonic() + timeout
            reason = None
            next_tick = 0
            while process.poll() is None:
                from .guard import assert_clear
                assert_clear()
                cancelled = any(path.exists() for path in cancellations)
                if cancelled or time.monotonic() > deadline:
                    reason = 'cancelled' if cancelled else 'timed_out'
                    if reason == 'timed_out' and evidence is None:
                        evidence = failure_evidence(settings, folder, window['started_at'], capture)
                    break
                if frame_interval and capture is not None and time.monotonic() >= next_frame:
                    try:
                        frame = capture(folder / 'frames' / f'{len(frames):05d}.png')
                        frames.append({**frame, 'elapsed_seconds': round(time.monotonic() - started, 3)})
                    except Exception as error:
                        frames.append({'path': '', 'elapsed_seconds': round(time.monotonic() - started, 3), 'capture_error': str(error)})
                    write_json(folder / 'frames.json', {'time_base': 'executor_wall_seconds', 'frames': frames})
                    next_frame = time.monotonic() + frame_interval
                if on_tick is not None and time.monotonic() >= next_tick:
                    on_tick()
                    next_tick = time.monotonic() + 3
                time.sleep(.25)
        finally:
            if process is not None:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                process.wait()
            window['ended_at'] = now()
            write_json(folder / 'execution-window.json', window)
    if asynchronous:
        evidence = asynchronous[0]
    elif log.failure_seen.is_set():
        evidence = {'status': 'pending', 'record': str(folder / 'failure-evidence.json'),
                    'capture_error': getattr(log, 'failure_callback_error', None)}
    if process.returncode and evidence is None and reason != 'cancelled':
        evidence = failure_evidence(settings, folder, window['started_at'], capture)
    result = {'executor': reason or ('completed' if process.returncode == 0 else 'failed'),
            'exit_code': process.returncode,
            'log_capture_complete': not log.drain_incomplete,
            'game_result': 'unknown', 'game_stopped': False}
    if evidence is not None:
        from .diagnostics import attach_evidence
        attach_evidence(result, evidence)
    return result


def start_job(task, context, timeout, sync=False):
    interval = context.get('frame_interval', 0)
    if not math.isfinite(interval) or (interval != 0 and interval < 2):
        raise ValueError('record-frames uses zero (disabled) or an interval of at least two seconds')
    run_id = uuid4().hex
    folder = run_folder(run_id)
    if context['kind'] == 'copilot':
        from .copilot import copilot_request
        original = Path(task['tasks'][0]['params']['filename'])
        document = getattr(task, 'document', None)
        if document is None:
            document = copilot_request(original)[0].document
        write_json(folder / 'copilot.json', document)
        task['tasks'][0]['params']['filename'] = str(folder / 'copilot.json')
    write_json(folder / 'request.json', {'task':task, 'context':context, 'timeout':timeout})
    write_json(folder / 'result.json', {'run_id':run_id,'executor':'queued','game_result':'unknown'})
    try:
        if sync:
            with worker_log(folder / 'worker.log'):
                worker(run_id)
        else:
            with (folder / 'worker.log').open('wb') as output:
                process = subprocess.Popen([sys.executable,'-m','maa_agent','_worker',run_id], stdout=output, stderr=output,
                                           env=child_environment(),
                                           creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0), start_new_session=os.name != 'nt',
                                           cwd=str(Path(__file__).resolve().parents[1]))
    except Exception as error:
        result = json.loads((folder / 'result.json').read_text(encoding='utf-8-sig'))
        if isinstance(result, dict) and result.get('executor') == 'queued':
            result.update(executor='error', error=str(error), next='inspect_evidence')
            write_json(folder / 'result.json', result)
        raise
    if sync:
        return poll(run_id)
    return {'run_id':run_id, 'executor':'queued', 'worker_pid':process.pid, 'next':'poll'}


def worker(run_id):
    from .vision import Vision
    from .state import verdict
    folder = run_folder(run_id)
    request = json.loads((folder / 'request.json').read_text(encoding='utf-8-sig'))
    result = {'run_id':run_id,'executor':'starting','game_result':'unknown',
              'context':request.get('context', {})}
    try:
        settings = Settings.load()
        with device_lock(), retention_scope(settings.data / 'debug'):
            if (folder / 'cancel').exists():
                result.update(executor='cancelled', game_stopped=False)
                return
            vision = Vision(settings)
            before = retain_observation(vision.observe(evidence_dir=folder, name='before'), folder, 'before')
            context = request['context']
            result.update(before=before, context=context, preflight_passed=False)
            write_json(folder / 'result.json', result)
            if context['kind'] == 'copilot':
                confirmed_formation = (context.get('from_formation') and before['state'] == 'formation'
                                       and bool(context.get('expected_stage', '').strip()))
                if not confirmed_formation and (before['state'] != 'stage_ready' or not stage_matches(context['expected_stage'], before['stage_text'])):
                    raise ValueError('precondition_failed: expected stage must be visible on stage-ready page')
                from .copilot import copilot_request, verify_stage_id
                _, internal = copilot_request(request['task']['tasks'][0]['params']['filename'])
                if context.get('stage_id') and context['stage_id'] != internal:
                    raise ValueError('precondition_failed: stored stage ID differs from the executable Copilot')
                difficulty = context.get('difficulty')
                if difficulty and before.get('difficulty') and before['difficulty'] != difficulty:
                    raise ValueError('precondition_failed: stage difficulty differs from the requested mode')
                result['stage_binding'] = verify_stage_id(
                    settings, context['expected_stage'], internal, before,
                    activity=context.get('activity'), stage_id=context.get('selected_stage_id'), difficulty=difficulty)
                context['stage_id'] = internal
            elif context['kind'] == 'resume':
                parent = json.loads((run_folder(context['parent']) / 'request.json').read_text(encoding='utf-8-sig'))
                parent_result = poll(context['parent'])
                if not parent_result.get('preflight_passed') or parent_result['executor'] not in ('completed','failed','cancelled','timed_out'):
                    raise ValueError('precondition_failed: parent must have passed preflight and stopped its executor')
                if parent['context'].get('stage_id') != context['stage_id'] or before['state'] != 'in_battle':
                    raise ValueError('precondition_failed: resume requires active battle and matching parent stage')
            result.update(executor='running', preflight_passed=True)
            write_json(folder / 'result.json', result)
            if (folder / 'cancel').exists():
                result.update(executor='cancelled', game_stopped=False)
                return
            if context.get('skip_story'):
                result.update(execute(settings, request['task'], folder, request['timeout'],
                                      on_tick=lambda: vision.story_step(cancel_paths=(folder / 'cancel',)), capture=vision.capture,
                                      frame_interval=context.get('frame_interval', 0)))
            else:
                result.update(execute(settings, request['task'], folder, request['timeout'], capture=vision.capture,
                                      frame_interval=context.get('frame_interval', 0)))
            if context.get('skip_story') and result['executor'] == 'completed':
                from .workflow import settle
                proxy_options = {'save_auto_deploy': True} if context.get('save_auto_deploy') is True else {}
                after = settle(vision, folder, True, **proxy_options)
            else:
                after = retain_observation(vision.observe(evidence_dir=folder, name='after'), folder, 'after')
            result['after'] = after
            write_json(folder / 'result.json', {**result, 'executor': 'running'})
            # A successful CLI can exit during the black transition before settlement.
            for _ in range(3):
                if result['executor'] != 'completed' or after['state'] != 'unknown':
                    break
                time.sleep(2)
                after = retain_observation(vision.observe(evidence_dir=folder, name='after'), folder, 'after')
                result['after'] = after
                write_json(folder / 'result.json', {**result, 'executor': 'running'})
            from .workflow import confirm_proxy_save, dismiss_settlement
            if after['state'] == 'auto_deploy_save_prompt':
                after = confirm_proxy_save(vision, after, context.get('save_auto_deploy') is True, (folder / 'cancel',))
                result['after'] = retain_observation(after, folder, 'after')
            result['game_result'] = verdict(after, context.get('expected_kills',400))
            if context.get('save_auto_deploy') is True and result['executor'] == 'completed' and result['game_result'] == 'full_clear':
                result['settlement_return'] = dismiss_settlement(vision, folder, context.get('skip_story', False), save_auto_deploy=True)
            if after['state'] == 'in_battle':
                result['next'] = 'monitor_or_resume'
            elif result['game_result'] == 'unknown':
                result['next'] = 'observe_or_verify'
            else:
                result['next'] = 'review_result'
    except InterruptedError:
        result.update(executor='cancelled', game_stopped=False, next='observe_or_verify')
    except Exception as error:
        result.update(executor='error', error=str(error), next='inspect_evidence')
        from .workflow import ProxySaveWaiting
        if isinstance(error, ProxySaveWaiting):
            result.update(after=error.observation, game_result=verdict(error.observation), next='save-auto-deploy')
    finally:
        write_json(folder / 'result.json', result)


def poll(run_id):
    folder = run_folder(run_id)
    result = json.loads((folder / 'result.json').read_text(encoding='utf-8-sig'))
    evidence = folder / 'failure-evidence.json'
    capture = result.get('evidence') or result.get('diagnostic_evidence')
    if evidence.is_file() and (not capture or capture.get('status') == 'pending'):
        capture = json.loads(evidence.read_text(encoding='utf-8-sig'))
    if capture:
        from .diagnostics import attach_evidence
        attach_evidence(result, capture)
    candidates = [folder / 'cli.log'] + sorted(folder.glob('cli.[0-9]*.log'), reverse=True)
    recent = []
    for path in candidates:
        try:
            with path.open(encoding='utf-8-sig', errors='replace') as log:
                recent = [line.rstrip('\r\n') for line in deque(log, maxlen=12 - len(recent))] + recent
        except FileNotFoundError:
            continue
        if len(recent) == 12:
            break
    if recent:
        result['recent_events'] = recent
    result['evidence_dir'] = str(folder)
    if (folder / 'verification.json').exists():
        result['verification'] = json.loads((folder / 'verification.json').read_text(encoding='utf-8-sig'))
    result['handoff'] = handoff_summary(folder, result)
    return result


def handoff_summary(folder, result):
    """Describe saved evidence for an agent without inferring current game state."""
    context = result.get('context')
    warnings = []
    if context is None:
        try:
            context = json.loads((folder / 'request.json').read_text(encoding='utf-8-sig')).get('context', {})
        except (OSError, ValueError, AttributeError) as error:
            context = {}
            warnings.append(f'Request unavailable: {error}')
    if not isinstance(context, dict):
        if context is not None:
            warnings.append('Task context requires a JSON object')
        context = {}
    last_observation = result.get('after') or result.get('before') or {}
    evidence = {name: str(folder / name) for name in (
        'request.json', 'result.json', 'copilot.json', 'task.json',
        'cli.log', 'worker.log', 'verification.json', 'exit.json', 'plan.json', 'native/native-result.json',
        'native-result.json', 'failure-evidence.json', 'native/failure-evidence.json', 'frames.json'
    ) if (folder / name).is_file()}
    screenshot = last_observation.get('screenshot')
    screenshot_available = bool(screenshot and Path(screenshot).is_file())
    if screenshot:
        evidence['screenshot'] = screenshot
    executor = result.get('executor')
    next_action = result.get('next')
    if not next_action:
        next_action = 'poll' if executor in ('queued', 'starting', 'running') else 'observe_or_verify'
    return {
        'context': context,
        'parent_run_id': context.get('parent'),
        'executor': executor,
        'game_result': result.get('game_result', 'unknown'),
        'last_observation': {
            'phase': 'after' if result.get('after') else 'before' if result.get('before') else None,
            'state': last_observation.get('state', 'unknown'),
            'observed_at': last_observation.get('observed_at'),
            'screenshot': screenshot,
            'screenshot_available': screenshot_available,
        },
        'evidence': evidence,
        'next': next_action,
        'requires_fresh_observation': True,
        'warnings': warnings,
    }


def cancel_and_wait(run_id, timeout=30):
    """Wait for the worker's terminal result before another device operation."""
    folder = run_folder(run_id)
    if not (folder / 'request.json').exists():
        raise ValueError('Unknown run')
    (folder / 'cancel').touch()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = poll(run_id)
        if result['executor'] in ('completed', 'failed', 'cancelled', 'timed_out', 'error', 'stalled'):
            return result['executor']
        time.sleep(.25)
    raise TimeoutError('executor_stop_not_verified: no game inputs sent')
