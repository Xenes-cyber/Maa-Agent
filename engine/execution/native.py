"""Direct official MaaCore C API for tasks absent from the maa-cli schema.

Interface: MaaAssistantArknights src/Python/asst/asst.py and include/AsstCaller.h.
The caller owns device_lock, and all task callbacks remain local.
"""
import ctypes
import json
import os
import threading
import time
from contextlib import ExitStack
from io import BytesIO
from pathlib import Path

from ..artifacts.evidence import attach_evidence
from ..artifacts.observations import masked_frame
from ..config import option, project_path, write_json
from ..device.recognition.uid import home_uid_rois
from ..errors import ConfigurationError, EnvironmentFailure
from .events import append_diagnostic, completion_event
from .logio import text_log


class NativeSession:
    """One connected MaaCore instance, owned by a foreground worker."""
    def __init__(self, settings, folder, *, connect=True):
        self.settings, self.folder = settings, folder
        self.connect = connect
        self.handle = None
        self.log = None
        self.events, self.errors = [], []
        self.task_ids = set()
        self.terminal = threading.Event()
        self.failure_requested = threading.Event()
        self.boundary_stop = threading.Event()
        self.boundary_marker = None
        self.battle_marker = None
        self.battle_stop = threading.Event()
        self.at_battle_boundary = False
        self.last_combat_end = None
        self.at_settlement = False
        self.deep_exploration = None
        self.deep_stop_after = None
        self.investment, self.prior_invested = None, 0
        self.investment_limit = None
        self.investment_tracker = None
        self.investment_invalid = threading.Event()
        self.roguelike_mode, self.max_runs, self.mode_completion = 0, None, None
        self.roguelike_settlements = []
        self.progress = None
        self.event_count = 0
        self.completion_events = []
        self.settlement_images = []
        self.settlements_dirty = threading.Event()
        self.settlement_progress_error = None
        self.lock = threading.RLock()
        self.stack = ExitStack()

    def __enter__(self):
        settings, folder = self.settings, self.folder
        folder.mkdir(parents=True, exist_ok=True)
        lib_dir = project_path(option('MAA_AGENT_CORE_DIR', settings.data / 'lib'))
        path = lib_dir / 'MaaCore.dll'
        if not path.is_file():
            raise ConfigurationError(f'Set core_dir in config/agent.toml to the installed MaaCore directory: {path}')
        try:
            self.connection_log = self.stack.enter_context(text_log(folder / 'connection-events.jsonl'))
            directory = os.add_dll_directory(str(lib_dir))
            self.stack.callback(directory.close)
            self.lib = ctypes.WinDLL(str(path))
            ptr, string = ctypes.c_void_p, ctypes.c_char_p
            callback_type = ctypes.CFUNCTYPE(None, ctypes.c_int, string, ptr)
            definitions = {
                'AsstSetUserDir': (ctypes.c_bool, [string]),
                'AsstLoadResource': (ctypes.c_bool, [string]),
                'AsstCreateEx': (ptr, [callback_type, ptr]),
                'AsstDestroy': (None, [ptr]),
                'AsstSetInstanceOption': (ctypes.c_bool, [ptr, ctypes.c_int, string]),
                'AsstConnect': (ctypes.c_bool, [ptr, string, string, string]),
                'AsstAppendTask': (ctypes.c_int, [ptr, string, string]),
                'AsstStart': (ctypes.c_bool, [ptr]),
                'AsstRunning': (ctypes.c_bool, [ptr]),
                'AsstStop': (ctypes.c_bool, [ptr]),
                'AsstGetVersion': (string, []),
                'AsstGetImage': (ctypes.c_size_t, [ptr, ctypes.c_void_p, ctypes.c_size_t]),
            }
            for name, (restype, argtypes) in definitions.items():
                function = getattr(self.lib, name)
                function.restype, function.argtypes = restype, argtypes
            self.callback = callback_type(self._receive)
            if not self.lib.AsstSetUserDir(str(folder).encode()):
                raise RuntimeError('MaaCore rejected its local log directory')
            if not self.lib.AsstLoadResource(str(settings.resource_root().parent).encode()):
                raise EnvironmentFailure('MaaCore resource load failed')
            self.handle = self.lib.AsstCreateEx(self.callback, None)
            if not self.handle:
                raise RuntimeError('MaaCore instance creation failed')
            self.stack.callback(self._destroy)
            profile = settings.profile_content()
            touch = profile.get('instance_options', {}).get('touch_mode', 'MaaTouch')
            touch = {'MaaTouch': 'maatouch', 'Minitouch': 'minitouch', 'Adb': 'adb', 'ADB': 'adb'}.get(touch, touch)
            if not self.lib.AsstSetInstanceOption(self.handle, 2, str(touch).encode()):
                raise RuntimeError('MaaCore rejected touch_mode')
            connection = profile.get('connection', {}).get('config', 'General')
            if self.connect and not self.lib.AsstConnect(self.handle, str(settings.adb).encode(), settings.device.encode(), connection.encode()):
                raise EnvironmentFailure('MaaCore ADB connection failed')
            return self
        except BaseException:
            self.stack.close()
            raise

    def _receive(self, message, details, custom):
        try:
            body = json.loads(details.decode('utf-8')) if details else {}
            if not isinstance(body, dict) or not isinstance(body.get('details', {}), dict):
                raise ValueError('Native callback details must be a JSON object')
            from ..artifacts.diagnostics import now
            event = {'message': message, 'body': body, 'observed_at': now()}
            with self.lock:
                task_id = body.get('taskid')
                output = self.log if task_id is None or not self.task_ids or task_id in self.task_ids else None
                active = output is not None
                if output is None:
                    output = self.connection_log
                output.write(json.dumps(event, ensure_ascii=False) + '\n')
                output.flush()
                if not active:
                    return
                append_diagnostic(self.events, event)
                self.event_count += 1
                if completion_event(event):
                    self.completion_events.append(event)
                if self.progress is not None:
                    self.progress.feed(message, body)
                self._observe_boundaries(event)
                if message in (0, 1, 10000, 20000):
                    self.failure_requested.set()
                if message in (0, 1, 10000):
                    self.errors.append(event)
                if message in (0, 1, 10004) or (message == 3 and self.task_ids <= set(body.get('finished_tasks', []))):
                    self.terminal.set()
        except (ValueError, UnicodeError, OSError) as error:
            with self.lock:
                self.errors.append({'callback_error': str(error)})
                self.terminal.set()

    def _reach_settlement(self, event=None, *, enforce_limit=False):
        if event is not None:
            self.roguelike_settlements.append(event)
            self.settlements_dirty.set()
            if (self.investment_tracker and not self.investment_invalid.is_set() and not self.mode_completion
                    and self.investment_tracker.finish((self.investment or {}).get('total', 0))):
                self.boundary_stop.set()
        self.at_settlement = True
        if ((self.deep_exploration and self.deep_stop_after and self.deep_exploration.attempts >= self.deep_stop_after)
                or (self.boundary_marker is not None and self.boundary_marker.is_file())
                or (enforce_limit and self.max_runs and len(self.roguelike_settlements) >= self.max_runs)):
            self.boundary_stop.set()

    def _observe_investment(self, event):
        """Core's total and limit are per worker. Publish the total across all workers."""
        what = event['body'].get('what')
        if self.investment_invalid.is_set():
            return
        if what == 'RoguelikeInvestment':
            details = event['body'].get('details', {})
            count, total, deposit = (details.get(k) for k in ('count', 'total', 'deposit'))
            if (type(total) is not int or type(count) is not int or not 0 <= count <= total
                    or (self.investment_limit is not None and total > self.investment_limit)
                    or self.prior_invested + total < (self.investment or {}).get('total', 0)
                    or (deposit is not None and (type(deposit) is not int or not -1 <= deposit <= 999))):
                # A falling OCR balance can make the native count negative. Do not let the
                # worker keep spending against an inflated budget, or retry with stale totals.
                self.investment_invalid.set()
                return
            self.investment = {'count': count, 'total': self.prior_invested + total,
                               'deposit': None if deposit == -1 else deposit}
            if self.investment_tracker:
                self.investment_tracker.observe_total(self.investment['total'])
            self.settlements_dirty.set()
        elif what in ('RoguelikeInvestmentReachLimit', 'RoguelikeInvestmentReachFull'):
            self.mode_completion = event

    def _observe_boundaries(self, event):
        """Called under the callback lock. Only the main loop publishes settlements."""
        message, body = event['message'], event['body']
        what = body.get('what')
        task = str(body.get('details', {}).get('task', '')).rsplit('@', 1)[-1]
        if what == 'RoguelikeCombatEnd':
            self.at_battle_boundary = True
            self.last_combat_end = event
            if self.battle_marker is not None and self.battle_marker.is_file():
                self.battle_stop.set()
        elif what in ('StageInfo', 'RoguelikeBattleStart') or (message == 20001 and task == 'StartAction'):
            self.at_battle_boundary = False

        if self.roguelike_mode == 1 and message == 20003:
            self._observe_investment(event)

        deep = self.deep_exploration
        if deep is not None and what in ('StageInfo', 'RoguelikeStageInfo'):
            stage = body.get('details', {}).get('name') or body.get('details', {}).get('stage_name')
            deep.stage = stage if isinstance(stage, str) else None
        if deep is not None and message == 20001 and deep.selection(task):
            self.settlements_dirty.set()

        # Investment and special modes do not emit standard settlement callbacks in Core 6.23.3.
        special_mode = self.roguelike_mode in (1, 6, 7)
        if (special_mode and message == 20001
                and task in ('GamePass', 'MissionFailedFlag2') and not self.at_settlement):
            if deep is not None and not self.mode_completion:
                deep.finish(task == 'GamePass')
            boundary = {'game_pass': task == 'GamePass', 'mode': self.roguelike_mode}
            self._reach_settlement({**event, 'source': 'native_process_boundary', 'boundary': boundary},
                                   enforce_limit=True)
        if what == 'RoguelikeSettlement' and not (special_mode and self.at_settlement):
            passed = body.get('details', {}).get('game_pass')
            if deep is not None and not self.mode_completion and type(passed) is bool:
                deep.finish(passed)
            self._reach_settlement(event, enforce_limit=special_mode)
        elif not special_mode and message == 20002 and body.get('subtask') == 'RoguelikeSettlementTask':
            self._reach_settlement()
        elif message == 20001 and task == 'StartExplore':
            self.at_settlement = False

        completed = {6: 'MonthlySquadCompleted', 7: 'DeepExplorationCompleted'}.get(self.roguelike_mode)
        if completed and what == completed:
            self.mode_completion = event
            if deep is not None:
                deep.complete()
                self.settlements_dirty.set()

    def _publish_settlements(self, folder):
        with self.lock:
            if not self.settlements_dirty.is_set():
                return
            pending = {'completed_runs': len(self.roguelike_settlements),
                       'last_settlement': self.roguelike_settlements[-1] if self.roguelike_settlements else None}
            if self.deep_exploration is not None:
                pending['deep_exploration'] = self.deep_exploration.state()
            if self.investment is not None:
                pending['investment'] = self.investment
            if self.investment_tracker:
                pending['investment_progress'] = self.investment_tracker.state()
            self.settlements_dirty.clear()
        try:
            write_json(folder / 'settlements.json', pending)
            self.settlement_progress_error = None
        except OSError as error:
            self.settlement_progress_error = str(error)
            self.settlements_dirty.set()

    def _configure_run(self, tasks, control):
        self.failure_requested.clear()
        self.failure_capture = None
        from ..managed.progress import (
            DeepExplorationProgress,
            InvestmentTracker,
            Progress,
            ReclamationProgress,
        )
        if control.get('reclamation'):
            self.progress = ReclamationProgress()
        else:
            self.progress = Progress(**control['watchdog']) if control.get('watchdog') else None
        self.boundary_marker = Path(control['stop_after_current']) if control.get('stop_after_current') else None
        self.battle_marker = Path(control['stop_after_battle']) if control.get('stop_after_battle') else None
        self.battle_stop.clear()
        self.at_battle_boundary, self.last_combat_end = False, None
        self.boundary_stop.clear()
        self.at_settlement = bool(control.get('at_exploration_boundary'))
        rogue = next((task.get('params', {}) for task in tasks if task['type'] == 'Roguelike'), {})
        self.roguelike_mode = rogue.get('mode', 0)
        self.investment_invalid.clear()
        self.investment_limit = rogue.get('investments_count')
        self.investment = control.get('investment') if self.roguelike_mode == 1 else None
        self.prior_invested = (self.investment or {}).get('total', 0)
        self.investment_tracker = InvestmentTracker(control, self.prior_invested) if self.roguelike_mode == 1 else None
        self.deep_stop_after = control.get('deep_stop_after')
        self.deep_exploration = None
        if self.roguelike_mode == 7:
            self.deep_exploration = DeepExplorationProgress(control.get('deep_warn_after', 3), control.get('deep_exploration'))
        self.max_runs, self.mode_completion = control.get('max_runs'), None
        self.roguelike_settlements = []
        self.settlement_images = []
        self.settlements_dirty.set()
        self.settlement_progress_error = None

    def _start_tasks(self, tasks, control, output):
        for overlay in [control.get('resource_overlay'), *control.get('resource_overlays', [])]:
            if overlay and not self.lib.AsstLoadResource(str(overlay).encode()):
                raise ValueError('resource_overlay_rejected: current run remains preserved')
        for task in tasks:
            task_id = self.lib.AsstAppendTask(self.handle, task['type'].encode(),
                                              json.dumps(task.get('params', {}), ensure_ascii=False).encode())
            if not task_id:
                raise ValueError(f'Installed MaaCore rejected task {task["type"]}; inspect events.jsonl')
            self.task_ids.add(task_id)
        with self.lock:
            self.log = output
        if not self.lib.AsstStart(self.handle):
            raise RuntimeError('MaaCore task start failed')

    def _stop_tasks(self):
        self.lib.AsstStop(self.handle)
        self.terminal.wait(1)

    def _monitor(self, tasks, folder, timeout, cancellations, started_at):
        """Keep battle, watchdog, settlement and cancellation checks in priority order."""
        deadline = time.monotonic() + timeout
        next_progress = 0
        next_settlements = 0
        while self.lib.AsstRunning(self.handle) or (bool(tasks) and not self.terminal.is_set()):
            from ..accounts.guard import assert_clear
            assert_clear()
            if self.investment_invalid.is_set():
                self._stop_tasks()
                return 'error'
            if self.battle_marker is not None and self.at_battle_boundary and self.battle_marker.is_file():
                self.battle_stop.set()
            if self.battle_stop.is_set():
                self._stop_tasks()
                return 'completed'
            if self.progress is not None:
                with self.lock:
                    progress = self.progress.state()
                if self.settlement_progress_error:
                    progress['settlement_progress_error'] = self.settlement_progress_error
                if time.monotonic() >= next_progress or progress['stalled']:
                    write_json(folder / 'progress.json', progress)
                    next_progress = time.monotonic() + 2
                if progress['stalled']:
                    self._stop_tasks()
                    self.failure_capture = self._capture_failure(folder, started_at)
                    return 'stalled'
            if self.boundary_marker is not None and self.at_settlement and self.boundary_marker.is_file():
                self.boundary_stop.set()
            if self.boundary_stop.is_set():
                self._stop_tasks()
                return 'completed'
            if self.failure_requested.is_set() and self.failure_capture is None:
                self.failure_capture = self._capture_failure(folder, started_at)
            cancelled = any(path.exists() for path in cancellations)
            if cancelled or time.monotonic() > deadline:
                executor = 'cancelled' if cancelled else 'timed_out'
                if executor == 'timed_out' and self.failure_capture is None:
                    self.failure_capture = self._capture_failure(folder, started_at)
                self._stop_tasks()
                return executor
            if time.monotonic() >= next_settlements:
                self._publish_settlements(folder)
                next_settlements = time.monotonic() + 2
            time.sleep(.05)
        return 'completed'

    def execute(self, tasks, folder, timeout=1800, cancel_paths=(), *, control=None):
        folder.mkdir(parents=True, exist_ok=True)
        write_json(folder / 'task.json', {'tasks': tasks})
        from ..artifacts.diagnostics import now
        window = {'started_at': now(), 'debug_dir': str(self.folder / 'debug')}
        write_json(folder / 'execution-window.json', window)
        control = control or {}
        self._configure_run(tasks, control)
        cancellations = (folder / 'cancel', *(Path(path) for path in cancel_paths))
        with text_log(folder / 'events.jsonl') as output:
            with self.lock:
                self.events, self.errors, self.task_ids = [], [], set()
                self.event_count, self.completion_events = 0, []
                self.terminal.clear()
                self.log = None
            try:
                self._publish_settlements(folder)
                if any(path.exists() for path in cancellations):
                    executor = 'cancelled'
                else:
                    self._start_tasks(tasks, control, output)
                    executor = self._monitor(tasks, folder, timeout, cancellations, window['started_at'])
                if self.failure_requested.is_set() and self.failure_capture is None:
                    self.failure_capture = self._capture_failure(folder, window['started_at'])
                if self.errors and executor == 'completed':
                    executor = 'failed'
                if control.get('capture_settlement') and self.roguelike_settlements:
                    try:
                        self.settlement_images.append(self._cached_frame(folder / 'settlement.png'))
                    except Exception as error:
                        self.settlement_images.append({'capture_error': str(error)})
            except Exception as error:
                self.lib.AsstStop(self.handle)
                # Keep the original exception class for the worker's exit-code contract.
                events = list(self.completion_events) + [event for event in self.events if not completion_event(event)]
                vars(error).update(native_events=events, native_event_count=self.event_count)
                if self.failure_capture is None:
                    self.failure_capture = self._capture_failure(folder, window['started_at'])
                raise
            finally:
                with self.lock:
                    self.log = None
                self._publish_settlements(folder)
                window['ended_at'] = now()
                write_json(folder / 'execution-window.json', window)
            return self._result(executor, folder, control)

    def _result(self, executor, folder, control):
        result = {'executor': executor, 'core_version': self.lib.AsstGetVersion().decode(),
                'events': self.events, 'event_count': self.event_count, 'completion_events': self.completion_events,
                'evidence_dir': str(folder), 'session_directory': str(self.folder)}
        if self.progress is not None:
            result['progress'] = self.progress.state()
        if executor == 'stalled' and control.get('reclamation'):
            result.update(error=f"no_progress: RA-1 stopped at {result['progress']['last_signal']}",
                          error_code='no_progress', next='inspect_reclamation')
        elif executor == 'stalled':
            repeated = result['progress'].get('repeated_step') or {}
            result.update(error=f'no_progress: repeated {repeated.get("task", "native")} target; current exploration retained',
                          error_code='no_progress', next='inspect_then_resume')
        if self.failure_capture is not None:
            attach_evidence(result, self.failure_capture)
        if self.settlement_progress_error:
            result['settlement_progress_error'] = self.settlement_progress_error
        if control and not control.get('reclamation'):
            result.update(roguelike_settlements=self.roguelike_settlements,
                          stopped_after_current=self.boundary_stop.is_set(), settlement_images=self.settlement_images)
            result.update(stopped_after_battle=self.battle_stop.is_set(), last_combat_end=self.last_combat_end)
            result['at_exploration_boundary'] = self.at_settlement
        if self.deep_exploration is not None:
            result['deep_exploration'] = self.deep_exploration.state()
        if self.investment is not None:
            result['investment'] = self.investment
        if self.investment_tracker:
            result['investment_progress'] = self.investment_tracker.state()
        if self.investment_invalid.is_set() and executor != 'cancelled':
            result.update(executor='error', error_code='intervention_required',
                          error='investment_budget_unverified: inconsistent native investment receipt')
        elif self.mode_completion:
            result['mode_completion'] = self.mode_completion
        return result

    def _cached_frame(self, path):
        from ..artifacts.diagnostics import now
        buffer = ctypes.create_string_buffer(4 * 1280 * 720)
        size = self.lib.AsstGetImage(self.handle, buffer, len(buffer))
        if type(size) is not int or not 0 < size <= len(buffer):
            raise ValueError('MaaCore cached screenshot is unavailable')
        data = buffer.raw[:size]
        if not data.startswith(b'\x89PNG\r\n\x1a\n'):
            raise ValueError('MaaCore cached screenshot format requires inspection')
        import numpy as np
        from PIL import Image

        with Image.open(BytesIO(data), formats=('PNG',)) as cached:
            if cached.size != (1280, 720):
                raise ValueError('MaaCore cached screenshot requires a normalized 1280x720 frame for UID masking')
            pixels = np.asarray(cached.convert('RGB'))
        public = masked_frame(pixels, home_uid_rois())
        Image.fromarray(public).save(path, format='PNG')
        return {'path': str(path.resolve()), 'observed_at': now(), 'source': 'maacore_cached_frame'}

    def _capture_failure(self, folder, since):
        from ..artifacts.diagnostics import failure_evidence, now
        result = failure_evidence(self.settings, folder, since, self._cached_frame)
        if folder != self.folder:
            from ..artifacts.diagnostics import maa_shots, write_failure_evidence
            result['maa_shots'].extend(maa_shots(self.folder / 'debug', since, now()))
            write_failure_evidence(folder, result)
        return result

    def _destroy(self):
        if self.handle:
            self.lib.AsstStop(self.handle)
            self.lib.AsstDestroy(self.handle)
            self.handle = None

    def __exit__(self, *args):
        return self.stack.__exit__(*args)


def execute_native(settings, tasks, folder, timeout=1800, cancel_paths=(), *, control=None):
    with NativeSession(settings, folder) as session:
        return session.execute(tasks, folder, timeout, cancel_paths, **({'control': control} if control else {}))
