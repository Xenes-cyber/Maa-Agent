import argparse
import json
from pathlib import Path
import sys
from uuid import uuid4
from .config import RUNTIME, RUNS, Settings
from .runner import device_lock, execute, poll, run_folder, start_job, worker
from .state import verdict, stage_matches


def compact(value):
    if isinstance(value, dict):
        return {k:compact(v) for k,v in value.items() if k not in ('words','matches','recognized_text')}
    if isinstance(value,list):
        return [compact(v) for v in value]
    return value


from .copilot import copilot_request, validate_screen_action


def main():
    # Windows' default code page must not corrupt Chinese OCR in JSON clients.
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description='Evidence-based MAA tools. Outputs JSON; never uses computer-use.')
    sub = parser.add_subparsers(dest='command',required=True)
    doctor = sub.add_parser('doctor', help='Check deployment, resources and ADB without game inputs')
    doctor.add_argument('--observe', action='store_true', help='Also capture the game and check OCR')
    doctor.add_argument('--activity', help='Check whether map metadata contains this activity ID')
    setup = sub.add_parser('setup-macos', help='Create a MuMu ADB profile without overwriting existing configuration')
    setup.add_argument('--address', help='Explicit ADB address for the desired MuMu instance')
    setup.add_argument('--mumutool', default='/Applications/MuMuPlayer.app/Contents/MacOS/mumutool')
    capture = sub.add_parser('observe')
    capture.add_argument('--no-save', action='store_true')
    capture.add_argument('--full', action='store_true')
    sub.add_parser('home')
    stage = sub.add_parser('stage',help='Open a stage from its current chapter map')
    stage.add_argument('code')
    nav = sub.add_parser('annihilation')
    nav.add_argument('--expected-stage',required=True)
    run = sub.add_parser('run-copilot')
    run.add_argument('file')
    run.add_argument('--expected-stage',required=True)
    run.add_argument('--expected-kills',type=int,default=400)
    run.add_argument('--timeout',type=int,default=2400)
    run.add_argument('--sync', action='store_true', help='Keep execution in the foreground on short-lived terminals')
    run.add_argument('--formation', action=argparse.BooleanOptionalAction, default=True)
    run.add_argument('--from-formation', action='store_true', help='Caller has already confirmed the stage and entered its formation page')
    run.add_argument('--skip-story', action='store_true')
    run.add_argument('--activity')
    run.add_argument('--stage-id', dest='selected_stage_id')
    run.add_argument('--difficulty', choices=['standard', 'adverse'])
    resume = sub.add_parser('resume')
    resume.add_argument('--parent',required=True)
    resume.add_argument('--actions',required=True,type=Path)
    resume.add_argument('--timeout',type=int,default=1200)
    query = sub.add_parser('poll')
    query.add_argument('run_id')
    query.add_argument('--observe',action='store_true',help='Attach fresh read-only game observation')
    cancel = sub.add_parser('cancel')
    cancel.add_argument('run_id')
    leave = sub.add_parser('exit-battle', help='Stop the executor, abandon combat, and close settlement')
    leave.add_argument('--run-id', help='Worker to cancel before interacting with the game')
    leave.add_argument('--expected-stage', help='Reopen and verify this stage after exiting')
    verify = sub.add_parser('verify')
    verify.add_argument('--expected-kills',type=int,default=400)
    hidden = sub.add_parser('_worker',help=argparse.SUPPRESS)
    hidden.add_argument('run_id')
    native = sub.add_parser('_core-worker', help=argparse.SUPPRESS)
    native.add_argument('folder')
    session = sub.add_parser('_core-session', help=argparse.SUPPRESS)
    session.add_argument('folder')
    from .commands import add_commands
    add_commands(sub)
    args = parser.parse_args()
    try:
        from .commands import dispatch
        handled, result = dispatch(args)
        if handled:
            pass
        elif args.command == '_worker':
            from .logio import worker_log
            from .storage import retention_scope
            with worker_log(run_folder(args.run_id) / 'worker.log'), retention_scope():
                worker(args.run_id)
            return
        elif args.command == '_core-worker':
            from .core import core_worker
            core_worker(args.folder)
            return
        elif args.command == '_core-session':
            from .core import core_session_worker
            core_session_worker(args.folder)
            return
        elif args.command == 'setup-macos':
            from .macos import setup
            result = setup(args.address, args.mumutool)
        elif args.command == 'doctor':
            from .doctor import diagnose
            result = diagnose(observe=args.observe, activity=args.activity)
        elif args.command == 'poll':
            result = poll(args.run_id)
            if args.observe:
                from .vision import Vision
                current = Vision(Settings.load()).observe()
                current['outcome'] = verdict(current,result.get('context',{}).get('expected_kills',400))
                result['current_observation'] = current
        elif args.command == 'cancel':
            folder = run_folder(args.run_id)
            if not (folder / 'request.json').exists():
                raise ValueError('Unknown run')
            (folder / 'cancel').touch()
            result = {'executor':'cancellation_requested','game_stopped':False,'next':'poll_then_observe'}
        elif args.command == 'exit-battle':
            from .battle_exit import exit_battle
            from .runner import cancel_and_wait
            from .vision import Vision
            executor = cancel_and_wait(args.run_id) if args.run_id else None
            folder = RUNS / 'navigation' / uuid4().hex
            from .config import write_json
            with device_lock():
                vision = Vision(Settings.load())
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
        elif args.command == 'run-copilot':
            task,stage_id = copilot_request(args.file, formation=args.formation)
            result = start_job(task, {'kind':'copilot','expected_stage':args.expected_stage,
                'stage_id':stage_id,'expected_kills':args.expected_kills,
                'from_formation': args.from_formation, 'skip_story': args.skip_story,
                'activity': args.activity, 'selected_stage_id': args.selected_stage_id,
                'difficulty': args.difficulty}, args.timeout, sync=args.sync)
        elif args.command == 'resume':
            parent = json.loads((run_folder(args.parent) / 'request.json').read_text(encoding='utf-8-sig'))
            actions = json.loads(args.actions.read_text(encoding='utf-8-sig'))
            if not isinstance(actions,list) or not actions:
                raise ValueError('Actions must be a nonempty JSON array')
            if any(a.get('type') not in {'Deploy','Retreat','Skill','SkillUsage','SkillDaemon'} for a in actions):
                raise ValueError('Only battle actions are allowed in resume')
            stage = parent['context']['stage_id']
            task = {'tasks':[{'type':'SingleStep','params':{'type':'copilot','subtype':'stage','details':{'stage_name':stage}}},
                {'type':'SingleStep','params':{'type':'copilot','subtype':'action','details':{'actions':actions}}}]}
            context = {**parent['context'],'kind':'resume','parent':args.parent}
            result = start_job(task,context,args.timeout)
        else:
            from .vision import Vision
            settings = Settings.load()
            if args.command in ('observe','verify'):
                # Read-only capture can run while our CLI worker is active.
                result = Vision(settings).observe(save=False) if getattr(args, 'no_save', False) else Vision(settings).observe()
                if args.command == 'verify':
                    result['outcome'] = verdict(result,args.expected_kills)
            else:
                with device_lock():
                    vision = Vision(settings)
                    result = vision.open_stage(args.code) if args.command == 'stage' else vision.home()
                    if args.command == 'annihilation':
                        folder = RUNS / 'navigation' / uuid4().hex
                        task = {'tasks':[{'type':'Custom','params':{'task_names':['Terminal-Entry']}},
                                         {'type':'Custom','params':{'task_names':['Annihilation']}}]}
                        execution = execute(settings,task,folder,90)
                        result = vision.observe()
                        result['execution'] = execution
                        result['stage_verified'] = result['state'] == 'stage_ready' and stage_matches(args.expected_stage, result['stage_text'])
                        if not result['stage_verified']:
                            result['error'] = 'navigation_not_verified: do not start battle'
        print(json.dumps(result if getattr(args, 'full', False) else compact(result),ensure_ascii=False,indent=2))
        task_command = args.command in ('advance-stage', 'advance-chain', 'raise-operator', 'fight', 'farm', 'ui', 'run-copilot', 'resume')
        execution_failed = task_command and result.get('executor') in ('failed', 'cancelled', 'timed_out', 'error')
        battle_failed = args.command == 'run-copilot' and result.get('game_result') in ('failed', 'partial_clear')
        if result.get('error') or execution_failed or battle_failed:
            sys.exit(1)
    except Exception as error:
        print(json.dumps({'error':str(error),'next':'inspect_evidence'},ensure_ascii=False))
        sys.exit(1)


if __name__ == '__main__':
    main()
