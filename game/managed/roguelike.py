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
from .investment import PHANTOM_BATCH_SIZE, interrupted_at_entry
from .overlays import monthly_overlay, resume_overlay
from .progress import INVESTMENT_STOP_AFTER, INVESTMENT_WARN_AFTER, phase_files
from .recovery import desktop_handoff
from .roguelike_safety import (
    RESUME_BOUNDARY_ERROR,
    ResumeBoundaryUnverified,
    effective_squad,
    prepare_entry,
    squad_locked,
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


def _special_objective_hint(frame):
    if frame.get('state') not in ('roguelike_hall_active', 'roguelike_hall_fresh'):
        return None
    labels = {''.join(w.get('text', '').split()) for w in frame.get('words', []) if w.get('score', 0) >= .85}
    if not labels.intersection({'探索条件', '探索条目', '深入探索'}):
        return None
    if '机械降门' in labels:
        return '入口显示「机械降门」。请核对用「巫术」思绪击败「门」的条目计数，通关不能证明该目标完成。'
    if '自闭' in labels:
        return '入口显示「自闭」。请核对当前条目的特殊限制和目标计数，原生路线无法保证完成。'
    return None


def task_plan(source=None, theme='JieGarden', times=None, startup=False, resume=False, *, mode=None, client_type=None,
              deep_warn_after=None, deep_stop_after=None, investment_warn_after=None, investment_stop_after=None):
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
        params = {'theme': theme, 'mode': 0, 'investment_enabled': mode == 1}
        starts = []
    params.setdefault('theme', theme)
    params.setdefault('mode', 0)
    if mode is not None:
        params['mode'] = mode
    if type(params['mode']) is not int or params['mode'] not in (0, 1, 6, 7):
        raise ValueError('Managed Roguelike supports native modes 0, 1, 6 and 7')
    if params['mode'] == 1:
        if params.setdefault('investment_enabled', True) is not True:
            raise ValueError('Investment mode requires investment_enabled=true')
        params.setdefault('stop_when_investment_full', True)
        for key in ('stop_when_investment_full', 'investment_with_more_score'):
            if key in params and type(params[key]) is not bool:
                raise ValueError(f'{key} requires a boolean')
        limit = params.get('investments_count', 1)
        if type(limit) is not int or not 1 <= limit <= 2147483647:
            raise ValueError('investments_count requires a positive 32-bit integer')
    if not isinstance(params['theme'], str) or params['theme'] not in THEMES:
        raise ValueError('Select a supported roguelike theme')
    # RoguelikeConfig::is_valid_mode and RoguelikeTask::set_params in Core 6.23.3.
    # Reject invalid goals before startup, navigation or scheduling can change the game.
    if params['theme'] == 'BlackFlow' and params['mode'] not in (0, 1):
        raise ValueError('Managed BlackFlow supports only native modes 0 and 1')
    if type(params.get('stop_at_final_boss', False)) is not bool:
        raise ValueError('stop_at_final_boss requires a boolean')
    if params['theme'] == 'Phantom' and params.get('stop_at_final_boss'):
        raise ValueError('Phantom cannot distinguish floor 3 and 5 bosses for stop_at_final_boss')
    count = times if times is not None else params.get('starts_count', 1)
    if type(count) is not int or not 1 <= count <= 2147483647:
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
    if deep_stop_after is not None:
        if params['mode'] != 7 or type(deep_stop_after) is not int or deep_stop_after < 1:
            raise ValueError('--deep-stop-after requires mode 7 and a positive integer')
        plan['deep_stop_after'] = deep_stop_after
    if params['mode'] == 1:
        for field, value, fallback in (('investment_warn_after', investment_warn_after, INVESTMENT_WARN_AFTER),
                                       ('investment_stop_after', investment_stop_after, INVESTMENT_STOP_AFTER)):
            if value is not None and (type(value) is not int or value < 1):
                raise ValueError(f"--{field.replace('_', '-')} requires a positive integer")
            plan[field] = value if value is not None else fallback
    elif investment_warn_after is not None or investment_stop_after is not None:
        raise ValueError('--investment-warn-after and --investment-stop-after require mode 1')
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

    def execute_phase(self, phase, directory, control, remaining, *, handoff=False):
        preserving = phase == 'resume'
        if self.plan['params'].get('mode') == 1:
            control.update(investment_warn_after=self.plan.get('investment_warn_after', INVESTMENT_WARN_AFTER),
                           investment_stop_after=self.plan.get('investment_stop_after', INVESTMENT_STOP_AFTER),
                           investment_progress=self.result.get('investment_progress'))
            if self.theme == 'Phantom':
                remaining = 1 if preserving else min(remaining, PHANTOM_BATCH_SIZE)
                control['max_runs'] = remaining
        params = {**self.plan['params'], 'starts_count': 0 if preserving else remaining}
        if preserving:
            entry = self.result['entry_checks'][-1]
            options = {}
            if step := entry.get('setup'):
                options['setup'] = step
            elif entry.get('after', {}).get('state') == 'roguelike_hall_active':
                options['from_hall'] = True
            control['resource_overlay'] = str(resume_overlay(self.settings, directory, self.theme, **options))
        if params.get('mode') == 1 and (prior := self.result.get('investment')):
            control['investment'] = prior
            if 'investments_count' in params:
                params['investments_count'] -= prior['total']
                if params['investments_count'] <= 0:
                    raise ValueError('investment_limit_reached: no remaining investment budget')
        if (self.theme == 'JieGarden' and params.get('mode') == 6 and params.get('monthly_squad_auto_iterate') is True
                and (overlay := monthly_overlay(self.settings, directory))):
            control.setdefault('resource_overlays', []).append(str(overlay))
            self.result['monthly_arrow_adjusted'] = True
        if self.plan.get('boss_override'):
            control.setdefault('resource_overlays', []).append(self.plan['boss_override'])
            control['capture_settlement'] = True
            self.result['experimental_boss_override'] = self.plan['boss_override']
        if self.result.pop('settlement_return', None) is not None:
            self.result.pop('observed_state', None)
        self.result.update(executor='running', active_phase=phase, **phase_files(directory))
        write_json(self.folder / 'result.json', self.result)
        # Overlay creation and publishing a large receipt can outlast a stop request.
        check_cancel(self.cancellations)
        if handoff and self.stop_at_handoff(directory):
            return None
        execution = execute_core(self.settings, [{'type': 'Roguelike', 'params': params}], directory, self.remaining_time(),
                                 cancel_paths=self.cancellations, control=control)
        self.result['phases'].append({'phase': phase, 'directory': str(directory), 'execution': execution})
        self.result.update(executor=execution['executor'], stopped_after_current=execution.get('stopped_after_current', False))
        if deep := execution.get('deep_exploration'):
            self.result['deep_exploration'] = deep
            if (execution.get('stopped_after_current') and self.plan.get('deep_stop_after')
                    and deep.get('consecutive_attempts', 0) >= self.plan['deep_stop_after']):
                self.result.update(goal_status='deep_progress_unconfirmed',
                                   next=deep.get('next', 'check_objective_counter_and_special_mechanics'))
        if investment := execution.get('investment'):
            self.result['investment'] = investment
        if streak := execution.get('investment_progress'):
            self.result['investment_progress'] = streak
        if completion := execution.get('mode_completion'):
            status = {'RoguelikeInvestmentReachLimit': 'investment_limit_reached',
                      'RoguelikeInvestmentReachFull': 'investment_full'}.get(
                          completion.get('body', {}).get('what'), 'native_objectives_completed')
            self.result.update(mode_completion=completion, goal_status=status)
        facts = execution.get('roguelike_settlements', [])
        self.result.setdefault('settlements', []).extend(facts)
        self.result.setdefault('settlement_images', []).extend(execution.get('settlement_images', []))
        return execution, len(facts)

    def pause_after_battle(self, directory):
        self.result.update(stopped_after_battle=True, stopped_after_current=False)
        pause = verify_battle_pause(self.settings, directory, self.theme, cancel_paths=self.cancellations,
                                    timeout=min(60, self.remaining_time()))
        self.result['battle_pause'] = pause
        if pause.get('observation', {}).get('state') == 'android_desktop':
            self.result.update(desktop_handoff())
        elif not pause['verified']:
            self.result.update(executor='error', error=pause['error'], error_code='intervention_required')

    def stop_at_handoff(self, directory):
        """At a verified exploration boundary, either stop marker prevents a new start."""
        check_cancel(self.cancellations)
        if self.battle_marker.is_file():
            self.result.update(executor='completed', next='observe_or_verify')
            self.pause_after_battle(directory)
            return True
        if self.marker.is_file():
            self.result.update(executor='completed', stopped_after_current=True, next='observe_or_verify')
            return True
        return False

    def should_stop(self, execution, directory, remaining, settlement_loop):
        if execution.get('stopped_after_battle'):
            self.pause_after_battle(directory)
            return True
        if execution.get('mode_completion') or execution['executor'] == 'cancelled':
            return True
        if self.plan['params'].get('mode') == 1:
            limit = self.plan['params'].get('investments_count')
            if (str(execution.get('error', '')).startswith('investment_budget_unverified:')
                    or (execution['executor'] != 'completed' and limit)):
                # A lost worker may have invested before publishing its last callback.
                self.result.update(goal_status='investment_budget_unverified', next='check_deposit',
                                   error_code=execution.get('error_code') or 'intervention_required',
                                   error=execution.get('error') or 'investment_budget_unverified')
                return True
            if limit and (execution.get('investment') or {}).get('total', 0) >= limit:
                self.result.update(goal_status='investment_limit_reached', next='check_deposit')
                return True
            streak = execution.get('investment_progress') or {}
            if streak.get('consecutive_empty_runs', 0) >= self.plan.get('investment_stop_after', INVESTMENT_STOP_AFTER):
                self.result.update(executor='stalled', error_code='no_progress', goal_status='investment_no_progress',
                                   next='check_deposit', error='investment_no_progress: no confirmed deposit across consecutive runs')
                return True
        if (self.plan['params'].get('stop_at_final_boss') is True and execution['executor'] == 'completed'
                and not execution.get('error')
                and any(event.get('body', {}).get('what') == 'ExceededLimit'
                        and str((event['body'].get('details') or {}).get('task', '')).rsplit('@', 1)[-1]
                        == 'StageDreadfulFoe-5' for event in execution.get('events', []))):
            self.result.update(goal_status='stopped_before_final_boss', next='verify_map_and_review_boss_roster')
            return True
        return execution.get('stopped_after_current') or (remaining == 0 and not settlement_loop)

    def try_recovery(self, attempt, at_boundary, settlement_loop, *, require_sync=False):
        from .recovery import recover
        check_cancel(self.cancellations)
        recovery = recover(self.settings, 'settlement' if settlement_loop else 'resume', self.theme, owns_lock=True,
                           folder=self.folder / f'recovery-{attempt}', cancel_paths=self.cancellations,
                           finished_exploration=at_boundary, timeout=min(_RECOVERY_CAP_SECONDS, self.remaining_time()),
                           **({'require_sync': True} if require_sync else {}))
        self.result.setdefault('recoveries', []).append(recovery)
        if recovery.get('executor') == 'cancelled':
            raise InterruptedError('cancelled')
        return recovery

    def recover_investment_entry(self, directory, attempt):
        """The native owner is gone. Reobserve before allowing the existing sync workflow."""
        from .roguelike_safety import capture
        check_cancel(self.cancellations)
        frame = capture(self.settings, directory / 'interruption', self.theme, min(45, self.remaining_time()))
        check_cancel(self.cancellations)
        if frame['state'] == 'android_desktop':
            self.result.update(desktop_handoff())
            return None
        failure = 'investment_entry_interrupted: inspect the preserved game before retrying'
        if frame['state'] == 'data_sync_prompt' and attempt <= self.plan.get('recovery_attempts', 8):
            self.result.update(executor='running', active_phase='sync_recovery')
            write_json(self.folder / 'result.json', self.result)
            recovered = self.try_recovery(attempt, False, False, require_sync=True)
            check_cancel(self.cancellations)
            if recovered.get('status') == 'game_not_in_foreground':
                self.result.update(desktop_handoff())
                return None
            frame = recovered.get('after') or frame
            if (recovered.get('executor') == 'completed' and recovered.get('recovered')
                    and 'data_sync_prompt' in recovered.get('actions', [])
                    and frame['state'] in ('home', 'terminal', 'roguelike_hall_fresh', 'roguelike_hall_active',
                                           'roguelike_map', 'roguelike_setup', 'roguelike_rewards')):
                return frame['state']
            failure = recovered.get('error') or failure
        self.result.update(executor='error', goal_status='investment_entry_interrupted',
                           error_code='intervention_required', error=failure, observed_state=frame['state'],
                           next='inspect_then_resume')
        return None

    def finish_investment_batch(self, directory):
        """Only a verified idle lobby can authorize another fresh native worker."""
        from .recovery import recover
        check_cancel(self.cancellations)
        self.result.update(executor='running', active_phase='settlement', stopped_after_current=False)
        write_json(self.folder / 'result.json', self.result)
        closed = recover(self.settings, 'settlement', self.theme, owns_lock=True, folder=directory / 'return',
                         finished_exploration=True, cancel_paths=(*self.cancellations, self.marker, self.battle_marker),
                         phantom_batch=True,
                         timeout=min(_RECOVERY_CAP_SECONDS, self.remaining_time()))
        self.result['settlement_return'] = closed
        self.result['phases'][-1]['settlement_return'] = closed
        if self.stop_at_handoff(directory):
            return False
        if closed.get('executor') == 'cancelled':
            raise InterruptedError('cancelled')
        if closed.get('status') == 'game_not_in_foreground':
            self.result.update(desktop_handoff())
            return False
        state = (closed.get('after') or {}).get('state')
        if closed.get('executor') != 'completed' or not closed.get('settlement_committed') or state != 'roguelike_hall_fresh':
            self.result.update(executor='error', goal_status='settlement_not_verified', observed_state=state,
                               error_code=closed.get('error_code') or 'intervention_required',
                               error=closed.get('error') or 'settlement_not_verified: expected idle Phantom lobby',
                               next='inspect_settlement')
            return False
        self.result.update(executor='completed', observed_state=state)
        return True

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

    def blocked_selection(self, execution, recovery):
        """Use the post-worker frame. A swipe alone cannot prove a locked squad."""
        frame = recovery.get('after') or {}
        squad = effective_squad(self.plan['params'])
        tasks = [str((event.get('body', {}).get('details') or {}).get('task', '')).rsplit('@', 1)[-1]
                 for event in execution.get('events', []) if event.get('message') == 20001]
        if squad_locked(frame, squad):
            reason, action = 'squad_locked', 'choose_unlocked_squad_then_resume'
        elif (squad and frame.get('state') == 'roguelike_setup'
              and tasks[-4:] == ['SquadSlowlySwipeToTheRight'] * 4):
            reason, action = 'squad_not_found', 'verify_squad_unlock_then_resume'
        elif (self.theme == 'JieGarden' and self.plan['params'].get('mode') == 6
              and 'MonthlySquadRewardCompleted' in tasks
              and '此页面展示内容为干员在集成战略玩法内进阶后的状态' in ''.join(frame.get('recognized_text', '').split())):
            reason, action = 'monthly_operator_preview', 'verify_visitor_list_and_rewards'
        else:
            return False
        self.result.update(executor='error', error_code='intervention_required', goal_status=reason,
                           error=f'{reason}: inspect the retained selection before retrying', next=action,
                           observed_state=frame.get('state'))
        return True

    def run(self):
        check_cancel(self.cancellations)
        if self.plan['startup'] and not self.startup():
            return
        remaining, preserving = self.plan['requested_runs'], self.plan['resume']
        attempts = phase_index = 0
        at_boundary = after_sync = between_batches = False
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
                if self.plan.get('deep_stop_after'):
                    control['deep_stop_after'] = self.plan['deep_stop_after']
            if mode in (1, 6, 7):
                control.update(max_runs=remaining, at_exploration_boundary=at_boundary)
            handoff = at_boundary or between_batches
            if handoff and self.stop_at_handoff(directory):
                return
            entry_plan = {**self.plan, 'resume': preserving}
            if after_sync and not preserving:
                entry_plan['recheck_investment_entry'] = True
            entry = prepare_entry(self.settings, entry_plan, directory / 'entry',
                                  finished_exploration=at_boundary, automatic=phase_index > 0, cancel_paths=self.cancellations,
                                  timeout=min(120, self.remaining_time()))
            self.result.setdefault('entry_checks', []).append(entry)
            if after_sync:
                if entry.get('route') in ('preserved_setup', 'preserved_exploration'):
                    preserving = True
                    phase, directory = self.phase_location(True, phase_index)
                elif entry.get('route') != 'fresh_exploration' or preserving:
                    raise ResumeBoundaryUnverified(entry)
                else:
                    handoff = True
                after_sync = False
            if mode == 7 and self.theme == 'Sarkaz' and (hint := _special_objective_hint(entry.get('after', {}))):
                self.result['actionable_hint'] = hint
            if entry.get('previous_completion') and preserving:
                self.result.setdefault('settlements', []).append(entry['previous_completion'])
                remaining -= 1
                preserving = False
                handoff = True
                if self.stop_at_handoff(directory) or remaining <= 0:
                    if self.result['executor'] != 'error':
                        self.result.update(executor='completed', goal_status='existing_exploration_settled')
                    return
                phase, directory = self.phase_location(preserving, phase_index)
                control['max_runs'] = remaining
            # A stop can arrive during the entry check or while closing the previous settlement.
            if handoff and self.stop_at_handoff(directory):
                return
            between_batches = False
            outcome = self.execute_phase(phase, directory, control, remaining, handoff=handoff)
            if outcome is None:
                return
            execution, settled = outcome
            at_boundary = execution.get('at_exploration_boundary', False)
            if (mode == 1 and not preserving and settled < control['max_runs']
                    and entry.get('route') == 'fresh_exploration'
                    and interrupted_at_entry(execution, control.get('investment'))):
                remaining -= settled
                landing = self.recover_investment_entry(directory, attempts + 1)
                if not landing:
                    return
                preserving = landing not in ('home', 'terminal', 'roguelike_hall_fresh')
                attempts, phase_index, after_sync = attempts + 1, phase_index + 1, True
                continue
            settlement_loop = (execution['executor'] == 'stalled'
                               and (execution.get('progress') or {}).get('stall_reason') == 'settlement_exit_loop')
            # Modes 1/6/7 count GamePass immediately. In mode 0 the same phase
            # can contain earlier settlements but no receipt for this exit.
            counted = settled > 0 and (not settlement_loop or at_boundary or mode in (1, 6, 7))
            if settlement_loop:
                execution['at_exploration_boundary'] = at_boundary = True
            remaining = max(0, remaining - settled)
            stop = self.should_stop(execution, directory, remaining, settlement_loop)
            if (mode == 1 and self.theme == 'Phantom'
                    and settled == control['max_runs'] and at_boundary and self.result['executor'] == 'completed'
                    and not execution.get('error') and not execution.get('stopped_after_battle')
                    and not execution.get('mode_completion') and not self.result.get('goal_status')):
                if self.stop_at_handoff(directory) or not self.finish_investment_batch(directory) or remaining <= 0:
                    return
                preserving = False
                at_boundary, between_batches, phase_index = False, True, phase_index + 1
                continue
            if stop:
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
                if self.blocked_selection(execution, recovery):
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
        if not task.blocked_selection({}, error.entry):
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
