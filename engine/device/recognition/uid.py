"""Read home UID labels in memory and report only masked account identities."""
import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from functools import cached_property
from itertools import combinations
from typing import Any, Literal

DEFAULT_HOME_UID_ROI: tuple[int, int, int, int] = (20, 610, 280, 52)
# Current CN home layout puts the ID under the doctor's name, above the news carousel.
PROFILE_UID_ROI: tuple[int, int, int, int] = (46, 414, 214, 36)
MIN_UID_CONFIDENCE: float = 0.9
UID_DIGITS_RE = re.compile(r'^[1-9][0-9]{5,15}$')
UID_MASKED_RE = re.compile(r'^[1-9][0-9]\*{4}[0-9]{2}$')
UID_ALIAS_RE = re.compile(
    r'^\s*[0-9](?:[\s-]*[0-9]){5,15}\s*$'
    r'|(?:^|[\W_])[Uu]?[Ii][Dd][\s_:：-]*[0-9](?:[\s_-]*[0-9]){5,15}(?![0-9])'
)
_UID_LABEL = re.compile(r'((?ai:U?ID)\s*[:：]?\s*)([1-9][0-9]{5,15})')
_UID_SPACED_LABEL = re.compile(r'(?ai:U?ID)[\s_:：-]*[0-9](?:[\s-]*[0-9]){5,}')
_UID_MASKED_LABEL = re.compile(r'(?ai:U?ID)\s*[:：]?\s*(?:[1-9][0-9]\*{4}[0-9]{2}|\*{4})')
_UID_PREFIX_RE = re.compile(r'^(?ai:U?ID)\s*[:：]?$')
_UID_ROI_PREFIX_RE = re.compile(r'(?ai:^U?ID(?:\s*[:：]|\s+(?=[0-9*])))')
UID_IN_TEXT_RE = re.compile(r'((?ai:U?ID)[\s_:：-]*)?([0-9](?:[\s-]*[0-9]){5,})')
_ISO_TIMESTAMP = (
    r'(?:19|20)\d{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])'
    r'(?:[T\s](?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?'
)
_DATE_OR_UID_RE = re.compile(
    r'(?P<label>(?ai:U?ID)[\s_:：-]*)(?P<labeled_digits>[0-9](?:[\s-]*[0-9]){5,})'
    rf'|(?P<timestamp>(?<!\d)(?<!\d-)(?<!\d-\s)(?<!\d\s-\s)(?:{_ISO_TIMESTAMP}\s+-\s+{_ISO_TIMESTAMP}|{_ISO_TIMESTAMP})'
    r'(?!\d)(?!\s*-\s*\d))'
    r'|(?P<bare_digits>[0-9](?:[\s-]*[0-9]){5,})'
)
_DIAGNOSTIC_FIELDS = {
    'error', 'errors', 'detail', 'message', 'reason', 'warnings', 'diagnostics', 'recent_events',
    'events', 'completion_events', 'facts', 'evidence', 'diagnostic_evidence', 'logs',
    'ocr', 'matches', 'steps', 'tried', 'taskchains', 'last_match', 'waits', 'screencap_failures', 'uid', 'UID',
}
_LOG_METADATA = re.compile(
    r'''(?ix)\b(?:(?:parent_)?run_id["']?(?:\s*[:=]\s*["']?|\s+)[a-f0-9]{1,64}'''
    r'''|(?:\w+_)?counts?["']?(?:\s*[:=]\s*["']?|\s+)[0-9]+)\b'''
    r'|(?<=[\\/])(?P<run_path>[a-f0-9]{1,64})(?=[\\/])'
)
_HOME_OCR_FIELDS = {'recognized_text', 'words', 'stage_text', 'matches'}
_HOME_PROTECTED_STATES = frozenset({
    'home', 'unknown', 'android_desktop', 'quick_menu', 'announcement', 'daily_supplies', 'monthly_sign_in', 'data_sync_prompt',
    'login_expired', 'login_title',
})
_HOME_POSSIBLE_STATES = frozenset({
    'navigable_page', 'reward', 'video_resource_prompt', 'sanity_prompt', 'base_exit_confirm',
})
_HOME_STRONG_CUES = ('公开招募', '干员寻访', '角色管理')
_HOME_TEXT_CUES = (*_HOME_STRONG_CUES, '采购中心', '基建', '仓库')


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


