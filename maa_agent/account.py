"""Owned operators and depot observations share an account-local home."""
from datetime import datetime, timezone
from pathlib import Path
import json
from uuid import uuid4
from .config import DATA, RUNS, write_json, file_lock
from . import roster
from .runner import device_lock
from .core import execute_core
from .cancellation import check_cancel
from .storage import retention_scope, retain_observation


def account_folder(key='current'):
    if not key or Path(key).name != key or key in ('.', '..') or '/' in key or '\\' in key:
        raise ValueError('Use an account name rather than a path')
    return DATA / 'accounts' / key


def latest(events, what):
    matches = [row['body'] for row in events if row.get('body', {}).get('what') == what]
    if not matches or matches[-1].get('details', {}).get('done') is not True:
        raise ValueError(f'Complete {what} observation is required')
    return matches[-1]


def depot_items(event):
    details = event['details']
    if details.get('done') is not True:
        raise ValueError('Depot scan is still incomplete')
    data = details.get('data')
    if isinstance(data, str):
        data = json.loads(data)
    if isinstance(data, dict):
        if any(type(value) not in (int, float) or value < 0 for value in data.values()):
            raise ValueError('Depot quantities must be nonnegative numbers')
        return {str(key): value for key, value in data.items()}
    legacy = details.get('arkplanner')
    if isinstance(legacy, str):
        legacy = json.loads(legacy)
    if isinstance(legacy, dict) and isinstance(legacy.get('items'), list):
        return {str(item['id']): item['have'] for item in legacy['items']}
    raise ValueError('Installed Core depot format differs; inspect local events.jsonl')


def merge_roster(event, catalog, previous, account):
    current = roster.build_roster(event, catalog, datetime.now(timezone.utc).isoformat())
    current['account'] = {**current['account'], **(previous or {}).get('account', {}), 'key': account}
    if previous:
        if len(current['operators']) < len(previous['operators']):
            raise ValueError('Reduced scan coverage: clear operator filters and rescan the complete roster')
        old = {operator['id']: operator for operator in previous['operators']}
        for operator in current['operators']:
            for field in ('skill_level', 'masteries', 'modules', 'detail_observations', 'training_verified_at', 'training_evidence'):
                if old.get(operator['id'], {}).get(field) is not None:
                    operator[field] = old[operator['id']][field]
    return current


def validate_facts(facts):
    if not isinstance(facts, dict) or not facts or set(facts) - {'elite', 'level', 'skill_level', 'masteries', 'modules'}:
        raise ValueError('Supply observed elite, level, skill_level, masteries or modules')
    for field, low, high in (('elite', 0, 2), ('level', 1, 90), ('skill_level', 1, 7)):
        if field in facts and (type(facts[field]) is not int or not low <= facts[field] <= high):
            raise ValueError(f'{field} requires an integer in {low}..{high}')
    if 'masteries' in facts:
        values = facts['masteries']
        if not isinstance(values, list) or len(values) != 3 or any(
                v is not None and (type(v) is not int or not 0 <= v <= 3) for v in values):
            raise ValueError('masteries requires three observed levels 0..3; null preserves the previous value')
    if 'modules' in facts and (not isinstance(facts['modules'], dict) or any(
            not isinstance(k, str) or not k.strip() or type(v) is not int or not 0 <= v <= 3
            for k, v in facts['modules'].items())):
        raise ValueError('modules maps exact module codes to observed levels 0..3')
    return facts


def update_operator_facts(key, name, facts, evidence, operator_id=None, observed_at=None, training=False):
    with file_lock(account_folder(key) / '.account.lock'):
        return _update_operator_facts(key, name, facts, evidence, operator_id, observed_at, training)


def _update_operator_facts(key, name, facts, evidence, operator_id=None, observed_at=None, training=False):
    validate_facts(facts)
    target = account_folder(key)
    path = target / 'roster.json'
    if not path.is_file():
        return {'status': 'skipped', 'reason': 'Sync the complete account roster first'}
    current = json.loads(path.read_text(encoding='utf-8-sig'))
    matches = [o for o in current['operators'] if o.get('name') == name
               and (operator_id is None or o.get('id') == operator_id)]
    if len(matches) != 1:
        raise ValueError('A unique operator name/ID is required in the account roster')
    depot_path = target / 'depot.json'
    inventory = json.loads(depot_path.read_text(encoding='utf-8-sig')) if depot_path.is_file() else None
    operator = matches[0]
    for field, value in facts.items():
        if field == 'masteries':
            previous = operator.get(field) or [None, None, None]
            operator[field] = [v if v is not None else previous[i] for i, v in enumerate(value)]
        elif field == 'modules':
            operator[field] = {**(operator.get(field) or {}), **value}
        else:
            operator[field] = value
    stamp = observed_at or datetime.now(timezone.utc).isoformat()
    operator.setdefault('detail_observations', []).append({'observed_at': stamp, 'evidence': str(evidence), 'facts': facts})
    if training:
        operator.update(training_verified_at=stamp, training_evidence=str(evidence))
    write_json(path, current)
    write_json(target / 'elite2.json', {**current, 'operators': [o for o in current['operators'] if o['elite'] == 2]})
    roster.write_summary(target, current, inventory)
    return {'status': 'updated', 'operator': name, 'facts': facts, 'directory': str(target)}


