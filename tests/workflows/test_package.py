"""Exercise the checkout and both installation modes with the same assertions."""
import os
import runpy
import sysconfig
import tempfile
import tomllib
import unittest
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from maa_agent import cli, config


class PackageTests(unittest.TestCase):
    def test_checkout_and_wheel_use_separate_writable_roots(self):
        source = Path(__file__).resolve().parents[2]
        paths = (config.ROOT, config.DATA, config.RUNTIME, config.RUNS)
        if 'MAA_AGENT_ROOT' in os.environ:
            self.assertEqual(config.ROOT, Path(os.environ['MAA_AGENT_ROOT']).expanduser().resolve())
        elif Path(config.__file__).resolve().parent == source / 'app':
            self.assertEqual(config.ROOT, source)
        else:
            self.assertEqual(config.ROOT.name, 'Maa-Agent')
            for path in paths:
                self.assertFalse(path.is_relative_to(Path(sysconfig.get_path('purelib')).resolve()), path)

    def test_install_root_resolution_creates_nothing_and_child_uses_absolute_root(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp).resolve()
            wheel = folder / 'env/Lib/site-packages/maa_agent'
            user = folder / 'user'
            with patch.dict(os.environ, {'LOCALAPPDATA': str(user), 'XDG_DATA_HOME': str(user)}, clear=True):
                self.assertEqual(config.project_root(wheel), user / 'Maa-Agent')
                self.assertFalse(user.exists())
                chosen = folder / 'user choice'
                os.environ['MAA_AGENT_ROOT'] = str(chosen)
                self.assertEqual(config.project_root(wheel), chosen)
                with patch.object(config, 'ROOT', chosen):
                    self.assertEqual(config.child_environment()['MAA_AGENT_ROOT'], str(chosen))
                    self.assertEqual(Path(config.worker_directory()), chosen)
                    self.assertTrue(chosen.is_dir())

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
