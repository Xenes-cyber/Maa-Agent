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

from ..config import read_json, write_json
from ..device.recognition.battle import kill_counter
from ..device.recognition.uid import redact_diagnostics, redact_uid_text
from .log_reader import decode_callback, read_records, required_timestamp, timestamp

_TIME_BASES = {'executor': 'executor_wall_seconds', 'battle': 'battle_seconds', 'leak': 'leak_seconds'}
_MAX_ACTIONS = 512
_KILL_COUNTER_RE = re.compile(
    r'text:\s*(\d{1,4}\s*/\s*\d{1,4})\s*,\s*rect'
    r'(?:\s*[:=]?\s*[\[(]\s*(-?\d{1,5})\s*,\s*(-?\d{1,5})\s*,\s*(\d{1,5})\s*,\s*(\d{1,5})\s*[\])])?'
)
_FIX_SWIPE_RE = re.compile(
    r'fix_swipe_out_of_limit.*?start:\s*\((-?\d+),\s*(-?\d+)\)\s*,\s*end:\s*\((-?\d+),\s*(-?\d+)\)\s*,\s*adjust:\s*\((-?\d+),\s*(-?\d+)\)'
)
_RAW_SWIPE_RE = re.compile(r'swipe\s+\((-?\d+),\s*(-?\d+)\)\s+\((-?\d+),\s*(-?\d+)\)')
_STALL_DWELL_SECONDS = 15.0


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


def _static_kills_auto_skill_pitfalls(folder: Path) -> list[dict]:
    """Detect strategies where a kills threshold blocks earlier skill_usage=1 auto-triggers before SkillDaemon."""
    copilot_path = folder / 'copilot.json'
    if not copilot_path.is_file():
        return []
    with suppress(OSError, ValueError):
        doc = read_json(copilot_path)
        if not isinstance(doc, dict) or not isinstance(doc.get('actions'), list):
            return []
        auto_names = {
            spec.get('name')
            for spec in [*(doc.get('opers') or []), *(op for g in (doc.get('groups') or []) for op in (g.get('opers') or []))]
            if isinstance(spec, dict) and spec.get('skill_usage') == 1 and isinstance(spec.get('name'), str)
        }
        for group in doc.get('groups') or []:
            if isinstance(group, dict) and isinstance(group.get('name'), str) and any(
                isinstance(op, dict) and op.get('skill_usage') == 1 for op in (group.get('opers') or [])
            ):
                auto_names.add(group['name'])
        deployed_auto: list[str] = []
        pitfalls: list[dict] = []
        for idx, act in enumerate(doc['actions']):
            if not isinstance(act, dict):
                continue
            kind = act.get('type', 'Deploy')
            if kind == 'SkillDaemon':
                break
            name = act.get('name')
            if type(act.get('kills')) is int and act['kills'] > 0 and deployed_auto:
                pitfalls.append({
                    'kind': 'kills_wait_blocks_auto_skill',
                    'severity': 'warning',
                    'action_index': idx + 1,
                    'kills_gate': act['kills'],
                    'blocked_operators': list(deployed_auto),
                    'detail': (f"第 {idx + 1} 步等待 kills={act['kills']} 期间尚未进入 SkillDaemon，"
                               f"已部署的自动技能干员 {deployed_auto} 的 skill_usage=1 会被线性步骤阻塞。"),
                    'suggestion': '在长 kills 等待前改用显式 Skill 动作，或提前拆分时机进入 SkillDaemon。',
                })
            if kind == 'Deploy' and isinstance(name, str) and name in auto_names and name not in deployed_auto:
                deployed_auto.append(name)
            elif kind == 'SkillUsage' and isinstance(name, str):
                if act.get('skill_usage') == 1 and name not in deployed_auto:
                    deployed_auto.append(name)
                elif act.get('skill_usage') != 1 and name in deployed_auto:
                    deployed_auto.remove(name)
            elif kind == 'Retreat' and isinstance(name, str) and name in deployed_auto:
                deployed_auto.remove(name)
        return pitfalls
    return []


def log_kill_counts(line: str):
    """Use the same OCR evidence for live stall detection and offline replay."""
    for match in _KILL_COUNTER_RE.finditer(line):
        counter = kill_counter(match[1])
        if counter is None:
            continue
        if match[2] is not None:
            x, y, width, height = map(int, match.groups()[1:])
            if not (width > 0 and height > 0 and 320 <= x + width / 2 <= 800 and 0 <= y + height / 2 <= 100):
                continue
        elif counter[1] in (12, 13):
            # Without a rectangle these totals are indistinguishable from squad size.
            continue
        yield counter


