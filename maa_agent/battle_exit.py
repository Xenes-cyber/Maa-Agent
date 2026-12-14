"""Compatibility import for maa_agent.battle.battle_exit."""
import sys
from .battle import battle_exit as _implementation

sys.modules[__name__] = _implementation
