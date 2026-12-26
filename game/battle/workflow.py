"""Synchronous practice-to-real execution with agent-editable strategies."""
import time
from pathlib import Path
from typing import TypedDict
from uuid import uuid4

from ..artifacts.observations import write_compact_result
from ..artifacts.retention import retain_observation, retention_scope
from ..artifacts.timeline import failure_frame_summary
from ..config import RUNS, read_json, write_json
from ..device.actions import stage_button, tap_text
from ..device.recognition.prompts import (
    ModalDismissals,
    auto_deploy_save_prompt,
    update_banner,
)
from ..device.state import button_matches, formation_counts, stage_matches, verdict
from ..errors import InterventionRequired, task_error
from ..execution.cancellation import check_cancel
from ..execution.ownership import device_lock
from ..execution.runner import (
    execute,
    process_owner,
    validate_frame_interval,
    validate_stall_timeout,
)
from ..operations.policy import enforce_auto_deploy_save, enforce_potion_expiry
from .copilot import copilot_request, execution_document, metadata, stage_ids
from .formation import slot_names
from .hard_stages import fixed_difficulty
from .preflight import prepare_chain
from .progress import ChainProgress


class PhaseOptions(TypedDict, total=False):
    frame_interval: float
    stall_timeout: float | None
    progress: ChainProgress
    borrow_missing: bool
    borrow_operator: str | None
    account: str | None
    sandbox: bool
    allow_avoid: bool
    save_auto_deploy: bool


class ProxySaveWaiting(InterventionRequired):
    def __init__(self, observation):
        super().__init__('auto_deploy_save_waiting_for_user: use save-auto-deploy --cancel to keep the existing team, '
                         'or save-auto-deploy with approval to overwrite it')
        self.observation = observation


def confirm_proxy_save(vision, observation, approved, cancel_paths=()):
    if observation.get('failure_observed') or observation.get('settlement_conflict'):
        raise InterventionRequired('auto_deploy_save_not_verified: failure was observed before proxy save prompt')
    if not auto_deploy_save_prompt(observation.get('words', [])):
        raise InterventionRequired('auto_deploy_save_not_verified: inspect the current save confirmation')
    policy_mode = enforce_auto_deploy_save(approved is True)
    if approved is not True:
        if policy_mode == 'deny':
            closed = dismiss_proxy_save(vision, observation, cancel_paths)
            return {**closed, 'auto_deploy_save': 'denied_by_policy'}
        raise ProxySaveWaiting(observation)
    check_cancel(cancel_paths)
    vision.click_match({'box': [1167, 250, 25, 24], 'source': 'verified_proxy_save_layout'})
    return _wait_proxy_save(vision, 'confirmed', cancel_paths)


def dismiss_proxy_save(vision, observation, cancel_paths=()):
    if observation.get('state') != 'auto_deploy_save_prompt' or not auto_deploy_save_prompt(observation.get('words', [])):
        raise InterventionRequired('auto_deploy_save_not_verified: inspect the current save confirmation')
    check_cancel(cancel_paths)
    # The left X and right check mark share the same row in the 1280x720 results panel.
    vision.click_match({'box': [966, 250, 25, 24], 'source': 'verified_proxy_cancel_layout'})
    return _wait_proxy_save(vision, 'cancelled', cancel_paths)


def _proxy_prompt_closed(observation):
    return (observation['state'] not in ('unknown', 'auto_deploy_save_prompt')
            and not auto_deploy_save_prompt(observation.get('words', [])))


def _wait_proxy_save(vision, choice, cancel_paths):
    for _ in range(8):
        time.sleep(.5)
        check_cancel(cancel_paths)
        current = vision.observe(save=False, detail='state')
        check_cancel(cancel_paths)
        if _proxy_prompt_closed(current):
            return {**current, 'auto_deploy_save': choice}
    raise InterventionRequired('auto_deploy_save_not_verified: confirmation remains pending; inspect before another input')


def save_auto_deploy(settings, *, cancel=False):
    from ..device.vision import Vision
    if not cancel:
        enforce_auto_deploy_save(True)
    folder = RUNS / uuid4().hex
    result = {'run_id': folder.name, 'executor': 'running', 'evidence_dir': str(folder),
              'context': {'kind': 'save-auto-deploy'}}
    if cancel:
        result['context']['cancel'] = True
    with device_lock(settings), retention_scope(settings.data / 'debug'):
        write_json(folder / 'request.json', {'context': result['context'], 'owner': process_owner()})
        write_compact_result(folder, result)
        try:
            check_cancel((folder / 'cancel',))
            vision = Vision(settings)
            before = vision.observe(evidence_dir=folder, name='before')
            result['before'] = before
            if cancel:
                choice = dismiss_proxy_save(vision, before, (folder / 'cancel',))
            else:
                choice = confirm_proxy_save(vision, before, True, (folder / 'cancel',))
            result['after'] = retain_observation(vision.observe(evidence_dir=folder, name='after'), folder, 'after')
            if cancel and not _proxy_prompt_closed(result['after']):
                raise InterventionRequired('auto_deploy_save_not_verified: inspect the final screen before another input')
            result.update(executor='completed', auto_deploy_save=choice['auto_deploy_save'], game_result=verdict(before))
        except InterruptedError:
            result.update(executor='cancelled', game_stopped=False)
        except Exception as error:
            result.update(executor='error', **task_error(error), next='inspect_proxy_save_prompt')
        finally:
            write_compact_result(folder, result)
    return result


