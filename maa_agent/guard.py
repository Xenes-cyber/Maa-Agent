"""Evidence-based currency reconciliation at explicit account scan boundaries."""
import json
from pathlib import Path
from .config import write_json

ITEMS = {'originite': '4002', 'orundum': '4003'}


def stop_path():
    from .runner import LOCK_DIRECTORY
    return LOCK_DIRECTORY / 'currency-stop.json'


def assert_clear():
    path = stop_path()
    if path.is_file():
        raise ValueError(f'currency_guard_stopped: inspect {path}; acknowledge the discrepancy before further game input')


def inventory(key, source=None):
    from .account import account_folder
    path = Path(source) if source else account_folder(key) / 'depot.json'
    value = json.loads(path.read_text(encoding='utf-8-sig'))
    if value.get('account') != key or value.get('scan_complete') is not True or not value.get('observed_at'):
        raise ValueError('currency_evidence_required: use a complete depot observation for this account')
    items = value.get('items', {})
    counts = {}
    for name, item in ITEMS.items():
        count = items.get(item)
        if type(count) is not int or count < 0:
            raise ValueError(f'currency_evidence_required: exact integer quantity for {name} ({item})')
        counts[name] = count
    return {'account': key, 'observed_at': value['observed_at'], 'counts': counts,
            'source': str(path.resolve()), 'evidence': value.get('evidence')}


def record(key='current', source=None):
    from .account import account_folder
    path = account_folder(key) / 'currency-record.json'
    if path.exists():
        raise ValueError('Currency record exists; use check to reconcile a newer observation')
    value = inventory(key, source)
    write_json(path, value)
    return {'status': 'recorded', 'record': value, 'file': str(path)}


def check(key='current', source=None, originite=0, orundum=0):
    from .account import account_folder
    if any(type(n) is not int or n < 0 for n in (originite, orundum)):
        raise ValueError('Currency allowances require nonnegative integers')
    path = account_folder(key) / 'currency-record.json'
    previous = json.loads(path.read_text(encoding='utf-8-sig'))
    current = inventory(key, source)
    from .diagnostics import timestamp
    if timestamp(current['observed_at']) <= timestamp(previous['observed_at']):
        raise ValueError('currency_evidence_required: obtain a newer depot observation before checking')
    allowances = {'originite': originite, 'orundum': orundum}
    decreases = {name: max(0, previous['counts'][name] - current['counts'][name]) for name in ITEMS}
    unexplained = {name: n - allowances[name] for name, n in decreases.items() if n > allowances[name]}
    result = {'status': 'stopped' if unexplained else 'reconciled', 'account': key,
              'before': previous, 'after': current, 'decreases': decreases, 'allowances': allowances,
              'unexplained': unexplained, 'basis': 'Depot observations; verify rounded or uncertain readings on the live top bar'}
    write_json(account_folder(key) / 'currency-check.json', result)
    if unexplained:
        write_json(stop_path(), result)
        result.update(error='currency_guard_stopped: observed decrease exceeds the explicit allowance', error_code='currency_guard_stopped')
    else:
        write_json(path, current)
    return result


def status():
    path = stop_path()
    return {'status': 'stopped' if path.is_file() else 'clear',
            'detail': json.loads(path.read_text(encoding='utf-8-sig')) if path.is_file() else None}


def acknowledge(reason):
    if not reason or not reason.strip():
        raise ValueError('Supply the user-approved reason for acknowledging this discrepancy')
    path = stop_path()
    if not path.is_file():
        return {'status': 'clear'}
    value = json.loads(path.read_text(encoding='utf-8-sig'))
    from .account import account_folder
    write_json(account_folder(value['account']) / 'currency-acknowledgement.json', {**value, 'reason': reason})
    write_json(account_folder(value['account']) / 'currency-record.json', value['after'])
    path.unlink()
    return {'status': 'acknowledged', 'reason': reason, 'account': value['account']}
