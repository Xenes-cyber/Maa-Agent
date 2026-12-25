"""Recognize shared prompts and locate their verified controls."""
import re
import time

from ...config import startup_client
from ..labels import joined_words, matching, normalized
from . import roguelike


def update_banner(words):
    return '闪断更新' in ''.join(normalized(w['text']) for w in words
                             if w['box'][1] < 120 and w.get('score', 0) >= .8)


def login_page(words):
    """Require a dialog body or branded title. A scrolling notice cannot authorize login."""
    labels = ''.join(normalized(w['text']) for w in words if w.get('score', 0) >= .8)
    if '登录认证已失效' in labels and matching({'words': words}, ['登录认证已失效'],
                                            [180, 180, 920, 240], .85, 'contains'):
        return 'login_expired'
    if ('start' in labels and any(t in labels for t in ('明日方舟', 'arknights', '鹰角网络', 'hypergryph'))
            and matching({'words': words}, ['START'], [0, 0, 1280, 720], .85)):
        return 'login_title'
    return None


def daily_supplies_prompt(words):
    return bool(matching({'words': words}, ['今日配给'], [500, 50, 300, 150], .8))


def monthly_sign_in_title(words):
    """Return the signed calendar's month, independent of its ticking countdown."""
    if not any('签' in w.get('text', '') for w in words) or daily_supplies_prompt(words):
        return None
    titles = {normalized(w['text']) for w in joined_words(words, [0, 0, 1200, 260], .8)
              if re.fullmatch(r'(?:十[一二]?|[一二三四五六七八九]|0?[1-9]|1[0-2])月签到', normalized(w['text']))}
    if not titles:
        return None
    # Joined OCR may also contain the suffix 一月签到 of 十一月签到.
    title = max(titles, key=len)
    if any(not title.endswith(other) for other in titles):
        return None
    labels = [normalized(w['text']) for w in joined_words(words, [0, 0, 1280, 720], .8)]
    if any('月卡配给' in label for label in labels) and any('已签到' in label for label in labels):
        return title
    return None


def monthly_sign_in_prompt(words):
    return monthly_sign_in_title(words) is not None


def auto_deploy_save_prompt(words):
    return bool(matching({'words': words}, ['是否将此阵容保存为代理指挥阵容'], [876, 155, 404, 125], .8, 'contains'))


def story_skip_matches(words):
    matches = []
    for word in words:
        text = re.sub(r'\s+', '', word.get('text', ''))
        x, y, width, height = word['box']
        if word.get('score', 0) >= .7 and '跳过' in text and x + width / 2 >= 1000 and y < 110:
            offset = round(width * text.index('跳过') / max(1, len(text)))
            matches.append({**word, 'box': [x + offset, y, max(1, width - offset), height]})
    return matches


_NON_DIALOGUE_TOKENS = (
    'RHODES', 'ISLAND', 'LOADING', 'OPERATION', 'MISSION', 'RESULTS', 'FAILED', 'START',
    'HYPERGRYPH', 'ARKNIGHTS', 'IQUIT', 'UID', 'ID:', 'ID：', 'SUPPORTUNIT',
    '鹰角网络', '开始唤醒', '确认', '确定', '取消', '放弃行动', '作战完成度', '理智', '源石', '合成玉',
    '公开招募', '干员寻访', '快捷编队', '助战', '推演', '解锁', '签到', '配给',
    '下载', '热更新', '闪断更新', '数据已更新', '同步', '登录', '公告', '获得物资',
    '首次通关', '蚀刻章', '模组', '敌方情报', '代理指挥', '演习',
)
_STAGE_BANNER_RE = re.compile(
    r'(?<![A-Z0-9-])(?:H?\d{1,2}-\d{1,2}|[A-Z]{2,4}-(?:TR-|EX-|ST-|S-)?\d{1,2})(?![A-Z0-9-])'
)


def in_battle_dialogue_target(raw_words, flags=None):
    """Locate an unskippable in-battle speaker + subtitle dialogue box without LOG/Skip controls."""
    flags = flags or {}
    if any(flags.get(key) for key in ('battle', 'menu', 'home_entry', 'stars_3', 'stars_2', 'stars_0')):
        return None
    confident = [w for w in raw_words if w.get('score', 0) >= .7
                 and isinstance(w.get('text'), str) and w['text'].strip()
                 and isinstance(w.get('box'), (list, tuple)) and len(w['box']) == 4]
    if not 2 <= len(confident) <= 6:
        return None
    joined = ''.join(re.sub(r'\s+', '', str(w.get('text', '')))
                     for w in raw_words if w.get('score', 0) >= .55).upper()
    if any(token in joined for token in _NON_DIALOGUE_TOKENS) or _STAGE_BANNER_RE.search(joined):
        return None
    best = None
    for speaker in confident:
        stext = ''.join(speaker['text'].split())
        sx, sy, _, sh = speaker['box']
        if not (1 <= len(stext) <= 16 and sh <= 52):
            continue
        if not any(c.isalpha() or '\u4e00' <= c <= '\u9fff' or c in ('?', '？') for c in stext):
            continue
        bottom_band = 180 <= sx <= 760 and 430 <= sy <= 565
        avatar_band = 70 <= sx <= 520 and 40 <= sy <= 430
        if not (bottom_band or avatar_band):
            continue
        for line in confident:
            if line is speaker:
                continue
            ltext = ''.join(line['text'].split())
            lx, ly, lw, lh = line['box']
            if not (18 <= ly - sy <= 90 and abs(lx - sx) <= 220 and 120 <= lx <= 960 and lh <= 80):
                continue
            has_cjk = any('\u4e00' <= c <= '\u9fff' for c in ltext)
            has_punct = any(p in ltext for p in ('…', '...', '—', '？', '！', '?', '!'))
            if len(ltext) < 2 or not (has_cjk or has_punct):
                continue
            if re.fullmatch(r'[\d\s+\-*/.,:：]+', ltext):
                continue
            if best is None or lw > best['box'][2]:
                best = line
    return best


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


