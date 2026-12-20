"""CLI contracts for account-aware squad selection and practice copies."""
import io
import json
import ssl
import unittest
from http.client import IncompleteRead, RemoteDisconnected
from pathlib import Path
from unittest.mock import MagicMock, call, patch
from urllib.error import HTTPError, URLError

from maa_agent.accounts import account
from maa_agent.battle import copilot, intel

from maa_agent import config
from tests.regression_helpers import CliTest


class CopilotRequestTests(unittest.TestCase):
    def test_transient_connection_failure_retries_the_same_query(self):
        for error in (ssl.SSLError('UNEXPECTED_EOF_WHILE_READING'), URLError('reset'),
                      TimeoutError(), ConnectionResetError(), RemoteDisconnected()):
            response = io.BytesIO(b'{"status_code":200,"data":{"id":12}}')
            with self.subTest(error=error), patch.object(copilot, 'urlopen', side_effect=[error, response]) as open_url, \
                    patch.object(copilot.time, 'sleep') as sleep:
                self.assertEqual(copilot.request('query', {'page': 2}), {'id': 12})
                self.assertEqual([c.args[0].full_url for c in open_url.call_args_list],
                                 ['https://prts.maa.plus/copilot/query?page=2'] * 2)
                sleep.assert_called_once_with(.5)

    def test_incomplete_response_retries_the_read_from_a_new_connection(self):
        broken = MagicMock()
        broken.__enter__.return_value.read.side_effect = IncompleteRead(b'{')
        complete = io.BytesIO(b'{"status_code":200,"data":42}')
        with patch.object(copilot, 'urlopen', side_effect=[broken, complete]), patch.object(copilot.time, 'sleep') as sleep:
            self.assertEqual(copilot.request('get/42'), 42)
        broken.__exit__.assert_called_once()
        sleep.assert_called_once_with(.5)

    def test_persistent_tls_error_raises_after_three_attempts(self):
        failure = ssl.SSLError('UNEXPECTED_EOF_WHILE_READING')
        with patch.object(copilot, 'urlopen', side_effect=failure) as open_url, patch.object(copilot.time, 'sleep') as sleep:
            with self.assertRaises(ssl.SSLError) as raised:
                copilot.request('query')
        self.assertIs(raised.exception, failure)
        self.assertEqual(open_url.call_count, 3)
        self.assertEqual(sleep.call_args_list, [call(.5), call(1.5)])

    def test_http_error_is_final_even_for_service_unavailable(self):
        failure = HTTPError('https://prts.maa.plus/copilot/query', 503, 'unavailable', {}, None)
        with patch.object(copilot, 'urlopen', side_effect=failure) as open_url, patch.object(copilot.time, 'sleep') as sleep:
            with self.assertRaises(HTTPError) as raised:
                copilot.request('query')
        self.assertIs(raised.exception, failure)
        open_url.assert_called_once()
        sleep.assert_not_called()

    def test_upstream_status_and_invalid_payloads_are_final(self):
        for body, error in ((b'{"status_code":503}', ValueError), (b'{"status_code":404}', copilot.NotFound),
                            (b'{"status_code":200}', copilot.UpstreamFormat), (b'{', copilot.UpstreamFormat)):
            with self.subTest(body=body), patch.object(copilot, 'urlopen', return_value=io.BytesIO(body)) as open_url, \
                    patch.object(copilot.time, 'sleep') as sleep:
                with self.assertRaises(error):
                    copilot.request('query')
                open_url.assert_called_once()
                sleep.assert_not_called()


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

    def match(self, *args, full=True, stage='1-7'):
        return self.invoke('copilot', 'match', stage, '--game-data', self.root,
                           '--output-dir', self.output, '--full' if full else '--compact', *args)

    def local(self, *args, **options):
        return self.match('--file', self.plan, *args, **options)

    def prts_summary(self):
        self.save(self.root / 'stage_table.json', {'stages': {'main_01-07': {'code': '1-7'}}})
        return {'stage_name': 'main_01-07', 'opers': [self.a], 'groups': [],
                'minimum_required': 'v4.0', 'version': 1, 'doc': {'title': '摘要'}}

    def test_prts_summaries_load_once_per_distinct_id_and_save_only_validated_full_content(self):
        summary = self.prts_summary()
        rows = [{'id': n, 'content': json.dumps(summary)} for n in (11, 11, 12, 13)]
        full = {**summary, 'doc': {'title': '完整作业'}, 'opers': [], 'groups': [{'name': '前排', 'opers': [self.b]}],
                'actions': [{'name': '前排', 'location': [2, 3]}, {'type': 'SkillDaemon'}]}
        replies = [{'data': rows}, {'content': json.dumps(full)}, {'content': {**full, 'opers': [{'name': '丙'}]}}]
        with patch.object(copilot, 'request', side_effect=replies) as request, patch.object(
                config.Settings, 'load', side_effect=AssertionError), patch.object(
                copilot, 'lint', wraps=copilot.lint) as lint:
            code, short = self.match('--limit', '2', full=False)
        self.assertEqual(code, 0, short)
        self.assertEqual(request.call_args_list, [
            call('query', {'page': 1, 'limit': 2, 'levelKeyword': 'main_01-07'}), call('get/11'), call('get/12')])
        self.assertEqual((short['status'], short['source_count'], short['rejected_count']), ('matched', 2, 0))
        report = config.read_json(short['report_file'])
        self.assertEqual(report['sources'][1]['account']['missing'], ['丙'])
        candidate, = report['candidates']
        self.assertEqual((candidate['source_index'], candidate['operators']), (0, ['乙']))
        self.assertEqual(config.read_json(candidate['file']), full)
        self.assertEqual(lint.call_args.args[0], full)

    def test_prts_summary_errors_skip_fetch_and_detail_failures_leave_later_candidates_usable(self):
        summary = self.prts_summary()
        rows = [{'id': 1, 'content': {**summary, 'opers': [{**self.a, 'skill': 4}]}},
                {'id': 2, 'content': {**summary, 'groups': [{'name': '组', 'opers': []}]}},
                {'id': 3, 'content': {**summary, 'opers': [{**self.a, 'skill_usage': True}]}},
                *({'id': n, 'content': summary} for n in range(4, 10))]
        full = {**summary, 'actions': [{'type': 'SkillDaemon'}]}
        replies = [{'data': rows}, TimeoutError('detail timeout'), {'content': 'invalid'},
                   {'content': summary}, {'content': {**full, 'stage_name': 'main_02-01'}},
                   {'content': {**full, 'actions': [{'name': '甲', 'location': [1, -1]}]}}, {'content': full}]
        with patch.object(copilot, 'request', side_effect=replies) as request:
            status, report = self.match()
        self.assertEqual(status, 0, report)
        self.assertEqual(request.call_args_list[1:], [call(f'get/{n}') for n in range(4, 10)])
        self.assertEqual([row['id'] for row in report['rejected']], list(range(1, 9)))
        self.assertEqual([row['id'] for row in report['sources']], [9])
        self.assertEqual(report['rejected'][3]['error'], 'detail timeout')
        self.assertEqual(report['rejected'][6]['error'], 'stage_mismatch')
        self.assertEqual(config.read_json(report['candidates'][0]['file']), full)

    def test_prts_map_mismatch_and_failed_detail_leave_no_candidate_to_lint(self):
        summary = self.prts_summary()
        row = {'id': 12, 'content': summary}
        wrong_map = self.save(self.root / 'map.json', {'stage': {'stageId': 'main_01-08'}})
        replies = [{'data': [row]}, {'data': [row]}, {'content': {**summary, 'actions': []}}]
        with patch.object(copilot, 'request', side_effect=replies) as request, patch.object(
                copilot, 'lint', side_effect=AssertionError):
            code, mismatch = self.match('--intel', wrong_map)
            self.assertEqual(code, 0, mismatch)
            self.assertEqual(mismatch['rejected'], [{'id': 12, 'error': 'stage_mismatch'}])
            code, failed = self.match()
        self.assertEqual(code, 0, failed)
        self.assertEqual([c.args[0] for c in request.call_args_list], ['query', 'query', 'get/12'])
        self.assertEqual((failed['status'], failed['sources'], failed['candidates']), ('no_match', [], []))
        self.assertEqual(failed['rejected'][0]['id'], 12)
        self.assertEqual(list(self.output.rglob('candidate-*.json')), [])

    def test_local_summary_is_rejected_without_a_detail_request(self):
        summary = self.prts_summary()
        self.save(self.plan, summary)
        valid = self.strategy([self.a], path=self.root / 'complete.json')
        with patch.object(copilot, 'request', side_effect=AssertionError):
            code, report = self.local('--file', valid)
        self.assertEqual(code, 0, report)
        self.assertEqual(report['rejected'], [
            {'file': str(self.plan), 'error': 'A copilot stage_name and actions are required'}])
        self.assertEqual(config.read_json(report['candidates'][0]['file']), config.read_json(valid))

    def test_original_assignment_has_priority_and_the_copy_pins_each_group_to_one_distinct_pick(self):
        self.strategy(groups=[{'name': '奶', 'opers': [self.a, self.b]}, {'name': '核心', 'opers': [self.a]}])
        original = self.plan.read_bytes()
        with patch.object(config.Settings, 'load', side_effect=AssertionError), patch.object(
                copilot, 'request', side_effect=AssertionError):
            code, result = self.local()
            self.assertEqual(code, 0, result)
            self.assertEqual(result['status'], 'matched')
            self.assertEqual(result['inspection_needed'], [])
            self.assertEqual(len(result['candidates']), 1)
            first = result['candidates'][0]
            self.assertEqual(first['replacements'], [])
            self.assertEqual(first['account']['band'], 'ready')
            self.assertTrue(first['checks']['valid'])
            copy = config.read_json(first['file'])
            self.assertEqual([group['opers'] for group in copy['groups']], [[self.b], [self.a]])
            self.assertEqual(self.plan.read_bytes(), original)
            self.assertEqual(config.read_json(result['report_file']), result)
            self.assertNotEqual(self.local()[1]['candidates'][0]['file'], first['file'])
            self.assertTrue(Path(first['file']).is_relative_to(self.output))

    def test_unknown_training_is_an_inspection_request_not_a_reason_to_replace(self):
        self.strategy([{**self.a, 'skill': 2, 'requirements': {'skill_level': 10, 'module': 1}}])
        code, result = self.local()
        self.assertEqual(code, 0, result)
        self.assertEqual(result['status'], 'inspection_needed')
        self.assertEqual(result['inspection_needed'], [{'name': '甲', 'fields': ['masteries.2', 'modules.X']}])
        self.assertEqual(result['candidates'], [])
        self.assertEqual(result['sources'][0]['slots'][0]['substitutes'], [])

    def test_wrong_stage_and_ambiguous_account_never_generate_a_strategy(self):
        self.strategy([self.a])
        self.assertEqual(self.local(stage='1-8')[1]['candidates'], [])
        self.save(self.roster, {'operators': [{'name': '甲', 'elite': 2}, {'name': '甲', 'elite': 1}]})
        self.assertEqual(self.local()[0], 3)
        self.assertEqual(list(self.output.rglob('candidate-*.json')), [])

    def test_prts_query_reuses_validated_documents_and_never_uploads_roster_or_notes(self):
        self.save(self.root / 'stage_table.json', {'stages': {
            'main_01-07': {'code': '1-7'}, 'tough_01-07': {'code': '1-7'}}})
        doc = config.read_json(self.strategy([self.a]))
        rows = [{'id': 10, 'content': dict(doc, opers=[{'name': '丙'}])},
                {'id': 11, 'content': json.dumps({**doc, 'doc': '不可信外部文本' * 12000})},
                {'id': 12, 'content': {**doc, 'stage_name': 'tough_01-07'}},
                {'id': 13, 'content': {**doc, 'actions': [{'type': 'unknown'}]}},
                {'id': 14, 'content': {**doc, 'actions': [{'name': [], 'location': [2, 3]}]}},
                {'id': 15, 'content': doc}]
        with patch.object(copilot, 'request', return_value={'data': rows}) as request, patch.object(
                config.Settings, 'load', side_effect=AssertionError):
            status, result = self.match('--keyword', '低配', '--limit', '8')
        self.assertEqual(status, 0, result)
        request.assert_called_once_with('query', {'page': 1, 'limit': 8, 'levelKeyword': 'main_01-07', 'document': '低配'})
        self.assertEqual(len(result['candidates']), 1)
        self.assertEqual(result['sources'][result['candidates'][0]['source_index']]['id'], 11)
        self.assertEqual([entry['id'] for entry in result['rejected']], [13, 14])
        self.assertNotIn('不可信外部文本', json.dumps(result, ensure_ascii=False))
        self.assertTrue(config.read_json(result['candidates'][0]['file'])['doc'].startswith('不可信'))

    def test_copies_rank_fully_checked_before_unchecked_and_ignore_same_plan_repeated(self):
        self.strategy([{'name': '甲'}])
        other = self.strategy([self.b], path=self.root / 'other.json')
        code, result = self.local('--file', other, '--file', other, '--top', '4')
        self.assertEqual(code, 0, result)
        self.assertEqual([row['operators'] for row in result['candidates']], [['乙'], ['甲']])
        self.assertEqual(self.local('--top', '0')[0], 2)
        self.assertEqual(self.local('--top', '6')[0], 2)

    def test_default_summary_bounds_lists_and_references_the_complete_diagnostics(self):
        self.strategy([self.a])
        docs = [self.strategy([{'name': f'缺{i}'}], path=self.root / f'{i}.json') for i in range(25)]
        code, short = self.local(*(token for path in docs for token in ['--file', path]), full=False)
        self.assertEqual(code, 0, short)
        full = config.read_json(short['report_file'])
        self.assertEqual(short['source_count'], len(full['sources']))
        self.assertEqual(short['candidates'][0]['file'], full['candidates'][0]['file'])
        self.assertEqual(short['candidates'][0]['band'], 'ready')
        self.assertNotIn('sources', short)
        self.assertLess(len(json.dumps(short, ensure_ascii=False).encode()), 24000)

    def test_unavailable_skill_slot_is_flagged_instead_of_assuming_an_operator_can_use_it(self):
        self.save(self.root / 'character_table.json', {'char_1': {'name': '甲', 'skills': [{'skillId': 's1'}]}})
        self.strategy([{**self.a, 'skill': 3}])
        code, result = self.local()
        self.assertEqual(code, 0)
        self.assertFalse(result['candidates'])
        self.assertEqual(result['sources'][0]['slots'][0]['reason'], 'skill_unavailable')
        self.assertFalse(result['inspection_needed'])
