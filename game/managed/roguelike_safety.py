"""Entry and handoff checks under the managed roguelike device owner."""
import math
import time

from ..device.recognition.roguelike import (
    formation_return_target,
    possible_formation,
    setup_step,
)
from ..errors import InterventionRequired
from ..execution.cancellation import check_cancel
from ..execution.core import execute_core
from .overlays import entry_overlay
from .recovery import desktop_handoff, recover

FINAL_PAGES = {'roguelike_ending_credits', 'roguelike_ending_confirm', 'roguelike_settlement',
               'roguelike_settlement_overview', 'roguelike_archive_settlement', 'roguelike_special_exp'}
RESUME_BOUNDARY_ERROR = 'resume_boundary_unverified: inspect the preserved exploration before continuing'


class ResumeBoundaryUnverified(InterventionRequired):
    """Keep the failed entry check without handing an unverified screen to Core."""

    def __init__(self, entry):
        desktop = entry.get('after', {}).get('state') == 'android_desktop'
        super().__init__(desktop_handoff()['error'] if desktop else RESUME_BOUNDARY_ERROR)
        self.entry = {**entry, 'verified': False}


def capture(settings, folder, theme, timeout):
    from ..device.ui_worker import single
    result = single(settings, 'shot', [], timeout=max(1, math.ceil(timeout)), recovery=True,
                    theme=theme, detail='state', folder=folder / 'capture')
    if result.get('error') or 'state' not in result:
        reason = result.get('result_read_error') or result.get('error') or 'missing page state'
        raise InterventionRequired(f'observation_not_verified: {reason}; inspect {result.get("evidence_dir")} before further input')
    return result


def effective_squad(params):
    """Core's monthly squad plugin ignores a squad inherited from another mode."""
    return '指挥分队' if params.get('mode') == 6 else params.get('squad')


def squad_locked(frame, squad):
    """Only associate a lock condition with the squad card directly above it."""
    if not squad or frame.get('state') != 'roguelike_setup':
        return False
    words = [w for w in frame.get('words', []) if w.get('score', 0) >= .8 and len(w.get('box', [])) == 4]
    for name in words:
        if name.get('text', '').strip() != squad:
            continue
        x, y, width, height = name['box']
        for label in words:
            if label.get('text', '').strip() not in ('解锁条件', '未解锁'):
                continue
            left, top, w, _ = label['box']
            if x <= left + w / 2 <= x + width and y + height <= top <= y + height + 60:
                return True
    return False


