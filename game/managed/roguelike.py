"""Native roguelike execution with a preserved current run and settlement stop."""
import time
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from ..artifacts.retention import retention_scope
from ..config import RUNS, option, read_json, startup_client, write_json
from ..errors import task_error
from ..execution.cancellation import check_cancel
from ..execution.core import execute_core
from ..execution.ownership import device_lock
from ..execution.runner import process_owner, run_folder
from .overlays import resume_overlay
from .progress import phase_files
from .recovery import desktop_handoff
from .roguelike_safety import (
    RESUME_BOUNDARY_ERROR,
    ResumeBoundaryUnverified,
    prepare_entry,
    verify_battle_pause,
)

_RECOVERY_CAP_SECONDS = 90
THEMES = {'Phantom', 'Mizuki', 'Sami', 'Sarkaz', 'JieGarden', 'BlackFlow'}


def _observed_state(*checks):
    for check in checks:
        for key in ('after', 'before'):
            frame = check.get(key)
            if isinstance(frame, dict) and frame.get('state'):
                return frame['state']
    return 'unknown'


def theme_entry_limit(execution):
    for event in execution.get('events', []):
        body = event.get('body', {})
        details = body.get('details') or {}
        task = str(details.get('task', ''))
        if body.get('what') == 'ExceededLimit' and task.rsplit('@', 1)[-1] == 'SelectTheme' \
                and (body.get('taskchain') == 'Roguelike' or 'Roguelike@SelectTheme' in body.get('pre_task', '')):
            return {'task': task, 'pre_task': body.get('pre_task'),
                    'exec_times': details.get('exec_times'), 'max_times': details.get('max_times')}
    return None


def task_plan(source=None, theme='JieGarden', times=None, startup=False, resume=False, *, mode=None, client_type=None,
              deep_warn_after=None):
    if client_type is not None and (not startup or resume):
        raise ValueError('--client-type requires --startup without --resume')
    if source is not None:
        content = source if isinstance(source, dict) else read_json(source)
        tasks = content.get('tasks') if isinstance(content, dict) else None
        if not isinstance(tasks, list) or any(not isinstance(t, dict) or t.get('type') not in ('StartUp', 'Roguelike') for t in tasks):
            raise ValueError('Use a task file containing StartUp and one Roguelike task')
        rogues = [t for t in tasks if t['type'] == 'Roguelike']
        if len(rogues) != 1 or 'variants' in rogues[0]:
            raise ValueError('Select one concrete Roguelike params object before starting the task')
        if (not isinstance(rogues[0].get('params', {}), dict)
                or rogues[0].get('enable', True) is not True or rogues[0].get('enabled', True) is not True):
            raise ValueError('Select one enabled Roguelike task with concrete params')
        params = deepcopy(rogues[0].get('params', {}))
        starts = [deepcopy(t) for t in tasks if t['type'] == 'StartUp']
    else:
        params = {'theme': theme, 'mode': 0, 'investment_enabled': False}
        starts = []
    params.setdefault('theme', theme)
    params.setdefault('mode', 0)
    if mode is not None:
        params['mode'] = mode
    if type(params['mode']) is not int or params['mode'] not in (0, 6, 7):
        raise ValueError('Managed Roguelike supports native modes 0, 6 and 7')
    if params['theme'] not in THEMES:
        raise ValueError('Select a supported roguelike theme')
    count = times if times is not None else params.get('starts_count', 1)
    if type(count) is not int or count < 1:
        raise ValueError('times requires a positive integer')
    params['starts_count'] = count
    if startup and not resume:
        if not starts:
            starts = [{'type': 'StartUp', 'params': {'start_game_enabled': True}}]
        for task in starts:
            start = task.setdefault('params', {})
            if not isinstance(start, dict):
                raise ValueError('StartUp params must be an object')
            if client_type is not None or 'client_type' not in start:
                start['client_type'] = startup_client(client_type) or 'Official'
    plan = {'params': params, 'startup': [] if resume else starts if startup else [],
            'resume': resume, 'requested_runs': count,
            'watchdog': {'repeats': int(option('MAA_AGENT_WATCHDOG_REPEATS', 30)),
                         'seconds': float(option('MAA_AGENT_WATCHDOG_SECONDS', 90))},
            'recovery_attempts': int(option('MAA_AGENT_RECOVERY_ATTEMPTS', 8))}
    if params['mode'] == 7:
        if deep_warn_after is None:
            deep_warn_after = option('MAA_AGENT_DEEP_EXPLORATION_WARN_AFTER', 3)
        if isinstance(deep_warn_after, str) and deep_warn_after.isdecimal():
            deep_warn_after = int(deep_warn_after)
        if type(deep_warn_after) is not int or deep_warn_after < 1:
            raise ValueError('--deep-warn-after requires a positive integer')
        plan['deep_warn_after'] = deep_warn_after
    elif deep_warn_after is not None:
        raise ValueError('--deep-warn-after requires mode 7')
    return plan


