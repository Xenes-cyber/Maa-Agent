"""Formation evidence for renamed squad tabs and twelve-card layouts."""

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


def empty_card(image, number):
    """Recognize a white add-cross on a neutral empty-card background."""
    height, width = image.shape[:2]
    left, top = 110 + number % 6 * 155, (78, 368)[number // 6]

    def pixel(x, y):
        return tuple(map(int, image[round(y * height / 720), round(x * width / 1280)][:3]))

    for dx in (-10, -5, 0, 5, 10):
        for dy in (-12, -6, 0, 6, 12):
            cx, cy = left + 65 + dx, top + 135 + dy
            axes = [pixel(cx + offset, cy) for offset in (-22, -16, -8, 0, 8, 16, 22)]
            axes += [pixel(cx, cy + offset) for offset in (-22, -16, -8, 8, 16, 22)]
            corners = [pixel(cx + x, cy + y) for x in (-16, 16) for y in (-16, 16)]
            bright_axes = sum(min(color) >= 225 for color in axes)
            neutral = all(max(color) - min(color) < 45 and sum(color) / 3 < 215 for color in corners)
            if bright_axes >= 12 and neutral:
                return True
    return False
