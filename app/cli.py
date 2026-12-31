import argparse
import json
import sys
from uuid import uuid4

from .artifacts.observations import compact, public_frame
from .battle.copilot import copilot_request
from .config import RUNS, Settings, option, read_json
from .contracts import Failure
from .device.recognition.uid import redact_uid_text
from .device.state import stage_matches, verdict
from .execution.ownership import device_lock
from .execution.runner import (
    execute,
    poll,
    request_cancel,
    run_folder,
    start_job,
    worker,
)


class JSONParser(argparse.ArgumentParser):
    def error(self, message):
        if sys.stdout is not None:
            if self.epilog:
                message = f'{message}. {self.epilog}'
            print(json.dumps({'error': redact_uid_text(message), 'error_code': 'bad_arguments',
                              'next': 'check_command_help'}, ensure_ascii=False))
        self.exit(2)


_FOLDER_WORKERS = ('_core-worker', '_core-session', '_daemon-worker', '_ui-worker')


def _parser():
    from . import __version__
    from .commands import add_commands, add_entry_commands

    parser = JSONParser(description='Evidence-based MAA tools. Outputs JSON; never uses computer-use.')
    parser.add_argument('-V', '--version', action='version', version=f'maa-agent {__version__}')
    sub = parser.add_subparsers(dest='command', required=True)
    add_entry_commands(sub)
    sub.add_parser('_worker', help=argparse.SUPPRESS).add_argument('run_id')
    for name in _FOLDER_WORKERS:
        sub.add_parser(name, help=argparse.SUPPRESS).add_argument('folder')
    add_commands(sub)
    return parser


def _run_worker(args):
    # Workers own their output channels. Never append the normal CLI JSON envelope.
    if args.command in ('_worker', '_daemon-worker'):
        from .execution import leases
        leases.set_detached_worker(True)
    if args.command == '_worker':
        from .artifacts.retention import retention_scope
        from .execution.logio import worker_log
        with worker_log(run_folder(args.run_id) / 'worker.log'), retention_scope():
            worker(args.run_id)
    elif args.command == '_core-worker':
        from .execution.core import core_worker
        core_worker(args.folder)
    elif args.command == '_ui-worker':
        from .device.ui_worker import worker as ui_worker
        ui_worker(args.folder)
    elif args.command == '_core-session':
        from .execution.core import core_session_worker
        core_session_worker(args.folder)
    elif args.command == '_daemon-worker':
        from .errors import result_exit
        from .managed.daemon import worker as daemon_worker
        result = daemon_worker(args.folder)
        raise SystemExit(result_exit(result, result.get('context', {}).get('kind', 'roguelike')))


def _exit_battle(args):
    from .battle.battle_exit import exit_battle
    from .config import write_json
    from .device.vision import Vision
    from .execution.runner import cancel_and_wait

    executor = cancel_and_wait(args.run_id) if args.run_id else None
    folder = RUNS / 'navigation' / uuid4().hex
    settings = Settings.load()
    with device_lock(settings):
        vision = Vision(settings)
        result = exit_battle(vision)
        result['executor'] = executor
        result['evidence_dir'] = str(folder)
        write_json(folder / 'exit.json', result)
        if result['exit_verified'] and args.expected_stage:
            try:
                result['stage'] = vision.open_stage(args.expected_stage)
            except Exception as error:
                result['error'] = f'exit_succeeded_but_stage_not_verified: {error}'
            write_json(folder / 'exit.json', result)
    return result


