from types import SimpleNamespace
from unittest.mock import Mock, patch

from maa_agent.accounts import account
from maa_agent.config import read_json

from tests.regression_helpers import CliTest, word


def detail(name='干员甲', code='ABC X', rank=3):
    return {'words': [word(name, (65, 500, 108, 36)), word(code, (1079, 567, 56, 23)),
                      word(f'STAGE {rank}', (1156, 534, 85, 23)), word('管理十', (1165, 565, 66, 30))]}


class InspectionTests(CliTest):
    def setUp(self):
        super().setUp()
        self.replace(account, 'DATA', self.root)
        self.roster = self.save(account.account_folder() / 'roster.json', {
            'observed_at': '2026-12-01', 'operators': [
                {'name': '干员甲', 'id': 'char_fixture', 'elite': 2, 'level': 60, 'rarity': 6,
                 'masteries': [1, None, None], 'modules': {'Y': 2}}]})
        self.runs = self.root / 'runs'
        self.stack.enter_context(patch('maa_agent.accounts.inspection.time.sleep'))
        self.stack.enter_context(patch('maa_agent.config.RUNS', self.runs))
        self.stack.enter_context(patch('maa_agent.config.Settings.load', return_value=self.settings))
        self.stack.enter_context(patch('maa_agent.execution.ownership.device_lock'))
        self.stack.enter_context(patch('maa_agent.artifacts.retention.retention_scope'))
        self.stack.enter_context(patch('maa_agent.execution.core.execute_core', side_effect=AssertionError('unexpected input')))
        self.camera = SimpleNamespace(last_image=None, read_words=Mock(return_value=[]), observe=Mock(),
                                      click_match=Mock(side_effect=AssertionError('unexpected click')))
        self.connection = self.stack.enter_context(patch('maa_agent.device.vision.Vision', return_value=self.camera))

    def test_from_current_confirms_two_frames_and_preserves_unread_fields(self):
        self.camera.observe.side_effect = [detail(), detail()]
        status, result = self.invoke('inspect-operator', '干员甲', '--from-current')
        self.assertEqual(status, 0, result)
        self.assertTrue(self.connection.call_args.kwargs['readonly'])
        record = read_json(self.roster)['operators'][0]
        self.assertEqual(record['modules'], {'Y': 2, 'ABC-X': 3})
        self.assertEqual(record['masteries'], [1, None, None])
        self.assertEqual(result['confirmed_facts'], {'modules': {'ABC-X': 3}})
        run = self.runs / result['run_id']
        self.assertTrue((run / 'result.json').is_file())
        self.assertEqual(record['detail_observations'][-1]['evidence'], str(run / 'inspection.json'))

    def test_three_badges_keep_disputed_specializations_unknown(self):
        frames = iter([Badges([2, 1, 3]), Badges([2, 0, 3])])

        def next_frame(**kwargs):
            self.camera.last_image = next(frames)
            return detail()

        self.camera.observe.side_effect = next_frame
        status, result = self.invoke('inspect-operator', '干员甲', '--from-current')
        self.assertEqual(status, 0, result)
        self.assertEqual(result['confirmed_facts']['masteries'], [2, None, 3])
        self.assertEqual(result['confirmed_facts']['skill_level'], 7)
        self.assertIn('masteries.2', result['conflicts'])
        self.assertEqual(read_json(self.roster)['operators'][0]['masteries'], [2, None, 3])

    def test_wrong_identity_or_unstable_module_does_not_touch_roster(self):
        before = self.roster.read_bytes()
        for changed in (detail('另一名干员'), detail(rank=1)):
            self.camera.observe.side_effect = [detail(), changed]
            with self.subTest(changed=changed):
                status, result = self.invoke('inspect-operator', '干员甲', '--from-current')
                self.assertNotEqual(status, 0)
                self.assertEqual(result['executor'], 'error')
                self.assertEqual(self.roster.read_bytes(), before)

    def test_full_inspection_reads_visible_cards_then_returns_without_unlocking_any(self):
        cards = {'words': [word('基础数值', (20, 90, 100, 32)),
                           word('ABC X', (853, 200, 50, 25)), word('MAX', (857, 245, 47, 22)),
                           word('ABCΔ', (900, 500, 50, 20)), word('解锁', (905, 545, 48, 24))]}
        self.camera.observe.side_effect = [detail(), detail(), cards, cards, detail()]
        taps = []
        self.camera.click_match = lambda match: taps.append(match['text'])
        self.camera.controller = SimpleNamespace(post_click_key=lambda key: (taps.append(key) or
                                                 SimpleNamespace(done=True, succeeded=True)))
        status, result = self.invoke('inspect-operator', '干员甲', '--full', '--from-current')
        self.assertEqual(status, 0, result)
        self.assertEqual(taps, ['管理十', 4])
        self.assertEqual(read_json(self.roster)['operators'][0]['modules'], {'ABC-X': 3, 'ABC-D': 0, 'Y': 2})
        self.assertTrue(result['returned_to_operator'])

    def test_unknown_page_after_manage_is_never_clicked_and_keeps_confirmed_details(self):
        self.camera.observe.side_effect = [detail(), detail()] + [{'words': []}] * 12
        self.camera.click_match = Mock()
        self.camera.controller = Mock()
        status, result = self.invoke('inspect-operator', '干员甲', '--full', '--from-current')
        self.assertNotEqual(status, 0)
        self.assertIn('module_page_not_verified', result['error'])
        self.assertEqual(self.camera.click_match.call_count, 1)
        self.assertGreater(self.camera.observe.call_count, 3)
        self.assertLessEqual(self.camera.observe.call_count, 13)
        self.camera.controller.post_click_key.assert_not_called()
        self.assertEqual(read_json(self.roster)['operators'][0]['modules']['ABC-X'], 3)

    def test_slow_or_flickering_page_needs_two_consecutive_verified_card_frames(self):
        header = word('基础数值', (20, 90, 100, 32))
        cards = {'words': [header, word('ABC X', (853, 200, 50, 25)), word('MAX', (857, 245, 47, 22))]}
        self.camera.observe.side_effect = [detail(), detail(), detail(), {'words': [header]}, cards,
                                           {'words': []}, {**cards, 'screenshot': 'first'},
                                           {**cards, 'screenshot': 'second'}, detail()]
        self.camera.click_match = Mock()
        self.camera.controller = Mock()
        self.camera.controller.post_click_key.return_value = SimpleNamespace(done=True, succeeded=True)
        status, result = self.invoke('inspect-operator', '干员甲', '--full', '--from-current')
        self.assertEqual(status, 0, result)
        self.camera.click_match.assert_called_once()
        self.camera.controller.post_click_key.assert_called_once_with(4)
        evidence = read_json(self.runs / result['run_id'] / 'inspection.json')
        self.assertEqual([f['screenshot'] for f in evidence['frames'][2:]], ['first', 'second'])
        self.assertTrue(result['returned_to_operator'])

    def test_cancel_during_module_wait_stops_before_another_capture_or_back(self):
        before = self.roster.read_bytes()
        self.camera.click_match = Mock()
        self.camera.controller = Mock()

        def observe(**kwargs):
            if kwargs['name'].startswith('modules-'):
                (kwargs['evidence_dir'] / 'cancel').touch()
                return {'words': []}
            return detail()

        self.camera.observe.side_effect = observe
        status, result = self.invoke('inspect-operator', '干员甲', '--full', '--from-current')
        self.assertEqual(status, 1, result)
        self.assertEqual(result['executor'], 'cancelled')
        self.assertEqual(self.camera.observe.call_count, 3)
        self.camera.controller.post_click_key.assert_not_called()
        self.assertEqual(self.roster.read_bytes(), before)

    def test_slow_unverified_capture_consumes_the_wait_budget(self):
        self.camera.click_match = Mock()
        self.camera.controller = Mock()
        now = 0

        def observe(**kwargs):
            nonlocal now
            if kwargs['name'].startswith('modules-'):
                now += 3
                return {'words': []}
            return detail()

        self.camera.observe.side_effect = observe
        with patch('maa_agent.accounts.inspection.time.monotonic', side_effect=lambda: now):
            status, result = self.invoke('inspect-operator', '干员甲', '--full', '--from-current')
        self.assertNotEqual(status, 0)
        self.assertIn('module_page_not_verified', result['error'])
        self.assertEqual(self.camera.observe.call_count, 3)
        self.camera.controller.post_click_key.assert_not_called()

    def test_prior_higher_levels_survive_and_short_module_keys_stay_in_sync(self):
        data = read_json(self.roster)
        data['operators'][0]['modules']['X'] = 1
        self.save(self.roster, data)
        self.camera.last_image = Badges([0, None, 2])
        self.camera.observe.side_effect = [detail(), detail()]
        status, result = self.invoke('inspect-operator', '干员甲', '--from-current')
        self.assertEqual(status, 0, result)
        record = read_json(self.roster)['operators'][0]
        self.assertEqual(record['masteries'], [1, None, 2])
        self.assertEqual(record['modules']['X'], 3)
        self.assertEqual(record['modules']['Y'], 2)
        self.assertIn('masteries.1', result['conflicts'])

    def test_equipped_module_and_inventory_conflict_is_not_saved(self):
        cards = {'words': [word('基础数值', (20, 90, 100, 32)),
                           word('ABCX', (853, 200, 50, 25)), word('解锁', (857, 245, 47, 22))]}
        self.camera.observe.side_effect = [detail(), detail(), cards, cards, detail()]
        self.camera.click_match = Mock()
        self.camera.controller = SimpleNamespace(post_click_key=lambda key: SimpleNamespace(done=True, succeeded=True))
        status, result = self.invoke('inspect-operator', '干员甲', '--full', '--from-current')
        self.assertNotEqual(status, 0)
        self.assertIn('modules.ABC-X', result['conflicts'])
        self.assertEqual(read_json(self.roster)['operators'][0]['modules'], {'Y': 2})

    def test_selection_requests_a_name_without_any_training_targets(self):
        self.camera.observe.side_effect = [detail(), detail()]
        with patch('maa_agent.accounts.leveling.execute_core', return_value={'executor': 'completed'}) as core:
            status, result = self.invoke('inspect-operator', '干员甲')
        self.assertEqual(status, 0, result)
        self.assertEqual(core.call_args.args[1], [{'type': 'OperProgress', 'params': {'plans': [{'name': '干员甲'}]}}])
        self.assertTrue(self.connection.call_args.kwargs['readonly'])

    def test_fallback_identity_uses_the_same_frames_as_the_badges(self):
        image = self.camera.last_image = Badges([1, 2, 3])
        self.camera.observe.return_value = detail(name='模糊')
        self.camera.read_words.return_value = [word('干员甲', (65, 500, 108, 36))]
        status, result = self.invoke('inspect-operator', '干员甲', '--from-current')
        self.assertEqual(status, 0, result)
        self.assertEqual(self.camera.read_words.call_count, 2)
        self.assertTrue(all(call.kwargs.get('image') is image for call in self.camera.read_words.call_args_list))

    def test_disputed_card_cannot_be_silently_replaced_by_the_equipped_reading(self):
        def inventory(label):
            return {'words': [word('基础数值', (20, 90, 100, 32)),
                              word('ABC X', (853, 200, 50, 25)), word(label, (857, 245, 47, 22))]}

        self.camera.observe.side_effect = [detail(), detail(), inventory('MAX'), inventory('解锁'), detail()]
        self.camera.click_match = Mock()
        self.camera.controller = SimpleNamespace(post_click_key=lambda key: SimpleNamespace(done=True, succeeded=True))
        before = self.roster.read_bytes()
        status, result = self.invoke('inspect-operator', '干员甲', '--full', '--from-current')
        self.assertNotEqual(status, 0)
        self.assertIn('modules.ABC-X', result['conflicts'])
        self.assertEqual(before, self.roster.read_bytes())

    def test_lower_reading_does_not_override_a_lowercase_full_code(self):
        data = read_json(self.roster)
        data['operators'][0]['modules']['abc-x'] = 3
        self.save(self.roster, data)
        before = self.roster.read_bytes()
        self.camera.observe.side_effect = [detail(rank=2), detail(rank=2)]
        status, result = self.invoke('inspect-operator', '干员甲', '--from-current')
        self.assertNotEqual(status, 0)
        self.assertIn('modules.ABC-X', result['conflicts'])
        self.assertEqual(before, self.roster.read_bytes())

    def test_cancel_before_second_frame_keeps_account_unchanged(self):
        def cancel(**kwargs):
            (kwargs['evidence_dir'] / 'cancel').touch()
            return detail()

        self.camera.observe.side_effect = cancel
        before = self.roster.read_bytes()
        status, result = self.invoke('inspect-operator', '干员甲', '--from-current', '--full')
        self.assertEqual(status, 1)
        self.assertEqual(result['executor'], 'cancelled')
        self.assertEqual(self.roster.read_bytes(), before)


class Badges:
    shape = (720, 1280, 3)

    def __init__(self, levels):
        self.dots = {}
        for level, center in zip(levels, (894, 982, 1070), strict=False):
            if level is None:
                continue
            for i, pos in enumerate(((341, center), (348, center + 4), (348, center - 4))):
                self.dots[pos] = 252 if i < level else 70

    def __getitem__(self, position):
        y, x = position
        value = next((v for (dy, dx), v in self.dots.items() if abs(y - dy) < 3 and abs(x - dx) < 3), 27)
        return (value, value, value)
