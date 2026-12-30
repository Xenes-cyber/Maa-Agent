"""CLI options and handlers for operations commands."""
from pathlib import Path

from ..config import CLIENT_TYPES, Settings


def add_runs(sub):
    runs = sub.add_parser('runs', help='Discover current and recent task IDs from local records')
    runs.add_argument('operation', nargs='?', choices=['list', 'archive'], default='list')
    runs.add_argument('run_id', nargs='?')
    runs.add_argument('--reason')
    runs.add_argument('--kind')
    runs.add_argument('--active', action='store_true', help='Active records, excluding confirmed dead owners')
    owner = runs.add_mutually_exclusive_group()
    owner.add_argument('--include-stale', action='store_true', help='Keep stale entries in --active results')
    owner.add_argument('--alive-only', action='store_true',
                      help='Show only runs with a confirmed live owner (matching PID and creation time)')
    runs.add_argument('--limit', type=int, default=20)


def add_diagnostics(sub):
    why = sub.add_parser('why', help='Read local run/MAA logs as structured facts; device access stays off')
    why.add_argument('run_id', nargs='?')
    why.add_argument('--log-dir', type=Path)
    why.add_argument('--since')
    why.add_argument('--until')
    why.add_argument('--limit', type=int, default=100)
    support = sub.add_parser('support-bundle', help='Save sanitized doctor and why summaries to a local ZIP')
    support.add_argument('run_id')
    support.add_argument('--output', type=Path, help='Fresh ZIP path. Defaults to the runtime directory')
    frames = sub.add_parser('review-battle-frames', help='Select saved battle frames for multimodal review')
    frames.add_argument('run_id')
    frames.add_argument('--since', type=float, default=0)
    frames.add_argument('--until', type=float)
    frames.add_argument('--limit', type=int, default=12)
    frames.add_argument('--phase', choices=['practice', 'real', 'root'], help='Select one independent execution')
    frames.add_argument('--time-base', choices=['executor', 'battle', 'leak'], default='executor',
                        help='Use executor, first observed battle, or first confirmed life drop as zero')
    frames.add_argument('--battle-start', type=float, help='Verified battle start in executor seconds, for this query only')
    frames.add_argument('--leak-at', type=float, help='Verified leak in executor seconds, for this query only')


def add_policy(sub):
    install = sub.add_parser('install-skills', help='Copy the five bundled guides to a client skill directory')
    target = install.add_mutually_exclusive_group(required=True)
    target.add_argument('--client', choices=('codex', 'claude'))
    target.add_argument('--target', type=Path)
    install.add_argument('--update', action='store_true', help='Refresh bundled files and keep extra local files')
    policy = sub.add_parser('policy', help='Manage player hard-constraint policy or export harness approval templates')
    policy.add_argument('operation', nargs='?', choices=['show', 'set', 'check', 'export'], default='show')
    policy.add_argument('--output', type=Path, help='Fresh directory for policy export')
    policy.add_argument('--file', type=Path, help='Optional strategy JSON file for policy check')
    policy.add_argument('--auto-deploy-save', choices=['prompt', 'deny', 'allow'],
                        help='Set Auto Deploy overwrite confirmation behavior')
    policy.add_argument('--max-potion-expiry-days', type=int,
                        help='Maximum allowed expiring sanity potion days (0 disables all potions)')
    policy.add_argument('--avoid', action='append', default=[], metavar='NAMES',
                        help='Comma-separated operator names to avoid by default')
    policy.add_argument('--clear-avoid', action='store_true', help='Clear existing avoid_operators before applying --avoid')
    policy.add_argument('--sanity-reminder', type=int, metavar='SANITY',
                        help='Attach a training/farming reminder when observed sanity >= SANITY (0 disables)')
    policy.add_argument('--high-pressure-min-elite', type=int, choices=[0, 1, 2])
    policy.add_argument('--high-pressure-min-level', type=int)


def add_resources(sub):
    resources = sub.add_parser('sync-resources', help='Copy an updated local MAA resource tree into the effective CLI resource directory')
    resources.add_argument('--from', dest='source', type=Path, required=True)


def add_gc(sub):
    gc = sub.add_parser('gc', help='Preview or trim screenshots and logs using independent budgets')
    gc.add_argument('--apply', action='store_true')
    gc.add_argument('--keep', type=int)
    gc.add_argument('--max-mb', type=int, help='Legacy alias for --log-mb')
    gc.add_argument('--screenshot-mb', type=int)
    gc.add_argument('--log-mb', type=int)
    gc.add_argument('--maa-debug-dir', type=Path)


