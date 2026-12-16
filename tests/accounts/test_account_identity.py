"""Offline checks for read-only UID verification and the account write guard."""
import hashlib
import os
import sys
import unittest
from unittest.mock import Mock, patch

from maa_agent.accounts import account, identity
from maa_agent.errors import InterventionRequired, result_exit

from maa_agent import config
from tests.regression_helpers import IsolatedTest


def matched(**fields):
    return {'account': 'alice', 'status': 'matched', 'can_write': True, 'reason': 'uid_matched',
            'game_input': False, 'binding_source': 'roster', 'roi': [20, 610, 280, 52],
            'observed_uid_masked': '12****78', 'expected_uid_masked': '12****78',
            'page_states': ['home', 'home'], 'frames_checked': 2, **fields}


class UidExitTests(unittest.TestCase):
    def test_only_an_explicit_error_free_match_succeeds(self):
        match = matched()
        self.assertEqual(result_exit(match, 'verify-uid'), 0)
        self.assertNotIn('error_code', match)
        for result in ({}, {'status': 'matched'}, dict(match, can_write=1), dict(match, can_write=False),
                       dict(match, error='failed'), dict(match, error_code='intervention_required'),
                       dict(match, error_code=None), dict(match, error_code=''),
                       dict(match, account=''), dict(match, account='UID 1234 5678'),
                       dict(match, account=' 1234-5678 '),
                       dict(match, reason=''), dict(match, reason='seen 123456'),
                       dict(match, roi=[0, 0, 0, 10]), dict(match, roi=[0, 0, 501, 10]),
                       dict(match, roi=[1279, 719, 2, 1]),
                       dict(match, next=42), dict(match, next='check 123456'),
                       dict(match, next='check UID 1234-5678'),
                       dict(match, extra='value'), dict(match, error=''),
                       dict(match, game_input=True), dict(match, binding_source='none'), matched(binding_source='other'),
                       matched(observed_uid_masked=None), matched(expected_uid_masked=None),
                       matched(observed_uid_masked='12345678'), matched(expected_uid_masked='01****78'),
                       matched(observed_uid_masked='12****78', expected_uid_masked='98****76'),
                       matched(frames_checked=1), matched(frames_checked=True), matched(page_states=['home']),
                       matched(page_states=['home', 'battle']), matched(page_states=None),
                       *({k: v for k, v in match.items() if k != field}
                         for field in ('account', 'reason', 'roi', 'game_input', 'observed_uid_masked',
                                       'expected_uid_masked', 'frames_checked', 'page_states', 'binding_source')),
                       dict(match, status='mismatch'), {'status': 'unbound'}):
            with self.subTest(result=result):
                self.assertEqual(result_exit(result, 'verify-uid'), 3)
                self.assertEqual(result['error_code'], 'intervention_required')
        failure = {'error': 'unavailable', 'error_code': 'environment'}
        self.assertEqual(result_exit(failure, 'verify-uid'), 3)
        self.assertEqual(failure['error_code'], 'environment')
        self.assertEqual(result_exit(failure, 'verify'), 0)

    def test_only_bound_accounts_require_a_positive_verdict(self):
        for status in ('mismatch', 'occluded', 'missing', 'wrong_page', 'unbound', 'unknown', 'matched'):
            result = {'status': status, 'can_write': status != 'matched', 'reason': 'unverified'}
            with self.subTest(status=status):
                with self.assertRaises(InterventionRequired) as caught:
                    identity.enforce_uid_verification(result, bound=True)
                self.assertEqual(str(caught.exception), f'identity_not_verified: uid verification {status} (unverified)')
                self.assertEqual(identity.enforce_uid_verification(result, bound=False), result)
        match = matched()
        for invalid in (dict(match, can_write=1), dict(match, error='failed'), dict(match, error_code='environment')):
            with self.subTest(result=invalid), self.assertRaises(InterventionRequired):
                identity.enforce_uid_verification(invalid, bound=True)
        self.assertEqual(identity.enforce_uid_verification(match, bound=True), match)

    def test_intervention_never_repeats_uid_digits_from_a_diagnostic(self):
        uid = '1' * 8
        with self.assertRaises(InterventionRequired) as caught:
            identity.enforce_uid_verification({'status': 'mismatch', 'reason': f'UID {uid}'}, bound=True)
        self.assertFalse(uid in str(caught.exception))


