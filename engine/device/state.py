"""Interpret a single frame in page and prompt priority order."""
import re

from ..contracts import PageFacts
from .recognition import roguelike
from .recognition.prompts import (
    auto_deploy_save_prompt,
    base_exit_prompt,
    daily_supplies_prompt,
    in_battle_dialogue_target,
    login_page,
    monthly_sign_in_prompt,
    story_skip_matches,
    video_resource_prompt,
)
from .recognition.sanity import read_sanity

STAGE_CODE = r'(?:[A-Z]+\d*|\d+)(?:-[A-Z]+)*-\d+'
_HEADING = r'(?:OPERATION|PERATION|PRATION|ERATION|ORATION|RATION|ATION|PEFTON|EFTON)'
_STAGE_IN_TEXT = re.compile(rf'(?<![A-Z0-9-]){_HEADING}?({STAGE_CODE})(?![A-Z0-9-])')


def extract_stage_codes(text):
    """Allow only known cropped OPERATION headings before a complete code."""
    text = re.sub(r'\s*[-—–]\s*', '-', text)
    # Keep adjacent codes separate when a single OCR box spans both.
    text = re.sub(r'(-[\d|Il]+)\s+(?=[A-Za-z0-9]+-)', r'\1/', text)
    text = re.sub(r'(?<=-)[\d|Il]+(?![A-Za-z0-9-])',
                  lambda m: re.sub('[|Il]', '1', m[0]), ''.join(text.split()))
    return _STAGE_IN_TEXT.findall(text.upper())


def button_candidates(words, label, *, threshold=.65):
    """Keep every box inside the game control so callers can check for overlap."""
    aliases = {'开始行动': ('开始行动', '开始行', '行动开始', '开始作战', '开始作'),
               '开始推演': ('开始推演', '开始推'),
               '演习': ('演习',), '开始剧情': ('开始剧情', '开始剧')}
    for word in words:
        text = re.sub(r'\s+', '', word.get('text', ''))
        x, y, width, height = word['box']
        if word.get('score', 0) < threshold or x + width / 2 < 900 or y + height / 2 < 500:
            continue
        if label == '演习' and '券' in text:
            continue
        if any(alias in text for alias in aliases.get(label, (label,))):
            yield word


def button_matches(words, label):
    """Recognize merged or cropped labels only inside their game controls."""
    matches = []
    for word in button_candidates(words, label):
        x, y, width, height = word['box']
        duplicate = next((i for i, old in enumerate(matches)
                          if abs(x + width / 2 - old['box'][0] - old['box'][2] / 2) < 80
                          and abs(y + height / 2 - old['box'][1] - old['box'][3] / 2) < 50), None)
        if duplicate is None:
            matches.append(word)
        elif word.get('score', 0) > matches[duplicate].get('score', 0):
            matches[duplicate] = word
    return matches


def stage_matches(expected, texts):
    expected = re.sub(r'\s+', '', expected or '').upper()
    if not expected:
        return False
    if re.fullmatch(STAGE_CODE, expected):
        return {code for text in texts for code in extract_stage_codes(text)} == {expected}
    return any(expected == re.sub(r'\s+', '', t).upper() for t in texts)


def _themed_home(words):
    # Home themes can obscure individual labels. Corroborate recruitment with
    # multiple independent home cards in their normalized screen regions.
    def home_label(label, left, top, right, bottom):
        return any(label in w['text'] and left <= w['box'][0] < right
                   and top <= w['box'][1] < bottom for w in words)

    recruitment_entry = (home_label('干员寻访', 1000, 400, 1280, 570)
                         or (home_label('仓库', 1100, 530, 1280, 680)
                             and home_label('角色管理', 900, 300, 1280, 440)))
    return (home_label('公开招募', 900, 400, 1280, 570)
            and recruitment_entry
            and sum((home_label('编队', 650, 300, 940, 440),
                     home_label('干员', 900, 300, 1280, 440),
                     home_label('基建', 900, 530, 1180, 680))) >= 2)


def _android_desktop(words):
    """Require the Android status clock and a row of separate, short app captions."""
    if not any(w['box'][0] < 80 and w['box'][1] < 32 and w['score'] >= .8
               and re.fullmatch(r'(?:[01]?\d|2[0-3])[:：][0-5]\d[▲△]?', ''.join(w['text'].split())) for w in words):
        return False
    labels = [(w['text'].strip(), w['box'][0] + w['box'][2] / 2, w['box'][1]) for w in words
              if w['score'] >= .8 and 130 <= w['box'][1] <= 620 and 1 < len(w['text'].strip()) <= 12]
    for label, x, y in labels:
        if label == '明日方舟':
            neighbors = {text for text, cx, cy in labels if abs(cx - x) >= 100 and abs(cy - y) <= 10}
            if len(neighbors) >= 2:
                return True
    return False


