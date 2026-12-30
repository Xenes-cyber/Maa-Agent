"""Owned operators and depot observations share an account-local home."""
import json
import math
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from ..artifacts.evidence import copy_evidence
from ..artifacts.observations import write_compact_result
from ..artifacts.retention import retain_observation, retention_scope
from ..config import DATA, RUNS, file_lock, read_json, write_bytes, write_json
from ..device.recognition import uid
from ..errors import InterventionRequired
from ..execution import isolation, record_task_exception
from ..execution.cancellation import check_cancel
from ..execution.core import execute_core
from ..execution.events import completion_events
from ..execution.ownership import device_lock
from . import roster


def account_folder(key='current'):
    if not key or Path(key).name != key or key in ('.', '..') or '/' in key or '\\' in key:
        raise ValueError('Use an account name rather than a path')
    return DATA / 'accounts' / key


def checked_roster(key):
    roster = read_json(account_folder(key) / 'roster.json')
    if roster.get('account', {}).get('key', key) != key:
        raise InterventionRequired('identity_not_verified: the roster belongs to another account')
    return roster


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
    if not isinstance(data, dict):
        legacy = details.get('arkplanner')
        if isinstance(legacy, str):
            legacy = json.loads(legacy)
        if not isinstance(legacy, dict) or not isinstance(legacy.get('items'), list):
            raise ValueError('Installed Core depot format differs; inspect local events.jsonl')
        if any(not isinstance(item, dict) or not {'id', 'have'} <= item.keys() for item in legacy['items']):
            raise ValueError('Depot items require id and have fields')
        data = {str(item['id']): item['have'] for item in legacy['items']}
    return inventory_counts(data)


def inventory_counts(data):
    if any(type(value) not in (int, float) or value < 0
           or type(value) is float and not math.isfinite(value) for value in data.values()):
        raise ValueError('Depot quantities must be finite nonnegative numbers')
    return {str(key): value for key, value in data.items()}


def merge_roster(event, catalog, previous, account):
    current = roster.build_roster(event, catalog, datetime.now(UTC).isoformat())
    current['account'] = roster.account_metadata(account, (previous or {}).get('account'))
    roster.retain_confirmed_details(current, previous)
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


def _write_rosters(target, current):
    """Publish the full roster and its elite subset under the caller's account lock."""
    write_json(target / 'roster.json', current)
    elite = [operator for operator in current['operators'] if operator['elite'] == 2]
    write_json(target / 'elite2.json', {**current, 'operators': elite})


