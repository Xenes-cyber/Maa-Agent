"""Regression tests for 16-17 in-battle story dialogue skipping and observe/verify --compact flags."""
import io
from unittest.mock import Mock, patch

from maa_agent.device.recognition.prompts import in_battle_dialogue_target
from maa_agent.device.state import interpret
from maa_agent.device.vision import Vision
from maa_agent.execution import leases, runner

from maa_agent import cli
from tests.regression_helpers import CliTest, word


class InBattleDialogueAndCliFlagTests(CliTest):
    def test_miner_a_in_battle_dialogue_recognized_and_clicked_by_story_step(self):
        # Exact OCR boxes observed on 16-17 (矿工A) before BattleOfficiallyBegin HUD appears.
        miner_words = [
            word('矿工A', (468, 520, 62, 25), .99),
            word('我们要撤退，我们要活下去', (405, 562, 280, 26), .99),
        ]
        target = in_battle_dialogue_target(miner_words, {'battle': False})
        self.assertIsNotNone(target)
        self.assertEqual(target['box'], [405, 562, 280, 26])

        page = interpret(miner_words, {'battle': False, 'story_skip': False})
        self.assertEqual(page['state'], 'story_dialogue')

        vision = Vision.__new__(Vision)
        vision.observe = Mock(return_value={**page, 'words': miner_words, 'matches': {}})
        vision.click_match = Mock()
        self.assertTrue(vision.story_step())
        vision.click_match.assert_called_once_with(miner_words[1])

        # Avatar-callout speaker band (y=40..430) with subtitle immediately underneath.
        avatar_words = [
            word('阿米娅', (280, 210, 78, 24), .98),
            word('博士，前方矿道出现塌方反应！', (280, 248, 340, 26), .98),
        ]
        self.assertEqual(interpret(avatar_words, {'battle': False})['state'], 'story_dialogue')

    def test_in_battle_dialogue_rejects_battle_hud_loading_banners_and_modals(self):
        miner_words = [
            word('矿工A', (468, 520, 62, 25), .99),
            word('我们要撤退，我们要活下去', (405, 562, 280, 26), .99),
        ]
        self.assertIsNone(in_battle_dialogue_target(miner_words, {'battle': True}))
        self.assertEqual(interpret(miner_words, {'battle': True})['state'], 'in_battle')

        for non_dialogue in (
            [word('OPERATION', (480, 500, 140, 26)), word('16-17 险地', (480, 540, 200, 28))],
            [word('LOADING', (520, 510, 110, 25)), word('正在加载战场资源，请稍候', (450, 550, 260, 26))],
            [word('提示', (580, 260, 60, 25)), word('确定要退出当前行动吗', (480, 305, 240, 26))],
            [word('ID:12345678', (40, 520, 140, 24)), word('明日方舟客户端版本信息展示', (40, 558, 260, 24))],
            [word(f'标签{i}', (100 + i * 110, 520 + (i % 2) * 35, 90, 25)) for i in range(7)],
        ):
            self.assertIsNone(in_battle_dialogue_target(non_dialogue, {'battle': False}))

    def test_execute_accelerates_story_tick_when_on_tick_acts(self):
        folder = self.root / 'tick-run'
        clock = [100.0]
        sleeps = []

        def fake_monotonic():
            return clock[0]

        def fake_sleep(seconds):
            sleeps.append(seconds)
            clock[0] += seconds

        polls = iter([None, None, None, None, 0])
        proc = Mock()
        proc.pid = 9999
        proc.returncode = 0
        proc.stdout = io.BytesIO(b'')
        proc.poll.side_effect = lambda: next(polls, 0)

        tick_times = []
        tick_results = iter([True, False, False])

        def on_tick():
            tick_times.append(round(clock[0], 2))
            return next(tick_results, False)

        with patch('subprocess.Popen', return_value=proc), \
                patch.object(runner.time, 'monotonic', side_effect=fake_monotonic), \
                patch.object(runner.time, 'sleep', side_effect=fake_sleep), \
                patch.object(leases, 'foreground_caller', return_value=None), \
                patch('maa_agent.artifacts.retention.retention_checkpoint'):
            result = runner.execute(self.settings, {'tasks': []}, folder, timeout=60, on_tick=on_tick)

        self.assertEqual(result['executor'], 'completed')
        # First tick fires at t=100.0 and returns True -> second tick fires after 0.5s (>= 100.35),
        # then returns False -> no third tick within the next 0.5s because idle interval is 3.0s.
        self.assertEqual(tick_times, [100.0, 100.5])

    def test_observe_and_verify_support_compact_and_reject_conflicting_flags(self):
        raw = {
            'state': 'settlement',
            'stars': 3,
            'outcome': 'unknown',
            'words': [word('行动结束', (90, 240, 180, 40))],
            'matches': {'stars_3': {'box': [72, 293, 201, 55]}},
            'recognized_text': '行动结束',
        }
        with patch.object(cli.Settings, 'load', return_value=self.settings), \
                patch('maa_agent.device.vision.Vision') as vision_cls:
            vision_cls.return_value.observe.side_effect = lambda **_: dict(raw)

            status, compact_obs = self.invoke('observe', '--no-save', '--compact')
            self.assertEqual(status, 0)
            self.assertEqual(compact_obs['state'], 'settlement')
            self.assertNotIn('words', compact_obs)
            self.assertNotIn('matches', compact_obs)
            self.assertNotIn('recognized_text', compact_obs)

            status, full_obs = self.invoke('observe', '--no-save', '--full')
            self.assertEqual(status, 0)
            self.assertIn('words', full_obs)
            self.assertIn('matches', full_obs)

            status, compact_verify = self.invoke('verify', '--no-save', '--compact')
            self.assertEqual(status, 0)
            self.assertEqual(compact_verify['outcome'], 'full_clear')
            self.assertNotIn('words', compact_verify)

            self.assertEqual(self.invoke('observe', '--full', '--compact')[0], 2)
            self.assertEqual(self.invoke('verify', '--full', '--compact')[0], 2)
