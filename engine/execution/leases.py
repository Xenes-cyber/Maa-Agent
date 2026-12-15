"""Match native children and known maa-cli processes to a verified, live owner."""
import ctypes
import json
import os
import re
import subprocess
import sys
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path
from uuid import uuid4

from ..config import file_lock, read_json, write_json
from ..errors import InterventionRequired
from . import isolation


def creation_time(pid):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetProcessTimes.argtypes = (wintypes.HANDLE, *([ctypes.POINTER(wintypes.FILETIME)] * 4))
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        values = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *(ctypes.byref(value) for value in values)):
            return None
        return values[0].dwHighDateTime * 2**32 + values[0].dwLowDateTime
    finally:
        kernel.CloseHandle(handle)


def _directory():
    from .ownership import LOCK_DIRECTORY
    return LOCK_DIRECTORY


def _owner_path(fingerprint):
    return _directory() / f'controller-{fingerprint}.json'


@contextmanager
def hold(binding):
    """Publish only while the caller owns all four exclusive claims."""
    with isolation.activate(binding):
        if binding is None:
            yield
            return
        pid = os.getpid()
        born = creation_time(pid)
        if not born:
            raise InterventionRequired('identity_not_verified: cannot identify the controller process')
        path = _owner_path(binding.fingerprint)
        write_json(path, {'pid': pid, 'created': born, 'keys': binding.keys, 'nonce': uuid4().hex})
        try:
            yield
        finally:
            path.unlink(missing_ok=True)


def _live(fingerprint, parent):
    if not re.fullmatch('[a-f0-9]{64}', fingerprint):
        return None
    owner = read_json(_owner_path(fingerprint))
    if not parent or owner['pid'] != parent or not owner['created'] or creation_time(parent) != owner['created']:
        return None
    digest = owner['keys']['uid']
    if not re.fullmatch('[a-f0-9]{64}', digest):
        return None
    path = _directory() / f'uid-{digest}.lock'
    if path.is_file():
        try:
            with file_lock(path, timeout=0):
                return None
        except TimeoutError:
            return owner
    return None


def _controller_pid(binding):
    pid = os.getppid()
    record = read_json(_owner_path(binding.fingerprint))
    if record['pid'] == pid:
        return pid
    # Windows venv may interpose its own python.exe launcher. Accept just that
    # executable, with a live, directly recorded parent and ordered birth times.
    if sys.prefix == sys.base_prefix or not pid:
        return None
    script = ("[Console]::OutputEncoding=[Text.UTF8Encoding]::new(); "
              f'Get-CimInstance Win32_Process -Filter "ProcessId={pid}" | '
              'Select-Object ExecutablePath,ParentProcessId | ConvertTo-Json -Compress')
    out = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script],
                         encoding='utf-8-sig', capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
                         timeout=5, check=True)
    launcher = json.loads(out.stdout)
    born = creation_time(pid)
    child_born = creation_time(os.getpid())
    if (born and child_born and record['created'] <= born <= child_born
            and Path(launcher['ExecutablePath']).resolve() == Path(sys.executable).resolve()):
        return launcher['ParentProcessId']
    return None


@contextmanager
def inherit(settings):
    """Core/UI children can share the parent's proof, never start a fresh input lease."""
    binding = isolation.configured()
    if binding is not None:
        try:
            owner = _live(binding.fingerprint, _controller_pid(binding))
            matched = owner and binding.address == settings.device and owner['keys'] == binding.keys
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
            matched = False
        if not matched:
            raise InterventionRequired('identity_not_verified: missing live parent controller')
    with isolation.activate(binding):
        if binding is not None:
            from ..accounts.guard import assert_clear
            assert_clear()
        yield


@contextmanager
def register_cli(process, settings):
    binding = isolation.active()
    if binding is None:
        yield
        return
    if settings.device != binding.address:
        raise InterventionRequired('identity_not_verified: CLI address differs from controller')
    path = _directory() / f'cli-{process.pid}.json'
    owner = read_json(_owner_path(binding.fingerprint))
    write_json(path, {'created': creation_time(process.pid), 'path': str(settings.cli.resolve()),
                      'controller': binding.fingerprint, 'nonce': owner['nonce']})
    try:
        yield
    finally:
        path.unlink(missing_ok=True)


def other_cli(row, binding):
    """Unknown, unregistered, expired or reused PIDs always remain blocking."""
    try:
        pid = int(row['pid'])
        record = read_json(_directory() / f'cli-{pid}.json')
        if (not record['created'] or creation_time(pid) != record['created']
                or not row['path'] or Path(row['path']).resolve() != Path(record['path'])):
            return False
        owner = _live(record['controller'], row['parent_pid'])
        return bool(owner and owner['nonce'] == record['nonce']
                    and all(owner['keys'][kind] != digest for kind, digest in binding.keys.items()))
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        return False
