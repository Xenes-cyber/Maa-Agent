"""Windows Task Scheduler hosts managed runs independently of terminal Job Objects."""
import json
import math
import os
import stat
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from uuid import uuid4

from ..artifacts.log_reader import required_timestamp
from ..config import (
    RUNS,
    Settings,
    child_environment,
    option,
    project_path,
    read_json,
    restore_worker_paths,
    worker_directory,
    worker_fields,
    write_json,
)
from ..contracts import DaemonSnapshot, DaemonStatus, Object, Progress
from ..device.recognition.uid import redact_uid_text
from ..errors import saved_error_code, task_error
from ..execution import TERMINAL_EXECUTORS, leases
from ..execution.runner import (
    active_settlements,
    read_daemon_state,
    run_folder,
    settlement_summary,
)
from ..execution.runs import daemon_alive
from ..execution.waiting import result_reader, wait_for_change

BATTLE_JOBS = ('fight', 'advance-stage', 'advance-chain')


def creation_time(pid):
    """Keep lookup errors distinct from an exited owner when listing records."""
    return leases.creation_time(pid, strict=True)


def scheduler(action, folder):
    """Pass all task paths as arguments; PowerShell code itself stays fixed."""
    script = r'''
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new()
$data=$env:MAA_AGENT_SCHEDULER_HOST | ConvertFrom-Json
switch ($env:MAA_AGENT_SCHEDULER_ACTION) {
 'start' {
  $act=New-ScheduledTaskAction -Execute $data.python -Argument $data.arguments -WorkingDirectory $data.cwd
  $user=[Security.Principal.WindowsIdentity]::GetCurrent().Name
  $principal=New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
  $settings=New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew
  Register-ScheduledTask -TaskName $data.task_name -Action $act -Principal $principal -Settings $settings | Out-Null
  Start-ScheduledTask -TaskName $data.task_name
 }
 'status' {
  $task=Get-ScheduledTask -TaskName $data.task_name -ErrorAction SilentlyContinue
  $info=if($task){Get-ScheduledTaskInfo -TaskName $data.task_name}
  @{state=if($task){[string]$task.State}else{'absent'};last_result=if($info){$info.LastTaskResult}else{$null}} | ConvertTo-Json -Compress
 }
 'remove' {
  $task=Get-ScheduledTask -TaskName $data.task_name -ErrorAction SilentlyContinue
  if($task){Unregister-ScheduledTask -InputObject $task -Confirm:$false -ErrorAction Stop}
 }
}
'''
    environment = dict(os.environ, MAA_AGENT_SCHEDULER_ACTION=action,
                       MAA_AGENT_SCHEDULER_HOST=(folder / 'host.json').read_text(encoding='utf-8-sig'))
    result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script],
                            env=environment,
                            capture_output=True, text=True, encoding='utf-8-sig', timeout=30,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise ValueError(f'daemon_host_environment: Task Scheduler {action} failed: {result.stderr.strip()}')
    return json.loads(result.stdout) if action == 'status' and result.stdout.strip() else {}


_DAEMON_ENV_KEYS = (
    'MAA_AGENT_ROOT', 'MAA_AGENT_RUNTIME_DIR', 'MAA_AGENT_RUNS_DIR',
    'MAA_AGENT_ACCOUNT_DATA_DIR', 'MAA_AGENT_SETTINGS',
    'MAA_AGENT_POLICY_FILE', 'MAA_AGENT_GAME_DATA_DIR',
    'MAA_AGENT_CONFIG_DIR', 'MAA_AGENT_DATA_DIR',
    'MAA_AGENT_CLIENT_TYPE', 'MAA_AGENT_FULL_OUTPUT',
    'MAA_AGENT_MAX_OBSERVATIONS', 'MAA_AGENT_SCREENSHOT_MB', 'MAA_AGENT_LOG_MB',
    'MAA_AGENT_WATCHDOG_REPEATS', 'MAA_AGENT_WATCHDOG_SECONDS',
    'MAA_AGENT_RECOVERY_ATTEMPTS', 'MAA_AGENT_DEEP_EXPLORATION_WARN_AFTER',
)


