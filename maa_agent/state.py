"""Compatibility import for maa_agent.device.state."""
import sys
from .device import state as _implementation

sys.modules[__name__] = _implementation
