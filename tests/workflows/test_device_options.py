import os
from types import SimpleNamespace
from unittest.mock import Mock, patch

from maa_agent.device.vision import Vision
from maa_agent.managed import roguelike

from tests.regression_helpers import CliTest


class DeploymentOptionsTests(CliTest):
    def test_client_type_from_config_task_and_cli_overrides_in_order(self):
        def client(plan):
            return plan['startup'][0]['params']['client_type']

        document = {'tasks': [{'type': 'StartUp', 'params': {'client_type': 'Official'}},
                              {'type': 'Roguelike', 'params': {'theme': 'Sami'}}]}
        with patch.dict(os.environ, {'MAA_AGENT_CLIENT_TYPE': 'Bilibili'}):
            self.assertEqual(client(roguelike.task_plan(startup=True)), 'Bilibili')
            self.assertEqual(client(roguelike.task_plan(document, startup=True)), 'Official')
            self.assertEqual(client(roguelike.task_plan(document, startup=True, client_type='Bilibili')), 'Bilibili')
            self.assertEqual(document['tasks'][0]['params']['client_type'], 'Official')
            self.assertEqual(roguelike.task_plan(startup=True, resume=True)['startup'], [])
            with patch('maa_agent.config.Settings.load', return_value=self.settings), \
                    patch.object(roguelike, 'run', return_value={'executor': 'completed'}) as execute:
                status, output = self.invoke('roguelike', '--startup', '--client-type', 'Official')
            self.assertEqual(status, 0, output)
            self.assertEqual(client(execute.call_args.args[1]), 'Official')

    def test_invalid_client_and_unused_override_do_not_start_the_executor(self):
        with patch.object(roguelike, 'run') as execute, patch('maa_agent.config.Settings.load') as load, \
                patch.dict(os.environ, {'MAA_AGENT_CLIENT_TYPE': 'unknown'}):
            for args in (('--startup',), ('--client-type', 'Bilibili'), ('--startup', '--resume', '--client-type', 'Bilibili')):
                self.assertEqual(self.invoke('roguelike', *args)[0], 2)
            execute.assert_not_called()
            load.assert_not_called()

    def test_bad_frame_reports_actual_width_height_before_coordinate_or_ocr_use(self):
        instance = Vision.__new__(Vision)
        for width, height in ((720, 1280), (1280, 800)):
            image = SimpleNamespace(shape=(height, width, 3))
            job = SimpleNamespace(done=True, succeeded=True, get=Mock(return_value=image))
            instance.controller = SimpleNamespace(post_screencap=Mock(return_value=job))
            with self.assertRaisesRegex(ValueError, f'{width}x{height}'):
                instance.pixels()
