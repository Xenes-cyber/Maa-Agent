"""Compatibility import for maa_agent.managed.recovery."""
import sys
from .managed import recovery as _implementation

sys.modules[__name__] = _implementation
