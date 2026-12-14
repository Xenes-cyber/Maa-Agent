"""Synchronous practice-to-real execution with agent-editable strategies."""
import json
from pathlib import Path
import time
from uuid import uuid4
from ..config import RUNS, write_json
from .copilot import copilot_request, stage_ids, metadata
from ..execution.runner import device_lock, execute
from ..device.state import stage_matches, verdict, button_matches
from ..artifacts.retention import retain_observation, retention_scope
from ..execution.cancellation import check_cancel


class ProxySaveWaiting(ValueError):
    def __init__(self, observation):
        super().__init__('auto_deploy_save_waiting_for_user: explicitly confirm the proxy overwrite')
        self.observation = observation


def confirm_proxy_save(vision, observation, approved, cancel_paths=()):
    from ..device.state import auto_deploy_save_prompt
    if not auto_deploy_save_prompt(observation.get('words', [])):
        raise ValueError('auto_deploy_save_not_verified: inspect the current save confirmation')
    if approved is not True:
        raise ProxySaveWaiting(observation)
    check_cancel(cancel_paths)
    vision.click_match({'box': [1167, 250, 25, 24], 'source': 'verified_proxy_save_layout'})
    for _ in range(8):
        time.sleep(.5)
        check_cancel(cancel_paths)
        current = vision.observe(save=False, detail='state')
        check_cancel(cancel_paths)
        if not auto_deploy_save_prompt(current.get('words', [])) and current['state'] != 'unknown':
            return {**current, 'auto_deploy_save': 'confirmed'}
    raise ValueError('auto_deploy_save_not_verified: confirmation remains pending; inspect before another input')


def save_auto_deploy(settings):
    from ..device.vision import Vision
    folder = RUNS / uuid4().hex
    result = {'run_id': folder.name, 'executor': 'running', 'evidence_dir': str(folder),
              'context': {'kind': 'save-auto-deploy'}}
    with device_lock(), retention_scope(settings.data / 'debug'):
        write_json(folder / 'request.json', {'context': result['context']})
        write_json(folder / 'result.json', result)
        try:
            check_cancel((folder / 'cancel',))
            vision = Vision(settings)
            before = vision.observe(evidence_dir=folder, name='before')
            result['before'] = before
            confirm_proxy_save(vision, before, True, (folder / 'cancel',))
            result['after'] = retain_observation(vision.observe(evidence_dir=folder, name='after'), folder, 'after')
            result.update(executor='completed', auto_deploy_save='confirmed', game_result=verdict(before))
        except InterruptedError:
            result.update(executor='cancelled', game_stopped=False)
        except Exception as error:
            result.update(executor='error', error=str(error), next='inspect_proxy_save_prompt')
        finally:
            write_json(folder / 'result.json', result)
    return result


def tap_text(vision, observation, text, min_x=0):
    if text in ('开始行动', '演习', '开始剧情'):
        words = button_matches(observation.get('words', []), text)
    else:
        from ..device.labels import matching
        words = matching(observation, [text], [min_x, 0, 1280 - min_x, 720], .85)
    words = [w for w in words if w['box'][0] + w['box'][2] / 2 >= min_x]
    if len(words) != 1:
        raise ValueError(f'Expected one visible {text} button; inspect the current game capture')
    vision.click_match(words[0])
    time.sleep(1)


def prepared_page(vision, folder, skip_story, allow_battle=False, detail='full'):
    cancellations = (folder / 'cancel', folder.parent / 'cancel')
    for _ in range(30):
        check_cancel(cancellations)
        observation = vision.observe(save=False, detail=detail)
        check_cancel(cancellations)
        if observation['state'] == 'formation' or (allow_battle and observation['state'] == 'in_battle'):
            return observation
        if observation['state'] == 'sanity_prompt':
            raise ValueError('sanity_prompt: inspect current sanity; medicine and stones remain disabled')
        if skip_story and observation['state'] in ('story', 'story_confirm', 'story_dialogue', 'video_resource_prompt'):
            vision.story_step(cancel_paths=cancellations)
        time.sleep(1)
    raise ValueError('formation_not_verified: inspect the game before starting a Copilot')


