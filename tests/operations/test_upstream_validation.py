import io
import json
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from maa_agent.config import write_json

from scripts import check_upstream


class UpstreamValidationTests(unittest.TestCase):
    def test_offline_validation_checks_versions_and_parameters_without_starting_tasks(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            resources = root / 'resource'
            resources.mkdir()
            write_json(resources / 'tasks/Roguelike/base.json', {
                'Roguelike@Begin': {'next': ['Roguelike@Stages#next', 'Roguelike@NextLevel']},
                'Roguelike@Squad-EnterPoint': {'algorithm': 'OcrDetect', 'text': ['分队']},
                'Roguelike@RecruitMain': {'template': 'main.png'},
                'Roguelike@RolesDefault': {'template': 'roles.png'},
                'JieGarden@Roguelike@MonthlySquadRewardCompleted': {
                    'template': 'Roguelike@RewardCompleted.png', 'specificRect': [490, 530, 45, 55]}})
            write_json(resources / 'tasks/Roguelike/BlackFlow.json', {'BlackFlow@Roguelike@Begin': {'next': [
                'BlackFlow@Roguelike@NextLevel', 'BlackFlow@Roguelike@Stages#next']}})
            args = SimpleNamespace(work_dir=root / 'work', core_dir=root, resource_dir=resources,
                                   cli=root / 'maa.exe', cli_version='0.7.8', core_version='6.23.3', field_features=True)
            calls = []
            def command(arguments, **kwargs):
                calls.append(arguments)
                if arguments[1] == 'version':
                    output = 'maa-cli v0.7.8\nMaaCore v6.23.3'
                elif arguments[1] == 'dir':
                    output = str(resources)
                else:
                    self.assertIn('--dry-run', arguments)
                    self.assertIn('--batch', arguments)
                    configuration = tomllib.loads((args.work_dir / 'config/cli.toml').read_text())
                    url = configuration['hot_update']['api_url']
                    self.assertTrue(url.startswith('http://127.0.0.1:'))
                    handler_type = server.call_args.args[1]
                    for path in ('/gui/StageActivityV2.json', '/resource/tasks.json'):
                        with self.subTest(path=path):
                            handler = SimpleNamespace(path=path, wfile=io.BytesIO(), send_response=Mock(),
                                                      send_header=Mock(), end_headers=Mock())
                            handler_type.do_GET(handler)
                            handler.send_response.assert_called_once_with(200)
                            self.assertEqual(handler.wfile.getvalue(), b'{}')
                    missing = SimpleNamespace(path='/unexpected', send_error=Mock())
                    handler_type.do_GET(missing)
                    missing.send_error.assert_called_once_with(404)
                    self.assertFalse(configuration['resource']['auto_update'])
                    output = ''
                return SimpleNamespace(returncode=0, stdout=output, stderr='')
            with patch('maa_agent.execution.native.NativeSession') as factory, \
                 patch('maa_agent.managed.boss_override.prepare'), \
                 patch.object(check_upstream.subprocess, 'run', side_effect=command), \
                 patch.object(check_upstream, 'ThreadingHTTPServer') as server, \
                 redirect_stdout(io.StringIO()) as output, \
                 patch.dict(check_upstream.os.environ, {}, clear=False):
                server.return_value.server_port = 12345
                native = factory.return_value.__enter__.return_value
                native.lib.AsstGetVersion.return_value = b'v6.23.3'
                native.lib.AsstAppendTask.return_value = 1
                native.lib.AsstRunning.return_value = False
                native.lib.AsstLoadResource.return_value = True
                check_upstream.validate(args)
                self.assertFalse(factory.call_args.kwargs['connect'])
                native.lib.AsstConnect.assert_not_called()
                native.lib.AsstStart.assert_not_called()
                self.assertEqual(server.call_args.args[0], ('127.0.0.1', 0))
                server.return_value.shutdown.assert_called_once_with()
                server.return_value.server_close.assert_called_once_with()
            result = json.loads(output.getvalue())
            self.assertEqual(result['tasks_accepted'], ['Copilot', 'Fight', 'OperBox', 'Depot', 'OperProgress'])
            self.assertEqual(result['daily_tasks_accepted'], ['Recruit', 'Infrast', 'Mall', 'Award'])
            self.assertTrue(result['current_stage_fight_accepted'])
            self.assertTrue(result['borrow_missing_copilot_accepted'])
            self.assertTrue(result['custom_infrast_accepted'])
            self.assertEqual(result['entry_themes_loaded'], ['Phantom', 'Mizuki', 'Sami', 'Sarkaz', 'JieGarden', 'BlackFlow'])
            self.assertEqual(result['resume_themes_loaded'], ['JieGarden', 'BlackFlow', 'Mizuki'])
            self.assertEqual({(item['theme'], item['mode']) for item in result['managed_modes_accepted']},
                             {(theme, mode) for theme in ('JieGarden', 'Sarkaz', 'Sami', 'Mizuki') for mode in (0, 6, 7)}
                             | {(theme, 1) for theme in result['entry_themes_loaded']})
            self.assertTrue(result['monthly_overlay_loaded'])
            loaded = [Path(call.args[0].decode()).resolve() for call in native.lib.AsstLoadResource.call_args_list]
            self.assertIn((args.work_dir / 'JieGarden/resume-resources').resolve(), loaded)
            self.assertIn((args.work_dir / 'BlackFlow/resume-resources').resolve(), loaded)
            self.assertFalse(result['device_connected'])
            self.assertFalse(result['tasks_started'])
            self.assertEqual(len(calls), 3)

    def test_version_mismatch_stops_before_loading_or_parsing_tasks(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            args = SimpleNamespace(work_dir=root, core_dir=root, resource_dir=root, cli=root / 'maa.exe',
                                   cli_version='0.7.8', core_version='6.23.3')
            with patch('maa_agent.execution.native.NativeSession') as native, \
                 patch.object(check_upstream.subprocess, 'run', return_value=SimpleNamespace(
                     returncode=0, stdout='maa-cli v0.7.5\nMaaCore v6.20.1', stderr='')), \
                 patch.dict(check_upstream.os.environ, {}, clear=False), self.assertRaisesRegex(RuntimeError, 'Expected CLI'):
                check_upstream.validate(args)
            native.assert_not_called()

    def test_relative_cli_path_is_resolved_before_changing_working_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            args = SimpleNamespace(work_dir=root / 'work', core_dir=root, resource_dir=root,
                                   cli=Path('relative tools/maa.exe'), cli_version='0.7.8', core_version='6.23.3')
            with patch.object(check_upstream.subprocess, 'run', return_value=SimpleNamespace(
                     returncode=0, stdout='maa-cli v0.7.5\nMaaCore v6.20.1', stderr='')) as command, \
                 patch.dict(check_upstream.os.environ, {}, clear=False), self.assertRaisesRegex(RuntimeError, 'Expected CLI'):
                check_upstream.validate(args)
            self.assertEqual(command.call_args.args[0], [str(args.cli.resolve()), 'version'])
            self.assertEqual(command.call_args.kwargs['cwd'], args.work_dir.resolve())
            self.assertEqual(command.call_args.kwargs['env']['MAA_AGENT_CLI'], str(args.cli.resolve()))

class ReleaseTests(unittest.TestCase):
    def test_only_matching_stable_official_windows_archives_with_a_digest_are_accepted(self):
        from scripts.check_releases import release_asset
        project = 'maa-cli'
        name = 'maa_cli-v0.7.8-x86_64-pc-windows-msvc.zip'
        url = f'https://github.com/MaaAssistantArknights/{project}/releases/download/v0.7.8/{name}'
        asset = {'name': name, 'digest': 'sha256:' + 'b' * 64, 'browser_download_url': url}
        release = {'tag_name': 'v0.7.8', 'draft': False, 'prerelease': False,
                   'assets': [{'name': 'other.zip'}, asset]}
        self.assertEqual(release_asset(project, release), ('0.7.8', url, 'b' * 64))
        for changes in ({'prerelease': True}, {'draft': True}, {'tag_name': 'v0.7.9'},
                        {'tag_name': 'v0.7.8-rc.1'}, {'assets': [asset, asset]},
                        {'assets': [{**asset, 'digest': None}]},
                        {'assets': [{**asset, 'browser_download_url': 'https://example.org/x.zip'}]}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                release_asset(project, {**release, **changes})

    def test_unsafe_zip_paths_or_links_abort_before_any_member_is_written(self):
        import hashlib
        import stat
        import zipfile

        from scripts import check_releases
        for name in ('../outside', r'folder\..\outside', '/rooted', 'D:/drive', 'folder/file:stream', 'link'):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, 'w') as archive:
                archive.writestr('safe/MaaCore.dll', b'synthetic')
                entry = zipfile.ZipInfo(name)
                if name == 'link':
                    entry.external_attr = (stat.S_IFLNK | 0o777) << 16
                archive.writestr(entry, b'../outside')
            payload = buf.getvalue()
            with self.subTest(name=name), tempfile.TemporaryDirectory() as folder, \
                    patch.object(check_releases, 'urlopen', return_value=io.BytesIO(payload)):
                root = Path(folder)
                with self.assertRaisesRegex(ValueError, 'Unsafe archive member'):
                    check_releases.extract(root, 'https://github.com/example.zip',
                                           hashlib.sha256(payload).hexdigest(), 'MaaCore.dll')
                self.assertFalse(list(root.iterdir()))

    def test_runtime_archives_are_verified_before_extraction_or_execution(self):
        import hashlib
        import zipfile

        from scripts import check_releases
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            z.writestr('nested/MaaCore.dll', b'synthetic')
        payload = buf.getvalue()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            url = 'https://github.com/MaaAssistantArknights/example.zip'
            with patch.object(check_releases, 'urlopen', return_value=io.BytesIO(payload)), self.assertRaises(ValueError):
                check_releases.extract(root, url, 'a' * 64, 'MaaCore.dll')
            self.assertFalse(list(root.rglob('*.dll')))
            with patch.object(check_releases, 'urlopen', return_value=io.BytesIO(payload)):
                path = check_releases.extract(root, url, hashlib.sha256(payload).hexdigest(), 'MaaCore.dll')
            self.assertEqual(path.read_bytes(), b'synthetic')