def prepared_page(vision, folder, skip_story, allow_battle=False, detail='full', *, cancel_paths=()):
    cancellations = (folder / 'cancel', folder.parent / 'cancel', *cancel_paths)
    for _ in range(30):
        check_cancel(cancellations)
        observation = vision.observe(save=False, detail=detail)
        check_cancel(cancellations)
        if observation['state'] == 'formation' and update_banner(observation.get('words', [])):
            time.sleep(1)
            continue
        if observation['state'] == 'formation' or (allow_battle and observation['state'] == 'in_battle'):
            return observation
        if observation['state'] == 'sanity_prompt':
            raise ValueError('sanity_prompt: inspect current sanity; medicine and stones remain disabled')
        if skip_story and observation['state'] in ('story', 'story_confirm', 'story_dialogue', 'video_resource_prompt'):
            vision.story_step(cancel_paths=cancellations)
        time.sleep(1)
    raise InterventionRequired('formation_not_verified: inspect the game before starting a Copilot')


def dismiss_settlement(vision, folder, skip_story, timeout=60, require_transition=False, *, save_auto_deploy=False, cancel_paths=()):
    from ..device.vision import try_recover_non_battle, wait
    deadline = time.monotonic() + timeout
    last_click = float('-inf')
    clicks = {}
    trace = []
    proxy_confirmed = False
    transitioned = not require_transition
    cancellations = (folder / 'cancel', folder.parent / 'cancel', *cancel_paths)
    dismissals = ModalDismissals([])
    relogin_seen = False
    home_confirmations = 0
    while time.monotonic() < deadline:
        check_cancel(cancellations)
        observation = vision.observe(save=False, detail='state')
        check_cancel(cancellations)
        state = observation['state']
        trace.append(state)
        if try_recover_non_battle(vision, observation, dismissals, cancel_paths=cancellations):
            transitioned = True
            if any(act in dismissals.actions for act in ('login_expired', 'login_title', 'data_sync_prompt')):
                relogin_seen = True
            home_confirmations = 0
            continue
        if state != 'home':
            home_confirmations = 0
        if state == 'auto_deploy_save_prompt':
            choice = confirm_proxy_save(vision, observation, save_auto_deploy, cancellations)
            proxy_confirmed = choice.get('auto_deploy_save') == 'confirmed'
            transitioned = True
            continue
        if state not in ('stage_ready', 'story_ready', 'navigable_page'):
            transitioned = True
        if state in ('stage_ready', 'story_ready', 'navigable_page') and transitioned:
            if proxy_confirmed:
                observation = {**observation, 'auto_deploy_save': 'confirmed'}
            write_json(folder / 'return.json', {'after': observation, 'states': trace})
            return observation
        if state == 'home' and relogin_seen and transitioned:
            home_confirmations += 1
            if home_confirmations >= 2:
                if proxy_confirmed:
                    observation = {**observation, 'auto_deploy_save': 'confirmed'}
                observation = {**observation, 'relogin_recovered': True}
                write_json(folder / 'return.json', {'after': observation, 'states': trace})
                return observation
        if state in ('story', 'story_confirm', 'story_dialogue', 'video_resource_prompt'):
            if not skip_story:
                raise InterventionRequired('story_waiting_for_user: finish the story before continuing the chain')
            vision.story_step(cancel_paths=cancellations)
        elif state in ('settlement', 'battle_report', 'reward'):
            # First-clear rewards, medals and module unlocks can arrive in succession.
            limit = 5 if state == 'reward' else 3
            if clicks.get(state, 0) < limit and time.monotonic() - last_click >= 3:
                check_cancel(cancellations)
                target = (640, 650) if state == 'reward' else (1200, 620)
                wait(vision.controller.post_click(*target))
                clicks[state] = clicks.get(state, 0) + 1
                last_click = time.monotonic()
        elif state in ('in_battle', 'formation', 'sanity_prompt', 'failure'):
            raise InterventionRequired(f'return_page_not_verified: observed {state}')
        time.sleep(.5)
    write_json(folder / 'return.json', {'states': trace, 'error': 'return_timeout'})
    raise TimeoutError('return_timeout: inspect the game loading, story or reward page')


