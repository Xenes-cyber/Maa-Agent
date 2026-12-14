"""Compatibility import for maa_agent.battle.formation."""
import sys
from .battle import formation as _implementation

sys.modules[__name__] = _implementation
