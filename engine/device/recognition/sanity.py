"""Read sanity from stage and home frames, including ambiguous regional OCR."""
import re

from ..labels import joined_words
from ..regions import connected_regions


def home_sanity_labels(words):
    candidates = list(words) + joined_words(words, [600, 100, 400, 250], .6)
    return [(word, int(match[1])) for word in candidates if word.get('score', 0) >= .6
            for match in [re.fullmatch(r'理智\s*/\s*(\d+)', word.get('text', '').strip())] if match]


def _home_numeric_region(words):
    """Return the caption and crop together so the wide pass uses the same anchor."""
    labels = home_sanity_labels(words)
    if len({capacity for _, capacity in labels}) != 1:
        return None, None
    label = max(labels, key=lambda item: item[0].get('score', 0))[0]
    x, y, width, height = label['box']
    # The value is above the caption's right side; exclude its lightning diamond.
    left = round(x + width * .27)
    right, top, bottom = min(1280, x + width + 4), max(0, y - height * 3), max(0, y - 6)
    if right <= left or bottom <= top:
        return None, None
    return label, [left, top, right - left, bottom - top]


def home_sanity_roi(words):
    return _home_numeric_region(words)[1]


def home_sanity_extended_roi(words, image=None):
    label, roi = _home_numeric_region(words)
    if label is None or roi is None:
        return None
    x, y, width, height = roi
    hinted = any(re.fullmatch(r'0?\d{3}', w.get('text', '').strip()) and int(w['text'].strip()) >= 100 and
                 (w['text'].startswith('0') or w.get('score', 0) >= .95)
                 and abs(w['box'][1] - y) < height and w['box'][0] < x
                 and w['box'][0] + w['box'][2] >= x for w in words
                 if not w.get('source', '').startswith('home_sanity'))
    # A full-frame two-digit value can expose a clipped tens digit as well.
    regional = {w['text'].strip() for w in words if w.get('source') == 'home_sanity_value_ocr'
                and re.fullmatch(r'\d+', w.get('text', '').strip())}
    hinted |= len(regional) > 1
    hinted |= any(re.fullmatch(r'\d{2}', w.get('text', '').strip()) and w.get('score', 0) >= .6
                  and (len(regional) > 1 or w['text'].strip() not in regional) and abs(w['box'][1] - y) < height
                  and w['box'][0] < x and w['box'][0] + w['box'][2] >= x for w in words
                  if not w.get('source', '').startswith('home_sanity'))
    left = max(0, label['box'][0] - 12)
    if not hinted and image is not None and getattr(image, 'ndim', None) == 3 and hasattr(image, 'dtype'):
        import numpy as np
        if isinstance(image, np.ndarray):
            origin = max(0, x - 85)
            crop = image[y:y + height, origin:x + 12]
            darkest, brightest = crop.min(axis=2), crop.max(axis=2)
            masks = ((darkest > 175) & (brightest.astype(int) - darkest < 65), brightest < 110)
            for mask in masks:
                for dx, _, cw, ch, area in connected_regions(mask):
                    if ch >= 40 and 5 <= cw <= ch * .42 and area >= cw * ch * .35:
                        candidate = origin + dx
                        if candidate < x - 5:
                            left, hinted = min(left, candidate - 3), True
    return [max(0, left), y, x + width - max(0, left), height] if hinted else None