def formation_reusable(document, observation):
    required = [spec.get('name') for spec in document.get('opers', [])]
    groups = [set(spec.get('name') for spec in group.get('opers', [])) for group in document.get('groups', [])]
    count = len(required) + len(groups)
    observed = observation.get('formation_count')
    words = observation.get('words', [])
    cards, unresolved = slot_names(words)
    names = set().union(*cards.values())
    occupied = observation.get('formation_occupied_slots', [])
    empty = observation.get('formation_empty_slots')
    count_verified = (type(observed) is int and observed == count > 0
                      and not observation.get('formation_unknown_slots')
                      and not observation.get('formation_unknown_slot_texts')
                      and 'conflict' not in (observation.get('formation_count_source') or '')
                      and observation.get('formation_ocr_count', count) == observation.get('formation_slot_count', count) == count
                      and formation_counts(words) <= {count})
    cards_verified = (not unresolved and len(occupied) == len(cards) == len(names) == count
                      and set(occupied) == cards.keys() <= set(range(12))
                      and (empty is None or set(empty) == set(range(12)) - cards.keys())
                      and all(len(labels) == 1 for labels in cards.values()))
    selected = set(required).union(*(group & names for group in groups))
    verified = (observation['state'] == 'formation' and observation.get('formation_index') == 4
                and not observation.get('formation_support_occupied')
                and count_verified and cards_verified and set(required) <= names
                and all(len(group & names) == 1 for group in groups) and len(selected) == count)
    return {'verified': verified, 'formation_index': observation.get('formation_index'),
            'expected_count': count, 'observed_count': observed,
            'members': sorted(selected & names),
            'reason': 'squad_and_members_verified' if verified else 'squad_count_or_names_unconfirmed_rebuilding_formation'}


def settle(vision, folder, skip_story, seconds=90, *, save_auto_deploy=False, cancel_paths=()):
    cancellations = (folder / 'cancel', folder.parent / 'cancel', *cancel_paths)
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
    frames = [after, final]
    settlement = ('settlement', 'auto_deploy_save_prompt')
    changing = (after['state'] in settlement and final['state'] in settlement
                and after.get('stars') != final.get('stars'))
    # Both initial reads can precede the star-lighting animation. Confirm a
    # dark row after a delay, without treating it as an explicit failure banner.
    if changing or (final['state'] == 'settlement' and final.get('stars') == 0 and after['state'] != 'failure'):
        for _ in range(3):
            time.sleep(.6 if final.get('stars') == 0 else .3)
            check_cancel(cancellations)
            final = vision.observe(evidence_dir=folder, name='after')
            check_cancel(cancellations)
            frames.append(final)
            if final['state'] == 'failure':
                break
            if (final['state'] in settlement and final.get('stars') in (0, 2, 3)
                    and frames[-2]['state'] in settlement and final['stars'] == frames[-2].get('stars')):
                break
        else:
            raise InterventionRequired('settlement_stars_not_verified: inspect the changing star readings')
    # Failure ends the wait, but the banner can fade before the retained frame.
    failure = next((frame for frame in frames if frame['state'] == 'failure'), None)
    if failure:
        conflict = any(frame.get('stars') in (2, 3) for frame in frames)
        final = {**final, 'failure_observed': True, 'failure_evidence': failure,
                 'settlement_conflict': conflict, 'outcome': 'unknown' if conflict else 'failed'}
    elif final['state'] == 'auto_deploy_save_prompt':
        final = confirm_proxy_save(vision, final, save_auto_deploy, cancellations)
    return retain_observation(final, folder, 'after')


def _with_failure_summary(folder, outcome):
    if outcome.get('executor') != 'completed' or outcome.get('game_result') not in ('full_clear', 'cleared'):
        summary = failure_frame_summary(folder)
        if summary is not None:
            return {**outcome, 'failure_frame_summary': summary}
    return outcome


def run_phase(settings, vision, document, folder, timeout, formation, skip_story, frame_interval: float = 0, *,
              stall_timeout: float | None = None, borrow_missing=False, borrow_operator=None, account=None,
              sandbox=False, allow_avoid=False, save_auto_deploy=False, progress=None):
    from .sandbox import apply_sandbox_after

    if borrow_operator is not None:
        borrow_missing = True
    if borrow_missing and save_auto_deploy:
        raise ValueError('Support-assisted clearing and proxy recording use separate phases')
    if sandbox and save_auto_deploy:
        raise ValueError('Sandbox simulation does not record Auto Deploy')
    enforce_auto_deploy_save(bool(save_auto_deploy))
    folder.mkdir(parents=True, exist_ok=True)
    task, internal = copilot_request(
        folder / 'copilot.json', formation=formation, document=document,
        borrow_missing=borrow_missing, borrow_operator=borrow_operator, account=account,
        sandbox=sandbox, allow_avoid=allow_avoid,
    )
    write_json(folder / 'copilot.json', task.document)
    parents = (folder.parent / 'cancel', *(progress.cancel_paths if progress else ()))
    def tick():
        cancellations = (folder / 'cancel', *parents)
        check_cancel(cancellations)
        if skip_story:
            return vision.story_step(cancel_paths=cancellations)
        return False
    capture = vision.capture_battle if frame_interval else vision.capture
    result = execute(settings, task, folder, timeout, on_tick=tick, capture=capture, frame_interval=frame_interval,
                     cancel_paths=parents, stall_timeout=stall_timeout)
    if result['executor'] != 'completed':
        return _with_failure_summary(folder, {**result, 'error': f'Copilot executor {result["executor"]}; inspect {folder / "cli.log"}'})
    try:
        options = {'save_auto_deploy': True} if save_auto_deploy else {}
        if progress:
            progress.phase('practice_settlement' if folder.name == 'practice' else 'settlement')
            options['cancel_paths'] = progress.cancel_paths
        after = settle(vision, folder, skip_story, **options)
    except ProxySaveWaiting as pending:
        return _with_failure_summary(folder, {**result, 'executor': 'error', 'native_executor': result['executor'], 'after': pending.observation,
                'game_result': verdict(pending.observation), 'error': str(pending), 'next': 'save-auto-deploy'})
    updated = apply_sandbox_after(after, executor=result['executor'],
                                  sandbox=sandbox or str(internal).endswith('#s'))
    if updated is not after:
        after = retain_observation(updated, folder, 'after')
    return _with_failure_summary(folder, {**result, 'after': after, 'game_result': verdict(after)})


