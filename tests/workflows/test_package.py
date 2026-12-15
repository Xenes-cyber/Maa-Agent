"""Exercise the checkout and both installation modes with the same assertions."""
import json
import os
import runpy
import subprocess
import sys
import sysconfig
import tempfile
import tomllib
import unittest
from importlib.metadata import version
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from maa_agent import __version__, cli, config


class PackageTests(unittest.TestCase):
    def test_version_matches_changelog_and_isolated_install(self):
        root = Path(__file__).resolve().parents[2]
        notes = (root / 'docs/CHANGELOG.md').read_text(encoding='utf-8').splitlines()
        self.assertEqual(next((line for line in notes if line.startswith('## v')), None), f'## v{__version__}')
        if sys.flags.isolated:
            self.assertEqual(version('maa-agent'), __version__)

    def test_checkout_ignores_unrelated_app_packages_and_keeps_their_namespace_free(self):
        source = Path(__file__).resolve().parents[2]
        code = """
import sys
from types import ModuleType
sys.path.insert(0, sys.argv[1])
other = ModuleType('app')
other.__version__ = 'unrelated'
sys.modules['app'] = other
import maa_agent
assert sys.modules['app'] is other
assert maa_agent.__version__ != 'unrelated'
del sys.modules['app'], sys.modules['maa_agent']
import maa_agent
assert 'app' not in sys.modules
"""
        result = subprocess.run([sys.executable, '-I', '-B', '-c', code, str(source)], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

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

    def test_skill_installer_uses_this_interpreter_and_all_packaged_resources(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp).resolve()
            root = folder / '工作目录'
            destination = folder / 'custom skills'
            with patch.object(config, 'ROOT', root), patch.object(sys, 'argv', [
                    'maa-agent', 'install-skills', '--target', str(destination)]):
                from contextlib import redirect_stdout
                from io import StringIO
                with redirect_stdout(StringIO()) as output:
                    cli.main()
            result = json.loads(output.getvalue())
            self.assertEqual(len(result['installed']), 5)
            for installed in result['installed']:
                where = Path(installed)
                self.assertTrue((where / 'SKILL.md').read_text('utf8').startswith('---'))
                info = json.loads((where / 'project.json').read_text('utf8'))
                self.assertEqual(Path(info['project_root']), root)
                self.assertEqual(Path(info['python_executable']), Path(sys.executable).absolute())
                for name in ('reclamation-ra1', 'sync-account', 'scan-operators'):
                    path = Path(info['tasks_root']) / f'{name}.json'
                    self.assertIn('tasks', json.loads(path.read_text('utf8')))

    def test_daemon_bootstrap_calls_the_same_cli_once(self):
        with patch.object(cli, 'main') as main:
            runpy.run_module('maa_agent', run_name='__main__')
        main.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
