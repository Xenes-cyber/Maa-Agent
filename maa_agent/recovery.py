"""Recognized daily-sync/announcement recovery after the native owner has stopped."""
import time
from pathlib import Path
from uuid import uuid4
from .config import RUNS, write_json
from .runner import device_lock
from .storage import retention_scope
from .cancellation import check_cancel
from .labels import matching, normalized
from .state import daily_supplies_prompt, exploration_notes_prompt, roguelike_modal, interview_subpage


def game_running(settings, client):
    import subprocess
    packages = {'Official': 'com.hypergryph.arknights', 'Bilibili': 'com.hypergryph.arknights.bilibili',
                'YoStarEN': 'com.YoStarEN.Arknights', 'YoStarJP': 'com.YoStarJP.Arknights',
                'YoStarKR': 'com.YoStarKR.Arknights', 'txwy': 'tw.txwy.and.arknights'}
    if client not in packages:
        return None
    try:
        query = subprocess.run([str(settings.adb), '-s', settings.device, 'shell', 'pidof', packages[client]],
                               capture_output=True, text=True, timeout=10,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return bool(query.stdout.strip()) if query.returncode in (0, 1) else None
    except (OSError, subprocess.SubprocessError):
        return None


def modal_target(observation):
    state, words = observation['state'], observation.get('words', [])
    if state in ('roguelike_notes_update', 'roguelike_tutorial'):
        return roguelike_modal(words)
    if state == 'roguelike_interview_subpage' and interview_subpage(words):
        return {'box': [55, 37, 10, 10], 'source': 'verified_interview_subpage_back'}
    if state == 'exploration_notes' and exploration_notes_prompt(words):
        return {'box': [633, 501, 40, 42], 'source': 'verified_blackflow_notes_layout'}
    if state == 'daily_supplies' and daily_supplies_prompt(words):
        return {'box': [1000, 1, 270, 340], 'source': 'native_daily_supplies_layout'}
    if state == 'data_sync_prompt':
        buttons = matching(observation, ['确定', '确认'], [300, 400, 680, 180], .8)
        if len(buttons) == 1:
            return buttons[0]
        native = observation.get('matches', {}).get('offline_confirm')
        if native:
            return native
        anchor = [word for word in words if word.get('score', 0) >= .9 and
                  normalized(word['text']).replace('，', '').replace(',', '') == '数据已更新即将进行同步'
                  and 300 <= word['box'][0] < 900 and 200 <= word['box'][1] < 420]
        if len(anchor) == 1:
            return {'box': [620, 470, 40, 40], 'source': 'verified_daily_sync_layout'}
    if state == 'announcement':
        for name in ('announcement_close', 'announcement_close_alt', 'announcement_close_special'):
            if observation.get('matches', {}).get(name):
                return observation['matches'][name]
        headers = {normalized(w['text']) for w in words if w.get('score', 0) >= .9 and 70 <= w['box'][1] <= 170}
        if {'活动公告', '系统公告', '资讯速报'} <= headers:
            return {'box': [1175, 40, 58, 58], 'source': 'verified_announcement_layout'}
    return None


def recover(settings, goal='resume', theme='JieGarden', *, vision=None, owns_lock=False, folder=None, cancel_paths=(), timeout=40):
    from .vision import Vision, wait
    if goal not in ('resume', 'home'):
        raise ValueError('Recovery goal uses resume or home')
    if not owns_lock:
        with device_lock(), retention_scope(settings.data / 'debug'):
            return recover(settings, goal, theme, vision=vision, owns_lock=True, folder=folder,
                           cancel_paths=cancel_paths, timeout=timeout)
    folder = Path(folder) if folder is not None else RUNS / uuid4().hex
    paths = (folder / 'cancel', *(Path(path) for path in cancel_paths))
    result = {'run_id': folder.name, 'executor': 'running', 'goal': goal, 'actions': [], 'recovered': False,
              'evidence_dir': str(folder)}
    write_json(folder / 'request.json', {'context': {'kind': 'recovery', 'goal': goal}})
    deadline = time.monotonic() + timeout
    try:
        vision = vision or Vision(settings, recovery=True, theme=theme)
        settled, stable, home_since = False, 0, None
        while time.monotonic() < deadline:
            check_cancel(paths)
            observation = vision.observe(evidence_dir=folder, name='after', detail='state')
            result['after'] = observation
            state = observation['state']
            if state != 'home':
                home_since = None
            text = observation.get('recognized_text', '').upper()
            if state == 'unknown' and (not observation.get('words') or any(value in text for value in ('RHODES', '正在同步', '正在连接', '加载中'))):
                time.sleep(.5)
                continue
            if state == 'sanity_prompt':
                raise ValueError('sanity_prompt: consumption remains disabled during recovery')
            if state == 'roguelike_theme_blocked' and goal == 'resume':
                result.update(goal_status='theme_entry_blocked', error_code='intervention_required',
                              next='resume_or_finish_existing_theme')
                raise ValueError(f'theme_entry_blocked: another theme has an active exploration; inspect it before entering {theme}')
            if len(result['actions']) >= 6:
                raise ValueError('recovery_limit: inspect the retained exploration and modal evidence')
            if state == 'exploration_notes':
                if theme != 'BlackFlow':
                    raise ValueError('recovery_target_not_verified: exploration notes require the BlackFlow context')
                if 'exploration_notes' in result['actions']:
                    time.sleep(.5)
                    continue
            if state in ('roguelike_notes_update', 'roguelike_tutorial'):
                modal = roguelike_modal(observation.get('words', []))
                if modal is None or modal['theme'] != theme:
                    raise ValueError('recovery_target_not_verified: inspect the selected theme and modal')
                if state in result['actions']:
                    time.sleep(.5)
                    continue
            target = modal_target(observation)
            if target is not None:
                check_cancel(paths)
                vision.click_match(target)
                result['actions'].append(state)
                stable = 0
                time.sleep(.5)
                continue
            if state in ('data_sync_prompt', 'announcement', 'daily_supplies', 'exploration_notes',
                         'roguelike_notes_update', 'roguelike_tutorial', 'roguelike_interview_subpage'):
                raise ValueError('recovery_target_not_verified: inspect the exact modal controls')
            if state == 'roguelike_battle_report':
                if goal != 'resume':
                    raise ValueError('battle_context_required: use resume for this in-exploration battle result')
                if 'dismiss_battle_report' not in result['actions']:
                    check_cancel(paths)
                    wait(vision.controller.post_click(900, 600))
                    result['actions'].append('dismiss_battle_report')
                time.sleep(.5)
                continue
            if state == 'roguelike_special_exp' and goal == 'home':
                if 'dismiss_special_exp' not in result['actions']:
                    check_cancel(paths)
                    wait(vision.controller.post_click(200, 100))
                    result['actions'].append('dismiss_special_exp')
                    settled = True
                time.sleep(.5)
                continue
            if state == 'reward' and result['actions'] and 'dismiss_battle_report' not in result['actions']:
                check_cancel(paths)
                wait(vision.controller.post_click(640, 650))
                result['actions'].append('dismiss_reward')
                time.sleep(.5)
                continue
            if state == 'home' and any(action in result['actions'] for action in ('data_sync_prompt', 'announcement')):
                if home_since is None:
                    home_since = time.monotonic()
                if time.monotonic() - home_since < 2:
                    time.sleep(.5)
                    continue
            if goal == 'resume':
                if state == 'in_battle':
                    raise ValueError('battle_context_required: current battle retained for inspected continuation')
                result['recovered'] = bool(result['actions'])
                result['executor'] = 'completed'
                break
            if state == 'home':
                result.update(executor='completed', recovered=True)
                break
            if state == 'roguelike_settlement':
                check_cancel(paths)
                wait(vision.controller.post_click(276, 656))
                settled = True
                result['actions'].append('dismiss_completed_exploration')
                time.sleep(.5)
                continue
            if settled and observation.get('matches', {}).get('roguelike_back'):
                check_cancel(paths)
                vision.click_match(observation['matches']['roguelike_back'])
                result['actions'].append('leave_completed_theme')
                time.sleep(.5)
                continue
            if state == 'in_battle':
                raise ValueError('battle_active: use preserved-run resume rather than fresh startup')
            if observation.get('matches', {}).get('menu') or observation.get('matches', {}).get('home_entry'):
                result['after'] = vision.home(evidence_dir=folder, name='after', cancel_paths=paths,
                                              settle_seconds=2 if result['actions'] else 0)
                result.update(executor='completed', recovered=True)
                break
            stable += 1
            if stable >= 3:
                result.update(executor='completed', status='unclassified_current_page', next='startup_or_inspect')
                break
            time.sleep(.5)
        else:
            raise TimeoutError('recovery_transition_timeout: inspect loading or announcement state')
    except InterruptedError:
        result.update(executor='cancelled', game_stopped=False)
    except Exception as error:
        result.update(executor='error', error=str(error))
    write_json(folder / 'result.json', result)
    return result
