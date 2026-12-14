import io
import json
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock, patch

from maa_agent.execution import runner

from tests.regression_helpers import CliTest


class TimelineTests(CliTest):
    def setUp(self):
        super().setUp()
        self.replace(runner, 'RUNS', self.root / 'runs')
        self.replace(runner, 'RUNTIME', self.root / 'runtime')
        self.run_id = 'a' * 32
        self.folder = runner.RUNS / self.run_id
        self.start = datetime(2026, 12, 10, 4, tzinfo=UTC)

    def capture(self, phase, lives, *, start=0, actions=()):
        folder = self.folder / phase
        base = self.start + timedelta(seconds=start)
        debug = self.root / 'debug'
        debug.mkdir(exist_ok=True)
        self.save(folder / 'execution-window.json', {
            'started_at': base.isoformat(), 'ended_at': (base + timedelta(seconds=18)).isoformat(),
            'debug_dir': str(debug)})
        frames = [{'elapsed_seconds': i * 2, 'path': str(folder / f'{i}.png'),
                   **({'battle_hud': {'life_points': life}} if life is not None else {})}
                  for i, life in enumerate(lives)]
        self.save(folder / 'frames.json', {'time_base': 'executor_wall_seconds', 'frames': frames})
        with (debug / 'asst.log').open('a', encoding='utf-8') as log:
            for seconds, label, target in actions:
                stamp = (base + timedelta(seconds=seconds)).astimezone().strftime('%Y-%m-%d %H:%M:%S.%f')
                body = {'what': 'CopilotAction',
                        'details': {'action': label, 'target': target, 'elapsed_time': -1, 'doc': 'comments'}}
                log.write(f'[{stamp}][TRC] append_callback | SubTaskExtraInfo {json.dumps(body)}\n')
        return folder

    def review(self, *options):
        return self.invoke('review-battle-frames', self.run_id, *options)

    def test_root_and_nested_frames_share_portable_timeline_keys(self):
        self.capture('', [3])
        self.capture('chain/real', [2])
        status, result = self.review()
        self.assertEqual(status, 0, result)
        self.assertEqual(set(result['timelines']), {'root', 'chain/real'})
        self.assertEqual({row['phase'] for row in result['frames']}, set(result['timelines']))
        status, root = self.review('--phase', 'root')
        self.assertEqual(status, 0, root)
        self.assertEqual([row['phase'] for row in root['frames']], ['root'])

    def test_leak_window_uses_its_phase_and_nearest_observed_callback(self):
        self.capture('practice', [None, 3, 3, 3, 2, 2, 2],
                     actions=[(3, 'Deploy', '甲'), (7.5, 'Skill', '乙'), (10, 'Retreat', '甲')])
        self.capture('real', [None, 3, 3, 3, 3], start=20, actions=[(1, 'Skill', '丙')])
        status, result = self.review('--phase', 'practice', '--time-base', 'leak', '--since', '-2', '--until', '2')
        self.assertEqual(status, 0, result)
        self.assertFalse(result['device_access'])
        self.assertEqual([f['relative_seconds'] for f in result['frames']], [-2, 0, 2])
        frame = result['frames'][1]
        self.assertEqual((frame['phase'], frame['elapsed_seconds'], frame['battle_seconds']), ('practice', 8, 6))
        self.assertEqual((frame['nearest_action']['target'], frame['nearest_action']['delta_seconds']), ('乙', -.5))
        self.assertNotIn('doc', frame['nearest_action'])
        self.assertEqual(result['timelines']['practice']['leak_window'], [6, 8])

    def test_captured_callback_survives_log_rotation_without_recording_docs(self):
        process = Mock(stdout=io.BytesIO(), returncode=0)
        process.poll.side_effect = [None, 0, 0]
        events = self.folder / 'events.jsonl'
        def screenshot(path):
            action = {'action': 'Deploy', 'target': '测试', 'doc': 'private', 'elapsed_time': 111}
            events.write_text(json.dumps({'observed_at': self.start.isoformat(), 'body': {
                'what': 'CopilotAction', 'details': action}}), encoding='utf8')
            return {'path': str(path), 'observed_at': self.start.isoformat()}
        with patch.object(runner.subprocess, 'Popen', return_value=process), \
                patch.object(runner, 'retention_scope', return_value=nullcontext()), \
                patch('maa_agent.accounts.guard.assert_clear'), patch('maa_agent.device.vision.ReadOnlyCapture'), \
                patch('maa_agent.artifacts.diagnostics.now', side_effect=[
                    self.start.isoformat(), (self.start + timedelta(seconds=5)).isoformat()]):
            result = runner.execute(self.settings, {'tasks': []}, self.folder, capture=screenshot, frame_interval=2)
        self.assertEqual(result['executor'], 'completed')
        events.unlink()
        status, review = self.review('--phase', 'root')
        self.assertEqual(status, 0, review)
        self.assertEqual(review['frames'][0]['nearest_action']['target'], '测试')
        self.assertEqual(review['frames'][0]['nearest_action']['delta_seconds'], 0)
        self.assertNotIn('private', (self.folder / 'frames.json').read_text(encoding='utf8'))

    def test_single_low_frame_or_gap_never_establishes_a_leak(self):
        for lives in ([3, 3, 2, 3, 3], [3, 3, 1, None, 1], [2, 2, 3, 3], [3, 2, 2], [3, 3, False, False]):
            with self.subTest(lives=lives):
                self.capture('real', lives)
                status, result = self.review('--time-base', 'leak')
                self.assertEqual(status, 2, result)
                self.assertIn('--leak-at', result['error'])
                status, result = self.review()
                self.assertEqual(status, 0)
                self.assertIsNone(result['timelines']['real']['leak_time'])

    def test_missing_phase_anchors_are_visible_and_manual_overrides_cannot_mix_phases(self):
        self.capture('practice', [3, 3, 1, 1])
        self.capture('real', [None, 3, 3], start=20)
        status, result = self.review('--time-base', 'leak')
        self.assertEqual(status, 0, result)
        self.assertEqual(result['phases_without_anchor'], ['real'])
        self.assertEqual([f['phase'] for f in result['frames']], ['practice', 'practice'])
        status, result = self.review('--leak-at', 3)
        self.assertEqual(status, 2)
        self.assertIn('--phase', result['error'])
        status, result = self.review('--phase', 'real', '--time-base', 'battle', '--since', -2)
        self.assertEqual(status, 0)
        self.assertEqual([f['relative_seconds'] for f in result['frames']], [-2, 0, 2])
        self.assertEqual(result['timelines']['real']['battle_source'], 'observed_hud')

    def test_manual_times_are_query_only_and_keep_the_legacy_default(self):
        self.capture('.', [None, None, None, None])
        record = self.folder / 'frames.json'
        original = record.read_bytes()
        (self.folder / 'execution-window.json').unlink()
        status, result = self.review('--time-base', 'leak', '--leak-at', 3, '--battle-start', 1,
                                     '--since', -1, '--until', 1)
        self.assertEqual(status, 0, result)
        self.assertEqual(result['timelines']['root']['leak_source'], 'manual')
        self.assertEqual([f['battle_seconds'] for f in result['frames']], [1, 3])
        self.assertEqual(record.read_bytes(), original)
        self.assertEqual(self.review('--time-base', 'battle')[0], 2)
        status, result = self.review('--limit', 1)
        self.assertEqual((status, result['time_base'], result['frames_total']), (0, 'executor_wall_seconds', 4))
        frame = result['frames'][0]
        self.assertEqual((frame['phase'], frame['elapsed_seconds'], frame['screenshot_available']), ('root', 6, False))
        for key in ('nearest_action', 'battle_seconds', 'leak_seconds'):
            self.assertIsNone(frame[key])

    def test_filter_outside_exact_execution_window_and_ignore_malformed_callbacks(self):
        directory = self.capture('real', [None, None, None], actions=[
            (-1, 'Deploy', 'older'), (1, 'Skill', 'earlier'), (3, 'Skill', 'later'),
            (4, None, 'invalid'), (19, 'Deploy', 'other')])
        (directory / 'events.jsonl').write_text(json.dumps({'observed_at': self.start.isoformat(), 'body': None}),
                                               encoding='utf8')
        status, result = self.review()
        self.assertEqual(status, 0, result)
        self.assertEqual(result['timelines']['real']['actions_total'], 2)
        self.assertEqual([f['nearest_action']['target'] for f in result['frames']], ['earlier', 'earlier', 'later'])
        self.assertEqual([f['nearest_action']['delta_seconds'] for f in result['frames']], [1, -1, -1])

    def test_reject_invalid_seconds_missing_phase_and_inverted_bounds(self):
        self.capture('practice', [3, 3, 2, 2])
        for args in (('--phase', 'real'), ('--since', -1), ('--since', 'nan'), ('--until', 'inf'),
                     ('--leak-at', 'nan'), ('--battle-start', -1), ('--since', 2, '--until', 1),
                     ('--leak-at', 2, '--battle-start', 4), ('--limit', 101)):
            with self.subTest(args=args):
                self.assertEqual(self.review(*args)[0], 2)

    def test_recording_reads_the_already_captured_image_next_to_the_hp_marker(self):
        from maa_agent.device.recognition.battle import battle_hud
        vision = Mock()
        image = object()
        vision.match.return_value = {'box': [660, 12, 31, 34]}
        vision.read_words.return_value = [{'text': '3', 'score': .99, 'box': [720, 13, 15, 27]}]
        hud = battle_hud(vision, image)
        self.assertEqual(hud['life_points'], 3)
        vision.read_words.assert_called_once_with((700, 12, 100, 35), image=image)
        for words in ([], [{'text': '0', 'score': .65}], [{'text': '2/8', 'score': 1}],
                      [{'text': '1', 'score': 1}, {'text': '3', 'score': 1}]):
            vision.read_words.return_value = words
            self.assertIsNone(battle_hud(vision, image).get('life_points'))

    def test_unreadable_life_does_not_erase_the_battle_anchor(self):
        self.save(self.folder / 'frames.json', {'frames': [
            {'path': '', 'elapsed_seconds': n, 'battle_hud': {'source': 'battle_template'}} for n in (4, 6, 8)]})
        status, result = self.review('--time-base', 'battle')
        self.assertEqual(status, 0, result)
        self.assertEqual([r['battle_seconds'] for r in result['frames']], [0, 2, 4])
        self.assertIsNone(result['timelines']['root']['leak_time'])