def verify_stage(observation, code, difficulty):
    if observation['state'] != 'stage_ready' or not stage_matches(code, observation.get('stage_text', [])):
        raise InterventionRequired(f'stage_not_verified: expected {code}')
    actual = observation.get('difficulty')
    if actual == 'conflict':
        raise InterventionRequired('difficulty_not_verified: the stage header readings disagree')
    if actual is not None and actual != difficulty:
        raise ValueError(f'difficulty_mismatch: expected {difficulty}, observed {actual}')


def verify_stage_button(page, code, difficulty, text='演习'):
    verify_stage(page, code, difficulty)
    if text == '演习' and page.get('difficulty') is None and difficulty != 'standard' and not fixed_difficulty(code):
        raise InterventionRequired('difficulty_not_verified')
    return stage_button(page, text)['box']


def _verify_bound_stage(settings, page, context):
    code, internal = context['expected_stage'], context['stage_id']
    sandbox = bool(context.get('sandbox')) or str(internal).endswith('#s')
    if internal not in stage_ids(settings, code, observation=page, stage_id=internal,
                                 difficulty=context['difficulty'], sandbox=sandbox):
        raise InterventionRequired(f'stage_id_not_verified: expected {internal} for {code}')


def confirm_stage_button(settings, vision, folder, page, context, text, cancel_paths):
    """Require a fresh, stable target on the same map before either kind of stage input."""
    code, difficulty = context['expected_stage'], context['difficulty']
    first = verify_stage_button(page, code, difficulty, text)
    check_cancel(cancel_paths)
    confirm = vision.observe(evidence_dir=folder, name='confirm' if text == '演习' else 'confirm-real')
    check_cancel(cancel_paths)
    second = verify_stage_button(confirm, code, difficulty, text)
    if any(abs(a - b) > 6 for a, b in zip(first, second, strict=True)):
        error = 'practice_button_not_verified' if text == '演习' else 'start_button_not_verified'
        raise InterventionRequired(f'{error}: position changed')
    _verify_bound_stage(settings, confirm, context)
    return confirm


def _check_stage_cost(settings, before, result, *, allow_expiring_potion=False):
    # The original frame in result['before'] stays intact when metadata supplies the cost.
    context = result['context']
    code, internal, zero_ap = context['expected_stage'], context['stage_id'], context['zero_ap']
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
            raise InterventionRequired('zero_ap_not_verified: explicitly confirmed zero cost is required')
    elif before.get('ap_cost') is None or before.get('sanity') is None:
        raise InterventionRequired('sanity_not_verified: inspect the stage cost and current sanity')
    elif before['sanity'] < before['ap_cost'] and not allow_expiring_potion:
        raise ValueError('low_sanity: task stopped with medicine and stones disabled')
    return before, zero_ap


def _call_open_stage(vision, code, *, cancel_paths=(), difficulty=None):
    if difficulty is None:
        return vision.open_stage(code, cancel_paths=cancel_paths)
    try:
        return vision.open_stage(code, cancel_paths=cancel_paths, difficulty=difficulty)
    except TypeError:
        return vision.open_stage(code, cancel_paths=cancel_paths)


def _open_stage_with_recovery(settings, vision, folder, code, *, cancel_paths=(),
                              difficulty=None, navigation=None, event=None):
    """Open stage on the current map, or re-enter its chapter/event if relogin dropped to home."""
    try:
        return _call_open_stage(vision, code, cancel_paths=cancel_paths, difficulty=difficulty)
    except InterventionRequired as error:
        if not str(error).startswith('chapter_map_not_verified:'):
            raise
        if navigation or event:
            from .navigation import navigate
            recovered = navigate(settings, code, navigation, False, event=event, difficulty=difficulty,
                                 vision=vision, owns_lock=True, cancel_paths=cancel_paths)
            if recovered['executor'] == 'cancelled':
                raise InterruptedError('cancelled') from None
            if recovered['executor'] == 'timed_out':
                raise TimeoutError('navigation_timeout: inspect post-relogin navigation') from None
            if recovered['executor'] != 'completed':
                raise ValueError(recovered.get('error') or 'navigation_failed: inspect post-relogin navigation') from None
            return recovered['after']
        from .navigation import _select_main_chapter, parse_main_chapter
        chapter = parse_main_chapter(code)
        if chapter is None:
            raise
        _select_main_chapter(settings, vision, chapter, folder / 'chapter-recovery', cancel_paths)
        return _call_open_stage(vision, code, cancel_paths=cancel_paths, difficulty=difficulty)


