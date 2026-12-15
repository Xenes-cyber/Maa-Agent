"""Offline previews and one-use approvals for commands that spend account resources."""
import hashlib
import json
import secrets
import time
from pathlib import Path

from .. import config
from ..errors import ApprovalRequired, InterventionRequired
from ..execution import isolation
from .account import account_folder
from .planning import estimate_plans

LIFETIME = 300


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def _scope(account):
    binding = isolation.configured()
    if binding and account != binding.account:
        raise InterventionRequired('identity_not_verified: choose the bound account before requesting approval')
    env = config.cli_environment_paths(config.local_options())
    profile = config.profile_name(config.option('MAA_AGENT_PROFILE', 'default'))
    directory = env.get('MAA_CONFIG_DIR')
    source = config.profile_source(Path(directory).expanduser().resolve(), profile) if directory else None
    return [str(config.ROOT), str(account_folder(account)), binding.fingerprint if binding else None,
            directory, profile, hashlib.sha256(source.read_bytes()).hexdigest() if source else None]


def _reject():
    raise ApprovalRequired('approval_required: use --dry-run and obtain user approval before --confirm TOKEN')


def _recruitment_risks(tasks):
    total = 0
    for index, task in enumerate(tasks):
        if task['type'] != 'Recruit':
            continue
        params = task['params']
        for key in ('select', 'confirm'):
            levels = params.get(key)
            if not isinstance(levels, list) or any(type(n) is not int or n not in (3, 4) for n in levels):
                yield {'task_index': index, 'reason': f'{key}_outside_3_4'}
        times = params.get('times')
        if type(times) is not int or times < 0:
            yield {'task_index': index, 'reason': 'unknown_recruit_count'}
        else:
            total += times
        if params.get('expedite', False) is not False:
            yield {'task_index': index, 'reason': 'expedite'}
        tags = params.get('preserve_tags', ['支援机械'])
        if (params.get('skip_robot', True) is not True or not isinstance(tags, list)
                or '支援机械' not in tags):
            yield {'task_index': index, 'reason': 'robot_not_protected'}
    if total > 4:
        yield {'reason': 'over_four_recruits', 'times': total}


def review_daily(tasks, *, dry_run, confirm):
    risks = list(_recruitment_risks(tasks))
    if not risks and not dry_run and confirm is None:
        return None
    binding = isolation.configured()
    account = binding.account if binding else 'current'
    changes = [{'type': task['type'], 'params': {key: value for key, value in task['params'].items()
                if key not in ('penguin_id', 'yituliu_id')}} for task in tasks]
    result = {'command': 'daily', 'account': account, 'changes': changes, 'risks': risks,
              'game_input': False, 'confirmation_required': bool(risks)}
    if not risks:
        if confirm is not None:
            _reject()
        return result
    schedules = [config.read_json(task['params']['filename']) for task in tasks
                 if task['type'] == 'Infrast' and task['params'].get('mode') == 10000]
    return _approval(result, [tasks, schedules], dry_run, confirm)


def review(command, changes, account, *, dry_run, confirm, **context):
    account_folder(account)
    if not dry_run and not confirm:
        _reject()
    result = {'command': command, 'account': account, 'changes': changes, **context,
              'game_input': False, 'confirmation_required': True}
    try:
        result['estimate'] = estimate_plans(changes, account)
    except (OSError, ValueError) as exc:
        result['estimate'] = {'status': 'unavailable', 'reason': str(exc)}
    return _approval(result, changes, dry_run, confirm)


def _approval(result, actions, dry_run, confirm):
    scope = _scope(result['account'])
    path = config.RUNTIME / 'approvals.json'
    if not dry_run and (not confirm or not path.is_file()):
        _reject()
    fingerprint = _digest([scope, result, actions])
    with config.file_lock(path.with_suffix('.lock')):
        now = time.time()
        records = config.read_json(path) if path.exists() else {}
        if not dry_run:
            record = records.pop(_digest(confirm), None)
            if not record:
                _reject()
            config.write_json(path, records)
            if not (now < record['expires'] <= now + LIFETIME and record['plan'] == fingerprint):
                _reject()
            return None
        token = secrets.token_hex(16)
        records = {k: v for k, v in records.items() if v['expires'] > now}
        records[_digest(token)] = {'plan': fingerprint, 'expires': now + LIFETIME}
        config.write_json(path, records)
    return {**result, 'confirmation_token': token, 'expires_in_seconds': LIFETIME,
            'next': 'Show this preview to the user. Only after approval repeat with --confirm TOKEN.'}
