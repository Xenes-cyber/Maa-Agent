"""Long polls read saved state; never hold the device lock or cancel a task."""
import math
import time
from collections.abc import Callable, Mapping
from typing import Any, TypeVar

_Snapshot = TypeVar('_Snapshot', bound=Mapping[str, Any])

_CLOCK_FIELDS = {'observed_at', 'updated_at', 'report_age_seconds', 'last_event_seconds_ago',
                 'last_progress_seconds_ago', 'repeated_seconds'}


def _signal(result):
    progress = result.get('progress')
    if isinstance(progress, dict):
        progress = {k: v for k, v in progress.items() if k not in _CLOCK_FIELDS}
    return (progress, *(result.get(k) for k in (
        'executor', 'game_result', 'process_alive', 'state', 'settlements', 'error',
        'next', 'stopped_after_battle', 'battle_pause', 'active_phase', 'completed', 'deep_exploration')))


def wait_for_change(read: Callable[[], _Snapshot], seconds: float) -> _Snapshot:
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError('--wait requires finite nonnegative seconds')
    deadline = time.monotonic() + seconds
    result = read()
    if not seconds or result.get('executor') not in ('queued', 'starting', 'running'):
        return result
    initial = _signal(result)
    while (remaining := deadline - time.monotonic()) > 0:
        time.sleep(min(remaining, .25))
        result = read()
        if _signal(result) != initial:
            break
    return result
