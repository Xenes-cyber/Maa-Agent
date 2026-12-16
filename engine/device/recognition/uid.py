"""Read home UID labels in memory and report only masked account identities."""
import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from itertools import combinations
from typing import Any, Literal

DEFAULT_HOME_UID_ROI: tuple[int, int, int, int] = (20, 610, 280, 52)
MIN_UID_CONFIDENCE: float = 0.9
UID_DIGITS_RE = re.compile(r'^[1-9][0-9]{5,15}$')
UID_MASKED_RE = re.compile(r'^[1-9][0-9]\*{4}[0-9]{2}$')
UID_ALIAS_RE = re.compile(r'^[0-9]{6,16}$|(?:^|[\W_])[Uu]?[Ii][Dd][\s_:：-]*[0-9]{6,16}(?![0-9])')
_UID_LABEL = re.compile(r'((?ai:U?ID)\s*[:：]?\s*)([1-9][0-9]{5,15})')
UID_IN_TEXT_RE = re.compile(r'((?ai:U?ID)[\s_:：-]*)?([0-9](?:\s*[0-9]){5,})')
_DIAGNOSTIC_FIELDS = {'error', 'errors', 'detail', 'message', 'reason', 'warnings', 'diagnostics'}
_HOME_OCR_FIELDS = {'recognized_text', 'words', 'stage_text', 'matches'}


def validate_uid_roi(roi: object) -> tuple[int, int, int, int]:
    if not isinstance(roi, (list, tuple)) or len(roi) != 4 or not all(type(n) is int for n in roi):
        raise ValueError('UID ROI requires four integers: X,Y,W,H')
    x, y, w, h = roi
    if not (0 < w <= 500 and 0 < h <= 110 and 0 <= x <= 1280 - w and 0 <= y <= 720 - h):
        raise ValueError('UID ROI must fit within 1280x720 and be at most 500x110')
    return x, y, w, h


def parse_uid_roi(text: str) -> tuple[int, int, int, int]:
    text = text.strip()
    try:
        roi = json.loads(text if text.startswith('[') else f'[{text}]')
    except ValueError:
        raise ValueError('UID ROI requires X,Y,W,H or [X,Y,W,H]') from None
    return validate_uid_roi(roi)


def configured_uid_roi() -> tuple[int, int, int, int] | None:
    from ...config import option
    text = option('MAA_AGENT_VERIFIED_UID_ROI', '').strip()
    return parse_uid_roi(text) if text else None


def normalize_uid(raw: str) -> str | None:
    digits = raw.strip() if isinstance(raw, str) else ''
    return digits if UID_DIGITS_RE.fullmatch(digits) else None


def _require_uid(raw: str) -> str:
    digits = normalize_uid(raw)
    if digits is None:
        raise ValueError('UID requires 6 to 16 ASCII digits starting with 1 to 9')
    return digits


def uid_sha256(uid: str) -> str:
    return hashlib.sha256(_require_uid(uid).encode('utf-8')).hexdigest()


def mask_uid(uid: str) -> str:
    digits = _require_uid(uid)
    return f'{digits[:2]}****{digits[-2:]}'


def redact_uid_text(text: str) -> str:
    def replace(match):
        label = match[1] or ''
        digits = ''.join(match[2].split())
        return label + (mask_uid(digits) if label and normalize_uid(digits) else '****')

    return UID_IN_TEXT_RE.sub(replace, text)


def redact_diagnostics(value: Any) -> Any:
    """Redact error payloads at any depth while preserving task IDs, times and quantities."""
    def clean(item, diagnostic):
        if isinstance(item, Mapping):
            home = item.get('state') == 'home'
            result = {}
            for key, field in item.items():
                sensitive = (key in _DIAGNOSTIC_FIELDS or home and key in _HOME_OCR_FIELDS
                             or isinstance(key, str) and key.endswith(('_error', '_errors')))
                result[key] = clean(field, diagnostic or sensitive)
            return result
        if isinstance(item, list):
            return [clean(field, diagnostic) for field in item]
        if diagnostic and isinstance(item, str):
            return redact_uid_text(item)
        return item

    return clean(value, isinstance(value, str))


def redact_home_observation(observation: Mapping[str, Any], roi: tuple[int, int, int, int]) -> dict[str, Any]:
    """Protect split OCR labels as well as complete ID lines in account evidence."""
    result = dict(observation)
    words = observation.get('words', [])
    text = observation.get('recognized_text', '')
    hidden = {match[2] for match in _UID_LABEL.finditer(text)}
    for word in words:
        if isinstance(word, str):
            continue
        x, y, w, h = word.get('box', (0, 0, 0, 0))
        if any(x < left + width and x + w > left and y < top + height and y + h > top
               for left, top, width, height in (DEFAULT_HOME_UID_ROI, roi)):
            hidden.add(word['text'].strip())

    def safe(text):
        return '****' if text.strip() in hidden else redact_uid_text(text)

    if 'words' in result:
        result['words'] = [safe(word) if isinstance(word, str) else {**word, 'text': safe(word['text'])}
                           for word in words]
    if 'recognized_text' in result:
        result['recognized_text'] = '\n'.join(safe(line) for line in text.split('\n'))
    if 'stage_text' in result:
        result['stage_text'] = [safe(line) for line in result['stage_text']]
    return redact_diagnostics(result)


