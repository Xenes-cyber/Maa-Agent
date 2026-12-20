"""Enforce the per-user device lease and identify active emulator connections."""
import csv
import json
import os
import subprocess
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

from ..config import RUNTIME
from ..errors import CommandError, InterventionRequired
from . import isolation, leases

LOCK_DIRECTORY = Path(os.environ.get('LOCALAPPDATA', Path.home() / 'AppData/Local')) / 'Maa-Agent/locks'
_EXIT_GRACE = 2.5
_EXIT_INTERVAL = .25


class DeviceBusy(CommandError):
    code, exit_status = 'device_busy', 4

    def __init__(self, message, owners=None):
        super().__init__(message)
        self.owners = owners or []


def _process_rows(*images):
    # Only called with fixed process names, never a configured path.
    condition = ' OR '.join(f"Name='{image}'" for image in images)
    command = ("[Console]::OutputEncoding=[Text.UTF8Encoding]::new(); "
               f"Get-CimInstance Win32_Process -Filter \"{condition}\" | "
               "Select-Object ProcessId,ParentProcessId,ExecutablePath | ConvertTo-Json -Compress")
    result = subprocess.run(['powershell.exe', '-NoProfile', '-Command', command],
                            capture_output=True, text=True, encoding='utf-8-sig', timeout=5,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode:
        raise ValueError(result.stderr.strip())
    rows = json.loads(result.stdout.strip() or '[]')
    return rows if isinstance(rows, list) else [rows]


def process_paths(owners):
    try:
        rows = _process_rows('maa.exe')
        paths = {str(row['ProcessId']): {'path': row.get('ExecutablePath'),
                                         'parent_pid': row.get('ParentProcessId')} for row in rows}
        return [{**owner, **paths.get(owner['pid'], {'path': None})} for owner in owners]
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return [{**owner, 'path_status': str(error)} for owner in owners]


def adb_paths(configured):
    detail = {'configured': str(configured), 'processes': [], 'status': 'unavailable'}
    if os.name != 'nt':
        detail['reason'] = 'Windows process-path query applies on Windows deployments'
        return detail
    try:
        rows = _process_rows('adb.exe', 'HD-Adb.exe')
        detail['processes'] = [{'pid': row['ProcessId'], 'path': row.get('ExecutablePath')} for row in rows]
        paths = [row['path'] for row in detail['processes'] if row['path']]
        detail['status'] = 'mismatch' if any(
            os.path.normcase(str(Path(path).resolve())) != os.path.normcase(str(Path(configured).resolve()))
            for path in paths) else 'aligned' if paths else 'unavailable'
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        detail['reason'] = str(error)
    return detail


def _external_owners(binding):
    """Give an exiting maa-cli a short grace period while holding the device lock."""
    deadline = time.monotonic() + _EXIT_GRACE
    while True:
        output = subprocess.check_output(
            ['tasklist', '/FI', 'IMAGENAME eq maa.exe', '/FO', 'CSV', '/NH'],
            encoding='utf-8', errors='replace', creationflags=subprocess.CREATE_NO_WINDOW)
        owners = [{'image': row[0], 'pid': row[1]} for row in csv.reader(output.splitlines())
                  if len(row) > 1 and row[0].lower() == 'maa.exe']
        if owners and binding:
            owners = [o for o in process_paths(owners) if not leases.other_cli(o, binding)]
        if not owners:
            return []
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return owners if binding else process_paths(owners)
        time.sleep(min(_EXIT_INTERVAL, remaining))


@contextmanager
def device_lock(settings=None, *, account=None):
    """Global by default. Only explicitly verified, distinct bindings can share."""
    from ..accounts.guard import assert_clear
    binding = isolation.configured() if settings is not None else None
    if binding and (settings is None or settings.device != binding.address
                    or account is not None and account != binding.account):
        raise InterventionRequired('identity_not_verified: device or account differs from the selected binding')
    if not binding:
        assert_clear()
    RUNTIME.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        try:
            isolation.acquire(stack, LOCK_DIRECTORY, binding)
        except TimeoutError as error:
            raise DeviceBusy('device_busy: another harness operation owns the device') from error
        if owners := _external_owners(binding):
            raise DeviceBusy(f'device_busy: external MAA/maa-cli processes: {owners}; close an idle desktop MAA window or stop the other controller first', owners)
        if binding:
            isolation.verify(settings, binding)
        with leases.hold(binding):
            assert_clear()
            yield
