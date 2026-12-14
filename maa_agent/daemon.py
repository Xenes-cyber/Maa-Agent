"""Compatibility import for maa_agent.managed.daemon."""
import sys
from .managed import daemon as _implementation

sys.modules[__name__] = _implementation