def record_operator(name, source, evidence, key='current', operator_id=None):
    evidence = Path(evidence).resolve()
    if not evidence.is_file():
        raise ValueError('Supply the existing screenshot or observation file used to read these values')
    facts = source if isinstance(source, dict) else json.loads(Path(source).read_text(encoding='utf-8-sig'))
    stamp = datetime.fromtimestamp(evidence.stat().st_mtime, timezone.utc).isoformat()
    return update_operator_facts(key, name, facts, evidence, operator_id, stamp)


def sync_account(settings, key='current', refresh=False, timeout=1800):
    from .vision import Vision
    folder = RUNS / uuid4().hex
    target = account_folder(key)
    cancellations = (folder / 'cancel',)
    tasks = [{'type': 'OperBox', 'params': {'enable': True}}, {'type': 'Depot', 'params': {'enable': True}}]
    context = {'kind': 'account-sync', 'account': key}
    write_json(folder / 'request.json', {'context': context, 'tasks': tasks, 'timeout': timeout})
    result = {'run_id': folder.name, 'context': context, 'account': key, 'executor': 'running',
              'evidence_dir': str(folder)}
    write_json(folder / 'result.json', result)
    try:
        check_cancel(cancellations)
        if refresh or not roster.CATALOG.is_file():
            roster.refresh_catalog()
        catalog = json.loads(roster.CATALOG.read_text(encoding='utf-8-sig'))
        check_cancel(cancellations)
        with device_lock(), retention_scope(settings.data / 'debug'):
            vision = Vision(settings)
            result['before'] = retain_observation(vision.home(evidence_dir=folder, name='before',
                                                              cancel_paths=cancellations), folder, 'before')
            check_cancel(cancellations)
            execution = execute_core(settings, tasks, folder, timeout)
            result['native_executor'] = execution['executor']
            if execution.get('evidence'):
                result['evidence'] = execution['evidence']
            if execution.get('diagnostic_evidence'):
                result['diagnostic_evidence'] = execution['diagnostic_evidence']
            if execution['executor'] == 'cancelled':
                raise InterruptedError('cancelled')
            if execution['executor'] != 'completed':
                result.update(executor=execution['executor'], detail=execution.get('error'))
                raise ValueError('Account scan executor failed; previous account files retained')
            check_cancel(cancellations)
            events = execution.get('completion_events', execution.get('events', []))
            operators = latest(events, 'OperBoxInfo')
            catalog, metadata_warnings = roster.metadata_for_scan(catalog, [operator['id'] for operator in operators['details']['own_opers']])
            if metadata_warnings:
                result['metadata_warnings'] = metadata_warnings
            depot = depot_items(latest(events, 'DepotInfo'))
            with file_lock(target / '.account.lock'):
                old_path = target / 'roster.json'
                previous = json.loads(old_path.read_text(encoding='utf-8-sig')) if old_path.is_file() else None
                current = merge_roster(operators, catalog, previous, key)
                current['evidence'] = {'events': str(folder / 'events.jsonl'),
                                       'completion_events': str(folder / 'native-result.json')}
                write_json(target / 'scan.json', operators)
                write_json(old_path, current)
                write_json(target / 'elite2.json', {**current, 'operators': [o for o in current['operators'] if o['elite'] == 2]})
                inventory = {'schema_version': 1, 'account': key, 'observed_at': current['observed_at'],
                             'scan_complete': True, 'items': depot, 'evidence': str(folder / 'native-result.json')}
                inventory['currency_observations'] = {'before': result['before'].get('currency_observations', {})}
                write_json(target / 'depot.json', inventory)
                roster.write_summary(target, current, inventory)
            result.update(owned=len(current['operators']), depot_items=len(depot), directory=str(target),
                          skills_masteries_modules='Existing confirmed values retained; scan leaves unknown fields unchanged')
            home = retain_observation(vision.home(evidence_dir=folder, name='after',
                                                 cancel_paths=cancellations), folder, 'after')
            inventory['currency_observations']['after'] = home.get('currency_observations', {})
            with file_lock(target / '.account.lock'):
                write_json(target / 'depot.json', inventory)
            result['currency_observations'] = inventory['currency_observations']
            result['special_training'] = [{'id': operator['id'], 'name': operator['name'], **operator['special_training']}
                                          for operator in current['operators'] if operator.get('special_training')]
            if (target / 'currency-record.json').is_file():
                from .guard import check
                result['currency_guard'] = check(key)
                if result['currency_guard']['status'] == 'stopped':
                    raise ValueError('currency_guard_stopped: inspect the recorded currency discrepancy')
            result.update(after=home, state=home['state'], executor='completed')
    except InterruptedError:
        result.update(executor='cancelled', game_stopped=False)
    except Exception as error:
        if result['executor'] == 'running':
            result['executor'] = 'error'
        result['error'] = str(error)
    finally:
        write_json(folder / 'result.json', result)
    return result
