"""Recognized daily-sync/announcement recovery after the native owner has stopped."""
import time
import re
from pathlib import Path
from uuid import uuid4
from ..config import RUNS, write_json, read_json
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
    request = read_json(folder / 'request.json')
    context = request.get('context', {})
    if context.get('kind') != 'roguelike':
        raise ValueError('Select a roguelike task for settlement context')
    result = read_json(folder / 'result.json')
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


_SETTLEMENT_PAGES = ('roguelike_settlement', 'roguelike_settlement_overview', 'roguelike_archive_settlement')
_MODAL_PAGES = ('data_sync_prompt', 'announcement', 'daily_supplies', 'monthly_sign_in', 'exploration_notes',
                'roguelike_notes_update', 'roguelike_tutorial', 'roguelike_interview_subpage')


def _record_collection(observation, result):
    result['collection_observation'] = observation
    labels = matching(observation, ['通讯记录已收录'], [750, 160, 450, 150], .8, 'contains')
    counts = {tuple(map(int, match.groups())) for label in labels
              if (match := re.search(r'(\d+)\s*/\s*(\d+)', label['text']))}
    if len(counts) == 1:
        collected, total = counts.pop()
        result['collection_record'] = {'collected': collected, 'total': total, 'source': 'observed_collection_label'}


