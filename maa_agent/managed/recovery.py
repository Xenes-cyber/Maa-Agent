"""Recognized daily-sync/announcement recovery after the native owner has stopped."""
import time
import json
import re
from pathlib import Path
from uuid import uuid4
from ..config import RUNS, write_json
from ..execution.runner import device_lock
from ..artifacts.retention import retention_scope
from ..execution.cancellation import check_cancel
from ..device.labels import matching, normalized
from ..device.state import daily_supplies_prompt, monthly_sign_in_prompt, exploration_notes_prompt, roguelike_modal, interview_subpage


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


def finished_context(run_id):
    from ..execution.runner import run_folder
    folder = run_folder(run_id)
    request = json.loads((folder / 'request.json').read_text(encoding='utf-8-sig'))
    context = request.get('context', {})
    if context.get('kind') != 'roguelike':
        raise ValueError('Select a roguelike task for settlement context')
    result = json.loads((folder / 'result.json').read_text(encoding='utf-8-sig'))
    phases = result.get('phases', [])
    final = phases[-1].get('execution', {}) if phases else result
    pause = result.get('battle_pause', {})
    from .roguelike_safety import FINAL_PAGES
    visible_final = pause.get('verified') and pause.get('observation', {}).get('state') in FINAL_PAGES
    if not final.get('at_exploration_boundary') and not visible_final:
        raise ValueError('settlement_context_required: this task has no retained terminal exploration boundary')
    theme = context.get('theme') or request.get('plan', {}).get('params', {}).get('theme')
    if not isinstance(theme, str) or not theme:
        raise ValueError('Settlement context requires a recorded theme')
    return theme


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
    if state == 'monthly_sign_in' and monthly_sign_in_prompt(words):
        return {'box': [1201, 53, 30, 30], 'source': 'verified_monthly_sign_in_layout'}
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


