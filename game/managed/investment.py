"""Evidence rules for supervised native investment phases."""

# Field runs lost the investment entry after repeated shop visits in one Core process.
# Bound new explorations per worker, not successful investments or the task-wide budget.
PHANTOM_BATCH_SIZE = 10

_ENTRY_TASKS = {'Begin', 'ChooseDifficulty', 'ChooseDifficultyEnter', 'ChooseDifficultyConfirm',
                'StartExplore', 'StartExplore-EnterCheck'}
_ENTRY_PLUGINS = {'RoguelikeResetTask', 'RoguelikeDifficultySelectionTask'}


def interrupted_at_entry(execution):
    """Permit a sync check only for a complete trace confined to initial entry."""
    events = execution.get('events')
    if (execution.get('executor') != 'failed' or execution.get('error') or execution.get('mode_completion')
            or execution.get('roguelike_settlements') or execution.get('at_exploration_boundary')
            or execution.get('events_truncated') is not False or execution.get('log_capture_complete') is not True
            or not events or execution.get('event_count') != len(events)):
        return False
    begun = failed = False
    for event in events:
        message, body = event.get('message'), event.get('body', {})
        if message == 2 and body.get('what') in ('EmulatorFPS', 'ScreencapCost'):
            continue
        if body.get('taskchain') != 'Roguelike' or body.get('what'):
            return False
        if message in (10001, 3):
            continue
        if message == 10000:
            failed = True
            continue
        if message not in (20000, 20001, 20002):
            return False
        subtask = body.get('subtask')
        if subtask in _ENTRY_PLUGINS:
            continue
        task = (body.get('details') or {}).get('task', '').rsplit('@', 1)[-1]
        if subtask != 'ProcessTask' or (task not in _ENTRY_TASKS and not (message == 20000 and not task)):
            return False
        if message == 20001 and task == 'Begin':
            begun = True
    return begun and failed
