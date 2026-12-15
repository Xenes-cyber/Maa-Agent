"""Device ownership, process execution, task records and cancellation."""

from ..errors import error_code

TERMINAL_EXECUTORS = ('completed', 'failed', 'cancelled', 'timed_out', 'error', 'stalled')


def record_task_exception(result, error):
    """Keep the native outcome when a later observation or account update fails."""
    if isinstance(error, InterruptedError):
        result.update(executor='cancelled', game_stopped=False)
        return
    if result['executor'] == 'running':
        result['executor'] = 'error'
    result['error'] = str(error)
    result.setdefault('error_code', error_code(error)[0])
