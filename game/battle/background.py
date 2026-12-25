"""Freeze approved battle inputs before handing the run to the Windows host."""
from ..config import write_json
from ..execution.cancellation import check_cancel
from ..execution.runner import validate_frame_interval
from ..managed import daemon
from .copilot import copilot_request
from .farming import fight, fight_parameters
from .manifest import OPT_IN_OPTIONS, STAGE_OPTIONS, validate_entry
from .navigation import read_route
from .preflight import prepare_chain


def schedule_fight(settings, stage, times, series, drops, timeout, from_current_stage):
    stage, _, _ = fight_parameters(stage, times, series, drops, from_current_stage, timeout)
    plan = {'kind': 'fight', 'stage': stage, 'times': times, 'series': series, 'drops': drops,
            'from_current_stage': from_current_stage}
    return daemon.start(settings, plan, timeout=timeout)


def _snapshot(code, document, options):
    options = dict(options)
    navigation = options.pop('navigation', None)
    if navigation and options.get('event'):
        raise ValueError('Choose an event-name navigator or an inspected route')
    return {'stage': code, 'document': document, 'options': options,
            'route': read_route(navigation) if navigation else None}


def schedule_stages(settings, source, options, *, stage=None, from_stage=None):
    timeout = options['timeout']
    if timeout <= 0:
        raise ValueError('timeout must be a positive integer')
    if stage is not None:
        validate_entry({'stage': stage, 'file': str(source)}, 1, options)
        validate_frame_interval(options['frame_interval'])
        task, _ = copilot_request(
            source, options['formation'],
            borrow_missing=options.get('borrow_missing', False),
            borrow_operator=options.get('borrow_operator'),
            account=options.get('account'),
            sandbox=options.get('sandbox', False),
            allow_avoid=options.get('allow_avoid', False),
        )
        plan = {'kind': 'advance-stage', **_snapshot(stage, task.document, options)}
    else:
        prepared = prepare_chain(settings, source, from_stage, options, collect_invalid=True)
        report = prepared.report()
        if not report['valid']:
            return {**report, 'next': 'review_preflight'}
        plan = {'kind': 'advance-chain', 'scope': prepared.scope,
                'entries': [_snapshot(row.code, row.document, row.options) for row in prepared.stages]}
    return daemon.start(settings, plan, timeout=timeout)


def _materialize(folder, number, saved):
    # The scheduler may start in a different directory after the user has edited the originals.
    options = {k: v for k, v in saved['options'].items() if k in STAGE_OPTIONS + OPT_IN_OPTIONS and k != 'navigation'}
    if saved['route'] is not None:
        path = folder / f'route-{number}.json'
        write_json(path, saved['route'])
        options['navigation'] = str(path)
    if saved['document'] is None:
        return {'stage': saved['stage'], 'type': 'story', **options}
    path = folder / f'copilot-{number}.json'
    write_json(path, saved['document'])
    return {'stage': saved['stage'], 'file': str(path), **options}


def run(settings, plan, timeout, folder):
    from .workflow import advance_chain, advance_stage
    check_cancel((folder / 'cancel',), preparing=True)
    if plan['kind'] == 'fight':
        return fight(settings, plan['stage'], plan['times'], plan['series'], plan['drops'], timeout,
                     from_current_stage=plan['from_current_stage'], folder=folder)
    if plan['kind'] == 'advance-stage':
        entry = _materialize(folder, 1, plan)
        return advance_stage(settings, entry.pop('stage'), entry.pop('file'), folder=folder, **entry)
    scope = plan['scope']
    # Keep the original suffix indices. Skipped files are neither read nor scheduled.
    rows = [{'stage': code} for code in scope.get('skipped_stages', [])]
    rows.extend(_materialize(folder, i, entry) for i, entry in enumerate(plan['entries'], 1))
    manifest = folder / 'manifest.json'
    write_json(manifest, rows)
    result = advance_chain(settings, manifest, from_stage=scope.get('from_stage'), folder=folder)
    if not result.get('run_id'):
        result.update(run_id=folder.name, executor='error', context={'kind': 'advance-chain'})
    return result
