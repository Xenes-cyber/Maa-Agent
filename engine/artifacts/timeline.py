"""Offline review of independent battle phases. All clocks use real seconds."""
import math
import re
from bisect import bisect_left
from pathlib import Path
from typing import Literal, NotRequired, TypedDict

from ..config import read_json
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
    details = body.get('details')
    if not isinstance(details, dict):
        return None
    label, target = details.get('action'), details.get('target')
    if not isinstance(label, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,63}', label):
        return None
    # The optional native stopwatch can be disabled or reset by the strategy.
    return {'elapsed_seconds': round((at - start).total_seconds(), 3), 'action': label,
            'target': target[:128] if isinstance(target, str) else None}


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
        result['actions_truncated'] = cut
        for at, line, parsed, _ in records:
            if at is None or not start <= at <= end:
                continue
            action = _action(at, start, decode_callback(line, parsed))
            if action is not None:
                if len(result['actions']) >= _MAX_ACTIONS:
                    result['actions_truncated'] = True
                    break
                result['actions'].append(action)
    except FileNotFoundError:
        pass  # Legacy run, or logs already removed by retention.
    except (ValueError, OSError, TypeError, OverflowError):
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


def _observations(rows) -> _Anchors:
    """Require two consecutive HUD frames and two matching readings per life value."""
    anchors: _Anchors = {'battle_start': None, 'battle_source': None, 'leak_time': None,
                         'leak_source': None, 'leak_window': None}
    previous_time = previous_life = stable_life = last_good = None
    for row in rows:
        hud = row.get('battle_hud')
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
            if life is not None and life == previous_life:
                if stable_life is not None and last_good is not None and life < stable_life:
                    anchors.update(leak_time=previous_time, leak_source='observed_life_drop',
                                   leak_window=[last_good, previous_time])
                    break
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


def _phase_data(path, battle_start, leak_at):
    document = read_json(path)
    rows = document.get('frames', [])
    anchors = _observations(rows)
    if battle_start is not None:
        anchors.update(battle_start=battle_start, battle_source='manual')
    if leak_at is not None:
        anchors.update(leak_time=leak_at, leak_source='manual', leak_window=None)
    start, leak = anchors['battle_start'], anchors['leak_time']
    if leak is not None and start is not None and leak < start:
        raise ValueError('Leak cannot precede battle start. Check --battle-start and --leak-at')
    evidence = document.get('action_evidence')
    if evidence is None:
        evidence = action_evidence(path.parent)
    actions = evidence['actions']
    anchors.update(actions_total=len(actions), actions_truncated=evidence['actions_truncated'])
    return rows, anchors, actions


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
    paths = {('root' if p.parent == root else p.parent.relative_to(root).as_posix()): p
             for p in root.rglob('frames.json')}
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
        row['screenshot_available'] = Path(row['path']).is_file()
    return {'frames': selected, 'frames_total': total, 'time_base': _TIME_BASES[time_base],
            'timelines': timelines, 'phases_without_anchor': missing,
            'interpretation': 'Captured observations; compare with action/log facts to assess battle timing'}
