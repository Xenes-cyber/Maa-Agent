"""CLI options and handlers for account commands."""
import json
from pathlib import Path

from ..config import Settings


def _approval(parser):
    options = parser.add_mutually_exclusive_group()
    options.add_argument('--dry-run', action='store_true', help='Preview costs and targets offline before approval')
    options.add_argument('--confirm', metavar='TOKEN', help='Use a short-lived preview token after user approval')


def add_daily(sub):
    daily = sub.add_parser('daily', help='Native daily harvest with home summaries and shared device ownership')
    _approval(daily)
    daily.add_argument('file', nargs='?', type=Path)
    daily.add_argument('--timeout', type=int, default=1800)
    daily.add_argument('--skip-infrast', action='store_true')
    daily.add_argument('--infrast-file', type=Path)
    daily.add_argument('--plan-index', type=int, help='Zero-based custom infrastructure shift index')


def add_guard(sub):
    guard = sub.add_parser('guard', help='Reconcile observed premium currency; halt inputs on an unexplained decrease')
    guard_ops = guard.add_subparsers(dest='operation', required=True)
    for operation in ('record', 'check'):
        child = guard_ops.add_parser(operation)
        child.add_argument('--account', default='current')
        child.add_argument('--from-depot', type=Path)
        child.add_argument('--home-observation', type=Path, help='Saved current home JSON with precise currency observations')
        if operation == 'check':
            child.add_argument('--allow-originite', type=int, default=0)
            child.add_argument('--allow-orundum', type=int, default=0)
    guard_ops.add_parser('status').add_argument('--account', help='Inspect the verified binding and global stop')
    acknowledgement = guard_ops.add_parser('acknowledge')
    acknowledgement.add_argument('--reason', required=True)
    acknowledgement.add_argument('--account', help='Required for a verified account stop')


def add_verify_uid(sub):
    verify = sub.add_parser('verify-uid', help='Check the home UID against a local binding without sending input')
    verify.add_argument('--account', metavar='KEY', default='current')
    verify.add_argument('--uid-roi', metavar='X,Y,W,H', help='Home UID region as X,Y,W,H or [X,Y,W,H]')


def add_training(sub):
    sync = sub.add_parser('sync-account', help='Scan owned operators and depot through the installed MaaCore')
    sync.add_argument('--account', default='current')
    sync.add_argument('--refresh-catalog', action='store_true')
    sync.add_argument('--timeout', type=int, default=1800)
    estimate = sub.add_parser('plan-training', help='Calculate inventory and crafting needs from saved data offline')
    estimate.add_argument('plan', type=Path)
    estimate.add_argument('--account', default='current')
    estimate.add_argument('--game-data', type=Path)
    raising = sub.add_parser('raise-operator', help='Execute an explicit native or identity-checked screen training plan')
    _approval(raising)
    raising.add_argument('plan', type=Path)
    raising.add_argument('--account', default='current')
    raising.add_argument('--timeout', type=int, default=1800)
    level = sub.add_parser('level-operator', help='Select an exact operator and verify max or numeric level before spending')
    _approval(level)
    level.add_argument('name')
    level.add_argument('--to', required=True, dest='target')
    level.add_argument('--account', default='current')
    level.add_argument('--role')
    level.add_argument('--from-current', action='store_true', help='Verify the currently open operator rather than navigating the list')
    level.add_argument('--timeout', type=int, default=600)


def add_record_operator(sub):
    batch = sub.add_parser('inspect-missing', help='Inspect missing roster facts or preview the work offline')
    mode = batch.add_mutually_exclusive_group()
    mode.add_argument('--full', action='store_true', help='List every operator and field')
    mode.add_argument('--compact', action='store_false', dest='full', help='Bound large queues')
    batch.set_defaults(full=None)
    batch.add_argument('--account', default='current')
    batch.add_argument('--plan', action='append', type=Path, help='Only unknown requirements from these local strategies')
    batch.add_argument('--scope', choices=['all', 'incremental'], help='Inspect all missing details or also refresh stale ones')
    batch.add_argument('--max-age-days', type=int, default=30, help='Refresh older dated observations in incremental mode')
    batch.add_argument('--resume', metavar='RUN_ID', help='Continue pending fields from the same account')
    batch.add_argument('--limit', type=int, help='Inspect at most this many operators')
    batch.add_argument('--timeout', type=int, default=180, help='Native selection timeout per operator')
    batch.add_argument('--game-data', type=Path)
    batch.add_argument('--dry-run', action='store_true', help='Show the inspection queue without connecting a device')
    inspect = sub.add_parser('inspect-operator', help='Confirm training details from two matching operator screens')
    inspect.add_argument('name')
    inspect.add_argument('--account', default='current')
    inspect.add_argument('--role', help='Role for native operator selection')
    inspect.add_argument('--from-current', action='store_true', help='Verify the open operator instead of navigating')
    inspect.add_argument('--full', action='store_true',
                         help='Also open the verified module panel, read visible cards and return')
    inspect.add_argument('--timeout', type=int, default=180, help='Native operator selection timeout in seconds')
    record = sub.add_parser('record-operator', help='Record explicitly inspected operator details in the local account')
    record.add_argument('name')
    facts = record.add_mutually_exclusive_group(required=True)
    facts.add_argument('--facts', type=Path)
    facts.add_argument('--facts-json', help='Inline JSON object, or - for UTF-8 stdin')
    record.add_argument('--evidence', type=Path, required=True)
    record.add_argument('--account', default='current')
    record.add_argument('--operator-id')


