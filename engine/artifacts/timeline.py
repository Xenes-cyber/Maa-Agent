"""Offline review of independent battle phases. All clocks use real seconds."""
import json
import math
import re
from bisect import bisect_left
from collections import deque
from contextlib import suppress
from heapq import nsmallest
from pathlib import Path
from typing import Literal, NotRequired, TypedDict

from ..config import read_json
from ..device.recognition.uid import redact_diagnostics, redact_uid_text
from .log_reader import decode_callback, read_records, required_timestamp, timestamp

_TIME_BASES = {'executor': 'executor_wall_seconds', 'battle': 'battle_seconds', 'leak': 'leak_seconds'}
_MAX_ACTIONS = 512


def timed_frame(frame, started_at, elapsed):
    """Use screen capture time, excluding PNG encoding, retention and HUD OCR."""
    if frame.get('observed_at'):
        try:
            offset = (required_timestamp(frame['observed_at']) - required_timestamp(started_at)).total_seconds()
            if 0 <= offset <= elapsed + .05:
                elapsed = offset
        except (ValueError, OverflowError, OSError):
            pass
    return {**frame, 'elapsed_seconds': round(elapsed, 3)}


def _action(at, start, parsed):
    body = parsed.get('body', parsed) if isinstance(parsed, dict) else None
    if not isinstance(body, dict) or body.get('what') != 'CopilotAction':
        return None
    # The optional native stopwatch can be disabled or reset by the strategy.
    return _action_fields(round((at - start).total_seconds(), 3), body.get('details'))


def _action_fields(elapsed, details):
    if not isinstance(details, dict):
        return None
    label, target = details.get('action'), details.get('target')
    if not isinstance(label, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,63}', label):
        return None
    return {'elapsed_seconds': elapsed, 'action': label,
            'target': redact_uid_text(target)[:128] if isinstance(target, str) else None}


def action_evidence(folder):
    """Retain only callbacks inside this execution, excluding diagnostic padding."""
    result = {'actions': [], 'actions_truncated': False}
    try:
        window = read_json(folder / 'execution-window.json')
        if not isinstance(window, dict):
            return result
        start, end = timestamp(window.get('started_at')), timestamp(window.get('ended_at'))
        if not start or not end or end < start:
            return result
        roots = [folder]
        if window.get('debug_dir'):
            roots.append(Path(window['debug_dir']))
        records, _, _, cut = read_records(roots, start, end)
        # Keep the end of long battles available even after log rotation.
        actions = deque(maxlen=_MAX_ACTIONS)
        total = 0
        for at, line, parsed, _ in records:
            if at is None or not start <= at <= end:
                continue
            action = _action(at, start, decode_callback(line, parsed))
            if action is not None:
                total += 1
                actions.append(action)
        result.update(actions=list(actions), actions_total=total, actions_truncated=cut or total > len(actions))
    except FileNotFoundError:
        pass  # Legacy run, or logs already removed by retention.
    except (ValueError, OSError, TypeError, OverflowError, RecursionError):
        result['actions_truncated'] = True
    return result


class _Anchors(TypedDict):
    battle_start: float | None
    battle_source: Literal['observed_hud', 'manual'] | None
    leak_time: float | None
    leak_source: Literal['observed_life_drop', 'manual'] | None
    leak_window: list[float] | None
    actions_total: NotRequired[int]
    actions_truncated: NotRequired[bool]


def _timed(row):
    elapsed = row.get('elapsed_seconds') if isinstance(row, dict) else None
    return isinstance(elapsed, (int, float)) and not isinstance(elapsed, bool) and 0 <= elapsed < math.inf