def stop_after_current(run_id):
    return request_stop(run_id, 'current')


def stop_after_battle(run_id):
    return request_stop(run_id, 'battle')


def request_stop(run_id, boundary):
    folder = run_folder(run_id)
    request = read_json(folder / 'request.json')
    if request.get('context', {}).get('kind') != 'roguelike':
        raise ValueError('Select an active managed Roguelike run')
    if boundary == 'battle' and 'plan' not in request:
        raise ValueError('managed_run_required: use the roguelike or daemon entry point for battle-boundary pauses')
    result = read_json(folder / 'result.json')
    if result.get('executor') not in ('queued', 'starting', 'running'):
        return {'run_id': run_id, 'executor': result.get('executor'), f'stop_after_{boundary}': 'already_stopped'}
    other = 'battle' if boundary == 'current' else 'current'
    (folder / f'stop-after-{other}').unlink(missing_ok=True)
    (folder / f'stop-after-{boundary}').touch()
    return {'run_id': run_id, f'stop_after_{boundary}': 'armed', 'next': 'poll'}


class _Explorations:
    """One managed run shares its deadline and cancellation paths across all phases."""

    def __init__(self, settings, plan, folder, result, deadline):
        self.settings = settings
        self.plan = plan
        self.folder = folder
        self.result = result
        self.deadline = deadline
        self.theme = plan['params']['theme']
        self.cancellations = (folder / 'cancel',)
        self.marker = folder / 'stop-after-current'
        self.battle_marker = folder / 'stop-after-battle'

    def remaining_time(self):
        seconds = self.deadline - time.monotonic()
        if seconds <= 0:
            raise TimeoutError('roguelike_timeout: current game retained')
        return seconds

    def startup(self):
        from .recovery import game_running, recover
        preflight = recover(self.settings, 'home', self.theme, owns_lock=True,
                            folder=self.folder / 'startup-recovery', cancel_paths=self.cancellations,
                            timeout=min(_RECOVERY_CAP_SECONDS, self.remaining_time()))
        self.result['startup_recovery'] = preflight
        if preflight['executor'] != 'completed' and preflight.get('status') != 'game_not_in_foreground':
            self.result.update(executor=preflight['executor'], error=preflight.get('error'))
            return False
        tasks = self.plan['startup']
        if preflight.get('status') in ('unclassified_current_page', 'game_not_in_foreground'):
            client = tasks[0].get('params', {}).get('client_type', 'Official')
            if game_running(self.settings, client) is not False:
                self.result.update(executor='error',
                                   error='startup_page_not_verified: running game retained; inspect or use --resume')
                return False
        startup = execute_core(self.settings, tasks, self.folder / 'startup', min(180, self.remaining_time()),
                               cancel_paths=self.cancellations)
        self.result['phases'].append({'phase': 'startup', 'execution': startup})
        if startup['executor'] != 'completed':
            self.result.update(executor=startup['executor'], error='startup_failed: inspect the retained current game state')
            return False
        return True

    def phase_location(self, preserving, index):
        phase = 'resume' if preserving else 'roguelike'
        return phase, self.folder / (phase if index == 0 else f'{phase}-{index}')

    def execute_phase(self, phase, directory, control, remaining):
        preserving = phase == 'resume'
        if preserving:
            control['resource_overlay'] = str(resume_overlay(self.settings, directory, self.theme))
        if self.plan.get('boss_override'):
            control['resource_overlays'] = [self.plan['boss_override']]
            control['capture_settlement'] = True
            self.result['experimental_boss_override'] = self.plan['boss_override']
        self.result.update(executor='running', active_phase=phase, **phase_files(directory))
        write_json(self.folder / 'result.json', self.result)
        params = {**self.plan['params'], 'starts_count': 0 if preserving else remaining}
        execution = execute_core(self.settings, [{'type': 'Roguelike', 'params': params}], directory, self.remaining_time(),
                                 cancel_paths=self.cancellations, control=control)
        self.result['phases'].append({'phase': phase, 'directory': str(directory), 'execution': execution})
        self.result.update(executor=execution['executor'], stopped_after_current=execution.get('stopped_after_current', False))
        if deep := execution.get('deep_exploration'):
            self.result['deep_exploration'] = deep
        if completion := execution.get('mode_completion'):
            self.result.update(mode_completion=completion, goal_status='native_objectives_completed')
        facts = execution.get('roguelike_settlements', [])
        self.result.setdefault('settlements', []).extend(facts)
        self.result.setdefault('settlement_images', []).extend(execution.get('settlement_images', []))
        return execution, len(facts)

    def should_stop(self, execution, directory, remaining, settlement_loop):
        if execution.get('stopped_after_battle'):
            self.result['stopped_after_battle'] = True
            pause = verify_battle_pause(self.settings, directory, self.theme, cancel_paths=self.cancellations)
            self.result['battle_pause'] = pause
            if pause.get('observation', {}).get('state') == 'android_desktop':
                self.result.update(desktop_handoff())
            elif not pause['verified']:
                self.result.update(executor='error', error=pause['error'])
            return True
        return (execution.get('mode_completion') or execution.get('stopped_after_current')
                or (remaining == 0 and not settlement_loop) or execution['executor'] == 'cancelled')

    def try_recovery(self, attempt, at_boundary, settlement_loop):
        from .recovery import recover
        check_cancel(self.cancellations)
        recovery = recover(self.settings, 'settlement' if settlement_loop else 'resume', self.theme, owns_lock=True,
                           folder=self.folder / f'recovery-{attempt}', cancel_paths=self.cancellations,
                           finished_exploration=at_boundary, timeout=min(_RECOVERY_CAP_SECONDS, self.remaining_time()))
        self.result.setdefault('recoveries', []).append(recovery)
        if recovery.get('executor') == 'cancelled':
            raise InterruptedError('cancelled')
        return recovery

    def report_resume_boundary(self, *checks, error=RESUME_BOUNDARY_ERROR):
        state = _observed_state(*checks, *reversed(self.result.get('entry_checks', [])), self.result)
        if state == 'android_desktop':
            self.result.update(desktop_handoff())
            return
        hint = ('Native MAA did not finish resolving this non-map screen under --resume. '
                'After confirming the controller stopped, inspect the screen with observe --full and let the agent '
                'autonomously resolve remaining loot, relics, parts, recruit tickets, or prompts via ui click/batch '
                f'(or run maa-agent recover --goal resume --theme {self.theme} for a verified prompt), '
                'never tapping abandon, new-run, sanity-potion, or originite controls. '
                'Verify the roguelike map or active theme lobby before retrying --resume with the same task and mode.')
        self.result.update(error=error, next='inspect_then_resume', observed_state=state, actionable_hint=hint)
        if state == 'roguelike_setup':
            self.result['actionable_hint'] = (
                'Inspect with observe --full and let the agent autonomously finish squad selection and initial '
                'recruitment via ui click/batch according to the run objective. '
                'Verify the exploration map before retrying --resume with the same task and mode.')

    def report_incomplete(self, execution, preserving, recovery=None):
        limit = theme_entry_limit(execution)
        if limit:
            self.result.update(executor='error', goal_status='theme_entry_blocked', theme_entry=limit,
                               error=f'theme_entry_blocked: entry retry limit reached for {self.theme}; '
                                     'inspect an existing exploration or another entry restriction',
                               error_code='intervention_required', next='inspect_current_theme')
        elif not preserving and execution['executor'] == 'completed' and not execution.get('error'):
            self.result.update(goal_status='native_stopped_before_requested_count', next='inspect_native_stop')
        elif execution.get('error'):
            self.result.update(error=execution['error'], next='inspect_then_resume')
        else:
            self.report_resume_boundary(recovery or {}, execution)

    def run(self):
        check_cancel(self.cancellations)
        if self.plan['startup'] and not self.startup():
            return
        remaining, preserving = self.plan['requested_runs'], self.plan['resume']
        attempts = phase_index = 0
        at_boundary = False
        while remaining > 0:
            check_cancel(self.cancellations)
            phase, directory = self.phase_location(preserving, phase_index)
            control = {
                'stop_after_current': str(self.marker),
                'watchdog': self.plan.get('watchdog', {'repeats': 30, 'seconds': 90}),
                'stop_after_battle': str(self.battle_marker),
            }
            mode = self.plan['params'].get('mode', 0)
            if mode == 7:
                control.update(deep_warn_after=self.plan.get('deep_warn_after', 3),
                               deep_exploration=self.result.get('deep_exploration'))
            if mode in (6, 7):
                control.update(max_runs=remaining, at_exploration_boundary=at_boundary)
                if at_boundary and self.marker.is_file():
                    self.result.update(executor='completed', stopped_after_current=True)
                    return
            entry = prepare_entry(self.settings, {**self.plan, 'resume': preserving}, directory / 'entry',
                                  finished_exploration=at_boundary, automatic=phase_index > 0, cancel_paths=self.cancellations,
                                  timeout=min(120, self.remaining_time()))
            self.result.setdefault('entry_checks', []).append(entry)
            if entry.get('previous_completion') and preserving:
                self.result.setdefault('settlements', []).append(entry['previous_completion'])
                remaining -= 1
                preserving = False
                if remaining <= 0:
                    self.result.update(executor='completed', goal_status='existing_exploration_settled')
                    return
                phase, directory = self.phase_location(preserving, phase_index)
                control['max_runs'] = remaining

            execution, settled = self.execute_phase(phase, directory, control, remaining)
            at_boundary = execution.get('at_exploration_boundary', False)
            settlement_loop = (execution['executor'] == 'stalled'
                               and (execution.get('progress') or {}).get('stall_reason') == 'settlement_exit_loop')
            # Modes 6/7 count GamePass immediately. In mode 0 the same phase
            # can contain earlier settlements but no receipt for this exit.
            counted = settled > 0 and (not settlement_loop or at_boundary or mode in (6, 7))
            if settlement_loop:
                execution['at_exploration_boundary'] = at_boundary = True
            remaining = max(0, remaining - settled)
            if self.should_stop(execution, directory, remaining, settlement_loop):
                return
            execution_error = execution.get('error')
            if isinstance(execution_error, str) and execution_error.startswith('resume_boundary_unverified:'):
                self.report_resume_boundary(execution, error=execution_error)
                return
            if preserving and settled and execution['executor'] == 'completed':
                preserving, phase_index = False, phase_index + 1
                continue
            recovery = None
            if attempts < self.plan.get('recovery_attempts', 8):
                recovery = self.try_recovery(attempts + 1, at_boundary, settlement_loop)
                if recovery.get('status') == 'game_not_in_foreground':
                    self.result.update(desktop_handoff())
                    return
                if recovery.get('goal_status') == 'theme_entry_blocked':
                    self.result.update(executor='error', goal_status='theme_entry_blocked',
                                       error=recovery['error'], error_code='intervention_required',
                                       next='resume_or_finish_existing_theme')
                    return
                committed = recovery.get('settlement_committed')
                if recovery['executor'] == 'completed' and (committed if settlement_loop else recovery.get('recovered')):
                    if committed:
                        if not counted:
                            self.result.setdefault('settlements', []).append({
                                'source': 'recovered_settlement',
                                'observation': recovery.get('after'),
                                'actions': list(recovery.get('actions', [])),
                            })
                            remaining = max(0, remaining - 1)
                        at_boundary = True
                        if self.marker.is_file():
                            self.result.update(executor='completed', stopped_after_current=True)
                            return
                        if remaining <= 0:
                            self.result.update(executor='completed')
                            return
                    attempts, phase_index, preserving = attempts + 1, phase_index + 1, not at_boundary
                    continue
            self.report_incomplete(execution, preserving, recovery)
            return


