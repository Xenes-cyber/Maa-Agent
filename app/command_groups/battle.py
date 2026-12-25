"""CLI options and handlers for battle commands."""
import argparse
from pathlib import Path

from ..config import Settings, read_json


def _add_borrow_and_sandbox_options(parser):
    parser.add_argument('--borrow-operator', metavar='NAME',
                        help='Force native support selection for this strategy operator (implies --borrow-missing)')
    parser.add_argument('--account', metavar='KEY',
                        help='Local account roster to consult when preparing support requirements')
    parser.add_argument('--allow-avoid', action='store_true',
                        help='Override policy avoid_operators check for this explicit execution')
    parser.add_argument('--stall-timeout', type=float, default=None, metavar='SECONDS',
                        help='Stop as stalled when both kills and CopilotAction make no progress for SECONDS')
    parser.add_argument('--sandbox', action='store_true',
                        help='Prepare and evaluate EP 15/16/17 Sandbox Simulation (沙盘推演)')
    parser.add_argument('--sandbox-lv1', choices=['auto', 'left', 'right'], default='auto',
                        help='LV.1 assumption side when --sandbox prepares assumptions')
    parser.add_argument('--sandbox-lv2', choices=['auto', 'left', 'right'], default='auto',
                        help='LV.2 assumption side when --sandbox prepares assumptions')
    parser.add_argument('--sandbox-skip-scored', action=argparse.BooleanOptionalAction, default=True,
                        help='Skip combat when both LV.1 and LV.2 assumptions already show 已得分')


def _output_mode(parser):
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--full', action='store_true', help='Print the complete JSON record')
    mode.add_argument('--compact', action='store_false', dest='full', help='Print a bounded summary')
    parser.set_defaults(full=None)


def add_save_auto_deploy(sub):
    save = sub.add_parser('save-auto-deploy', allow_abbrev=False,
                          help='Confirm the visible proxy-save prompt or explicitly cancel it')
    save.add_argument('--cancel', action='store_true',
                      help='Dismiss the visible proxy-save prompt and keep the existing Auto Deploy team')


