"""Discover saved task IDs through local records."""
from datetime import datetime, timezone
import json
from .config import RUNS, RUNTIME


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
        if not request_file.is_file() and not result_file.is_file():
            continue
        saved, warnings = {}, []
        for name, path in (('request', request_file), ('result', result_file)):
            try:
                saved[name] = json.loads(path.read_text(encoding='utf-8-sig')) if path.is_file() else {}
                if not isinstance(saved[name], dict):
                    raise ValueError('Task records require JSON objects')
            except (OSError, ValueError) as error:
                saved[name] = {}
                warnings.append(f'{path.name}: {error}')
        request, result = saved['request'], saved['result']
        context = result.get('context') or request.get('context') or {}
        executor = result.get('executor', 'unknown')
        is_active = executor in ('queued', 'starting', 'running', 'cancellation_requested')
        if (kind is not None and context.get('kind') != kind) or (active and not is_active):
            continue
        paths = [path for path in (request_file, result_file) if path.is_file()]
        updated = max(path.stat().st_mtime for path in paths)
        row = {'run_id': run_id, 'context': context, 'executor': executor, 'active': is_active,
               'updated_at': datetime.fromtimestamp(updated, timezone.utc).isoformat(),
               'game_result': result.get('game_result', 'unknown'), 'evidence_dir': str(folder),
               'managed': host_file.is_file(), 'warnings': warnings}
        if row['managed']:
            state_file = folder / 'daemon-state.json'
            try:
                state = json.loads(state_file.read_text(encoding='utf-8-sig')) if state_file.is_file() else {}
                from .daemon import creation_time
                row['process_alive'] = (creation_time(state['pid']) == state.get('process_creation_time')
                                        if state.get('pid') and state.get('process_creation_time') is not None else None)
                row['task'] = json.loads(host_file.read_text(encoding='utf-8-sig'))['task_name']
            except (OSError, ValueError, KeyError) as error:
                warnings.append(f'daemon metadata: {error}')
        rows.append(row)
    rows.sort(key=lambda row: (row['updated_at'], row['run_id']), reverse=True)
    return {'runs': rows[:limit], 'total': len(rows), 'limit': limit,
            'activity_basis': 'saved_executor; process_alive is reported separately for managed runs',
            'device_access': False, 'scheduler_access': False}