def _base_page(raw_words, words, compact, flags):
    if '作战简报' in compact and '已歼灭' in compact:
        return 'battle_report'
    if '行动失败' in compact or '任务失败' in compact or 'MISSIONFAILED' in compact.upper():
        return 'failure'
    if '行动结束' in compact or 'MISSIONRESULTS' in compact.upper():
        return 'settlement'
    if flags.get('battle'):
        return 'in_battle'
    if flags.get('stars_3') or flags.get('stars_2'):
        return 'settlement'
    home = all(t in compact for t in ('公开招募', '干员寻访', '仓库')) or _themed_home(words)
    bar = ''.join(''.join(w['text'].split()) for w in words if w['box'][1] < 240)
    if '首页' in bar and not roguelike.has_formation_controls(flags):
        entries = ('编队', '干员', '终端', '基建', '采购中心', '任务', '好友')
        if '收起' in bar or (not home and sum(t in bar for t in entries) >= 2):
            return 'quick_menu'
    if '快捷编队' in compact and any(t in compact for t in ('开始行动', '助战干员', 'SUPPORTUNIT')):
        return 'formation'
    if '悖论模拟' in compact and '开始模拟' in compact:
        return 'paradox_ready'
    if '选择沙盘推演假设' in compact:
        return 'sandbox_assumptions'
    if button_matches(raw_words, '开始剧情') and any(t in compact.upper() for t in ('STORY', 'REC')):
        return 'story_ready'
    if button_matches(raw_words, '开始推演') and any(t in compact for t in ('沙盘推演', '敌方情报', '地图', '未选择假设')):
        return 'stage_ready'
    if button_matches(raw_words, '开始行动'):
        if '敌方情报' in compact or '地图' in compact:
            return 'stage_ready'
        # 首次通关 is supporting evidence, never a button or a stage identity.
        if '首次通关' in compact and '首次通关奖励' not in compact:
            codes = {code for w in words if w['box'][0] > 750 and w['box'][1] < 180
                     for code in extract_stage_codes(w['text'])}
            if len(codes) == 1 and re.fullmatch(r'H\d+-\d+', next(iter(codes))):
                return 'stage_ready'
    if home:
        return 'home'
    if all(t in bar for t in ('等级', '稀有度', '信赖值')):
        return 'operator_select'
    if '资源收集' in compact or '剿灭作战' in compact and '开始行动' not in compact:
        return 'terminal'
    if '明日方舟' in compact and _android_desktop(words):
        return 'android_desktop'
    return 'navigable_page' if flags.get('menu') else 'unknown'


def _story_page(state, raw_words, flags, story_available):
    prompt_text = ''.join(w['text'] for w in raw_words if w.get('score', 0) >= .6
                          and 180 <= w['box'][1] <= 620)
    story_confirmation = ('跳过' in prompt_text and ('剧情' in prompt_text or '故事' in prompt_text)
                          and any(t in prompt_text for t in ('是否', '确认', '确定')))
    if story_confirmation:
        state = 'story_confirm'
    elif story_available and state in ('unknown', 'navigable_page'):
        state = 'story'
    dialogue_log = any(w.get('score', 0) >= .7 and w.get('text', '').strip().upper() == 'LOG'
                       and w['box'][0] < 220 and w['box'][1] < 120 for w in raw_words)
    if not flags.get('battle') and (
        (dialogue_log and state in ('unknown', 'navigable_page', 'story'))
        or (state == 'unknown' and in_battle_dialogue_target(raw_words, flags) is not None)
    ):
        state = 'story_dialogue'
    return state


