"""Compatibility import for maa_agent.accounts.currency."""
import sys
from .accounts import currency as _implementation

sys.modules[__name__] = _implementation