def prepare_entry(settings, plan, folder, *, finished_exploration=False, automatic=False, cancel_paths=(), timeout: float = 120):
    theme = plan['params']['theme']
    result = {'theme': theme, 'mode': plan['params'].get('mode', 0)}
    deadline = time.monotonic() + timeout
    def remaining_time():
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise TimeoutError('roguelike_entry_timeout: current game retained')
        return seconds
    def observe():
        transition_deadline = min(deadline, time.monotonic() + 10)
        while True:
            check_cancel(cancel_paths)
            frame = capture(settings, folder, theme, min(45, remaining_time()))
            check_cancel(cancel_paths)
            if frame['state'] == 'android_desktop':
                raise ResumeBoundaryUnverified({**result, 'after': frame})
            loading = frame['state'] == 'unknown' and (not frame.get('words') or any(
                text in frame.get('recognized_text', '').upper() for text in ('RHODES', '加载中', '正在连接', '正在同步')))
            if not loading or time.monotonic() >= transition_deadline:
                break
            time.sleep(.5)
        return frame
    frame = observe()
    if frame['state'] in ('login_expired', 'data_sync_prompt'):
        restored = recover(settings, 'resume', theme, owns_lock=True, folder=folder / 'login',
                           cancel_paths=cancel_paths, timeout=remaining_time(),
                           require_sync=frame['state'] == 'data_sync_prompt')
        result['login_recovery'] = restored
        check_cancel(cancel_paths)
        if restored.get('executor') == 'cancelled':
            raise InterruptedError('cancelled')
        if restored.get('executor') != 'completed':
            raise ResumeBoundaryUnverified({**result, 'after': restored.get('after', frame)})
        frame = restored['after']
    if frame['state'] == 'roguelike_theme_blocked':
        raise InterventionRequired('theme_entry_blocked: resume or finish the active theme before changing themes')
    if frame['state'] == 'in_battle':
        raise InterventionRequired('battle_context_required: wait for the current controller to pause after battle before resuming')
    recheck = plan.get('recheck_investment_entry') and plan['params'].get('mode') == 1 and automatic
    if not plan['resume'] and not recheck and not finished_exploration and frame['state'] in (
            'roguelike_hall_active', 'roguelike_setup', 'roguelike_map', 'roguelike_rewards', 'roguelike_battle_report'):
        raise InterventionRequired('resume_required: existing exploration retained; repeat with --resume and the same native mode')
    if frame['state'] in ('home', 'terminal'):
        result['before'] = frame
        native = execute_core(settings, [{'type': 'Roguelike', 'params': {'theme': theme, 'mode': 0,
                              'starts_count': 0, 'investment_enabled': False}}], folder / 'navigation',
                              remaining_time(), cancel_paths=cancel_paths,
                              control={'resource_overlay': str(entry_overlay(settings, folder, theme))})
        result['navigation'] = {key: native.get(key) for key in ('executor', 'evidence_dir', 'error')}
        result['navigation']['native_result_file'] = str(folder / 'navigation/native-result.json')
        if native.get('executor') == 'cancelled':
            raise InterruptedError('cancelled')
        frame = observe()
        if frame['state'] == 'roguelike_theme_blocked':
            raise InterventionRequired('theme_entry_blocked: resume or finish the active theme before changing themes')
        if (plan['resume'] and not finished_exploration
                and frame['state'] not in ('roguelike_hall_active', 'roguelike_hall_fresh')):
            raise ResumeBoundaryUnverified({**result, 'after': frame})
    result.setdefault('before', frame)
    if recheck and frame['state'] != 'roguelike_hall_fresh':
        if frame['state'] not in ('roguelike_map', 'roguelike_hall_active', 'roguelike_rewards', 'roguelike_setup'):
            raise ResumeBoundaryUnverified({**result, 'after': frame})
        plan = {**plan, 'resume': True}
    if possible_formation(frame):
        if not plan['resume'] or automatic or finished_exploration:
            raise InterventionRequired('formation_resume_required: inspect the preserved exploration before explicit --resume')
        if not formation_return_target(frame):
            raise InterventionRequired('formation_not_verified: inspect the formation and return arrow before resuming')
        returned = recover(settings, 'resume', theme, owns_lock=True, folder=folder / 'formation',
                           cancel_paths=cancel_paths, timeout=remaining_time(),
                           allow_formation_return=True, expected_formation=frame['state'])
        result['formation_return'] = returned
        check_cancel(cancel_paths)
        if returned.get('executor') == 'cancelled':
            raise InterruptedError('cancelled')
        if returned.get('status') == 'game_not_in_foreground':
            raise ResumeBoundaryUnverified({**result, 'after': returned['after']})
        remaining_time()
        if (returned.get('executor') != 'completed' or not returned.get('recovered')
                or returned.get('after', {}).get('state') != 'roguelike_map'):
            raise InterventionRequired('formation_not_verified: inspect the current page before resuming')
        frame = returned['after']
    if frame['state'] in FINAL_PAGES or finished_exploration and frame['state'] == 'roguelike_hall_active':
        completion = {'source': 'observed_final_page', 'observed_at': frame.get('observed_at'),
                      'body': {'details': {'game_pass': False if frame.get('matches', {}).get('roguelike_failed') else
                                          True if frame.get('matches', {}).get('roguelike_pass') else None}},
                      'observation': frame}
        final = recover(settings, 'settlement', theme, owns_lock=True, folder=folder / 'settlement',
                        cancel_paths=cancel_paths, timeout=remaining_time(),
                        finished_exploration=finished_exploration)
        result['settlement'] = final
        check_cancel(cancel_paths)
        if final.get('executor') == 'cancelled':
            raise InterruptedError('cancelled')
        if final.get('status') == 'game_not_in_foreground':
            raise ResumeBoundaryUnverified({**result, 'after': final['after']})
        if not final.get('settlement_committed'):
            raise InterventionRequired('settlement_not_verified: inspect the final confirmation and collection page')
        frame = final['after']
        if not finished_exploration:
            result['previous_completion'] = completion
    if plan['resume'] and 'previous_completion' not in result:
        if frame['state'] == 'roguelike_setup' and not finished_exploration:
            if squad_locked(frame, effective_squad(plan['params'])):
                raise ResumeBoundaryUnverified({**result, 'after': frame, 'reason': 'squad_locked'})
            if step := setup_step(frame.get('words', []), frame.get('matches', {})):
                return {**result, 'verified': True, 'route': 'preserved_setup', 'setup': step, 'after': frame}
        if frame['state'] == 'roguelike_hall_fresh' and not finished_exploration:
            raise InterventionRequired('resume_not_verified: the theme hall has no current exploration')
        if frame['state'] not in ('roguelike_map', 'roguelike_hall_active', 'roguelike_rewards', 'roguelike_battle_report'):
            raise ResumeBoundaryUnverified({**result, 'after': frame})
        result.update(verified=True, route='preserved_exploration', after=frame)
        return result
    if frame['state'] == 'roguelike_hall_active':
        raise InterventionRequired('resume_required: existing exploration retained; repeat with --resume and the same native mode')
    if frame['state'] != 'roguelike_hall_fresh':
        raise InterventionRequired('roguelike_entry_not_verified: inspect the current game or open the requested theme hall; preserved games use --resume')
    result.update(verified=True, route='fresh_exploration', after=frame)
    return result


def verify_battle_pause(settings, folder, theme, *, cancel_paths=(), timeout=60):
    deadline = time.monotonic() + timeout
    frame, attempt, reason = {}, 0, 'inspect the retained game before further input'
    previous_formation = None
    while time.monotonic() < deadline:
        check_cancel(cancel_paths)
        attempt += 1
        directory = folder / 'battle-pause' / f'attempt-{attempt}'
        try:
            frame = capture(settings, directory, theme, min(30, deadline - time.monotonic()))
            reason = f"observed {frame['state']}; inspect the retained game before further input"
        except (PermissionError, ValueError) as error:
            frame, reason = {}, str(error)
        check_cancel(cancel_paths)
        if frame.get('state') == 'android_desktop':
            return {'verified': False, 'observation': frame, 'error': desktop_handoff()['error']}
        formation = frame['state'] if frame and formation_return_target(frame) else None
        if formation and formation == previous_formation:
            return {'verified': True, 'observation': frame, 'requires_map_return': True,
                    'next': 'return_to_map_before_resume', 'message': '已停在编队，须先退回地图'}
        previous_formation = formation
        if frame.get('state') in FINAL_PAGES | {'roguelike_battle_report', 'roguelike_rewards', 'roguelike_map',
                                                'roguelike_hall_fresh', 'roguelike_hall_active'}:
            return {'verified': True, 'observation': frame}
        time.sleep(min(.5, max(0, deadline - time.monotonic())))
    return {'verified': False, 'observation': frame, 'error': f'battle_pause_not_verified: {reason}'}
