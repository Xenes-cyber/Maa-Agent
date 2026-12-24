"""Run native RelaunchAnchor RA-1 between verified map and settlement screens."""
import re
import time
from pathlib import Path
from uuid import uuid4

from ..artifacts.retention import retention_scope
from ..config import RUNS, option, write_json
from ..device.labels import matching, normalized
from ..device.vision import Vision, wait
from ..errors import InterventionRequired, task_error
from ..execution.cancellation import check_cancel
from ..execution.core import execute_core
from ..execution.ownership import device_lock
from ..execution.runner import process_owner
from .progress import phase_files
from .recovery import recover

PREFIX = 'RelaunchAnchor@RA@RA1-'
PANEL = [790, 15, 470, 185]
BUTTON = [980, 565, 290, 130]
BOTTOM = [545, 630, 235, 90]


def task_plan(document, times=None):
    tasks = document.get('tasks') if isinstance(document, dict) else None
    if not isinstance(tasks, list) or len(tasks) != 1 or not isinstance(tasks[0], dict):
        raise ValueError('Use one Reclamation task for RA-1')
    task = tasks[0]
    params = task.get('params')
    if (task.get('type') != 'Reclamation' or 'variants' in task or not isinstance(params, dict)
            or task.get('enable', True) is not True or task.get('enabled', True) is not True
            or params.get('theme') != 'RelaunchAnchor' or type(params.get('mode')) is not int or params['mode'] != 16
            or params.get('enable', True) is not True):
        raise ValueError('RA-1 requires an enabled Reclamation task with theme RelaunchAnchor and mode 16')
    if times is not None and (type(times) is not int or times < 1):
        raise ValueError('times requires a positive integer')
    return {'kind': 'reclamation', 'params': {'theme': 'RelaunchAnchor', 'mode': 16, 'enable': True},
            'requested_runs': times, 'recovery_attempts': int(option('MAA_AGENT_RECOVERY_ATTEMPTS', 8))}


def loop_overlay(folder, remaining):
    """Gate the next construction in Core itself, ahead of its next input."""
    panel = PREFIX + 'VerifyPanel'
    prepare = PREFIX + 'Prepare'
    repeat = PREFIX + 'Repeat'
    tasks = {
        PREFIX + 'Entry': {'next': [panel]},
        panel: {'algorithm': 'OcrDetect', 'text': ['RA-1'], 'fullMatch': True, 'roi': PANEL,
                'action': 'DoNothing', 'next': [PREFIX + 'OpenConstruction']},
        prepare: {'next': [panel]},
        PREFIX + 'FinishConstruction': {'next': ['Stop' if remaining == 1 else repeat]},
    }
    if remaining != 1:
        tasks[repeat] = {'algorithm': 'JustReturn', 'next': [prepare]}
        if remaining is not None:
            tasks[repeat].update(maxTimes=remaining - 1, exceededNext=['Stop'])
    root = folder / 'ra1-resources'
    write_json(root / 'resource/tasks.json', tasks)
    return root


def label(frame, text, roi):
    found = matching(frame, [text], roi, .8)
    return found[0] if len(found) == 1 else None


def retry_prompt(frame):
    lines = [normalized(w['text']) for w in frame.get('words', []) if w.get('score', 0) >= .85
             and 350 <= w['box'][0] <= 810 and 220 <= w['box'][1] <= 390]
    return ('战斗记录未能成功同步到神经网络' in lines
            and any(t.rstrip('?？') == '是否重试' for t in lines)
            and any(re.fullmatch(r'[（(]?错误号[:：]10000[）)]?', t) for t in lines))


def map_target(frame, attempted):
    top, lower = [140, 0, 420, 80], [150, 600, 440, 120]
    if not (label(frame, '建设元件', top) and label(frame, '建设装置', top)
            and label(frame, '驻扎点', lower) and label(frame, '统筹系统', lower)):
        return None
    # The left tile loses its OCR label when the camera follows RA-2.
    target = label(frame, 'RA-1', [220, 180, 570, 370])
    if target and 'select_ra1' not in attempted:
        return 'select_ra1', target
    centered = label(frame, 'RA', [590, 380, 110, 80])
    if centered and 'center_tile' not in attempted:
        return 'center_tile', {'box': [615, 375, 20, 20]}
    if 'left_tile' not in attempted:
        return 'left_tile', {'box': [438, 386, 20, 20]}
    return None


