import json
import os
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from maa_agent.accounts import currency, daily
from maa_agent.artifacts import evidence, retention
from maa_agent.device.recognition.prompts import modal_target
from maa_agent.device.recognition.sanity import home_sanity_extended_roi
from maa_agent.device.state import interpret
from maa_agent.device.vision import Vision
from maa_agent.execution import core, runner, runs
from maa_agent.execution import native as native_core
from maa_agent.managed import overlays, recovery

from tests.regression_helpers import IsolatedTest, word


class ResumeAndOcrTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.resource = self.root / 'resource'
        self.save(self.resource / 'tasks/Roguelike/base.json', {'Roguelike@Begin': {'next': [
            'Roguelike@Abandon', 'Roguelike@ExitThenAbandon', 'CloseAnnos#next']}})
        self.settings = SimpleNamespace(resource_root=lambda: self.resource, data=self.root / 'data')

    def test_resume_leaf_keeps_native_recognition_conditions(self):
        overlay = overlays.resume_overlay(self.settings, self.root, 'JieGarden')
        tasks = json.loads((overlay / 'resource/tasks.json').read_text())
        for prefix in ('', 'JieGarden@'):
            for name in ('Roguelike@Abandon', 'Roguelike@ExitThenAbandon', 'Roguelike@ExitThenAbandon_ToHardest'):
                original = {'algorithm': 'MatchTemplate', 'template': 'native.png', 'roi': [1, 2, 3, 4], 'action': 'ClickSelf'}
                effective = {**original, **tasks[prefix + name]}
                self.assertEqual(effective['algorithm'], 'MatchTemplate')
                self.assertEqual(effective['template'], 'native.png')
                self.assertEqual(effective['roi'], [1, 2, 3, 4])
                self.assertEqual(effective['action'], 'DoNothing')

    def test_begin_and_continue_keep_native_popup_routes(self):
        overlay = overlays.resume_overlay(self.settings, self.root, 'JieGarden')
        tasks = json.loads((overlay / 'resource/tasks.json').read_text())
        for name in ('JieGarden@Roguelike@Begin', 'JieGarden@Roguelike@Continue'):
            self.assertIn('JieGarden@CloseAnnos#next', tasks[name]['next'])

    def test_supplies_modal_uses_the_native_close_rectangle(self):
        words = [word('今日配给', (560, 70, 160, 40))]
        observation = {**interpret(words), 'words': words}
        self.assertEqual(observation['state'], 'daily_supplies')
        self.assertEqual(modal_target(observation)['box'], [1000, 1, 270, 340])

    def test_supply_label_outside_modal_region_keeps_state(self):
        words = [word('今日配给', (900, 400, 160, 40))]
        self.assertNotEqual(interpret(words)['state'], 'daily_supplies')
        self.assertEqual(interpret([word('今日配给', (560, 70, 160, 40))], {'battle': True})['state'], 'in_battle')

    def test_split_supply_title_uses_the_same_state_and_action_matcher(self):
        words = [word('今日', (560, 70, 70, 40)), word('配给', (635, 70, 70, 40))]
        observation = {**interpret(words), 'words': words}
        self.assertEqual(observation['state'], 'daily_supplies')
        self.assertEqual(modal_target(observation)['box'], [1000, 1, 270, 340])

    def test_resume_recovery_closes_supply_then_preserves_home(self):
        vision = Mock()
        words = [word('今日配给', (560, 70, 160, 40))]
        vision.observe.side_effect = [{'state': 'daily_supplies', 'words': words}, {'state': 'home', 'words': []}]
        with patch.object(recovery.time, 'sleep'), patch.object(retention, 'retention_checkpoint'):
            result = recovery.recover(self.settings, vision=vision, owns_lock=True, folder=self.root / 'recovery')
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual(result['actions'], ['daily_supplies'])
        self.assertTrue(result['recovered'])
        vision.click_match.assert_called_once()

    def test_home_navigation_handles_supplies_with_a_verified_target(self):
        vision = Vision.__new__(Vision)
        vision.settings = self.settings
        vision.observe = Mock(side_effect=[{'state': 'daily_supplies', 'words': [word('今日配给', (560, 70, 160, 40))]},
                                          {'state': 'home'}])
        vision.click_match = Mock()
        with patch('maa_agent.device.vision.time.sleep'):
            self.assertEqual(vision.home()['state'], 'home')
        self.assertEqual(vision.click_match.call_args.args[0]['box'], [1000, 1, 270, 340])

    def test_monthly_calendar_requires_signed_supply_and_month_title(self):
        labels = [word('月卡配给'), word('已签到', (960, 520, 90, 30))]
        for title in ('一月签到', '十月签到', '十一月签到', '十二月签到', '12月签到'):
            words = [word(title, (108, 55, 180, 40)), *labels]
            self.assertEqual(interpret(words)['state'], 'monthly_sign_in')
            self.assertEqual(interpret(words, {'battle': True})['state'], 'in_battle')
        for partial in (labels, words[:2], words[::2], [word('十二月签到'), *labels]):
            self.assertNotEqual(interpret(partial)['state'], 'monthly_sign_in')
            self.assertIsNone(modal_target({'state': 'monthly_sign_in', 'words': partial}))

    def test_cross_day_calendar_closes_once_then_waits_for_announcement(self):
        words = [word('十二月', (90, 90, 90, 40)), word('签到', (185, 90, 60, 40)), word('月卡配给（已签到）')]
        calendar = {**interpret(words), 'words': words}
        for direct in (False, True):
            clock = [0.]
            frames = [{'state': 'data_sync_prompt', 'words': [word('确认', (760, 480, 80, 30))]},
                      {'state': 'daily_supplies', 'words': [word('今日配给', (560, 70, 160, 40))]},
                      calendar, calendar, {'state': 'home'},
                      {'state': 'announcement', 'matches': {'announcement_close': {'box': [1175, 40, 58, 58]}}}]
            vision = Vision.__new__(Vision)
            vision.observe = Mock(side_effect=lambda frames=frames, **kwargs: frames.pop(0) if frames else {'state': 'home'})
            vision.click_match = Mock()
            def sleep(seconds, clock=clock):
                clock[0] += seconds

            with patch.object(recovery.time, 'monotonic', side_effect=lambda clock=clock: clock[0]), \
                    patch.object(recovery.time, 'sleep', side_effect=sleep):
                if direct:
                    self.assertEqual(vision.home()['state'], 'home')
                else:
                    result = recovery.recover(self.settings, 'home', vision=vision, owns_lock=True, folder=self.root / 'home')
                    self.assertTrue(result['recovered'])
                    self.assertEqual(result['actions'], ['data_sync_prompt', 'daily_supplies', 'monthly_sign_in', 'announcement'])
            self.assertEqual(vision.click_match.call_count, 4)
            self.assertEqual(vision.click_match.call_args_list[2].args[0]['box'], [1200, 53, 30, 30])

    def test_visible_supply_overlay_takes_precedence_over_calendar_behind_it(self):
        words = [word('十二月签到', (108, 55, 180, 40)), word('月卡配给（已签到）'),
                 word('今日配给', (560, 70, 160, 40))]
        self.assertEqual(interpret(words)['state'], 'daily_supplies')
        self.assertIsNone(modal_target({'state': 'monthly_sign_in', 'words': words}))

    @staticmethod
    def _cross_day_prompts():
        words = [word('十二月签到', (108, 55, 180, 40)), word('月卡配给（已签到）')]
        calendar = {**interpret(words), 'words': words}
        supplies = {'state': 'daily_supplies', 'words': [word('今日配给', (560, 70, 160, 40))]}
        sync = {'state': 'data_sync_prompt', 'words': [word('确认', (760, 480, 80, 30))]}
        announcement = {'state': 'announcement', 'matches': {'announcement_close': {'box': [1175, 40, 58, 58]}}}
        return sync, calendar, supplies, announcement

    def test_signed_calendar_reopens_only_after_verified_supplies(self):
        sync, calendar, supplies, announcement = self._cross_day_prompts()
        for direct in (False, True):
            clock = [0.]
            frames = [sync, calendar, calendar, supplies, supplies, calendar, calendar, announcement]
            vision = Vision.__new__(Vision)
            vision.observe = Mock(side_effect=lambda frames=frames, **kw: frames.pop(0) if frames else {'state': 'home'})
            vision.click_match = Mock()
            def sleep(seconds, clock=clock):
                clock[0] += seconds

            with self.subTest(direct=direct), patch.object(recovery.time, 'monotonic', side_effect=lambda clock=clock: clock[0]), \
                    patch.object(recovery.time, 'sleep', side_effect=sleep):
                if direct:
                    self.assertEqual(vision.home()['state'], 'home')
                else:
                    result = recovery.recover(self.settings, 'resume', 'Mizuki', vision=vision, owns_lock=True,
                                              folder=self.root / 'reset', timeout=90)
                    self.assertTrue(result['recovered'], result)
                    self.assertEqual(result['actions'], ['data_sync_prompt', 'monthly_sign_in', 'daily_supplies',
                                                         'monthly_sign_in', 'announcement'])
                self.assertEqual([call.args[0]['box'] for call in vision.click_match.call_args_list],
                                 [[760, 480, 80, 30], [1200, 53, 30, 30], [1000, 1, 270, 340],
                                  [1200, 53, 30, 30], [1175, 40, 58, 58]])

    def test_cross_day_last_action_allows_home_verification_but_no_seventh_input(self):
        sync, calendar, supplies, announcement = self._cross_day_prompts()
        for goal, last in (('resume', {'state': 'home'}), ('home', {'state': 'home'}), ('resume', announcement)):
            vision = Mock()
            frames = [sync, calendar, supplies, calendar, announcement, {'state': 'reward'}]
            vision.observe.side_effect = lambda last=last, frames=frames, **kw: frames.pop(0) if frames else last
            with self.subTest(goal=goal, last=last['state']), patch('maa_agent.device.vision.wait'), \
                    patch.object(recovery.time, 'monotonic', side_effect=range(140)), patch.object(recovery.time, 'sleep'):
                result = recovery.recover(self.settings, goal, vision=vision, owns_lock=True,
                                          folder=self.root / 'last-action', timeout=90)
                self.assertEqual(vision.click_match.call_count, 5)
                vision.controller.post_click.assert_called_once_with(640, 650)
                if last['state'] == 'home':
                    self.assertTrue(result['recovered'], result.get('error'))
                else:
                    self.assertIn('recovery_limit', result['error'])

    def test_recover_cli_timeout_for_all_goals_and_retained_theme(self):
        import argparse

        from maa_agent import commands
        parser = argparse.ArgumentParser()
        commands.add_commands(parser.add_subparsers(dest='command'))
        with patch.object(commands.Settings, 'load', return_value=self.settings), \
                patch.object(recovery, 'finished_context', return_value='Sami'), patch.object(recovery, 'recover') as run:
            commands.dispatch(parser.parse_args(['recover']))
            self.assertEqual(run.call_args.kwargs['timeout'], 40)
            self.assertTrue(run.call_args.kwargs['allow_formation_return'])
            commands.dispatch(parser.parse_args(['recover', '--goal', 'home']))
            self.assertFalse(run.call_args.kwargs.get('allow_formation_return'))
            for goal in ('resume', 'home', 'settlement'):
                commands.dispatch(parser.parse_args(['recover', '--goal', goal, '--timeout', '90', '--from-run', 'prior']))
                run.assert_called_with(self.settings, goal, 'Sami', timeout=90, finished_exploration=True)
            with self.assertRaisesRegex(ValueError, 'positive'):
                commands.dispatch(parser.parse_args(['recover', '--timeout', '0']))

    def test_home_navigation_uses_remaining_recovery_budget(self):
        clock, vision = [0.], Mock()
        def observe(**kwargs):
            clock[0] += 12
            return {'state': 'navigable_page', 'matches': {'menu': True}}
        vision.observe.side_effect = observe
        vision.home.return_value = {'state': 'home'}
        with patch.object(recovery.time, 'monotonic', side_effect=lambda: clock[0]):
            recovery.recover(self.settings, 'home', vision=vision, owns_lock=True, timeout=90, folder=self.root / 'home')
        self.assertEqual(vision.home.call_args.kwargs['timeout'], 78)

    def test_orundum_roi_stops_before_the_measured_plus_button(self):
        x, y, width, height = currency.FIELDS['orundum']['roi']
        self.assertLess(x + width, 981)
        self.assertGreater(x + width, 976)
        self.assertGreater(y, 35)
        self.assertGreaterEqual(y + height, 81)

    def test_fused_high_confidence_full_frame_value_requires_regional_read(self):
        raw = word('956580', (881, 34, 132, 53), score=.99)
        result = currency.observations([raw], 'fixture')['orundum']
        self.assertIsNone(result['value'])
        self.assertTrue(result['has_numeric_hint'])
        self.assertEqual(result['excluded_readings'][0]['reason'], 'outside_digits_roi')

    def test_digit_crop_readings_resolve_original_tenfold_conflict(self):
        words = [word('95658', (876, 37, 138, 51), score=.99998, source='home_currency_ocr', read_pass='normal'),
                 word('956580', (876, 34, 138, 57), score=.995035, source='home_currency_ocr', read_pass='contrast')]
        words.extend(word('95658', (891, 48, 86, 34), score=.96, source='home_currency_ocr', read_pass=mode)
                     for mode in ('normal', 'contrast'))
        result = currency.observations(words, 'fixture')['orundum']
        self.assertEqual(result['value'], 95658)
        self.assertEqual(len(result['excluded_readings']), 2)

    def test_real_trailing_zero_is_retained_when_its_box_is_inside_digit_region(self):
        words = [word('946880', (882, 44, 94, 36), score=.99)]
        self.assertEqual(currency.observations(words, 'fixture')['orundum']['value'], 946880)

    def test_clock_digits_stay_outside_currency_region(self):
        words = [word('08', (895, 27, 21, 8)), word('95658', (891, 48, 86, 34))]
        self.assertEqual(currency.observations(words, 'fixture')['orundum']['value'], 95658)

    def test_tiny_contrast_fragment_does_not_veto_a_full_sized_orundum_reading(self):
        good = word('123456', (876, 39, 101, 48), .99999, source='home_currency_ocr', read_pass='normal')
        plus = word('123456+', (868, 35, 145, 52), .93)
        tiny = word('1', (891, 77, 11, 7), .9877, source='home_currency_ocr', read_pass='contrast')
        row = currency.observations([plus, good, tiny], 'fixture')['orundum']
        self.assertEqual(row['value'], 123456)
        self.assertEqual(row['excluded_readings'][-1]['reason'], 'undersized_digits')
        self.assertIsNone(currency.observations([tiny], 'fixture')['orundum']['value'])
        other = word('1', (940, 44, 16, 34), .99, source='home_currency_ocr', read_pass='contrast')
        self.assertIsNone(currency.observations([plus, good, other], 'fixture')['orundum']['value'])
        self.assertEqual(currency.observations([other], 'fixture')['orundum']['value'], 1)

    def test_conflicting_local_sanity_reads_trigger_complete_region(self):
        words = [word('理智/210', (778, 230, 103, 33)), word('90', (791, 132, 88, 86)),
                 word('0', source='home_sanity_value_ocr'), word('90', source='home_sanity_value_ocr')]
        self.assertIsNotNone(home_sanity_extended_roi(words))

    def test_home_number_rechecks_share_one_frame_and_send_zero_inputs(self):
        class Frame:
            shape = (720, 1280, 3)
        frame = Frame()
        words = [word('公开招募', (900, 450, 170, 40)), word('干员寻访', (1100, 450, 170, 40)),
                 word('仓库', (1100, 590, 170, 40)), word('理智/210', (778, 230, 103, 33)),
                 word('90', (791, 132, 88, 86)), word('956580', (881, 34, 132, 53))]
        vision = Vision.__new__(Vision)
        vision.templates = {}
        vision.settings = self.settings
        vision.controller = Mock()
        vision.controller.post_screencap.return_value = SimpleNamespace(done=True, succeeded=True, get=lambda: frame)
        vision.recognize = Mock(return_value=SimpleNamespace(raw_detail={'all': words}))
        observed = []
        def read(roi, contrast=False, image=None):
            self.assertIs(image, frame)
            observed.append(list(roi))
            if list(roi) == currency.FIELDS['orundum']['roi']:
                return [word('95658', (891, 48, 86, 34))]
            if roi[0] > 800:
                return [word('90' if contrast else '0', (806, 140, 70, 70))]
            return [word('90', (790, 140, 90, 70), score=.96)]
        vision.read_words = Mock(side_effect=read)
        with patch.dict('sys.modules', {'maa.pipeline': SimpleNamespace(JOCR=lambda **kw: kw), 'PIL': SimpleNamespace(Image=Mock())}), \
                patch.object(retention, 'retention_checkpoint'):
            result = vision.observe(save=False)
        self.assertEqual(result['sanity'], 90)
        self.assertEqual(result['currencies']['orundum'], 95658)
        self.assertIn(currency.FIELDS['orundum']['roi'], observed)
        vision.controller.post_screencap.assert_called_once()
        vision.controller.post_click.assert_not_called()


class DailyAndArchiveTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.replace(daily, 'ROOT', self.root)
        self.replace(daily, 'RUNS', self.root / 'runs')
        self.replace(runs, 'RUNS', self.root / 'runs')
        self.replace(runs, 'RUNTIME', self.root / 'runtime')
        self.replace(runner, 'RUNS', self.root / 'runs')
        self.replace(runner, 'RUNTIME', self.root / 'runtime')
        self.stack.enter_context(patch.object(daily, 'device_lock', side_effect=lambda settings: nullcontext()))
        self.stack.enter_context(patch.object(daily, 'retention_scope', side_effect=lambda *args: nullcontext()))
        self.stack.enter_context(patch.object(retention, 'retention_checkpoint'))

    def test_daily_defaults_match_the_existing_harvest_sequence(self):
        tasks = daily.task_plan()
        self.assertEqual([task['type'] for task in tasks], ['Recruit', 'Infrast', 'Mall', 'Award'])
        self.assertFalse(tasks[2]['params']['credit_fight'])
        self.assertFalse(tasks[1]['params']['continue_training'])
        self.assertNotIn('Training', tasks[1]['params']['facility'])

    def test_local_default_plan_has_priority_and_is_preserved(self):
        source = self.save(self.root / 'config/tasks/daily-no-fight.json', {'tasks': [
            {'type': 'Mall', 'params': {'shopping': False, 'credit_fight': True}}]})
        original = source.read_bytes()
        tasks = daily.task_plan()
        self.assertFalse(tasks[0]['params']['shopping'])
        self.assertFalse(tasks[0]['params']['credit_fight'])
        self.assertEqual(source.read_bytes(), original)

    def test_generic_fight_task_is_rejected_before_device_acquisition(self):
        source = self.save(self.root / 'bad.json', {'tasks': [{'type': 'Fight', 'params': {}}]})
        with patch.object(daily, 'device_lock', side_effect=AssertionError('device acquired')):
            with self.assertRaises(ValueError):
                daily.daily(self.settings, source)

    def test_training_and_dynamic_variants_stay_outside_daily_plan(self):
        for task in ({'type': 'Infrast', 'params': {'facility': ['Training']}},
                     {'type': 'Infrast', 'params': {'mode': 100, 'facility': ['Mfg']}},
                     {'type': 'Recruit', 'variants': []}):
            source = self.save(self.root / 'bad.json', {'tasks': [task]})
            with self.subTest(task=task), self.assertRaises(ValueError):
                daily.task_plan(source)

    def test_disabled_harvest_task_keeps_its_enable_semantics(self):
        source = self.save(self.root / 'daily.json', {'tasks': [
            {'type': 'Recruit', 'enabled': False}, {'type': 'Award', 'params': {'award': True}}]})
        self.assertEqual([task['type'] for task in daily.task_plan(source)], ['Award'])

    def test_daily_archives_home_summaries_and_uses_parent_cancellation(self):
        current = Mock()
        current.home.side_effect = [{'state': 'home', 'sanity': 50, 'currencies': {'orundum': 95658}},
                                    {'state': 'home', 'sanity': 51, 'currencies': {'orundum': 96258}}]
        native = {'executor': 'completed', 'diagnostic_evidence': {'shot_now': {'path': 'diagnostic.png'}},
                  'events': [{'message': 10002, 'body': {'taskchain': 'Recruit'}}]}
        with patch('maa_agent.device.vision.Vision', return_value=current), patch.object(daily, 'execute_core', return_value=native) as execute:
            result = daily.daily(self.settings)
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual(result['summary']['before']['sanity'], 50)
        self.assertEqual(result['summary']['after']['currencies']['orundum'], 96258)
        self.assertEqual(result['diagnostic_evidence']['shot_now']['path'], 'diagnostic.png')
        self.assertEqual(result['completed_taskchains'], ['Recruit'])
        self.assertNotIn('events', result['native'])
        self.assertEqual(execute.call_args.args[2].name, 'native')
        self.assertEqual(execute.call_args.kwargs['cancel_paths'], (Path(result['evidence_dir']) / 'cancel',))
        self.assertTrue((Path(result['evidence_dir']) / 'request.json').is_file())
        self.assertEqual(runs.list_runs('daily')['runs'][0]['run_id'], result['run_id'])

    def test_cancellation_after_native_completion_skips_home_input(self):
        current = Mock()
        current.home.return_value = {'state': 'home', 'sanity': 50}
        def execute(settings, tasks, folder, timeout, cancel_paths):
            cancel_paths[0].touch()
            return {'executor': 'completed'}
        with patch('maa_agent.device.vision.Vision', return_value=current), patch.object(daily, 'execute_core', side_effect=execute):
            result = daily.daily(self.settings)
        self.assertEqual(result['executor'], 'cancelled')
        self.assertEqual(current.home.call_count, 1)
        self.assertIsNone(result['summary']['after'])

    def test_daily_timeout_error_precedes_any_device_input(self):
        for timeout in (0, -1, float('inf')):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                daily.daily(self.settings, timeout=timeout)

    def test_archive_preserves_executor_and_all_existing_records(self):
        folder = self.root / 'runs' / ('a' * 32)
        self.save(folder / 'request.json', {'context': {'kind': 'fight'}})
        self.save(folder / 'result.json', {'executor': 'running'})
        (folder / 'cli.log').write_text('existing diagnostic')
        before = {name: (folder / name).read_bytes() for name in ('request.json', 'result.json', 'cli.log')}
        result = runs.archive_run(folder.name, 'confirmed historical interruption')
        self.assertTrue(result['record_only'])
        self.assertFalse(result['process_stopped'])
        self.assertEqual(runs.list_runs(active=True)['runs'], [])
        saved = runs.list_runs()['runs'][0]
        self.assertEqual(saved['executor'], 'running')
        self.assertTrue(saved['archived'])
        self.assertEqual(before, {name: (folder / name).read_bytes() for name in before})
        self.assertFalse((folder / 'cancel').exists())

    def test_unknown_record_archive_is_a_parameter_error(self):
        with self.assertRaises(ValueError):
            runs.archive_run('b' * 32)

    def test_archive_cli_keeps_the_original_executor_record(self):
        folder = self.root / 'runs' / ('c' * 32)
        self.save(folder / 'request.json', {'context': {'kind': 'fight'}})
        self.save(folder / 'result.json', {'executor': 'running'})
        environment = dict(os.environ, MAA_AGENT_RUNS_DIR=str(self.root / 'runs'), MAA_AGENT_RUNTIME_DIR=str(self.root / 'runtime'))
        result = subprocess.run([sys.executable, '-m', 'maa_agent', 'runs', 'archive', folder.name],
                                env=environment, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(json.loads(result.stdout)['record_only'])
        self.assertEqual(json.loads((folder / 'result.json').read_text())['executor'], 'running')


class EvidenceRoleTests(IsolatedTest):
    def test_native_and_poll_read_the_same_pending_capture(self):
        folder = self.root / 'run'
        capture = {'shot_now': {'path': 'late.png'}}
        self.save(folder / 'failure-evidence.json', capture)
        for status, key in [('completed', 'diagnostic_evidence'), ('failed', 'evidence')]:
            pending = {'executor': status, 'evidence': {'status': 'pending'}}
            self.save(folder / 'result.json', pending)
            self.save(folder / 'native-result.json', pending)
            with patch.object(runner, 'run_folder', return_value=folder):
                for result in (core._read_execution(folder), runner.poll('abc')):
                    self.assertEqual(result[key], capture)
                    self.assertEqual(result['executor'], status)

    def test_native_subtask_retry_capture_is_diagnostic_after_success(self):
        instance = native_core.NativeSession(self.settings, self.root)
        instance.connection_log = Mock()
        instance.lib, instance.handle = Mock(), 1
        instance.lib.AsstAppendTask.return_value = 1
        instance.lib.AsstRunning.return_value = False
        instance.lib.AsstGetVersion.return_value = b'fixture'
        def start(handle):
            instance._receive(20000, b'{"subtask":"FixtureFallback"}', None)
            instance._receive(3, b'{"finished_tasks":[1]}', None)
            return True
        instance.lib.AsstStart.side_effect = start
        instance._capture_failure = Mock(return_value={'shot_now': {'path': 'transient.png'}})
        result = instance.execute([{'type': 'Fight'}], self.root)
        self.assertEqual(result['executor'], 'completed')
        self.assertNotIn('evidence', result)
        self.assertEqual(result['diagnostic_evidence']['shot_now']['path'], 'transient.png')

    def test_successful_executor_retains_capture_as_diagnostics(self):
        capture = {'shot_now': {'path': 'failure.png'}}
        result = evidence.attach_evidence({'executor': 'completed'}, capture)
        self.assertNotIn('evidence', result)
        self.assertIs(result['diagnostic_evidence'], capture)

    def test_failure_keeps_primary_evidence(self):
        capture = {'shot_now': {'path': 'failure.png'}}
        for result in ({'executor': 'failed'}, {'executor': 'completed', 'game_result': 'failed'},
                       {'executor': 'completed', 'error': 'goal fixture error'}):
            self.assertIs(evidence.attach_evidence(result, capture)['evidence'], capture)

    def test_successful_poll_keeps_legacy_capture_out_of_primary_failure_field(self):
        folder = self.root / 'run'
        self.save(folder / 'result.json', {'executor': 'completed', 'evidence': {'shot_now': {'path': 'legacy.png'}}})
        with patch.object(runner, 'run_folder', return_value=folder):
            result = runner.poll('a' * 32)
        self.assertNotIn('evidence', result)
        self.assertEqual(result['diagnostic_evidence']['shot_now']['path'], 'legacy.png')

    def test_pending_capture_can_finish_without_changing_success(self):
        folder = self.root / 'run'
        self.save(folder / 'result.json', {'executor': 'completed', 'diagnostic_evidence': {'status': 'pending'}})
        self.save(folder / 'failure-evidence.json', {'shot_now': {'path': 'late.png'}})
        with patch.object(runner, 'run_folder', return_value=folder):
            result = runner.poll('a' * 32)
        self.assertNotIn('evidence', result)
        self.assertEqual(result['diagnostic_evidence']['shot_now']['path'], 'late.png')

    def test_core_reader_classifies_native_success_capture(self):
        self.save(self.root / 'native-result.json', {'executor': 'completed', 'event_count': 0})
        self.save(self.root / 'failure-evidence.json', {'shot_now': {'path': 'captured.png'}})
        result = core._read_execution(self.root)
        self.assertEqual(result['diagnostic_evidence']['shot_now']['path'], 'captured.png')
        self.assertNotIn('evidence', result)
