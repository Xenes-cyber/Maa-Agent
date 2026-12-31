"""Identify theme-specific pages and dialogs from text and template evidence."""
import re

from ..labels import matching, normalized


def exploration_notes_prompt(words):
    return bool(matching({'words': words}, ['探索笔记已更新'], [480, 330, 340, 85], .9))


def modal(words):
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
    observation = {'words': words}
    return bool(matching(observation, ['FILE'], [100, 300, 150, 100], .8)
                and matching(observation, ['PART'], [650, 150, 180, 130], .8)
                and matching(observation, ['已收录'], [300, 430, 320, 130], .8)
                and any(w.get('score', 0) >= .8 and re.fullmatch(r'[0-3]\s*/\s*3', w['text'])
                        and 400 <= w['box'][0] < 650 and 430 <= w['box'][1] < 550 for w in words))


def hall(words, flags):
    observation = {'words': words}
    right = [950, 470, 330, 250]
    active_labels = [w for w in words if w.get('score', 0) >= .8 and w['box'][0] >= 950
                     and 300 <= w['box'][1] < 470 and any(t in normalized(w['text']) for t in ('放弃本次探索', '始于', '驻足于'))]
    if active_labels or flags.get('roguelike_continue') or matching(observation, ['继续探索'], right, .8):
        return 'roguelike_hall_active'
    if flags.get('roguelike_start') or matching(observation, ['开始探索'], right, .8):
        return 'roguelike_hall_fresh'
    # Sarkaz deep exploration renders 开始探索 as 开始探险 in OCR. A card alone
    # cannot certify exit from settlement or authorize a fresh exploration.
    if (flags.get('menu') and matching(observation, ['开始探险'], right, .8)
            and matching(observation, ['深入探索'], [280, 600, 280, 120], .8)
            and matching(observation, ['探索条目'], [0, 420, 360, 150], .8)):
        return 'roguelike_hall_fresh'
    labels = {normalized(w['text']) for w in words if w.get('score', 0) >= .8 and w['box'][0] >= 950
              and 490 <= w['box'][1] < 650}
    if {'开始', '探索'} <= labels:
        return 'roguelike_hall_fresh'
    return None


_SARKAZ_ENDINGS = ('憧憬未来', '双生加冕', '博取众议', '天使之死')
_ENDING_TITLES = (
    '风雪蔽目', '浪离灯熄', '短暂光芒', '园丁', '无终奇语', '时光之沙',
    '沙洲遗闻', '无垠赠礼', '冰原尽头', '静谧时代', '大群意志', '失控',
    '命运的宠儿', '思绪的尽头', '往昔的回响', *_SARKAZ_ENDINGS,
)
_OVERVIEW_ANCHORS = ('本次探索', '已探索', '招募干员', '收藏品', '密文板', '总分', '得分', '抵达', '结局')


def _login_or_lobby(compact):
    return (any(label in compact for label in ('开始唤醒', '清除缓存', '账号管理', '公开招募', '干员寻访', '仓库',
                                                '服务器', '神经连接', '正在连接', '正在同步', '加载中'))
            or bool(re.search(r'\d+[%％]|VER[:：]\d', compact.upper())))


def ending_skip_target(words):
    """Credits have horizontal chevrons. Recruitment has a triangle above a bare SKIP."""
    matches = matching({'words': words}, ['SKIP>>', 'SKIP»', 'SKIP››', 'SKIP>', 'SKIP›'], [1000, 0, 280, 120], .7)
    if len(matches) != 1 or _login_or_lobby(''.join(normalized(w['text']) for w in words if w.get('score', 0) >= .75)):
        return None
    return matches[0]


def ending_credits_roll(words, compact):
    """Only a centered credit counts. The login footer carries the same studio logos."""
    if _login_or_lobby(compact):
        return False
    centered = [w for w in words if w.get('score', 0) >= .75
                and 320 <= w['box'][0] + w['box'][2] / 2 <= 960 and 120 <= w['box'][1] < 585]
    labels = {normalized(w['text']) for w in centered}
    return bool(labels & {'hypergryph', 'studiomontagne', '鹰角网络'} or {'studio', 'montagne'} <= labels)


