"""Guarded expiring sanity potion consumption. Originite Prime (stone) is permanently forbidden."""
import re
import time
from typing import Any

from ..device.actions import tap_text
from ..device.state import stage_matches
from ..errors import InterventionRequired
from ..execution.cancellation import check_cancel
from ..operations.policy import enforce_potion_expiry

_DAYS_RE = re.compile(r'(?:剩余\s*)?(\d{1,2})\s*天')
_SUBDAY_RE = re.compile(r'(?:剩余\s*)?(\d{1,2})\s*(?:小时|时|分钟|分)')


def inspect_sanity_potion_prompt(words: list[dict[str, Any]]) -> dict[str, Any]:
    """Inspect a sanity_prompt frame; never authorize Originite Prime."""
    confident = [w for w in words if w.get('score', 0) >= .72 and w.get('text')]
    compact_all = ''.join(re.sub(r'\s+', '', w['text']) for w in confident)

    med_header = any(
        ('使用药剂恢复' in re.sub(r'\s+', '', w['text']) or '药剂恢复' in re.sub(r'\s+', '', w['text']))
        and 540 <= w['box'][0] <= 1060 and 40 <= w['box'][1] <= 190 and w.get('score', 0) >= .78
        for w in confident
    )
    stone_active_only = ('使用源石恢复' in compact_all and not med_header)
    unavailable = any(term in compact_all for term in ('没有可用', '无可使用的', '药剂不足', '数量不足'))

    expiries: list[dict[str, Any]] = []
    for w in confident:
        bx, by, bw, bh = w['box']
        cx, cy = bx + bw / 2, by + bh / 2
        if not (540 <= cx <= 1250 and 150 <= cy <= 490):
            continue
        cleaned = re.sub(r'\s+', '', w['text'])
        day_match = _DAYS_RE.search(cleaned)
        if day_match:
            expiries.append({'days': int(day_match[1]), 'unit': 'days', 'text': w['text'], 'box': w['box']})
            continue
        sub_match = _SUBDAY_RE.search(cleaned)
        if sub_match:
            expiries.append({'days': 0, 'unit': 'hours', 'text': w['text'], 'box': w['box']})

    expiries.sort(key=lambda item: (item['days'], item['box'][0]))
    soonest = expiries[0]['days'] if expiries else None
    confirm_candidates = [
        w for w in confident
        if re.sub(r'\s+', '', w['text']) in ('确认', '确定', '✓', '√', '✔')
        and 950 <= w['box'][0] <= 1230 and 510 <= w['box'][1] <= 650 and w.get('score', 0) >= .8
    ]
    confirm_box = confirm_candidates[0]['box'] if len(confirm_candidates) == 1 else [1078, 565, 24, 24]
    return {
        'medicine_tab_verified': med_header and not stone_active_only,
        'available': med_header and not stone_active_only and not unavailable,
        'expiry_days': soonest,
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
