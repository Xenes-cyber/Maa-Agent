"""Public batch inspection with disposable accounts and synthetic screens."""
from unittest.mock import Mock, patch

from maa_agent.accounts import account
from maa_agent.battle import intel

from maa_agent import config
from tests.accounts.test_operator_inspection import Badges, detail
from tests.regression_helpers import CliTest, word


class InspectionBatchTests(CliTest):
    def setUp(self):
        super().setUp()
        self.replace(account, 'DATA', self.root)
        self.replace(intel, 'DATA', self.root)
        self.replace(config, 'RUNS', self.root / 'runs')
        self.load = self.stack.enter_context(patch.object(config.Settings, 'load', return_value=self.settings))
        self.roster = account.account_folder() / 'roster.json'
        self.op = {'id': 'char_fixture', 'name': '干员甲', 'elite': 2, 'level': 60, 'rarity': 6,
                   'skill_level': 7, 'masteries': [2, None, None], 'modules': {'Y': 2}}
        self.other = {**self.op, 'id': 'other', 'name': '干员乙', 'skill_level': None}
        self.save(self.roster, {'observed_at': '2026-12-01', 'account': {'key': 'current'}, 'scan_complete': True,
                                'operators': [self.op, self.other]})
        self.plan = self.save(self.root / 'plan.json', {
            'stage_name': 'main_01-07', 'opers': [{'name': '干员甲', 'skill': 2,
                'requirements': {'skill_level': 10, 'module': 1, 'module_level': 2}}],
            'actions': [{'type': 'SkillDaemon'}]})

    def batch(self, *args):
        return self.invoke('inspect-missing', '--game-data', self.root, *args)

    def test_strategy_preview_combines_fields_without_loading_device_or_changing_files(self):
        before = self.roster.read_bytes()
        status, data = self.batch('--plan', self.plan, '--plan', self.plan, '--dry-run')
        self.assertEqual(status, 0, data)
        self.assertEqual([(j['name'], j['fields']) for j in data['pending']],
                         [('干员甲', ['masteries.2', 'modules.X'])])
        self.assertEqual(self.roster.read_bytes(), before)
        self.assertFalse(config.RUNS.exists())
        self.load.assert_not_called()

    def tables(self):
        skill = {'unlockCond': {'phase': 'PHASE_0', 'level': 1}}
        self.save(self.root / 'character_table.json', {
            self.op['id']: {'name': '干员甲', 'skills': [skill, skill]},
            self.other['id']: {'name': '干员乙', 'skills': [skill, skill, skill]}})
        equipment = {'charId': self.op['id'], 'typeName1': 'ABC', 'typeName2': 'X',
                     'unlockEvolvePhase': 'PHASE_2', 'unlockLevel': 60}
        self.save(self.root / 'uniequip_table.json', {'equipDict': {
            'x': equipment, 'y': {**equipment, 'typeName2': 'Y'},
            'extra': {**equipment, 'typeName2': 'D', 'unlockLevel': 65}}})

    def test_all_excludes_absent_slots_locked_modules_and_known_values(self):
        self.tables()
        self.save(self.roster, {'operators': [self.op, {**self.other, 'elite': 1, 'level': 60}]})
        code, report = self.batch('--scope', 'all', '--dry-run')
        self.assertEqual(code, 0, report)
        self.assertEqual({row['name']: row['fields'] for row in report['pending']},
                         {'干员甲': ['masteries.2', 'modules.X'], '干员乙': ['skill_level']})
        self.load.assert_not_called()

    def test_incremental_refreshes_old_fields_and_defers_special_or_uncertain_identities(self):
        self.tables()
        row = {**self.op, 'masteries': [1, 2, None], 'modules': {'X': 2, 'Y': 2}, 'detail_observations': [
            {'observed_at': '2020-01-01T00:00:00Z', 'facts': {'skill_level': 7, 'masteries': [1, 2, None]}},
            {'observed_at': '2099-01-01T00:00:00Z', 'facts': {'masteries': [None, 2, None]}}]}
        self.save(self.roster, {'operators': [row, {**self.other, 'special_training': True}],
                                'owned_without_details': [{'name': '干员丙', 'own': True}]})
        code, data = self.batch('--scope', 'incremental', '--max-age-days', '7', '--dry-run')
        self.assertEqual(code, 0, data)
        self.assertEqual([row['fields'] for row in data['pending']], [['masteries.1', 'skill_level']])
        self.assertEqual({row['name'] for row in data['deferred']}, {'干员乙', '干员丙'})
        self.assertEqual(self.batch('--scope', 'all', '--dry-run')[1]['pending'], [])

    def screens(self, *frames):
        self.stack.enter_context(patch('maa_agent.execution.ownership.device_lock'))
        self.stack.enter_context(patch('maa_agent.artifacts.retention.retention_scope'))
        self.stack.enter_context(patch('maa_agent.accounts.inspection.time.sleep'))
        self.stack.enter_context(patch('maa_agent.accounts.leveling.execute_core', return_value={'executor': 'completed'}))
        vision = Mock(last_image=Badges([2, 3, None]))
        vision.observe.side_effect = frames
        vision.home.return_value = {'state': 'home'}
        vision.read_words.return_value = []
        self.stack.enter_context(patch('maa_agent.device.vision.Vision', return_value=vision))
        return vision

    def test_inspection_updates_only_confirmed_data_then_rechecking_the_plan_requires_no_device(self):
        page = {'words': [word('基础数值', (40, 68, 150, 32)), word('ABC-X', (815, 190, 50, 21)),
                          word('MAX', (816, 228, 44, 16))]}
        self.stack.enter_context(patch('maa_agent.device.vision.wait'))
        self.screens(detail(), detail(), page, page, detail())
        code, report = self.batch('--plan', self.plan)
        self.assertEqual(code, 0, report)
        self.assertEqual(report['status'], 'complete')
        self.assertEqual(report['inspected'][0]['confirmed_facts']['masteries'][1], 3)
        self.assertEqual(report['pending'], [])
        self.load.reset_mock()
        self.assertEqual(self.batch('--plan', self.plan)[1]['pending'], [])
        self.load.assert_not_called()
        _, lint = self.invoke('copilot', 'lint', self.plan, '--account', 'current', '--game-data', self.root)
        self.assertEqual(lint['account']['band'], 'ready')

    def test_limit_and_resume_keep_only_pending_people_and_are_bound_to_account_and_id(self):
        self.tables()
        first, next_op = ({**row, 'elite': 1, 'skill_level': None} for row in (self.op, self.other))
        self.save(self.roster, {'observed_at': '2026-12-01', 'operators': [first, next_op]})
        self.screens(detail(), detail(), detail('干员乙'), detail('干员乙'))
        code, result = self.batch('--scope', 'all', '--limit', '1')
        self.assertEqual(code, 0, result)
        self.assertEqual(result['status'], 'incomplete')
        self.assertEqual([x['name'] for x in result['pending']], ['干员乙'])
        resume = ['--resume', result['run_id']]
        self.assertNotEqual(self.batch(*resume, '--account', 'other')[0], 0)
        original = self.roster.read_bytes()
        self.save(self.roster, {'operators': [{**next_op, 'id': 'different'}]})
        self.assertEqual(self.batch(*resume)[0], 3)
        self.roster.write_bytes(original)
        code, complete = self.batch(*resume)
        self.assertEqual(code, 0, complete)
        self.assertEqual(complete['pending'], [])
        self.assertEqual([x['name'] for x in complete['inspected']], ['干员乙'])
        self.assertEqual(self.batch(*resume)[1]['inspected'], [])

    def test_locked_job_stays_explicit_and_mismatched_account_never_starts_inspection(self):
        self.tables()
        self.save(self.roster, {'account': {'key': 'current'}, 'operators': [{**self.op, 'level': 54}]})
        code, data = self.batch('--plan', self.plan, '--dry-run')
        self.assertEqual(code, 0)
        self.assertEqual(data['pending'][0]['fields'], ['masteries.2'])
        self.assertEqual(data['deferred'][0]['fields'], ['modules.X'])
        self.save(self.roster, {'account': {'key': 'wrong'}, 'operators': [self.op]})
        self.assertEqual(self.batch('--plan', self.plan)[0], 3)
        self.load.assert_not_called()

    def test_character_wins_over_same_named_trap_and_locked_masteries_are_known_gaps(self):
        self.tables()
        path = self.root / 'character_table.json'
        values = config.read_json(path)
        values['trap_001'] = {'name': '干员甲', 'profession': 'TRAP'}
        self.save(path, values)
        self.assertEqual(self.batch('--plan', self.plan, '--dry-run')[1]['pending'][0]['name'], '干员甲')
        self.save(self.roster, {'operators': [{**self.op, 'skill_level': 5, 'masteries': None}]})
        code, report = self.invoke('copilot', 'lint', self.plan, '--account', 'current', '--game-data', self.root)
        self.assertEqual(code, 0, report)
        self.assertEqual(report['account']['band'], 'train')
        self.assertEqual(report['account']['inspection_needed'], [{'name': '干员甲', 'fields': ['modules.X']}])

    def test_wrong_identity_stops_before_next_person_and_only_resume_pending_is_listed(self):
        self.tables()
        self.save(self.roster, {'operators': [{**self.op, 'skill_level': None}, self.other]})
        vision = self.screens(detail('干员乙'), detail('干员乙'))
        before = self.roster.read_bytes()
        status, failed = self.batch()
        self.assertEqual(status, 3, failed)
        self.assertEqual(failed['executor'], 'error')
        vision.home.assert_not_called()
        self.assertEqual(self.roster.read_bytes(), before)
        self.assertEqual(self.batch('--resume', failed['run_id'], '--dry-run')[1]['pending'], failed['pending'])

    def test_parent_cancellation_before_second_frame_prevents_writeback_and_home(self):
        self.tables()
        self.save(self.roster, {'operators': [{**self.op, 'skill_level': None}, self.other]})
        vision = self.screens()
        before = self.roster.read_bytes()

        def cancel(**kwargs):
            for file in config.RUNS.glob('*/result.json'):
                if config.read_json(file)['context']['kind'] == 'inspect-missing':
                    file.with_name('cancel').touch()
            return detail()

        vision.observe.side_effect = cancel
        _, result = self.batch()
        self.assertEqual(result['executor'], 'cancelled')
        self.assertEqual(len(result['pending']), 2)
        vision.home.assert_not_called()
        self.assertEqual(self.roster.read_bytes(), before)

    def test_match_inspect_is_explicit_and_rechecks_the_same_plan_after_observation(self):
        args = ('copilot', 'match', '1-7', '--file', self.plan, '--game-data', self.root,
                '--output-dir', self.root / 'matched', '--full')
        preview = self.invoke(*args)[1]
        self.assertEqual(preview['status'], 'inspection_needed')
        self.load.assert_not_called()
        page = {'words': [word('基础数值', (40, 68, 150, 32)), word('ABC-X', (815, 190, 50, 21)),
                          word('MAX', (816, 228, 44, 16))]}
        self.stack.enter_context(patch('maa_agent.device.vision.wait'))
        self.screens(detail(), detail(), page, page, detail())
        code, report = self.invoke(*args, '--inspect')
        self.assertEqual(code, 0, report)
        self.assertEqual(report['inspection']['status'], 'complete')
        self.assertEqual(report['inspection_needed'], [])
        self.assertEqual(report['candidates'][0]['account']['band'], 'ready')
        self.assertEqual(report['candidates'][0]['replacements'], [])
        self.assertEqual(len(report['inspection']['inspected']), 1)

    def test_queue_preview_is_bounded_and_full_can_list_the_entire_roster_offline(self):
        self.save(self.roster, {'operators': [{**self.other, 'name': f'干员{i}', 'id': f'char_{i}'} for i in range(400)]})
        code, brief = self.batch('--dry-run')
        self.assertEqual(code, 0)
        self.assertEqual(brief['pending_count'], 400)
        self.assertLess(len(brief['pending']), 400)
        self.assertTrue(brief['truncated'])
        self.assertEqual(len(self.batch('--dry-run', '--full')[1]['pending']), 400)
        self.load.assert_not_called()

    def test_confirmed_low_skill_closes_unavailable_mastery_jobs_without_fabricating_zero(self):
        self.tables()
        row = {**self.other, 'masteries': None, 'modules': None}
        self.save(self.roster, {'operators': [row]})
        frame = {'words': [word('干员乙', (65, 500, 108, 36)), word('RANK 5', (1100, 330, 80, 20))]}
        self.screens(frame, frame)
        code, result = self.batch('--scope', 'all')
        self.assertEqual(code, 0, result)
        self.assertEqual(result['pending'], [])
        self.assertEqual(result['status'], 'complete')
        saved = config.read_json(self.roster)['operators'][0]
        self.assertEqual(saved['skill_level'], 5)
        self.assertIsNone(saved['masteries'])

    def test_targeted_mastery_retains_other_slots_and_does_not_record_unrequested_modules(self):
        self.tables()
        plan = config.read_json(self.plan)
        plan['opers'][0]['requirements'] = {'skill_level': 10}
        self.save(self.plan, plan)
        self.screens(detail(), detail())
        code, result = self.batch('--plan', self.plan)
        self.assertEqual(code, 0, result)
        after = config.read_json(self.roster)['operators'][0]
        self.assertEqual(after['modules'], {'Y': 2})
        self.assertEqual(after['masteries'], [2, 3, None])