def _overview_right_arrow(words):
    return any(
        word.get('score', 0) >= .65
        and re.fullmatch(r'[>»›]{1,3}', re.sub(r'\s+', '', word.get('text', '')))
        and 1150 <= word['box'][0] + word['box'][2] / 2 <= 1280
        and 260 <= word['box'][1] + word['box'][3] / 2 <= 460
        for word in words
    )


def ending_confirm_page(words, flags):
    """Identify the centered 探索结束 confirmation page shown after ending credits."""
    observation = {'words': words}
    if not matching(observation, ['探索结束'], [250, 120, 780, 360], .8):
        return False
    if matching(observation, ['查看数据回溯'], [20, 0, 300, 90], .8, 'contains'):
        return False
    return not hall(words, flags)


def material_reward(words):
    return bool(matching({'words': words}, ['获得物资'], [520, 95, 240, 115], .8))


def _objective_result(words):
    return matching({'words': words}, ['探索目标已完成', '探索目标未完成'], [650, 160, 420, 130], .8, 'contains')


def sarkaz_final_check(frame):
    """The objective page has a bottom check even when the score template misses."""
    words, matches = frame.get('words', []), frame.get('matches', {})
    if _overview_right_arrow(words) or matches.get('roguelike_failed'):
        return False
    return bool(matches.get('roguelike_pass') or _objective_result(words)
                or matching(frame, _SARKAZ_ENDINGS, [360, 20, 560, 180], .8))


def sarkaz_confirmation_page(frame):
    """Identify the overview and its objective without relying on a transient score template."""
    titles = matching(frame, _SARKAZ_ENDINGS, [360, 20, 560, 180], .8)
    title = normalized(titles[0]['text']) if len(titles) == 1 else None
    if frame['state'] == 'roguelike_settlement_overview' and title:
        return title, None
    objectives = _objective_result(frame.get('words', []))
    if frame['state'] == 'roguelike_settlement' and len(objectives) == 1 and len(titles) <= 1:
        return title, normalized(objectives[0]['text'])
    return None


def phantom_settlement(words):
    """Identify Phantom's ending and count-up without relying on the stylized Chinese title."""
    observation = {'words': words}
    # The OCR detector can split 查看 and 谢幕表. Let matching() validate their row and spacing.
    if not any(w.get('score', 0) >= .8 and '谢' in w.get('text', '') for w in words):
        return None
    if (not matching(observation, ['查看谢幕表'], [0, 0, 310, 90], .8, 'contains')
            or not matching(observation, ['REVERBERATION', '凋零残响'], [410, 0, 470, 154], .8)):
        return None
    if (matching(observation, ['通过层数', '通过步数', '招募干员次数', '普通战斗次数'],
                 [160, 130, 345, 310], .8)):
        right = matching(observation, ['获得物品数', '领袖战斗次数', '精英战斗次数', '分数合计'],
                         [720, 130, 510, 315], .8, 'contains')
        if right:
            ready = matching(observation, ['古堡笔记', '得分', 'LEVEL'], [405, 460, 590, 145], .8, 'contains')
            return 'score' if ready else 'table'
        return 'tally'
    if (matching(observation, ['历时'], [175, 120, 955, 145], .8, 'contains')
            and matching(observation, ['驻足在', '驻足于'], [175, 165, 710, 170], .8, 'contains')):
        return 'narrative'
    return None


def phantom_check_target(frame, image):
    """Confirm a bottom-center checkmark on the currently observed, populated totals page."""
    target = frame.get('matches', {}).get('roguelike_score')
    if isinstance(target, dict):
        box = target.get('box')
        if isinstance(box, (list, tuple)) and len(box) == 4 and all(type(v) is int for v in box):
            x, y, width, height = box
            if (580 <= x < x + width <= 710 and 590 <= y < y + height <= 720
                    and 615 <= x + width / 2 <= 665 and 625 <= y + height / 2 <= 685):
                return target
    # The dark variant can miss the common white template. Test both arms and the
    # surrounding negative space on the same normalized frame, never a saved image.
    if getattr(image, 'shape', None) != (720, 1280, 3):
        return None
    stroke = ((626, 652), (631, 657), (635, 662), (641, 656), (648, 649), (654, 643))
    background = ((625, 639), (633, 648), (641, 644), (647, 662), (652, 653), (635, 634))

    def brightness(point):
        x, y = point
        return float(image[y - 1:y + 2, x - 1:x + 2].mean())

    if min(map(brightness, stroke)) - max(map(brightness, background)) >= 32:
        return {'box': [620, 632, 40, 40], 'source': 'phantom_settlement_checkmark'}
    return None