def start(settings, plan, stop_current=False, timeout=604800, *, stop_battle=False):
    if stop_current and stop_battle:
        raise ValueError('Choose one stop boundary: current exploration or battle')
    from ..execution.ownership import device_lock
    run_id = uuid4().hex
    folder = RUNS / run_id
    fields = worker_fields(settings)
    python = Path(sys.executable).with_name('pythonw.exe')
    if not python.is_file():
        raise ValueError('daemon_host_environment: the project Windows Python environment requires pythonw.exe for hidden hosting')
    host = {'task_name': 'Maa-Agent-' + run_id, 'python': str(python),
            'arguments': subprocess.list2cmdline([str(folder / 'bootstrap.py')]), 'cwd': worker_directory()}
    environment = {key: value for key, value in child_environment().items() if key in _DAEMON_ENV_KEYS and value}
    if 'MAA_STATE_DIR' in os.environ:
        environment['MAA_STATE_DIR'] = os.environ['MAA_STATE_DIR']
    environment['MAA_AGENT_CORE_DIR'] = str(project_path(option('MAA_AGENT_CORE_DIR', settings.data / 'lib')))
    with device_lock(settings):
        write_json(folder / 'host.json', host)
        write_json(folder / 'daemon-request.json', {'settings': fields, 'plan': plan, 'stop_current': stop_current,
                                                  'stop_battle': stop_battle, 'timeout': timeout, 'environment': environment})
        (folder / 'bootstrap.py').write_text(
            "import json, os, runpy, sys, subprocess, traceback\nfrom pathlib import Path\n"
            "folder=Path(__file__).resolve().parent\n"
            "try:\n"
            " request=json.loads((folder/'daemon-request.json').read_text(encoding='utf-8-sig'))\n"
            " os.environ.update(request['environment'])\n"
            " host=json.loads((folder/'host.json').read_text(encoding='utf-8-sig'))\n"
            " os.chdir(host['cwd']); sys.path.insert(0,host['cwd'])\n"
            " sys.argv=['maa-agent','_daemon-worker',str(folder)]\n"
            " runpy.run_module('maa_agent',run_name='__main__')\n"
            "except Exception as error:\n"
            " result={'run_id':folder.name,'executor':'error','error':str(error),'evidence_dir':str(folder)}\n"
            " (folder/'bootstrap-error.log').write_text(traceback.format_exc(),encoding='utf-8')\n"
            " (folder/'result.json').write_text(json.dumps(result,ensure_ascii=False),encoding='utf-8')\n"
            " cleanup=subprocess.run(['schtasks.exe','/Delete','/TN','Maa-Agent-'+folder.name,'/F'],capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW)\n"
            " result['scheduler_cleanup']={'removed':cleanup.returncode==0}\n"
            " (folder/'result.json').write_text(json.dumps(result,ensure_ascii=False),encoding='utf-8')\n"
            " raise SystemExit(1)\n", encoding='utf-8')
        kind = plan.get('kind', 'roguelike')
        context = {'kind': kind}
        if kind in BATTLE_JOBS:
            if 'stage' in plan:
                context['expected_stage'] = plan['stage']
            write_json(folder / 'request.json', {'context': context, 'timeout': timeout})
        else:
            context['theme'] = plan['params']['theme']
            write_json(folder / 'request.json', {'context': context, 'plan': plan})
        write_json(folder / 'result.json', {'run_id': run_id, 'executor': 'queued', 'evidence_dir': str(folder)})
    try:
        scheduler('start', folder)
    except Exception as error:
        failed: Object = {'run_id': run_id, 'executor': 'error', **task_error(error), 'evidence_dir': str(folder)}
        try:
            scheduler('remove', folder)
            failed['scheduler_cleanup'] = {'removed': True}
        except Exception as cleanup_error:
            failed['scheduler_cleanup'] = {'removed': False, 'error': str(cleanup_error)}
        write_json(folder / 'result.json', failed)
        raise
    return {'run_id': run_id, 'executor': 'queued', 'host': 'windows_task_scheduler',
            'task_name': host['task_name'], 'next': ('poll ' if kind in BATTLE_JOBS else 'daemon status ') + run_id}


def _wait_for_exit(folder, seconds, read):
    """Ignore ordinary callbacks. A terminal publication can precede actual worker exit."""
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError('--wait-exit requires finite nonnegative seconds')
    deadline = time.monotonic() + seconds
    while True:
        state = read_daemon_state(folder)
        alive = daemon_alive(state, require_process_exit=True)
        if alive is False:
            return (state, alive), 'process_exited'
        if alive is None and read().get('executor') in TERMINAL_EXECUTORS:
            return (state, alive), 'terminal_unverified'
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return (state, alive), 'timeout'
        time.sleep(min(.25, remaining))