def _reopen_after_practice(settings, vision, folder, context, skip_story, practice, *,
                           allow_expiring_potion=False, navigation=None, event=None, cancel_paths=()):
    if practice.get('game_result') != 'full_clear':
        raise ValueError('practice_not_three_stars: inspect or adapt the strategy before spending sanity')
    after = practice['after']
    if after['state'] != 'settlement' or verdict(after) != 'full_clear':
        raise InterventionRequired('practice_settlement_not_verified')
    dismiss_settlement(vision, folder / 'practice', skip_story, cancel_paths=cancel_paths)
    code, difficulty = context['expected_stage'], context['difficulty']
    before = _open_stage_with_recovery(
        settings, vision, folder, code,
        cancel_paths=(folder / 'cancel', *cancel_paths),
        difficulty=difficulty, navigation=navigation, event=event,
    )
    verify_stage(before, code, difficulty)
    _verify_bound_stage(settings, before, context)
    if before.get('sanity') is None or before.get('ap_cost') is None or (
            before['sanity'] < before['ap_cost'] and not allow_expiring_potion):
        raise ValueError('low_or_unknown_sanity_before_real: inspect the current stage')
    return before


def _record_battle_result(result, real):
    result.update(real=real, executor=real['executor'], game_result=real.get('game_result', 'unknown'), after=real.get('after'))
    if real.get('failure_frame_summary') is not None:
        result['failure_frame_summary'] = real['failure_frame_summary']
    if real.get('error'):
        result['error'] = real['error']
        result['next'] = real.get('next', 'inspect_real_result')
    elif real['game_result'] != 'full_clear':
        result['error'] = f'real_result_not_verified: {real["game_result"]}; inspect or adapt the strategy'


