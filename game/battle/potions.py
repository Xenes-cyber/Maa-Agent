"""Guarded expiring sanity potion consumption. Originite Prime (stone) is permanently forbidden."""
import re
import time
from typing import Any

from ..device.actions import tap_text
from ..device.state import stage_matches
from ..errors import InterventionRequired
from ..execution.cancellation import check_cancel
from ..operations.policy import enforce_potion_expiry

_EXPIRY = re.compile(r'(?:剩余)?([0-9]{1,2})(天|小时|分钟)')
_UNITS = {'天': 'days', '小时': 'hours', '分钟': 'minutes'}
_BODY_TOP = 160
# In a normalized 1280x720 capture the default card is at the left of the tray.
# A badge on a later card cannot establish the expiry of a missing first badge.
_FIRST_SLOT_RIGHT = 800


def _default_expiry(words: list[dict[str, Any]], badges: list[dict[str, Any]]) -> int | None:
    """Require the first readable badge to belong to the leftmost card."""
    if not badges:
        return None
    x, y, width, height = badges[0]['box']
    if x + width / 2 >= _FIRST_SLOT_RIGHT or any(b['box'][0] < x + width for b in badges[1:]):
        return None
    # A permanent, partial or low-confidence label to the left is evidence of
    # an earlier card even though it would never qualify as an expiry badge.
    for word in words:
        bx, by, bw, bh = word['box']
        if word.get('text') and 540 <= bx + bw / 2 < x and by < y + height and by + bh > y:
            return None
    return badges[0]['days']


def inspect_sanity_potion_prompt(words: list[dict[str, Any]]) -> dict[str, Any]:
    """Inspect a sanity_prompt frame; never authorize Originite Prime."""
    confident = [w for w in words if w.get('score', 0) >= .72 and w.get('text')]
    # Both tab titles can be visible. Even a weak stone reading in the body
    # vetoes the operation, but only strong, localized reads can authorize it.
    body = ''.join(''.join(w['text'].split()) for w in words
                   if w.get('text') and w['box'][1] >= _BODY_TOP)
    stone = '源石' in body or '至纯' in body
    med_header = any(
        ''.join(w['text'].split()) in ('使用药剂恢复', '药剂恢复')
        and 540 <= w['box'][0] <= 1060 and 40 <= w['box'][1] < _BODY_TOP and w['score'] >= .78
        for w in confident
    )
    verified = med_header and not stone
    labels = ''.join(''.join(w['text'].split()) for w in confident)
    unavailable = any(term in labels for term in ('没有可用', '无可使用的', '药剂不足', '数量不足'))

    expiries: list[dict[str, Any]] = []
    for w in confident:
        bx, by, bw, bh = w['box']
        cx, cy = bx + bw / 2, by + bh / 2
        if not (540 <= cx <= 1250 and by >= _BODY_TOP and cy <= 490):
            continue
        match = _EXPIRY.fullmatch(''.join(w['text'].split()))
        if not match:
            continue
        amount, unit = int(match[1]), match[2]
        if (unit == '小时' and amount >= 24) or (unit == '分钟' and amount >= 60):
            continue
        expiries.append({'days': amount if unit == '天' else 0, 'unit': _UNITS[unit],
                         'text': w['text'], 'box': w['box']})

    expiries.sort(key=lambda item: item['box'][0])
    expiry = _default_expiry(words, expiries) if verified and not unavailable else None
    confirm_candidates = [
        w for w in confident
        if re.sub(r'\s+', '', w['text']) in ('确认', '确定', '✓', '√', '✔')
        and 950 <= w['box'][0] <= 1230 and 510 <= w['box'][1] <= 650 and w.get('score', 0) >= .8
    ]
    confirm_box = confirm_candidates[0]['box'] if expiry is not None and len(confirm_candidates) == 1 else None
    return {
        'medicine_tab_verified': verified,
        'available': verified and not unavailable,
        'expiry_days': expiry,
        'badges': expiries,
        'confirm_box': confirm_box,
    }


def _dismiss_sanity_prompt(vision, cancel_paths=()) -> None:
    from ..device.vision import wait
    check_cancel(cancel_paths)
    # Left dim backdrop closes the sanity popup without touching medicine/stone tabs or confirm buttons.
    wait(vision.controller.post_click(200, 140))
    time.sleep(1.0)


def consume_expiring_potions_and_start(
    vision,
    folder,
    code: str,
    stage_obs: dict[str, Any],
    *,
    max_expiry_days: int,
    cancel_paths=(),
    max_potions: int = 2,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Use only verified expiring sanity potions (<= max_expiry_days) when entering real battle; stone=0 always."""
    checked_days = enforce_potion_expiry(max_expiry_days)
    if checked_days is None:
        raise ValueError('Expiring potion consumption requires a positive max_expiry_days')

    used: list[dict[str, Any]] = []
    current_stage = stage_obs
    for attempt in range(max_potions + 1):
        check_cancel(cancel_paths)
        tap_text(vision, current_stage, '开始行动', min_x=900)
        time.sleep(1.5)
        check_cancel(cancel_paths)
        after_tap = vision.observe(evidence_dir=folder, name=f'potion-check-{attempt + 1}')
        check_cancel(cancel_paths)
        if after_tap['state'] != 'sanity_prompt':
            return after_tap, used

        if attempt >= max_potions:
            _dismiss_sanity_prompt(vision, cancel_paths)
            raise InterventionRequired(
                f'expiring_potion_limit_reached: sanity still insufficient after {len(used)} expiring potion(s)'
            )

        info = inspect_sanity_potion_prompt(after_tap.get('words', []))
        if not info['medicine_tab_verified'] or not info['available']:
            _dismiss_sanity_prompt(vision, cancel_paths)
            raise InterventionRequired(
                'expiring_potion_unavailable: no eligible sanity potion on 使用药剂恢复 tab; '
                'Originite Prime remains strictly disabled'
            )
        if info['expiry_days'] is None or info['expiry_days'] > checked_days:
            _dismiss_sanity_prompt(vision, cancel_paths)
            raise InterventionRequired(
                f"expiring_potion_not_eligible: top potion expiry ({info['expiry_days']} days) "
                f'exceeds --potion-max-expiry-days {checked_days} (or is permanent/unreadable)'
            )
        if info['confirm_box'] is None:
            _dismiss_sanity_prompt(vision, cancel_paths)
            raise InterventionRequired('expiring_potion_confirm_unverified: expected one visible confirmation button')

        check_cancel(cancel_paths)
        vision.click_match({'box': info['confirm_box'], 'source': 'verified_sanity_potion_confirm'})
        used.append({'expiry_days': info['expiry_days'], 'badges': info['badges']})
        time.sleep(1.5)
        check_cancel(cancel_paths)
        returned = vision.observe(evidence_dir=folder, name=f'after-potion-{attempt + 1}')
        check_cancel(cancel_paths)
        if returned['state'] == 'formation':
            return returned, used
        if returned['state'] != 'stage_ready' or not stage_matches(code, returned.get('stage_text', [])):
            raise InterventionRequired(
                f"expiring_potion_return_not_verified: expected stage_ready for {code}, observed {returned['state']}"
            )
        current_stage = returned

    raise InterventionRequired('expiring_potion_flow_unverified')
