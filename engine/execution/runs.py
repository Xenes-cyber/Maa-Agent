"""Discover saved task IDs through local records."""
import re
from datetime import UTC, datetime

from ..config import RUNS, RUNTIME, read_json, write_json


def run_directories(current, legacy, *, prefix=''):
    """Index full IDs once, preferring the current directory for duplicate records."""
    folders = {}
    for root in (legacy, current):
        for folder in root.iterdir() if root.is_dir() else ():
            if (folder.name.startswith(prefix) and re.fullmatch('[0-9a-f]{32}', folder.name)
                    and folder.is_dir()):
                folders[folder.name] = folder
    return folders


def _owner(record):
    owner = record.get('owner', record)
    if isinstance(owner, dict):
        pid, created = owner.get('pid'), owner.get('process_creation_time')
        if type(pid) is int and pid > 0 and type(created) is int:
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


def worker_alive(folder, result):
    """Prefer the worker's identity over the launcher recorded while queued."""
    if (folder / 'host.json').is_file():
        return None  # Managed jobs use daemon-state.json instead.
    owner = _owner(result)
    if owner is None:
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


def list_runs(kind=None, active=False, limit=20, *, managed=False, alive_only=False):
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('limit uses an integer in 1..1000')
    folders = run_directories(RUNS, RUNTIME / 'runs')
    owners = {}
    rows = []
    for run_id, folder in folders.items():
        is_managed = (folder / 'host.json').is_file()
        if managed and not is_managed:
            continue
        request_file, result_file = folder / 'request.json', folder / 'result.json'
        saved, warnings, stamps = {}, [], []
        for name, path in (('request', request_file), ('result', result_file)):
            try:
                stamps.append(path.stat().st_mtime)
                saved[name] = read_json(path)
                if not isinstance(saved[name], dict):
                    raise ValueError('Task records require JSON objects')
            except FileNotFoundError:
                saved[name] = {}
            except (OSError, ValueError) as error:
                saved[name] = {}
                warnings.append(f'{path.name}: {error}')
        request, result = saved['request'], saved['result']
        for name, record in saved.items():
            context = record.get('context')
            if context is not None and not isinstance(context, dict):
                warnings.append(f'{name}.json: Task context requires a JSON object')
                record['context'] = {}
        context = result.get('context') or request.get('context') or {}
        executor = result.get('executor', 'unknown')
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
        is_active = executor in ('queued', 'starting', 'running', 'cancellation_requested') and not archived
        if (kind is not None and context.get('kind') != kind) or (active and not is_active):
            continue
        if not stamps:
            continue
        updated = max(stamps)
        row = {'run_id': run_id, 'context': context, 'executor': executor, 'active': is_active,
               'updated_at': datetime.fromtimestamp(updated, UTC).isoformat(),
               'game_result': result.get('game_result', 'unknown'), 'evidence_dir': str(folder),
               'managed': is_managed, 'archived': archived, 'archive': archive, 'warnings': warnings}
        if is_active and not is_managed:
            owners[run_id] = _owner(result) or _owner(request)
        if context.get('kind') == 'advance-chain' and isinstance(result.get('progress'), dict):
            row['progress'] = {key: result['progress'].get(key) for key in ('current', 'total', 'completed')}
        rows.append(row)
    rows.sort(key=lambda row: (row['updated_at'], row['run_id']), reverse=True)
    # Filtering needs a live count across all candidates; ordinary queries inspect only the page.
    for row in rows if alive_only else rows[:limit]:
        if row['managed']:
            folder = folders[row['run_id']]
            host_file = folder / 'host.json'
            warnings = row['warnings']
            state_file = folder / 'daemon-state.json'
            try:
                state = read_json(state_file) if state_file.is_file() else {}
                if not isinstance(state, dict):
                    raise ValueError('Daemon state requires a JSON object')
                row['process_alive'] = _process_alive(_owner(state))
                host = read_json(host_file)
                if not isinstance(host, dict):
                    raise ValueError('Daemon host requires a JSON object')
                row['task'] = host['task_name']
            except (OSError, ValueError, KeyError) as error:
                warnings.append(f'daemon metadata: {error}')
        elif row['active']:
            row['process_alive'] = _process_alive(owners[row['run_id']])
        row['stale'] = row['active'] and row.get('process_alive') is False
    if alive_only:
        rows = [row for row in rows if row.get('process_alive') is True]
    return {'runs': rows[:limit], 'total': len(rows), 'limit': limit,
            'activity_basis': 'saved_executor and explicit archive; stale means active with process_alive=false',
            'device_access': False, 'scheduler_access': False}
