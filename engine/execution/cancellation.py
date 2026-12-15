"""Cancellation checks for explicit task and parent-task markers."""
from pathlib import Path


def requested(paths):
    return any(Path(path).exists() for path in paths)


def check_cancel(paths, *, preparing=False):
    from ..accounts.guard import assert_clear
    if preparing:
        assert_clear(preparing=True)
    else:
        assert_clear()
    if requested(paths):
        raise InterruptedError('cancelled')
