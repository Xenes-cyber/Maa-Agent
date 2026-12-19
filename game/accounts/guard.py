"""Evidence-based currency reconciliation at explicit account scan boundaries."""
from functools import wraps
from pathlib import Path

from ..artifacts.log_reader import required_timestamp
from ..config import file_lock, read_json, write_json
from ..errors import InterventionRequired
from ..execution import isolation
from .currency import inventory_reading

ITEMS = {'originite': '4002', 'orundum': '4003'}


def serialized(operation):
    @wraps(operation)
    def invoke(*args, **kwargs):
        with file_lock(stop_path().with_name('currency-state.lock')):
            return operation(*args, **kwargs)
    return invoke


def stop_path():
    from ..execution.ownership import LOCK_DIRECTORY
    return LOCK_DIRECTORY / 'currency-stop.json'


def _account_stop(binding):
    return stop_path().with_name(f'currency-stop-{binding.account_id}.json')


def _stopped(binding):
    path = stop_path()
    if path.is_file():
        return path
    if binding:
        scoped = _account_stop(binding)
        return scoped if scoped.is_file() else None
    return next(path.parent.glob('currency-stop-*.json'), None)


def assert_clear(*, preparing=False):
    # Only verified controllers can disregard another UID's stop. Preparation
    # cannot send input and always runs this check again under device_lock.
    binding = isolation.active()
    if preparing and not binding and isolation.configured():
        path = stop_path() if stop_path().is_file() else None
    else:
        path = _stopped(binding)
    if path:
        raise InterventionRequired(f'currency_guard_stopped: inspect {path}; acknowledge the discrepancy before further game input')


def _selection(account):
    if account is None:
        return None
    binding = isolation.configured()
    if not binding or binding.account != account:
        raise InterventionRequired('identity_not_verified: select the configured account for a scoped stop')
    return binding


def inventory(key, source=None, home=None, *, checked_at=None):
    from .account import account_folder
    path = Path(source) if source else account_folder(key) / 'depot.json'
    value = read_json(path)
    if value.get('account') != key or value.get('scan_complete') is not True or not value.get('observed_at'):
        raise InterventionRequired('currency_evidence_required: use a complete depot observation for this account')
    items = value.get('items', {})
    observations = value.get('currency_observations', {})
    depot_at = required_timestamp(value['observed_at'])
    frame = None
    if home:
        frame = read_json(home)
        if frame.get('state') != 'home':
            raise InterventionRequired('currency_evidence_required: select a saved home observation')
    counts, precision, details = {}, {}, {}
    for name, item in ITEMS.items():
        count, precision[name], selected = inventory_reading(
            name, items.get(item), observations, depot_at=depot_at, checked_at=checked_at, home=frame)
        if selected:
            details[name] = selected
        elif checked_at and depot_at <= checked_at:
            raise InterventionRequired(f'currency_evidence_required: obtain a newer observation for {name}')
        if type(count) is not int or count < 0:
            raise InterventionRequired(f'currency_evidence_required: exact integer quantity for {name} ({item})')
        counts[name] = count
    stamp = max([value['observed_at'], *(row['observed_at'] for row in details.values() if row.get('observed_at'))], key=required_timestamp)
    external = home is not None and any(row['observation_source'] == 'external_home' for row in details.values())
    result = {'account': key, 'observed_at': stamp, 'counts': counts, 'precision': precision, 'currency_details': details,
              'source': str(path.resolve()),
              'evidence': str(Path(home).resolve()) if external and home is not None else value.get('evidence')}
    binding = isolation.active() or isolation.configured()
    if (not source and not home and binding and binding.account == key
            and value.get('verified_binding') == binding.fingerprint):
        result['verified_binding'] = binding.fingerprint
    return result


@serialized
def record(key='current', source=None, home=None):
    from .account import account_folder
    path = account_folder(key) / 'currency-record.json'
    if path.exists():
        raise ValueError('Currency record exists; use check to reconcile a newer observation')
    value = inventory(key, source, home)
    write_json(path, value)
    return {'status': 'recorded', 'record': value, 'file': str(path)}


