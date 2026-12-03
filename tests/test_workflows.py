import json
from pathlib import Path
import tempfile
import unittest
from contextlib import ExitStack, nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch
from maa_agent import account, commands, copilot, core, storage, training, workflow
from maa_agent.state import interpret, button_matches
from maa_agent.vision import Vision


def word(text, x=1050, y=640, width=180, score=.8):
    return {'text': text, 'score': score, 'box': [x, y, width, 40]}


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        for module, name, value in ((storage, 'RUNTIME', self.root / 'runtime'),
                                    (storage, 'RUNS', self.root / 'runs'),
                                    (storage, 'ROOT', self.root),
                                    (storage, 'DATA', self.root / 'data'),
                                    (training, 'RUNS', self.root / 'runs'),
                                    (workflow, 'RUNS', self.root / 'runs'),
                                    (account, 'DATA', self.root / 'data')):
            self.stack.enter_context(patch.object(module, name, value))

    def test_merged_start_button_and_cost_are_recognized(self):
        words = [word('地图', 1000, 300), word('ISLA 开始行动 D -21', 950, 620, 320, .72),
                 word('理智 36/210', 1000, 20, 180, .7)]
        result = interpret(words)
        self.assertEqual(result['state'], 'stage_ready')
        self.assertEqual(result['ap_cost'], 21)
        self.assertEqual(result['sanity'], 36)
        self.assertEqual(len(button_matches(words, '开始行动')), 1)

    def test_cropped_button_and_regional_cost_override(self):
        words = [word('地图', 1000, 300), word('开始行 -0', 1050, 650),
                 {**word('-21', 1150, 650), 'source': 'stage_ap_ocr'}]
        self.assertEqual(interpret(words)['ap_cost'], 21)
        duplicate = [word('开始行'), word('开始行动 -21', 1040)]
        self.assertEqual(len(button_matches(duplicate, '开始行动')), 1)

    def test_log_dialogue_requires_the_battle_flag_to_be_absent(self):
        words = [word('LOG', 20, 20), word('对话正文', 300, 500, 500)]
        self.assertEqual(interpret(words)['state'], 'story_dialogue')
        self.assertEqual(interpret(words, {'battle': True})['state'], 'in_battle')

    def test_icon_confirmation_uses_the_recognized_template(self):
        vision = Vision.__new__(Vision)
        vision.controller = Mock()
        vision.controller.post_screencap.return_value = Mock(done=True, succeeded=True)
        vision.recognize = Mock(return_value=SimpleNamespace(raw_detail={'all': []}))
        icon = {'box': [820, 480, 43, 43]}
        vision.observe = Mock(return_value={'state': 'story_confirm', 'matches': {'story_confirm': icon}, 'words': []})
        vision.click_match = Mock()
        with patch.dict('sys.modules', {'maa.pipeline': SimpleNamespace(JOCR=lambda **kw: kw)}):
            self.assertTrue(vision.story_step())
        vision.click_match.assert_called_once_with(icon)

    def test_unknown_page_with_a_generic_tick_stays_observation_only(self):
        vision = Vision.__new__(Vision)
        vision.controller = Mock()
        vision.controller.post_screencap.return_value = Mock(done=True, succeeded=True)
        vision.recognize = Mock(return_value=SimpleNamespace(raw_detail={'all': []}))
        vision.observe = Mock(return_value={'state': 'unknown', 'matches': {'story_confirm': {'box': [820, 480, 43, 43]}}})
        vision.click_match = Mock()
        with patch.dict('sys.modules', {'maa.pipeline': SimpleNamespace(JOCR=lambda **kw: kw)}):
            self.assertFalse(vision.story_step())
        vision.click_match.assert_not_called()

    def test_chain_accepts_per_stage_zero_cost_and_other_options(self):
        source = self.root / 'chain.json'
        source.write_text(json.dumps([{'stage': '17-13', 'file': 'a.json', 'zero_ap': False},
                                      {'stage': '17-14', 'file': 'b.json', 'zero_ap': True},
                                      {'stage': '17-15', 'file': 'c.json', 'zero_ap': False}]))
        with patch.object(workflow, 'device_lock', return_value=nullcontext()), \
             patch('maa_agent.vision.Vision'), patch('maa_agent.vision.wait'), \
             patch.object(workflow.time, 'sleep'), \
             patch.object(workflow, 'dismiss_settlement'), \
             patch.object(workflow, 'advance_stage', return_value={'executor': 'completed', 'game_result': 'full_clear', 'evidence_dir': str(self.root)}) as advance:
            result = workflow.advance_chain(Mock(data=self.root), source)
        self.assertTrue(result['completed'])
        self.assertEqual([call.kwargs['zero_ap'] for call in advance.call_args_list], [False, True, False])

    def test_mixed_chain_runs_practice_only_for_paid_stages(self):
        source = self.root / 'chain.json'
        source.write_text(json.dumps([{'stage': stage, 'file': 'a.json'} for stage in ('17-13', '17-14', '17-15')]))
        (self.root / 'a.json').write_text(json.dumps({'stage_name': 'map', 'actions': [{'type': 'SkillDaemon'}]}))
        vision = Mock()
        vision.observe.return_value = {'state': 'formation'}
        def opened(stage):
            cost = {'17-13': 21, '17-14': 0, '17-15': 24}[stage]
            return {'state': 'stage_ready', 'stage_text': [stage], 'ap_cost': cost, 'sanity': 100,
                    'difficulty': 'standard', 'words': [] if cost == 0 else [word('演习')], 'screenshot': None}
        vision.open_stage.side_effect = opened
        phase = {'executor': 'completed', 'game_result': 'full_clear', 'after': {'state': 'settlement', 'stars': 3}}
        with patch.object(workflow, 'device_lock', return_value=nullcontext()), \
             patch('maa_agent.vision.Vision', return_value=vision), patch('maa_agent.vision.wait'), \
             patch.object(workflow, 'stage_ids', return_value={'map'}), \
             patch.object(workflow, 'tap_text'), patch.object(workflow.time, 'sleep'), \
             patch.object(workflow, 'dismiss_settlement'), \
             patch.object(workflow, 'run_phase', return_value=phase) as run:
            result = workflow.advance_chain(Mock(data=self.root), source, skip_story=False)
        self.assertTrue(result['completed'])
        self.assertEqual(run.call_count, 5)

    def test_training_keeps_user_markdown_for_single_and_batch(self):
        folder = account.account_folder('current')
        folder.mkdir(parents=True)
        manual = folder / 'raising-plan.md'
        manual.write_text('# P0–P3\nUser-maintained priorities\n', encoding='utf-8')
        source = self.root / 'plan.json'
        execution = {'executor': 'completed', 'events': [], 'completion_events': [
            {'body': {'details': {'name': '芬', 'elite': 1, 'result': 'Success', 'result_detail': 'Completed'}}}]}
        settings = Mock(data=self.root / 'maa')
        with patch.object(training, 'device_lock', return_value=nullcontext()), \
             patch.object(training, 'execute_core', return_value=execution):
            for plan in ({'operator': '芬', 'native': {'elite': 1}}, [{'operator': '芬', 'native': {'elite': 1}}]):
                source.write_text(json.dumps(plan), encoding='utf-8')
                training.train(settings, source)
                self.assertEqual(manual.read_text(encoding='utf-8'), '# P0–P3\nUser-maintained priorities\n')
        self.assertTrue((folder / 'last-training-plan.json').is_file())

    def test_identity_retries_regional_ocr_and_keeps_full_name_checks(self):
        vision = Mock()
        vision.read_words.side_effect = [[], [word('芬', 20, 20, score=.7)]]
        training.confirm_identity(vision, {'words': [word('噪点', 20, 20)]}, '芬', [0, 0, 200, 200])
        self.assertEqual(vision.read_words.call_count, 2)
        vision.read_words.side_effect = [[], [word('芬', 20, 20, score=.7)]]
        with self.assertRaisesRegex(ValueError, 'complete name'):
            training.confirm_identity(vision, {'words': []}, '芬·另一个形态', [0, 0, 200, 200])

    def test_copilot_adaptation_preserves_requirements_by_default(self):
        source, target = self.root / 'original.json', self.root / 'adapted.json'
        source.write_text(json.dumps({'stage_name': 'test', 'opers': [{'name': 'A', 'requirements': {'elite': 2}}],
                                     'actions': [{'type': 'Deploy', 'name': 'A'}]}))
        copilot.adapt(source, target, replacements=['A=B'])
        result = json.loads(target.read_text())
        self.assertEqual(result['opers'][0]['requirements'], {'elite': 2})
        self.assertEqual(result['actions'][0]['name'], 'B')

    def test_search_filters_unrelated_stage_results(self):
        entries = [{'id': 1, 'content': json.dumps({'stage_name': 'wanted'})},
                   {'id': 2, 'content': json.dumps({'stage_name': 'other'})}]
        with patch.object(copilot, 'stage_ids', return_value={'wanted'}), \
             patch.object(copilot, 'request', return_value={'data': entries}) as request:
            result = copilot.search(Mock(), '17-3')
        self.assertEqual([entry['id'] for entry in result['candidates']], [1])
        self.assertEqual(request.call_args.args[1]['levelKeyword'], 'wanted')

    def test_fetch_retains_existing_local_edits(self):
        target = self.root / 'strategy.json'
        document = {'stage_name': 'map', 'actions': [{'type': 'SkillDaemon'}]}
        with patch.object(copilot, 'request', return_value={'content': json.dumps(document)}):
            copilot.fetch(10, target)
            target.write_text('local edits', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'already exists'):
                copilot.fetch(10, target)
        self.assertEqual(target.read_text(), 'local edits')

    def test_gc_resolves_core_debug_and_keeps_budgets_separate(self):
        args = SimpleNamespace(command='gc', maa_debug_dir=None, keep=None, max_mb=None,
                               apply=False, screenshot_mb=1024, log_mb=256)
        with patch.object(commands.Settings, 'load', return_value=Mock(data=self.root / 'maa')):
            handled, result = commands.dispatch(args)
        self.assertTrue(handled)
        self.assertEqual(result['screenshot_mb'], 1024)
        self.assertEqual(result['log_mb'], 256)
        self.assertEqual(result['maa_debug_dir'], str(self.root / 'maa/debug'))
