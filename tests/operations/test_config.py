import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from maa_agent.config import Settings, read_json, restore_worker_paths, worker_fields


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.project_root = patch('maa_agent.config.ROOT', self.root)
        self.project_root.start()
        self.addCleanup(self.project_root.stop)
        self.config = self.root / 'App Data/maa/config'
        self.data = self.root / 'App Data/maa'
        self.profiles = self.config / 'profiles'
        self.profiles.mkdir(parents=True)
        # Tests discover files without launching either executable.
        self.cli = self.root / 'maa'
        self.adb = self.root / 'adb'
        self.cli.touch()
        self.adb.touch()
        self.environment = patch.dict(os.environ, {'MAA_AGENT_CLI': str(self.cli)}, clear=True)
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.process = patch('maa_agent.config.subprocess.run', side_effect=self.directory)
        self.process.start()
        self.addCleanup(self.process.stop)

    def directory(self, args, **kwargs):
        directories = {'config': self.config, 'data': self.data}
        return subprocess.CompletedProcess(args, 0, str(directories[args[-1]]) + '\n', '')

    def profile(self, connection=None, **extra):
        content = {'connection': connection if connection is not None else {
            'adb_path': str(self.adb), 'address': '127.0.0.1:16416'}, **extra}
        (self.profiles / 'default.json').write_text(json.dumps(content), encoding='utf-8')

    def test_json_accepts_bom_and_does_not_cache_mutable_records(self):
        path = self.root / '记录.json'
        path.write_text('{"state":"等待"}', encoding='utf-8-sig')
        self.assertEqual(read_json(str(path)), {'state': '等待'})
        path.write_text('[1, 2]', encoding='utf-8')
        self.assertEqual(read_json(path), [1, 2])
        path.write_text('{', encoding='utf-8')
        with self.assertRaises(json.JSONDecodeError):
            read_json(path)

    def test_worker_paths_round_trip_without_forcing_core_discovery(self):
        self.profile()
        settings = Settings.load()
        with patch('maa_agent.config.cli_directory', return_value=self.root / 'resource') as discover:
            lazy = worker_fields(settings, resolve_resources=False)
            self.assertIsNone(lazy['resources'])
            discover.assert_not_called()
            self.assertEqual(Settings(**restore_worker_paths(lazy)), settings)
            fields = worker_fields(settings)
            self.assertEqual(fields['resources'], str(self.root / 'resource'))
            self.assertEqual(worker_fields(settings, resolve_resources=False), fields)
            discover.assert_called_once()
        restored = Settings(**restore_worker_paths(fields))
        self.assertEqual(restored.resource_root(), self.root / 'resource')
        self.assertEqual(fields['cli'], str(self.cli))

    def test_discovers_directories_with_spaces(self):
        self.profile()
        settings = Settings.load()
        self.assertEqual(settings.config, self.config)
        self.assertEqual(settings.data, self.data)
        self.assertEqual(settings.device, '127.0.0.1:16416')

    def test_legacy_windows_device_field_is_supported(self):
        self.profile({'adb_path': str(self.adb), 'device': 'emulator-5554'})
        self.assertEqual(Settings.load().device, 'emulator-5554')

    def test_toml_profile_and_adb_on_path(self):
        (self.profiles / 'default.toml').write_text('[connection]\naddress="emulator-5554"\n', encoding='utf-8')
        with patch('maa_agent.config.shutil.which', side_effect=lambda value: str(self.adb) if value == 'adb' else None):
            self.assertEqual(Settings.load().adb, self.adb)

    def test_json_precedes_toml_like_maa_cli(self):
        self.profile()
        (self.profiles / 'default.toml').write_text('[connection]\naddress="wrong-device"\n', encoding='utf-8')
        self.assertEqual(Settings.load().device, '127.0.0.1:16416')

    def test_yaml_does_not_silently_fall_back_to_different_toml(self):
        (self.profiles / 'default.yaml').touch()
        (self.profiles / 'default.toml').touch()
        with self.assertRaisesRegex(ValueError, 'YAML profiles'):
            Settings.load()

    def test_agent_overrides_reach_the_executor(self):
        self.profile()
        with patch.dict(os.environ, {'MAA_AGENT_CONFIG_DIR': str(self.config),
                                     'MAA_AGENT_DATA_DIR': str(self.data), 'UNRELATED': 'kept'}):
            settings = Settings.load()
            self.assertEqual(settings.cli_environment()['MAA_CONFIG_DIR'], str(self.config))
            self.assertEqual(settings.cli_environment()['MAA_DATA_DIR'], str(self.data))
            self.assertEqual(settings.cli_environment()['UNRELATED'], 'kept')

    def test_custom_data_and_cli_logs_use_the_same_directory_unless_state_is_explicit(self):
        self.profile()
        custom = self.root / '手动配置/MAA Data'
        source = self.root / 'config/agent.toml'
        source.parent.mkdir()
        for option in ('data_dir', 'MAA_AGENT_DATA_DIR', 'MAA_DATA_DIR'):
            with self.subTest(option=option), patch.dict(os.environ):
                if option == 'data_dir':
                    source.write_text('data_dir = "手动配置/MAA Data"', encoding='utf8')
                else:
                    source.unlink(missing_ok=True)
                    os.environ[option] = str(custom)
                settings = Settings.load()
                env = settings.cli_environment()
                self.assertEqual(env['MAA_DATA_DIR'], str(custom))
                self.assertEqual(env.get('MAA_STATE_DIR'), str(custom))
                self.assertNotIn('MAA_STATE_DIR', os.environ)
                separate = str(self.root / 'logs')
                os.environ['MAA_STATE_DIR'] = separate
                self.assertEqual(settings.cli_environment()['MAA_STATE_DIR'], separate)

    def test_native_maa_overrides_are_honored(self):
        self.profile()
        with patch.dict(os.environ, {'MAA_CONFIG_DIR': str(self.config), 'MAA_DATA_DIR': str(self.data)}):
            self.assertEqual(Settings.load().config, self.config)
            self.assertEqual(Settings.load().data, self.data)

    def test_missing_profile_has_actionable_error(self):
        with self.assertRaisesRegex(ValueError, 'MAA profile not found'):
            Settings.load()

    def test_missing_cli_is_reported_before_configuration(self):
        with patch.dict(os.environ, {'MAA_AGENT_CLI': str(self.root / 'missing')}):
            with self.assertRaisesRegex(ValueError, 'MAA CLI not found'):
                Settings.load()

    def test_missing_adb_is_rejected(self):
        self.profile({'adb_path': str(self.root / 'missing'), 'address': 'emulator-5554'})
        with self.assertRaisesRegex(ValueError, 'ADB not found'):
            Settings.load()

    def test_ambiguous_device_is_not_automatically_selected(self):
        self.profile({'adb_path': str(self.adb)})
        with self.assertRaisesRegex(ValueError, 'connection.address explicitly'):
            Settings.load()

    def test_non_adb_preset_is_rejected_before_adb_connection(self):
        self.profile({'preset': 'Other', 'address': '127.0.0.1:1717'})
        with self.assertRaisesRegex(ValueError, 'requires an ADB profile'):
            Settings.load()

    def test_unknown_profile_version_is_rejected(self):
        self.profile(version=2)
        with self.assertRaisesRegex(ValueError, 'Unsupported profile version'):
            Settings.load()

    def test_profile_cannot_escape_directory(self):
        for profile in ('../other', '..\\other', '.', '..', ''):
            with self.subTest(profile=profile), patch.dict(os.environ, {'MAA_AGENT_PROFILE': profile}):
                with self.assertRaisesRegex(ValueError, 'profile name'):
                    Settings.load()

    def test_project_settings_are_local_to_the_selected_root(self):
        self.profile()
        local = self.root / 'config'
        local.mkdir()
        (local / 'agent.toml').write_text("profile='desktop'\nconfig_dir='" + str(self.config) + "'\n", encoding='utf-8')
        (self.profiles / 'desktop.json').write_text((self.profiles / 'default.json').read_text(), encoding='utf-8')
        self.assertEqual(Settings.load().profile, 'desktop')
        with patch.dict(os.environ, {'MAA_AGENT_PROFILE': 'default'}):
            self.assertEqual(Settings.load().profile, 'default')
