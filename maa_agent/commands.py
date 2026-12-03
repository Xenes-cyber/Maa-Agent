"""High-level CLI commands, kept separate from the existing entry points."""
import json
import argparse
from pathlib import Path
from .config import Settings


def add_commands(sub):
    copilot = sub.add_parser('copilot', help='Search, fetch, lint and adapt editable community strategies')
    operations = copilot.add_subparsers(dest='operation', required=True)
    search = operations.add_parser('search')
    search.add_argument('stage')
    search.add_argument('--page', type=int, default=1)
    search.add_argument('--limit', type=int, default=20)
    search.add_argument('--activity')
    search.add_argument('--stage-id')
    search.add_argument('--account')
    search.add_argument('--owned-only', action='store_true')
    search.add_argument('--difficulty', choices=['standard', 'adverse'], default='standard')
    fetch = operations.add_parser('fetch')
    fetch.add_argument('id', type=int)
    fetch.add_argument('--output', type=Path)
    lint = operations.add_parser('lint')
    lint.add_argument('file', type=Path)
    adapt = operations.add_parser('adapt')
    adapt.add_argument('file', type=Path)
    adapt.add_argument('--output', required=True, type=Path)
    adapt.add_argument('--replace', action='append', default=[], metavar='OLD=NEW')
    adapt.add_argument('--actions', type=Path)
    adapt.add_argument('--difficulty', type=int)
    adapt.add_argument('--relax-requirements', action='store_true')
    adapt.add_argument('--note')
    for name in ('advance-stage', 'advance-chain'):
        parser = sub.add_parser(name, help='Verified practice-to-real workflow; zero medicine and stones')
        if name == 'advance-stage':
            parser.add_argument('stage')
            parser.add_argument('file', type=Path)
        else:
            parser.add_argument('manifest', type=Path)
        parser.add_argument('--practice-first', action=argparse.BooleanOptionalAction, default=True)
        parser.add_argument('--zero-ap', action='store_true', default=None, help='Require a verified zero-cost stage; otherwise detect each stage independently')
        parser.add_argument('--difficulty', choices=['standard', 'adverse'], default='standard')
        parser.add_argument('--formation', action=argparse.BooleanOptionalAction, default=True)
        parser.add_argument('--skip-story', action=argparse.BooleanOptionalAction, default=True)
        parser.add_argument('--timeout', type=int, default=2400)
        parser.add_argument('--activity')
        parser.add_argument('--stage-id')
        parser.add_argument('--reuse-practice-formation', action='store_true')
    resources = sub.add_parser('sync-resources', help='Copy an updated local MAA resource tree into the effective CLI resource directory')
    resources.add_argument('--from', dest='source', type=Path, required=True)
    sync = sub.add_parser('sync-account', help='Scan owned operators and depot through the installed MaaCore')
    sync.add_argument('--account', default='current')
    sync.add_argument('--refresh-catalog', action='store_true')
    sync.add_argument('--timeout', type=int, default=1800)
    raising = sub.add_parser('raise-operator', help='Execute an explicit native or identity-checked screen training plan')
    raising.add_argument('plan', type=Path)
    raising.add_argument('--account', default='current')
    raising.add_argument('--timeout', type=int, default=1800)
    farm = sub.add_parser('fight', aliases=['farm'], help='Native auto-deploy farming with zero medicine and stones')
    farm.add_argument('stage')
    farm.add_argument('--times', type=int, required=True)
    farm.add_argument('--series', type=int, default=0)
    farm.add_argument('--drops', action='append', default=[], metavar='ITEM_ID=COUNT')
    farm.add_argument('--timeout', type=int, default=7200)
    record = sub.add_parser('record-operator', help='Record explicitly inspected operator details in the local account')
    record.add_argument('name')
    record.add_argument('--facts', type=Path, required=True)
    record.add_argument('--evidence', type=Path, required=True)
    record.add_argument('--account', default='current')
    record.add_argument('--operator-id')
    gc = sub.add_parser('gc', help='Preview or trim screenshots and logs using independent budgets')
    gc.add_argument('--apply', action='store_true')
    gc.add_argument('--keep', type=int)
    gc.add_argument('--max-mb', type=int, help='Legacy alias for --log-mb')
    gc.add_argument('--screenshot-mb', type=int)
    gc.add_argument('--log-mb', type=int)
    gc.add_argument('--maa-debug-dir', type=Path)
    ui = sub.add_parser('ui', help='Shared-lock interaction in normalized game coordinates')
    ui.add_argument('action', choices=['shot', 'clickword', 'click', 'swipe', 'batch'])
    ui.add_argument('values', nargs='*')
    ui.add_argument('--full', action='store_true')


