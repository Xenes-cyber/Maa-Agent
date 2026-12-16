"""Offline UID checks from the public CLI through retained account and run files."""
import json
import os
from contextlib import nullcontext
from unittest.mock import Mock, call, patch
from zipfile import ZipFile

from maa_agent.accounts import account, roster
from maa_agent.artifacts import retention
from maa_agent.device.recognition import uid
from maa_agent.device.vision import Vision
from maa_agent.errors import InterventionRequired
from maa_agent.execution import isolation, runner
from maa_agent.operations import support

from maa_agent import config
from tests.regression_helpers import CliTest, word

DIGITS = '12' + '3' * 6 + '78'
OTHER = '12' + '9' * 6 + '78'  # Same visible mask, different account.
ROI = (30, 600, 250, 60)
OPERATOR = {'id': 'char_a', 'name': '甲', 'own': True, 'elite': 2, 'level': 30, 'rarity': 6}


def frames(status, box):
    digits = OTHER if status == 'mismatch' else DIGITS
    score = .7 if status == 'occluded' else .99
    for prefix in ('ID:', 'UID：'):
        if status == 'wrong_page' and prefix == 'UID：':
            yield 'operator_select', []
        else:
            yield 'home', [] if status == 'missing' else [word(prefix + digits, box, score)]


class UidFixture(CliTest):
    def setUp(self):
        super().setUp()
        self.stack.enter_context(patch.dict(os.environ, {'MAA_AGENT_CONTROL_SCOPE': 'global',
                                                        'MAA_AGENT_VERIFIED_UID_ROI': ''}))
        self.replace(account, 'DATA', self.root)
        self.load = self.stack.enter_context(patch.object(config.Settings, 'load', return_value=self.settings))
        self.device = self.stack.enter_context(patch('maa_agent.device.vision.Vision'))
        self.vision = self.device.return_value
        self.lock = self.stack.enter_context(patch.object(account, 'device_lock', return_value=nullcontext()))
        self.cli_lock = self.stack.enter_context(patch('maa_agent.cli.device_lock'))
        self.folder = account.account_folder()
        self.binding = {'uid_sha256': uid.uid_sha256(DIGITS), 'uid_masked': '12****78', 'uid_roi': list(ROI)}

    def seed(self, key='current', *, bound=True):
        folder = account.account_folder(key)
        metadata = {'key': key, **(self.binding if bound else {})}
        self.save(folder / 'roster.json', {'account': metadata, 'scan_complete': True, 'operators': [OPERATOR]})
        self.save(folder / 'depot.json', {'account': key, 'scan_complete': True, 'items': {'4001': 10}})

    def show(self, *statuses, box=(44, 620, 175, 24)):
        self.statuses = statuses
        sequence = iter(frame for status in statuses for frame in frames(status, box))

        def observe(**kwargs):
            state, self.vision.last_image = next(sequence)
            return {'state': state}

        self.vision.observe.side_effect = observe
        self.vision.read_words.side_effect = lambda roi, image: image

    def assert_private(self, text):
        self.assertFalse(any(digits in text for digits in (DIGITS, OTHER)), 'exposed a complete UID')