def add_strategies(sub):
    copilot = sub.add_parser('copilot', help='Search, fetch, lint and adapt editable community strategies')
    operations = copilot.add_subparsers(dest='operation', required=True)
    search = operations.add_parser('search')
    match = operations.add_parser('match', allow_abbrev=False, help='Rank account-specific squads and save separate strategies')
    for parser in (search, match):
        _output_mode(parser)
        parser.add_argument('stage')
        parser.add_argument('--page', type=int, default=1)
        parser.add_argument('--limit', type=int, default=20)
        parser.add_argument('--activity')
        parser.add_argument('--stage-id')
        parser.add_argument('--account', default='current' if parser is match else None)
        parser.add_argument('--difficulty', choices=['standard', 'adverse'], default='standard')
        parser.add_argument('--keyword', help='Full-text title/notes filter combined with the selected stage')
    search.add_argument('--owned-only', action='store_true')
    match.add_argument('--file', action='append', type=Path, help='Use local strategies instead of PRTS. Repeatable')
    match.add_argument('--game-data', type=Path)
    match.add_argument('--intel', type=Path)
    device = match.add_mutually_exclusive_group()
    device.add_argument('--practice', action='store_true', help='Practice only at a verified stage. Never enters a real battle')
    match.add_argument('--attempts', type=int, help='Total distinct practice attempts (1..3), only after verified failure')
    match.add_argument('--timeout', type=int, default=2400, help='Copilot timeout per practice attempt in seconds')
    match.add_argument('--skip-story', action='store_true', help='Skip story during an authorized practice attempt')
    device.add_argument('--inspect', action='store_true', help='Open unknown operator details, then recheck the same plans')
    match.add_argument('--inspect-limit', type=int, default=5, help='Maximum operators to inspect per match')
    match.add_argument('--top', type=int, default=3, help='Save up to 1..5 different candidate squads')
    match.add_argument('--output-dir', type=Path, help='Create a fresh subdirectory here for the report and copies')
    match.add_argument('--avoid', action='append', default=[], metavar='NAMES',
                       help='Comma-separated operators to exclude (merged with policy avoid_operators)')
    match.add_argument('--allow-borrow', action='store_true',
                       help='Also save 1-borrow candidate squads with recommended_borrow')
    match.add_argument('--pin-groups', action='store_true',
                       help='Flatten groups into fixed opers and rewrite action group targets in saved candidates')
    fetch = operations.add_parser('fetch')
    fetch.add_argument('id', type=int)
    fetch.add_argument('--output', type=Path)
    lint = operations.add_parser('lint')
    lint.add_argument('file', type=Path)
    lint.add_argument('--intel', type=Path, help='Local stage intelligence JSON for tile and range checks')
    lint.add_argument('--game-data', type=Path)
    lint.add_argument('--account', help='Compare requirements with a local account, without opening the game')
    strip = operations.add_parser('strip', help='Create a new local strategy with author training requirements removed')
    strip.add_argument('file', type=Path)
    strip.add_argument('--output', required=True, type=Path)
    strip.add_argument('--note')
    adapt = operations.add_parser('adapt')
    adapt.add_argument('file', type=Path)
    adapt.add_argument('--output', required=True, type=Path)
    adapt.add_argument('--replace', action='append', default=[], metavar='OLD=NEW[:SLOT]',
                       help='Replace an operator and reset old skill and requirements. Optionally choose skill 1..3')
    edits = adapt.add_mutually_exclusive_group()
    edits.add_argument('--actions', type=Path)
    edits.add_argument('--patch-action', action='append', default=[], metavar='N.FIELD=VALUE',
                       help='Edit a one-based action. Repeat for pre_delay, post_delay, costs, kills, location or direction')
    adapt.add_argument('--difficulty', type=int)
    requirements = adapt.add_mutually_exclusive_group()
    requirements.add_argument('--relax-requirements', action='store_true')
    requirements.add_argument('--keep-operator-settings', action='store_true',
                              help='Retain the previous skill and requirements when replacing an operator')
    adapt.add_argument('--note')
    for name in ('advance-stage', 'advance-chain'):
        parser = sub.add_parser(name, help='Verified practice-to-real workflow; zero medicine and stones')
        mode = parser.add_mutually_exclusive_group() if name == 'advance-chain' else parser
        _background_option(mode)
        if name == 'advance-stage':
            parser.add_argument('stage')
            parser.add_argument('file', type=Path)
        else:
            parser.add_argument('manifest', type=Path)
            parser.add_argument('--from', dest='from_stage', metavar='CODE', help='Start at this unique manifest stage, including it')
            mode.add_argument('--check-only', action='store_true',
                                help='Check all selected strategies and local maps without connecting to a device')
        parser.add_argument('--practice-first', action=argparse.BooleanOptionalAction, default=True)
        parser.add_argument('--zero-ap', action='store_true', default=None, help='Require a verified zero-cost stage; otherwise detect each stage independently')
        parser.add_argument('--difficulty', choices=['standard', 'adverse'], default='standard')
        parser.add_argument('--formation', action=argparse.BooleanOptionalAction, default=True)
        parser.add_argument('--borrow-missing', action='store_true', help='Explicitly permit native support selection for one missing operator')
        parser.add_argument('--save-auto-deploy', action='store_true', help='Explicitly approve the visible proxy-save confirmation')
        _add_borrow_and_sandbox_options(parser)
        parser.add_argument('--potion-max-expiry-days', type=int, default=None, metavar='DAYS',
                            help='Use only expiring sanity potions with <= DAYS remaining (Originite Prime stays 0)')
        parser.add_argument('--skip-story', action=argparse.BooleanOptionalAction, default=True)
        parser.add_argument('--timeout', type=int, default=2400)
        parser.add_argument('--activity')
        parser.add_argument('--stage-id')
        parser.add_argument('--reuse-practice-formation', action='store_true')
        parser.add_argument('--record-frames', dest='frame_interval', type=float, default=0, metavar='SECONDS')
        parser.add_argument('--navigation', type=Path, help='Inspected navigation route before opening the first stage')
        parser.add_argument('--startup', action='store_true', help='Finish and stop native StartUp before navigation')
        parser.add_argument('--event', help='Old activity name in the terminal score collection')


def add_navigation(sub):
    intel = sub.add_parser('intel', help='Local game tables and map/enemy/range facts')
    intel_ops = intel.add_subparsers(dest='operation', required=True)
    sync_intel = intel_ops.add_parser('sync')
    sync_intel.add_argument('--from', dest='source', type=Path)
    sync_intel.add_argument('--resume', action='store_true', help='Reuse verified downloads from the same source')
    sync_intel.add_argument('--game-data', type=Path)
    stage_intel = intel_ops.add_parser('stage')
    _output_mode(stage_intel)
    stage_intel.add_argument('stage')
    stage_intel.add_argument('--activity')
    stage_intel.add_argument('--stage-id')
    stage_intel.add_argument('--game-data', type=Path)
    stage_intel.add_argument('--refresh', action='store_true')
    navigation = sub.add_parser('navigate', help='Cross-chapter, difficulty-aware and inspected old-activity navigation')
    navigation.add_argument('stage', nargs='?', help='Target stage code such as 16-16 or H13-4')
    navigation.add_argument('--stage', dest='stage_flag', metavar='CODE', help='Target stage code (alias for positional stage)')
    navigation.add_argument('--difficulty', choices=['standard', 'adverse'],
                            help='Switch chapter environment / stage drawer to standard or adverse')
    navigation.add_argument('--route', type=Path)
    navigation.add_argument('--startup', action='store_true')
    navigation.add_argument('--event')


