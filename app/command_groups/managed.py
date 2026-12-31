"""CLI options and handlers for managed commands."""
from pathlib import Path

from ..config import Settings, read_json


def _stop_options(parser):
    parser.add_argument('--mode', type=int, choices=[0, 1, 6, 7],
                        help='Native mode: regular, investment, monthly squad or deep exploration')
    parser.add_argument('--deep-warn-after', type=int, metavar='N',
                        help='Mode 7 only: advise after N attempts without new objective evidence (default: 3)')
    parser.add_argument('--deep-stop-after', type=int, metavar='N',
                        help='Mode 7 only: pause at settlement after N attempts without new objective evidence')
    parser.add_argument('--investment-warn-after', type=int, metavar='N',
                        help='Mode 1: warn after N consecutive settlements without confirmed deposits (default: 5)')
    parser.add_argument('--investment-stop-after', type=int, metavar='N',
                        help='Mode 1: stop after N consecutive settlements without confirmed deposits (default: 10)')
    stopping = parser.add_mutually_exclusive_group()
    stopping.add_argument('--stop-after-current', action='store_true')
    stopping.add_argument('--stop-after-battle', action='store_true')


def add_commands(sub):
    rogue = sub.add_parser('roguelike', help='Native roguelike with safe resume and settlement-boundary stopping')
    rogue.add_argument('file', nargs='?', type=Path)
    rogue.add_argument('--theme', default='JieGarden')
    rogue.add_argument('--times', type=int)
    rogue.add_argument('--resume', action='store_true')
    rogue.add_argument('--startup', action='store_true')
    rogue.add_argument('--client-type', help='Override the client used by --startup, e.g. Official or Bilibili')
    _stop_options(rogue)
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
    daemon_start.add_argument('--resume', action='store_true')
    daemon_start.add_argument('--startup', action='store_true')
    daemon_start.add_argument('--client-type', help='Override the Roguelike startup client')
    _stop_options(daemon_start)
    daemon_start.add_argument('--timeout', type=int, default=604800)
    daemon_start.add_argument('--boss-override', type=Path)
    daemon_start.add_argument('--experimental-boss', action='store_true')
    daemon_start.add_argument('--times', type=int)
    recovery = sub.add_parser('recover', help='Recover verified prompts after the controller stops. The resume goal may return from formation to the map.')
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
        if name == 'status':
            wait = child.add_mutually_exclusive_group()
            wait.add_argument('--wait', type=float, default=0, metavar='SECONDS', help='Wait for a status or progress change')
            wait.add_argument('--wait-exit', type=float, metavar='SECONDS',
                              help='Wait for the daemon process to exit, ignoring ordinary progress events')
        else:
            stop_boundary = child.add_mutually_exclusive_group()
            stop_boundary.add_argument('--after-current', action='store_true')
            stop_boundary.add_argument('--after-battle', action='store_true')
            child.add_argument('--timeout', type=int, default=30)
    daemon_list = daemon_ops.add_parser('list', help='List saved managed task IDs without scheduler changes')
    daemon_list.add_argument('--active', action='store_true')
    daemon_list.add_argument('--include-stale', action='store_true', help='Keep stale entries in --active results')
    daemon_list.add_argument('--limit', type=int, default=20)


def _start_roguelike(args, source, start):
    from ..managed.roguelike import task_plan
    options = {'theme': args.theme} if args.command == 'roguelike' else {}
    if args.client_type is not None:
        options['client_type'] = args.client_type
    for key in ('deep_warn_after', 'deep_stop_after', 'investment_warn_after', 'investment_stop_after'):
        if getattr(args, key, None) is not None:
            options[key] = getattr(args, key)
    plan = task_plan(source, times=args.times, startup=args.startup, resume=args.resume,
                     mode=getattr(args, 'mode', None), **options)
    if args.boss_override:
        from ..managed.boss_override import selected_overlay
        plan['boss_override'] = str(selected_overlay(args.boss_override, plan, args.experimental_boss))
    stopping = {'stop_battle': True} if getattr(args, 'stop_after_battle', False) else {}
    return start(Settings.load(), plan, args.stop_after_current, args.timeout, **stopping)