def waiting_for_dismissal(state: str, actions: list[str]) -> bool:
    """A supply overlay can reveal the signed calendar once more after its first close."""
    if state == 'monthly_sign_in' and state in actions:
        return actions.count(state) >= 2 or 'daily_supplies' not in actions[actions.index(state) + 1:]
    return state in ('daily_supplies', 'exploration_notes', 'roguelike_notes_update', 'roguelike_tutorial') and state in actions


class ModalDismissals:
    """Keep retry and login authorization scoped to one recovery sequence."""

    def __init__(self, actions: list[str]):
        self.actions = actions
        self.calendar_retry = None

    def observe(self, state):
        if state != 'monthly_sign_in':
            self.calendar_retry = None

    def target(self, observation):
        state = observation['state']
        if state not in ('login_expired', 'login_title'):
            return modal_target(observation)
        words = observation.get('words', [])
        if startup_client() != 'Bilibili' or login_page(words) != state:
            return None
        labels = ''.join(normalized(w['text']) for w in words)
        if any(t in labels for t in ('切换账号', '切换帐号', '验证码', '密码', '扫码', '选择服务器', '支付', '充值')):
            return None
        if state == 'login_expired':
            buttons = matching(observation, ['确定', '确认'], [300, 400, 680, 180], .85)
        elif self.actions[-1:] == ['login_expired']:
            buttons = matching(observation, ['START'], [0, 0, 1280, 720], .85)
        else:
            return None
        return buttons[0] if len(buttons) == 1 else None

    def waiting(self, state, target):
        if state in ('login_expired', 'login_title', 'data_sync_prompt'):
            return state in self.actions
        if not waiting_for_dismissal(state, self.actions):
            return False
        if state != 'monthly_sign_in' or not self.calendar_retry:
            return True
        title, due = self.calendar_retry
        if not target or target.get('title') != title:
            self.calendar_retry = None
            return True
        return time.monotonic() < due

    def record(self, state, target):
        self.actions.append(state)
        if state == 'monthly_sign_in':
            self.calendar_retry = (target['title'], time.monotonic() + 4) if self.actions.count(state) == 1 else None


def modal_target(observation):
    state, words = observation['state'], observation.get('words', [])
    if state in ('roguelike_notes_update', 'roguelike_tutorial'):
        return roguelike.modal(words)
    if state == 'roguelike_interview_subpage' and roguelike.interview_subpage(words):
        return {'box': [55, 37, 10, 10], 'source': 'verified_interview_subpage_back'}
    if state == 'exploration_notes' and roguelike.exploration_notes_prompt(words):
        return {'box': [633, 501, 40, 42], 'source': 'verified_blackflow_notes_layout'}
    if state == 'daily_supplies' and daily_supplies_prompt(words):
        return {'box': [1000, 1, 270, 340], 'source': 'native_daily_supplies_layout'}
    if state == 'monthly_sign_in' and (title := monthly_sign_in_title(words)):
        return {'box': [1200, 53, 30, 30], 'source': 'verified_monthly_sign_in_layout', 'title': title}
    if state == 'data_sync_prompt':
        buttons = matching(observation, ['确定', '确认'], [300, 400, 680, 180], .8)
        if len(buttons) == 1:
            return buttons[0]
        native = observation.get('matches', {}).get('offline_confirm')
        if native:
            return native
        anchor = [word for word in words if word.get('score', 0) >= .9 and
                  normalized(word['text']).replace('，', '').replace(',', '') == '数据已更新即将进行同步'
                  and 300 <= word['box'][0] < 900 and 200 <= word['box'][1] < 420]
        if len(anchor) == 1:
            return {'box': [620, 470, 40, 40], 'source': 'verified_daily_sync_layout'}
    if state == 'announcement':
        for name in ('announcement_close', 'announcement_close_alt', 'announcement_close_special'):
            if observation.get('matches', {}).get(name):
                return observation['matches'][name]
        headers = {normalized(w['text']) for w in words if w.get('score', 0) >= .9 and 70 <= w['box'][1] <= 170}
        if {'活动公告', '系统公告', '资讯速报'} <= headers:
            return {'box': [1175, 40, 58, 58], 'source': 'verified_announcement_layout'}
    return None