def home_sanity(words, checked=False):
    labels = home_sanity_labels(words)
    capacities = {capacity for _, capacity in labels}
    if not capacities:
        return None
    if len(capacities) != 1:
        return None, None
    capacity = capacities.pop()
    regional = [word for word in words if word.get('source') == 'home_sanity_value_ocr'
                and word.get('score', 0) >= .9 and re.fullmatch(r'\d+', word.get('text', '').strip())]
    confirmed_regions = []
    for value in {word['text'].strip() for word in regional}:
        same = [word for word in regional if word['text'].strip() == value]
        passes = {word.get('read_pass') for word in same}
        if {'normal', 'contrast'} <= passes or passes <= {None} and len(same) >= 2:
            confirmed_regions.extend(same)
    broad = set()
    for word in words:
        if word.get('score', 0) < .6 or word.get('source', '').startswith('home_sanity'):
            continue
        text = word.get('text', '').strip()
        if not re.fullmatch(r'\d+', text):
            continue
        x, y, width, height = word['box']
        fragment = any(len(text) < len(full['text'].strip()) and text in full['text'].strip()
                       and full['box'][0] <= x and full['box'][1] <= y
                       and x + width <= full['box'][0] + full['box'][2]
                       and y + height <= full['box'][1] + full['box'][3] for full in confirmed_regions)
        if fragment:
            continue
        for label, _ in labels:
            lx, ly, lw, lh = label['box']
            overlap = min(x + width, lx + lw) - max(x, lx)
            near_left = -20 <= lx - x - width <= max(height * 2, 100)
            near_above = -8 <= ly - y - height <= max(height, lh * 2)
            if near_above and (overlap >= min(width, lw) * .5 or near_left):
                broad.add(int(text))
    numeric = {int(word['text'].strip()) for word in words if word.get('source') == 'home_sanity_value_ocr'
               and word.get('score', 0) >= .6 and re.fullmatch(r'\d+', word.get('text', '').strip())}
    if checked:
        wide_words = [w for w in words if w.get('source') == 'home_sanity_wide_ocr'
                      and w.get('score', 0) >= .85 and re.fullmatch(r'\d+', w.get('text', '').strip())]
        wide = {int(w['text'].strip()) for w in wide_words}
        if len(wide) == 1:
            value = next(iter(wide))
            passes = {w.get('read_pass') for w in wide_words if int(w['text'].strip()) == value}
            confirmed = {'normal', 'contrast'} <= passes
            strong = any(w.get('score', 0) >= .97 for w in wide_words)
            corroborated = any(int(w['text'].strip()) == value and (w['text'].startswith('0') or w.get('score', 0) >= .95)
                               for w in words if not w.get('source', '').startswith('home_sanity')
                               and re.fullmatch(r'\d+', w.get('text', '').strip()) and w['box'][1] >= 100)
            if value in broad and (confirmed or strong and corroborated):
                return value, capacity
            # Two complete-region passes may restore a missing leading digit.
            # Keep genuine conflicting prefixes available for caller inspection.
            if confirmed and (not broad or all(str(value).endswith(str(item)) for item in broad)) \
                    and (not numeric or all(str(value).endswith(str(item)) for item in numeric)):
                return value, capacity
            if numeric and wide != numeric:
                return None, capacity
        if len(numeric) == 1:
            value = next(iter(numeric))
            if not broad or value in broad:
                return value, capacity
        return None, capacity
    if len(broad) == 1 and next(iter(broad)) < capacity:
        return next(iter(broad)), capacity
    return None, capacity


def read_sanity(result, raw_words, flags):
    state = result['state']
    sanity_words = [w for w in raw_words if w.get('source') == 'stage_sanity_ocr'] or raw_words
    # Only home readings use nearby captions. Keep the original frame as the
    # source of those labels even when the digits came from a regional pass.
    labels = [w for w in raw_words if '理智' in w.get('text', '')] if state == 'home' else []
    for w in sanity_words:
        x, y, width, _ = w['box']
        match = re.search(r'(\d+)\s*(?:理智)?\s*/\s*(\d+)', w['text'])
        if match and w.get('score', 0) >= .6:
            if state == 'stage_ready':
                valid_region = x + width / 2 > 850 and y < 100
            else:
                valid_region = '理智' in w['text'] or any(
                    abs(label['box'][1] - y) < 120 and abs(label['box'][0] - x) < 300 for label in labels)
            if valid_region:
                result['sanity'], result['sanity_capacity'] = map(int, match.groups())
                continue
        if state == 'home' and '理智' in w['text']:
            capacity = re.search(r'理智\s*/\s*(\d+)', w['text'])
            nearby = [n for n in raw_words if n.get('score', 0) >= .6 and re.fullmatch(r'\d+', n['text'].strip())
                      and abs(n['box'][0] - x) < 180 and abs(n['box'][1] - y) < 100]
            if capacity and len(nearby) == 1:
                result['sanity'], result['sanity_capacity'] = int(nearby[0]['text']), int(capacity[1])
    if state == 'home':
        home_value = home_sanity(raw_words, flags.get('home_sanity_checked', False))
        if home_value is not None:
            result['sanity'], result['sanity_capacity'] = home_value
            result['sanity_source'] = 'home_numeric_region' if flags.get('home_sanity_checked') else 'home_caption_evidence'
