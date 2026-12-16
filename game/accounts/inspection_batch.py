"""Build and execute bounded inspections for a single account."""
from collections import Counter
from datetime import UTC, datetime
from uuid import uuid4

from .. import config
from ..artifacts import retention
from ..battle import copilot, intel, requirements
from ..errors import InterventionRequired, task_error
from ..execution import ownership
from ..execution.cancellation import check_cancel
from .account import checked_roster
from .inspection import inspect_operator


def strategy_fields(documents, roster, characters):
    owned = requirements.index_roster(roster)
    fields = {}
    for doc in documents:
        report = requirements.assess(doc, owned, characters)
        for item in report['inspection_needed']:
            fields.setdefault(item['name'], set()).update(item['fields'])
    return fields


def unlocked(row, condition):
    phase = int(str(condition.get('phase', 0)).removeprefix('PHASE_'))
    return (row['elite'], row['level']) >= (phase, condition.get('level', 1))


def available_fields(row, char, equipment):
    skills = char.get('skills') or []
    if skills or not char:
        yield 'skill_level'
    if row['elite'] < 2:
        return
    if row.get('skill_level') in (None, 7):
        for slot, skill in enumerate(skills[:3], 1):
            if unlocked(row, skill.get('unlockCond') or {}):
                yield f'masteries.{slot}'
    for module in equipment:
        if (module.get('charId') == row['id'] and module.get('typeName2') in requirements.MODULE_BRANCHES.values()
                and unlocked(row, {'phase': module['unlockEvolvePhase'], 'level': module['unlockLevel']})):
            yield 'modules.' + module['typeName2']


def value_at(row, field):
    name, _, suffix = field.partition('.')
    if name == 'masteries':
        return (row.get(name) or [None] * 3)[int(suffix) - 1]
    if name == 'modules':
        levels = {v for k, v in (row.get(name) or {}).items() if k.upper().split('-')[-1] == suffix}
        return levels.pop() if len(levels) == 1 else None
    return row.get(name)


def stale(row, field, days):
    for item in reversed(row.get('detail_observations', [])):
        if value_at(item.get('facts', {}), field) is not None:
            try:
                age = datetime.now(UTC) - datetime.fromisoformat(item['observed_at'])
            except (KeyError, ValueError, TypeError):
                return False
            return age.days >= days
    return False


def _resume(key, roster, run_id):
    if len(run_id) != 32 or any(c not in '0123456789abcdef' for c in run_id):
        raise ValueError('Invalid batch run id')
    previous = config.read_json(config.RUNS / run_id / 'result.json')
    if previous.get('context') != {'kind': 'inspect-missing', 'account': key}:
        raise ValueError('Resume requires an inspection of the same account')
    ids = {row['name']: row.get('id') for row in roster['operators']}
    if any(ids.get(item['name']) != item['id'] for item in previous['pending']):
        raise InterventionRequired('identity_not_verified: pending operator changed since previous inspection')
    return previous