def dismiss_settlement(vision, folder, skip_story, timeout=60, require_transition=False, *, save_auto_deploy=False):
    from ..device.vision import wait
    deadline = time.monotonic() + timeout
    last_click = float('-inf')
    clicks = {}
    trace = []
    proxy_confirmed = False
    transitioned = not require_transition
    cancellations = (folder / 'cancel', folder.parent / 'cancel')
    while time.monotonic() < deadline:
        check_cancel(cancellations)
        observation = vision.observe(save=False, detail='state')
        check_cancel(cancellations)
        state = observation['state']
        trace.append(state)
        if state == 'auto_deploy_save_prompt':
            confirm_proxy_save(vision, observation, save_auto_deploy, cancellations)
            proxy_confirmed = True
            transitioned = True
            continue
        if state not in ('stage_ready', 'story_ready', 'navigable_page'):
            transitioned = True
        if state in ('stage_ready', 'story_ready', 'navigable_page') and transitioned:
            if proxy_confirmed:
                observation = {**observation, 'auto_deploy_save': 'confirmed'}
            write_json(folder / 'return.json', {'after': observation, 'states': trace})
            return observation
        if state in ('story', 'story_confirm', 'story_dialogue', 'video_resource_prompt'):
            if not skip_story:
                raise ValueError('story_waiting_for_user: finish the story before continuing the chain')
            vision.story_step(cancel_paths=cancellations)
        elif state in ('settlement', 'battle_report', 'reward'):
            if clicks.get(state, 0) < 3 and time.monotonic() - last_click >= 3:
                check_cancel(cancellations)
                wait(vision.controller.post_click(*( (640, 650) if state == 'reward' else (1200, 620))))
                clicks[state] = clicks.get(state, 0) + 1
                last_click = time.monotonic()
        elif state in ('in_battle', 'formation', 'sanity_prompt', 'failure'):
            raise ValueError(f'return_page_not_verified: observed {state}')
        time.sleep(.5)
    write_json(folder / 'return.json', {'states': trace, 'error': 'return_timeout'})
    raise TimeoutError('return_timeout: inspect the game loading, story or reward page')


def formation_reusable(document, observation):
    names = {w['text'].replace(' ', '') for w in observation.get('words', []) if w.get('score', 0) >= .7}
    required = [spec.get('name') for spec in document.get('opers', [])]
    groups = [set(spec.get('name') for spec in group.get('opers', [])) for group in document.get('groups', [])]
    selected = set(required) | set().union(*(group & names for group in groups)) if groups else set(required)
    count = len(required) + len(groups)
    verified = (observation['state'] == 'formation' and observation.get('formation_index') == 4
                and observation.get('formation_count') == count and set(required) <= names
                and all(len(group & names) == 1 for group in groups) and len(selected) == count)
    return {'verified': verified, 'formation_index': observation.get('formation_index'),
            'expected_count': count, 'observed_count': observation.get('formation_count'),
            'members': sorted(selected & names),
            'reason': 'squad_and_members_verified' if verified else 'squad_count_or_names_unconfirmed_rebuilding_formation'}


def settle(vision, folder, skip_story, seconds=90, *, save_auto_deploy=False):
    cancellations = (folder / 'cancel', folder.parent / 'cancel')
    check_cancel(cancellations)
    deadline = time.monotonic() + seconds
    after = vision.observe(save=False, detail='state')
    while after['state'] in ('unknown', 'in_battle', 'story', 'story_confirm', 'story_dialogue', 'video_resource_prompt') and time.monotonic() < deadline:
        check_cancel(cancellations)
        if skip_story and (after.get('story_available') or after['state'] in ('story_confirm', 'story_dialogue', 'video_resource_prompt')):
            vision.story_step(cancel_paths=cancellations)
        time.sleep(2)
        after = vision.observe(save=False, detail='state')
    check_cancel(cancellations)
    final = vision.observe(evidence_dir=folder, name='after')
    check_cancel(cancellations)
    if final['state'] == 'auto_deploy_save_prompt':
        final = confirm_proxy_save(vision, final, save_auto_deploy, cancellations)
    return retain_observation(final, folder, 'after')


