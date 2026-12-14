"""Compatibility import for maa_agent.device.ui_worker."""
import sys
from .device import ui_worker as _implementation

sys.modules[__name__] = _implementation