class UidInputTests(unittest.TestCase):
    def test_mask_hides_length_and_never_echoes_bad_input(self):
        for size in (6, 16):
            self.assertEqual(identity.mask_uid('12' + '0' * (size - 4) + '78'), '12****78')
        for value in ('1' * 5, '1' * 17, '0' * 8, '1' * 8 + '\n', '1' * 7 + '９', None):
            with self.assertRaises(ValueError) as caught:
                identity.mask_uid(value)
            self.assertNotIn(str(value), str(caught.exception))

    def test_roi_requires_four_integers_within_the_home_screen(self):
        self.assertEqual(identity.validate_uid_roi([780, 610, 500, 110]), (780, 610, 500, 110))
        self.assertEqual(identity.validate_uid_roi((0, 0, 1, 1)), (0, 0, 1, 1))
        for roi in (None, '1234', {}, [], [0, 0, 1], [0, 0, 1, 1, 1], [False, 0, 1, 1], [0, 0, 1.0, 1],
                    [-1, 0, 1, 1], [0, -1, 1, 1], [0, 0, 0, 1], [0, 0, 1, 0], [0, 0, 501, 1], [0, 0, 1, 111],
                    [781, 610, 500, 110], [780, 611, 500, 110]):
            with self.subTest(roi=roi), self.assertRaises(ValueError):
                identity.validate_uid_roi(roi)

    def test_roi_text_accepts_csv_and_json_without_coercing_values(self):
        for text in ('10, 20, 70, 40', ' [10,20,70,40] '):
            self.assertEqual(identity.parse_uid_roi(text), (10, 20, 70, 40))
        for text in (None, '', '10,20,70', '[10,20,70,40', '0,0,1,0', '[0,0,true,10]', '0,0,"2",10', 'x,0,1,1'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                identity.parse_uid_roi(text)

    def test_roi_environment_overrides_local_options_even_if_empty_or_invalid(self):
        key = 'MAA_AGENT_VERIFIED_UID_ROI'
        with patch.dict(os.environ, clear=True), patch.object(config, 'local_options', return_value={key: '[1,2,3,4]'}):
            self.assertEqual(identity.configured_uid_roi(), (1, 2, 3, 4))
            os.environ[key] = '5,6,7,8'
            self.assertEqual(identity.configured_uid_roi(), (5, 6, 7, 8))
            os.environ[key] = '  '
            self.assertIsNone(identity.configured_uid_roi())
            os.environ[key] = 'invalid'
            with self.assertRaises(ValueError):
                identity.configured_uid_roi()


class AccountIdentityTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.replace(account, 'DATA', self.root)
        self.stack.enter_context(patch.dict(os.environ, clear=True))
        self.roster = account.account_folder('alice') / 'roster.json'
        self.metadata = {'key': 'alice', 'uid_sha256': 'a' * 64, 'uid_masked': '12****78'}

    def test_reads_only_the_selected_roster_without_creating_or_changing_it(self):
        with self.assertRaises(ValueError):
            identity.read_account_binding('../alice')
        self.assertIsNone(identity.read_account_binding('alice'))
        self.assertFalse(self.roster.parent.exists())
        self.save(self.roster, {'account': {**self.metadata, 'uid_roi': [1, 2, 3, 4]}})
        before = self.roster.read_bytes()
        self.assertEqual(identity.read_account_binding('alice'),
                         identity.AccountBinding('alice', 'a' * 64, '12****78', 'roster', (1, 2, 3, 4)))
        self.assertEqual(self.roster.read_bytes(), before)
        self.save(self.roster, {'account': {'key': 'bob'}})
        with self.assertRaisesRegex(InterventionRequired, 'the roster belongs to another account'):
            identity.read_account_binding('alice')

    def test_rejects_plaintext_field_without_disclosing_its_value(self):
        for key, value in (('uid', None), ('uid', 'never-echo-this'), ('verified_uid', 'private'), ('raw_uid', 'private')):
            self.save(self.roster, {'account': {**self.metadata, key: value}})
            with self.assertRaises(InterventionRequired) as caught:
                identity.read_account_binding('alice')
            self.assertEqual(str(caught.exception),
                             'identity_not_verified: plaintext uid is not allowed in account roster')

    def test_verified_isolation_takes_priority_only_when_account_and_hash_agree(self):
        uid = '12' + '0' * 4 + '78'
        digest = hashlib.sha256(uid.encode()).hexdigest()
        os.environ.update(MAA_AGENT_CONTROL_SCOPE='verified', MAA_AGENT_VERIFIED_ADDRESS='127.0.0.1:1234',
                          MAA_AGENT_VERIFIED_SERIAL='offline', MAA_AGENT_VERIFIED_ACCOUNT='alice',
                          MAA_AGENT_VERIFIED_UID=uid, MAA_AGENT_VERIFIED_UID_ROI='[20,600,200,50]')
        expected = identity.AccountBinding('alice', digest, '12****78', 'verified_isolation', (20, 600, 200, 50))
        self.assertEqual(identity.read_account_binding('alice'), expected)
        self.assertNotIn(uid, repr(expected))
        with self.assertRaisesRegex(InterventionRequired, 'account differs from the selected binding'):
            identity.read_account_binding('bob')
        self.save(self.roster, {'account': dict(self.metadata, uid_sha256=digest, uid_roi=[1, 2, 3, 4])})
        self.assertEqual(identity.read_account_binding('alice'), expected)
        self.save(self.roster, {'account': self.metadata})
        with self.assertRaisesRegex(InterventionRequired, 'account roster UID conflicts with verified binding'):
            identity.read_account_binding('alice')

    def test_legacy_roster_is_unbound(self):
        for roster in ({'operators': []}, {'account': {'key': 'alice', 'identity_verified': False}}):
            self.save(self.roster, roster)
            self.assertIsNone(identity.read_account_binding('alice'))

    def test_unreadable_binding_is_not_a_missing_roster(self):
        self.roster.parent.mkdir(parents=True)
        observe = Mock()
        for content in (b'{"account":', b'\xff', b'null', b'[]'):
            self.roster.write_bytes(content)
            with self.subTest(content=content), self.assertRaisesRegex(InterventionRequired,
                                                                       'invalid account uid binding metadata'):
                identity.guard_account_write(self.settings, 'alice', observer=observe)
        observe.assert_not_called()

    def test_roi_resolution_only_uses_lower_priority_sources_when_needed(self):
        binding = identity.AccountBinding('alice', 'a' * 64, '12****78', 'roster', (1, 2, 3, 4))
        self.assertEqual(identity.resolve_uid_roi(), (20, 610, 280, 52))
        os.environ['MAA_AGENT_VERIFIED_UID_ROI'] = '10,20,30,40'
        self.assertEqual(identity.resolve_uid_roi(), (10, 20, 30, 40))
        os.environ['MAA_AGENT_VERIFIED_UID_ROI'] = 'invalid'
        self.assertEqual(identity.resolve_uid_roi(binding=binding), (1, 2, 3, 4))
        self.assertEqual(identity.resolve_uid_roi((4, 3, 2, 1), binding), (4, 3, 2, 1))
        with self.assertRaises(ValueError):
            identity.resolve_uid_roi((0, 0, 0, 0), binding)

    def test_partial_or_invalid_bindings_are_never_treated_as_unbound(self):
        for metadata in (None, [], {'uid_masked': '12****78'}, {'uid_roi': [1, 2, 3, 4]}, {'uid_sha256': 'a' * 64},
                         dict(self.metadata, uid_sha256=None), dict(self.metadata, uid_sha256='A' * 64),
                         dict(self.metadata, uid_sha256='a' * 63), dict(self.metadata, uid_masked=None),
                         dict(self.metadata, uid_masked='01****23'), dict(self.metadata, uid_masked='12***34'),
                         dict(self.metadata, uid_roi=None), dict(self.metadata, uid_roi=[0, 0, 501, 10])):
            self.save(self.roster, {'account': metadata})
            with self.subTest(metadata=metadata), self.assertRaisesRegex(InterventionRequired,
                                                                        'invalid account uid binding metadata'):
                identity.read_account_binding('alice')

    def test_explicit_unbound_verification_observes_but_never_creates_a_binding(self):
        observe = Mock(return_value=['frame'])
        evaluate = Mock(return_value={'status': 'unbound', 'can_write': False})
        result = identity.verify_account_uid(self.settings, observer=observe, evaluator=evaluate)
        roi = (20, 610, 280, 52)
        observe.assert_called_once_with(self.settings, roi=roi)
        evaluate.assert_called_once_with(['frame'], account='current', expected_uid_sha256=None,
                                         expected_uid_masked=None, roi=roi, binding_source='none')
        self.assertEqual(result, {'status': 'unbound', 'can_write': False, 'error_code': 'intervention_required',
                                  'next': 'inspect_home_and_account_binding'})
        evaluate.return_value = {'status': 'matched', 'can_write': True}
        with self.assertRaises(InterventionRequired):
            identity.verify_account_uid(self.settings, observer=observe, evaluator=evaluate)
        self.assertFalse(account.account_folder().exists())

    def test_recognizer_must_not_return_plaintext_in_fields_or_diagnostics(self):
        uid = '1' * 8
        for fields in ({'observed_uid_masked': uid}, {'reason': f'UID {uid}'}, {'page_states': [uid]}, {'uid': uid},
                       {'evidence': {'capture_error': 'OCR ' + uid[:4] + '\n' + uid[4:]}},
                       {'diagnostics': {'words': [
                           {'text': '2026-12-16', 'box': [190, 620, 108, 22], 'score': .99}, {},
                           {'text': '-78', 'box': [301, 620, 40, 22], 'score': .99},
                       ]}},
                       {'diagnostics': {'words': (
                           {'text': '2026-12-16', 'box': [190, 620, 108, 22], 'score': .99}, {},
                           {'text': '-78', 'box': [301, 620, 40, 22], 'score': .99},
                       )}}):
            evaluate = Mock(return_value={'status': 'missing', 'can_write': False, **fields})
            with self.assertRaises(InterventionRequired) as caught:
                identity.verify_account_uid(self.settings, observer=Mock(return_value=[]), evaluator=evaluate)
            self.assertFalse(uid in str(caught.exception))

    def test_numeric_suffix_in_the_selected_account_name_is_not_ocr(self):
        key = 'ops_202612'
        self.save(account.account_folder(key) / 'roster.json', {'account': dict(self.metadata, key=key)})
        evaluate = Mock(return_value=matched(account=key))
        result = identity.verify_account_uid(self.settings, key, observer=Mock(return_value=[]), evaluator=evaluate)
        self.assertEqual(result['account'], key)
        self.assertEqual(result_exit(result, 'verify-uid'), 0)

    def test_recognizer_exceptions_cannot_echo_ocr_to_the_cli(self):
        uid = '1' * 8
        failed = Mock(side_effect=RuntimeError(f'bad OCR {uid}'))
        for observe, evaluate in ((failed, Mock()), (Mock(return_value=[]), failed)):
            with self.assertRaises(InterventionRequired) as caught:
                identity.verify_account_uid(self.settings, observer=observe, evaluator=evaluate)
            self.assertFalse(uid in str(caught.exception))

    def test_all_ocr_and_evaluator_failures_use_one_safe_intervention(self):
        self.save(self.roster, {'account': self.metadata})
        for verify in (identity.verify_account_uid, identity.guard_account_write):
            for message in ('bad OCR 12345 67890', 'Framework operation failed'):
                for failed in ('observer', 'evaluator'):
                    with self.subTest(verify=verify.__name__, failed=failed, message=message):
                        hooks = {'observer': Mock(return_value=[]), 'evaluator': Mock(return_value=matched())}
                        hooks[failed].side_effect = RuntimeError(message)
                        with self.assertRaises(InterventionRequired) as caught:
                            verify(self.settings, 'alice', **hooks)
                        self.assertEqual(str(caught.exception), 'identity_not_verified: uid recognition failed')

    def test_observer_intervention_reason_and_existing_error_code_are_preserved(self):
        self.save(self.roster, {'account': self.metadata})
        for raw_uid in ('12345678', '1234-5678'):
            with self.subTest(raw_uid=raw_uid), self.assertRaises(InterventionRequired) as caught:
                identity.guard_account_write(
                    self.settings, 'alice',
                    observer=Mock(side_effect=InterventionRequired(f'battle_active: saw UID {raw_uid}')),
                )
            self.assertIn('battle_active:', str(caught.exception))
            self.assertNotIn(raw_uid, str(caught.exception))
        result = identity.verify_account_uid(
            self.settings, 'alice',
            observer=Mock(return_value=[]),
            evaluator=Mock(return_value={'status': 'missing', 'can_write': False, 'error_code': 'environment'}),
        )
        self.assertEqual(result['error_code'], 'environment')
        self.assertEqual(result_exit(result, 'verify-uid'), 3)
        self.assertEqual(result['error_code'], 'environment')

    def test_pinned_binding_rejects_drift_before_or_during_observation(self):
        self.save(self.roster, {'account': self.metadata})
        pinned = identity.read_account_binding('alice')
        for verify in (identity.verify_account_uid, identity.guard_account_write):
            for change in ({'uid_sha256': 'b' * 64}, {'uid_roi': [20, 600, 220, 40]}):
                with self.subTest(verify=verify.__name__, field=next(iter(change))):
                    observe = Mock()
                    self.save(self.roster, {'account': {**self.metadata, **change}})
                    with self.assertRaises(InterventionRequired):
                        verify(self.settings, 'alice', expected_binding=pinned, observer=observe)
                    observe.assert_not_called()
            self.save(self.roster, {'account': self.metadata})

            def remove_binding(*args, **kwargs):
                self.save(self.roster, {'account': {'key': 'alice'}})
                return []

            with self.assertRaises(InterventionRequired):
                verify(self.settings, 'alice', expected_binding=pinned, observer=remove_binding,
                       evaluator=Mock(return_value=matched()))

    def test_verified_device_must_be_the_selected_address(self):
        selected = identity.isolation.Binding('127.0.0.1:1234', 'offline', 'alice', '1' * 8, (20, 610, 280, 52))
        observe = Mock(return_value=[])
        with patch.object(identity.isolation, 'configured', return_value=selected):
            for verify in (identity.verify_account_uid, identity.guard_account_write):
                with self.subTest(verify=verify.__name__), self.assertRaisesRegex(
                        InterventionRequired, 'identity_not_verified: device differs from the selected binding'):
                    verify(self.settings, 'alice', observer=observe,
                           evaluator=Mock(return_value=matched(binding_source='verified_isolation')))
        observe.assert_not_called()

    def test_default_recognizer_uses_readonly_vision_and_only_the_digest_and_mask(self):
        self.save(self.roster, {'account': self.metadata})
        roi = (5, 10, 200, 50)
        recognizer = Mock()
        recognizer.observe_uid_frames.return_value = ['first', 'second']
        recognizer.verify_uid_frames.return_value = matched()
        with patch('maa_agent.device.vision.Vision') as vision, \
                patch.dict(sys.modules, {'maa_agent.device.recognition.uid': recognizer}):
            result = identity.verify_account_uid(self.settings, 'alice', roi=roi)
        vision.assert_called_once_with(self.settings, readonly=True)
        recognizer.observe_uid_frames.assert_called_once_with(vision.return_value, roi=roi)
        recognizer.verify_uid_frames.assert_called_once_with(
            ['first', 'second'], account='alice', expected_uid_sha256='a' * 64, expected_uid_masked='12****78',
            roi=roi, binding_source='roster')
        self.assertEqual(result, matched())

    def test_write_guard_skips_devices_for_legacy_accounts_and_blocks_unverified_writes(self):
        observe = Mock(return_value=[])
        evaluate = Mock()

        def guard():
            return identity.guard_account_write(self.settings, 'alice', observer=observe, evaluator=evaluate)

        self.save(self.roster, {'account': {'key': 'alice'}})
        self.assertIsNone(guard())
        observe.assert_not_called()
        evaluate.assert_not_called()
        self.save(self.roster, {'account': self.metadata})
        before = self.roster.read_bytes()
        for status in ('mismatch', 'occluded', 'missing', 'wrong_page', 'unbound'):
            evaluate.return_value = {'status': status, 'reason': 'unverified', 'can_write': False}
            with self.subTest(status=status), self.assertRaisesRegex(InterventionRequired, f'uid verification {status}'):
                guard()
        evaluate.return_value = matched()
        self.assertEqual(guard(), evaluate.return_value)
        self.assertEqual(self.roster.read_bytes(), before)
