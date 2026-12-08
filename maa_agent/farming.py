"""Native Fight with the shared device owner and durable task results."""
import re
from uuid import uuid4
from .config import RUNS, write_json
from .core import execute_core
from .runner import device_lock
from .state import STAGE_CODE
from .storage import retention_scope, retain_observation


def drop_targets(values):
    targets = {}
    for value in values:
        item, separator, count = value.partition('=')
        if not separator or not item.strip() or not count.isdecimal() or int(count) < 1:
            raise ValueError('Use --drops ITEM_ID=COUNT with a positive count')
        targets[item.strip()] = int(count)
    return targets


def fight_summary(events, stage, times, targets):
    bodies = [e.get('body', {}) for e in events]
    counters = [b.get('details', {}).get('times_finished') for b in bodies if b.get('what') == 'FightTimes']
    counters = [n for n in counters if type(n) is int and n >= 0]
    settlements = [b.get('details', {}) for b in bodies if b.get('what') == 'StageDrops'
                   and b.get('details', {}).get('stage', {}).get('stageCode', '').upper() == stage]
    quantities = {str(item['itemId']): item['quantity'] for item in settlements[-1].get('stats', [])} if settlements else {}
    series_counts = [s.get('cur_times', 1) for s in settlements]
    settlement_count = sum(series_counts) if settlements and all(type(n) is int and n > 0 for n in series_counts) else None
    count = max(counters + ([settlement_count] if settlement_count is not None else []), default=None)
    reached = [item for item, target in targets.items() if quantities.get(item, 0) >= target]
    # Core stops when any one configured drop target is reached.
    goal = 'reached' if reached or (count is not None and count >= times) else 'partial' if settlements else 'unknown'
    return {'goal_status': goal, 'completed_times': count, 'drops': quantities,
            'drop_targets_reached': reached, 'settlements_observed': len(settlements),
            'settlement_stars': [s.get('stars') for s in settlements]}


def fight(settings, stage, times, series=0, drops=None, timeout=7200):
    from .vision import Vision
    stage = stage.upper().strip()
    if not re.fullmatch(STAGE_CODE, stage):
        raise ValueError('Supply a complete stage code such as PR-D-1')
    if type(times) is not int or times < 1 or type(series) is not int or not 0 <= series <= 10:
        raise ValueError('times requires a positive integer; series uses 0 (automatic) or 1..10')
    targets = drop_targets(drops or [])
    params = {'stage': stage, 'times': times, 'series': series, 'drops': targets,
              'medicine': 0, 'medicine_expire_days': 0, 'expiring_medicine': 0, 'stone': 0,
              'report_to_penguin': False, 'report_to_yituliu': False}
    run_id = uuid4().hex
    folder = RUNS / run_id
    context = {'kind': 'fight', 'expected_stage': stage, 'requested_max_times': times,
               'series': series, 'drop_targets': targets}
    result = {'run_id': run_id, 'executor': 'running', 'game_result': 'unknown',
              'context': context, 'evidence_dir': str(folder)}
    with device_lock(), retention_scope(settings.data / 'debug'):
        write_json(folder / 'request.json', {'context': context, 'tasks': [{'type': 'Fight', 'params': params}]})
        write_json(folder / 'result.json', result)
        try:
            vision = Vision(settings)
            result['before'] = retain_observation(vision.home(evidence_dir=folder, name='before',
                                                          cancel_paths=(folder / 'cancel',)), folder, 'before')
            native = execute_core(settings, [{'type': 'Fight', 'params': params}], folder, timeout)
            result['executor'] = native['executor']
            if native.get('evidence'):
                result['evidence'] = native['evidence']
            if native.get('diagnostic_evidence'):
                result['diagnostic_evidence'] = native['diagnostic_evidence']
            events = native.get('completion_events', native.get('events', []))
            result['progress'] = fight_summary(events, stage, times, targets)
            result['core_version'] = native.get('core_version')
            if native.get('error'):
                result['error'] = native['error']
            elif native['executor'] != 'completed':
                result['error'] = f'Fight executor {native["executor"]}; inspect native-result.json'
            result['after'] = retain_observation(vision.observe(evidence_dir=folder, name='after'), folder, 'after')
        except InterruptedError:
            result.update(executor='cancelled', game_stopped=False)
        except Exception as error:
            if result['executor'] == 'running':
                result['executor'] = 'error'
            result['error'] = str(error)
        finally:
            write_json(folder / 'result.json', result)
    return result