def _background_option(parser):
    parser.add_argument('--background', '--async', action='store_true',
                        help='Run under Windows Task Scheduler and return a run ID to poll or cancel')


def _positive_int(value):
    try:
        number = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError('expected a positive integer') from error
    if number <= 0:
        raise argparse.ArgumentTypeError('expected a positive integer')
    return number


def add_fight(sub):
    farm = sub.add_parser('fight', aliases=['farm'], help='Native auto-deploy farming with zero medicine and stones')
    _background_option(farm)
    farm.add_argument('stage')
    farm.add_argument('--times', type=int, required=True)
    farm.add_argument('--series', type=int, default=0)
    farm.add_argument('--drops', action='append', default=[], metavar='ITEM_ID=COUNT')
    farm.add_argument('--timeout', type=_positive_int, default=7200)
    farm.add_argument('--from-current-stage', action='store_true', help='Verify this stage-ready page and skip native stage navigation')
    sss = sub.add_parser('sss', help='Run a local Stationary Security Service strategy with MaaCore')
    sss.add_argument('file', type=Path, metavar='FILE')
    sss.add_argument('--loop-times', type=_positive_int, default=1, metavar='N', help='Number of runs (default: 1)')
    sss.add_argument('--timeout', type=_positive_int, default=3600, metavar='SECONDS',
                     help='Total MaaCore execution budget (default: 3600 seconds)')


def add_jobs(sub):
    stage = sub.add_parser('stage',help='Open a stage from its current chapter map')
    stage.add_argument('code')
    nav = sub.add_parser('annihilation')
    nav.add_argument('--expected-stage',required=True)
    run = sub.add_parser('run-copilot')
    run.add_argument('file')
    run.add_argument('--expected-stage',required=True)
    run.add_argument('--expected-kills', type=int,
                     help='Kill target for annihilation stages (battle_report); defaults to 400 only when evaluating the report')
    run.add_argument('--timeout',type=int,default=2400)
    run.add_argument('--sync', action='store_true', help='Keep execution in the foreground on short-lived terminals')
    run.add_argument('--formation', action=argparse.BooleanOptionalAction, default=True)
    run.add_argument('--from-formation', action='store_true', help='Caller has already confirmed the stage and entered its formation page')
    run.add_argument('--skip-story', action='store_true')
    run.add_argument('--borrow-missing', action='store_true', help='Explicitly allow support selection for one missing operator')
    run.add_argument('--save-auto-deploy', action='store_true', help='Explicitly approve proxy-save confirmation after the clear')
    _add_borrow_and_sandbox_options(run)
    run.add_argument('--activity')
    run.add_argument('--stage-id', dest='selected_stage_id')
    run.add_argument('--difficulty', choices=['standard', 'adverse'])
    run.add_argument('--record-frames', dest='frame_interval', type=float, default=0, metavar='SECONDS')
    resume = sub.add_parser('resume')
    resume.add_argument('--parent',required=True)
    resume.add_argument('--actions',required=True,type=Path)
    resume.add_argument('--timeout',type=int,default=1200)


def add_exit(sub):
    leave = sub.add_parser('exit-battle', help='Stop the executor, abandon combat, and close settlement')
    leave.add_argument('--run-id', help='Worker to cancel before interacting with the game')
    leave.add_argument('--expected-stage', help='Reopen and verify this stage after exiting')


