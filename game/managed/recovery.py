"""Recognized daily-sync/announcement recovery after the native owner has stopped."""
import re
import time
from pathlib import Path
from uuid import uuid4

from ..artifacts.retention import retention_scope
from ..config import RUNS, read_json, write_json
from ..device.labels import matching
from ..device.recognition.prompts import ModalDismissals
from ..device.recognition.roguelike import (
    ending_credits_roll,
    ending_skip_target,
    formation_return_target,
    material_reward,
    phantom_check_target,
    phantom_settlement,
    possible_formation,
    sarkaz_confirmation_page,
    sarkaz_final_check,
)
from ..errors import InterventionRequired, task_error
from ..execution.cancellation import check_cancel
from ..execution.ownership import device_lock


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
        raise InterventionRequired('settlement_context_required: this task has no retained terminal exploration boundary')
    theme = context.get('theme') or request.get('plan', {}).get('params', {}).get('theme')
    if not isinstance(theme, str) or not theme:
        raise ValueError('Settlement context requires a recorded theme')
    return theme


_SETTLEMENT_PAGES = ('roguelike_settlement', 'roguelike_settlement_overview', 'roguelike_archive_settlement')
_RETRY_DELAY = 4
_ACTION_LIMIT = 6
_MODAL_PAGES = ('login_expired', 'login_title', 'data_sync_prompt', 'announcement', 'daily_supplies', 'monthly_sign_in', 'exploration_notes',
                'roguelike_notes_update', 'roguelike_tutorial', 'roguelike_interview_subpage')