def _scan_log_timeline_facts(folder: Path) -> tuple[list[tuple[float, int, int]], list[dict], float | None]:
    """Scan scoped execution logs once for kill-counter readings and MaaCore silent pitfalls."""
    kill_points: list[tuple[float, int, int]] = []
    pitfalls: list[dict] = []
    ended_elapsed: float | None = None
    try:
        window = read_json(folder / 'execution-window.json')
        if not isinstance(window, dict):
            return kill_points, pitfalls, ended_elapsed
        start = timestamp(window.get('started_at'))
        end = timestamp(window.get('ended_at'))
        if not start or not end or end < start:
            return kill_points, pitfalls, ended_elapsed
        ended_elapsed = round((end - start).total_seconds(), 3)
        roots = [folder]
        if window.get('debug_dir'):
            roots.append(Path(window['debug_dir']))
        records, _, _, _ = read_records(roots, start, end)
    except (OSError, ValueError, TypeError):
        return kill_points, pitfalls, ended_elapsed

    unknown_role_times: list[float] = []
    swipe_oob_events: list[dict] = []
    last_action: dict | None = None
    skill_ready_seen = False

    for at, line, parsed, _ in records:
        if at is None or not start <= at <= end:
            continue
        elapsed = round((at - start).total_seconds(), 3)
        act = _action(at, start, decode_callback(line, parsed))
        if act is not None:
            last_action = act
        for kills_val, total_val in log_kill_counts(line):
            kill_points.append((elapsed, kills_val, total_val))
        if 'oper_role_analyze unknown role' in line:
            unknown_role_times.append(elapsed)
        if 'skill_ready_analyze' in line:
            skill_ready_seen = True
        fix_match = _FIX_SWIPE_RE.search(line)
        if fix_match:
            sx, sy, ex, ey, ax, ay = (int(fix_match[i]) for i in range(1, 7))
            final_x, final_y = ex + ax, ey + ay
            if final_x < 0 or final_y < 0 or final_x >= 1280 or final_y >= 720:
                swipe_oob_events.append({
                    'elapsed_seconds': elapsed,
                    'start': [sx + ax, sy + ay],
                    'end': [final_x, final_y],
                    'active_action': last_action,
                })
            continue
        raw_match = _RAW_SWIPE_RE.search(line)
        if raw_match:
            sx, sy, ex, ey = (int(raw_match[i]) for i in range(1, 5))
            if (ex < 0 or ey < 0 or ex >= 1280 or ey >= 720) and (
                not swipe_oob_events or abs(swipe_oob_events[-1]['elapsed_seconds'] - elapsed) > 0.5
            ):
                swipe_oob_events.append({
                    'elapsed_seconds': elapsed,
                    'start': [sx, sy],
                    'end': [ex, ey],
                    'active_action': last_action,
                })

    if unknown_role_times:
        pitfalls.append({
            'kind': 'oper_role_analyze_unknown_role',
            'severity': 'warning',
            'count': len(unknown_role_times),
            'first_elapsed_seconds': unknown_role_times[0],
            'last_elapsed_seconds': unknown_role_times[-1],
            'detail': (f'MaaCore 触发 {len(unknown_role_times)} 次 oper_role_analyze unknown role '
                       f'（首次 t={unknown_role_times[0]}s，末次 t={unknown_role_times[-1]}s）。'),
            'suggestion': '常见于 H15-4 等 PRTS 故障斜线遮挡最右侧 2 张牌，或高费牌被挤在最右侧；建议缩减编队人数或前置部署该干员。',
        })
    for oob in swipe_oob_events:
        act_desc = ''
        if oob['active_action']:
            act_desc = f"（关联动作: {oob['active_action']['action']} {oob['active_action'].get('target') or ''}）"
        pitfalls.append({
            'kind': 'swipe_out_of_bounds',
            'severity': 'error',
            'elapsed_seconds': oob['elapsed_seconds'],
            'start': oob['start'],
            'end': oob['end'],
            'active_action': oob['active_action'],
            'detail': (f"t={oob['elapsed_seconds']}s 部署方向滑屏终点越界 {oob['start']} -> {oob['end']} "
                       f"{act_desc}，会导致客户端静默取消部署。"),
            'suggestion': '顶排格子朝上（Up）或边缘朝外拖拽易越出 1280x720 边界；请改换方向、平移镜头或调整部署格。',
        })
    for static_pit in _static_kills_auto_skill_pitfalls(folder):
        if skill_ready_seen:
            static_pit = {**static_pit, 'skill_ready_observed_in_log': True}
        pitfalls.append(static_pit)
    return kill_points, pitfalls, ended_elapsed