def _observations(rows) -> _Anchors:
    """Require a stable baseline and two consecutive readings confirming a drop."""
    anchors: _Anchors = {'battle_start': None, 'battle_source': None, 'leak_time': None,
                         'leak_source': None, 'leak_window': None}
    previous_time = previous_life = stable_life = last_good = None
    for row in rows:
        hud = row.get('battle_hud') if _timed(row) else None
        if not isinstance(hud, dict) or not hud or row.get('capture_error'):
            previous_time = previous_life = None
            continue
        life = hud.get('life_points')
        if type(life) is not int or not 0 <= life <= 99:
            life = None
        elapsed = row['elapsed_seconds']
        if previous_time is not None and elapsed > previous_time:
            if anchors['battle_start'] is None:
                anchors.update(battle_start=previous_time, battle_source='observed_hud')
            # Back-to-back leaks (3, 3, 2, 1) confirm the first drop just as
            # two equal low readings do. A rebound or an OCR gap does not.
            if (stable_life is not None and last_good is not None and previous_life is not None
                    and life is not None and life <= previous_life < stable_life):
                anchors.update(leak_time=previous_time, leak_source='observed_life_drop',
                               leak_window=[last_good, previous_time])
                break
            if life is not None and life == previous_life:
                stable_life = life
        if life is not None and life == stable_life:
            last_good = elapsed
        previous_time, previous_life = elapsed, life
    return anchors


def _nearest(actions, elapsed):
    if not actions:
        return None
    index = bisect_left(actions, elapsed, key=lambda item: item['elapsed_seconds'])
    adjacent = actions[max(0, index - 1):index + 1]
    item = min(adjacent, key=lambda action: abs(action['elapsed_seconds'] - elapsed))
    return {**item, 'delta_seconds': round(item['elapsed_seconds'] - elapsed, 3)}


def _relative(elapsed, origin):
    return None if origin is None else round(elapsed - origin, 3)


def _recording(folder):
    """Prefer the recorder's snapshot, including its copy of the callbacks."""
    document = {}
    with suppress(OSError, ValueError, RecursionError):
        saved = read_json(folder / 'frames.json')
        if isinstance(saved, dict):
            document = saved
    if isinstance(document.get('frames'), list) and document['frames']:
        return document
    rows = []
    with suppress(OSError), (folder / 'battle-frames' / 'index.jsonl').open('rb') as stream:
        for line in stream:
            try:
                rows.append(json.loads(line))
            except (ValueError, RecursionError):
                rows.append(None)  # A gap breaks consecutive HUD readings.
    return {**document, 'frames': rows}


def _phase_data(folder, battle_start=None, leak_at=None):
    document = _recording(folder)
    anchors = _observations(document['frames'])
    rows = [row for row in document['frames'] if _timed(row)]
    if battle_start is not None:
        anchors.update(battle_start=battle_start, battle_source='manual')
    if leak_at is not None:
        anchors.update(leak_time=leak_at, leak_source='manual', leak_window=None)
    start, leak = anchors['battle_start'], anchors['leak_time']
    if leak is not None and start is not None and leak < start:
        raise ValueError('Leak cannot precede battle start. Check --battle-start and --leak-at')
    evidence = document.get('action_evidence')
    if not isinstance(evidence, dict) or not isinstance(evidence.get('actions'), list):
        evidence = action_evidence(folder)
        actions = evidence['actions']
    else:
        actions = [item for row in evidence['actions'] if _timed(row) and (item := _action_fields(row['elapsed_seconds'], row))]
        actions.sort(key=lambda item: item['elapsed_seconds'])
    total = evidence.get('actions_total')
    if type(total) is not int or total < len(actions):
        total = len(actions)
    anchors.update(actions_total=total, actions_truncated=bool(evidence.get('actions_truncated'))
                   or len(actions) < len(evidence['actions']) or total > len(actions))
    return rows, anchors, actions


def _key_frames(rows, window, limit):
    if limit <= 0:
        return []
    if not window or len(rows) <= limit:
        return rows[-limit:]

    def proximity(index):
        elapsed = rows[index]['elapsed_seconds']
        # Prefer the first low reading over the previous high one on a tie.
        return min(abs(elapsed - edge) for edge in window), -elapsed

    nearest = nsmallest(limit - 1, range(len(rows) - 1), key=proximity)
    return [rows[i] for i in sorted(nearest)] + [rows[-1]]


def _available(path):
    try:
        return bool(path) and Path(path).is_file()
    except (OSError, TypeError, ValueError):
        return False


def public_frame_summary(summary, run_id):
    """Redact diagnostic text and recheck screenshots that may have aged out."""
    public = redact_diagnostics({'run_id': run_id, 'diagnostics': summary})['diagnostics']
    if isinstance(public, dict) and isinstance(public.get('frames'), list):
        for frame in public['frames']:
            if isinstance(frame, dict):
                frame['screenshot_available'] = _available(frame.get('path'))
    return public


