"""Native roguelike execution with a preserved current run and settlement stop."""
from copy import deepcopy
import json
from pathlib import Path
import time
from uuid import uuid4
from ..config import RUNS, write_json, option
from ..execution.core import execute_core
from ..execution.runner import device_lock, run_folder
from ..artifacts.retention import retention_scope
from ..execution.cancellation import check_cancel
from .roguelike_safety import prepare_entry, verify_battle_pause

THEMES = {'Phantom', 'Mizuki', 'Sami', 'Sarkaz', 'JieGarden', 'BlackFlow'}


def theme_entry_limit(execution):
    for event in execution.get('events', []):
        body = event.get('body', {})
        details = body.get('details') or {}
        task = str(details.get('task', ''))
        if body.get('what') == 'ExceededLimit' and task.rsplit('@', 1)[-1] == 'SelectTheme' \
                and (body.get('taskchain') == 'Roguelike' or 'Roguelike@SelectTheme' in body.get('pre_task', '')):
            return {'task': task, 'pre_task': body.get('pre_task'),
                    'exec_times': details.get('exec_times'), 'max_times': details.get('max_times')}
    return None


def task_plan(source=None, theme='JieGarden', times=None, startup=False, resume=False, *, mode=None):
    if source is not None:
        content = source if isinstance(source, dict) else json.loads(Path(source).read_text(encoding='utf-8-sig'))
        tasks = content.get('tasks') if isinstance(content, dict) else None
        if not isinstance(tasks, list) or any(not isinstance(t, dict) or t.get('type') not in ('StartUp', 'Roguelike') for t in tasks):
            raise ValueError('Use a task file containing StartUp and one Roguelike task')
        rogues = [t for t in tasks if t['type'] == 'Roguelike']
        if len(rogues) != 1 or 'variants' in rogues[0]:
            raise ValueError('Select one concrete Roguelike params object before starting the task')
        if (not isinstance(rogues[0].get('params', {}), dict)
                or rogues[0].get('enable', True) is not True or rogues[0].get('enabled', True) is not True):
            raise ValueError('Select one enabled Roguelike task with concrete params')
        params = deepcopy(rogues[0].get('params', {}))
        starts = [deepcopy(t) for t in tasks if t['type'] == 'StartUp']
    else:
        params = {'theme': theme, 'mode': 0, 'investment_enabled': False}
        starts = []
    params.setdefault('theme', theme)
    params.setdefault('mode', 0)
    if mode is not None:
        params['mode'] = mode
    if type(params['mode']) is not int or params['mode'] not in (0, 6, 7):
        raise ValueError('Managed Roguelike supports native modes 0, 6 and 7')
    if params['theme'] not in THEMES:
        raise ValueError('Select a supported roguelike theme')
    count = times if times is not None else params.get('starts_count', 1)
    if type(count) is not int or count < 1:
        raise ValueError('times requires a positive integer')
    params['starts_count'] = count
    if startup and not starts:
        starts = [{'type': 'StartUp', 'params': {'client_type': 'Official', 'start_game_enabled': True}}]
    return {'params': params, 'startup': [] if resume else starts if startup else [],
            'resume': resume, 'requested_runs': count,
            'watchdog': {'repeats': int(option('MAA_AGENT_WATCHDOG_REPEATS', 30)),
                         'seconds': float(option('MAA_AGENT_WATCHDOG_SECONDS', 90))},
            'recovery_attempts': int(option('MAA_AGENT_RECOVERY_ATTEMPTS', 8))}


def task_definitions(resource):
    directory = resource / 'tasks'
    sources = directory.rglob('*.json') if directory.is_dir() else [resource / 'tasks.json']
    definitions = {}
    for path in sources:
        if path.is_file():
            definitions.update(json.loads(path.read_text(encoding='utf-8-sig')))
    return definitions


def recovery_assets(resource, theme):
    definitions = task_definitions(resource)
    result = {}
    for key, name, default_roi in (
            ('roguelike_pass', 'Roguelike@GamePass', [350, 0, 600, 350]),
            ('roguelike_failed', 'Roguelike@MissionFailedFlag2', [350, 0, 600, 350]),
            ('roguelike_score', 'RoguelikeSettlementConfirm', [580, 590, 130, 130]),
            ('roguelike_start', 'Roguelike@StartExplore', [950, 470, 330, 250]),
            ('roguelike_continue', 'Roguelike@Continue', [950, 470, 330, 250])):
        native = definitions.get(theme + '@' + name, {})
        base = definitions.get(name, {})
        template = native.get('template', theme + '@' + name + '.png')
        result[key] = (template, native.get('roi', base.get('roi', default_roi)))
    result['roguelike_back'] = ('Roguelike@ExitThenAbandon.png', [0, 0, 320, 160])
    return result


