"""Compatibility import for maa_agent.accounts.leveling."""
import sys
from .accounts import leveling as _implementation

sys.modules[__name__] = _implementation
