import io
import json
from contextlib import nullcontext
from unittest.mock import patch

from maa_agent.accounts import roster
from maa_agent.device import labels, ui_session
from maa_agent.device.recognition.sanity import home_sanity, home_sanity_extended_roi

from tests.regression_helpers import IsolatedTest, word


class FrameVision:
    def __init__(self):
        self.clicked = []
        self.observations = 0
        self.words = [word('Reset', (300, 300, 100, 30))]

    def observe(self, **options):
        self.observations += 1
        return {'state': 'navigable_page', 'words': self.words, 'stage_text': ['Reset']}

    def click_match(self, target):
        self.clicked.append(target)


class UiProtocolRegressions(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.replace(ui_session, 'RUNS', self.root / 'runs')
        self.replace(roster, 'CATALOG', self.root / 'catalog.json')
        self.stack.enter_context(patch.object(ui_session, 'device_lock', side_effect=lambda settings: nullcontext()))
        self.stack.enter_context(patch.object(ui_session, 'retention_scope', side_effect=lambda *args: nullcontext()))
        self.stack.enter_context(patch('maa_agent.accounts.guard.assert_clear'))
        self.vision = FrameVision()

    def run_session(self, source, stop=False):
        output = io.StringIO()
        result = ui_session.session(self.settings, vision=self.vision, input_stream=io.StringIO(source),
                                    output_stream=output, stop_on_error=stop)
        return result, [json.loads(line) for line in output.getvalue().splitlines()]

    def click(self, **fields):
        return {'action': 'clickword', 'text': 'Reset', 'roi': [200, 200, 400, 200],
                'before': [{'text': 'Reset'}], **fields}

    def test_blank_jsonl_lines_are_ignored_under_stop_policy(self):
        source = '\ufeff\n \t\n' + json.dumps({'action': 'observe'}) + '\n\n' + json.dumps({'action': 'close'}) + '\n'
        result, replies = self.run_session(source, stop=True)
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual(result['requests'], 1)
        self.assertEqual(self.vision.observations, 1)
        self.assertTrue(replies[-1]['closed'])

    def test_clickword_missing_text_is_a_parameter_error(self):
        result, replies = self.run_session('{"action":"clickword"}\n', stop=True)
        self.assertEqual(result['exit_code'], 2)
        self.assertEqual(replies[-1]['error_code'], 'bad_arguments')
        self.assertEqual(self.vision.observations, 0)

    def test_empty_text_is_rejected_before_recognition(self):
        for value in ('', '  ', None):
            with self.subTest(value=value):
                _, replies = self.run_session(json.dumps({'action': 'clickword', 'text': value}), stop=True)
                self.assertEqual(replies[-1]['exit_code'], 2)
        self.assertEqual(self.vision.observations, 0)

    def test_session_stop_policy_retains_failure_frame_and_skips_later_input(self):
        failed = self.click(before=[{'text': 'Reset', 'roi': [0, 0, 10, 10]}])
        result, replies = self.run_session(json.dumps(failed) + '\n' + json.dumps(self.click()), stop=True)
        self.assertEqual(result['executor'], 'error')
        self.assertEqual(self.vision.clicked, [])
        self.assertEqual(replies[-1]['assertion']['candidates'][0]['box'], [300, 300, 100, 30])
        self.assertTrue(replies[-1]['stopped_after_error'])

    def test_request_level_stop_policy_ends_session(self):
        failed = self.click(before=[{'text': 'Missing'}], stop_on_error=True)
        _, replies = self.run_session(json.dumps(failed) + '\n' + json.dumps(self.click()))
        self.assertTrue(replies[-1]['closed'])
        self.assertEqual(self.vision.clicked, [])

    def test_default_interactive_mode_continues_after_a_request_error(self):
        failed = self.click(before=[{'text': 'Missing'}])
        result, replies = self.run_session(json.dumps(failed) + '\n' + json.dumps(self.click()))
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual(len(self.vision.clicked), 1)
        self.assertIn('error', replies[1])
        self.assertEqual(replies[-1]['executor'], 'completed')

    def test_false_visual_condition_reports_skipped(self):
        _, replies = self.run_session(json.dumps(self.click(when={'text': 'Missing'})))
        self.assertTrue(replies[-1]['skipped'])
        self.assertEqual(self.vision.clicked, [])

    def test_roi_clickword_supports_explicit_label_punctuation_mode(self):
        self.vision.words[0]['text'] = 'Reset?'
        request = self.click(match='label', before=[{'text': 'Reset', 'match': 'label'}])
        result, _ = self.run_session(json.dumps(request))
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual(len(self.vision.clicked), 1)

    def test_label_mode_keeps_exact_mode_distinct(self):
        observation = {'words': [word('Apply?')]}
        labels.assertions(observation, [{'text': 'Apply', 'match': 'label'}])
        with self.assertRaises(labels.LabelMismatch):
            labels.assertions(observation, [{'text': 'Apply'}])

    def test_joined_labels_support_adjacent_fragments(self):
        observation = {'words': [word('Pro', (100, 100, 30, 20)), word('duct', (132, 101, 40, 20))]}
        self.assertEqual(labels.assertions(observation, [{'text': 'Product'}])[0]['matched'], 'Product')

    def test_exact_aliases_respect_alternative_order_and_ambiguity(self):
        self.save(roster.CATALOG, {'operators': {
            'a': {'name': '甲', 'english_name': 'First'}, 'b': {'name': '乙', 'english_name': 'Second'},
            'c': {'name': '丙', 'english_name': 'Shared'}, 'd': {'name': '丁', 'english_name': 'SHARED'}}})
        frame = {'words': [word('甲', score=.93), word('乙'), word('丙')]}
        checks = [{'any_of': ['Shared', 'FIRST', 'second']}, {'text': 'Second'}]
        with patch.object(labels, 'read_json', wraps=labels.read_json) as load:
            result = labels.assertions(frame, checks)
        load.assert_called_once()
        self.assertEqual([row['matched'] for row in result], ['甲', '乙'])
        with self.assertRaises(labels.LabelMismatch):
            labels.assertions(frame, [{'text': 'shared'}])

    def test_diagnostic_candidates_prioritize_complete_labels_over_single_character_noise(self):
        noise = [word('1', (30, 20 + index * 20, 10, 10)) for index in range(30)]
        observation = {'words': noise + [word('Reset1', (900, 600, 140, 30), score=.91)]}
        with self.assertRaises(labels.LabelMismatch) as raised:
            labels.assertions(observation, [{'text': 'Reset1', 'roi': [0, 0, 20, 20]}])
        self.assertEqual(raised.exception.evidence['candidates'][0]['text'], 'Reset1')

    def test_two_digit_clipping_uses_full_region_corroboration(self):
        words = [word('理智/210', (778, 230, 103, 33)), word('82', (791, 132, 88, 86), score=.94),
                 word('32', source='home_sanity_value_ocr')]
        self.assertLess(home_sanity_extended_roi(words)[0], 791)
        for read_pass in ('normal', 'contrast'):
            words.append(word('82', source='home_sanity_wide_ocr', read_pass=read_pass, score=.96))
        self.assertEqual(home_sanity(words, checked=True), (82, 210))

    def test_three_digit_suffix_is_restored_from_two_complete_reads(self):
        words = [word('理智/210', (778, 230, 103, 33)), word('74', source='home_sanity_value_ocr')]
        words.extend(word('174', source='home_sanity_wide_ocr', read_pass=read_pass, score=.96)
                     for read_pass in ('normal', 'contrast'))
        self.assertEqual(home_sanity(words, checked=True), (174, 210))
