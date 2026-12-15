"""Windows Task Scheduler hosts managed runs independently of terminal Job Objects."""
import ctypes
import json
import os
import subprocess
import sys
import time
from ctypes import wintypes
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from ..artifacts.log_reader import timestamp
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
from ..execution import TERMINAL_EXECUTORS
from ..execution.runner import run_folder
from ..execution.waiting import wait_for_change

BATTLE_JOBS = ('fight', 'advance-stage', 'advance-chain')


def creation_time(pid):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetProcessTimes.argtypes = (wintypes.HANDLE, *([ctypes.POINTER(wintypes.FILETIME)] * 4))
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        values = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *(ctypes.byref(value) for value in values)):
            return None
        return values[0].dwHighDateTime * 2**32 + values[0].dwLowDateTime
    finally:
        kernel.CloseHandle(handle)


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
    environment = {key: value for key, value in child_environment().items() if key in
                   ('MAA_AGENT_ROOT', 'MAA_AGENT_RUNTIME_DIR', 'MAA_AGENT_RUNS_DIR', 'MAA_AGENT_ACCOUNT_DATA_DIR', 'MAA_AGENT_SETTINGS')}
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
        failed = {'run_id': run_id, 'executor': 'error', 'error': str(error), 'evidence_dir': str(folder)}
        try:
            scheduler('remove', folder)
            failed['scheduler_cleanup'] = {'removed': True}
        except Exception as cleanup_error:
            failed['scheduler_cleanup'] = {'removed': False, 'error': str(cleanup_error)}
        write_json(folder / 'result.json', failed)
        raise
    return {'run_id': run_id, 'executor': 'queued', 'host': 'windows_task_scheduler',
            'task_name': host['task_name'], 'next': ('poll ' if kind in BATTLE_JOBS else 'daemon status ') + run_id}


def status(run_id, *, wait=0):
    folder = run_folder(run_id)
    if not (folder / 'host.json').is_file():
        raise ValueError('Select a managed daemon run: its directory must contain host.json')
    host = read_json(folder / 'host.json')
    snapshot = wait_for_change(lambda: _snapshot(folder, run_id, host), wait)
    snapshot['scheduler'] = scheduler('status', folder)
    return snapshot


def _snapshot(folder, run_id, host):
    state_file = folder / 'daemon-state.json'
    state = read_json(state_file) if state_file.is_file() else {}
    current = creation_time(state['pid']) if state.get('pid') else None
    result = read_json(folder / 'result.json')
    progress_file = Path(result['progress_file']) if result.get('progress_file') else None
    progress = read_json(progress_file) if progress_file and progress_file.is_file() else None
    if result.get('stopped_after_battle') and result.get('phases'):
        progress = result['phases'][-1].get('execution', {}).get('progress', progress)
    if progress is not None:
        age = max(0, (datetime.now(UTC) - timestamp(progress['observed_at'])).total_seconds())
        progress['report_age_seconds'] = round(age, 2)
        progress['last_event_seconds_ago'] += age
        progress['last_progress_seconds_ago'] += age
        if age > 10 and result.get('executor') in ('starting', 'running'):
            progress['status'] = 'progress_report_stale'
    if result.get('context', {}).get('kind') in BATTLE_JOBS:
        progress = result.get('progress')
    logs = dict(result.get('logs', {}))
    if logs.get('native'):
        directory = Path(logs['native']).parent
        logs['native_files'] = [{'path': str(path), 'bytes': path.stat().st_size} for path in sorted(directory.glob('asst*.log')) if path.is_file()]
    completed = result.get('settlements', [])
    summary = {'completed_runs': len(completed), 'last_settlement': completed[-1] if completed else None}
    finished_dirs = {Path(directory).resolve() for item in result.get('phases', [])
                     for directory in [item.get('directory') or item.get('execution', {}).get('evidence_dir')]
                     if directory}
    active_dir = result.get('active_phase_dir') or (str(Path(logs['events']).parent) if logs.get('events') else None)
    if active_dir and Path(active_dir).resolve() not in finished_dirs:
        settlement_file = Path(active_dir) / 'settlements.json'
        if settlement_file.is_file():
            active = read_json(settlement_file)
            already_archived = active.get('last_settlement') in completed
            if not already_archived:
                summary['completed_runs'] += active['completed_runs']
            if active.get('last_settlement') and not already_archived:
                summary['last_settlement'] = active['last_settlement']
    if result.get('context', {}).get('kind') == 'reclamation':
        summary['completed_runs'] = result['completed_runs']
        if progress and result.get('active_phase') == 'native' and result['executor'] == 'running':
            summary['completed_runs'] += progress['completed_runs']
        summary['requested_runs'] = result['requested_runs']
    last = summary['last_settlement']
    if last:
        summary['last_settlement'] = {'observed_at': last.get('observed_at'),
                                      'details': last.get('body', {}).get('details', {})}
        if last.get('boundary'):
            summary['last_settlement']['boundary'] = last['boundary']
        if last.get('source'):
            summary['last_settlement']['source'] = last['source']
    return {'run_id': run_id, 'task': host['task_name'], 'state': state, 'executor': result.get('executor'),
            'process_alive': current is not None and current == state.get('process_creation_time'),
            'progress': progress, 'settlements': summary, 'logs': logs,
            'stopped_after_battle': result.get('stopped_after_battle', False),
            'battle_pause': result.get('battle_pause'),
            'evidence_dir': str(folder)}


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
    result = {'run_id': folder.name, 'executor': 'error', 'evidence_dir': str(folder)}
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
            from ..errors import error_code
            traceback.print_exc()
            result.update(executor='error', error=str(error), error_code=error_code(error)[0])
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
