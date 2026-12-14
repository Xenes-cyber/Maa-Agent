import json

from tests.regression_helpers import CliTest


class CopilotEditTests(CliTest):
    def setUp(self):
        super().setUp()
        self.spec = {'name': '甲', 'skill': 3, 'skill_usage': 2, 'skill_times': 1,
                     'requirements': {'elite': 2, 'module': 'X'}}
        self.other = {'name': '乙', 'skill': 2, 'requirements': {'elite': 1}}
        self.document = {'stage_name': 'main_01-07', 'opers': [self.spec, self.other],
                         'groups': [{'name': '替补', 'opers': [self.spec]}],
                         'actions': [{'type': 'Deploy', 'name': '甲', 'location': [2, 3], 'direction': 'Right'},
                                     {'type': 'Skill', 'name': '甲', 'pre_delay': 750}]}
        self.source = self.save(self.root / 'original.json', self.document)
        self.output = self.root / 'edited.json'

    def adapt(self, *args):
        status, result = self.invoke('copilot', 'adapt', self.source, '--output', self.output, *args)
        self.assertEqual(json.loads(self.source.read_text('utf8')), self.document)
        return status, result

    def test_reset_old_slot_and_requirements_only_on_replacements(self):
        status, report = self.adapt('--replace', '甲=丙')
        self.assertEqual(status, 0, report)
        saved = json.loads(self.output.read_text('utf8'))
        self.assertEqual(saved['opers'][1], self.other)
        for row in (saved['opers'][0], saved['groups'][0]['opers'][0]):
            self.assertEqual(row, {'name': '丙', 'skill_usage': 2, 'skill_times': 1})
        self.assertEqual([a['name'] for a in saved['actions']], ['丙', '丙'])
        change = report['changes'][0]
        self.assertEqual(change['hits'], 4)
        self.assertEqual(change['previous'][0]['skill'], 3)
        self.assertEqual(change['previous'][0]['requirements'], self.spec['requirements'])
        self.assertEqual(saved['maa_agent_adaptations'][-1]['changes'], report['changes'])

    def test_explicit_slot_and_repeatable_single_action_changes(self):
        status, report = self.adapt('--replace', '甲=丙:1', '--patch-action', '1.direction=up',
                                    '--patch-action', '1.location=[4, 6]', '--patch-action', '1.costs=19',
                                    '--patch-action', '2.pre_delay=0', '--note', '调整练习副本')
        self.assertEqual(status, 0, report)
        saved = json.loads(self.output.read_text('utf8'))
        self.assertEqual(saved['opers'][0]['skill'], 1)
        self.assertEqual(saved['groups'][0]['opers'][0]['skill'], 1)
        self.assertNotIn('requirements', saved['opers'][0])
        self.assertEqual(saved['actions'][0], {'name': '丙', 'type': 'Deploy', 'location': [4, 6],
                                               'costs': 19, 'direction': 'Up'})
        self.assertEqual(saved['actions'][1]['pre_delay'], 0)
        self.assertEqual(report['changes'][-1], {'action': 2, 'field': 'pre_delay', 'before': 750, 'after': 0})

    def test_changing_only_a_slot_keeps_same_operator_requirements(self):
        status, _ = self.adapt('--replace', '甲=甲:2')
        self.assertEqual(status, 0)
        saved = json.loads(self.output.read_text('utf8'))
        self.assertEqual(saved['opers'][0], {**self.spec, 'skill': 2})

    def test_preservation_flag_keeps_legacy_settings(self):
        status, _ = self.adapt('--replace', '甲=丙', '--keep-operator-settings')
        self.assertEqual(status, 0)
        saved = json.loads(self.output.read_text('utf8'))
        self.assertEqual(saved['opers'][0], {**self.spec, 'name': '丙'})

    def test_bad_edits_leave_no_output(self):
        actions = self.save(self.root / 'actions.json', self.document['actions'])
        for args in [('--replace', '甲=丙:4'), ('--replace', '甲=丙:0'), ('--replace', '甲=丙:'),
                     ('--replace', '甲=丙:x'), ('--replace', '甲=:2'), ('--replace', '甲=丙:1:2'),
                     ('--replace', '甲=丙=丁'), ('--actions', actions, '--patch-action', '1.costs=1'),
                     ('--patch-action', '1.costs=1', '--patch-action', '1.costs=2'),
                     ('--keep-operator-settings', '--relax-requirements')]:
            with self.subTest(args=args):
                self.assertEqual(self.adapt(*args)[0], 2)
                self.assertFalse(self.output.exists())
        for invalid in ('0.costs=1', '3.costs=10', '1.type=Click', '1.costs=-2', '1.costs=9999999999',
                        '1.pre_delay=1.5', '1.location=[false,1]', '1.location=[4,-1]', '1.location=1,2',
                        '1.direction=North', '2.direction=Right', '1.name=丙', '1.location=[1]', '2.pre_delay=nan'):
            with self.subTest(patch_action=invalid):
                self.assertEqual(self.adapt('--patch-action', invalid)[0], 2)
                self.assertFalse(self.output.exists())

    def test_failed_late_edit_preserves_existing_destination_and_input_cannot_be_destination(self):
        self.output.write_text('keep', encoding='utf8')
        self.assertEqual(self.adapt('--patch-action', '1.costs=3', '--patch-action', '5.costs=2')[0], 2)
        self.assertEqual(self.output.read_text('utf8'), 'keep')
        self.output = self.source
        self.assertEqual(self.adapt('--replace', '甲=丙')[0], 2)
