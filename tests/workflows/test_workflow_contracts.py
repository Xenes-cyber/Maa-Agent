"""Order-sensitive behavior at task and screen boundaries."""
from unittest.mock import Mock, call, patch

from maa_agent.battle import workflow
from maa_agent.config import read_json
from maa_agent.device.state import interpret, verdict
from maa_agent.errors import InterventionRequired
from maa_agent.execution import runner
from maa_agent.managed import recovery

from tests.regression_helpers import IsolatedTest, word


class WorkflowContracts(IsolatedTest):
    def test_unlit_results_wait_for_stable_stars_before_recording_failure(self):
        for readings, expected in (((0, 0, 0), 'failed'), ((None, 0, 0), 'failed'),
                                   ((0, 0, 2, 2), 'partial_clear'), ((0, 3, 3), 'full_clear'),
                                   ((0, 0, 2, 3, 3), 'full_clear')):
            with self.subTest(readings=readings), patch.object(workflow.time, 'sleep') as delay, \
                    patch('maa_agent.artifacts.retention.retention_checkpoint'):
                vision = Mock()
                vision.observe.side_effect = [interpret([word('行动结束')], {f'stars_{n}': True} if n is not None else {})
                                              for n in readings]
                final = workflow.settle(vision, self.root, False)
                self.assertTrue(delay.called)
                self.assertEqual(vision.observe.call_count, len(readings))
                self.assertEqual(verdict(final), expected)
                from maa_agent.artifacts.observations import compact
                self.assertEqual(read_json(self.root / 'after.json'), compact(final))
                self.assertIn('after', read_json(self.root / 'ocr_raw.json'))
                self.assertNotIn('failure_observed', final)
                vision.click_match.assert_not_called()

    def test_unstable_dark_results_do_not_confirm_a_failure_and_rereads_obey_cancel(self):
        vision = Mock()
        dark = interpret([word('行动结束')], {'stars_0': True})
        unreadable = interpret([word('行动结束')])
        vision.observe.side_effect = [dark, dark, unreadable, dark, unreadable]
        with patch.object(workflow.time, 'sleep'), self.assertRaisesRegex(InterventionRequired, 'settlement_stars'):
            workflow.settle(vision, self.root, False)
        vision.observe.reset_mock()
        vision.observe.side_effect = [dark, dark]
        with patch.object(workflow.time, 'sleep', side_effect=lambda _: (self.root / 'cancel').touch()), \
                self.assertRaises(InterruptedError):
            workflow.settle(vision, self.root, False)
        self.assertEqual(vision.observe.call_count, 2)
        vision.click_match.assert_not_called()

    def test_interval_checks_preserve_errors_and_submission_order(self):
        folder = self.root / 'recording'
        task = {'tasks': []}
        for interval in (-1, .5, 1.999, float('inf'), float('nan')):
            with self.subTest(interval=interval), patch.object(workflow, 'device_lock') as lock, \
                    patch.object(runner, 'run_folder') as lookup:
                with self.assertRaisesRegex(ValueError, 'record-frames uses zero'):
                    workflow.advance_stage(self.settings, 'A-1', self.root / 'plan', frame_interval=interval)
                with self.assertRaisesRegex(ValueError, 'record-frames uses zero'):
                    runner.start_job(task, {'frame_interval': interval}, 10)
                lock.assert_not_called()
                lookup.assert_not_called()
                with self.assertRaisesRegex(ValueError, 'frame_interval requires at least two seconds'):
                    runner.execute(self.settings, task, folder, frame_interval=interval)
                self.assertEqual(read_json(folder / 'task.json'), task)

    def test_overlapping_labels_keep_page_and_modal_priority(self):
        cases = [
            (['行动失败', '行动结束'], {'battle': True}, 'failure'),
            (['行动结束', '已歼灭400', '作战简报'], {'stars_2': True}, 'battle_report'),
            (['任务失败', '数据已更新即将进行同步'], {'battle': True}, 'data_sync_prompt'),
            (['恢复理智', '源石', '数据已更新即将进行同步'], {}, 'sanity_prompt'),
            (['公开招募', '干员寻访', '仓库'], {'roguelike_pass': True}, 'home'),
            (['是否跳过剧情'], {'story_skip': True, 'menu': True}, 'story_confirm'),
        ]
        for texts, flags, expected in cases:
            with self.subTest(texts=texts):
                self.assertEqual(interpret([word(text) for text in texts], flags)['state'], expected)

    def test_chinese_report_fields_survive_mixed_inline_and_adjacent_numbers(self):
        words = [word('作战简报'), word('已歼灭400'), word('已攻入敌方数', (150, 300, 160, 30)),
                 word('0', (320, 300, 20, 30)), word('剩余防御点数10'), word('可以使用代理指挥了')]
        result = interpret(words)
        self.assertEqual((result['kills'], result['leaks'], result['remaining_life']), (400, 0, 10))
        self.assertIs(result['auto_deploy_unlocked'], True)

    def test_regional_sanity_digits_require_a_nearby_home_label(self):
        home = [word(label) for label in ('公开招募', '干员寻访', '仓库')]
        digits = word('25/180', (720, 240, 120, 40), source='stage_sanity_ocr')
        for delta, expected in [(299, 25), (300, None)]:
            with self.subTest(delta=delta):
                label = word('理智', (720 - delta, 240, 70, 40))
                self.assertEqual(interpret([*home, digits, label])['sanity'], expected)

    def test_inconsistent_stars_and_formation_facts_stay_unknown(self):
        result = interpret([], {'stars_3': True, 'stars_2': True})
        self.assertEqual(result['state'], 'settlement')
        self.assertIsNone(result['stars'])
        labels = ['快捷编队', '开始行动', '编队1', '编队2', '5/12', '6/12']
        result = interpret([word(label, (900, 100, 180, 40)) for label in labels])
        self.assertEqual(result['state'], 'formation')
        self.assertIsNone(result['formation_index'])
        self.assertIsNone(result['formation_count'])

    def test_repeated_confirmation_frame_does_not_repeat_input(self):
        target = {'box': [620, 440, 40, 40]}
        report = {'state': 'roguelike_settlement', 'matches': {'roguelike_score': target}}
        folder = self.root / 'recover'
        vision = Mock()
        vision.observe.side_effect = [report, report, {'state': 'roguelike_hall_active'}, {'state': 'home'}]
        with patch.object(recovery.time, 'sleep'), patch('maa_agent.accounts.guard.assert_clear'):
            result = recovery.recover(self.settings, 'settlement', vision=vision, owns_lock=True, folder=folder)
        observe = call.observe(evidence_dir=folder, name='after', detail='state')
        self.assertEqual(vision.method_calls, [observe, call.click_match(target), observe, observe, observe])
        self.assertEqual(result['actions'], ['confirm_final_settlement'])
        self.assertTrue(result['settlement_committed'])
        self.assertEqual(read_json(folder / 'result.json'), result)
