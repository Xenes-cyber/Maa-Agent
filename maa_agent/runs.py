"""Compatibility import for maa_agent.execution.runs."""
import sys
from .execution import runs as _implementation

sys.modules[__name__] = _implementation
