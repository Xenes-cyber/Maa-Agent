"""Local log facts and time-scoped MAA evidence, independent of device access."""
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
import re
from ..config import RUNS, write_json, read_json
from .evidence import attach_evidence as attach_evidence

STAMP = re.compile(r'^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:\.\d+)?)\]')
CALLBACK = re.compile(r'append_callback\s*\|\s*(\w+)\s+(\{.*)')


def now():
    return datetime.now(timezone.utc).isoformat()


def timestamp(value):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError('Expected an ISO timestamp')
    value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    return value.astimezone(timezone.utc)


def maa_shots(root, since, until, limit=12):
    root = Path(root)
    start, end = timestamp(since), timestamp(until)
    shots = []
    for path in root.rglob('*_raw.png') if root.is_dir() else ():
        if path.is_symlink():
            continue
        try:
            observed = datetime.strptime(path.name.removesuffix('_raw.png'), '%Y.%m.%d-%H.%M.%S.%f').astimezone(timezone.utc)
        except ValueError:
            observed = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
        if start <= observed <= end:
            shots.append({'path': str(path.resolve()), 'observed_at': observed.isoformat(), 'source': 'maa_debug'})
    return sorted(shots, key=lambda row: row['observed_at'])[-limit:]


def failure_evidence(settings, folder, since, capture=None):
    """Capture first, then list native captures; capture errors stay diagnostic."""
    folder = Path(folder)
    result = {'observed_at': now(), 'shot_now': None, 'maa_shots': []}
    try:
        if capture is None:
            from ..device.vision import ReadOnlyCapture
            capture = ReadOnlyCapture(settings).capture
        shot = capture(folder / 'failure.png')
        if not isinstance(shot, dict) or not isinstance(shot.get('path'), str):
            raise ValueError('Screenshot result requires a path and observation time')
        result['shot_now'] = shot
    except Exception as error:
        result['capture_error'] = str(error)
    for root in (folder / 'debug', settings.data / 'debug'):
        try:
            result['maa_shots'].extend(maa_shots(root, since, now()))
        except OSError as error:
            result.setdefault('native_capture_errors', []).append(str(error))
    write_failure_evidence(folder, result)
    return result


def write_failure_evidence(folder, result):
    """Keep the original failure visible even when the evidence cannot be saved."""
    try:
        write_json(folder / 'failure-evidence.json', result)
    except OSError as error:
        result['evidence_write_error'] = str(error)


def _event(message, body, at, source):
    return {'event': message, 'body': body, 'at': at, 'source': source}


def _parse_log_line(line):
    match = STAMP.match(line)
    if match:
        return timestamp(match[1]), None
    parsed = None
    if line.startswith('{'):
        try:
            parsed = json.loads(line)
            return timestamp(parsed.get('observed_at')), parsed
        except ValueError:
            # A usable callback may have a malformed timestamp.
            pass
    return None, parsed


def log_time(line):
    return _parse_log_line(line)[0]


def window_slice(path, start, end, budget):
    """Locate the requested time before applying the retained-byte budget."""
    size = path.stat().st_size
    indexed = False
    offset = max(0, size - budget)
    with path.open('rb') as file:
        if start is not None:
            low, high = 0, size
            indexed = True
            while high - low > 65536:
                middle = (low + high) // 2
                file.seek(middle)
                file.readline()
                found = None
                for _ in range(128):
                    line = file.readline(16384)
                    if not line:
                        break
                    found = log_time(line.decode('utf-8-sig', errors='replace'))
                    if found is not None:
                        break
                if found is None:
                    indexed = False
                    break
                if found < start - timedelta(seconds=3):
                    low = file.tell()
                else:
                    high = middle
            if indexed:
                offset = low
        file.seek(offset)
        if offset and not indexed:
            file.readline()
        offset = file.tell()
        data, used, cut = [], 0, False
        while True:
            line = file.readline(budget - used + 1)
            if not line:
                break
            at = log_time(line.decode('utf-8-sig', errors='replace'))
            if at is not None and start is not None and at < start - timedelta(seconds=3):
                continue
            if at is not None and end is not None and at > end + timedelta(seconds=5):
                break
            if used + len(line) > budget:
                cut = True
                break
            data.append(line)
            used += len(line)
    return b''.join(data), offset, indexed, cut or (offset > 0 and not indexed)


