"""Persistent jobs. Process completion and game completion are distinct."""
import math
import os
import re
import subprocess
import sys
import threading
import time
from contextlib import ExitStack, suppress
from pathlib import Path
from uuid import uuid4

from ..artifacts import timeline
from ..artifacts.evidence import attach_evidence, restore_evidence
from ..artifacts.observations import restore_ocr_raw, write_compact_result
from ..artifacts.retention import retain_observation, retention_scope
from ..config import (
    RUNS,
    RUNTIME,
    Settings,
    child_environment,
    read_json,
    worker_directory,
    write_json,
)
from ..contracts import Handoff, Poll, SettlementSummary
from ..device.recognition.uid import redact_diagnostics, redact_uid_text
from ..device.state import stage_matches, verdict
from ..errors import InterventionRequired, saved_error_code, task_error
from . import TERMINAL_EXECUTORS, isolation, leases
from .cancellation import check_cancel
from .logio import ProcessLog, recent_log_lines, worker_log
from .ownership import device_lock
from .runs import daemon_alive, run_directories, worker_alive
from .waiting import result_reader, wait_for_change


def run_folder(run_id, *, allow_prefix=False):
    if not isinstance(run_id, str) or not re.fullmatch('[0-9a-f]{1,64}', run_id):
        raise ValueError('Invalid run id')
    current = RUNS / run_id
    legacy = RUNTIME / 'runs' / run_id
    if current.is_dir():
        return current
    if legacy.is_dir():
        return legacy
    if allow_prefix and 6 <= len(run_id) < 32:
        matches = run_directories(RUNS, RUNTIME / 'runs', prefix=run_id)
        if len(matches) == 1:
            return next(iter(matches.values()))
        if len(matches) > 1:
            raise ValueError(f'Ambiguous run_id prefix {run_id}: matches {len(matches)} runs; '
                             'supply a longer prefix or full run_id')
    return current


def process_owner(pid=None):
    """Identify the worker by both PID and creation time, including detached jobs."""
    if pid is None:
        pid = os.getpid()
    try:
        created = leases.creation_time(pid)
    except (AttributeError, OSError):
        created = None
    return {'pid': pid, 'process_creation_time': created}


def validate_frame_interval(interval: float, message='record-frames uses zero (disabled) or an interval of at least two seconds'):
    if not math.isfinite(interval) or (interval != 0 and interval < 2):
        raise ValueError(message)


def validate_stall_timeout(stall_timeout: float | int | None) -> float | None:
    if stall_timeout is None:
        return None
    if isinstance(stall_timeout, bool) or type(stall_timeout) not in (int, float) or not math.isfinite(stall_timeout) or stall_timeout <= 0:
        raise ValueError('stall-timeout requires a positive number of seconds')
    return float(stall_timeout)


_PROGRESS_CHUNK = 512 * 1024
_LOG_ANCHOR = 64
_ACTION_RE = re.compile(r'"what"\s*:\s*"CopilotAction"|BattleFormation|MissionStart|BattleOfficiallyBegin')


class _ProgressLog:
    """Follow one pathname without keeping a handle open across rotations."""

    def __init__(self, path: Path, *, skip_existing: bool = False):
        self.path = path
        self.identity: tuple[int, int] | None = None
        self.offset = 0
        self.pending = b''
        self.anchor = b''
        if skip_existing:
            with suppress(OSError), path.open('rb') as stream:
                stat = os.fstat(stream.fileno())
                self.identity = stat.st_dev, stat.st_ino
                self.offset = stat.st_size
                stream.seek(max(0, self.offset - _LOG_ANCHOR))
                self.anchor = stream.read(min(self.offset, _LOG_ANCHOR))

    def lines(self):
        try:
            with self.path.open('rb') as stream:
                stat = os.fstat(stream.fileno())
                identity = stat.st_dev, stat.st_ino
                reset = identity != self.identity or stat.st_size < self.offset
                if not reset and self.anchor:
                    # Copy-truncate can regrow past the previous offset between two polls.
                    stream.seek(self.offset - len(self.anchor))
                    reset = stream.read(len(self.anchor)) != self.anchor
                if reset:
                    self.identity = identity
                    self.offset = 0
                    self.pending = b''
                    self.anchor = b''
                stream.seek(self.offset)
                # Stop at this snapshot even when a producer is continuously writing.
                while self.offset < stat.st_size:
                    chunk = stream.read(min(stat.st_size - self.offset, _PROGRESS_CHUNK))
                    if not chunk:
                        break
                    self.offset += len(chunk)
                    self.anchor = (self.anchor + chunk[-_LOG_ANCHOR:])[-_LOG_ANCHOR:]
                    lines = (self.pending + chunk).split(b'\n')
                    self.pending = lines.pop()[-65536:]
                    for line in lines:
                        yield line.decode('utf-8-sig', errors='replace')
        except FileNotFoundError:
            self.identity = None
        except OSError:
            # A writer may temporarily deny access. Retry at the same offset.
            return