def _publish_scan(target, operators, current, inventory):
    """Keep the five account files together under the caller's account lock."""
    elite = {**current, 'operators': [operator for operator in current['operators'] if operator['elite'] == 2]}
    # Pre-validate serialization and UTF-8 encoding before writing any file.
    for payload in (operators, current, elite, inventory):
        (json.dumps(payload, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    roster.summary_text(current, inventory).encode('utf-8')
    paths = [target / name for name in ('scan.json', 'roster.json', 'elite2.json', 'depot.json', 'README.md')]
    previous = {path: path.read_bytes() if path.exists() else None for path in paths}
    try:
        write_json(target / 'scan.json', operators)
        _write_rosters(target, current)
        write_json(target / 'depot.json', inventory)
        roster.write_summary(target, current, inventory)
    except BaseException as error:
        for path, content in previous.items():
            try:
                if content is None:
                    path.unlink(missing_ok=True)
                elif not path.exists() or path.read_bytes() != content:
                    write_bytes(path, content)
            except OSError as restore_error:
                error.add_note(f'Could not restore {path.name}: {restore_error}')
        raise


def _inspection_facts(operator, facts):
    """Compare against the latest locked snapshot, including legacy one-letter module keys."""
    accepted, conflicts = {}, []

    def compatible(field, value, previous):
        if value is None:
            return False
        if previous is not None and value < previous:
            conflicts.append(field)
            return False
        return True

    if 'skill_level' in facts and compatible('skill_level', facts['skill_level'], operator.get('skill_level')):
        accepted['skill_level'] = facts['skill_level']
    if 'masteries' in facts:
        old = operator.get('masteries') or [None] * 3
        values = [value if compatible(f'masteries.{i + 1}', value, old[i]) else None
                  for i, value in enumerate(facts['masteries'])]
        if any(v is not None for v in values):
            accepted['masteries'] = values
    modules = operator.get('modules') or {}
    for code, level in facts.get('modules', {}).items():
        branch = code.rsplit('-', 1)[-1]
        keys = {code, *(key for key in modules if key.upper() in (code, branch))}
        previous = max((modules[k] for k in keys if modules.get(k) is not None), default=None)
        if compatible('modules.' + code, level, previous):
            accepted.setdefault('modules', {}).update(dict.fromkeys(sorted(keys), level))
    return accepted, conflicts


def update_operator_facts(key, name, facts, evidence, operator_id=None, observed_at=None, training=False, *, inspection=False):
    with file_lock(account_folder(key) / '.account.lock'):
        return _update_operator_facts(key, name, facts, evidence, operator_id, observed_at, training, inspection=inspection)


def _update_operator_facts(key, name, facts, evidence, operator_id=None, observed_at=None, training=False, *, inspection=False):
    validate_facts(facts)
    target = account_folder(key)
    path = target / 'roster.json'
    if not path.is_file():
        return {'status': 'skipped', 'reason': 'Sync the complete account roster first'}
    current = checked_roster(key)
    matches = [o for o in current['operators'] if o.get('name') == name
               and (operator_id is None or o.get('id') == operator_id)]
    if len(matches) != 1:
        raise ValueError('A unique operator name/ID is required in the account roster')
    depot_path = target / 'depot.json'
    inventory = read_json(depot_path) if depot_path.is_file() else None
    operator = matches[0]
    extra = {}
    if inspection:
        facts, conflicts = _inspection_facts(operator, facts)
        extra['conflicts'] = conflicts
        if not facts:
            return {'status': 'skipped', 'reason': 'No consistent new readings', 'facts': {}, **extra}
    for field, value in facts.items():
        if field == 'masteries':
            previous = operator.get(field) or [None, None, None]
            operator[field] = [v if v is not None else previous[i] for i, v in enumerate(value)]
        elif field == 'modules':
            operator[field] = {**(operator.get(field) or {}), **value}
        else:
            operator[field] = value
    stamp = observed_at or datetime.now(UTC).isoformat()
    operator.setdefault('detail_observations', []).append({'observed_at': stamp, 'evidence': str(evidence), 'facts': facts})
    if training:
        operator.update(training_verified_at=stamp, training_evidence=str(evidence))
    _write_rosters(target, current)
    roster.write_summary(target, current, inventory)
    return {'status': 'updated', 'operator': name, 'facts': facts, 'directory': str(target), **extra}


def record_operator(name, source, evidence, key='current', operator_id=None):
    evidence = Path(evidence).resolve()
    if not evidence.is_file():
        raise ValueError('Supply the existing screenshot or observation file used to read these values')
    facts = source if isinstance(source, dict) else read_json(source)
    stamp = datetime.fromtimestamp(evidence.stat().st_mtime, UTC).isoformat()
    return update_operator_facts(key, name, facts, evidence, operator_id, stamp)


def sync_account(settings, key='current', refresh=False, timeout=1800):
    from ..device.vision import Vision
    from . import identity

    identity.validate_account_alias(key)
    folder = RUNS / uuid4().hex
    target = account_folder(key)
    cancellations = (folder / 'cancel',)
    tasks = [{'type': 'OperBox', 'params': {'enable': True}}, {'type': 'Depot', 'params': {'enable': True}}]
    context = {'kind': 'account-sync', 'account': key}
    write_json(folder / 'request.json', {'context': context, 'tasks': tasks, 'timeout': timeout})
    result = {'run_id': folder.name, 'context': context, 'account': key, 'executor': 'running',
              'evidence_dir': str(folder)}
    write_compact_result(folder, result)
    try:
        check_cancel(cancellations, preparing=True)
        if refresh or not roster.CATALOG.is_file():
            roster.refresh_catalog()
        catalog = read_json(roster.CATALOG)
        check_cancel(cancellations, preparing=True)
        with device_lock(settings, account=key), retention_scope(settings.data / 'debug'):
            binding = identity.read_account_binding(key, settings=settings)
            uid_roi = identity.resolve_uid_roi(binding=binding)
            vision = None

            def home(phase):
                nonlocal vision
                try:
                    if vision is None:
                        vision = Vision(settings)
                    observation = vision.home(evidence_dir=folder, name=phase, cancel_paths=cancellations,
                                              mask_uid_roi=uid_roi)
                except InterruptedError:
                    raise
                except InterventionRequired:
                    if binding is not None:
                        result.setdefault('uid_verification', {})[phase] = {
                            'status': 'error', 'reason': 'identity_not_verified', 'can_write': False}
                    raise
                except Exception:
                    if binding is None:
                        raise
                    failure = identity.UidVerificationFailed()
                    result.setdefault('uid_verification', {})[phase] = failure.verdict
                    raise failure from None
                if binding is not None:
                    # Frame one is the full home image that supplied the currency readings.
                    checks = result.setdefault('uid_verification', {})
                    try:
                        verdict = identity.guard_account_write(settings, key, expected_binding=binding,
                                                               vision=vision, first_frame=observation)
                        if verdict is None:
                            raise InterventionRequired('identity_not_verified: account binding removed during sync')
                        if phase == 'after' and verdict['roi'] != checks['before']['roi']:
                            raise identity.UidVerificationFailed(
                                {'status': 'wrong_page', 'reason': 'uid_location_changed_during_sync'})
                    except identity.UidVerificationFailed as error:
                        checks[phase] = error.verdict
                        raise
                    except InterventionRequired:
                        checks[phase] = {'status': 'error', 'reason': 'identity_not_verified', 'can_write': False}
                        raise
                    checks[phase] = verdict
                return retain_observation(uid.redact_home_observation(observation, uid_roi), folder, phase)

            result['before'] = home('before')
            check_cancel(cancellations)
            execution = execute_core(settings, tasks, folder, timeout)
            result['native_executor'] = execution['executor']
            copy_evidence(result, execution)
            if execution['executor'] == 'cancelled':
                raise InterruptedError('cancelled')
            if execution['executor'] != 'completed':
                result.update(executor=execution['executor'], detail=execution.get('error'))
                raise ValueError('Account scan executor failed; previous account files retained')
            check_cancel(cancellations)
            events = completion_events(execution)
            operators = latest(events, 'OperBoxInfo')
            catalog, metadata_warnings = roster.metadata_for_scan(catalog, [operator['id'] for operator in operators['details']['own_opers']])
            if metadata_warnings:
                result['metadata_warnings'] = metadata_warnings
            depot = depot_items(latest(events, 'DepotInfo'))
            # Bound accounts must return home and pass both checks before the first account write.
            after = home('after') if binding is not None else None
            active = isolation.active()
            if active:
                isolation.verify(settings, active)
            if binding is not None:
                check_cancel(cancellations)
            with file_lock(target / '.account.lock'):
                check_cancel(cancellations)
                previous, latest_binding = identity.read_roster_and_binding(key, settings=settings)
                if latest_binding != binding or (binding and identity.resolve_uid_roi(binding=binding) != uid_roi):
                    raise InterventionRequired('identity_not_verified: account binding changed during sync')
                current = merge_roster(operators, catalog, previous, key)
                if binding is not None and 'uid_masked' in current['account']:
                    current['account']['identity_verified'] = True
                current['evidence'] = {'events': str(folder / 'events.jsonl'),
                                       'completion_events': str(folder / 'native-result.json')}
                inventory = {'schema_version': 1, 'account': key, 'observed_at': current['observed_at'],
                             'scan_complete': True, 'items': depot, 'evidence': str(folder / 'native-result.json')}
                inventory['currency_observations'] = {'before': result['before'].get('currency_observations', {})}
                if after is not None:
                    inventory['currency_observations']['after'] = after.get('currency_observations', {})
                if active:
                    inventory['verified_binding'] = active.fingerprint
                _publish_scan(target, operators, current, inventory)
            result.update(owned=len(current['operators']), depot_items=len(depot), directory=str(target),
                          **roster.retention_fields(current),
                          skills_masteries_modules='Existing confirmed values retained; scan leaves unknown fields unchanged')
            if after is None:
                # Legacy scans publish first, then collect the closing currency reading.
                after = home('after')
                with file_lock(target / '.account.lock'):
                    check_cancel(cancellations)
                    if identity.read_account_binding(key, settings=settings) is not None:
                        raise InterventionRequired('identity_not_verified: account binding changed during sync')
                    if read_json(target / 'depot.json') != inventory:
                        raise InterventionRequired('depot_changed: closing currency observation belongs to an older scan')
                    inventory['currency_observations']['after'] = after.get('currency_observations', {})
                    write_json(target / 'depot.json', inventory)
            result['currency_observations'] = inventory['currency_observations']
            result['special_training'] = [{'id': operator['id'], 'name': operator['name'], **operator['special_training']}
                                          for operator in current['operators'] if operator.get('special_training')]
            if (target / 'currency-record.json').is_file():
                from .guard import check
                result['currency_guard'] = check(key)
                if result['currency_guard']['status'] == 'stopped':
                    raise InterventionRequired('currency_guard_stopped: inspect the recorded currency discrepancy')
            result.update(after=after, state=after['state'], executor='completed')
    except Exception as error:
        record_task_exception(result, error)
    finally:
        result = uid.redact_diagnostics(result)
        write_compact_result(folder, result)
    return result
