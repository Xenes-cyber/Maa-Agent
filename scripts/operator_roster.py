"""Compatibility entry point for roster commands."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from maa_agent import roster as _roster

__all__ = [name for name in vars(_roster) if not name.startswith('_')] + ['sys']


def __getattr__(name):
    if name in __all__:
        return getattr(_roster, name)
    raise AttributeError(f'{__name__} has no attribute {name}')


def __dir__():
    return sorted(set(globals()) | set(__all__))

if __name__ == "__main__":
    _roster.main()
