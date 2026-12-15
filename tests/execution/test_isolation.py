import os
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import replace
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
                alias = list(second)
                alias[index] = same
                with self.subTest(index=index), self.bind(*alias) as other, self.assertRaises(ownership.DeviceBusy):
                    with ownership.device_lock(other):
                        self.fail('different spellings cannot bypass ownership')
        self.assertFalse(any('12345678' in file.name for file in self.locks.iterdir()))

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
