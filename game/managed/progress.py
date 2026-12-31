"""Semantic native progress, independent of process liveness and log writes."""
import math
import time
from datetime import UTC, datetime

from ..contracts import DeepExplorationStatus, InvestmentProgress

INVESTMENT_WARN_AFTER = 5
INVESTMENT_STOP_AFTER = 10


class InvestmentTracker:
    """Measure increases of the task-wide total once per exploration, including missing callbacks."""

    def __init__(self, control, prior_total):
        self.warn_after = control.get('investment_warn_after', INVESTMENT_WARN_AFTER)
        self.stop_after = control.get('investment_stop_after', INVESTMENT_STOP_AFTER)
        previous = control.get('investment_progress') or {}
        self.empty = previous.get('consecutive_empty_runs', 0)
        self.last = previous.get('last_run_invested')
        self.baseline = prior_total

    def observe_total(self, total):
        if total > self.baseline:
            self.empty = 0

    def finish(self, total):
        self.last = total - self.baseline
        self.baseline = total
        self.empty = 0 if self.last else self.empty + 1
        return self.empty >= self.stop_after

    def state(self) -> InvestmentProgress:
        return {'warn_after': self.warn_after, 'stop_after': self.stop_after,
                'consecutive_empty_runs': self.empty, 'last_run_invested': self.last,
                'warning': 'investment_no_progress' if self.empty >= min(self.warn_after, self.stop_after) else None}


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
        self.attempts = previous.get('consecutive_attempts', self.passes) if previous else 0
        self.max_skipped = previous['max_skipped_rewards'] if previous else 0
        self.skipped = 0
        self.stage: str | None = None
        self.failed_stage = previous.get('last_failed_stage') if previous else None
        self.failures = previous.get('same_stage_failures', 0) if previous else 0

    def selection(self, task: str) -> bool:
        # Core can replay the same completed rewards before each StartExplore.
        # Only a larger number skipped in one selection is new evidence.
        if task == 'DeepExploration':
            self.skipped = 0
        elif task == 'StartExplore':
            self.stage = None
        elif task == 'DeepExplorationRewardMiss':
            self.skipped += 1
            if self.skipped > self.max_skipped:
                self.max_skipped = self.skipped
                self.complete()
                return True
        return False

    def finish(self, passed: bool) -> None:
        self.skipped = 0
        self.attempts += 1
        self.passes = self.passes + 1 if passed else 0
        if not passed and self.stage:
            self.failures = self.failures + 1 if self.failed_stage == self.stage else 1
            self.failed_stage = self.stage
        else:
            self.failed_stage, self.failures = None, 0
        self.stage = None

    def complete(self) -> None:
        self.passes = self.attempts = 0
        self.stage = self.failed_stage = None
        self.failures = 0

    def state(self) -> DeepExplorationStatus:
        status: DeepExplorationStatus = {
            'threshold': self.threshold, 'consecutive_passes': self.passes,
            'consecutive_attempts': self.attempts, 'max_skipped_rewards': self.max_skipped,
            'warning': 'deep_exploration_progress_unconfirmed' if self.attempts >= self.threshold else None}
        if self.failed_stage:
            status.update(last_failed_stage=self.failed_stage, same_stage_failures=self.failures)
        if self.failed_stage == '破岁阵祀' and self.failures >= 2:
            status['next'] = 'review_boss_roster_or_stop_at_final_boss'
        elif status['warning']:
            status['next'] = 'check_objective_counter_and_special_mechanics'
        return status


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


class _TaskCycle:
    """One candidate period, compared against the original targets to bound rect drift."""

    def __init__(self, samples):
        self.started = samples[0][1]
        self.targets = [key for key, _ in samples]
        self.steps = len(self.targets)

    @property
    def repeats(self):
        return self.steps // len(self.targets)

    def advance(self, key):
        target = self.targets[self.steps % len(self.targets)]
        if (key[:2] != target[:2] or len(key[2]) != len(target[2])
                or any(abs(a - b) > 4 for a, b in zip(key[2], target[2], strict=True))):
            return False
        self.steps += 1
        return True


