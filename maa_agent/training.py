"""Compatibility import for maa_agent.accounts.training."""
import sys
from .accounts import training as _implementation

sys.modules[__name__] = _implementation
