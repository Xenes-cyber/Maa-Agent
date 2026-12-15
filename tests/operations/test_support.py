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
        self.assertEqual(why['kind'], 'fight')
        self.assertEqual(why['error_code'], 'unknown')
        self.assertEqual(why['core_version'], 'unknown')
        self.assertEqual(why['totals']['errors'], 1)
        self.assertTrue(why['has_evidence'])

    def test_poll_and_bundle_classify_old_failures_without_modifying_the_saved_task(self):
        for saved, expected in (
            ({'executor': 'error', 'error': 'operator_page_not_verified: ' + self.private}, 'intervention_required'),
            ({'executor': 'failed', 'error': 'precondition_failed: ' + self.private}, 'intervention_required'),
            ({'executor': 'timed_out'}, 'timeout'),
            ({'executor': 'timed_out', 'error': self.private}, 'timeout'),
            ({'executor': 'error', 'error': 'device_busy: ' + self.private}, 'device_busy'),
            ({'executor': 'error', 'error': 'upstream_format: ' + self.private}, 'upstream_format'),
            ({'executor': 'failed', 'error': self.private}, 'execution_failed'),
        ):
            with self.subTest(expected=expected, executor=saved['executor']):
                path = self.save(self.folder / 'result.json', saved)
                before = path.read_bytes()
                status, result = self.invoke('poll', self.folder.name)
                self.assertEqual(status, 0, result)
                self.assertEqual(result['executor'], saved['executor'])
                self.assertEqual(result.get('error_code'), expected)
                status, bundle = self.invoke('support-bundle', self.folder.name)
                self.assertEqual(status, 0, bundle)
                with ZipFile(bundle['file']) as archive:
                    task = json.loads(archive.read('why.json'))
                self.assertEqual(task['error_code'], expected)
                self.assertNotIn('PrivateName', str(task))
                self.assertNotIn('NOT_FOR_EXPORT', str(task))
                self.assertEqual(path.read_bytes(), before)

    def test_archived_timeouts_keep_the_distinction_between_a_delay_and_uncertain_input(self):
        for message, expected in (
            ('navigation_timeout: inspect startup/navigation phases', 'timeout'),
            ('File lock wait exceeded 10s: ' + self.private, 'timeout'),
            ('timeout', 'timeout'),
            ('Framework operation timed out; do not blindly repeat inputs', 'intervention_required'),
            ('daemon_stop_pending: cancellation marker retained', 'intervention_required'),
            ('precondition_failed: timeout', 'intervention_required'),
            ('Could not read timeout.json', 'execution_failed'),
        ):
            with self.subTest(message=message):
                self.save(self.folder / 'result.json', {'executor': 'error', 'error': message})
                status, result = self.invoke('poll', self.folder.name)
                self.assertEqual((status, result.get('error_code')), (0, expected))

    def test_saved_codes_win_and_a_game_outcome_alone_does_not_create_an_error(self):
        for saved, expected in (
            ({'executor': 'error', 'error': 'not_verified', 'error_code': 'no_progress',
              'native': {'error_code': 'timeout'}}, 'no_progress'),
            ({'executor': 'failed', 'error': 'unclassified',
              'native': {'error_code': 'currency_guard_stopped'}}, 'currency_guard_stopped'),
            ({'executor': 'completed', 'game_result': 'failed', 'context': {'kind': 'roguelike'}}, None),
            ({'executor': 'running', 'error': None}, None),
            ({'executor': 'error', 'error': {'raw': self.private}}, None),
        ):
            with self.subTest(expected=expected, executor=saved['executor']):
                self.save(self.folder / 'result.json', saved)
                status, result = self.invoke('poll', self.folder.name)
                self.assertEqual((status, result.get('error_code')), (0, expected))
                status, bundle = self.invoke('support-bundle', self.folder.name)
                self.assertEqual(status, 0, bundle)
                with ZipFile(bundle['file']) as archive:
                    self.assertEqual(json.loads(archive.read('why.json'))['error_code'], expected or 'unknown')

    def test_task_categories_and_recorded_core_version_survive_without_a_device(self):
        self.save(self.folder / 'request.json', {'context': {'kind': 'story', 'note': self.private}})
        self.save(self.folder / 'result.json', {'executor': 'starting', 'game_result': 'not_applicable',
                  'error_code': 'intervention_required', 'core_version': 'v6.23.3'})
        status, result = self.invoke('support-bundle', self.folder.name)
        self.assertEqual(status, 0, result)
        with ZipFile(result['file']) as archive:
            task = json.loads(archive.read('why.json'))
        self.assertEqual(task['kind'], 'story')
        self.assertEqual(task['executor'], 'starting')
        self.assertEqual(task['game_result'], 'not_applicable')
        self.assertEqual(task['error_code'], 'intervention_required')
        self.assertEqual((task['core_version'], task['core_version_source']), ('v6.23.3', 'task'))
        self.assertNotIn('PrivateName', str(task))

    def test_current_core_is_labeled_and_never_overrides_a_native_task_version(self):
        for native, expected in (({}, ('v6.23.3', 'doctor')), ({'core_version': '6.20.1'}, ('6.20.1', 'task'))):
            self.save(self.folder / 'result.json', {'context': {'kind': 'daily'}, 'native': native})
            with patch.object(doctor.Settings, 'load', return_value=self.settings), \
                    patch.object(doctor, '_command', return_value='maa-cli v0.7.8\r\nMaaCore v6.23.3'), \
                    patch.object(config.Settings, 'resource_root', side_effect=ValueError(self.private)):
                status, result = self.invoke('support-bundle', self.folder.name)
            self.assertEqual(status, 0, result)
            with ZipFile(result['file']) as archive:
                task = json.loads(archive.read('why.json'))
                checks = json.loads(archive.read('doctor.json'))['checks']
            self.assertEqual(checks['maa_core']['version'], 'v6.23.3')
            self.assertEqual((task['core_version'], task['core_version_source']), expected)

    def test_malformed_or_untrusted_additions_are_not_exported(self):
        for value in (self.private, '127.0.0.1', 'v6.23.3 ' + self.private, [self.private], {'key': self.private}):
            self.save(self.folder / 'result.json', {'context': {'kind': value}, 'error_code': value,
                      'core_version': value, 'native': value, 'executor': value, 'game_result': value})
            with patch.object(doctor.Settings, 'load', return_value=self.settings), \
                    patch.object(doctor, '_command', return_value='MaaCore ' + str(value)), \
                    patch.object(config.Settings, 'resource_root', side_effect=ValueError(self.private)):
                status, result = self.invoke('support-bundle', self.folder.name)
            self.assertEqual(status, 0, result)
            with ZipFile(result['file']) as archive:
                task = json.loads(archive.read('why.json'))
                content = str(task) + str(archive.read('doctor.json'))
            for field in ('kind', 'executor', 'game_result', 'error_code', 'core_version', 'core_version_source'):
                self.assertEqual(task[field], 'unknown')
            for private in ('PrivateName', '127.0.0.1', 'NOT_FOR_EXPORT'):
                self.assertNotIn(private, content)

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