def inspect_missing(key, *, plans=None, directory=None, dry_run=False, scope=None, days=30,
                    limit=None, resume=None, timeout=180, requested=None):
    if (limit is not None and limit < 1) or timeout < 1:
        raise ValueError('Inspection limit and timeout must be positive')
    if resume and (scope or plans or requested is not None):
        raise ValueError('Use a new inspection to change the selection')
    if days < 1:
        raise ValueError('--max-age-days requires a positive integer')
    roster = checked_roster(key)
    documents = [copilot.decode_content({'content': copilot.validate(config.read_json(p))}) for p in plans or ()]
    if plans and scope:
        raise ValueError('Choose --plan or --scope')
    characters = intel.character_index(directory)
    equipment = intel.table('uniequip_table', directory, False).get('equipDict', {})
    if documents:
        requested = strategy_fields(documents, roster, characters)
    incremental = requested is None and scope != 'all'
    if resume:
        previous = _resume(key, roster, resume)
        requested = {item['name']: set(item['fields']) for item in previous['pending']}
        days, incremental = previous['max_age_days'], previous['incremental']
    pending, deferred = [], []
    counts = Counter(row['name'] for row in roster['operators'])
    for row in roster['operators']:
        name = row['name']
        if requested is not None and name not in requested:
            continue
        char = characters.get(name, {})
        if (not row.get('id') or counts[name] != 1 or row.get('own', True) is not True
                or char and char['id'] != row['id']):
            deferred.append({'name': name, 'reason': 'identity_not_verified'})
            continue
        if row.get('special_training') or char.get('spTargetType') == 'ROGUE':
            deferred.append({'name': name, 'reason': 'open_operator_manually'})
            continue
        if requested is None and (not char or not equipment):
            deferred.append({'name': name, 'reason': 'incomplete_game_data'})
        fields = set(available_fields(row, char, equipment.values()))
        if requested is not None:
            wanted = requested.get(name, set())
            if row['elite'] >= 2:
                fields.update(f for f in wanted if f.startswith('modules.') and not equipment
                              or f.startswith('masteries.') and not char and row.get('skill_level') in (None, 7))
            unavailable = sorted(f for f in wanted - fields if value_at(row, f) is None)
            if unavailable:
                deferred.append({'name': name, 'reason': 'locked_or_unavailable', 'fields': unavailable})
            fields.intersection_update(wanted)
        missing = [field for field in fields if value_at(row, field) is None or incremental and stale(row, field, days)]
        if missing:
            pending.append({'name': name, 'id': row['id'], 'fields': sorted(missing)})
    for row in roster.get('owned_without_details', []):
        if row.get('own') and row['name'] not in counts and (requested is None or row['name'] in requested):
            deferred.append({'name': row['name'], 'reason': 'sync_details_first'})
    report = {'account': key, 'pending': pending, 'deferred': deferred, 'dry_run': dry_run, 'inspected': [],
              'incremental': incremental, 'max_age_days': days, 'resumed_from': resume}
    if dry_run or not pending:
        report['status'] = 'preview' if dry_run else 'incomplete' if deferred else 'complete'
        return report
    return _inspect_queue(report, limit, timeout)


def _inspect_queue(report, limit, timeout):
    key = report['account']
    settings = config.Settings.load()
    folder = config.RUNS / uuid4().hex
    result_file = folder / 'result.json'
    cancellations = (folder / 'cancel',)
    context = {'kind': 'inspect-missing', 'account': key}
    report.update(run_id=folder.name, executor='running', context=context, status='incomplete')
    with ownership.device_lock(settings, account=key), retention.retention_scope(settings.data / 'debug'):
        config.write_json(folder / 'request.json', {'context': context, 'pending': report['pending']})
        config.write_json(result_file, report)
        try:
            for job in report['pending'][:limit]:
                check_cancel(cancellations)
                report['current'] = job['name']
                config.write_json(result_file, report)
                full = any(field.startswith('modules.') for field in job['fields'])
                result = inspect_operator(settings, job['name'], key, full=full, timeout=timeout,
                                          parent=folder, expected_id=job['id'], fields=job['fields'])
                facts = result['confirmed_facts']
                report['inspected'].append({'name': job['name'], 'run_id': result['run_id'],
                                            'confirmed_facts': facts, 'conflicts': result['conflicts']})
                remaining = [field for field in job['fields'] if value_at(facts, field) is None]
                if facts.get('skill_level', 7) < 7:
                    remaining = [field for field in remaining if not field.startswith('masteries.')]
                if remaining:
                    job['fields'] = remaining
                else:
                    report['pending'].remove(job)
                if result['executor'] == 'cancelled':
                    raise InterruptedError
                if result['executor'] != 'completed':
                    raise InterventionRequired(result.get('error') or 'operator_inspection_not_verified')
                report.pop('current')
                config.write_json(result_file, report)
            report['executor'] = 'completed'
            if not report['pending'] and not report['deferred']:
                report['status'] = 'complete'
        except InterruptedError:
            report.update(executor='cancelled', game_stopped=False)
        except Exception as error:
            report.update(executor='error', **task_error(error))
        finally:
            config.write_json(result_file, report)
    return report