def status(run_id: str, *, wait: float = 0, wait_exit: float | None = None) -> DaemonStatus:
    folder = run_folder(run_id)
    if not (folder / 'host.json').is_file():
        raise ValueError('Select a managed daemon run: its directory must contain host.json')
    host = read_json(folder / 'host.json')
    reason = None
    if wait_exit is not None:
        if wait:
            raise ValueError('Choose one of --wait and --wait-exit')
        read = result_reader(folder)
        owner, reason = _wait_for_exit(folder, wait_exit, read)
        snapshot = _snapshot(folder, run_id, host, read, owner=owner)
    else:
        read = result_reader(folder) if wait else None
        snapshot = wait_for_change(lambda: _snapshot(folder, run_id, host, read), wait)
    try:
        registration = scheduler('status', folder)
    except (OSError, ValueError, subprocess.SubprocessError):
        # A scheduler query failure must not discard a usable result or imply a missing registration.
        registration = {'state': 'unavailable', 'error_code': 'environment'}
    result: DaemonStatus = {**snapshot, 'scheduler': registration}
    if reason:
        result['wait_reason'] = reason
    return result


def _progress_snapshot(result) -> Progress | None:
    """Optional telemetry must not conceal a task receipt or a verified process exit."""
    if result.get('context', {}).get('kind') in BATTLE_JOBS:
        return result.get('progress')
    if result.get('executor') == 'running' and result.get('context', {}).get('mode') == 1:
        if result.get('active_phase') == 'settlement':
            return {'status': 'returning_to_lobby'}
        if result.get('active_phase') == 'sync_recovery':
            return {'status': 'sync_recovery'}
    try:
        progress = None
        if result.get('stopped_after_battle') and result.get('phases'):
            progress = result['phases'][-1].get('execution', {}).get('progress')
        if progress is None:
            if not result.get('progress_file'):
                return None
            progress = read_json(result['progress_file'])
        if not isinstance(progress, dict) or not isinstance(progress.get('status'), str):
            raise ValueError('Expected a progress object')
        if 'completed_runs' in progress and (type(progress['completed_runs']) is not int or progress['completed_runs'] < 0):
            raise ValueError('Expected a nonnegative run count')
        progress = progress.copy()
        age = max(0, (datetime.now(UTC) - required_timestamp(progress['observed_at'])).total_seconds())
        progress['report_age_seconds'] = round(age, 2)
        progress['last_event_seconds_ago'] += age
        progress['last_progress_seconds_ago'] += age
        if age > 10 and result.get('executor') in ('starting', 'running'):
            progress['status'] = 'progress_report_stale'
        return cast(Progress, progress)
    except FileNotFoundError:
        # The worker may not have published its first progress snapshot yet.
        return None
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return {'status': 'progress_unavailable'}


def _native_logs(directory):
    files = []
    try:
        paths = sorted(directory.glob('asst*.log'))
    except OSError:
        return files
    for path in paths:
        try:
            info = path.stat()
        except OSError:
            continue  # The segment may rotate between enumeration and stat.
        if stat.S_ISREG(info.st_mode):
            files.append({'path': str(path), 'bytes': info.st_size})
    return files