class _StallTracker:
    """Detect zero progress across CopilotAction callbacks and kill-counter changes."""

    def __init__(self, folder: Path, debug_dir: Path, timeout_seconds: float):
        self.timeout_seconds = timeout_seconds
        self.last_progress = time.monotonic()
        self.max_kills = -1
        self.action_count = 0
        self.sources = (_ProgressLog(folder / 'cli.log'), _ProgressLog(debug_dir / 'asst.log', skip_existing=True))

    def mark_progress(self) -> None:
        self.last_progress = time.monotonic()

    def observe_hud(self, hud: dict | None) -> None:
        if isinstance(hud, dict) and type(hud.get('kills')) is int and hud['kills'] > self.max_kills:
            self.max_kills = hud['kills']
            self.mark_progress()

    def poll_logs(self) -> bool:
        progressed = False
        for source in self.sources:
            for line in source.lines():
                if _ACTION_RE.search(line):
                    self.action_count += 1
                    progressed = True
                for kills, _ in timeline.log_kill_counts(line):
                    if kills > self.max_kills:
                        self.max_kills = kills
                        progressed = True
        if progressed:
            self.mark_progress()
        return (time.monotonic() - self.last_progress) >= self.timeout_seconds


def _write_result(folder, result):
    write_compact_result(folder, result)


