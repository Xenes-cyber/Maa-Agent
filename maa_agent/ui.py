"""Compatibility import for maa_agent.device.ui."""
import sys
from .device import ui as _implementation

sys.modules[__name__] = _implementation