def run_phase(settings, vision, document, folder, timeout, formation, skip_story, frame_interval=0, *, borrow_missing=False, save_auto_deploy=False):
    if borrow_missing and save_auto_deploy:
        raise ValueError('Support-assisted clearing and proxy recording use separate phases')
    folder.mkdir(parents=True, exist_ok=True)
    write_json(folder / 'copilot.json', document)
    task, _ = copilot_request(folder / 'copilot.json', formation=formation, document=document, borrow_missing=borrow_missing)
    def tick():
        cancellations = (folder / 'cancel', folder.parent / 'cancel')
        check_cancel(cancellations)
        if skip_story:
            vision.story_step(cancel_paths=cancellations)
    result = execute(settings, task, folder, timeout, on_tick=tick, capture=vision.capture, frame_interval=frame_interval,
                     cancel_paths=(folder.parent / 'cancel',))
    if result['executor'] != 'completed':
        return {**result, 'error': f'Copilot executor {result["executor"]}; inspect {folder / "cli.log"}'}
    try:
        options = {'save_auto_deploy': True} if save_auto_deploy else {}
        after = settle(vision, folder, skip_story, **options)
    except ProxySaveWaiting as pending:
        return {**result, 'executor': 'error', 'native_executor': result['executor'], 'after': pending.observation,
                'game_result': verdict(pending.observation), 'error': str(pending), 'next': 'save-auto-deploy'}
    return {**result, 'after': after, 'game_result': verdict(after)}


def verify_stage(observation, code, difficulty):
    if observation['state'] != 'stage_ready' or not stage_matches(code, observation.get('stage_text', [])):
        raise ValueError(f'stage_not_verified: expected {code}')
    actual = observation.get('difficulty')
    if actual is not None and actual != difficulty:
        raise ValueError(f'difficulty_mismatch: expected {difficulty}, observed {actual}')