def _snapshot(folder, run_id, host, read_result=None, *, owner=None) -> DaemonSnapshot:
    if owner is None:
        state = read_daemon_state(folder)
        alive = daemon_alive(state)
    else:
        state, alive = owner
    result = read_result() if read_result else read_json(folder / 'result.json')
    progress = _progress_snapshot(result)
    logs = dict(result.get('logs', {}))
    if logs.get('native'):
        logs['native_files'] = _native_logs(Path(logs['native']).parent)
    active = active_settlements(result) if result.get('executor') == 'running' else {}
    summary = settlement_summary(result, active)
    if result.get('context', {}).get('kind') == 'reclamation':
        summary['completed_runs'] = result['completed_runs']
        if progress and result.get('active_phase') == 'native' and result['executor'] == 'running':
            summary['completed_runs'] += progress.get('completed_runs', 0)
        summary['requested_runs'] = result['requested_runs']
    snapshot: DaemonSnapshot = {
        'run_id': run_id, 'task': host['task_name'], 'state': state, 'executor': result.get('executor'),
        'process_alive': alive,
        'stale': alive is False and result.get('executor') in ('queued', 'starting', 'running', 'cancellation_requested'),
        'progress': progress, 'settlements': summary, 'logs': logs,
        'stopped_after_battle': result.get('stopped_after_battle', False),
        'battle_pause': result.get('battle_pause'), 'evidence_dir': str(folder),
    }
    deep = result.get('deep_exploration')
    if result.get('executor') == 'running':
        deep = active.get('deep_exploration', deep)
    if deep:
        snapshot['deep_exploration'] = deep
    investment = result.get('investment')
    if result.get('executor') == 'running':
        investment = active.get('investment', investment)
    if investment:
        snapshot['investment'] = investment
    if streak := active.get('investment_progress') or result.get('investment_progress'):
        snapshot['investment_progress'] = streak
        if streak.get('warning') and snapshot['progress'] and snapshot['progress'].get('status') == 'progressing':
            snapshot['progress']['status'] = 'investment_no_progress'
    for key in ('goal_status', 'next', 'actionable_hint', 'observed_state', 'active_phase'):
        if result.get(key):
            snapshot[key] = result[key]
    if isinstance(result.get('error'), str):
        snapshot['error'] = redact_uid_text(result['error'])
    if code := saved_error_code(result):
        snapshot['error_code'] = code
    if snapshot.get('stale'):
        snapshot['next'] = 'observe_or_verify'
    return snapshot


def stop(run_id, after_current=False, timeout=30, *, after_battle=False):
    if after_current and after_battle:
        raise ValueError('Choose one stop boundary: current exploration or battle')
    folder = run_folder(run_id)
    if not (folder / 'host.json').is_file():
        raise ValueError('Select a managed daemon run')
    if after_current:
        from .roguelike import stop_after_current
        return stop_after_current(run_id)
    if after_battle:
        from .roguelike import stop_after_battle
        return stop_after_battle(run_id)
    (folder / 'cancel').touch()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = read_json(folder / 'result.json')
        if result.get('executor') in TERMINAL_EXECUTORS:
            scheduler('remove', folder)
            return {'run_id': run_id, 'executor': result['executor'], 'scheduler_removed': True, 'game_stopped': False}
        time.sleep(.2)
    from ..errors import PendingOperation
    raise PendingOperation('daemon_stop_pending: cancellation marker retained; inspect daemon status before further input')


def worker(folder):
    import traceback

    from ..execution.logio import worker_log
    from .roguelike import run
    folder = Path(folder)
    result: Object = {'run_id': folder.name, 'executor': 'error', 'evidence_dir': str(folder)}
    state = {'pid': os.getpid(), 'start_time': datetime.now(UTC).isoformat()}
    with worker_log(folder / 'worker.log'):
        try:
            state['process_creation_time'] = creation_time(os.getpid())
            request = read_json(folder / 'daemon-request.json')
            plan = request['plan']
            kind = plan.get('kind', 'roguelike')
            if kind in BATTLE_JOBS:
                state['task'] = {'type': kind}
            else:
                state['task'] = {'type': 'Reclamation' if kind == 'reclamation' else 'Roguelike',
                                 'theme': plan['params']['theme'], 'mode': plan['params'].get('mode', 0),
                                 'requested_runs': plan['requested_runs']}
            write_json(folder / 'daemon-state.json', state)
            fields = restore_worker_paths(request['settings'])
            if kind in BATTLE_JOBS:
                from ..battle import background
                result = background.run(Settings(**fields), plan, request['timeout'], folder)
            elif kind == 'reclamation':
                from . import reclamation
                result = reclamation.run(Settings(**fields), request['plan'], request['timeout'], folder=folder)
            else:
                stopping = {'stop_battle': True} if request.get('stop_battle') else {}
                result = run(Settings(**fields), request['plan'], request['stop_current'], request['timeout'], folder=folder, **stopping)
        except InterruptedError:
            result.update(executor='cancelled', game_stopped=False)
        except Exception as error:
            traceback.print_exc()
            result.update(executor='error', **task_error(error))
        finally:
            state['ended_at'] = datetime.now(UTC).isoformat()
            try:
                scheduler('remove', folder)
                result['scheduler_cleanup'] = {'removed': True}
            except Exception as error:
                traceback.print_exc()
                result['scheduler_cleanup'] = {'removed': False, 'error': str(error), 'next': 'daemon stop ' + folder.name}
            write_json(folder / 'result.json', result)
            write_json(folder / 'daemon-state.json', state)
    return result