def recover(settings, goal='resume', theme='JieGarden', *, vision=None, owns_lock=False, folder=None, cancel_paths=(), timeout=40,
            finished_exploration=False):
    from ..device.vision import Vision, wait
    if goal not in ('resume', 'home', 'settlement'):
        raise ValueError('Recovery goal uses resume, home or settlement')
    if not owns_lock:
        with device_lock(), retention_scope(settings.data / 'debug'):
            return recover(settings, goal, theme, vision=vision, owns_lock=True, folder=folder,
                           cancel_paths=cancel_paths, timeout=timeout, finished_exploration=finished_exploration)
    folder = Path(folder) if folder is not None else RUNS / uuid4().hex
    paths = (folder / 'cancel', *(Path(path) for path in cancel_paths))
    result = {'run_id': folder.name, 'executor': 'running', 'goal': goal, 'actions': [], 'recovered': False,
              'evidence_dir': str(folder), 'settlement_committed': False}
    write_json(folder / 'request.json', {'context': {'kind': 'recovery', 'goal': goal}})
    deadline = time.monotonic() + timeout

    def check_active():
        check_cancel(paths)
        if time.monotonic() >= deadline:
            raise TimeoutError('recovery_transition_timeout: inspect loading or announcement state')

    try:
        vision = vision or Vision(settings, recovery=True, theme=theme)
        settled, stable, home_since, final_confirmed = False, 0, None, False
        while True:
            check_active()
            observation = vision.observe(evidence_dir=folder, name='after', detail='state')
            result['after'] = observation
            check_active()
            state = observation['state']
            if state != 'home':
                home_since = None
            text = observation.get('recognized_text', '').upper()
            if state == 'unknown' and (not observation.get('words') or any(value in text for value in ('RHODES', '正在同步', '正在连接', '加载中'))):
                time.sleep(.5)
                continue
            if state == 'sanity_prompt':
                raise ValueError('sanity_prompt: consumption remains disabled during recovery')
            if goal == 'settlement' and state in ('in_battle', 'roguelike_map', 'roguelike_rewards'):
                raise ValueError('settlement_context_required: the current page is an ongoing exploration; inspect before final recovery')
            if state == 'home' and any(action in result['actions'] for action in ('data_sync_prompt', 'monthly_sign_in', 'announcement')):
                if home_since is None:
                    home_since = time.monotonic()
                if time.monotonic() - home_since < 2:
                    time.sleep(.5)
                    continue
            if final_confirmed and state == 'roguelike_hall_active':
                time.sleep(.5)
                continue
            if final_confirmed and state in ('roguelike_hall_fresh', 'home'):
                result['settlement_committed'] = True
                if goal in ('resume', 'settlement'):
                    result.update(executor='completed', recovered=True)
                    break
            if state == 'home' and finished_exploration and not result['settlement_committed']:
                from .roguelike_safety import prepare_entry
                located = prepare_entry(settings, {'params': {'theme': theme}, 'resume': False}, folder / 'finish-entry',
                                        finished_exploration=True, cancel_paths=paths,
                                        timeout=max(1, deadline - time.monotonic()))
                result['finished_entry'] = located
                result['settlement_committed'] = True
                if goal == 'home':
                    result['after'] = vision.home(timeout=max(0, deadline - time.monotonic()), evidence_dir=folder,
                                                  name='after', cancel_paths=paths, settle_seconds=2)
                else:
                    result['after'] = located['after']
                result.update(executor='completed', recovered=True)
                break
            if state == 'home' and goal == 'settlement' and not finished_exploration:
                raise ValueError('settlement_context_required: open the final page or supply --from-run with its terminal context')
            if state == 'roguelike_hall_active' and goal == 'settlement':
                if not finished_exploration:
                    raise ValueError('resume_required: current exploration retained; use --resume')
                if 'open_completed_exploration' not in result['actions']:
                    target = observation.get('matches', {}).get('roguelike_continue')
                    labels = matching(observation, ['继续探索'], [950, 470, 330, 250], .8)
                    target = target or (labels[0] if len(labels) == 1 else None)
                    if target is None:
                        raise ValueError('settlement_target_not_verified: inspect the completed exploration entry')
                    check_active()
                    vision.click_match(target)
                    result['actions'].append('open_completed_exploration')
                time.sleep(.5)
                continue
            if state in ('roguelike_settlement', 'roguelike_settlement_overview', 'roguelike_archive_settlement'):
                finished_exploration = True
                settled = True
                score = observation.get('matches', {}).get('roguelike_score')
                if final_confirmed:
                    time.sleep(.5)
                    continue
                if state == 'roguelike_archive_settlement' or score:
                    check_active()
                    if score:
                        vision.click_match(score)
                    else:
                        wait(vision.controller.post_click(640, 650))
                    result['collection_observation'] = observation
                    labels = matching(observation, ['通讯记录已收录'], [750, 160, 450, 150], .8, 'contains')
                    counts = {tuple(map(int, match.groups())) for label in labels
                              if (match := re.search(r'(\d+)\s*/\s*(\d+)', label['text']))}
                    if len(counts) == 1:
                        collected, total = counts.pop()
                        result['collection_record'] = {'collected': collected, 'total': total, 'source': 'observed_collection_label'}
                    result['actions'].append('confirm_final_settlement')
                    final_confirmed = True
                elif 'advance_settlement_summary' not in result['actions']:
                    check_active()
                    if state == 'roguelike_settlement_overview':
                        wait(vision.controller.post_click(1225, 360))
                    else:
                        wait(vision.controller.post_click(276, 656))
                    result['actions'].append('advance_settlement_summary')
                time.sleep(.5)
                continue
            if goal == 'settlement' and state == 'roguelike_hall_fresh' and not settled:
                result.update(executor='completed', recovered=bool(result['actions']), settlement_committed=True,
                              status='already_closed')
                break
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
            if state == 'monthly_sign_in' and state in result['actions']:
                time.sleep(.5)
                continue
            target = modal_target(observation)
            if target is not None:
                check_active()
                vision.click_match(target)
                result['actions'].append(state)
                stable = 0
                time.sleep(.5)
                continue
            if state in ('data_sync_prompt', 'announcement', 'daily_supplies', 'monthly_sign_in', 'exploration_notes',
                         'roguelike_notes_update', 'roguelike_tutorial', 'roguelike_interview_subpage'):
                raise ValueError('recovery_target_not_verified: inspect the exact modal controls')
            if state == 'roguelike_battle_report':
                if goal != 'resume':
                    target = observation.get('matches', {}).get('roguelike_back')
                    if goal == 'home' and target:
                        check_active()
                        vision.click_match(target)
                        result['actions'].append('leave_battle_report_preserving_exploration')
                        time.sleep(.5)
                        continue
                    raise ValueError('battle_context_required: use resume for this in-exploration battle result')
                if 'dismiss_battle_report' not in result['actions']:
                    check_active()
                    wait(vision.controller.post_click(900, 600))
                    result['actions'].append('dismiss_battle_report')
                time.sleep(.5)
                continue
            if state == 'roguelike_special_exp' and goal in ('home', 'settlement'):
                if 'dismiss_special_exp' not in result['actions']:
                    check_active()
                    wait(vision.controller.post_click(200, 100))
                    result['actions'].append('dismiss_special_exp')
                    settled = True
                    final_confirmed = True
                time.sleep(.5)
                continue
            if state == 'reward' and result['actions'] and 'dismiss_battle_report' not in result['actions']:
                check_active()
                wait(vision.controller.post_click(640, 650))
                result['actions'].append('dismiss_reward')
                time.sleep(.5)
                continue
            if goal == 'resume':
                if state == 'in_battle':
                    raise ValueError('battle_context_required: current battle retained for inspected continuation')
                if settled and not result['settlement_committed']:
                    time.sleep(.5)
                    continue
                result['recovered'] = bool(result['actions'])
                result['executor'] = 'completed'
                break
            if state == 'home':
                result.update(executor='completed', recovered=True)
                break
            if settled and observation.get('matches', {}).get('roguelike_back'):
                check_active()
                vision.click_match(observation['matches']['roguelike_back'])
                result['actions'].append('leave_completed_theme')
                time.sleep(.5)
                continue
            if state == 'in_battle':
                raise ValueError('battle_active: use preserved-run resume rather than fresh startup')
            navigation = observation.get('matches', {})
            preserved_back = state in ('roguelike_map', 'roguelike_rewards', 'roguelike_hall_active', 'roguelike_hall_fresh') \
                             and navigation.get('roguelike_back')
            if goal == 'home' and (navigation.get('menu') or navigation.get('home_entry') or preserved_back):
                result['after'] = vision.home(timeout=max(0, deadline - time.monotonic()), evidence_dir=folder,
                                              name='after', cancel_paths=paths, settle_seconds=2 if result['actions'] else 0)
                result.update(executor='completed', recovered=True)
                break
            stable += 1
            if stable >= 3:
                if goal == 'settlement':
                    raise ValueError('settlement_not_verified: inspect the final controls and collection page')
                result.update(executor='completed', status='unclassified_current_page', next='startup_or_inspect')
                break
            time.sleep(.5)
    except InterruptedError:
        result.update(executor='cancelled', game_stopped=False)
    except Exception as error:
        result.update(executor='error', error=str(error))
    write_json(folder / 'result.json', result)
    return result
