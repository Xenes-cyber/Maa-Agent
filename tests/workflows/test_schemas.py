from typing import get_type_hints
from unittest.mock import patch

from maa_agent.config import Settings
from maa_agent.execution import runner

from tests.regression_helpers import CliTest


class SchemaTests(CliTest):
    def test_named_schemas_are_standalone_and_do_not_need_settings(self):
        with patch.object(Settings, 'load', side_effect=AssertionError('device lookup')):
            status, catalog = self.invoke('schema')
            self.assertEqual(status, 0, catalog)
            self.assertIn('training-plan', catalog['inputs'])
            self.assertIn('poll', catalog['outputs'])
            for name in catalog['inputs'] + catalog['outputs']:
                with self.subTest(name=name):
                    status, value = self.invoke('schema', name)
                    self.assertEqual(status, 0, value)
                    self.assertEqual(value['$schema'], 'https://json-schema.org/draft/2020-12/schema')
                    self.assertEqual(value['title'], name)
                    self.assertNotIn('error_code', value)
            self.assertEqual(self.invoke('schema', 'invalid')[0], 2)

    def test_raw_observation_schema_is_not_compacted_as_an_observation(self):
        _, doc = self.invoke('schema', 'observe')
        self.assertTrue({'words', 'matches', 'state', 'observed_at'} <= doc['properties'].keys())
        self.assertNotIn('words', doc['required'])

    def test_poll_lists_settlements_and_daemon_status_summarizes_them(self):
        from maa_agent.managed import daemon
        self.replace(runner, 'RUNS', self.root)
        self.save(self.root / 'abc/host.json', {'task_name': 'Maa-Agent-abc'})
        self.save(self.root / 'abc/result.json', {'executor': 'completed', 'run_id': 'abc',
                                                  'settlements': [{'body': {'details': {'game_pass': True}}}]})
        with patch.object(daemon, 'scheduler', return_value={'state': 'Ready'}):
            status, managed = self.invoke('daemon', 'status', 'abc')
        self.assertEqual(status, 0)
        self.assertEqual(managed['settlements']['completed_runs'], 1)
        self.assertIsInstance(self.invoke('poll', 'abc')[1]['settlements'], list)
        poll = self.invoke('schema', 'poll')[1]
        self.assertEqual(poll['properties']['settlements']['type'], 'array')
        summary = self.invoke('schema', 'daemon-status')[1]
        self.assertIn('completed_runs', summary['properties']['settlements']['required'])
        self.assertLessEqual(set(summary['required']), managed.keys())

    def test_real_poll_and_failure_payloads_include_the_typed_contract(self):
        from maa_agent.contracts import Handoff
        self.replace(runner, 'RUNS', self.root)
        self.save(self.root / 'abc/result.json', {'executor': 'completed', 'game_result': 'failed',
                                                  'run_id': 'abc', 'context': {'kind': 'fight'}})
        status, result = self.invoke('poll', 'abc')
        self.assertEqual(status, 0)
        doc = self.invoke('schema', 'poll')[1]
        self.assertLessEqual(set(doc['required']), result.keys())
        handoff = doc['properties']['handoff']
        self.assertEqual(set(handoff['properties']), set(get_type_hints(Handoff)))
        self.assertLessEqual(set(handoff['required']), result['handoff'].keys())
        self.assertIn('failed', doc['properties']['game_result']['enum'])
        code, error = self.invoke('poll', 'not-a-run')
        self.assertEqual(code, 2)
        self.assertLessEqual(set(self.invoke('schema', 'error')[1]['required']), error.keys())

    def test_inspection_and_match_schemas_include_pending_fields_and_practice_limits(self):
        status, queue = self.invoke('schema', 'inspect-missing')
        self.assertEqual(status, 0, queue)
        self.assertIn('pending', queue['required'])
        self.assertIn('fields', queue['properties']['pending']['items']['required'])
        status, report = self.invoke('schema', 'copilot-match')
        self.assertEqual(status, 0, report)
        self.assertIn('report_file', report['required'])
        self.assertNotIn('practice', report['required'])
        self.assertEqual(report['properties']['practice']['properties']['attempts']['maxItems'], 3)
