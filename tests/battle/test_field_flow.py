import json
import subprocess
import tempfile
import unittest
from contextlib import ExitStack, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from maa_agent.accounts import account
from maa_agent.artifacts import retention
from maa_agent.battle import copilot, workflow
from maa_agent.config import Settings
from maa_agent.device.actions import tap_text
from maa_agent.device.state import interpret, verdict
from maa_agent.device.vision import Vision
from maa_agent.errors import InterventionRequired
from maa_agent.execution import ownership, runner
from maa_agent.operations import doctor, resources


def word(text, x=1000, y=80, width=180, score=.9):
    return {'text': text, 'score': score, 'box': [x, y, width, 30]}


class FieldFlowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.active = self.root / 'effective/resource'
        self.data = self.root / 'data'
        self.settings = Settings(self.root / 'maa', self.data, self.root / 'adb', 'device', resources=self.active)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        for module, name, value in ((retention, 'ROOT', self.root), (retention, 'DATA', self.data),
                                    (retention, 'RUNTIME', self.root / 'runtime'), (retention, 'RUNS', self.root / 'runs'),
                                    (workflow, 'RUNS', self.root / 'runs')):
            self.stack.enter_context(patch.object(module, name, value))

    def write(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
        return path

    def index(self, values, root=None):
        return self.write((root or self.active) / 'Arknights-Tile-Pos/overview.json', values)

    def test_effective_overview_wins_and_legacy_is_only_a_missing_file_fallback(self):
        current = self.index({'current': {'code': 'DS-1', 'name': '新活动'}})
        self.index({'legacy': {'code': 'DS-1', 'name': '旧活动'}}, self.data / 'MaaResource/resource')
        self.assertEqual([m['stageId'] for m in resources.metadata(self.settings)], ['current'])
        current.unlink()
        self.assertEqual([m['stageId'] for m in resources.metadata(self.settings)], ['legacy'])

    def test_effective_resource_directory_is_discovered_once_per_settings_instance(self):
        settings = Settings(self.root / 'maa', self.data, self.root / 'adb', 'device')
        with patch('maa_agent.config.option', return_value=None), \
             patch('maa_agent.config.cli_directory', return_value=self.active) as directory:
            self.assertEqual(settings.resource_root(), self.active)
            self.assertEqual(settings.resource_root(), self.active)
        self.assertEqual(directory.call_count, 1)

    def test_ambiguous_codes_require_an_activity_id_or_visible_title(self):
        self.index({'act56side_01': {'code': 'DS-1', 'name': '小仙女'},
                    'act1dp_s01': {'code': 'DS-1', 'name': '午间休息！'}})
        with self.assertRaisesRegex(ValueError, 'Ambiguous'):
            copilot.stage_ids(self.settings, 'DS-1')
        self.assertEqual(copilot.stage_ids(self.settings, 'DS-1', activity='act56side'), {'act56side_01'})
        self.assertEqual(copilot.stage_ids(self.settings, 'DS-1', stage_id='act1dp_s01'), {'act1dp_s01'})
        self.assertEqual(copilot.stage_ids(self.settings, 'DS-1', observation={'stage_text': ['DS-1', '小仙女']}), {'act56side_01'})
        for selection in ({'activity': 'act56side'}, {'stage_id': 'act56side_01'}):
            for title in ([], ['小仙女']):
                page = {'stage_text': ['DS-1', *title]}
                verified = copilot.verify_stage_id(self.settings, 'DS-1', 'act56side_01', page, **selection)
                self.assertEqual(verified['stage_id'], 'act56side_01')
            with self.subTest(selection=selection), self.assertRaisesRegex(InterventionRequired, 'visible title'):
                copilot.verify_stage_id(self.settings, 'DS-1', 'act56side_01',
                                        {'stage_text': ['DS-1', '午间休息！']}, **selection)

    def stage_page(self, *buttons, title='小仙女'):
        return {'state': 'stage_ready', 'stage_text': ['DS-1', title], 'ap_cost': 21, 'sanity': 100,
                'words': list(buttons) or [word('演习', 940, 630, 80), word('开始行动', 1090, 630, 150)]}

    def test_advance_checks_separation_and_position_on_both_frames_before_either_input(self):
        self.index({'map': {'code': 'DS-1', 'name': '小仙女'}})
        file = self.write(self.root / 'plan.json', {'stage_name': 'map', 'actions': [{'type': 'SkillDaemon'}]})
        ready = self.stage_page()
        merged = self.stage_page(word('演习 开始行动 -6', 954, 621, 300))
        overlap = self.stage_page(word('演习', 960, 630, 150), word('开始行动', 1090, 630, 150))
        duplicate = self.stage_page(*ready['words'], word('演习 开始行动 -6', 970, 630, 300, .61))
        moved = self.stage_page(word('演习', 955, 630, 80), word('开始行动', 1105, 630, 150))
        for practice, label in ((True, '演习'), (False, '开始行动')):
            for unsafe in (merged, overlap, duplicate):
                direct = Mock()
                with self.assertRaisesRegex(InterventionRequired, 'button_not_verified'):
                    tap_text(direct, unsafe, label)
                direct.click_match.assert_not_called()
            for first, second in ((merged, ready), (ready, merged), (overlap, ready), (ready, moved)):
                with self.subTest(label=label, first=first, second=second), \
                        patch.object(workflow, 'run_phase') as run, \
                        patch('maa_agent.artifacts.diagnostics.failure_evidence', return_value={}):
                    vision = Mock()
                    vision.open_stage.return_value = first
                    vision.observe.return_value = second
                    result = workflow.advance_stage(self.settings, 'DS-1', file, practice_first=practice,
                                                    skip_story=False, vision=vision, owns_lock=True)
                    self.assertIn('button_not_verified', result['error'])
                    vision.click_match.assert_not_called()
                    run.assert_not_called()

    def test_reopening_after_practice_rechecks_the_internal_stage_before_spending(self):
        self.index({'act56side_01': {'code': 'DS-1', 'name': '小仙女'},
                    'act1dp_s01': {'code': 'DS-1', 'name': '午间休息！'}})
        file = self.write(self.root / 'plan.json', {'stage_name': 'act56side_01', 'actions': [{'type': 'SkillDaemon'}]})
        cleared = {'executor': 'completed', 'game_result': 'full_clear', 'after': {'state': 'settlement', 'stars': 3}}
        ready = self.stage_page()
        wrong = self.stage_page(title='午间休息！')
        merged = self.stage_page(word('演习 开始行动 -6', 954, 621, 300))
        for reopened, confirmation, reason in ((wrong, ready, 'stage_id_not_verified'),
                                                (ready, wrong, 'stage_id_not_verified'),
                                                (ready, merged, 'start_button_not_verified')):
            with self.subTest(reason=reason, reopened=reopened), patch.object(workflow, 'dismiss_settlement'), \
                    patch.object(workflow, 'run_phase', return_value=cleared) as run, patch('time.sleep'), \
                    patch('maa_agent.artifacts.diagnostics.failure_evidence', return_value={}):
                vision = Mock()
                vision.open_stage.side_effect = [ready, reopened]
                vision.observe.side_effect = [ready, {'state': 'formation'}, confirmation]
                result = workflow.advance_stage(self.settings, 'DS-1', file, activity='act56side', skip_story=False,
                                                vision=vision, owns_lock=True)
                self.assertIn(reason, result['error'])
                self.assertEqual([c.args[0]['text'] for c in vision.click_match.call_args_list], ['演习'])
                run.assert_called_once()

    def test_wrong_activity_script_is_rejected_before_execution(self):
        self.index({'act56side_01': {'code': 'DS-1', 'name': '小仙女'},
                    'act1dp_s01': {'code': 'DS-1', 'name': '午间休息！'}})
        file = self.write(self.root / 'wrong.json', {'stage_name': 'act1dp_s01', 'actions': [{'type': 'SkillDaemon'}]})
        vision = Mock()
        vision.open_stage.return_value = {'state': 'stage_ready', 'stage_text': ['DS-1', '小仙女'], 'ap_cost': 21, 'sanity': 100}
        with patch.object(workflow, 'run_phase') as execute:
            result = workflow.advance_stage(self.settings, 'DS-1', file, skip_story=False,
                                            vision=vision, owns_lock=True, activity='act56side')
        self.assertEqual(result['executor'], 'error')
        execute.assert_not_called()

    def test_failure_banner_survives_fade_and_blocks_later_stars(self):
        vision = Mock()
        for state, stars in (('unknown', None), ('settlement', None), ('settlement', 2),
                             ('settlement', 3), ('auto_deploy_save_prompt', 3)):
            with self.subTest(state=state, stars=stars):
                vision.observe.side_effect = [{'state': 'in_battle'}, interpret([word('行动失败')]),
                                              {'state': state, 'stars': stars}]
                with patch.object(workflow.time, 'sleep'):
                    after = workflow.settle(vision, self.root, False, save_auto_deploy=True)
                self.assertEqual(verdict(after), 'unknown' if stars else 'failed')
                self.assertEqual(after['failure_evidence']['recognized_text'], '行动失败')
                self.assertEqual(after.get('settlement_conflict', False), bool(stars))
                vision.click_match.assert_not_called()

    def test_changed_stars_require_two_consecutive_matching_settlement_frames(self):
        for sequence, expected in (((2, 3, 3), 'full_clear'), ((3, 2, 2), 'partial_clear'),
                                   ((2, 3, 2, 3, 3), 'full_clear')):
            with self.subTest(sequence=sequence), patch.object(workflow.time, 'sleep'):
                vision = Mock()
                vision.observe.side_effect = [interpret([], {f'stars_{stars}': True}) for stars in sequence]
                final = workflow.settle(vision, self.root, False)
                self.assertEqual(verdict(final), expected)
                self.assertEqual(vision.observe.call_count, len(sequence))
                vision.click_match.assert_not_called()

    def test_flickering_stars_escalate_and_a_late_failure_stays_visible(self):
        vision = Mock()
        two, three = ({'state': 'settlement', 'stars': n} for n in (2, 3))
        with patch.object(workflow.time, 'sleep'):
            vision.observe.side_effect = [two, three, two, three, two]
            with self.assertRaisesRegex(InterventionRequired, 'settlement_stars_not_verified'):
                workflow.settle(vision, self.root, False)
            vision.observe.side_effect = [two, three, {'state': 'failure'}]
            final = workflow.settle(vision, self.root, False)
        self.assertTrue(final['failure_observed'])
        self.assertEqual(verdict(final), 'unknown')
        vision.click_match.assert_not_called()

    def test_loading_story_and_reward_are_waited_out_after_settlement(self):
        vision = Mock()
        vision.observe.side_effect = [{'state': 'settlement'}] + [{'state': 'unknown'}] * 10 + [
            {'state': 'reward'}, {'state': 'story_confirm'}, {'state': 'navigable_page'}]
        clock = [0.0]
        def sleep(seconds): clock[0] += seconds
        with patch.object(workflow.time, 'monotonic', side_effect=lambda: clock[0]), \
             patch.object(workflow.time, 'sleep', side_effect=sleep), patch('maa_agent.device.vision.wait'):
            result = workflow.dismiss_settlement(vision, self.root / 'return', True, 20)
        self.assertEqual(result['state'], 'navigable_page')
        self.assertEqual([call.args for call in vision.controller.post_click.call_args_list], [(1200, 620), (640, 650)])
        vision.story_step.assert_called_once()

    def test_story_available_and_merged_skip_button_use_the_same_matcher(self):
        words = [word('自动OFF 跳过', 1000, 20, 260)]
        observation = interpret(words)
        self.assertTrue(observation['story_available'])
        vision = Vision.__new__(Vision)
        vision.observe = Mock(return_value={**observation, 'words': words, 'matches': {}})
        vision.click_match = Mock()
        self.assertTrue(vision.story_step())
        self.assertGreater(vision.click_match.call_args.args[0]['box'][0], 1000)

    def test_tutorial_zero_cost_can_enter_battle_without_formation(self):
        self.index({'tutorial': {'code': 'DS-TR-1', 'name': '教学'}})
        file = self.write(self.root / 'tutorial.json', {'stage_name': 'tutorial', 'actions': [{'type': 'SkillDaemon'}]})
        vision = Mock()
        vision.open_stage.return_value = {'state': 'stage_ready', 'stage_text': ['DS-TR-1'],
                                           'ap_cost': None, 'sanity': None, 'words': [word('开始行动', 1090, 630, 150)]}
        vision.observe.side_effect = [vision.open_stage.return_value, {'state': 'in_battle'}]
        phase = {'executor': 'completed', 'game_result': 'full_clear', 'after': {'state': 'settlement'}}
        with patch.object(workflow, 'tap_text'), patch.object(workflow, 'run_phase', return_value=phase) as run:
            result = workflow.advance_stage(self.settings, 'DS-TR-1', file, zero_ap=True, formation=False,
                                            skip_story=False, vision=vision, owns_lock=True)
        self.assertEqual(result['game_result'], 'full_clear')
        self.assertEqual(result['zero_ap_evidence'], 'tutorial_and_explicit_zero_ap')
        self.assertEqual(run.call_count, 1)
        self.assertFalse(run.call_args.args[5])

    def test_story_nodes_are_recognized_and_chain_entries_need_no_copilot_file(self):
        words = [word('DS-ST-2'), word('STORY'), word('开始剧情', 1050, 650)]
        observation = {**interpret(words), 'words': words}
        self.assertEqual(observation['state'], 'story_ready')
        source = self.write(self.root / 'story-chain.json', [{'stage': 'DS-ST-2', 'type': 'story'}])
        vision = Mock()
        vision.open_stage.return_value = observation
        with patch.object(workflow, 'device_lock', return_value=nullcontext()), \
             patch('maa_agent.device.vision.Vision', return_value=vision), patch.object(workflow.time, 'sleep'), \
             patch.object(workflow, 'dismiss_settlement', return_value={'state': 'navigable_page'}) as dismiss:
            result = workflow.advance_chain(self.settings, source)
        self.assertTrue(result['completed'])
        self.assertEqual(result['stages'][0]['story_result'], 'completed')
        self.assertEqual(result['stages'][0]['game_result'], 'not_applicable')
        self.assertTrue(dismiss.call_args.kwargs['require_transition'])

    def test_enlarged_single_zero_and_reward_overlay_are_recognized(self):
        stage = [word('DS-TR-1'), word('地图', 1000, 300), word('开始行动', 1050, 650)]
        zero = {**word('0', 1170, 680, 20, .58), 'source': 'stage_ap_zoom_ocr'}
        self.assertEqual(interpret(stage + [zero])['ap_cost'], 0)
        self.assertEqual(interpret(stage + [word('获得物资', 500, 180, 280)])['state'], 'reward')
        self.assertEqual(interpret(stage + [word('首次通关奖励', 1000, 400)])['state'], 'stage_ready')

    def test_doctor_reports_resource_version_and_requested_activity(self):
        self.index({'act56side_01': {'code': 'DS-1', 'name': '小仙女'}})
        self.write(self.active / 'version.json', {'last_updated': '2026-12-02', 'activity': {'name': '活动'}})
        required = ['PaddleOCR/det/inference.onnx', 'PaddleOCR/rec/inference.onnx', 'PaddleOCR/rec/keys.txt',
                    'template/QuickSwitch/Menu.png', 'template/QuickSwitch/Home.png',
                    'template/Battle/BattleFlag/BattleOfficiallyBegin.png',
                    'template/Battle/StageDrops/StageDrops-Stars-3.png', 'template/Battle/StageDrops/StageDrops-Stars-2.png']
        for name in required:
            path = self.active / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        def command(args, **kwargs):
            return subprocess.CompletedProcess(args, 0, 'device' if args[-1] == 'get-state' else 'fixture', '')
        with patch.object(doctor.Settings, 'load', return_value=self.settings), \
             patch.object(doctor.subprocess, 'run', side_effect=command), \
             patch.dict('sys.modules', {'maa.library': SimpleNamespace(Library=SimpleNamespace(version=lambda: 'fixture'))}), \
             patch.object(doctor.importlib.metadata, 'version', return_value='fixture'):
            result = doctor.diagnose(activity='act56side')
        self.assertTrue(result['ok'])
        detail = next(row['detail'] for row in result['checks'] if row['name'] == 'resources')
        self.assertEqual(detail['last_updated'], '2026-12-02')
        self.assertEqual(detail['activity'], {'name': '活动'})

    def test_local_resource_sync_replaces_index_without_merging_legacy_rows(self):
        source = self.root / 'desktop/resource'
        self.index({'new': {'code': 'DS-1'}}, source)
        self.write(source / 'version.json', {'last_updated': 'now'})
        self.index({'old': {'code': 'DS-1'}})
        with patch.object(ownership, 'device_lock', return_value=nullcontext()):
            resources.sync_resources(self.settings, source.parent)
        self.assertEqual([row['stageId'] for row in resources.metadata(self.settings)], ['new'])

    def test_owned_filter_keeps_owned_groups_and_marks_requirement_gaps(self):
        self.index({'act56side_01': {'code': 'DS-1'}})
        target = self.root / 'account'
        self.write(target / 'roster.json', {'scan_complete': True, 'operators': [
            {'name': '芬', 'elite': 1, 'level': 20, 'skill_level': 7},
            {'name': '香草', 'elite': 1, 'level': 40, 'skill_level': 7}]})
        rows = [{'id': 1, 'content': json.dumps({'stage_name': 'act56side_01', 'opers': [{'name': '塔露拉'}]})},
                {'id': 2, 'content': json.dumps({'stage_name': 'act56side_01', 'opers': [{'name': '芬', 'requirements': {'level': 50}}],
                                               'groups': [{'name': '先锋', 'opers': [{'name': '芬'}, {'name': '塔露拉'}]}]})},
                {'id': 3, 'content': json.dumps({'stage_name': 'act56side_01', 'opers': [{'name': '芬', 'requirements': {'level': 50}}],
                                               'groups': [{'name': '先锋', 'opers': [{'name': '芬'}, {'name': '香草'}]}]})}]
        with patch.object(account, 'account_folder', return_value=target), patch.object(copilot, 'request', return_value={'data': rows}):
            result = copilot.search(self.settings, 'DS-1', activity='act56side', account='current', owned_only=True)
        # Row 2 needs 芬 in two slots. Only row 3 has a distinct owned alternative.
        self.assertEqual([row['id'] for row in result['candidates']], [3])
        self.assertEqual(result['candidates'][0]['account']['groups'][0]['selected'], '香草')
        gap = result['candidates'][0]['account']['operators'][0]['differences'][0]
        self.assertEqual(gap, {'field': 'level', 'required': 50, 'actual': 20, 'status': 'below_requirement'})

    def test_practice_formation_reuse_requires_slot_count_and_complete_members(self):
        document = {'opers': [{'name': '芬'}], 'groups': [{'opers': [{'name': '克洛丝'}, {'name': '能天使'}]}]}
        observation = {'state': 'formation', 'formation_index': 4, 'formation_count': 2,
                       'formation_occupied_slots': [0, 1], 'words': [word('芬', 120, 320, 35), word('克洛丝', 270, 320, 75)]}
        self.assertTrue(workflow.formation_reusable(document, observation)['verified'])
        self.assertFalse(workflow.formation_reusable(document, {**observation, 'formation_index': 1})['verified'])
        self.assertFalse(workflow.formation_reusable(document, {**observation, 'formation_count': 3})['verified'])

    def test_reuse_requires_resolved_slots_and_one_member_per_card(self):
        document = {'opers': [{'name': '芬'}], 'groups': [{'opers': [{'name': '克洛丝'}, {'name': '能天使'}]}]}
        words = [word('芬', 120, 320, 35), word('克洛', 270, 320, 55), word('丝', 325, 320, 24),
                 {**word('芬', 120, 320, 35), 'source': 'formation_name_region'},
                 {**word('克洛丝', 265, 318, 135), 'source': 'formation_unknown_slot_ocr'},
                 word('快捷编队'), word('开始行动', 1100, 630), word('编队4', 280, 680), word('助战干员'),
                 word('＋', 430, 320, 30), word('LV.60', 475, 320, 50)]
        observation = {'state': 'formation', 'formation_index': 4, 'formation_count': 2,
                       'formation_occupied_slots': [0, 1], 'formation_unknown_slots': [], 'words': words}
        result = workflow.formation_reusable(document, observation)
        self.assertTrue(result['verified'])
        self.assertEqual(result['members'], sorted(['芬', '克洛丝']))
        for change in ({'formation_index': 3}, {'state': 'operator_select'}, {'formation_count': 3},
                       {'formation_occupied_slots': [0, 1, 3]}, {'formation_occupied_slots': [0, 3]},
                       {'formation_unknown_slots': [2]}, {'formation_count': None},
                       {'formation_count_source': 'conflicting_slot_and_ocr_count'},
                       {'formation_ocr_count': 3}, {'formation_slot_count': 3},
                       {'words': [*words, {**word('令', 430, 320, 30, .69), 'source': 'formation_unknown_slot_ocr'}]},
                       {'words': [*words, word('3/12')]}, {'words': [words[0], word('克洛丝', 120, 320, 80)]},
                       {'words': [words[0], word('克洛丝', 1050, 300, 80)]}):
            with self.subTest(change=change):
                self.assertFalse(workflow.formation_reusable(document, {**observation, **change})['verified'])

    def test_extra_or_duplicate_card_name_rebuilds_even_with_unknown_count(self):
        document = {'opers': [{'name': '芬'}], 'groups': [{'opers': [{'name': '克洛丝'}, {'name': '能天使'}]}]}
        observation = {'state': 'formation', 'formation_index': 4, 'formation_count': None,
                       'formation_occupied_slots': [0, 1], 'formation_unknown_slots': [2]}
        expected = [word('芬', 120, 320, 35), word('克洛丝', 270, 320, 75)]
        for name, source in (('令', 'formation_unknown_slot_ocr'), ('芬', 'formation_name_region'),
                             ('能天使', ''), ('阿米娅', ''), ('Mon3tr', 'formation_name_region')):
            words = [*expected, {**word(name, 430, 320, 90), 'source': source}]
            with self.subTest(name=name):
                result = workflow.formation_reusable(document, {**observation, 'words': words})
                self.assertFalse(result['verified'])
        for words in (expected[:1], [expected[0], word('芬', 270, 320, 35)]):
            self.assertFalse(workflow.formation_reusable(document, {**observation, 'words': words})['verified'])

    def test_local_name_boxes_require_explicit_slot_numbers(self):
        document = {'opers': [{'name': '芬'}, {'name': '令'}]}
        words = [{**word('芬', 10, 4, 25), 'source': 'formation_name_region'},
                 {**word('令', 15, 4, 25), 'source': 'formation_unknown_slot_ocr'}]
        observation = {'state': 'formation', 'formation_index': 4, 'formation_count': 2,
                       'formation_occupied_slots': [0, 1], 'formation_unknown_slots': []}
        self.assertFalse(workflow.formation_reusable(document, {**observation, 'words': words})['verified'])
        tagged = [{**w, 'formation_slot': n} for n, w in enumerate(words)]
        self.assertTrue(workflow.formation_reusable(document, {**observation, 'words': tagged})['verified'])
        extra = {**word('阿米娅', 5, 4, 80), 'source': 'formation_unknown_slot_ocr'}
        located = [word('芬', 120, 320, 35), word('令', 275, 320, 35)]
        self.assertFalse(workflow.formation_reusable(document, {**observation, 'words': [*located, extra]})['verified'])

    def test_verified_practice_formation_is_reused_only_for_the_real_phase(self):
        self.index({'map': {'code': 'DS-1'}})
        file = self.write(self.root / 'copilot.json', {'stage_name': 'map', 'opers': [{'name': '芬'}],
                                                      'actions': [{'type': 'SkillDaemon'}]})
        vision = Mock()
        ready = vision.open_stage.return_value = self.stage_page()
        formation = {'state': 'formation', 'formation_index': 4, 'formation_count': 1,
                     'formation_occupied_slots': [0], 'words': [word('芬', 120, 320, 35)]}
        vision.observe.side_effect = [ready, formation] * 2
        phase = {'executor': 'completed', 'game_result': 'full_clear', 'after': {'state': 'settlement', 'stars': 3}}
        with patch.object(workflow, 'tap_text'), patch.object(workflow, 'dismiss_settlement'), \
             patch.object(workflow, 'run_phase', return_value=phase) as run:
            result = workflow.advance_stage(self.settings, 'DS-1', file, skip_story=False, vision=vision,
                                            owns_lock=True, reuse_practice_formation=True)
        self.assertEqual(result['game_result'], 'full_clear')
        self.assertTrue(result['formation_reuse']['verified'])
        self.assertEqual([call.args[5] for call in run.call_args_list], [True, False])

        phase['after']['settlement_conflict'] = True
        vision.observe.side_effect = [ready, formation]
        with patch.object(workflow, 'tap_text') as tap, patch.object(workflow, 'dismiss_settlement') as leave, \
             patch.object(workflow, 'run_phase', return_value=phase) as run, \
             patch('maa_agent.artifacts.diagnostics.failure_evidence', return_value={}):
            result = workflow.advance_stage(self.settings, 'DS-1', file, skip_story=False, vision=vision, owns_lock=True)
        self.assertNotIn('real', result)
        self.assertEqual([call.args[2] for call in tap.call_args_list], ['演习'])
        leave.assert_not_called()
        run.assert_called_once()

    def test_story_completion_waits_for_a_transition_before_returning(self):
        words = [word('DS-ST-2'), word('STORY'), word('开始剧情', 1050, 650)]
        before = {**interpret(words), 'words': words}
        vision = Mock()
        vision.open_stage.return_value = before
        vision.observe.side_effect = [before, {'state': 'unknown'}, {'state': 'story'},
                                       {'state': 'story_confirm'}, {'state': 'navigable_page'}]
        clock = [0.0]
        with patch.object(workflow.time, 'monotonic', side_effect=lambda: clock[0]), \
             patch.object(workflow.time, 'sleep', side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)):
            result = workflow.advance_story(self.settings, 'DS-ST-2', vision)
        self.assertEqual(result['story_result'], 'completed')
        self.assertEqual(vision.story_step.call_count, 2)

    def test_from_formation_is_opt_in_and_story_hook_is_attached(self):
        self.index({'map': {'code': 'DS-1'}})
        folder = self.root / 'job'
        folder.mkdir()
        source = self.write(folder / 'copilot.json', {'stage_name': 'map', 'actions': [{'type': 'SkillDaemon'}]})
        request = {'context': {'kind': 'copilot', 'stage_id': 'map', 'expected_stage': 'DS-1',
                               'from_formation': True, 'skip_story': True}, 'task': copilot.copilot_request(source)[0], 'timeout': 30}
        self.write(folder / 'request.json', request)
        with patch.object(runner, 'run_folder', return_value=folder), \
             patch.object(runner.Settings, 'load', return_value=self.settings), \
             patch.object(runner, 'device_lock', return_value=nullcontext()), patch('maa_agent.device.vision.Vision') as vision, \
             patch.object(runner, 'execute', return_value={'executor': 'completed'}) as execute, \
             patch.object(workflow, 'settle', return_value={'state': 'settlement', 'stars': 3}):
            vision.return_value.observe.return_value = {'state': 'formation', 'stage_text': []}
            runner.worker('abc')
        result = json.loads((folder / 'result.json').read_text(encoding='utf-8'))
        self.assertTrue(result['preflight_passed'])
        self.assertTrue(callable(execute.call_args.kwargs['on_tick']))

    def test_runner_skip_story_preserves_failure_across_unknown_and_proxy_prompt(self):
        self.index({'map': {'code': 'DS-1'}})
        cases = (
            ('unknown_then_3star', {'state': 'unknown', 'failure_observed': True,
                                    'failure_evidence': {'state': 'failure'}, 'settlement_conflict': False},
             {'state': 'settlement', 'stars': 3}, False, 'failed'),
            ('unknown_then_2star', {'state': 'unknown', 'failure_observed': True,
                                    'failure_evidence': {'state': 'failure'}, 'settlement_conflict': False},
             {'state': 'settlement', 'stars': 2}, False, 'failed'),
            ('proxy_prompt_conflict_save_on', {'state': 'auto_deploy_save_prompt', 'stars': 3,
                                               'failure_observed': True, 'failure_evidence': {'state': 'failure'},
                                               'settlement_conflict': True},
             None, True, 'unknown'),
            ('proxy_prompt_failed_save_off', {'state': 'auto_deploy_save_prompt', 'stars': None,
                                              'failure_observed': True, 'failure_evidence': {'state': 'failure'},
                                              'settlement_conflict': False},
             None, False, 'failed'),
        )
        for name, settled, later, save_proxy, expected in cases:
            with self.subTest(case=name):
                folder = self.root / f'job-{name}'
                folder.mkdir()
                source = self.write(folder / 'copilot.json',
                                    {'stage_name': 'map', 'actions': [{'type': 'SkillDaemon'}]})
                request = {'context': {'kind': 'copilot', 'stage_id': 'map', 'expected_stage': 'DS-1',
                                       'from_formation': True, 'skip_story': True, 'save_auto_deploy': save_proxy},
                           'task': copilot.copilot_request(source)[0], 'timeout': 30}
                self.write(folder / 'request.json', request)
                with patch.object(runner, 'run_folder', return_value=folder), \
                        patch.object(runner.Settings, 'load', return_value=self.settings), \
                        patch.object(runner, 'device_lock', return_value=nullcontext()), \
                        patch('maa_agent.device.vision.Vision') as vision, \
                        patch.object(runner, 'execute', return_value={'executor': 'completed'}), \
                        patch.object(runner.time, 'sleep'), \
                        patch.object(workflow, 'settle', return_value=settled), \
                        patch.object(workflow, 'confirm_proxy_save') as confirm, \
                        patch.object(workflow, 'dismiss_settlement') as dismiss:
                    observations = [{'state': 'formation', 'stage_text': []}]
                    if later is not None:
                        observations.append(later)
                    vision.return_value.observe.side_effect = observations
                    runner.worker('abc')
                    confirm.assert_not_called()
                    dismiss.assert_not_called()
                    self.assertEqual(vision.return_value.observe.call_count, 1)
                result = json.loads((folder / 'result.json').read_text(encoding='utf-8'))
                self.assertEqual(result['executor'], 'completed')
                self.assertEqual(result['game_result'], expected)
                self.assertTrue(result['after']['failure_observed'])

    def test_default_copilot_entry_still_requires_stage_ready(self):
        folder = self.root / 'job'
        self.write(folder / 'request.json', {'context': {'kind': 'copilot', 'expected_stage': 'DS-1'}, 'task': {}, 'timeout': 10})
        with patch.object(runner, 'run_folder', return_value=folder), \
             patch.object(runner.Settings, 'load', return_value=self.settings), \
             patch.object(runner, 'device_lock', return_value=nullcontext()), \
             patch('maa_agent.device.vision.Vision') as vision, patch.object(runner, 'execute') as execute:
            vision.return_value.observe.return_value = {'state': 'formation', 'stage_text': []}
            runner.worker('abc')
        execute.assert_not_called()
        self.assertEqual(json.loads((folder / 'result.json').read_text(encoding='utf-8'))['executor'], 'error')

    def test_process_conflict_lookup_includes_the_executable_path(self):
        response = subprocess.CompletedProcess([], 0, json.dumps({'ProcessId': 42, 'ExecutablePath': 'E:/Game/Auto/Maa/MAA.exe'}), '')
        with patch.object(ownership.subprocess, 'run', return_value=response):
            result = ownership.process_paths([{'image': 'MAA.exe', 'pid': '42'}])
        self.assertEqual(result[0]['path'], 'E:/Game/Auto/Maa/MAA.exe')

    def test_home_sanity_accepts_merged_and_split_labels(self):
        cards = [word('公开招募', 952, 479), word('干员寻访', 1140, 500), word('仓库', 1144, 574)]
        merged = interpret(cards + [word('44 理智/210', 950, 200)])
        self.assertEqual((merged['sanity'], merged['sanity_capacity']), (44, 210))
        split = interpret(cards + [word('44', 950, 160, 60), word('理智/210', 1000, 200)])
        self.assertEqual((split['sanity'], split['sanity_capacity']), (44, 210))

    def test_home_retries_the_sanity_region_without_sending_game_input(self):
        cards = [word('公开招募', 952, 479), word('干员寻访', 1140, 500), word('仓库', 1144, 574)]
        vision = Vision.__new__(Vision)
        vision.settings, vision.templates = self.settings, {}
        image = SimpleNamespace(shape=(720, 1280, 3))
        vision.controller = Mock()
        vision.controller.post_screencap.return_value = Mock(done=True, succeeded=True, get=Mock(return_value=image))
        vision.recognize = Mock(return_value=SimpleNamespace(raw_detail={'all': cards}))
        vision.read_words = Mock(return_value=[word('44 理智/210', 950, 200)])
        with patch.dict('sys.modules', {'maa.pipeline': SimpleNamespace(JOCR=lambda **kw: kw),
                                         'PIL': SimpleNamespace(Image=Mock())}):
            observation = vision.observe(save=False)
        self.assertEqual(observation['sanity'], 44)
        vision.read_words.assert_called_once()
        vision.controller.post_click.assert_not_called()
