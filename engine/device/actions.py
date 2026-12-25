"""Validate and perform shared screen actions with the current device owner."""
import time

from ..errors import InterventionRequired
from . import labels
from .recognition.uid import redact_diagnostics
from .state import button_candidates, button_matches


def validate_screen_action(action):
    for field in (('rect',) if action.get('type') == 'Click' else ('begin', 'end')):
        rect = action.get(field)
        if not isinstance(rect, list) or len(rect) != 4 or any(type(n) is not int for n in rect):
            raise ValueError(f'{field} must be four integers [x, y, width, height]')
        x, y, width, height = rect
        if not (x >= 0 and y >= 0 and width > 0 and height > 0 and x + width <= 1280 and y + height <= 720):
            raise ValueError(f'{field} must stay within the normalized 1280x720 game capture')
    if (action.get('type') == 'Swipe' and 'duration' in action
            and (type(action['duration']) is not int or action['duration'] <= 0)):
        raise ValueError('Swipe duration must be a positive integer in milliseconds')


def coordinate_action(action, values):
    if any(type(value) is not int for value in values):
        raise ValueError('Screen coordinates and duration require integers')
    if action == 'click' and len(values) == 2:
        result = {'type': 'Click', 'rect': values + [1, 1]}
    elif action == 'swipe' and len(values) in (4, 5):
        result = {'type': 'Swipe', 'begin': values[:2] + [1, 1], 'end': values[2:4] + [1, 1],
                  'duration': values[4] if len(values) == 5 else 500}
    else:
        raise ValueError('Use click X Y or swipe X1 Y1 X2 Y2 [MILLISECONDS]')
    validate_screen_action(result)
    return result


def screen_action(vision, action):
    from ..accounts.guard import assert_clear
    assert_clear()
    from .vision import wait
    if action.get('type') not in ('Click', 'Swipe'):
        raise ValueError('Training screen actions support Click and Swipe')
    validate_screen_action(action)
    if action['type'] == 'Click':
        x, y, w, h = action['rect']
        wait(vision.controller.post_click(x + w // 2, y + h // 2))
    else:
        x, y, w, h = action['begin']
        xx, yy, ww, hh = action['end']
        wait(vision.controller.post_swipe(x + w // 2, y + h // 2, xx + ww // 2, yy + hh // 2,
                                         action.get('duration', 500)))
    time.sleep(1)


def stage_button(observation, text):
    """Check every OCR box before selecting the strongest read of either control."""
    words = observation.get('words', [])
    # A weak or duplicate reading can reveal an overlap even when it cannot authorize a tap.
    practice = list(button_candidates(words, '演习', threshold=0))
    start_label = '开始推演' if text == '开始推演' else '开始行动'
    start = list(button_candidates(words, start_label, threshold=0))
    starts = button_matches(start, start_label)
    error = 'practice_button_not_verified' if text == '演习' else 'start_button_not_verified'
    if len(starts) != 1 or any('演习' in ''.join(w['text'].split()) for w in start):
        raise InterventionRequired(f'{error}: show a separate Start button')
    start_x = min(w['box'][0] for w in start)
    if any(x + width >= start_x or x + width / 2 > 1080 for x, _, width, _ in (w['box'] for w in practice)):
        raise InterventionRequired(f'{error}: practice and Start controls overlap')
    if text in ('开始行动', '开始推演'):
        return starts[0]
    targets = button_matches(practice, '演习')
    if len(targets) != 1 or ''.join(targets[0]['text'].split()) != '演习' or targets[0]['score'] < .85:
        raise InterventionRequired(error)
    return targets[0]


def tap_text(vision, observation, text, min_x=0):
    roi = None
    if text in ('开始行动', '开始推演', '演习'):
        words = [stage_button(observation, text)]
    elif text == '开始剧情':
        words = button_matches(observation.get('words', []), text)
    else:
        roi = [min_x, 0, 1280 - min_x, 720]
        words = labels.matching(observation, [text], roi, .85)
    words = [w for w in words if w['box'][0] + w['box'][2] / 2 >= min_x]
    if len(words) != 1:
        message = f'Expected one visible {text} button; inspect the current game capture'
        if roi is None:
            raise ValueError(message)
        evidence = {'expected': [text], 'observed_count': len(words),
                    'candidates': labels._nearby_candidates(observation, [text], roi)}
        public = redact_diagnostics({'error': message, 'evidence': evidence})
        raise labels.LabelMismatch(public['error'] + ' or use ui click coordinates', evidence=public['evidence'])
    vision.click_match(words[0])
    time.sleep(1)


def attach_label_evidence(result, error):
    """Expose clickword and assertion misses without publishing raw diagnostic OCR."""
    if isinstance(error, labels.LabelMismatch):
        details = {key: result[key] for key in ('error', 'before', 'last_observation') if key in result}
        details['label_evidence'] = error.evidence or {}
        public = redact_diagnostics({'run_id': result.get('run_id'), 'diagnostics': details})['diagnostics']
        result.update(public, candidates=public['label_evidence'].get('candidates', []))
