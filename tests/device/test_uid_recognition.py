"""Read-only home UID recognition with synthetic, in-memory OCR words."""
import json
import unittest
from unittest.mock import Mock, call

from maa_agent.device.recognition import uid
from maa_agent.execution.isolation import Binding

from tests.regression_helpers import word

ROI = (20, 610, 280, 52)
BOX = (24, 620, 210, 26)
DIGITS = ''.join(('12', '3456', '78'))
SAME_MASK = ''.join(('12', '9000', '78'))
OTHER = ''.join(('98', '7654', '32'))
MASK = '12****78'


def home(digits=DIGITS):
    return 'home', [word(f'UID: {digits}', BOX)]


class UidToolsTests(unittest.TestCase):
    def test_normalization_and_mask_use_ascii_digits_and_fixed_width(self):
        for length in (6, 8, 16):
            digits = '12' + '0' * (length - 4) + '78'
            with self.subTest(length=length):
                self.assertTrue(uid.normalize_uid(f' \t{digits}\n') == digits)
                self.assertEqual(uid.mask_uid(digits), MASK)
                self.assertTrue(uid.UID_DIGITS_RE.fullmatch(digits))
        self.assertRegex(MASK, uid.UID_MASKED_RE)
        for invalid in ('02****78', '12***78', '12*****78', '12****７８'):
            self.assertNotRegex(invalid, uid.UID_MASKED_RE)

    def test_binding_digest_agrees_with_verified_isolation(self):
        binding = Binding('offline', 'fixture', 'alpha', DIGITS, ROI)
        digest = uid.uid_sha256(f' {DIGITS} ')
        self.assertRegex(digest, r'^[0-9a-f]{64}$')
        self.assertTrue(digest == binding.account_id)
        self.assertEqual(uid.mask_uid(f'\t{DIGITS} '), MASK)

    def test_invalid_uid_errors_keep_the_original_text_private(self):
        for raw in ('', '12345', '1' * 17, '0' + DIGITS, '１' + DIGITS, DIGITS + '９',
                    'ID: ' + DIGITS, DIGITS + '!', '12 345 678', None):
            self.assertIsNone(uid.normalize_uid(raw))
            for convert in (uid.uid_sha256, uid.mask_uid):
                with self.assertRaises(ValueError) as error:
                    convert(raw)
                self.assertFalse(raw and raw in str(error.exception))
                self.assertFalse(DIGITS in str(error.exception))

    def test_redaction_preserves_case_spacing_and_unrelated_text(self):
        text = f'account uId ：\t{DIGITS}, ID:{OTHER}; id {SAME_MASK} / ID: 123'
        redacted = uid.redact_uid_text(text)
        self.assertFalse(any(value in redacted for value in (DIGITS, OTHER, SAME_MASK)))
        self.assertEqual(redacted, 'account uId ：\t12****78, ID:98****32; id 12****78 / ID: 123')
        self.assertEqual(uid.redact_uid_text(redacted), redacted)
        self.assertEqual(uid.redact_uid_text('saw UID 1234-5678 on 2026-12-16 and 1234-5678'),
                         'saw UID 12****78 on 2026-12-16 and ****')
        self.assertEqual(uid.redact_uid_text('at 2026-12-16 14:28:03'), 'at 2026-12-16 14:28:03')
        self.assertEqual(uid.redact_uid_text('数据已更新，请同步 2026-12-16'), '数据已更新，请同步 2026-12-16')
        self.assertEqual(uid.redact_uid_text('at 2026-12-16 14:28:03 saw 1234-5678'),
                         'at 2026-12-16 14:28:03 saw ****')
        for extended in ('2026-12-16-78', '2026-12-16-1234', '12-2026-12-16', '2026-12-16 - 78', '78 - 2026-12-16'):
            self.assertEqual(uid.redact_uid_text(extended), '****')
            self.assertTrue(uid.has_uid_in_text(extended))
        self.assertEqual(uid.redact_uid_text('2026-12-16 - 2026-12-18'), '2026-12-16 - 2026-12-18')
        for words in (
            [{'text': '2026-12-16', 'box': [190, 620, 108, 22], 'score': .99}, {},
             {'text': '-78', 'box': [301, 620, 40, 22], 'score': .99}],
            ({'text': '2026-12-16', 'box': [190, 620, 108, 22], 'score': .99}, {},
             {'text': '-78', 'box': [301, 620, 40, 22], 'score': .99}),
        ):
            structured = {'diagnostics': {'words': words}}
            self.assertTrue(uid.has_uid_in_value(structured))
            redacted_payload = uid.redact_diagnostics(structured)
            self.assertIs(type(redacted_payload['diagnostics']['words']), type(words))
            self.assertNotIn('2026-12-16', json.dumps(redacted_payload))
            self.assertNotIn('-78', json.dumps(redacted_payload))

    def test_nested_diagnostics_hide_bare_and_split_ocr_without_changing_task_facts(self):
        split = DIGITS[:4] + ' ' + DIGITS[4:]
        original = {'run_id': 'abc123456def', 'account': 'ops_202612',
                    'observed_at': '2026-12-13T09:30:00.123456Z',
                    'before': {'state': 'home', 'words': home()[1], 'recognized_text': 'ID:\n' + OTHER},
                    'evidence': [{'capture_error': 'OCR ' + split}, {'error': 'read ' + OTHER}],
                    'detail': {'message': 'UID: ' + DIGITS}}
        safe = uid.redact_diagnostics(original)
        self.assertFalse(any(raw in json.dumps(safe) for raw in (DIGITS, OTHER, split)))
        self.assertIn(MASK, safe['detail']['message'])
        self.assertEqual(original['evidence'][0]['capture_error'], 'OCR ' + split)
        for key in ('run_id', 'account', 'observed_at'):
            self.assertEqual(safe[key], original[key])
        self.assertNotIn(OTHER, uid.redact_uid_text('bad --uid-roi ' + OTHER))

    def test_roi_accepts_csv_json_and_exact_screen_edges(self):
        self.assertEqual(uid.DEFAULT_HOME_UID_ROI, ROI)
        self.assertEqual(uid.MIN_UID_CONFIDENCE, .9)
        for roi in (ROI, (0, 0, 500, 110), (780, 610, 500, 110), (1279, 719, 1, 1)):
            self.assertEqual(uid.validate_uid_roi(list(roi)), roi)
            self.assertEqual(uid.parse_uid_roi(', '.join(map(str, roi))), roi)
            self.assertEqual(uid.parse_uid_roi(f' {json.dumps(roi)} '), roi)

    def test_roi_requires_four_real_integers_in_bounds(self):
        for roi in (None, '1234', (), (20, 610, 280), (*ROI, 1), (True, 0, 10, 10),
                    (0, 0, 1.0, 1), (0, 0, 1, '1'), (-1, 0, 1, 1), (0, -1, 1, 1),
                    (0, 0, 0, 1), (0, 0, 1, 0), (0, 0, 501, 1), (0, 0, 1, 111),
                    (781, 0, 500, 1), (0, 611, 1, 110)):
            with self.subTest(roi=roi), self.assertRaises(ValueError):
                uid.validate_uid_roi(roi)
        for text in ('', '20,610,280', '20,610,280,52,', '[1,2,3,true]', '20,610,2.5,52',
                     '20,610,280,111', f'ID: {DIGITS},0,1,1', f'[{DIGITS},0,1,1]'):
            with self.assertRaises(ValueError) as error:
                uid.parse_uid_roi(text)
            self.assertFalse(DIGITS in str(error.exception))


