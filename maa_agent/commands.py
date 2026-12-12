"""High-level CLI commands, kept separate from the existing entry points."""
import json
import argparse
from pathlib import Path
from .config import Settings


def add_commands(sub):
    runs = sub.add_parser('runs', help='Discover current and recent task IDs from local records')
    runs.add_argument('operation', nargs='?', choices=['list', 'archive'], default='list')
    runs.add_argument('run_id', nargs='?')
    runs.add_argument('--reason')
    runs.add_argument('--kind')
    runs.add_argument('--active', action='store_true')
    runs.add_argument('--limit', type=int, default=20)
    daily = sub.add_parser('daily', help='Native daily harvest with home summaries and shared device ownership')
    daily.add_argument('file', nargs='?', type=Path)
    daily.add_argument('--timeout', type=int, default=1800)
    daily.add_argument('--skip-infrast', action='store_true')
    daily.add_argument('--infrast-file', type=Path)
    daily.add_argument('--plan-index', type=int, help='Zero-based custom infrastructure shift index')
    sub.add_parser('save-auto-deploy', help='Explicitly confirm the currently visible proxy-save prompt')
    rogue = sub.add_parser('roguelike', help='Native roguelike with safe resume and settlement-boundary stopping')
    rogue.add_argument('file', nargs='?', type=Path)
    rogue.add_argument('--theme', default='JieGarden')
    rogue.add_argument('--mode', type=int, choices=[0, 6, 7], help='Override the native mode; task-file options otherwise stay intact')
    rogue.add_argument('--times', type=int)
    rogue.add_argument('--resume', action='store_true')
    rogue.add_argument('--startup', action='store_true')
    stopping = rogue.add_mutually_exclusive_group()
    stopping.add_argument('--stop-after-current', action='store_true')
    stopping.add_argument('--stop-after-battle', action='store_true')
    rogue.add_argument('--run-id', help='Arm an already-running managed task to stop at its next settlement')
    rogue.add_argument('--timeout', type=int, default=86400,
                       help='Total task budget in seconds (default: 86400); use 3000 for a single full exploration')
    rogue.add_argument('--boss-override', type=Path)
    rogue.add_argument('--experimental-boss', action='store_true')
    ra = sub.add_parser('reclamation', help='Managed RelaunchAnchor RA-1 construction and settlement')
    ra.add_argument('file', type=Path)
    ra.add_argument('--times', type=int, help='Finish N new rounds; omit to run until cancellation or timeout')
    ra.add_argument('--timeout', type=int, default=86400, help='Total task budget in seconds')
    daemon = sub.add_parser('daemon', help='Windows Task Scheduler host for Roguelike and Reclamation RA-1')
    daemon_ops = daemon.add_subparsers(dest='operation', required=True)
    daemon_start = daemon_ops.add_parser('start')
    daemon_start.add_argument('file', type=Path)
    daemon_start.add_argument('--mode', type=int, choices=[0, 6, 7])
    daemon_start.add_argument('--resume', action='store_true')
    daemon_start.add_argument('--startup', action='store_true')
    start_stopping = daemon_start.add_mutually_exclusive_group()
    start_stopping.add_argument('--stop-after-current', action='store_true')
    start_stopping.add_argument('--stop-after-battle', action='store_true')
    daemon_start.add_argument('--timeout', type=int, default=604800)
    daemon_start.add_argument('--boss-override', type=Path)
    daemon_start.add_argument('--experimental-boss', action='store_true')
    daemon_start.add_argument('--times', type=int)
    recovery = sub.add_parser('recover', help='Handle verified daily-sync/announcement pages after the controller stops')
    recovery.add_argument('--goal', choices=['resume', 'home', 'settlement'], default='resume')
    recovery.add_argument('--theme')
    recovery.add_argument('--timeout', type=int, default=40, help='Recovery budget in seconds (default: 40)')
    recovery.add_argument('--from-run', help='Use a retained completed exploration boundary after a daily sync')
    boss = sub.add_parser('boss-override', help='Prepare a disabled single-exploration boss candidate from current run facts')
    boss.add_argument('operation', choices=['prepare'])
    boss.add_argument('roster', type=Path)
    boss.add_argument('--output', type=Path, required=True)
    boss.add_argument('--game-data', type=Path)
    for name in ('stop', 'status'):
        child = daemon_ops.add_parser(name)
        child.add_argument('run_id')
        if name == 'stop':
            stop_boundary = child.add_mutually_exclusive_group()
            stop_boundary.add_argument('--after-current', action='store_true')
            stop_boundary.add_argument('--after-battle', action='store_true')
            child.add_argument('--timeout', type=int, default=30)
    daemon_list = daemon_ops.add_parser('list', help='List saved managed task IDs without scheduler changes')
    daemon_list.add_argument('--active', action='store_true')
    daemon_list.add_argument('--limit', type=int, default=20)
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
    search.add_argument('--keyword', help='Full-text title/notes filter combined with the selected stage')
    fetch = operations.add_parser('fetch')
    fetch.add_argument('id', type=int)
    fetch.add_argument('--output', type=Path)
    lint = operations.add_parser('lint')
    lint.add_argument('file', type=Path)
    lint.add_argument('--intel', type=Path, help='Local stage intelligence JSON for tile and range checks')
    lint.add_argument('--game-data', type=Path)
    strip = operations.add_parser('strip', help='Create a new local strategy with author training requirements removed')
    strip.add_argument('file', type=Path)
    strip.add_argument('--output', required=True, type=Path)
    strip.add_argument('--note')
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
            parser.add_argument('--from', dest='from_stage', metavar='CODE', help='Start at this unique manifest stage, including it')
        parser.add_argument('--practice-first', action=argparse.BooleanOptionalAction, default=True)
        parser.add_argument('--zero-ap', action='store_true', default=None, help='Require a verified zero-cost stage; otherwise detect each stage independently')
        parser.add_argument('--difficulty', choices=['standard', 'adverse'], default='standard')
        parser.add_argument('--formation', action=argparse.BooleanOptionalAction, default=True)
        parser.add_argument('--borrow-missing', action='store_true', help='Explicitly permit native support selection for one missing operator')
        parser.add_argument('--save-auto-deploy', action='store_true', help='Explicitly approve the visible proxy-save confirmation')
        parser.add_argument('--skip-story', action=argparse.BooleanOptionalAction, default=True)
        parser.add_argument('--timeout', type=int, default=2400)
        parser.add_argument('--activity')
        parser.add_argument('--stage-id')
        parser.add_argument('--reuse-practice-formation', action='store_true')
        parser.add_argument('--record-frames', dest='frame_interval', type=float, default=0, metavar='SECONDS')
        parser.add_argument('--navigation', type=Path, help='Inspected navigation route before opening the first stage')
        parser.add_argument('--startup', action='store_true', help='Finish and stop native StartUp before navigation')
        parser.add_argument('--event', help='Old activity name in the terminal score collection')
    why = sub.add_parser('why', help='Read local run/MAA logs as structured facts; device access stays off')
    why.add_argument('run_id', nargs='?')
    why.add_argument('--log-dir', type=Path)
    why.add_argument('--since')
    why.add_argument('--until')
    why.add_argument('--limit', type=int, default=100)
    frames = sub.add_parser('review-battle-frames', help='Select saved battle frames for multimodal review')
    frames.add_argument('run_id')
    frames.add_argument('--since', type=float, default=0)
    frames.add_argument('--until', type=float)
    frames.add_argument('--limit', type=int, default=12)
    intel = sub.add_parser('intel', help='Local game tables and map/enemy/range facts')
    intel_ops = intel.add_subparsers(dest='operation', required=True)
    sync_intel = intel_ops.add_parser('sync')
    sync_intel.add_argument('--from', dest='source', type=Path)
    sync_intel.add_argument('--game-data', type=Path)
    stage_intel = intel_ops.add_parser('stage')
    stage_intel.add_argument('stage')
    stage_intel.add_argument('--activity')
    stage_intel.add_argument('--stage-id')
    stage_intel.add_argument('--game-data', type=Path)
    stage_intel.add_argument('--refresh', action='store_true')
    navigation = sub.add_parser('navigate', help='Separate startup and inspected old-activity navigation from Copilot')
    navigation.add_argument('stage')
    navigation.add_argument('--route', type=Path)
    navigation.add_argument('--startup', action='store_true')
    navigation.add_argument('--event')
    policy = sub.add_parser('policy', help='Export optional Claude/Codex command approval templates')
    policy.add_argument('operation', choices=['export'])
    policy.add_argument('--output', required=True, type=Path)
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
    guard_ops.add_parser('status')
    acknowledgement = guard_ops.add_parser('acknowledge')
    acknowledgement.add_argument('--reason', required=True)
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
    level = sub.add_parser('level-operator', help='Select an exact operator and verify max or numeric level before spending')
    level.add_argument('name')
    level.add_argument('--to', required=True, dest='target')
    level.add_argument('--account', default='current')
    level.add_argument('--role')
    level.add_argument('--from-current', action='store_true', help='Verify the currently open operator rather than navigating the list')
    level.add_argument('--timeout', type=int, default=600)
    farm = sub.add_parser('fight', aliases=['farm'], help='Native auto-deploy farming with zero medicine and stones')
    farm.add_argument('stage')
    farm.add_argument('--times', type=int, required=True)
    farm.add_argument('--series', type=int, default=0)
    farm.add_argument('--drops', action='append', default=[], metavar='ITEM_ID=COUNT')
    farm.add_argument('--timeout', type=int, default=7200)
    farm.add_argument('--from-current-stage', action='store_true', help='Verify this stage-ready page and skip native stage navigation')
    record = sub.add_parser('record-operator', help='Record explicitly inspected operator details in the local account')
    record.add_argument('name')
    facts = record.add_mutually_exclusive_group(required=True)
    facts.add_argument('--facts', type=Path)
    facts.add_argument('--facts-json', help='Inline JSON object, or - for UTF-8 stdin')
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
    ui.add_argument('action', choices=['shot', 'clickword', 'click', 'swipe', 'batch', 'session'])
    ui.add_argument('values', nargs='*')
    ui.add_argument('--timeout', type=int, default=60, help='Single-shot SDK worker budget in seconds; batch/session keep their own lifecycle')
    ui.add_argument('--wait', type=float, default=0, help='Post-input wait in seconds')
    ui.add_argument('--stop-on-error', action='store_true', help='Close a JSONL session after its first request error')
    ui.add_argument('--fast-clicks', action='store_true', help='Same-page coordinate group: observe and validate once before and once after')
    output = ui.add_mutually_exclusive_group()
    output.add_argument('--full', action='store_true')
    output.add_argument('--compact', action='store_true', help='Keep full OCR only for the final batch observation')


