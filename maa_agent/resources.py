"""Compatibility import for maa_agent.operations.resources."""
import sys
from .operations import resources as _implementation

sys.modules[__name__] = _implementation
