"""Expose the checkout as the same package that setuptools installs."""
from pathlib import Path
from runpy import run_module, run_path

# Match the three source roots in pyproject.toml when running without installation.
_root = Path(__file__).resolve().parent
__path__ = [str(_root / folder) for folder in ('app', 'game', 'engine')]

if __name__ == '__main__':
    run_module('maa_agent.__main__', run_name='__main__', alter_sys=True)
else:
    __version__ = run_path(str(_root / 'app/__init__.py'))['__version__']