def advance_stage(settings, code, path, practice_first=True, zero_ap=None,
                  difficulty='standard', formation=True, skip_story=True, timeout=2400,
                  vision=None, owns_lock=False, activity=None, stage_id=None, reuse_practice_formation=False,
                  frame_interval=0, navigation=None, startup=False, event=None, *, borrow_missing=False, save_auto_deploy=False):
    from ..device.vision import Vision
    import math
    if type(borrow_missing) is not bool or type(save_auto_deploy) is not bool:
        raise ValueError('Support and proxy-save permissions require explicit booleans')
    if borrow_missing and save_auto_deploy:
        raise ValueError('Choose support-assisted clearing or auto-deploy recording as separate goals')
    if borrow_missing and not formation:
        raise ValueError('Borrowing missing operators requires native automatic formation')
    if not math.isfinite(frame_interval) or (frame_interval != 0 and frame_interval < 2):
        raise ValueError('record-frames uses zero (disabled) or an interval of at least two seconds')
    if not owns_lock:
        with device_lock(), retention_scope(settings.data / 'debug'):
            return advance_stage(settings, code, path, practice_first, zero_ap, difficulty,
                                 formation, skip_story, timeout, vision or Vision(settings), True,
                                 activity, stage_id, reuse_practice_formation, frame_interval, navigation, startup, event,
                                 borrow_missing=borrow_missing, save_auto_deploy=save_auto_deploy)
    task, internal = copilot_request(path, formation=formation, borrow_missing=borrow_missing)
    run_id = uuid4().hex
    folder = RUNS / run_id
    context = {'kind': 'advance-stage', 'expected_stage': code, 'stage_id': internal,
               'difficulty': difficulty, 'practice_first': practice_first, 'zero_ap': zero_ap,
               'borrow_missing': borrow_missing, 'save_auto_deploy': save_auto_deploy}
    write_json(folder / 'request.json', {'context': context, 'timeout': timeout, 'task': task})
    result = {'run_id': run_id, 'context': context, 'executor': 'running', 'game_result': 'unknown',
              'evidence_dir': str(folder), 'resource_limits': {'medicine': 0, 'stone': 0}}
    write_json(folder / 'result.json', result)
    try:
        if navigation or startup or event:
            from .navigation import navigate
            result['navigation'] = navigate(settings, code, navigation, startup, event=event, vision=vision, owns_lock=True,
                                            cancel_paths=(folder / 'cancel',))
            if result['navigation']['executor'] == 'cancelled':
                raise InterruptedError('cancelled')
            if result['navigation']['executor'] != 'completed':
                raise ValueError('navigation_failed: inspect the separate startup/navigation phases')
        if skip_story:
            for _ in range(6):
                if not vision.story_step(cancel_paths=(folder / 'cancel',)):
                    break
                time.sleep(1)
        before = vision.open_stage(code, cancel_paths=(folder / 'cancel',))
        verify_stage(before, code, difficulty)
        if internal not in stage_ids(settings, code, activity=activity, stage_id=stage_id, observation=before, difficulty=difficulty):
            raise ValueError(f'Copilot stage {internal} differs from the selected activity/stage ID for {code}')
        result['before'] = retain_observation(before, folder, 'before')
        if before.get('ap_cost') is None and not button_matches(before.get('words', []), '演习'):
            tutorial = zero_ap is True and '-TR-' in code.upper()
            rows = metadata(settings) if not tutorial else []
            known_zero = any(m['stageId'] == internal and m.get('apCost', m.get('ap_cost')) == 0 for m in rows)
            if tutorial or known_zero:
                before = {**before, 'ap_cost': 0, 'ap_cost_source': 'tutorial_and_explicit_zero_ap' if tutorial else 'map_metadata'}
                result['zero_ap_evidence'] = before['ap_cost_source']
        if zero_ap is None:
            zero_ap = before.get('ap_cost') == 0 and not button_matches(before.get('words', []), '演习')
            result['context']['zero_ap'] = zero_ap
        if zero_ap:
            if before.get('ap_cost') != 0:
                raise ValueError('zero_ap_not_verified: explicitly confirmed zero cost is required')
        elif before.get('ap_cost') is None or before.get('sanity') is None:
            raise ValueError('sanity_not_verified: inspect the stage cost and current sanity')
        elif before['sanity'] < before['ap_cost']:
            raise ValueError('low_sanity: task stopped with medicine and stones disabled')
        if practice_first and not zero_ap:
            check_cancel((folder / 'cancel',))
            tap_text(vision, before, '演习')
            prepared_page(vision, folder, skip_story, detail='state')
            phase_options = {'frame_interval': frame_interval} if frame_interval else {}
            if borrow_missing:
                phase_options['borrow_missing'] = True
            practice = run_phase(settings, vision, task.document, folder / 'practice', timeout, formation, skip_story, **phase_options)
            result['practice'] = practice
            write_json(folder / 'result.json', result)
            if practice.get('error'):
                result.update(executor=practice['executor'], error=practice['error'],
                              after=practice.get('after'), game_result=practice.get('game_result', 'unknown'),
                              next=practice.get('next', 'inspect_practice'))
                return result
            if practice.get('game_result') != 'full_clear':
                raise ValueError('practice_not_three_stars: inspect or adapt the strategy before spending sanity')
            after = practice['after']
            if after['state'] != 'settlement':
                raise ValueError('practice_settlement_not_verified')
            dismiss_settlement(vision, folder / 'practice', skip_story)
            before = vision.open_stage(code, cancel_paths=(folder / 'cancel',))
            verify_stage(before, code, difficulty)
            if before.get('sanity') is None or before.get('ap_cost') is None or before['sanity'] < before['ap_cost']:
                raise ValueError('low_or_unknown_sanity_before_real: inspect the current stage')
        check_cancel((folder / 'cancel',))
        tap_text(vision, before, '开始行动', min_x=900)
        prepared = prepared_page(vision, folder, skip_story, allow_battle=bool(zero_ap and not formation),
                                 detail='full' if reuse_practice_formation and formation else 'state')
        real_formation = formation
        if reuse_practice_formation and result.get('practice', {}).get('game_result') == 'full_clear' and formation and not borrow_missing:
            result['formation_reuse'] = formation_reusable(task.document, prepared)
            real_formation = not result['formation_reuse']['verified']
        phase_options = {'frame_interval': frame_interval} if frame_interval else {}
        if borrow_missing:
            phase_options['borrow_missing'] = True
        if save_auto_deploy:
            phase_options['save_auto_deploy'] = True
        real = run_phase(settings, vision, task.document, folder / 'real', timeout, real_formation, skip_story, **phase_options)
        result.update(real=real, executor=real['executor'], game_result=real.get('game_result', 'unknown'), after=real.get('after'))
        if real.get('error'):
            result['error'] = real['error']
            result['next'] = real.get('next', 'inspect_real_result')
        elif real['game_result'] != 'full_clear':
            result['error'] = f'real_result_not_verified: {real["game_result"]}; inspect or adapt the strategy'
        if save_auto_deploy and not result.get('error'):
            result['settlement_return'] = dismiss_settlement(vision, folder / 'real', skip_story, save_auto_deploy=True)
    except InterruptedError:
        result.update(executor='cancelled', game_stopped=False)
    except Exception as error:
        result.update(executor='error', error=str(error), next='inspect_or_adapt')
        if isinstance(error, ProxySaveWaiting):
            result.update(after=error.observation, game_result=verdict(error.observation), next='save-auto-deploy')
        from ..artifacts.diagnostics import failure_evidence, now
        result['evidence'] = failure_evidence(settings, folder, now(), vision.capture)
    finally:
        write_json(folder / 'result.json', result)
    return result