def _overlay_page(state, raw_words, words, compact, flags):
    if state == 'android_desktop':
        return state
    # Modal precedence is significant even when the underlying page was recognized.
    if ('恢复理智' in compact or '补充理智' in compact) and any(t in compact for t in ('源石', '理智药', '应急理智')):
        return 'sanity_prompt'
    if video_resource_prompt(raw_words):
        return 'video_resource_prompt'
    if '数据已更新' in compact and '同步' in compact:
        return 'data_sync_prompt'
    if (('登录认证已失效' in compact or state in ('unknown', 'navigable_page') and 'START' in compact.upper())
            and (login := login_page(raw_words))):
        return login
    if not flags.get('battle'):
        if monthly_sign_in_prompt(raw_words):
            return 'monthly_sign_in'
        if daily_supplies_prompt(raw_words):
            return 'daily_supplies'
        if roguelike.exploration_notes_prompt(raw_words):
            return 'exploration_notes'
        if (modal := roguelike.modal(raw_words)):
            return modal['kind']
        if roguelike.interview_subpage(raw_words):
            return 'roguelike_interview_subpage'
        if auto_deploy_save_prompt(raw_words):
            return 'auto_deploy_save_prompt'
    if (any('公告' in w['text'] and w['box'][1] < 220 for w in words) and any(flags.get(key) for key in
            ('announcement_close', 'announcement_close_alt', 'announcement_close_special'))) or \
            {'活动公告', '系统公告', '资讯速报'} <= {w['text'].replace(' ', '') for w in words if 70 <= w['box'][1] <= 170}:
        return 'announcement'
    page = roguelike.classify(state, raw_words, compact, flags)
    if page:
        return page
    if base_exit_prompt(raw_words):
        return 'base_exit_confirm'
    if not flags.get('battle'):
        titles = ('获得物资', '首次通关奖励', '获得奖励')
        if state in ('unknown', 'settlement', 'battle_report', 'navigable_page'):
            titles += ('蚀刻章', '模组任务', '模组解锁')
        for word in words:
            x, y, width, _ = word['box']
            if 350 <= x + width / 2 <= 930 and y <= 450:
                label = ''.join(word['text'].split())
                if any(title in label for title in titles):
                    return 'reward'
    return state


def _report_number(words, label):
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


def formation_counts(words):
    return {int(n) for w in words if w.get('score', 0) >= .75
            for n in re.findall(r'(?<!\d)(\d{1,2})\s*/\s*(?:12|13)(?!\d)', w['text'])}


def _read_formation(result, words):
    selected = {int(match[1]) for w in words if w['box'][1] < 180
                for match in [re.search(r'(?:当前编队[:：]?|编队)([1-4])', w['text'].replace(' ', ''))] if match}
    if len(selected) == 1:
        result['formation_index'] = selected.pop()
    counts = formation_counts(words)
    if len(counts) == 1:
        result['formation_count'] = counts.pop()
    elif counts:
        result['formation_count_source'] = 'conflicting_ocr_counts'


def _roi_text(words, roi):
    rx, ry, rw, rh = roi
    selected = []
    for w in words:
        bx, by, bw, bh = w['box']
        cx, cy = bx + bw / 2, by + bh / 2
        if rx <= cx <= rx + rw and ry <= cy <= ry + rh:
            selected.append((by, bx, w['text'].strip()))
    selected.sort()
    return ' '.join(text for _, _, text in selected if text)


def _read_sandbox_assumptions(words):
    lv1_header = _roi_text(words, (40, 185, 420, 80))
    lv2_header = _roi_text(words, (40, 400, 420, 80))
    lv1_scored = '已得分' in lv1_header.replace(' ', '')
    lv2_scored = '已得分' in lv2_header.replace(' ', '')
    return {
        'lv1_scored': lv1_scored,
        'lv2_scored': lv2_scored,
        'all_scored': lv1_scored and lv2_scored,
        'lv1': {
            'left': _roi_text(words, (40, 255, 585, 150)),
            'right': _roi_text(words, (645, 255, 605, 150)),
        },
        'lv2': {
            'left': _roi_text(words, (40, 455, 585, 150)),
            'right': _roi_text(words, (645, 455, 605, 150)),
        },
    }


def _read_stage(result, raw_words):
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
    if button_matches(raw_words, '开始推演'):
        result['sandbox_mode'] = True
        if result['ap_cost'] is None:
            result['ap_cost'] = 0
        compact_stage = ''.join(re.sub(r'\s+', '', w.get('text', '')) for w in raw_words if w.get('score', 0) >= .7)
        result['sandbox_assumptions_unselected'] = '未选择假设' in compact_stage
    result['difficulty'] = stage_difficulty(raw_words)


