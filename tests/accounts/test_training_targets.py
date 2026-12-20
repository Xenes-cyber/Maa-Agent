import copy
import io
import json
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from maa_agent.accounts import account, leveling, roster, training
from maa_agent.battle import match_sources, requirements
from maa_agent.config import Settings
from maa_agent.device.labels import assertions, matching
from maa_agent.errors import InterventionRequired

from tests.regression_helpers import word


class AccountBoundaryTests(unittest.TestCase):
    catalog = {'source': 'fixture', 'retrieved_at': 'now', 'operators': {}}

    def operator(self, key, **fields):
        return {'id': key, 'name': key.upper(), 'own': True, 'elite': 2,
                'level': 30, 'rarity': 3, **fields}

    def scan(self, operators, unknown=()):
        return {'what': 'OperBoxInfo', 'details': {'done': True,
                'own_opers': operators, 'all_opers': list(unknown)}}

    def test_both_depot_formats_accept_finite_nonnegative_quantities(self):
        items = {'4001': 12.5, '4002': 0}
        modern = {'data': items}
        legacy = {'arkplanner': {'items': [{'id': key, 'have': value} for key, value in items.items()]}}
        for fields in (modern, legacy):
            for encoded in (False, True):
                details = {key: json.dumps(value) if encoded else value for key, value in fields.items()}
                with self.subTest(fields=fields, encoded=encoded):
                    self.assertEqual(account.depot_items({'details': {'done': True, **details}}), items)

    def test_both_depot_formats_reject_invalid_quantities(self):
        for value in (-1, True, False, '4', None, float('nan'), float('inf'), float('-inf')):
            for fields in ({'data': {'4001': value}},
                           {'arkplanner': {'items': [{'id': '4001', 'have': value}]}}):
                with self.subTest(value=value, fields=fields), self.assertRaisesRegex(ValueError, 'quantities'):
                    account.depot_items({'details': {'done': True, **fields}})

    def test_malformed_legacy_items_are_rejected(self):
        for items in ([None], [{'id': '4001'}], [{'have': 4}]):
            with self.subTest(items=items), self.assertRaisesRegex(ValueError, 'id and have'):
                account.depot_items({'details': {'done': True, 'arkplanner': {'items': items}}})

    def test_scan_values_require_boolean_ownership_and_integer_training(self):
        for fields in ({'own': 1}, {'elite': True}, {'elite': 1.5}, {'level': True}, {'level': 30.5}):
            with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, 'ownership or promotion'):
                roster.build_roster(self.scan([self.operator('a', **fields)]), self.catalog, 'now')

    def test_equal_or_larger_counts_cannot_replace_previous_operator_ids(self):
        previous = {'operators': [self.operator('a', skill_level=7)]}
        original = copy.deepcopy(previous)
        for keys in ((), ('b',), ('b', 'c')):
            with self.subTest(keys=keys), self.assertRaisesRegex(ValueError, 'Reduced scan coverage'):
                account.merge_roster(self.scan([self.operator(key) for key in keys]), self.catalog, previous, 'current')
        self.assertEqual(previous, original)

    def test_merge_drops_plaintext_identity_and_preserves_confirmed_details(self):
        previous = {'account': {'uid': 'fixture', 'raw_uid': 'fixture', 'verified_uid': 'fixture',
                                'region': 'CN'}, 'operators': [self.operator('a', skill_level=7,
                    masteries=[1, None, 0], modules={'X': 2})]}
        current = account.merge_roster(self.scan([self.operator('a', level=40), self.operator('b')]),
                                       self.catalog, previous, 'selected')
        operator = next(row for row in current['operators'] if row['id'] == 'a')
        self.assertEqual((operator['level'], operator['skill_level'], operator['masteries'], operator['modules']),
                         (40, 7, [1, None, 0], {'X': 2}))
        self.assertEqual(current['account']['key'], 'selected')
        self.assertEqual(current['account']['region'], 'CN')
        self.assertFalse({'uid', 'verified_uid', 'raw_uid'}.intersection(current['account']))

    def test_owned_unknown_ids_cannot_disappear(self):
        previous = {'operators': [self.operator('a')], 'owned_without_details': [self.operator('b')]}
        with self.assertRaisesRegex(ValueError, 'Reduced scan coverage'):
            account.merge_roster(self.scan([self.operator('a')], [self.operator('c')]), self.catalog, previous, 'current')
        current = account.merge_roster(self.scan([self.operator('a'), self.operator('b')]), self.catalog, previous, 'current')
        self.assertEqual(len(current['operators']), 2)

    def test_unknown_alias_keeps_its_existing_ownership_coverage(self):
        unknown = self.operator('catalog-b', name='B')
        previous = {'operators': [self.operator('a')], 'owned_without_details': [unknown]}
        current = account.merge_roster(self.scan([self.operator('a'), self.operator('b')], [unknown]),
                                       self.catalog, previous, 'current')
        self.assertEqual(current['ownership_alias_candidates'][0]['catalog_id'], 'catalog-b')

    def test_two_ocr_drops_retain_details_and_ownership_at_exactly_98_percent(self):
        scanned = [self.operator(f'char_{i}') for i in range(98)]
        missed = self.operator('char_missing', name='弑君者', rarity=6, skill_level=7, modules={'X': 2})
        unknown = {'id': 'char_unknown', 'name': '待查', 'own': True, 'rarity': 4}
        previous = {'operators': [*scanned, missed], 'owned_without_details': [unknown]}
        event = self.scan([{**scanned[0], 'level': 61}, *scanned[1:], self.operator('new')],
                          [{**missed, 'name': '弒君者'}])
        current = account.merge_roster(event, self.catalog, previous, 'current')
        match_sources.verify_roster(current)
        self.assertEqual(len(current['operators']), 100)
        self.assertEqual(current['operators'][0], missed)
        self.assertEqual(current['operators'][1]['level'], 61)
        self.assertEqual(current['owned_without_details'], [unknown])
        self.assertEqual(roster.lookup(current, [], '待查')['status'], 'owned_details_unknown')
        owned = requirements.index_roster(current)
        self.assertIn('NEW', owned)
        self.assertIn('待查', owned)
        self.assertEqual(owned['弑君者']['modules'], {'X': 2})
        self.assertEqual(current['retained_missing_operators'], [
            {'id': op['id'], 'name': op['name'], 'reason': 'ocr_drop_retained_from_previous'}
            for op in (missed, unknown)])
        self.assertIn('弑君者', current['warnings'][0])
        self.assertIn('char_unknown', current['warnings'][0])

    def test_coverage_errors_name_missing_operators_and_limit_the_list(self):
        for total, count in ((49, 1), (99, 2), (150, 3), (50, 12)):
            operators = [self.operator(f'char_{i:02d}', name=f'干员{i:02d}') for i in range(total)]
            with self.subTest(total=total, count=count), self.assertRaises(ValueError) as caught:
                account.merge_roster(self.scan(operators[count:]), self.catalog, {'operators': operators}, 'current')
            message = str(caught.exception)
            self.assertIn('clear operator filters and rescan the complete roster', message)
            self.assertIn(f'missing {count} of {total}', message)
            self.assertIn('干员00 (char_00)', message)
            self.assertNotIn('char_10', message)
        unknown = [self.operator(f'char_{i}') for i in range(49)]
        previous = {'operators': [self.operator('only')], 'owned_without_details': unknown}
        with self.assertRaisesRegex(ValueError, 'ONLY .*only'):
            account.merge_roster(self.scan([], unknown), self.catalog, previous, 'current')

    def test_legacy_import_and_sync_publish_the_same_retention_warning(self):
        scanned = [self.operator(f'char_{i}') for i in range(49)]
        previous = {'operators': [*scanned, self.operator('missing', skill_level=7)]}
        event = self.scan(scanned)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / 'accounts/current'
            target.mkdir(parents=True)
            catalog = root / 'catalog.json'
            catalog.write_text(json.dumps(self.catalog), encoding='utf-8')
            (target / 'roster.json').write_text(json.dumps(previous), encoding='utf-8')
            log = root / 'scan.log'
            log.write_text('OperBox: ' + json.dumps(event), encoding='utf-8')
            with patch.object(roster, 'CATALOG', catalog), patch('sys.stdout', new_callable=io.StringIO) as out:
                roster.import_scan(log, target)
                imported = json.loads(out.getvalue())
            self.assertEqual(imported['owned'], 50)
            self.assertIn('OCR', imported['warnings'][0])
            execution = {'executor': 'completed', 'completion_events': [
                {'body': event}, {'body': {'what': 'DepotInfo', 'details': {'done': True, 'data': {'4001': 20}}}}]}
            settings = Settings(root / 'maa', root / 'maa-data', root / 'adb', 'fixture')
            with patch.object(account, 'DATA', root), patch.object(account, 'RUNS', root / 'runs'), \
                    patch.object(roster, 'CATALOG', catalog), patch.object(account, 'device_lock'), \
                    patch.object(account, 'retention_scope'), patch.object(account, 'execute_core', return_value=execution), \
                    patch('maa_agent.device.vision.Vision') as vision:
                vision.return_value.home.return_value = {'state': 'home'}
                result = account.sync_account(settings)
                current = account.checked_roster('current')
            self.assertEqual(result['executor'], 'completed', result)
            self.assertEqual(result['retained_missing_operators'][0]['id'], 'missing')
            for key in ('warnings', 'retained_missing_operators'):
                self.assertEqual(result[key], imported[key])
                self.assertEqual(current[key], imported[key])
            self.assertEqual(json.loads((target / 'scan.json').read_text(encoding='utf-8')), event)
            self.assertEqual(json.loads((target / 'depot.json').read_text(encoding='utf-8'))['items'], {'4001': 20})

    def test_legacy_import_rejects_identity_loss_before_overwriting_records(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            catalog = root / 'catalog.json'
            catalog.write_text(json.dumps(self.catalog), encoding='utf-8')
            archive = root / 'account'
            archive.mkdir()
            old = json.dumps({'operators': [self.operator('a', skill_level=7)]})
            (archive / 'roster.json').write_text(old, encoding='utf-8')
            (archive / 'scan.json').write_text('previous scan', encoding='utf-8')
            log = root / 'scan.log'
            log.write_text('OperBox: ' + json.dumps(self.scan([self.operator('b')])), encoding='utf-8')
            with patch.object(roster, 'CATALOG', catalog), patch.object(roster, 'file_lock', return_value=nullcontext()), \
                    self.assertRaisesRegex(ValueError, 'Reduced scan coverage'):
                roster.import_scan(log, archive)
            self.assertEqual((archive / 'roster.json').read_text(encoding='utf-8'), old)
            self.assertEqual((archive / 'scan.json').read_text(encoding='utf-8'), 'previous scan')

    def test_legacy_scan_with_equal_coverage_preserves_each_kind_of_binding(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(roster, 'file_lock', return_value=nullcontext()):
            root = Path(directory)
            log = root / 'scan.log'
            log.write_text('OperBox: ' + json.dumps(self.scan([self.operator('a', level=1)])), encoding='utf-8')
            path = root / 'roster.json'
            for key in ('uid_masked', 'uid_sha256', 'verified_binding'):
                with self.subTest(binding=key):
                    old = {'account': {'key': 'current', key: 'bound', 'identity_verified': False},
                           'operators': [self.operator('a', skill_level=7)]}
                    path.write_text(json.dumps(old), encoding='utf-8')
                    with self.assertRaisesRegex(InterventionRequired, 'sync-account'):
                        roster.import_scan(log, root)
                    self.assertEqual(json.loads(path.read_text(encoding='utf-8')), old)
                    self.assertFalse((root / 'scan.json').exists())

    def test_carried_binding_metadata_is_not_a_live_identity_check(self):
        binding = {'uid_masked': '12****78', 'uid_sha256': 'bound'}
        for previous in (binding, {**binding, 'identity_verified': False}):
            self.assertIs(roster.account_metadata('current', previous)['identity_verified'], False)

    def test_sync_rejects_identity_loss_before_overwriting_account_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            catalog = root / 'catalog.json'
            catalog.write_text(json.dumps(self.catalog), encoding='utf-8')
            archive = root / 'data/accounts/current'
            archive.mkdir(parents=True)
            old_roster = json.dumps({'operators': [self.operator('a', skill_level=7)]})
            old_depot = json.dumps({'items': {'4001': 10}})
            (archive / 'roster.json').write_text(old_roster, encoding='utf-8')
            (archive / 'depot.json').write_text(old_depot, encoding='utf-8')
            execution = {'executor': 'completed', 'completion_events': [
                {'body': self.scan([self.operator('b')])},
                {'body': {'what': 'DepotInfo', 'details': {'done': True, 'data': {'4001': 20}}}}]}
            settings = Settings(root / 'maa', root / 'maa-data', root / 'adb', 'fixture')
            with patch.object(account, 'DATA', root / 'data'), patch.object(account, 'RUNS', root / 'runs'), \
                    patch.object(roster, 'CATALOG', catalog), patch.object(account, 'file_lock', return_value=nullcontext()), \
                    patch.object(account, 'device_lock', return_value=nullcontext()), \
                    patch.object(account, 'retention_scope', return_value=nullcontext()), \
                    patch.object(account, 'execute_core', return_value=execution), patch('maa_agent.device.vision.Vision') as vision:
                vision.return_value.home.return_value = {'state': 'home'}
                result = account.sync_account(settings)
            self.assertEqual(result['executor'], 'error')
            self.assertIn('Reduced scan coverage', result['error'])
            self.assertIn('A (a)', result['error'])
            self.assertEqual((archive / 'roster.json').read_text(encoding='utf-8'), old_roster)
            self.assertEqual((archive / 'depot.json').read_text(encoding='utf-8'), old_depot)


class TrainingTargetTests(unittest.TestCase):
    def test_operator_identity_uses_the_whole_name_while_generic_labels_still_match(self):
        for prefix, base in (('耀骑士', '临光'), ('麒麟R', '夜刀')):
            with self.subTest(base=base):
                parts = [word(prefix, (40, 450, 100, 35)), word(base, (142, 450, 70, 35))]
                page = {'words': parts}
                vision = Mock()
                self.assertTrue(matching(page, [base], leveling.NAME_ROI))
                with self.assertRaisesRegex(InterventionRequired, 'identity_not_verified'):
                    training.confirm_identity(vision, page, base, leveling.NAME_ROI)
                self.assertEqual(training.confirm_identity(vision, page, prefix + base, leveling.NAME_ROI),
                                 {'method': 'complete_name', 'name': prefix + base})
                vision.read_words.assert_not_called()
                vision.read_words.return_value = parts
                with self.assertRaisesRegex(InterventionRequired, 'identity_not_verified'):
                    training.confirm_identity(vision, {'words': []}, base, leveling.NAME_ROI)
                result = training.confirm_identity(vision, {'words': []}, prefix + base, leveling.NAME_ROI)
                self.assertEqual(result['method'], 'regional_name')

    def test_operator_name_with_a_separate_row_remains_readable(self):
        page = {'words': [word('耀骑士', (40, 405, 100, 35)), word('临光', (142, 450, 70, 35))]}
        self.assertEqual(training.confirm_identity(Mock(), page, '临光', leveling.NAME_ROI)['name'], '临光')

    def plan(self, kind='level', target=60):
        label = {'text': str(target), 'roi': [0, 0, 100, 100]}
        step = {'kind': kind, 'target': target, 'before': [{'text': 'page', 'roi': [0, 0, 100, 100]}],
                'selected': [dict(label)], 'after': [dict(label)],
                'action': {'type': 'Click', 'rect': [0, 0, 10, 10]},
                'confirm': {'type': 'Click', 'rect': [0, 0, 10, 10]}}
        if kind == 'module':
            step['module'] = 'X'
            step['selected'].append({'text': 'X', 'roi': [100, 0, 100, 100]})
        return {'operator': 'Operator', 'steps': [step]}

    def test_valid_targets_and_single_target_alternatives(self):
        for kind, target in (('level', 60), ('skill', 7), ('module', 3)):
            for alternatives in (False, True):
                plan = self.plan(kind, target)
                if alternatives:
                    for phase in ('selected', 'after'):
                        label = plan['steps'][0][phase][0]
                        label['any_of'] = [label.pop('text')]
                with self.subTest(kind=kind, alternatives=alternatives):
                    self.assertIs(training.validate_plan(plan), plan)

    def test_substring_targets_are_rejected_before_device_lock(self):
        observation = {'words': [{'text': '600', 'box': [0, 0, 50, 20], 'score': 1}]}
        for phase in ('selected', 'after'):
            plan = self.plan()
            label = plan['steps'][0][phase][0]
            label['match'] = 'contains'
            self.assertEqual(assertions(observation, [label])[0]['status'], 'passed')
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'plan.json'
                path.write_text(json.dumps(plan), encoding='utf-8')
                with patch.object(training, 'device_lock') as lock, self.assertRaisesRegex(ValueError, 'exact'):
                    training.train(None, path)
                lock.assert_not_called()

    def test_alternatives_cannot_admit_a_different_target(self):
        for phase in ('selected', 'after'):
            plan = self.plan()
            plan['steps'][0][phase][0]['any_of'] = ['60', '600']
            with self.subTest(phase=phase), self.assertRaisesRegex(ValueError, 'exact'):
                training.validate_plan(plan)

    def test_module_code_requires_an_exact_guard(self):
        for fields in ({'match': 'contains'}, {'any_of': ['X', 'Y']}):
            plan = self.plan('module', 3)
            plan['steps'][0]['selected'][1].update(fields)
            with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, 'exact module code'):
                training.validate_plan(plan)

    def test_target_bounds_match_account_fact_ranges(self):
        for kind, target in (('level', 0), ('level', 91), ('skill', 0), ('skill', 8), ('module', -1), ('module', 4)):
            with self.subTest(kind=kind, target=target), self.assertRaisesRegex(ValueError, 'integer in'):
                training.validate_plan(self.plan(kind, target))

    def test_context_labels_can_still_use_contains(self):
        plan = self.plan()
        plan['steps'][0]['selected'].append({'text': 'page', 'roi': [0, 0, 100, 100], 'match': 'contains'})
        self.assertIs(training.validate_plan(plan), plan)


if __name__ == '__main__':
    unittest.main()