def _diagnostic_sources(run_id, log_dir, since, until):
    if run_id:
        from ..execution.runner import run_folder
        folder = run_folder(run_id)
    elif log_dir is None:
        choices = sorted(RUNS.glob('*/result.json'), key=lambda p: p.stat().st_mtime, reverse=True)
        folder = None
        for candidate in choices:
            row = read_json(candidate)
            if row.get('error') or row.get('executor') in ('failed', 'error', 'timed_out') or row.get('game_result') in ('failed', 'partial_clear'):
                folder = candidate.parent
                break
        if folder is None:
            raise ValueError('Select a run ID or --log-dir PATH')
    else:
        folder = None
    roots, windows = [], []
    if folder:
        if not folder.is_dir():
            raise ValueError('Unknown run')
        roots.append(folder)
        for path in folder.rglob('execution-window.json'):
            row = read_json(path)
            windows.append(row)
            if row.get('debug_dir'):
                roots.append(Path(row['debug_dir']))
    if log_dir:
        log_dir = Path(log_dir).expanduser().resolve()
        if not log_dir.is_dir():
            raise ValueError(f'not_found: log directory {log_dir}')
        roots.append(log_dir)
    start = timestamp(since) if since else min((timestamp(w['started_at']) for w in windows), default=None)
    end = timestamp(until) if until else max((timestamp(w.get('ended_at') or now()) for w in windows), default=None)
    if start and end and start > end:
        raise ValueError('until must follow since')
    return folder, roots, start, end


def _read_records(roots, start, end):
    files, seen, total_bytes, truncated = [], set(), 0, False
    budget = 16 * 1024**2
    records = []
    for root in roots:
        paths = sorted((p for p in root.rglob('*') if p.is_file() and re.search(r'\.(?:log|jsonl)(?:\.\d+)?$', p.name, re.I)),
                       key=lambda p: p.stat().st_mtime, reverse=True) if root.is_dir() else []
        for path in paths:
            if path.is_symlink():
                continue
            resolved = path.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            source_path = str(resolved)
            remaining = budget - total_bytes
            if remaining <= 0:
                truncated = True
                break
            try:
                data, offset, indexed, cut = window_slice(path, start, end, remaining)
            except OSError as error:
                files.append({'path': source_path, 'error': str(error)})
                truncated = True
                continue
            total_bytes += len(data)
            truncated |= cut
            files.append({'path': source_path, 'bytes_read': len(data), 'tail_only': bool(offset and not indexed), 'window_indexed': indexed})
            for number, line in enumerate(data.decode('utf-8-sig', errors='replace').splitlines(), 1):
                at, parsed = _parse_log_line(line)
                if at and ((start and at < start - timedelta(seconds=3)) or (end and at > end + timedelta(seconds=5))):
                    continue
                source = {'path': source_path, 'line': number, 'tail_offset': offset}
                records.append((at, line, parsed, source))
    # Stable sorting retains file and line order for tied or absent timestamps.
    earliest = datetime.min.replace(tzinfo=timezone.utc)
    records.sort(key=lambda record: record[0] or earliest)
    return records, files, total_bytes, truncated


def _record_step(facts, details, found, stamp, source):
    matched = found.get('text') or found.get('template')
    step = {'at': stamp, 'task': details.get('task'), 'action': details.get('action'), 'matched': matched, 'source': source}
    facts['steps'].append(step)
    if matched and details.get('algorithm') != 'JustReturn':
        facts['last_match'] = step
    if 'Loading' in (details.get('task') or ''):
        waits = facts['waits']
        if waits and waits[-1]['task'] == step['task'] and waits[-1].get('_open'):
            waits[-1].update(last=stamp, count=waits[-1]['count'] + 1)
        else:
            waits.append({'task': step['task'], 'first': stamp, 'last': stamp, 'count': 1, '_open': True})
    elif facts['waits']:
        facts['waits'][-1]['_open'] = False


def _decode_callback(line, parsed):
    callback = CALLBACK.search(line)
    if callback:
        try:
            body, _ = json.JSONDecoder().raw_decode(callback[2])
            return {'event': callback[1], 'body': body}
        except ValueError:
            pass
    return parsed


