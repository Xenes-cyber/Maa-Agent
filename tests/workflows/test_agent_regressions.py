import importlib.util
import io
import json
import os
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from maa_agent.accounts import account, roster
from maa_agent.artifacts import diagnostics, retention
from maa_agent.battle import copilot, intel, workflow
from maa_agent.execution import ownership, runner, runs
from maa_agent.execution.logio import BinaryLog
from maa_agent.managed import daemon
from maa_agent.operations import policy

from maa_agent import __version__, cli
from tests.regression_helpers import PROJECT_ROOT, IsolatedTest


class DeviceOwnershipTests(IsolatedTest):
    def test_controllers_share_the_same_lock(self):
        from maa_agent.battle import farming
        from maa_agent.managed import recovery

        for controller in (account, farming, workflow, recovery, runner):
            with self.subTest(controller=controller.__name__):
                self.assertIs(controller.device_lock, ownership.device_lock)


class SavedRunTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.replace(runs, 'RUNS', self.root / 'runs')
        self.replace(runs, 'RUNTIME', self.root / 'runtime')

    def task(self, name, executor='running', kind='fight', legacy=False, managed=False):
        folder = (runs.RUNTIME / 'runs' if legacy else runs.RUNS) / (name * 32)
        self.save(folder / 'request.json', {'context': {'kind': kind}})
        self.save(folder / 'result.json', {'executor': executor})
        if managed:
            self.save(folder / 'host.json', {'task_name': 'Maa-Agent-' + name * 32})
            self.save(folder / 'daemon-state.json', {'pid': 123, 'process_creation_time': 99})
        return folder

    def test_current_root_wins_over_legacy_duplicate(self):
        self.task('a', legacy=True, executor='failed')
        self.task('a')
        result = runs.list_runs(active=True)
        self.assertEqual([r['run_id'] for r in result['runs']], ['a' * 32])
        self.assertEqual(result['runs'][0]['executor'], 'running')

    def test_kind_and_activity_filters_keep_history_semantics(self):
        self.task('a')
        self.task('b', executor='completed')
        self.task('c', kind='training')
        self.assertEqual(runs.list_runs('fight', True)['total'], 1)
        self.assertEqual(runs.list_runs('training')['runs'][0]['context']['kind'], 'training')

    def test_non_object_result_context_falls_back_to_request(self):
        folder = self.task('a')
        for context in ('invalid', [{'kind': 'training'}], True, 7, [], False, 0):
            with self.subTest(context=context):
                self.save(folder / 'result.json', {'executor': 'running', 'context': context})
                row = runs.list_runs('fight', active=True)['runs'][0]
                self.assertEqual(row['context'], {'kind': 'fight'})
                self.assertEqual(row['executor'], 'running')
                self.assertTrue(any('result.json' in warning and 'context' in warning for warning in row['warnings']))

    def test_non_object_request_context_keeps_other_typed_runs(self):
        folder = self.task('a')
        self.task('b')
        self.save(folder / 'request.json', {'context': ['invalid']})
        filtered = runs.list_runs('fight')
        self.assertEqual([row['run_id'] for row in filtered['runs']], ['b' * 32])
        row = next(row for row in runs.list_runs()['runs'] if row['run_id'] == 'a' * 32)
        self.assertEqual(row['context'], {})
        self.assertTrue(any('request.json' in warning for warning in row['warnings']))

    def test_valid_result_context_takes_precedence_over_invalid_request(self):
        folder = self.task('a')
        self.save(folder / 'request.json', {'context': 'invalid'})
        self.save(folder / 'result.json', {'executor': 'completed', 'context': {'kind': 'training'}})
        self.assertEqual(runs.list_runs('training')['runs'][0]['context'], {'kind': 'training'})
        self.assertEqual(runs.list_runs('fight')['total'], 0)

    def test_null_context_keeps_optional_context_semantics(self):
        folder = self.task('a')
        self.save(folder / 'result.json', {'executor': 'running', 'context': None})
        self.assertEqual(runs.list_runs('fight')['runs'][0]['warnings'], [])

    def test_poll_handoff_reports_non_object_context_and_keeps_executor(self):
        for source in ('request', 'result'):
            for context in ('invalid', [], True, 7):
                with self.subTest(source=source, context=context):
                    folder = self.task('a')
                    self.save(folder / f'{source}.json', {'executor': 'running', 'context': context})
                    with patch.object(runner, 'run_folder', return_value=folder):
                        result = runner.poll(folder.name)
                    self.assertEqual(result['executor'], 'running')
                    self.assertEqual(result['handoff']['context'], {})
                    self.assertTrue(any('context' in warning for warning in result['handoff']['warnings']))

    def test_poll_handoff_accepts_optional_null_context(self):
        folder = self.task('a')
        self.save(folder / 'request.json', {'context': None})
        with patch.object(runner, 'run_folder', return_value=folder):
            result = runner.poll(folder.name)
        self.assertEqual(result['handoff']['context'], {})
        self.assertEqual(result['handoff']['warnings'], [])

    def test_non_object_managed_metadata_is_reported_as_a_warning(self):
        folder = self.task('a', managed=True)
        for filename in ('daemon-state.json', 'host.json'):
            for value in (None, [], 'invalid', 7, True):
                with self.subTest(filename=filename, value=value):
                    self.save(folder / 'daemon-state.json', {'pid': 123, 'process_creation_time': 99})
                    self.save(folder / 'host.json', {'task_name': 'fixture'})
                    self.save(folder / filename, value)
                    with patch.object(daemon, 'creation_time', return_value=99):
                        row = runs.list_runs(managed=True)['runs'][0]
                    self.assertTrue(row['managed'])
                    self.assertTrue(any('daemon metadata' in warning for warning in row['warnings']))

    def test_process_queries_apply_only_to_returned_rows(self):
        for name in 'abcde':
            self.task(name, managed=True, kind='roguelike')
        with patch.object(daemon, 'creation_time', return_value=99) as lookup:
            result = runs.list_runs(limit=2, managed=True)
        self.assertEqual(result['total'], 5)
        self.assertEqual(lookup.call_count, 2)
        self.assertTrue(all(r['process_alive'] for r in result['runs']))

    def test_process_creation_time_distinguishes_reused_pid(self):
        self.task('a', managed=True)
        with patch.object(daemon, 'creation_time', return_value=100):
            result = runs.list_runs(managed=True)
        self.assertFalse(result['runs'][0]['process_alive'])

    def test_stat_access_error_keeps_other_task_records(self):
        self.task('a')
        self.task('b')
        original = Path.stat
        def stat(path, *args, **kwargs):
            if path.name in ('request.json', 'result.json') and path.parent.name == 'a' * 32:
                raise PermissionError('fixture stat contention')
            return original(path, *args, **kwargs)
        with patch.object(Path, 'stat', stat):
            result = runs.list_runs()
        self.assertEqual([r['run_id'] for r in result['runs']], ['b' * 32])

    def test_cli_discovery_is_available_before_device_configuration(self):
        self.task('a')
        environment = dict(os.environ, MAA_AGENT_RUNS_DIR=str(runs.RUNS), MAA_AGENT_RUNTIME_DIR=str(runs.RUNTIME))
        process = subprocess.run([sys.executable, '-m', 'maa_agent', 'runs', '--active'],
                                 env=environment, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(json.loads(process.stdout)['runs'][0]['run_id'], 'a' * 32)

    def test_cli_kind_query_keeps_json_output_with_malformed_context(self):
        folder = self.task('a')
        self.save(folder / 'result.json', {'executor': 'completed', 'context': ['invalid']})
        folder = self.task('b')
        self.save(folder / 'request.json', {'context': 'invalid'})
        environment = dict(os.environ, MAA_AGENT_RUNS_DIR=str(runs.RUNS), MAA_AGENT_RUNTIME_DIR=str(runs.RUNTIME))
        process = subprocess.run([sys.executable, '-m', 'maa_agent', 'runs', '--kind', 'fight'],
                                 env=environment, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        self.assertEqual([row['run_id'] for row in result['runs']], ['a' * 32])
        self.assertTrue(result['runs'][0]['warnings'])


class JobStartupTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.replace(runner, 'RUNS', self.root / 'runs')
        self.replace(runner, 'RUNTIME', self.root / 'runtime')
        self.replace(runs, 'RUNS', runner.RUNS)
        self.replace(runs, 'RUNTIME', runner.RUNTIME)
        self.replace(runner, 'uuid4', Mock(return_value=Mock(hex='a' * 32)))
        self.folder = runner.RUNS / ('a' * 32)
        self.task, self.context = {'tasks': []}, {'kind': 'resume'}

    def result(self):
        return json.loads((self.folder / 'result.json').read_text())

    def test_background_launch_failure_records_error_and_closes_log(self):
        failure = OSError('fixture worker launch failure')
        with patch.object(runner.subprocess, 'Popen', side_effect=failure) as launch:
            with self.assertRaises(OSError) as raised:
                runner.start_job(self.task, self.context, 10)
        self.assertIs(raised.exception, failure)
        self.assertEqual(self.result()['executor'], 'error')
        self.assertEqual(self.result()['error'], str(failure))
        self.assertEqual(self.result()['game_result'], 'unknown')
        self.assertTrue(launch.call_args.kwargs['stdout'].closed)
        self.assertEqual(Path(launch.call_args.kwargs['cwd']), PROJECT_ROOT)
        self.assertEqual(json.loads((self.folder / 'request.json').read_text())['task'], self.task)
        self.assertEqual(runs.list_runs(active=True)['runs'], [])

    def test_log_open_failure_records_error_without_starting_a_worker(self):
        original_open = Path.open
        failure = PermissionError('fixture worker log failure')
        def open_log(path, mode='r', *args, **kwargs):
            if path.name in ('worker.log', 'worker-boot.log'):
                raise failure
            return original_open(path, mode, *args, **kwargs)
        for sync in (False, True):
            with self.subTest(sync=sync), patch.object(Path, 'open', open_log), \
                    patch.object(runner.subprocess, 'Popen') as launch, patch.object(runner, 'worker') as worker:
                with self.assertRaises(PermissionError) as raised:
                    runner.start_job(self.task, self.context, 10, sync=sync)
                self.assertIs(raised.exception, failure)
                self.assertEqual(self.result()['executor'], 'error')
                self.assertEqual(self.result()['error'], str(failure))
                launch.assert_not_called()
                worker.assert_not_called()

    def test_finished_sync_result_survives_a_later_exception(self):
        failure = RuntimeError('fixture late worker failure')
        for executor in ('completed', 'failed', 'cancelled', 'timed_out', 'error', 'stalled'):
            with self.subTest(executor=executor):
                saved = {'run_id': self.folder.name, 'executor': executor, 'game_result': 'full_clear',
                         'completion_events': [{'message': 20003, 'body': {'what': 'StageDrops'}}]}
                def finish(run_id, saved=saved):
                    self.save(self.folder / 'result.json', saved)
                    raise failure
                with patch.object(runner, 'worker', side_effect=finish):
                    with self.assertRaises(RuntimeError) as raised:
                        runner.start_job(self.task, self.context, 10, sync=True)
                self.assertIs(raised.exception, failure)
                self.assertEqual(self.result(), saved)

    def test_successful_background_launch_keeps_the_queued_contract(self):
        with patch.object(runner.subprocess, 'Popen', return_value=Mock(pid=123)) as launch:
            result = runner.start_job(self.task, self.context, 10)
        options = launch.call_args.kwargs
        self.assertEqual(Path(options['stdout'].name), self.folder / 'worker-boot.log')
        self.assertIs(options['stderr'], options['stdout'])
        self.assertTrue(options['stdout'].closed)
        self.assertFalse((self.folder / 'worker.log').exists())
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
        self.assertEqual(options['creationflags'], flags)
        self.assertEqual(options['start_new_session'], os.name != 'nt')
        self.assertEqual(result, {'run_id': self.folder.name, 'executor': 'queued', 'worker_pid': 123, 'next': 'poll'})
        self.assertEqual(self.result(), {'run_id': self.folder.name, 'executor': 'queued', 'game_result': 'unknown'})


class ResumeActionTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.folder = self.root / 'parent'
        self.context = {'kind': 'copilot', 'stage_id': 'fixture', 'expected_stage': '1-1'}
        self.save(self.folder / 'request.json', {'context': self.context})
        self.save(self.folder / 'result.json', {'executor': 'completed', 'game_result': 'full_clear'})
        self.replace(cli, 'run_folder', lambda run_id: self.folder)

    def test_non_object_resume_actions_are_parameter_errors_without_starting(self):
        before = {p.name: p.read_bytes() for p in self.folder.iterdir()}
        for action in (None, True, False, 7, 0, 'Skill', [], ['Skill'], {}, {'type': 'Home'}):
            with self.subTest(action=action):
                path = self.save(self.root / 'actions.json', [{'type': 'Deploy', 'name': 'A'}, action])
                output = io.StringIO()
                with patch.object(sys, 'argv', ['maa-agent', 'resume', '--parent', 'a' * 32, '--actions', str(path)]), \
                        patch.object(sys, 'stdout', output), patch.object(cli, 'start_job') as start:
                    with self.assertRaises(SystemExit) as raised:
                        cli.main()
                self.assertEqual(raised.exception.code, 2)
                self.assertEqual(json.loads(output.getvalue())['error_code'], 'bad_arguments')
                start.assert_not_called()
                self.assertEqual(before, {p.name: p.read_bytes() for p in self.folder.iterdir()})

    def test_valid_resume_keeps_actions_stage_context_and_timeout(self):
        actions = [{'type': name} for name in ('Deploy', 'Retreat', 'Skill', 'SkillUsage', 'SkillDaemon')]
        path = self.save(self.root / 'actions.json', actions)
        output = io.StringIO()
        with patch.object(sys, 'argv', ['maa-agent', 'resume', '--parent', 'a' * 32, '--actions', str(path)]), \
                patch.object(sys, 'stdout', output), patch.object(cli, 'start_job', return_value={'executor': 'queued'}) as start:
            cli.main()
        task, context, timeout = start.call_args.args
        self.assertEqual(task['tasks'][0]['params']['details'], {'stage_name': 'fixture'})
        self.assertEqual(task['tasks'][1]['params']['details'], {'actions': actions})
        self.assertEqual(context, {**self.context, 'kind': 'resume', 'parent': 'a' * 32})
        self.assertEqual(timeout, 1200)
        self.assertEqual(json.loads(output.getvalue()), {'executor': 'queued'})


class AgentWorkflowRegressions(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.replace(workflow, 'RUNS', self.root / 'runs')
        self.stack.enter_context(patch.object(workflow, 'device_lock', side_effect=lambda settings: nullcontext()))
        self.stack.enter_context(patch.object(workflow, 'retention_scope', side_effect=lambda *args: nullcontext()))
        self.stack.enter_context(patch('maa_agent.device.vision.Vision'))
        self.stack.enter_context(patch('maa_agent.battle.intel.root', return_value=self.root / 'game-data'))

    def document(self):
        return {'stage_name': 'fixture', 'opers': [{'name': 'A'}],
                'actions': [{'type': 'Deploy', 'name': 'A', 'location': [1, 1]}]}

    def test_missing_mastery_is_reported_instead_of_crashing(self):
        result = copilot.assess_roster({'opers': [{'name': 'Missing', 'skill': 3, 'requirements': {'skill_level': 10}}]},
                                      {'operators': []}, {})
        self.assertEqual(result['missing'], ['Missing'])
        self.assertIsNone(result['operators'][0]['differences'][0]['actual'])

    def test_empty_replacement_keeps_output_unwritten(self):
        source = self.save(self.root / 'source.json', self.document())
        output = self.root / 'output.json'
        with self.assertRaises(ValueError):
            copilot.adapt(source, output, replacements=['TYPO=B'])
        self.assertFalse(output.exists())

    def test_replacement_reports_actual_definition_and_action_hits(self):
        source = self.save(self.root / 'source.json', self.document())
        result = copilot.adapt(source, self.root / 'output.json', replacements=['A=B'])
        self.assertEqual(result['changes'][0]['hits'], 2)
        self.assertEqual(json.loads(source.read_text())['opers'][0]['name'], 'A')

    def test_explicit_map_avoids_corrupt_default_and_runs_once(self):
        cache = self.root / 'game-data/intel'
        cache.mkdir(parents=True)
        (cache / 'fixture.json').write_text('{bad default')
        explicit = self.root / 'explicit.json'
        with patch.object(intel, 'lint_map', return_value={'valid': True}) as lint:
            self.assertTrue(copilot.lint(self.document(), intel=explicit)['valid'])
        lint.assert_called_once_with(self.document(), explicit, None)

    def test_null_local_operator_arrays_use_empty_sequences(self):
        document = {'stage_name': 'fixture', 'opers': None, 'groups': None, 'actions': [{'type': 'SkillDaemon'}]}
        self.assertTrue(copilot.lint(document)['valid'])
        source = self.save(self.root / 'source.json', document)
        copilot.adapt(source, self.root / 'adapted.json', relax=True)
        self.assertEqual(json.loads((self.root / 'adapted.json').read_text())['groups'], [])
        self.assertTrue(copilot.assess_roster(document, {'operators': []}, {})['all_owned'])

    def test_null_character_skills_keep_static_lint_available(self):
        stage = {'stage': {'stageId': 'fixture'}, 'tiles': {'cells': [{'x': 1, 'y': 1, 'buildableType': 2}]}, 'routes': []}
        characters = {'A': {'name': 'A', 'profession': 'SNIPER', 'position': 'RANGED', 'skills': None, 'phases': []}}
        with patch.object(intel, 'character_index', return_value=characters), patch.object(intel, 'table', return_value={}):
            self.assertTrue(intel.lint_map(self.document(), stage)['valid'])

    def test_null_routes_and_endpoints_retain_original_indices(self):
        point = {'row': 0, 'col': 0}
        level = {'mapData': {'map': [[0]], 'tiles': [{}]}, 'routes': [None, {'startPosition': None},
                 {'startPosition': point, 'endPosition': point, 'checkpoints': [None]}]}
        with patch.object(intel, 'table', return_value={}):
            result = intel.build_stage({'stageId': 'fixture', 'levelId': 'fixture'}, level)
        self.assertEqual(result['routes'][0]['index'], 2)
        self.assertEqual(len(result['unavailable_routes']), 2)

    def test_chain_suffix_and_story_wait_budgets(self):
        source = self.save(self.root / 'chain.json', [{'stage': 'A-ST-1', 'type': 'story'},
                           {'stage': 'A-ST-2', 'type': 'story'}, {'stage': 'A-ST-3', 'type': 'story', 'timeout': 22}])
        with patch.object(workflow, 'advance_story', return_value={'executor': 'completed', 'story_result': 'completed'}) as story:
            result = workflow.advance_chain(self.settings, source, from_stage='a-st-2', timeout=2400)
        self.assertEqual([call.kwargs['timeout'] for call in story.call_args_list], [120, 22])
        self.assertEqual(result['skipped_stages'], ['A-ST-1'])
        self.assertEqual(result['completion_scope'], 'selected_manifest_suffix')

    def test_ambiguous_suffix_fails_before_device_access(self):
        source = self.save(self.root / 'chain.json', [{'stage': 'A-1'}, {'stage': 'A-1'}])
        with patch.object(workflow, 'device_lock', side_effect=AssertionError('device accessed')):
            with self.assertRaisesRegex(ValueError, 'unique stage'):
                workflow.advance_chain(self.settings, source, from_stage='A-1')

    def test_missing_battle_file_is_a_parameter_error(self):
        source = self.save(self.root / 'chain.json', [{'stage': 'A-1'}])
        with self.assertRaisesRegex(ValueError, 'copilot file'):
            workflow.advance_chain(self.settings, source)

    def test_story_failure_retains_immediate_evidence(self):
        current = Mock()
        current.open_stage.side_effect = ValueError('story fixture error')
        with patch.object(diagnostics, 'failure_evidence', return_value={'shot_now': {'path': 'fixture.png'}}):
            result = workflow.advance_story(self.settings, 'A-ST-1', current)
        self.assertEqual(result['evidence']['shot_now']['path'], 'fixture.png')

    def test_stalled_native_log_is_eligible_for_cleanup(self):
        folder = self.root / 'task'
        self.save(folder / 'result.json', {'executor': 'stalled'})
        path = folder / 'debug/asst.log'
        path.parent.mkdir()
        path.write_text('finished')
        self.assertFalse(retention._busy(path))

    def test_numeric_rotated_log_participates_in_time_window(self):
        event = {'observed_at': '2026-12-06T01:00:00+00:00', 'message': 10000, 'body': {'what': 'FixtureError'}}
        (self.root / 'asst.log.1').write_text(json.dumps(event) + '\n')
        result = diagnostics.explain(log_dir=self.root, since='2026-12-06T00:59:00+00:00', until='2026-12-06T01:01:00+00:00')
        self.assertGreater(result['bytes_read'], 0)
        self.assertTrue(result['logs'][0]['path'].endswith('asst.log.1'))

    def test_active_binary_log_allows_cross_process_reading_and_stays_protected(self):
        path = self.root / 'events.jsonl'
        with BinaryLog(path) as log:
            log.write(b'{"fixture":true}\n')
            script = 'from pathlib import Path;import sys;from maa_agent.artifacts.retention import _busy;p=Path(sys.argv[1]);print(p.read_text().strip());print(_busy(p))'
            result = subprocess.run([sys.executable, '-c', script, str(path)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), ['{"fixture":true}', 'True'])

    def test_manual_operator_record_keeps_device_ownership_separate(self):
        self.replace(account, 'DATA', self.root / 'data')
        target = account.account_folder()
        self.save(target / 'roster.json', {'observed_at': 'fixture', 'operators': [
            {'id': 'a', 'name': 'A', 'elite': 2, 'rarity': 6, 'level': 60}]})
        facts = self.save(self.root / 'facts.json', {'skill_level': 7})
        evidence = self.root / 'evidence.png'
        evidence.write_bytes(b'fixture')
        with patch.object(account, 'device_lock', side_effect=AssertionError('device lock requested')):
            result = account.record_operator('A', facts, evidence)
        self.assertEqual(result['status'], 'updated')

    def test_skill_refresh_keeps_extra_local_files(self):
        spec = importlib.util.spec_from_file_location('installer_fixture', PROJECT_ROOT / 'scripts/install_skills.py')
        if spec is None or spec.loader is None:
            self.fail('Expected a loadable skill installer')
        installer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(installer)
        destination = self.root / 'skills'
        self.assertEqual(len(installer.install(destination)['installed']), 5)
        extra = destination / 'maa-agent/local.md'
        extra.write_text('local fixture')
        (destination / 'maa-agent/SKILL.md').write_text('old bundle')
        self.assertEqual(len(installer.install(destination, update=True)['updated']), 5)
        self.assertEqual(extra.read_text(), 'local fixture')
        with self.assertRaises(ValueError):
            installer.install(destination)

    def test_policy_covers_readonly_discovery_and_launcher_approval(self):
        policy.export(self.root / 'policy')
        rows = (self.root / 'policy/.codex/rules/maa-agent.rules').read_text()
        self.assertIn(('runs',), policy.COMMANDS['allow'])
        self.assertIn(('daemon', 'list'), policy.COMMANDS['allow'])
        self.assertIn(('ui', 'wait-state'), policy.COMMANDS['allow'])
        self.assertNotIn(('ui', 'tap'), policy.COMMANDS['prompt'])
        self.assertIn(('tap',), policy.COMMANDS['prompt'])
        self.assertIn('["maa-agent", "ui", "wait-state"], decision="allow"', rows)
        self.assertNotIn('"ui", "tap"', rows)
        permissions = json.loads((self.root / 'policy/.claude/settings.json').read_text(encoding='utf-8'))['permissions']
        self.assertIn('PowerShell(maa-agent ui wait-state *)', permissions['allow'])
        self.assertIn('Bash(maa-agent tap *)', permissions['ask'])
        self.assertFalse(any(' ui tap' in row for group in permissions.values() for row in group))
        self.assertTrue(any('scripts/maa-agent.cmd' in line and 'annihilation' in line and 'prompt' in line for line in rows.splitlines()))

    def test_http_sources_share_the_package_version(self):
        expected = f'Maa-Agent/{__version__}'
        with patch.object(copilot, 'urlopen') as request:
            request.return_value.__enter__.return_value.read.return_value = b'{"status_code":200,"data":{}}'
            copilot.request('query')
        self.assertEqual(request.call_args.args[0].get_header('User-agent'), expected)
        with patch.object(intel, 'urlopen') as request:
            request.return_value.__enter__.return_value.read.return_value = b'{}'
            intel.download('fixture', self.root / 'table.json')
        self.assertEqual(request.call_args.args[0].get_header('User-agent'), expected)
        content = ''.join(f'<div data-char-id="char_{index}" data-zh="Fixture"></div>' for index in range(300))
        with patch.object(roster, 'urlopen') as request, patch.object(roster, 'CATALOG', self.root / 'catalog.json'):
            request.return_value.__enter__.return_value.read.return_value = content.encode()
            roster.refresh_catalog()
        self.assertEqual(request.call_args.args[0].get_header('User-agent'), expected)