class UidFrameTests(unittest.TestCase):
    def read(self, state, words, **options):
        result = uid.read_frame_uid(state, words, **options)
        encoded = json.dumps(result)
        self.assertFalse(any(value in encoded for value in (DIGITS, OTHER, SAME_MASK)))
        self.assertEqual(set(result), {'status', 'reason', 'page_state', 'roi', 'uid_sha256', 'uid_masked'})
        self.assertEqual(result['page_state'], state)
        self.assertEqual(result['roi'], list(options.get('roi', ROI)))
        if result['status'] != 'ok':
            self.assertIsNone(result['uid_sha256'])
            self.assertIsNone(result['uid_masked'])
        return result

    def test_full_and_split_labels_are_read_left_to_right(self):
        for words in ([word('ID:' + DIGITS, BOX, .9)], [word('uid： ' + DIGITS, ROI)],
                      [word('iD ' + DIGITS, BOX), word('other', (300, 620, 10, 20), .1)],
                      [word(DIGITS, (85, 620, 150, 20)), word('UID:', (25, 620, 50, 20))],
                      [word(' 56 78 ', (135, 620, 60, 20)), word(' Uid ', (25, 620, 35, 20)),
                       word('：12 34 ', (65, 620, 65, 20))]):
            result = self.read('home', words)
            self.assertEqual((result['status'], result['reason']), ('ok', 'uid_observed'))
            self.assertEqual(result['uid_masked'], MASK)
            self.assertTrue(result['uid_sha256'] == uid.uid_sha256(DIGITS))

    def test_minimum_and_maximum_length_labels_retain_the_same_mask_width(self):
        for length in (6, 16):
            digits = '12' + '3' * (length - 4) + '78'
            result = self.read(*home(digits))
            self.assertFalse(digits in json.dumps(result))
            self.assertEqual(result['status'], 'ok')
            self.assertEqual(result['uid_masked'], MASK)

    def test_split_digits_require_one_line_and_distinct_horizontal_positions(self):
        start = word('UID: ' + DIGITS[:6], (24, 612, 130, 20))
        for box in ((160, 637, 70, 20), (160, 626, 70, 20), (50, 614, 70, 20)):
            with self.subTest(box=box):
                self.assertEqual(self.read('home', [start, word('7890', box)])['status'], 'occluded')
        aligned = [word('7890', (153, 614, 70, 20)), start]
        self.assertEqual(self.read('home', aligned)['status'], 'ok')

    def test_touching_edges_and_malformed_boxes_supply_no_reading(self):
        boxes = (None, [], [24, 620, 30], [24, 620, '50', 20], [24, 620, 0, 10], [24, 620, 5, -1],
                 [0, 620, 20, 10], [300, 620, 20, 10], [20, 600, 10, 10], [20, 662, 10, 10])
        words = [{**word('ID:' + DIGITS), 'box': box} for box in boxes]
        for empty in ([], [{}], words):
            result = self.read('home', empty)
            self.assertEqual((result['status'], result['reason']), ('missing', 'uid_missing_in_roi'))

    def test_partial_overlap_on_any_side_blocks_a_valid_label(self):
        for box in ((19, 620, 2, 10), (299, 620, 2, 10), (24, 609, 30, 2), (24, 661, 30, 2)):
            for words in ([word('ID:' + DIGITS, box)], [*home()[1], word('!', box)]):
                self.assertEqual(self.read('home', words)['status'], 'occluded')

    def test_weak_incomplete_or_competing_evidence_is_occluded(self):
        for text in ('ID: 123', DIGITS, 'note UID: ' + DIGITS, 'UID:' + DIGITS + ' next', '公告',
                     'ID:0' + DIGITS, 'ID:１' + DIGITS, 'İD:' + DIGITS, 'ID:' + '1' * 17,
                     f'UID:{DIGITS} ID:{OTHER}', f'UID:{DIGITS} {OTHER}'):
            self.assertEqual(self.read('home', [word(text, BOX)])['status'], 'occluded')
        for words in ([word('ID:', (20, 620, 40, 20), .899), word(DIGITS, (70, 620, 90, 20))],
                      [word('ID:' + DIGITS, BOX, .899)],
                      [word('ID:' + DIGITS, BOX, float('nan'))],
                      [word('ID:' + DIGITS, BOX, True)],
                      [word('ID:' + DIGITS, BOX, None)],
                      [word('ID:' + DIGITS, (20, 620, 110, 20)), word(OTHER, (135, 620, 100, 20))],
                      [word(part, (25 + i * 50, 620, 48, 20))
                       for i, part in enumerate(('ID', ':', DIGITS[:4], DIGITS[4:]))]):
            self.assertEqual(self.read('home', words)['status'], 'occluded')

    def test_page_precedes_words_and_roi_precedes_page(self):
        result = self.read('formation', home()[1])
        self.assertEqual((result['status'], result['reason']), ('wrong_page', 'page_not_home:formation'))
        with self.assertRaises(ValueError):
            uid.read_frame_uid('formation', [], (0, 0, 1280, 720))


