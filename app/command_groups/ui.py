"""CLI options and handlers for ui commands."""
import math

from ..config import Settings


def add_commands(sub):
    ui = sub.add_parser('ui', help='Read-only screen checks and shared-lock interaction in normalized game coordinates',
                        epilog='Check the current state with maa-agent observe --no-save or view the screen with maa-agent ui shot. '
                               'Batch supports {"action":"sleep","seconds":1}. Session expect_state accepts a name or list.')
    ui.add_argument('action', choices=['shot', 'wait-state', 'clickword', 'click', 'swipe', 'batch', 'session'])
    ui.add_argument('values', nargs='*', help='For wait-state, list one or more targets, e.g. stage_ready navigable_page')
    ui.add_argument('--timeout', type=int, metavar='SECONDS',
                    help='SDK worker budget: 15 seconds for wait-state, 60 for other single actions')
    ui.add_argument('--interval', type=float, metavar='SECONDS',
                    help='Read-only wait-state polling interval (default: 0.5 seconds)')
    ui.add_argument('--wait', type=float, default=0, help='Post-input wait in seconds')
    ui.add_argument('--stop-on-error', action='store_true', help='Close a JSONL session after its first request error')
    ui.add_argument('--fast-clicks', action='store_true', help='Same-page coordinate group: observe and validate once before and once after')
    ui.add_argument('--save-last', action='store_true', help='Save the matched wait-state frame or final batch screenshot')
    output = ui.add_mutually_exclusive_group()
    output.add_argument('--full', action='store_true')
    output.add_argument('--compact', action='store_true', help='Keep full OCR only for the final batch observation')
    tap = sub.add_parser('tap', help='Guarded 1280x720 tap; refuses desktop, sanity-refill and proxy-save modals')
    tap.add_argument('x', type=int)
    tap.add_argument('y', type=int)
    tap.add_argument('--expect-state', help='Require this observed page state before tapping')
    tap.add_argument('--wait', type=float, default=0, help='Post-tap wait in seconds')
    _add_observation_output(tap)
    swipe = sub.add_parser('swipe', help='Guarded 1280x720 swipe; refuses desktop, sanity-refill and proxy-save modals')
    swipe.add_argument('x1', type=int)
    swipe.add_argument('y1', type=int)
    swipe.add_argument('x2', type=int)
    swipe.add_argument('y2', type=int)
    swipe.add_argument('duration', nargs='?', type=int, help='Optional swipe duration in ms (50..10000)')
    swipe.add_argument('--expect-state', help='Require this observed page state before swiping')
    swipe.add_argument('--wait', type=float, default=0, help='Post-swipe wait in seconds')
    _add_observation_output(swipe)


def _add_observation_output(parser):
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--full', action='store_true', help='Include raw OCR words and template matches')
    output.add_argument('--compact', action='store_true', help='Omit raw OCR words and template matches (default)')


def add_observation(sub):
    capture = sub.add_parser('observe')
    capture.add_argument('--no-save', action='store_true')
    _add_observation_output(capture)
    sub.add_parser('home')


def add_verify(sub):
    verify = sub.add_parser('verify')
    verify.add_argument('--expected-kills',type=int,default=400)
    verify.add_argument('--no-save', action='store_true')
    _add_observation_output(verify)


def dispatch(args):
    if args.command in ('tap', 'swipe'):
        from ..device.ui import guarded_input
        if args.command == 'tap':
            coords = [args.x, args.y]
        else:
            coords = [args.x1, args.y1, args.x2, args.y2]
            if args.duration is not None:
                coords.append(args.duration)
        return True, guarded_input(Settings.load(), args.command, coords,
                                   expect_state=args.expect_state, delay=args.wait)
    if args.command == 'ui':
        from ..device.ui_session import wait_seconds
        delay = wait_seconds(getattr(args, 'wait', 0))
        save_last = getattr(args, 'save_last', False)
        if save_last and args.action not in ('batch', 'wait-state'):
            raise ValueError('--save-last requires ui batch or ui wait-state')
        interval = getattr(args, 'interval', None)
        if interval is not None and args.action != 'wait-state':
            raise ValueError('--interval requires ui wait-state')
        if getattr(args, 'fast_clicks', False) and args.action != 'batch':
            raise ValueError('--fast-clicks is an explicit ui batch mode')
        if args.action == 'session':
            from ..device.ui_session import session
            return True, session(Settings.load(), stop_on_error=args.stop_on_error)
        if args.action == 'batch':
            from ..device.ui import batch
            if len(args.values) != 1:
                raise ValueError('Use ui batch FILE.json')
            options = {'fast_clicks': True} if getattr(args, 'fast_clicks', False) else {}
            if save_last:
                options['save_last'] = True
            # Validate the whole plan before loading device settings. Sleep-only plans need none.
            return True, batch(None, args.values[0], **options)
        from ..device.ui_worker import single
        if args.action == 'wait-state':
            if delay:
                raise ValueError('Use --interval for ui wait-state polling')
            if not args.values or any(not state.strip() for state in args.values):
                raise ValueError('Use ui wait-state STATE [STATE ...] with nonempty state names')
            timeout = 15 if args.timeout is None else args.timeout
            interval = .5 if interval is None else interval
            if timeout <= 0 or not math.isfinite(interval) or interval <= 0:
                raise ValueError('ui wait-state requires positive --timeout and --interval seconds')
            return True, single(Settings.load(), args.action, [state.strip() for state in args.values],
                                timeout=timeout, interval=interval, save_last=save_last)
        return True, single(Settings.load(), args.action, args.values, delay, 60 if args.timeout is None else args.timeout)
    return False, None