def dispatch(args):
    if args.command == 'save-auto-deploy':
        from .workflow import save_auto_deploy
        return True, save_auto_deploy(Settings.load())
    if args.command == 'daily':
        from .daily import daily
        options = {key: getattr(args, key) for key in ('skip_infrast', 'infrast_file', 'plan_index') if getattr(args, key, None)}
        if getattr(args, 'plan_index', None) == 0:
            options['plan_index'] = 0
        return True, daily(Settings.load(), args.file, args.timeout, **options)
    if args.command == 'runs':
        from .runs import list_runs, archive_run
        if args.operation == 'archive':
            if not args.run_id:
                raise ValueError('Use runs archive RUN_ID')
            return True, archive_run(args.run_id, args.reason)
        if args.run_id:
            raise ValueError('runs list uses filters; use runs archive RUN_ID for a record change')
        return True, list_runs(args.kind, args.active, args.limit)
    if args.command == 'roguelike':
        from .roguelike import task_plan, run, stop_after_current, stop_after_battle
        if args.run_id:
            if not args.stop_after_current and not getattr(args, 'stop_after_battle', False):
                raise ValueError('--run-id requires --stop-after-current or --stop-after-battle')
            return True, stop_after_battle(args.run_id) if getattr(args, 'stop_after_battle', False) else stop_after_current(args.run_id)
        options = {'mode': args.mode} if getattr(args, 'mode', None) is not None else {}
        plan = task_plan(args.file, args.theme, args.times, args.startup, args.resume, **options)
        if args.boss_override:
            from .boss_override import selected_overlay
            plan['boss_override'] = str(selected_overlay(args.boss_override, plan, args.experimental_boss))
        stopping = {'stop_battle': True} if getattr(args, 'stop_after_battle', False) else {}
        return True, run(Settings.load(), plan, args.stop_after_current, args.timeout, **stopping)
    if args.command == 'reclamation':
        from . import reclamation
        plan = reclamation.task_plan(json.loads(args.file.read_text(encoding='utf-8-sig')), args.times)
        return True, reclamation.run(Settings.load(), plan, args.timeout)
    if args.command == 'daemon':
        from . import daemon
        if args.operation == 'list':
            from .runs import list_runs
            return True, list_runs(active=args.active, limit=args.limit, managed=True)
        if args.operation == 'start':
            document = json.loads(args.file.read_text(encoding='utf-8-sig'))
            if not isinstance(document, dict) or not isinstance(document.get('tasks'), list):
                raise ValueError('Use a task file containing a tasks array')
            if any(isinstance(t, dict) and t.get('type') == 'Reclamation' for t in document['tasks']):
                from . import reclamation
                if (args.mode is not None or args.startup or args.resume or args.stop_after_current
                        or args.stop_after_battle or args.boss_override or args.experimental_boss):
                    raise ValueError('Reclamation uses the RA-1 task file, --times and --timeout')
                plan = reclamation.task_plan(document, args.times)
                return True, daemon.start(Settings.load(), plan, timeout=args.timeout)
            from .roguelike import task_plan
            options = {'mode': args.mode} if getattr(args, 'mode', None) is not None else {}
            plan = task_plan(document, times=args.times, startup=args.startup, resume=args.resume, **options)
            if args.boss_override:
                from .boss_override import selected_overlay
                plan['boss_override'] = str(selected_overlay(args.boss_override, plan, args.experimental_boss))
            stopping = {'stop_battle': True} if getattr(args, 'stop_after_battle', False) else {}
            return True, daemon.start(Settings.load(), plan, args.stop_after_current, args.timeout, **stopping)
        stopping = {'after_battle': True} if getattr(args, 'after_battle', False) else {}
        return True, daemon.status(args.run_id) if args.operation == 'status' else daemon.stop(args.run_id, args.after_current, args.timeout, **stopping)
    if args.command == 'recover':
        from .recovery import recover, finished_context
        if args.timeout <= 0:
            raise ValueError('Recovery timeout requires positive seconds')
        options = {'timeout': args.timeout}
        theme = args.theme or 'JieGarden'
        if getattr(args, 'from_run', None):
            retained_theme = finished_context(args.from_run)
            if args.theme and retained_theme != args.theme:
                raise ValueError('Settlement context must match the selected theme')
            theme, options['finished_exploration'] = retained_theme, True
        return True, recover(Settings.load(), args.goal, theme, **options)
    if args.command == 'boss-override':
        from .boss_override import prepare
        return True, prepare(Settings.load(), args.roster, args.output, args.game_data)
    if args.command == 'copilot':
        from . import copilot
        if args.operation == 'search':
            result = copilot.search(Settings.load(), args.stage, args.page, args.limit,
                                    activity=args.activity, stage_id=args.stage_id,
                                    account=args.account, owned_only=args.owned_only, difficulty=args.difficulty, keyword=args.keyword)
        elif args.operation == 'fetch':
            result = copilot.fetch(args.id, args.output)
        elif args.operation == 'lint':
            document = json.loads(args.file.read_text(encoding='utf-8-sig'))
            result = copilot.lint(document, intel=args.intel, game_data=args.game_data)
        elif args.operation == 'strip':
            result = copilot.strip(args.file, args.output, args.note)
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
        options.update({key: getattr(args, key) for key in ('frame_interval', 'navigation', 'startup', 'event')})
        options.update({key: True for key in ('borrow_missing', 'save_auto_deploy') if getattr(args, key, False)})
        if args.command == 'advance-stage':
            result = advance_stage(Settings.load(), args.stage, args.file, **options)
        else:
            result = advance_chain(Settings.load(), args.manifest, from_stage=args.from_stage, **options)
        return True, result
    if args.command == 'why':
        from .diagnostics import explain
        return True, explain(args.run_id, args.log_dir, args.since, args.until, args.limit)
    if args.command == 'review-battle-frames':
        from .diagnostics import review_frames
        return True, review_frames(args.run_id, args.since, args.until, args.limit)
    if args.command == 'intel':
        from . import intel
        return True, (intel.sync(args.source, args.game_data) if args.operation == 'sync' else
                      intel.stage(args.stage, activity=args.activity, stage_id=args.stage_id,
                                  directory=args.game_data, refresh=args.refresh))
    if args.command == 'navigate':
        from .navigation import navigate
        return True, navigate(Settings.load(), args.stage, args.route, args.startup, event=args.event)
    if args.command == 'policy':
        from .policy import export
        return True, export(args.output)
    if args.command == 'guard':
        from . import guard
        if args.operation == 'record':
            return True, guard.record(args.account, args.from_depot, args.home_observation)
        if args.operation == 'check':
            return True, guard.check(args.account, args.from_depot, args.allow_originite, args.allow_orundum, args.home_observation)
        return True, guard.status() if args.operation == 'status' else guard.acknowledge(args.reason)
    if args.command == 'sync-resources':
        from .resources import sync_resources
        return True, sync_resources(Settings.load(), args.source)
    if args.command == 'sync-account':
        from .account import sync_account
        return True, sync_account(Settings.load(), args.account, args.refresh_catalog, args.timeout)
    if args.command == 'raise-operator':
        from .training import train
        return True, train(Settings.load(), args.plan, args.account, args.timeout)
    if args.command == 'level-operator':
        from .leveling import level_operator
        return True, level_operator(Settings.load(), args.name, args.target, args.account, args.role, args.from_current, args.timeout)
    if args.command in ('fight', 'farm'):
        from .farming import fight
        options = {'from_current_stage': True} if getattr(args, 'from_current_stage', False) else {}
        return True, fight(Settings.load(), args.stage, args.times, args.series, args.drops, args.timeout, **options)
    if args.command == 'record-operator':
        from .account import record_operator
        facts = args.facts
        if getattr(args, 'facts_json', None) is not None:
            text = args.facts_json
            if text == '-':
                import sys
                if sys.stdin is None:
                    raise ValueError('--facts-json - requires a readable stdin stream')
                if hasattr(sys.stdin, 'reconfigure'):
                    sys.stdin.reconfigure(encoding='utf-8')
                text = sys.stdin.read()
            facts = json.loads(text.lstrip('\ufeff'))
            if not isinstance(facts, dict):
                raise ValueError('--facts-json requires a JSON object')
        return True, record_operator(args.name, facts, args.evidence, args.account, args.operator_id)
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
        from .ui_session import wait_seconds
        delay = wait_seconds(getattr(args, 'wait', 0))
        if getattr(args, 'fast_clicks', False) and args.action != 'batch':
            raise ValueError('--fast-clicks is an explicit ui batch mode')
        if args.action == 'session':
            from .ui_session import session
            return True, session(Settings.load(), stop_on_error=args.stop_on_error)
        if args.action == 'batch':
            from .ui import batch
            if len(args.values) != 1:
                raise ValueError('Use ui batch FILE.json')
            options = {'fast_clicks': True} if getattr(args, 'fast_clicks', False) else {}
            return True, batch(Settings.load(), args.values[0], **options)
        from .ui_worker import single
        return True, single(Settings.load(), args.action, args.values, delay, args.timeout)
    return False, None
