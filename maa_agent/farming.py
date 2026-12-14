"""Compatibility import for maa_agent.battle.farming."""
import sys
from .battle import farming as _implementation

sys.modules[__name__] = _implementation
