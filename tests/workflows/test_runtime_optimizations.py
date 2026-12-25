import io
import itertools
import json
import os
import sys
import tempfile
import threading
import unittest
from contextlib import ExitStack, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from maa_agent.accounts import account, training
from maa_agent.artifacts import retention
from maa_agent.battle import copilot, workflow
from maa_agent.config import Settings, write_json
from maa_agent.device import ui
from maa_agent.device.recognition import uid
from maa_agent.device.vision import Vision
from maa_agent.execution import core, runner
from maa_agent.execution import native as native_core

from maa_agent import cli, config
from tests.regression_helpers import word


class RuntimeOptimizationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        stack = ExitStack()
        self.addCleanup(stack.close)
        for module, key, path in ((retention, 'ROOT', 'project'), (retention, 'DATA', 'data'),
                                  (retention, 'RUNS', 'runs'), (retention, 'RUNTIME', 'runtime'),
                                  (account, 'DATA', 'data'), (account, 'RUNS', 'runs'),
                                  (runner, 'RUNS', 'runs'), (runner, 'RUNTIME', 'runtime'),
                                  (training, 'RUNS', 'runs')):
            stack.enter_context(patch.object(module, key, self.root / path))
        stack.enter_context(patch.object(retention, '_LAST_CHECKPOINT', float('-inf')))
        self.settings = Settings(self.root / 'maa', self.root / 'maa-data', self.root / 'adb', 'device')

    @unittest.skipUnless(os.name == 'nt', 'Windows file sharing')
    def test_json_publication_waits_for_a_concurrent_reader(self):
        path = self.root / 'result.json'
        write_json(path, {'executor': 'running'})
        reader = path.open('r', encoding='utf-8')
        errors = []
        attempted = threading.Event()
        replace = Path.replace
        def tracked(source, target):
            attempted.set()
            return replace(source, target)
        def publish():
            try:
                write_json(path, {'executor': 'completed'})
            except Exception as error:
                errors.append(error)
        with patch.object(Path, 'replace', tracked):
            thread = threading.Thread(target=publish)
            thread.start()
            self.assertTrue(attempted.wait(1))
            reader.close()
            thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(json.loads(path.read_text())['executor'], 'completed')

    def test_json_publication_reports_persistent_access_errors(self):
        path = self.root / 'result.json'
        write_json(path, {'executor': 'running'})
        denied = PermissionError('access denied')
        denied.winerror = 5
        with patch.object(Path, 'replace', side_effect=denied), \
             patch.object(config.time, 'monotonic', side_effect=[0, 3]), \
             self.assertRaises(PermissionError):
            write_json(path, {'executor': 'completed'})
        self.assertEqual(json.loads(path.read_text())['executor'], 'running')

    def test_settlement_checks_the_parent_marker_before_observation(self):
        folder = self.root / 'stage/real'
        folder.mkdir(parents=True)
        (folder.parent / 'cancel').touch()
        vision = Mock()
        with self.assertRaises(InterruptedError):
            workflow.settle(vision, folder, True)
        vision.observe.assert_not_called()
        vision.story_step.assert_not_called()

    def test_settlement_cancellation_during_observation_stops_story_input(self):
        folder = self.root / 'stage/real'
        folder.mkdir(parents=True)
        vision = Mock()
        def observe(**kwargs):
            (folder.parent / 'cancel').touch()
            return {'state': 'story', 'story_available': True}
        vision.observe.side_effect = observe
        with self.assertRaises(InterruptedError):
            workflow.settle(vision, folder, True)
        vision.story_step.assert_not_called()

    def test_ui_batch_cancellation_after_recognition_sends_zero_clicks(self):
        source = self.root / 'batch.json'
        write_json(source, [{'action': 'click', 'values': [430, 50]}])
        vision = Mock()
        def observe(**kwargs):
            (next((self.root / 'runs').iterdir()) / 'cancel').touch()
            return {'state': 'navigable_page'}
        vision.observe.side_effect = observe
        with patch.object(ui, 'RUNS', self.root / 'runs'), patch.object(ui, 'device_lock', return_value=nullcontext()), \
             patch('maa_agent.device.vision.Vision', return_value=vision), patch.object(ui, 'screen_action') as action:
            result = ui.batch(self.settings, source)
        self.assertEqual(result['executor'], 'cancelled')
        action.assert_not_called()

    def test_owned_operator_with_unknown_details_remains_owned(self):
        roster = {'operators': [], 'owned_without_details': [{'name': 'Operator', 'own': True}]}
        result = copilot.assess_roster({'opers': [{'name': 'Operator', 'requirements': {'level': 60}}]}, roster)
        self.assertTrue(result['all_owned'])
        self.assertEqual(result['operators'][0]['differences'][0]['status'], 'unknown')
        self.assertIsNone(result['operators'][0]['level'])

    def test_account_scan_exposes_poll_and_cancel_records(self):
        catalog = self.root / 'catalog.json'
        write_json(catalog, {'source': 'fixture', 'retrieved_at': 'now', 'operators': {}})
        previous = {'operators': [], 'observed_at': 'old'}
        write_json(account.account_folder() / 'roster.json', previous)
        def execute(settings, tasks, folder, timeout):
            self.assertTrue((folder / 'request.json').is_file())
            (folder / 'cancel').touch()
            return {'executor': 'cancelled', 'events': []}
        with patch.object(account.roster, 'CATALOG', catalog), patch.object(account, 'device_lock', return_value=nullcontext()), \
             patch.object(account, 'execute_core', side_effect=execute), patch('maa_agent.device.vision.Vision') as vision:
            vision.return_value.home.return_value = {'state': 'home'}
            result = account.sync_account(self.settings)
        self.assertEqual(runner.poll(result['run_id'])['executor'], 'cancelled')
        self.assertEqual(json.loads((account.account_folder() / 'roster.json').read_text()), previous)

    def test_nested_retention_scopes_use_one_maintenance_thread(self):
        factory = threading.Thread
        debug = self.root / 'debug'
        with patch.object(retention.threading, 'Thread', wraps=factory) as threads, \
             patch.object(retention, 'trim_cache') as trim:
            with retention.retention_scope(debug, interval=60):
                with retention.retention_scope(debug, interval=60):
                    for _ in range(20):
                        retention.retention_checkpoint(debug)
                    self.assertEqual(trim.call_count, 1)
            self.assertEqual(threads.call_count, 1)
            self.assertEqual(trim.call_count, 2)

    def test_standalone_retention_checkpoints_are_throttled(self):
        with patch.object(retention, 'trim_cache') as trim, \
             patch.object(retention.time, 'monotonic', side_effect=[10, 10, 10.1]):
            retention.retention_checkpoint()
            retention.retention_checkpoint()
        trim.assert_called_once()

    def observer(self):
        class Frame:
            shape = (720, 1280, 3)
            def copy(self):
                return Frame()
            def __setitem__(self, key, value):
                if self is frame:
                    raise AssertionError('Mask the evidence copy only')
                self.mask = (key, value)
            def __getitem__(self, key):
                return self
        class Picture:
            def save(self, path):
                Path(path).write_bytes(b'frame-fixture')
        frame = Frame()
        vision = Vision.__new__(Vision)
        vision.settings = self.settings
        vision.templates = {}
        vision.controller = Mock()
        vision.controller.post_screencap.return_value = Mock(done=True, succeeded=True, get=Mock(return_value=frame))
        vision.recognize = Mock()
        modules = {'maa.pipeline': SimpleNamespace(JOCR=lambda **kw: kw, JTemplateMatch=lambda **kw: kw),
                   'PIL': SimpleNamespace(Image=SimpleNamespace(fromarray=lambda image: Picture()))}
        return vision, frame, modules

    def test_joined_labels_keep_each_spans_bounds_score_and_order(self):
        from maa_agent.device.labels import joined_words
        words = [{'text': 'C', 'box': [42, 12, 9, 18], 'score': .94},
                 {'text': 'B', 'box': [24, 8, 15, 20], 'score': .91},
                 {'text': 'A', 'box': [10, 10, 12, 15], 'score': .98},
                 {'text': 'D', 'box': [110, 10, 10, 15], 'score': .99}]
        joined = joined_words(words, [0, 0, 1280, 720])[len(words):]
        self.assertEqual([(w['text'], w['box'], w['score']) for w in joined], [
            ('AB', [10, 8, 29, 20], .91), ('ABC', [10, 8, 41, 22], .91), ('BC', [24, 8, 27, 22], .91)])

    def test_cli_groups_one_hundred_ocr_words_once_per_frame_and_replaces_pixel_masks(self):
        vision, _, modules = self.observer()
        vision.read_words = Mock(return_value=[])
        labels = [word(text, (900, 450, 130, 30)) for text in ('公开招募', '干员寻访', '仓库')]
        labels.append(word('理智 87/135', (770, 150, 150, 30)))
        labels.extend(word('物品', (10 + i % 12 * 100, 100 + i // 12 * 35, 75, 22)) for i in range(95))
        args = cli._parser().parse_args(['observe', '--no-save'])
        with patch.dict('sys.modules', modules), patch.dict(os.environ, MAA_AGENT_VERIFIED_UID_ROI=''), \
                patch.object(retention, 'retention_checkpoint'), patch.object(Settings, 'load', return_value=self.settings), \
                patch('maa_agent.device.vision.Vision', return_value=vision), \
                patch.object(uid, '_horizontal_segments', wraps=uid._horizontal_segments) as group:
            previous = None
            for box in ((278, 620, 160, 22), (520, 510, 160, 22)):
                words = [*labels, word('UID: 87654321', box)]
                vision.recognize.return_value = SimpleNamespace(raw_detail={'all': words})
                observed = cli._device_command(args)
                self.assertEqual(observed['state'], 'home')
                self.assertEqual(len(observed['words']), 100)
                self.assertNotIn('87654321', json.dumps(observed))
                self.assertEqual(words[-1]['text'], 'UID: 87654321')
                self.assertIn(box, vision.last_mask_boxes)
                self.assertNotIn(previous, vision.last_mask_boxes)
                self.assertEqual(group.call_count, 1)
                group.reset_mock()
                previous = box

    def test_home_retry_reuses_the_initial_frame(self):
        vision, frame, modules = self.observer()
        def recognize(kind, params, image):
            self.assertIs(image, frame)
            words = [{'text': label, 'score': .99, 'box': [900, 450, 180, 40]}
                     for label in ('公开招募', '干员寻访', '仓库')]
            if params['roi'][0] == 600:
                words = [{'text': '理智60/210', 'score': .99, 'box': [900, 100, 180, 40]}]
            return SimpleNamespace(raw_detail={'all': words})
        vision.recognize.side_effect = recognize
        with patch.dict('sys.modules', modules), patch.object(retention, 'retention_checkpoint'):
            result = vision.observe(evidence_dir=self.root / 'frames', name='before')
        self.assertEqual(result['sanity'], 60)
        vision.controller.post_screencap.assert_called_once()

    def test_story_observation_skips_formation_and_optional_template_work(self):
        vision, _frame, modules = self.observer()
        vision.templates = {key: key for key in ('menu', 'home_entry', 'battle', 'stars_3', 'stars_2',
                                                'story_skip', 'story_confirm', 'formation_card')}
        counts = []
        def recognize(kind, params, image):
            counts.append(kind)
            return SimpleNamespace(hit=False, raw_detail={'all': [
                {'text': '快捷编队', 'score': .99, 'box': [900, 20, 200, 40]},
                {'text': '助战干员', 'score': .99, 'box': [900, 500, 200, 40]}]})
        vision.recognize.side_effect = recognize
        vision.formation_evidence = Mock()
        with patch.dict('sys.modules', modules), patch.object(retention, 'retention_checkpoint'):
            result = vision.observe(save=False, detail='story')
        self.assertEqual(result['state'], 'formation')
        self.assertEqual(counts.count('OCR'), 1)
        self.assertEqual(counts.count('TemplateMatch'), 3)
        vision.formation_evidence.assert_not_called()

    def test_regional_stage_ocr_keeps_the_full_observation_mode_serializable(self):
        vision, _frame, modules = self.observer()
        words = [{'text': text, 'score': .99, 'box': box} for text, box in (
            ('1-7', [900, 100, 100, 30]), ('地图', [1000, 300, 100, 30]),
            ('开始行动', [1050, 630, 200, 40]))]
        def recognize(kind, params, image):
            roi = params['roi']
            extra = []
            if roi[1] == 580:
                extra = [{'text': '-6', 'score': .99, 'box': [1170, 680, 30, 20]}]
            elif roi[1] == 0 and roi[0] == 850:
                extra = [{'text': '60/210', 'score': .99, 'box': [1000, 20, 160, 30]}]
            return SimpleNamespace(raw_detail={'all': words.copy() if roi == (0, 0, 1280, 720) else extra})
        vision.recognize.side_effect = recognize
        with patch.dict('sys.modules', modules), patch.object(retention, 'retention_checkpoint'), \
             patch('maa_agent.device.vision.metadata', return_value=[]):
            result = vision.observe(evidence_dir=self.root / 'stage', name='before')
        self.assertEqual(result['observation_detail'], 'full')
        self.assertEqual(result['ap_cost'], 6)
        self.assertEqual(result['sanity'], 60)
        json.dumps(result)

    def test_story_cancellation_after_capture_prevents_a_skip_click(self):
        vision, _frame, _modules = self.observer()
        cancel = self.root / 'cancel'
        def observe(**kwargs):
            cancel.touch()
            return {'state': 'story', 'words': [], 'matches': {'story_skip': {'box': [1140, 40, 80, 30]}}}
        vision.observe = Mock(side_effect=observe)
        vision.click_match = Mock()
        with self.assertRaises(InterruptedError):
            vision.story_step(cancel_paths=(cancel,))
        vision.click_match.assert_not_called()

    def test_pixels_and_full_observations_keep_distinct_save_conditions(self):
        vision, _, modules = self.observer()
        vision.recognize.return_value = SimpleNamespace(raw_detail={'all': []})
        folder = self.root / 'frames'
        with patch.dict('sys.modules', modules), patch.object(retention, 'retention_checkpoint') as checkpoint:
            self.assertIsNone(vision.pixels(evidence_dir=folder)['screenshot'])
            checkpoint.assert_not_called()
            pixels = vision.pixels(save=True, evidence_dir=folder)
            full = vision.observe(evidence_dir=folder, name='after')
            self.assertEqual(checkpoint.call_count, 2)
            self.assertEqual(vision.recognize.call_count, 1)
            from maa_agent.artifacts.observations import compact
            for result, call in zip((pixels, full), checkpoint.call_args_list, strict=True):
                path = Path(result['screenshot'])
                self.assertEqual(call.kwargs['protected'], (path,))
                self.assertEqual(json.loads(path.with_suffix('.json').read_text(encoding='utf-8')), compact(result))
            self.assertTrue((folder / 'ocr_raw.json').is_file())
            self.assertEqual(Path(full['screenshot']), folder / 'after.png')
            self.assertEqual(pixels['observation_detail'], 'pixels')

    def test_named_capture_retains_one_image_at_the_existing_milestone_path(self):
        vision, _frame, modules = self.observer()
        vision.recognize.return_value = SimpleNamespace(raw_detail={'all': []})
        folder = self.root / 'frames'
        with patch.dict('sys.modules', modules), patch.object(retention, 'retention_checkpoint'), \
             patch.object(retention.shutil, 'copy2') as copy:
            result = vision.observe(evidence_dir=folder, name='before')
            retention.retain_observation(result, folder, 'before')
        self.assertEqual([p.name for p in folder.glob('*.png')], ['before.png'])
        copy.assert_not_called()

    def test_native_session_connects_once_and_keeps_callback_batches_separate(self):
        library = self.root / 'lib'
        library.mkdir()
        (library / 'MaaCore.dll').touch()
        api, ids = Mock(), itertools.count(1)
        current = [0]
        api.AsstCreateEx.return_value = 1
        api.AsstGetVersion.return_value = b'fixture'
        api.AsstRunning.return_value = False
        def append(*args):
            current[0] = next(ids)
            return current[0]
        api.AsstAppendTask.side_effect = append
        def start(handle):
            callback = api.AsstCreateEx.call_args.args[0]
            if current[0] == 2:
                callback(10004, b'{"taskid":1}', None)
            body = {'taskid': current[0], 'what': 'OperProgressDetail',
                    'details': {'name': 'Operator', 'skill_level': 7, 'result': 'Success', 'result_detail': 'Completed'}}
            callback(20003, json.dumps(body).encode(), None)
            callback(3, json.dumps({'taskid': current[0], 'finished_tasks': [current[0]]}).encode(), None)
            return True
        api.AsstStart.side_effect = start
        settings = Mock(data=self.root, adb=self.root / 'adb', device='device')
        settings.profile_content.return_value = {'connection': {}, 'instance_options': {}}
        with patch.object(native_core, 'option', return_value=library), patch.object(native_core.ctypes, 'WinDLL', return_value=api):
            with native_core.NativeSession(settings, self.root / 'session') as session:
                first = session.execute([{'type': 'OperProgress'}], self.root / 'first')
                second = session.execute([{'type': 'OperProgress'}], self.root / 'second')
        self.assertEqual(first['executor'], 'completed')
        self.assertEqual(second['executor'], 'completed')
        self.assertEqual({e['body'].get('taskid') for e in second['events']}, {2})
        self.assertEqual(api.AsstConnect.call_count, 1)
        self.assertEqual(api.AsstLoadResource.call_count, 1)
        self.assertEqual(api.AsstCreateEx.call_count, 1)
        self.assertEqual(api.AsstStart.call_count, 2)
        self.assertEqual(api.AsstDestroy.call_count, 1)

    def test_core_session_worker_keeps_per_operator_completion_records(self):
        fields = {key: str(getattr(self.settings, key)) for key in ('cli', 'data', 'adb', 'device', 'profile')}
        folder = self.root / 'session'
        write_json(folder / 'session-request.json', {'settings': fields})
        requests = []
        for name in ('first', 'second'):
            target = self.root / name
            write_json(target / 'core-request.json', {'tasks': [{'type': 'OperProgress'}], 'timeout': 1, 'cancel_paths': []})
            requests.append(json.dumps({'folder': str(target)}))
        event = {'message': 20003, 'body': {'what': 'OperProgressDetail', 'details': {'name': 'Operator'}}}
        with patch.object(native_core, 'NativeSession') as engine, \
             patch.object(sys, 'stdin', SimpleNamespace(buffer=io.BytesIO(('\n'.join(requests) + '\n').encode()))):
            engine.return_value.__enter__.return_value.execute.side_effect = [
                {'executor': 'completed', 'events': [event]}, {'executor': 'completed', 'events': [event]}]
            core.core_session_worker(folder)
        self.assertEqual(engine.call_count, 1)
        for name in ('first', 'second'):
            result = json.loads((self.root / name / 'native-result.json').read_text())
            self.assertEqual(result['completion_events'], [event])

    def test_parent_session_reuses_one_worker_for_two_requests(self):
        targets = []
        class Input:
            closed = False
            def write(self, data):
                self.message = json.loads(data)
            def flush(self):
                folder = Path(self.message['folder'])
                targets.append(folder)
                write_json(folder / 'native-result.json', {'executor': 'completed', 'completion_events': [], 'event_count': 0})
            def close(self):
                self.closed = True
        process = Mock(stdin=Input(), stdout=io.BytesIO(), returncode=None)
        process.poll.return_value = None
        def stopped(timeout):
            process.returncode = 0
            process.poll.return_value = 0
        process.wait.side_effect = stopped
        with patch.object(core.subprocess, 'Popen', return_value=process) as launch:
            with core.CoreSession(self.settings, self.root / 'session') as session:
                for name in ('first', 'second'):
                    result = session.execute(self.settings, [{'type': 'OperProgress'}], self.root / name)
                    self.assertEqual(result['executor'], 'completed')
                    self.assertIsNone(result['log_capture_complete'])
        self.assertEqual(launch.call_count, 1)
        self.assertEqual(targets, [self.root / 'first', self.root / 'second'])
        self.assertTrue(process.stdin.closed)

    def test_pure_native_batch_uses_the_shared_session(self):
        target = account.account_folder()
        write_json(target / 'roster.json', {'observed_at': 'now', 'operators': [
            {'name': 'Operator', 'id': 'one', 'elite': 2, 'level': 1, 'rarity': 6}]})
        source = self.root / 'batch.json'
        write_json(source, [{'operator': 'Operator', 'native': {'skill_level': 7}}] * 2)
        event = {'body': {'what': 'OperProgressDetail', 'details': {
            'name': 'Operator', 'skill_level': 7, 'result': 'Success', 'result_detail': 'Completed'}}}
        with patch.object(training, 'device_lock', return_value=nullcontext()), \
             patch.object(training, 'execute_core') as separate, patch.object(training, 'CoreSession') as factory:
            factory.return_value.__enter__.return_value.execute.side_effect = [
                {'executor': 'completed', 'events': [event]}, {'executor': 'completed', 'events': [event]}]
            result = training.train(self.settings, source)
        self.assertTrue(result['completed'])
        self.assertEqual(factory.call_count, 1)
        self.assertEqual(factory.return_value.__enter__.return_value.execute.call_count, 2)
        separate.assert_not_called()
        self.assertTrue(result['native_session'].endswith('native-session'))

    def test_screen_step_batches_keep_per_operator_execution(self):
        roi = [0, 0, 600, 400]
        step = {'kind': 'level', 'target': 20, 'before': [{'text': '1', 'roi': roi}],
                'selected': [{'text': '20', 'roi': roi}], 'after': [{'text': '20', 'roi': roi}],
                'action': {'type': 'Click', 'rect': [100, 100, 1, 1]},
                'confirm': {'type': 'Click', 'rect': [300, 200, 1, 1]}}
        plans = [{'operator': name, 'identity_roi': roi, 'steps': [step]} for name in ('First', 'Second')]
        source = self.root / 'batch.json'
        write_json(source, plans)
        observers = []
        for name in ('First', 'Second'):
            vision = Mock()
            vision.observe.return_value = {'state': 'navigable_page', 'words': [
                {'text': value, 'score': .99, 'box': [10 + index * 100, 50, 80, 30]}
                for index, value in enumerate((name, '1', '20'))]}
            observers.append(vision)
        with patch.object(training, 'device_lock', return_value=nullcontext()), \
             patch.object(training, 'CoreSession') as factory, patch.object(training, 'screen_action') as action, \
             patch('maa_agent.device.vision.Vision', side_effect=observers):
            result = training.train(self.settings, source)
        self.assertTrue(result['completed'])
        self.assertIsNone(result['native_session'])
        self.assertEqual(action.call_count, 4)
        factory.assert_not_called()

    def test_session_close_error_keeps_completed_operator_results_and_a_terminal_batch(self):
        source = self.root / 'batch.json'
        write_json(source, [{'operator': 'Operator', 'native': {'skill_level': 7}}] * 2)
        event = {'body': {'what': 'OperProgressDetail', 'details': {
            'name': 'Operator', 'skill_level': 7, 'result': 'Success', 'result_detail': 'Completed'}}}
        with patch.object(training, 'device_lock', return_value=nullcontext()), patch.object(training, 'CoreSession') as factory:
            session = factory.return_value.__enter__.return_value
            session.execute.side_effect = [{'executor': 'completed', 'events': [event]},
                                           {'executor': 'completed', 'events': [event]}]
            session.log.error = OSError('log close failed')
            factory.return_value.__exit__.side_effect = session.log.error
            result = training.train(self.settings, source)
        self.assertEqual(result['executor'], 'error')
        self.assertEqual(len(result['operators']), 2)
        self.assertTrue(all(row['verified']['skill_level'] == 7 for row in result['operators']))
        self.assertFalse(result['session_log_capture_complete'])
        self.assertIn('log close failed', result['error'])
        self.assertEqual(runner.poll(result['run_id'])['executor'], 'error')

    def test_empty_native_task_list_retains_its_initialization_use(self):
        library = self.root / 'lib'
        library.mkdir()
        (library / 'MaaCore.dll').touch()
        api = Mock()
        api.AsstCreateEx.return_value = 1
        api.AsstRunning.return_value = False
        api.AsstGetVersion.return_value = b'fixture'
        settings = Mock(data=self.root, adb=self.root / 'adb', device='device')
        settings.profile_content.return_value = {}
        with patch.object(native_core, 'option', return_value=library), patch.object(native_core.ctypes, 'WinDLL', return_value=api):
            result = native_core.execute_native(settings, [], self.root / 'native', timeout=.1)
        self.assertEqual(result['executor'], 'completed')
        api.AsstAppendTask.assert_not_called()

    def test_native_batch_failure_stops_before_the_next_operator(self):
        source = self.root / 'batch.json'
        write_json(source, [{'operator': 'Operator', 'native': {'skill_level': 7}}] * 2)
        with patch.object(training, 'device_lock', return_value=nullcontext()), patch.object(training, 'CoreSession') as factory:
            execute = factory.return_value.__enter__.return_value.execute
            execute.return_value = {'executor': 'completed', 'events': []}
            result = training.train(self.settings, source)
        self.assertEqual(execute.call_count, 1)
        self.assertEqual(result['executor'], 'error')
        self.assertFalse(result['completed'])