def home_uid_rois(explicit_roi=None, *, allow_invalid_config=False) -> tuple[tuple[int, int, int, int], ...]:
    """Pixel-only captures and uncertain pages always cover both home locations."""
    try:
        configured = configured_uid_roi()
    except ValueError:
        if not allow_invalid_config:
            raise
        configured = None
    regions = [DEFAULT_HOME_UID_ROI, PROFILE_UID_ROI]
    if configured:
        regions.append(configured)
    if explicit_roi is not None:
        regions.append(validate_uid_roi(explicit_roi))
    return tuple(dict.fromkeys(regions))


def _confident(score, minimum):
    return type(score) in (int, float) and minimum <= score <= 1


def home_label_roi(frame) -> tuple[int, int, int, int] | None:
    """Use the public, masked label only to locate the crop. Identity still requires two raw reads."""
    if frame.get('state') != 'home':
        return None
    locations = set()
    for word in frame.get('words', []):
        if (not isinstance(word, Mapping) or not _confident(word.get('score'), MIN_UID_CONFIDENCE)
                or not _UID_ROI_PREFIX_RE.match(str(word.get('text', '')).strip())):
            continue
        for roi in (DEFAULT_HOME_UID_ROI, PROFILE_UID_ROI):
            if _box_overlaps(word.get('box'), [roi]):
                locations.add(roi)
    if len(locations) > 1:
        from ...errors import InterventionRequired
        raise InterventionRequired('identity_not_verified: competing home UID locations')
    return next(iter(locations), None)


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


def _uid_spans(text: str) -> list[tuple[int, int]]:
    return [match.span() for match in _DATE_OR_UID_RE.finditer(text) if match.group('timestamp') is None]


def has_uid_in_text(text: str) -> bool:
    return bool(_uid_spans(text))


def redact_uid_text(text: str) -> str:
    def replace(match: re.Match[str]) -> str:
        if match.group('timestamp') is not None:
            return match.group(0)
        label = match.group('label') or ''
        raw = match.group('labeled_digits') or match.group('bare_digits') or ''
        digits = re.sub(r'[\s-]+', '', raw)
        return label + (mask_uid(digits) if label and normalize_uid(digits) else '****')

    return _DATE_OR_UID_RE.sub(replace, text)


def _valid_box(box: object) -> tuple[float, float, float, float] | None:
    if (not isinstance(box, (list, tuple)) or len(box) != 4
            or not all(isinstance(n, (int, float)) and not isinstance(n, bool) for n in box)):
        return None
    bx, by, bw, bh = box
    return (float(bx), float(by), float(bw), float(bh)) if bw > 0 and bh > 0 else None


def _clamp_box(box: object) -> tuple[int, int, int, int] | None:
    parsed = _valid_box(box)
    if parsed is None:
        return None
    bx, by, bw, bh = parsed
    x0 = max(0, min(1280, math.floor(bx)))
    y0 = max(0, min(720, math.floor(by)))
    x1 = max(0, min(1280, math.ceil(bx + bw)))
    y1 = max(0, min(720, math.ceil(by + bh)))
    return (x0, y0, x1 - x0, y1 - y0) if x1 > x0 and y1 > y0 else None


def _box_overlaps(box: object, regions: Sequence[tuple[int, int, int, int]]) -> bool:
    parsed = _valid_box(box)
    if parsed is None:
        return False
    x, y, w, h = parsed
    return any(
        x < left + width and x + w > left and y < top + height and y + h > top
        for left, top, width, height in regions
    )


def _box_contained(box: tuple[int, int, int, int], regions: Sequence[tuple[int, int, int, int]]) -> bool:
    x, y, w, h = box
    return any(
        left <= x and x + w <= left + width and top <= y and y + h <= top + height
        for left, top, width, height in regions
    )


def _spatial_word_entries(words: Sequence[Any]) -> list[tuple[int, tuple[float, float, float, float] | None, str]]:
    entries: list[tuple[int, tuple[float, float, float, float] | None, str]] = []
    for index, word in enumerate(words):
        if isinstance(word, str) and word:
            entries.append((index, None, word))
        elif isinstance(word, Mapping) and isinstance(word.get('text'), str) and word['text']:
            entries.append((index, _valid_box(word.get('box')), word['text']))
    return entries


def _same_row(
    first: tuple[float, float, float, float],
    second: tuple[float, float, float, float],
    *,
    ratio: float = 0.75,
    floor: float = 12.0,
) -> bool:
    _, y0, _, h0 = first
    _, y1, _, h1 = second
    cy0, cy1 = y0 + h0 / 2, y1 + h1 / 2
    return abs(cy0 - cy1) <= max(min(h0, h1) * ratio, floor)


