import io
import json
from contextlib import nullcontext
from unittest.mock import Mock, patch

from maa_agent.device import state, ui, ui_session
from maa_agent.device.recognition import battle, roguelike

from tests.regression_helpers import IsolatedTest, word


class PageRecognitionTests(IsolatedTest):
    def test_zero_stars_require_a_settlement_and_no_lit_template(self):
        for label in ('行动结束', 'MISSION RESULTS'):
            with self.subTest(label=label):
                observation = state.interpret([word(label)], {'stars_0': True})
                self.assertEqual((observation['state'], observation['stars'], observation['outcome']),
                                 ('settlement', 0, 'failed'))
                self.assertEqual(state.verdict(observation), 'failed')
                self.assertEqual(state.verdict(state.interpret([word(label)])), 'unknown')
        for evidence in ({'stars': 0}, {'outcome': 'failed'}):
            self.assertEqual(state.verdict({'state': 'settlement', **evidence}), 'failed')
        self.assertEqual(state.verdict({'state': 'settlement', 'stars': False}), 'unknown')
        for flags, stars, verdict in (({'stars_2': True}, 2, 'partial_clear'),
                                      ({'stars_3': True}, 3, 'full_clear'),
                                      ({'stars_2': True, 'stars_3': True}, None, 'unknown')):
            with self.subTest(flags=flags):
                page = state.interpret([word('行动结束')], {'stars_0': True, **flags})
                self.assertEqual((page['stars'], state.verdict(page)), (stars, verdict))
        for labels, page in (([], 'unknown'), (['行动结束', '获得物资'], 'reward'),
                             (['快捷编队', '开始行动'], 'formation')):
            result = state.interpret([word(label, (500, 200, 150, 30)) for label in labels], {'stars_0': True})
            self.assertEqual((result['state'], result['stars'], state.verdict(result)), (page, None, 'unknown'))

    def test_life_counter_only_accepts_a_confident_number_before_a_loss_badge(self):
        for labels, expected in ((['2', 'x -1'], 2), (['1', '×', '−2'], 1), (['0X-3'], 0),
                                 (['10'], 10), (['x -2'], None), (['-1'], None), (['×', '-', '2'], None),
                                 (['1', '2'], None), (['2/8'], None), (['2', 'noise'], None)):
            with self.subTest(labels=labels):
                self.assertEqual(battle._life_value([word(label) for label in labels]), expected)
        badge = word('× -1', (825, 14, 64, 15))
        for score, expected in ((.99, 2), (.6, None)):
            life = word('2', (753, 23, 12, 16), score)
            self.assertEqual(battle._life_value([badge, life]), expected)

    def test_missing_framework_details_stop_recognition_but_a_normal_miss_is_valid(self):
        from maa_agent.device.vision import Vision
        observer = Vision.__new__(Vision)
        observer.tasker = Mock()
        job = observer.tasker.post_recognition.return_value
        node = Mock(node_id_list=[11])
        for task, detail in ((None, None), (Mock(node_id_list=[]), None), (node, None), (node, Mock(recognition=None))):
            job.get.return_value = task
            observer.tasker.get_node_detail.return_value = detail
            with self.subTest(task=task, detail=detail), self.assertRaisesRegex(RuntimeError, 'OCR recognition'):
                observer.recognize('OCR', None, None)
        job.get.return_value = node
        observer.tasker.get_node_detail.return_value = Mock(recognition=Mock(hit=False))
        self.assertFalse(observer.recognize('OCR', None, None).hit)

    def test_ocr_iterator_preserves_the_same_state_and_facts_as_a_list(self):
        cases = [
            [word('开始行动', (1080, 630, 150, 50)), word('地图'), word('DS-8', (900, 100, 120, 25))],
            [word('任务失败')],
            [word('作战简报'), word('已歼灭400'), word('已攻入敌方数0')],
            [word('快捷编队'), word('开始行动')],
        ]
        for words in cases:
            with self.subTest(words=[w['text'] for w in words]):
                expected = state.interpret(words)
                self.assertNotEqual(expected['state'], 'unknown')
                self.assertEqual(state.interpret(iter(words)), expected)

    def test_recognized_roguelike_pages_reuse_their_detection_result(self):
        cases = [
            ('modal', {'kind': 'roguelike_notes_update'}, 'roguelike_notes_update'),
            ('archive_page', 'roguelike_archive_settlement', 'roguelike_archive_settlement'),
            ('hall', 'roguelike_hall_active', 'roguelike_hall_active'),
        ]
        for name, evidence, expected in cases:
            with self.subTest(detector=name), patch.object(roguelike, name, return_value=evidence) as detector:
                self.assertEqual(state.interpret([])['state'], expected)
                detector.assert_called_once()