def desktop_handoff():
    hint = ('The emulator desktop is visible. Bring Arknights to the foreground or restart it, '
            'then verify the account and current exploration before resuming.')
    return {'executor': 'error', 'status': 'game_not_in_foreground', 'observed_state': 'android_desktop',
            'error_code': 'intervention_required', 'error': f'game_not_in_foreground: {hint}',
            'next': 'restart_then_inspect', 'actionable_hint': hint}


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

    def __init__(self, settings, vision, theme, result, folder, paths, deadline, finished_exploration,
                 allow_formation_return, expected_formation, phantom_batch=False, require_sync=False):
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
        self.phantom_batch = phantom_batch
        self.require_sync = require_sync
        self.allow_formation_return = allow_formation_return and self.goal == 'resume' and not finished_exploration
        self.pending_return = expected_formation
        self.last_return = None
        self.settlement_seen = False
        self.final_confirmed = False
        self.sarkaz_retry = None
        self.dismissals = ModalDismissals(self.actions)
        self.home_since = None
        self.unclassified_frames = 0

    def check_active(self):
        check_cancel(self.paths)
        if time.monotonic() >= self.deadline:
            raise TimeoutError('recovery_transition_timeout: inspect loading or announcement state')

    def check_input(self, *, settlement_reward=False):
        self.check_active()
        # The complete ending chain can use six distinct controls before its
        # one separate material popup. A repeated input never earns that exception.
        if len(self.actions) >= _ACTION_LIMIT and not (
                settlement_reward and len(self.actions) == len(set(self.actions)) == _ACTION_LIMIT):
            raise ValueError('recovery_limit: inspect the retained exploration and modal evidence')

    def click(self, x, y, *, settlement_reward=False):
        from ..accounts.guard import assert_clear
        from ..device.vision import wait
        assert_clear()
        if getattr(self.vision, 'readonly', False) is True:
            raise ValueError('readonly_connection: recovery requires a controller operation')
        self.check_input(settlement_reward=settlement_reward)
        wait(self.vision.controller.post_click(x, y))

    def click_match(self, target):
        self.check_input()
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
        if 'login_expired' in self.actions and state in ('unknown', 'navigable_page'):
            # A hot update can interleave blank frames, progress text and the title.
            # None proves a successful login or authorizes another input.
            return True
        if state == 'unknown':
            return not frame.get('words') or any(value in text for value in ('RHODES', '正在同步', '正在连接', '加载中'))
        if state == 'home' and any(action in self.actions for action in (
                'login_expired', 'data_sync_prompt', 'monthly_sign_in', 'announcement')):
            if self.home_since is None:
                self.home_since = time.monotonic()
            return time.monotonic() - self.home_since < 2
        return self.final_confirmed and state == 'roguelike_hall_active'

    def step(self, frame):
        """Return true only when recovery can end without another observation."""
        state = frame['state']
        # Invalidate before waiting on loading frames. A return is not a continuous dwell.
        if state not in _SETTLEMENT_PAGES:
            self.sarkaz_retry = None
        self.dismissals.observe(state)
        if state == 'android_desktop':
            self.result.update(desktop_handoff())
            return True
        if self.require_sync and 'data_sync_prompt' not in self.actions and state != 'data_sync_prompt':
            raise InterventionRequired('sync_prompt_not_verified: page changed before the recovery input')
        if self.pending_return or self.last_return or possible_formation(frame):
            return self.return_to_map(frame)
        if self.waiting_for_page(frame):
            return False
        if state == 'sanity_prompt':
            raise ValueError('sanity_prompt: consumption remains disabled during recovery')
        if self.goal == 'settlement' and state in ('in_battle', 'roguelike_setup', 'roguelike_map', 'roguelike_rewards'):
            raise InterventionRequired('settlement_context_required: the current page is an ongoing exploration; inspect before final recovery')
        if self.phantom_batch:
            # An automatic handoff must not open Continue or click through an unrelated page.
            if state == 'roguelike_hall_fresh':
                if not (frame.get('matches', {}).get('roguelike_start')
                        or matching(frame, ['古堡笔记', '猩红珍藏', 'PHANTOM'], [0, 0, 1280, 720], .8, 'contains')):
                    raise InterventionRequired('settlement_not_verified: Phantom lobby identity not verified')
            elif state not in (*_SETTLEMENT_PAGES, 'data_sync_prompt', 'login_expired', 'login_title',
                               'announcement', 'monthly_sign_in', 'daily_supplies', 'reward'):
                self.unclassified_frames += 1
                if self.unclassified_frames < 4 and state in ('unknown', 'story_dialogue'):
                    return False
                raise InterventionRequired('settlement_not_verified: Phantom settlement or idle lobby required')

        if (self.final_confirmed and state in ('roguelike_hall_fresh', 'home')
                or 'confirm_ending_banner' in self.actions and state == 'roguelike_hall_fresh'):
            self.result['settlement_committed'] = True
            if self.goal in ('resume', 'settlement'):
                return self.complete()
        if state == 'home' and self.finished_exploration and not self.result['settlement_committed']:
            self.finish_entry()
            return self.complete()
        if state == 'home' and self.goal == 'settlement' and not self.finished_exploration:
            raise InterventionRequired('settlement_context_required: open the final page or supply --from-run with its terminal context')
        if state == 'roguelike_hall_active' and self.goal == 'settlement':
            self.open_completed_exploration(frame)
            return False
        if state == 'roguelike_ending_credits':
            self.advance_ending_credits(frame)
            return False
        if state == 'roguelike_ending_confirm':
            self.advance_ending_confirm(frame)
            return False
        if state in _SETTLEMENT_PAGES:
            self.advance_settlement(frame)
            return False
        if (state == 'reward' and self.finished_exploration and 'dismiss_battle_report' not in self.actions
                and (self.final_confirmed or material_reward(frame.get('words', [])))):
            # This is a separate confirmation. Wait through repeated animation
            # frames and only commit when we actually observe the exit.
            if 'dismiss_settlement_reward' not in self.actions:
                self.click(640, 640, settlement_reward=True)
                self.actions.append('dismiss_settlement_reward')
                self.settlement_seen = self.final_confirmed = True
            return False
        if self.goal == 'settlement' and state == 'roguelike_hall_fresh' and not self.settlement_seen:
            self.result.update(executor='completed', recovered=bool(self.actions), settlement_committed=True,
                               status='already_closed')
            return True
        if state == 'roguelike_theme_blocked' and self.goal == 'resume':
            self.result.update(goal_status='theme_entry_blocked', error_code='intervention_required',
                               next='resume_or_finish_existing_theme')
            raise InterventionRequired(f'theme_entry_blocked: another theme has an active exploration; inspect it before entering {self.theme}')
        # A sixth dismissal can reveal the home screen. Verify it without another input.
        if len(self.actions) >= _ACTION_LIMIT and state != 'home':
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

    def return_to_map(self, frame):
        state = frame['state']
        if not self.allow_formation_return or self.settlement_seen:
            raise InterventionRequired('formation_resume_required: inspect the preserved game and explicitly resume from formation')
        if state == 'roguelike_map' and not possible_formation(frame) and self.last_return:
            return self.complete()

        target = formation_return_target(frame)
        if (not target or self.pending_return and self.pending_return != state
                or self.last_return == 'roguelike_formation' and state != self.last_return):
            raise InterventionRequired('formation_not_verified: inspect the current page before continuing')
        if self.last_return == state:
            return False  # animation or missed input, never tap the same page twice
        if self.pending_return is None:
            self.pending_return = state
            return False
        if len(self.actions) >= _ACTION_LIMIT:
            raise InterventionRequired('recovery_limit: inspect the retained formation')
        self.click_match(target)
        self.actions.append('back_from_' + state.removeprefix('roguelike_'))
        self.last_return, self.pending_return = state, None
        return False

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
            raise InterventionRequired('resume_required: current exploration retained; use --resume')
        if 'open_completed_exploration' in self.actions:
            return
        target = frame.get('matches', {}).get('roguelike_continue')
        labels = matching(frame, ['继续探索'], [950, 470, 330, 250], .8)
        target = target or (labels[0] if len(labels) == 1 else None)
        if target is None:
            raise InterventionRequired('settlement_target_not_verified: inspect the completed exploration entry')
        self.click_match(target)
        self.actions.append('open_completed_exploration')

    def advance_ending_credits(self, frame):
        self.finished_exploration = self.settlement_seen = True
        self.unclassified_frames = 0
        if 'skip_ending_credits' in self.actions:
            return
        words = frame.get('words', [])
        target = ending_skip_target(words)
        if target is not None:
            self.click_match(target)
            self.actions.append('skip_ending_credits')
        elif 'wake_ending_skip' not in self.actions:
            if not ending_credits_roll(words, frame.get('recognized_text', '')):
                raise InterventionRequired('recovery_target_not_verified: inspect the ending credits before continuing')
            self.click(640, 360)
            self.actions.append('wake_ending_skip')

    def advance_ending_confirm(self, frame):
        self.finished_exploration = self.settlement_seen = True
        self.unclassified_frames = 0
        if 'confirm_ending_banner' in self.actions:
            return
        score = frame.get('matches', {}).get('roguelike_score')
        if score:
            self.click_match(score)
        else:
            self.click(640, 650)
        self.actions.append('confirm_ending_banner')

    def retry_sarkaz_confirmation(self, frame):
        if not self.sarkaz_retry:
            return
        previous, due = self.sarkaz_retry
        current = sarkaz_confirmation_page(frame) if sarkaz_final_check(frame) else None
        if current is None:
            self.sarkaz_retry = None
            return
        ending, objective = current
        if current != previous:
            self.sarkaz_retry = None
            # The first check can advance the narrative overview to the objective.
            # Only the same ending may start a fresh dwell on that final page.
            if objective and previous == (ending, None):
                self.sarkaz_retry = current, time.monotonic() + _RETRY_DELAY
            return
        if not objective or time.monotonic() < due:
            return
        self.sarkaz_retry = None
        self.click(640, 665)
        self.actions.append('confirm_final_settlement')
        _record_collection(frame, self.result)

    def advance_settlement(self, frame):
        phase = phantom_settlement(frame.get('words', []))
        if phase:
            if self.theme != 'Phantom':
                raise InterventionRequired('settlement_not_verified: Phantom ending differs from the selected theme')
            self.advance_phantom(frame, phase)
            return
        if self.phantom_batch:
            # A partial transition may have only the native failed banner.
            return
        self.finished_exploration = self.settlement_seen = True
        self.unclassified_frames = 0
        score = frame.get('matches', {}).get('roguelike_score')
        if self.final_confirmed:
            self.retry_sarkaz_confirmation(frame)
            return
        sarkaz_check = self.theme == 'Sarkaz' and sarkaz_final_check(frame)
        if frame['state'] == 'roguelike_archive_settlement' or score or sarkaz_check:
            if sarkaz_check:
                self.click(640, 665)
                if page := sarkaz_confirmation_page(frame):
                    self.sarkaz_retry = page, time.monotonic() + _RETRY_DELAY
            elif score:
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

    def advance_phantom(self, frame, phase):
        """One action per verified phase. Repeated frames never consume another click."""
        self.finished_exploration = self.settlement_seen = True
        self.unclassified_frames = 0
        if self.final_confirmed:
            return
        if phase in ('table', 'score'):
            target = phantom_check_target(frame, getattr(self.vision, 'last_image', None))
            if target:
                self.click_match(target)
                self.actions.append('confirm_final_settlement')
                self.final_confirmed = True
                return
            if phase == 'score':
                return
        action = 'advance_phantom_narrative' if phase == 'narrative' else 'advance_phantom_tally'
        if action not in self.actions and 'advance_phantom_tally' not in self.actions:
            self.click(640, 360)
            self.actions.append(action)

    def handle_modal(self, frame):
        state = frame['state']
        if state == 'exploration_notes' and self.theme != 'BlackFlow':
            raise InterventionRequired('recovery_target_not_verified: exploration notes require the BlackFlow context')
        target = self.dismissals.target(frame)
        if state in ('roguelike_notes_update', 'roguelike_tutorial') and (target is None or target['theme'] != self.theme):
            raise InterventionRequired('recovery_target_not_verified: inspect the selected theme and modal')
        if self.dismissals.waiting(state, target):
            return
        if target is None:
            raise InterventionRequired('recovery_target_not_verified: inspect the exact modal controls')
        self.click_match(target)
        self.dismissals.record(state, target)
        self.unclassified_frames = 0

    def battle_report(self, frame):
        if self.goal == 'resume':
            if 'dismiss_battle_report' not in self.actions:
                self.click(900, 600)
                self.actions.append('dismiss_battle_report')
            return
        target = frame.get('matches', {}).get('roguelike_back')
        if self.goal != 'home' or not target:
            raise InterventionRequired('battle_context_required: use resume for this in-exploration battle result')
        self.click_match(target)
        self.actions.append('leave_battle_report_preserving_exploration')

    def reach_goal(self, frame):
        state = frame['state']
        if self.goal == 'resume':
            if state == 'in_battle':
                raise InterventionRequired('battle_context_required: current battle retained for inspected continuation')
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
            raise InterventionRequired('battle_active: use preserved-run resume rather than fresh startup')
        preserved_back = (state in ('roguelike_map', 'roguelike_rewards', 'roguelike_hall_active', 'roguelike_hall_fresh')
                          and navigation.get('roguelike_back'))
        if self.goal == 'home' and (navigation.get('menu') or navigation.get('home_entry') or preserved_back):
            self.result['after'] = self.home(2 if self.actions else 0)
            return self.complete()
        self.unclassified_frames += 1
        if self.unclassified_frames < 3:
            return False
        if self.goal == 'settlement':
            raise InterventionRequired('settlement_not_verified: inspect the final controls and collection page')
        self.result.update(executor='completed', status='unclassified_current_page', next='startup_or_inspect')
        return True


