"""Bounded, observed exit from combat; caller owns the device lock."""
import re
import time

from ..device.state import STAGE_CODE
from ..device.vision import wait

_QUIT_QUESTION = re.compile(r'(?:是否(?:确认)?|确定)要?放弃(?:本次|此次|当前)?(?:行动|演习|沙盘推演|推演|作战)')
_QUIT_BUTTONS = {'放弃行动', '放弃演习', '放弃沙盘推演', '放弃推演', '放弃作战'}


def exit_action(observation):
    """Return a verified exit target, done, or unknown. Coordinates are 1280x720."""
    words = [w for w in observation.get('words', []) if w.get('score', 0) >= .8]
    text = re.sub(r'\s+', '', ''.join(w['text'] for w in words))
    state = observation['state']
    # Practice and sandbox dialogs may omit the sanity refund explanation.
    question = ''.join(''.join(w['text'].split()) for w in words if w['box'][1] <= 500)
    if _QUIT_QUESTION.search(question):
        buttons = [w for w in words if ''.join(w['text'].split()) in _QUIT_BUTTONS
                   and w['box'][0] > 640 and w['box'][1] > 500]
        if len(buttons) == 1:
            x, y, width, height = buttons[0]['box']
            return 'confirm_quit', (x + width // 2, y + height // 2)
        return 'unknown', None
    paused = ('PAUSE' in text.upper() or '暂停中' in text) and any(
        re.fullmatch(r'\d+\s*/\s*\d+', w['text'].translate(str.maketrans({'|':'1', 'I':'1', 'l':'1', 'O':'0'}))) and 350 < w['box'][0] < 750
        and w['box'][1] < 100 for w in words)
    if state == 'in_battle' or paused:
        return 'open_quit', (76, 50)
    if state == 'failure' or ('任务失败' in text and '点击画面' in text):
        return 'close_failure', (640, 655)
    if state in ('settlement', 'battle_report'):
        return 'close_settlement', (1200, 620)
    if state in ('stage_ready', 'paradox_ready', 'home', 'terminal'):
        return 'done', None
    if state == 'navigable_page' and any(
        re.fullmatch(STAGE_CODE, ''.join(w['text'].split()).upper()) for w in words):
        return 'done', None
    return 'unknown', None


def exit_battle(vision, timeout=90):
    deadline = time.monotonic() + timeout
    trace = []
    clicked = {}
    last_click = None
    observation = {}
    while time.monotonic() < deadline:
        observation = vision.observe(detail='state')
        action, point = exit_action(observation)
        trace.append({'state': observation['state'], 'action': action,
                      'screenshot': observation.get('screenshot')})
        if action == 'done':
            return {'game_stopped': True, 'exit_verified': True,
                    'after': observation, 'steps': trace}
        limit = 3 if action == 'close_settlement' else 1
        if point is None or action == 'unknown' or clicked.get(action, 0) >= limit or (
                action in clicked and last_click is not None and time.monotonic() - last_click < 3):
            # Loading and stale frames never trigger rapid repeated clicks.
            if last_click is None or time.monotonic() - last_click > 12:
                break
            time.sleep(.5)
            continue
        wait(vision.controller.post_click(*point))
        trace[-1]['clicked'] = True
        clicked[action] = clicked.get(action, 0) + 1
        last_click = time.monotonic()
        time.sleep(1)
    return {'game_stopped': None, 'exit_verified': False,
            'error': 'exit_not_verified: inspect last screenshot; no blind retries',
            'after': observation, 'steps': trace}
