import os
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock, patch

from maa_agent.artifacts import diagnostics
from maa_agent.battle import navigation, workflow
from maa_agent.execution import runner, runs

from tests.regression_helpers import CliTest, chain_settings, word


class ChainProgressTests(CliTest):
    def setUp(self):
        super().setUp()
        for module in (runner, runs, workflow):
            self.replace(module, 'RUNS', self.root / 'runs')
        for module in (runner, runs):
            self.replace(module, 'RUNTIME', self.root / 'runtime')
        self.stack.enter_context(patch.object(workflow, 'device_lock'))
        self.stack.enter_context(patch.object(workflow, 'retention_scope'))
        self.stack.enter_context(patch('maa_agent.artifacts.retention.retention_checkpoint'))
        self.stack.enter_context(patch.object(workflow.time, 'sleep'))
        self.vision = Mock()
        self.stack.enter_context(patch('maa_agent.device.vision.Vision', return_value=self.vision))
        self.manifest = self.save(self.root / 'story.json', [
            {'stage': 'ST-1', 'type': 'story'}, {'stage': 'ST-2', 'type': 'story'},
            {'stage': 'ST-3', 'type': 'story'}])

    def test_live_parent_is_discoverable_and_can_cancel_a_story_before_input(self):
        seen = []

        def open_story(code, **kwargs):
            active = runs.list_runs(kind='advance-chain', active=True)['runs']
            if active:
                parent = active[0]
                saved = runner.poll(parent['run_id'])
                seen.append((parent, saved))
                runner.request_cancel(runner.run_folder(parent['run_id']))
            return {'state': 'story_ready', 'stage_text': [code], 'words': [word('开始剧情', (980, 563, 110, 37))]}

        self.vision.open_stage.side_effect = open_story
        self.vision.observe.side_effect = [{'state': 'unknown'}, {'state': 'navigable_page'}] * 2
        result = workflow.advance_chain(self.settings, self.manifest, from_stage='ST-2')
        self.assertEqual(len(seen), 1)
        parent, live = seen[0]
        self.assertEqual(parent['progress']['current']['stage'], 'ST-2')
        self.assertEqual(live['progress']['current']['phase'], 'story')
        self.assertEqual(live['progress']['current']['run_id'], result['stages'][0]['run_id'])
        self.assertEqual(runner.poll(result['stages'][0]['run_id'])['handoff']['parent_run_id'], result['run_id'])
        self.assertFalse(self.vision.click_match.called)
        self.assertFalse(result['completed'])
        self.assertEqual(result['executor'], 'cancelled')
        self.assertEqual(result['skipped_stages'], ['ST-1'])
        status, final = self.invoke('poll', result['run_id'])
        self.assertEqual(status, 0)
        self.assertEqual([s['status'] for s in final['progress']['stages']], ['cancelled', 'skipped'])
        self.assertIsNone(final['progress']['current'])
        self.assertFalse(runs.list_runs(kind='advance-chain', active=True)['runs'])

    def battle(self):
        self.settings = chain_settings(self.root, {'main_01': '1-1'})
        self.save(self.root / 'one.json', {'stage_name': 'main_01', 'actions': [{'type': 'SkillDaemon'}]})
        self.vision.open_stage.return_value = {
            'state': 'stage_ready', 'stage_text': ['1-1'], 'sanity': 100, 'ap_cost': 5,
            'words': [word('演习', (940, 600, 66, 34)), word('开始行动', (1100, 600, 128, 34))]}
        return self.save(self.root / 'battle.json', [{'stage': '1-1', 'file': 'one.json'}])

    def test_poll_tracks_practice_and_real_and_retains_the_child(self):
        manifest = self.battle()
        observed = []

        def native(*args, **kwargs):
            parent = runs.list_runs(kind='advance-chain', active=True)['runs'][0]
            node = runner.poll(parent['run_id'])['progress']['current']
            observed.append((node['phase'], node.get('run_id')))
            return {'executor': 'completed'}

        cleared = {'state': 'settlement', 'stars': 3}
        ready = self.vision.open_stage.return_value
        self.vision.observe.side_effect = [ready, {'state': 'formation'}, cleared, cleared, {'state': 'navigable_page'}] * 2
        with patch.object(workflow, 'execute', side_effect=native):
            result = workflow.advance_chain(self.settings, manifest, skip_story=False)
        self.assertTrue(result['completed'], result)
        child_id = result['stages'][0]['run_id']
        self.assertEqual(observed, [('practice', child_id), ('real', child_id)])
        self.assertEqual(runner.poll(child_id)['context']['parent'], result['run_id'])
        final = runner.poll(result['run_id'])['progress']
        self.assertEqual(final['completed'], 1)
        self.assertEqual(final['stages'][0]['game_result'], 'full_clear')
        self.assertEqual(final['stages'][0]['practice_result'], 'full_clear')
        self.assertEqual([s['phase'] for s in final['stages'][0]['phases']],
                         ['opening', 'practice', 'practice_settlement', 'real', 'settlement', 'return'])

    def test_failure_evidence_includes_mid_run_shots_and_excludes_earlier_ones(self):
        self.replace(navigation, 'RUNS', self.root / 'runs')
        self.battle()
        start = datetime(2026, 12, 1, tzinfo=UTC)
        debug = self.settings.data / 'debug'
        debug.mkdir(parents=True)
        for name, delta in [('old', -5), ('current', 5)]:
            path = debug / f'{name}_raw.png'
            path.touch()
            os.utime(path, (start.timestamp() + delta,) * 2)
        self.vision.capture.return_value = {'path': 'failure.png'}
        self.vision.observe.return_value = {'state': 'navigable_page', 'words': [word('1-1')]}
        with patch.object(diagnostics, 'now') as clock:
            def failed_open(*args, **kwargs):
                clock.return_value = (start + timedelta(seconds=10)).isoformat()
                raise RuntimeError('failed after navigating')
            self.vision.open_stage.side_effect = failed_open
            for operation, args in [(navigation.navigate, ()), (workflow.advance_stage, (self.root / 'one.json',))]:
                with self.subTest(operation=operation.__name__):
                    self.vision.story_step.return_value = False
                    clock.return_value = start.isoformat()
                    result = operation(self.settings, '1-1', *args, vision=self.vision, owns_lock=True)
                    self.assertEqual(result['executor'], 'error')
                    self.assertEqual([s['path'] for s in result['evidence']['maa_shots']],
                                     [str(debug / 'current_raw.png')])

    def test_failed_practice_without_frames_keeps_result_and_actions_on_child_and_chain(self):
        manifest = self.battle()
        actions = [{'action': 'Deploy', 'target': '甲', 'elapsed_seconds': 3}]
        for summary in [None, {'frames_total': 0, 'recent_actions': actions}]:
            with self.subTest(summary=summary):
                self.vision.observe.side_effect = [self.vision.open_stage.return_value, {'state': 'formation'}]
                practice = {'executor': 'completed', 'game_result': 'partial_clear',
                            'after': {'state': 'settlement', 'stars': 2}}
                if summary:
                    practice['failure_frame_summary'] = summary
                with patch.object(workflow, 'run_phase', return_value=practice) as phase:
                    result = workflow.advance_chain(self.settings, manifest, skip_story=False)
                phase.assert_called_once()
                self.assertFalse(result['completed'])
                self.assertIn('practice_not_three_stars', result['error'])
                child = result['stages'][0]
                for row in (child, result, runner.poll(child['run_id']), runner.poll(result['run_id'])):
                    self.assertEqual(row['practice_diagnosis']['practice_result'], 'partial_clear')
                    self.assertEqual(row['practice_diagnosis']['recent_actions'], actions if summary else [])
                    self.assertNotIn('first_life_drop', row['practice_diagnosis'])

    def test_cancelling_running_practice_never_starts_real_battle(self):
        manifest = self.battle()
        self.vision.observe.side_effect = [self.vision.open_stage.return_value, {'state': 'formation'}]

        def native(*args, **kwargs):
            parent = runs.list_runs(kind='advance-chain', active=True)['runs'][0]
            runner.request_cancel(runner.run_folder(parent['run_id']))
            kwargs['on_tick']()
            return {'executor': 'completed'}

        with patch.object(workflow, 'execute', side_effect=native):
            result = workflow.advance_chain(self.settings, manifest, skip_story=False)
        self.assertEqual(result['executor'], 'cancelled')
        self.assertEqual([call.args[0]['text'] for call in self.vision.click_match.call_args_list], ['演习'])
        self.assertFalse(result['game_stopped'])
        self.assertEqual(result['progress']['stages'][0]['status'], 'cancelled')

    def test_non_three_star_clear_separates_executor_and_goal_and_skips_remaining(self):
        manifest = self.battle()
        self.save(manifest, [{'stage': '1-1', 'file': 'one.json'}, {'stage': '1-2', 'type': 'story'}])
        partial = {'state': 'settlement', 'stars': 2}
        self.vision.observe.side_effect = [self.vision.open_stage.return_value, {'state': 'formation'}, partial, partial]
        with patch.object(workflow, 'execute', return_value={'executor': 'completed'}):
            result = workflow.advance_chain(self.settings, manifest, skip_story=False, practice_first=False)
        status, parent = self.invoke('poll', result['run_id'])
        self.assertEqual(status, 0)
        self.assertFalse(parent['completed'])
        self.assertEqual(parent['progress']['completed'], 0)
        first, second = parent['progress']['stages']
        self.assertEqual((first['executor'], first['game_result'], first['status']),
                         ('completed', 'partial_clear', 'failed'))
        self.assertEqual(second['status'], 'skipped')
        self.assertNotIn('run_id', second)

    def test_native_timeout_is_visible_after_the_chain_returns(self):
        manifest = self.battle()
        self.vision.observe.side_effect = [self.vision.open_stage.return_value, {'state': 'formation'}]
        with patch.object(workflow, 'execute', return_value={'executor': 'timed_out'}):
            result = workflow.advance_chain(self.settings, manifest, skip_story=False)
        status, parent = self.invoke('poll', result['run_id'])
        self.assertEqual(status, 0)
        self.assertEqual(parent['executor'], 'timed_out')
        self.assertEqual(parent['progress']['stages'][0]['phase'], 'practice')
        self.assertEqual(parent['progress']['stages'][0]['status'], 'timed_out')
        self.assertFalse(runs.list_runs(kind='advance-chain', active=True)['runs'])

    def test_navigation_has_a_queryable_id_before_the_story_and_observes_parent_cancel(self):
        from maa_agent.battle import navigation
        self.replace(navigation, 'RUNS', workflow.RUNS)
        seen = []
        def arriving(*args, **kwargs):
            parent = runs.list_runs(kind='advance-chain', active=True)['runs'][0]
            node = parent['progress']['current']
            child = runner.poll(node['navigation_run_id'])
            seen.append((node['phase'], child['executor'], child['context']['parent']))
            runner.request_cancel(runner.run_folder(parent['run_id']))
            return {'state': 'story_ready'}

        self.vision.open_stage.side_effect = arriving
        self.vision.observe.return_value = {'state': 'home', 'words': []}
        self.save(self.root / 'route.json', [{'action': 'home'}])
        self.save(self.manifest, [{'stage': 'ST-1', 'type': 'story', 'navigation': 'route.json'}])
        result = workflow.advance_chain(self.settings, self.manifest)
        self.assertEqual(seen, [('navigation', 'running', result['run_id'])], result)
        self.assertEqual(result['executor'], 'cancelled')
        self.assertEqual(result['progress']['stages'][0]['phase'], 'navigation')
        self.assertFalse(self.vision.click_match.called)

    def test_story_return_timeout_is_reported_as_such_and_stops_the_chain(self):
        self.vision.open_stage.return_value = {
            'state': 'story_ready', 'stage_text': ['ST-1'],
            'words': [word('开始剧情', (1030, 600, 110, 37))]}
        with patch.object(workflow, 'dismiss_settlement', side_effect=TimeoutError('return_timeout')), \
                patch('maa_agent.artifacts.diagnostics.failure_evidence', return_value={}):
            result = workflow.advance_chain(self.settings, self.manifest)
        self.assertEqual(result['executor'], 'timed_out')
        self.assertEqual([n['status'] for n in result['progress']['stages']], ['timed_out', 'skipped', 'skipped'])
        self.assertEqual(self.vision.open_stage.call_count, 1)