def _kills_at(elapsed: float, row_hud: dict | None, kill_points: list[tuple[float, int, int]]) -> tuple[int | None, int | None]:
    if isinstance(row_hud, dict) and type(row_hud.get('kills')) is int:
        return row_hud['kills'], row_hud.get('total_kills')
    if not kill_points:
        return None, None
    idx = bisect_left(kill_points, elapsed, key=lambda item: item[0])
    candidates = [pt for pt in kill_points[max(0, idx - 2):idx + 2] if abs(pt[0] - elapsed) <= 8.0]
    if not candidates:
        prior = [pt for pt in kill_points[:idx] if elapsed - pt[0] <= 15.0]
        candidates = prior[-1:] if prior else []
    if not candidates:
        return None, None
    best = min(candidates, key=lambda pt: abs(pt[0] - elapsed))
    return best[1], best[2]


def build_aligned_timeline(folder: Path, *, write: bool = True, stall_threshold: float = _STALL_DWELL_SECONDS) -> dict | None:
    """Merge asst.log actions/pitfalls with recorded HUD frames into timeline.json."""
    folder = Path(folder)
    try:
        rows, anchors, actions = _phase_data(folder)
    except Exception:
        rows, anchors, actions = [], {'battle_start': None, 'leak_time': None, 'leak_window': None}, []
    kill_points, pitfalls, ended_elapsed = _scan_log_timeline_facts(folder)
    if not rows and not actions and not pitfalls:
        return None

    # Detect stalled non-daemon Deploy / UseSkill steps dwelling >= stall_threshold seconds.
    for idx, act in enumerate(actions):
        label = act.get('action') or ''
        if label in ('SkillDaemon', 'SpeedUp', 'SwitchSpeed', 'Output', 'BulletTime'):
            continue
        next_time = actions[idx + 1]['elapsed_seconds'] if idx + 1 < len(actions) else ended_elapsed
        if next_time is not None and next_time - act['elapsed_seconds'] >= stall_threshold:
            dwell = round(next_time - act['elapsed_seconds'], 3)
            if label in ('Deploy', 'UseSkill', 'Skill', 'Retreat'):
                pitfalls.append({
                    'kind': 'action_stalled',
                    'severity': 'warning',
                    'elapsed_seconds': act['elapsed_seconds'],
                    'dwell_seconds': dwell,
                    'action': label,
                    'target': act.get('target'),
                    'detail': (f"t={act['elapsed_seconds']}s 动作 {label} ({act.get('target') or '未命名'}) "
                               f"停留 {dwell}s 才进入下一步。"),
                    'suggestion': '检查费用是否不足、技能是否未转好/装置未就绪、干员是否已阵亡或名称/坐标不匹配。',
                })

    # Locate exact frame index of first confirmed life drop (or first observed drop fallback).
    first_drop = None
    leak_time = anchors.get('leak_time')
    prev_lp = None
    baseline_lp = None
    for idx, row in enumerate(rows):
        hud = row.get('battle_hud') if isinstance(row, dict) else None
        lp = hud.get('life_points') if isinstance(hud, dict) else None
        if type(lp) is not int:
            continue
        if baseline_lp is None:
            baseline_lp = lp
        elapsed = row['elapsed_seconds']
        is_anchor_drop = leak_time is not None and abs(elapsed - leak_time) < 1e-3
        is_fallback_drop = leak_time is None and prev_lp is not None and lp < prev_lp
        if is_anchor_drop or is_fallback_drop:
            life_before = baseline_lp if (baseline_lp is not None and baseline_lp > lp) else (prev_lp or lp)
            kills_val, total_val = _kills_at(elapsed, hud, kill_points)
            preceding = [
                {**a, 'seconds_before_drop': round(elapsed - a['elapsed_seconds'], 3)}
                for a in actions
                if 0 <= elapsed - a['elapsed_seconds'] <= 10.0
            ]
            kills_str = f'{kills_val}/{total_val}' if (kills_val is not None and total_val) else (
                str(kills_val) if kills_val is not None else '未知')
            act_str = ', '.join(
                f"{a['action']} {a.get('target') or ''} (-{a['seconds_before_drop']}s)".strip()
                for a in preceding
            ) or '无'
            first_drop = {
                'frame_index': idx,
                'frame_path': row.get('path', ''),
                'screenshot_available': _available(row.get('path')),
                'elapsed_seconds': elapsed,
                'battle_seconds': _relative(elapsed, anchors.get('battle_start')),
                'life_before': life_before,
                'life_after': lp,
                'kills': kills_val,
                'total_kills': total_val,
                'preceding_actions_10s': preceding,
                'summary': (f'掉血发生在第 {idx} 帧 (t={elapsed}s, kills={kills_str}, '
                            f'LP {life_before}->{lp})；前 10 秒动作: {act_str}'),
            }
            break
        prev_lp = lp

    events: list[dict] = []
    for act in actions:
        kv, tv = _kills_at(act['elapsed_seconds'], None, kill_points)
        entry = {'type': 'action', **act}
        if kv is not None:
            entry['kills'] = kv
        if tv is not None:
            entry['total_kills'] = tv
        events.append(entry)
    last_lp = None
    for idx, row in enumerate(rows):
        hud = row.get('battle_hud') if isinstance(row, dict) else None
        lp = hud.get('life_points') if isinstance(hud, dict) else None
        if type(lp) is not int:
            continue
        if last_lp is not None and lp != last_lp:
            kv, tv = _kills_at(row['elapsed_seconds'], hud, kill_points)
            events.append({
                'type': 'life_change',
                'elapsed_seconds': row['elapsed_seconds'],
                'frame_index': idx,
                'frame_path': row.get('path', ''),
                'life_before': last_lp,
                'life_after': lp,
                'kills': kv,
                'total_kills': tv,
            })
        last_lp = lp
    for pit in pitfalls:
        if 'elapsed_seconds' in pit or 'first_elapsed_seconds' in pit:
            t = pit.get('elapsed_seconds', pit.get('first_elapsed_seconds', 0.0))
            events.append({'type': 'pitfall', 'elapsed_seconds': t, 'kind': pit['kind'], 'detail': pit['detail']})
    events.sort(key=lambda item: item.get('elapsed_seconds', 0.0))

    run_id = folder.parent.name if folder.name in ('practice', 'real') else folder.name
    aligned = redact_diagnostics({
        'run_id': run_id,
        'phase': folder.name if folder.name in ('practice', 'real') else 'root',
        'battle_start': anchors.get('battle_start'),
        'leak_time': anchors.get('leak_time'),
        'first_life_drop': first_drop,
        'pitfalls': pitfalls,
        'pitfall_count': len(pitfalls),
        'events_total': len(events),
        'events': events[-120:],
        'events_truncated': len(events) > 120,
    })
    if write and folder.is_dir():
        with suppress(OSError):
            write_json(folder / 'timeline.json', aligned)
            aligned['timeline_file'] = str(folder / 'timeline.json')
    return aligned


