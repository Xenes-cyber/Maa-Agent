"""Compatibility import for maa_agent.accounts.roster."""
import sys
from .accounts import roster as _implementation

if __name__ == '__main__':
    _implementation.main()
else:
    sys.modules[__name__] = _implementation
