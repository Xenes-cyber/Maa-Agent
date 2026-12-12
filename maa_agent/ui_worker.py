"""Bound single-shot SDK work inside a parent-owned device lease."""
from contextlib import nullcontext
import json
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4
from .config import ROOT, RUNS, Settings, write_json
from .runner import device_lock
from .storage import retention_scope
from .logio import ProcessLog


def single(settings, action, values, delay=0, timeout=60, *, recovery=False, theme='JieGarden', detail='full', folder=None):
    from .ui import coordinate_action
    from .ui_session import wait_seconds
    wait_seconds(delay)
    if type(timeout) is not int or timeout <= 0:
        raise ValueError('UI timeout requires positive seconds')
    if action in ('click', 'swipe'):
        values = [int(value) for value in values]
        coordinate_action(action, values)
    elif action == 'clickword':
        if len(values) != 1 or not str(values[0]).strip():
            raise ValueError('ui clickword requires one exact word')
    elif action != 'shot' or values:
        raise ValueError('Single UI operations use shot, click, swipe or clickword')
    folder = Path(folder) if folder is not None else RUNS / uuid4().hex
    fields = {name: str(getattr(settings, name)) if getattr(settings, name) is not None else None
              for name in ('cli', 'data', 'adb', 'device', 'profile', 'config')}
    fields['resources'] = str(settings.resource_root())
    with device_lock() if action != 'shot' else nullcontext(), retention_scope(settings.data / 'debug'):
        write_json(folder / 'request.json', {'context': {'kind': 'ui', 'action': action, 'recovery': recovery, 'theme': theme},
                                            'settings': fields, 'values': values, 'delay': delay, 'detail': detail})
        (folder / 'result.json').unlink(missing_ok=True)
        with ProcessLog(folder / 'worker.log') as log:
            process = subprocess.Popen([sys.executable, '-m', 'maa_agent', '_ui-worker', str(folder)], cwd=str(ROOT),
                                       env=settings.cli_environment(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            log.attach(process.stdout)
            deadline, finished, cancelled = time.monotonic() + timeout, None, False
            result = {}
            try:
                while process.poll() is None:
                    cancelled = (folder / 'cancel').exists()
                    if cancelled:
                        break
                    path = folder / 'result.json'
                    if path.is_file():
                        result = json.loads(path.read_text(encoding='utf-8-sig'))
                        if result.get('executor') != 'running' and finished is None:
                            finished = time.monotonic()
                    if time.monotonic() >= deadline or (finished is not None and time.monotonic() - finished >= 5):
                        break
                    time.sleep(.05)
            finally:
                terminated = process.poll() is None
                if terminated:
                    process.terminate()
                    try:
                        process.wait(2)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(2)
            path = folder / 'result.json'
            if path.is_file():
                result = json.loads(path.read_text(encoding='utf-8-sig'))
            if result.get('executor') not in ('completed', 'error'):
                result.update(executor='cancelled' if cancelled else 'error',
                              error='cancelled' if cancelled else 'ui_operation_not_verified: inspect the current game before another input',
                              input_status=result.get('input_status', 'not_sent'))
            result.update(run_id=folder.name, evidence_dir=str(folder), worker_terminated=terminated,
                          worker_exited=True, next='observe_before_next_input' if result.get('error') else 'inspect_result')
            write_json(folder / 'result.json', result)
            return result


def worker(folder):
    from .vision import Vision, wait
    from .ui import coordinate_action
    from .training import screen_action
    from .workflow import tap_text
    from .cancellation import check_cancel
    folder = Path(folder)
    request = json.loads((folder / 'request.json').read_text(encoding='utf-8-sig'))
    fields = request['settings']
    for key in ('cli', 'data', 'adb', 'config', 'resources'):
        fields[key] = Path(fields[key]) if fields.get(key) is not None else None
    result = {'executor': 'running', 'phase': 'initializing', 'input_status': 'not_sent'}
    current = None
    def publish():
        write_json(folder / 'result.json', result)
    publish()
    try:
        options = {'recovery': True, 'theme': request['context']['theme']} if request['context'].get('recovery') else {}
        current = Vision(Settings(**fields), readonly=request['context']['action'] == 'shot', **options)
        action, values = request['context']['action'], request['values']
        check_cancel((folder / 'cancel',))
        if action != 'shot':
            if action == 'clickword':
                before = current.observe(save=False)
                result['before'] = before
            result.update(phase='input', input_status='uncertain')
            publish()
            check_cancel((folder / 'cancel',))
            if action == 'clickword':
                tap_text(current, before, values[0])
            else:
                screen_action(current, coordinate_action(action, values))
            result['input_status'] = 'completed'
        result['phase'] = 'observing'
        publish()
        if request['delay']:
            time.sleep(request['delay'])
        observation = current.observe(evidence_dir=folder, name='after', detail=request.get('detail', 'full'))
        result.update(observation, executor='completed', phase='completed')
    except Exception as error:
        message = f'ui_operation_not_verified: {error}' if result['input_status'] == 'uncertain' else str(error)
        result.update(executor='error', error=message)
    finally:
        publish()
        if current is not None:
            try:
                wait(current.tasker.post_stop(), seconds=3)
                result['sdk_stopped'] = True
            except Exception as error:
                result['sdk_stop_error'] = str(error)
            publish()