def _run_copilot(args):
    from .battle.sandbox import validate_sandbox_options
    from .execution.runner import validate_stall_timeout
    from .operations.policy import enforce_auto_deploy_save

    borrow_operator = getattr(args, 'borrow_operator', None)
    if borrow_operator is not None:
        if not borrow_operator.strip():
            raise ValueError('borrow_operator requires a non-empty operator name')
        borrow_operator = borrow_operator.strip()
    account = getattr(args, 'account', None)
    if account is not None:
        if not account.strip():
            raise ValueError('account requires a non-empty account key')
        account = account.strip()
    allow_avoid = bool(getattr(args, 'allow_avoid', False))
    stall_timeout = validate_stall_timeout(getattr(args, 'stall_timeout', None))
    enforce_auto_deploy_save(bool(args.save_auto_deploy))
    borrow_missing = bool(args.borrow_missing or borrow_operator)
    sandbox = bool(getattr(args, 'sandbox', False))
    sandbox_lv1 = getattr(args, 'sandbox_lv1', 'auto')
    sandbox_lv2 = getattr(args, 'sandbox_lv2', 'auto')
    sandbox_skip_scored = getattr(args, 'sandbox_skip_scored', True)
    validate_sandbox_options(sandbox, sandbox_lv1, sandbox_lv2, sandbox_skip_scored,
                             save_auto_deploy=args.save_auto_deploy)
    if borrow_missing and args.save_auto_deploy:
        raise ValueError('Support-assisted clearing and auto-deploy recording are separate goals')
    borrow_kwargs = {}
    if borrow_operator is not None:
        borrow_kwargs['borrow_operator'] = borrow_operator
    if account is not None:
        borrow_kwargs['account'] = account
    if sandbox:
        borrow_kwargs['sandbox'] = True
    if allow_avoid:
        borrow_kwargs['allow_avoid'] = True
    task, stage_id = copilot_request(args.file, formation=args.formation,
                                     borrow_missing=borrow_missing, **borrow_kwargs)
    context = {
        'kind': 'copilot', 'expected_stage': args.expected_stage, 'stage_id': stage_id,
        'from_formation': args.from_formation, 'skip_story': args.skip_story,
        'activity': args.activity, 'selected_stage_id': args.selected_stage_id, 'difficulty': args.difficulty,
        'frame_interval': args.frame_interval, 'borrow_missing': borrow_missing,
        'save_auto_deploy': args.save_auto_deploy,
    }
    if borrow_operator is not None:
        context['borrow_operator'] = borrow_operator
    if account is not None:
        context['account'] = account
    if allow_avoid:
        context['allow_avoid'] = True
    if stall_timeout is not None:
        context['stall_timeout'] = stall_timeout
    if sandbox:
        context.update(sandbox=True, sandbox_lv1=sandbox_lv1, sandbox_lv2=sandbox_lv2,
                       sandbox_skip_scored=sandbox_skip_scored)
    if args.expected_kills is not None:
        context['expected_kills'] = args.expected_kills
    return start_job(task, context, args.timeout, sync=args.sync)


def _resume(args):
    parent = read_json(run_folder(args.parent) / 'request.json')
    actions = read_json(args.actions)
    if not isinstance(actions, list) or not actions:
        raise ValueError('Actions must be a nonempty JSON array')
    allowed = {'Deploy', 'Retreat', 'Skill', 'SkillUsage', 'SkillDaemon'}
    if any(not isinstance(action, dict) or action.get('type') not in allowed for action in actions):
        raise ValueError('Only battle actions are allowed in resume')
    stage = parent['context']['stage_id']
    task = {'tasks': [
        {'type': 'SingleStep', 'params': {'type': 'copilot', 'subtype': 'stage', 'details': {'stage_name': stage}}},
        {'type': 'SingleStep', 'params': {'type': 'copilot', 'subtype': 'action', 'details': {'actions': actions}}},
    ]}
    context = {**parent['context'], 'kind': 'resume', 'parent': args.parent}
    return start_job(task, context, args.timeout)


def _device_command(args):
    from .device.vision import Vision

    settings = Settings.load()
    if args.command in ('observe', 'verify'):
        # Read-only capture can run while our CLI worker is active.
        vision = Vision(settings, readonly=True)
        result = vision.observe(save=False) if getattr(args, 'no_save', False) else vision.observe()
        result, _ = public_frame(vision, result)
        if args.command == 'verify':
            result['outcome'] = verdict(result, args.expected_kills)
        return result

    with device_lock(settings):
        vision = Vision(settings, recovery=args.command in ('home', 'annihilation'))
        if args.command == 'stage':
            return vision.open_stage(args.code)
        home = vision.home()
        if args.command != 'annihilation':
            return public_frame(vision, home)[0]
        folder = RUNS / 'navigation' / uuid4().hex
        task = {'tasks': [{'type': 'Custom', 'params': {'task_names': [name]}}
                          for name in ('Terminal-Entry', 'Annihilation')]}
        execution = execute(settings, task, folder, 90)
        result = dict(vision.observe())
        result['execution'] = execution
        result['stage_verified'] = (result['state'] == 'stage_ready'
                                    and stage_matches(args.expected_stage, result['stage_text']))
        if not result['stage_verified']:
            result['error'] = 'navigation_not_verified: do not start battle'
        return result