def _horizontal_segments(
    entries: Sequence[tuple[int, tuple[float, float, float, float] | None, str]],
) -> list[list[tuple[int, tuple[float, float, float, float] | None, str]]]:
    """Build order-invariant, non-chaining local horizontal runs at tight and loose row tolerances."""
    boxed: list[tuple[int, tuple[float, float, float, float], str]] = [
        (index, box, text) for index, box, text in entries if box is not None
    ]
    segments: list[list[tuple[int, tuple[float, float, float, float] | None, str]]] = []
    seen: set[tuple[int, ...]] = set()
    for ratio, floor in ((0.5, 8.0), (0.75, 12.0)):
        for seed in boxed:
            seed_idx, seed_box, _ = seed
            seed_cy = seed_box[1] + seed_box[3] / 2
            row = [item for item in boxed if _same_row(seed_box, item[1], ratio=ratio, floor=floor)]
            row.sort(key=lambda item: (item[1][0], abs(item[1][1] + item[1][3] / 2 - seed_cy), item[0]))
            # Drop only vertically stacked boxes from a different line, keeping same-line OCR padding overlaps.
            clean: list[tuple[int, tuple[float, float, float, float], str]] = []
            for item in row:
                if not clean:
                    clean.append(item)
                    continue
                prev_box = clean[-1][1]
                cur_box = item[1]
                prev_cy = prev_box[1] + prev_box[3] / 2
                cur_cy = cur_box[1] + cur_box[3] / 2
                overlap_x = min(prev_box[0] + prev_box[2], cur_box[0] + cur_box[2]) - max(prev_box[0], cur_box[0])
                vertically_stacked = (overlap_x > min(prev_box[2], cur_box[2]) * 0.5
                                      and abs(prev_cy - cur_cy) > min(prev_box[3], cur_box[3]) * 0.4)
                if vertically_stacked:
                    prev_dist = abs(prev_cy - seed_cy)
                    cur_dist = abs(cur_cy - seed_cy)
                    if item[0] == seed_idx or (clean[-1][0] != seed_idx and cur_dist < prev_dist):
                        clean[-1] = item
                    continue
                clean.append(item)
            pos = next((i for i, item in enumerate(clean) if item[0] == seed_idx), None)
            if pos is None:
                continue
            left = pos
            while left > 0:
                prev_box, cur_box = clean[left - 1][1], clean[left][1]
                gap = cur_box[0] - (prev_box[0] + prev_box[2])
                if gap > max(80.0, max(prev_box[3], cur_box[3]) * 3.0):
                    break
                left -= 1
            right = pos
            while right + 1 < len(clean):
                cur_box, next_box = clean[right][1], clean[right + 1][1]
                gap = next_box[0] - (cur_box[0] + cur_box[2])
                if gap > max(80.0, max(cur_box[3], next_box[3]) * 3.0):
                    break
                right += 1
            run = clean[left:right + 1]
            key = tuple(item[0] for item in run)
            if key not in seen:
                seen.add(key)
                segments.append(list(run))
    segments.sort(key=lambda seg: (seg[0][1][1], seg[0][1][0]) if seg[0][1] is not None else (0.0, 0.0))
    for entry in entries:
        if entry[1] is None:
            segments.append([entry])
    return segments


def _segment_matches(
    segment: Sequence[tuple[int, tuple[float, float, float, float] | None, str]],
    pattern: re.Pattern[str] | None,
) -> list[set[int]]:
    """Return participating word indices for each match span on one horizontal segment."""
    spans: list[tuple[int, int, int]] = []
    parts: list[str] = []
    offset = 0
    for index, _, text in segment:
        stripped = text.strip()
        if not stripped:
            continue
        if parts:
            offset += 1
        start = offset
        parts.append(stripped)
        offset += len(stripped)
        spans.append((start, offset, index))
    if not parts:
        return []
    joined = ' '.join(parts)
    match_spans = _uid_spans(joined) if pattern is None else [match.span() for match in pattern.finditer(joined)]
    groups: list[set[int]] = []
    for m_start, m_end in match_spans:
        participating = {idx for start, end, idx in spans if start < m_end and end > m_start}
        if participating:
            groups.append(participating)
    return groups