def advance_story(settings, code, vision, skip_story=True, timeout=120, **options):
    folder = RUNS / uuid4().hex
    result = {'run_id': folder.name, 'context': {'kind': 'story', 'expected_stage': code},
              'executor': 'running', 'story_result': 'unknown', 'game_result': 'not_applicable', 'evidence_dir': str(folder)}
    write_json(folder / 'request.json', {'context': result['context']})
    write_json(folder / 'result.json', result)
    from ..artifacts.diagnostics import failure_evidence, now
    started = now()
    try:
        before = vision.open_stage(code, cancel_paths=(folder / 'cancel',))
        if before['state'] != 'story_ready' or not stage_matches(code, before.get('stage_text', [])):
            raise ValueError('story_stage_not_verified')
        check_cancel((folder / 'cancel',))
        tap_text(vision, before, '开始剧情', min_x=900)
        result['after'] = dismiss_settlement(vision, folder, skip_story, timeout, require_transition=True)
        result.update(executor='completed', story_result='completed')
    except InterruptedError:
        result.update(executor='cancelled', game_stopped=False)
    except Exception as error:
        result.update(executor='error', error=str(error))
        result['evidence'] = failure_evidence(settings, folder, started, vision.capture)
    write_json(folder / 'result.json', result)
    return result


