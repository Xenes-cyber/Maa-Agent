import argparse
import json
import sys
from uuid import uuid4
from .config import RUNS, Settings
from .execution.runner import device_lock, execute, poll, run_folder, start_job, worker
from .device.state import verdict, stage_matches
from .battle.copilot import copilot_request


def compact(value):
    if isinstance(value, dict):
        return {k:compact(v) for k,v in value.items() if k not in ('words','matches','recognized_text')}
    if isinstance(value,list):
        return [compact(v) for v in value]
    return value


class JSONParser(argparse.ArgumentParser):
    def error(self, message):
        if sys.stdout is not None:
            print(json.dumps({'error': message, 'error_code': 'bad_arguments', 'next': 'check_command_help'}, ensure_ascii=False))
        self.exit(2)


def main():
    # Windows' default code page must not corrupt Chinese OCR in JSON clients.
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    parser = JSONParser(description='Evidence-based MAA tools. Outputs JSON; never uses computer-use.')
    sub = parser.add_subparsers(dest='command',required=True)
    from .commands import add_commands, add_entry_commands
    add_entry_commands(sub)
    sub.add_parser('_worker', help=argparse.SUPPRESS).add_argument('run_id')
    for name in ('_core-worker', '_core-session', '_daemon-worker', '_ui-worker'):
        sub.add_parser(name, help=argparse.SUPPRESS).add_argument('folder')
    add_commands(sub)
    args = parser.parse_args()
    try:
        from .commands import dispatch
        handled, result = dispatch(args)
        if handled:
            if args.command == 'ui' and args.action == 'session':
                from .errors import result_exit
                status = result.get('exit_code') or result_exit(result, 'ui')
                if status:
                    raise SystemExit(status)
                return
        elif args.command == '_worker':
            from .execution.logio import worker_log
            from .artifacts.retention import retention_scope
            with worker_log(run_folder(args.run_id) / 'worker.log'), retention_scope():
                worker(args.run_id)
            return
        elif args.command == '_core-worker':
            from .execution.core import core_worker
            core_worker(args.folder)
            return
        elif args.command == '_ui-worker':
            from .device.ui_worker import worker as ui_worker
            ui_worker(args.folder)
            return
        elif args.command == '_core-session':
            from .execution.core import core_session_worker
            core_session_worker(args.folder)
            return
        elif args.command == '_daemon-worker':
            from .managed.daemon import worker as daemon_worker
            from .errors import result_exit
            result = daemon_worker(args.folder)
            raise SystemExit(result_exit(result, result.get('context', {}).get('kind', 'roguelike')))
        elif args.command == 'doctor':
            from .operations.doctor import diagnose
            result = diagnose(observe=args.observe, activity=args.activity)
        elif args.command == 'poll':
            result = poll(args.run_id)
            if args.observe:
                from .device.vision import Vision
                current = Vision(Settings.load(), readonly=True).observe()
                current['outcome'] = verdict(current, result['handoff']['context'].get('expected_kills', 400))
                result['current_observation'] = current
        elif args.command == 'cancel':
            folder = run_folder(args.run_id)
            if not (folder / 'request.json').exists():
                raise ValueError('Unknown run')
            (folder / 'cancel').touch()
            result = {'executor':'cancellation_requested','game_stopped':False,'next':'poll_then_observe'}
        elif args.command == 'exit-battle':
            from .battle.battle_exit import exit_battle
            from .execution.runner import cancel_and_wait
            from .device.vision import Vision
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
            if args.borrow_missing and args.save_auto_deploy:
                raise ValueError('Support-assisted clearing and auto-deploy recording are separate goals')
            task,stage_id = copilot_request(args.file, formation=args.formation, borrow_missing=args.borrow_missing)
            result = start_job(task, {'kind':'copilot','expected_stage':args.expected_stage,
                'stage_id':stage_id,'expected_kills':args.expected_kills,
                'from_formation': args.from_formation, 'skip_story': args.skip_story,
                'activity': args.activity, 'selected_stage_id': args.selected_stage_id,
                'difficulty': args.difficulty, 'frame_interval': args.frame_interval,
                'borrow_missing': args.borrow_missing, 'save_auto_deploy': args.save_auto_deploy}, args.timeout, sync=args.sync)
        elif args.command == 'resume':
            parent = json.loads((run_folder(args.parent) / 'request.json').read_text(encoding='utf-8-sig'))
            actions = json.loads(args.actions.read_text(encoding='utf-8-sig'))
            if not isinstance(actions,list) or not actions:
                raise ValueError('Actions must be a nonempty JSON array')
            if any(not isinstance(a, dict) or a.get('type') not in {'Deploy','Retreat','Skill','SkillUsage','SkillDaemon'} for a in actions):
                raise ValueError('Only battle actions are allowed in resume')
            stage = parent['context']['stage_id']
            task = {'tasks':[{'type':'SingleStep','params':{'type':'copilot','subtype':'stage','details':{'stage_name':stage}}},
                {'type':'SingleStep','params':{'type':'copilot','subtype':'action','details':{'actions':actions}}}]}
            context = {**parent['context'],'kind':'resume','parent':args.parent}
            result = start_job(task,context,args.timeout)
        else:
            from .device.vision import Vision
            settings = Settings.load()
            if args.command in ('observe','verify'):
                # Read-only capture can run while our CLI worker is active.
                vision = Vision(settings, readonly=True)
                result = vision.observe(save=False) if getattr(args, 'no_save', False) else vision.observe()
                if args.command == 'verify':
                    result['outcome'] = verdict(result,args.expected_kills)
            else:
                with device_lock():
                    vision = Vision(settings, recovery=args.command in ('home', 'annihilation'))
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
        from .errors import result_exit
        status = result_exit(result, args.command, getattr(args, 'operation', None))
        if args.command == 'ui' and getattr(args, 'compact', False):
            from .device.ui import compact_batch
            output = compact_batch(result)
        else:
            output = result if getattr(args, 'full', False) else compact(result)
        if sys.stdout is not None:
            print(json.dumps(output,ensure_ascii=False,indent=2))
        if status:
            sys.exit(status)
    except Exception as error:
        if sys.stdout is None and args.command == '_daemon-worker':
            raise
        from .errors import error_code
        code, status = error_code(error)
        detail = {'error':str(error), 'error_code':code, 'next':'inspect_evidence'}
        if hasattr(error, 'owners'):
            detail.update(device_owners=error.owners, next='confirm_external_controller_then_close_its_idle_window',
                          automatic_process_termination=False)
        if sys.stdout is not None:
            print(json.dumps(detail,ensure_ascii=False))
        sys.exit(status)


if __name__ == '__main__':
    main()
