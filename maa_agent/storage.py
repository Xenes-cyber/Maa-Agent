"""Compatibility import for maa_agent.artifacts.retention."""
import sys
from .artifacts import retention as _implementation

sys.modules[__name__] = _implementation