def resume_routes(resource, theme):
    """Read the installed native Begin order, including explicit theme inheritance."""
    definitions = task_definitions(resource)

    def routes(name, visited):
        if name in visited:
            raise ValueError('upstream_format: cyclic native Begin inheritance')
        entry = definitions.get(name, {})
        if 'next' in entry:
            order = entry['next']
            if not isinstance(order, list) or any(not isinstance(node, str) for node in order):
                raise ValueError('upstream_format: installed Begin.next requires task expressions')
            return order
        visited = {*visited, name}
        if entry.get('baseTask'):
            return routes(entry['baseTask'], visited)
        if '@' in name:
            prefix, base = name.split('@', 1)
            return [prefix + ('' if node.startswith('#') else '@') + node for node in routes(base, visited)]
        raise ValueError('upstream_format: installed resources require Roguelike@Begin.next for safe resume')

    return routes(theme + '@Roguelike@Begin', set())


def resume_overlay(settings, folder, theme):
    """Preserve theme routing while blocking abandonment and fresh starts."""
    prefix = theme + '@'
    excluded_names = (
        'ExitThenAbandon', 'Abandon', 'StartExplore', 'StartExploreCD', 'ChooseDifficulty')
    excluded = {scope + 'Roguelike@' + name for scope in ('', prefix) for name in excluded_names}
    order = [prefix + 'Roguelike@' + name for name in ('GamePass', 'MissionFailedFlag2', 'Continue')]
    order += [node for node in resume_routes(settings.resource_root(), theme) if node not in excluded and node not in order]
    tasks = {prefix + 'Roguelike@Begin': {'algorithm': 'JustReturn', 'next': order}}
    tasks[prefix + 'Roguelike@Continue'] = {'next': [node for node in order if node != prefix + 'Roguelike@Continue']}
    for name in ('Roguelike@ExitThenAbandon', 'Roguelike@ExitThenAbandon_ToHardest', 'Roguelike@Abandon'):
        tasks[prefix + name] = {'action': 'DoNothing',
                                'next': [prefix + 'RoguelikeControlTaskPlugin-Stop']}
        tasks[name] = {'action': 'DoNothing', 'next': ['RoguelikeControlTaskPlugin-Stop']}
    overlay = Path(folder) / 'resume-resources'
    write_json(overlay / 'resource/tasks.json', tasks)
    return overlay


def entry_overlay(settings, folder, theme):
    """Navigate to a theme while retaining starts, continuations and abandon controls."""
    prefix = theme + '@'
    stop = [prefix + 'RoguelikeControlTaskPlugin-Stop']
    tasks = {prefix + 'Roguelike@Begin': {'algorithm': 'JustReturn', 'next': [
        prefix + 'Roguelike@Continue', prefix + 'Roguelike@StartExplore',
        prefix + 'Roguelike@ReturnButtons#next', prefix + 'Roguelike@ReturnConfirm',
        prefix + 'Roguelike@StartUpThemes#next']}}
    for name in ('Continue', 'StartExplore', 'ChooseDifficulty', 'ExitThenAbandon', 'ExitThenAbandon_ToHardest', 'Abandon'):
        for scope in ('', prefix):
            tasks[scope + 'Roguelike@' + name] = {'action': 'DoNothing', 'next': stop}
    overlay = Path(folder) / 'entry-resources'
    write_json(overlay / 'resource/tasks.json', tasks)
    return overlay


def stop_after_current(run_id):
    return request_stop(run_id, 'current')


def stop_after_battle(run_id):
    return request_stop(run_id, 'battle')


