import os
from unittest.mock import patch

from tests.regression_helpers import CliTest


class ChainPreflightTests(CliTest):
    def setUp(self):
        super().setUp()
        self.folder = self.root / '活动'
        self.maps = self.root / 'resources/Arknights-Tile-Pos/overview.json'
        self.stack.enter_context(patch.dict(os.environ, {'MAA_AGENT_RESOURCE_DIR': str(self.root / 'resources'),
                                                         'MAA_AGENT_CLI': str(self.root / 'missing.exe')}))
        self.stack.enter_context(patch('maa_agent.battle.workflow.device_lock', side_effect=AssertionError('device access')))
        self.save(self.maps, {'act_01': {'code': 'EX-1'}, 'act_02': {'code': 'EX-2'}})

    def plan(self, file, stage_id):
        return self.save(self.folder / file, {'stage_name': stage_id, 'actions': [{'type': 'SpeedUp'}]})

    def test_check_only_reports_all_broken_stages_without_a_profile_or_device(self):
        self.plan('one.json', 'act_01')
        self.plan('three.json', 'act_03')
        manifest = self.save(self.folder / 'chain.json', [
            {'stage': 'EX-1', 'file': 'one.json'},
            {'stage': 'EX-2', 'file': 'missing.json'},
            {'stage': 'EX-3', 'file': 'three.json'},
            {'stage': 'ST-1', 'type': 'story'},
        ])
        status, result = self.invoke('advance-chain', manifest, '--check-only')
        self.assertEqual(status, 2)
        self.assertFalse(result['valid'])
        self.assertFalse(result['device_access'])
        self.assertEqual([s['status'] for s in result['stages']], ['ready', 'blocked', 'blocked', 'story'])
        self.assertEqual([s['issues'][0]['code'] for s in result['stages'] if s['issues']],
                         ['missing_copilot', 'stage_unavailable'])
        self.assertNotIn('run_id', result)

    def test_regular_run_stops_before_the_first_action_on_an_invalid_later_document(self):
        from maa_agent.battle.workflow import advance_chain

        self.plan('one.json', 'act_01')
        self.plan('two.json', 'other_activity')
        manifest = self.save(self.folder / 'chain.json', [
            {'stage': 'ST-1', 'type': 'story'}, {'stage': 'EX-1', 'file': 'one.json'},
            {'stage': 'EX-2', 'file': 'two.json'},
        ])
        result = advance_chain(self.settings, manifest)
        self.assertFalse(result['completed'])
        self.assertEqual(result['stages'], [])
        self.assertEqual(result['preflight']['stages'][2]['issues'][0]['code'], 'stage_mismatch')
        self.assertFalse(result['device_access'])

    def test_selected_suffix_uses_per_entry_difficulty_and_reused_code(self):
        self.save(self.maps, {'old_01': {'code': 'EX-1'}, 'act_01': {'code': 'EX-1'},
                              'main_02': {'code': '2-1'}, 'tough_02': {'code': '2-1'}})
        self.plan('two.json', 'tough_02')
        self.plan('one.json', 'act_01')
        manifest = self.save(self.folder / 'chain.json', [
            {'stage': 'bad-prefix', 'file': 'absent'}, {'stage': 'EX-1', 'file': 'one.json'},
            {'stage': '2-1', 'file': 'two.json', 'difficulty': 'adverse', 'activity': None},
        ])
        status, result = self.invoke('advance-chain', manifest, '--check-only', '--from', 'ex-1')
        self.assertNotEqual(status, 0)
        self.assertEqual(result['stages'][0]['status'], 'needs_confirmation')
        status, result = self.invoke('advance-chain', manifest, '--check-only', '--from', 'ex-1', '--activity', 'act')
        self.assertEqual(status, 0, result)
        self.assertEqual(result['skipped_stages'], ['bad-prefix'])
        self.assertEqual([(s['index'], s['stage_id']) for s in result['stages']], [(2, 'act_01'), (3, 'tough_02')])

    def test_bad_route_bad_options_and_invalid_json_are_all_reported(self):
        self.plan('one.json', 'act_01')
        self.save(self.folder / 'route.json', [{'action': 'click', 'expect_state': 'map', 'values': [-3, 2]}])
        (self.folder / 'bad.json').write_text('{', encoding='utf-8')
        manifest = self.save(self.folder / 'chain.json', [
            {'stage': 'ST-1', 'type': 'story', 'navigation': 'route.json'},
            {'stage': 'EX-1', 'file': 'one.json', 'frame_interval': 0.1},
            {'stage': 'EX-2', 'file': 'bad.json'},
        ])
        status, result = self.invoke('advance-chain', manifest, '--check-only')
        self.assertEqual(status, 2)
        self.assertEqual([s['issues'][0]['code'] for s in result['stages']],
                         ['invalid_navigation', 'invalid_options', 'invalid_copilot'])

    def test_absent_or_invalid_resource_index_is_not_a_success(self):
        self.plan('one.json', 'act_01')
        manifest = self.save(self.folder / 'chain.json', [{'stage': 'EX-1', 'file': 'one.json'}])
        self.maps.unlink()
        for bad in (None, {'map': {'code': ['EX-1']}}):
            if bad:
                self.save(self.maps, bad)
            status, result = self.invoke('advance-chain', manifest, '--check-only')
            self.assertEqual(status, 2)
            self.assertEqual(result['stages'][0]['issues'][0]['code'], 'map_index_unavailable')

    def test_story_only_check_needs_no_index(self):
        manifest = self.save(self.folder / 'story.json', [{'stage': 'ST-1', 'type': 'story'}])
        self.maps.unlink()
        status, result = self.invoke('advance-chain', manifest, '--check-only')
        self.assertEqual(status, 0)
        self.assertTrue(result['valid'])

    def test_check_only_reports_invalid_entries_alongside_unrelated_missing_files(self):
        self.plan('one.json', 'act_01')
        manifest = self.save(self.folder / 'chain.json', [
            None, {'stage': 'EX-2'}, {'stage': 'EX-1', 'file': 'one.json', 'navigation': 3},
            {'stage': 'EX-1', 'file': 'one.json', 'startup': 'false'},
            {'stage': 'EX-2', 'file': 'absent.json'}, {'stage': 'EX-1', 'file': 'one.json'}])
        status, result = self.invoke('advance-chain', manifest, '--check-only')
        self.assertEqual(status, 2)
        self.assertEqual([s['status'] for s in result['stages']], ['blocked'] * 5 + ['ready'])
        self.assertEqual(result['stages'][4]['issues'][0]['code'], 'missing_copilot')

    def test_no_profile_check_catches_invalid_route_deadline_and_real_flag_types(self):
        self.plan('one.json', 'act_01')
        self.save(self.folder / 'bad.json', [{'action': 'home', 'timeout': 'soon'}])
        manifest = self.save(self.folder / 'chain.json', [
            {'stage': 'EX-1', 'file': 'one.json', 'navigation': 'bad.json'},
            {'stage': 'EX-1', 'file': 'one.json', 'borrow_missing': None},
            {'stage': 'EX-1', 'file': 'one.json', 'frame_interval': False},
        ])
        status, result = self.invoke('advance-chain', manifest, '--check-only')
        self.assertEqual(status, 2)
        self.assertEqual([s['status'] for s in result['stages']], ['blocked'] * 3)
