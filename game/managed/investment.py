"""Evidence rules for supervised native investment phases."""

# Field runs lost the investment entry after repeated shop visits in one Core process.
# Bound new explorations per worker, not successful investments or the task-wide budget.
PHANTOM_BATCH_SIZE = 10

_ENTRY_TASKS = {'Begin', 'ChooseDifficulty', 'ChooseDifficultyEnter', 'ChooseDifficultyConfirm',
                'StartExplore', 'StartExplore-EnterCheck'}
_ENTRY_PLUGINS = {'RoguelikeResetTask', 'RoguelikeDifficultySelectionTask'}
_BOUNDARIES = {'MissionFailedFlag2', 'GamePass'}


def _after_verified_runs(events, settlements, prior, reported):
    """Match each completed exploration and its deposits before inspecting the next start."""
    if not settlements:
        return events if prior == reported else []
    worker_total = completed = 0
    receipt = prior
    started = pending = False
    for index, event in enumerate(events):
        body = event.get('body', {})
        details = body.get('details') or {}
        task = str(details.get('task', '')).rsplit('@', 1)[-1]
        if event.get('message') == 20003 and body.get('what') == 'RoguelikeInvestment':
            # Core emits the plugin's receipt immediately before the confirm task start.
            count = details.get('count')
            if (not started or pending or type(count) is not int or count < 0
                    or type(details.get('total')) is not int or details['total'] != worker_total + count):
                return []
            worker_total += count
            deposit = details.get('deposit')
            receipt = {'count': count, 'total': (prior or {}).get('total', 0) + worker_total,
                       'deposit': None if deposit == -1 else deposit}
            pending = True
        if event.get('message') != 20001:
            continue
        if task == 'StartExplore':
            if started:
                return []
            started = True
        elif task == 'StageTraderInvestConfirm':
            if not pending:
                return []
            pending = False
        elif task in _BOUNDARIES:
            fact = settlements[completed]
            if (not started or pending or not event.get('observed_at')
                    or any(fact.get(key) != event.get(key) for key in ('observed_at', 'message', 'body'))):
                return []
            completed += 1
            started = False
            if completed == len(settlements):
                return events[index + 1:] if receipt == reported else []
    return []


def interrupted_at_entry(execution, prior=None):
    """Check for a failed start, including a new start after fully accounted rounds."""
    events = execution.get('events')
    if (execution.get('executor') != 'failed' or execution.get('error') or execution.get('mode_completion')
            or execution.get('at_exploration_boundary')
            or execution.get('events_truncated') is not False or execution.get('log_capture_complete') is not True
            or not events or execution.get('event_count') != len(events)):
        return False
    settlements = execution.get('roguelike_settlements') or []
    tail = _after_verified_runs(events, settlements, prior, execution.get('investment'))
    begun = started = failed = False
    for event in tail:
        message, body = event.get('message'), event.get('body', {})
        if message == 2 and body.get('what') in ('EmulatorFPS', 'ScreencapCost'):
            continue
        if body.get('taskchain') != 'Roguelike' or body.get('what'):
            return False
        if message == 3:
            return failed and (started if settlements else begun) and event is tail[-1]
        if failed:
            return False
        if message == 10001:
            continue
        if message == 10000:
            failed = True
            continue
        if message not in (20000, 20001, 20002):
            return False
        subtask = body.get('subtask')
        if subtask in _ENTRY_PLUGINS:
            continue
        task = str((body.get('details') or {}).get('task', '')).rsplit('@', 1)[-1]
        if settlements and not started and subtask == 'ProcessTask' and (
                task == 'ClickToStartPointAfterFailed' or (task in _BOUNDARIES and message == 20002)):
            continue
        if subtask != 'ProcessTask' or (task not in _ENTRY_TASKS and not (message == 20000 and not task)):
            return False
        if message == 20001 and task == 'Begin':
            begun = True
        if message == 20001 and task == 'StartExplore':
            if started:
                return False
            started = True
    return False