def dispatch(args):
    if args.command == 'copilot':
        from . import copilot
        if args.operation == 'search':
            result = copilot.search(Settings.load(), args.stage, args.page, args.limit,
                                    activity=args.activity, stage_id=args.stage_id,
                                    account=args.account, owned_only=args.owned_only, difficulty=args.difficulty)
        elif args.operation == 'fetch':
            result = copilot.fetch(args.id, args.output)
        elif args.operation == 'lint':
            result = copilot.lint(json.loads(args.file.read_text(encoding='utf-8-sig')))
        else:
            actions = json.loads(args.actions.read_text(encoding='utf-8-sig')) if args.actions else None
            result = copilot.adapt(args.file, args.output, args.replace, actions, args.difficulty,
                                   args.relax_requirements, args.note)
        return True, result
    if args.command in ('advance-stage', 'advance-chain'):
        from .workflow import advance_stage, advance_chain
        options = {key: getattr(args, key) for key in
                   ('practice_first', 'zero_ap', 'difficulty', 'formation', 'skip_story', 'timeout',
                    'activity', 'stage_id', 'reuse_practice_formation')}
        if args.command == 'advance-stage':
            result = advance_stage(Settings.load(), args.stage, args.file, **options)
        else:
            result = advance_chain(Settings.load(), args.manifest, **options)
        return True, result
    if args.command == 'sync-resources':
        from .resources import sync_resources
        return True, sync_resources(Settings.load(), args.source)
    if args.command == 'sync-account':
        from .account import sync_account
        return True, sync_account(Settings.load(), args.account, args.refresh_catalog, args.timeout)
    if args.command == 'raise-operator':
        from .training import train
        return True, train(Settings.load(), args.plan, args.account, args.timeout)
    if args.command in ('fight', 'farm'):
        from .farming import fight
        return True, fight(Settings.load(), args.stage, args.times, args.series, args.drops, args.timeout)
    if args.command == 'record-operator':
        from .account import record_operator
        return True, record_operator(args.name, args.facts, args.evidence, args.account, args.operator_id)
    if args.command == 'gc':
        from .storage import trim_cache
        debug = args.maa_debug_dir
        unavailable = None
        if debug is None:
            try:
                debug = Settings.load().data / 'debug'
            except (ValueError, OSError) as error:
                unavailable = str(error)
        result = trim_cache(args.keep, args.max_mb, args.apply, screenshot_mb=args.screenshot_mb,
                            log_mb=args.log_mb, maa_debug_dir=debug)
        if unavailable:
            result['maa_debug_status'] = {'status': 'unconfigured', 'detail': unavailable,
                                           'fix': 'Set the MAA configuration or pass --maa-debug-dir PATH'}
        return True, result
    if args.command == 'ui':
        from .vision import Vision
        from .runner import device_lock
        from .training import screen_action
        from .workflow import tap_text
        if args.action == 'batch':
            from .ui import batch
            if len(args.values) != 1:
                raise ValueError('Use ui batch FILE.json')
            return True, batch(Settings.load(), args.values[0])
        if args.action == 'shot':
            return True, Vision(Settings.load()).observe()
        with device_lock():
            vision = Vision(Settings.load())
            if args.action == 'clickword':
                if len(args.values) != 1:
                    raise ValueError('ui clickword requires one exact word')
                tap_text(vision, vision.observe(save=False), args.values[0])
            elif args.action in ('click', 'swipe'):
                values = [int(value) for value in args.values]
                from .ui import coordinate_action
                screen_action(vision, coordinate_action(args.action, values))
            return True, vision.observe()
    return False, None
