"""Native EP 15/16/17 Sandbox Simulation (沙盘推演) preparation and result handling."""
import time
from typing import Any

from ..device.labels import matching
from ..device.state import _roi_text, button_matches, stage_matches
from ..errors import InterventionRequired
from ..execution.cancellation import check_cancel

SANDBOX_CHOICES = ('auto', 'left', 'right')
_TILE_BAN_TERMS = ('不可部署', '部署位', '可部署')


def validate_sandbox_options(
    sandbox: bool = False,
    sandbox_lv1: str = 'auto',
    sandbox_lv2: str = 'auto',
    sandbox_skip_scored: bool = True,
    *,
    save_auto_deploy: bool = False,
) -> None:
    if type(sandbox) is not bool:
        raise ValueError('sandbox requires an explicit boolean')
    if type(sandbox_skip_scored) is not bool:
        raise ValueError('sandbox_skip_scored requires an explicit boolean')
    if sandbox_lv1 not in SANDBOX_CHOICES or sandbox_lv2 not in SANDBOX_CHOICES:
        raise ValueError(f'Sandbox assumption choices use {", ".join(SANDBOX_CHOICES)}')
    if not sandbox and (sandbox_lv1 != 'auto' or sandbox_lv2 != 'auto' or not sandbox_skip_scored):
        raise ValueError('Sandbox assumption options require --sandbox')
    if sandbox and save_auto_deploy:
        raise ValueError('Sandbox simulation does not record Auto Deploy')


def is_sandbox_context(context: dict[str, Any]) -> bool:
    return bool(context.get('sandbox')) or str(context.get('stage_id') or '').endswith('#s')


def apply_sandbox_after(after: dict[str, Any], *, executor: str, sandbox: bool) -> dict[str, Any]:
    """In Sandbox Simulation, a failed battle exits directly to the chapter map without a settlement page."""
    if (sandbox and executor == 'completed' and after.get('state') == 'navigable_page'
            and not after.get('sandbox_settlement') and not after.get('failure_observed')):
        return {**after, 'outcome': 'failed', 'failure_observed': True, 'sandbox_direct_map_return': True}
    return after


def choose_assumption_side(pair: dict[str, str], choice: str = 'auto') -> str:
    if choice in ('left', 'right'):
        return choice
    left_text = pair.get('left') or ''
    right_text = pair.get('right') or ''
    left_bans_tiles = any(term in left_text for term in _TILE_BAN_TERMS)
    right_bans_tiles = any(term in right_text for term in _TILE_BAN_TERMS)
    return 'right' if (left_bans_tiles and not right_bans_tiles) else 'left'


def _find_control_word(words: list[dict[str, Any]], label: str, roi: tuple[int, int, int, int], threshold: float = .75):
    rx, ry, rw, rh = roi
    candidates = []
    for w in words:
        if w.get('score', 0) < threshold or label not in (w.get('text') or '').replace(' ', ''):
            continue
        bx, by, bw, bh = w['box']
        cx, cy = bx + bw / 2, by + bh / 2
        if rx <= cx <= rx + rw and ry <= cy <= ry + rh:
            candidates.append(w)
    return max(candidates, key=lambda item: item.get('score', 0)) if candidates else None


