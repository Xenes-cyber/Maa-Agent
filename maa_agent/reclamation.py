"""Compatibility import for maa_agent.managed.reclamation."""
import sys
from .managed import reclamation as _implementation

sys.modules[__name__] = _implementation
