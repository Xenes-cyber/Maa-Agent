from maa_agent.accounts import account
from maa_agent.battle.copilot import assess_roster

from tests.regression_helpers import CliTest


class TrainingChecks(CliTest):
    def setUp(self):
        super().setUp()
        self.replace(account, 'DATA', self.root)
        self.operator = {'name': '干员甲', 'elite': 2, 'level': 60, 'skill_level': 7,
                         'masteries': [3, 0, None], 'modules': {'ABC-X': 1, 'Y': 3, 'B': 2}}
        self.roster = {'operators': [self.operator]}

    def check(self, requirements, **spec):
        content = {'opers': [{'name': '干员甲', 'requirements': requirements, **spec}]}
        return assess_roster(content, self.roster, {})

    def test_only_the_requested_branch_counts_toward_module_level(self):
        cases = [(1, 1, 'ready'), (1, 3, 'train'), (2, 3, 'ready'), (5, 2, 'ready'),
                 (5, 3, 'train'), (3, 1, 'unchecked'), (8, 1, 'unchecked'), (0, 2, 'unchecked')]
        for branch, level, band in cases:
            with self.subTest(branch=branch, level=level):
                result = self.check({'module': branch, 'module_level': level})
                self.assertEqual(result['band'], band)
                self.assertEqual(result['gap_count'], int(band == 'train'))
        gap = self.check({'module_level': 3, 'module': 1})['operators'][0]['differences']
        self.assertEqual((gap[0]['branch'], gap[0]['actual'], gap[0]['required']), ('X', 1, 3))

    def test_unspecified_skill_never_borrows_mastery_from_skill_one(self):
        for skill, expected in [(None, 'unchecked'), (0, 'unchecked'), (1, 'ready'), (2, 'train'), (3, 'unchecked')]:
            with self.subTest(skill=skill):
                args = {} if skill is None else {'skill': skill}
                self.assertEqual(self.check({'skill_level': 10}, **args)['band'], expected)

    def test_local_lint_lists_only_unknown_details_of_selected_operators(self):
        self.save(account.account_folder() / 'roster.json', self.roster)
        file = self.save(self.root / 'plan.json', {
            'stage_name': 'act_01', 'actions': [{'type': 'SkillDaemon'}],
            'opers': [{'name': '干员甲', 'skill': 3, 'requirements': {'skill_level': 10, 'module': 4}},
                      {'name': '干员乙', 'requirements': {'module': 5}}],
            'groups': [{'name': '任选', 'opers': [
                {'name': '干员甲', 'skill': 3, 'requirements': {'skill_level': 10}},
                {'name': '干员甲', 'skill': 1, 'requirements': {'skill_level': 10}}]}]})
        status, result = self.invoke('copilot', 'lint', file, '--account', 'current', '--game-data', self.root)
        self.assertEqual(status, 0, result)
        self.assertEqual(result['account']['missing'], ['干员乙'])
        self.assertEqual(result['account']['inspection_needed'],
                         [{'name': '干员甲', 'fields': ['masteries.3', 'modules.D']}])
        self.assertTrue(result['valid'])