class _WordLayout:
    """One OCR pass. Its line grouping lives only while preparing this observation."""

    def __init__(self, words):
        self.entries = (_spatial_word_entries(words)
                        if isinstance(words, Sequence) and not isinstance(words, (str, bytes)) else [])

    @cached_property
    def segments(self):
        return _horizontal_segments(self.entries) if self.entries else []

    def uid_indices(self, regions: Sequence[tuple[int, int, int, int]] = ()) -> set[int]:
        matched = set()
        for index, box, text in self.entries:
            if has_uid_in_text(text) or (regions and (
                    _box_overlaps(box, regions) or text.strip() == '****' or UID_MASKED_RE.fullmatch(text.strip())
                    or _UID_MASKED_LABEL.search(text))):
                matched.add(index)
        patterns = [_UID_SPACED_LABEL, _UID_LABEL, None]
        if regions:
            patterns.append(_UID_MASKED_LABEL)
        unboxed = [entry for entry in self.entries if entry[1] is None]
        segments = self.segments + ([unboxed] if len(unboxed) > 1 else [])
        for segment in segments:
            for pattern in patterns:
                for group in _segment_matches(segment, pattern):
                    matched.update(group)
        return matched


def _observation_texts(observation: Mapping[str, Any], layout: _WordLayout) -> list[str]:
    texts: list[str] = []
    recognized = observation.get('recognized_text')
    if isinstance(recognized, str) and recognized:
        texts.append(recognized)
    stage_text = observation.get('stage_text')
    if isinstance(stage_text, Sequence) and not isinstance(stage_text, (str, bytes)):
        texts.extend(line for line in stage_text if isinstance(line, str) and line)
    if layout.entries:
        texts.append('\n'.join(text for _, _, text in layout.entries))
        texts.append('\n'.join(' '.join(text for _, _, text in segment) for segment in layout.segments))
    return texts


def _observation_has_uid_label(observation: Mapping[str, Any], layout: _WordLayout) -> bool:
    return any(_UID_LABEL.search(text) or _UID_SPACED_LABEL.search(text) or _UID_MASKED_LABEL.search(text)
               for text in _observation_texts(observation, layout))


def _observation_has_home_uid_evidence(
    observation: Mapping[str, Any],
    regions: Sequence[tuple[int, int, int, int]],
    layout: _WordLayout,
) -> bool:
    if layout.entries:
        in_roi: set[int] = set()
        for index, box, text in layout.entries:
            stripped = text.strip()
            if stripped == '****' or UID_MASKED_RE.fullmatch(stripped):
                return True
            if box is None or not _box_overlaps(box, regions):
                continue
            in_roi.add(index)
            if (has_uid_in_text(text)
                    or _UID_PREFIX_RE.fullmatch(stripped) or _UID_ROI_PREFIX_RE.search(stripped)):
                return True
        if in_roi:
            for segment in layout.segments:
                if any(index in in_roi for index, _, _ in segment):
                    for pattern in (_UID_SPACED_LABEL, _UID_LABEL, None):
                        if any(group & in_roi for group in _segment_matches(segment, pattern)):
                            return True
    combined = '\n'.join(_observation_texts(observation, layout))
    if not combined:
        return False
    compact = re.sub(r'\s+', '', combined)
    state = observation.get('state')
    if state is None and any(cue in compact for cue in _HOME_STRONG_CUES):
        return True
    return sum(cue in compact for cue in _HOME_TEXT_CUES) >= 2


def protected_uid_rois(
    observation: Mapping[str, Any],
    explicit_roi: tuple[int, int, int, int] | None = None,
    *,
    allow_invalid_config: bool = False,
    layout: _WordLayout | None = None,
) -> tuple[tuple[int, int, int, int], ...]:
    """Return UID ROIs to protect whenever home UID text or pixels may be visible."""
    state = observation.get('state')
    if state in _HOME_PROTECTED_STATES or explicit_roi is not None:
        return home_uid_rois(explicit_roi, allow_invalid_config=allow_invalid_config)
    layout = layout or _WordLayout(observation.get('words'))
    has_label = _observation_has_uid_label(observation, layout)
    if state is not None and state not in _HOME_POSSIBLE_STATES and not has_label:
        return ()
    rois = home_uid_rois(allow_invalid_config=allow_invalid_config)
    if has_label or _observation_has_home_uid_evidence(observation, rois, layout):
        return rois
    return ()