def advance_stage(settings, code, path, practice_first=True, zero_ap=None,
                  difficulty='standard', formation=True, skip_story=True, timeout=2400,
                  vision=None, owns_lock=False, activity=None, stage_id=None, reuse_practice_formation=False,
                  frame_interval: float = 0, navigation=None, startup=False, event=None, *, borrow_missing=False,
                  borrow_operator=None, account=None, sandbox=False, sandbox_lv1='auto', sandbox_lv2='auto',
                  sandbox_skip_scored=True, stall_timeout: float | None = None,
                  potion_max_expiry_days: int | None = None, allow_avoid=False, save_auto_deploy=False,
                  document=None, progress=None, folder=None):
    from ..artifacts.diagnostics import failure_evidence, now
    from ..device.vision import Vision
    from .potions import consume_expiring_potions_and_start
    from .sandbox import prepare_sandbox_stage, validate_sandbox_options

    if type(borrow_missing) is not bool or type(save_auto_deploy) is not bool:
        raise ValueError('Support and proxy-save permissions require explicit booleans')
    enforce_auto_deploy_save(save_auto_deploy)
    checked_potion_days = enforce_potion_expiry(potion_max_expiry_days)
    checked_stall = validate_stall_timeout(stall_timeout)
    validate_sandbox_options(sandbox, sandbox_lv1, sandbox_lv2, sandbox_skip_scored,
                             save_auto_deploy=save_auto_deploy)
    if borrow_operator is not None:
        if not isinstance(borrow_operator, str) or not borrow_operator.strip():
            raise ValueError('borrow_operator requires a non-empty operator name')
        borrow_operator = borrow_operator.strip()
        borrow_missing = True
    if account is not None:
        if not isinstance(account, str) or not account.strip():
            raise ValueError('account requires a non-empty account key')
        account = account.strip()
    if borrow_missing and save_auto_deploy:
        raise ValueError('Choose support-assisted clearing or auto-deploy recording as separate goals')
    if borrow_missing and not formation:
        raise ValueError('Borrowing missing operators requires native automatic formation')
    validate_frame_interval(frame_interval)
    if not owns_lock:
        # Freeze the checked document before connecting, as for a background stage.
        document = execution_document(document if document is not None else read_json(Path(path)),
                                      borrow_operator=borrow_operator, allow_avoid=allow_avoid)
        with device_lock(settings), retention_scope(settings.data / 'debug'):
            return advance_stage(settings, code, path, practice_first, zero_ap, difficulty,
                                 formation, skip_story, timeout, vision or Vision(settings), True,
                                 activity, stage_id, reuse_practice_formation, frame_interval, navigation, startup, event,
                                 borrow_missing=borrow_missing, borrow_operator=borrow_operator, account=account,
                                 sandbox=sandbox, sandbox_lv1=sandbox_lv1, sandbox_lv2=sandbox_lv2,
                                 sandbox_skip_scored=sandbox_skip_scored, stall_timeout=checked_stall,
                                 potion_max_expiry_days=checked_potion_days, allow_avoid=allow_avoid,
                                 save_auto_deploy=save_auto_deploy, document=document, progress=progress, folder=folder)
    if vision is None:
        raise ValueError('A locked stage advance requires an active observer')
    started = now()
    task, internal = copilot_request(
        path, formation=formation, borrow_missing=borrow_missing, borrow_operator=borrow_operator,
        account=account, sandbox=sandbox, allow_avoid=allow_avoid, document=document,
    )
    folder = folder or RUNS / uuid4().hex
    run_id = folder.name
    effective_difficulty = 'adverse' if sandbox else difficulty
    context = {'kind': 'advance-stage', 'expected_stage': code, 'stage_id': internal,
               'difficulty': effective_difficulty, 'practice_first': False if sandbox else practice_first,
               'zero_ap': True if sandbox else zero_ap,
               'borrow_missing': borrow_missing, 'save_auto_deploy': save_auto_deploy}
    if borrow_operator:
        context['borrow_operator'] = borrow_operator
    if account:
        context['account'] = account
    if checked_stall is not None:
        context['stall_timeout'] = checked_stall
    if checked_potion_days is not None:
        context['potion_max_expiry_days'] = checked_potion_days
    if allow_avoid:
        context['allow_avoid'] = True
    if sandbox:
        context.update(sandbox=True, sandbox_lv1=sandbox_lv1, sandbox_lv2=sandbox_lv2,
                       sandbox_skip_scored=sandbox_skip_scored)
    parent_paths = progress.cancel_paths if progress else ()
    if progress:
        context['parent'] = progress.run_id
    limits_meta: dict = ({'medicine': 'expiring_only', 'max_expiry_days': checked_potion_days, 'stone': 0}
                         if checked_potion_days is not None else {'medicine': 0, 'stone': 0})
    write_json(folder / 'request.json', {'context': context, 'timeout': timeout, 'task': task, 'owner': process_owner()})
    result = {'run_id': run_id, 'context': context, 'executor': 'running', 'game_result': 'unknown',
              'evidence_dir': str(folder), 'resource_limits': limits_meta}
    write_compact_result(folder, result)
    cancellations = (folder / 'cancel', *parent_paths)
    try:
        if progress:
            progress.phase('opening', run_id=run_id)
        check_cancel(cancellations)
        if navigation or startup or event:
            from .navigation import navigate
            result['navigation'] = navigate(settings, code, navigation, startup, event=event, vision=vision, owns_lock=True,
                                            cancel_paths=cancellations, progress=progress)
            if result['navigation']['executor'] == 'cancelled':
                raise InterruptedError('cancelled')
            if result['navigation']['executor'] == 'timed_out':
                raise TimeoutError('navigation_timeout: inspect startup/navigation phases')
            if result['navigation']['executor'] != 'completed':
                raise ValueError('navigation_failed: inspect the separate startup/navigation phases')
            if progress:
                progress.phase('opening')
        if skip_story:
            for _ in range(6):
                if not vision.story_step(cancel_paths=cancellations):
                    break
                time.sleep(1)
        before = _open_stage_with_recovery(
            settings, vision, folder, code,
            cancel_paths=cancellations,
            difficulty=None if sandbox else difficulty,
        )
        phase_options: PhaseOptions = {'frame_interval': frame_interval} if frame_interval else {}
        if checked_stall is not None:
            phase_options['stall_timeout'] = checked_stall
        if progress:
            phase_options['progress'] = progress
        if borrow_missing:
            phase_options['borrow_missing'] = True
        if borrow_operator:
            phase_options['borrow_operator'] = borrow_operator
        if account:
            phase_options['account'] = account
        if allow_avoid:
            phase_options['allow_avoid'] = True
        if sandbox:
            if before['state'] != 'stage_ready' or not stage_matches(code, before.get('stage_text', [])):
                raise InterventionRequired(f'stage_not_verified: expected {code}')
            if before.get('difficulty') == 'conflict':
                raise InterventionRequired('difficulty_not_verified: the stage header readings disagree')
            if internal not in stage_ids(settings, code, activity=activity, stage_id=stage_id,
                                         observation=before, difficulty='adverse', sandbox=True):
                raise ValueError(f'Copilot stage {internal} differs from the selected activity/stage ID for {code}')
            result['before'] = retain_observation(before, folder, 'before')
            before, sb_info = prepare_sandbox_stage(
                vision, folder, code, before, lv1=sandbox_lv1, lv2=sandbox_lv2,
                skip_scored=sandbox_skip_scored, cancel_paths=cancellations,
            )
            result['sandbox'] = sb_info
            write_compact_result(folder, result)
            if sb_info['status'] == 'already_scored':
                result.update(executor='completed', after=retain_observation(before, folder, 'after'),
                              game_result='full_clear')
                return result
            phase_options['sandbox'] = True
            if progress:
                progress.phase('real')
            check_cancel(cancellations)
            before = confirm_stage_button(settings, vision, folder, before, context, '开始推演', cancellations)
            check_cancel(cancellations)
            tap_text(vision, before, '开始推演', min_x=900)
            prepared_page(vision, folder, skip_story, allow_battle=not formation,
                          detail='state', cancel_paths=parent_paths)
            real = run_phase(settings, vision, task.document, folder / 'real', timeout, formation, skip_story,
                             **phase_options)
            _record_battle_result(result, real)
            return result
        verify_stage(before, code, difficulty)
        if internal not in stage_ids(settings, code, activity=activity, stage_id=stage_id, observation=before, difficulty=difficulty):
            raise ValueError(f'Copilot stage {internal} differs from the selected activity/stage ID for {code}')
        result['before'] = retain_observation(before, folder, 'before')
        allow_potion = checked_potion_days is not None
        # Practice uses drill plans (0 sanity), so check sanity strictly only when entering real directly without potion permission.
        before, zero_ap = _check_stage_cost(settings, before, result,
                                            allow_expiring_potion=allow_potion or bool(practice_first))
        if practice_first and not zero_ap:
            if progress:
                progress.phase('practice')
            check_cancel(cancellations)
            before = confirm_stage_button(settings, vision, folder, before, context, '演习', cancellations)
            check_cancel(cancellations)
            tap_text(vision, before, '演习')
            prepared_page(vision, folder, skip_story, detail='state', cancel_paths=parent_paths)
            practice = run_phase(settings, vision, task.document, folder / 'practice', timeout, formation, skip_story, **phase_options)
            result['practice'] = practice
            if progress:
                progress.phase(practice_result=practice.get('game_result', 'unknown'))
            write_compact_result(folder, result)
            if practice.get('error') or practice.get('game_result') != 'full_clear':
                summary = practice.get('failure_frame_summary') or {}
                if summary:
                    result['failure_frame_summary'] = summary
                result['practice_diagnosis'] = {
                    'practice_result': practice.get('game_result', 'unknown'),
                    'recent_actions': summary.get('recent_actions', []),
                    **{key: summary[key] for key in ('first_life_drop', 'pitfalls', 'timeline_file') if key in summary},
                }
                if practice.get('error'):
                    result.update(executor=practice['executor'], error=practice['error'],
                                  after=practice.get('after'), game_result=practice.get('game_result', 'unknown'),
                                  next=practice.get('next', 'inspect_practice'))
                    return result
            before = _reopen_after_practice(settings, vision, folder, context, skip_story, practice,
                                            allow_expiring_potion=allow_potion,
                                            navigation=navigation, event=event,
                                            cancel_paths=parent_paths)
        if progress:
            progress.phase('real')
        check_cancel(cancellations)
        before = confirm_stage_button(settings, vision, folder, before, context, '开始行动', cancellations)
        before, _ = _check_stage_cost(settings, before, result, allow_expiring_potion=allow_potion)
        check_cancel(cancellations)
        if not zero_ap and allow_potion and checked_potion_days is not None and before['sanity'] < before['ap_cost']:
            after_start, potions_used = consume_expiring_potions_and_start(
                vision, folder, code, before, max_expiry_days=checked_potion_days, cancel_paths=cancellations
            )
            result['potions_used'] = len(potions_used)
            result['potion_details'] = potions_used
            if after_start['state'] == 'formation' and not (reuse_practice_formation and formation):
                prepared = after_start
            else:
                prepared = prepared_page(vision, folder, skip_story, allow_battle=bool(zero_ap and not formation),
                                         detail='full' if reuse_practice_formation and formation else 'state',
                                         cancel_paths=parent_paths)
        else:
            tap_text(vision, before, '开始行动', min_x=900)
            prepared = prepared_page(vision, folder, skip_story, allow_battle=bool(zero_ap and not formation),
                                     detail='full' if reuse_practice_formation and formation else 'state',
                                     cancel_paths=parent_paths)
        real_formation = formation
        if reuse_practice_formation and result.get('practice', {}).get('game_result') == 'full_clear' and formation and not borrow_missing:
            result['formation_reuse'] = formation_reusable(task.document, prepared)
            real_formation = not result['formation_reuse']['verified']
        if save_auto_deploy:
            phase_options['save_auto_deploy'] = True
        real = run_phase(settings, vision, task.document, folder / 'real', timeout, real_formation, skip_story, **phase_options)
        _record_battle_result(result, real)
        if save_auto_deploy and not result.get('error'):
            result['settlement_return'] = dismiss_settlement(vision, folder / 'real', skip_story,
                                                              save_auto_deploy=True, cancel_paths=parent_paths)
    except InterruptedError:
        result.update(executor='cancelled', game_stopped=False)
    except Exception as error:
        result.update(executor='timed_out' if isinstance(error, TimeoutError) else 'error',
                      **task_error(error), next='inspect_or_adapt')
        if ('failure_frame_summary' not in result and isinstance(result.get('practice'), dict)
                and result['practice'].get('failure_frame_summary') is not None):
            result['failure_frame_summary'] = result['practice']['failure_frame_summary']
        if isinstance(error, ProxySaveWaiting):
            result.update(after=error.observation, game_result=verdict(error.observation), next='save-auto-deploy')
        result['evidence'] = failure_evidence(settings, folder, started, vision.capture)
    finally:
        write_compact_result(folder, result)
    return result


