"""Currency reconciliation selects timestamps independently for each currency."""
from unittest.mock import patch

from maa_agent.accounts import account, currency, guard
from maa_agent.config import read_json
from maa_agent.errors import InterventionRequired
from maa_agent.execution import ownership

from tests.regression_helpers import IsolatedTest, word

START = '2026-12-17T10:00:00Z'
SCAN = '2026-12-17T10:02:00Z'
AFTER = '2026-12-17T10:03:00Z'
LATEST = '2026-12-17T10:04:00Z'


def exact(value, at):
    return {'value': value, 'precision': 'exact_home_ocr', 'observed_at': at}


class CurrencyGuardTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.replace(account, 'DATA', self.root)
        self.replace(ownership, 'LOCK_DIRECTORY', self.root / 'locks')
        for name in ('active', 'configured'):
            self.stack.enter_context(patch.object(guard.isolation, name, return_value=None))
        self.depot = account.account_folder() / 'depot.json'
        self.home = self.root / 'home.json'
        self.scan(START, 10)
        guard.record()

    def scan(self, stamp, originite, orundum=1200, /, **after):
        self.save(self.depot, {'account': 'current', 'scan_complete': True, 'observed_at': stamp,
                               'items': {'4002': originite, '4003': orundum},
                               'currency_observations': {'after': after}})

    def external(self, stamp, **readings):
        self.save(self.home, {'state': 'home', 'observed_at': stamp, 'currency_observations': readings})

    def test_stale_home_never_hides_a_decrease_in_a_newer_scan_or_after_reading(self):
        for after in ({}, {'originite': exact(8, AFTER)}):
            with self.subTest(after=after):
                self.scan(SCAN, 8, **after)
                self.external(SCAN if after else START, originite=exact(10, SCAN if after else START))
                result = guard.check(home=self.home)
                self.assertEqual(result['status'], 'stopped')
                self.assertEqual(result['decreases']['originite'], 2)
                self.assertEqual(result['after']['counts']['originite'], 8)
                self.assertNotEqual(result['after']['evidence'], str(self.home))
                self.assertTrue(guard.stop_path().is_file())

    def test_each_currency_uses_the_latest_frame_and_reading_together(self):
        self.scan(SCAN, 8, 12000, originite=exact(8, AFTER))
        self.external(LATEST, originite=exact(10, SCAN), orundum=exact(12340, LATEST))
        result = guard.check(home=self.home)
        self.assertEqual(result['status'], 'stopped')
        current = result['after']
        self.assertEqual(current['counts'], {'originite': 8, 'orundum': 12340})
        self.assertEqual(current['observed_at'], LATEST)
        details = current['currency_details']
        self.assertEqual(details['originite']['observation_source'], 'after')
        self.assertEqual(details['orundum']['observation_source'], 'external_home')
        self.assertEqual(current['evidence'], str(self.home))

    def test_fresh_row_in_an_old_frame_cannot_replace_a_later_depot_value(self):
        self.scan(SCAN, 8)
        self.external('2026-12-17T10:01:00Z', originite=exact(10, LATEST))
        self.assertEqual(guard.check(home=self.home)['status'], 'stopped')

    def test_newer_reading_for_one_currency_cannot_freshen_another(self):
        self.scan(SCAN, 10)
        self.assertEqual(guard.check()['status'], 'reconciled')
        path = self.depot.with_name('currency-record.json')
        previous = read_json(path)
        self.external(LATEST, originite=exact(10, SCAN), orundum=exact(1300, LATEST))
        with self.assertRaisesRegex(InterventionRequired, 'newer observation for originite'):
            guard.check(home=self.home)
        self.assertEqual(read_json(path), previous)

    def test_pre_scan_exact_amount_cannot_override_a_conflicting_newer_depot_interval(self):
        self.scan(SCAN, 10, 123000, orundum=exact(123456, SCAN))
        self.assertEqual(guard.check()['status'], 'reconciled')
        self.scan(LATEST, 10, 121000)
        inventory = read_json(self.depot)
        inventory['currency_observations']['before'] = {'orundum': exact(123456, AFTER)}
        self.save(self.depot, inventory)
        result = guard.check()
        self.assertEqual(result['status'], 'stopped')
        self.assertEqual(result['decreases']['orundum'], 1457)
        self.assertEqual(result['after']['precision']['orundum'], 'depot_rounded')
        self.assertTrue(guard.stop_path().is_file())

    def test_compatible_pre_scan_exact_reading_is_retained(self):
        self.scan(SCAN, 10, 123000)
        inventory = read_json(self.depot)
        inventory['currency_observations']['before'] = {'orundum': exact(123456, START)}
        self.save(self.depot, inventory)
        result = guard.inventory('current')
        self.assertEqual(result['counts']['orundum'], 123456)
        self.assertEqual(result['precision']['orundum'], 'exact_home_ocr')


class CurrencyRecognitionTests(IsolatedTest):
    def test_tiny_top_bar_fragments_cannot_become_exact_even_for_other_currencies(self):
        for field, x, y in (('lmd', 700, 60), ('originite', 1090, 25), ('orundum', 890, 57)):
            with self.subTest(field=field):
                tiny = word('1', (x, y, 10, 7))
                full = word('6+', (x, y, 20, 26))
                row = currency.observations([tiny], AFTER)[field]
                self.assertTrue(row['has_numeric_hint'])
                self.assertIsNone(row['value'])
                self.assertEqual(row['excluded_readings'][0]['reason'], 'undersized_digits')
                self.assertEqual(currency.observations([tiny, full], AFTER)[field]['value'], 6)

    def test_two_correlated_normal_and_contrast_readings_can_veto_a_conflicting_fragment(self):
        words = [word('123456', (876, 39, 101, 48), .94, source='home_currency_ocr', read_pass=mode)
                 for mode in ('normal', 'contrast')]
        words.append({**words[-1], 'text': '1', 'box': [931, 50, 14, 21], 'score': .99})
        row = currency.observations(words, AFTER)['orundum']
        self.assertIsNone(row['value'])
        self.assertEqual(row['precision'], 'unknown')
        self.assertEqual({reading['value'] for reading in row['readings']}, {123456, 1})

    def test_each_ocr_reading_is_reported_once_and_invalid_confidence_is_ignored(self):
        box = (876, 39, 101, 48)
        words = [word('123456', box, .99, source='home_currency_ocr', read_pass=mode)
                 for mode in ('normal', 'contrast')]
        row = currency.observations(words, AFTER)['orundum']
        self.assertEqual((row['value'], len(row['readings'])), (123456, 2))
        for score in (True, None, float('inf'), 1.1):
            with self.subTest(score=score):
                self.assertIsNone(currency.observations([word('1', box, score)], AFTER)['orundum']['value'])
