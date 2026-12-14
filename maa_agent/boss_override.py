"""Compatibility import for maa_agent.managed.boss_override."""
import sys
from .managed import boss_override as _implementation

sys.modules[__name__] = _implementation