class _Recovery:
    """One locked recovery. A retained boundary, a final click and a verified exit are separate facts."""

    def __init__(self, settings, vision, theme, result, folder, paths, deadline, finished_exploration):
        self.settings = settings
        self.vision = vision
        self.theme = theme
        self.result = result
        self.actions = result['actions']
        self.goal = result['goal']
        self.folder = folder
        self.paths = paths
        self.deadline = deadline
        self.finished_exploration = finished_exploration
        self.settlement_seen = False
        self.final_confirmed = False
        self.home_since = None
        self.unclassified_frames = 0

    def check_active(self):
        check_cancel(self.paths)
        if time.monotonic() >= self.deadline:
            raise TimeoutError('recovery_transition_timeout: inspect loading or announcement state')

    def click(self, x, y):
        from ..device.vision import wait
        self.check_active()
        wait(self.vision.controller.post_click(x, y))

    def click_match(self, target):
        self.check_active()
        self.vision.click_match(target)

    def run(self):
        while True:
            self.check_active()
            frame = self.vision.observe(evidence_dir=self.folder, name='after', detail='state')
            self.result['after'] = frame
            self.check_active()
            if self.step(frame):
                return
            time.sleep(.5)

    def waiting_for_page(self, frame):
        state = frame['state']
        if state != 'home':
            self.home_since = None
        text = frame.get('recognized_text', '').upper()
        if state == 'unknown':
            return not frame.get('words') or any(value in text for value in ('RHODES', '正在同步', '正在连接', '加载中'))
        if state == 'home' and any(action in self.actions for action in ('data_sync_prompt', 'monthly_sign_in', 'announcement')):
            if self.home_since is None:
                self.home_since = time.monotonic()
            return time.monotonic() - self.home_since < 2
        return self.final_confirmed and state == 'roguelike_hall_active'

    def step(self, frame):
        """Return true only when recovery can end without another observation."""
        state = frame['state']
        if self.waiting_for_page(frame):
            return False
        if state == 'sanity_prompt':
            raise ValueError('sanity_prompt: consumption remains disabled during recovery')
        if self.goal == 'settlement' and state in ('in_battle', 'roguelike_map', 'roguelike_rewards'):
            raise ValueError('settlement_context_required: the current page is an ongoing exploration; inspect before final recovery')

        if self.final_confirmed and state in ('roguelike_hall_fresh', 'home'):
            self.result['settlement_committed'] = True
            if self.goal in ('resume', 'settlement'):
                return self.complete()
        if state == 'home' and self.finished_exploration and not self.result['settlement_committed']:
            self.finish_entry()
            return self.complete()
        if state == 'home' and self.goal == 'settlement' and not self.finished_exploration:
            raise ValueError('settlement_context_required: open the final page or supply --from-run with its terminal context')
        if state == 'roguelike_hall_active' and self.goal == 'settlement':
            self.open_completed_exploration(frame)
            return False
        if state in _SETTLEMENT_PAGES:
            self.advance_settlement(frame)
            return False
        if self.goal == 'settlement' and state == 'roguelike_hall_fresh' and not self.settlement_seen:
            self.result.update(executor='completed', recovered=bool(self.actions), settlement_committed=True,
                               status='already_closed')
            return True
        if state == 'roguelike_theme_blocked' and self.goal == 'resume':
            self.result.update(goal_status='theme_entry_blocked', error_code='intervention_required',
                               next='resume_or_finish_existing_theme')
            raise ValueError(f'theme_entry_blocked: another theme has an active exploration; inspect it before entering {self.theme}')
        if len(self.actions) >= 6:
            raise ValueError('recovery_limit: inspect the retained exploration and modal evidence')
        if state in _MODAL_PAGES:
            self.handle_modal(frame)
            return False
        if state == 'roguelike_battle_report':
            self.battle_report(frame)
            return False
        if state == 'roguelike_special_exp' and self.goal in ('home', 'settlement'):
            if 'dismiss_special_exp' not in self.actions:
                self.click(200, 100)
                self.actions.append('dismiss_special_exp')
                self.settlement_seen = self.final_confirmed = True
            return False
        if state == 'reward' and self.actions and 'dismiss_battle_report' not in self.actions:
            self.click(640, 650)
            self.actions.append('dismiss_reward')
            return False
        return self.reach_goal(frame)

    def complete(self):
        self.result.update(executor='completed', recovered=True)
        return True

    def home(self, settle_seconds):
        return self.vision.home(timeout=max(0, self.deadline - time.monotonic()), evidence_dir=self.folder,
                                name='after', cancel_paths=self.paths, settle_seconds=settle_seconds)

    def finish_entry(self):
        from .roguelike_safety import prepare_entry
        located = prepare_entry(self.settings, {'params': {'theme': self.theme}, 'resume': False},
                                self.folder / 'finish-entry', finished_exploration=True, cancel_paths=self.paths,
                                timeout=max(1, self.deadline - time.monotonic()))
        self.result['finished_entry'] = located
        self.result['settlement_committed'] = True
        self.result['after'] = self.home(2) if self.goal == 'home' else located['after']

    def open_completed_exploration(self, frame):
        if not self.finished_exploration:
            raise ValueError('resume_required: current exploration retained; use --resume')
        if 'open_completed_exploration' in self.actions:
            return
        target = frame.get('matches', {}).get('roguelike_continue')
        labels = matching(frame, ['继续探索'], [950, 470, 330, 250], .8)
        target = target or (labels[0] if len(labels) == 1 else None)
        if target is None:
            raise ValueError('settlement_target_not_verified: inspect the completed exploration entry')
        self.click_match(target)
        self.actions.append('open_completed_exploration')

    def advance_settlement(self, frame):
        self.finished_exploration = self.settlement_seen = True
        score = frame.get('matches', {}).get('roguelike_score')
        if self.final_confirmed:
            return
        if frame['state'] == 'roguelike_archive_settlement' or score:
            if score:
                self.click_match(score)
            else:
                self.click(640, 650)
            _record_collection(frame, self.result)
            self.actions.append('confirm_final_settlement')
            self.final_confirmed = True
        elif 'advance_settlement_summary' not in self.actions:
            if frame['state'] == 'roguelike_settlement_overview':
                self.click(1225, 360)
            else:
                self.click(276, 656)
            self.actions.append('advance_settlement_summary')

    def handle_modal(self, frame):
        state = frame['state']
        if state == 'exploration_notes' and self.theme != 'BlackFlow':
            raise ValueError('recovery_target_not_verified: exploration notes require the BlackFlow context')
        if state in ('exploration_notes', 'monthly_sign_in') and state in self.actions:
            return
        target = modal_target(frame)
        if state in ('roguelike_notes_update', 'roguelike_tutorial'):
            if target is None or target['theme'] != self.theme:
                raise ValueError('recovery_target_not_verified: inspect the selected theme and modal')
            if state in self.actions:
                return
        if target is None:
            raise ValueError('recovery_target_not_verified: inspect the exact modal controls')
        self.click_match(target)
        self.actions.append(state)
        self.unclassified_frames = 0

    def battle_report(self, frame):
        if self.goal == 'resume':
            if 'dismiss_battle_report' not in self.actions:
                self.click(900, 600)
                self.actions.append('dismiss_battle_report')
            return
        target = frame.get('matches', {}).get('roguelike_back')
        if self.goal != 'home' or not target:
            raise ValueError('battle_context_required: use resume for this in-exploration battle result')
        self.click_match(target)
        self.actions.append('leave_battle_report_preserving_exploration')

    def reach_goal(self, frame):
        state = frame['state']
        if self.goal == 'resume':
            if state == 'in_battle':
                raise ValueError('battle_context_required: current battle retained for inspected continuation')
            if self.settlement_seen and not self.result['settlement_committed']:
                return False
            self.result.update(recovered=bool(self.actions), executor='completed')
            return True
        if state == 'home':
            return self.complete()
        navigation = frame.get('matches', {})
        if self.settlement_seen and navigation.get('roguelike_back'):
            self.click_match(navigation['roguelike_back'])
            self.actions.append('leave_completed_theme')
            return False
        if state == 'in_battle':
            raise ValueError('battle_active: use preserved-run resume rather than fresh startup')
        preserved_back = (state in ('roguelike_map', 'roguelike_rewards', 'roguelike_hall_active', 'roguelike_hall_fresh')
                          and navigation.get('roguelike_back'))
        if self.goal == 'home' and (navigation.get('menu') or navigation.get('home_entry') or preserved_back):
            self.result['after'] = self.home(2 if self.actions else 0)
            return self.complete()
        self.unclassified_frames += 1
        if self.unclassified_frames < 3:
            return False
        if self.goal == 'settlement':
            raise ValueError('settlement_not_verified: inspect the final controls and collection page')
        self.result.update(executor='completed', status='unclassified_current_page', next='startup_or_inspect')
        return True


def recover(settings, goal='resume', theme='JieGarden', *, vision=None, owns_lock=False, folder=None, cancel_paths=(), timeout=40,
            finished_exploration=False):
    from ..device.vision import Vision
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
    try:
        vision = vision or Vision(settings, recovery=True, theme=theme)
        _Recovery(settings, vision, theme, result, folder, paths, deadline, finished_exploration).run()
    except InterruptedError:
        result.update(executor='cancelled', game_stopped=False)
    except Exception as error:
        result.update(executor='error', error=str(error))
    write_json(folder / 'result.json', result)
    return result