class Progress:
    def __init__(self, repeats=30, seconds=90):
        if type(repeats) is not int or repeats < 0 or type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0:
            raise ValueError('Watchdog limits require nonnegative values; zero disables the watchdog')
        self.repeat_limit, self.seconds = repeats, seconds
        self.last_event = self.last_progress = time.monotonic()
        self.recent = []
        self.cycles = {}
        self.stage = None
        self.first_counter = None
        self.latest = None
        self.repeated_cycle = None
        self.context = None

    def _reset(self, now):
        self.last_progress = now
        self.recent.clear()
        self.cycles.clear()
        self.latest = self.repeated_cycle = None

    def feed(self, message, body):
        now = time.monotonic()
        self.last_event = now
        what, details = body.get('what'), body.get('details') or {}
        if what in ('RoguelikeStageInfo', 'StageInfo', 'RoguelikeSettlement', 'RoguelikeFloorChange',
                    'RoguelikeBattleStart', 'RoguelikeCombatEnd', 'RoguelikeEvent', 'RoguelikeEventSelected',
                    'RoguelikeRecruit', 'MonthlySquadCompleted', 'DeepExplorationCompleted',
                    'RoguelikeInvestment', 'RoguelikeInvestmentReachLimit', 'RoguelikeInvestmentReachFull'):
            stage = details.get('stage_name') or details.get('name') or details.get('stage') or details.get('floor')
            self._reset(now)
            if what in ('StageInfo', 'RoguelikeStageInfo', 'RoguelikeFloorChange'):
                self.stage = stage if stage is not None else self.stage
            self.context = (what, str(stage))
            return
        if message == 20002 and body.get('subtask') == 'RoguelikeSettlementTask':
            self._reset(now)
            return
        native_task = str(details.get('task') or '')
        # Taskless debug callbacks and task completions interleave real attempts.
        if message != 20001 or not native_task or body.get('taskchain', 'Roguelike') != 'Roguelike':
            return
        task = native_task.rsplit('@', 1)[-1]
        floor_read = task == 'NextLevel' and (native_task.startswith('BlackFlow@')
                                              or str(body.get('pre_task', '')).startswith('BlackFlow@'))
        # MaaCore polls pause and selection throughout combat, even in a healthy long battle.
        if (task in ('StartExplore', 'StartAction', 'BattlePause', 'BattleCancelSelection')
                or (task == 'NextLevel' and not floor_read)):
            self._reset(now)
            return
        found = details.get('result') or {}
        if not isinstance(found, dict):
            self._reset(now)
            return
        rect = found.get('rect') or []
        if not isinstance(rect, (list, tuple)) or not all(type(n) in (int, float) for n in rect):
            self._reset(now)
            return
        guidance = 'StageGuidance' in task
        template = str(found.get('template', ''))
        signature = (None if floor_read else template, None if guidance else found.get('text'))
        key = (task, signature, tuple(rect))
        cycle = self._track(key, now, details.get('exec_times'), guidance or floor_read)
        if cycle.repeats < 2 and not (guidance or floor_read):
            self.last_progress = now
            self.latest = self.repeated_cycle = None
            return
        self.last_progress = cycle.started
        self.repeated_cycle = {'period': len(cycle.targets), 'tasks': [target[0] for target in cycle.targets],
                               'repeats': cycle.repeats}
        target = cycle.targets[(cycle.steps - 1) % len(cycle.targets)]
        self.latest = {'task': task, 'stage': self.stage, 'rect': list(target[2]), 'template': template,
                       'exec_times': details.get('exec_times'), 'attempts': cycle.repeats, 'match_score': found.get('score')}
        if floor_read:
            self.latest.update(native_task=native_task, text=found.get('text'))

    def _track(self, key, now, counter, use_counter):
        # Keep only the last three starts and one fixed candidate per period.
        self.recent = [*self.recent[-2:], (key, now)]
        for period in range(1, len(self.recent) + 1):
            candidate = self.cycles.get(period)
            if candidate is None or not candidate.advance(key):
                self.cycles[period] = _TaskCycle(self.recent[-period:])

        # Only guidance and BlackFlow floor reads have a contiguous counter baseline.
        single = self.cycles[1]
        if single.steps == 1:
            self.first_counter = counter if type(counter) is int else None
        if use_counter and type(counter) is int and self.first_counter is not None:
            single.steps = max(single.steps, counter - self.first_counter + 1)
        best = max(self.cycles.values(), key=lambda c: (c.repeats, -c.started))
        return best if best.repeats > 1 else single

    def state(self):
        now = time.monotonic()
        duration = now - self.last_progress if self.latest else 0
        cycle = self.repeated_cycle
        stalled = bool(self.repeat_limit and self.seconds and cycle and cycle['repeats'] >= self.repeat_limit
                       and duration >= self.seconds)
        reason = None
        if stalled and cycle:
            settlement = set(cycle['tasks']) == {'GamePass', 'ClickToStartPoint'}
            reason = 'settlement_exit_loop' if settlement else 'repeated_task_cycle'
        return {'observed_at': datetime.now(UTC).isoformat(),
                'status': 'no_progress' if stalled else 'progressing' if self.recent or self.context else 'observing',
                'last_event_seconds_ago': round(now - self.last_event, 2),
                'last_progress_seconds_ago': round(now - self.last_progress, 2),
                'last_signal': self.context,
                'repeated_seconds': round(duration, 2), 'repeated_step': self.latest,
                'repeated_cycle': cycle, 'stall_reason': reason,
                'watchdog': {'repeats': self.repeat_limit, 'seconds': self.seconds}, 'stalled': stalled}
