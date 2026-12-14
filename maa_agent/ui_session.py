"""Compatibility import for maa_agent.device.ui_session."""
import sys
from .device import ui_session as _implementation

sys.modules[__name__] = _implementation
