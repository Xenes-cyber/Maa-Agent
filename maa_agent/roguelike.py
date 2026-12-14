"""Compatibility import for maa_agent.managed.roguelike."""
import sys
from .managed import roguelike as _implementation

sys.modules[__name__] = _implementation
