"""Exercise the public queue and the Windows worker without registering any tasks."""
from unittest.mock import Mock, patch

from maa_agent.accounts import guard
from maa_agent.artifacts import retention
from maa_agent.battle import background, farming, workflow
from maa_agent.config import Settings, read_json
from maa_agent.execution import ownership, runner, runs
from maa_agent.managed import daemon

from tests.regression_helpers import CliTest, chain_settings


class BackgroundTests(CliTest):
    def setUp(self):
        super().setUp()
        self.settings = chain_settings(self.root, {'main_01-07': '1-7'})
        self.stack.enter_context(patch.object(Settings, 'load', return_value=self.settings))
        self.scheduled = self.stack.enter_context(patch.object(daemon, 'scheduler', return_value={'state': 'Ready'}))
        self.replace(ownership, 'LOCK_DIRECTORY', self.root / 'locks')
        self.replace(ownership, 'RUNTIME', self.root / 'runtime')
        self.replace(ownership.subprocess, 'check_output', lambda *args, **kwargs: '')
        for module in (daemon, runner, workflow, farming, runs):
            self.replace(module, 'RUNS', self.root / 'runs')
        self.stack.enter_context(patch.object(retention, 'retention_checkpoint'))
        self.vision = Mock()
        self.vision.story_step.return_value = False
        self.vision_type = self.stack.enter_context(patch('maa_agent.device.vision.Vision', return_value=self.vision))
        self.strategy = self.save(self.root / '作业.json', {'stage_name': 'main_01-07', 'actions': [{'type': 'SkillDaemon'}]})
        self.manifest = self.save(self.root / '链.json', [
            {'stage': '1-6', 'file': 'absent.json'}, {'stage': '1-7', 'file': self.strategy.name}])

    def queue(self, *args):
        status, result = self.invoke(*args, '--background')
        self.assertEqual(status, 0, result)
        self.assertEqual(result['executor'], 'queued')
        run_id = result['run_id']
        folder = self.root / 'runs' / run_id
        self.scheduled.assert_called_once_with('start', folder)
        self.assertEqual(self.invoke('poll', run_id)[1]['executor'], 'queued')
        self.vision_type.assert_not_called()
        return folder

    def test_fight_cancelled_before_worker_never_connects(self):
        folder = self.queue('fight', '1-7', '--times', 2)
        self.assertEqual(self.invoke('cancel', folder.name)[0], 0)
        daemon.worker(folder)
        result = self.invoke('poll', folder.name)[1]
        self.assertEqual(result['executor'], 'cancelled')
        self.assertFalse(result['game_stopped'])
        self.assertEqual(result['handoff']['context']['kind'], 'fight')
        self.vision_type.assert_not_called()
        self.scheduled.assert_called_with('remove', folder)

    def test_fight_farm_alias_retains_one_id_no_refills_and_drop_goal(self):
        folder = self.queue('farm', '1-7', '--times', 2)
        self.vision.home.return_value = self.vision.observe.return_value = {'state': 'home'}
        events = [{'body': {'what': 'FightTimes', 'details': {'times_finished': 2}}, 'message': 20003}]
        with patch.object(farming, 'execute_core', return_value={'executor': 'completed', 'events': events}) as worker:
            daemon.worker(folder)
        payload = worker.call_args.args[1][0]['params']
        for name in ('medicine', 'expiring_medicine', 'stone'):
            self.assertEqual(payload[name], 0)
        result = self.invoke('poll', folder.name)[1]
        self.assertEqual(result['run_id'], folder.name)
        self.assertEqual(result['progress']['goal_status'], 'reached')
        self.assertEqual(result['executor'], 'completed')

    def test_invalid_requests_cannot_schedule_or_connect(self):
        for args in (('fight', '1-7', '--times', 0), ('fight', '1-7', '--times', 2, '--drops', 'a=0'),
                     ('advance-chain', self.manifest, '--check-only'), ('advance-chain', self.manifest),
                     ('advance-stage', '1-7', self.strategy, '--borrow-missing', '--save-auto-deploy')):
            with self.subTest(args=args):
                status, result = self.invoke(*args, '--background')
                self.assertEqual(status, 2, result)
        self.scheduled.assert_not_called()
        self.vision_type.assert_not_called()

    def test_timeout_is_a_positive_integer_before_foreground_or_background_device_access(self):
        with patch.object(farming, 'device_lock') as lock, patch.object(farming, 'execute_core') as core, \
                patch.object(daemon, 'start') as start:
            for value in (0, -1, False, True, 1.5, '10'):
                with self.subTest(timeout=value):
                    with self.assertRaisesRegex(ValueError, 'timeout'):
                        farming.fight(self.settings, '1-7', 1, timeout=value)
                    with self.assertRaisesRegex(ValueError, 'timeout'):
                        background.schedule_fight(self.settings, '1-7', 1, 0, [], value, False)
            for command in ('fight', 'farm'):
                for options in ((), ('--background',)):
                    for value in ('0', '-1', '1.5'):
                        with self.subTest(command=command, options=options, timeout=value):
                            status, result = self.invoke(command, '1-7', '--times', 1, '--timeout', value, *options)
                            self.assertEqual((status, result['error_code']), (2, 'bad_arguments'))
        lock.assert_not_called()
        core.assert_not_called()
        start.assert_not_called()
        self.vision_type.assert_not_called()
        self.vision.home.assert_not_called()

    def test_delayed_start_preserves_the_currency_interlock(self):
        folder = self.queue('fight', '1-7', '--times', 1)
        self.save(guard.stop_path(), {'account': 'test'})
        daemon.worker(folder)
        result = self.invoke('poll', folder.name)[1]
        self.assertIn('currency_guard_stopped', result['error'])
        self.vision_type.assert_not_called()

    def test_stage_and_chain_use_saved_documents_and_keep_parent_cancellation(self):
        for args in (('advance-stage', '1-7', self.strategy),
                     ('advance-chain', self.manifest, '--from', '1-7')):
            with self.subTest(kind=args[0]):
                self.scheduled.reset_mock()
                self.vision_type.reset_mock()
                original = read_json(self.strategy)
                folder = self.queue(*args)
                self.strategy.unlink()
                self.vision.open_stage.side_effect = InterruptedError('cancelled at device boundary')
                try:
                    daemon.worker(folder)
                finally:
                    self.save(self.strategy, original)
                status, result = self.invoke('poll', folder.name)
                self.assertEqual(status, 0)
                self.assertEqual(result['executor'], 'cancelled', result)
                self.assertEqual(result['run_id'], folder.name)
                self.assertEqual(result['context']['kind'], args[0])
                if args[0] == 'advance-chain':
                    self.assertEqual(result['skipped_stages'], ['1-6'])
                    self.assertEqual(result['progress']['stages'][0]['status'], 'cancelled')
