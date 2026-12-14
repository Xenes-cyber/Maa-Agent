"""Compatibility import for maa_agent.managed.roguelike_safety."""
import sys
from .managed import roguelike_safety as _implementation

sys.modules[__name__] = _implementation
