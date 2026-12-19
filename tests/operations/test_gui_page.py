"""Offline contracts for the standalone local console. No browser or device needed."""
import re
import unittest
from html.parser import HTMLParser

from maa_agent.operations.gui_page import render_index_html


class Document(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.elements: list[tuple[str, dict[str, str | None]]] = []
        self.stack: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.elements.append((tag, dict(attrs)))
        if tag not in {'meta', 'input', 'link', 'img', 'br', 'hr', 'source', 'wbr'}:
            self.stack.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if not self.stack or self.stack.pop() != tag:
            raise ValueError(f'Unmatched closing tag {tag}')


class GuiPageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.html = render_index_html()
        self.page = Document()
        self.page.feed(self.html)
        self.page.close()

    def test_html5_document_and_controls(self) -> None:
        self.assertTrue(self.html.lower().startswith('<!doctype html>'))
        self.assertEqual(self.page.elements[0], ('html', {'lang': 'zh-CN'}))
        self.assertFalse(self.page.stack)
        self.assertRegex(self.html, r'<title>[^<]*Maa-Agent[^<]*</title>')
        ids = [attrs['id'] for _, attrs in self.page.elements if 'id' in attrs]
        self.assertEqual(len(ids), len(set(ids)))
        for ref in re.findall(r"\$\('([^']+)'\)", self.html):
            self.assertIn(ref, ids)
        for label in ('任务监控', '快捷操作', '账号看板', '通用 Agent', '刷新画面', '近似去重',
                      '完整 OCR', '日常收菜', '代理刷本', '同步账号', '搜作业', '离线养成算材料', '本窗口任务队列'):
            self.assertIn(label, self.html)

    def test_inline_resources_and_same_origin_api(self) -> None:
        for tag, attrs in self.page.elements:
            if tag == 'script':
                self.assertNotIn('src', attrs)
            if tag in {'link', 'img', 'iframe', 'source'}:
                for attr in ('href', 'src', 'srcset'):
                    self.assertNotIn(attr, attrs)
        self.assertNotRegex(self.html, r'(?i)@import|url\s*\(\s*["\']?(?:https?:)?//')
        self.assertIn("connect-src 'self'", self.html)
        self.assertIn("credentials: 'same-origin'", self.html)
        self.assertIn('data:image/png;base64,', self.html)
        self.assertNotRegex(self.html, r'(?i)fetch\s*\(\s*["\'](?:https?:)?//')

    def test_api_routes(self) -> None:
        paths = (
            '/api/meta', '/api/doctor?observe=', '/api/verify-uid?account=', '/api/accounts/', '/api/jobs',
            '/api/observe?image=1&max_width=960&deduplicate=1', '&approximate=', '&full=', '&roi=',
            '/api/runs?active=', '&managed=', '&limit=20', '/api/runs/', '/poll', '/why?limit=100',
            '/frames?limit=12', '/frame/', '/api/agent/config', '/api/agent/chat', '/api/agent/proposals/',
        )
        for path in paths:
            self.assertIn(path, self.html)
        for action in ('daily', 'fight', 'sync-account', 'home', 'copilot-search', 'plan-training',
                       'cancel', 'support-bundle'):
            self.assertIn('/api/actions/' + action, self.html)

    def test_stopping_and_approval_boundaries(self) -> None:
        for cue in ('紧急停止', '仅活跃', '仅托管', '本局后停', '本战后停', 'after_current', 'after_battle',
                    '消耗与风险确认', 'confirmation_required', 'confirmation_token', 'expires_in_seconds',
                    '--dry-run', '--confirm', '确认并执行', '待人工审批', '确认执行', '拒绝', '/approve', '/reject'):
            self.assertIn(cue, self.html)
        self.assertIn('/api/runs?active=1&managed=0&limit=20', self.html)
        self.assertIn('<dialog id="confirmation"', self.html)
        self.assertIn('proposed_actions', self.html)
        self.assertIn('tool_events', self.html)

    def test_private_data_and_safe_rendering(self) -> None:
        for cue in ('核验首页 UID', '只读观察 · 首页 UID 已自动遮罩', 'uid_hash_prefix', '保存（仅内存）'):
            self.assertIn(cue, self.html)
        self.assertIn('type="password"', self.html)
        self.assertIn('document.createElement', self.html)
        self.assertIn('.textContent', self.html)
        self.assertNotRegex(self.html, r'(?i)innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\s*\(')
        self.assertNotRegex(self.html, r'localStorage|sessionStorage|document\.cookie')
