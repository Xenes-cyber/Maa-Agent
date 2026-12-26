"""Only the default potion slot can justify confirming the current prompt."""
from types import SimpleNamespace
from unittest.mock import Mock, patch

from maa_agent.battle import potions
from maa_agent.errors import InterventionRequired

from tests.regression_helpers import IsolatedTest, word


class PotionTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.tabs = [word('使用药剂恢复', (720, 95, 180, 32)), word('使用源石恢复', (980, 95, 180, 32))]
        self.confirm = word('确认', (1080, 565, 70, 30))
        self.left = word('剩余 2 天', (680, 330, 110, 26))
        self.right = word('剩余 1 小时', (920, 330, 110, 26))

    def assert_no_confirmation(self, words):
        vision = Mock()
        vision.controller.post_click.return_value = SimpleNamespace(done=True, succeeded=True)
        vision.observe.side_effect = [{'state': 'sanity_prompt', 'words': words}, {'state': 'formation'}]
        with patch.object(potions, 'tap_text'), patch.object(potions.time, 'sleep'), \
                patch.object(potions, 'enforce_potion_expiry', return_value=3), \
                self.assertRaises(InterventionRequired):
            potions.consume_expiring_potions_and_start(vision, self.root, '1-7', {}, max_expiry_days=3)
        vision.click_match.assert_not_called()

    def test_dual_tabs_do_not_allow_stone_body_even_at_the_boundary(self):
        prompt = [*self.tabs, self.left, self.confirm]
        self.assertTrue(potions.inspect_sanity_potion_prompt(prompt)['medicine_tab_verified'])
        for text, y in [('源 石', 160), ('消耗1至纯', 260), ('使用源石恢复', 510)]:
            with self.subTest(text=text):
                words = [*prompt, word(text, (730, y, 120, 32))]
                info = potions.inspect_sanity_potion_prompt(words)
                self.assertFalse(info['medicine_tab_verified'])
                self.assertFalse(info['available'])
                self.assertIsNone(info['confirm_box'])
                self.assert_no_confirmation(words)

    def test_only_complete_expiry_labels_count(self):
        for label, days in [('剩余 2 天', 2), ('剩余 12 小时', 0), ('35分钟', 0),
                            ('2时', None), ('12分', None), ('得分12分', None), ('30分钟恢复', None),
                            ('123天', None), ('120小时', None), ('永久', None)]:
            with self.subTest(label=label):
                words = [*self.tabs, {**self.left, 'text': label}, self.confirm]
                self.assertEqual(potions.inspect_sanity_potion_prompt(words)['expiry_days'], days)

    def test_left_slot_wins_regardless_of_ocr_order_or_shorter_expiry(self):
        info = potions.inspect_sanity_potion_prompt([*self.tabs, self.right, self.left, self.confirm])
        self.assertEqual(info['expiry_days'], 2)
        self.assertEqual(info['badges'][0]['box'], self.left['box'])
        self.assertEqual(info['confirm_box'], self.confirm['box'])
        for left in [[], [{**self.left, 'text': '7天'}], [{**self.left, 'text': '永久'}],
                     [{**self.left, 'score': .4}], [self.left, {**self.left, 'text': '8天'}]]:
            with self.subTest(left=left):
                self.assert_no_confirmation([*self.tabs, self.right, *left, self.confirm])

    def test_no_coordinate_fallback_for_missing_or_ambiguous_confirmation(self):
        for buttons in [[], [self.confirm, word('确定', (960, 565, 70, 30))]]:
            words = [*self.tabs, self.left, *buttons]
            self.assertIsNone(potions.inspect_sanity_potion_prompt(words)['confirm_box'])
            self.assert_no_confirmation(words)

    def test_unreadable_earlier_card_prevents_confirming_a_nearby_badge(self):
        second = word('剩余1天', (710, 330, 110, 26))
        for text, score in [('永久', .99), ('剩余?', .99), ('7天', .45)]:
            with self.subTest(text=text):
                earlier = {**word(text, (565, 332, 85, 26)), 'score': score}
                words = [*self.tabs, second, earlier, self.confirm]
                self.assertIsNone(potions.inspect_sanity_potion_prompt(words)['expiry_days'])
                self.assert_no_confirmation(words)
        earlier = word('剩余7天', (565, 330, 110, 26))
        words = [*self.tabs, second, earlier, self.confirm]
        self.assertEqual(potions.inspect_sanity_potion_prompt(words)['expiry_days'], 7)
        self.assert_no_confirmation(words)
