"""Compatibility import for maa_agent.managed.progress."""
import sys
from .managed import progress as _implementation

sys.modules[__name__] = _implementation