def execute(settings, task, folder, timeout=180, on_tick=None, verbosity=1, *, capture=None, frame_interval: float = 0, cancel_paths=(), stall_timeout: float | None = None):
    """Caller owns device_lock. No shell interpolation and bounded cancellation."""
    folder.mkdir(parents=True, exist_ok=True)
    write_json(folder / 'task.json', task)
    from ..artifacts.diagnostics import failure_evidence, now
    validate_frame_interval(frame_interval, 'frame_interval requires at least two seconds')
    checked_stall = validate_stall_timeout(stall_timeout)
    evidence, frames = None, []
    cancellations = (folder / 'cancel', *(Path(path) for path in cancel_paths))
    check_cancel(cancellations)
    prepared = {}
    def prepare_capture():
        try:
            from ..device.vision import ReadOnlyCapture
            prepared['controller'] = ReadOnlyCapture(settings)
        except Exception as error:
            prepared['error'] = error
    capture_setup = threading.Thread(target=prepare_capture, name='maa-readonly-capture-setup', daemon=True)
    asynchronous = []

    def record_failure(take):
        # failure_evidence writes the capture result before returning it to the executor.
        def safe_capture(path):
            try:
                if take is None:
                    from ..device.vision import ReadOnlyCapture
                    return ReadOnlyCapture(settings).capture(path)
                return redact_diagnostics(take(path))
            except Exception as error:
                raise RuntimeError(redact_uid_text(str(error))) from None
        return failure_evidence(settings, folder, window['started_at'], safe_capture)

    def capture_failure():
        capture_setup.join(1.5)
        def snapshot(path):
            if 'controller' in prepared:
                return prepared['controller'].capture(path)
            raise RuntimeError(str(prepared.get('error', 'Read-only screenshot connection still initializing')))
        asynchronous.append(record_failure(snapshot))
    with (retention_scope(settings.data / 'debug'), ExitStack() as claims,
          ProcessLog(folder / 'cli.log', on_failure=capture_failure) as log):
        window = {'started_at': now(), 'debug_dir': str(settings.data / 'debug')}
        started, next_frame = time.monotonic(), 0
        write_json(folder / 'execution-window.json', window)
        process = None
        try:
            env = settings.cli_environment()
            check_cancel(cancellations)
            # Establish the native log baseline before the child can append its first callback.
            stall_tracker = (_StallTracker(folder, settings.data / 'debug', checked_stall)
                             if checked_stall is not None else None)
            process = subprocess.Popen([str(settings.cli), 'run', str(folder / 'task.json'), '--batch',
                                        '-' + 'v' * verbosity, '-p', settings.profile, '-a', settings.device],
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            claims.enter_context(leases.register_cli(process, settings))
            claims.enter_context(leases.kill_on_close_job(process))
            capture_setup.start()
            log.attach(process.stdout)
            deadline = time.monotonic() + timeout
            reason = None
            next_tick = 0
            caller = leases.foreground_caller()
            next_stall_check = time.monotonic() + 1.0
            while process.poll() is None:
                from ..accounts.guard import assert_clear
                assert_clear()
                cancelled = any(path.exists() for path in cancellations) or not leases.caller_alive(caller)
                if cancelled or time.monotonic() > deadline:
                    reason = 'cancelled' if cancelled else 'timed_out'
                    if reason == 'timed_out':
                        evidence = record_failure(capture)
                    break
                if frame_interval and capture is not None and time.monotonic() >= next_frame:
                    try:
                        frame = capture(folder / 'frames' / f'{len(frames):05d}.png')
                        if stall_tracker is not None and isinstance(frame, dict):
                            stall_tracker.observe_hud(frame.get('battle_hud'))
                        timed = timeline.timed_frame(frame, window['started_at'], time.monotonic() - started)
                        frames.append(redact_diagnostics(timed))
                    except Exception as error:
                        frames.append({'path': '', 'elapsed_seconds': round(time.monotonic() - started, 3),
                                       'capture_error': redact_uid_text(str(error))})
                    write_json(folder / 'frames.json', {'time_base': 'executor_wall_seconds', 'frames': frames})
                    next_frame = time.monotonic() + frame_interval
                if on_tick is not None and time.monotonic() >= next_tick:
                    acted = on_tick() is True
                    if acted and stall_tracker is not None:
                        stall_tracker.mark_progress()
                    next_tick = time.monotonic() + (.35 if acted else 3)
                if stall_tracker is not None and time.monotonic() >= next_stall_check:
                    if stall_tracker.poll_logs():
                        reason = 'stalled'
                        evidence = record_failure(capture)
                        break
                    next_stall_check = time.monotonic() + 1.0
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
    if frames:
        # Rotation may remove the original callbacks before the next review.
        # Keep the incrementally saved frames and the actual executor status if this write fails.
        with suppress(OSError):
            write_json(folder / 'frames.json', {'time_base': 'executor_wall_seconds', 'frames': frames,
                                                'action_evidence': timeline.action_evidence(folder)})
    if asynchronous:
        evidence = asynchronous[0]
    elif log.failure_seen.is_set():
        evidence = {'status': 'pending', 'record': str(folder / 'failure-evidence.json'),
                    'capture_error': getattr(log, 'failure_callback_error', None)}
    if process is None:
        raise RuntimeError('CLI process did not start')
    if process.returncode and evidence is None and reason != 'cancelled':
        evidence = record_failure(capture)
    result = {'executor': reason or ('completed' if process.returncode == 0 else 'failed'),
            'exit_code': process.returncode,
            'log_capture_complete': not log.drain_incomplete,
            'game_result': 'unknown', 'game_stopped': False}
    if reason == 'stalled':
        result['error'] = f'stalled: no CopilotAction or kill progress for {checked_stall:g}s'
        result['error_code'] = 'no_progress'
    with suppress(Exception):
        timeline.build_aligned_timeline(folder, write=True)
    if evidence is not None:
        attach_evidence(result, redact_diagnostics(evidence))
    return result


def start_job(task, context, timeout, sync=False):
    validate_frame_interval(context.get('frame_interval', 0))
    run_id = uuid4().hex
    folder = run_folder(run_id)
    if context['kind'] == 'copilot':
        from ..battle.copilot import execution_document
        params = task['tasks'][0]['params']
        document = getattr(task, 'document', None)
        if document is None:
            document = execution_document(read_json(Path(params['filename'])),
                                          borrow_operator=params.get('support_unit_name') or context.get('borrow_operator'),
                                          allow_avoid=context.get('allow_avoid', False))
        write_json(folder / 'copilot.json', document)
        task['tasks'][0]['params']['filename'] = str(folder / 'copilot.json')
    request = {'task': task, 'context': context, 'timeout': timeout}
    if sync:
        request['owner'] = process_owner()
    if binding := isolation.configured():
        request['_binding'] = binding.fingerprint
    write_json(folder / 'request.json', request)
    write_json(folder / 'result.json', {'run_id':run_id,'executor':'queued','game_result':'unknown'})
    try:
        if sync:
            with worker_log(folder / 'worker.log'):
                worker(run_id)
        else:
            # The child owns worker.log (including rotation); keep its inherited handles separate.
            flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
            with (folder / 'worker-boot.log').open('wb') as output:
                process = subprocess.Popen([sys.executable, '-m', 'maa_agent', '_worker', run_id],
                                           stdout=output, stderr=output, env=child_environment(),
                                           creationflags=flags, start_new_session=os.name != 'nt', cwd=worker_directory())
    except Exception as error:
        result = read_json(folder / 'result.json')
        if isinstance(result, dict) and result.get('executor') == 'queued':
            result.update(executor='error', **task_error(error), next='inspect_evidence')
            _write_result(folder, result)
        raise
    if sync:
        return poll(run_id)
    # The worker may already be publishing results. Record the queued PID only in the request.
    with suppress(OSError):
        write_json(folder / 'request.json', {**request, 'owner': process_owner(process.pid)})
    return {'run_id':run_id, 'executor':'queued', 'worker_pid':process.pid, 'next':'poll'}


def _preflight(settings, request, result):
    before, context = result['before'], request['context']
    if context['kind'] == 'copilot':
        confirmed_formation = (context.get('from_formation') and before['state'] == 'formation'
                               and bool(context.get('expected_stage', '').strip()))
        if not confirmed_formation and (before['state'] != 'stage_ready' or not stage_matches(context['expected_stage'], before['stage_text'])):
            raise InterventionRequired('precondition_failed: expected stage must be visible on stage-ready page')
        from ..battle.copilot import execution_document, verify_stage_id
        params = request['task']['tasks'][0]['params']
        document = read_json(Path(params['filename']))
        checked = execution_document(document,
                                     borrow_operator=params.get('support_unit_name') or context.get('borrow_operator'),
                                     allow_avoid=context.get('allow_avoid', False))
        if (checked.get('groups') or []) != (document.get('groups') or []):
            raise InterventionRequired('policy_blocked: queued group choices changed, resubmit the strategy')
        internal = checked['stage_name']
        if context.get('stage_id') and context['stage_id'] != internal:
            raise InterventionRequired('precondition_failed: stored stage ID differs from the executable Copilot')
        sandbox = bool(context.get('sandbox')) or str(internal).endswith('#s')
        difficulty = context.get('difficulty')
        if sandbox and before.get('difficulty') == 'conflict':
            raise InterventionRequired('precondition_failed: stage difficulty header readings disagree')
        if not sandbox and difficulty and before.get('difficulty') and before['difficulty'] != difficulty:
            raise InterventionRequired('precondition_failed: stage difficulty differs from the requested mode')
        result['stage_binding'] = verify_stage_id(
            settings, context['expected_stage'], internal, before,
            activity=context.get('activity'), stage_id=context.get('selected_stage_id'),
            difficulty=difficulty, sandbox=sandbox)
        context['stage_id'] = internal
    elif context['kind'] == 'resume':
        parent = read_json(run_folder(context['parent']) / 'request.json')
        parent_result = poll(context['parent'])
        if not parent_result.get('preflight_passed') or parent_result['executor'] not in ('completed', 'failed', 'cancelled', 'timed_out'):
            raise InterventionRequired('precondition_failed: parent must have passed preflight and stopped its executor')
        if parent['context'].get('stage_id') != context['stage_id'] or before['state'] != 'in_battle':
            raise InterventionRequired('precondition_failed: resume requires active battle and matching parent stage')


def _observe_after_execution(vision, folder, result, context):
    # A copilot can exit just before the battle HUD fades. Story mode already waits in settle().
    waiting = {'unknown'}
    if context.get('kind') == 'copilot' and not context.get('skip_story'):
        waiting.add('in_battle')
    # Publish each frame so the last observation survives a later capture failure.
    for attempt in range(4):
        if attempt:
            check_cancel((folder / 'cancel',))
            time.sleep(2)
            check_cancel((folder / 'cancel',))
        if not attempt and context.get('skip_story') and result['executor'] == 'completed':
            from ..battle.workflow import settle
            proxy_options = {'save_auto_deploy': True} if context.get('save_auto_deploy') is True else {}
            after = settle(vision, folder, True, **proxy_options)
        else:
            after = retain_observation(vision.observe(evidence_dir=folder, name='after'), folder, 'after')
        result['after'] = after
        _write_result(folder, {**result, 'executor': 'running'})
        if (result['executor'] != 'completed' or after.get('failure_observed')
                or after.get('settlement_conflict') or after['state'] not in waiting):
            break
    if (not context.get('skip_story') and result['executor'] == 'completed'
            and after['state'] == 'settlement' and after.get('stars') == 0):
        # Confirm a dark star row after the settlement animation window.
        previous = after
        for _ in range(3):
            check_cancel((folder / 'cancel',))
            time.sleep(.6 if after.get('stars') == 0 else .3)
            check_cancel((folder / 'cancel',))
            after = retain_observation(vision.observe(evidence_dir=folder, name='after'), folder, 'after')
            result['after'] = after
            _write_result(folder, {**result, 'executor': 'running'})
            if after['state'] == 'failure' or after['state'] != 'settlement':
                break
            if after.get('stars') in (0, 2, 3) and after['stars'] == previous.get('stars'):
                break
            previous = after
    return after


def _finish_battle(vision, folder, result, context):
    from ..battle.sandbox import apply_sandbox_after, is_sandbox_context
    from ..battle.workflow import confirm_proxy_save, dismiss_settlement
    after = _observe_after_execution(vision, folder, result, context)
    if after['state'] == 'auto_deploy_save_prompt' and not (
            after.get('failure_observed') or after.get('settlement_conflict')):
        after = confirm_proxy_save(vision, after, context.get('save_auto_deploy') is True, (folder / 'cancel',))
        result['after'] = retain_observation(after, folder, 'after')
    updated = apply_sandbox_after(after, executor=result['executor'], sandbox=is_sandbox_context(context))
    if updated is not after:
        after = retain_observation(updated, folder, 'after')
        result['after'] = after
    result['game_result'] = verdict(after, context.get('expected_kills') or 400)
    if context.get('save_auto_deploy') is True and result['executor'] == 'completed' and result['game_result'] == 'full_clear':
        result['settlement_return'] = dismiss_settlement(vision, folder, context.get('skip_story', False), save_auto_deploy=True)
    if after['state'] == 'in_battle':
        result['next'] = 'monitor_or_resume'
    elif result['game_result'] == 'unknown':
        result['next'] = 'observe_or_verify'
    else:
        result['next'] = 'review_result'


def worker(run_id):
    from ..device.vision import Vision
    folder = run_folder(run_id)
    request = read_json(folder / 'request.json')
    result = {'run_id': run_id, 'executor': 'starting', 'game_result': 'unknown',
              'context': request.get('context', {}), 'owner': process_owner()}
    execution_started = False
    try:
        _write_result(folder, result)
        isolation.check_pin(request.get('_binding'))
        settings = Settings.load()
        with device_lock(settings), retention_scope(settings.data / 'debug'):
            if (folder / 'cancel').exists():
                result.update(executor='cancelled', game_stopped=False)
                return
            vision = Vision(settings)
            before = retain_observation(vision.observe(evidence_dir=folder, name='before'), folder, 'before')
            context = request['context']
            result.update(before=before, context=context, preflight_passed=False)
            _write_result(folder, result)
            _preflight(settings, request, result)
            result.update(executor='running', preflight_passed=True)
            _write_result(folder, result)
            if (folder / 'cancel').exists():
                result.update(executor='cancelled', game_stopped=False)
                return
            if context.get('kind') == 'copilot' and context.get('sandbox') and not context.get('from_formation'):
                from ..battle.sandbox import prepare_sandbox_stage
                from ..battle.workflow import prepared_page
                from ..device.actions import tap_text

                cancellations = (folder / 'cancel',)
                ready, sandbox_info = prepare_sandbox_stage(
                    vision, folder, context['expected_stage'], before,
                    lv1=context.get('sandbox_lv1', 'auto'), lv2=context.get('sandbox_lv2', 'auto'),
                    skip_scored=context.get('sandbox_skip_scored', True), cancel_paths=cancellations,
                )
                result['sandbox'] = sandbox_info
                _write_result(folder, result)
                if sandbox_info['status'] == 'already_scored':
                    result.update(executor='completed', exit_code=0, after=retain_observation(ready, folder, 'after'),
                                  game_result='full_clear', next='review_result')
                    return
                check_cancel(cancellations)
                tap_text(vision, ready, '开始推演', min_x=900)
                formation_enabled = bool(request['task']['tasks'][0]['params'].get('formation', True))
                prepared_page(vision, folder, context.get('skip_story', False),
                              allow_battle=not formation_enabled, detail='state')
            options = {}
            if context.get('skip_story'):
                options['on_tick'] = lambda: vision.story_step(cancel_paths=(folder / 'cancel',))
            if context.get('stall_timeout') is not None:
                options['stall_timeout'] = context['stall_timeout']
            interval = context.get('frame_interval', 0)
            execution_started = True
            result.update(execute(settings, request['task'], folder, request['timeout'], **options,
                                  capture=vision.capture_battle if interval else vision.capture, frame_interval=interval))
            _finish_battle(vision, folder, result, context)
    except InterruptedError:
        result.update(executor='cancelled', game_stopped=False, next='observe_or_verify')
    except Exception as error:
        result.update(executor='error', **task_error(error), next='inspect_evidence')
        from ..battle.workflow import ProxySaveWaiting
        if isinstance(error, ProxySaveWaiting):
            result.update(after=error.observation, game_result=verdict(error.observation), next='save-auto-deploy')
    finally:
        if execution_started and (result['executor'] != 'completed' or result['game_result'] not in ('full_clear', 'cleared')):
            summary = timeline.failure_frame_summary(folder)
            if summary is not None:
                result['failure_frame_summary'] = summary
        _write_result(folder, result)


def active_settlements(result: dict) -> dict:
    """Use the active directory, not a repeated phase name or an archived snapshot."""
    events = result.get('logs', {}).get('events')
    active_dir = result.get('active_phase_dir') or (Path(events).parent if events else None)
    if not active_dir:
        return {}
    active = Path(active_dir).resolve()
    for item in result.get('phases', []):
        directory = item.get('directory') or item.get('execution', {}).get('evidence_dir')
        if directory and Path(directory).resolve() == active:
            return {}
    try:
        saved = read_json(active / 'settlements.json')
        return saved if isinstance(saved, dict) else {}
    except FileNotFoundError:
        return {}


def settlement_summary(result: dict, active: dict) -> SettlementSummary:
    """Merge a live phase with archived phases, keeping the full poll receipts intact."""
    completed = result.get('settlements', [])
    last = completed[-1] if completed else None
    count = len(completed)
    live_count = active.get('completed_runs')
    if type(live_count) is int and live_count > 0 and active.get('last_settlement') not in completed:
        count += live_count
        last = active.get('last_settlement') or last
    summary: SettlementSummary = {'completed_runs': count, 'last_settlement': None}
    if 'requested_runs' in result:
        summary['requested_runs'] = result['requested_runs']
    if isinstance(last, dict):
        summary['last_settlement'] = {
            'observed_at': last.get('observed_at'), 'details': last.get('body', {}).get('details', {}),
            **{key: last[key] for key in ('boundary', 'source') if last.get(key)}}
    return summary


def read_daemon_state(folder: Path) -> dict:
    """A missing or unreadable launch record is insufficient to infer a dead owner."""
    try:
        state = read_json(folder / 'daemon-state.json')
        if isinstance(state, dict):
            return state
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        pass
    return {'process_lookup_failed': True}


_EXITED_BEFORE_CANCEL = {'executor': 'cancelled', 'game_stopped': False, 'next': 'observe_or_verify',
                         'reason': 'worker_exited_before_acknowledging_cancellation'}


def _worker_status(folder, read_result=None):
    result = read_result() if read_result else read_json(folder / 'result.json')
    if result.get('executor') not in ('queued', 'starting', 'running'):
        return result, None
    alive = worker_alive(folder, result)
    if alive is False:
        # A worker can publish its final result between the first read and the PID check.
        latest = read_json(folder / 'result.json')
        if latest != result:
            return latest, None
    return result, alive


def _poll_snapshot(folder, read_result=None):
    result, alive = _worker_status(folder, read_result)
    if alive is not None:
        result.update(process_alive=alive, stale=not alive)
        if not alive and (folder / 'cancel').exists():
            result.update(_EXITED_BEFORE_CANCEL)
    elif result.get('executor') in ('queued', 'starting', 'running') and (folder / 'host.json').is_file():
        # Daemon liveness is a read-only signal. Its cancellation must still go through the host.
        alive = daemon_alive(read_daemon_state(folder))
        if alive is False:
            result = read_json(folder / 'result.json')
        result.update(process_alive=alive, stale=alive is False and result.get('executor') not in TERMINAL_EXECUTORS)
    if result.get('stale') and result.get('executor') not in TERMINAL_EXECUTORS:
        result['next'] = 'observe_or_verify'
    context = result.get('context') or {}
    if isinstance(context, dict) and context.get('kind') == 'roguelike':
        active = active_settlements(result) if result.get('executor') == 'running' else {}
        result['settlement_summary'] = settlement_summary(result, active)
        for key in ('investment', 'investment_progress', 'deep_exploration'):
            if progress := active.get(key):
                result[key] = progress
    return result


def poll(run_id: str, *, wait: float = 0, full: bool = False) -> Poll:
    folder = run_folder(run_id, allow_prefix=True)
    read = result_reader(folder) if wait else None
    result = wait_for_change(lambda: _poll_snapshot(folder, read), wait)
    if full:
        restore_ocr_raw(folder, result)
    if folder.name != run_id:
        result['run_id'] = folder.name
    if code := saved_error_code(result):
        result['error_code'] = code
    restore_evidence(result, folder)
    for phase in (result, result.get('practice'), result.get('real')):
        if isinstance(phase, dict) and 'failure_frame_summary' in phase:
            phase['failure_frame_summary'] = timeline.public_frame_summary(phase['failure_frame_summary'], folder.name)
    recent = recent_log_lines(folder)
    if recent:
        result['recent_events'] = recent
    result['evidence_dir'] = str(folder)
    if (folder / 'verification.json').exists():
        result['verification'] = read_json(folder / 'verification.json')
    result['handoff'] = handoff_summary(folder, result)
    return redact_diagnostics(result)


def handoff_summary(folder: Path, result: dict) -> Handoff:
    """Describe saved evidence for an agent without inferring current game state."""
    context = result.get('context')
    warnings = []
    if context is None:
        try:
            context = read_json(folder / 'request.json').get('context', {})
        except (OSError, ValueError, AttributeError) as error:
            context = {}
            warnings.append(f'Request unavailable: {error}')
    if not isinstance(context, dict):
        if context is not None:
            warnings.append('Task context requires a JSON object')
        context = {}
    last_observation = result.get('after') or result.get('before') or {}
    evidence = {name: str(folder / name) for name in (
        'request.json', 'result.json', 'ocr_raw.json', 'timeline.json', 'copilot.json', 'task.json',
        'cli.log', 'worker.log', 'worker-boot.log', 'verification.json', 'exit.json', 'plan.json', 'native/native-result.json',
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


def request_cancel(folder):
    """Signal an existing run without claiming the game has stopped."""
    if not (folder / 'request.json').exists():
        raise ValueError('Unknown run')
    (folder / 'cancel').touch()
    pending = {'executor': 'cancellation_requested', 'game_stopped': False, 'next': 'poll_then_observe'}
    try:
        result, alive = _worker_status(folder)
    except (OSError, ValueError):
        return pending
    if alive is False:
        _write_result(folder, {**result, **_EXITED_BEFORE_CANCEL})
        return _EXITED_BEFORE_CANCEL.copy()
    return pending


def cancel_and_wait(run_id, timeout=30):
    """Wait for the worker's terminal result before another device operation."""
    request_cancel(run_folder(run_id))
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = poll(run_id)
        if result['executor'] in TERMINAL_EXECUTORS:
            return result['executor']
        time.sleep(.25)
    from ..errors import PendingOperation
    raise PendingOperation('executor_stop_not_verified: no game inputs sent')
