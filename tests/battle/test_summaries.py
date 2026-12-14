import json
import os
from pathlib import Path
from unittest.mock import patch

from maa_agent.accounts import account
from maa_agent.battle import copilot
from maa_agent.config import local_options as real_options

from maa_agent import config
from tests.regression_helpers import CliTest


class SummaryTests(CliTest):
    def setUp(self):
        super().setUp()
        self.replace(config, 'RUNTIME', self.root / 'cache')
        self.stack.enter_context(patch('maa_agent.config.Settings.load', return_value=self.settings))

    def test_map_summary_and_full_file_preserve_all_source_information(self):
        self.save(self.root / 'stage_table.json', {'stages': {'main': {'levelId': 'l', 'code': '1-7'}}})
        tiles = [{'buildableType': value, 'tileKey': 'road'} for value in (1, 'RANGED', 'ALL', 'NONE')]
        level = {'mapData': {'map': [[0, 1, 2, 3]], 'tiles': tiles}, 'routes': [None],
                 'enemyDbRefs': [{'id': 'e1', 'level': 3}], 'waves': [{'data': 'a' * 1000}] * 120,
                 'runes': [{'key': 'tide'}], 'predefines': {'characterInsts': [{'key': 'test'}]}}
        self.save(self.root / 'levels/l.json', level)
        command = ('intel', 'stage', '1-7', '--game-data', self.root)
        status, raw = self.invoke_raw(*command)
        self.assertEqual(status, 0)
        self.assertLess(len(raw.encode()), 3000)
        result = json.loads(raw)
        self.assertNotIn('cells', result['tiles'])
        self.assertEqual((result['tiles']['width'], result['tiles']['height']), (4, 1))
        self.assertEqual(result['tiles']['deployable'], {'ground': 1, 'high_ground': 1, 'both': 1, 'other': 1})
        self.assertEqual(result['wave_count'], 120)
        self.assertEqual(result['unavailable_route_count'], 1)
        self.assertEqual(result['enemies'][0]['id'], 'e1')
        self.assertIn('tide', result['mechanics']['runes'])
        code, full = self.invoke(*command, '--full')
        self.assertEqual(code, 0)
        saved = config.read_json(result['file'])
        self.assertEqual(saved['waves'], level['waves'])
        self.assertEqual(full, {'file': result['file'], **saved})
        with patch.object(config, 'local_options', return_value={'MAA_AGENT_FULL_OUTPUT': 'True'}):
            self.assertEqual(self.invoke(*command)[1], full)
            self.assertEqual(self.invoke(*command, '--compact')[1], result)

    def search(self, count=20):
        self.replace(account, 'DATA', self.root)
        self.replace(copilot, 'metadata', lambda settings: [{'code': '1-7', 'stageId': 'main'}])
        self.stack.enter_context(patch('maa_agent.battle.intel.character_index', return_value={}))
        self.save(account.account_folder() / 'roster.json', {'operators': [{'name': '甲'}]})
        plan = {'stage_name': 'main', 'doc': {'title': '标题', 'details': '这是一条很长的备注' * 300},
                'opers': [{'name': '甲', 'skill': 1, 'requirements': {'skill_level': 10}}]}
        self.replace(copilot, 'request', lambda *args: {'data': [
            {'id': i, 'content': plan} for i in range(count)]})
        return ('copilot', 'search', '1-7', '--account', 'current', '--limit', count)

    def test_search_shortens_docs_and_keeps_ranking_and_account_gaps(self):
        command = self.search()
        status, raw = self.invoke_raw(*command)
        self.assertEqual(status, 0)
        self.assertLess(len(raw.encode()), 28 * 1024)
        result = json.loads(raw)
        self.assertEqual([item['id'] for item in result['candidates']], list(range(20)))
        row = result['candidates'][0]
        self.assertEqual(row['doc']['title'], '标题')
        self.assertLess(len(row['doc']['details']), 150)
        self.assertTrue(row['doc_truncated'])
        self.assertEqual(row['account']['band'], 'unchecked')
        self.assertEqual(row['account']['inspection_needed'], [{'name': '甲', 'fields': ['masteries.1']}])
        self.assertNotIn('operators', row['account'])
        self.assertEqual(Path(result['file']).parent, config.RUNTIME)
        saved = config.read_json(result['file'])
        status, full = self.invoke(*command, '--full')
        self.assertEqual(status, 0)
        self.assertEqual(full, saved)
        self.assertGreater(len(full['candidates'][0]['doc']['details']), 1000)

    def test_large_pages_retain_json_and_indicate_where_to_find_the_rest(self):
        command = self.search(100)
        status, raw = self.invoke_raw(*command)
        result = json.loads(raw)
        self.assertEqual(status, 0)
        self.assertLess(len(raw.encode()), 28 * 1024)
        self.assertEqual(result['candidate_count'], 100)
        self.assertTrue(result['truncated'])
        self.assertEqual(len(config.read_json(result['file'])['candidates']), 100)

    def test_output_mode_uses_local_configuration_and_explicit_flags_win(self):
        self.replace(config, 'ROOT', self.root)
        self.replace(config, 'local_options', real_options)
        self.stack.enter_context(patch.dict(os.environ))
        os.environ.pop('MAA_AGENT_SETTINGS', None)
        os.environ.pop('MAA_AGENT_FULL_OUTPUT', None)
        command = self.search(1)
        (self.root / '.env').write_text('MAA_AGENT_FULL_OUTPUT=1', encoding='utf8')
        self.assertNotIn('file', self.invoke(*command)[1])
        toml = self.root / 'config/agent.toml'
        toml.parent.mkdir(exist_ok=True)
        toml.write_text('full_output = false', encoding='utf8')
        self.assertIn('file', self.invoke(*command)[1])
        toml.write_text('full_output = true', encoding='utf8')
        self.assertNotIn('file', self.invoke(*command)[1])
        self.assertIn('file', self.invoke(*command, '--compact')[1])
        os.environ['MAA_AGENT_FULL_OUTPUT'] = '0'
        self.assertIn('file', self.invoke(*command)[1])
        self.assertNotIn('file', self.invoke(*command, '--full')[1])
        os.environ['MAA_AGENT_FULL_OUTPUT'] = 'True'
        self.assertNotIn('file', self.invoke(*command)[1])

    def test_search_needs_only_a_local_index_before_querying_prts(self):
        root = self.root / 'data'
        for variable, relative in (('MAA_AGENT_RESOURCE_DIR', ''), ('MAA_DATA_DIR', 'resource'),
                                   ('MAA_AGENT_DATA_DIR', 'MaaResource/resource')):
            folder = root / variable
            self.save(folder / relative / 'Arknights-Tile-Pos/overview.json', {'main_01-07': {'code': '1-7'}})
            with self.subTest(variable=variable), patch.dict(os.environ, {variable: str(folder)}, clear=True), \
                    patch.object(config.Settings, 'load', side_effect=AssertionError('no profile or ADB')), \
                    patch.object(config, 'cli_executable', side_effect=ValueError('no CLI')), \
                    patch.object(copilot, 'request', return_value={'data': []}) as request:
                status, result = self.invoke('copilot', 'search', '1-7')
                self.assertEqual(status, 0, result)
                self.assertEqual(request.call_args.args[1]['levelKeyword'], 'main_01-07')
                self.assertEqual(result['candidate_count'], 0)

    def test_script_compatibility_toggle_and_read_only_cache(self):
        command = self.search(1)
        with patch.dict('os.environ', {'MAA_AGENT_FULL_OUTPUT': '1'}), \
                patch.object(config, 'write_json', side_effect=PermissionError('read-only cache')):
            status, complete = self.invoke(*command)
            self.assertEqual(status, 0)
            self.assertIn('operators', complete['candidates'][0]['account'])
            status, summary = self.invoke(*command, '--compact')
            self.assertEqual(status, 0)
            self.assertIsNone(summary['file'])
            self.assertEqual(summary['candidates'][0]['id'], complete['candidates'][0]['id'])
            self.assertEqual(summary['next'], 'retry_with_full')
