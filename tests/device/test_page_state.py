import json
import os
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from maa_agent.battle import copilot, workflow
from maa_agent.battle.copilot import copilot_request
from maa_agent.device.recognition.prompts import modal_target
from maa_agent.device.recognition.roguelike import possible_formation
from maa_agent.device.state import interpret, stage_matches, verdict
from maa_agent.device.vision import Vision, stage_header_evidence
from maa_agent.errors import InterventionRequired
from maa_agent.execution import runner
from maa_agent.execution.runner import run_folder


def word(text,x=900,y=100,w=100,score=.99):
    return {'text':text,'box':[x,y,w,25],'score':score}


class StateTests(unittest.TestCase):
    @patch.dict('sys.modules', {'maa.pipeline': SimpleNamespace(JOCR=dict)})
    @patch.dict(os.environ, MAA_AGENT_VERIFIED_UID_ROI='930,38,48,50')
    def test_home_observation_protects_both_uid_regions_and_keeps_original_frame(self):
        class Frame:
            shape = (720, 1280, 3)

            def __init__(self):
                self.masked = set()

            def copy(self):
                return Frame()

            def __setitem__(self, region, value):
                y, x = region
                self.masked.add((x.start, y.start, x.stop, y.stop, value))

        vision = Vision.__new__(Vision)
        vision.templates = {}
        vision.settings = SimpleNamespace(data=Path('.'))
        vision.controller = Mock()
        frame = Frame()
        vision.controller.post_screencap.return_value = Mock(done=True, succeeded=True, get=lambda: frame)
        home = [word(t) for t in ('公开招募', '干员寻访', '仓库')]
        digits = [word('12345678', 60, 620), word('87654321', 880, 45, 60)]
        vision.recognize = Mock(return_value=SimpleNamespace(raw_detail={'all': home + digits + [word('42', 1100, 30)]}))
        vision.currency_retry_missing = True
        vision.read_words = Mock(side_effect=lambda roi, **kw: digits[1:] if roi[0] == 876 else [])
        with patch('maa_agent.device.vision.save_public_observation') as save:
            for persist, detail in ((False, 'state'), (False, 'full'), (True, 'full')):
                with self.subTest(persist=persist, detail=detail):
                    page = vision.observe(persist, detail=detail, evidence_dir=Path('.'), maintain_cache=False)
                    self.assertEqual(page['state'], 'home')
                    self.assertNotRegex(json.dumps(page), '12345678|87654321')
                    if detail == 'full':
                        self.assertIsNone(page['currencies']['orundum'])
                        self.assertFalse(page['currency_observations']['orundum']['has_numeric_hint'])
                        self.assertEqual(page['currencies']['originite'], 42)
            image, saved = save.call_args.args[:2]
            expected_masks = {(20, 610, 300, 662, 0), (46, 414, 260, 450, 0),
                              (930, 38, 978, 88, 0), (880, 45, 940, 70, 0)}
            self.assertEqual(image.masked, expected_masks)
            self.assertEqual(saved, page)
            self.assertIs(vision.last_image, frame)
            self.assertFalse(frame.masked)
            bound = vision.home(evidence_dir=Path('.'), mask_uid_roi=(1080, 8, 100, 72))
            self.assertIsNone(bound['currencies']['originite'])
            self.assertIsNone(save.call_args.args[1]['currencies']['originite'])
            vision.recognize.return_value.raw_detail['all'] = [word('行动结束'), *digits]
            self.assertEqual(vision.observe(evidence_dir=Path('.'))['words'][1:], digits)
            self.assertIs(save.call_args.args[0], frame)
            # Home overlays and degraded home OCR must still mask UID regions and extended UID boxes.
            for degraded in (
                [word('首页', 30, 120), word('编队', 180, 120), word('干员', 330, 120), word('收起', 450, 120), *digits],
                [word('公开招募', 952, 479), *digits],
                [*digits],
            ):
                vision.recognize.return_value.raw_detail['all'] = degraded
                observed = vision.observe(True, detail='full', evidence_dir=Path('.'), maintain_cache=False)
                self.assertIn(observed['state'], ('quick_menu', 'unknown'))
                self.assertNotRegex(json.dumps(observed), '12345678|87654321')
                self.assertEqual(save.call_args.args[0].masked, expected_masks)
                self.assertFalse(frame.masked)
            # Reversed split OCR, 4-token ROI-straddling splits and extended boxes must all be redacted and masked.
            vision.recognize.return_value.raw_detail['all'] = [
                word('5678', 122, 620, 50), word('ID:1234', 30, 620, 90),
                word('ID:98765432', 278, 620, 160),
            ]
            observed = vision.observe(True, detail='full', evidence_dir=Path('.'), maintain_cache=False)
            self.assertEqual(observed['state'], 'unknown')
            self.assertNotRegex(json.dumps(observed), '1234|5678|98765432')
            self.assertIn((278, 620, 438, 645, 0), save.call_args.args[0].masked)
            self.assertFalse(frame.masked)

            # Distant unrelated words must not split ROI-straddling UID tokens into separate lines.
            distant = word('提示', 900, 605, 80)
            vision.recognize.return_value.raw_detail['all'] = [
                distant,
                {'text': '5678', 'box': [301, 620, 50, 26], 'score': .99},
                {'text': '1234', 'box': [254, 620, 44, 22], 'score': .99},
            ]
            observed = vision.observe(True, detail='full', evidence_dir=Path('.'), maintain_cache=False)
            self.assertEqual(observed['state'], 'unknown')
            self.assertEqual([w['text'] for w in observed['words']], ['提示', '****', '****'])
            self.assertIn((301, 620, 351, 646, 0), save.call_args.args[0].masked)

            vision.recognize.return_value.raw_detail['all'] = [
                distant,
                word('ID:', 260, 620, 35), word('12', 305, 620, 24),
                word('34', 332, 620, 24), word('5678', 360, 620, 48),
            ]
            observed = vision.observe(True, detail='full', evidence_dir=Path('.'), maintain_cache=False)
            self.assertEqual(observed['state'], 'unknown')
            self.assertEqual(observed['recognized_text'], '提示\nID:****\n****\n****\n****')
            self.assertEqual([w['text'] for w in observed['words']], ['提示', 'ID:****', '****', '****', '****'])
            for box in ((305, 620, 329, 645, 0), (332, 620, 356, 645, 0), (360, 620, 408, 645, 0)):
                self.assertIn(box, save.call_args.args[0].masked)

            # Nearby multi-row words (including an interleaved lower word) must not break UID detection.
            vision.recognize.return_value.raw_detail['all'] = [
                {'text': '5678', 'box': [301, 620, 50, 26], 'score': .99},
                {'text': '1234', 'box': [254, 620, 44, 22], 'score': .99},
                {'text': '提示', 'box': [360, 632, 80, 22], 'score': .99},
                {'text': '其他', 'box': [300, 646, 44, 22], 'score': .99},
            ]
            observed = vision.observe(True, detail='full', evidence_dir=Path('.'), maintain_cache=False)
            self.assertEqual(observed['state'], 'unknown')
            self.assertEqual([w['text'] for w in observed['words']], ['****', '****', '提示', '其他'])
            self.assertIn((301, 620, 351, 646, 0), save.call_args.args[0].masked)

            vision.recognize.return_value.raw_detail['all'] = [
                {'text': '1234', 'box': [254, 620, 44, 22], 'score': .99},
                {'text': '5678', 'box': [316, 620, 50, 22], 'score': .99},
                {'text': '下', 'box': [300, 635, 14, 22], 'score': .99},
            ]
            observed = vision.observe(True, detail='full', evidence_dir=Path('.'), maintain_cache=False)
            self.assertEqual(observed['state'], 'unknown')
            self.assertEqual([w['text'] for w in observed['words']], ['****', '****', '下'])
            self.assertIn((316, 620, 366, 642, 0), save.call_args.args[0].masked)

            # Same-line padded overlaps, vertical jitter and 3-token standalone-hyphen splits must all be masked.
            for split_words, expected_box in (
                ([{'text': '12345', 'box': [250, 620, 55, 22], 'score': .99},
                  {'text': '6', 'box': [301, 620, 10, 22], 'score': .99}], (301, 620, 311, 642, 0)),
                ([{'text': '1234', 'box': [254, 620, 44, 22], 'score': .99},
                  {'text': '5678', 'box': [301, 632, 50, 26], 'score': .99}], (301, 632, 351, 658, 0)),
                ([{'text': '2026-12-16-78', 'box': [254, 620, 140, 22], 'score': .99}], (254, 620, 394, 642, 0)),
                ([{'text': '2026-12-16', 'box': [190, 620, 108, 22], 'score': .99},
                  {'text': '-78', 'box': [301, 620, 40, 22], 'score': .99}], (301, 620, 341, 642, 0)),
                ([{'text': '2026-12-16', 'box': [190, 620, 108, 22], 'score': .99},
                  {'text': '-', 'box': [301, 620, 10, 22], 'score': .99},
                  {'text': '78', 'box': [312, 620, 29, 22], 'score': .99}], (312, 620, 341, 642, 0)),
            ):
                vision.recognize.return_value.raw_detail['all'] = split_words
                observed = vision.observe(True, detail='full', evidence_dir=Path('.'), maintain_cache=False)
                self.assertEqual(observed['state'], 'unknown')
                self.assertEqual([w['text'] for w in observed['words']], ['****'] * len(split_words))
                self.assertIn(expected_box, save.call_args.args[0].masked)

            # Modal prompts with dates and buttons on other lines must stay intact and unmasked.
            vision.recognize.return_value.raw_detail['all'] = [
                word('数据已更新，请同步 2026-12-16', 420, 300, 320),
                word('确认', 600, 480, 80),
                word('ID:12345678', 30, 620, 180),
            ]
            observed = vision.observe(True, detail='full', evidence_dir=Path('.'), maintain_cache=False)
            self.assertEqual(observed['state'], 'data_sync_prompt')
            self.assertNotIn('12345678', json.dumps(observed))
            self.assertEqual(observed['words'][0]['text'], '数据已更新，请同步 2026-12-16')
            self.assertNotIn((420, 300, 740, 325, 0), save.call_args.args[0].masked)
            target = modal_target(observed)
            self.assertIsNotNone(target)
            self.assertEqual(target['text'], '确认')

    def test_home_confirms_only_the_specific_base_exit_prompt(self):
        vision = Vision.__new__(Vision)
        vision.observe = Mock(side_effect=[{'state':'unknown','recognized_text':'是否确认离开罗德岛基建？'},
                                           {'state':'home'}])
        vision.controller = Mock()
        vision.controller.post_click.return_value = Mock(done=True,succeeded=True)
        with patch('maa_agent.device.vision.time.sleep'):
            self.assertEqual(vision.home()['state'], 'home')
        vision.controller.post_click.assert_called_once_with(843,495)

    def test_default_home_can_corroborate_unreadable_headhunt_with_depot_and_management(self):
        words = [word('公开招募', 952, 479), word('干员', 950, 313),
                 word('角色管理', 956, 367), word('编队', 728, 315),
                 word('基建', 940, 554), word('仓库', 1144, 574)]
        self.assertEqual(interpret(words)['state'], 'home')
        self.assertEqual(interpret(words[:-1])['state'], 'unknown')
        self.assertEqual(interpret([w for w in words if w['text'] != '角色管理'])['state'], 'unknown')

    def test_themed_home_uses_multiple_cards_when_depot_ocr_is_missing(self):
        words = [word('公开招募', 990, 480), word('干员寻访', 1140, 500),
                 word('编队', 720, 380), word('干员角色管理', 945, 385), word('基建', 945, 620)]
        self.assertEqual(interpret(words)['state'], 'home')
        self.assertEqual(interpret(words[:-1])['state'], 'home')
        self.assertEqual(interpret(words[:3])['state'], 'unknown')
        shifted = [{**w, 'box': [100, 100, 100, 25]} for w in words]
        self.assertEqual(interpret(shifted)['state'], 'unknown')
        weak = [{**w, 'score': .6} if w['text'] == '公开招募' else w for w in words]
        self.assertEqual(interpret(weak)['state'], 'unknown')
        self.assertEqual(interpret(words, {'battle': True})['state'], 'in_battle')

    def test_quick_menu_without_collapse_label_takes_priority_over_map_hints(self):
        bar = [word('首页', 30, 120), word('编队', 180, 120), word('干员', 330, 120)]
        for flags in ({'menu': True}, {'roguelike_back': True}, {'menu': True, 'roguelike_score': True}):
            with self.subTest(flags=flags):
                self.assertEqual(interpret(bar, flags)['state'], 'quick_menu')
        self.assertEqual(interpret([word('首页'), word('终端'), word('采购中心')])['state'], 'quick_menu')
        self.assertEqual(interpret(bar[:2], {'menu': True})['state'], 'navigable_page')
        self.assertEqual(interpret(bar[1:], {'menu': True})['state'], 'roguelike_map')
        home = [word(label) for label in ('公开招募', '干员寻访', '仓库')]
        self.assertEqual(interpret(bar + home)['state'], 'home')
        self.assertEqual(interpret(bar + home + [word('收起')])['state'], 'quick_menu')
        for labels in (('首页', '编队', '干员', '收起'), ('等级', '稀有度', '信赖值')):
            self.assertNotIn(interpret([word(t, y=260) for t in labels])['state'], ('quick_menu', 'operator_select'))

    def test_top_bar_never_hides_roguelike_formation_controls(self):
        bar = [word(t) for t in ('首页', '编队', '干员', '收起', '等级', '稀有度', '信赖值')]
        for state, controls in [('roguelike_operator_list', ('formation_confirm', 'formation_clear')),
                                ('roguelike_formation', ('quick_formation', 'start_action'))]:
            flags = {'roguelike_' + key: True for key in controls}
            for complete in (False, True):
                with self.subTest(state=state, complete=complete):
                    flags['roguelike_return'] = complete
                    frame = interpret(bar, flags)
                    self.assertNotEqual(frame['state'], 'quick_menu')
                    self.assertTrue(possible_formation({**frame, 'matches': flags}))
                    if complete:
                        self.assertEqual(frame['state'], state)

    def test_operator_sort_bar_preserves_explicit_roguelike_and_other_pages(self):
        labels = [word(t) for t in ('等级', '稀有度', '信赖值')]
        self.assertEqual(interpret(labels, {'menu': True})['state'], 'operator_select')
        self.assertEqual(interpret(labels + [word('编队'), word('干员')], {'menu': True})['state'], 'operator_select')
        self.assertEqual(interpret(labels[:-1], {'menu': True})['state'], 'navigable_page')
        self.assertEqual(interpret(labels, {'battle': True})['state'], 'in_battle')
        self.assertEqual(interpret(labels + [word('快捷编队'), word('助战干员')])['state'], 'formation')
        self.assertEqual(interpret(labels + [word(t) for t in ('公开招募', '干员寻访', '仓库')])['state'], 'home')
        flags = {'roguelike_return': True, 'roguelike_formation_confirm': True, 'roguelike_formation_clear': True}
        self.assertEqual(interpret(labels, flags)['state'], 'roguelike_operator_list')

    def test_adverse_stage_markers_keep_switch_direction_and_exclude_story_titles(self):
        ready = [word('地图', 1000, 400), word('开始行动', 1100, 650)]
        for marker in (word('磨难险地', y=230), word('磨难环境'), word('磨难'), word('磨难OPERATIONH10-1')):
            with self.subTest(marker=marker):
                self.assertEqual(interpret(ready + [marker])['difficulty'], 'adverse')
        for title in ('10-1', '历经磨难', '磨难之路', '该关卡开启磨难环境后可获得额外奖励'):
            with self.subTest(title=title):
                self.assertIsNone(interpret(ready + [word(title)])['difficulty'])
        for label in ('磨难', '磨难险地', '磨难环境', '该关卡开启磨难环境后可获得额外奖励'):
            self.assertIsNone(interpret(ready + [word(label, y=350)])['difficulty'])
        self.assertIsNone(interpret(ready + [word('磨难'), word('标准环境')])['difficulty'])
        self.assertEqual(interpret(ready + [word('磨难环境'), word('险地作战')])['difficulty'], 'standard')
        self.assertEqual(interpret(ready + [word('标准作战')])['difficulty'], 'adverse')
        self.assertIsNone(interpret([word('磨难环境')])['difficulty'])

    def test_chinese_mission_failure(self):
        result = interpret([word('任务失败')])
        self.assertEqual(result['state'], 'failure')
        self.assertEqual(verdict(result), 'failed')

    def test_header_normalization_preserves_source(self):
        words = [word('ZX—|')]
        evidence = stage_header_evidence(words, [])
        self.assertEqual(evidence[0]['text'], 'ZX-1')
        self.assertEqual(evidence[0]['source_text'], 'ZX—|')
        self.assertEqual(words[0]['text'], 'ZX—|')

    @patch.dict('sys.modules', {'maa.pipeline': SimpleNamespace(JOCR=dict)})
    def header_page(self, full, regional, maps):
        vision = Vision.__new__(Vision)
        vision.templates, vision._stage_metadata = {}, maps
        vision.controller = Mock()
        vision.controller.post_screencap.return_value = Mock(done=True, succeeded=True,
                                                          get=lambda: SimpleNamespace(shape=(720, 1280, 3)))
        ready = [word('地图', 1000, 300), word('开始行动 -6', 1090, 630, 170), word('87/135', 1000, 20, 160)]
        vision.recognize = Mock(side_effect=[SimpleNamespace(raw_detail={'all': words})
                                             for words in (ready + full, regional)])
        return vision.observe(save=False, maintain_cache=False)

    def test_regional_difficulty_precedes_header_normalization_and_conflicts_stop_both_modes(self):
        maps = [{'code': '10-1', 'stageId': key} for key in ('main_10-01', 'tough_10-01')]
        adverse = [word('磨难OPERATION10-1', 800, 75, 235)]
        page = self.header_page([], adverse, maps)
        self.assertEqual(page['difficulty'], 'adverse')
        self.assertTrue(stage_matches('10-1', page['stage_text']))
        self.assertEqual(copilot.stage_ids(None, '10-1', observation=page, maps=maps), {'tough_10-01'})
        workflow.verify_stage(page, '10-1', 'adverse')
        with self.assertRaisesRegex(ValueError, 'difficulty_mismatch'):
            workflow.verify_stage(page, '10-1', 'standard')
        for full, regional in (([word('险地作战')], adverse), (adverse, [word('标准环境')])):
            conflict = self.header_page(full, regional, maps)
            self.assertEqual(conflict['difficulty'], 'conflict')
            for mode in ('standard', 'adverse'):
                with self.assertRaisesRegex(ValueError, 'difficulty_not_verified'):
                    workflow.verify_stage(conflict, '10-1', mode)
                with self.assertRaisesRegex(ValueError, 'difficulty_not_verified'):
                    copilot.stage_ids(None, '10-1', observation=conflict, difficulty=mode, maps=maps)

    def test_regional_event_title_remains_available_for_same_code_disambiguation(self):
        maps = [{'code': 'DS-1', 'name': '小仙女', 'stageId': 'act56side_01'},
                {'code': 'DS-1', 'name': '午间休息！', 'stageId': 'act1dp_s01'}]
        page = self.header_page([word('DS-1')], [word('午间休息！', y=120)], maps)
        self.assertEqual(copilot.stage_ids(None, 'DS-1', observation=page, maps=maps), {'act1dp_s01'})
        with self.assertRaisesRegex(ValueError, 'visible title'):
            copilot.stage_ids(None, 'DS-1', activity='act56side', observation=page, maps=maps)

    def test_metadata_resolves_stylized_code_without_activity_constants(self):
        metadata = [{'code':'AB-10','name':'Example title'}]
        words = [word('AB-亻O', score=.78), word('Example title',y=120)]
        result = stage_header_evidence(words, metadata)
        self.assertEqual([w['text'] for w in result], ['AB-10'])
        self.assertEqual(result[0]['source'], 'stage_title_metadata')

    def test_chinese_header_alone_resolves_one_code_across_difficulties(self):
        title = word('急雨行动-3', score=.8)
        metadata = [{'code': 'H9-6', 'name': title['text'], 'stageId': mode} for mode in ('main', 'tough')]
        self.assertEqual(stage_header_evidence([title], metadata), [
            {**title, 'text': 'H9-6', 'source_text': '急雨行动-3', 'source': 'stage_title_metadata'}])
        self.assertEqual(stage_header_evidence([title], metadata + [{'code': 'H9-5', 'name': title['text']}]), [])

    def test_same_code_and_title_require_one_stage_family_without_direct_ocr(self):
        title = word('同名关卡')
        base = {'name': title['text'], 'code': 'DS-1', 'stageId': 'main_act1_01', 'levelId': 'level_a'}
        for stage, level, unique in (('tough_act1_01#f#', 'level_b', True), ('easy_act1_01', None, True),
                                     ('alternate', 'level_a', True), ('act2_01', 'level_b', False),
                                     ('act2_01', None, False)):
            with self.subTest(stage=stage, level=level):
                rows = [base, {**base, 'stageId': stage, 'levelId': level}]
                self.assertEqual(bool(stage_header_evidence([title], rows)), unique)

    def test_title_fallback_requires_clear_header_and_respects_visible_codes(self):
        title = word('急雨行动-3')
        metadata = [{'code': 'H9-6', 'name': name} for name in ('急雨行动-3', '雨', 'Rain')]
        for words in ([word('雨')], [word('Rain')], [word('急雨行动-3', score=.79)],
                      [word('急雨行动-3', x=350)], [word('急雨行动-3', y=230)],
                      [word('H10-?'), title], [word('磨ERATIONH10-1'), title], [word('磨ERATION H10 - 1'), title]):
            with self.subTest(words=words):
                self.assertEqual(stage_header_evidence(words, metadata), [])
        self.assertEqual(stage_header_evidence([word('H10-1'), title], metadata), [])

    def test_direct_header_codes_block_contradictory_titles_and_regional_reads(self):
        title = word('急雨行动')
        metadata = [{'name': title['text'], 'code': 'H10-2'}]
        for text in ('磨难H10-1', '磨ERATIONH10-1', 'OPERATIONH10-1', '磨难H10-1／H10-2', 'H10-1 H10-2'):
            with self.subTest(text=text):
                self.assertEqual(stage_header_evidence([word(text), title], metadata), [])
        self.assertEqual(stage_header_evidence([word('磨难H10-1')], [])[0]['text'], 'H10-1')
        vision = Vision.__new__(Vision)
        vision.templates = {}
        vision._stage_metadata = metadata
        vision.controller = Mock()
        vision.controller.post_screencap.return_value = Mock(done=True, succeeded=True, get=lambda: SimpleNamespace(shape=(720, 1280)))
        words = [word('磨难H10-1'), word('地图'), word('开始行动', 1100, 650), word('100/120', y=20), word('-18', 1160, 660)]
        vision.recognize = Mock(side_effect=[SimpleNamespace(raw_detail={'all': batch}) for batch in (words, [title])])
        with patch.dict('sys.modules', {'maa.pipeline': SimpleNamespace(JOCR=dict)}):
            page = vision.observe(save=False, maintain_cache=False)
        self.assertEqual(page['state'], 'stage_ready')
        for code in ('H10-1', 'H10-2'):
            self.assertFalse(stage_matches(code, page['stage_text']))

    def test_metadata_rejects_ambiguity_conflicts_and_map_text(self):
        metadata = [{'code':'AB-1','name':'Same title'}]
        words = [word('AB-?'), word('Same title',y=120)]
        for extra in ([{'code':'AB-2','name':'Same title'}], []):
            candidate_words = words if extra else words + [word('AB-2')]
            self.assertEqual(stage_header_evidence(candidate_words,metadata+extra), [])
        self.assertEqual(stage_header_evidence([word('AB-?',x=100,y=300),word('Same title',x=100,y=340)],metadata), [])
        self.assertEqual(stage_header_evidence([word('AB-?',score=.74),word('Same title')],metadata), [])
        self.assertEqual(stage_header_evidence([word('AB-?'),word('Same title',score=.79)],metadata), [])
        self.assertEqual(stage_header_evidence([word('CD-?'),word('Same title')],metadata), [])

    def test_partial_success_is_not_full_clear(self):
        observation = interpret([word('作战简报'),word('已歼灭398',900,400),word('已攻入敌方数2',900,350),word('剩余防御点数8',900,300)])
        self.assertEqual(verdict(observation),'partial_clear')

    def test_report_with_separate_number_boxes(self):
        observation = interpret([word('作战简报'),word('已歼灭',900,400),word('400',1150,400),
                                 word('已攻入敌方数',900,350,w=160),word('0',1150,350)])
        self.assertEqual(verdict(observation),'full_clear')

    def test_battle_400_is_not_settlement(self):
        observation = interpret([word('400/400',550,20)], {'battle':True})
        self.assertEqual(observation['state'],'in_battle')
        self.assertEqual(verdict(observation),'unknown')

    def test_first_clear_medal_and_module_overlays_take_priority_over_results(self):
        for label in ('获得蚀刻章', '蚀刻章', '模组任务完成', '模组 解锁'):
            title = word(label, 500, 185, 280)
            with self.subTest(label=label):
                self.assertEqual(interpret([title])['state'], 'reward')
                self.assertEqual(interpret([title], {'menu': True})['state'], 'reward')
                result = interpret([word('行动结束'), title], {'stars_3': True})
                self.assertEqual((result['state'], result['stars']), ('reward', 3))
                self.assertEqual(verdict(result), 'unknown')
                self.assertEqual(interpret([title], {'battle': True})['state'], 'in_battle')

    def test_medal_and_module_labels_keep_normal_pages_and_prompt_priority(self):
        pages = {
            'home': [word(t) for t in ('公开招募', '干员寻访', '仓库')],
            'stage_ready': [word('敌方情报'), word('开始行动', 1050, 650)],
            'operator_select': [word(t) for t in ('等级', '稀有度', '信赖值')],
            'formation': [word('快捷编队'), word('助战干员')],
            'failure': [word('行动失败')],
            'auto_deploy_save_prompt': [word('是否将此阵容保存为代理指挥阵容？', 904, 190, 345)],
        }
        for state, words in pages.items():
            for label in ('蚀刻章', '模组任务', '模组解锁'):
                with self.subTest(state=state, label=label):
                    self.assertEqual(interpret([*words, word(label, 520, 200)])['state'], state)
        for label in (word('获得蚀刻章', 30, 220), word('模组任务', 1080, 200),
                      word('模组解锁', 540, 580), word('蚀刻章', 540, 200, score=.7)):
            with self.subTest(label=label):
                self.assertEqual(interpret([word('行动结束'), label])['state'], 'settlement')

    def test_normal_stage_requires_unambiguous_settlement_stars(self):
        self.assertEqual(verdict(interpret([],{'stars_3':True}),44),'full_clear')
        self.assertEqual(verdict(interpret([],{'stars_2':True}),44),'partial_clear')
        self.assertEqual(verdict(interpret([],{'stars_3':True,'stars_2':True}),44),'unknown')

    def test_stage_codes_require_both_boundaries_even_in_merged_titles(self):
        for expected, text in [('S-8', 'DS-8'), ('S-8', 'OPERATIONDS-8'), ('T8-3', 'PEFTONJT8-3'),
                               ('DS-8', 'XDS-8'), ('DS-8', 'DS-8A'), ('DS-8', 'DS-80'),
                               ('D-1', 'PR-D-1'), ('1-7', '11-7'), ('8-3', 'JT8-3')]:
            with self.subTest(expected=expected, text=text):
                self.assertFalse(stage_matches(expected, [text]))

    def test_stage_titles_preserve_ocr_headings_and_exact_names(self):
        for expected, text in [('DS-8', 'operation DS - 8'), ('JT8-3', 'PEFTONJT8-3'),
                               ('DS-TR-1', '【DS-TR-1】'), ('17-3', '关卡17-3标准'),
                               ('灰石剧场', '灰石 剧场')]:
            with self.subTest(expected=expected, text=text):
                self.assertTrue(stage_matches(expected, [text]))
        self.assertFalse(stage_matches('剧场', ['灰石剧场']))

    def test_hard_stage_codes_accept_joined_heading_fragments_with_both_boundaries(self):
        for number, heading in enumerate(('ERATION', 'PRATION', 'PERATION', 'ORATION', 'RATION'), 1):
            code = f'H10-{number}'
            with self.subTest(heading=heading):
                self.assertTrue(stage_matches(code, [f'磨{heading}{code}']))
        for text in ('AH10-1', '1H10-1', '-H10-1', '1ERATIONH10-1', '磨ERATIONH10-10', '磨PRATIONH10-1A'):
            with self.subTest(text=text):
                self.assertFalse(stage_matches('H10-1', [text]))
        for text in ('SECTION10-1', 'CAUTION10-1', 'ACTION10-1'):
            with self.subTest(text=text):
                self.assertFalse(stage_matches('10-1', [text]))
        self.assertTrue(stage_matches('H10-1', ['OPERATIONH10-1']))
        for expected in ('H10-1', 'H10-2'):
            self.assertFalse(stage_matches(expected, ['磨难H10-1', 'H10-2']))

    def test_stage_navigation_accepts_merged_operation_title(self):
        vision = Vision.__new__(Vision)
        vision.observe = Mock(return_value={'state':'stage_ready','stage_text':['PEFTONJT8-3']})
        vision.controller = Mock()
        self.assertTrue(vision.open_stage('JT8-3')['stage_verified'])
        vision.controller.post_click.assert_not_called()
        with self.assertRaisesRegex(ValueError,'different_stage'):
            vision.open_stage('JT8-30')

    def test_hard_stage_first_clear_identifies_drawer_but_cannot_replace_a_button(self):
        title = word('OPERATION H13-2')
        first = word('首次通关', 954, 410)
        start = word('开始行动', 1100, 628)
        practice = word('演习', 920, 630)
        words = [title, first, practice, start]
        page = {**interpret(words), 'words': words}
        self.assertEqual(page['state'], 'stage_ready')
        self.assertIsNone(page['difficulty'])
        self.assertEqual(workflow.verify_stage_button(page, 'H13-2', 'adverse'), practice['box'])
        self.assertEqual(workflow.verify_stage_button(page, 'H13-2', 'standard', '开始行动'), start['box'])
        with self.assertRaisesRegex(InterventionRequired, 'stage_not_verified'):
            workflow.verify_stage_button(page, 'H13-3', 'adverse')
        with self.assertRaisesRegex(InterventionRequired, 'difficulty_not_verified'):
            workflow.verify_stage_button({**page, 'difficulty': 'conflict'}, 'H13-2', 'adverse')
        for invalid in ([title, first], [first, start], [word('13-2'), first, start],
                        [word('H13-1'), *words], [title, word('首次通关奖励'), start]):
            self.assertNotEqual(interpret(invalid)['state'], 'stage_ready')

    @patch('maa_agent.device.vision.time.sleep')
    def test_sandbox_locks_stop_badge_retries_but_unlocked_h_stages_remain_accessible(self, sleep):
        for chapter in (15, 16, 17):
            for number in range(1, 5):
                code = f'H{chapter}-{number}'
                vision = Vision.__new__(Vision)
                vision.click_match = Mock()
                badge = {'state': 'navigable_page', 'words': [word(code)]}
                gate = {'state': 'unknown', 'words': [word('沙盘推演'), word('累计推演计分达到要求后解锁')]}
                vision.observe = Mock(side_effect=[badge, gate])
                with self.assertRaisesRegex(InterventionRequired, f'sandbox_score_required: {code}'):
                    vision.open_stage(code)
                vision.click_match.assert_called_once()
                vision.observe = Mock(return_value={'state': 'stage_ready', 'stage_text': [code],
                                                    'words': [word(code), word('沙盘推演'), word('已解锁')]})
                self.assertTrue(vision.open_stage(code)['stage_verified'])
        vision.observe = Mock(side_effect=[{'state': 'navigable_page', 'words': [word('H15-1'), word('H15-2'),
                                                                              word('沙盘推演未解锁')]},
                                           {'state': 'stage_ready', 'stage_text': ['H15-1']}])
        self.assertTrue(vision.open_stage('H15-1')['stage_verified'])

    def test_stage_navigation_reverses_at_map_edge(self):
        vision = Vision.__new__(Vision)
        end = {'state':'navigable_page','words':[word('END8-1')],'screenshot':'edge.png'}
        target = {'state':'navigable_page','words':[word('H8-1')],'screenshot':'target.png'}
        vision.observe = Mock(side_effect=[end,end,end,target,{'state':'stage_ready','stage_text':['H8-1']}])
        vision.controller = Mock()
        vision.controller.post_swipe.return_value = Mock(done=True,succeeded=True)
        vision.controller.post_click.return_value = Mock(done=True,succeeded=True)
        with patch('maa_agent.device.vision.time.sleep'):
            self.assertTrue(vision.open_stage('H8-1')['stage_verified'])
        self.assertEqual(vision.controller.post_swipe.call_args_list[-1].args,(300,360,1050,360,500))

    def test_truncated_hard_badge_still_requires_full_title(self):
        for title, succeeds in [('H8-1',True),('H8-2',False)]:
            vision = Vision.__new__(Vision)
            vision.observe = Mock(side_effect=[{'state':'navigable_page','words':[word('H8-')]},
                                              {'state':'stage_ready','stage_text':[title]}])
            vision.controller = Mock()
            vision.controller.post_click.return_value = Mock(done=True,succeeded=True)
            with patch('maa_agent.device.vision.time.sleep'):
                if succeeds:
                    self.assertTrue(vision.open_stage('H8-1')['stage_verified'])
                else:
                    with self.assertRaisesRegex(ValueError,'different_stage'):
                        vision.open_stage('H8-1')

    def test_missing_or_low_confidence_results_are_unknown(self):
        for words in [[],[word('行动结束')],[word('作战简报'),word('已歼灭400'),word('已攻入敌方数0',score=.2)]]:
            self.assertEqual(verdict(interpret(words)),'unknown')

    def test_map_labels_not_used_as_current_stage(self):
        observation = interpret([word('JT8-2',200,300),word('灰石剧场',900,100),word('开始行动',1100,650),word('地图',1100,400)])
        self.assertEqual(observation['state'],'stage_ready')
        self.assertNotIn('JT8-2',observation['stage_text'])

    def test_support_and_potions_disabled(self):
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp)/'copilot.json'
            file.write_text(json.dumps({'stage_name':'camp_r_34','actions':[{'type':'SkillDaemon'}]}),encoding='utf-8')
            task,stage = copilot_request(file)
            self.assertEqual(stage,'camp_r_34')
            self.assertEqual(task['tasks'][0]['params']['support_unit_usage'],0)
            self.assertFalse(task['tasks'][0]['params']['use_sanity_potion'])
            file.write_text(json.dumps({'stage_name':'x','actions':[{'type':'Command'}]}),encoding='utf-8')
            with self.assertRaises(ValueError):
                copilot_request(file)

    def test_run_id_cannot_escape_directory(self):
        with self.assertRaises(ValueError):
            run_folder('../escape')

    def test_home_refuses_active_battle_without_clicking(self):
        vision = Vision.__new__(Vision)
        vision.observe = Mock(return_value={'state':'in_battle'})
        vision.controller = Mock()
        with self.assertRaisesRegex(ValueError, 'battle_active'):
            vision.home()
        vision.controller.post_click.assert_not_called()

    def test_worker_keeps_unknown_when_executor_finishes_during_battle(self):
        self.worker_case('灰石剧场', 'in_battle', 'unknown', True)

    def test_wrong_stage_never_starts_executor(self):
        self.worker_case('错误关卡', 'in_battle', 'unknown', False)

    def test_worker_waits_through_black_transition_before_verifying(self):
        self.worker_case('灰石剧场', 'settlement', 'full_clear', True, transition='unknown')

    def test_completed_copilot_waits_for_settlement_while_battle_is_still_visible(self):
        self.worker_case('灰石剧场', 'settlement', 'full_clear', True, transition='in_battle')

    def test_copilot_short_wait_honors_cancellation_and_terminal_executors(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(runner.time, 'sleep') as sleep:
            folder = Path(temp)
            vision = Mock()
            vision.observe.return_value = {'state': 'in_battle'}
            for executor in ('cancelled', 'timed_out', 'failed'):
                result = {'executor': executor}
                runner._finish_battle(vision, folder, result, {'kind': 'copilot'})
                self.assertEqual(result['executor'], executor)
                sleep.assert_not_called()
            sleep.side_effect = lambda seconds: (folder / 'cancel').touch()
            vision.observe.reset_mock()
            with self.assertRaises(InterruptedError):
                runner._finish_battle(vision, folder, {'executor': 'completed'}, {'kind': 'copilot'})
            vision.observe.assert_called_once()

    def worker_case(self, visible_stage, after_state, expected_result, starts, transition=None):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            source = folder / 'copilot.json'
            source.write_text(json.dumps({'stage_name': 'map', 'actions': [{'type': 'SkillDaemon'}]}), encoding='utf-8')
            request = {'context':{'kind':'copilot','expected_stage':'灰石剧场'},
                       'task':copilot_request(source)[0],'timeout':30}
            (folder/'request.json').write_text(json.dumps(request),encoding='utf-8')
            before = {'state':'stage_ready','stage_text':[visible_stage]}
            after = {'state':after_state,'kills':400,'leaks':None}
            if transition:
                after['stars'] = 3
            with patch.object(runner,'run_folder',return_value=folder), \
                 patch.object(runner.Settings,'load'), \
                 patch.object(runner,'device_lock',return_value=nullcontext()), \
                 patch('maa_agent.battle.copilot.metadata', return_value=[{'code': 'JT8-3', 'name': '灰石剧场', 'stageId': 'map'}]), \
                 patch('maa_agent.device.vision.Vision') as vision, \
                 patch.object(runner,'execute',return_value={'executor':'completed'}) as execute, \
                 patch.object(runner.time,'sleep'):
                vision.return_value.observe.side_effect = [before, {'state': transition}, after] if transition else [before] + [after] * 4
                runner.worker('abc')
                result = json.loads((folder/'result.json').read_text(encoding='utf-8'))
                self.assertEqual(execute.called,starts)
                self.assertEqual(result['game_result'],expected_result)
                self.assertEqual(result['preflight_passed'],starts)
                if starts and not transition:
                    self.assertEqual(vision.return_value.observe.call_count, 5)
                    self.assertEqual(result['executor'], 'completed')
                    self.assertEqual(result['next'],'monitor_or_resume')
                if transition:
                    self.assertEqual(result['next'],'review_result')


if __name__ == '__main__':
    unittest.main()
