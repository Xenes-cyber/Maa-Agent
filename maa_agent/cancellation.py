"""Compatibility import for maa_agent.execution.cancellation."""
import sys
from .execution import cancellation as _implementation

sys.modules[__name__] = _implementation
