"""Compatibility import for maa_agent.execution.core."""
import sys
from .execution import core as _implementation

sys.modules[__name__] = _implementation
