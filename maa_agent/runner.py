"""Compatibility import for maa_agent.execution.runner."""
import sys
from .execution import runner as _implementation

sys.modules[__name__] = _implementation
