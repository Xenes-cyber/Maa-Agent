"""Compatibility import for maa_agent.operations.policy."""
import sys
from .operations import policy as _implementation

sys.modules[__name__] = _implementation