class UidVerificationTests(unittest.TestCase):
    def verify(self, frames, expected=DIGITS, **options):
        digest = uid.uid_sha256(expected) if expected else None
        result = uid.verify_uid_frames(frames, expected_uid_sha256=digest, **options)
        encoded = json.dumps(result)
        for digits in (DIGITS, OTHER, SAME_MASK):
            self.assertFalse(digits in encoded or uid.uid_sha256(digits) in encoded)
        self.assertEqual(set(result), {'account', 'status', 'can_write', 'reason', 'page_states',
                                       'observed_uid_masked', 'expected_uid_masked', 'frames_checked',
                                       'roi', 'game_input', 'binding_source'})
        self.assertIs(result['game_input'], False)
        self.assertIs(result['can_write'], result['status'] == 'matched')
        self.assertEqual(result['page_states'], [state for state, _ in frames])
        self.assertEqual(result['frames_checked'], len(frames))
        self.assertEqual(result['roi'], list(options.get('roi', ROI)))
        self.assertEqual(result['binding_source'], options.get('binding_source', 'none'))
        self.assertEqual(result['account'], options.get('account', 'current'))
        return result

    def test_stable_matching_frames_use_observed_mask_when_binding_omits_it(self):
        frames = [home(), ('home', [word('ID：' + DIGITS, BOX)])]
        result = self.verify(frames, account='alpha', binding_source='verified_isolation')
        self.assertEqual((result['status'], result['reason']), ('matched', 'uid_matched'))
        self.assertEqual(result['observed_uid_masked'], MASK)
        self.assertEqual(result['expected_uid_masked'], MASK)

    def test_conflict_uses_exact_identity_even_for_identical_masks(self):
        for digits, mask in ((SAME_MASK, MASK), (OTHER, '98****32')):
            result = self.verify([home(), home()], digits, expected_uid_masked=mask, binding_source='roster')
            self.assertEqual((result['status'], result['reason']), ('mismatch', 'uid_mismatch'))
            self.assertEqual(result['observed_uid_masked'], MASK)
            self.assertEqual(result['expected_uid_masked'], mask)
        result = self.verify([home(), home()], OTHER, expected_uid_masked=OTHER)
        self.assertIsNone(result['expected_uid_masked'])

    def test_contradictory_binding_mask_blocks_an_exact_identity_match(self):
        result = self.verify([home(), home()], expected_uid_masked='98****32', binding_source='roster')
        self.assertEqual((result['status'], result['reason']), ('mismatch', 'binding_mask_mismatch'))
        self.assertIs(result['can_write'], False)

    def test_unbound_account_has_only_the_observed_mask(self):
        result = self.verify([home(), home()], None, expected_uid_masked='98****32')
        self.assertEqual((result['status'], result['reason']), ('unbound', 'account_uid_unbound'))
        self.assertEqual(result['observed_uid_masked'], MASK)
        self.assertIsNone(result['expected_uid_masked'])

    def test_all_frames_must_agree_before_exposing_a_mask(self):
        for frames, reason in (([], 'insufficient_frames'), ([home()], 'insufficient_frames'),
                               ([('battle', []), ('unknown', [])], 'page_not_home'),
                               ([home(), ('battle', [])], 'page_changed_during_check'),
                               ([home(), home(SAME_MASK)], 'uid_changed_between_frames'),
                               ([home(), home(), home(OTHER)], 'uid_changed_between_frames')):
            with self.subTest(reason=reason):
                result = self.verify(frames)
                self.assertEqual((result['status'], result['reason']), ('wrong_page', reason))
                self.assertIsNone(result['observed_uid_masked'])

    def test_wrong_page_precedes_occlusion_then_missing_then_binding(self):
        missing = ('home', [])
        covered = ('home', [word('公告', BOX)])
        for frames, status in (([home(), missing], 'missing'), ([missing, covered], 'occluded'),
                               ([covered, home()], 'occluded'), ([covered, missing, ('battle', [])], 'wrong_page')):
            result = self.verify(frames, None)
            self.assertEqual(result['status'], status)
            self.assertIsNone(result['observed_uid_masked'])

    def test_custom_roi_and_score_apply_to_every_frame(self):
        roi = (700, 30, 200, 40)
        frames = [('home', [word('ID:' + DIGITS, roi, score)]) for score in (.99, .93)]
        self.assertEqual(self.verify(frames)['status'], 'missing')
        self.assertEqual(self.verify(frames, roi=roi, min_score=.93)['status'], 'matched')
        self.assertEqual(self.verify(frames, roi=roi, min_score=.94)['status'], 'occluded')


