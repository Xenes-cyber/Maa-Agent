"""Compatibility import for maa_agent.accounts.daily."""
import sys
from .accounts import daily as _implementation

sys.modules[__name__] = _implementation
