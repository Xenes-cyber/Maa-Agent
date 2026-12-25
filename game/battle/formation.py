"""Formation evidence for renamed squad tabs and twelve-card layouts."""
import re

from ..contracts import FormationEvidence

TAB_LEFTS = (150, 380, 650, 920)


def tab_evidence(image) -> FormationEvidence:
    height, width = image.shape[:2]
    scores = []
    for left in TAB_LEFTS:
        selected = total = 0
        for ix in range(12):
            for iy in range(6):
                x = round((left + 10 + ix * 18) * width / 1280)
                y = round((680 + iy * 5) * height / 720)
                blue, green, red = map(int, image[y, x][:3])
                selected += blue > 100 and green > 60 and red < 150 and blue - red > 50 and green - red > 25
                total += 1
        scores.append(selected / total)
    order = sorted(range(4), key=lambda index: scores[index], reverse=True)
    winner, runner_up = order[:2]
    index = winner + 1 if scores[winner] >= .35 and scores[winner] - scores[runner_up] >= .2 else None
    return {'formation_index': index, 'formation_tab_scores': scores,
            'formation_index_source': 'selected_tab_highlight' if index is not None else 'unconfirmed'}


def cells():
    for row, top in enumerate((78, 368)):
        for column in range(6):
            left = 110 + column * 155
            yield row * 6 + column, (left, top + 195, 135, 50), (left, top + 240, 135, 40)


def card_name(text):
    """Keep operator names, including one-character names and alphanumeric callsigns."""
    name = ''.join(text.split())
    if not any(c.isalpha() for c in name):
        return ''
    if re.fullmatch(r'(?:当前)?编队[:：]?[1-4]?|快捷编队|开始行动|助战(?:干员)?|SUPPORTUNIT|LV\.?\d*', name, re.I):
        return ''
    return name


def slot_names(words):
    """Combine repeated full-frame and regional reads within the same card."""
    cards = {}
    regional = set()
    uncertain = set()
    for word in words:
        if word.get('source') == 'formation_unknown_slot_ocr' and word.get('score', 0) < .8 and word['text'].strip():
            regional.add(word['text'])
            continue
        if not (name := card_name(word['text'])):
            continue
        number = word.get('formation_slot')
        if number is None and word.get('box'):
            x, y, w, h = word['box']
            number = next((n for n, _, (left, top, width, height) in cells()
                           if left <= x + w / 2 < left + width and top <= y + h / 2 < top + height), None)
        if number is not None and word.get('score', 0) < .7:
            # An LV marker confirms occupancy, not the identity of a partially read name.
            uncertain.add(number)
            regional.add(name)
        elif number is not None:
            cards.setdefault(number, set()).add(name)
        elif word.get('source') in ('formation_name_region', 'formation_unknown_slot_ocr'):
            regional.add(name)
    for number in uncertain:
        cards.pop(number, None)
    # A joined line supersedes individual OCR fragments on that same card.
    for number, names in cards.items():
        cards[number] = {name for name in names if not any(name != full and name in full for full in names)}
    return cards, regional


def empty_card(image, number):
    """Recognize a white add-cross on a neutral empty-card background."""
    left, top = 110 + number % 6 * 155, (78, 368)[number // 6]
    return _empty_card_at(image, left, top)


def _empty_card_at(image, left, top):
    height, width = image.shape[:2]

    def pixel(x, y):
        return tuple(map(int, image[round(y * height / 720), round(x * width / 1280)][:3]))

    def white(color):
        return min(color) >= 165 and max(color) - min(color) < 40

    offsets = sorted(range(-20, 21, 2), key=abs)
    for dx in offsets:
        for dy in offsets:
            cx, cy = left + 65 + dx, top + 135 + dy
            center = pixel(cx, cy)
            if not white(center):
                continue
            # Dim crosses still need four bright arms and a darker, neutral surround.
            axes = (pixel(cx + x * radius, cy + y * radius) for radius in (8, 14, 19)
                    for x, y in ((1, 0), (-1, 0), (0, 1), (0, -1)))
            if sum(map(white, axes)) < 11:
                continue
            corners = (pixel(cx + x, cy + y) for radius in (9, 15, 38)
                       for x in (-radius, radius) for y in (-radius, radius))
            contrast = 50 if min(center) < 180 else 30
            if all(max(c) - min(c) < 45 and max(c) <= min(center) - contrast for c in corners):
                return True
    return False


def support_occupied(image) -> bool:
    """Detect a recruited support operator in the rightmost 13th card slot."""
    if _empty_card_at(image, 1040, 78):
        return False
    height, width = image.shape[:2]

    def pixel(x, y):
        return tuple(map(int, image[round(y * height / 720), round(x * width / 1280)][:3]))

    def orange(color):
        blue, green, red = color
        return red >= 175 and 70 <= green <= 185 and blue <= 85 and red - blue >= 110

    dismiss_orange = dismiss_dark = 0
    for x in range(1148, 1178, 2):
        for y in range(78, 108, 2):
            color = pixel(x, y)
            dismiss_orange += orange(color)
            dismiss_dark += max(color) <= 85
    if dismiss_orange < 10 or dismiss_dark < 50:
        return False
    border_orange = sum(orange(pixel(x, y)) for x in (1029, 1030, 1031) for y in range(90, 270, 6))
    return border_orange >= 10
