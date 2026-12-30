"""Match native children and known maa-cli processes to a verified, live owner."""
import ctypes
import json
import os
import re
import subprocess
import sys
from contextlib import contextmanager, suppress
from ctypes import wintypes
from pathlib import Path
from uuid import uuid4

from ..config import file_lock, read_json, write_json
from ..errors import InterventionRequired
from . import isolation


def creation_time(pid, *, strict=False):
    """Return the birth time. Strict callers also require an unsignaled process handle."""
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetProcessTimes.argtypes = (wintypes.HANDLE, *([ctypes.POINTER(wintypes.FILETIME)] * 4))
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    # SYNCHRONIZE lets a strict lookup check liveness on the same handle as the timestamp.
    handle = kernel.OpenProcess(0x1000 | (0x00100000 if strict else 0), False, pid)
    if not handle:
        # An absent PID gives ERROR_INVALID_PARAMETER. Access denial is inconclusive.
        if strict and (code := ctypes.get_last_error()) != 87:
            raise ctypes.WinError(code)
        return None
    try:
        values = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *(ctypes.byref(value) for value in values)):
            if strict:
                raise ctypes.WinError(ctypes.get_last_error())
            return None
        if strict:
            # A parent may keep a handle open after exit, so the birth time can still match.
            kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
            kernel.WaitForSingleObject.restype = wintypes.DWORD
            outcome = kernel.WaitForSingleObject(handle, 0)
            if outcome == 0:  # WAIT_OBJECT_0
                return None
            if outcome != 258:  # WAIT_TIMEOUT
                raise ctypes.WinError(ctypes.get_last_error())
        return values[0].dwHighDateTime * 2**32 + values[0].dwLowDateTime
    finally:
        kernel.CloseHandle(handle)


_STILL_ACTIVE = 259
_JOB_OBJECT_EXTENDED_LIMIT_INFO = 9
_JOB_OBJECT_LIMIT_BREAKAWAY_OK = 0x00000800
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_TH32CS_SNAPPROCESS = 0x00000002
_DETACHED_WORKER = False
_WATCHED_CALLER: tuple[tuple[int, int], ...] | None = None
_CALLER_INITIALIZED = False


def set_detached_worker(detached: bool = True) -> None:
    global _DETACHED_WORKER, _WATCHED_CALLER, _CALLER_INITIALIZED
    _DETACHED_WORKER = detached
    _WATCHED_CALLER = None
    _CALLER_INITIALIZED = detached


def process_active(pid: int, expected_created: int | None = None) -> bool:
    """Fast Win32 check that PID is still running (STILL_ACTIVE) with the same birth time."""
    if os.name != 'nt' or not pid or pid <= 0:
        return False
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel.GetExitCodeProcess.restype = wintypes.BOOL
    kernel.GetProcessTimes.argtypes = (wintypes.HANDLE, *([ctypes.POINTER(wintypes.FILETIME)] * 4))
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return False
    try:
        code = wintypes.DWORD()
        if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != _STILL_ACTIVE:
            return False
        if expected_created is not None:
            values = [wintypes.FILETIME() for _ in range(4)]
            if not kernel.GetProcessTimes(handle, *(ctypes.byref(value) for value in values)):
                return False
            actual = values[0].dwHighDateTime * 2**32 + values[0].dwLowDateTime
            if actual != expected_created:
                return False
        return True
    finally:
        kernel.CloseHandle(handle)


def _snapshot_parent(pid: int) -> tuple[int, str] | None:
    if os.name != 'nt' or pid <= 0:
        return None

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ('dwSize', wintypes.DWORD),
            ('cntUsage', wintypes.DWORD),
            ('th32ProcessID', wintypes.DWORD),
            ('th32DefaultHeapID', ctypes.c_size_t),
            ('th32ModuleID', wintypes.DWORD),
            ('cntThreads', wintypes.DWORD),
            ('th32ParentProcessID', wintypes.DWORD),
            ('pcPriClassBase', wintypes.LONG),
            ('dwFlags', wintypes.DWORD),
            ('szExeFile', wintypes.WCHAR * 260),
        ]

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.Process32FirstW.argtypes = (wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W))
    kernel.Process32FirstW.restype = wintypes.BOOL
    kernel.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W))
    kernel.Process32NextW.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    invalid = wintypes.HANDLE(-1).value
    snap = kernel.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snap or snap == invalid:
        return None
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if not kernel.Process32FirstW(snap, ctypes.byref(entry)):
            return None
        while True:
            if entry.th32ProcessID == pid:
                return int(entry.th32ParentProcessID), entry.szExeFile
            if not kernel.Process32NextW(snap, ctypes.byref(entry)):
                return None
    finally:
        kernel.CloseHandle(snap)


