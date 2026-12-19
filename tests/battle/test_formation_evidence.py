import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from maa_agent.battle import workflow
from maa_agent.battle.formation import empty_card, tab_evidence
from maa_agent.device.recognition.prompts import defer_video_download
from maa_agent.device.state import interpret
from maa_agent.device.vision import Vision


class Pixels:
    shape = (720, 1280, 3)

    def __init__(self, active=4, cross=None, ink=(250, 250, 250), background=(130, 130, 130)):
        self.active = active
        self.cross = cross
        self.ink = ink
        self.background = background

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
                return self.ink
        return self.background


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

    def test_dim_shifted_cross_requires_contrast_and_a_neutral_card(self):
        self.assertTrue(empty_card(Pixels(cross=(195, 193), ink=(175, 172, 175), background=(90, 85, 85)), 0))
        self.assertFalse(empty_card(Pixels(cross=(195, 193), ink=(175, 172, 175)), 0))
        for number, center in ((0, (188, 198)), (11, (937, 518))):
            with self.subTest(number=number):
                self.assertTrue(empty_card(Pixels(cross=center, ink=(191, 195, 193), background=(85, 81, 77)), number))
        for background in ((70, 120, 190), (185, 181, 179), (230, 230, 230)):
            with self.subTest(background=background):
                self.assertFalse(empty_card(Pixels(cross=(175, 213), ink=(191, 195, 193), background=background), 0))

    def test_occupied_artwork_with_a_bright_stripe_or_colored_border_stays_occupied(self):
        class Artwork(Pixels):
            def __getitem__(self, position):
                y, x = position
                if self.cross and abs(x - 175) > 30:
                    return (80, 45, 170)
                if not self.cross and abs(y - 213) < 5:
                    return (250, 250, 250)
                return super().__getitem__(position)

        self.assertFalse(empty_card(Artwork(), 0))
        self.assertFalse(empty_card(Artwork(cross=(175, 213)), 0))

    def test_round_white_card_emblem_has_filled_diagonals(self):
        class Emblem(Pixels):
            def __getitem__(self, position):
                y, x = position
                if (x - 175) ** 2 + (y - 213) ** 2 <= 20 ** 2:
                    return (230, 230, 230)
                return super().__getitem__(position)

        self.assertFalse(empty_card(Emblem(), 0))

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

    @patch.dict('sys.modules', {'maa.pipeline': SimpleNamespace(JTemplateMatch=dict, JOCR=dict)})
    def test_observe_never_reconciles_conflicting_counts_or_a_faint_extra_name(self):
        doc = {'opers': [{'name': '芬'}, {'name': '令'}]}
        vision = Vision.__new__(Vision)
        vision.templates = {'formation_card': 'lv'}
        vision.controller = Mock()
        vision.controller.post_screencap.return_value = Mock(done=True, succeeded=True, get=Pixels)
        for labels, extra in ((['3/12'], False), (['2/12', '3/12'], False), (['2/12'], True)):
            with self.subTest(labels=labels, extra=extra):
                bar = [word(t, 900, 50) for t in ['快捷编队', '助战干员', *labels]]
                vision.recognize = Mock(side_effect=[SimpleNamespace(raw_detail={'all': bar})] +
                                        [SimpleNamespace(hit=n < 2) for n in range(12)])
                faint = {**word('阿米娅', 425, 320), 'score': .69}
                vision.read_words = Mock(side_effect=[[word('芬', 115, 320)], [word('令', 270, 320)], [faint]])
                with patch('maa_agent.device.vision.empty_card', side_effect=lambda _, n, extra=extra: n >= 2 + extra):
                    page = vision.observe(save=False, maintain_cache=False)
                self.assertIsNone(page['formation_count'])
                self.assertFalse(workflow.formation_reusable(doc, page)['verified'])
                if extra:
                    self.assertEqual(page['formation_unknown_slots'], [2])
                    self.assertEqual(page['words'][-1]['text'], '阿米娅')
                else:
                    self.assertIn('conflict', page['formation_count_source'])

    @patch.dict('sys.modules', {'maa.pipeline': SimpleNamespace(JTemplateMatch=dict, JOCR=dict)})
    def test_level_marker_confirms_occupancy_but_a_weak_prefix_blocks_reuse(self):
        vision = Vision.__new__(Vision)
        vision.templates = {'formation_card': 'lv'}
        vision.controller = Mock()
        vision.controller.post_screencap.return_value = Mock(done=True, succeeded=True, get=Pixels)
        bar = [word(t, 900, 50) for t in ('快捷编队', '助战干员', '1/12')]
        for prefix, base in (('耀骑士', '临光'), ('麒麟R', '夜刀')):
            for score in (.69, .99):
                with self.subTest(prefix=prefix, score=score), patch('maa_agent.device.vision.empty_card', return_value=True):
                    vision.recognize = Mock(side_effect=[SimpleNamespace(raw_detail={'all': bar})] +
                                            [SimpleNamespace(hit=n == 0) for n in range(12)])
                    vision.read_words = Mock(return_value=[{**word(prefix, 111, 319, 69), 'score': score},
                                                          word(base, 182, 319, 52)])
                    page = vision.observe(save=False, maintain_cache=False)
                    self.assertEqual((page['formation_index'], page['formation_count']), (4, 1))
                    self.assertEqual(page['formation_occupied_slots'], [0])
                    self.assertFalse(workflow.formation_reusable({'opers': [{'name': base}]}, page)['verified'])
                    complete = workflow.formation_reusable({'opers': [{'name': prefix + base}]}, page)
                    self.assertEqual(complete['verified'], score == .99)

    def test_clear_names_and_empty_slots_can_resolve_a_missing_lv_template(self):
        vision = Vision.__new__(Vision)
        vision.templates = {}
        vision.read_words = Mock(return_value=[word('令', 120, 320)])
        with patch.dict('sys.modules', {'maa.pipeline': SimpleNamespace(JTemplateMatch=dict)}), \
             patch('maa_agent.device.vision.empty_card', side_effect=lambda _, n: n != 0):
            page, words = vision.formation_evidence(Pixels())
        self.assertEqual(page['formation_count'], 1)
        self.assertEqual(page['formation_empty_slots'], list(range(1, 12)))
        self.assertEqual(words[0]['formation_slot'], 0)

    def test_mixed_confidence_name_does_not_resolve_an_unmarked_slot(self):
        vision = Vision.__new__(Vision)
        vision.templates = {}
        vision.read_words = Mock(return_value=[word('克洛', 120, 320), {**word('丝', 180, 320), 'score': .69}])
        with patch.dict('sys.modules', {'maa.pipeline': SimpleNamespace(JTemplateMatch=dict)}), \
             patch('maa_agent.device.vision.empty_card', side_effect=lambda _, n: n != 0):
            page, words = vision.formation_evidence(Pixels())
        self.assertEqual(page['formation_unknown_slots'], [0])
        self.assertIn('丝', [w['text'] for w in words])

    def test_unknown_slots_keep_the_rebuild_path(self):
        vision = Vision.__new__(Vision)
        vision.templates = {'formation_card': 'formation_card.png'}
        vision.recognize = Mock(return_value=SimpleNamespace(hit=False, raw_detail={'all': []}))
        with patch.dict('sys.modules', {'maa.pipeline': SimpleNamespace(JTemplateMatch=lambda **kw: kw, JOCR=lambda **kw: kw)}), \
             patch('maa_agent.device.vision.empty_card', return_value=False):
            evidence, _ = vision.formation_evidence(Pixels())
        self.assertIsNone(evidence['formation_count'])
        self.assertEqual(len(evidence['formation_unknown_slots']), 12)

    def test_missing_level_marker_reads_only_uncertain_name_regions(self):
        vision = Vision.__new__(Vision)
        vision.templates = {'formation_card': 'formation_card.png'}
        vision.recognize = Mock(return_value=SimpleNamespace(hit=False))
        vision.read_words = Mock(side_effect=[
            [word('Mon3tr', 120, 320)], [word('＋', 275, 320)],
            [{**word('令', 430, 320), 'score': .79}], [word('快捷编队', 585, 320)]])
        image = Pixels()
        with patch.dict('sys.modules', {'maa.pipeline': SimpleNamespace(JTemplateMatch=lambda **kw: kw, JOCR=lambda **kw: kw)}), \
             patch('maa_agent.device.vision.empty_card', side_effect=lambda _, n: n >= 4):
            evidence, names = vision.formation_evidence(image)
        self.assertEqual(vision.read_words.call_count, 4)
        self.assertEqual(vision.read_words.call_args_list[0].args[0], (110, 318, 135, 40))
        self.assertTrue(all(call.kwargs['image'] is image for call in vision.read_words.call_args_list))
        self.assertEqual(evidence['formation_occupied_slots'], [0])
        self.assertEqual(evidence['formation_unknown_slots'], [1, 2, 3])
        self.assertIsNone(evidence['formation_count'])
        self.assertEqual(names[0]['source'], 'formation_unknown_slot_ocr')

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