def advance_story(settings, code, vision, skip_story=True, timeout=120, *, progress=None, **options):
    folder = RUNS / uuid4().hex
    result = {'run_id': folder.name, 'context': {'kind': 'story', 'expected_stage': code},
              'executor': 'running', 'story_result': 'unknown', 'game_result': 'not_applicable', 'evidence_dir': str(folder)}
    parent_paths = progress.cancel_paths if progress else ()
    if progress:
        result['context']['parent'] = progress.run_id
    cancellations = (folder / 'cancel', *parent_paths)
    write_json(folder / 'request.json', {'context': result['context'], 'owner': process_owner()})
    write_compact_result(folder, result)
    from ..artifacts.diagnostics import failure_evidence, now
    started = now()
    try:
        if progress:
            progress.phase('story', run_id=folder.name)
        check_cancel(cancellations)
        before = _open_stage_with_recovery(settings, vision, folder, code, cancel_paths=cancellations)
        if before['state'] != 'story_ready' or not stage_matches(code, before.get('stage_text', [])):
            raise InterventionRequired('story_stage_not_verified')
        check_cancel(cancellations)
        tap_text(vision, before, '开始剧情', min_x=900)
        result['after'] = dismiss_settlement(vision, folder, skip_story, timeout, require_transition=True,
                                             cancel_paths=parent_paths)
        result.update(executor='completed', story_result='completed')
    except InterruptedError:
        result.update(executor='cancelled', game_stopped=False)
    except Exception as error:
        result.update(executor='timed_out' if isinstance(error, TimeoutError) else 'error', **task_error(error))
        result['evidence'] = failure_evidence(settings, folder, started, vision.capture)
    write_compact_result(folder, result)
    return result