class UidCliTests(UidFixture):
    def check_schema(self, data, name='verify-uid'):
        self.assert_private(json.dumps(data))
        code, schema = self.invoke('schema', name)
        self.assertEqual(code, 0)
        self.assertLessEqual(set(schema['required']), data.keys())
        try:
            import jsonschema
        except ImportError:
            return
        jsonschema.Draft202012Validator(schema).validate(data)

    def test_read_only_home_verdicts_and_schema(self):
        for status in ('matched', 'mismatch', 'occluded', 'missing', 'wrong_page', 'unbound'):
            with self.subTest(status=status):
                self.seed(bound=status != 'unbound')
                path = self.folder / 'roster.json'
                original = path.read_bytes()
                self.device.reset_mock()
                self.show(status)
                code, data = self.invoke('verify-uid')
                self.assertEqual(code, 0 if status == 'matched' else 3)
                self.check_schema(data)
                self.assertEqual((data['account'], data['status'], data['frames_checked']), ('current', status, 2))
                self.assertIs(data['can_write'], status == 'matched')
                self.assertIs(data['game_input'], False)
                if status != 'matched':
                    self.assertEqual(data['error_code'], 'intervention_required')
                if status in ('matched', 'mismatch', 'unbound'):
                    self.assertEqual(data['observed_uid_masked'], '12****78')
                self.assertEqual(data['expected_uid_masked'], None if status == 'unbound' else '12****78')
                self.assertEqual(data['roi'], list(uid.DEFAULT_HOME_UID_ROI if status == 'unbound' else ROI))
                self.assertEqual(path.read_bytes(), original)
                self.device.assert_called_once_with(self.settings, readonly=True)
                self.assertEqual(self.vision.observe.call_args_list,
                                 [call(save=False, detail='state', maintain_cache=False)] * 2)
                self.vision.home.assert_not_called()
                self.vision.controller.post_click.assert_not_called()
        self.lock.assert_not_called()
        self.cli_lock.assert_not_called()

    def test_explicit_roi_overrides_named_roster_for_both_frames(self):
        self.seed('alpha')
        custom = (400, 300, 200, 50)
        for value in ('400,300,200,50', '[400, 300, 200, 50]'):
            with self.subTest(value=value):
                self.show('matched', box=custom)
                self.vision.reset_mock()
                code, data = self.invoke('verify-uid', '--account', 'alpha', '--uid-roi', value)
                self.assertEqual(code, 0)
                self.check_schema(data)
                self.assertEqual((data['account'], data['roi']), ('alpha', list(custom)))
                self.assertEqual([c.args[0] for c in self.vision.read_words.call_args_list], [custom, custom])

    def test_bad_roi_uses_argument_error_before_device_setup(self):
        for value in ('', '1,2', '[1,2,true,4]', '0,0,501,40', 'ID:' + DIGITS):
            with self.subTest():
                code, data = self.invoke('verify-uid', '--uid-roi', value)
                self.check_schema(data, 'error')
                self.assertEqual((code, data['error_code']), (2, 'bad_arguments'))
        self.load.assert_not_called()
        self.device.assert_not_called()

    def test_ocr_failure_uses_the_error_contract_without_its_raw_text(self):
        self.seed()
        self.vision.observe.side_effect = RuntimeError('UID: ' + DIGITS)
        code, data = self.invoke('verify-uid')
        self.check_schema(data, 'error')
        self.assertEqual((code, data['error_code']), (3, 'intervention_required'))

    def test_bound_account_local_commands_stay_offline(self):
        self.seed()
        evidence = self.save(self.root / 'evidence.json', {'skill_level': 7})
        plan = self.save(self.root / 'plan.json', {'operator': '甲', 'level': 30})
        self.save(self.root / 'character_table.json',
                  {'char_a': {'name': '甲', 'phases': [{'maxLevel': 60}] * 3, 'skills': []}})
        self.save(self.root / 'item_table.json', {'items': {}, 'expItems': {}})
        self.save(self.root / 'building_data.json', {})
        self.save(self.root / 'gamedata_const.json', {})
        with patch.object(uid, 'observe_uid_frames') as sample:
            for args, expected in (
                (('record-operator', '甲', '--facts', evidence, '--evidence', evidence), 'updated'),
                (('plan-training', plan, '--game-data', self.root), 'covered'),
                (('inspect-missing', '--dry-run', '--game-data', self.root), 'preview'),
            ):
                with self.subTest(command=args[0]):
                    code, data = self.invoke(*args)
                    self.assertEqual(code, 0, data)
                    self.assertEqual(data['status'], expected)
            sample.assert_not_called()
        self.load.assert_not_called()
        self.device.assert_not_called()
        self.lock.assert_not_called()
        self.cli_lock.assert_not_called()


