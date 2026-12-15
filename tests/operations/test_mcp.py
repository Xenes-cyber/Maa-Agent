import subprocess
import sys
from dataclasses import replace
from unittest.mock import Mock, patch

from maa_agent.config import Settings
from maa_agent.operations import mcp

from tests.regression_helpers import CliTest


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

    def test_image_comes_from_the_recognized_frame_and_never_a_path(self):
        self.current.observe.return_value = {'state': 'home', 'screenshot': 'ignore.png'}
        image = self.current.last_image = Mock()
        with patch.object(mcp, 'png_bytes', return_value=b'png') as encode:
            _, actual = self.tools.call('observe', {'image': True})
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
