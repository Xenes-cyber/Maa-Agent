"""Compatibility import for maa_agent.artifacts.diagnostics."""
import sys
from .artifacts import diagnostics as _implementation

sys.modules[__name__] = _implementation
