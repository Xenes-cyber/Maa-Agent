"""Compatibility import for maa_agent.accounts.guard."""
import sys
from .accounts import guard as _implementation

sys.modules[__name__] = _implementation