def failure_frame_summary(folder, *, limit=4, max_actions=6) -> dict | None:
    """Read one run or phase only. Missing evidence must never replace its failure."""
    try:
        folder = Path(folder)
        rows, anchors, actions = _phase_data(folder)
        if not rows and not actions:
            return None
        frames = []
        for row in _key_frames(rows, anchors['leak_window'], limit):
            elapsed = row['elapsed_seconds']
            frames.append({'path': row.get('path', ''), 'elapsed_seconds': elapsed, 'battle_hud': row.get('battle_hud'),
                           'nearest_action': _nearest(actions, elapsed)})
        recent = actions[-max_actions:] if max_actions > 0 else []
        summary = {'frames': frames, 'frames_total': len(rows), 'battle_start': anchors['battle_start'],
                   'leak_time': anchors['leak_time'], 'leak_window': anchors['leak_window'],
                   'recent_actions': recent, 'actions_total': anchors.get('actions_total', len(actions)),
                   'actions_truncated': anchors.get('actions_truncated', False) or len(recent) < len(actions)}
        run_id = folder.parent.name if folder.name in ('practice', 'real') else folder.name
        return public_frame_summary(summary, run_id)
    except Exception:
        # This also runs during exception handling, with potentially damaged files.
        return None


def _validate(time_base, since, until, limit, battle_start, leak_at):
    if time_base not in _TIME_BASES:
        raise ValueError('Unknown frame time base')
    if any(not math.isfinite(n) for n in (since, until, battle_start, leak_at) if n is not None):
        raise ValueError('Frame times must be finite')
    if any(n is not None and n < 0 for n in (battle_start, leak_at)):
        raise ValueError('--battle-start and --leak-at use nonnegative executor seconds')
    if (time_base == 'executor' and since < 0) or (until is not None and until < since):
        raise ValueError('Frame review requires since <= until and nonnegative executor seconds')
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('limit uses 1..100')


def select_frames(root, phase, time_base, since, until, limit, battle_start, leak_at):
    _validate(time_base, since, until, limit, battle_start, leak_at)
    folders = dict.fromkeys(p.parent for p in root.rglob('frames.json'))
    folders.update(dict.fromkeys(p.parent.parent for p in root.rglob('battle-frames/index.jsonl')))
    paths = {('root' if folder == root else folder.relative_to(root).as_posix()): folder for folder in folders}
    if phase is not None:
        if phase not in paths:
            raise ValueError(f'No frame recording for phase {phase}')
        paths = {phase: paths[phase]}
    if len(paths) > 1 and (battle_start is not None or leak_at is not None):
        raise ValueError('Select --phase before setting manual times on a multi-phase recording')
    timelines, missing, selected = {}, [], []
    for name, path in paths.items():
        rows, info, actions = _phase_data(path, battle_start, leak_at)
        timelines[name] = info
        origin = {'executor': 0, 'battle': info['battle_start'], 'leak': info['leak_time']}[time_base]
        if origin is None:
            missing.append(name)
            continue
        for row in rows:
            elapsed = row['elapsed_seconds']
            relative = _relative(elapsed, origin)
            if relative >= since and (until is None or relative <= until):
                selected.append({**row, 'phase': name, 'relative_seconds': relative,
                                 'battle_seconds': _relative(elapsed, info['battle_start']),
                                 'leak_seconds': _relative(elapsed, info['leak_time']),
                                 'nearest_action': _nearest(actions, elapsed)})
    if time_base != 'executor' and len(missing) == len(paths):
        flag = '--battle-start' if time_base == 'battle' else '--leak-at'
        raise ValueError(f'No reliable {time_base} anchor. Review executor time first or supply {flag}')
    total = len(selected)
    if total > limit:
        indices = [round(i * (total - 1) / (limit - 1)) for i in range(limit)] if limit > 1 else [total - 1]
        selected = [selected[index] for index in indices]
    for row in selected:
        row['screenshot_available'] = _available(row.get('path'))
    return {'frames': selected, 'frames_total': total, 'time_base': _TIME_BASES[time_base],
            'timelines': timelines, 'phases_without_anchor': missing,
            'interpretation': 'Captured observations; compare with action/log facts to assess battle timing'}
