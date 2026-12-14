"""Compatibility import for maa_agent.device.vision."""
import sys
from .device import vision as _implementation

sys.modules[__name__] = _implementation
