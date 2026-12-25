"""Cancellation checks for explicit task and parent-task markers."""
from pathlib import Path


def requested(paths):
    return any(Path(path).exists() for path in paths)


def check_cancel(paths, *, preparing=False):
    from ..accounts.guard import assert_clear
    from . import leases
    if preparing:
        assert_clear(preparing=True)
    else:
        assert_clear()
    if requested(paths) or not leases.caller_alive(leases.foreground_caller()):
        raise InterruptedError('cancelled')