def recover(settings, goal='resume', theme='JieGarden', *, vision=None, owns_lock=False, folder=None, cancel_paths=(), timeout: float = 40,
            finished_exploration=False, allow_formation_return=False, expected_formation=None, phantom_batch=False,
            require_sync=False):
    from ..device.vision import Vision
    if goal not in ('resume', 'home', 'settlement'):
        raise ValueError('Recovery goal uses resume, home or settlement')
    if not owns_lock:
        with device_lock(settings), retention_scope(settings.data / 'debug'):
            return recover(settings, goal, theme, vision=vision, owns_lock=True, folder=folder,
                           cancel_paths=cancel_paths, timeout=timeout, finished_exploration=finished_exploration,
                           allow_formation_return=allow_formation_return, expected_formation=expected_formation,
                           phantom_batch=phantom_batch, require_sync=require_sync)
    folder = Path(folder) if folder is not None else RUNS / uuid4().hex
    paths = (folder / 'cancel', *(Path(path) for path in cancel_paths))
    result = {'run_id': folder.name, 'executor': 'running', 'goal': goal, 'actions': [], 'recovered': False,
              'evidence_dir': str(folder), 'settlement_committed': False}
    write_json(folder / 'request.json', {'context': {'kind': 'recovery', 'goal': goal}})
    deadline = time.monotonic() + timeout
    try:
        vision = vision or Vision(settings, recovery=True, theme=theme)
        _Recovery(settings, vision, theme, result, folder, paths, deadline, finished_exploration,
                  allow_formation_return, expected_formation, phantom_batch, require_sync).run()
    except InterruptedError:
        result.update(executor='cancelled', game_stopped=False)
    except Exception as error:
        result.update(executor='error', **task_error(error))
    write_json(folder / 'result.json', result)
    return result
