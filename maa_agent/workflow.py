"""Synchronous practice-to-real execution with agent-editable strategies."""
import json
from pathlib import Path
import time
from uuid import uuid4
from .config import RUNS, write_json
from .copilot import copilot_request, stage_ids
from .runner import device_lock, execute
from .state import stage_matches, verdict, button_matches
from .storage import retain_observation


def tap_text(vision, observation, text, min_x=0):
    if text in ('开始行动', '演习'):
        words = button_matches(observation.get('words', []), text)
    else:
        words = [w for w in observation.get('words', []) if w.get('score', 0) >= .85
                 and w['text'].replace(' ', '') == text and w['box'][0] >= min_x]
    words = [w for w in words if w['box'][0] + w['box'][2] / 2 >= min_x]
    if len(words) != 1:
        raise ValueError(f'Expected one visible {text} button; inspect the current game capture')
    vision.click_match(words[0])
    time.sleep(1)


def prepared_page(vision, folder, skip_story):
    for _ in range(12):
        if (folder / 'cancel').exists():
            raise InterruptedError('cancelled')
        observation = vision.observe(save=False)
        if observation['state'] == 'formation':
            return observation
        if observation['state'] == 'sanity_prompt':
            raise ValueError('sanity_prompt: inspect current sanity; medicine and stones remain disabled')
        if skip_story and observation['state'] in ('story', 'story_confirm', 'story_dialogue'):
            vision.story_step()
        else:
            time.sleep(1)
    raise ValueError('formation_not_verified: inspect the game before starting a Copilot')


def settle(vision, folder, skip_story, seconds=90):
    deadline = time.monotonic() + seconds
    after = vision.observe(save=False)
    while after['state'] in ('unknown', 'in_battle', 'story', 'story_confirm', 'story_dialogue') and time.monotonic() < deadline:
        if (folder / 'cancel').exists():
            raise InterruptedError('cancelled')
        if skip_story and (after.get('story_available') or after['state'] in ('story_confirm', 'story_dialogue')):
            vision.story_step()
        time.sleep(2)
        after = vision.observe(save=False)
    return retain_observation(vision.observe(evidence_dir=folder), folder, 'after')


def run_phase(settings, vision, document, folder, timeout, formation, skip_story):
    folder.mkdir(parents=True, exist_ok=True)
    write_json(folder / 'copilot.json', document)
    task, _ = copilot_request(folder / 'copilot.json', formation=formation, document=document)
    def tick():
        if (folder.parent / 'cancel').exists():
            raise InterruptedError('cancelled')
        if skip_story:
            vision.story_step()
    result = execute(settings, task, folder, timeout, on_tick=tick)
    if result['executor'] != 'completed':
        return {**result, 'error': f'Copilot executor {result["executor"]}; inspect {folder / "cli.log"}'}
    after = settle(vision, folder, skip_story)
    return {**result, 'after': after, 'game_result': verdict(after)}


def verify_stage(observation, code, difficulty):
    if observation['state'] != 'stage_ready' or not stage_matches(code, observation.get('stage_text', [])):
        raise ValueError(f'stage_not_verified: expected {code}')
    actual = observation.get('difficulty')
    if actual is not None and actual != difficulty:
        raise ValueError(f'difficulty_mismatch: expected {difficulty}, observed {actual}')


