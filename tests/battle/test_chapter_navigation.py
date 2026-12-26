"""Synthetic chapter selector frames with no device or native runner."""
from unittest.mock import Mock, call, patch

from maa_agent.battle import navigation
from maa_agent.errors import InterventionRequired

from tests.regression_helpers import IsolatedTest, word


def page(*labels):
    return {'state': 'navigable_page', 'words': [word(label, (580, 310, 130, 35)) for label in labels]}


class ChapterSelectorTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.stack.enter_context(patch('maa_agent.execution.runner.execute', return_value={'executor': 'completed'}))
        self.stack.enter_context(patch.object(navigation, '_label'))
        self.stack.enter_context(patch.object(navigation.time, 'sleep'))
        self.stack.enter_context(patch('maa_agent.device.vision.wait'))

    def select(self, vision, chapter):
        navigation._select_main_chapter(self.settings, vision, chapter, self.root, ())

    def test_act_switches_once_then_uses_verified_episode_and_enter(self):
        acts = page('觉醒', 'Ⅰ 幻灭', 'Ⅱ 残阳', 'Ⅲ 尘世')
        for chapter, index in [(0, 0), (3, 0), (4, 1), (8, 1), (9, 2), (14, 2), (15, 3), (17, 3)]:
            with self.subTest(chapter=chapter):
                episode = page(f'EPISODE {chapter:02d}')
                enter = page('前往章节')
                vision = Mock()
                vision.observe.side_effect = [acts, acts, episode, enter]
                self.select(vision, chapter)
                self.assertEqual(vision.click_match.call_args_list, [
                    call(acts['words'][index]), call(episode['words'][0]), call(enter['words'][0])])

    def test_bare_number_needs_chapter_context_and_a_unique_target(self):
        for labels in [('13',), ('13理智', 'EPISODE'), ('13', '13', 'EPISODE'), ('前往章节',),
                       ('13', '剩余时间'), ('解锁13', '前往章节'), ('EPISODE 12', '13', '前往章节')]:
            with self.subTest(labels=labels):
                vision = Mock()
                vision.observe.return_value = page(*labels)
                with self.assertRaises(InterventionRequired):
                    self.select(vision, 13)
                vision.click_match.assert_not_called()

        selector = page('EPISODE', '13')
        vision = Mock()
        vision.observe.side_effect = [selector, page('13-1')]
        self.select(vision, 13)
        vision.click_match.assert_called_once_with(selector['words'][1])

    def test_conflicting_episode_after_selection_does_not_authorize_entry(self):
        vision = Mock()
        selector = page('EPISODE 13')
        vision.observe.side_effect = [selector] + [page('EPISODE 12', '前往章节')] * 17
        with self.assertRaises(InterventionRequired):
            self.select(vision, 13)
        vision.click_match.assert_called_once_with(selector['words'][0])

    def test_episode_label_has_priority_over_act_and_unrelated_numbers(self):
        selector = page('16', '裂变', 'EP 16')
        vision = Mock()
        vision.observe.side_effect = [selector, page('16-1')]
        self.select(vision, 16)
        vision.click_match.assert_called_once_with(selector['words'][2])

    def test_alternate_act_title_and_reobservation_before_selecting_episode(self):
        vision = Mock()
        acts = page('觉醒', '幻灭', '残阳', '第三幕 裂变')
        selector = page('EPISODE 15')
        vision.observe.side_effect = [acts, selector, page('15-1')]
        self.select(vision, 15)
        self.assertEqual(vision.click_match.call_args_list, [call(acts['words'][3]), call(selector['words'][0])])
