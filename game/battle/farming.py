"""Native Fight with the shared device owner and durable task results."""
import re
from uuid import uuid4

from ..artifacts.evidence import copy_evidence
from ..artifacts.observations import write_compact_result
from ..artifacts.retention import retain_observation, retention_scope
from ..config import RUNS, write_json
from ..device.state import STAGE_CODE, stage_matches
from ..errors import InterventionRequired
from ..execution import record_task_exception
from ..execution.core import execute_core
from ..execution.events import completion_events
from ..execution.ownership import device_lock
from ..execution.runner import process_owner


def drop_targets(values):
    targets = {}
    for value in values:
        item, separator, count = value.partition('=')
        if not separator or not item.strip() or not count.isdecimal() or int(count) < 1:
            raise ValueError('Use --drops ITEM_ID=COUNT with a positive count')
        targets[item.strip()] = int(count)
    return targets


def fight_summary(events, stage, times, targets, *, from_current_stage=False):
    bodies = [e.get('body', {}) for e in events]
    counters = [b.get('details', {}).get('times_finished') for b in bodies if b.get('what') == 'FightTimes']
    counters = [n for n in counters if type(n) is int and n >= 0]
    settlements, mismatches = [], set()
    for body in bodies:
        if body.get('what') != 'StageDrops':
            continue
        details = body.get('details', {})
        code = ((details.get('stage') or {}).get('stageCode') or '').strip().upper()
        if code == stage:
            settlements.append(details)
        elif code:
            mismatches.add(code)
    quantities = {str(item['itemId']): item['quantity'] for item in settlements[-1].get('stats', [])} if settlements else {}
    series_counts = [s.get('cur_times', 1) for s in settlements]
    settlement_count = sum(series_counts) if settlements and all(type(n) is int and n > 0 for n in series_counts) else None
    count = max(counters + ([settlement_count] if settlement_count is not None else []), default=None)
    reached = [item for item, target in targets.items() if quantities.get(item, 0) >= target]
    # Core stops when any one configured drop target is reached.
    goal = 'reached' if reached or (count is not None and count >= times) else 'partial' if settlements else 'unknown'
    summary = {'goal_status': goal, 'completed_times': count, 'drops': quantities,
               'drop_targets_reached': reached, 'settlements_observed': len(settlements),
               'settlement_stars': [s.get('stars') for s in settlements]}
    if mismatches:
        summary.update(goal_status='unknown', reason=f'stage_result_not_verified: expected {stage}, '
                       f'received StageDrops for {", ".join(sorted(mismatches))}')
    elif from_current_stage and not settlements:
        summary.update(goal_status='unknown', reason=f'stage_result_not_verified: expected a StageDrops receipt for {stage}')
    return summary


def fight_parameters(stage, times, series, drops, from_current_stage, timeout=7200):
    if type(timeout) is not int or timeout <= 0:
        raise ValueError('timeout must be a positive integer')
    if type(from_current_stage) is not bool:
        raise ValueError('from_current_stage requires an explicit boolean')
    stage = stage.upper().strip()
    if not re.fullmatch(STAGE_CODE, stage):
        raise ValueError('Supply a complete stage code such as PR-D-1')
    if type(times) is not int or times < 1 or type(series) is not int or not 0 <= series <= 10:
        raise ValueError('times requires a positive integer; series uses 0 (automatic) or 1..10')
    targets = drop_targets(drops or [])
    params = {'stage': '' if from_current_stage else stage, 'times': times, 'series': series, 'drops': targets,
              'medicine': 0, 'medicine_expire_days': 0, 'expiring_medicine': 0, 'stone': 0,
              'report_to_penguin': False, 'report_to_yituliu': False}
    return stage, targets, params


def fight(settings, stage, times, series=0, drops=None, timeout=7200, *, from_current_stage=False, folder=None):
    from ..device.vision import Vision
    stage, targets, params = fight_parameters(stage, times, series, drops, from_current_stage, timeout)
    folder = folder or RUNS / uuid4().hex
    run_id = folder.name
    context = {'kind': 'fight', 'expected_stage': stage, 'requested_max_times': times,
               'series': series, 'drop_targets': targets, 'from_current_stage': from_current_stage}
    result = {'run_id': run_id, 'executor': 'running', 'game_result': 'unknown',
              'context': context, 'evidence_dir': str(folder)}
    with device_lock(settings), retention_scope(settings.data / 'debug'):
        write_json(folder / 'request.json', {'context': context, 'tasks': [{'type': 'Fight', 'params': params}], 'owner': process_owner()})
        write_compact_result(folder, result)
        try:
            from ..execution.cancellation import check_cancel
            check_cancel((folder / 'cancel',))
            vision = Vision(settings)
            if from_current_stage:
                check_cancel((folder / 'cancel',))
                before = vision.observe(evidence_dir=folder, name='before')
                result['before'] = retain_observation(before, folder, 'before')
                check_cancel((folder / 'cancel',))
                if before['state'] != 'stage_ready' or not stage_matches(stage, before.get('stage_text', [])):
                    raise InterventionRequired('current_stage_not_verified: open the expected stage-ready page before farming')
                if before.get('auto_deploy_unlocked') is False:
                    raise InterventionRequired('auto_deploy_not_verified: record an eligible auto-deploy team first')
            else:
                result['before'] = retain_observation(vision.home(evidence_dir=folder, name='before',
                                                              cancel_paths=(folder / 'cancel',)), folder, 'before')
            native = execute_core(settings, [{'type': 'Fight', 'params': params}], folder, timeout)
            result['executor'] = native['executor']
            copy_evidence(result, native)
            events = completion_events(native)
            result['progress'] = fight_summary(events, stage, times, targets, from_current_stage=from_current_stage)
            if native['executor'] == 'completed' and result['progress'].get('reason'):
                result.update(error=result['progress']['reason'], executor='error', native_executor=native['executor'])
            result['core_version'] = native.get('core_version')
            if failure := native.get('error'):
                result['error'] = failure
                if not from_current_stage and 'rejected task Fight' in failure:
                    result.update(error=f'stage_navigation_not_verified: native Fight rejected {stage}; open its stage-ready page and use fight {stage} --from-current-stage',
                                  next='open_expected_stage_then_use_from_current_stage')
            elif native['executor'] != 'completed':
                result['error'] = f'Fight executor {native["executor"]}; inspect native-result.json'
            result['after'] = retain_observation(vision.observe(evidence_dir=folder, name='after'), folder, 'after')
        except Exception as error:
            record_task_exception(result, error)
        finally:
            write_compact_result(folder, result)
    return result