class SyncUidTests(UidFixture):
    def setUp(self):
        super().setUp()
        self.replace(account, 'RUNS', self.root / 'runs')
        self.replace(runner, 'RUNS', account.RUNS)
        self.replace(runner, 'RUNTIME', self.root / 'runtime')
        self.replace(roster, 'CATALOG', self.save(self.root / 'catalog.json',
                     {'source': 'fixture', 'retrieved_at': 'now', 'operators': {}}))
        self.stack.enter_context(patch.object(retention, 'trim_cache'))
        self.stack.enter_context(patch.object(support, 'diagnose', return_value={
            'checks': [], 'system': 'Windows', 'architecture': 'AMD64', 'python': '3.13'}))
        operators = {'what': 'OperBoxInfo', 'details': {'done': True, 'all_opers': [],
                     'own_opers': [{**OPERATOR, 'level': 40}]}}
        depot = {'what': 'DepotInfo', 'details': {'done': True, 'data': {'4001': 42}}}
        self.core = self.stack.enter_context(patch.object(account, 'execute_core', return_value={
            'executor': 'completed', 'completion_events': [{'body': operators}, {'body': depot}]}))
        self.vision.home.side_effect = self.home

    def home(self, *, name, **kwargs):
        statuses = getattr(self, 'statuses', ('unbound',))
        digits = OTHER if statuses[0 if name == 'before' else -1] == 'mismatch' else DIGITS
        return {'state': 'home', 'recognized_text': 'ID:\n' + digits,
                'words': [word('ID:', (30, 610, 40, 30)), word(digits, (80, 610, 140, 30))],
                'currency_observations': {'lmd': {'value': 10 if name == 'before' else 42}}}

    def sync(self, expected, key='current'):
        code, result = self.invoke('sync-account', '--account', key)
        self.assert_private(json.dumps(result))
        self.assertEqual(code, expected, result.get('error'))
        run = account.RUNS / result['run_id']
        for path in (*run.glob('*.json'), *account.account_folder(key).glob('*.json')):
            self.assert_private(path.read_text(encoding='utf8'))
        saved = config.read_json(run / 'result.json')
        self.assertEqual(saved.get('uid_verification'), result.get('uid_verification'))
        code, report = self.invoke('support-bundle', result['run_id'], '--output', run / 'support.zip')
        self.assertEqual(code, 0, report)
        with ZipFile(report['file']) as archive:
            self.assertEqual(sorted(archive.namelist()), ['doctor.json', 'why.json'])
            for name in archive.namelist():
                self.assert_private(archive.read(name).decode())
            self.assertEqual(json.loads(archive.read('why.json'))['kind'], 'account-sync')
        return result

    def test_unverified_scan_keeps_every_account_file(self):
        for phase, statuses in (('before', ('mismatch', 'occluded', 'missing', 'wrong_page')),
                                ('after', ('mismatch', 'wrong_page'))):
            for status in statuses:
                with self.subTest(phase=phase, status=status):
                    self.seed()
                    self.core.reset_mock()
                    self.device.reset_mock()
                    original = {p: p.read_bytes() for p in self.folder.glob('*.json')}
                    self.show(*(['matched'] if phase == 'after' else []), status)
                    result = self.sync(3)
                    self.assertEqual(result['error_code'], 'intervention_required')
                    self.assertIn('identity_not_verified:', result['error'])
                    self.assertEqual(result['uid_verification'][phase]['status'], status)
                    if phase == 'before':
                        self.core.assert_not_called()
                    else:
                        self.core.assert_called_once()
                        self.assertEqual(result['uid_verification']['before']['status'], 'matched')
                    self.assertEqual({p: p.read_bytes() for p in self.folder.glob('*.json')}, original)
                    self.device.assert_called_once_with(self.settings)

    def test_matching_both_times_reuses_vision_and_publishes_once_verified(self):
        self.seed()
        self.show('matched', 'matched')
        sequence = Mock()
        sequence.attach_mock(self.vision, 'vision')
        sequence.attach_mock(self.core, 'core')
        data = self.sync(0)
        self.assertEqual(data['executor'], 'completed')
        self.device.assert_called_once_with(self.settings)
        self.assertEqual([c.kwargs['name'] for c in self.vision.home.call_args_list], ['before', 'after'])
        pair = ['vision.observe', 'vision.read_words'] * 2
        self.assertEqual([c[0] for c in sequence.mock_calls],
                         ['vision.home', *pair, 'core', 'vision.home', *pair])
        for phase in ('before', 'after'):
            report = data['uid_verification'][phase]
            self.assertEqual((report['status'], report['observed_uid_masked']), ('matched', '12****78'))
        self.assertTrue((self.folder / 'scan.json').is_file())
        for name in ('roster.json', 'elite2.json'):
            current = config.read_json(self.folder / name)
            self.assertEqual(current['operators'][0]['level'], 40)
            self.assertNotIn('uid', current['account'])
            self.assertTrue(self.binding.items() <= current['account'].items())
        inventory = config.read_json(self.folder / 'depot.json')
        self.assertEqual(inventory['items'], {'4001': 42})
        self.assertEqual(inventory['currency_observations']['after']['lmd']['value'], 42)

    def test_home_diagnostics_and_executor_errors_keep_uid_private(self):
        self.seed()
        self.vision.home.side_effect = InterventionRequired('identity_not_verified: home OCR ' + OTHER)
        self.assertEqual(self.sync(3)['error_code'], 'intervention_required')
        self.core.assert_not_called()

        self.vision.home.side_effect = None
        self.vision.home.return_value = {'state': 'home', 'recognized_text': 'ID:\n ' + DIGITS}
        self.show('matched')
        self.core.return_value = {'executor': 'failed', 'error': 'OCR UID: ' + DIGITS}
        self.assertEqual(self.sync(2)['native_executor'], 'failed')

    def test_new_roster_binding_mid_scan_cannot_authorize_publication(self):
        self.seed()
        self.show('matched', 'mismatch')
        path = self.folder / 'roster.json'
        changed = config.read_json(path)
        changed['account']['uid_sha256'] = uid.uid_sha256(OTHER)
        depot = (self.folder / 'depot.json').read_bytes()

        def scan(*args):
            self.save(path, changed)
            return self.core.return_value

        self.core.side_effect = scan
        self.assertIn('identity_not_verified:', self.sync(3)['error'])
        self.assertTrue(config.read_json(path) == changed)
        self.assertEqual((self.folder / 'depot.json').read_bytes(), depot)
        self.assertFalse((self.folder / 'scan.json').exists())

    def test_sync_masks_the_image_before_saving_home_evidence(self):
        self.seed()
        self.show('matched', 'matched')
        image = Mock()
        self.vision.home.side_effect = lambda **kwargs: Vision.home(self.vision, **kwargs)
        self.vision.readonly = False
        sample = self.vision.observe.side_effect

        def observe(**kwargs):
            if kwargs.get('detail') == 'state':
                return sample(**kwargs)
            self.assertIs(kwargs.get('save'), False)
            self.vision.last_image = image
            return self.home(name='before')

        self.vision.observe.side_effect = observe
        image.copy.return_value = Mock()
        image.copy.return_value.__setitem__ = Mock()
        with patch('maa_agent.device.vision.save_observation') as save:
            self.sync(0)
            self.assertEqual(save.call_count, 2)
            for saved in save.call_args_list:
                self.assertIs(saved.args[0], image.copy.return_value)
                self.assert_private(json.dumps(saved.args[1]))
        image.copy.return_value.__setitem__.assert_any_call((slice(600, 660), slice(30, 280)), 0)

    def test_unbound_legacy_scan_keeps_its_order_and_binding_absent(self):
        self.seed(bound=False)
        at_home = []

        def home(**kwargs):
            at_home.append((kwargs['name'], (self.folder / 'scan.json').is_file()))
            return self.home(**kwargs)

        self.vision.home.side_effect = home
        with patch.object(uid, 'observe_uid_frames') as sample:
            result = self.sync(0)
            sample.assert_not_called()
        self.assertEqual(at_home, [('before', False), ('after', True)])
        self.assertNotIn('uid_verification', result)
        self.assertFalse(self.binding.keys() & config.read_json(self.folder / 'roster.json')['account'].keys())

    def test_verified_isolation_rechecks_before_publication(self):
        self.seed('alpha', bound=False)
        self.show('matched', 'matched')
        binding = isolation.Binding('127.0.0.1:16384', 'offline', 'alpha', DIGITS, ROI)
        folder = account.account_folder('alpha')

        def verify(settings, active):
            self.assertEqual(active, binding)
            self.assertFalse((folder / 'scan.json').exists())

        with patch.object(isolation, 'configured', return_value=binding), isolation.activate(binding), \
                patch.object(isolation, 'verify', side_effect=verify) as recheck:
            result = self.sync(0, 'alpha')
        recheck.assert_called_once_with(self.settings, binding)
        self.assertEqual(result['uid_verification']['after']['binding_source'], 'verified_isolation')
        self.assertIn('verified_binding', config.read_json(folder / 'depot.json'))
        self.assertFalse(self.binding.keys() & config.read_json(folder / 'roster.json')['account'].keys())
