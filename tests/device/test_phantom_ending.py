"""Synthetic heading and layout variants for Phantom's end-of-exploration screens."""
from unittest import TestCase

from maa_agent.device.state import interpret

from tests.regression_helpers import word


class PhantomEndingOCR(TestCase):
    def test_split_heading_is_read_only_on_one_line_with_independent_evidence(self):
        left = word('查看', (64, 29, 49, 27))
        right = word('谢幕表', (119, 27, 77, 27))
        title = word('REVERBERATION', (570, 22, 158, 22))
        rows = [word('通过步数', (248, 242, 78, 23)), word('精英战斗次数', (814, 309, 125, 25))]
        words = [right, left, title, *rows]
        self.assertEqual(interpret(words)['state'], 'roguelike_settlement')
        for heading in ((left,), (left, word('谢幕表', (116, 81, 87, 25))),
                        (left, word('谢幕表', (280, 26, 87, 25))), (left, {**right, 'score': .55})):
            self.assertNotEqual(interpret([*heading, title, *rows])['state'], 'roguelike_settlement')
        self.assertNotEqual(interpret([left, right, *rows])['state'], 'roguelike_settlement')
        self.assertEqual(interpret([*words, word('数据已更新，即将进行同步')])['state'], 'data_sync_prompt')
        self.assertEqual(interpret(words, {'battle': True})['state'], 'in_battle')