def archive_page(words, flags):
    observation = {'words': words}
    header = matching(observation, ['查看数据回溯'], [20, 0, 300, 90], .8, 'contains')
    if header and matching(observation, ['通讯记录已收录'], [750, 160, 450, 150], .8, 'contains'):
        return 'roguelike_archive_settlement'
    title = matching(observation, list(_ENDING_TITLES), [360, 20, 560, 180], .8)
    if (header or title or flags.get('roguelike_pass')) and _objective_result(words) and not _overview_right_arrow(words):
        return 'roguelike_settlement'
    compact = ''.join(normalized(word['text']) for word in words if word.get('score', 0) >= .75)
    has_overview_cue = _overview_right_arrow(words) or any(anchor in compact for anchor in _OVERVIEW_ANCHORS)
    if header:
        if title or flags.get('roguelike_pass') or flags.get('roguelike_failed') or has_overview_cue:
            return 'roguelike_settlement_overview'
        return None
    if title and has_overview_cue and not hall(words, flags) and '通讯记录已收录' not in compact:
        return 'roguelike_settlement_overview'
    return None


def result_page(words):
    observation = {'words': words}
    return bool(matching(observation, ['成功通过'], [0, 460, 500, 200], .8, 'contains')
                and matching(observation, ['目标生命值'], [580, 100, 360, 150], .8, 'contains')
                and matching(observation, ['指挥等级'], [580, 230, 360, 150], .8, 'contains'))


def special_exp_settlement(words):
    observation = {'words': words}
    return bool(matching(observation, ['特勤经验转化已达上限'], [780, 90, 450, 120], .8, 'contains')
                and matching(observation, ['特勤干员升级'], [780, 210, 450, 100], .8, 'contains'))


def theme_entry_blocked(words):
    return any(word.get('score', 0) >= .8 and 600 <= word['box'][1] < 710
               and '正在游玩其他主题无法进入' in re.sub(r'[\s,，]', '', word.get('text', '')) for word in words)


FORMATION_PAGES = frozenset({'roguelike_operator_list', 'roguelike_formation'})
_LIST_CONTROLS = ('roguelike_formation_confirm', 'roguelike_formation_clear')
_SQUAD_CONTROLS = ('roguelike_quick_formation', 'roguelike_start_action')


def _formation_page(compact, flags):
    if (not flags.get('roguelike_return') or flags.get('battle') or flags.get('battle_support')
            or flags.get('battle_formation_clear') or re.search(r'助战|SUPPORTUNIT|编队[:：]?[1-4]|清空选择', compact.upper())):
        return None
    if all(map(flags.get, _LIST_CONTROLS)) and not any(map(flags.get, _SQUAD_CONTROLS)):
        return 'roguelike_operator_list'
    if all(map(flags.get, _SQUAD_CONTROLS)) and not any(map(flags.get, _LIST_CONTROLS)):
        return 'roguelike_formation'
    return None


def formation_return_target(frame):
    """Use only the current frame's Return template, never a generic menu or exit match."""
    matches = frame.get('matches', {})
    text = re.sub(r'\s', '', frame.get('recognized_text', ''))
    if frame['state'] not in FORMATION_PAGES or frame['state'] != _formation_page(text, matches):
        return None
    target = matches['roguelike_return']
    box = target.get('box') if isinstance(target, dict) else None
    if isinstance(box, (list, tuple)) and len(box) == 4 and all(type(n) is int for n in box):
        x, y, width, height = box
        if 0 <= x < x + width <= 180 and 0 <= y < y + height <= 80:
            return target
    return None


def has_formation_controls(flags):
    return bool(flags.get('roguelike_quick_formation') or any(map(flags.get, _LIST_CONTROLS)))


def _formation_hint(compact, flags):
    return '快捷编队' in compact or has_formation_controls(flags) or bool(flags.get('roguelike_start_action'))


def possible_formation(frame):
    state = frame['state']
    if state in FORMATION_PAGES or state == 'formation':
        return True
    return state in ('unknown', 'navigable_page', 'operator_select', 'roguelike_map') and _formation_hint(
        re.sub(r'\s', '', frame.get('recognized_text', '')), frame.get('matches', {}))


