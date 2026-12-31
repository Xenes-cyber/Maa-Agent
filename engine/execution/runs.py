"""Discover saved task IDs through local records."""
import os
import re
from datetime import UTC, datetime

from ..config import RUNS, RUNTIME, read_json, write_json

_ACTIVE = ('queued', 'starting', 'running', 'cancellation_requested')


def run_directories(current, legacy, *, prefix=''):
    """Index full IDs once, preferring the current directory for duplicate records."""
    folders = {}
    for root in (legacy, current):
        if not root.is_dir():
            continue
        with os.scandir(root) as entries:
            for entry in entries:
                if (entry.name.startswith(prefix) and re.fullmatch('[0-9a-f]{32}', entry.name)
                        and entry.is_dir()):
                    folders[entry.name] = root / entry.name
    return folders


def _owner(record):
    owner = record.get('owner', record)
    if isinstance(owner, dict):
        pid, created = owner.get('pid'), owner.get('process_creation_time')
        if type(pid) is int and 0 < pid <= 0xFFFFFFFF and type(created) is int and 0 < created <= 0xFFFFFFFFFFFFFFFF:
            return pid, created
    return None


def _process_alive(owner):
    if owner is None:
        return None
    from ..managed.daemon import creation_time
    pid, created = owner
    try:
        return creation_time(pid) == created
    except (AttributeError, OSError):
        return None


def daemon_alive(state: dict, *, require_process_exit=False) -> bool | None:
    """Distinguish a finished host from missing or inaccessible process information."""
    ended = state.get('ended_at')
    if not require_process_exit and isinstance(ended, str):
        try:
            if datetime.fromisoformat(ended).tzinfo is not None:
                return False
        except ValueError:
            pass
    return _process_alive(_owner(state))


def _has_worker_identity(result):
    # An incomplete worker publication must not fall back to a dead launcher.
    return any(key in result for key in ('owner', 'pid', 'process_creation_time'))


def worker_alive(folder, result):
    """Prefer the worker's identity over the launcher recorded while queued."""
    if (folder / 'host.json').is_file():
        return None  # Managed jobs use daemon-state.json instead.
    owner = _owner(result)
    if not _has_worker_identity(result):
        try:
            request = read_json(folder / 'request.json')
        except (OSError, ValueError):
            return None
        if isinstance(request, dict):
            owner = _owner(request)
    return _process_alive(owner)


def archive_run(run_id, reason=None):
    from .runner import run_folder
    folder = run_folder(run_id)
    if not any((folder / name).is_file() for name in ('request.json', 'result.json')):
        raise ValueError('Select an existing task record to archive')
    record = {'archived': True, 'archived_at': datetime.now(UTC).isoformat(),
              'reason': reason or 'operator_archived_history'}
    write_json(folder / 'archive.json', record)
    return {'run_id': run_id, **record, 'record_only': True, 'process_stopped': False, 'evidence_dir': str(folder)}


def _run_record(path, warnings, stamps):
    try:
        stamps.append(path.stat().st_mtime)
        record = read_json(path)
        if not isinstance(record, dict):
            raise ValueError('Task records require JSON objects')
        context = record.get('context')
        if context is not None and not isinstance(context, dict):
            warnings.append(f'{path.name}: Task context requires a JSON object')
            record['context'] = {}
        return record
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        warnings.append(f'{path.name}: {error}')
        return {}


def _saved_run(folder, kind, active, managed):
    """An active query needs no request, archive or host details for completed jobs."""
    host = folder / 'host.json'
    if managed and not host.is_file():
        return None
    warnings, stamps = [], []
    result = _run_record(folder / 'result.json', warnings, stamps)
    executor = result.get('executor', 'unknown')
    if active and executor not in _ACTIVE:
        return None
    request = _run_record(folder / 'request.json', warnings, stamps)
    context = result.get('context') or request.get('context') or {}
    if not stamps or (kind is not None and context.get('kind') != kind):
        return None
    archive = {}
    try:
        archive = read_json(folder / 'archive.json')
        if not isinstance(archive, dict):
            raise ValueError('Archive records require a JSON object')
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as error:
        archive = {}
        warnings.append(f'archive.json: {error}')
    archived = archive.get('archived') is True
    if active and archived:
        return None
    row = {'run_id': folder.name, 'context': context, 'executor': executor,
           'active': executor in _ACTIVE and not archived,
           'updated_at': datetime.fromtimestamp(max(stamps), UTC).isoformat(),
           'game_result': result.get('game_result', 'unknown'), 'evidence_dir': str(folder),
           'managed': managed or host.is_file(), 'archived': archived, 'archive': archive, 'warnings': warnings}
    if context.get('kind') == 'advance-chain' and isinstance(result.get('progress'), dict):
        row['progress'] = {key: result['progress'].get(key) for key in ('current', 'total', 'completed')}
    return row, _owner(result) if _has_worker_identity(result) else _owner(request)


def _check_liveness(folder, row, owner):
    if row['managed']:
        state_file = folder / 'daemon-state.json'
        try:
            state = read_json(state_file) if state_file.is_file() else {}
            if not isinstance(state, dict):
                raise ValueError('Daemon state requires a JSON object')
            row['process_alive'] = daemon_alive(state)
            host = read_json(folder / 'host.json')
            if not isinstance(host, dict):
                raise ValueError('Daemon host requires a JSON object')
            row['task'] = host['task_name']
        except (OSError, ValueError, KeyError) as error:
            row['warnings'].append(f'daemon metadata: {error}')
    elif row['active']:
        row['process_alive'] = _process_alive(owner)
    row['stale'] = row['active'] and row.get('process_alive') is False


def list_runs(kind=None, active=False, limit=20, *, managed=False, alive_only=False, include_stale=False):
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('limit uses an integer in 1..1000')
    folders = run_directories(RUNS, RUNTIME / 'runs')
    filter_stale = active and not include_stale and not alive_only
    hidden = 0
    records = []
    for folder in folders.values():
        saved = _saved_run(folder, kind, active, managed)
        if not saved:
            continue
        row, owner = saved
        if filter_stale or alive_only:
            _check_liveness(folder, row, owner)
            if row['stale'] and not row['managed'] and row['executor'] in ('queued', 'starting'):
                # A detached worker can publish its own identity just as its launcher exits.
                fresh = _saved_run(folder, kind, active, managed)
                if not fresh:
                    continue
                if fresh[1] != owner or fresh[0]['managed'] or fresh[0]['executor'] != row['executor']:
                    row, owner = fresh
                    _check_liveness(folder, row, owner)
            if filter_stale and row['stale']:
                hidden += 1
                continue
            if alive_only and row.get('process_alive') is not True:
                continue
        records.append((row, owner))
    records.sort(key=lambda item: (item[0]['updated_at'], item[0]['run_id']), reverse=True)
    # Ordinary history queries only inspect the returned page.
    rows = []
    for row, owner in records[:limit]:
        if 'stale' not in row:
            _check_liveness(folders[row['run_id']], row, owner)
        rows.append(row)
    return {'runs': rows, 'total': len(records), 'limit': limit,
            'hidden_stale': hidden,
            'activity_basis': ('saved activity excluding confirmed dead owners' if filter_stale else
                               'saved_executor and explicit archive; stale means active with process_alive=false'),
            'device_access': False, 'scheduler_access': False}
