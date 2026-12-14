import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from maa_agent.battle.formation import empty_card, tab_evidence
from maa_agent.device.recognition.prompts import defer_video_download
from maa_agent.device.state import interpret
from maa_agent.device.vision import Vision


class Pixels:
    shape = (720, 1280, 3)

    def __init__(self, active=4, cross=None):
        self.active = active
        self.cross = cross

    def __getitem__(self, position):
        y, x = position
        if 675 <= y <= 715:
            ranges = ((150, 375), (380, 640), (650, 910), (920, 1180))
            for number, (left, right) in enumerate(ranges, 1):
                if left <= x < right and number == self.active:
                    return (190, 130, 10)
        if self.cross is not None:
            cx, cy = self.cross
            if (abs(x - cx) <= 2 and abs(y - cy) <= 24) or (abs(y - cy) <= 2 and abs(x - cx) <= 24):
                return (250, 250, 250)
        return (130, 130, 130)


def word(text, x, y, width=150):
    return {'text': text, 'score': .99, 'box': [x, y, width, 35]}


class FormationEvidenceTests(unittest.TestCase):
    def test_renamed_squad_uses_selected_tab_position(self):
        result = tab_evidence(Pixels(active=4))
        self.assertEqual(result['formation_index'], 4)
        self.assertEqual(result['formation_index_source'], 'selected_tab_highlight')
        self.assertIsNone(tab_evidence(Pixels(active=None))['formation_index'])

    def test_empty_card_requires_a_cross_and_neutral_corners(self):
        self.assertTrue(empty_card(Pixels(cross=(175, 213)), 0))
        self.assertFalse(empty_card(Pixels(), 0))

    def test_count_combines_native_lv_markers_and_confirmed_empty_slots(self):
        vision = Vision.__new__(Vision)
        vision.templates = {'formation_card': 'formation_card.png'}
        number = [0]
        def recognize(kind, params, image):
            if kind == 'OCR':
                return SimpleNamespace(raw_detail={'all': [word('干员', 130, 325)]})
            present = number[0] in (0, 1, 6)
            number[0] += 1
            return SimpleNamespace(hit=present)
        vision.recognize = Mock(side_effect=recognize)
        with patch.dict('sys.modules', {'maa.pipeline': SimpleNamespace(JTemplateMatch=lambda **kw: kw, JOCR=lambda **kw: kw)}), \
             patch('maa_agent.device.vision.empty_card', return_value=True):
            evidence, names = vision.formation_evidence(Pixels())
        self.assertEqual(evidence['formation_count'], 3)
        self.assertEqual(evidence['formation_occupied_slots'], [0, 1, 6])
        self.assertEqual(len(evidence['formation_empty_slots']), 9)
        self.assertTrue(names)

    def test_unknown_slots_keep_the_rebuild_path(self):
        vision = Vision.__new__(Vision)
        vision.templates = {'formation_card': 'formation_card.png'}
        vision.recognize = Mock(return_value=SimpleNamespace(hit=False))
        with patch.dict('sys.modules', {'maa.pipeline': SimpleNamespace(JTemplateMatch=lambda **kw: kw, JOCR=lambda **kw: kw)}), \
             patch('maa_agent.device.vision.empty_card', return_value=False):
            evidence, _ = vision.formation_evidence(Pixels())
        self.assertIsNone(evidence['formation_count'])
        self.assertEqual(len(evidence['formation_unknown_slots']), 12)

    def test_video_resource_prompt_defers_only_the_left_download_choice(self):
        words = [word('视频资源需要下载，是否前往热更新界面？', 284, 287, 696),
                 word('稍后下载', 376, 469, 136), word('确定', 806, 471, 72)]
        result = interpret(words)
        self.assertEqual(result['state'], 'video_resource_prompt')
        self.assertEqual(defer_video_download(words)['box'], [376, 469, 136, 35])
        vision = Vision.__new__(Vision)
        vision.observe = Mock(return_value={**result, 'words': words})
        vision.click_match = Mock()
        self.assertTrue(vision.story_step())
        vision.click_match.assert_called_once_with(words[1])

    def test_generic_confirmation_is_kept_separate_from_video_download(self):
        words = [word('请确认操作', 284, 287), word('确定', 806, 471)]
        self.assertIsNone(defer_video_download(words))