def advance_stage(settings, code, path, practice_first=True, zero_ap=None,
                  difficulty='standard', formation=True, skip_story=True, timeout=2400,
                  vision=None, owns_lock=False):
    from .vision import Vision
    if not owns_lock:
        with device_lock():
            return advance_stage(settings, code, path, practice_first, zero_ap, difficulty,
                                 formation, skip_story, timeout, vision or Vision(settings), True)
    task, internal = copilot_request(path, formation=formation)
    if internal not in stage_ids(settings, code):
        raise ValueError(f'Copilot stage {internal} differs from installed map IDs for {code}')
    run_id = uuid4().hex
    folder = RUNS / run_id
    context = {'kind': 'advance-stage', 'expected_stage': code, 'stage_id': internal,
               'difficulty': difficulty, 'practice_first': practice_first, 'zero_ap': zero_ap}
    write_json(folder / 'request.json', {'context': context, 'timeout': timeout, 'task': task})
    result = {'run_id': run_id, 'context': context, 'executor': 'running', 'game_result': 'unknown',
              'evidence_dir': str(folder), 'resource_limits': {'medicine': 0, 'stone': 0}}
    write_json(folder / 'result.json', result)
    try:
        if skip_story:
            for _ in range(6):
                if not vision.story_step():
                    break
                time.sleep(1)
        before = vision.open_stage(code)
        verify_stage(before, code, difficulty)
        result['before'] = retain_observation(before, folder, 'before')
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
            tap_text(vision, before, '演习')
            prepared_page(vision, folder, skip_story)
            practice = run_phase(settings, vision, task.document, folder / 'practice', timeout, formation, skip_story)
            result['practice'] = practice
            write_json(folder / 'result.json', result)
            if practice.get('game_result') != 'full_clear':
                raise ValueError('practice_not_three_stars: inspect or adapt the strategy before spending sanity')
            after = practice['after']
            if after['state'] != 'settlement':
                raise ValueError('practice_settlement_not_verified')
            from .vision import wait
            wait(vision.controller.post_click(1200, 620))
            time.sleep(2)
            before = vision.open_stage(code)
            verify_stage(before, code, difficulty)
            if before.get('sanity') is None or before.get('ap_cost') is None or before['sanity'] < before['ap_cost']:
                raise ValueError('low_or_unknown_sanity_before_real: inspect the current stage')
        if (folder / 'cancel').exists():
            raise InterruptedError('cancelled')
        tap_text(vision, before, '开始行动', min_x=900)
        prepared_page(vision, folder, skip_story)
        real = run_phase(settings, vision, task.document, folder / 'real', timeout, formation, skip_story)
        result.update(real=real, executor=real['executor'], game_result=real['game_result'], after=real.get('after'))
        if real.get('error'):
            result['error'] = real['error']
    except InterruptedError:
        result.update(executor='cancelled', game_stopped=False)
    except Exception as error:
        result.update(executor='error', error=str(error), next='inspect_or_adapt')
    finally:
        write_json(folder / 'result.json', result)
    return result


def advance_chain(settings, manifest, **options):
    from .vision import Vision
    source = Path(manifest).resolve()
    entries = json.loads(source.read_text(encoding='utf-8'))
    if not isinstance(entries, list) or not entries:
        raise ValueError('A chain is a nonempty array of {stage, file} entries')
    results = []
    with device_lock():
        vision = Vision(settings)
        for entry in entries:
            path = Path(entry['file'])
            stage_options = dict(options)
            for key in ('practice_first', 'zero_ap', 'difficulty', 'formation', 'skip_story', 'timeout'):
                if key in entry:
                    stage_options[key] = entry[key]
            for key in ('practice_first', 'zero_ap', 'formation', 'skip_story'):
                if key in stage_options and stage_options[key] is not None and type(stage_options[key]) is not bool:
                    raise ValueError(f'{key} requires a JSON boolean')
            result = advance_stage(settings, entry['stage'], path if path.is_absolute() else source.parent / path,
                                   vision=vision, owns_lock=True, **stage_options)
            results.append(result)
            if result['executor'] != 'completed' or result['game_result'] != 'full_clear':
                break
            from .vision import wait
            wait(vision.controller.post_click(1200, 620))
            time.sleep(2)
    completed = len(results) == len(entries) and all(r['game_result'] == 'full_clear' for r in results)
    result = {'stages': results, 'completed': completed}
    if not completed:
        result['error'] = 'Chain stopped at the last reported stage; inspect or adapt that strategy'
    return result