@serialized
def check(key='current', source=None, originite=0, orundum=0, home=None):
    from .account import account_folder
    if any(type(n) is not int or n < 0 for n in (originite, orundum)):
        raise ValueError('Currency allowances require nonnegative integers')
    path = account_folder(key) / 'currency-record.json'
    previous = read_json(path)
    checked_at = required_timestamp(previous.get('last_checked_at', previous['observed_at']))
    current = inventory(key, source, home, checked_at=checked_at)
    allowances = {'originite': originite, 'orundum': orundum}
    def bounds(row, name):
        count = row['counts'][name]
        rounded = row.get('precision', {}).get(name) == 'depot_rounded'
        return count, count + 999 if rounded else count
    decreases = {name: max(0, bounds(previous, name)[0] - bounds(current, name)[1]) for name in ITEMS}
    maximum = {name: max(0, bounds(previous, name)[1] - bounds(current, name)[0]) for name in ITEMS}
    limited = [name for name in ITEMS if maximum[name] != decreases[name] and maximum[name] > allowances[name]]
    unexplained = {name: n - allowances[name] for name, n in decreases.items() if n > allowances[name]}
    result = {'status': 'stopped' if unexplained else 'precision_limited' if limited else 'reconciled', 'account': key,
              'before': previous, 'after': current, 'decreases': decreases, 'allowances': allowances,
              'decrease_upper_bounds': maximum, 'precision_limited': limited, 'record_file': str(path.resolve()),
              'unexplained': unexplained, 'basis': 'Exact home OCR takes precedence; rounded Depot values provide bounds rather than exact spending'}
    write_json(account_folder(key) / 'currency-check.json', result)
    if unexplained:
        binding = isolation.active() or isolation.configured()
        verified = (binding and key == binding.account and previous.get('account') == key
                    and current.get('verified_binding') == previous.get('verified_binding') == binding.fingerprint)
        write_json(_account_stop(binding) if verified else stop_path(), result)
        result.update(error='currency_guard_stopped: observed decrease exceeds the explicit allowance', error_code='currency_guard_stopped')
    else:
        accepted = {**current, 'counts': dict(current['counts']), 'precision': dict(current['precision']),
                    'currency_details': dict(current['currency_details']), 'last_checked_at': current['observed_at']}
        for name in limited:
            low, high = bounds(current, name)
            if low <= previous['counts'][name] <= high and previous.get('precision', {}).get(name) == 'exact_home_ocr':
                accepted['counts'][name] = previous['counts'][name]
                accepted['precision'][name] = previous['precision'][name]
                if name in previous.get('currency_details', {}):
                    accepted['currency_details'][name] = previous['currency_details'][name]
        write_json(path, accepted)
    return result


def status(account=None):
    path = _stopped(_selection(account))
    return {'status': 'stopped' if path else 'clear', 'detail': read_json(path) if path else None}


@serialized
def acknowledge(reason, account=None):
    if not reason or not reason.strip():
        raise ValueError('Supply the user-approved reason for acknowledging this discrepancy')
    binding = _selection(account)
    path = _stopped(binding)
    if not path:
        return {'status': 'clear'}
    if (path == stop_path()) != (binding is None):
        raise InterventionRequired('currency_guard_stopped: select --account for a scoped stop only')
    value = read_json(path)
    if binding and (value.get('account') != binding.account
                    or value.get('after', {}).get('verified_binding') != binding.fingerprint):
        raise InterventionRequired('identity_not_verified: use the original verified account to acknowledge')
    from .account import account_folder
    write_json(account_folder(value['account']) / 'currency-acknowledgement.json', {**value, 'reason': reason})
    record_file = Path(value.get('record_file', account_folder(value['account']) / 'currency-record.json'))
    current = read_json(record_file) if record_file.is_file() else None
    if current is None or required_timestamp(current['observed_at']) <= required_timestamp(value['after']['observed_at']):
        write_json(record_file, value['after'])
    path.unlink()
    return {'status': 'acknowledged', 'reason': reason, 'account': value['account']}
