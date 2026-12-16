"""Read home UID labels in memory and report only masked account identities."""
import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from typing import Any, Literal

DEFAULT_HOME_UID_ROI: tuple[int, int, int, int] = (20, 610, 280, 52)
MIN_UID_CONFIDENCE: float = 0.9
UID_DIGITS_RE = re.compile(r'^[1-9][0-9]{5,15}$')
UID_MASKED_RE = re.compile(r'^[1-9][0-9]\*{4}[0-9]{2}$')
_UID_LABEL = re.compile(r'((?ai:U?ID)\s*[:：]?\s*)([1-9][0-9]{5,15})')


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
    return _UID_LABEL.sub(lambda match: match[1] + mask_uid(match[2]), text)


def redact_home_observation(observation: Mapping[str, Any], roi: tuple[int, int, int, int]) -> dict[str, Any]:
    """Protect split OCR labels as well as complete ID lines in account evidence."""
    result = dict(observation)
    words = observation.get('words', [])
    text = observation.get('recognized_text', '')
    hidden = {match[2] for match in _UID_LABEL.finditer(text)}
    for word in words:
        x, y, w, h = word.get('box', (0, 0, 0, 0))
        if any(x < left + width and x + w > left and y < top + height and y + h > top
               for left, top, width, height in (DEFAULT_HOME_UID_ROI, roi)):
            hidden.add(word['text'].strip())

    def safe(text):
        return '****' if text.strip() in hidden else redact_uid_text(text)

    if 'words' in result:
        result['words'] = [{**word, 'text': safe(word['text'])} for word in words]
    if 'recognized_text' in result:
        result['recognized_text'] = '\n'.join(safe(line) for line in text.split('\n'))
    if 'stage_text' in result:
        result['stage_text'] = [safe(line) for line in result['stage_text']]
    return result


def read_frame_uid(
    page_state: str,
    words: Sequence[Mapping[str, Any]],
    roi: tuple[int, int, int, int] = DEFAULT_HOME_UID_ROI,
    *,
    min_score: float = MIN_UID_CONFIDENCE,
) -> dict[str, Any]:
    roi = validate_uid_roi(roi)

    def reading(status: str, reason: str, digits: str | None = None) -> dict[str, Any]:
        return {'status': status, 'reason': reason, 'page_state': page_state,
                'uid_sha256': uid_sha256(digits) if digits else None,
                'uid_masked': mask_uid(digits) if digits else None, 'roi': list(roi)}

    if page_state != 'home':
        return reading('wrong_page', f'page_not_home:{page_state}')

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
            return reading('occluded', 'uid_box_outside_roi')
        score = word.get('score')
        if not (isinstance(score, (int, float)) and not isinstance(score, bool) and score >= min_score):
            return reading('occluded', 'uid_low_confidence')
        text = word.get('text')
        if not isinstance(text, str) or not text.strip():
            return reading('occluded', 'uid_label_invalid')
        parts.append((bx, text))

    if not parts:
        return reading('missing', 'uid_missing_in_roi')
    if len(parts) > 3:
        return reading('occluded', 'uid_too_many_words')
    label = ' '.join(text for _, text in sorted(parts, key=lambda part: part[0]))
    # Two complete numbers can otherwise collapse into one valid 12–16 digit UID.
    if len(re.findall(r'[1-9][0-9]{5,}', label)) > 1:
        return reading('occluded', 'uid_conflicting_numbers')
    match = _UID_LABEL.fullmatch(''.join(label.split()))
    if not match:
        return reading('occluded', 'uid_label_invalid')
    return reading('ok', 'uid_observed', match[2])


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
        return report('matched', 'uid_matched', masked)
    return report('mismatch', 'uid_mismatch', masked)


def observe_uid_frames(
    vision: Any,
    *,
    roi: tuple[int, int, int, int] = DEFAULT_HOME_UID_ROI,
    count: int = 2,
) -> list[tuple[str, list[dict[str, Any]]]]:
    """Collect transient OCR input for verify_uid_frames on the original state images."""
    roi = validate_uid_roi(roi)
    if type(count) is not int or count < 2:
        raise ValueError('UID verification requires at least two frames')
    frames = []
    for _ in range(count):
        state = vision.observe(save=False, detail='state', maintain_cache=False)['state']
        words = vision.read_words(roi, image=vision.last_image) if state == 'home' else []
        frames.append((state, words))
    return frames