class CancellingVision:
    def __init__(self, cancel_on):
        self.cancel_on = cancel_on
        self.observations = 0
        self.folder = None

    def observe(self, *, evidence_dir=None, **kwargs):
        self.observations += 1
        self.folder = evidence_dir or self.folder
        if self.observations == self.cancel_on:
            (self.folder / 'cancel').touch()
        return {'state': 'navigable_page', 'words': [], 'matches': {}, 'screenshot': None,
                'observed_at': f'2026-12-13T00:00:{self.observations:02d}+00:00'}


class UiCancellationTests(IsolatedTest):
    def test_batch_cancellation_during_initial_capture_precedes_input_or_skip(self):
        cases = [
            {'action': 'shot'},
            {'action': 'click', 'values': [300, 300], 'expect_state': 'navigable_page'},
            {'action': 'click', 'values': [300, 300], 'when': {'state': 'home'}},
        ]
        for step in cases:
            with self.subTest(action=step):
                result, current, action = self.run_batch(step, cancel_on=1)
                self.assertEqual(result['executor'], 'cancelled')
                self.assertEqual(result['steps'], [])
                self.assertEqual(result['last_observation']['state'], 'navigable_page')
                self.assertEqual(current.observations, 1)
                action.assert_not_called()

    def test_batch_cancellation_during_final_capture_retains_the_last_frame(self):
        result, current, action = self.run_batch({'action': 'click', 'values': [300, 300]}, cancel_on=2)
        self.assertEqual(result['executor'], 'cancelled')
        self.assertEqual(result['last_observation']['observed_at'], '2026-12-13T00:00:02+00:00')
        self.assertEqual(current.observations, 2)
        action.assert_called_once()

    def run_batch(self, step, *, cancel_on):
        source = self.save(self.root / 'batch.json', [step])
        current = CancellingVision(cancel_on)
        with patch.object(ui, 'RUNS', self.root / 'runs'), \
                patch.object(ui, 'device_lock', return_value=nullcontext()), \
                patch.object(ui, 'retention_scope', return_value=nullcontext()), \
                patch('maa_agent.device.vision.Vision', return_value=current), \
                patch('maa_agent.accounts.guard.assert_clear'), patch.object(ui, 'screen_action') as action:
            result = ui.batch(self.settings, source)
        return result, current, action

    def test_session_cancellation_during_initial_capture_precedes_input_or_skip(self):
        cases = [
            {'action': 'observe'},
            {'action': 'shot'},
            {'action': 'click', 'values': [300, 300], 'expect_state': 'navigable_page'},
            {'action': 'click', 'values': [300, 300], 'when': {'state': 'home'}},
        ]
        for request in cases:
            with self.subTest(action=request):
                result, replies, current, action = self.run_session(request, cancel_on=1)
                self.assertEqual(result['executor'], 'cancelled')
                self.assertEqual(replies[-1]['executor'], 'cancelled')
                self.assertEqual(result['requests'], 0)
                self.assertEqual(current.observations, 1)
                action.assert_not_called()

    def test_session_cancellation_during_final_capture_does_not_complete_the_request(self):
        request = {'action': 'click', 'values': [300, 300], 'expect_state': 'navigable_page'}
        result, replies, current, action = self.run_session(request, cancel_on=2)
        self.assertEqual(result['executor'], 'cancelled')
        self.assertEqual(replies[-1]['executor'], 'cancelled')
        self.assertEqual(result['requests'], 0)
        self.assertEqual(current.observations, 2)
        action.assert_called_once()

    def run_session(self, request, *, cancel_on):
        current = CancellingVision(cancel_on)
        output = io.StringIO()
        with patch.object(ui_session, 'RUNS', self.root / 'runs'), \
                patch.object(ui_session, 'device_lock', return_value=nullcontext()), \
                patch.object(ui_session, 'retention_scope', return_value=nullcontext()), \
                patch('maa_agent.accounts.guard.assert_clear'), patch('maa_agent.device.ui_session.screen_action') as action:
            result = ui_session.session(self.settings, vision=current,
                                        input_stream=io.StringIO(json.dumps(request) + '\n'), output_stream=output)
        return result, [json.loads(line) for line in output.getvalue().splitlines()], current, action
