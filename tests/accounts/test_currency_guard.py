"""Currency reconciliation selects timestamps independently for each currency."""
from unittest.mock import patch

from maa_agent.accounts import account, guard
from maa_agent.config import read_json
from maa_agent.errors import InterventionRequired
from maa_agent.execution import ownership

from tests.regression_helpers import IsolatedTest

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