def protected_mask_boxes(
    observation: Mapping[str, Any],
    rois: Sequence[tuple[int, int, int, int]],
    *,
    indices: set[int] | None = None,
) -> tuple[tuple[int, int, int, int], ...]:
    """Expand fixed UID ROIs with any UID word boxes that extend past ROI bounds."""
    rois = tuple(dict.fromkeys((DEFAULT_HOME_UID_ROI, *rois)))
    extra: list[tuple[int, int, int, int]] = []
    words = observation.get('words')
    if isinstance(words, Sequence) and not isinstance(words, (str, bytes)):
        if indices is None:
            indices = _WordLayout(words).uid_indices(rois)
        for index in indices:
            word = words[index]
            if not isinstance(word, Mapping):
                continue
            clamped = _clamp_box(word.get('box'))
            if clamped is not None and not _box_contained(clamped, rois):
                extra.append(clamped)
    return tuple(dict.fromkeys((*rois, *extra)))


def _diagnostic_word_indices(words: Sequence[Any]) -> set[int]:
    """Find split OCR words that combine into a UID inside structured diagnostic payloads."""
    return _WordLayout(words).uid_indices()


def _has_ocr_words(value: Any) -> bool:
    if not isinstance(value, (list, tuple)) or not value:
        return False
    return any(isinstance(item, Mapping) and isinstance(item.get('text'), str) for item in value)


def _has_word_items(value: Any) -> bool:
    if not isinstance(value, (list, tuple)) or not value:
        return False
    return any(isinstance(item, str) or (isinstance(item, Mapping) and isinstance(item.get('text'), str))
               for item in value)


def has_uid_in_value(value: Any) -> bool:
    """Detect raw, split or spatially adjacent OCR UIDs anywhere in a structured payload."""
    if isinstance(value, Mapping):
        words = value.get('words')
        if isinstance(words, (list, tuple)) and _has_word_items(words) and _diagnostic_word_indices(words):
            return True
        return any(has_uid_in_value(key) or has_uid_in_value(item) for key, item in value.items())
    if isinstance(value, (list, tuple)):
        if _has_ocr_words(value) and _diagnostic_word_indices(value):
            return True
        return any(has_uid_in_value(item) for item in value)
    return has_uid_in_text(str(value))


def _mask_token(raw: str) -> str:
    stripped = raw.strip()
    prefix = _UID_ROI_PREFIX_RE.match(stripped)
    # Retain only the public anchor when OCR separates ID from its digits or drops the colon.
    if not prefix and (_UID_PREFIX_RE.fullmatch(stripped) or _UID_LABEL.fullmatch(stripped)):
        return 'ID:****'
    return f'{prefix[0]}****' if prefix else '****'


def _diagnostic_text(text: str, run_id: str | None) -> str:
    """Keep explicit run IDs and counters even when their digits resemble an OCR UID."""
    parts = []
    start = 0
    for marker in _LOG_METADATA.finditer(text):
        if marker['run_path'] and marker['run_path'] != run_id:
            continue
        parts.extend((redact_uid_text(text[start:marker.start()]), marker[0]))
        start = marker.end()
    parts.append(redact_uid_text(text[start:]))
    return ''.join(parts)


def redact_diagnostics(value: Any, *, home_indices: set[int] | None = None) -> Any:
    """Redact error payloads at any depth while preserving task IDs, times and quantities."""
    run_id = value.get('run_id') if isinstance(value, Mapping) else None

    def clean_sequence(items: list[Any] | tuple[Any, ...], flagged: set[int]) -> Any:
        cleaned_items = []
        for idx, entry in enumerate(items):
            if idx in flagged:
                if isinstance(entry, str):
                    cleaned_items.append(_mask_token(entry))
                elif isinstance(entry, Mapping):
                    cleaned_entry = clean(entry, True)
                    cleaned_items.append({**cleaned_entry, 'text': _mask_token(str(entry.get('text', '')))})
                else:
                    cleaned_items.append(clean(entry, True))
            else:
                cleaned_items.append(clean(entry, True))
        return tuple(cleaned_items) if isinstance(items, tuple) else cleaned_items

    def clean(item: Any, diagnostic: bool) -> Any:
        if isinstance(item, Mapping):
            prepared = item is value and home_indices is not None
            home = prepared or bool('state' in item and protected_uid_rois(item, allow_invalid_config=True))
            result = {}
            for key, field in item.items():
                sensitive = (key in _DIAGNOSTIC_FIELDS or home and key in _HOME_OCR_FIELDS
                             or isinstance(key, str) and key.endswith(('_error', '_errors')))
                is_sensitive = diagnostic or sensitive
                if (key in ('run_id', 'parent_run_id') and isinstance(field, str)
                        and re.fullmatch('[0-9a-f]{1,64}', field)):
                    result[key] = field
                elif is_sensitive and key == 'words' and isinstance(field, (list, tuple)) and _has_word_items(field):
                    flagged = home_indices if prepared and home_indices is not None else _diagnostic_word_indices(field)
                    result[key] = clean_sequence(field, flagged)
                elif is_sensitive and key in ('uid', 'UID') and type(field) is int:
                    result[key] = '****'
                else:
                    result[key] = clean(field, is_sensitive)
            return result
        if isinstance(item, (list, tuple)):
            if diagnostic and _has_ocr_words(item):
                return clean_sequence(item, _diagnostic_word_indices(item))
            cleaned = [clean(field, diagnostic) for field in item]
            return tuple(cleaned) if isinstance(item, tuple) else cleaned
        if diagnostic and isinstance(item, str):
            return _diagnostic_text(item, run_id)
        return item

    return clean(value, isinstance(value, str))


