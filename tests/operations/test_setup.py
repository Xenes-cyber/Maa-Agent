import json
import os
import tomllib
from unittest.mock import patch

from maa_agent.config import local_options as real_options

from maa_agent import config
from tests.regression_helpers import CliTest


class SetupTests(CliTest):
    def setUp(self):
        super().setUp()
        self.replace(config, 'ROOT', self.root)
        self.stack.enter_context(patch.dict(os.environ, {
            key: '' for key in os.environ if key.startswith('MAA_')}))
        self.desktop = self.root / '桌面 MAA'
        self.emulator = self.root / 'MuMuPlayer/shell'
        self.cli = self.root / 'cli/maa.exe'
        self.adb = self.emulator / 'adb.exe'
        for path in (self.adb, self.cli, self.desktop / 'MaaCore.dll',
                     self.desktop / 'resource/Arknights-Tile-Pos/overview.json',
                     self.emulator / 'MuMuManager.exe', self.emulator / 'MuMuPlayer.exe', self.desktop / 'MAA.exe'):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        self.instances = {'0': {'adb_host_ip': '127.0.0.1', 'adb_port': 16416, 'is_android_started': True},
                          '1': {'adb_port': 16688, 'is_android_started': False}}
        self.paths = [self.adb, self.emulator / 'MuMuPlayer.exe', self.desktop / 'MAA.exe']
        self.stack.enter_context(patch('maa_agent.operations.setup.running_paths', return_value=self.paths))
        self.stack.enter_context(patch('maa_agent.operations.setup.installed_roots', return_value=[]))
        self.stack.enter_context(patch('shutil.which', return_value=None))
        self.call = self.stack.enter_context(patch('maa_agent.operations.setup.query', side_effect=self.query))
        self.toml = self.root / 'config/agent.toml'
        self.profile = self.root / 'config/profiles/default.json'

    def query(self, tool, *args):
        if tool == self.adb and args == ('devices',):
            return 'List of devices attached\n127.0.0.1:16416\tdevice\n127.0.0.1:7555\toffline\n'
        if tool == self.emulator / 'MuMuManager.exe' and args == ('info', '-v', 'all'):
            return json.dumps(self.instances)
        raise AssertionError((tool, args))

    def test_detect_finds_running_mumu_and_desktop_but_never_treats_gui_as_cli(self):
        status, result = self.invoke('setup', '--detect')
        self.assertEqual(status, 0, result)
        self.assertEqual(result['selected']['address'], '127.0.0.1:16416')
        self.assertEqual(result['selected']['adb'], str(self.adb))
        self.assertEqual(result['selected']['desktop'], str(self.desktop))
        self.assertIsNone(result['selected']['cli'])
        self.assertIn('cli', result['missing'])
        self.assertFalse(self.toml.exists())
        self.assertFalse(self.profile.exists())
        self.assertEqual(result['written'], [])

    def test_fresh_configuration_round_trips_with_absolute_paths_and_address(self):
        status, result = self.invoke('setup', '--write', '--cli', self.cli, '--client-type', 'Bilibili')
        self.assertEqual(status, 0, result)
        self.assertEqual(set(result['written']), {str(self.toml), str(self.profile)})
        settings = tomllib.loads(self.toml.read_text('utf8'))
        self.assertEqual(settings['client_type'], 'Bilibili')
        self.assertEqual(settings['core_dir'], str(self.desktop))
        self.assertEqual(settings['resource_dir'], str(self.desktop / 'resource'))
        connection = config.read_json(self.profile)['connection']
        self.assertNotIn('device', connection)
        self.assertEqual(connection['address'], '127.0.0.1:16416')
        self.assertEqual(connection['adb_path'], str(self.adb))
        self.assertEqual(settings['cli'], str(self.cli))
        with patch.object(config, 'local_options', real_options), \
                patch.object(config, 'cli_directory', return_value=self.root / 'data'), \
                patch.dict(os.environ, {k: v for k, v in os.environ.items() if not k.startswith('MAA_')}, clear=True):
            loaded = config.Settings.load()
            self.assertEqual(loaded.device, connection['address'])
            self.assertEqual(loaded.adb, self.adb)
            self.assertEqual(loaded.resource_root(), self.desktop / 'resource')
            self.assertEqual(loaded.cli, self.cli)

    def test_multiple_running_instances_require_selection_before_any_write(self):
        self.instances['2'] = {'adb_host_ip': '127.0.0.1', 'adb_port': 16999}
        status, result = self.invoke('setup', '--write', '--cli', self.cli)
        self.assertNotEqual(status, 0)
        self.assertEqual(result['candidates']['address'], ['127.0.0.1:16416', '127.0.0.1:16999'])
        self.assertFalse(self.toml.exists())
        self.assertFalse(self.profile.exists())
        status, result = self.invoke('setup', '--write', '--cli', self.cli, '--address', '127.0.0.1:16999')
        self.assertEqual(status, 0, result)
        self.assertEqual(config.read_json(self.profile)['connection']['address'], '127.0.0.1:16999')

    def test_existing_profile_in_a_different_format_blocks_both_writes(self):
        old = self.profile.with_suffix('.toml')
        old.parent.mkdir(parents=True)
        old.write_text('# mine', encoding='utf8')
        status, result = self.invoke('setup', '--write', '--cli', self.cli)
        self.assertNotEqual(status, 0)
        self.assertIn(str(old), result['existing'])
        self.assertFalse(self.toml.exists())
        self.assertFalse(self.profile.exists())
        self.assertEqual(old.read_text('utf8'), '# mine')

    def test_offline_or_unauthorized_device_is_never_auto_selected(self):
        self.instances.clear()
        self.call.side_effect = lambda tool, *args: ('{}' if args[0] == 'info' else
                                                     'List of devices attached\nserial\tunauthorized\n')
        status, result = self.invoke('setup', '--write', '--cli', self.cli)
        self.assertNotEqual(status, 0)
        self.assertIn('address', result['missing'])
        self.assertFalse(self.profile.exists())

    def test_detect_and_write_do_not_mix_or_change_existing_local_settings(self):
        status, _ = self.invoke('setup', '--detect', '--write', '--cli', self.cli)
        self.assertEqual(status, 2)
        self.assertFalse(self.profile.exists())
        self.toml.parent.mkdir(parents=True)
        self.toml.write_text('# keep me', encoding='utf8')
        status, result = self.invoke('setup', '--write', '--cli', self.cli)
        self.assertEqual(status, 2, result)
        self.assertFalse(self.profile.exists())
        self.assertEqual(self.toml.read_text(encoding='utf8'), '# keep me')

    def test_policy_uses_the_project_venv_in_both_harnesses_without_blurring_prompts(self):
        root = self.root / '空 格'
        self.replace(config, 'ROOT', root)
        out = self.root / 'policy'
        status, result = self.invoke('policy', 'export', '--output', out)
        self.assertEqual(status, 0, result)
        python = str(root / '.venv/Scripts/python.exe')
        lines = (out / '.codex/rules/maa-agent.rules').read_text(encoding='utf8').splitlines()
        for command, decision in (('observe', 'allow'), ('setup', 'prompt')):
            pattern = json.dumps([python, '-m', 'maa_agent', command])
            self.assertIn(f'prefix_rule(pattern={pattern}, decision="{decision}")', lines)
        permissions = config.read_json(out / '.claude/settings.json')['permissions']
        self.assertTrue(any(python in row and 'setup' in row for row in permissions['ask']))
        self.assertFalse(any(' setup' in row for row in permissions['allow']))
