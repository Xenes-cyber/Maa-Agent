"""Synthetic 1280x720 Phantom ending, animated totals and exit confirmation."""
from unittest.mock import Mock, call, patch

from maa_agent.device.state import interpret
from maa_agent.managed import recovery

from tests.regression_helpers import IsolatedTest, word


def frame(*words, **matches):
    return {**interpret(words, matches), 'words': list(words), 'matches': matches}


HEADING = (word('へ查看谢幕表', (64, 29, 139, 27)), word('REVERBERATION', (570, 22, 158, 22)))
STORY = (*HEADING, word('使用 指挥分队历时 00时01分20秒', (270, 175, 610, 26)),
         word('驻足在某处', (270, 211, 145, 24)))
TOTALS = (*HEADING, word('通过层数', (245, 178, 86, 23)))
TABLE = (*TOTALS, word('招募干员次数', (244, 379, 133, 28)), word('普通战斗次数', (244, 311, 127, 24)),
         word('获得物品数', (818, 179, 112, 24)), word('精英战斗次数', (818, 310, 127, 24)),
         word('分数合计 x1', (970, 372, 112, 28)))
SCORED = (*TABLE, word('古堡笔记达到上限', (736, 567, 130, 19)), word('得分！', (501, 497, 59, 29)))
TICK = {'box': [610, 620, 60, 60], 'score': .97}
FRESH = frame(word('开始探索', (1040, 540, 168, 50)), word('古堡笔记', (635, 621, 110, 30)))
ACTIVE = frame(word('继续探索', (1040, 540, 168, 50)))


class PhantomSettlement(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.vision = Mock()
        self.vision.readonly = False
        self.vision.last_image = None
        self.vision.controller.post_click.return_value = Mock(done=True, succeeded=True)
        self.stack.enter_context(patch('maa_agent.accounts.guard.assert_clear'))
        self.clock = 0.
        self.replace(recovery.time, 'monotonic', lambda: self.clock)
        self.replace(recovery.time, 'sleep', self.advance)

    def advance(self, seconds):
        self.clock += seconds

    def recover(self, *frames, **options):
        self.vision.observe.side_effect = frames
        return recovery.recover(self.settings, 'settlement', 'Phantom', vision=self.vision, owns_lock=True,
                                folder=self.root / 'recover', timeout=12, finished_exploration=True, **options)

    def test_distinguishes_narrative_from_animated_total_and_score(self):
        self.assertEqual(frame(*STORY)['state'], 'roguelike_settlement_overview')
        for sample in (TOTALS, TABLE, SCORED):
            self.assertEqual(frame(*sample)['state'], 'roguelike_settlement')
        for partial in (HEADING, STORY[1:], (STORY[0], *STORY[2:]), TABLE[2:],
                        (*HEADING, word('通过层数', (780, 501, 76, 27)))):
            self.assertNotIn(frame(*partial)['state'], ('roguelike_settlement_overview', 'roguelike_settlement'))
        self.assertEqual(frame(*STORY, battle=True)['state'], 'in_battle')
        self.assertEqual(frame(*SCORED, word('数据已更新，即将进行同步'))['state'], 'data_sync_prompt')
        self.assertEqual(frame(*SCORED, word('恢复理智'), word('理智药'))['state'], 'sanity_prompt')

    def test_each_stage_is_tapped_once_and_requires_a_verified_exit(self):
        first, second, last = frame(*STORY), frame(*TOTALS), frame(*SCORED, roguelike_score=TICK)
        result = self.recover(first, first, second, second, frame(*TABLE), last, last, FRESH)
        self.assertTrue(result['settlement_committed'], result)
        self.assertEqual(result['after']['state'], 'roguelike_hall_fresh')
        self.assertEqual(self.vision.controller.post_click.call_args_list, [call(640, 360), call(640, 360)])
        self.vision.click_match.assert_called_once_with(TICK)

    def test_already_complete_table_does_not_replay_intro_or_animation_clicks(self):
        result = self.recover(frame(*SCORED, roguelike_score=TICK), FRESH)
        self.assertTrue(result['settlement_committed'])
        self.vision.controller.post_click.assert_not_called()
        self.vision.click_match.assert_called_once_with(TICK)

    def test_unrelated_theme_cannot_confirm_a_phantom_score(self):
        self.vision.observe.side_effect = [frame(*SCORED, roguelike_score=TICK), FRESH]
        result = recovery.recover(self.settings, 'settlement', 'Sami', vision=self.vision,
                                  owns_lock=True, folder=self.root / 'other-theme')
        self.assertFalse(result['settlement_committed'])
        self.vision.click_match.assert_not_called()
        self.vision.controller.post_click.assert_not_called()

    def test_unverified_hall_identity_does_not_start_another_batch(self):
        other = frame(word('开始探索', (1030, 540, 170, 40)), word('其他主题'))
        result = self.recover(other, phantom_batch=True)
        self.assertEqual(result['executor'], 'error')
        self.assertFalse(result['settlement_committed'])
        self.vision.controller.post_click.assert_not_called()

    def test_unverified_checkmark_or_persistent_frame_is_never_blindly_clicked(self):
        displaced = {'box': [20, 80, 30, 20]}
        result = self.recover(*[frame(*SCORED, roguelike_score=displaced)] * 26)
        self.assertFalse(result['settlement_committed'])
        self.assertEqual(result['executor'], 'error')
        self.vision.controller.post_click.assert_not_called()
        self.vision.click_match.assert_not_called()

    def test_no_lobby_verification_after_tick_does_not_report_success(self):
        result = self.recover(*[frame(*SCORED, roguelike_score=TICK)] * 28)
        self.vision.click_match.assert_called_once()
        self.assertFalse(result['settlement_committed'])
        self.assertEqual(result['executor'], 'error')

    def test_automatic_batch_never_reenters_an_active_lobby_or_advances_unrelated_story(self):
        for current in (ACTIVE, {'state': 'story_dialogue', 'words': [word('普通剧情')]},
                        {'state': 'roguelike_settlement', 'words': [word('其他主题')]}):
            result = self.recover(*[current] * 7, phantom_batch=True)
            self.assertFalse(result['settlement_committed'])
            self.assertEqual(result['executor'], 'error')
        self.vision.click_match.assert_not_called()
        self.vision.controller.post_click.assert_not_called()

    def test_cancellation_after_recognition_prevents_the_next_click(self):
        marker = self.root / 'cancel'
        def observed(**kwargs):
            if self.vision.observe.call_count == 1:
                return frame(*STORY)
            marker.touch()
            return frame(*SCORED, roguelike_score=TICK)
        self.vision.observe.side_effect = observed
        result = recovery.recover(self.settings, 'settlement', 'Phantom', vision=self.vision, owns_lock=True,
                                  folder=self.root / 'recover', cancel_paths=(marker,))
        self.assertEqual(result['executor'], 'cancelled')
        self.vision.controller.post_click.assert_called_once_with(640, 360)
        self.vision.click_match.assert_not_called()

    def test_changed_frame_during_sync_recheck_sends_no_input(self):
        self.vision.observe.side_effect = [frame(*SCORED, roguelike_score=TICK), FRESH]
        result = recovery.recover(self.settings, 'resume', 'Phantom', vision=self.vision, owns_lock=True,
                                  folder=self.root / 'sync', require_sync=True)
        self.assertEqual(result['executor'], 'error')
        self.assertIn('sync_prompt_not_verified', result['error'])
        self.vision.click_match.assert_not_called()
        self.vision.controller.post_click.assert_not_called()
