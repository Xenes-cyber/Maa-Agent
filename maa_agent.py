"""Expose the checkout as the same package that setuptools installs."""
from pathlib import Path

from app import __version__ as __version__

# Match the three source roots in pyproject.toml when running without installation.
_root = Path(__file__).resolve().parent
__path__ = [str(_root / folder) for folder in ('app', 'game', 'engine')]

if __name__ == '__main__':
    from runpy import run_module

    run_module('maa_agent.__main__', run_name='__main__', alter_sys=True)
