import os
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from maa_agent.accounts import guard
from maa_agent.errors import InterventionRequired
from maa_agent.execution import ownership

from maa_agent import config
from tests.regression_helpers import CliTest, word


class IsolationTests(CliTest):
    def setUp(self):
        super().setUp()
        self.locks = self.root / 'locks'
        self.replace(ownership, 'LOCK_DIRECTORY', self.locks)
        self.replace(ownership, 'RUNTIME', self.root / 'runtime')
        self.stack.enter_context(patch.dict(os.environ, {'MAA_AGENT_CONTROL_SCOPE': 'global'}))
        self.tasklist = self.stack.enter_context(patch('subprocess.check_output', return_value=''))
        self.adb = self.stack.enter_context(patch('subprocess.run'))
        self.vision = self.stack.enter_context(patch('maa_agent.device.vision.Vision'))

    @contextmanager
    def bind(self, address='127.0.0.1:16384', account='alpha', uid='12345678', serial='MUMU-01'):
        env = {'MAA_AGENT_CONTROL_SCOPE': 'verified', 'MAA_AGENT_VERIFIED_ADDRESS': address,
               'MAA_AGENT_VERIFIED_ACCOUNT': account, 'MAA_AGENT_VERIFIED_UID': uid,
               'MAA_AGENT_VERIFIED_SERIAL': serial, 'MAA_AGENT_VERIFIED_UID_ROI': '[20,610,280,52]'}
        self.adb.return_value = subprocess.CompletedProcess([], 0, serial + '\n')
        self.vision.return_value.observe.return_value = {'state': 'home'}
        self.vision.return_value.read_words.return_value = [word(f'UID: {uid}', (24, 620, 210, 26))]
        with patch.dict(os.environ, env):
            yield replace(self.settings, device=address)

    def test_device_lock_waits_for_a_just_exited_cli_without_querying_paths(self):
        self.tasklist.side_effect = ['"MAA.exe","41","Console"\n', '"maa.exe","41","Console"\n', '']
        with patch.object(ownership, 'time') as clock, patch.object(ownership, 'process_paths') as paths:
            clock.monotonic.side_effect = [0, 0, .25]
            with ownership.device_lock():
                self.assertEqual(self.tasklist.call_count, 3)
            self.assertEqual([call.args[0] for call in clock.sleep.call_args_list], [.25, .25])
            paths.assert_not_called()

    def test_busy_after_the_grace_window_reports_the_latest_owner_and_keeps_it_running(self):
        self.tasklist.side_effect = ['"maa.exe","41","Console"\n', '"maa.exe","42","Console"\n']
        row = {'ProcessId': 42, 'ParentProcessId': 9, 'ExecutablePath': 'fixture/maa.exe'}
        with patch.object(ownership, 'time') as clock, patch.object(ownership, '_process_rows', return_value=[row]), \
                patch.object(config.Settings, 'load', return_value=self.settings):
            clock.monotonic.side_effect = [0, 2.375, 2.5]
            code, result = self.invoke('home')
        clock.sleep.assert_called_once_with(.125)
        self.assertEqual((code, result['error_code']), (4, 'device_busy'))
        self.assertEqual(result['device_owners'], [
            {'image': 'maa.exe', 'pid': '42', 'parent_pid': 9, 'path': 'fixture/maa.exe'}])
        self.assertIs(result['automatic_process_termination'], False)
        self.adb.assert_not_called()
        self.vision.assert_not_called()

    def test_default_lock_remains_exclusive_in_both_directions(self):
        with ownership.device_lock(), self.bind() as settings, self.assertRaises(ownership.DeviceBusy):
            with ownership.device_lock(settings):
                self.fail('global owner was bypassed')
        self.adb.assert_not_called()
        self.vision.assert_not_called()
        with self.bind() as settings, ownership.device_lock(settings):
            with patch.dict(os.environ, {'MAA_AGENT_CONTROL_SCOPE': 'global'}), self.assertRaises(ownership.DeviceBusy):
                with ownership.device_lock():
                    self.fail('isolated owner was bypassed')
            with self.assertRaises(TimeoutError), config.file_lock(self.locks / 'device.lock', timeout=0):
                self.fail('a legacy owner could enter')

    def test_distinct_live_devices_and_accounts_may_overlap_but_no_aliases(self):
        second = ('127.0.0.1:16416', 'beta', '87654321', 'MUMU-02')
        with self.bind() as first, ownership.device_lock(first, account='alpha'):
            self.vision.assert_called_once_with(first, readonly=True)
            self.assertEqual(self.vision.return_value.observe.call_count, 2)
            self.assertEqual(self.adb.call_args.args[0][1:], ['-s', first.device, 'shell', 'getprop', 'ro.serialno'])
            with self.bind(*second) as other, ownership.device_lock(other):
                guard.assert_clear()
            for index, same in enumerate([first.device, 'alpha', '12345678', 'MUMU-01']):
                alias: list[str] = list(second)
                alias[index] = same
                with self.subTest(index=index), self.bind(*alias) as other, self.assertRaises(ownership.DeviceBusy):
                    with ownership.device_lock(other):
                        self.fail('different spellings cannot bypass ownership')
        self.assertFalse(any('12345678' in file.name for file in self.locks.iterdir()))

    def test_home_id_labels_and_split_lines_use_the_same_rules_as_verify_uid(self):
        with self.bind() as settings:
            for prefix in ('ID:', 'uId：'):
                self.vision.return_value.read_words.return_value = [
                    word('12345678', (85, 621, 160, 20)), word(prefix, (24, 620, 55, 20))]
                with ownership.device_lock(settings, account='alpha'):
                    self.assertTrue(self.vision.return_value.observe.called)
            self.vision.return_value.read_words.return_value = [
                word('UID: 123456', (24, 611, 150, 20)), word('78', (180, 638, 40, 20))]
            with self.assertRaises(InterventionRequired), ownership.device_lock(settings):
                self.fail('two lines supplied a single identity')

    def test_unconfirmed_or_mismatched_identity_never_gets_an_input_controller(self):
        with self.bind() as settings:
            for override in ({'MAA_AGENT_VERIFIED_UID': ''}, {'MAA_AGENT_VERIFIED_ADDRESS': 'other'},
                             {'MAA_AGENT_VERIFIED_SERIAL': 'different'}, {'MAA_AGENT_CONTROL_SCOPE': 'typo'},
                             {'MAA_AGENT_VERIFIED_UID_ROI': '[0,0,1280,720]'}):
                with self.subTest(override=override), patch.dict(os.environ, override), \
                        self.assertRaises(InterventionRequired), ownership.device_lock(settings):
                    self.fail('no verified binding')
            with self.assertRaises(InterventionRequired), ownership.device_lock(settings, account='other'):
                self.fail('wrong account')
            for text, score in [('UID: 55667788', .99), ('UID:12345678', .5),
                                ('note UID: 12345678', .99), ('UID: 12345678 input', .99)]:
                self.vision.return_value.read_words.side_effect = [
                    [word('UID:12345678', (24, 620, 210, 26))], [word(text, (24, 620, 210, 26), score)]]
                with self.subTest(text=text), self.assertRaises(InterventionRequired), ownership.device_lock(settings):
                    self.fail('second observation was not proof')
            self.vision.return_value.observe.return_value = {'state': 'battle'}
            with self.assertRaises(InterventionRequired), ownership.device_lock(settings):
                self.fail('not on home screen')
        self.assertTrue(all(call.kwargs['readonly'] for call in self.vision.call_args_list))

    def test_legacy_lock_cannot_be_taken_in_another_process_while_shared(self):
        program = ('import sys\nfrom maa_agent.config import file_lock\ntry:\n'
                   ' with file_lock(sys.argv[1], timeout=0): sys.exit(2)\nexcept TimeoutError: pass\n')
        with self.bind() as settings, ownership.device_lock(settings):
            with subprocess.Popen([sys.executable, '-B', '-c', program, str(self.locks / 'device.lock')]) as probe:
                self.assertEqual(probe.wait(15), 0)

    def test_cli_checks_binding_before_creating_a_writable_vision(self):
        with self.bind() as settings, patch.object(config.Settings, 'load', return_value=settings):
            self.vision.return_value.home.return_value = {'state': 'home'}
            with patch.dict(os.environ, {'MAA_AGENT_VERIFIED_SERIAL': 'MUMU-09'}):
                status, result = self.invoke('home')
                self.assertEqual((status, result.get('error_code')), (3, 'intervention_required'))
                self.vision.assert_not_called()
            self.assertEqual(self.invoke('home'), (0, {'state': 'home'}))
            self.assertEqual(self.vision.call_count, 2)
            self.assertTrue(self.vision.call_args_list[0].kwargs['readonly'])
            self.assertFalse(self.vision.call_args_list[1].kwargs.get('readonly'))
            self.vision.reset_mock()
            status, _ = self.invoke('level-operator', '测试', '--to', '10', '--account', 'beta')
            self.assertEqual(status, 3)
            self.vision.assert_not_called()

    def test_child_requires_a_matching_live_parent_and_queue_binding(self):
        program = """import sys
from pathlib import Path
from types import SimpleNamespace
from maa_agent.execution import isolation, leases, ownership
ownership.LOCK_DIRECTORY = Path(sys.argv[1])
with leases.inherit(SimpleNamespace(device=sys.argv[2])):
    assert isolation.active().account == "alpha"
"""
        with self.bind() as settings:
            pin = config.worker_fields(settings, resolve_resources=False)
            self.assertNotIn('12345678', str(pin))
            def child():
                with subprocess.Popen([sys.executable, '-B', '-c', program, str(self.locks), settings.device],
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
                    _, err = proc.communicate(timeout=15)
                    return proc.returncode, err
            with ownership.device_lock(settings):
                self.assertEqual(child(), (0, b''))
            self.assertIn(b'identity_not_verified', child()[1])
        with self.assertRaises(InterventionRequired):
            config.restore_worker_paths(pin)
        with self.bind(uid='12345679'), self.assertRaises(InterventionRequired):
            config.restore_worker_paths(pin)

    def test_only_a_registered_live_cli_on_another_binding_may_be_ignored(self):
        from maa_agent.execution import leases
        with self.bind() as first, ownership.device_lock(first), \
                subprocess.Popen([sys.executable, '-c', 'import sys;sys.stdin.read()'], stdin=subprocess.PIPE) as child:
            self.tasklist.return_value = f'"maa.exe","{child.pid}","Console"\n'
            row = {'ProcessId': child.pid, 'ParentProcessId': os.getpid(), 'ExecutablePath': str(sys.executable)}
            with patch.object(ownership, '_process_rows', return_value=[row]), patch.object(ownership, '_EXIT_GRACE', 0):
                with leases.register_cli(child, replace(first, cli=Path(sys.executable))):
                    with self.bind('127.0.0.1:16416', 'beta', '87654321', 'MUMU-02') as other:
                        with ownership.device_lock(other):
                            guard.assert_clear()
                        row['ParentProcessId'] = 0
                        with self.assertRaises(ownership.DeviceBusy), ownership.device_lock(other):
                            self.fail('unknown owner')
                        row['ParentProcessId'] = os.getpid()
                with self.bind('127.0.0.1:16416', 'beta', '87654321', 'MUMU-02') as other, \
                        self.assertRaises(ownership.DeviceBusy), ownership.device_lock(other):
                    self.fail('unregistered process')

    def test_only_two_verified_scans_can_limit_a_stop_to_the_same_uid(self):
        from maa_agent.accounts import account
        from maa_agent.execution import isolation
        self.replace(account, 'DATA', self.root / 'accounts-data')
        path = account.account_folder('alpha') / 'depot.json'
        with self.bind() as settings:
            with ownership.device_lock(settings):
                binding = isolation.active()
                if binding is None:
                    self.fail('Expected a verified device binding')
                pin = binding.fingerprint
            for index, command in enumerate(('record', 'check')):
                self.save(path, {'account': 'alpha', 'scan_complete': True, 'verified_binding': pin,
                                 'observed_at': f'2026-12-13T00:00:0{index}Z',
                                 'items': {'4002': 50 - index, '4003': 3000}})
                code, result = self.invoke('guard', command, '--account', 'alpha')
                self.assertEqual(code, index * 3, result)
            self.assertEqual(result['status'], 'stopped')
            self.assertFalse(guard.stop_path().exists())
            with self.assertRaisesRegex(InterventionRequired, 'currency_guard_stopped'), ownership.device_lock(settings):
                self.fail('a verified stopped UID must be blocked')
        with self.assertRaisesRegex(InterventionRequired, 'currency_guard_stopped'), ownership.device_lock():
            self.fail('an unverified account must be blocked by any stop')
        self.assertEqual(self.invoke('guard', 'status')[1]['status'], 'stopped')
        self.assertNotEqual(self.invoke('guard', 'acknowledge', '--reason', 'no account')[0], 0)
        with self.bind('127.0.0.1:16416', 'beta', '87654321', 'MUMU-02') as other:
            with ownership.device_lock(other):
                guard.assert_clear()
            self.assertEqual(self.invoke('guard', 'status', '--account', 'beta')[1]['status'], 'clear')
            self.assertNotEqual(self.invoke('guard', 'acknowledge', '--account', 'alpha', '--reason', 'wrong')[0], 0)
            self.save(guard.stop_path(), {'account': 'legacy'})
            with self.assertRaisesRegex(InterventionRequired, 'currency_guard_stopped'), ownership.device_lock(other):
                self.fail('global stop must still block isolated devices')
            guard.stop_path().unlink()
        with self.bind(uid='12345678', account='moved') as moved, \
                self.assertRaisesRegex(InterventionRequired, 'currency_guard_stopped'), ownership.device_lock(moved):
            self.fail('a new account name cannot avoid a UID stop')
        with self.bind():
            code, result = self.invoke('guard', 'acknowledge', '--account', 'alpha', '--reason', 'approved')
            self.assertEqual(code, 0, result)
            self.assertEqual(result['status'], 'acknowledged')
        self.assertEqual(guard.status()['status'], 'clear')

    def test_external_depot_data_never_qualifies_for_scoped_stops(self):
        from maa_agent.accounts import account
        from maa_agent.execution import isolation
        self.replace(account, 'DATA', self.root / 'accounts-data')
        with self.bind() as settings, ownership.device_lock(settings):
            binding = isolation.active()
            if binding is None:
                self.fail('Expected a verified device binding')
            for index, operation in enumerate((guard.record, guard.check)):
                path = self.save(self.root / 'external.json', {
                    'account': 'alpha', 'scan_complete': True, 'verified_binding': binding.fingerprint,
                    'observed_at': f'2026-12-13T00:00:0{index}Z', 'items': {'4002': 50 - index, '4003': 3000}})
                operation('alpha', path)
            self.assertTrue(guard.stop_path().is_file())
