"""Cancellation checks for explicit task and parent-task markers."""
from pathlib import Path


def requested(paths):
    return any(Path(path).exists() for path in paths)


def check_cancel(paths):
    from ..accounts.guard import assert_clear
    assert_clear()
    if requested(paths):
        raise InterruptedError('cancelled')