def prepare_sandbox_stage(
    vision,
    folder,
    code: str,
    before: dict[str, Any],
    *,
    lv1: str = 'auto',
    lv2: str = 'auto',
    skip_scored: bool = True,
    cancel_paths=(),
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Switch stage drawer to adverse + Sandbox, inspect assumptions/score, and prepare Start."""
    from ..device.vision import wait

    validate_sandbox_options(True, lv1, lv2, skip_scored)
    check_cancel(cancel_paths)
    if before.get('state') != 'stage_ready' or not stage_matches(code, before.get('stage_text', [])):
        raise InterventionRequired(f'stage_not_verified: expected {code}')

    current = before
    if not button_matches(current.get('words', []), '开始推演'):
        adverse_btn = (_find_control_word(current.get('words', []), '险地作战', (620, 580, 300, 130))
                       or _find_control_word(current.get('words', []), '险地作战', (750, 40, 500, 200)))
        if adverse_btn is not None:
            check_cancel(cancel_paths)
            vision.click_match(adverse_btn)
            time.sleep(1.0)
            check_cancel(cancel_paths)
            current = vision.observe(evidence_dir=folder, name='sandbox-adverse')
            check_cancel(cancel_paths)
            if current.get('state') != 'stage_ready' or not stage_matches(code, current.get('stage_text', [])):
                raise InterventionRequired(f'stage_not_verified: expected {code} after adverse toggle')

    if not button_matches(current.get('words', []), '开始推演'):
        toggle = _find_control_word(current.get('words', []), '沙盘推演', (880, 140, 360, 110))
        if toggle is None:
            raise InterventionRequired(f'sandbox_not_available: 沙盘推演 control not visible on {code}')
        check_cancel(cancel_paths)
        vision.click_match(toggle)
        time.sleep(1.2)
        check_cancel(cancel_paths)
        current = vision.observe(evidence_dir=folder, name='sandbox-enabled')
        check_cancel(cancel_paths)

    if current.get('state') != 'stage_ready' or not stage_matches(code, current.get('stage_text', [])) \
            or not button_matches(current.get('words', []), '开始推演'):
        raise InterventionRequired(f'sandbox_not_enabled: 开始推演 button not verified on {code}')

    words = current.get('words', [])
    lv1_unselected = '未选择假设' in _roi_text(words, (900, 220, 360, 110)).replace(' ', '')
    lv2_unselected = '未选择假设' in _roi_text(words, (900, 320, 360, 110)).replace(' ', '')

    # Open the assumption picker via the switch icon on the 沙盘推演 bar to inspect 已得分 and clauses.
    check_cancel(cancel_paths)
    wait(vision.controller.post_click(1225, 200))
    time.sleep(1.2)
    check_cancel(cancel_paths)
    picker = vision.observe(evidence_dir=folder, name='sandbox-assumptions')
    check_cancel(cancel_paths)
    if picker.get('state') != 'sandbox_assumptions':
        raise InterventionRequired(f'sandbox_assumptions_not_verified: assumption picker did not open on {code}')

    info = picker.get('sandbox_assumptions') or {}
    if skip_scored and info.get('all_scored'):
        check_cancel(cancel_paths)
        wait(vision.controller.post_click(58, 45))
        time.sleep(1.0)
        check_cancel(cancel_paths)
        returned = vision.observe(evidence_dir=folder, name='sandbox-already-scored')
        check_cancel(cancel_paths)
        return returned, {'status': 'already_scored', 'assumptions': info, 'selected': {}}

    selected: dict[str, str] = {}
    if lv1_unselected or lv1 in ('left', 'right'):
        side1 = choose_assumption_side(info.get('lv1') or {}, lv1)
        xy1 = (300, 325) if side1 == 'left' else (940, 325)
        check_cancel(cancel_paths)
        wait(vision.controller.post_click(*xy1))
        selected['lv1'] = side1
        time.sleep(.8)

    if lv2_unselected or lv2 in ('left', 'right'):
        side2 = choose_assumption_side(info.get('lv2') or {}, lv2)
        xy2 = (300, 525) if side2 == 'left' else (940, 525)
        check_cancel(cancel_paths)
        wait(vision.controller.post_click(*xy2))
        selected['lv2'] = side2
        time.sleep(.8)

    confirm = matching(picker, ['确定', '确认'], [960, 590, 280, 110], .8)
    if len(confirm) != 1:
        raise InterventionRequired(f'sandbox_confirm_not_verified: missing 确定 button on {code}')
    check_cancel(cancel_paths)
    vision.click_match(confirm[0])
    time.sleep(1.2)
    check_cancel(cancel_paths)
    ready = vision.observe(evidence_dir=folder, name='sandbox-ready')
    check_cancel(cancel_paths)
    if (ready.get('state') != 'stage_ready' or not stage_matches(code, ready.get('stage_text', []))
            or not button_matches(ready.get('words', []), '开始推演')
            or ready.get('sandbox_assumptions_unselected')):
        raise InterventionRequired(f'sandbox_ready_not_verified: assumptions remain unselected or page changed on {code}')
    return ready, {'status': 'prepared', 'assumptions': info, 'selected': selected}
