import io
import json
import sys
from contextlib import nullcontext
from dataclasses import replace
from unittest.mock import Mock, patch

from maa_agent.managed import daemon, roguelike

from maa_agent import cli, errors
from tests.regression_helpers import IsolatedTest, settlement


class DaemonContractTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.stack.enter_context(patch.object(roguelike, 'prepare_entry', return_value={'verified': True}))
        self.folder = self.root / ('a' * 32)
        self.save(self.folder / 'host.json', {'task_name': 'Maa-Agent-fixture'})
        self.actual_scheduler = daemon.scheduler
        self.replace(daemon, 'run_folder', lambda run_id: self.folder)
        self.scheduler = self.replace(daemon, 'scheduler', Mock(return_value={'state': 'absent'}))

    def test_historical_query_outcomes_have_successful_query_exit(self):
        for executor in ('cancelled', 'failed', 'stalled', 'error', 'timed_out'):
            for operation in ('status', 'list'):
                with self.subTest(executor=executor, operation=operation):
                    result = {'executor': executor, 'game_result': 'failed'}
                    self.assertEqual(errors.result_exit(result, 'daemon', operation), 0)
                    self.assertNotIn('error_code', result)

    def test_successful_stop_reports_command_success(self):
        for result in ({'executor': 'cancelled', 'scheduler_removed': True},
                       {'executor': 'failed', 'stop_after_current': 'already_stopped'},
                       {'stop_after_current': 'armed'}):
            self.assertEqual(errors.result_exit(result, 'daemon', 'stop'), 0)

    def test_stop_error_retains_a_failure_exit(self):
        result = {'executor': 'error', 'error': 'scheduler fixture error'}
        self.assertEqual(errors.result_exit(result, 'daemon', 'stop'), 1)

    def test_cli_dispatch_passes_daemon_suboperation(self):
        for arguments, result in ((['daemon', 'status', 'a' * 32], {'executor': 'stalled'}),
                                  (['daemon', 'stop', 'a' * 32], {'executor': 'cancelled', 'scheduler_removed': True})):
            output = io.StringIO()
            with patch.object(sys, 'argv', ['maa-agent', *arguments]), patch.object(sys, 'stdout', output), \
                    patch('maa_agent.commands.dispatch', return_value=(True, result)):
                cli.main()
            self.assertNotIn('error_code', json.loads(output.getvalue()))

    def test_hidden_worker_early_exception_reaches_its_bootstrap(self):
        root_error = RuntimeError('original fixture root cause')
        with patch.object(sys, 'argv', ['maa-agent', '_daemon-worker', str(self.folder)]), \
                patch.object(sys, 'stdout', None), patch('maa_agent.commands.dispatch', side_effect=root_error):
            with self.assertRaises(RuntimeError) as raised:
                cli.main()
        self.assertIs(raised.exception, root_error)

    def test_hidden_parser_retains_parameter_exit(self):
        parser = cli.JSONParser()
        with patch.object(sys, 'stdout', None), self.assertRaises(SystemExit) as raised:
            parser.error('fixture argument error')
        self.assertEqual(raised.exception.code, 2)

    def status_record(self, archived, phases, active='resume-1', **fields):
        current = self.folder / active
        self.save(self.folder / 'result.json', {'executor': 'running', 'active_phase': 'resume',
                  'settlements': archived, 'phases': phases, 'logs': {'events': str(current / 'events.jsonl')}, **fields})
        return current

    def test_repeated_phase_names_still_include_live_settlements(self):
        current = self.status_record([settlement(1)], [{'phase': 'resume', 'execution': {'evidence_dir': str(self.folder / 'resume')}}])
        self.save(current / 'settlements.json', {'completed_runs': 2, 'last_settlement': settlement(3)})
        result = daemon.status('a' * 32)
        self.assertEqual(result['settlements']['completed_runs'], 3)
        self.assertEqual(result['settlements']['last_settlement']['details']['score'], 3)

    def test_archived_phase_directory_is_counted_once(self):
        current = self.folder / 'resume-1'
        self.status_record([settlement(1), settlement(2)], [{'phase': 'resume', 'directory': str(current)}],
                           active_phase_dir=str(current))
        self.save(current / 'settlements.json', {'completed_runs': 1, 'last_settlement': settlement(2)})
        self.assertEqual(daemon.status('a' * 32)['settlements']['completed_runs'], 2)

    def test_legacy_record_uses_saved_execution_directory(self):
        current = self.folder / 'resume-1'
        self.status_record([settlement(1)], [{'phase': 'resume', 'execution': {'evidence_dir': str(current)}}])
        self.save(current / 'settlements.json', {'completed_runs': 1, 'last_settlement': settlement(1)})
        self.assertEqual(daemon.status('a' * 32)['settlements']['completed_runs'], 1)

    def test_legacy_minimal_record_uses_archived_event_fact(self):
        current = self.status_record([settlement(1)], [{'phase': 'resume'}])
        self.save(current / 'settlements.json', {'completed_runs': 1, 'last_settlement': settlement(1)})
        self.assertEqual(daemon.status('a' * 32)['settlements']['completed_runs'], 1)

    def test_status_rejects_an_ordinary_task_id(self):
        self.replace(daemon, 'run_folder', lambda run_id: self.root / 'ordinary')
        with self.assertRaisesRegex(ValueError, 'managed daemon'):
            daemon.status('b' * 32)

    def test_scheduler_query_keeps_project_files_unchanged(self):
        before = {p.name: p.read_bytes() for p in self.folder.iterdir()}
        response = Mock(returncode=0, stdout='{"state":"absent"}', stderr='')
        with patch.object(daemon.subprocess, 'run', return_value=response) as run:
            self.assertEqual(self.actual_scheduler('status', self.folder)['state'], 'absent')
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.folder.iterdir()})
        self.assertEqual(run.call_args.kwargs['env']['MAA_AGENT_SCHEDULER_ACTION'], 'status')

    def test_worker_cleanup_covers_success_stall_and_early_failure(self):
        for executor in ('completed', 'stalled', 'malformed'):
            folder = self.root / executor
            self.save(folder / 'host.json', {'task_name': 'Maa-Agent-fixture'})
            if executor != 'malformed':
                self.save(folder / 'daemon-request.json', {'settings': {}, 'plan': {
                    'params': {'theme': 'JieGarden'}, 'requested_runs': 1}, 'stop_current': False, 'timeout': 10})
            else:
                (folder / 'daemon-request.json').write_text('{invalid')
            with patch.object(daemon, 'creation_time', return_value=123), patch.object(daemon, 'Settings'), \
                    patch.object(roguelike, 'run', return_value={'executor': executor}), \
                    patch.object(daemon, 'scheduler') as scheduler, patch.object(sys, 'stdout', None):
                result = daemon.worker(folder)
            scheduler.assert_called_once_with('remove', folder)
            self.assertTrue(result['scheduler_cleanup']['removed'])
            self.assertIn('ended_at', json.loads((folder / 'daemon-state.json').read_text()))
            if executor == 'malformed':
                self.assertEqual(result['executor'], 'error')
                self.assertGreater((folder / 'worker.log').stat().st_size, 0)

    def test_scheduler_start_failure_is_saved_even_if_cleanup_fails(self):
        self.replace(daemon, 'RUNS', self.root / 'runs')
        self.replace(daemon.sys, 'executable', str(self.root / 'python.exe'))
        (self.root / 'pythonw.exe').touch()
        settings = replace(self.settings, resources=self.root / 'resources')
        plan = {'params': {'theme': 'JieGarden'}}
        failure = RuntimeError('fixture scheduler startup failure')
        for index, cleanup in enumerate(({}, RuntimeError('fixture scheduler cleanup failure'))):
            with self.subTest(cleanup=cleanup), patch('maa_agent.execution.ownership.device_lock', return_value=nullcontext()), \
                    patch.object(daemon, 'uuid4', return_value=Mock(hex=str(index) * 32)):
                self.scheduler.side_effect = [failure, cleanup]
                with self.assertRaises(RuntimeError) as raised:
                    daemon.start(settings, plan)
                self.assertIs(raised.exception, failure)
                folder = daemon.RUNS / (str(index) * 32)
                result = json.loads((folder / 'result.json').read_text())
                self.assertEqual(result['executor'], 'error')
                self.assertEqual(result['error'], str(failure))
                self.assertEqual(result['scheduler_cleanup']['removed'], not isinstance(cleanup, Exception))
                self.assertEqual(json.loads((folder / 'daemon-request.json').read_text())['plan'], plan)

    def test_stop_retains_backend_cancellation_and_removes_registration(self):
        self.save(self.folder / 'result.json', {'executor': 'cancelled'})
        result = daemon.stop('a' * 32)
        self.assertEqual(result['executor'], 'cancelled')
        self.assertTrue(result['scheduler_removed'])
        self.scheduler.assert_called_once_with('remove', self.folder)

    def test_recovery_records_unique_phase_directories(self):
        plan = {'params': {'theme': 'JieGarden'}, 'requested_runs': 1, 'resume': True, 'startup': [], 'recovery_attempts': 1}
        executions = [{'executor': 'failed'}, {'executor': 'completed', 'roguelike_settlements': [settlement()]}]
        with patch.object(roguelike, 'resume_overlay', return_value=self.root / 'overlay'), \
                patch.object(roguelike, 'execute_core', side_effect=executions), \
                patch('maa_agent.managed.recovery.recover', return_value={'recovered': True, 'executor': 'completed'}):
            result = roguelike.run(self.settings, plan, folder=self.folder, owns_lock=True)
        self.assertEqual([p['phase'] for p in result['phases']], ['resume', 'resume'])
        self.assertEqual(len({p['directory'] for p in result['phases']}), 2)
        self.assertEqual(result['active_phase_dir'], str(self.folder / 'resume-1'))
