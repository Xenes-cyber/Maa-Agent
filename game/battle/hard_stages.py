"""Chapter-specific advice is independent of the account's actual unlocks and results."""
import re

from ..errors import InterventionRequired


def fixed_difficulty(code):
    return bool(re.fullmatch(r'H1[3-7]-[1-4]', code.strip().upper()))


def sandbox_chapter(code):
    match = re.fullmatch(r'H(15|16|17)-[1-4]', code.strip().upper())
    return match[1] if match else None


def field_notes(code):
    """Read-only hints for the agent. Never modify a strategy or infer a clear."""
    code = code.strip().upper()
    if chapter := sandbox_chapter(code):
        return [f'先核对第 {chapter} 章沙盘推演累计推演计分。若绝境关卡未解锁，可先处理已开放的 H13、H14。']
    if code == 'H13-2':
        return ['核对右下术师的法伤和唤血祭坛仇恨。实测阵容使用夜莺二技能。',
                '双炸弹打法在 30 杀引爆 [10,4] 和 [8,1]。卡在 32/36 时检查两座祭坛和引爆记录。']
    if code == 'H14-3':
        return ['检查凋亡损伤治疗和尾段轮流点灯，单轮点灯可能在 52/53 失败。',
                '纯烬艾雅法拉与多轮点灯方案仍需演习验证。借用助战须先获授权，不能录制代理。']
    return []


def check_sandbox_gate(code, observation, clicked):
    chapter = sandbox_chapter(code)
    if not chapter:
        return
    labels = [''.join(w['text'].split()).upper() for w in observation.get('words', []) if w.get('score', 0) >= .8]
    # The map can show locked and open stages together. Associate a standalone
    # prompt with a badge click, never borrow another stage's unlock text.
    visible = {c for label in labels for c in re.findall(r'(?<![A-Z0-9-])H\d+-\d+(?![A-Z0-9-])', label)}
    if (visible or not clicked) and visible != {code.strip().upper()}:
        return
    text = ''.join(labels)
    if ('沙盘推演' in text or '推演计分' in text) and any(
            term in text for term in ('未解锁', '尚未开放', '后解锁', '方可解锁', '分解锁', '计分不足', '计分未达到')):
        raise InterventionRequired(f'sandbox_score_required: {code} 需先在第 {chapter} 章沙盘推演累计推演计分，'
                                   '核对解锁条件后再进入。')