def request_stop(run_id, boundary):
    folder = run_folder(run_id)
    request = json.loads((folder / 'request.json').read_text(encoding='utf-8-sig'))
    if request.get('context', {}).get('kind') != 'roguelike':
        raise ValueError('Select an active managed Roguelike run')
    if boundary == 'battle' and 'plan' not in request:
        raise ValueError('managed_run_required: use the roguelike or daemon entry point for battle-boundary pauses')
    result = json.loads((folder / 'result.json').read_text(encoding='utf-8-sig'))
    if result.get('executor') not in ('queued', 'starting', 'running'):
        return {'run_id': run_id, 'executor': result.get('executor'), f'stop_after_{boundary}': 'already_stopped'}
    other = 'battle' if boundary == 'current' else 'current'
    (folder / f'stop-after-{other}').unlink(missing_ok=True)
    (folder / f'stop-after-{boundary}').touch()
    return {'run_id': run_id, f'stop_after_{boundary}': 'armed', 'next': 'poll'}


def run(settings, plan, stop_current=False, timeout=86400, *, folder=None, owns_lock=False, stop_battle=False):
    if stop_current and stop_battle:
        raise ValueError('Choose one stop boundary: current exploration or battle')
    folder = Path(folder) if folder is not None else RUNS / uuid4().hex
    if not owns_lock:
        with device_lock(), retention_scope(settings.data / 'debug'):
            return run(settings, plan, stop_current, timeout, folder=folder, owns_lock=True, stop_battle=stop_battle)
    marker = folder / 'stop-after-current'
    battle_marker = folder / 'stop-after-battle'
    cancellations = (folder / 'cancel',)
    result = {'run_id': folder.name, 'executor': 'running', 'game_result': 'unknown',
              'context': {'kind': 'roguelike', 'theme': plan['params']['theme'],
                          'mode': plan['params'].get('mode', 0), 'resume': plan['resume']},
              'requested_runs': plan['requested_runs'], 'phases': [], 'evidence_dir': str(folder)}
    write_json(folder / 'request.json', {'context': result['context'], 'plan': plan, 'timeout': timeout})
    write_json(folder / 'result.json', result)
    deadline = time.monotonic() + timeout
    def remaining_time():
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise TimeoutError('roguelike_timeout: current game retained')
        return seconds
    if stop_current:
        marker.touch()
    if stop_battle:
        battle_marker.touch()
    try:
        check_cancel(cancellations)
        if plan['startup']:
            from .recovery import recover
            preflight = recover(settings, 'home', plan['params']['theme'], owns_lock=True,
                                folder=folder / 'startup-recovery', cancel_paths=cancellations,
                                timeout=min(40, remaining_time()))
            result['startup_recovery'] = preflight
            if preflight['executor'] != 'completed':
                result.update(executor=preflight['executor'], error=preflight.get('error'))
                return result
            if preflight.get('status') == 'unclassified_current_page':
                from .recovery import game_running
                client = plan['startup'][0].get('params', {}).get('client_type', 'Official')
                if game_running(settings, client) is not False:
                    result.update(executor='error', error='startup_page_not_verified: running game retained; inspect or use --resume')
                    return result
            startup = execute_core(settings, plan['startup'], folder / 'startup', min(180, remaining_time()), cancel_paths=cancellations)
            result['phases'].append({'phase': 'startup', 'execution': startup})
            if startup['executor'] != 'completed':
                result.update(executor=startup['executor'], error='startup_failed: inspect the retained current game state')
                return result
        remaining, preserving, attempts, phase_index = plan['requested_runs'], plan['resume'], 0, 0
        at_boundary = False
        while remaining > 0:
            check_cancel(cancellations)
            phase = 'resume' if preserving else 'roguelike'
            phase_folder = folder / (phase if phase_index == 0 else f'{phase}-{phase_index}')
            control = {'stop_after_current': str(marker), 'watchdog': plan.get('watchdog', {'repeats': 30, 'seconds': 90})}
            control['stop_after_battle'] = str(battle_marker)
            if plan['params'].get('mode', 0) in (6, 7):
                control['max_runs'] = remaining
                control['at_exploration_boundary'] = at_boundary
                if at_boundary and marker.is_file():
                    result.update(executor='completed', stopped_after_current=True)
                    break
            entry = prepare_entry(settings, {**plan, 'resume': preserving}, phase_folder / 'entry',
                                  finished_exploration=at_boundary, cancel_paths=cancellations,
                                  timeout=min(120, remaining_time()))
            result.setdefault('entry_checks', []).append(entry)
            if entry.get('previous_completion') and preserving:
                result.setdefault('settlements', []).append(entry['previous_completion'])
                remaining -= 1
                preserving = False
                if remaining <= 0:
                    result.update(executor='completed', goal_status='existing_exploration_settled')
                    break
                phase = 'roguelike'
                phase_folder = folder / (phase if phase_index == 0 else f'{phase}-{phase_index}')
                control['max_runs'] = remaining
            if preserving:
                control['resource_overlay'] = str(resume_overlay(settings, phase_folder, plan['params']['theme']))
            if plan.get('boss_override'):
                control['resource_overlays'] = [plan['boss_override']]
                control['capture_settlement'] = True
                result['experimental_boss_override'] = plan['boss_override']
            result.update(executor='running', active_phase=phase, active_phase_dir=str(phase_folder),
                          progress_file=str(phase_folder / 'progress.json'),
                          logs={'native': str(phase_folder / 'debug/asst.log'), 'events': str(phase_folder / 'events.jsonl'),
                                'output': str(phase_folder / 'core.log')})
            write_json(folder / 'result.json', result)
            params = {**plan['params'], 'starts_count': 0 if preserving else remaining}
            execution = execute_core(settings, [{'type': 'Roguelike', 'params': params}], phase_folder, remaining_time(),
                                     cancel_paths=cancellations, control=control)
            result['phases'].append({'phase': phase, 'directory': str(phase_folder), 'execution': execution})
            at_boundary = execution.get('at_exploration_boundary', False)
            result.update(executor=execution['executor'], stopped_after_current=execution.get('stopped_after_current', False))
            if execution.get('mode_completion'):
                result.update(mode_completion=execution['mode_completion'], goal_status='native_objectives_completed')
            facts = execution.get('roguelike_settlements', [])
            result.setdefault('settlements', []).extend(facts)
            result.setdefault('settlement_images', []).extend(execution.get('settlement_images', []))
            remaining = max(0, remaining - len(facts))
            if execution.get('stopped_after_battle'):
                result['stopped_after_battle'] = True
                result['battle_pause'] = verify_battle_pause(settings, phase_folder, plan['params']['theme'],
                                                            cancel_paths=cancellations)
                if not result['battle_pause']['verified']:
                    result.update(executor='error', error=result['battle_pause']['error'])
                break
            if execution.get('mode_completion') or execution.get('stopped_after_current') or remaining == 0 or execution['executor'] == 'cancelled':
                break
            if preserving and facts and execution['executor'] == 'completed':
                preserving, phase_index = False, phase_index + 1
                continue
            if attempts < plan.get('recovery_attempts', 8):
                from .recovery import recover
                recovery = recover(settings, 'resume', plan['params']['theme'], owns_lock=True,
                                   folder=folder / f'recovery-{attempts + 1}', cancel_paths=cancellations,
                                   finished_exploration=at_boundary, timeout=min(40, remaining_time()))
                result.setdefault('recoveries', []).append(recovery)
                if recovery.get('executor') == 'cancelled':
                    raise InterruptedError('cancelled')
                if recovery.get('goal_status') == 'theme_entry_blocked':
                    result.update(executor='error', goal_status='theme_entry_blocked',
                                  error=recovery['error'], error_code='intervention_required',
                                  next='resume_or_finish_existing_theme')
                    break
                if recovery.get('recovered') and recovery['executor'] == 'completed':
                    attempts, phase_index, preserving = attempts + 1, phase_index + 1, not at_boundary
                    continue
            limit = theme_entry_limit(execution)
            if limit:
                result.update(executor='error', goal_status='theme_entry_blocked', theme_entry=limit,
                              error=f'theme_entry_blocked: entry retry limit reached for {plan["params"]["theme"]}; inspect an existing exploration or another entry restriction',
                              error_code='intervention_required', next='inspect_current_theme')
                break
            if not preserving and execution['executor'] == 'completed' and not execution.get('error'):
                result.update(goal_status='native_stopped_before_requested_count', next='inspect_native_stop')
                break
            result['error'] = execution.get('error') or 'resume_boundary_unverified: inspect the preserved exploration before continuing'
            result['next'] = 'inspect_then_resume'
            break
    except InterruptedError:
        result.update(executor='cancelled', game_stopped=False)
    except TimeoutError as error:
        result.update(executor='timed_out', error=str(error))
    except Exception as error:
        result.update(executor='error', error=str(error))
    finally:
        if result.get('settlements'):
            fact = result['settlements'][-1]
            passed = fact.get('boundary', {}).get('game_pass', fact['body'].get('details', {}).get('game_pass'))
            result['game_result'] = 'full_clear' if passed is True else 'failed' if passed is False else 'unknown'
        write_json(folder / 'result.json', result)
    return result
