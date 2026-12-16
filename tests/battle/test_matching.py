"""CLI contracts for account-aware squad selection and practice copies."""
from maa_agent.accounts import account
from maa_agent.battle import intel

from tests.regression_helpers import CliTest


class MatchingTests(CliTest):
    def setUp(self):
        super().setUp()
        self.replace(account, 'DATA', self.root)
        self.replace(intel, 'DATA', self.root)
        self.plan = self.root / 'source.json'
        self.roster = account.account_folder() / 'roster.json'
        self.output = self.root / 'copies'
        self.a = {'name': '甲', 'requirements': {'elite': 1}}
        self.b = {'name': '乙', 'requirements': {'elite': 1}}
        self.save(self.roster, {'scan_complete': True, 'operators': [
            {'name': '甲', 'elite': 2, 'level': 55}, {'name': '乙', 'elite': 2, 'level': 50}]})

    def strategy(self, opers=(), groups=(), actions=None, path=None):
        return self.save(path or self.plan, {
            'stage_name': 'main_01-07', 'opers': list(opers), 'groups': list(groups),
            'actions': actions or [{'type': 'SkillDaemon'}]})

    def lint(self):
        status, data = self.invoke('copilot', 'lint', self.plan, '--account', 'current', '--game-data', self.root)
        self.assertEqual(status, 0, data)
        return data['account']

    def test_flexible_group_leaves_the_only_healer_for_the_other_slot(self):
        self.strategy(groups=[{'name': '通用', 'opers': [self.a, self.b]}, {'name': '核心', 'opers': [self.a]}])
        report = self.lint()
        self.assertEqual([g['selected'] for g in report['groups']], ['乙', '甲'])
        self.assertEqual(report['band'], 'ready')

    def test_duplicate_only_choice_is_a_conflict_not_a_missing_borrowable_operator(self):
        self.strategy([self.a], [{'name': '第二个位置', 'opers': [self.a]}])
        report = self.lint()
        self.assertEqual(report['missing'], [])
        self.assertEqual(report['assignment_conflicts'], ['第二个位置'])
        self.assertFalse(report['all_owned'] or report['support_candidate'] or report['meets_requirements'])
        self.assertEqual(report['band'], 'missing')

    def test_ignored_author_defaults_do_not_trigger_inspection_or_mask_absence(self):
        self.strategy([{'name': '甲', 'requirements': {'elite': 1, 'skill_level': -1, 'potential': -1}},
                       {'name': '丙', 'requirements': {'level': 0}}])
        self.assertEqual(self.lint()['inspection_needed'], [])
        self.assertEqual(self.lint()['unknown_count'], 0)
