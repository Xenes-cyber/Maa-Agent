"""Compatibility import for maa_agent.battle.workflow."""
import sys
from .battle import workflow as _implementation

sys.modules[__name__] = _implementation
