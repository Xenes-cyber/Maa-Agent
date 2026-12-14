"""Compatibility import for maa_agent.operations.doctor."""
import sys
from .operations import doctor as _implementation

sys.modules[__name__] = _implementation