def _entry_target(frame, attempts):
    """Return the next verified navigation control and its transition delay."""
    if frame['state'] == 'home':
        target = label(frame, '终端', [780, 35, 465, 265])
        if target and 'terminal' not in attempts:
            return 'terminal', target, 2
    card_roi = [900, 60, 380, 515]
    card = label(frame, '重启锚点', card_roi)
    if card and label(frame, '生息演算', card_roi) and 'theme' not in attempts:
        return 'theme', card, 3.5
    start = label(frame, '开始建设', BUTTON)
    if start and label(frame, '重启锚点', [180, 195, 590, 335]) and 'map' not in attempts:
        return 'map', start, 3
    return None


def _recover_sync(settings, current, folder, paths, deadline, record):
    if 'sync' in record['actions']:
        raise InterventionRequired('ra1_sync_not_verified: inspect remaining popup')
    sync = recover(settings, 'home', vision=current, owns_lock=True, folder=folder / 'sync',
                   cancel_paths=paths, timeout=min(90, deadline - time.monotonic()))
    record['sync'] = sync['actions']
    if sync['executor'] == 'cancelled':
        raise InterruptedError('cancelled')
    if not sync['recovered']:
        raise ValueError(sync.get('error') or 'ra1_sync_not_verified: inspect sync page')
    record['actions'].append('sync')


def prepare_entry(settings, folder, paths, deadline, record, *, settling=False):
    """Only run while the native controller is absent. Reobserve after each tap."""
    actions = record['actions']
    current = Vision(settings)
    attempts, pending, finished = set(), False, False
    retries = 0

    def tap(name, target, delay):
        check_cancel(paths)
        if time.monotonic() >= deadline:
            raise TimeoutError('RA-1 navigation timeout')
        current.click_match(target)
        actions.append(name)
        attempts.add(name)
        time.sleep(delay)

    try:
        while time.monotonic() < deadline:
            check_cancel(paths)
            frame = current.observe(evidence_dir=folder, name='after', detail='state')
            check_cancel(paths)
            record['screenshot'] = frame.get('screenshot')
            state = frame['state']
            if state in ('sanity_prompt', 'in_battle'):
                raise InterventionRequired('ra1_entry_not_verified: inspect current game before resuming')
            if state in ('login_expired', 'data_sync_prompt', 'daily_supplies', 'monthly_sign_in', 'announcement'):
                _recover_sync(settings, current, folder, paths, deadline, record)
                attempts.clear()
                continue
            if retry_prompt(frame):
                if retries >= 3:
                    raise InterventionRequired('ra1_retry_not_verified: error 10000 persists after three retries')
                retries += 1
                tap('retry_10000', {'box': [825, 480, 30, 30]}, 4)
                continue
            if state == 'unknown' and (not frame.get('words') or any(
                    t in frame.get('recognized_text', '').upper() for t in ('RHODES', '加载中', '正在同步', '正在连接'))):
                time.sleep(.5)
                continue
            entry = _entry_target(frame, attempts)
            if entry:
                tap(*entry)
                continue
            if label(frame, 'RA-1', PANEL):
                settle = label(frame, '前往结算', BUTTON)
                if settle and label(frame, '10/10', [820, 320, 400, 145]) and 'pending' not in attempts:
                    pending = True
                    tap('pending', settle, 3)
                    continue
                if label(frame, '开启建设', BUTTON) and not pending and not settling:
                    record['ready'] = True
                    return
                raise InterventionRequired('ra1_panel_not_verified: inspect RA-1 construction progress')
            advance = label(frame, '点击继续', BOTTOM)
            if (advance and 'continue' not in attempts and label(frame, 'RA-1', [920, 540, 340, 130])
                    and label(frame, '10/10', [120, 465, 430, 205])):
                pending = True
                tap('continue', advance, 2.5)
                continue
            finish = label(frame, '完成建设', BOTTOM)
            if finish and (settling or 'continue' in actions) and not finished:
                tap('finish', finish, 2.5)
                finished = True
                pending = False
                attempts.clear()
                continue
            target = map_target(frame, attempts)
            if target and not pending:
                if finished:
                    record['settled'] = True
                    if settling:
                        return
                tap(*target, 2)
                continue
            raise InterventionRequired('ra1_entry_not_verified: inspect the saved screen; open the RA-1 panel to continue')
        raise TimeoutError('RA-1 navigation timeout')
    finally:
        wait(current.tasker.post_stop(), seconds=3)