def _collect_facts(records):
    facts = {key: [] for key in ('steps', 'tried', 'ocr', 'waits', 'screencap_failures', 'errors', 'taskchains')}
    facts.update(last_match=None)
    truncated = False
    ocr_seen = {}
    for at, line, raw, source in records:
        stamp = at.isoformat() if at else None
        parsed = _decode_callback(line, raw)
        if isinstance(parsed, dict) and ('body' in parsed or 'cur_task' in parsed):
            body = parsed.get('body', parsed)
            if not isinstance(body, dict):
                truncated = True
                continue
            message = parsed.get('event', parsed.get('message'))
            if message in ('SubTaskStart', 20001) and (
                    body.get('subtask') == 'ProcessTask' or str(body.get('class', '')).endswith('ProcessTask')):
                details = body.get('details') or {}
                if not isinstance(details, dict) or not isinstance(details.get('task') or '', str):
                    truncated = True
                    continue
                found = details.get('result') or {}
                if not isinstance(found, dict):
                    truncated = True
                    found = {}
                _record_step(facts, details, found, stamp, source)
            elif message in ('SubTaskError', 'TaskChainError', 0, 1, 10000, 20000):
                facts['errors'].append(_event(message, body, stamp, source))
            elif message in ('TaskChainStart', 'TaskChainCompleted', 10001, 10002):
                facts['taskchains'].append(_event(message, body, stamp, source))
            if 'cur_task' in body:
                facts['tried'].append({'at': stamp, 'cur_task': body.get('cur_task'), 'first': body.get('first'), 'source': source})
        if 'cur_task' in line and not isinstance(parsed, dict):
            try:
                body, _ = json.JSONDecoder().raw_decode(line[line.index('{'):])
                facts['tried'].append({'at': stamp, 'cur_task': body.get('cur_task'), 'first': body.get('first'), 'source': source})
            except ValueError:
                pass
        for text in re.findall(r'text: (.*?), rect', line):
            key = text.strip()
            row = ocr_seen.setdefault(key, {'text': key, 'first': stamp, 'last': stamp, 'count': 0, 'source': source})
            row.update(last=stamp, count=row['count'] + 1)
        if re.search(r'screencap', line, re.I) and re.search(r'\b(?:ERR|ERROR|failed)\b|\bret -?[1-9]\d*', line, re.I):
            facts['screencap_failures'].append({'at': stamp, 'message': line[:1500], 'source': source})
        elif re.search(r'\b(?:ERR|ERROR)\b', line):
            facts['errors'].append({'at': stamp, 'message': line[:1500], 'source': source})
    facts['ocr'] = list(ocr_seen.values())
    for row in facts['waits']:
        row.pop('_open', None)
        row['seconds'] = (timestamp(row['last']) - timestamp(row['first'])).total_seconds() if row['last'] and row['first'] else None
    return facts, truncated


def explain(run_id=None, log_dir=None, since=None, until=None, limit=100):
    if type(limit) is not int or not 1 <= limit <= 2000:
        raise ValueError('limit uses 1..2000')
    folder, roots, start, end = _diagnostic_sources(run_id, log_dir, since, until)
    records, files, total_bytes, cut = _read_records(roots, start, end)
    facts, malformed = _collect_facts(records)
    totals = {key: len(value) for key, value in facts.items() if isinstance(value, list)}
    for key, value in facts.items():
        if isinstance(value, list):
            facts[key] = value[-limit:]
    evidence = []
    if folder:
        for path in folder.rglob('failure-evidence.json'):
            evidence.append(read_json(path))
    return {
        'run_id': folder.name if folder else None,
        'window': {'since': start.isoformat() if start else None, 'until': end.isoformat() if end else None},
        'facts': facts, 'totals': totals, 'logs': files, 'bytes_read': total_bytes,
        'truncated': cut or malformed or any(n > limit for n in totals.values()),
        'evidence': evidence, 'device_access': False,
    }


def review_frames(run_id, since=0, until=None, limit=12):
    from ..execution.runner import run_folder
    root = run_folder(run_id)
    if not root.is_dir():
        raise ValueError('Unknown run')
    if since < 0 or (until is not None and until < since):
        raise ValueError('Frame review requires 0 <= since <= until')
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('limit uses 1..100')
    selected = []
    for path in root.rglob('frames.json'):
        document = read_json(path)
        phase = str(path.parent.relative_to(root))
        for row in document.get('frames', []):
            if row['elapsed_seconds'] >= since and (until is None or row['elapsed_seconds'] <= until):
                selected.append({**row, 'phase': phase})
    total = len(selected)
    if total > limit:
        indices = sorted({round(i * (total - 1) / (limit - 1)) for i in range(limit)}) if limit > 1 else [total - 1]
        selected = [selected[index] for index in indices]
    for row in selected:
        row['screenshot_available'] = Path(row['path']).is_file()
    return {'run_id': run_id, 'frames': selected, 'frames_total': total, 'time_base': 'executor_wall_seconds',
            'interpretation': 'Captured observations; compare with action/log facts to assess battle timing', 'device_access': False}