def _home_label(
    words: Sequence[Mapping[str, Any]],
    roi: tuple[int, int, int, int],
    min_score: float,
) -> tuple[str, str, str | None]:
    """Keep the transient label inside this module for both forms of verification."""
    x, y, w, h = roi
    parts = []
    for word in words:
        box = word.get('box')
        if (not isinstance(box, (list, tuple)) or len(box) != 4
                or not all(type(n) in (int, float) for n in box)):
            continue
        bx, by, bw, bh = box
        if not (bw > 0 and bh > 0 and bx < x + w and bx + bw > x and by < y + h and by + bh > y):
            continue
        if not (x <= bx and bx + bw <= x + w and y <= by and by + bh <= y + h):
            return 'occluded', 'uid_box_outside_roi', None
        score = word.get('score')
        if not (isinstance(score, (int, float)) and not isinstance(score, bool) and score >= min_score):
            return 'occluded', 'uid_low_confidence', None
        text = word.get('text')
        if not isinstance(text, str) or not text.strip():
            return 'occluded', 'uid_label_invalid', None
        parts.append((bx, by + bh / 2, bw, bh, text))

    if not parts:
        return 'missing', 'uid_missing_in_roi', None
    if len(parts) > 3:
        return 'occluded', 'uid_too_many_words', None
    parts.sort(key=lambda part: part[0])
    for (x0, cy0, w0, h0, _), (x1, cy1, w1, h1, _) in combinations(parts, 2):
        if abs(cy1 - cy0) > min(h0, h1) / 2 or x1 < x0 + w0 - min(w0, w1) / 4:
            return 'occluded', 'uid_words_misaligned', None
    label = ' '.join(part[-1] for part in parts)
    # Two complete numbers can otherwise collapse into one valid 12–16 digit UID.
    if len(re.findall(r'[1-9][0-9]{5,}', label)) > 1:
        return 'occluded', 'uid_conflicting_numbers', None
    match = _UID_LABEL.fullmatch(''.join(label.split()))
    if not match:
        return 'occluded', 'uid_label_invalid', None
    return 'ok', 'uid_observed', match[2]


def matches_home_uid(words, roi, expected_uid: str) -> bool:
    _, _, digits = _home_label(words, validate_uid_roi(roi), MIN_UID_CONFIDENCE)
    return digits is not None and digits == expected_uid


def read_frame_uid(
    page_state: str,
    words: Sequence[Mapping[str, Any]],
    roi: tuple[int, int, int, int] = DEFAULT_HOME_UID_ROI,
    *,
    min_score: float = MIN_UID_CONFIDENCE,
) -> dict[str, Any]:
    roi = validate_uid_roi(roi)
    if page_state == 'home':
        status, reason, digits = _home_label(words, roi, min_score)
    else:
        status, reason, digits = 'wrong_page', f'page_not_home:{page_state}', None
    return {'status': status, 'reason': reason, 'page_state': page_state,
            'uid_sha256': uid_sha256(digits) if digits else None,
            'uid_masked': mask_uid(digits) if digits else None, 'roi': list(roi)}


def verify_uid_frames(
    frames: Sequence[tuple[str, Sequence[Mapping[str, Any]]]],
    *,
    account: str = 'current',
    expected_uid_sha256: str | None,
    expected_uid_masked: str | None = None,
    roi: tuple[int, int, int, int] = DEFAULT_HOME_UID_ROI,
    min_score: float = MIN_UID_CONFIDENCE,
    binding_source: Literal['roster', 'verified_isolation', 'none'] = 'none',
) -> dict[str, Any]:
    roi = validate_uid_roi(roi)
    page_states = [state for state, _ in frames]

    def report(status: str, reason: str, observed: str | None = None) -> dict[str, Any]:
        expected = expected_uid_masked if expected_uid_sha256 is not None else None
        if not isinstance(expected, str) or not UID_MASKED_RE.fullmatch(expected):
            expected = None
        if status == 'matched':
            expected = expected or observed
        return {'account': account, 'status': status, 'can_write': status == 'matched', 'reason': reason,
                'page_states': page_states, 'observed_uid_masked': observed, 'expected_uid_masked': expected,
                'frames_checked': len(frames), 'roi': list(roi), 'game_input': False, 'binding_source': binding_source}

    if len(frames) < 2:
        return report('wrong_page', 'insufficient_frames')
    readings = [read_frame_uid(state, words, roi, min_score=min_score) for state, words in frames]
    for status in ('wrong_page', 'occluded', 'missing'):
        issue = next((reading for reading in readings if reading['status'] == status), None)
        if issue:
            reason = issue['reason']
            if status == 'wrong_page':
                reason = 'page_changed_during_check' if 'home' in page_states else 'page_not_home'
            return report(status, reason)

    observed = readings[0]['uid_sha256']
    if any(reading['uid_sha256'] != observed for reading in readings[1:]):
        return report('wrong_page', 'uid_changed_between_frames')
    masked = readings[0]['uid_masked']
    if expected_uid_sha256 is None:
        return report('unbound', 'account_uid_unbound', masked)
    if observed == expected_uid_sha256:
        if expected_uid_masked is not None and expected_uid_masked != masked:
            return report('mismatch', 'binding_mask_mismatch', masked)
        return report('matched', 'uid_matched', masked)
    return report('mismatch', 'uid_mismatch', masked)


def observe_uid_frames(
    vision: Any,
    *,
    roi: tuple[int, int, int, int] = DEFAULT_HOME_UID_ROI,
    count: int = 2,
    first_state: str | None = None,
) -> list[tuple[str, list[dict[str, Any]]]]:
    """With first_state, include the current full observation's image as frame one."""
    roi = validate_uid_roi(roi)
    if type(count) is not int or count < 2:
        raise ValueError('UID verification requires at least two frames')
    frames = []
    for index in range(count):
        state = first_state if index == 0 else None
        if state is None:
            state = vision.observe(save=False, detail='state', maintain_cache=False)['state']
        words = vision.read_words(roi, image=vision.last_image) if state == 'home' else []
        frames.append((state, words))
    return frames
