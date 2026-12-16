import hashlib
import json
import os
import subprocess
import tomllib
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from maa_agent.config import local_options as real_options
from maa_agent.operations.setup import running_paths as _discover_processes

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
        self.bridge = self.root / 'data/maa-desktop'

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
        self.assertFalse(self.bridge.exists())

    def test_setup_process_inventory_is_one_query_including_alternative_players(self):
        with patch('subprocess.run', return_value=subprocess.CompletedProcess([], 0, '[]')) as call:
            # Exercise the actual discovery implementation instead of the fixture list.
            self.assertEqual(_discover_processes(), [])
        call.assert_called_once()
        script = call.call_args.args[0][-1]
        for exe in ('HD-Adb.exe', 'dnplayer.exe', 'adb.exe', 'MuMuPlayer.exe'):
            self.assertIn(exe, script)

    def test_blue_stacks_reads_enabled_instance_ports_without_starting_adb(self):
        folder = self.root / 'BlueStacks_nxt'
        folder.mkdir()
        self.paths[:] = [folder / 'HD-Player.exe']
        adb = folder / 'HD-Adb.exe'
        adb.touch()
        conf = folder / 'bluestacks.conf'
        with patch.dict(os.environ, {'PROGRAMDATA': str(self.root)}):
            conf.write_text('bst.enable_adb_access="1"\n'
                            'bst.instance.Pie64.adb_port="5555"\n'
                            'bst.instance.Pie64.status.adb_port="5587"\n'
                            'bst.instance.Other.status.adb_port="68888"\n')
            _, result = self.invoke('setup', '--detect', '--cli', self.cli)
            self.assertEqual(result['selected']['adb'], str(adb))
            self.assertEqual(result['selected']['address'], '127.0.0.1:5587')
            self.assertTrue(result['warnings'])
            conf.write_text('bst.enable_adb_access="0"\nbst.instance.Pie64.status.adb_port="5555"\n')
            _, result = self.invoke('setup', '--detect')
            self.assertIn('address', result['missing'])
            self.call.assert_not_called()

    def test_ldplayer_uses_only_explicit_local_adb_forwarding_and_reports_ambiguity(self):
        folder = self.root / 'LDPlayer9'
        inst = folder / 'vms/leidian0'
        inst.mkdir(parents=True)
        self.paths[:] = [folder / 'dnplayer.exe']
        adb = folder / 'adb.exe'
        adb.touch()
        vbox = inst / 'leidian.vbox'
        vbox.write_text('<Machine xmlns="urn:Test"><NAT>'
                        '<Forwarding proto="1" hostip="127.0.0.1" hostport="5597" guestport="5555"/>'
                        '<Forwarding proto="1" hostip="192.168.1.1" hostport="7777" guestport="5555"/>'
                        '<Forwarding proto="2" hostport="8888" guestport="5555"/>'
                        '</NAT></Machine>')
        _, result = self.invoke('setup', '--detect', '--cli', self.cli)
        self.assertEqual(result['selected']['adb'], str(adb))
        self.assertEqual(result['selected']['address'], '127.0.0.1:5597')
        other = folder / 'vms/leidian1'
        other.mkdir()
        (other / 'leidian.vbox').write_text(vbox.read_text().replace('5597', '5569'))
        _, result = self.invoke('setup', '--detect', '--cli', self.cli)
        self.assertIn('address', result['ambiguous'])
        self.assertFalse(result['can_write'])
        self.paths.append(adb)
        self.call.side_effect = lambda *_: 'emulator-5554\tdevice\n127.0.0.1:5569\toffline\n'
        _, result = self.invoke('setup', '--detect')
        self.assertEqual(result['selected']['address'], 'emulator-5554')

    def test_pinned_cli_archive_is_verified_before_install_and_never_overwrites(self):
        archive = self.root / 'CLI 安装包.zip'
        with ZipFile(archive, 'w') as out:
            out.writestr('maa.exe', b'test exe')
            out.writestr('licenses.md', b'license')
        command = ('setup', '--install-cli', '--cli-archive', archive)
        with patch('subprocess.run', side_effect=AssertionError('No executable should be started')):
            code, result = self.invoke(*command)
            self.assertIn('SHA-256', result.get('error', ''))
            self.assertFalse((self.root / 'data').exists())
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            with patch('maa_agent.operations.cli_install.ARCHIVE_SHA256', digest):
                code, result = self.invoke(*command)
                self.assertEqual(code, 0, result)
                exe = Path(result['cli'])
                self.assertEqual(exe.read_bytes(), b'test exe')
                self.assertEqual((exe.parent / 'licenses.md').read_bytes(), b'license')
                self.assertFalse(self.toml.exists())
                exe.write_bytes(b'protected')
                self.assertNotEqual(self.invoke(*command)[0], 0)
                self.assertEqual(exe.read_bytes(), b'protected')
        self.assertEqual(self.invoke('setup', '--detect')[1]['selected']['cli'], str(exe))
        self.assertEqual(self.invoke('setup', '--cli-archive', archive)[0], 2)

    def test_doctor_previews_override_size_without_reading_the_screen(self):
        def adb(args, **kwargs):
            if args[-1] == 'get-state':
                return subprocess.CompletedProcess(args, 0, 'device', '')
            if args[0] == str(self.settings.adb):
                self.assertEqual(args[1:], ['-s', self.settings.device, 'shell', 'wm', 'size'])
                return subprocess.CompletedProcess(args, 0, size, '')
            return subprocess.CompletedProcess(args, 0, '', '')

        with patch.object(config.Settings, 'load', return_value=self.settings), \
                patch('subprocess.run', side_effect=adb):
            for size, status, width in (
                    ('Physical size: 1920x1080', 'passed', 1920),
                    ('Physical size: 1280x720\nOverride size: 1280x800', 'warning', 1280),
                    ('Physical size: 720x1280', 'passed', 720),
                    ('Physical size: 1600x900\nOverride size: 1080x1920', 'passed', 1080),
                    ('Physical size: 900x1440', 'warning', 900),
                    ('Physical size: 0x0', 'warning', 0),
                    ('wm size unavailable', 'warning', None)):
                with self.subTest(size=size):
                    _, result = self.invoke('doctor')
                    checks = {row['name']: row for row in result['checks']}
                    self.assertNotIn('observation', checks)
                    resolution = checks['resolution']
                    self.assertTrue(resolution['ok'])
                    self.assertEqual(resolution['status'], status)
                    self.assertEqual(resolution['detail'].get('width'), width)
                    if width is not None:
                        self.assertEqual(resolution['detail']['aspect_16_9'], status == 'passed')
                    if width == 720:
                        self.assertEqual(resolution['detail']['source'], 'physical')
                        self.assertFalse(resolution['detail']['landscape_16_9'])
                        self.assertNotIn('fix', resolution)

    def test_setup_accepts_all_clients_supported_by_startup(self):
        for client in ('Official', 'Bilibili', 'YoStarEN', 'YoStarJP', 'YoStarKR', 'txwy'):
            with self.subTest(client=client):
                status, result = self.invoke('setup', '--write', '--cli', self.cli, '--no-maa-dir',
                                             '--client-type', client)
                self.assertEqual(status, 0, result)
                saved = tomllib.loads(self.toml.read_text(encoding='utf8'))
                self.assertEqual(config.startup_client(saved['client_type']), client)
                self.profile.unlink()
                self.toml.unlink()

    def test_gui_first_on_path_does_not_hide_a_separate_cli_installation(self):
        self.paths.remove(self.desktop / 'MAA.exe')
        gui = str(self.desktop / 'MAA.exe')
        with patch('shutil.which', side_effect=lambda command: gui if command == 'maa' else None), \
                patch('maa_agent.operations.setup.installed_roots', return_value=[self.cli.parent]):
            status, result = self.invoke('setup', '--detect')
            self.assertEqual(status, 0, result)
            self.assertEqual(result['selected']['cli'], str(self.cli))
            self.assertEqual(result['selected']['desktop'], str(self.desktop))
            self.assertTrue(result['can_write'])
            _, result = self.invoke('setup', '--detect', '--cli', gui)
            self.assertIn('cli', result['missing'])

    def test_detect_and_write_both_reject_a_circular_desktop_link(self):
        root = self.desktop / 'nested'
        self.replace(config, 'ROOT', root)
        for action, status in (('--detect', 0), ('--write', 2)):
            code, result = self.invoke('setup', action, '--cli', self.cli)
            self.assertEqual(code, status, result)
            self.assertFalse(result['can_write'])
            self.assertIn('--no-maa-dir', ' '.join(result['warnings']))
            self.assertFalse(root.exists())

    def test_explicit_cli_cannot_silently_lose_to_an_environment_override(self):
        other = self.root / 'other-cli.exe'
        other.touch()
        with patch.dict(os.environ, {'MAA_AGENT_CLI': str(other)}):
            status, result = self.invoke('setup', '--write', '--cli', self.cli, '--no-maa-dir')
            self.assertEqual(status, 2, result)
            self.assertIn('MAA_AGENT_CLI', result['overrides'])
            self.assertFalse(self.toml.exists())
        with patch.dict(os.environ, {'MAA_AGENT_CLI': str(self.cli), 'MAA_AGENT_CORE_DIR': self.desktop.name,
                                     'MAA_AGENT_RESOURCE_DIR': f'{self.desktop.name}/resource'}):
            status, result = self.invoke('setup', '--detect', '--cli', self.cli)
            self.assertEqual(status, 0, result)
            self.assertTrue(result['can_write'], result)
            self.assertEqual(result['overrides'], [])

    def test_fresh_configuration_round_trips_with_absolute_paths_and_address(self):
        status, result = self.invoke('setup', '--write', '--cli', self.cli, '--client-type', 'Bilibili')
        self.assertEqual(status, 0, result)
        self.assertEqual(set(result['written']), {str(self.toml), str(self.profile)})
        settings = tomllib.loads(self.toml.read_text('utf8'))
        self.assertEqual(settings['client_type'], 'Bilibili')
        self.assertEqual(settings['core_dir'], str(self.desktop))
        self.assertEqual(settings['resource_dir'], str(self.desktop / 'resource'))
        self.assertEqual(Path(settings['data_dir']), self.bridge)
        self.assertTrue((self.bridge / 'lib/MaaCore.dll').samefile(self.desktop / 'MaaCore.dll'))
        self.assertTrue((self.bridge / 'resource').samefile(self.desktop / 'resource'))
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
            self.assertEqual(loaded.data, self.bridge)
            self.assertEqual(loaded.cli_environment()['MAA_DATA_DIR'], str(self.bridge))
            self.assertEqual(loaded.cli_environment()['MAA_STATE_DIR'], str(self.bridge))
            self.assertEqual((loaded.data / 'resource').resolve(), loaded.resource_root())

    def test_adb_siblings_use_fixed_priority_without_hiding_other_installations(self):
        self.paths.remove(self.adb)
        for name in ('nx_main/adb.exe', 'nx_device/12.0/shell/adb.exe'):
            adb = self.emulator.parent / name
            adb.parent.mkdir(parents=True, exist_ok=True)
            adb.touch()
        status, result = self.invoke('setup', '--detect', '--cli', self.cli)
        self.assertEqual(status, 0, result)
        self.assertEqual(result['candidates']['adb'], [str(self.adb)])
        self.assertTrue(result['can_write'])
        self.adb.unlink()
        _, result = self.invoke('setup', '--detect', '--cli', self.cli)
        self.assertEqual(result['selected']['adb'], str(self.emulator.parent / 'nx_main/adb.exe'))
        other = self.root / 'other/shell/adb.exe'
        other.parent.mkdir(parents=True)
        other.touch()
        with patch('maa_agent.operations.setup.installed_roots', return_value=[other.parents[1]]):
            _, result = self.invoke('setup', '--detect', '--cli', self.cli)
            self.assertIn('adb', result['ambiguous'])
            self.assertIn('--adb', ' '.join(result['warnings']))
            self.assertFalse(result['can_write'])
            _, result = self.invoke('setup', '--detect', '--cli', self.cli, '--adb', other)
            self.assertEqual(result['selected']['adb'], str(other))

    def test_other_desktops_can_be_bypassed_explicitly(self):
        other = self.root / 'other-maa'
        (other / 'resource').mkdir(parents=True)
        (other / 'MaaCore.dll').touch()
        self.paths.append(other / 'MAA.exe')
        _, result = self.invoke('setup', '--detect', '--cli', self.cli)
        self.assertIn('desktop', result['ambiguous'])
        self.assertIn('--maa-dir', ' '.join(result['warnings']))
        self.assertIn('--no-maa-dir', ' '.join(result['warnings']))
        _, result = self.invoke('setup', '--detect', '--cli', self.cli, '--maa-dir', other)
        self.assertEqual(result['selected']['desktop'], str(other))
        self.assertFalse(self.bridge.exists())
        self.assertEqual(self.invoke('setup', '--no-maa-dir', '--maa-dir', other)[0], 2)
        status, result = self.invoke('setup', '--write', '--cli', self.cli, '--no-maa-dir')
        self.assertEqual(status, 0, result)
        self.assertIsNone(result['selected']['desktop'])
        settings = tomllib.loads(self.toml.read_text('utf8'))
        self.assertFalse({'core_dir', 'resource_dir', 'data_dir'} & settings.keys())
        self.assertFalse(self.bridge.exists())

    def test_external_data_override_blocks_a_split_installation(self):
        for name in ('MAA_DATA_DIR', 'MAA_AGENT_DATA_DIR', 'MAA_STATE_DIR', 'MAA_AGENT_CORE_DIR',
                     'MAA_AGENT_RESOURCE_DIR'):
            with self.subTest(name=name), patch.dict(os.environ, {name: str(self.root / 'unrelated')}):
                status, result = self.invoke('setup', '--write', '--cli', self.cli)
                self.assertEqual(status, 2, result)
                self.assertIn(name, result['overrides'])
                self.assertFalse(self.bridge.exists())
                self.assertFalse(self.toml.exists())

    def test_existing_data_directory_is_never_replaced(self):
        self.bridge.mkdir(parents=True)
        (self.bridge / 'keep').write_bytes(b'original')
        status, result = self.invoke('setup', '--write', '--cli', self.cli)
        self.assertEqual(status, 2, result)
        self.assertIn(str(self.bridge), result['existing'])
        self.assertFalse(self.toml.exists())
        self.assertEqual((self.bridge / 'keep').read_bytes(), b'original')

    def test_settings_race_rolls_back_both_links_and_new_profile_only(self):
        original = Path.open

        def racing_open(path, mode='r', **kwargs):
            if path == self.toml and mode == 'x':
                with original(path, 'w', encoding='utf8') as stream:
                    stream.write('# created elsewhere')
            return original(path, mode, **kwargs)

        with patch.object(Path, 'open', racing_open):
            status, _ = self.invoke('setup', '--write', '--cli', self.cli)
        self.assertNotEqual(status, 0)
        self.assertEqual(self.toml.read_text('utf8'), '# created elsewhere')
        self.assertFalse(self.bridge.exists())
        self.assertFalse(self.profile.exists())
        self.assertTrue((self.desktop / 'MaaCore.dll').is_file())

    def test_nested_mumu_process_can_locate_sibling_manager_and_adb(self):
        self.paths[:] = [self.emulator.parent / 'nx_device/12.0/shell/MuMuPlayer.exe']
        status, result = self.invoke('setup', '--detect', '--cli', self.cli)
        self.assertEqual(status, 0, result)
        self.assertEqual(result['selected']['adb'], str(self.adb))
        self.assertEqual(result['selected']['address'], '127.0.0.1:16416')

    def test_bridge_failure_rolls_back_only_new_links_and_files(self):
        from maa_agent.operations import setup
        link = setup.link_directory

        def fail_second(path, target):
            if path.name == 'resource':
                raise OSError('simulated junction failure')
            link(path, target)

        with patch.object(setup, 'link_directory', side_effect=fail_second):
            status, result = self.invoke('setup', '--write', '--cli', self.cli)
        self.assertEqual(status, 5, result)
        self.assertFalse(self.bridge.exists())
        self.assertFalse(self.profile.exists())
        self.assertFalse(self.toml.exists())
        self.assertTrue((self.desktop / 'MaaCore.dll').is_file())
        self.assertTrue((self.desktop / 'resource/Arknights-Tile-Pos/overview.json').is_file())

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

    def test_install_skills_targets_both_clients_and_preserves_local_files(self):
        with patch.object(Path, 'home', return_value=self.root), patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': ''}):
            for client, root in (('codex', '.agents'), ('claude', '.claude')):
                command = ('install-skills', '--client', client)
                code, result = self.invoke(*command)
                self.assertEqual(code, 0, result)
                folder = self.root / root / 'skills/maa-agent'
                self.assertTrue((folder / 'project.json').is_file())
                note = folder / 'local.txt'
                note.write_text('mine')
                self.assertEqual(self.invoke(*command)[0], 2)
                self.assertEqual(len(self.invoke(*command, '--update')[1]['updated']), 5)
                self.assertEqual(note.read_text(), 'mine')

    def test_both_policies_allow_stop_and_local_diagnostics_but_ask_before_input(self):
        out = self.root / 'policy'
        status, result = self.invoke('policy', 'export', '--output', out)
        self.assertEqual(status, 0, result)
        rules = (out / '.codex/rules/maa-agent.rules').read_text(encoding='utf8')
        permissions = config.read_json(out / '.claude/settings.json')['permissions']
        for decision, commands in (
                ('allow', ['cancel', 'daemon stop', 'support-bundle', 'poll', 'daemon status', 'verify-uid']),
                ('prompt', ['fight', 'farm', 'home', 'stage', 'sync-account', 'guard record',
                            'daemon start', 'exit-battle', 'guard acknowledge'])):
            group = 'allow' if decision == 'allow' else 'ask'
            for command in commands:
                prefix = json.dumps(['maa-agent', *command.split()])
                self.assertIn(f'prefix_rule(pattern={prefix}, decision="{decision}")', rules)
                for shell in ('Bash', 'PowerShell'):
                    entry = f'{shell}(maa-agent {command} *)'
                    self.assertIn(entry, permissions[group])
                    self.assertNotIn(entry, permissions['ask' if group == 'allow' else 'allow'])
        for internal in ('_worker', '_core-worker', '_ui-worker', '_core-session', '_daemon-worker'):
            self.assertNotIn(internal, rules)
            self.assertNotIn(internal, str(permissions))

    def test_policy_includes_the_running_interpreter_and_deduplicates_project_python(self):
        for i, exe in enumerate((self.root / 'other venv/python.exe', self.root / '.venv/Scripts/python.exe')):
            out = self.root / f'policy-{i}'
            with patch('sys.executable', str(exe)):
                status, result = self.invoke('policy', 'export', '--output', out)
            self.assertEqual(status, 0, result)
            rules = (out / '.codex/rules/maa-agent.rules').read_text(encoding='utf8').splitlines()
            permissions = config.read_json(out / '.claude/settings.json')['permissions']
            for path in {str(exe.resolve()), exe.resolve().as_posix()}:
                pattern = json.dumps([path, '-m', 'maa_agent', 'observe'])
                self.assertEqual(rules.count(f'prefix_rule(pattern={pattern}, decision="allow")'), 1)
                quoted = f'"{path}"' if ' ' in path else path
                self.assertEqual(permissions['ask'].count(f'PowerShell({quoted} -m maa_agent setup *)'), 1)
                self.assertNotIn(f'PowerShell({quoted} -m maa_agent setup *)', permissions['allow'])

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