def dispatch(args):
    if args.command == 'daily':
        from ..accounts.daily import daily
        options = {key: getattr(args, key) for key in ('skip_infrast', 'infrast_file', 'plan_index') if getattr(args, key, None)}
        if getattr(args, 'plan_index', None) == 0:
            options['plan_index'] = 0
        return True, daily(None, args.file, args.timeout, dry_run=args.dry_run, confirm=args.confirm, **options)
    if args.command == 'guard':
        from ..accounts import guard
        if args.operation == 'record':
            return True, guard.record(args.account, args.from_depot, args.home_observation)
        if args.operation == 'check':
            return True, guard.check(args.account, args.from_depot, args.allow_originite, args.allow_orundum, args.home_observation)
        return True, guard.status(args.account) if args.operation == 'status' else guard.acknowledge(args.reason, args.account)
    if args.command == 'verify-uid':
        from ..accounts.identity import parse_uid_roi, verify_account_uid
        roi = parse_uid_roi(args.uid_roi) if args.uid_roi is not None else None
        return True, verify_account_uid(Settings.load(), args.account, roi=roi)
    if args.command == 'sync-account':
        from ..accounts.account import sync_account
        return True, sync_account(Settings.load(), args.account, args.refresh_catalog, args.timeout)
    if args.command == 'raise-operator':
        from ..accounts.spending import review
        from ..accounts.training import read_plans, train_plans
        plans, batch = read_plans(args.plan)
        preview = review(args.command, plans, args.account, batch=batch,
                         dry_run=args.dry_run, confirm=args.confirm)
        if preview is not None:
            return True, preview
        return True, train_plans(None, plans, batch, args.account, args.timeout)
    if args.command == 'plan-training':
        from ..accounts.planning import plan_training
        return True, plan_training(args.plan, args.account, args.game_data)
    if args.command == 'level-operator':
        from ..accounts.leveling import level_operator, target_level
        from ..accounts.spending import review
        if not args.name.strip():
            raise ValueError('An exact operator name is required')
        target = target_level(args.target)
        change = {'operator': args.name, 'level': target}
        if args.role:
            change['native'] = {'role': args.role}
        preview = review(args.command, [change], args.account, from_current=args.from_current,
                         dry_run=args.dry_run, confirm=args.confirm)
        if preview is not None:
            return True, preview
        return True, level_operator(Settings.load(), args.name, target, args.account, args.role, args.from_current, args.timeout)
    if args.command == 'inspect-missing':
        from ..accounts.inspection_batch import inspect_missing
        return True, inspect_missing(args.account, plans=args.plan, directory=args.game_data, dry_run=args.dry_run,
                                     scope=args.scope, days=args.max_age_days, limit=args.limit,
                                     resume=args.resume, timeout=args.timeout)
    if args.command == 'inspect-operator':
        from ..accounts.inspection import inspect_operator
        return True, inspect_operator(Settings.load(), args.name, args.account, role=args.role,
                                      from_current=args.from_current, full=args.full, timeout=args.timeout)
    if args.command == 'record-operator':
        from ..accounts.account import record_operator
        facts = args.facts
        if getattr(args, 'facts_json', None) is not None:
            text = args.facts_json
            if text == '-':
                import sys
                if sys.stdin is None:
                    raise ValueError('--facts-json - requires a readable stdin stream')
                if reconfigure := getattr(sys.stdin, 'reconfigure', None):
                    reconfigure(encoding='utf-8')
                text = sys.stdin.read()
            facts = json.loads(text.lstrip('\ufeff'))
            if not isinstance(facts, dict):
                raise ValueError('--facts-json requires a JSON object')
        return True, record_operator(args.name, facts, args.evidence, args.account, args.operator_id)
    return False, None
