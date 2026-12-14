import argparse
import io
import json
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from maa_agent.device.state import interpret
from maa_agent.execution import native as native_core
from maa_agent.managed import daemon, progress
from maa_agent.managed import reclamation as ra

from maa_agent import commands
from tests.regression_helpers import PROJECT_ROOT, IsolatedTest, word

SOURCE = PROJECT_ROOT / 'tasks/reclamation-ra1.json'
DOCUMENT = json.loads(SOURCE.read_text(encoding='utf-8'))


def frame(*items, state=None):
    words = [word(text, (x, y, 65, 25)) for text, x, y in items]
    result = interpret(words)
    return {**result, 'words': words, 'state': state or result['state']}


PANEL = frame(('RA-1', 861, 52), ('起点', 821, 84), ('开启建设', 1056, 600))
PENDING = frame(('RA-1', 861, 52), ('10/10', 958, 365), ('前往结算', 1057, 600))
WORLD = [('建设元件', 216, 9), ('建设装置', 377, 6), ('驻扎点', 226, 665), ('统筹系统', 376, 664)]
SUMMARY = frame(('10/10', 226, 537), ('RA-1', 1064, 607), ('点击继续', 602, 668))
FINISH = frame(('完成建设', 602, 672))
NETWORK = [('战斗记录未能成功同步到神经网络', 442, 267), ('是否重试?', 573, 308), ('(错误号:10000)', 548, 344)]


class ManagedTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.folder = self.root / 'run'
        self.clock = 0
        self.stack.enter_context(patch('maa_agent.accounts.guard.assert_clear'))
        self.replace(ra.time, 'monotonic', lambda: self.clock)
        self.replace(ra.time, 'sleep', lambda seconds: setattr(self, 'clock', self.clock + seconds))
        self.lock = self.replace(ra, 'device_lock', Mock(side_effect=nullcontext))
        self.replace(ra, 'retention_scope', lambda *args: nullcontext())
        self.vision = Mock()
        self.replace(ra, 'Vision', Mock(return_value=self.vision))
        self.native = self.replace(ra, 'execute_core', Mock(return_value={
            'executor': 'completed', 'progress': {'completed_runs': 1}}))

    def execute(self, *frames, goal=1):
        self.vision.observe.side_effect = frames
        return ra.run(self.settings, ra.task_plan(DOCUMENT, goal), folder=self.folder)

    def test_native_params_and_concrete_task_scope(self):
        plan = ra.task_plan(DOCUMENT)
        self.assertIsNone(plan['requested_runs'])
        self.assertEqual(plan['params'], {'enable': True, 'theme': 'RelaunchAnchor', 'mode': 16})
        for params in ({'mode': 32}, {'mode': 0}, {'enable': False}, {'theme': 'Tales'}):
            with self.assertRaises(ValueError):
                ra.task_plan({'tasks': [{'type': 'Reclamation', 'params': {**plan['params'], **params}}]})
        for invalid in (0, -1, True):
            with self.assertRaises(ValueError):
                ra.task_plan(DOCUMENT, invalid)
        with self.assertRaises(ValueError):
            ra.task_plan({'tasks': [*DOCUMENT['tasks'], {'type': 'Fight'}]})

    def test_disabled_ra1_task_stays_disabled(self):
        for key in ('enable', 'enabled'):
            with self.assertRaises(ValueError):
                ra.task_plan({'tasks': [{**DOCUMENT['tasks'][0], key: False}]})

    def test_armed_loop_uses_native_count_and_panel_identity(self):
        for count in (None, 1, 3):
            root = ra.loop_overlay(self.root, count)
            tasks = json.loads((root / 'resource/tasks.json').read_text())
            self.assertEqual(tasks[ra.PREFIX + 'Prepare']['next'], [ra.PREFIX + 'VerifyPanel'])
            self.assertEqual(tasks[ra.PREFIX + 'VerifyPanel']['text'], ['RA-1'])
            self.assertTrue(tasks[ra.PREFIX + 'VerifyPanel']['fullMatch'])
            if count == 1:
                self.assertEqual(tasks[ra.PREFIX + 'FinishConstruction']['next'], ['Stop'])
            else:
                repeat = tasks[ra.PREFIX + 'Repeat']
                self.assertEqual(repeat.get('maxTimes'), 2 if count else None)
                if count:
                    self.assertEqual(repeat['exceededNext'], ['Stop'])

    def test_prior_pending_settlement_is_separate_from_new_goal(self):
        result = self.execute(frame(*WORLD, ('RA', 612, 408)), PENDING, SUMMARY, FINISH, frame(*WORLD), PANEL)
        self.assertEqual(result['entries'][0]['actions'], ['center_tile', 'pending', 'continue', 'finish', 'left_tile'])
        self.assertEqual(result['completed_runs'], 1)
        self.assertTrue(result['entries'][0]['settled'])
        self.assertEqual(self.native.call_args.args[1], DOCUMENT['tasks'])
        self.assertTrue(self.native.call_args.kwargs['control']['reclamation'])
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual(self.vision.click_match.call_args.args[0]['box'], [438, 386, 20, 20])
        self.vision.tasker.post_stop.assert_called_once()
        self.lock.assert_called_once()

    def test_unknown_and_wrong_stage_never_open_construction(self):
        for page in (frame(('RA-2', 861, 52), ('开启建设', 1056, 600)), frame(*WORLD[:2]),
                     frame(('RA-1', 861, 52), ('7/10', 958, 365), ('前往结算', 1057, 600)),
                     frame(('完成建设', 602, 672)), frame(*NETWORK[:2]), frame(*NETWORK, state='sanity_prompt')):
            result = self.execute(page)
            self.assertEqual(result['executor'], 'error')
            self.assertIn('not_verified', result['error'])
        self.native.assert_not_called()
        self.vision.click_match.assert_not_called()

    def test_network_interrupt_counts_recovered_round_once_and_resumes_remainder(self):
        self.native.side_effect = [
            {'executor': 'stalled', 'progress': {'completed_runs': 26, 'settling': True}},
            {'executor': 'completed', 'progress': {'completed_runs': 1}}]
        result = self.execute(PANEL, frame(*NETWORK), frame(('RHODES', 150, 100)), SUMMARY, FINISH,
                              frame(*WORLD), frame(*WORLD), PANEL, goal=28)
        self.assertEqual(result['executor'], 'completed')
        self.assertEqual(result['completed_runs'], 28)
        self.assertEqual(result['entries'][1]['actions'], ['retry_10000', 'continue', 'finish'])
        self.assertEqual(self.vision.click_match.call_args_list[0].args[0]['box'], [825, 480, 30, 30])
        last = Path(self.native.call_args.kwargs['control']['resource_overlay']) / 'resource/tasks.json'
        self.assertEqual(json.loads(last.read_text())[ra.PREFIX + 'FinishConstruction']['next'], ['Stop'])
        self.assertEqual(self.native.call_count, 2)
        self.lock.assert_called_once()

    def test_cross_day_reenters_via_dynamic_card_and_finishes_last_round(self):
        self.native.return_value = {'executor': 'stalled', 'progress': {'completed_runs': 6, 'settling': True}}
        sync = frame(('数据已更新，即将进行同步', 411, 299), ('确定', 700, 480))
        supplies = frame(('今日配给', 555, 70))
        signed = frame(('十二月签到', 148, 88), ('月卡配给', 844, 131), ('已签到', 1002, 603))
        anno = frame(('活动公告', 414, 107), ('系统公告', 637, 107), ('资讯速报', 860, 107))
        home = frame(('终端', 892, 113), state='home')
        card = frame(('生息演算', 1033, 315), ('重启锚点', 1033, 339), ('暂离中', 957, 362))
        hall = frame(('重启锚点', 344, 363), ('开始建设', 1065, 619), ('继续建设', 1100, 585))
        result = self.execute(PANEL, sync, sync, supplies, signed, anno, *([home] * 6), card, hall,
                              frame(*WORLD, ('RA', 612, 408)), PENDING, SUMMARY, FINISH, frame(*WORLD), goal=7)
        self.assertEqual(result['executor'], 'completed', result.get('error'))
        self.assertEqual(result['entries'][1]['sync'], ['data_sync_prompt', 'daily_supplies', 'monthly_sign_in', 'announcement'])
        self.assertEqual(result['completed_runs'], 7)
        self.assertEqual(self.vision.click_match.call_args_list[5].args[0]['box'][:2], [1033, 339])
        self.native.assert_called_once()

    def test_network_limit_and_other_error_codes_preserve_the_screen(self):
        wrong = frame(*NETWORK[:2], ('(错误号:10001)', 548, 344))
        self.assertFalse(ra.retry_prompt(wrong))
        self.assertFalse(ra.retry_prompt(frame(*NETWORK[:2], ('(错误号:10000)', 520, 615))))
        result = self.execute(*([frame(*NETWORK)] * 4))
        self.assertIn('ra1_retry_not_verified', result['error'])
        self.assertEqual(self.vision.click_match.call_count, 3)
        self.native.assert_not_called()

    def test_cancellation_during_observation_precedes_input(self):
        def observe(**kwargs):
            (self.folder / 'cancel').touch()
            return frame(*NETWORK)
        self.vision.observe.side_effect = observe
        result = ra.run(self.settings, ra.task_plan(DOCUMENT), folder=self.folder)
        self.assertEqual(result['executor'], 'cancelled')
        self.vision.click_match.assert_not_called()
        self.native.assert_not_called()

    def test_cancelled_core_preserves_count_and_skips_reentry(self):
        self.native.return_value = {'executor': 'cancelled', 'progress': {'completed_runs': 23}}
        result = self.execute(PANEL, goal=None)
        self.assertEqual(result['completed_runs'], 23)
        self.assertEqual(result['executor'], 'cancelled')
        self.vision.observe.assert_called_once()

    def test_cli_dispatch_both_hosts_and_roguelike(self):
        parser = argparse.ArgumentParser()
        commands.add_commands(parser.add_subparsers(dest='command'))
        with patch.object(commands.Settings, 'load', return_value=self.settings), patch.object(daemon, 'start') as start, \
                patch.object(ra, 'run') as run:
            commands.dispatch(parser.parse_args(['reclamation', str(SOURCE), '--times', '100']))
            self.assertEqual(run.call_args.args[1]['requested_runs'], 100)
            commands.dispatch(parser.parse_args(['daemon', 'start', str(SOURCE), '--times', '11']))
            self.assertEqual(start.call_args.args[1], ra.task_plan(DOCUMENT, 11))
            with self.assertRaises(ValueError):
                commands.dispatch(parser.parse_args(['daemon', 'start', str(SOURCE), '--resume']))
            rogue = self.save(self.root / 'task.json', {'tasks': [{'type': 'Roguelike', 'params': {'mode': 6}}]})
            commands.dispatch(parser.parse_args(['daemon', 'start', str(rogue), '--resume']))
            self.assertTrue(start.call_args.args[1]['resume'])
            self.assertEqual(start.call_args.args[1]['params']['mode'], 6)

    def test_scheduler_worker_and_live_counts(self):
        plan = ra.task_plan(DOCUMENT, 100)
        self.save(self.folder / 'host.json', {'task_name': 'test'})
        self.save(self.folder / 'daemon-request.json', {'plan': plan, 'settings': {}, 'timeout': 1000})
        with patch.object(daemon, 'Settings', return_value=self.settings), patch.object(daemon, 'scheduler'), \
                patch.object(daemon, 'creation_time', return_value=123), patch.object(daemon, 'run_folder', return_value=self.folder):
            self.vision.observe.return_value = PANEL
            self.native.return_value = {'executor': 'cancelled', 'progress': {'completed_runs': 23}}
            result = daemon.worker(self.folder)
            self.assertEqual(daemon.status(self.folder.name)['state']['task']['type'], 'Reclamation')
            self.save(Path(result['progress_file']), {**progress.ReclamationProgress().state(), 'completed_runs': 4})
            self.assertEqual(daemon.status(self.folder.name)['settlements']['completed_runs'], 23)
            self.save(self.folder / 'result.json', {**result, 'executor': 'running'})
            self.assertEqual(daemon.status(self.folder.name)['settlements']['completed_runs'], 27)


class ProgressTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.clock = 0.
        self.replace(progress.time, 'monotonic', lambda: self.clock)
        self.monitor = progress.ReclamationProgress()

    def feed(self, task, counter, message=20001):
        self.monitor.feed(message, {'details': {'task': ra.PREFIX + task, 'exec_times': counter}})

    def test_normal_wood_wait_and_real_repeated_settlement_wait(self):
        for index in range(75):
            self.clock = index * .61
            self.feed('WaitDeliverWood', 500 + index)
        self.assertFalse(self.monitor.state()['stalled'])
        for index in range(66):
            self.clock = 46 + index * .63
            self.feed('WaitContinueAfterSettlement', 104 + index)
        result = self.monitor.state()
        self.assertTrue(result['stalled'])
        self.assertEqual(result['repeated_step']['attempts'], 66)
        self.assertEqual(result['last_event_seconds_ago'], 0)

    def test_silence_without_a_new_milestone_stalls(self):
        self.feed('WaitSkip', 123)
        self.clock = 92
        self.assertTrue(self.monitor.state()['stalled'])

    def test_completed_callbacks_are_retained_after_the_native_worker(self):
        session = native_core.NativeSession(self.settings, self.root)
        session.lib, session.handle, session.connection_log = Mock(), 1, io.StringIO()
        session.lib.AsstAppendTask.return_value = 1
        session.lib.AsstGetVersion.return_value = b'fixture'
        session.lib.AsstRunning.return_value = False
        def start(handle):
            for index in (1, 2):
                for task in ('RA1-Prepare', 'RA1-WaitFinishConstruction', 'RA1-FinishConstruction'):
                    for message in (20001, 20002):
                        session._receive(message, json.dumps({'taskchain': 'Reclamation', 'subtask': 'ProcessTask',
                                         'details': {'task': task, 'exec_times': index}}).encode(), None)
            session._receive(3, b'{"finished_tasks":[1]}', None)
            return True
        session.lib.AsstStart.side_effect = start
        result = session.execute(DOCUMENT['tasks'], self.root, control={'reclamation': True})
        self.assertEqual(result['progress']['completed_runs'], 2)
        self.assertEqual(len(result['completion_events']), 2)
        self.assertFalse(result['progress']['settling'])
