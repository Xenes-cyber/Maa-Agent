"""Compatibility import for maa_agent.battle.intel."""
import sys
from .battle import intel as _implementation

sys.modules[__name__] = _implementation