def setup_step(words, flags):
    """A precise top-center heading distinguishes initial recruitment from a mid-run ticket."""
    steps = {'选择分队': 'squad', '选择招募组合': 'roles', '初始招募': 'recruit'}
    found, labels = set(), set()
    for word in words:
        if word.get('score', 0) < .8 or len(word.get('box', [])) != 4:
            continue
        text = normalized(word['text'])
        x, y, w, h = word['box']
        if text in steps and 570 <= x + w / 2 <= 730 and 0 <= y < y + h <= 80:
            found.add(steps[text])
        if text in ('收藏品', '目标生命值', '指挥等级', '干员', '希望'):
            labels.add(text)
    if len(found) == 1 and (flags.get('roguelike_back') or flags.get('menu') or len(labels) >= 2):
        return found.pop()
    return None


def _exploration_page(words, compact, flags):
    if setup_step(words, flags):
        return 'roguelike_setup'
    if not (flags.get('roguelike_back') or flags.get('menu')):
        return None
    if any(label in compact for label in ('探索条目', '探索条件', '深入探索')):
        return None
    right = {normalized(w['text']) for w in words if w.get('score', 0) >= .75
             and w['box'][0] >= 950 and 240 <= w['box'][1] <= 480}
    if ({'开始', '讲述'} <= right or any(label in compact for label in ('选择分队', '初始招募', '选择招募组合', '开始讲述'))):
        return 'roguelike_setup'
    # Reward confirmations leave the entire map toolbar visible underneath.
    if '已领取所有奖励' in compact:
        return 'roguelike_rewards'
    labels = {'收藏品', '干员', '编队', '密文板', '思绪'}
    bar = {normalized(w['text']) for w in words if w.get('score', 0) >= .75 and w['box'][1] >= 600} & labels
    if len(bar) >= 2:
        if any(t in compact for t in ('收下', '直接离开', '不要了', '选择古朴奇物', '以上收藏品可供交换')):
            return 'roguelike_rewards'
        # The toolbar also survives the blurred transition before the loot appears.
        # Require visible route text, without depending on a theme's floor name.
        body = [normalized(w['text']) for w in words if w.get('score', 0) >= .75 and 100 <= w['box'][1] < 600]
        if any(len(label) >= 2 for label in body) and ('编队' in bar or bar & {'思绪', '密文板'}):
            return 'roguelike_map'
    if flags.get('menu'):
        top = {normalized(w['text']) for w in words if w.get('score', 0) >= .75 and w['box'][1] < 180}
        if {'编队', '干员'} <= top:
            return 'roguelike_map'
    return None


def classify(state, raw_words, compact, flags):
    if flags.get('battle') or state == 'in_battle':
        return None
    if material_reward(raw_words):
        return 'reward'
    if result_page(raw_words):
        return 'roguelike_battle_report'
    if special_exp_settlement(raw_words):
        return 'roguelike_special_exp'
    if theme_entry_blocked(raw_words):
        return 'roguelike_theme_blocked'
    if state in ('unknown', 'navigable_page', 'operator_select', 'formation') and _formation_hint(compact, flags):
        # A partial list can contain both 干员 and 编队. Never infer the map from it.
        return _formation_page(compact, flags)
    if state in ('home', 'quick_menu', 'stage_ready', 'formation'):
        return None
    if (page := hall(raw_words, flags)):
        return page
    if state in ('story_dialogue', 'unknown', 'navigable_page') and (phase := phantom_settlement(raw_words)):
        return 'roguelike_settlement_overview' if phase == 'narrative' else 'roguelike_settlement'
    if (archive := archive_page(raw_words, flags)):
        return archive
    if ending_confirm_page(raw_words, flags):
        return 'roguelike_ending_confirm'
    if flags.get('roguelike_pass') or flags.get('roguelike_failed') or flags.get('roguelike_score'):
        return 'roguelike_settlement'
    if state in ('unknown', 'navigable_page'):
        if (page := _exploration_page(raw_words, compact, flags)):
            return page
        if ending_skip_target(raw_words) or ending_credits_roll(raw_words, compact):
            return 'roguelike_ending_credits'
    return None
