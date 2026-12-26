"""Battle HUD and settlement evidence from one normalized frame. No device input."""
import re

_KILL_COUNTER = re.compile(r'(?<!\d)(\d{1,4})\s*/\s*(\d{1,4})(?!\d)')


def kill_counter(text: str) -> tuple[int, int] | None:
    """Find an intact current/total pair even when OCR merges an adjacent label."""
    match = _KILL_COUNTER.search(text.replace('O', '0'))
    if match:
        current, total = int(match[1]), int(match[2])
        if 0 <= current <= total and 0 < total <= 2000:
            return current, total
    return None


def _has_bgr_pixels(image):
    return getattr(image, 'shape', None) == (720, 1280, 3) and hasattr(image, 'dtype')


def unlit_star_match(image):
    """Require three gray hexagonal rims with cutouts on a recognized results page."""
    if not _has_bgr_pixels(image):
        return None
    import numpy as np

    # Each 55px badge has vertical sides and sloping edges of gradient 1/2.
    y, x = np.ogrid[-27:28, -27:28]
    radius = np.maximum(abs(x), abs(y) + abs(x) / 2)
    rim = (radius >= 22) & (radius <= 25.5)
    center = radius <= 18
    for left in (72, 145, 218):
        badge = image[293:348, left:left + 55]
        low, high = badge.min(axis=2), badge.max(axis=2)
        # The unlit paint is neutral gray (~86). Artwork shows through the
        # cutouts, while a lit or animating badge has bright colored pixels.
        gray = (low >= 72) & (high <= 100) & (high - low <= 10)
        coverage = gray[rim].mean()
        if coverage < .6 or coverage - gray[center].mean() < .2 or (high > 155).mean() > .05:
            return None
    return {'box': [72, 293, 201, 55], 'source': 'unlit_star_pixels'}


def _life_value(words):
    if not words:
        return None
    if len(words) > 1 and all(word.get('box') for word in words):
        words = sorted(words, key=lambda word: word['box'][0])
    # Only the leftmost integer is HP. Permit a split or merged loss badge,
    # but never pick a digit from a badge alone or join two bare numbers.
    text = ' '.join(word.get('text', '').strip() for word in words)
    match = re.fullmatch(r'([1-9]?[0-9])(?:\s*[xX×]\s*[-−－–]\s*[1-9][0-9]?)?', text)
    return int(match[1]) if match and words[0].get('score', 0) >= .85 else None


def _red(b, g, r):
    return (r > 135) & (r > g + 65) & (r > b + 25)


def _colored_life(vision, image):
    """The tower has a blue outline normally and flashes red on damage."""
    if not _has_bgr_pixels(image):
        return None
    import numpy as np
    b, g, r = image[6:51, 655:727].astype('int16').transpose(2, 0, 1)
    blue = (b > 120) & (g > 110) & (r + 48 < np.minimum(b, g))
    cy, cx = np.nonzero(blue | _red(b, g, r))
    if not 180 <= len(cx) <= 1100 or not 18 <= np.ptp(cx) <= 45 or not 18 <= np.ptp(cy) <= 45:
        return None
    # At 1280x720 the counter is centered at (759, 30), before the loss
    # badge. The narrow 1 has only about 40 red pixels at normal brightness.
    red = _red(*image[15:45, 743:775].astype('int16').transpose(2, 0, 1))
    y, x = np.nonzero(red)
    if not 30 <= len(x) <= 650 or np.ptp(y) < 15 or np.ptp(x) < 5:
        return None
    words = vision.read_words((743, 15, 32, 30), image=image)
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
        words = vision.read_words((x + 61, y + 2, 34, 30), image=image)
        life = _life_value(words)
        if life is not None:
            return {'source': 'hp_template', 'life_points': life}
    life = _colored_life(vision, image)
    if life is not None:
        return {'source': 'colored_counter', 'life_points': life}
    if flag:
        return {'source': 'hp_template', 'life_points': None}
    if vision.match('battle', image):
        return {'source': 'battle_template'}
    return None
