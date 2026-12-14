"""Spatial OCR label matching with exact joined lines and explicit alternatives."""
import re

from ..config import read_json


class LabelMismatch(ValueError):
    def __init__(self, message, evidence=None):
        super().__init__(message)
        self.evidence = evidence


def normalized(text):
    return re.sub(r'\s+', '', str(text)).casefold()


def joined_words(words, roi, threshold=.9):
    x, y, width, height = roi
    unique = {}
    for word in words:
        if not (word.get('score', 0) >= threshold and word.get('text')
                and x <= word['box'][0] < x + width and y <= word['box'][1] < y + height):
            continue
        key = (normalized(word['text']), tuple(word['box']))
        if key not in unique or unique[key]['score'] < word['score']:
            unique[key] = word
    lines = []
    for word in sorted(unique.values(), key=lambda w: (w['box'][1] + w['box'][3] / 2, w['box'][0])):
        top, bottom = word['box'][1], word['box'][1] + word['box'][3]
        line = next((line for line in lines if min(bottom, line['bottom']) - max(top, line['top'])
                     >= min(word['box'][3], line['bottom'] - line['top']) * .5), None)
        if line is None:
            lines.append({'top': top, 'bottom': bottom, 'words': [word]})
        else:
            line['words'].append(word)
    result = list(unique.values())
    for line in lines:
        ordered = sorted(line['words'], key=lambda w: w['box'][0])
        for start, first in enumerate(ordered):
            text, score = first['text'], first['score']
            left, top, w, h = first['box']
            right, bottom = left + w, top + h
            for end in range(start + 1, len(ordered)):
                previous, word = ordered[end - 1], ordered[end]
                gap = word['box'][0] - previous['box'][0] - previous['box'][2]
                if gap < -min(previous['box'][2], word['box'][2]) * .5 or gap > max(previous['box'][3], word['box'][3]) * 1.2:
                    break
                text += word['text']
                x0, y0, w, h = word['box']
                top = min(top, y0)
                right, bottom = max(right, x0 + w), max(bottom, y0 + h)
                score = min(score, word['score'])
                result.append({'text': text, 'box': [left, top, right - left, bottom - top],
                               'score': score, 'source': 'joined_same_row'})
    return result


def matching(observation, alternatives, roi, threshold=.9, mode='exact'):
    if mode not in ('exact', 'contains', 'label'):
        raise ValueError('Label match uses exact, contains or label')
    def normalize(text):
        value = normalized(text)
        return value.rstrip('?？!！:：。.') if mode == 'label' else value
    targets = [normalize(text) for text in alternatives]
    if not targets or any(not text for text in targets):
        raise ValueError('Provide complete text or any_of alternatives')
    found = []
    for word in joined_words(observation.get('words', []), roi, threshold):
        value = normalize(word['text'])
        matches = any(text in value for text in targets) if mode == 'contains' else value in targets
        if matches:
            found.append(word)
    unique = []
    for word in sorted(found, key=lambda item: item['score'], reverse=True):
        x, y, width, height = word['box']
        duplicate = False
        for previous in unique:
            px, py, pw, ph = previous['box']
            overlap = max(0, min(x + width, px + pw) - max(x, px)) * max(0, min(y + height, py + ph) - max(y, py))
            if overlap >= min(width * height, pw * ph) * .7:
                duplicate = True
                break
        if not duplicate:
            unique.append(word)
    return unique


def _english_aliases():
    from ..accounts.roster import CATALOG
    aliases = {}
    if CATALOG.is_file():
        for operator in read_json(CATALOG).get('operators', {}).values():
            if operator.get('english_name'):
                key = normalized(operator['english_name'])
                aliases.setdefault(key, set()).add(operator['name'])
    return aliases


def _nearby_candidates(observation, choices, roi):
    targets = {normalized(choice) for choice in choices}
    x, y, width, height = roi
    nearby = []
    for word in joined_words(observation.get('words', []), [0, 0, 1280, 720], .6):
        text = normalized(word['text'])
        inside = x <= word['box'][0] < x + width and y <= word['box'][1] < y + height
        exact = text in targets
        if (exact or len(text) >= 2 or inside) and any(t in text or text in t for t in targets):
            rank = (not exact, not inside, -len(text), -word.get('score', 0))
            nearby.append((rank, word))
    nearby.sort(key=lambda item: item[0])
    return [{key: word[key] for key in ('text', 'box', 'score')} for _, word in nearby[:20]]


def assertions(observation, labels):
    result = []
    aliases = None
    for label in labels:
        choices = label.get('any_of', [label['text']] if 'text' in label else [])
        if not isinstance(choices, list):
            raise ValueError('any_of requires an array of complete labels')
        roi = label.get('roi', [0, 0, 1280, 720])
        mode, threshold = label.get('match', 'exact'), label.get('min_score', .9)
        found = matching(observation, choices, roi, threshold, mode)
        if not found and mode == 'exact':
            if aliases is None:
                aliases = _english_aliases()
            for choice in choices:
                names = aliases.get(normalized(choice), ())
                if len(names) == 1:
                    found = matching(observation, names, roi, threshold)
                    if found:
                        break
        if not found:
            evidence = {'expected': choices, 'roi': roi, 'match': mode,
                        'candidates': _nearby_candidates(observation, choices, roi)}
            raise LabelMismatch(f'Label assertion failed: expected {choices} in {roi}', evidence)
        result.append({'status': 'passed', 'expected': choices, 'matched': found[0]['text'],
                       'roi': roi, 'match': mode})
    return result
