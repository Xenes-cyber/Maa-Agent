"""Enforce the per-user device lease and identify active emulator connections."""
from contextlib import contextmanager
import csv
import json
import os
from pathlib import Path
import subprocess

from ..config import RUNTIME

LOCK_DIRECTORY = Path(os.environ.get('LOCALAPPDATA', Path.home() / 'AppData/Local')) / 'Maa-Agent/locks'


class DeviceBusy(ValueError):
    def __init__(self, message, owners=None):
        super().__init__(message)
        self.owners = owners or []


def _process_rows(image):
    command = ("[Console]::OutputEncoding=[Text.UTF8Encoding]::new(); "
               f"Get-CimInstance Win32_Process -Filter \"Name='{image}'\" | "
               "Select-Object ProcessId,ExecutablePath | ConvertTo-Json -Compress")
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
        paths = {str(row['ProcessId']): row.get('ExecutablePath') for row in rows}
        return [{**owner, 'path': paths.get(owner['pid'])} for owner in owners]
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return [{**owner, 'path_status': str(error)} for owner in owners]


def adb_paths(configured):
    detail = {'configured': str(configured), 'processes': [], 'status': 'unavailable'}
    if os.name != 'nt':
        detail['reason'] = 'Windows process-path query applies on Windows deployments'
        return detail
    try:
        rows = _process_rows('adb.exe')
        detail['processes'] = [{'pid': row['ProcessId'], 'path': row.get('ExecutablePath')} for row in rows]
        paths = [row['path'] for row in detail['processes'] if row['path']]
        detail['status'] = 'mismatch' if any(
            os.path.normcase(str(Path(path).resolve())) != os.path.normcase(str(Path(configured).resolve()))
            for path in paths) else 'aligned' if paths else 'unavailable'
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        detail['reason'] = str(error)
    return detail


@contextmanager
def device_lock():
    """One active controller per user, shared across checkout/runtime locations."""
    from ..accounts.guard import assert_clear
    assert_clear()
    RUNTIME.mkdir(parents=True, exist_ok=True)
    LOCK_DIRECTORY.mkdir(parents=True, exist_ok=True)
    with (LOCK_DIRECTORY / 'device.lock').open('a+b') as file:
        import msvcrt
        file.seek(0)
        try:
            if file.read(1) == b'':
                file.write(b'0')
                file.flush()
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise DeviceBusy('device_busy: another harness operation owns the device') from error
        try:
            output = subprocess.check_output(['tasklist','/FI','IMAGENAME eq maa.exe','/FO','CSV','/NH'], encoding='utf-8', errors='replace', creationflags=subprocess.CREATE_NO_WINDOW)
            owners = [{'image': row[0], 'pid': row[1]} for row in csv.reader(output.splitlines())
                      if len(row) > 1 and row[0].lower() == 'maa.exe']
            if owners:
                owners = process_paths(owners)
                raise DeviceBusy(f'device_busy: external MAA/maa-cli processes: {owners}; close an idle desktop MAA window or stop the other controller first', owners)
            yield
        finally:
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
