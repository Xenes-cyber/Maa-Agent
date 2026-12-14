"""Expose the checkout as the same package that setuptools installs."""
from pathlib import Path

from app import __version__ as __version__

# Core modules live in app/ and the domain packages are its siblings.
_root = Path(__file__).resolve().parent
__path__ = [str(_root / 'app'), str(_root)]

if __name__ == '__main__':
    from runpy import run_module

    run_module('maa_agent.__main__', run_name='__main__', alter_sys=True)
