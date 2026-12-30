"""Offline UID checks from the public CLI through retained account and run files."""
import io
import json
import os
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from unittest.mock import MagicMock, Mock, call, patch
from zipfile import ZipFile

from maa_agent.accounts import account, roster
from maa_agent.artifacts import observations, retention
from maa_agent.device.recognition import uid
from maa_agent.device.vision import ReadOnlyCapture, Vision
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
        self.sequence = iter(frame for status in statuses for frame in frames(status, box))

        def observe(**kwargs):
            state, self.vision.last_image = next(self.sequence)
            return {'state': state}

        self.vision.observe.side_effect = observe
        self.vision.read_words.side_effect = lambda roi, image: image

    def assert_private(self, text):
        self.assertFalse(any(digits in text for digits in (DIGITS, OTHER)), 'exposed a complete UID')


class UidCliTests(UidFixture):
    def test_auto_roi_rejects_competing_or_moved_labels_on_either_frame(self):
        self.binding.pop('uid_roi')
        self.seed()
        profile = word('ID:****', (54, 418, 104, 24))
        legacy = word('UID:****', (44, 620, 175, 24))
        for first, second in (([profile, legacy], [profile]), ([profile], [legacy, profile]),
                              ([legacy], [profile]), ([profile], [legacy])):
            with self.subTest(first=first, second=second):
                self.vision.observe.side_effect = [{'state': 'home', 'words': first},
                                                   {'state': 'home', 'words': second}]
                # Even a stale regional OCR reading matching the binding cannot settle a layout conflict.
                self.vision.read_words.side_effect = lambda roi, image: [word('ID:' + DIGITS, roi)]
                status, result = self.invoke('verify-uid')
                self.assertEqual(status, 3)
                self.assertEqual(result['error_code'], 'intervention_required')
                self.assertFalse(result.get('can_write'))
                self.assert_private(json.dumps(result))

    def test_split_id_label_above_news_survives_redaction_as_a_location_hint(self):
        self.binding.pop('uid_roi')
        self.seed()
        for label in ('ID', 'UID'):
            words = [word(label, (54, 418, 22, 24)), word(DIGITS, (82, 418, 110, 24))]
            frame, _ = uid.prepare_observation({'state': 'home', 'words': words})
            self.assert_private(json.dumps(frame))
            self.vision.observe.side_effect = [frame, frame]
            self.vision.read_words.side_effect = [words, words]
            status, result = self.invoke('verify-uid')
            self.assertEqual(status, 0, result)
            self.assertEqual(tuple(result['roi']), uid.PROFILE_UID_ROI)
            self.assert_private(json.dumps(result))

    def test_profile_id_above_news_uses_same_two_original_frames_without_relaxing_scores(self):
        self.binding.pop('uid_roi')
        self.seed()
        box = (54, 418, 104, 24)
        for digits, score, expected in ((DIGITS, .99, 'matched'), (OTHER, .99, 'mismatch'), (DIGITS, .7, 'occluded')):
            self.vision.observe.side_effect = None
            self.vision.observe.return_value = {'state': 'home', 'words': [
                word('ID:****', box), word('Breaking News', (36, 620, 170, 25), .7)]}
            self.vision.read_words.side_effect = lambda roi, image, digits=digits, score=score: [
                word('ID:' + digits, box, score)] if roi != uid.DEFAULT_HOME_UID_ROI else [
                word('Breaking News', (36, 620, 170, 25), .7)]
            self.vision.reset_mock()
            code, result = self.invoke('verify-uid')
            self.assertEqual((code, result['status']), (0 if expected == 'matched' else 3, expected))
            self.assertEqual(result['frames_checked'], 2)
            self.assertEqual(self.vision.observe.call_count, 2)
            self.assertEqual(result['can_write'], expected == 'matched')
            self.assertIn(tuple(result['roi']), uid.home_uid_rois())
            self.assert_private(json.dumps(result))
        self.vision.reset_mock()
        self.invoke('verify-uid', '--uid-roi', '20,610,280,52')
        self.assertEqual([c.args[0] for c in self.vision.read_words.call_args_list], [uid.DEFAULT_HOME_UID_ROI] * 2)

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
        for message in ('UID: ' + DIGITS, 'OCR 12345 67890', 'Framework operation failed'):
            with self.subTest(message=message):
                self.vision.observe.side_effect = RuntimeError(message)
                code, data = self.invoke('verify-uid')
                self.check_schema(data, 'error')
                self.assertEqual((code, data['error_code']), (3, 'intervention_required'))
                self.assertEqual(data['error'], 'identity_not_verified: uid recognition failed')

    def test_argument_and_runtime_errors_hide_uid_digits(self):
        for args in (('verify-uid', '--uid-roi', '20', DIGITS, '30', '50'),
                     ('verify-uid', '--uid', DIGITS), ('verify', '--expected-kills', 'ID:' + DIGITS)):
            code, data = self.invoke(*args)
            self.assertEqual(code, 2)
            self.assert_private(json.dumps(data))
        self.vision.observe.side_effect = ValueError('OCR: ' + DIGITS)
        code, data = self.invoke('observe')
        self.assertEqual(code, 2)
        self.assert_private(json.dumps(data))

    def test_account_uid_aliases_stop_before_creating_any_run(self):
        self.replace(account, 'RUNS', self.root / 'runs')
        spaced = f'{DIGITS[:4]} {DIGITS[4:]}'
        hyphen = f'{DIGITS[:4]}-{DIGITS[4:]}'
        with patch.object(account, 'check_cancel', side_effect=InterruptedError):
            for name in (DIGITS, spaced, f' {hyphen} ', 'uid_' + DIGITS, 'ID_' + DIGITS, 'my_UID-' + DIGITS,
                         'UID ' + spaced, 'UID ' + hyphen, 'ID: ' + spaced, 'my_UID-' + spaced):
                for command in ('verify-uid', 'sync-account'):
                    with self.subTest(command=command, alias=name[:6]):
                        code, data = self.invoke(command, '--account', name)
                        self.assertIn(code, (2, 3))
                        self.assert_private(json.dumps(data))
                        self.assertNotIn(spaced, json.dumps(data))
                        self.assertNotIn(hyphen, json.dumps(data))
                        self.assertFalse(account.RUNS.exists())
        self.device.assert_not_called()


