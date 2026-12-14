"""Compatibility import for maa_agent.device.labels."""
import sys
from .device import labels as _implementation

sys.modules[__name__] = _implementation
