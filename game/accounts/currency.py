"""Home top-bar observations retain exact digits separately from rounded Depot data."""
import re

from ..artifacts.log_reader import required_timestamp

# Public UI measurements from the existing 1280x720 field captures.
FIELDS = {'lmd': {'item': '4001', 'roi': [672, 44, 158, 68], 'threshold': .97},
          'orundum': {'item': '4003', 'roi': [876, 38, 102, 50], 'threshold': .97},
          'originite': {'item': '4002', 'roi': [1070, 8, 140, 72], 'threshold': .8}}


def inventory_reading(name, count, observations):
    exact = [row[name] for row in observations.values() if isinstance(row, dict) and
             isinstance(row.get(name), dict) and row[name].get('precision') == 'exact_home_ocr'
             and type(row[name].get('value')) is int and row[name].get('observed_at')]
    if exact:
        selected = max(exact, key=lambda row: required_timestamp(row['observed_at']))
        return selected['value'], 'exact_home_ocr', selected
    rounded = type(count) is int and count >= 10000 and count % 1000 == 0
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
                if name == 'orundum' and not (x <= box[0] and y <= box[1]
                        and box[0] + box[2] <= x + width and box[1] + box[3] <= y + height):
                    excluded.append({'text': word['text'], 'value': value, 'box': box,
                                     'score': word.get('score'), 'source': word.get('source', 'full_frame'),
                                     'read_pass': word.get('read_pass'), 'reason': 'outside_digits_roi'})
                    continue
                if word.get('score', 0) >= spec['threshold']:
                    candidates.append((word, value))
                if word.get('source') == 'home_currency_ocr' and word.get('score', 0) >= .9 and word.get('read_pass'):
                    corroborated.setdefault(value, set()).add(word['read_pass'])
                    regional.append((word, value))
        values = {value for _, value in candidates}
        agreed = {value for value, passes in corroborated.items() if len(passes) >= 2}
        if len(agreed) == 1 and (not values or values == agreed):
            values = agreed
            candidates += [(word, value) for word, value in regional if value in agreed]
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
