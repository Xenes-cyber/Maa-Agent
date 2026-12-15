import os
import tomllib
from pathlib import Path
from unittest.mock import patch

from maa_agent.execution import ownership

from maa_agent import config
from tests.regression_helpers import CliTest


class ReconfigureTests(CliTest):
    def setUp(self):
        super().setUp()
        self.replace(config, 'ROOT', self.root)
        self.replace(ownership, 'LOCK_DIRECTORY', self.root / 'locks')
        self.stack.enter_context(patch.dict(os.environ, {
            key: '' for key in os.environ if key.startswith('MAA_')}))
        self.stack.enter_context(patch('maa_agent.operations.setup.running_paths',
                                       side_effect=AssertionError('Do not auto-discover replacements')))
        self.toml = self.root / 'config/agent.toml'
        self.profile = self.root / 'config/profiles/default.json'
        self.original = {'connection': {'address': '127.0.0.1:5555', 'preset': 'ADB', 'config': 'General'},
                         'instance_options': {'touch_mode': 'MaaTouch'}}
        self.save(self.profile, self.original)
        self.toml.write_text('config_dir = "config"\nprofile = "default"\n'
                             'client_type = "Bilibili" # keep me\nunknown = 123\n'
                             '[extra]\nclient_type = "nested"\n', encoding='utf-8-sig')
        self.before = (self.toml.read_bytes(), self.profile.read_bytes())

    def assert_unchanged(self):
        self.assertEqual((self.toml.read_bytes(), self.profile.read_bytes()), self.before)

    def test_change_only_explicit_fields_and_back_up_both_originals(self):
        adb = self.root / '雷电 ADB.exe'
        adb.touch()
        code, result = self.invoke('setup', '--reconfigure', '--address', 'emulator-5554', '--adb', adb)
        self.assertEqual(code, 0, result)
        self.assertFalse(result['game_input'])
        backup = Path(result['backup'])
        self.assertEqual((backup / 'agent.toml').read_bytes(), self.before[0])
        self.assertEqual((backup / 'profiles/default.json').read_bytes(), self.before[1])
        self.assertEqual(self.toml.read_bytes(), self.before[0])
        self.original['connection'].update(address='emulator-5554', adb_path=str(adb))
        self.assertEqual(config.read_json(self.profile), self.original)
        code, result = self.invoke('setup', '--reconfigure', '--client-type', 'YoStarJP')
        self.assertEqual(code, 0, result)
        text = self.toml.read_text(encoding='utf-8-sig')
        self.assertIn('# keep me', text)
        self.assertEqual(tomllib.loads(text)['extra']['client_type'], 'nested')
        self.assertEqual(tomllib.loads(text)['client_type'], 'YoStarJP')
        self.assertNotEqual(Path(result['backup']), backup)

    def test_new_desktop_bridge_does_not_modify_the_previous_installation(self):
        bridges = []
        for name in ('MAA', 'new MAA'):
            desktop = self.root / name
            (desktop / 'resource').mkdir(parents=True)
            (desktop / 'MaaCore.dll').touch()
            code, result = self.invoke('setup', '--reconfigure', '--maa-dir', desktop)
            self.assertEqual(code, 0, result)
            current = tomllib.loads(self.toml.read_text(encoding='utf-8-sig'))
            data = Path(current['data_dir'])
            self.assertEqual((data / 'lib').resolve(), desktop)
            self.assertEqual((data / 'resource').resolve(), desktop / 'resource')
            bridges.append(data)
        self.assertNotEqual(*bridges)
        code, result = self.invoke('setup', '--reconfigure', '--no-maa-dir')
        self.assertEqual(code, 0, result)
        self.assertNotIn('data_dir', tomllib.loads(self.toml.read_text(encoding='utf-8-sig')))
        self.assertEqual((bridges[0] / 'lib').resolve(), self.root / 'MAA')
        self.assertTrue((bridges[1] / 'lib/MaaCore.dll').is_file())

    def test_refuses_implicit_changes_foreign_profiles_and_active_control(self):
        for args in ((), ('--address', 'invalid address'), ('--adb', self.root / 'not-installed.exe')):
            code, _ = self.invoke('setup', '--reconfigure', *args)
            self.assertEqual(code, 5 if '--adb' in args else 2)
            self.assert_unchanged()
        with config.file_lock(ownership.LOCK_DIRECTORY / 'device.lock'):
            code, result = self.invoke('setup', '--reconfigure', '--address', 'emulator-5554')
            self.assertNotEqual(code, 0)
            self.assertIn('device_busy', result['error'])
            self.assert_unchanged()
        with patch.dict(os.environ, {'MAA_CONFIG_DIR': str(self.root / 'other')}):
            code, _ = self.invoke('setup', '--reconfigure', '--address', 'emulator-5554')
            self.assertNotEqual(code, 0)
            self.assert_unchanged()
        self.profile.with_suffix('.toml').touch()
        code, _ = self.invoke('setup', '--reconfigure', '--address', 'emulator-5554')
        self.assertNotEqual(code, 0)
        self.assert_unchanged()

    def test_second_replace_failure_restores_first_file_and_new_links(self):
        desktop = self.root / 'desktop'
        (desktop / 'resource').mkdir(parents=True)
        (desktop / 'MaaCore.dll').touch()
        original = Path.replace
        failed = []

        def fail_second(path, target):
            if target in (self.toml, self.profile):
                failed.append(target)
                if len(failed) == 2:
                    raise OSError('write denied')
            return original(path, target)

        with patch.object(Path, 'replace', fail_second):
            code, result = self.invoke('setup', '--reconfigure', '--address', 'new', '--maa-dir', desktop)
        self.assertNotEqual(code, 0)
        self.assertIn('write denied', result['error'])
        self.assert_unchanged()
        self.assertFalse(list((self.root / 'data').glob('maa-desktop*')))
        self.assertTrue((desktop / 'MaaCore.dll').is_file())
