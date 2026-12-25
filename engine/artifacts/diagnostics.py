"""Local log facts and time-scoped MAA evidence, independent of device access."""
import json
import re
from datetime import UTC, datetime
from pathlib import Path

from ..config import RUNS, read_json, write_json
from ..contracts import Object
from ..device.recognition.uid import redact_diagnostics
from ..errors import NotFound
from .log_reader import decode_callback, read_records, required_timestamp


def now():
    return datetime.now(UTC).isoformat()


def maa_shots(root, since, until, limit=12):
    root = Path(root)
    start, end = required_timestamp(since), required_timestamp(until)
    shots = []
    for path in root.rglob('*_raw.png') if root.is_dir() else ():
        if path.is_symlink():
            continue
        try:
            observed = datetime.strptime(path.name.removesuffix('_raw.png'), '%Y.%m.%d-%H.%M.%S.%f').astimezone(UTC)
        except ValueError:
            observed = datetime.fromtimestamp(path.stat().st_mtime, UTC)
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


def _diagnostic_sources(run_id, log_dir, since, until):
    if run_id is not None:
        from ..execution.runner import run_folder
        folder = run_folder(run_id, allow_prefix=True)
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
            raise NotFound(f'not_found: log directory {log_dir}')
        roots.append(log_dir)
    start = required_timestamp(since) if since else min((required_timestamp(w['started_at']) for w in windows), default=None)
    end = required_timestamp(until) if until else max((required_timestamp(w.get('ended_at') or now()) for w in windows), default=None)
    if start and end and start > end:
        raise ValueError('until must follow since')
    return folder, roots, start, end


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


def _collect_facts(records):
    facts: Object = {key: [] for key in ('steps', 'tried', 'ocr', 'waits', 'screencap_failures', 'errors', 'taskchains')}
    facts.update(last_match=None)
    truncated = False
    ocr_seen = {}
    for at, line, raw, source in records:
        stamp = at.isoformat() if at else None
        parsed = decode_callback(line, raw)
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
        row['seconds'] = None
        if row['last'] and row['first']:
            row['seconds'] = (required_timestamp(row['last']) - required_timestamp(row['first'])).total_seconds()
    return facts, truncated


def explain(run_id=None, log_dir=None, since=None, until=None, limit=100):
    from .timeline import collect_run_timelines

    if type(limit) is not int or not 1 <= limit <= 2000:
        raise ValueError('limit uses 1..2000')
    folder, roots, start, end = _diagnostic_sources(run_id, log_dir, since, until)
    records, files, total_bytes, cut = read_records(roots, start, end)
    facts, malformed = _collect_facts(records)
    totals = {key: len(value) for key, value in facts.items() if isinstance(value, list)}
    for key, value in facts.items():
        if isinstance(value, list):
            facts[key] = value[-limit:]
    evidence = []
    aligned_timelines = {}
    if folder:
        for path in folder.rglob('failure-evidence.json'):
            evidence.append(read_json(path))
        aligned_timelines = collect_run_timelines(folder, write=True)
    payload = {
        'run_id': folder.name if folder else None,
        'window': {'since': start.isoformat() if start else None, 'until': end.isoformat() if end else None},
        'facts': facts, 'totals': totals, 'logs': files, 'bytes_read': total_bytes,
        'truncated': cut or malformed or any(n > limit for n in totals.values()),
        'evidence': evidence, 'device_access': False,
    }
    if aligned_timelines:
        payload['aligned_timeline'] = (aligned_timelines['root']
                                       if set(aligned_timelines) == {'root'} else aligned_timelines)
    return redact_diagnostics(payload)


def review_frames(run_id, since=0, until=None, limit=12, *, phase=None, time_base='executor',
                  battle_start=None, leak_at=None):
    from ..execution.runner import run_folder
    from .timeline import collect_run_timelines, select_frames
    root = run_folder(run_id, allow_prefix=True)
    if not root.is_dir():
        raise ValueError('Unknown run')
    selected = select_frames(root, phase, time_base, since, until, limit, battle_start, leak_at)
    aligned_timelines = collect_run_timelines(root, write=True)
    if phase and phase in aligned_timelines:
        selected['aligned_timeline'] = aligned_timelines[phase]
    elif aligned_timelines:
        selected['aligned_timeline'] = (aligned_timelines['root']
                                        if set(aligned_timelines) == {'root'} else aligned_timelines)
    return {'run_id': root.name, 'device_access': False, **selected}
