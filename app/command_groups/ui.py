"""CLI options and handlers for ui commands."""
from ..config import Settings


def add_commands(sub):
    ui = sub.add_parser('ui', help='Shared-lock interaction in normalized game coordinates',
                        epilog='Check the current state with maa-agent observe --no-save or view the screen with maa-agent ui shot.')
    ui.add_argument('action', choices=['shot', 'clickword', 'click', 'swipe', 'batch', 'session'])
    ui.add_argument('values', nargs='*')
    ui.add_argument('--timeout', type=int, default=60, help='Single-shot SDK worker budget in seconds; batch/session keep their own lifecycle')
    ui.add_argument('--wait', type=float, default=0, help='Post-input wait in seconds')
    ui.add_argument('--stop-on-error', action='store_true', help='Close a JSONL session after its first request error')
    ui.add_argument('--fast-clicks', action='store_true', help='Same-page coordinate group: observe and validate once before and once after')
    ui.add_argument('--save-last', action='store_true', help='Save the final observation screenshot at the end of ui batch')
    output = ui.add_mutually_exclusive_group()
    output.add_argument('--full', action='store_true')
    output.add_argument('--compact', action='store_true', help='Keep full OCR only for the final batch observation')


def add_observation(sub):
    capture = sub.add_parser('observe')
    capture.add_argument('--no-save', action='store_true')
    capture.add_argument('--full', action='store_true')
    sub.add_parser('home')


def add_verify(sub):
    verify = sub.add_parser('verify')
    verify.add_argument('--expected-kills',type=int,default=400)


def dispatch(args):
    if args.command == 'ui':
        from ..device.ui_session import wait_seconds
        delay = wait_seconds(getattr(args, 'wait', 0))
        save_last = getattr(args, 'save_last', False)
        if save_last and args.action != 'batch':
            raise ValueError('--save-last is an explicit ui batch mode')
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
            return True, batch(Settings.load(), args.values[0], **options)
        from ..device.ui_worker import single
        return True, single(Settings.load(), args.action, args.values, delay, args.timeout)
    return False, None
