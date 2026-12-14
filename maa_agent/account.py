"""Compatibility import for maa_agent.accounts.account."""
import sys
from .accounts import account as _implementation

sys.modules[__name__] = _implementation