def dispatch(args):
    if args.command in ('roguelike', 'reclamation', 'daemon') and getattr(args, 'timeout', 1) <= 0:
        raise ValueError('--timeout requires positive seconds')
    if args.command == 'roguelike':
        from ..managed.roguelike import run, stop_after_battle, stop_after_current
        if args.run_id:
            if args.investment_warn_after is not None or args.investment_stop_after is not None:
                raise ValueError('Set investment thresholds when starting a mode 1 run')
            if args.deep_warn_after is not None or args.deep_stop_after is not None:
                raise ValueError('--deep-warn-after and --deep-stop-after are set when starting a mode 7 run')
            if not args.stop_after_current and not getattr(args, 'stop_after_battle', False):
                raise ValueError('--run-id requires --stop-after-current or --stop-after-battle')
            return True, stop_after_battle(args.run_id) if getattr(args, 'stop_after_battle', False) else stop_after_current(args.run_id)
        return True, _start_roguelike(args, args.file, run)
    if args.command == 'reclamation':
        from ..managed import reclamation
        plan = reclamation.task_plan(read_json(args.file), args.times)
        return True, reclamation.run(Settings.load(), plan, args.timeout)
    if args.command == 'daemon':
        from ..managed import daemon
        if args.operation == 'list':
            from ..execution.runs import list_runs
            if args.include_stale and not args.active:
                raise ValueError('--include-stale requires daemon list --active')
            return True, list_runs(active=args.active, limit=args.limit, managed=True, include_stale=args.include_stale)
        if args.operation == 'start':
            document = read_json(args.file)
            if not isinstance(document, dict) or not isinstance(document.get('tasks'), list):
                raise ValueError('Use a task file containing a tasks array')
            if any(isinstance(t, dict) and t.get('type') == 'Reclamation' for t in document['tasks']):
                from ..managed import reclamation
                if (args.mode is not None or args.startup or args.resume or args.client_type is not None or args.stop_after_current
                        or args.stop_after_battle or args.boss_override or args.experimental_boss
                        or args.deep_warn_after is not None or args.deep_stop_after is not None
                        or args.investment_warn_after is not None or args.investment_stop_after is not None):
                    raise ValueError('Reclamation uses the RA-1 task file, --times and --timeout')
                plan = reclamation.task_plan(document, args.times)
                return True, daemon.start(Settings.load(), plan, timeout=args.timeout)
            return True, _start_roguelike(args, document, daemon.start)
        stopping = {'after_battle': True} if getattr(args, 'after_battle', False) else {}
        if args.operation == 'status':
            if args.wait_exit is not None:
                return True, daemon.status(args.run_id, wait_exit=args.wait_exit)
            return True, daemon.status(args.run_id, wait=args.wait)
        return True, daemon.stop(args.run_id, args.after_current, args.timeout, **stopping)
    if args.command == 'recover':
        from ..managed.recovery import finished_context, recover
        if args.timeout <= 0:
            raise ValueError('Recovery timeout requires positive seconds')
        options = {'timeout': args.timeout}
        theme = args.theme or 'JieGarden'
        if getattr(args, 'from_run', None):
            retained_theme = finished_context(args.from_run)
            if args.theme and retained_theme != args.theme:
                raise ValueError('Settlement context must match the selected theme')
            theme, options['finished_exploration'] = retained_theme, True
        elif args.goal == 'resume':
            options['allow_formation_return'] = True
        return True, recover(Settings.load(), args.goal, theme, **options)
    if args.command == 'boss-override':
        from ..managed.boss_override import prepare
        return True, prepare(Settings.load(), args.roster, args.output, args.game_data)
    return False, None