def _run_chain_entry(settings, vision, stage, progress):
    options = stage.options.copy()
    if stage.path is not None:
        return advance_stage(settings, stage.code, stage.path, vision=vision, owns_lock=True,
                             document=stage.document, progress=progress, **options)
    if options.get('navigation') or options.get('startup') or options.get('event'):
        from .navigation import navigate
        navigation = navigate(settings, stage.code, options.pop('navigation', None), options.pop('startup', False),
                              event=options.pop('event', None), vision=vision, owns_lock=True,
                              cancel_paths=progress.cancel_paths, progress=progress)
        if navigation['executor'] != 'completed':
            return navigation
    return advance_story(settings, stage.code, vision, progress=progress, **options)


def _stage_cleared(result):
    return result.get('story_result') == 'completed' or result['game_result'] == 'full_clear'


def _leave_chain_stage(vision, result, options, cancel_paths):
    if (result.get('sandbox') or {}).get('status') == 'already_scored':
        return True
    try:
        proxy_options = {'save_auto_deploy': True} if options.get('save_auto_deploy') else {}
        dismiss_settlement(vision, Path(result['evidence_dir']), options.get('skip_story', True),
                           cancel_paths=cancel_paths, **proxy_options)
    except ProxySaveWaiting as pending:
        result.update(executor='error', **task_error(pending), after=pending.observation,
                      game_result=verdict(pending.observation), next='save-auto-deploy')
    except InterruptedError:
        result.update(executor='cancelled', game_stopped=False)
    except Exception as error:
        result.update(executor='timed_out' if isinstance(error, TimeoutError) else 'error',
                      **task_error(error), next='inspect_return_page')
    else:
        return True
    write_compact_result(Path(result['evidence_dir']), result)
    return False


def advance_chain(settings, manifest, from_stage=None, *, folder=None, **options):
    from ..device.vision import Vision
    plan = prepare_chain(settings, manifest, from_stage, options)
    if any(stage.status == 'blocked' for stage in plan.stages):
        return {'completed': False, 'stages': [], 'device_access': False, **plan.scope,
                'error': 'Chain preflight failed before device access', 'error_code': 'chain_preflight',
                'valid': False, 'preflight': plan.report(), 'next': 'review_preflight'}
    results = []
    with device_lock(settings), retention_scope(settings.data / 'debug'):
        progress = ChainProgress(RUNS, manifest, plan, folder=folder)
        stopped = None
        try:
            vision = Vision(settings)
            for index, stage in enumerate(plan.stages):
                check_cancel(progress.cancel_paths)
                progress.start(index)
                result = _run_chain_entry(settings, vision, stage, progress)
                results.append(result)
                cleared = result['executor'] == 'completed' and not result.get('error') and _stage_cleared(result)
                if cleared and stage.path is not None:
                    progress.phase('return', game_result=result['game_result'])
                    cleared = _leave_chain_stage(vision, result, stage.options, progress.cancel_paths)
                progress.end_stage(result, cleared)
                if not cleared:
                    stopped = result
                    break
        except InterruptedError:
            stopped = {'executor': 'cancelled', 'next': 'observe_or_verify'}
        except Exception as error:
            stopped = {'executor': 'timed_out' if isinstance(error, TimeoutError) else 'error',
                       **task_error(error), 'next': 'inspect_evidence'}
        return {**progress.finish(stopped), 'stages': results}
