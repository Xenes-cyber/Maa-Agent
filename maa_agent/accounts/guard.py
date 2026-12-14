"""Evidence-based currency reconciliation at explicit account scan boundaries."""
import json
from functools import wraps
from pathlib import Path
from ..config import write_json

ITEMS = {'originite': '4002', 'orundum': '4003'}


def serialized(operation):
    @wraps(operation)
    def invoke(*args, **kwargs):
        import msvcrt
        path = stop_path().with_name('currency-state.lock')
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('a+b') as file:
            file.seek(0)
            if file.read(1) == b'':
                file.write(b'0')
                file.flush()
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_LOCK, 1)
            try:
                return operation(*args, **kwargs)
            finally:
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
    return invoke


def stop_path():
    from ..execution.runner import LOCK_DIRECTORY
    return LOCK_DIRECTORY / 'currency-stop.json'


def assert_clear():
    path = stop_path()
    if path.is_file():
        raise ValueError(f'currency_guard_stopped: inspect {path}; acknowledge the discrepancy before further game input')


def inventory(key, source=None, home=None):
    from ..artifacts.diagnostics import timestamp
    from .account import account_folder
    path = Path(source) if source else account_folder(key) / 'depot.json'
    value = json.loads(path.read_text(encoding='utf-8-sig'))
    if value.get('account') != key or value.get('scan_complete') is not True or not value.get('observed_at'):
        raise ValueError('currency_evidence_required: use a complete depot observation for this account')
    items = value.get('items', {})
    observations = value.get('currency_observations', {})
    if home:
        frame = json.loads(Path(home).read_text(encoding='utf-8-sig'))
        if frame.get('state') != 'home':
            raise ValueError('currency_evidence_required: select a saved home observation')
        observations = {**observations, 'after': frame.get('currency_observations', {})}
    counts, precision, details = {}, {}, {}
    for name, item in ITEMS.items():
        count = items.get(item)
        exact = [row[name] for row in observations.values() if isinstance(row, dict) and
                 isinstance(row.get(name), dict) and row[name].get('precision') == 'exact_home_ocr'
                 and type(row[name].get('value')) is int and row[name].get('observed_at')]
        if exact:
            selected = max(exact, key=lambda row: timestamp(row['observed_at']))
            count, precision[name] = selected['value'], 'exact_home_ocr'
            details[name] = selected
        else:
            precision[name] = 'depot_rounded' if type(count) is int and count >= 10000 and count % 1000 == 0 else 'depot_integer'
        if type(count) is not int or count < 0:
            raise ValueError(f'currency_evidence_required: exact integer quantity for {name} ({item})')
        counts[name] = count
    stamp = max([value['observed_at'], *(row['observed_at'] for row in details.values() if row.get('observed_at'))], key=timestamp)
    return {'account': key, 'observed_at': stamp, 'counts': counts, 'precision': precision, 'currency_details': details,
            'source': str(path.resolve()), 'evidence': str(Path(home).resolve()) if home else value.get('evidence')}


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
    previous = json.loads(path.read_text(encoding='utf-8-sig'))
    current = inventory(key, source, home)
    from ..artifacts.diagnostics import timestamp
    if timestamp(current['observed_at']) <= timestamp(previous.get('last_checked_at', previous['observed_at'])):
        raise ValueError('currency_evidence_required: obtain a newer depot observation before checking')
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
        write_json(stop_path(), result)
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


def status():
    path = stop_path()
    return {'status': 'stopped' if path.is_file() else 'clear',
            'detail': json.loads(path.read_text(encoding='utf-8-sig')) if path.is_file() else None}


@serialized
def acknowledge(reason):
    if not reason or not reason.strip():
        raise ValueError('Supply the user-approved reason for acknowledging this discrepancy')
    path = stop_path()
    if not path.is_file():
        return {'status': 'clear'}
    value = json.loads(path.read_text(encoding='utf-8-sig'))
    from .account import account_folder
    write_json(account_folder(value['account']) / 'currency-acknowledgement.json', {**value, 'reason': reason})
    record_file = Path(value.get('record_file', account_folder(value['account']) / 'currency-record.json'))
    current = json.loads(record_file.read_text(encoding='utf-8-sig')) if record_file.is_file() else None
    from ..artifacts.diagnostics import timestamp
    if current is None or timestamp(current['observed_at']) <= timestamp(value['after']['observed_at']):
        write_json(record_file, value['after'])
    path.unlink()
    return {'status': 'acknowledged', 'reason': reason, 'account': value['account']}
