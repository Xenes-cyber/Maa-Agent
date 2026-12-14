import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from maa_agent.artifacts import retention
from maa_agent.execution.logio import BinaryLog, ProcessLog


class RetentionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.runtime = self.root / 'runtime'
        self.runs = self.root / 'runs'
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(retention, 'RUNTIME', self.runtime))
        self.stack.enter_context(patch.object(retention, 'RUNS', self.runs))
        self.stack.enter_context(patch.object(retention, 'ROOT', self.root))
        self.stack.enter_context(patch.object(retention, 'DATA', self.root / 'data'))
        self.stack.enter_context(patch('maa_agent.config.local_options', return_value={}))

    def file(self, path, size=100, age=0):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'x' * size)
        os.utime(path, (100 + age, 100 + age))
        return path

    def test_scan_skips_record_paths_and_counts_image_sidecars_once(self):
        record = self.file(self.runs / 'job/result.json')
        image = self.file(self.runtime / 'shots/frame.png', 101)
        sidecar = self.file(image.with_suffix('.json'), 37)
        resolved = []
        resolve = Path.resolve

        def track(path, *args, **kwargs):
            resolved.append(path)
            return resolve(path, *args, **kwargs)

        with patch.object(Path, 'resolve', track):
            report = retention.trim_cache(apply=False, maa_debug_dir=self.runtime / 'shots')
        self.assertNotIn(record.resolve(), resolved)
        self.assertEqual(report['screenshots']['before_bytes'], 138)
        self.assertEqual(report['retained_observations'], 1)
        preview = retention.trim_cache(keep=0, apply=False)
        self.assertEqual(preview['files'], [str(image.resolve()), str(sidecar.resolve())])
        self.assertEqual(preview['retained_observations'], 0)
        self.assertTrue(image.exists() and sidecar.exists())

    def test_defaults_are_independent_and_keep_count_is_optional(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(retention.limits(), (1024, 256))
        for i in range(205):
            self.file(self.runtime / 'observations' / f'{i}.png', age=i)
        result = retention.trim_cache()
        self.assertEqual(result['retained_observations'], 205)

    def test_screenshots_remove_oldest_across_temporary_and_task_images(self):
        old = self.file(self.runtime / 'shots/old.png', 600000, 0)
        new = self.file(self.runs / 'job/after.png', 600000, 1)
        facts = self.file(self.runs / 'job/after.json', 20, 0)
        result = retention.trim_cache(screenshot_mb=1, log_mb=1)
        self.assertFalse(old.exists())
        self.assertTrue(new.exists())
        self.assertTrue(facts.exists())
        self.assertLessEqual(result['screenshots']['after_bytes'], 1024**2)

    def test_runtime_directory_alias_uses_resolved_root_for_asset_checks(self):
        old = self.file(self.runtime / 'shots/old.png', 600000, 0)
        new = self.file(self.runtime / 'shots/new.png', 600000, 1)
        model = self.file(self.runtime / 'vision/image/template.png', 700000)
        link = self.root / 'runtime-link'
        target = self.runtime.resolve()
        self.assertTrue(link.parent.resolve().is_relative_to(self.root.resolve()))
        if os.name == 'nt':
            environment = dict(os.environ, MAA_TEST_JUNCTION=str(link), MAA_TEST_TARGET=str(target))
            subprocess.run(['powershell.exe', '-NoProfile', '-Command',
                'New-Item -ItemType Junction -Path $env:MAA_TEST_JUNCTION -Target $env:MAA_TEST_TARGET | Out-Null'],
                env=environment, check=True, capture_output=True, text=True,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        else:
            link.symlink_to(target, target_is_directory=True)
        def remove_alias():
            self.assertEqual(link.resolve(), target)
            self.assertTrue(link.parent.resolve().is_relative_to(self.root.resolve()))
            os.rmdir(link) if os.name == 'nt' else link.unlink()
        self.addCleanup(remove_alias)
        with patch.object(retention, 'RUNTIME', link):
            result = retention.trim_cache(screenshot_mb=1, log_mb=1)
        self.assertFalse(old.exists())
        self.assertTrue(new.exists())
        self.assertTrue(model.exists())
        self.assertLessEqual(result['screenshots']['after_bytes'], 1024**2)

    def test_picture_budget_is_independent_from_logs_and_preview(self):
        photo = self.file(self.runtime / 'shots/new.png', 700000, 2)
        old = self.file(self.runs / 'job/cli.log', 700000, 0)
        new = self.file(self.runs / 'job/core.log', 700000, 1)
        preview = retention.trim_cache(screenshot_mb=1, log_mb=1, apply=False)
        self.assertIn(str(old.resolve()), preview['files'])
        self.assertTrue(old.exists())
        retention.trim_cache(screenshot_mb=1, log_mb=1)
        self.assertTrue(photo.exists())
        self.assertFalse(old.exists())
        self.assertTrue(new.exists())

    def test_models_scripts_and_account_records_are_retained(self):
        model = self.file(self.runtime / 'vision/image/model.png', 700000)
        script = self.file(self.runtime / 'tools/action.py')
        facts = self.file(self.runs / 'job/result.json')
        self.file(self.runtime / 'observations/old.png', 700000)
        self.file(self.runtime / 'observations/new.png', 700000, 1)
        retention.trim_cache(screenshot_mb=1, log_mb=1)
        self.assertTrue(model.exists())
        self.assertTrue(script.exists())
        self.assertTrue(facts.exists())

    def test_legacy_and_external_core_logs_share_log_budget(self):
        external = self.root / 'maa/debug'
        old = self.file(external / 'asst.bak.log', 600000)
        newer = self.file(self.runtime / 'main_runs/cli-stage.log', 600000, 1)
        current = self.file(external / 'asst.log', 20, 2)
        retention.trim_cache(screenshot_mb=1, log_mb=1, maa_debug_dir=external)
        self.assertFalse(old.exists())
        self.assertTrue(newer.exists())
        self.assertTrue(current.exists())

    def test_finished_native_current_log_can_expire(self):
        native = self.runs / 'job/native'
        old = self.file(native / 'debug/asst.log', 700000)
        (native / 'native-result.json').write_text('{"executor":"completed"}')
        self.file(self.runs / 'next/core.log', 700000, 1)
        retention.trim_cache(screenshot_mb=1, log_mb=1)
        self.assertFalse(old.exists())

    def test_non_object_results_protect_native_logs_without_breaking_cleanup(self):
        for index, value in enumerate((None, True, False, 7, 'invalid', [], ['invalid'])):
            with self.subTest(value=value):
                folder = self.runs / f'job-{index}'
                log = self.file(folder / 'debug/asst.log', 2 * 1024**2, index)
                record = folder / 'result.json'
                record.write_text(json.dumps(value), encoding='utf-8-sig')
                before = record.read_bytes()
                self.assertTrue(retention._busy(log))
                result = retention.trim_cache(screenshot_mb=1, log_mb=1)
                self.assertIn(str(log.resolve()), result['skipped'])
                self.assertTrue(log.exists())
                self.assertEqual(record.read_bytes(), before)

    def test_active_managed_log_is_protected_and_segments_are_bounded(self):
        path = self.runs / 'job/cli.log'
        with BinaryLog(path, max_bytes=64) as output:
            output.write(b'a' * 50)
            output.write(b'b' * 50)
            self.assertTrue(retention._busy(path))
            self.assertLessEqual(path.stat().st_size, 64)
        self.assertFalse(retention._busy(path))
        self.assertEqual(len(list(path.parent.glob('cli*.log'))), 2)

    def test_real_subprocess_output_is_drained_and_trimmed(self):
        path = self.runs / 'job/cli.log'
        with patch.dict(os.environ, {'MAA_AGENT_LOG_MB': '1'}):
            with retention.retention_scope(interval=.01), ProcessLog(path) as output:
                process = subprocess.Popen([sys.executable, '-c',
                    'import sys;sys.stdout.write("x"*1500000+"DONE");sys.stdout.flush()'],
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                output.attach(process.stdout)
                self.assertEqual(process.wait(10), 0)
        self.assertTrue(path.read_bytes().endswith(b'DONE'))
        self.assertLessEqual(sum(p.stat().st_size for p in path.parent.glob('*.log')), 1024**2)

    def test_inherited_output_handle_keeps_executor_shutdown_bounded(self):
        release = threading.Event()
        entered = threading.Event()
        class HeldPipe:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self, size):
                entered.set()
                release.wait(2)
                return b''
            read1 = read
        output = ProcessLog(self.runs / 'job/core.log', drain_timeout=.01)
        with output:
            output.attach(HeldPipe())
            self.assertTrue(entered.wait(1))
        self.assertTrue(output.drain_incomplete)
        release.set()
        output.thread.join(1)
        self.assertFalse(output.thread.is_alive())

    def test_log_thread_start_failure_closes_writer_and_preserves_error(self):
        path = self.runs / 'job/core.log'
        output = ProcessLog(path)
        self.addCleanup(output.writer.__exit__, None, None, None)
        failure = RuntimeError('fixture thread startup')
        with patch.object(threading.Thread, 'start', side_effect=failure):
            with self.assertRaisesRegex(RuntimeError, 'fixture thread startup') as raised:
                with output:
                    output.attach(io.BytesIO())
        self.assertIs(raised.exception, failure)
        self.assertIsNone(output.writer.file)
        self.assertNotIn(path.resolve(), retention._ACTIVE_LOGS)

    def test_capture_thread_start_failure_closes_writer_and_preserves_error(self):
        path = self.runs / 'job/cli.log'
        output = ProcessLog(path, on_failure=lambda: None)
        self.addCleanup(output.writer.__exit__, None, None, None)
        failure = RuntimeError('fixture capture startup')
        with patch.object(threading.Thread, 'start', side_effect=failure):
            with self.assertRaisesRegex(RuntimeError, 'fixture capture startup') as raised:
                with output:
                    output.mark_failure()
        self.assertIs(raised.exception, failure)
        self.assertIsNone(output.writer.file)
        self.assertNotIn(path.resolve(), retention._ACTIVE_LOGS)
