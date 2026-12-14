"""Compatibility import for maa_agent.execution.logio."""
import sys
from .execution import logio as _implementation

sys.modules[__name__] = _implementation