def run(settings, plan, stop_current=False, timeout=86400, *, folder=None, owns_lock=False, stop_battle=False):
    if stop_current and stop_battle:
        raise ValueError('Choose one stop boundary: current exploration or battle')
    folder = Path(folder) if folder is not None else RUNS / uuid4().hex
    if not owns_lock:
        with device_lock(settings), retention_scope(settings.data / 'debug'):
            return run(settings, plan, stop_current, timeout, folder=folder, owns_lock=True, stop_battle=stop_battle)
    result = {'run_id': folder.name, 'executor': 'running', 'game_result': 'unknown',
              'context': {'kind': 'roguelike', 'theme': plan['params']['theme'],
                          'mode': plan['params'].get('mode', 0), 'resume': plan['resume']},
              'requested_runs': plan['requested_runs'], 'phases': [], 'evidence_dir': str(folder)}
    write_json(folder / 'request.json', {'context': result['context'], 'plan': plan, 'timeout': timeout, 'owner': process_owner()})
    write_json(folder / 'result.json', result)
    task = _Explorations(settings, plan, folder, result, time.monotonic() + timeout)
    if stop_current:
        task.marker.touch()
    if stop_battle:
        task.battle_marker.touch()
    try:
        task.run()
    except InterruptedError:
        result.update(executor='cancelled', game_stopped=False)
    except TimeoutError as error:
        result.update(executor='timed_out', **task_error(error))
    except ResumeBoundaryUnverified as error:
        result.setdefault('entry_checks', []).append(error.entry)
        result.update(executor='error', error_code=error.code)
        task.report_resume_boundary()
    except Exception as error:
        result.update(executor='error', **task_error(error))
    finally:
        if result.get('settlements'):
            fact = result['settlements'][-1]
            passed = fact.get('boundary', {}).get('game_pass', fact.get('body', {}).get('details', {}).get('game_pass'))
            result['game_result'] = 'full_clear' if passed is True else 'failed' if passed is False else 'unknown'
        write_json(folder / 'result.json', result)
    return result