def advance_chain(settings, manifest, from_stage=None, **options):
    from ..device.vision import Vision
    source = Path(manifest).resolve()
    entries = json.loads(source.read_text(encoding='utf-8-sig'))
    if not isinstance(entries, list) or not entries:
        raise ValueError('A chain is a nonempty array of {stage, file} entries')
    skipped = []
    if from_stage is not None:
        matches = [index for index, entry in enumerate(entries) if isinstance(entry, dict)
                   and str(entry.get('stage', '')).strip().upper() == from_stage.strip().upper()]
        if len(matches) != 1:
            raise ValueError(f'--from requires one unique stage in the manifest: {from_stage}; matches={len(matches)}')
        skipped, entries = entries[:matches[0]], entries[matches[0]:]
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict) or not isinstance(entry.get('stage'), str) or not entry['stage'].strip():
            raise ValueError(f'Chain entry {index} requires a stage string')
        if entry.get('type', 'battle') not in ('battle', 'story'):
            raise ValueError(f'Chain entry {index} type must be battle or story')
        if entry.get('type', 'battle') == 'battle' and (not isinstance(entry.get('file'), str) or not entry['file'].strip()):
            raise ValueError(f'Chain battle entry {index} requires a copilot file')
        for key in ('practice_first', 'zero_ap', 'formation', 'skip_story', 'reuse_practice_formation',
                    'borrow_missing', 'save_auto_deploy', 'startup'):
            value = entry.get(key, options.get(key))
            if value is not None and type(value) is not bool:
                raise ValueError(f'{key} requires a JSON boolean')
        borrow = entry.get('borrow_missing', options.get('borrow_missing', False))
        save = entry.get('save_auto_deploy', options.get('save_auto_deploy', False))
        formation = entry.get('formation', options.get('formation', True))
        if borrow and (save or not formation):
            raise ValueError('Support-assisted clearing uses automatic formation and a separate proxy-recording goal')
    results = []
    with device_lock(), retention_scope(settings.data / 'debug'):
        vision = Vision(settings)
        first_navigation = options.pop('navigation', None)
        first_startup = options.pop('startup', False)
        first_event = options.pop('event', None)
        for index, entry in enumerate(entries):
            stage_options = dict(options)
            for key in ('practice_first', 'zero_ap', 'difficulty', 'formation', 'skip_story', 'timeout',
                        'activity', 'stage_id', 'reuse_practice_formation', 'frame_interval', 'navigation', 'startup', 'event',
                        'borrow_missing', 'save_auto_deploy'):
                if key in entry:
                    stage_options[key] = entry[key]
            if index == 0:
                stage_options.setdefault('navigation', first_navigation)
                stage_options.setdefault('startup', first_startup)
                stage_options.setdefault('event', first_event)
            if stage_options.get('navigation'):
                route = Path(stage_options['navigation'])
                stage_options['navigation'] = route if route.is_absolute() else source.parent / route
            if entry.get('type', 'battle') == 'story' and (stage_options.get('navigation') or stage_options.get('startup') or stage_options.get('event')):
                from .navigation import navigate
                navigation_result = navigate(settings, entry['stage'], stage_options.pop('navigation', None),
                                             stage_options.pop('startup', False), event=stage_options.pop('event', None), vision=vision, owns_lock=True)
                if navigation_result['executor'] != 'completed':
                    results.append(navigation_result)
                    break
            if entry.get('type', 'battle') == 'story':
                stage_options['timeout'] = entry.get('timeout', 120)
                result = advance_story(settings, entry['stage'], vision, **stage_options)
            else:
                path = Path(entry['file'])
                result = advance_stage(settings, entry['stage'], path if path.is_absolute() else source.parent / path,
                                       vision=vision, owns_lock=True, **stage_options)
            results.append(result)
            succeeded = result['executor'] == 'completed' and (result.get('story_result') == 'completed' or result['game_result'] == 'full_clear')
            if not succeeded:
                break
            if entry.get('type', 'battle') != 'story':
                try:
                    proxy_options = {'save_auto_deploy': True} if stage_options.get('save_auto_deploy') else {}
                    dismiss_settlement(vision, Path(result['evidence_dir']), stage_options.get('skip_story', True), **proxy_options)
                except ProxySaveWaiting as pending:
                    result.update(executor='error', error=str(pending), after=pending.observation,
                                  game_result=verdict(pending.observation), next='save-auto-deploy')
                except InterruptedError:
                    result.update(executor='cancelled', game_stopped=False)
                except Exception as error:
                    result.update(executor='timed_out' if isinstance(error, TimeoutError) else 'error',
                                  error=str(error), next='inspect_return_page')
                else:
                    continue
                write_json(Path(result['evidence_dir']) / 'result.json', result)
                break
    completed = len(results) == len(entries) and all(r['executor'] == 'completed' and not r.get('error')
                    and (r.get('story_result') == 'completed' or r['game_result'] == 'full_clear') for r in results)
    result = {'stages': results, 'completed': completed}
    if from_stage is not None:
        result.update(from_stage=entries[0]['stage'], skipped_stages=[entry.get('stage') for entry in skipped if isinstance(entry, dict)],
                      completion_scope='selected_manifest_suffix')
    if not completed:
        result['error'] = (results[-1].get('error') if results else None) or 'Chain stopped at the last reported stage; inspect or adapt that strategy'
        if results and results[-1].get('next'):
            result['next'] = results[-1]['next']
    return result