def run(settings, plan, timeout=86400, *, folder=None):
    folder = Path(folder) if folder else RUNS / uuid4().hex
    paths = (folder / 'cancel',)
    goal = plan['requested_runs']
    context = {'kind': 'reclamation', 'stage': 'RA-1', 'theme': 'RelaunchAnchor', 'mode': 16}
    result = {'run_id': folder.name, 'context': context, 'executor': 'running', 'requested_runs': goal,
              'completed_runs': 0, 'phases': [], 'entries': [], 'evidence_dir': str(folder)}
    with device_lock(settings), retention_scope(settings.data / 'debug'):
        write_json(folder / 'request.json', {'context': context, 'plan': plan, 'timeout': timeout, 'owner': process_owner()})
        deadline = time.monotonic() + timeout
        settling = False
        try:
            while goal is None or result['completed_runs'] < goal:
                check_cancel(paths)
                if time.monotonic() >= deadline:
                    raise TimeoutError('RA-1 task timeout')
                index = len(result['entries'])
                entry = {'actions': []}
                result['entries'].append(entry)
                result.update(active_phase='entry', progress_file=None)
                write_json(folder / 'result.json', result)
                prepare_entry(settings, folder / f'entry-{index}', paths, min(deadline, time.monotonic() + 120),
                              entry, settling=settling)
                if settling and entry.get('settled'):
                    result['completed_runs'] += 1
                    settling = False
                    continue
                check_cancel(paths)
                remaining = goal - result['completed_runs'] if goal is not None else None
                native = folder / f'native-{index}'
                overlay = loop_overlay(native, remaining)
                result.update(active_phase='native', **phase_files(native))
                write_json(folder / 'result.json', result)
                budget = deadline - time.monotonic()
                if budget <= 0:
                    raise TimeoutError('RA-1 task timeout')
                execution = execute_core(settings, [{'type': 'Reclamation', 'params': plan['params']}], native,
                                         budget, cancel_paths=paths, control={'resource_overlay': str(overlay), 'reclamation': True})
                progress = execution.get('progress', {})
                completed = progress.get('completed_runs', 0)
                result['completed_runs'] += completed
                result['phases'].append({'directory': str(native), 'executor': execution['executor'],
                                         'progress': progress, 'error': execution.get('error'),
                                         'native_result_file': str(native / 'native-result.json')})
                if execution['executor'] in ('cancelled', 'timed_out', 'error') or (
                        goal is not None and result['completed_runs'] >= goal):
                    result['executor'] = execution['executor']
                    if failure := execution.get('error'):
                        result['error'] = failure
                    break
                if execution['executor'] not in ('failed', 'stalled') or len(result['phases']) > plan['recovery_attempts']:
                    raise ValueError(execution.get('error') or 'ra1_completion_not_verified: inspect native stop')
                settling = progress.get('settling', False)
            else:
                result['executor'] = 'completed'
        except InterruptedError:
            result.update(executor='cancelled', game_stopped=False)
        except TimeoutError as error:
            result.update(executor='timed_out', **task_error(error))
        except Exception as error:
            result.update(executor='error', **task_error(error), next='inspect_reclamation')
        finally:
            write_json(folder / 'result.json', result)
    return result
