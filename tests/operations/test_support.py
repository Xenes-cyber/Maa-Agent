import json
from unittest.mock import patch
from zipfile import ZipFile

from maa_agent.execution import runner
from maa_agent.operations import doctor

from maa_agent import config
from tests.regression_helpers import CliTest


class SupportTests(CliTest):
    def setUp(self):
        super().setUp()
        self.replace(runner, 'RUNS', self.root / 'runs')
        self.replace(runner, 'RUNTIME', self.root / 'runtime')
        self.replace(config, 'RUNTIME', self.root / 'runtime')
        self.folder = runner.RUNS / 'abcd1234'
        self.private = r'C:\Users\PrivateName\local.cfg token=NOT_FOR_EXPORT 127.0.0.1:16677 /home/PrivateName'
        self.save(self.folder / 'result.json', {'executor': 'failed', 'game_result': 'partial_clear',
                 'error': self.private, 'error_code': self.private,
                 'context': {'account': self.private, 'kind': 'fight'}})
        self.save(self.folder / 'failure-evidence.json', {'screenshot': self.private, 'ocr': [self.private]})
        (self.folder / 'worker.log').write_text('ERROR ' + self.private + '\n', encoding='utf8')
        self.zip = self.root / 'report.zip'
        self.stack.enter_context(patch.object(doctor.Settings, 'load', side_effect=ValueError(self.private)))
        self.stack.enter_context(patch.object(doctor, '_framework_version', return_value='v5.14.3'))
        self.stack.enter_context(patch.object(doctor.importlib.metadata, 'version', return_value='1.26.4'))

    def test_support_bundle_uses_counts_only_never_paths_logs_images_or_unknown_values(self):
        status, report = self.invoke('support-bundle', self.folder.name, '--output', self.zip)
        self.assertEqual(status, 0, report)
        self.assertFalse(report['uploaded'])
        self.assertFalse(report['device_access'])
        with ZipFile(self.zip) as archive:
            self.assertEqual(sorted(archive.namelist()), ['doctor.json', 'why.json'])
            contents = {f: json.loads(archive.read(f)) for f in archive.namelist()}
        for secret in ('PrivateName', '16677', 'NOT_FOR_EXPORT', 'abcd1234', 'worker.log', str(self.root)):
            self.assertNotIn(secret, str(contents))
        checks = contents['doctor.json']['checks']
        self.assertEqual(checks['configuration']['status'], 'failed')
        self.assertEqual(checks['numpy']['version'], '1.26.4')
        self.assertEqual(checks['maafw']['version'], 'v5.14.3')
        why = contents['why.json']
        self.assertEqual(why['executor'], 'failed')
        self.assertEqual(why['game_result'], 'partial_clear')
        self.assertEqual(why['totals']['errors'], 1)
        self.assertTrue(why['has_evidence'])

    def test_no_device_checks_even_when_settings_resolve_and_package_version_is_untrusted(self):
        with patch.object(doctor.Settings, 'load', return_value=self.settings), \
                patch.object(doctor, '_device_state') as adb, patch('maa_agent.execution.ownership.adb_paths') as processes, \
                patch('maa_agent.device.vision.Vision') as vision, \
                patch.object(doctor, '_command', return_value=self.private), \
                patch.object(doctor, '_framework_version', return_value=self.private), \
                patch.object(doctor, 'summary', side_effect=ValueError(self.private)), \
                patch.object(config.Settings, 'resource_root', return_value=self.root):
            status, report = self.invoke('support-bundle', self.folder.name)
        self.assertEqual(status, 0, report)
        adb.assert_not_called()
        processes.assert_not_called()
        vision.assert_not_called()
        with ZipFile(report['file']) as archive:
            data = json.loads(archive.read('doctor.json'))
        self.assertNotIn('PrivateName', str(data))
        self.assertNotIn('adb_device', data['checks'])
        self.assertNotIn('version', data['checks']['maafw'])
        self.assertEqual(data['checks']['resources']['status'], 'failed')

    def test_missing_task_and_existing_file_do_not_write(self):
        status, report = self.invoke('support-bundle', 'fee', '--output', self.zip)
        self.assertEqual((status, report['error_code']), (2, 'not_found'))
        self.assertFalse(self.zip.exists())
        self.zip.write_bytes(b'keep me')
        status, _ = self.invoke('support-bundle', self.folder.name, '--output', self.zip)
        self.assertEqual(status, 2)
        self.assertEqual(self.zip.read_bytes(), b'keep me')
