"""Spatial OCR label matching with exact joined lines and explicit alternatives."""
import re
import json


class LabelMismatch(ValueError):
    def __init__(self, message, evidence=None):
        super().__init__(message)
        self.evidence = evidence


def normalized(text):
    return re.sub(r'\s+', '', str(text)).casefold()


def joined_words(words, roi, threshold=.9):
    x, y, width, height = roi
    inside = [w for w in words if w.get('score', 0) >= threshold and w.get('text')
              and x <= w['box'][0] < x + width and y <= w['box'][1] < y + height]
    unique = {}
    for word in inside:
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


def assertions(observation, labels):
    result = []
    for label in labels:
        choices = label.get('any_of', [label['text']] if 'text' in label else [])
        if not isinstance(choices, list):
            raise ValueError('any_of requires an array of complete labels')
        roi = label.get('roi', [0, 0, 1280, 720])
        found = matching(observation, choices, roi, label.get('min_score', .9), label.get('match', 'exact'))
        if not found and label.get('match', 'exact') == 'exact':
            from ..accounts.roster import CATALOG
            if CATALOG.is_file():
                catalog = json.loads(CATALOG.read_text(encoding='utf-8-sig'))
                for choice in list(choices):
                    aliases = {operator['name'] for operator in catalog.get('operators', {}).values()
                               if operator.get('english_name') and normalized(operator['english_name']) == normalized(choice)}
                    if len(aliases) == 1:
                        found.extend(matching(observation, list(aliases), roi, label.get('min_score', .9)))
        if not found:
            targets = [normalized(choice) for choice in choices]
            x, y, width, height = roi
            def relevance(word):
                text = normalized(word['text'])
                inside = x <= word['box'][0] < x + width and y <= word['box'][1] < y + height
                return (text not in targets, not inside, -len(text), -word.get('score', 0))
            nearby = [word for word in joined_words(observation.get('words', []), [0, 0, 1280, 720], .6)
                      if any(target in normalized(word['text']) or normalized(word['text']) in target for target in targets)
                      and (normalized(word['text']) in targets or len(normalized(word['text'])) >= 2
                           or x <= word['box'][0] < x + width and y <= word['box'][1] < y + height)]
            nearby.sort(key=relevance)
            evidence = {'expected': choices, 'roi': roi, 'match': label.get('match', 'exact'),
                        'candidates': [{key: word[key] for key in ('text', 'box', 'score')} for word in nearby[:20]]}
            raise LabelMismatch(f'Label assertion failed: expected {choices} in {roi}', evidence)
        result.append({'status': 'passed', 'expected': choices, 'matched': found[0]['text'],
                       'roi': roi, 'match': label.get('match', 'exact')})
    return result
