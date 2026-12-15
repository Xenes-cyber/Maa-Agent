import errno
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from maa_agent.accounts import guard, roster, training
from maa_agent.device import templates, vision
from maa_agent.execution import ownership

from maa_agent import config
from tests.regression_helpers import IsolatedTest, word


class CacheAndLockTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.resource = self.root / 'resource'
        for relative in ('det/inference.onnx', 'rec/inference.onnx', 'rec/keys.txt'):
            source = self.resource / 'PaddleOCR' / relative
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_bytes(b'complete fixture asset')
        (self.resource / 'template').mkdir()
        self.replace(vision, 'RUNTIME', self.root / 'runtime')
        self.settings = SimpleNamespace(resource_root=lambda: self.resource, adb=self.root / 'adb.exe', device='fixture')

    def sdk_modules(self, order):
        class Resource:
            def __init__(self):
                order.append('resource')
            def post_bundle(self, folder):
                for name in ('det.onnx', 'rec.onnx', 'keys.txt'):
                    if (folder / 'model/ocr' / name).read_bytes() != b'complete fixture asset':
                        raise AssertionError('Partial model observed')
                return SimpleNamespace(done=True, succeeded=True)
        class Controller:
            def __init__(self, *args, **kwargs):
                self.options = kwargs
            def post_connection(self):
                return SimpleNamespace(done=True, succeeded=True)
        class Tasker:
            inited = True
            @staticmethod
            def set_stdout_level(level):
                pass
            def bind(self, *args):
                pass
        return {'maa.controller': SimpleNamespace(AdbController=Controller),
                'maa.resource': SimpleNamespace(Resource=Resource), 'maa.tasker': SimpleNamespace(Tasker=Tasker),
                'maa.toolkit': SimpleNamespace(Toolkit=SimpleNamespace(init_option=lambda *args: order.append('toolkit'))),
                'maa.define': SimpleNamespace(MaaAdbInputMethodEnum=SimpleNamespace(Null=0),
                    MaaAdbScreencapMethodEnum=SimpleNamespace(RawWithGzip=1, Encode=2), LoggingLevelEnum=SimpleNamespace(Off=0))}

    def test_toolkit_initializes_before_resource_construction(self):
        order = []
        with patch.dict(sys.modules, self.sdk_modules(order)):
            instance = vision.Vision(self.settings, readonly=True)
        self.assertLess(order.index('toolkit'), order.index('resource'))
        self.assertEqual(instance.controller.options['input_methods'], 0)

    def test_parallel_initialization_reuses_complete_assets(self):
        original = templates.shutil.copy2
        with patch.dict(sys.modules, self.sdk_modules([])), patch.object(templates.shutil, 'copy2', wraps=original) as copy:
            with ThreadPoolExecutor(2) as executor:
                instances = list(executor.map(lambda value: vision.Vision(self.settings, readonly=value), (True, False)))
        self.assertEqual(len(instances), 2)
        self.assertEqual(copy.call_count, 3)

    def test_vision_uses_its_explicit_cold_start_lock_budget(self):
        with patch.dict(sys.modules, self.sdk_modules([])), patch.object(vision, 'file_lock', wraps=config.file_lock) as lock:
            vision.Vision(self.settings)
        self.assertEqual(lock.call_args.kwargs['timeout'], 120)

    def test_themes_keep_distinct_template_files(self):
        for theme in ('JieGarden', 'Sami'):
            (self.resource / f'template/{theme}@Roguelike@GamePass.png').write_bytes(theme.encode())
        with patch.dict(sys.modules, self.sdk_modules([])):
            first = vision.Vision(self.settings, recovery=True, theme='JieGarden')
            second = vision.Vision(self.settings, recovery=True, theme='Sami')
        self.assertNotEqual(first.templates['roguelike_pass'], second.templates['roguelike_pass'])
        for instance, theme in ((first, 'JieGarden'), (second, 'Sami')):
            target = self.root / 'runtime/vision/image' / instance.templates['roguelike_pass']
            self.assertEqual(target.read_bytes(), theme.encode())

    def test_corrupt_template_index_is_rebuilt(self):
        bundle = self.root / 'bundle'
        bundle.mkdir()
        (bundle / 'template-index.json').write_text('{broken')
        source = self.resource / 'template/Native.png'
        source.touch()
        self.assertEqual(templates._native_index(source.parent, bundle)['Native.png'], source)
        self.assertIsInstance(json.loads((bundle / 'template-index.json').read_text())['files'], dict)

    def test_asset_replacement_error_preserves_previous_file(self):
        source, target = self.root / 'new.png', self.root / 'cached.png'
        source.write_bytes(b'new fixture')
        target.write_bytes(b'previous fixture')
        with patch.object(Path, 'replace', side_effect=PermissionError('fixture reader')), self.assertRaises(PermissionError):
            templates._copy_asset(source, target)
        self.assertEqual(target.read_bytes(), b'previous fixture')
        self.assertEqual(list(self.root.glob('*.tmp')), [])

    def test_extended_drive_spelling_contends_on_the_same_local_mutex(self):
        import msvcrt
        path = self.root / 'cache.lock'
        extended = Path('\\\\?\\' + str(path))
        # Simulate resolve() retaining the extended prefix for only one caller.
        with patch.object(Path, 'resolve', lambda p: p), patch.object(config, '_FILE_LOCKS', {}), \
                patch.object(msvcrt, 'locking', wraps=msvcrt.locking) as locking:
            with config.file_lock(path):
                with self.assertRaises(TimeoutError):
                    with config.file_lock(extended, timeout=0):
                        self.fail('Alias entered while the first caller owned the file')
                self.assertEqual(locking.call_count, 1)
            with config.file_lock(extended, timeout=.5):
                pass
        self.assertEqual(path.read_bytes(), b'0')

    def test_unc_aliases_share_a_key_without_rewriting_volume_paths(self):
        unc = Path(r'\\server\share\folder\cache.lock')
        extended = Path(r'\\?\UNC\server\share\folder\cache.lock')
        volume = Path(r'\\?\Volume{f14f7834-8db8-4bc9-8f53-70b7df2147b1}\cache.lock')
        self.assertEqual(config._file_lock_key(unc), config._file_lock_key(extended))
        self.assertEqual(config._file_lock_key(volume), volume)

    def test_new_lock_file_waits_for_ownership_before_writing(self):
        import msvcrt
        path = self.root / 'empty.lock'
        with path.open('a+b') as owner:
            msvcrt.locking(owner.fileno(), msvcrt.LK_NBLCK, 1)
            try:
                with self.assertRaises(TimeoutError):
                    with config.file_lock(path, timeout=0):
                        self.fail('Competing writer entered')
            finally:
                owner.seek(0)
                msvcrt.locking(owner.fileno(), msvcrt.LK_UNLCK, 1)
        self.assertEqual(path.read_bytes(), b'')
        with config.file_lock(path, timeout=.5):
            pass
        self.assertEqual(path.read_bytes(), b'0')

    def test_lock_polling_can_cross_ten_seconds(self):
        import msvcrt
        clock = [0]
        attempts = []
        def locking(fd, mode, length):
            attempts.append(mode)
            if mode == msvcrt.LK_NBLCK and clock[0] < 11:
                raise OSError(errno.EDEADLK, 'fixture contention')
        def advance(seconds):
            clock[0] += 1
        with patch.object(config.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch.object(config.time, 'sleep', side_effect=advance), patch.object(msvcrt, 'locking', side_effect=locking):
            with config.file_lock(self.root / 'cache.lock', timeout=30):
                self.assertEqual(clock[0], 11)
        self.assertEqual(attempts[-1], msvcrt.LK_UNLCK)
        self.assertNotIn(msvcrt.LK_LOCK, attempts)

    def test_lock_expiry_has_a_clear_timeout_and_releases_local_mutex(self):
        import msvcrt
        with patch.object(msvcrt, 'locking', side_effect=OSError(errno.EACCES, 'fixture busy')):
            with self.assertRaises(TimeoutError):
                with config.file_lock(self.root / 'cache.lock', timeout=0):
                    self.fail('Contended lock entered')
        with config.file_lock(self.root / 'cache.lock', timeout=.1):
            pass

    def test_device_owner_claims_empty_byte_before_initializing_and_is_fail_fast(self):
        import msvcrt
        self.replace(ownership, 'LOCK_DIRECTORY', self.root)
        self.replace(ownership, 'RUNTIME', self.root)
        self.replace(ownership.subprocess, 'check_output', lambda *args, **kwargs: '')
        path = self.root / 'device.lock'
        with patch.object(msvcrt, 'locking', side_effect=OSError(errno.EACCES, 'other process')):
            with self.assertRaises(ownership.DeviceBusy), ownership.device_lock():
                self.fail('Entered a busy device')
        self.assertEqual(path.read_bytes(), b'')
        with self.assertRaisesRegex(TimeoutError, 'task budget'), ownership.device_lock():
            raise TimeoutError('task budget')
        with ownership.device_lock():
            with self.assertRaises(ownership.DeviceBusy), ownership.device_lock():
                self.fail('Two controllers entered')

    def test_currency_operation_waits_for_the_existing_windows_byte_lock(self):
        self.replace(ownership, 'LOCK_DIRECTORY', self.root)
        started = threading.Event()

        def reconcile():
            started.set()
            return guard.acknowledge('isolated test with no discrepancy')

        with ThreadPoolExecutor(1) as pool:
            with config.file_lock(self.root / 'currency-state.lock'):
                pending = pool.submit(reconcile)
                self.assertTrue(started.wait(2))
                with self.assertRaises(TimeoutError):
                    pending.result(timeout=.1)
            self.assertEqual(pending.result(timeout=3), {'status': 'clear'})

    def test_parallel_json_writers_own_separate_temporary_files(self):
        barrier, errors, names = threading.Barrier(2), [], []
        original = Path.replace
        def replace(path, target):
            if path.name not in names:
                names.append(path.name)
                barrier.wait(2)
            return original(path, target)
        def publish(value):
            try:
                config.write_json(self.root / 'result.json', {'value': value})
            except Exception as error:
                errors.append(error)
        with patch.object(Path, 'replace', replace):
            with ThreadPoolExecutor(2) as executor:
                list(executor.map(publish, (1, 2)))
        self.assertEqual(errors, [])
        self.assertEqual(len(set(names)), 2)
        self.assertEqual(list(self.root.glob('*.tmp')), [])


class IdentityRegressionTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.roi = [0, 380, 550, 300]
        self.characters = {
            'char_target': {'name': 'Target', 'appellation': 'TargetEN', 'subProfessionId': 'trapper',
                            'talents': [{'candidates': [{'name': 'UniqueTalent'}]}]},
            'char_null': {'name': 'Other', 'subProfessionId': 'trapper', 'talents': None},
            'token_null': {'subProfessionId': 'trapper', 'talents': [{'candidates': None}]}}
        self.stack.enter_context(patch('maa_agent.battle.intel.table', return_value=self.characters))
        self.replace(roster, 'CATALOG', self.root / 'catalog.json')
        outer = self
        class Details:
            def read_words(self, roi, contrast=False):
                return [] if roi == outer.roi else [word('Trapper'), word('UniqueTalent', (900, 420, 150, 30))]
            def identity_words(self, roi):
                return []
        self.vision = Details()
        self.metadata = {'name': 'Target', 'branch': 'Trapper'}

    def confirm(self, **options):
        return training.confirm_identity(self.vision, {'words': []}, 'Target', self.roi,
                                         metadata=self.metadata, **options)

    def test_same_branch_null_talents_and_candidates_keep_identity_check_working(self):
        self.assertEqual(self.confirm(native_selected='Target')['method'], 'native_branch_talent')

    def test_null_slots_in_the_expected_talent_list_are_supported(self):
        self.characters['char_target']['talents'] = [None, {'candidates': None}, {'candidates': [None, {'name': 'UniqueTalent'}]}]
        self.assertEqual(self.confirm(native_selected='Target')['name'], 'Target')

    def test_branch_talent_check_requires_native_selection(self):
        with self.assertRaises(ValueError):
            self.confirm()

    def test_shared_talent_name_keeps_identity_unconfirmed(self):
        self.characters['char_null']['talents'] = [{'candidates': [{'name': 'UniqueTalent'}]}]
        with self.assertRaises(ValueError):
            self.confirm(native_selected='Target')

    def test_complete_english_alias_is_recognized(self):
        observation = {'words': [word('TargetEN', (20, 400, 140, 30))]}
        result = training.confirm_identity(self.vision, observation, 'Target', self.roi)
        self.assertEqual(result['method'], 'complete_name')

    def test_truncated_alias_retains_identity_failure(self):
        observation = {'words': [word('argetEN', (20, 400, 140, 30))]}
        with self.assertRaises(ValueError):
            training.confirm_identity(self.vision, observation, 'Target', self.roi)
