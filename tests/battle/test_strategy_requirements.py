from unittest.mock import patch

from maa_agent.accounts import account
from maa_agent.battle import copilot, intel, requirements

from tests.regression_helpers import IsolatedTest


class StrategyRequirementsTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.replace(account, 'DATA', self.root)
        self.replace(copilot, 'metadata', lambda settings: [{'code': '1-7', 'stageId': 'main_01-07'}])
        self.roster = {'scan_complete': True, 'operators': [{'name': 'A', 'level': 50, 'elite': 2}],
                       'owned_without_details': [{'name': 'A', 'own': True}, {'name': 'B', 'own': True}]}
        self.save(account.account_folder() / 'roster.json', self.roster)
        self.documents = [{'stage_name': 'main_01-07', 'opers': [{'name': name, 'requirements': {'level': 50}}]}
                          for name in ('C', 'B', 'A')]
        rows = [{'id': i, 'content': doc} for i, doc in enumerate(self.documents)]
        self.replace(copilot, 'request', lambda *args: {'data': rows})

    def test_only_account_search_loads_character_data(self):
        with patch.object(intel, 'character_index') as load:
            rows = copilot.search(self.settings, '1-7')['candidates']
        load.assert_not_called()
        self.assertEqual([row['id'] for row in rows], [0, 1, 2])
        self.assertTrue(all('account' not in row for row in rows))

    def test_one_index_per_search_preserves_order_and_unknown_details(self):
        with patch.object(intel, 'character_index', return_value={}) as load, \
                patch.object(requirements, 'index_roster', wraps=requirements.index_roster) as index:
            rows = copilot.search(self.settings, '1-7', owned_only=True)['candidates']
        load.assert_called_once()
        index.assert_called_once()
        self.assertEqual([row['id'] for row in rows], [2, 1])
        self.assertEqual([row['account']['band'] for row in rows], ['ready', 'unchecked'])
        for row in rows:
            expected = copilot.assess_roster(self.documents[row['id']], self.roster, {})
            self.assertEqual(row['account'], expected)

    def test_group_ranking_keeps_stable_ties_and_excludes_summons(self):
        doc = {'opers': [{'name': 'token'}], 'groups': [
            {'name': 'first', 'opers': [{'name': 'B'}, {'name': 'A'}]},
            {'name': 'second', 'opers': [{'name': 'A'}, {'name': 'A', 'requirements': {'elite': 2}}]},
            {'name': 'empty', 'opers': []}]}
        result = copilot.assess_roster(doc, self.roster, {'token': {'profession': 'TOKEN'}})
        self.assertEqual([group['selected'] for group in result['groups']], ['B', 'A', None])
        self.assertEqual(result['system_entities'], ['token'])
        self.assertEqual(result['missing'], ['empty'])
        self.assertEqual((result['band'], result['unknown_count']), ('borrow_candidate', 1))

    def test_adaptation_preserves_original_and_reports_sequential_changes(self):
        source = self.save(self.root / 'original.json', {'stage_name': 'main_01-07', 'difficulty': 2,
                           'opers': [{'name': 'A'}], 'groups': [{'opers': [{'name': 'A', 'requirements': {'elite': 1}}]}],
                           'actions': [{'type': 'Deploy', 'name': 'A'}]})
        before = source.read_bytes()
        result = copilot.adapt(source, self.root / 'adapted.json', ['A=B', 'B=C'], difficulty=3, relax=True)
        self.assertEqual(source.read_bytes(), before)
        self.assertEqual(result['changes'], [
            {'replace': ['A', 'B'], 'hits': 3}, {'replace': ['B', 'C'], 'hits': 3},
            {'difficulty': [2, 3]}, {'relaxed_requirements': [{'name': 'C', 'requirements': {'elite': 1}}]}])
