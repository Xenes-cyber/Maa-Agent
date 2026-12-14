"""Discover saved task IDs through local records."""
from datetime import datetime, timezone
from ..config import RUNS, RUNTIME, write_json, read_json


def archive_run(run_id, reason=None):
    from .runner import run_folder
    folder = run_folder(run_id)
    if not any((folder / name).is_file() for name in ('request.json', 'result.json')):
        raise ValueError('Select an existing task record to archive')
    record = {'archived': True, 'archived_at': datetime.now(timezone.utc).isoformat(),
              'reason': reason or 'operator_archived_history'}
    write_json(folder / 'archive.json', record)
    return {'run_id': run_id, **record, 'record_only': True, 'process_stopped': False, 'evidence_dir': str(folder)}


def list_runs(kind=None, active=False, limit=20, *, managed=False):
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('limit uses an integer in 1..1000')
    folders = {}
    for root in (RUNTIME / 'runs', RUNS):
        for folder in root.iterdir() if root.is_dir() else ():
            if folder.is_dir() and len(folder.name) == 32 and all(c in '0123456789abcdef' for c in folder.name):
                folders[folder.name] = folder
    rows = []
    for run_id, folder in folders.items():
        host_file = folder / 'host.json'
        if managed and not host_file.is_file():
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
               'updated_at': datetime.fromtimestamp(updated, timezone.utc).isoformat(),
               'game_result': result.get('game_result', 'unknown'), 'evidence_dir': str(folder),
               'managed': host_file.is_file(), 'archived': archived, 'archive': archive, 'warnings': warnings}
        if context.get('kind') == 'advance-chain' and isinstance(result.get('progress'), dict):
            row['progress'] = {key: result['progress'].get(key) for key in ('current', 'total', 'completed')}
        rows.append(row)
    rows.sort(key=lambda row: (row['updated_at'], row['run_id']), reverse=True)
    selected = rows[:limit]
    for row in selected:
        if row['managed']:
            folder = folders[row['run_id']]
            host_file = folder / 'host.json'
            warnings = row['warnings']
            state_file = folder / 'daemon-state.json'
            try:
                state = read_json(state_file) if state_file.is_file() else {}
                if not isinstance(state, dict):
                    raise ValueError('Daemon state requires a JSON object')
                from ..managed.daemon import creation_time
                row['process_alive'] = (creation_time(state['pid']) == state.get('process_creation_time')
                                        if state.get('pid') and state.get('process_creation_time') is not None else None)
                host = read_json(host_file)
                if not isinstance(host, dict):
                    raise ValueError('Daemon host requires a JSON object')
                row['task'] = host['task_name']
            except (OSError, ValueError, KeyError) as error:
                warnings.append(f'daemon metadata: {error}')
    return {'runs': selected, 'total': len(rows), 'limit': limit,
            'activity_basis': 'saved_executor and explicit archive; process_alive is separate for managed runs',
            'device_access': False, 'scheduler_access': False}