def _redact_home_observation(observation: Mapping[str, Any], indices: set[int]) -> dict[str, Any]:
    """Protect split OCR labels as well as complete ID lines in account evidence."""
    result = dict(observation)
    words = observation.get('words', [])
    text = observation.get('recognized_text', '')
    hidden = {match[2] for match in _UID_LABEL.finditer(text)}
    for index in indices:
        word = words[index]
        raw = word if isinstance(word, str) else word.get('text', '') if isinstance(word, Mapping) else ''
        stripped = str(raw).strip()
        if stripped:
            hidden.add(stripped)
    substrings = sorted(
        (token for token in hidden if sum(ch.isdigit() for ch in token) >= 3 or _UID_ROI_PREFIX_RE.search(token)),
        key=len, reverse=True,
    )

    def safe(line: str) -> str:
        if line.strip() in hidden:
            return _mask_token(line)
        cleaned = line
        for token in substrings:
            cleaned = cleaned.replace(token, _mask_token(token))
        return redact_uid_text(cleaned)

    if isinstance(words, (list, tuple)) and any(isinstance(word, str) for word in words):
        result['words'] = [safe(word) if isinstance(word, str) else word for word in words]
    if 'recognized_text' in result:
        result['recognized_text'] = '\n'.join(safe(line) for line in text.split('\n'))
    if 'stage_text' in result:
        result['stage_text'] = [safe(line) for line in result['stage_text']]
    return redact_diagnostics(result, home_indices=indices)


def prepare_observation(
    observation: Mapping[str, Any], explicit_roi: tuple[int, int, int, int] | None = None,
) -> tuple[Mapping[str, Any], tuple[tuple[int, int, int, int], ...]]:
    """Derive public OCR and pixel masks from the same unmodified word positions."""
    layout = _WordLayout(observation.get('words'))
    rois = protected_uid_rois(observation, explicit_roi, layout=layout)
    if not rois:
        return observation, ()
    indices = layout.uid_indices(rois)
    return _redact_home_observation(observation, indices), protected_mask_boxes(observation, rois, indices=indices)


def redact_home_observation(observation: Mapping[str, Any], roi: tuple[int, int, int, int]) -> dict[str, Any]:
    public, _ = prepare_observation(observation, roi)
    return dict(public)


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
        if not _confident(score, min_score):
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
    check_location: bool = False,
) -> list[tuple[str, list[dict[str, Any]]]]:
    """With first_state, include the current full observation's image as frame one."""
    roi = validate_uid_roi(roi)
    if type(count) is not int or count < 2:
        raise ValueError('UID verification requires at least two frames')
    frames = []
    for index in range(count):
        state = first_state if index == 0 else None
        if state is None:
            frame = vision.observe(save=False, detail='state', maintain_cache=False)
            state = frame['state']
            # A missing full-frame hint is inconclusive. A competing hint vetoes the crop.
            if check_location and (location := home_label_roi(frame)) and location != roi:
                from ...errors import InterventionRequired
                raise InterventionRequired('identity_not_verified: home UID location changed between frames')
        words = vision.read_words(roi, image=vision.last_image) if state == 'home' else []
        frames.append((state, words))
    return frames