def foreground_caller() -> tuple[tuple[int, int], ...] | None:
    """Record live parent chain (including venv stub's caller) for synchronous foreground commands."""
    global _WATCHED_CALLER, _CALLER_INITIALIZED
    if os.name != 'nt' or _DETACHED_WORKER:
        return None
    if _CALLER_INITIALIZED:
        return _WATCHED_CALLER
    _CALLER_INITIALIZED = True
    ppid = os.getppid()
    born = creation_time(ppid) if ppid else None
    if not ppid or not born or not process_active(ppid, born):
        _WATCHED_CALLER = None
        return None
    watched = [(ppid, born)]
    if sys.prefix != sys.base_prefix:
        info = _snapshot_parent(ppid)
        if info is not None:
            grand_pid, exe_name = info
            if exe_name.lower() in ('python.exe', 'pythonw.exe') and grand_pid > 0:
                grand_born = creation_time(grand_pid)
                if grand_born and grand_born <= born and process_active(grand_pid, grand_born):
                    watched.append((grand_pid, grand_born))
    _WATCHED_CALLER = tuple(watched)
    return _WATCHED_CALLER


def caller_alive(watched: tuple[tuple[int, int], ...] | None) -> bool:
    if not watched:
        return True
    return all(process_active(pid, born) for pid, born in watched)


@contextmanager
def kill_on_close_job(process):
    """Bind a foreground child process to a Windows Job Object so TerminateProcess never orphans it."""
    handle = getattr(process, '_handle', None)
    if os.name != 'nt' or not isinstance(handle, int) or isinstance(handle, bool) or int(handle) <= 0:
        yield
        return
    raw_handle = int(handle)

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ('PerProcessUserTimeLimit', ctypes.c_int64),
            ('PerJobUserTimeLimit', ctypes.c_int64),
            ('LimitFlags', wintypes.DWORD),
            ('MinimumWorkingSetSize', ctypes.c_size_t),
            ('MaximumWorkingSetSize', ctypes.c_size_t),
            ('ActiveProcessLimit', wintypes.DWORD),
            ('Affinity', ctypes.c_size_t),
            ('PriorityClass', wintypes.DWORD),
            ('SchedulingClass', wintypes.DWORD),
        ]

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ('ReadOperationCount', ctypes.c_uint64),
            ('WriteOperationCount', ctypes.c_uint64),
            ('OtherOperationCount', ctypes.c_uint64),
            ('ReadTransferCount', ctypes.c_uint64),
            ('WriteTransferCount', ctypes.c_uint64),
            ('OtherTransferCount', ctypes.c_uint64),
        ]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ('BasicLimitInformation', JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ('IoInfo', IO_COUNTERS),
            ('ProcessMemoryLimit', ctypes.c_size_t),
            ('JobMemoryLimit', ctypes.c_size_t),
            ('PeakProcessMemoryUsed', ctypes.c_size_t),
            ('PeakJobMemoryUsed', ctypes.c_size_t),
        ]

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    kernel.SetInformationJobObject.restype = wintypes.BOOL
    kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)

    job = kernel.CreateJobObjectW(None, None)
    if not job:
        yield
        return
    try:
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = (
            _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | _JOB_OBJECT_LIMIT_BREAKAWAY_OK
        )
        if kernel.SetInformationJobObject(
            job, _JOB_OBJECT_EXTENDED_LIMIT_INFO, ctypes.byref(info), ctypes.sizeof(info)
        ):
            with suppress(OSError):
                kernel.AssignProcessToJobObject(job, wintypes.HANDLE(raw_handle))
        yield
    finally:
        kernel.CloseHandle(job)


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
