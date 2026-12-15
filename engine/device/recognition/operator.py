"""Read operator evidence in normalized 1280 x 720 frames. Never issue input here."""
import re
from statistics import median

from ...errors import InterventionRequired
from ..labels import joined_words, normalized


def _unique(values):
    values = set(values)
    return values.pop() if len(values) == 1 else None


def _code(text):
    # OCR usually omits the separator in the in-game badge (e.g. BOM X).
    text = normalized(text).upper().translate(str.maketrans('ΧΓΑΔΒ', 'XYADB'))
    match = re.fullmatch(r'([A-Z0-9]{2,5})-?([XYADB])', text)
    if match and text not in ('MAX', 'STAGE', 'RANK'):
        return '-'.join(match.groups())
    return None


def _texts(words, roi):
    return [normalized(w['text']).upper() for w in joined_words(words, roi, .8)]


def _tone(image, x, y):
    return median(sum(map(int, image[row, col])) // 3
                  for row in range(y - 1, y + 2) for col in range(x - 1, x + 2))


def _mastery_badge(image, center):
    # Three dots sit on the dark tab above each skill. An absent tab, animation
    # or a picture behind the tab must not turn an unreadable badge into zero.
    background = [_tone(image, center + dx, y) for dx, y in ((-8, 338), (8, 338), (0, 353))]
    if min(background) < 10 or max(background) > 45 or max(background) - min(background) > 15:
        return None
    dots = [_tone(image, center, 341), _tone(image, center - 4, 348), _tone(image, center + 4, 348)]
    if not all(55 <= value <= 90 or value >= 215 for value in dots):
        return None
    return sum(value >= 215 for value in dots)


def operator_details(observation, image=None):
    words = observation.get('words', [])
    facts = {}
    rank = _unique(int(m[1]) for text in _texts(words, (1090, 315, 185, 120))
                   if (m := re.fullmatch(r'RANK[.·:]?([1-7])', text)))
    if rank:
        facts['skill_level'] = rank
    if rank in (None, 7) and image is not None and image.shape[:2] == (720, 1280):
        masteries = [_mastery_badge(image, x) for x in (894, 982, 1070)]
        if any(level is not None for level in masteries):
            facts.update(masteries=masteries, skill_level=7)
    module = _unique(code for text in _texts(words, (1050, 550, 106, 53)) if (code := _code(text)))
    level = _unique(int(m[1]) for text in _texts(words, (1148, 509, 118, 52))
                    if (m := re.fullmatch(r'STAGE([123])', text)))
    if module and level:
        facts['modules'] = {module: level}
    return facts


def management_button(observation):
    words = observation.get('words', [])
    # The level-up controls use the same plus glyph. Require the module panel
    # label and a single localized management button inside the panel.
    labels = _texts(words, (1148, 509, 118, 52))
    if not any(re.fullmatch(r'STAGE[123]?', label) for label in labels):
        return None
    buttons = [w for w in words if w.get('score', 0) >= .9
               and normalized(w.get('text', '')) in ('管理', '管理+', '管理＋', '管理十')
               and _inside(w['box'], 1150, 550, 1255, 615)]
    return buttons[0] if len(buttons) == 1 else None


def _inside(box, left, top, right, bottom):
    x, y, w, h = box
    return left <= x and top <= y and w > 0 and h > 0 and x + w <= right and y + h <= bottom


def _arrow_level(image, x, y):
    if image is None or image.shape[:2] != (720, 1280) or not (780 <= x <= 985 and 105 <= y <= 656):
        return None
    # A double chevron identifies a non-maxed unlocked card. Distinguish the
    # large background 1 and 2 using the top, unobscured part of its stem.
    ridge = [_tone(image, x, y + dy) for dy in range(30, 57)]
    lit = [i for i, value in enumerate(ridge) if value > 205]
    if not lit or not 9 <= lit[-1] - lit[0] <= 18 or min(ridge[lit[0]:lit[-1]]) >= 135:
        return None
    bg = _tone(image, x + 151, y - 65)
    contrasts = [_tone(image, x + dx, y - 65) - bg for dx in (210, 240)]
    if 10 <= contrasts[0] <= 32 and abs(contrasts[1]) < 7:
        return 1
    if 10 <= contrasts[1] <= 32 and abs(contrasts[0]) < 7:
        return 2
    return None


def _reread_badge(word, image, reread):
    # Require agreement between both polarities of the enlarged label. Never
    # turn an OCR approximation such as "Ol" into a module branch by guessing.
    if reread is None or image is None or not re.match(r'^[a-zA-Z]{2,5}', word['text']):
        return None
    x, y, w, h = word['box']
    if not (24 <= w <= 95 and 12 <= h <= 42 and y + h < 705):
        return None
    roi = (x - 13, y - 14, w + 26, h + 23)
    readings = [(item['view'], item['score'], code) for item in reread(roi, image=image)
                if item.get('view') in (0, 1) and item.get('score', 0) >= .85 and (code := _code(item['text']))]
    if {view for view, _, _ in readings} == {0, 1} and max(score for _, score, _ in readings) >= .95:
        return _unique(code for _, _, code in readings)
    return None


class ModulePageNotVerified(InterventionRequired):
    """The captured frame cannot yet establish that the module page is open."""


def module_inventory(observation, image=None, reread=None):
    words = observation.get('words', [])
    if '基础数值' not in _texts(words, (0, 50, 310, 125)):
        raise ModulePageNotVerified('module_page_not_verified: missing module attributes header')
    cards = {}
    for word in words:
        if word.get('score', 0) < .6 or not _inside(word['box'], 785, 80, 1020, 715):
            continue
        code = _code(word['text']) if word['score'] >= .8 else None
        if not code and word['text'].upper() not in ('MAX', 'STAGE'):
            code = _reread_badge(word, image, reread)
        if not code:
            continue
        x, y, w, h = word['box']
        x, y = x + w // 2, y + h // 2
        labels = _texts(words, (x - 48, y + 22, 80, 43))
        values = {level for label, level in (('解锁', 0), ('MAX', 3)) if label in labels}
        value = _unique(values) if values else _arrow_level(image, x, y)
        cards.setdefault(code, set()).add(value)
    if not cards:
        raise ModulePageNotVerified('module_page_not_verified: no identifiable module cards')
    return {code: value for code, readings in cards.items() if (value := _unique(readings)) is not None}
