import json
import os
import subprocess
import sys
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from maa_agent.config import Settings
from maa_agent.device.vision import Vision as RealVision
from maa_agent.operations import mcp

from tests.regression_helpers import CliTest, word


class McpTests(CliTest):
    def setUp(self):
        super().setUp()
        self.tools = mcp.ReadOnlyTools()
        self.addCleanup(self.tools.close)
        self.load = self.stack.enter_context(patch.object(
            Settings, 'load', return_value=replace(self.settings, resources=self.root / 'resources')))
        self.vision = self.stack.enter_context(patch('maa_agent.device.vision.Vision'))
        self.current = self.vision.return_value

    def test_optional_transport_is_lazy_and_never_writes_a_cli_envelope(self):
        result = subprocess.run([sys.executable, '-B', '-S', '-m', 'maa_agent', 'mcp'], capture_output=True,
                                text=True, timeout=15)
        self.assertEqual(result.returncode, 5)
        self.assertIn('[mcp]', result.stderr)
        self.assertEqual(result.stdout, '')
        self.load.assert_not_called()

    def test_reuse_is_read_only_and_each_call_observes_a_fresh_frame(self):
        self.current.observe.side_effect = [
            {'state': 'home', 'words': [{'text': '外部 OCR 文字'}]},
            {'state': 'battle_report', 'kills': 30, 'leaks': 0, 'words': [{'text': '第二帧'}]}]
        first, image = self.tools.call('observe', {})
        self.assertEqual(first, {'state': 'home'})
        self.assertIsNone(image)
        second, _ = self.tools.call('verify', {'expected_kills': 30, 'full': True})
        self.assertEqual(second['outcome'], 'full_clear')
        self.assertEqual(second['words'][0]['text'], '第二帧')
        self.vision.assert_called_once_with(self.load.return_value, readonly=True)
        self.assertEqual(self.current.observe.call_count, 2)
        for capture in self.current.observe.call_args_list:
            self.assertEqual(capture.kwargs, {'save': False, 'maintain_cache': False})
        self.tools.close()
        self.current.tasker.post_stop.assert_called_once()

    def test_stale_settings_and_capture_failure_invalidate_the_controller(self):
        self.current.observe.return_value = {'state': 'home'}
        self.tools.call('observe', {})
        self.load.return_value = replace(self.load.return_value, device='different')
        self.current.observe.side_effect = TimeoutError('capture error')
        with self.assertRaises(TimeoutError):
            self.tools.call('observe', {})
        self.current.observe.side_effect = None
        self.tools.call('observe', {})
        self.assertEqual(self.vision.call_count, 3)
        self.assertTrue(all(call.kwargs['readonly'] for call in self.vision.call_args_list))

    def test_only_four_read_only_tools_no_commands_or_file_parameters(self):
        self.assertEqual(set(mcp.TOOLS), {'observe', 'verify', 'why', 'poll'})
        for name, args in [('home', {}), ('cancel', {}), ('stage', {}), ('ui', {}),
                           ('observe', {'image': 'file.png'}), ('verify', {'expected_kills': True}),
                           ('why', {'run_id': '../a'}), ('poll', {'run_id': 'a', 'wait': 601}),
                           ('poll', {'run_id': 'a', 'wait': float('nan')}),
                           ('why', {'run_id': 'a', 'log_dir': 'C:/'}), ('poll', {})]:
            with self.subTest(name=name, args=args), self.assertRaises(ValueError):
                self.tools.call(name, args)
        self.load.assert_not_called()

    def test_poll_returns_failed_business_outcomes_without_opening_the_device(self):
        from maa_agent.execution import runner
        self.replace(runner, 'RUNS', self.root)
        self.save(self.root / 'abc/result.json', {'run_id': 'abc', 'executor': 'failed', 'game_result': 'failed'})
        result, image = self.tools.call('poll', {'run_id': 'abc'})
        self.assertEqual(result['game_result'], 'failed')
        self.assertIsNone(image)
        self.load.assert_not_called()

    def test_home_uses_a_masked_copy_of_the_recognized_frame_even_with_full_ocr(self):
        digits = '1' * 10
        source = {'state': 'home', 'screenshot': 'ignore.png', 'recognized_text': 'ID:\n' + digits,
                  'words': [word(digits, (430, 315, 130, 20))], 'stage_text': ['UID:' + digits]}
        self.current.observe.return_value = source
        image = self.current.last_image = MagicMock()
        with patch.dict(os.environ, MAA_AGENT_VERIFIED_UID_ROI='400,300,200,50'), \
                patch.object(mcp, 'png_bytes', return_value=b'png') as encode:
            for name in ('observe', 'verify'):
                for full in (True, False):
                    result, actual = self.tools.call(name, {'image': True, 'full': full})
                    self.assertEqual(actual, b'png')
                    self.assertNotIn(digits, json.dumps(result))
                    self.assertEqual('words' in result, full)
                    encode.assert_called_with(image.copy.return_value)
        image.__setitem__.assert_not_called()
        image.copy.return_value.__setitem__.assert_any_call((slice(610, 662), slice(20, 300)), 0)
        image.copy.return_value.__setitem__.assert_any_call((slice(300, 350), slice(400, 600)), 0)
        self.assertEqual(source['words'][0]['text'], digits)

    def test_mcp_masks_home_overlay_and_degraded_unknown_frames_even_after_ocr_redaction(self):
        digits = '1' * 10
        cases = (
            ('quick_menu', {'state': 'quick_menu', 'recognized_text': '首页\n收起\nID:' + digits,
                            'words': [word('首页', (30, 120, 60, 25)), word('ID:' + digits, (30, 615, 180, 24))]}),
            ('unknown_raw', {'state': 'unknown', 'recognized_text': digits,
                             'words': [word(digits, (430, 315, 130, 20))]}),
            ('unknown_preredacted', {'state': 'unknown', 'recognized_text': '****',
                                     'words': [word('****', (30, 615, 180, 24))]}),
            ('unknown_reversed_split', {'state': 'unknown', 'recognized_text': '5678\nID:1234',
                                        'words': [word('5678', (122, 620, 50, 22)),
                                                  word('ID:1234', (30, 620, 90, 22))]}),
            ('unknown_extending_box_preredacted', {'state': 'unknown', 'recognized_text': '****',
                                                   'words': [word('****', (278, 620, 160, 22))]}),
        )
        with patch.dict(os.environ, MAA_AGENT_VERIFIED_UID_ROI='400,300,200,50'), \
                patch.object(mcp, 'png_bytes', return_value=b'png') as encode:
            for label, source in cases:
                with self.subTest(case=label):
                    self.current.observe.return_value = source
                    image = self.current.last_image = MagicMock()
                    for name in ('observe', 'verify'):
                        result, actual = self.tools.call(name, {'image': True, 'full': True})
                        self.assertEqual(actual, b'png')
                        self.assertNotIn(digits, json.dumps(result))
                        self.assertNotIn('1234', json.dumps(result))
                        self.assertNotIn('5678', json.dumps(result))
                        encode.assert_called_with(image.copy.return_value)
                    image.__setitem__.assert_not_called()
                    image.copy.return_value.__setitem__.assert_any_call((slice(610, 662), slice(20, 300)), 0)
                    image.copy.return_value.__setitem__.assert_any_call((slice(300, 350), slice(400, 600)), 0)
                    if label == 'unknown_extending_box_preredacted':
                        image.copy.return_value.__setitem__.assert_any_call((slice(620, 642), slice(278, 438)), 0)

    def test_mcp_real_vision_observe_masks_two_pass_settlement_uid_and_4token_split_png(self):
        class Frame:
            shape = (720, 1280, 3)

            def __init__(self):
                self.masked = set()

            def copy(self):
                return Frame()

            def __setitem__(self, region, value):
                y, x = region
                self.masked.add((x.start, y.start, x.stop, y.stop, value))

        raw = Frame()
        vision = RealVision.__new__(RealVision)
        vision.settings, vision.templates = self.load.return_value, {}
        vision.controller = Mock()
        vision.controller.post_screencap.return_value = Mock(done=True, succeeded=True, get=lambda: raw)
        self.vision.return_value = vision

        cases = (
            ('settlement_with_uid', [word('行动结束', (500, 100, 180, 30)),
                                     word('ID:12345678', (278, 620, 160, 22))],
             {(20, 610, 300, 662, 0), (278, 620, 438, 642, 0)}, ('12345678',)),
            ('four_token_split', [word('提示', (900, 605, 80, 22)),
                                  word('ID:', (260, 620, 35, 22)), word('12', (305, 620, 24, 22)),
                                  word('34', (332, 620, 24, 22)), word('5678', (360, 620, 48, 22))],
             {(20, 610, 300, 662, 0), (305, 620, 329, 642, 0), (332, 620, 356, 642, 0), (360, 620, 408, 642, 0)},
             ('12', '34', '5678')),
            ('plain_settlement', [word('行动结束', (500, 100, 180, 30)),
                                  word('12345678', (278, 620, 160, 22))],
             set(), ()),
        )
        with patch.dict('sys.modules', {'maa.pipeline': SimpleNamespace(JOCR=dict)}), \
                patch.object(mcp, 'png_bytes', return_value=b'png') as encode:
            for label, ocr_words, expected_masks, forbidden in cases:
                with self.subTest(case=label):
                    vision.recognize = Mock(return_value=SimpleNamespace(raw_detail={'all': list(ocr_words)}))
                    result, png = self.tools.call('observe', {'image': True, 'full': True})
                    self.assertEqual(png, b'png')
                    ocr_text = json.dumps({'recognized_text': result.get('recognized_text'), 'words': result.get('words')})
                    for token in forbidden:
                        self.assertNotIn(token, ocr_text)
                    encoded_frame = encode.call_args.args[0]
                    if expected_masks:
                        self.assertIsNot(encoded_frame, raw)
                        self.assertTrue(expected_masks <= encoded_frame.masked)
                    else:
                        self.assertIs(encoded_frame, raw)
                    self.assertFalse(raw.masked)

    def test_settlement_pixels_and_ocr_come_from_the_original_frame(self):
        source = {'state': 'settlement', 'screenshot': 'ignore.png', 'words': [word('1' * 8)]}
        self.current.observe.return_value = source
        image = self.current.last_image = Mock()
        with patch.object(mcp, 'png_bytes', return_value=b'png') as encode:
            result, actual = self.tools.call('observe', {'image': True, 'full': True})
        self.assertEqual(result, source)
        encode.assert_called_once_with(image)
        self.current.observe.assert_called_once_with(save=False, maintain_cache=False)
        self.assertEqual(actual, b'png')

    def test_image_options_require_a_bounded_region_on_an_explicit_image_request(self):
        for options in ({'roi': [0, 0, 1, 1]}, {'max_width': 640}, {'deduplicate': True},
                        {'image': True, 'roi': [0, 0, 1281, 720]}, {'image': True, 'roi': [0, 719, 1, 2]},
                        {'image': True, 'roi': [-1, 0, 10, 10]}, {'image': True, 'roi': [5, 0, 1, 0]},
                        {'image': True, 'roi': [True, 1, 2, 3]}, {'image': True, 'roi': [0, 0, 1]},
                        {'image': True, 'max_width': 1.5}, {'image': True, 'max_width': True},
                        {'image': True, 'max_width': 1281}, {'image': True, 'max_width': 0},
                        {'image': True, 'deduplicate': 1}, {'image': True, 'approximate': True},
                        {'deduplicate': True, 'approximate': True}, {'image': True, 'deduplicate': True, 'approximate': 1}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.tools.call('observe', options)
        self.load.assert_not_called()
