import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from maa_agent.battle.copilot import copilot_request, validate
from maa_agent.device import actions


class DeviceActionTests(unittest.TestCase):
    def test_centers_duration_and_wait_order(self):
        vision = Mock()
        history = Mock()
        history.attach_mock(vision.controller, 'controller')
        with patch('maa_agent.accounts.guard.assert_clear', history.guard), \
                patch('maa_agent.device.vision.wait', history.wait), patch.object(actions.time, 'sleep', history.sleep):
            actions.screen_action(vision, {'type': 'Click', 'rect': [120, 80, 5, 10]})
            actions.screen_action(vision, actions.coordinate_action('swipe', [100, 400, 900, 500]))
        self.assertEqual(history.mock_calls, [
            call.guard(), call.controller.post_click(122, 85), call.wait(vision.controller.post_click.return_value),
            call.sleep(1), call.guard(), call.controller.post_swipe(100, 400, 900, 500, 500),
            call.wait(vision.controller.post_swipe.return_value), call.sleep(1),
        ])

    def test_guard_failure_and_ambiguous_text_do_not_send_inputs(self):
        vision = Mock()
        with patch('maa_agent.accounts.guard.assert_clear', side_effect=ValueError('blocked')), \
                self.assertRaisesRegex(ValueError, 'blocked'):
            actions.screen_action(vision, actions.coordinate_action('click', [1, 2]))
        words = [{'text': '确定', 'score': 1, 'box': [x, 500, 100, 40]} for x in (100, 900)]
        with self.assertRaisesRegex(ValueError, 'Expected one visible'):
            actions.tap_text(vision, {'words': words}, '确定')
        self.assertEqual(vision.mock_calls, [])


class ScreenActionTests(unittest.TestCase):
    def request(self, action):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'copilot.json'
            path.write_text(json.dumps({'stage_name':'example', 'actions':[action]}), encoding='utf-8')
            return copilot_request(path)[0]['tasks'][0]['params']

    def test_screen_actions_keep_executor_restrictions(self):
        for action in ({'type':'Click','rect':[1279,719,1,1]},
                       {'type':'Swipe','begin':[0,0,1,1],'end':[1279,719,1,1],'duration':1000},
                       {'type':'Swipe','begin':[0,0,1,1],'end':[20,20,1,1]}):
            params = self.request(action)
            self.assertEqual(params['support_unit_usage'], 0)
            self.assertFalse(params['use_sanity_potion'])
            self.assertFalse(params['ignore_requirements'])

    def test_rejects_invalid_rectangles(self):
        for rect in (None, {}, '1,2,3,4', [], [0,0,1], [True,0,1,1], [0.,0,1,1],
                     [-1,0,1,1], [0,-1,1,1], [0,0,0,1], [0,0,1,-1],
                     [1280,0,1,1], [0,720,1,1], [1279,0,2,1], [0,719,1,2]):
            with self.subTest(rect=rect), self.assertRaises(ValueError):
                self.request({'type':'Click','rect':rect})
        with self.assertRaises(ValueError):
            self.request({'type':'Click'})

    def test_swipe_checks_both_endpoints_and_duration(self):
        for field in ('begin','end'):
            for rect in (None, [-1,0,1,1], [0,719,1,2]):
                action = {'type':'Swipe','begin':[0,0,1,1],'end':[10,10,1,1]}
                action[field] = rect
                with self.subTest(field=field,rect=rect), self.assertRaises(ValueError):
                    self.request(action)
        for duration in (0,-1,True,1.5,'1000',None):
            with self.subTest(duration=duration), self.assertRaises(ValueError):
                self.request({'type':'Swipe','begin':[0,0,1,1],'end':[1,1,1,1],'duration':duration})

    def test_command_stays_forbidden(self):
        with self.assertRaises(ValueError):
            self.request({'type':'Command','command':'echo unwanted'})

    def test_move_camera_preserves_fractional_signed_grid_distance(self):
        for distance in ([4.5, 0], [-1, 1], [0, -2.5]):
            action = {'type': 'MoveCamera', 'distance': distance}
            document = {'stage_name': 'main_17-17', 'actions': [action]}
            self.assertEqual(validate(document)['actions'][0]['distance'], distance)
            params = self.request(action)
            self.assertFalse(params['use_sanity_potion'])
            self.assertEqual(params['support_unit_usage'], 0)

    def test_move_camera_checks_the_official_vector_shape(self):
        for distance in (None, [], [1], [1, 2, 3], [True, 0], ['1', 0], [float('inf'), 0]):
            with self.subTest(distance=distance), self.assertRaisesRegex(ValueError, 'MoveCamera distance'):
                self.request({'type': 'MoveCamera', 'distance': distance})
