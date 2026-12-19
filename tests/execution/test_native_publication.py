import io
import json
import threading
from unittest.mock import Mock, patch

from maa_agent.config import write_json
from maa_agent.execution import core
from maa_agent.execution import native as native_core
from maa_agent.managed.progress import Progress

from tests.regression_helpers import IsolatedTest, settlement


class NativePublicationTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.session = native_core.NativeSession(self.settings, self.root)
        self.session.log = io.StringIO()
        self.session.connection_log = io.StringIO()

    def receive_settlement(self, index=1):
        self.session._receive(20003, json.dumps(settlement(index)['body']).encode(), None)

    def test_missing_or_invalid_native_image_retains_the_reason_without_writing_raw_bytes(self):
        self.session.lib = Mock()
        for size, reason in ((0, 'unavailable'), (5, 'format')):
            with self.subTest(size=size):
                self.session.lib.AsstGetImage.return_value = size
                result = self.session._capture_failure(self.root, '2026-12-17T08:00:00Z')
                self.assertIsNone(result['shot_now'])
                self.assertIn(reason, result['capture_error'])
                saved = json.loads((self.root / 'failure-evidence.json').read_text(encoding='utf-8'))
                self.assertEqual(saved['capture_error'], result['capture_error'])
                self.assertFalse((self.root / 'failure.png').exists())

    def test_callback_updates_facts_and_dirty_flag(self):
        with patch.object(native_core, 'write_json', side_effect=OSError('publication fixture error')) as publish:
            self.receive_settlement()
        publish.assert_not_called()
        self.assertEqual(len(self.session.roguelike_settlements), 1)
        self.assertTrue(self.session.settlements_dirty.is_set())
        self.assertFalse(self.session.terminal.is_set())

    def test_non_object_callbacks_report_errors_and_preserve_completion_facts(self):
        self.receive_settlement()
        completed = list(self.session.completion_events)
        log = self.session.log.getvalue()
        values = (None, True, False, 7, 1.5, 'invalid', [], ['invalid'],
                  {'details': None}, {'details': []}, {'details': 'invalid'})
        payloads = [json.dumps(value).encode() for value in values] + [b'{invalid', b'\xff']
        for index, payload in enumerate(payloads, 1):
            with self.subTest(payload=payload):
                self.session.terminal.clear()
                self.session._receive(20003, payload, None)
                self.assertTrue(self.session.terminal.is_set())
                self.assertEqual(len(self.session.errors), index)
                self.assertIn('callback_error', self.session.errors[-1])
                self.assertEqual(self.session.completion_events, completed)
                self.assertEqual(self.session.event_count, 1)
                self.assertEqual(self.session.log.getvalue(), log)
        self.receive_settlement(2)
        self.assertEqual(len(self.session.completion_events), 2)

    def test_main_loop_publication_retains_latest_fact(self):
        self.receive_settlement(1)
        self.receive_settlement(2)
        self.session._publish_settlements(self.root)
        result = json.loads((self.root / 'settlements.json').read_text())
        self.assertEqual(result['completed_runs'], 2)
        self.assertEqual(result['last_settlement']['body']['details']['score'], 2)
        self.assertFalse(self.session.settlements_dirty.is_set())

    def test_failed_publication_is_retried_as_diagnostics(self):
        self.receive_settlement()
        with patch.object(native_core, 'write_json', side_effect=PermissionError('fixture access error')):
            self.session._publish_settlements(self.root)
        self.assertTrue(self.session.settlements_dirty.is_set())
        self.assertFalse(self.session.terminal.is_set())
        self.assertIn('fixture access error', self.session.settlement_progress_error)
        self.session._publish_settlements(self.root)
        self.assertIsNone(self.session.settlement_progress_error)

    def test_slow_publication_releases_callback_lock_and_preserves_new_dirty_state(self):
        self.receive_settlement()
        entered, release = threading.Event(), threading.Event()
        def slow_publish(path, value):
            entered.set()
            release.wait(3)
            write_json(path, value)
        with patch.object(native_core, 'write_json', side_effect=slow_publish):
            writer = threading.Thread(target=self.session._publish_settlements, args=(self.root,))
            writer.start()
            self.assertTrue(entered.wait(1))
            callback = threading.Thread(target=self.receive_settlement, args=(2,))
            callback.start()
            callback.join(1)
            callback_finished = not callback.is_alive()
            release.set()
            writer.join(3)
            callback.join(3)
        self.assertTrue(callback_finished)
        self.assertTrue(self.session.settlements_dirty.is_set())
        self.session._publish_settlements(self.root)
        self.assertEqual(json.loads((self.root / 'settlements.json').read_text())['completed_runs'], 2)

    def test_persistent_progress_file_error_keeps_native_completion(self):
        api = Mock()
        api.AsstAppendTask.return_value = 1
        api.AsstRunning.return_value = False
        api.AsstGetVersion.return_value = b'fixture'
        def start(handle):
            self.receive_settlement()
            self.session._receive(3, b'{"finished_tasks":[1]}', None)
            return True
        api.AsstStart.side_effect = start
        self.session.lib, self.session.handle = api, 1
        def publish(path, value):
            if path.name == 'settlements.json':
                raise PermissionError('settlement fixture permission')
            write_json(path, value)
        with patch.object(native_core, 'write_json', side_effect=publish):
            result = self.session.execute([{'type': 'Roguelike'}], self.root, timeout=1, control={'capture_settlement': False})
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual(len(result['roguelike_settlements']), 1)
        self.assertIn('settlement fixture permission', result['settlement_progress_error'])
        api.AsstStop.assert_not_called()

    def test_boundary_stop_is_armed_inside_callback(self):
        marker = self.root / 'stop-after-current'
        marker.touch()
        self.session.boundary_marker = marker
        self.receive_settlement()
        self.assertTrue(self.session.boundary_stop.is_set())
        self.assertTrue(self.session.settlements_dirty.is_set())

    def test_diagnostic_memory_is_bounded_while_completion_facts_survive(self):
        self.receive_settlement()
        for index in range(5000):
            self.session._receive(20003, json.dumps({'what': 'FixtureTick', 'details': {'index': index}}).encode(), None)
        self.assertEqual(self.session.event_count, 5001)
        self.assertLessEqual(len(self.session.events), 4096)
        self.assertEqual(len(self.session.completion_events), 1)

    def test_interrupted_worker_keeps_last_advisory_without_changing_executor(self):
        warning = {'threshold': 3, 'consecutive_passes': 4, 'max_skipped_rewards': 0,
                   'warning': 'deep_exploration_progress_unconfirmed'}
        self.save(self.root / 'settlements.json', {'completed_runs': 4, 'deep_exploration': warning})
        result = core._read_execution(self.root, reason='timed_out')
        self.assertEqual(result['executor'], 'timed_out')
        self.assertEqual(result['deep_exploration'], warning)
        latest = {**warning, 'consecutive_passes': 0, 'warning': None}
        self.save(self.root / 'native-result.json', {'executor': 'completed', 'deep_exploration': latest})
        self.assertEqual(core._read_execution(self.root)['deep_exploration'], latest)

    def test_rotated_log_and_live_callback_keep_the_same_diagnostic_tail(self):
        self.receive_settlement()
        for index in range(4096):
            self.session._receive(20003, json.dumps({'details': {'index': index}}).encode(), None)
        lines = self.session.log.getvalue().splitlines(keepends=True)
        (self.root / 'events.1.jsonl').write_text(''.join(lines[:1000]), encoding='utf-8')
        (self.root / 'events.jsonl').write_text(''.join(lines[1000:]), encoding='utf-8')
        self.save(self.root / 'native-result.json', {'executor': 'completed', 'event_count': len(lines)})
        replay = core._read_execution(self.root)
        self.assertEqual(len(replay['events']), 3073)
        self.assertTrue(replay['events_truncated'])
        self.assertEqual(replay['events'], self.session.events)
        self.assertEqual(replay['completion_events'], self.session.completion_events)
        self.assertEqual(len(replay['completion_events']), 1)

    def test_late_callback_from_previous_task_cannot_stop_new_batch(self):
        self.session.task_ids = {2}
        self.session._receive(10000, b'{"taskid":1}', None)
        self.session._receive(3, b'{"finished_tasks":[1]}', None)
        self.assertFalse(self.session.terminal.is_set())
        self.assertFalse(self.session.failure_requested.is_set())
        self.assertEqual(self.session.event_count, 1)
        self.assertEqual(json.loads(self.session.connection_log.getvalue())['body']['taskid'], 1)
        self.session._receive(3, b'{"finished_tasks":[2]}', None)
        self.assertTrue(self.session.terminal.is_set())

    def test_core_worker_exception_uses_shared_completion_predicate(self):
        fields = {name: str(getattr(self.settings, name)) for name in ('cli', 'data', 'adb', 'device', 'profile')}
        fields['config'] = None
        self.save(self.root / 'core-request.json', {'settings': fields, 'tasks': [], 'timeout': 1})
        expected = {'message': 20003, 'body': {'what': 'SanityBeforeStage'}}
        partial = {'message': 20003, 'body': {'what': 'OperBoxInfo', 'details': {'done': False}}}
        failure = RuntimeError('native fixture error')
        failure.native_events = [expected, partial]
        with patch.object(native_core, 'execute_native', side_effect=failure):
            core.core_worker(self.root)
        result = json.loads((self.root / 'native-result.json').read_text())
        self.assertEqual(result['completion_events'], [expected])

    def test_watchdog_uses_contiguous_counter_delta(self):
        with patch('maa_agent.managed.progress.time.monotonic', return_value=0):
            progress = Progress(repeats=30, seconds=90)
            progress.feed(20001, {'details': {'task': 'JieGarden@StageGuidance', 'exec_times': 900,
                                           'result': {'rect': [1, 2, 3, 4]}}})
        with patch('maa_agent.managed.progress.time.monotonic', return_value=95):
            progress.feed(20001, {'details': {'task': 'JieGarden@StageGuidance', 'exec_times': 929,
                                           'result': {'rect': [2, 3, 4, 5]}}})
            self.assertTrue(progress.state()['stalled'])
            progress.feed(20001, {'details': {'task': 'JieGarden@EncounterEnter'}})
            self.assertEqual(progress.state()['repeated_seconds'], 0)
            self.assertIsNone(progress.state()['repeated_step'])
