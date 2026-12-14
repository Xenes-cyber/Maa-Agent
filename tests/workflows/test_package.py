"""Exercise the checkout and both installation modes with the same assertions."""
from importlib.util import find_spec
from pathlib import Path
import runpy
import tomllib
import unittest
from unittest.mock import patch

from maa_agent import cli


class PackageTests(unittest.TestCase):
    def test_all_runtime_modules_resolve_to_current_sources(self):
        root = Path(__file__).resolve().parents[2]
        project = tomllib.loads((root / 'pyproject.toml').read_text(encoding='utf-8'))
        packages = project['tool']['setuptools']['package-dir']
        for package, folder in packages.items():
            source = root / folder
            self.assertTrue((source / '__init__.py').is_file(), source)
            for file in source.rglob('*.py'):
                if file.name == '__init__.py':
                    continue
                relative = file.relative_to(source).with_suffix('')
                name = '.'.join((package, *relative.parts))
                with self.subTest(module=name):
                    spec = find_spec(name)
                    self.assertIsNotNone(spec)
                    self.assertEqual(Path(spec.origin).read_text(encoding='utf-8'), file.read_text(encoding='utf-8'))

    def test_daemon_bootstrap_calls_the_same_cli_once(self):
        with patch.object(cli, 'main') as main:
            runpy.run_module('maa_agent', run_name='__main__')
        main.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