def add_doctor(sub):
    setup = sub.add_parser('setup', help='Find local ADB, emulator and MAA paths without game input')
    mode = setup.add_mutually_exclusive_group()
    mode.add_argument('--detect', action='store_true', help='Preview candidates and missing tools (default)')
    mode.add_argument('--write', action='store_true', help='Create a new agent.toml and default.json if both are absent')
    mode.add_argument('--reconfigure', action='store_true', help='Back up local settings and update explicit fields')
    mode.add_argument('--install-cli', action='store_true', help='Install the pinned Windows x64 maa-cli with SHA-256 verification')
    setup.add_argument('--cli-archive', type=Path, help='Use the official local ZIP with --install-cli')
    setup.add_argument('--cli', type=Path, help='Path to maa-cli, separate from the desktop application')
    setup.add_argument('--adb', type=Path)
    setup.add_argument('--address', help='Explicit ADB serial, especially for multiple emulator instances')
    desktop = setup.add_mutually_exclusive_group()
    desktop.add_argument('--maa-dir', type=Path, help='Reuse a desktop installation with MaaCore.dll and resource/')
    desktop.add_argument('--no-maa-dir', action='store_true', help='Use the existing maa-cli data without desktop links')
    setup.add_argument('--client-type', choices=CLIENT_TYPES)
    doctor = sub.add_parser('doctor', help='Check deployment, resources and ADB without game inputs')
    doctor.add_argument('--observe', action='store_true', help='Also capture the game and check OCR')
    doctor.add_argument('--activity', help='Check whether map metadata contains this activity ID')


def add_job_control(sub):
    query = sub.add_parser('poll')
    query.add_argument('run_id')
    query.add_argument('--wait', type=float, default=0, metavar='SECONDS', help='Wait for a saved status or progress change')
    query.add_argument('--observe',action='store_true',help='Attach fresh read-only game observation')
    mode = query.add_mutually_exclusive_group()
    mode.add_argument('--full', action='store_true', help='Re-attach raw OCR fields from ocr_raw.json')
    mode.add_argument('--compact', action='store_true', help='Omit raw OCR fields (default)')
    cancel = sub.add_parser('cancel')
    cancel.add_argument('run_id')
    cancel.add_argument('--exit-battle', action='store_true',
                        help='Wait for executor termination and abandon an active battle back to the map')
    cancel.add_argument('--expected-stage',
                        help='With --exit-battle, reopen and verify this stage after leaving combat')


def dispatch(args):
    if args.command == 'schema':
        from ..schema import schema
        return True, schema(args.name)
    if args.command == 'setup':
        from ..operations.setup import setup
        return True, setup(args)
    if args.command == 'runs':
        from ..execution.runs import archive_run, list_runs
        if args.include_stale and (args.operation != 'list' or not args.active):
            raise ValueError('--include-stale requires runs --active')
        if args.operation == 'archive':
            if not args.run_id:
                raise ValueError('Use runs archive RUN_ID')
            return True, archive_run(args.run_id, args.reason)
        if args.run_id:
            raise ValueError('runs list uses filters; use runs archive RUN_ID for a record change')
        return True, list_runs(args.kind, args.active, args.limit, alive_only=args.alive_only,
                               include_stale=args.include_stale)
    if args.command == 'why':
        from ..artifacts.diagnostics import explain
        return True, explain(args.run_id, args.log_dir, args.since, args.until, args.limit)
    if args.command == 'support-bundle':
        from ..operations.support import bundle
        return True, bundle(args.run_id, args.output)
    if args.command == 'review-battle-frames':
        from ..artifacts.diagnostics import review_frames
        return True, review_frames(args.run_id, args.since, args.until, args.limit, phase=args.phase,
                                   time_base=args.time_base, battle_start=args.battle_start, leak_at=args.leak_at)
    if args.command == 'install-skills':
        from ..operations.skills import client_directory, install
        return True, install(args.target or client_directory(args.client), args.update)
    if args.command == 'policy':
        from ..operations import policy as policy_mod
        if args.operation == 'export':
            if args.output is None:
                raise ValueError('policy export requires --output DIR')
            return True, policy_mod.export(args.output)
        if args.operation == 'show':
            return True, policy_mod.load_policy()
        if args.operation == 'check':
            return True, policy_mod.check_policy(args.file)
        return True, policy_mod.update_policy(
            auto_deploy_save=args.auto_deploy_save,
            max_potion_expiry_days=args.max_potion_expiry_days,
            avoid=args.avoid or None,
            clear_avoid=args.clear_avoid,
            sanity_reminder_threshold=args.sanity_reminder,
            high_pressure_min_elite=args.high_pressure_min_elite,
            high_pressure_min_level=args.high_pressure_min_level,
        )
    if args.command == 'sync-resources':
        from ..operations.resources import sync_resources
        return True, sync_resources(Settings.load(), args.source)
    if args.command == 'gc':
        from ..artifacts.retention import trim_cache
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
    return False, None
