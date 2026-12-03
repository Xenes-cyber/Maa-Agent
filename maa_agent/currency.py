"""Home top-bar observations retain exact digits separately from rounded Depot data."""
import re

# Public UI measurements from the existing 1280x720 field captures.
FIELDS = {'lmd': {'item': '4001', 'roi': [672, 44, 158, 68], 'threshold': .97},
          'orundum': {'item': '4003', 'roi': [876, 25, 139, 70], 'threshold': .97},
          'originite': {'item': '4002', 'roi': [1070, 8, 140, 72], 'threshold': .8}}


def exact_number(text):
    text = re.sub(r'\s+', '', text).replace(',', '').replace('，', '')
    match = re.fullmatch(r'(\d+)[+⊕⊙]?', text)
    return int(match[1]) if match else None


def observations(words, observed_at):
    result = {}
    for name, spec in FIELDS.items():
        x, y, width, height = spec['roi']
        candidates, hints = [], False
        for word in words:
            box = word.get('box', [0, 0, 0, 0])
            value = exact_number(word.get('text', ''))
            if value is None:
                continue
            if x <= box[0] + box[2] / 2 < x + width and y <= box[1] + box[3] / 2 < y + height:
                hints = True
                if word.get('score', 0) >= spec['threshold']:
                    candidates.append((word, value))
        values = {value for _, value in candidates}
        verified = len(values) == 1
        result[name] = {'item': spec['item'], 'value': next(iter(values)) if verified else None,
                        'precision': 'exact_home_ocr' if verified else 'unknown', 'observed_at': observed_at,
                        'has_numeric_hint': hints,
                        'roi': spec['roi'], 'readings': [{'text': word['text'], 'value': value,
                                                         'score': word['score'], 'source': word.get('source', 'full_frame')}
                                                        for word, value in candidates]}
    return result
