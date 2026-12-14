"""Optional battle clock evidence from one normalized frame. No device input."""
import re


def _life_value(words):
    if len(words) != 1:
        return None
    text = words[0].get('text', '').strip()
    if words[0].get('score', 0) >= .85 and re.fullmatch(r'[1-9]?[0-9]', text):
        return int(text)
    return None


def _colored_life(vision, image):
    """Fallback for a blue marker and an isolated red digit on the center bar."""
    import numpy as np
    b, g, r = image[6:61, 655:805].astype('int16').transpose(2, 0, 1)
    cy, cx = np.nonzero((b[:, :72] > 120) & (g[:, :72] > 110) & (r[:, :72] + 48 < np.minimum(b, g)[:, :72]))
    if not 250 <= len(cx) <= 1100 or not 18 <= np.ptp(cx) <= 45 or not 18 <= np.ptp(cy) <= 45:
        return None
    red = ((r > 135) & (r > g + 65) & (r > b + 25))[:, 69:]
    y, x = np.nonzero(red)
    if not 55 <= len(x) <= 650 or not 15 <= np.ptp(y) <= 38 or not 5 <= np.ptp(x) <= 40:
        return None
    words = vision.read_words((724, 6, 81, 55), image=image)
    life = _life_value(words)
    # A thin 1 can read as a Roman numeral. Require the stem and bottom bar.
    if life is None and len(words) == 1 and words[0].get('text') in ('I', 'Ⅰ', '1'):
        glyph = red[y.min():y.max() + 1, x.min():x.max() + 1]
        h, w = glyph.shape
        if w <= .65 * h and glyph[h // 3:2 * h // 3].sum(axis=1).max() <= .5 * w and glyph[-3:].sum() >= 2 * w:
            life = 1
    return life


def battle_hud(vision, image):
    flag = vision.match('battle_hp', image)
    if flag:
        x, y, _, _ = flag['box']
        words = vision.read_words((x + 40, y, 100, 35), image=image)
        return {'source': 'hp_template', 'life_points': _life_value(words)}
    life = _colored_life(vision, image)
    if life is not None:
        return {'source': 'colored_counter', 'life_points': life}
    if vision.match('battle', image):
        return {'source': 'battle_template'}
    return None
