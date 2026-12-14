"""Compatibility import for maa_agent.battle.navigation."""
import sys
from .battle import navigation as _implementation

sys.modules[__name__] = _implementation
