"""Exercise practice through the CLI with synthetic observations and a fake Core boundary."""
from pathlib import Path
from unittest.mock import Mock, patch

from maa_agent.battle import copilot, workflow
from maa_agent.execution import runner

from maa_agent import config
from tests.regression_helpers import word

from .strategy_fixture import StrategyFixture


def stage(code='1-7', practice='演习', **extra):
    return {'state': 'stage_ready', 'stage_text': [code], 'difficulty': 'standard',
            'words': [word(practice, (936, 594, 90, 44)), word('开始行动', (1105, 594, 130, 45))], **extra}


WIN = {'state': 'settlement', 'stars': 3}
LEAK = {'state': 'settlement', 'stars': 2}
FAIL = {'state': 'failure', 'outcome': 'failed'}
FORM = {'state': 'formation'}
BATTLE = {'state': 'in_battle'}


class PracticeTests(StrategyFixture):
    def setUp(self):
        super().setUp()
        self.add('第一位', attack=540)
        self.add('第二位', attack=510)
        self.add('第三位', attack=480)
        self.prepare()
        self.replace(runner, 'RUNS', config.RUNS)
        self.observe = Mock()
        self.vision = Mock()
        self.vision.observe = self.observe
        self.load = self.stack.enter_context(patch.object(config.Settings, 'load', return_value=self.settings))
        self.lock = self.stack.enter_context(patch('maa_agent.execution.ownership.device_lock'))
        self.stack.enter_context(patch('maa_agent.artifacts.retention.retention_scope'))
        self.stack.enter_context(patch('maa_agent.artifacts.retention.retention_checkpoint'))
        self.stack.enter_context(patch('maa_agent.device.vision.Vision', return_value=self.vision))
        self.stack.enter_context(patch('maa_agent.device.vision.wait'))
        self.stack.enter_context(patch('time.sleep'))
        self.stack.enter_context(patch.object(copilot, 'metadata', return_value=[{'code': '1-7', 'stageId': 'main_01-07'}]))
        self.stack.enter_context(patch.object(workflow, 'advance_stage', side_effect=AssertionError('no real path')))
        self.runs = []

        def execute(settings, task, folder, timeout, **options):
            params = task['tasks'][0]['params']
            self.runs.append((config.read_json(params['filename']), params, folder))
            return {'executor': 'completed'}

        self.core = self.stack.enter_context(patch.object(workflow, 'execute', side_effect=execute))

    def run_match(self, *args, full=True):
        return self.invoke('copilot', 'match', '1-7', '--file', self.plan, '--output-dir', self.output,
                           '--game-data', self.root, '--full' if full else '--compact', *args)

    def test_practice_can_only_start_after_an_explicit_flag_and_success_never_starts_real(self):
        self.assertEqual(self.run_match()[0], 0)
        self.load.assert_not_called()
        self.observe.side_effect = [stage(), stage(), FORM, WIN, WIN]
        code, result = self.run_match('--practice', '--attempts', '3')
        self.assertEqual(code, 0, result.get('error'))
        self.assertEqual((result['executor'], result['game_result']), ('completed', 'full_clear'))
        self.assertEqual(len(result['practice']['attempts']), 1)
        self.assertEqual(result['practice']['successful_file'], result['candidates'][0]['file'])
        self.assertEqual([call.args[0]['text'] for call in self.vision.click_match.call_args_list], ['演习'])
        self.vision.controller.post_click.assert_not_called()
        self.assertEqual(len(self.runs), 1)
        doc, params, folder = self.runs[0]
        self.assertEqual(doc['opers'][0]['name'], '第一位')
        self.assertEqual(params['support_unit_usage'], 0)
        self.assertFalse(params['use_sanity_potion'] or params['ignore_requirements'])
        self.assertTrue(params['formation'])
        self.assertTrue((folder / 'after.json').is_file())
        self.assertFalse((folder.parent / 'real').exists())
        self.lock.assert_called_once_with(self.settings, account='current')
        self.assertEqual(self.invoke('poll', result['run_id'])[1]['game_result'], 'full_clear')

    def test_practice_waits_out_update_banner_and_forwards_story_and_time_budget(self):
        banner = {**FORM, 'words': [word('即将进行闪断更新', (220, 20, 500, 36))]}
        self.observe.side_effect = [stage(), stage(), {'state': 'story'}, banner, FORM, WIN, WIN]
        code, result = self.run_match('--practice', '--timeout', '720', '--skip-story')
        self.assertEqual(code, 0, result)
        self.assertEqual(result['game_result'], 'full_clear')
        self.assertEqual(self.core.call_args.args[3], 720)
        self.vision.story_step.assert_called_once()
        self.core.call_args.kwargs['on_tick']()
        self.assertEqual(self.vision.story_step.call_count, 2)
        self.assertEqual([c.args[0]['text'] for c in self.vision.click_match.call_args_list], ['演习'])
        self.assertEqual(self.run_match('--skip-story')[0], 2)

    def test_hard_stage_notes_do_not_change_the_source_or_start_practice(self):
        for stage_code, expected in (('H13-2', '32/36'), ('H14-3', '仍需演习验证'), ('H16-4', '沙盘推演')):
            file = self.save(self.root / f'{stage_code}.json', {**config.read_json(self.plan), 'stage_name': stage_code})
            original = file.read_bytes()
            status, report = self.invoke('copilot', 'match', stage_code, '--file', file, '--output-dir', self.output,
                                         '--game-data', self.root, '--compact')
            self.assertEqual(status, 0, report)
            self.assertIn(expected, ''.join(report['field_notes']))
            self.assertTrue(report['candidates'])
            self.assertEqual(file.read_bytes(), original)
        self.core.assert_not_called()

    def test_attempts_require_separate_authorization_and_are_bounded(self):
        for args in [('--attempts', '2'), ('--practice', '--attempts', '0'), ('--practice', '--attempts', '4'),
                     ('--practice', '--inspect'), ('--practice', '--timeout', '0'), ('--prac',)]:
            with self.subTest(args=args):
                self.assertEqual(self.run_match(*args)[0], 2)
        self.load.assert_not_called()

    def test_failed_practice_and_two_star_results_allow_a_different_squad_after_rechecking_stage(self):
        self.observe.side_effect = [
            stage(), stage(), FORM, FAIL, FAIL, FAIL,
            stage(), stage(), FORM, LEAK, LEAK, LEAK,
            stage(), stage(), FORM, WIN, WIN]
        code, result = self.run_match('--practice', '--attempts', '3')
        self.assertEqual(code, 0, result.get('error'))
        self.assertEqual([doc['opers'][0]['name'] for doc, _, _ in self.runs], ['第一位', '第二位', '第三位'])
        self.assertEqual([a['game_result'] for a in result['practice']['attempts']], ['failed', 'partial_clear', 'full_clear'])
        self.assertEqual([c.args[0]['text'] for c in self.vision.click_match.call_args_list], ['演习'] * 3)
        self.assertEqual(self.vision.controller.post_click.call_count, 2)
        self.assertTrue(all(c.args[0] < 900 for c in self.vision.controller.post_click.call_args_list))
        self.assertEqual(config.read_json(result['report_file'])['practice'], result['practice'])

    def test_only_one_try_by_default_and_no_settlement_input_when_exhausted(self):
        self.observe.side_effect = [stage(), stage(), FORM, FAIL, FAIL]
        code, result = self.run_match('--practice', full=False)
        self.assertEqual(code, 1, result)
        self.assertEqual(result['game_result'], 'failed')
        self.assertEqual(len(result['practice']['attempts']), 1)
        self.vision.controller.post_click.assert_not_called()
        self.assertEqual(self.invoke('poll', result['run_id'])[0], 0)

    def test_failure_followed_by_zero_star_settlement_preserves_the_loss(self):
        for stars in (0, None):
            with self.subTest(stars=stars):
                final = {'state': 'settlement', 'stars': stars, 'recognized_text': '行动结束'}
                self.observe.side_effect = [stage(), stage(), FORM, FAIL, final]
                code, result = self.run_match('--practice')
                self.assertEqual(code, 1, result.get('error'))
                self.assertEqual((result['executor'], result['game_result']), ('completed', 'failed'))
                self.assertEqual(result['after']['state'], 'settlement')
                self.assertEqual(result['practice']['attempts'][0]['game_result'], 'failed')
                self.vision.controller.post_click.assert_not_called()

    def test_blocked_retry_keeps_confirmed_loss_and_reports_intervention(self):
        faded = {'state': 'settlement', 'stars': None}
        self.observe.side_effect = [stage(), stage(), FORM, FAIL, faded, faded]
        code, result = self.run_match('--practice', '--attempts', '2')
        self.assertEqual((code, result['game_result']), (3, 'failed'))
        self.assertIn('practice_loss_not_verified', result['error'])
        self.assertEqual([a['game_result'] for a in result['practice']['attempts']], ['failed'])
        self.assertEqual(self.invoke('poll', result['run_id'])[1]['game_result'], 'failed')
        self.vision.controller.post_click.assert_not_called()
        self.core.assert_called_once()

    def test_untrusted_direct_inputs_and_uncertain_roster_block_before_device_setup(self):
        for unsafe in [{'type': 'Click', 'rect': [1100, 600, 20, 20]},
                       {'type': 'Deploy', 'name': '未定义', 'location': [3, 2]}]:
            self.strategy(actions=[self.deploy, unsafe])
            status, result = self.run_match('--practice')
            self.assertEqual(status, 3, result.get('error'))
            self.assertTrue(result['candidates'][0]['practice_blockers'])
            self.assertFalse(result['practice']['attempts'])
        self.strategy()
        self.prepare(complete=False)
        self.assertEqual(self.run_match('--practice')[0], 3)
        self.load.assert_not_called()

    def test_no_input_on_missing_merged_unstable_or_wrong_stage_button(self):
        shifted = stage()
        shifted['words'][0]['box'][0] += 14
        merged = stage(words=[word('演习 开始行动 -6', (954, 621, 300, 55))])
        for pages in [[stage(practice='演习券')], [stage(practice='演习 开始行动')], [merged], [stage(), merged],
                      [stage(), stage(code='1-8')], [stage(), shifted],
                      [stage(difficulty='adverse')], [BATTLE], [FORM]]:
            with self.subTest(pages=pages):
                self.observe.side_effect = pages
                code, result = self.run_match('--practice', '--attempts', '3')
                self.assertNotEqual(code, 0, result.get('error'))
                self.vision.click_match.assert_not_called()
                self.core.assert_not_called()

    def test_practice_only_aborts_on_sanity_prompt_unknown_result_or_changed_failure(self):
        for tail in [[{'state': 'sanity_prompt'}], [FORM, WIN, {'state': 'unknown'}],
                     [FORM, FAIL, FAIL, WIN], [FORM, LEAK, LEAK, stage()]]:
            self.observe.side_effect = [stage(), stage(), *tail]
            self.core.reset_mock()
            self.vision.click_match.reset_mock()
            code, result = self.run_match('--practice', '--attempts', '3')
            self.assertNotEqual(code, 0, result)
            self.assertLessEqual(self.core.call_count, 1)
            self.vision.controller.post_click.assert_not_called()
            self.vision.click_match.assert_called_once()

    def test_cli_failure_cannot_authorize_a_second_practice(self):
        for executor in ('failed', 'cancelled', 'timed_out'):
            self.observe.side_effect = [stage(), stage(), FORM, FAIL, FAIL]
            self.core.reset_mock()
            self.core.side_effect = [{'executor': executor}]
            code, result = self.run_match('--practice', '--attempts', '3')
            self.assertEqual(code, 1)
            self.assertEqual(result['executor'], executor)
            self.core.assert_called_once()
            self.vision.controller.post_click.assert_not_called()

    def test_verify_again_before_retry_and_abort_if_account_or_stage_changes(self):
        self.observe.side_effect = [stage(), stage(), FORM, FAIL, FAIL, FAIL, stage(code='1-8')]
        code, result = self.run_match('--practice', '--attempts', '3')
        self.assertEqual(code, 3, result.get('error'))
        self.assertEqual(result['game_result'], 'failed')
        self.core.assert_called_once()
        self.vision.click_match.assert_called_once()

    def test_cancel_parent_during_retry_evidence_avoids_any_more_clicks(self):
        frames = iter([stage(), stage(), FORM, FAIL, FAIL, FAIL])

        def observe(**kw):
            if kw.get('name') == 'retry-evidence':
                (Path(kw['evidence_dir']).parent / 'cancel').touch()
            return next(frames)

        self.observe.side_effect = observe
        status, result = self.run_match('--practice', '--attempts', '3')
        self.assertNotEqual(status, 0)
        self.assertEqual(result['executor'], 'cancelled')
        self.core.assert_called_once()
        self.vision.controller.post_click.assert_not_called()

    def test_overlap_with_start_and_a_mutated_account_fail_before_the_next_input(self):
        merged = stage()
        merged['words'][0]['box'] = merged['words'][1]['box']
        self.observe.side_effect = [merged, merged, FORM, WIN, WIN]
        self.assertEqual(self.run_match('--practice')[0], 3)
        self.vision.click_match.assert_not_called()
        frames = iter([stage(), stage(), FORM, FAIL, FAIL, FAIL])

        def changed(**kw):
            if kw.get('name') == 'retry-evidence':
                self.save(self.roster, {'account': {'key': 'other'}, 'operators': []})
            return next(frames)

        self.observe.side_effect = changed
        status, result = self.run_match('--practice', '--attempts', '3')
        self.assertEqual(status, 3, result.get('error'))
        self.core.assert_called_once()
        self.vision.controller.post_click.assert_not_called()