class UidSamplerTests(unittest.TestCase):
    def test_reads_only_the_current_home_image_with_saving_and_cache_disabled(self):
        vision = Mock(spec=['observe', 'read_words', 'last_image'])
        first, middle, last = object(), object(), object()
        observations = iter([('home', first), ('battle', middle), ('home', last)])

        def observe(**kwargs):
            state, vision.last_image = next(observations)
            return {'state': state}

        vision.observe.side_effect = observe
        vision.read_words.side_effect = [home()[1], home(OTHER)[1]]
        roi = (10, 600, 300, 70)
        frames = uid.observe_uid_frames(vision, roi=roi, count=3)
        capture = call.observe(save=False, detail='state', maintain_cache=False)
        self.assertEqual(vision.mock_calls, [capture, call.read_words(roi, image=first), capture,
                                             capture, call.read_words(roi, image=last)])
        self.assertEqual(frames[1], ('battle', []))
        self.assertTrue(frames[0] == home() and frames[2] == home(OTHER))

    def test_sampler_validates_before_observing(self):
        vision = Mock()
        for options in ({'count': 1}, {'count': 0}, {'roi': (20, 610, 501, 52)}):
            with self.assertRaises(ValueError):
                uid.observe_uid_frames(vision, **options)
        self.assertEqual(vision.mock_calls, [])