def _entry_command(args):
    if args.command == 'doctor':
        from .operations.doctor import diagnose
        return diagnose(observe=args.observe, activity=args.activity)
    if args.command == 'poll':
        poll_kwargs = {'full': True} if getattr(args, 'full', False) else {}
        result = poll(args.run_id, wait=args.wait, **poll_kwargs)
        if args.observe:
            from .device.vision import Vision
            vision = Vision(Settings.load(), readonly=True)
            current = vision.observe()
            current['outcome'] = verdict(current, result['handoff']['context'].get('expected_kills') or 400)
            result['current_observation'] = public_frame(vision, current)[0]
        return result
    if args.command == 'cancel':
        if getattr(args, 'expected_stage', None) and not getattr(args, 'exit_battle', False):
            raise ValueError('--expected-stage requires --exit-battle')
        if getattr(args, 'exit_battle', False):
            result = _exit_battle(args)
            result['cancelled_run_id'] = args.run_id
            return result
        return request_cancel(run_folder(args.run_id))
    if args.command == 'exit-battle':
        return _exit_battle(args)
    if args.command == 'run-copilot':
        return _run_copilot(args)
    if args.command == 'resume':
        return _resume(args)
    return _device_command(args)


def _report_result(args, result):
    from .errors import result_exit

    if args.command == 'ui' and args.action == 'session':
        # The session has already streamed one response for each input line.
        status = result.get('exit_code') or result_exit(result, 'ui')
        if status:
            raise SystemExit(status)
        return
    status = result_exit(result, args.command, getattr(args, 'operation', None))
    indent = 2
    operation = (args.command, getattr(args, 'operation', None))
    if operation in (('copilot', 'search'), ('intel', 'stage'), ('copilot', 'match'), ('inspect-missing', None)):
        from .command_groups.summaries import (
            inspection_summary,
            match_summary,
            search_summary,
            stage_summary,
        )
        full = args.full if args.full is not None else option('MAA_AGENT_FULL_OUTPUT', '').strip().lower() in ('1', 'true')
        if full:
            output = result
        else:
            render = {('copilot', 'search'): search_summary, ('copilot', 'match'): match_summary,
                      ('intel', 'stage'): stage_summary, ('inspect-missing', None): inspection_summary}
            output = render[operation](result)
            indent = None
    elif args.command == 'schema':
        output = result
    elif args.command == 'ui' and args.action == 'batch' and getattr(args, 'compact', False):
        from .device.ui import compact_batch
        output = compact_batch(result)
    else:
        output = result if getattr(args, 'full', False) else compact(result)
    if sys.stdout is not None:
        print(json.dumps(output, ensure_ascii=False, indent=indent))
    if status:
        sys.exit(status)


def _report_error(error):
    from .errors import ApprovalRequired, error_code

    code, status = error_code(error)
    detail: Failure = {'error': redact_uid_text(str(error)), 'error_code': code, 'next': 'inspect_evidence'}
    if isinstance(error, ApprovalRequired):
        detail['next'] = 'preview_and_ask_user'
    owners = getattr(error, 'owners', None)
    if owners is not None:
        detail.update(device_owners=owners, next='confirm_external_controller_then_close_its_idle_window',
                      automatic_process_termination=False)
    if sys.stdout is not None:
        print(json.dumps(detail, ensure_ascii=False))
    sys.exit(status)


def main():
    # Windows' default code page must not corrupt Chinese OCR in JSON clients.
    if reconfigure := getattr(sys.stdout, 'reconfigure', None):
        reconfigure(encoding='utf-8')
    args = _parser().parse_args()
    if args.command == 'mcp':
        from .operations.mcp import serve
        return serve()
    try:
        from .commands import dispatch
        handled, result = dispatch(args)
        if not handled:
            if args.command == '_worker' or args.command in _FOLDER_WORKERS:
                _run_worker(args)
                return
            result = _entry_command(args)
        _report_result(args, result)
    except Exception as error:
        if sys.stdout is None and args.command == '_daemon-worker':
            raise
        _report_error(error)


if __name__ == '__main__':
    main()