def collect_run_timelines(root: Path, *, write: bool = True) -> dict[str, dict]:
    """Build or load aligned timelines for root and/or practice/real battle phases."""
    root = Path(root)
    candidates: list[tuple[str, Path]] = []
    if (root / 'execution-window.json').is_file() or (root / 'frames.json').is_file():
        candidates.append(('root', root))
    for sub in ('practice', 'real'):
        sub_dir = root / sub
        if (sub_dir / 'execution-window.json').is_file() or (sub_dir / 'frames.json').is_file():
            candidates.append((sub, sub_dir))
    result: dict[str, dict] = {}
    for name, directory in candidates:
        built = build_aligned_timeline(directory, write=write)
        if built is not None:
            result[name] = built
    return result


def failure_frame_summary(folder, *, limit=4, max_actions=6) -> dict | None:
    """Read one run or phase only. Missing evidence must never replace its failure."""
    try:
        folder = Path(folder)
        rows, anchors, actions = _phase_data(folder)
        aligned = build_aligned_timeline(folder, write=True)
        if not rows and not actions and not aligned:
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
        if aligned is not None:
            if aligned.get('first_life_drop') is not None:
                summary['first_life_drop'] = aligned['first_life_drop']
            if aligned.get('pitfalls'):
                summary['pitfalls'] = aligned['pitfalls']
            if aligned.get('timeline_file'):
                summary['timeline_file'] = aligned['timeline_file']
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