def dispatch(args):
    if args.command == 'save-auto-deploy':
        from ..battle.workflow import save_auto_deploy
        from ..operations.policy import enforce_auto_deploy_save
        cancel = getattr(args, 'cancel', False)
        if not cancel:
            enforce_auto_deploy_save(True)
        return True, save_auto_deploy(Settings.load(), cancel=cancel)
    if args.command == 'sss':
        from ..battle.sss import run_sss
        return True, run_sss(Settings.load(), args.file, args.loop_times, args.timeout)
    if args.command == 'copilot':
        from ..battle import copilot
        if args.operation == 'search':
            result = copilot.search(None, args.stage, args.page, args.limit,
                                    activity=args.activity, stage_id=args.stage_id,
                                    account=args.account, owned_only=args.owned_only, difficulty=args.difficulty, keyword=args.keyword)
        elif args.operation == 'match':
            from ..battle.matching import match
            result = match(args.stage, args.account, files=args.file, directory=args.game_data, output=args.output_dir,
                           inspect=args.inspect, inspect_limit=args.inspect_limit, practice=args.practice,
                           attempts=args.attempts, timeout=args.timeout, skip_story=args.skip_story,
                           map_file=args.intel, top=args.top, page=args.page, limit=args.limit, keyword=args.keyword,
                           activity=args.activity, stage_id=args.stage_id, difficulty=args.difficulty,
                           avoid=args.avoid, allow_borrow=args.allow_borrow, pin_groups=args.pin_groups)
        elif args.operation == 'fetch':
            result = copilot.fetch(args.id, args.output)
        elif args.operation == 'lint':
            document = read_json(args.file)
            result = copilot.lint(document, intel=args.intel, game_data=args.game_data)
            if args.account is not None:
                result['account'] = copilot.check_account(document, args.account, args.game_data)
        elif args.operation == 'strip':
            result = copilot.strip(args.file, args.output, args.note)
        else:
            actions = read_json(args.actions) if args.actions else None
            result = copilot.adapt(args.file, args.output, args.replace, actions, args.difficulty,
                                   args.relax_requirements, args.note, patches=args.patch_action,
                                   keep_settings=args.keep_operator_settings)
        return True, result
    if args.command in ('advance-stage', 'advance-chain'):
        from ..battle.manifest import OPT_IN_OPTIONS, STAGE_OPTIONS
        from ..battle.workflow import advance_chain, advance_stage
        from ..execution.runner import validate_stall_timeout
        from ..operations.policy import enforce_auto_deploy_save, enforce_potion_expiry
        enforce_auto_deploy_save(bool(getattr(args, 'save_auto_deploy', False)))
        enforce_potion_expiry(getattr(args, 'potion_max_expiry_days', None))
        validate_stall_timeout(getattr(args, 'stall_timeout', None))
        options = {key: getattr(args, key) for key in STAGE_OPTIONS}
        options.update({key: True for key in OPT_IN_OPTIONS if getattr(args, key, False)})
        if args.background:
            from ..battle.background import schedule_stages
            source = args.file if args.command == 'advance-stage' else args.manifest
            return True, schedule_stages(Settings.load(), source, options, stage=getattr(args, 'stage', None),
                                         from_stage=getattr(args, 'from_stage', None))
        if args.command == 'advance-stage':
            result = advance_stage(Settings.load(), args.stage, args.file, **options)
        elif args.check_only:
            from ..battle.preflight import prepare_chain
            result = prepare_chain(None, args.manifest, args.from_stage, options, collect_invalid=True).report()
        else:
            result = advance_chain(Settings.load(), args.manifest, from_stage=args.from_stage, **options)
        return True, result
    if args.command == 'intel':
        from ..battle import intel
        return True, (intel.sync(args.source, args.game_data, resume=args.resume) if args.operation == 'sync' else
                      intel.stage(args.stage, activity=args.activity, stage_id=args.stage_id,
                                  directory=args.game_data, refresh=args.refresh))
    if args.command == 'navigate':
        from ..battle.navigation import navigate
        if args.stage and args.stage_flag and args.stage.strip().upper() != args.stage_flag.strip().upper():
            raise ValueError('Conflicting positional stage and --stage values')
        target_stage = args.stage_flag or args.stage
        if not target_stage or not target_stage.strip():
            raise ValueError('navigate requires STAGE or --stage CODE')
        nav_kwargs = {'difficulty': args.difficulty} if args.difficulty else {}
        return True, navigate(Settings.load(), target_stage.strip(), args.route, args.startup,
                              event=args.event, **nav_kwargs)
    if args.command in ('fight', 'farm'):
        from ..battle.farming import fight
        options = {'from_current_stage': True} if getattr(args, 'from_current_stage', False) else {}
        if args.background:
            from ..battle.background import schedule_fight
            return True, schedule_fight(Settings.load(), args.stage, args.times, args.series, args.drops,
                                        args.timeout, args.from_current_stage)
        return True, fight(Settings.load(), args.stage, args.times, args.series, args.drops, args.timeout, **options)
    return False, None
