"""Pure interpretation of OCR evidence; absence of evidence stays unknown."""
import re


STAGE_CODE = r'(?:[A-Z]+\d*|\d+)(?:-[A-Z]+)*-\d+'


def daily_supplies_prompt(words):
    from .labels import matching
    return bool(matching({'words': words}, ['今日配给'], [500, 50, 300, 150], .8))


def monthly_sign_in_prompt(words):
    from .labels import joined_words, normalized
    if not any('签' in w.get('text', '') for w in words):
        return False
    titles = joined_words(words, [0, 0, 1200, 260], .8)
    if not any(re.fullmatch(r'(?:十[一二]?|[一二三四五六七八九]|0?[1-9]|1[0-2])月签到', normalized(w['text']))
               for w in titles):
        return False
    labels = [normalized(w['text']) for w in joined_words(words, [0, 0, 1280, 720], .8)]
    return any('月卡配给' in label for label in labels) and any('已签到' in label for label in labels)


def exploration_notes_prompt(words):
    from .labels import matching
    return bool(matching({'words': words}, ['探索笔记已更新'], [480, 330, 340, 85], .9))


def roguelike_modal(words):
    from .labels import matching, normalized
    observation = {'words': words}
    for theme, title in (('Sami', '队员访谈录已更新'), ('Sarkaz', '遐想交织录已更新')):
        titles = matching(observation, [title], [480, 290, 340, 115], .9)
        if len(titles) == 1:
            x, _, width, _ = titles[0]['box']
            return {'kind': 'roguelike_notes_update', 'theme': theme,
                    'box': [x + width // 2 - 15, 507, 30, 30], 'source': 'verified_' + theme.lower() + '_notes_layout'}
    close = matching(observation, ['×关闭', 'x关闭'], [90, 65, 150, 80], .8)
    body = ''.join(normalized(w['text']) for w in words if w.get('score', 0) >= .8
                   and 180 <= w['box'][0] < 1100 and 140 <= w['box'][1] < 640)
    theme = 'Sami' if '萨米' in body and any(t in body for t in ('勘察设备', '坍缩范式', '密文板')) else \
            'Sarkaz' if '思绪' in body and any(t in body for t in ('3种思绪', '思维负荷')) else None
    if theme and len(close) == 1:
        return {**close[0], 'kind': 'roguelike_tutorial', 'theme': theme, 'source': 'verified_theme_tutorial_close'}
    return None


def interview_subpage(words):
    from .labels import matching
    observation = {'words': words}
    return bool(matching(observation, ['FILE'], [100, 300, 150, 100], .8)
                and matching(observation, ['PART'], [650, 150, 180, 130], .8)
                and matching(observation, ['已收录'], [300, 430, 320, 130], .8)
                and any(w.get('score', 0) >= .8 and re.fullmatch(r'[0-3]\s*/\s*3', w['text'])
                        and 400 <= w['box'][0] < 650 and 430 <= w['box'][1] < 550 for w in words))


def roguelike_hall(words, flags):
    from .labels import matching, normalized
    observation = {'words': words}
    right = [950, 470, 330, 250]
    active_labels = [w for w in words if w.get('score', 0) >= .8 and w['box'][0] >= 950
                     and 300 <= w['box'][1] < 470 and any(t in normalized(w['text']) for t in ('放弃本次探索', '始于', '驻足于'))]
    if active_labels or flags.get('roguelike_continue') or matching(observation, ['继续探索'], right, .8):
        return 'roguelike_hall_active'
    if flags.get('roguelike_start') or matching(observation, ['开始探索'], right, .8):
        return 'roguelike_hall_fresh'
    labels = {normalized(w['text']) for w in words if w.get('score', 0) >= .8 and w['box'][0] >= 950
              and 490 <= w['box'][1] < 650}
    if {'开始', '探索'} <= labels:
        return 'roguelike_hall_fresh'
    return None


def roguelike_archive_page(words, flags):
    from .labels import matching
    observation = {'words': words}
    header = matching(observation, ['查看数据回溯'], [20, 0, 300, 90], .8, 'contains')
    if not header:
        return None
    if matching(observation, ['通讯记录已收录'], [750, 160, 450, 150], .8, 'contains'):
        return 'roguelike_archive_settlement'
    title = matching(observation, ['风雪蔽目', '浪离灯熄'], [400, 30, 450, 150], .8)
    if title or flags.get('roguelike_pass') or flags.get('roguelike_failed'):
        return 'roguelike_settlement_overview'
    return None


def auto_deploy_save_prompt(words):
    from .labels import matching
    return bool(matching({'words': words}, ['是否将此阵容保存为代理指挥阵容'], [876, 155, 404, 125], .8, 'contains'))


def roguelike_result_page(words):
    from .labels import matching
    observation = {'words': words}
    return bool(matching(observation, ['成功通过'], [0, 460, 500, 200], .8, 'contains')
                and matching(observation, ['目标生命值'], [580, 100, 360, 150], .8, 'contains')
                and matching(observation, ['指挥等级'], [580, 230, 360, 150], .8, 'contains'))


def special_exp_settlement(words):
    from .labels import matching
    observation = {'words': words}
    return bool(matching(observation, ['特勤经验转化已达上限'], [780, 90, 450, 120], .8, 'contains')
                and matching(observation, ['特勤干员升级'], [780, 210, 450, 100], .8, 'contains'))


def theme_entry_blocked(words):
    return any(word.get('score', 0) >= .8 and 600 <= word['box'][1] < 710
               and '正在游玩其他主题无法进入' in re.sub(r'[\s,，]', '', word.get('text', '')) for word in words)


def button_matches(words, label):
    """Recognize merged or cropped labels only inside their game controls."""
    aliases = {'开始行动': ('开始行动', '开始行', '行动开始'), '演习': ('演习',),
               '开始剧情': ('开始剧情', '开始剧')}
    matches = []
    for word in words:
        text = re.sub(r'\s+', '', word.get('text', ''))
        x, y, width, height = word['box']
        if word.get('score', 0) < .65 or x + width / 2 < 900 or y + height / 2 < 500:
            continue
        if label == '演习' and '券' in text:
            continue
        if any(alias in text for alias in aliases.get(label, (label,))):
            duplicate = next((i for i, old in enumerate(matches)
                              if abs(x + width / 2 - old['box'][0] - old['box'][2] / 2) < 80
                              and abs(y + height / 2 - old['box'][1] - old['box'][3] / 2) < 50), None)
            if duplicate is None:
                matches.append(word)
            elif word.get('score', 0) > matches[duplicate].get('score', 0):
                matches[duplicate] = word
    return matches


def story_skip_matches(words):
    matches = []
    for word in words:
        text = re.sub(r'\s+', '', word.get('text', ''))
        x, y, width, height = word['box']
        if word.get('score', 0) >= .7 and '跳过' in text and x + width / 2 >= 1000 and y < 110:
            offset = round(width * text.index('跳过') / max(1, len(text)))
            matches.append({**word, 'box': [x + offset, y, max(1, width - offset), height]})
    return matches


def video_resource_prompt(words):
    body = ''.join(w.get('text', '') for w in words if w.get('score', 0) >= .65
                   and 180 <= w['box'][1] <= 420 and 200 <= w['box'][0] <= 1100)
    return all(term in body for term in ('视频资源', '热更新', '下载'))


def base_exit_prompt(words):
    body = ''.join(w.get('text', '') for w in words if w.get('score', 0) >= .7
                   and 180 <= w['box'][1] <= 420 and 180 <= w['box'][0] <= 1100)
    return '基建' in body and any(term in body for term in ('离开', '退出'))


def defer_video_download(words):
    if not video_resource_prompt(words):
        return None
    choices = [w for w in words if w.get('score', 0) >= .75
               and w.get('text', '').replace(' ', '').startswith(('暂', '稍后', '以后'))
               and '下载' in w['text'] and 250 <= w['box'][0] <= 600 and 420 <= w['box'][1] <= 580]
    return choices[0] if len(choices) == 1 else None


def stage_matches(expected, texts):
    expected = re.sub(r'\s+', '', expected or '').upper()
    if not expected:
        return False
    if re.fullmatch(STAGE_CODE, expected):
        # OCR can join the OPERATION heading to the code, reading it as PEFTON on JT8-3.
        pattern = r'(?<![A-Z0-9-])(?:OPERATION|PEFTON)?' + re.escape(expected) + r'(?![A-Z0-9-])'
        return any(re.search(pattern, re.sub(r'\s+', '', t).upper()) for t in texts)
    return any(expected == re.sub(r'\s+', '', t).upper() for t in texts)


def home_sanity_labels(words):
    from .labels import joined_words
    candidates = list(words) + joined_words(words, [600, 100, 400, 250], .6)
    return [(word, int(match[1])) for word in candidates if word.get('score', 0) >= .6
            for match in [re.fullmatch(r'理智\s*/\s*(\d+)', word.get('text', '').strip())] if match]


def home_sanity_roi(words):
    labels = home_sanity_labels(words)
    if len({capacity for _, capacity in labels}) != 1:
        return None
    label = max(labels, key=lambda item: item[0].get('score', 0))[0]
    x, y, width, height = label['box']
    # The value is above the caption's right side; exclude its lightning diamond.
    left = round(x + width * .27)
    right, top, bottom = min(1280, x + width + 4), max(0, y - height * 3), max(0, y - 6)
    return [left, top, right - left, bottom - top] if right > left and bottom > top else None


def home_sanity_extended_roi(words, image=None):
    roi = home_sanity_roi(words)
    if roi is None:
        return None
    labels = home_sanity_labels(words)
    label = max(labels, key=lambda item: item[0].get('score', 0))[0]
    x, y, width, height = roi
    hinted = any(re.fullmatch(r'0?\d{3}', w.get('text', '').strip()) and int(w['text'].strip()) >= 100 and
                 (w['text'].startswith('0') or w.get('score', 0) >= .95)
                 and abs(w['box'][1] - y) < height and w['box'][0] < x
                 and w['box'][0] + w['box'][2] >= x for w in words
                 if not w.get('source', '').startswith('home_sanity'))
    # A full-frame two-digit value can expose a clipped tens digit as well.
    regional = {w['text'].strip() for w in words if w.get('source') == 'home_sanity_value_ocr'
                and re.fullmatch(r'\d+', w.get('text', '').strip())}
    hinted |= len(regional) > 1
    hinted |= any(re.fullmatch(r'\d{2}', w.get('text', '').strip()) and w.get('score', 0) >= .6
                  and (len(regional) > 1 or w['text'].strip() not in regional) and abs(w['box'][1] - y) < height
                  and w['box'][0] < x and w['box'][0] + w['box'][2] >= x for w in words
                  if not w.get('source', '').startswith('home_sanity'))
    left = max(0, label['box'][0] - 12)
    if not hinted and image is not None and getattr(image, 'ndim', None) == 3 and hasattr(image, 'dtype'):
        import numpy as np
        if isinstance(image, np.ndarray):
            crop = image[y:y + height, max(0, x - 85):x + 12]
            masks = ((crop.min(axis=2) > 175) & (crop.max(axis=2).astype(int) - crop.min(axis=2) < 65),
                     crop.max(axis=2) < 110)
            for mask in masks:
                seen = set()
                for cy, cx in zip(*np.nonzero(mask)):
                    if (int(cx), int(cy)) in seen:
                        continue
                    stack, component = [(int(cx), int(cy))], []
                    seen.add(stack[0])
                    while stack:
                        px, py = stack.pop()
                        component.append((px, py))
                        for nx, ny in ((px - 1, py), (px + 1, py), (px, py - 1), (px, py + 1)):
                            if 0 <= ny < mask.shape[0] and 0 <= nx < mask.shape[1] and mask[ny, nx] and (nx, ny) not in seen:
                                seen.add((nx, ny)); stack.append((nx, ny))
                    cw = max(p[0] for p in component) - min(p[0] for p in component) + 1
                    ch = max(p[1] for p in component) - min(p[1] for p in component) + 1
                    if ch >= 40 and 5 <= cw <= ch * .42 and len(component) >= cw * ch * .35:
                        candidate = max(0, x - 85) + min(p[0] for p in component)
                        if candidate < x - 5:
                            left, hinted = min(left, candidate - 3), True
    return [max(0, left), y, x + width - max(0, left), height] if hinted else None


def home_sanity(words, checked=False):
    labels = home_sanity_labels(words)
    capacities = {capacity for _, capacity in labels}
    if not capacities:
        return None
    if len(capacities) != 1:
        return None, None
    capacity = capacities.pop()
    regional = [word for word in words if word.get('source') == 'home_sanity_value_ocr'
                and word.get('score', 0) >= .9 and re.fullmatch(r'\d+', word.get('text', '').strip())]
    confirmed_regions = []
    for value in {word['text'].strip() for word in regional}:
        same = [word for word in regional if word['text'].strip() == value]
        passes = {word.get('read_pass') for word in same}
        if {'normal', 'contrast'} <= passes or passes <= {None} and len(same) >= 2:
            confirmed_regions.extend(same)
    broad = set()
    for word in words:
        if word.get('score', 0) < .6 or word.get('source', '').startswith('home_sanity'):
            continue
        text = word.get('text', '').strip()
        if not re.fullmatch(r'\d+', text):
            continue
        x, y, width, height = word['box']
        fragment = any(len(text) < len(full['text'].strip()) and text in full['text'].strip()
                       and full['box'][0] <= x and full['box'][1] <= y
                       and x + width <= full['box'][0] + full['box'][2]
                       and y + height <= full['box'][1] + full['box'][3] for full in confirmed_regions)
        if fragment:
            continue
        for label, _ in labels:
            lx, ly, lw, lh = label['box']
            overlap = min(x + width, lx + lw) - max(x, lx)
            near_left = -20 <= lx - x - width <= max(height * 2, 100)
            near_above = -8 <= ly - y - height <= max(height, lh * 2)
            if near_above and (overlap >= min(width, lw) * .5 or near_left):
                broad.add(int(text))
    numeric = {int(word['text'].strip()) for word in words if word.get('source') == 'home_sanity_value_ocr'
               and word.get('score', 0) >= .6 and re.fullmatch(r'\d+', word.get('text', '').strip())}
    if checked:
        wide_words = [w for w in words if w.get('source') == 'home_sanity_wide_ocr'
                      and w.get('score', 0) >= .85 and re.fullmatch(r'\d+', w.get('text', '').strip())]
        wide = {int(w['text'].strip()) for w in wide_words}
        if len(wide) == 1:
            value = next(iter(wide))
            passes = {w.get('read_pass') for w in wide_words if int(w['text'].strip()) == value}
            confirmed = {'normal', 'contrast'} <= passes
            strong = any(w.get('score', 0) >= .97 for w in wide_words)
            corroborated = any(int(w['text'].strip()) == value and (w['text'].startswith('0') or w.get('score', 0) >= .95)
                               for w in words if not w.get('source', '').startswith('home_sanity')
                               and re.fullmatch(r'\d+', w.get('text', '').strip()) and w['box'][1] >= 100)
            if value in broad and (confirmed or strong and corroborated):
                return value, capacity
            # Two complete-region passes may restore a missing leading digit.
            # Keep genuine conflicting prefixes available for caller inspection.
            if confirmed and (not broad or all(str(value).endswith(str(item)) for item in broad)) \
                    and (not numeric or all(str(value).endswith(str(item)) for item in numeric)):
                return value, capacity
            if numeric and wide != numeric:
                return None, capacity
        if len(numeric) == 1:
            value = next(iter(numeric))
            if not broad or value in broad:
                return value, capacity
        return None, capacity
    if len(broad) == 1 and next(iter(broad)) < capacity:
        return next(iter(broad)), capacity
    return None, capacity


def interpret(words, flags=None):
    flags = flags or {}
    raw_words = list(words)
    words = [w for w in words if w.get('score', 0) >= .75 and w.get('text')]
    text = '\n'.join(w['text'] for w in words)
    compact = re.sub(r'\s', '', text)
    # Home themes can obscure individual labels. Corroborate recruitment with
    # multiple independent home cards in their normalized screen regions.
    def home_label(label, left, top, right, bottom):
        return any(label in w['text'] and left <= w['box'][0] < right
                   and top <= w['box'][1] < bottom for w in words)

    recruitment_entry = (home_label('干员寻访', 1000, 400, 1280, 570)
                         or (home_label('仓库', 1100, 530, 1280, 680)
                             and home_label('角色管理', 900, 300, 1280, 440)))
    themed_home = (home_label('公开招募', 900, 400, 1280, 570)
                   and recruitment_entry
                   and sum((home_label('编队', 650, 300, 940, 440),
                            home_label('干员', 900, 300, 1280, 440),
                            home_label('基建', 900, 530, 1180, 680))) >= 2)
    state = 'unknown'
    if '作战简报' in compact and '已歼灭' in compact:
        state = 'battle_report'
    elif '行动失败' in compact or '任务失败' in compact or 'MISSIONFAILED' in compact.upper():
        state = 'failure'
    elif '行动结束' in compact or 'MISSIONRESULTS' in compact.upper():
        state = 'settlement'
    elif flags.get('battle'):
        state = 'in_battle'
    elif flags.get('stars_3') or flags.get('stars_2'):
        state = 'settlement'
    elif '收起' in compact and '首页' in compact:
        state = 'quick_menu'
    elif '快捷编队' in compact and any(t in compact for t in ('开始行动', '助战干员', 'SUPPORTUNIT')):
        state = 'formation'
    elif '悖论模拟' in compact and '开始模拟' in compact:
        state = 'paradox_ready'
    elif button_matches(raw_words, '开始剧情') and any(t in compact.upper() for t in ('STORY', 'REC')):
        state = 'story_ready'
    elif button_matches(raw_words, '开始行动') and ('敌方情报' in compact or '地图' in compact):
        state = 'stage_ready'
    elif all(t in compact for t in ['公开招募', '干员寻访', '仓库']) or themed_home:
        state = 'home'
    elif '资源收集' in compact or '剿灭作战' in compact and '开始行动' not in compact:
        state = 'terminal'
    if state == 'unknown' and flags.get('menu'):
        state = 'navigable_page'
    skip = story_skip_matches(raw_words)
    prompt_text = ''.join(w['text'] for w in raw_words if w.get('score', 0) >= .6
                          and 180 <= w['box'][1] <= 620)
    story_confirmation = ('跳过' in prompt_text and ('剧情' in prompt_text or '故事' in prompt_text)
                          and any(t in prompt_text for t in ('是否', '确认', '确定')))
    if story_confirmation:
        state = 'story_confirm'
    elif (skip or flags.get('story_skip')) and state in ('unknown', 'navigable_page'):
        state = 'story'
    dialogue_log = any(w.get('score', 0) >= .7 and w.get('text', '').strip().upper() == 'LOG'
                       and w['box'][0] < 220 and w['box'][1] < 120 for w in raw_words)
    if dialogue_log and not flags.get('battle') and state in ('unknown', 'navigable_page', 'story'):
        state = 'story_dialogue'
    if ('恢复理智' in compact or '补充理智' in compact) and any(t in compact for t in ('源石', '理智药', '应急理智')):
        state = 'sanity_prompt'
    elif video_resource_prompt(raw_words):
        state = 'video_resource_prompt'
    elif '数据已更新' in compact and '同步' in compact:
        state = 'data_sync_prompt'
    elif not flags.get('battle') and monthly_sign_in_prompt(raw_words):
        state = 'monthly_sign_in'
    elif not flags.get('battle') and daily_supplies_prompt(raw_words):
        state = 'daily_supplies'
    elif not flags.get('battle') and exploration_notes_prompt(raw_words):
        state = 'exploration_notes'
    elif not flags.get('battle') and roguelike_modal(raw_words):
        state = roguelike_modal(raw_words)['kind']
    elif not flags.get('battle') and interview_subpage(raw_words):
        state = 'roguelike_interview_subpage'
    elif not flags.get('battle') and auto_deploy_save_prompt(raw_words):
        state = 'auto_deploy_save_prompt'
    elif (any('公告' in w['text'] and w['box'][1] < 220 for w in words) and any(flags.get(key) for key in
            ('announcement_close', 'announcement_close_alt', 'announcement_close_special'))) or \
            {'活动公告', '系统公告', '资讯速报'} <= {w['text'].replace(' ', '') for w in words if 70 <= w['box'][1] <= 170}:
        state = 'announcement'
    elif not flags.get('battle') and roguelike_result_page(raw_words):
        state = 'roguelike_battle_report'
    elif not flags.get('battle') and special_exp_settlement(raw_words):
        state = 'roguelike_special_exp'
    elif not flags.get('battle') and theme_entry_blocked(raw_words):
        state = 'roguelike_theme_blocked'
    elif not flags.get('battle') and roguelike_archive_page(raw_words, flags):
        state = roguelike_archive_page(raw_words, flags)
    elif state not in ('home', 'in_battle', 'stage_ready', 'formation') and (
            flags.get('roguelike_pass') or flags.get('roguelike_failed') or flags.get('roguelike_score')):
        state = 'roguelike_settlement'
    elif state not in ('home', 'in_battle', 'stage_ready', 'formation') and roguelike_hall(raw_words, flags):
        state = roguelike_hall(raw_words, flags)
    elif state in ('unknown', 'navigable_page') and not flags.get('battle') and \
            sum(label in compact for label in ('收藏品', '编队', '干员', '密文板', '思绪')) >= 2 and \
            (flags.get('roguelike_back') or flags.get('menu')):
        state = 'roguelike_rewards' if any(label in compact for label in ('收下', '直接离开', '不要了')) else 'roguelike_map'
    elif base_exit_prompt(raw_words):
        state = 'base_exit_confirm'
    elif any(
            any(t in w['text'] for t in ('获得物资', '首次通关奖励', '获得奖励'))
            and 350 <= w['box'][0] + w['box'][2] / 2 <= 930 and w['box'][1] <= 450
            for w in words) and not flags.get('battle'):
        state = 'reward'

    def report_number(label):
        for word in words:
            if label not in word['text']:
                continue
            suffix = word['text'].split(label, 1)[1]
            digits = re.search(r'\d+', suffix)
            if digits:
                return int(digits[0])
            x, y, width, height = word['box']
            nearby = [w for w in words if re.fullmatch(r'\d+', w['text'])
                      and w['box'][0] >= x + width - 8
                      and abs(w['box'][1] + w['box'][3]/2 - y - height/2) < 25]
            if nearby:
                return int(min(nearby, key=lambda w: w['box'][0])['text'])
        return None

    result = {'state': state, 'outcome': 'unknown', 'kills': None, 'leaks': None,
              'stars': 3 if flags.get('stars_3') and not flags.get('stars_2') else 2 if flags.get('stars_2') and not flags.get('stars_3') else None,
              'remaining_life': None, 'auto_deploy_unlocked': True if '可以使用代理指挥了' in compact else None,
              'stage_text': [w['text'] for w in words if w['box'][0] > 750 and w['box'][1] < 180],
              'recognized_text': text}
    result['story_available'] = bool(skip or flags.get('story_skip'))
    result['sanity'] = None
    result['sanity_capacity'] = None
    result['ap_cost'] = None
    result['difficulty'] = None
    result['formation_index'] = None
    result['formation_count'] = None
    if state == 'formation':
        selected = {int(match[1]) for w in words if w['box'][1] < 180
                    for match in [re.search(r'(?:当前编队[:：]?|编队)([1-4])', w['text'].replace(' ', ''))] if match}
        if len(selected) == 1:
            result['formation_index'] = selected.pop()
        counts = {int(match[1]) for w in words
                  for match in [re.search(r'(\d{1,2})\s*/\s*(?:12|13)', w['text'])] if match}
        if len(counts) == 1:
            result['formation_count'] = counts.pop()
    if state in ('stage_ready', 'home'):
        sanity_words = [w for w in raw_words if w.get('source') == 'stage_sanity_ocr'] or raw_words
        for w in sanity_words:
            x, y, width, height = w['box']
            match = re.search(r'(\d+)\s*(?:理智)?\s*/\s*(\d+)', w['text'])
            nearby_label = any('理智' in label.get('text', '') and abs(label['box'][1] - y) < 120
                               and abs(label['box'][0] - x) < 300 for label in raw_words)
            valid_region = x + width / 2 > 850 and y < 100 if state == 'stage_ready' else ('理智' in w['text'] or nearby_label)
            if match and w.get('score', 0) >= .6 and valid_region:
                result['sanity'], result['sanity_capacity'] = map(int, match.groups())
            elif state == 'home' and '理智' in w['text']:
                capacity = re.search(r'理智\s*/\s*(\d+)', w['text'])
                nearby = [n for n in raw_words if n.get('score', 0) >= .6 and re.fullmatch(r'\d+', n['text'].strip())
                          and abs(n['box'][0] - x) < 180 and abs(n['box'][1] - y) < 100]
                if capacity and len(nearby) == 1:
                    result['sanity'], result['sanity_capacity'] = int(nearby[0]['text']), int(capacity[1])
        if state == 'home':
            home_value = home_sanity(raw_words, flags.get('home_sanity_checked', False))
            if home_value is not None:
                result['sanity'], result['sanity_capacity'] = home_value
                result['sanity_source'] = 'home_numeric_region' if flags.get('home_sanity_checked') else 'home_caption_evidence'
    if state == 'stage_ready':
        costs = set()
        cost_words = ([w for w in raw_words if w.get('source') == 'stage_ap_zoom_ocr']
                      or [w for w in raw_words if w.get('source') == 'stage_ap_ocr'] or raw_words)
        for w in cost_words:
            x, y, width, height = w['box']
            threshold = .55 if w.get('source') == 'stage_ap_zoom_ocr' else .65
            if w.get('score', 0) < threshold or x + width / 2 < 1020 or y + height / 2 < 620:
                continue
            text = re.sub(r'\s+', '', w['text']).replace('−', '-').replace('–', '-')
            if re.fullmatch(r'-?\d{1,3}', text):
                costs.add(abs(int(text)))
            elif button_matches([w], '开始行动'):
                match = re.search(r'-(\d{1,3})(?!\d)', text) or re.search(r'(\d{1,3})$', text)
                if match:
                    costs.add(int(match[1]))
        if len(costs) == 1:
            result['ap_cost'] = costs.pop()
        if '标准作战' in compact and '险地作战' not in compact:
            result['difficulty'] = 'adverse'
        elif '险地作战' in compact and '标准作战' not in compact:
            result['difficulty'] = 'standard'
    if state == 'battle_report':
        result.update(kills=report_number('已歼灭'), leaks=report_number('已攻入敌方数'), remaining_life=report_number('剩余防御点数'))
    elif state == 'failure':
        result['outcome'] = 'failed'
    elif state == 'in_battle':
        for w in words:
            match = re.fullmatch(r'(\d+)\s*/\s*(\d+)', w['text'].replace('O','0'))
            if match and 350 < w['box'][0] < 750 and w['box'][1] < 100:
                result.update(kills=int(match[1]), total=int(match[2]))
                break
    return result


def verdict(observation, expected_kills=400):
    if observation['state'] == 'failure':
        return 'failed'
    if observation['state'] in ('settlement', 'auto_deploy_save_prompt'):
        if observation.get('stars') == 3:
            return 'full_clear'
        if observation.get('stars') == 2:
            return 'partial_clear'
    if observation['state'] != 'battle_report':
        return 'unknown'
    kills, leaks = observation['kills'], observation['leaks']
    if kills is None or leaks is None:
        return 'unknown'
    if kills == expected_kills and leaks == 0:
        return 'full_clear'
    return 'partial_clear'
