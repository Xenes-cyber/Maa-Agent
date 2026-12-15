"""Semantic native progress, independent of process liveness and log writes."""
import math
import time
from datetime import UTC, datetime

from ..contracts import DeepExplorationStatus


def phase_files(directory):
    """Locations published for daemon status while the native worker owns a phase."""
    return {
        'active_phase_dir': str(directory),
        'progress_file': str(directory / 'progress.json'),
        'logs': {
            'native': str(directory / 'debug/asst.log'),
            'events': str(directory / 'events.jsonl'),
            'output': str(directory / 'core.log'),
        },
    }


class DeepExplorationProgress:
    """Mode 7 advisory only. A clear does not prove an investigation objective was met."""

    def __init__(self, threshold: int = 3, previous: DeepExplorationStatus | None = None):
        self.threshold = threshold
        self.passes = previous['consecutive_passes'] if previous else 0
        self.max_skipped = previous['max_skipped_rewards'] if previous else 0
        self.skipped = 0

    def selection(self, task: str) -> bool:
        # Core can replay the same completed rewards before each StartExplore.
        # Only a larger number skipped in one selection is new evidence.
        if task == 'DeepExploration':
            self.skipped = 0
        elif task == 'DeepExplorationRewardMiss':
            self.skipped += 1
            if self.skipped > self.max_skipped:
                self.max_skipped = self.skipped
                self.passes = 0
                return True
        return False

    def finish(self, passed: bool) -> None:
        self.skipped = 0
        self.passes = self.passes + 1 if passed else 0

    def complete(self) -> None:
        self.passes = 0

    def state(self) -> DeepExplorationStatus:
        return {'threshold': self.threshold, 'consecutive_passes': self.passes,
                'max_skipped_rewards': self.max_skipped,
                'warning': 'deep_exploration_progress_unconfirmed' if self.passes >= self.threshold else None}


class ReclamationProgress:
    """RA-1 repeats wait tasks normally. Only new steps advance the clock."""
    def __init__(self):
        self.last_event = self.last_progress = time.monotonic()
        self.seen = set()
        self.task = None
        self.completed = self.repeats = 0
        self.settling = False

    def feed(self, message, body):
        task = str((body.get('details') or {}).get('task', '')).rsplit('@', 1)[-1]
        if message not in (20001, 20002) or not task.startswith('RA1-'):
            return
        self.last_event = time.monotonic()
        if message == 20002:
            if task == 'RA1-FinishConstruction' and task in self.seen:
                self.completed += 1
                self.seen.clear()
                self.last_progress = self.last_event
                self.settling = False
            return
        self.repeats = self.repeats + 1 if self.task == task else 1
        self.task = task
        if task not in self.seen:
            self.last_progress = self.last_event
            self.seen.add(task)
        if task in ('RA1-SettleNow', 'RA1-WaitContinueAfterSettlement', 'RA1-ContinueAfterSettlement',
                    'RA1-WaitFinishConstruction', 'RA1-FinishConstruction'):
            self.settling = True

    def state(self):
        now = time.monotonic()
        seconds = 35 if self.settling else 90
        stalled = now - self.last_progress >= seconds
        return {'observed_at': datetime.now(UTC).isoformat(), 'completed_runs': self.completed,
                'status': 'no_progress' if stalled else 'progressing' if self.task else 'observing',
                'last_signal': self.task, 'settling': self.settling, 'stalled': stalled,
                'last_event_seconds_ago': round(now - self.last_event, 2),
                'last_progress_seconds_ago': round(now - self.last_progress, 2),
                'repeated_step': {'task': self.task, 'attempts': self.repeats}, 'watchdog': {'seconds': seconds}}


class Progress:
    def __init__(self, repeats=30, seconds=90):
        if type(repeats) is not int or repeats < 0 or type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0:
            raise ValueError('Watchdog limits require nonnegative values; zero disables the watchdog')
        self.repeat_limit, self.seconds = repeats, seconds
        self.last_event = self.last_progress = self.started = time.monotonic()
        self.key, self.stage, self.count, self.first_counter = None, None, 0, 0
        self.latest = None
        self.context = None

    def feed(self, message, body):
        now = time.monotonic()
        self.last_event = now
        what, details = body.get('what'), body.get('details') or {}
        if what in ('RoguelikeStageInfo', 'StageInfo', 'RoguelikeSettlement', 'RoguelikeFloorChange', 'RoguelikeBattleStart', 'RoguelikeCombatEnd',
                    'RoguelikeEvent', 'RoguelikeEventSelected', 'RoguelikeRecruit'):
            stage = details.get('stage_name') or details.get('name') or details.get('stage') or details.get('floor')
            context = (what, str(stage))
            if what in ('RoguelikeSettlement', 'RoguelikeBattleStart', 'RoguelikeCombatEnd') or context != self.context:
                self.last_progress, self.key, self.count = now, None, 0
            if what in ('StageInfo', 'RoguelikeStageInfo', 'RoguelikeFloorChange'):
                self.stage = stage if stage is not None else self.stage
            self.context = context
        native_task = str(details.get('task', ''))
        task = native_task.rsplit('@', 1)[-1]
        floor_read = task == 'NextLevel' and (native_task.startswith('BlackFlow@')
                                              or str(body.get('pre_task', '')).startswith('BlackFlow@'))
        if message == 20001 and self.key and self.key[0] == 'NextLevel' and task and not floor_read:
            self.last_progress, self.key, self.count = now, None, 0
        if message == 20001 and task.endswith('Enter') and 'StageGuidance' not in task:
            self.last_progress, self.key, self.count = now, None, 0
        if message != 20001 or not ('StageGuidance' in task or floor_read):
            return
        found = details.get('result') or {}
        signature = str(found.get('text', '')) if floor_read else str(found.get('template', ''))
        key = (task, str(self.stage), tuple(found.get('rect') or []), signature)
        if self.key and key[:2] == self.key[:2] and key[3] == self.key[3] and len(key[2]) == len(self.key[2]) \
                and all(abs(a - b) <= 4 for a, b in zip(key[2], self.key[2], strict=True)):
            key = self.key
        counter = details.get('exec_times')
        if key != self.key:
            self.key, self.started, self.count = key, now, 0
            self.first_counter = counter if type(counter) is int else 0
            self.last_progress = now
        self.count += 1
        if type(counter) is int:
            self.count = max(self.count, counter - self.first_counter + 1)
        self.latest = {'task': task, 'stage': self.stage, 'rect': list(key[2]), 'template': str(found.get('template', '')),
                       'exec_times': counter, 'attempts': self.count, 'match_score': found.get('score')}
        if floor_read:
            self.latest.update(native_task=native_task, text=found.get('text'))

    def state(self):
        now = time.monotonic()
        duration = now - self.started if self.key else 0
        stalled = bool(self.repeat_limit and self.seconds and self.key and self.count >= self.repeat_limit
                       and duration >= self.seconds and now - self.last_progress >= self.seconds)
        return {'observed_at': datetime.now(UTC).isoformat(),
                'status': 'no_progress' if stalled else 'progressing' if self.latest else 'observing',
                'last_event_seconds_ago': round(now - self.last_event, 2),
                'last_progress_seconds_ago': round(now - self.last_progress, 2),
                'last_signal': self.context,
                'repeated_seconds': round(duration, 2), 'repeated_step': self.latest if self.key else None,
                'watchdog': {'repeats': self.repeat_limit, 'seconds': self.seconds}, 'stalled': stalled}