class HomePrivacyTests(UidFixture):
    def setUp(self):
        super().setUp()
        os.environ['MAA_AGENT_VERIFIED_UID_ROI'] = '400,300,200,50'
        self.stack.enter_context(patch.object(retention, 'trim_cache'))
        self.home = {'state': 'home', 'recognized_text': 'ID:\n' + DIGITS + '\n' + OTHER,
                     'words': [word(DIGITS, (25, 620, 160, 22)), word(OTHER, (420, 312, 160, 22))],
                     'stage_text': ['UID: ' + OTHER], 'evidence': {'capture_error': 'OCR ' + DIGITS}}
        self.vision.observe.return_value = self.home

    def test_retention_redacts_before_splitting_raw_ocr_even_without_an_image(self):
        self.home['matches'] = {'label': {'text': 'UID: ' + DIGITS}}
        for full in (False, True):
            folder = self.root / str(full) / 'new' / 'nested'
            with self.subTest(full=full), patch.object(observations, 'full_disk_output', return_value=full):
                retained = retention.retain_observation(self.home, folder, 'before')
                self.assert_private(json.dumps(retained))
                self.assertIn('words', retained)
                saved = config.read_json(folder / 'before.json')
                self.assertEqual('words' in saved, full)
                self.assert_private(json.dumps(saved))
                if not full:
                    raw = config.read_json(folder / 'ocr_raw.json')['before']
                    self.assert_private(json.dumps(raw))
                    self.assertEqual(raw['words'], retained['words'])
                self.assertEqual(self.home['words'][0]['text'], DIGITS)

    def test_retention_keeps_non_home_diagnostics_private_and_milestones_local(self):
        folder = self.root / 'job'
        obs = {'state': 'stage_ready', 'stage_text': ['PR-D-1'], 'capture_error': 'UID: ' + OTHER,
               'matches': {'label': {'text': 'UID: ' + DIGITS}}}
        retained = retention.retain_observation(obs, folder, 'after')
        self.assert_private(json.dumps(retained))
        self.assert_private((folder / 'after.json').read_text(encoding='utf-8'))
        self.assert_private((folder / 'ocr_raw.json').read_text(encoding='utf-8'))
        self.assertEqual(retained['stage_text'], ['PR-D-1'])
        for name in ('../escape', '..\\escape', 'subdir/step', 'ocr_raw'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                retention.retain_observation(obs, folder, name)
        self.assertFalse((self.root / 'escape.json').exists())

    def test_observe_and_verify_protect_all_public_ocr_including_unsaved_frames(self):
        for args in (('observe', '--no-save', '--full'), ('observe',), ('verify',), ('verify', '--no-save', '--full')):
            with self.subTest(args=args):
                code, data = self.invoke(*args)
                self.assertEqual(code, 0)
                self.assert_private(json.dumps(data))
                self.assertEqual('words' in data, '--full' in args)
                self.assertEqual(self.home['words'][0]['text'], DIGITS)
                if '--no-save' in args:
                    self.vision.observe.assert_called_with(save=False)

    def test_saved_home_masks_both_regions_and_retains_original_image_and_ocr_for_the_caller(self):
        image, pil = MagicMock(), Mock()
        with patch.dict('sys.modules', {'PIL': pil}):
            returned = observations.save_observation(image, self.home, self.root, self.root, name='before')
        self.assertEqual(returned['words'][0]['text'], DIGITS)
        self.assertEqual(returned['screenshot'], str(self.root / 'before.png'))
        self.assert_private((self.root / 'before.json').read_text(encoding='utf-8'))
        image.__setitem__.assert_not_called()
        masked = image.copy.return_value
        masked.__setitem__.assert_any_call((slice(610, 662), slice(20, 300)), 0)
        masked.__setitem__.assert_any_call((slice(300, 350), slice(400, 600)), 0)
        pil.Image.fromarray.assert_called_once_with(masked.__getitem__.return_value)

    def test_copilot_home_preflight_and_nested_failure_evidence_are_private(self):
        self.save(self.root / 'request.json', {'context': {'kind': 'copilot', 'expected_stage': '1-7'}})
        with patch.object(runner, 'run_folder', return_value=self.root), \
                patch.object(runner, 'device_lock', return_value=nullcontext()), patch.object(runner, 'execute') as run:
            runner.worker('abc')
            run.assert_not_called()
        for name in ('before.json', 'result.json'):
            self.assert_private((self.root / name).read_text(encoding='utf-8'))
        self.assertFalse(config.read_json(self.root / 'result.json')['preflight_passed'])
        self.vision.observe.side_effect = RuntimeError('OCR ' + OTHER)
        with patch.object(runner, 'run_folder', return_value=self.root), \
                patch.object(runner, 'device_lock', return_value=nullcontext()):
            runner.worker('abc')
        self.assert_private((self.root / 'result.json').read_text(encoding='utf-8'))

    def test_capture_exception_is_private_in_failure_file_and_executor_result(self):
        process = Mock(stdout=io.BytesIO(), returncode=1)
        process.poll.return_value = 1
        with patch.object(runner.subprocess, 'Popen', return_value=process), \
                patch('maa_agent.device.vision.ReadOnlyCapture'):
            result = runner.execute(self.settings, {'tasks': []}, self.root,
                                    capture=Mock(side_effect=RuntimeError('OCR ' + OTHER)))
        self.assertIn('capture_error', result['evidence'])
        self.assert_private(json.dumps(result))
        self.assert_private((self.root / 'failure-evidence.json').read_text(encoding='utf-8'))

    def test_home_overlay_and_degraded_unknown_frames_remain_private_across_cli_disk_and_copilot(self):
        variants = (
            ('quick_menu_over_home', {'state': 'quick_menu', 'recognized_text': '首页\n收起\nID:' + DIGITS,
                                      'words': [word('首页', (30, 120, 60, 25)), word('收起', (200, 120, 60, 25)),
                                                word('ID:' + DIGITS, (25, 620, 180, 22))]}),
            ('quick_menu_without_uid_ocr', {'state': 'quick_menu', 'recognized_text': '首页\n收起',
                                            'words': [word('首页', (30, 120, 60, 25)), word('收起', (200, 120, 60, 25))]}),
            ('unknown_with_uid_label', {'state': 'unknown', 'recognized_text': 'UID: ' + DIGITS[:5] + ' ' + DIGITS[5:],
                                        'words': [word('UID:' + DIGITS, (25, 620, 180, 22))]}),
            ('unknown_with_split_roi_digits', {'state': 'unknown', 'recognized_text': DIGITS[:5] + '\n' + DIGITS[5:],
                                               'words': [word(DIGITS[:5], (25, 620, 80, 22)),
                                                         word(DIGITS[5:], (110, 620, 80, 22))]}),
            ('unknown_reversed_split_roi', {'state': 'unknown', 'recognized_text': DIGITS[5:] + '\nID:' + DIGITS[:5],
                                            'words': [word(DIGITS[5:], (122, 620, 50, 22)),
                                                      word('ID:' + DIGITS[:5], (30, 620, 90, 22))]}),
            ('unknown_extending_box', {'state': 'unknown', 'recognized_text': 'ID:' + DIGITS,
                                       'words': [word('ID:' + DIGITS, (278, 620, 160, 22))]}),
            ('unknown_spaced_home_cue', {'state': 'unknown', 'recognized_text': '公开 招募',
                                         'words': [word('招募', (1000, 479, 50, 25)), word('公开', (950, 479, 50, 25))]}),
            ('unknown_with_bare_roi_digits', {'state': 'unknown', 'recognized_text': DIGITS + '\n' + OTHER,
                                              'words': [word(DIGITS, (25, 620, 160, 22)), word(OTHER, (420, 312, 160, 22))]}),
            ('unknown_with_partial_home_labels', {'state': 'unknown', 'recognized_text': '公开招募\n干员',
                                                  'words': [word('公开招募', (952, 479, 100, 25))]}),
        )
        for label, frame in variants:
            with self.subTest(variant=label):
                self.vision.observe.return_value = frame
                for args in (('observe', '--no-save', '--full'), ('verify', '--no-save', '--full')):
                    code, data = self.invoke(*args)
                    self.assertEqual(code, 0)
                    self.assert_private(json.dumps(data))
                    if label == 'unknown_reversed_split_roi':
                        self.assertNotIn(DIGITS[:5], json.dumps(data))
                        self.assertNotIn(DIGITS[5:], json.dumps(data))
                image, pil = MagicMock(), Mock()
                with patch.dict('sys.modules', {'PIL': pil}):
                    observations.save_observation(image, frame, self.root, self.root, name=label)
                saved_text = (self.root / f'{label}.json').read_text(encoding='utf-8')
                self.assert_private(saved_text)
                if label == 'unknown_reversed_split_roi':
                    self.assertNotIn(DIGITS[:5], saved_text)
                    self.assertNotIn(DIGITS[5:], saved_text)
                masked = image.copy.return_value
                masked.__setitem__.assert_any_call((slice(610, 662), slice(20, 300)), 0)
                masked.__setitem__.assert_any_call((slice(300, 350), slice(400, 600)), 0)
                if label == 'unknown_extending_box':
                    masked.__setitem__.assert_any_call((slice(620, 642), slice(278, 438)), 0)
                run_dir = self.root / f'copilot-{label}'
                self.save(run_dir / 'request.json', {'context': {'kind': 'copilot', 'expected_stage': '1-7'}})
                with patch.object(runner, 'run_folder', return_value=run_dir), \
                        patch.object(runner, 'device_lock', return_value=nullcontext()), \
                        patch.object(runner, 'execute') as run:
                    runner.worker('abc')
                    run.assert_not_called()
                for name in ('before.json', 'result.json'):
                    text = (run_dir / name).read_text(encoding='utf-8')
                    self.assert_private(text)
                    if label == 'unknown_reversed_split_roi':
                        self.assertNotIn(DIGITS[:5], text)
                        self.assertNotIn(DIGITS[5:], text)

    def test_pixel_only_captures_mask_uid_regions_on_disk_while_preserving_in_memory_frame(self):
        class Frame:
            shape = (720, 1280, 3)

            def __init__(self):
                self.masked = set()

            def copy(self):
                return Frame()

            def __setitem__(self, region, value):
                y, x = region
                self.masked.add((x.start, y.start, x.stop, y.stop, value))

            def __getitem__(self, item):
                return self

        frame = Frame()
        controller = Mock()
        controller.post_screencap.return_value = Mock(done=True, succeeded=True, get=lambda: frame)

        # Vision.pixels(save=True) masks on disk and keeps Vision.last_image untouched.
        vision = Vision.__new__(Vision)
        vision.settings, vision.controller = self.settings, controller
        pil = Mock()
        with patch.dict('sys.modules', {'PIL': pil}):
            vision.pixels(save=True, evidence_dir=self.root)
        saved_pixels = pil.Image.fromarray.call_args.args[0]
        self.assertEqual(saved_pixels.masked, {(20, 610, 300, 662, 0), (46, 414, 260, 450, 0), (400, 300, 600, 350, 0)})
        self.assertIs(vision.last_image, frame)
        self.assertFalse(frame.masked)

        # ReadOnlyCapture.capture masks on disk and passes raw frame to inspect_frame.
        reader = ReadOnlyCapture.__new__(ReadOnlyCapture)
        reader.settings, reader.controller = self.settings, controller
        inspected = []
        pil = Mock()
        with patch.dict('sys.modules', {'PIL': pil}):
            reader.capture(self.root / 'raw.png', inspect_frame=lambda img: inspected.append(img) or {'ok': True})
        saved_raw = pil.Image.fromarray.call_args.args[0]
        self.assertEqual(saved_raw.masked, {(20, 610, 300, 662, 0), (46, 414, 260, 450, 0), (400, 300, 600, 350, 0)})
        self.assertIs(inspected[0], frame)
        self.assertFalse(frame.masked)

        # Non-copyable capture objects must never be persisted unmasked.
        class Uncopyable:
            shape = (720, 1280, 3)

            def __getitem__(self, item):
                return self

        controller.post_screencap.return_value = Mock(done=True, succeeded=True, get=Uncopyable)
        target = self.root / 'uncopyable.png'
        with patch.dict('sys.modules', {'PIL': Mock()}), self.assertRaises(ValueError):
            reader.capture(target)
        self.assertFalse(target.exists())


class OfflineAccountTests(UidFixture):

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
        if hasattr(self, 'sequence'):
            _, self.vision.last_image = next(self.sequence)
        else:
            self.vision.last_image = [word('ID:' + DIGITS, (44, 620, 175, 24))]
        digits = OTHER if self.vision.last_image and OTHER in self.vision.last_image[0]['text'] else DIGITS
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

    def test_competing_label_in_closing_pair_stops_account_publication(self):
        self.binding.pop('uid_roi')
        self.seed()
        original = {p: p.read_bytes() for p in self.folder.glob('*.json')}
        profile = word('ID:****', (54, 418, 104, 24))
        legacy = word('ID:****', (44, 620, 175, 24))
        self.vision.home.side_effect = [{'state': 'home', 'words': [profile]}] * 2
        self.vision.observe.side_effect = [{'state': 'home', 'words': [profile]},
                                           {'state': 'home', 'words': [profile, legacy]}]
        self.vision.read_words.side_effect = lambda roi, image: [word('ID:' + DIGITS, roi)]
        result = self.sync(3)
        self.assertTrue(result['uid_verification']['before']['can_write'])
        self.assertFalse(result['uid_verification']['after']['can_write'])
        self.assertEqual({p: p.read_bytes() for p in self.folder.glob('*.json')}, original)

    def test_auto_roi_cannot_switch_from_profile_to_carousel_between_scan_phases(self):
        self.binding.pop('uid_roi')
        self.seed()
        original = {p: p.read_bytes() for p in self.folder.glob('*.json')}
        profile = {'state': 'home', 'words': [word('ID:****', (54, 418, 104, 24))]}
        legacy = {'state': 'home', 'words': [word('ID:****', (44, 620, 175, 24))]}
        self.vision.home.side_effect = [profile, legacy]
        self.vision.observe.side_effect = [profile, legacy]
        self.vision.read_words.side_effect = lambda roi, image: [word('ID:' + DIGITS, roi)]
        result = self.sync(3)
        self.assertEqual(result['uid_verification']['after']['reason'], 'uid_location_changed_during_sync')
        self.assertFalse(result['uid_verification']['after']['can_write'])
        self.assertEqual({p: p.read_bytes() for p in self.folder.glob('*.json')}, original)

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
        pair = ['vision.read_words', 'vision.observe', 'vision.read_words']
        self.assertEqual([c[0] for c in sequence.mock_calls],
                         ['vision.home', *pair, 'core', 'vision.home', *pair])
        for phase in ('before', 'after'):
            report = data['uid_verification'][phase]
            self.assertEqual(report['frames_checked'], 2)
            self.assertEqual((report['status'], report['observed_uid_masked']), ('matched', '12****78'))
        self.assertTrue((self.folder / 'scan.json').is_file())
        for name in ('roster.json', 'elite2.json'):
            current = config.read_json(self.folder / name)
            self.assertEqual(current['operators'][0]['level'], 40)
            self.assertNotIn('uid', current['account'])
            self.assertTrue(self.binding.items() <= current['account'].items())
            self.assertTrue(current['account']['identity_verified'])
            self.assertIn('已绑定 UID', current['account']['description'])
        inventory = config.read_json(self.folder / 'depot.json')
        self.assertEqual(inventory['items'], {'4001': 42})
        self.assertEqual(inventory['currency_observations']['after']['lmd']['value'], 42)

    def test_foreign_currency_frame_followed_by_matching_frames_cannot_reach_depot_or_guard(self):
        self.seed()
        self.save(self.folder / 'currency-record.json', {})
        original = (self.folder / 'depot.json').read_bytes()

        def home(**kwargs):
            observation = self.home(**kwargs)
            if kwargs['name'] == foreign:
                self.vision.last_image = [word('UID:' + OTHER, (44, 620, 175, 24))]
                observation.update(words=self.vision.last_image, recognized_text='UID:' + OTHER,
                                   currency_observations={'lmd': {'value': 999}})
            return observation

        self.vision.home.side_effect = home
        for foreign in ('before', 'after'):
            with self.subTest(phase=foreign), patch('maa_agent.accounts.guard.check', return_value={'status': 'clear'}) as check:
                self.show('matched', 'matched')
                result = self.sync(3)
                self.assertFalse(result['uid_verification'][foreign]['can_write'])
                self.assertEqual(result['uid_verification'][foreign]['reason'], 'uid_changed_between_frames')
                self.assertEqual((self.folder / 'depot.json').read_bytes(), original)
                check.assert_not_called()

    def test_transient_binding_swap_at_both_checks_cannot_authorize_a_scan(self):
        self.seed()
        self.show('mismatch', 'mismatch')
        path = self.folder / 'roster.json'
        original = config.read_json(path)
        other = {**original, 'account': {**original['account'], 'uid_sha256': uid.uid_sha256(OTHER)}}
        depot = (self.folder / 'depot.json').read_bytes()

        def swap(**kwargs):
            self.save(path, other)
            return self.home(**kwargs)

        @contextmanager
        def restored_at_lock(*args):
            self.save(path, original)
            yield

        self.vision.home.side_effect = swap
        with patch.object(account, 'file_lock', side_effect=restored_at_lock):
            result = self.sync(3)
        self.assertIn('identity_not_verified', result['error'])
        self.core.assert_not_called()
        self.assertEqual((self.folder / 'depot.json').read_bytes(), depot)
        self.assertFalse((self.folder / 'scan.json').exists())

    def test_framework_error_records_a_safe_structured_verdict_for_the_failed_phase(self):
        self.seed()
        self.show('matched', 'matched')
        self.vision.read_words.side_effect = RuntimeError('Framework OCR 12345 67890')
        result = self.sync(3)
        self.assertEqual(result['error'], 'identity_not_verified: uid recognition failed')
        self.assertEqual(result['uid_verification']['before'],
                         {'status': 'error', 'can_write': False, 'reason': 'uid_recognition_failed'})
        self.core.assert_not_called()
        self.assertNotIn('12345 67890', (account.RUNS / result['run_id'] / 'result.json').read_text(encoding='utf-8'))

    def test_home_framework_failure_before_the_closing_pair_also_stops_publication(self):
        self.seed()
        self.show('matched')
        original = (self.folder / 'depot.json').read_bytes()

        def home(**kwargs):
            if kwargs['name'] == 'after':
                raise RuntimeError('Framework OCR 12345 67890')
            return self.home(**kwargs)

        self.vision.home.side_effect = home
        result = self.sync(3)
        self.assertEqual(result['error'], 'identity_not_verified: uid recognition failed')
        self.assertEqual(result['uid_verification']['after']['reason'], 'uid_recognition_failed')
        self.assertEqual((self.folder / 'depot.json').read_bytes(), original)

    def test_framework_initialization_failure_on_a_bound_account_is_a_safe_intervention(self):
        self.seed()
        self.device.side_effect = RuntimeError('Framework OCR 12345 67890')
        result = self.sync(3)
        self.assertEqual(result['error'], 'identity_not_verified: uid recognition failed')
        self.assertEqual(result['uid_verification']['before']['reason'], 'uid_recognition_failed')
        self.core.assert_not_called()

    def test_executor_nested_capture_errors_are_private(self):
        self.seed(bound=False)
        self.core.return_value['evidence'] = {'capture_error': 'framework ' + DIGITS}
        result = self.sync(0)
        self.assertIn('capture_error', result['evidence'])

    def test_home_diagnostics_and_executor_errors_keep_uid_private(self):
        self.seed()
        hyphen = f'{OTHER[:4]}-{OTHER[4:]}'
        self.vision.home.side_effect = InterventionRequired('identity_not_verified: home OCR ' + hyphen)
        data = self.sync(3)
        self.assertEqual(data['error_code'], 'intervention_required')
        self.assertNotIn(hyphen, json.dumps(data))
        self.core.assert_not_called()

        # Frame-two InterventionRequired during UID verification keeps its reason while redacting hyphenated UIDs.
        self.vision.home.side_effect = self.home
        self.vision.observe.side_effect = InterventionRequired('battle_active: saw UID ' + hyphen)
        self.vision.read_words.side_effect = lambda roi, image: [word('ID:' + DIGITS, ROI)]
        data = self.sync(3)
        self.assertEqual(data['error_code'], 'intervention_required')
        self.assertIn('battle_active:', data['error'])
        self.assertNotIn(hyphen, json.dumps(data))
        self.assertNotIn(hyphen, (account.RUNS / data['run_id'] / 'result.json').read_text(encoding='utf-8'))
        self.core.assert_not_called()

        self.vision.home.side_effect = None
        self.show('matched')
        self.vision.home.return_value = self.home(name='before')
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
            observation = self.home(name='before')
            self.vision.last_image = image
            return observation

        self.vision.observe.side_effect = observe
        self.vision.read_words.side_effect = lambda roi, image: [word('ID:' + DIGITS, ROI)]
        image.copy.return_value = Mock()
        image.copy.return_value.__setitem__ = Mock()
        with patch('maa_agent.device.vision.save_public_observation') as save:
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

    def test_unbound_custom_roi_and_date_alias_survive_sync(self):
        key = 'ops_202612'
        self.seed(key, bound=False)
        os.environ['MAA_AGENT_VERIFIED_UID_ROI'] = '[400,300,240,50]'
        result = self.sync(0, key)
        self.assertEqual(result['account'], key)
        self.assertEqual([c.kwargs['mask_uid_roi'] for c in self.vision.home.call_args_list],
                         [(400, 300, 240, 50)] * 2)

    def test_failed_publication_restores_exact_bytes_and_removes_new_files(self):
        self.seed()
        (self.folder / 'scan.json').write_bytes(b'previous scan\r\n')
        (self.folder / 'README.md').write_bytes(b'previous summary\r\n')
        files = ('scan.json', 'roster.json', 'elite2.json', 'depot.json', 'README.md')

        def contents():
            return {p.name: p.read_bytes() for p in self.folder.iterdir() if p.name in files}

        original = contents()

        def write(path, data):
            if path.name == failed:
                raise PermissionError('publish failed')
            config.write_json(path, data)

        def summary(*args):
            (self.folder / 'README.md').write_bytes(b'partial')
            raise OSError('summary failed')

        for failed in files:
            with self.subTest(failed=failed), patch.object(account, 'write_json', side_effect=write), \
                    patch.object(roster, 'write_summary', side_effect=summary):
                self.show('matched', 'matched')
                self.assertEqual(self.sync(5)['executor'], 'error')
                self.assertEqual(contents(), original)

        # Non-OSError serialization failures (e.g. unencodable surrogate or ValueError mid-publish) must keep all files intact.
        self.core.return_value['completion_events'][1]['body']['details']['data'] = {'4001\ud800': 42}
        self.show('matched', 'matched')
        self.assertEqual(self.sync(2)['executor'], 'error')
        self.assertEqual(contents(), original)

        self.core.return_value['completion_events'][1]['body']['details']['data'] = {'4001': 42}

        def bad_depot(path, data):
            if path.name == 'depot.json':
                raise UnicodeEncodeError('utf-8', '\ud800', 0, 1, 'surrogates not allowed')
            config.write_json(path, data)

        with patch.object(account, 'write_json', side_effect=bad_depot):
            self.show('matched', 'matched')
            self.assertEqual(self.sync(2)['executor'], 'error')
            self.assertEqual(contents(), original)

    def test_empty_capture_value_error_on_bound_account_is_safe_intervention_with_verdict(self):
        for phase in ('before', 'after'):
            with self.subTest(phase=phase):
                self.seed()
                self.core.reset_mock()
                original = {p: p.read_bytes() for p in self.folder.glob('*.json')}
                self.show('matched')

                def home(*, target=phase, **kwargs):
                    if kwargs['name'] == target:
                        raise ValueError('Expected normalized 1280x720 capture, received no image')
                    return self.home(**kwargs)

                self.vision.home.side_effect = home
                result = self.sync(3)
                self.assertEqual(result['error_code'], 'intervention_required')
                self.assertEqual(result['error'], 'identity_not_verified: uid recognition failed')
                self.assertEqual(result['uid_verification'][phase],
                                 {'status': 'error', 'reason': 'uid_recognition_failed', 'can_write': False})
                if phase == 'before':
                    self.core.assert_not_called()
                else:
                    self.core.assert_called_once()
                self.assertEqual({p: p.read_bytes() for p in self.folder.glob('*.json')}, original)

    def test_legacy_closing_write_stops_on_new_binding_or_replaced_inventory(self):
        path = self.folder / 'depot.json'

        def home(**kwargs):
            if kwargs['name'] == 'after':
                if change == 'binding':
                    self.save(self.folder / 'roster.json', {'account': self.binding, 'operators': [OPERATOR]})
                else:
                    latest = config.read_json(path)
                    latest.update({change: 'newer' if change == 'observed_at' else {'4001': 999}})
                    self.save(path, latest)
                expected.append(path.read_bytes())
            return self.home(**kwargs)

        self.vision.home.side_effect = home
        for change in ('binding', 'observed_at', 'items'):
            with self.subTest(change=change):
                self.seed(bound=False)
                expected = []
                self.sync(3)
                self.assertEqual(path.read_bytes(), expected[0])

    def test_cancellation_while_waiting_for_either_account_lock_prevents_that_write(self):
        @contextmanager
        def cancel_on_entry(path):
            with config.file_lock(path):
                entries.append(path)
                if len(entries) == stop:
                    next(account.RUNS.glob('*/request.json')).with_name('cancel').touch()
                yield

        for stop in (1, 2):
            with self.subTest(lock=stop), patch.object(account, 'file_lock', side_effect=cancel_on_entry):
                self.replace(account, 'RUNS', self.root / f'runs-{stop}')
                self.replace(runner, 'RUNS', account.RUNS)
                self.seed(bound=False)
                entries = []
                self.assertEqual(self.sync(1)['executor'], 'cancelled')
                depot = config.read_json(self.folder / 'depot.json')
                self.assertEqual(depot['items']['4001'], 10 if stop == 1 else 42)
                self.assertNotIn('after', depot.get('currency_observations', {}))

    def test_verified_isolation_rechecks_before_publication(self):
        self.seed('alpha', bound=False)
        self.show('matched', 'matched')
        binding = isolation.Binding('127.0.0.1:16384', 'offline', 'alpha', DIGITS, ROI)
        self.load.return_value = self.settings = replace(self.settings, device=binding.address)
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
