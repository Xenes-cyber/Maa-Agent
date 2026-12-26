import io
import json
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock, patch

from maa_agent.artifacts import timeline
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

    def test_enemy_totals_12_and_13_require_top_center_ocr_rectangles(self):
        folder = self.capture('practice', [3, 2])
        stamp = self.start.astimezone().strftime('%Y-%m-%d %H:%M:%S.%f')
        with (self.root / 'debug/asst.log').open('a', encoding='utf-8') as out:
            for total in (12, 13):
                for rect in ('[425, 18, 77, 22]', '[1050, 20, 81, 25]', '[420, 365, 80, 30]', '?'):
                    out.write(f'[{stamp}] text: 3/{total}, rect: {rect}\n')
        points, _, _ = timeline._scan_log_timeline_facts(folder)
        self.assertEqual(points, [(0, 3, 12), (0, 3, 13)])

    def test_capture_searches_inside_kill_label_without_matching_partial_digits(self):
        from maa_agent.device.vision import Vision
        vision = Mock()
        vision.capture.side_effect = lambda path, inspect_frame: inspect_frame(object())
        with patch('maa_agent.device.recognition.battle.battle_hud', return_value={'life_points': 3}):
            for label, expected in [('敌人 O3 / 12 击杀', 3), ('【5/13】', 5), ('12345/40', None),
                                    ('3/12000', None), ('15/12', None), ('0/0', None)]:
                with self.subTest(label=label):
                    vision.read_words.return_value = [{'text': label, 'score': .96}]
                    hud = Vision.capture_battle(vision, self.root / 'frame.png')
                    self.assertEqual(hud.get('kills'), expected)

    def test_failure_summary_prioritizes_leak_edges_and_last_frame_of_one_phase(self):
        folder = self.capture('practice', [None, 3, 3, 3, 2, 2, 2, 2, 2],
                              actions=[(3, 'Deploy', '甲'), (7.5, 'Skill', '乙'), (15, 'Retreat', '甲')])
        self.capture('real', [3, 3], start=20, actions=[(1, 'Skill', '丙')])
        (folder / '4.png').touch()
        original = (folder / 'frames.json').read_bytes()
        summary = timeline.failure_frame_summary(folder, max_actions=1)
        self.assertEqual((summary['battle_start'], summary['leak_time'], summary['leak_window']), (2, 8, [6, 8]))
        self.assertEqual((summary['frames_total'], summary['actions_total']), (9, 3))
        self.assertEqual([f['elapsed_seconds'] for f in summary['frames']], [6, 8, 10, 16])
        self.assertEqual([f['screenshot_available'] for f in summary['frames']], [False, True, False, False])
        frame = summary['frames'][1]
        self.assertEqual(set(frame), {'path', 'screenshot_available', 'elapsed_seconds', 'battle_hud', 'nearest_action'})
        self.assertEqual(frame['battle_hud'], {'life_points': 2})
        self.assertEqual(frame['nearest_action'], {'elapsed_seconds': 7.5, 'action': 'Skill', 'target': '乙',
                                                   'delta_seconds': -.5})
        self.assertEqual(summary['recent_actions'], [{'elapsed_seconds': 15, 'action': 'Retreat', 'target': '甲'}])
        self.assertTrue(summary['actions_truncated'])
        self.assertEqual(timeline.failure_frame_summary(folder, limit=1)['frames'], summary['frames'][-1:])
        self.assertIsNone(timeline.failure_frame_summary(self.folder))
        self.assertEqual((folder / 'frames.json').read_bytes(), original)

    def test_failure_summary_keeps_tail_without_a_reliable_leak_and_redacts_cached_evidence(self):
        self.capture('', [3, 3, 3, 1, 3, 3])
        snapshot = self.folder / 'frames.json'
        doc = json.loads(snapshot.read_bytes())
        doc['frames'][-1].update(path='UID_123456789.png', battle_hud={'source': 'ID: 123456789'}, comments='private')
        doc['action_evidence'] = {'actions_truncated': True, 'actions': [
            {'elapsed_seconds': 9, 'action': 'Skill', 'target': 'UID: 123456789', 'doc': 'private'}]}
        self.save(snapshot, doc)
        summary = timeline.failure_frame_summary(self.folder)
        self.assertIsNone(summary['leak_time'])
        self.assertIsNone(summary['leak_window'])
        self.assertEqual([f['elapsed_seconds'] for f in summary['frames']], [4, 6, 8, 10])
        self.assertEqual(summary['recent_actions'][0]['target'], 'UID: 12****89')
        self.assertTrue(summary['actions_truncated'])
        self.assertNotIn('123456789', json.dumps(summary))
        self.assertNotIn('private', json.dumps(summary))

    def test_consecutive_drops_confirm_the_first_low_sample_even_at_recording_end(self):
        for lives in ([3, 3, 2, 1], [3, 3, 1, 0], [3, 3, 0, 0]):
            with self.subTest(lives=lives):
                folder = self.capture('practice', lives)
                summary = timeline.failure_frame_summary(folder)
                self.assertEqual((summary['leak_window'], summary['leak_time']), ([2, 4], 4))
                status, result = self.review('--time-base', 'leak')
                self.assertEqual(status, 0)
                self.assertEqual(result['timelines']['practice']['leak_time'], 4)

    def test_action_only_summary_uses_latest_callbacks_even_beyond_the_cache_limit(self):
        self.capture('', [], actions=[(i, 'Skill', str(i)) for i in range(1, 9)] + [(19, 'Deploy', 'late')])
        (self.folder / 'frames.json').unlink()
        summary = timeline.failure_frame_summary(self.folder)
        self.assertEqual((summary['frames'], summary['frames_total'], summary['battle_start']), ([], 0, None))
        self.assertEqual([a['elapsed_seconds'] for a in summary['recent_actions']], [3, 4, 5, 6, 7, 8])
        self.assertTrue(summary['actions_truncated'])
        with patch.object(timeline, '_MAX_ACTIONS', 2):
            summary = timeline.failure_frame_summary(self.folder)
        self.assertEqual(summary['actions_total'], 8)
        self.assertTrue(summary['actions_truncated'])
        self.assertEqual([a['target'] for a in summary['recent_actions']], ['7', '8'])
        self.assertEqual(timeline.failure_frame_summary(self.folder, max_actions=0)['recent_actions'], [])

    def test_corrupt_or_absent_recordings_do_not_mask_failure_or_discard_other_sources(self):
        self.assertIsNone(timeline.failure_frame_summary(self.folder))
        self.capture('', [], actions=[(1, 'Deploy', '甲')])
        (self.folder / 'frames.json').write_bytes(b'{')
        self.assertEqual(timeline.failure_frame_summary(self.folder)['actions_total'], 1)
        (self.folder / 'execution-window.json').write_bytes(b'\xff')
        self.assertIsNone(timeline.failure_frame_summary(self.folder))
        index = self.folder / 'battle-frames' / 'index.jsonl'
        index.parent.mkdir()
        index.write_bytes(b'null\n{"elapsed_seconds":false}\n{"elapsed_seconds":2,"path":""}\n{"elapsed_')
        summary = timeline.failure_frame_summary(self.folder)
        self.assertEqual((summary['frames_total'], summary['actions_total']), (1, 0))
        self.assertIsNone(summary['frames'][0]['nearest_action'])
        self.assertFalse(summary['frames'][0]['screenshot_available'])
        self.assertEqual(self.review('--phase', 'root')[1]['frames_total'], 1)

    def test_invalid_index_row_breaks_consecutive_life_readings(self):
        index = self.folder / 'battle-frames' / 'index.jsonl'
        index.parent.mkdir(parents=True)
        lines = [json.dumps({'elapsed_seconds': i, 'battle_hud': {'life_points': life}}) if life else '{'
                 for i, life in enumerate([3, 3, 2, None, 2])]
        index.write_text('\n'.join(lines), encoding='utf8')
        summary = timeline.failure_frame_summary(self.folder)
        self.assertEqual(summary['frames_total'], 4)
        self.assertIsNone(summary['leak_time'])

    def run_worker(self, execution, after, *, preflight_error=None):
        self.save(self.folder / 'request.json', {'context': {'kind': 'copilot'}, 'task': {}, 'timeout': 10})
        vision = Mock()
        frames = [{'state': 'stage_ready'}, after]

        def observe(*_args, **_kwargs):
            item = frames.pop(0) if len(frames) > 1 else frames[0]
            if isinstance(item, BaseException):
                raise item
            return item

        vision.observe.side_effect = observe
        with patch.object(runner.Settings, 'load', return_value=self.settings), \
                patch.object(runner.isolation, 'check_pin'), patch.object(runner, 'device_lock', return_value=nullcontext()), \
                patch.object(runner, 'retention_scope', return_value=nullcontext()), \
                patch.object(runner.time, 'sleep'), \
                patch('maa_agent.artifacts.retention.retention_checkpoint'), \
                patch('maa_agent.device.vision.Vision', return_value=vision), \
                patch.object(runner, '_preflight', side_effect=preflight_error), \
                patch.object(runner, 'execute', side_effect=[execution]):
            runner.worker(self.run_id)
        return json.loads((self.folder / 'result.json').read_bytes())

    def test_worker_summary_survives_poll_without_changing_outcomes(self):
        self.capture('', [3, 3], actions=[(1, 'Skill', 'UID: 123456789')])
        for execution, after, executor, outcome in (
                ({'executor': 'completed'}, {'state': 'failure'}, 'completed', 'failed'),
                ({'executor': 'completed'}, {'state': 'settlement', 'stars': 0}, 'completed', 'failed'),
                ({'executor': 'completed'}, {'state': 'settlement', 'stars': 2}, 'completed', 'partial_clear'),
                ({'executor': 'timed_out'}, {'state': 'settlement', 'stars': 3}, 'timed_out', 'full_clear'),
                (InterruptedError(), None, 'cancelled', 'unknown'),
                (TimeoutError('expired'), None, 'error', 'unknown'),
                ({'executor': 'completed'}, RuntimeError('capture failed'), 'error', 'unknown')):
            with self.subTest(execution=execution, after=after):
                saved = self.run_worker(execution, after)
                self.assertEqual((saved['executor'], saved['game_result']), (executor, outcome))
                self.assertNotIn('123456789', json.dumps(saved))
                status, result = self.invoke('poll', self.run_id)
                self.assertEqual(status, 0, result)
                self.assertEqual(result['failure_frame_summary'], saved['failure_frame_summary'])
                self.assertEqual(result['failure_frame_summary']['actions_total'], 1)
                self.assertFalse(result['failure_frame_summary']['actions_truncated'])

    def test_worker_omits_summary_on_clear_preflight_error_or_missing_evidence(self):
        completed = {'executor': 'completed'}
        self.assertNotIn('failure_frame_summary', self.run_worker(completed, {'state': 'failure'}))
        self.capture('', [3, 3])
        with patch.object(timeline, 'failure_frame_summary') as summarize:
            self.assertNotIn('failure_frame_summary', self.run_worker(completed, {'state': 'settlement', 'stars': 3}))
            self.assertNotIn('failure_frame_summary', self.run_worker(None, None, preflight_error=ValueError('wrong stage')))
        summarize.assert_not_called()

    def test_worker_rechecks_zero_star_settlement_animation_without_skip_story(self):
        self.save(self.folder / 'request.json', {'context': {'kind': 'copilot'}, 'task': {}, 'timeout': 10})
        vision = Mock()
        vision.observe.side_effect = [
            {'state': 'stage_ready'},
            {'state': 'settlement', 'stars': 0, 'outcome': 'failed'},
            {'state': 'settlement', 'stars': 3, 'outcome': 'unknown'},
            {'state': 'settlement', 'stars': 3, 'outcome': 'unknown'},
        ]
        with patch.object(runner.Settings, 'load', return_value=self.settings), \
                patch.object(runner.isolation, 'check_pin'), patch.object(runner, 'device_lock', return_value=nullcontext()), \
                patch.object(runner, 'retention_scope', return_value=nullcontext()), \
                patch.object(runner.time, 'sleep'), \
                patch('maa_agent.artifacts.retention.retention_checkpoint'), \
                patch('maa_agent.device.vision.Vision', return_value=vision), \
                patch.object(runner, '_preflight'), \
                patch.object(runner, 'execute', side_effect=[{'executor': 'completed'}]):
            runner.worker(self.run_id)
        saved = json.loads((self.folder / 'result.json').read_bytes())
        self.assertEqual((saved['executor'], saved['game_result']), ('completed', 'full_clear'))
        self.assertEqual(vision.observe.call_count, 4)

    def test_poll_redacts_saved_phase_summaries_and_preserves_run_paths(self):
        run_id = '123456789' + 'a' * 23
        path = f'runs/{run_id}/real/2.png'
        summary = {'frames': [{'path': path, 'screenshot_available': True, 'nearest_action': {'target': 'UID: 987654321'}}]}
        self.save(runner.RUNS / run_id / 'result.json', {'executor': 'failed', 'real': {'failure_frame_summary': summary}})
        status, result = self.invoke('poll', run_id)
        self.assertEqual(status, 0)
        self.assertNotIn('987654321', json.dumps(result))
        frame = result['real']['failure_frame_summary']['frames'][0]
        self.assertEqual(frame['path'], path)
        self.assertFalse(frame['screenshot_available'])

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
        self.assertEqual(timeline.failure_frame_summary(self.folder)['recent_actions'],
                         [{'elapsed_seconds': 0, 'action': 'Deploy', 'target': '测试'}])
        status, review = self.review('--phase', 'root')
        self.assertEqual(status, 0, review)
        self.assertEqual(review['frames'][0]['nearest_action']['target'], '测试')
        self.assertEqual(review['frames'][0]['nearest_action']['delta_seconds'], 0)
        self.assertNotIn('private', (self.folder / 'frames.json').read_text(encoding='utf8'))

    def test_single_low_frame_or_gap_never_establishes_a_leak(self):
        for lives in ([3, 3, 2, 3, 3], [3, 3, 1, 2], [3, 3, 2, None, 1], [3, 3, 1, None, 1],
                      [2, 2, 3, 3], [3, 2, 2], [3, 3, False, False]):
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
        vision.match.return_value = {'box': [681, 13, 31, 34]}
        vision.read_words.return_value = [{'text': '3', 'score': .99, 'box': [750, 18, 16, 23]}]
        hud = battle_hud(vision, image)
        self.assertEqual(hud['life_points'], 3)
        vision.read_words.assert_called_once_with((742, 15, 34, 30), image=image)
        for words in ([], [{'text': '0', 'score': .65}], [{'text': '2/8', 'score': 1}],
                      [{'text': '1', 'score': 1}, {'text': '3', 'score': 1}]):
            vision.read_words.return_value = words
            with patch('maa_agent.device.recognition.battle._colored_life', return_value=None) as fallback:
                self.assertEqual(battle_hud(vision, image), {'source': 'hp_template', 'life_points': None})
                fallback.assert_called_once_with(vision, image)
        vision.read_words.return_value = []
        with patch('maa_agent.device.recognition.battle._colored_life', return_value=1) as fallback:
            self.assertEqual(battle_hud(vision, image), {'source': 'colored_counter', 'life_points': 1})
            fallback.assert_called_once_with(vision, image)
        vision.read_words.return_value = [{'text': '0', 'score': .99}]
        self.assertEqual(battle_hud(vision, image), {'source': 'hp_template', 'life_points': 0})

    def test_unreadable_life_does_not_erase_the_battle_anchor(self):
        self.save(self.folder / 'frames.json', {'frames': [
            {'path': '', 'elapsed_seconds': n, 'battle_hud': {'source': 'battle_template'}} for n in (4, 6, 8)]})
        status, result = self.review('--time-base', 'battle')
        self.assertEqual(status, 0, result)
        self.assertEqual([r['battle_seconds'] for r in result['frames']], [0, 2, 4])
        self.assertIsNone(result['timelines']['root']['leak_time'])

    def test_workflow_run_phase_attaches_failure_frame_summary_on_non_clear(self):
        from unittest.mock import patch

        from maa_agent.battle import workflow

        phase_dir = self.folder / 'practice'
        self.capture('practice', [3, 3, 2, 2], actions=[(2, 'Deploy', '银灰'), (5, 'Skill', '银灰')])
        doc = {'stage_name': 'main_01-07', 'opers': [{'name': '银灰'}], 'actions': [{'type': 'SkillDaemon'}]}
        with patch.object(workflow, 'execute', return_value={'executor': 'completed'}), \
                patch.object(workflow, 'settle', return_value={'state': 'failure'}):
            outcome = workflow.run_phase(self.settings, Mock(), doc, phase_dir, 60, True, False)
        summary = outcome.get('failure_frame_summary')
        self.assertIsNotNone(summary)
        self.assertEqual(summary['leak_window'], [2, 4])
        self.assertEqual([a['target'] for a in summary['recent_actions']], ['银灰', '银灰'])
        top = {'context': {}, 'executor': 'running'}
        workflow._record_battle_result(top, outcome)
        self.assertEqual(top['failure_frame_summary'], summary)