def stage_difficulty(raw_words):
    """Read one OCR pass before normalizing the stage header. Switch labels name the target mode."""
    labels = {''.join(w['text'].split()).upper() for w in raw_words
              if w.get('score', 0) >= .75 and w['box'][1] < 240}
    if '标准作战' in labels and '险地作战' not in labels:
        return 'adverse'
    if '险地作战' in labels and '标准作战' not in labels:
        return 'standard'
    if not any('标准' in t for t in labels) and any(
            re.fullmatch(rf'磨难(?:险地|环境)?(?:{_HEADING}?{STAGE_CODE})?', t) for t in labels):
        return 'adverse'
    if not any('磨难' in t for t in labels) and any(
            re.fullmatch(rf'标准(?:环境)?(?:{_HEADING}?{STAGE_CODE})?', t) for t in labels):
        return 'standard'
    return None


def interpret(words, flags=None) -> PageFacts:
    flags = flags or {}
    raw_words = list(words)
    words = [w for w in raw_words if w.get('score', 0) >= .75 and w.get('text')]
    text = '\n'.join(w['text'] for w in words)
    compact = re.sub(r'\s', '', text)
    state = _base_page(raw_words, words, compact, flags)
    story_available = bool(story_skip_matches(raw_words) or flags.get('story_skip'))
    state = _story_page(state, raw_words, flags, story_available)
    state = _overlay_page(state, raw_words, words, compact, flags)

    stars = None
    if flags.get('stars_3') and not flags.get('stars_2'):
        stars = 3
    elif flags.get('stars_2') and not flags.get('stars_3'):
        stars = 2
    elif state == 'settlement' and flags.get('stars_0') and not flags.get('stars_3') and not flags.get('stars_2'):
        stars = 0
    result: PageFacts = {
        'state': state, 'outcome': 'unknown', 'kills': None, 'leaks': None, 'stars': stars,
        'remaining_life': None, 'auto_deploy_unlocked': True if '可以使用代理指挥了' in compact else None,
        'stage_text': [w['text'] for w in words if w['box'][0] > 750 and w['box'][1] < 180],
        'recognized_text': text, 'story_available': story_available,
        'sanity': None, 'sanity_capacity': None, 'ap_cost': None, 'difficulty': None,
        'formation_index': None, 'formation_count': None,
    }
    if state == 'formation':
        _read_formation(result, words)
    elif state in ('stage_ready', 'home'):
        read_sanity(result, raw_words, flags)
        if state == 'stage_ready':
            _read_stage(result, raw_words)
    elif state == 'sandbox_assumptions':
        result['sandbox_assumptions'] = _read_sandbox_assumptions(words)
    elif state == 'settlement' and stars != 0 and ('累计推演得分' in compact or '推演得分' in compact):
        label = '累计推演得分' if '累计推演得分' in compact else '推演得分'
        result.update(sandbox_settlement=True, sandbox_score=_report_number(words, label))
    elif state == 'navigable_page' and '推演计分' in compact:
        result['sandbox_score'] = _report_number(words, '推演计分')
    elif state == 'battle_report':
        result.update(kills=_report_number(words, '已歼灭'), leaks=_report_number(words, '已攻入敌方数'),
                      remaining_life=_report_number(words, '剩余防御点数'))
    elif state == 'failure' or stars == 0:
        result['outcome'] = 'failed'
    elif state == 'in_battle':
        for w in words:
            match = re.fullmatch(r'(\d+)\s*/\s*(\d+)', w['text'].replace('O', '0'))
            if match and 350 < w['box'][0] < 750 and w['box'][1] < 100:
                result.update(kills=int(match[1]), total=int(match[2]))
                break
    return result


def verdict(observation, expected_kills=400):
    stars = observation.get('stars')
    if observation.get('state') == 'settlement' and (
            (type(stars) is int and stars == 0) or observation.get('outcome') == 'failed'):
        return 'failed'
    if observation.get('settlement_conflict'):
        return 'unknown'
    if observation.get('failure_observed') or observation['state'] == 'failure':
        return 'failed'
    if observation['state'] in ('settlement', 'auto_deploy_save_prompt'):
        if stars == 3 or observation.get('sandbox_settlement') is True:
            return 'full_clear'
        if stars == 2:
            return 'partial_clear'
    if observation['state'] != 'battle_report':
        return 'unknown'
    kills, leaks = observation['kills'], observation['leaks']
    if kills is None or leaks is None:
        return 'unknown'
    if kills == expected_kills and leaks == 0:
        return 'full_clear'
    return 'partial_clear'
