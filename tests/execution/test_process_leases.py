"""Regression tests for child maa.exe cleanup when outer wrapper scripts terminate."""
import io
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from maa_agent.execution import leases, runner

from tests.regression_helpers import PROJECT_ROOT, IsolatedTest


class ProcessLeaseCleanupTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.addCleanup(leases.set_detached_worker, False)

    def test_detached_worker_flag_disables_foreground_caller_watch(self):
        leases.set_detached_worker(True)
        self.assertIsNone(leases.foreground_caller())
        self.assertTrue(leases.caller_alive(None))

    @unittest.skipUnless(os.name == 'nt', 'Windows process handle lifecycle test')
    def test_strict_identity_distinguishes_exited_process_with_retained_handle(self):
        base_python = str(Path(sys.base_exec_prefix) / 'python.exe')
        # Exit code 259 is also STILL_ACTIVE. A held handle keeps the exit record and PID.
        with subprocess.Popen([base_python, '-c', 'import sys; sys.stdin.read(); sys.exit(259)'],
                              stdin=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW) as child:
            self.assertIsNotNone(leases.creation_time(child.pid, strict=True))
            child.communicate(timeout=10)
            self.assertEqual(child.returncode, 259)
            self.assertIsNone(leases.creation_time(child.pid, strict=True))

    def test_execute_cancels_when_watched_foreground_caller_exits(self):
        folder = self.root / 'orphan-run'
        proc = Mock()
        proc.pid = 4321
        proc.returncode = 1
        proc.stdout = io.BytesIO(b'')
        # Alive during the two pre-launch check_cancel() guards, then dead on first loop poll.
        alive_checks = iter([True, True, False])
        polls = iter([None, None, 1])
        proc.poll.side_effect = lambda: next(polls, 1)

        with patch('subprocess.Popen', return_value=proc) as popen, \
                patch.object(leases, 'foreground_caller', return_value=((77777, 123456),)), \
                patch.object(leases, 'caller_alive', side_effect=lambda _: next(alive_checks, False)), \
                patch('maa_agent.artifacts.retention.retention_checkpoint'):
            result = runner.execute(self.settings, {'tasks': []}, folder, timeout=60)
            self.assertEqual(result['executor'], 'cancelled')
            proc.terminate.assert_called_once()
            popen.reset_mock()
            with self.assertRaises(InterruptedError):
                runner.execute(self.settings, {'tasks': []}, self.root / 'pre-dead', timeout=60)
            popen.assert_not_called()

    @unittest.skipUnless(os.name == 'nt', 'Windows Job Object lifecycle test')
    def test_kill_on_close_job_kills_native_child_immediately_when_job_closes(self):
        base_python = str(Path(sys.base_exec_prefix) / 'python.exe')
        child = subprocess.Popen(
            [base_python, '-c', 'import time; time.sleep(30)'],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        try:
            born = leases.creation_time(child.pid)
            self.assertTrue(leases.process_active(child.pid, born))
            with leases.kill_on_close_job(child):
                self.assertTrue(leases.process_active(child.pid, born))
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline and leases.process_active(child.pid, born):
                time.sleep(.02)
            self.assertFalse(leases.process_active(child.pid, born))
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(5)

    @unittest.skipUnless(os.name == 'nt', 'Windows outer wrapper termination test')
    def test_terminating_outer_venv_command_cleans_up_spawned_child_promptly(self):
        pid_file = self.root / 'maa_child.pid'
        base_python = str(Path(sys.base_exec_prefix) / 'python.exe')
        fake_cli_code = (
            'import os, time\n'
            'from pathlib import Path\n'
            'from maa_agent.execution import leases\n'
            f'Path({str(pid_file)!r}).write_text(f"{{os.getpid()}},{{leases.creation_time(os.getpid())}}", encoding="utf-8")\n'
            'time.sleep(30)\n'
        )
        driver_code = (
            'import subprocess, time\n'
            'from maa_agent.execution import leases\n'
            f'child = subprocess.Popen([{base_python!r}, "-c", {fake_cli_code!r}], cwd={str(PROJECT_ROOT)!r})\n'
            'caller = leases.foreground_caller()\n'
            'with leases.kill_on_close_job(child):\n'
            '    while child.poll() is None:\n'
            '        if not leases.caller_alive(caller):\n'
            '            child.terminate()\n'
            '            break\n'
            '        time.sleep(0.1)\n'
        )
        outer = subprocess.Popen(
            [sys.executable, '-c', driver_code],
            cwd=str(PROJECT_ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        child_pid = None
        child_born = None
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and not pid_file.is_file():
                time.sleep(.05)
            self.assertTrue(pid_file.is_file(), 'Fake maa.exe did not start')
            raw_pid, raw_born = pid_file.read_text(encoding='utf-8').strip().split(',')
            child_pid, child_born = int(raw_pid), int(raw_born)
            self.assertTrue(leases.process_active(child_pid, child_born))

            outer.terminate()
            outer.wait(5)

            stop_deadline = time.monotonic() + 3
            while time.monotonic() < stop_deadline and leases.process_active(child_pid, child_born):
                time.sleep(.05)
            self.assertFalse(leases.process_active(child_pid, child_born),
                             'Child maa.exe lingered after outer venv process was terminated')
        finally:
            if outer.poll() is None:
                outer.kill()
                outer.wait(5)
            if child_pid and leases.process_active(child_pid, child_born):
                with subprocess.Popen(['taskkill', '/F', '/PID', str(child_pid)],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as killer:
                    killer.wait(5)
