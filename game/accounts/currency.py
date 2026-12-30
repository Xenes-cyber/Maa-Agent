"""Home top-bar observations retain exact digits separately from rounded Depot data."""
import re

from ..artifacts.log_reader import required_timestamp

# Public UI measurements from the existing 1280x720 field captures.
FIELDS = {'lmd': {'item': '4001', 'roi': [672, 44, 158, 68], 'threshold': .97},
          'orundum': {'item': '4003', 'roi': [876, 38, 102, 50], 'threshold': .97},
          'originite': {'item': '4002', 'roi': [1070, 8, 140, 72], 'threshold': .8}}


def inventory_reading(name, count, observations, *, depot_at=None, checked_at=None, home=None):
    """Choose a reading for this currency, keeping an external frame separate from the scan."""
    rounded = type(count) is int and count >= 10000 and count % 1000 == 0
    sources = dict(observations)
    if home:
        sources['external_home'] = home.get('currency_observations', {})
    exact = []
    for source, fields in sources.items():
        row = fields.get(name) if isinstance(fields, dict) else None
        if not (isinstance(row, dict) and row.get('precision') == 'exact_home_ocr'
                and type(row.get('value')) is int and row.get('observed_at')):
            continue
        stamp = required_timestamp(row['observed_at'])
        if source == 'external_home':
            # Use the earlier time if the frame and currency timestamps disagree.
            if home and home.get('observed_at'):
                frame_at = required_timestamp(home['observed_at'])
                if frame_at < stamp:
                    stamp = frame_at
                    row = {**row, 'observed_at': home['observed_at']}
            if depot_at and stamp < depot_at:
                continue
            scan = observations.get('after')
            after = scan.get(name) if isinstance(scan, dict) else None
            if isinstance(after, dict) and after.get('observed_at') and stamp < required_timestamp(after['observed_at']):
                continue
        # The opening frame can refine a rounded Depot value only inside that same interval.
        elif (source == 'before' and depot_at and stamp <= depot_at and type(count) is int
              and (not rounded or not count <= row['value'] <= count + 999)):
            continue
        if checked_at and stamp <= checked_at:
            continue
        exact.append((stamp, source, row))
    if exact:
        _, source, selected = max(exact, key=lambda entry: (entry[0], entry[1] == 'after'))
        return selected['value'], 'exact_home_ocr', {**selected, 'observation_source': source}
    return count, 'depot_rounded' if rounded else 'depot_integer', None


def exact_number(text):
    text = re.sub(r'\s+', '', text).replace(',', '').replace('，', '')
    match = re.fullmatch(r'(\d+)[+⊕⊙]?', text)
    return int(match[1]) if match else None


def observations(words, observed_at):
    numbers = [(word, value) for word in words
               if (value := exact_number(word.get('text', ''))) is not None]
    result = {}
    for name, spec in FIELDS.items():
        x, y, width, height = spec['roi']
        candidates, hints, corroborated, regional, excluded = [], False, {}, [], []
        for word, value in numbers:
            box = word.get('box', [0, 0, 0, 0])
            if x <= box[0] + box[2] / 2 < x + width and y <= box[1] + box[3] / 2 < y + height:
                hints = True
                score = word.get('score')
                if type(score) not in (int, float) or not 0 <= score <= 1:
                    continue
                inside = (x <= box[0] and y <= box[1] and box[0] + box[2] <= x + width
                          and box[1] + box[3] <= y + height)
                # Contrast OCR can report a tiny fragment of a digit as a high-confidence "1".
                # Judge glyph height in normalized pixels, never the number of digits or balance.
                if box[3] < 16 or (name == 'orundum' and not inside):
                    excluded.append({'text': word['text'], 'value': value, 'box': box,
                                     'score': word.get('score'), 'source': word.get('source', 'full_frame'),
                                     'read_pass': word.get('read_pass'),
                                     'reason': 'undersized_digits' if box[3] < 16 else 'outside_digits_roi'})
                    continue
                if score >= spec['threshold']:
                    candidates.append((word, value))
                if (word.get('source') == 'home_currency_ocr' and score >= .9
                        and word.get('read_pass') in ('normal', 'contrast')):
                    corroborated.setdefault(value, set()).add(word['read_pass'])
                    if score < spec['threshold']:
                        regional.append((word, value))
        # Both passes agreeing is independent evidence, including when it contradicts a stronger box.
        candidates.extend((word, value) for word, value in regional if len(corroborated[value]) == 2)
        values = {value for _, value in candidates}
        verified = len(values) == 1
        result[name] = {'item': spec['item'], 'value': next(iter(values)) if verified else None,
                        'precision': 'exact_home_ocr' if verified else 'unknown', 'observed_at': observed_at,
                        'has_numeric_hint': hints,
                        'roi': spec['roi'], 'excluded_readings': excluded,
                        'readings': [{'text': word['text'], 'value': value, 'box': word['box'],
                                                         'score': word['score'], 'source': word.get('source', 'full_frame'),
                                                         'read_pass': word.get('read_pass')}
                                                        for word, value in candidates]}
    return result
