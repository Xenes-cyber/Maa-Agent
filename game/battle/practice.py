"""Practice-only execution of independently validated, in-memory candidate documents."""
import time
from uuid import uuid4

from .. import config
from ..accounts.account import checked_roster
from ..artifacts import retention
from ..device.actions import tap_text
from ..device.state import button_matches, verdict
from ..errors import InterventionRequired, task_error
from ..execution import ownership
from ..execution.cancellation import check_cancel
from . import copilot, workflow


def blockers(document, roster):
    issues = []
    if roster.get('scan_complete') is not True:
        issues.append('complete_roster_required')
    names = {slot['name'] for slot in [*document.get('opers', []), *document.get('groups', [])]}
    if len(names) > 12:
        issues.append('squad_size_unverified')
    for action in document['actions']:
        kind = action.get('type', 'Deploy')
        if kind not in ('Deploy', 'Retreat', 'Skill', 'SkillUsage', 'SkillDaemon', 'SpeedUp',
                        'SwitchSpeed', 'BulletTime', 'Output'):
            issues.append('screen_action_requires_review')
        if kind == 'Deploy' and (not action.get('location') or action.get('name') not in names):
            issues.append('deployment_not_verified')
        if kind in ('Retreat', 'Skill', 'SkillUsage') and 'location' not in action and action.get('name') not in names:
            issues.append('action_target_not_verified')
    return sorted(set(issues))


def _ready(vision, folder, retry, cancel):
    for _ in range(30 if retry else 1):
        check_cancel(cancel)
        page = vision.observe(evidence_dir=folder, name='stage')
        if page['state'] == 'stage_ready':
            return page
        if page['state'] not in ('unknown', 'failure', 'settlement'):
            break
        time.sleep(.5)
    raise InterventionRequired('stage_not_verified: open the requested stage before practice')


def _verify_button(page, code, difficulty):
    workflow.verify_stage(page, code, difficulty)
    if page.get('difficulty') is None and difficulty != 'standard':
        raise InterventionRequired('difficulty_not_verified')
    words = button_matches(page.get('words', []), '演习')
    if len(words) != 1 or ''.join(words[0]['text'].split()) != '演习' or words[0].get('score', 0) < .85:
        raise InterventionRequired('practice_button_not_verified')
    # Reject a merged OCR box or an ambiguous target over the real Start action.
    start = button_matches(page['words'], '开始行动')
    x, _, width, _ = words[0]['box']
    if len(start) != 1 or x + width >= start[0]['box'][0] or x + width / 2 > 1080:
        raise InterventionRequired('practice_button_not_verified: no separate Start button')
    return words[0]['box']


def _verify_account(context, roster):
    if checked_roster(context['account']) != roster:
        raise InterventionRequired('identity_not_verified: account changed since matching')


def _enter(settings, vision, folder, context, roster, internal, retry, cancel):
    code, difficulty = context['expected_stage'], context['difficulty']
    page = _ready(vision, folder, retry, cancel)
    first = _verify_button(page, code, difficulty)
    if internal not in copilot.stage_ids(settings, code, observation=page, difficulty=difficulty):
        raise InterventionRequired('stage_id_not_verified')
    check_cancel(cancel)
    confirm = vision.observe(evidence_dir=folder, name='confirm')
    second = _verify_button(confirm, code, difficulty)
    if any(abs(a - b) > 6 for a, b in zip(first, second, strict=True)):
        raise InterventionRequired('practice_button_not_verified: position changed')
    _verify_account(context, roster)
    check_cancel(cancel)
    tap_text(vision, confirm, '演习')
    workflow.prepared_page(vision, folder, False, detail='state', cancel_paths=cancel)


def _dismiss_loss(vision, folder, phase, cancel, context, roster):
    from ..device.vision import wait
    check_cancel(cancel)
    current = vision.observe(evidence_dir=folder, name='retry-evidence')
    if current['state'] != phase['after']['state'] or verdict(current) != phase['game_result']:
        raise InterventionRequired('practice_loss_not_verified: result screen changed')
    _verify_account(context, roster)
    check_cancel(cancel)
    # One dismissal away from the Start button. A second attempt needs fresh stage evidence.
    wait(vision.controller.post_click(640, 650))


def _attempts(settings, vision, result, folder, plans, roster, timeout):
    context = result['context']
    practice = result['practice']
    cancel = (folder / 'cancel',)
    for index, (candidate, doc) in enumerate(plans, 1):
        check_cancel(cancel)
        if candidate['practice_blockers']:
            raise InterventionRequired('practice_precondition_failed: review the candidate restrictions')
        _verify_account(context, roster)
        path = folder / f'practice-{index}'
        path.mkdir()
        _enter(settings, vision, path, context, roster, doc['stage_name'], index > 1, cancel)
        check_cancel(cancel)
        # A blocked retry leaves the previous attempt as the last played game.
        result['game_result'] = 'unknown'
        result.pop('after', None)
        config.write_json(folder / 'result.json', result)
        phase = workflow.run_phase(settings, vision, doc, path, timeout, True, False)
        config.write_json(path / 'result.json', phase)
        outcome = phase.get('game_result', 'unknown')
        practice['attempts'].append({'file': candidate['file'], 'executor': phase['executor'],
                                     'game_result': outcome, 'evidence_dir': str(path)})
        result.update(game_result=outcome, after=phase.get('after'))
        config.write_json(folder / 'result.json', result)
        check_cancel(cancel)
        if phase['executor'] != 'completed' or phase.get('error'):
            result.update(executor=phase['executor'], error=phase.get('error', 'practice_execution_failed'))
            return
        after = phase['after']
        if after['state'] not in ('failure', 'settlement') or outcome == 'unknown' or outcome != verdict(after):
            raise InterventionRequired('practice_settlement_not_verified')
        if outcome == 'full_clear':
            practice['successful_file'] = candidate['file']
            break
        if index == len(plans) or plans[index][0]['practice_blockers']:
            break
        _dismiss_loss(vision, path, phase, cancel, context, roster)
    result['executor'] = 'completed'


def practice_only(report, documents, roster, attempts, timeout):
    from ..device.vision import Vision
    plans = list(zip(report['candidates'], documents, strict=True))[:attempts]
    if not plans or plans[0][0]['practice_blockers']:
        return {'executor': 'error', 'game_result': 'unknown', 'error_code': 'intervention_required',
                'error': 'practice_precondition_failed: inspect the match report', 'practice': {'attempts': []}}
    folder = config.RUNS / uuid4().hex
    context = {'kind': 'copilot-practice', 'expected_stage': report['stage'], 'account': report['account'],
               'difficulty': report['difficulty'], 'stage_id': plans[0][1]['stage_name']}
    result = {'context': context, 'run_id': folder.name, 'executor': 'running', 'game_result': 'unknown',
              'practice': {'limit': attempts, 'attempts': []}, 'resource_limits': {'medicine': 0, 'stone': 0}}
    config.write_json(folder / 'request.json', {'context': context, 'report_file': report['report_file']})
    config.write_json(folder / 'result.json', result)
    try:
        settings = config.Settings.load()
        with ownership.device_lock(settings, account=report['account']), retention.retention_scope(settings.data / 'debug'):
            _attempts(settings, Vision(settings), result, folder, plans, roster, timeout)
    except InterruptedError:
        result.update(executor='cancelled', game_stopped=False)
    except Exception as error:
        result.update(executor='error', **task_error(error))
    finally:
        config.write_json(folder / 'result.json', result)
    return result
