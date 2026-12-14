"""Compatibility import for maa_agent.battle.copilot."""
import sys
from .battle import copilot as _implementation

sys.modules[__name__] = _implementation
