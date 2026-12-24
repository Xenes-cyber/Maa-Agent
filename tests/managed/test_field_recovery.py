"""Offline OCR layouts and recovery sequences from field observations."""
from unittest import TestCase
from unittest.mock import Mock, call, patch

from maa_agent.device.recognition.roguelike import ending_skip_target
from maa_agent.device.recognition.uid import protected_uid_rois
from maa_agent.device.state import interpret
from maa_agent.device.vision import Vision
from maa_agent.errors import InterventionRequired, result_exit
from maa_agent.managed import recovery, roguelike, roguelike_safety

from tests.regression_helpers import IsolatedTest, word


def page(*words, **matches):
    return {**interpret(words, matches), 'words': list(words), 'matches': matches}


BACK = {'box': [21, 9, 48, 49]}
MENU = {'box': [247, 20, 44, 34]}
BAR = (word('收藏品', (144, 681, 69, 29)), word('干员', (924, 680, 46, 30)), word('编队', (1074, 680, 50, 30)))
DEEP = (word('探索条目', (72, 487, 80, 18)), word('探索条件', (454, 464, 72, 19)),
        word('深入探索', (385, 643, 95, 29)), word('初始持有思绪和收藏品', (453, 496, 361, 22)))
DESKTOP = (word('8:46▲', (8, 5, 77, 24)), word('明日方舟', (608, 244, 62, 20)),
           word('工具', (394, 244, 50, 20)), word('阅读器', (1040, 243, 80, 23)))
HEADER = word('查看数据回溯', (64, 30, 156, 22))
TITLE = word('憧憬未来', (548, 88, 185, 61))
OBJECTIVE = word('探索目标未完成', (744, 215, 172, 28))
FRESH = page(*DEEP, word('开始探险', (1062, 569, 168, 49)), menu=MENU)
LOADING = {'state': 'unknown', 'words': []}
EXPIRED = page(word('登录认证已失效，请重新登录', (376, 282, 496, 40)), word('确认', (562, 475, 98, 35)))
TITLE_START = page(word('明日方舟', (450, 164, 380, 80)), word('START', (539, 542, 194, 44)))


def calendar(title='十二月签到', countdown='23:53:33'):
    return page(word(title, (148, 88, 121, 24)), word('月卡配给', (844, 131, 82, 23)),
                word('已签到', (1001, 603, 77, 33)), word(countdown, (956, 78, 104, 23)),
                word('X', (1190, 46, 46, 44)), announcement_close={'box': [1196, 48, 39, 41]})


class FieldRecognitionTests(TestCase):
    def test_recruit_skip_and_login_footer_are_not_ending_credits(self):
        recruit = word('SKIP', (1200, 39, 46, 24))
        footer = [word('鹰角网络', (54, 667, 74, 22)), word('STUDIO', (149, 665, 72, 15)),
                  word('MONTAGNE', (152, 676, 121, 22))]
        server = [word('服务器', (614, 255, 47, 22)), word('泰拉', (612, 271, 56, 32)),
                  word('60%', (366, 390, 32, 16)), word('正在尝试与Rhodes Island取得神经连接')]
        for words in ([recruit], [word('▲', (628, 373, 24, 22)), recruit], footer, footer + server,
                      [word('HYPERGRYPH', (22, 667, 122, 22))],
                      [word('HYPERGRYPH', (520, 340, 240, 40)), *server],
                      [word('SKIP >>', (1135, 34, 96, 34)), word('开始唤醒')]):
            with self.subTest(words=words):
                self.assertIsNone(ending_skip_target(words))
                self.assertEqual(interpret(words)['state'], 'unknown')

    def test_horizontal_skip_and_centered_credits_still_work(self):
        skip = [word('SKIP', (1135, 34, 56, 34)), word('>>', (1195, 34, 36, 34))]
        self.assertIsNotNone(ending_skip_target(skip))
        for words in (skip, [word('SKIP »', (1135, 34, 96, 34))],
                      [word('STUDIO', (470, 340, 120, 40)), word('MONTAGNE', (605, 340, 180, 40))],
                      [word('Studio', (580, 310, 120, 40)), word('Montagne', (560, 355, 180, 40))],
                      [word('鹰角网络', (520, 340, 240, 40))], [word('HYPERGRYPH', (520, 340, 240, 40))]):
            self.assertEqual(interpret(words)['state'], 'roguelike_ending_credits')

    def test_setup_and_rewards_override_underlying_controls(self):
        for setup in ([word('选择分队', (625, 18, 91, 29)), word('资深干员招募券')],
                      [word('初始招募', (625, 18, 92, 28))], [word('选择初始招募')],
                      [word('开始', (1098, 317, 111, 60)), word('讲述', (1098, 363, 110, 56))]):
            with self.subTest(setup=setup):
                self.assertEqual(page(*BAR, *setup, roguelike_back=BACK)['state'], 'roguelike_setup')
        self.assertEqual(page(*BAR, word('已领取所有奖励', (541, 415, 199, 32)),
                              roguelike_back=BACK)['state'], 'roguelike_rewards')
        self.assertEqual(page(*DEEP, word('特勤干员培训'), menu=MENU)['state'], 'navigable_page')
        self.assertEqual(page(*DEEP, word('开始探险', (1062, 569, 168, 49)), menu=MENU)['state'],
                         'roguelike_hall_fresh')
        self.assertNotEqual(page(word('收藏品和干员'), word('编队'), menu=MENU)['state'], 'roguelike_map')
        self.assertNotEqual(page(*BAR, word('目标生命值', (185, 9, 84, 22)), word('Ⅲ灰铸迷城', (590, 14, 123, 28)),
                                 word('思绪', (612, 678, 48, 27)), roguelike_back=BACK)['state'], 'roguelike_map')

    def test_map_controls_work_across_themes_and_partial_ocr(self):
        for node, controls in (('COMBAT OPS.', BAR), ('ENCOUNTER', (*BAR, word('思绪', (612, 678, 48, 27)))),
                               ('UNKNOWN FOG', (*BAR, word('密文板', (810, 652, 70, 27)))), ('不期而遇', BAR[1:])):
            with self.subTest(node=node):
                frame = page(*controls, word(node, (400, 310, 110, 23)), roguelike_back=BACK)
                self.assertEqual(frame['state'], 'roguelike_map')

    def test_desktop_requires_system_clock_and_app_row_not_game_text_alone(self):
        self.assertEqual(page(*DESKTOP)['state'], 'android_desktop')
        self.assertEqual(page(*DESKTOP, menu=True, roguelike_score=True)['state'], 'android_desktop')
        with patch('maa_agent.device.recognition.uid.configured_uid_roi', return_value=None):
            self.assertEqual(protected_uid_rois(page(*DESKTOP)), protected_uid_rois({'state': 'unknown'}))
        for words in (DESKTOP[1:], DESKTOP[:2], [word('[明日方舟]运营组'), *DESKTOP[2:]],
                      [*DESKTOP[:2], word('角色', (394, 420, 50, 20)), DESKTOP[-1]]):
            self.assertEqual(interpret(words)['state'], 'unknown')
        self.assertEqual(page(*DESKTOP, battle=True)['state'], 'in_battle')


class FieldRecoveryTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.stack.enter_context(patch('maa_agent.accounts.guard.assert_clear'))
        self.vision = Mock()
        self.vision.controller.post_click.return_value = Mock(done=True, succeeded=True)
        self.clock = 0.
        self.replace(recovery.time, 'monotonic', lambda: self.clock)
        self.replace(recovery.time, 'sleep', self.advance)

    def advance(self, seconds):
        self.clock += seconds

    def recover(self, *frames, goal='resume', **options):
        self.vision.observe.side_effect = frames
        return recovery.recover(self.settings, goal, 'Sarkaz', owns_lock=True, vision=self.vision,
                                folder=self.root / 'recovery', **options)

    def test_overview_then_persistent_objective_confirms_once_more_after_dwell(self):
        overview = page(HEADER, TITLE, word('见证了憧憬未来', (278, 213, 156, 26)), roguelike_pass=True)
        ending = page(HEADER, TITLE, OBJECTIVE, roguelike_pass=True, roguelike_score={'box': [604, 631, 69, 65]})
        times = []
        self.vision.controller.post_click.side_effect = lambda *args: times.append(self.clock) or Mock(done=True, succeeded=True)
        result = self.recover(overview, *[ending] * 24, FRESH, goal='settlement')
        self.assertEqual(times, [0, 4.5])
        self.assertEqual(self.vision.controller.post_click.call_args_list, [call(640, 665)] * 2)
        self.vision.click_match.assert_not_called()
        self.assertEqual(result['actions'], ['confirm_final_settlement'] * 2)
        self.assertEqual(result['collection_observation'], ending)
        self.assertTrue(result['settlement_committed'])

    def test_objective_retry_ignores_displaced_template_and_requires_continuity(self):
        ending = page(HEADER, TITLE, OBJECTIVE, roguelike_score={'box': [50, 200, 40, 40]})
        result = self.recover(*[ending] * 9, FRESH, goal='settlement')
        self.assertTrue(result['settlement_committed'])
        self.assertEqual(self.vision.controller.post_click.call_args_list, [call(640, 665)] * 2)
        self.vision.click_match.assert_not_called()
        for other in (LOADING, {'state': 'roguelike_hall_active'}, page(HEADER, TITLE),
                      page(HEADER, word('双生加冕', (548, 88, 185, 61)), OBJECTIVE),
                      page(HEADER, TITLE, word('探索目标已完成', (744, 215, 172, 28)))):
            with self.subTest(other=other['state']):
                self.vision.reset_mock()
                result = self.recover(ending, other, *[ending] * 14, FRESH, goal='settlement')
                self.assertTrue(result['settlement_committed'])
                self.vision.controller.post_click.assert_called_once_with(640, 665)

    def test_no_commit_from_repeated_objective_or_retry_past_deadline(self):
        ending = page(HEADER, TITLE, OBJECTIVE)
        for timeout, clicks in ((4, 1), (12, 2)):
            self.vision.reset_mock()
            result = self.recover(*[ending] * 25, goal='settlement', timeout=timeout)
            self.assertIn('recovery_transition_timeout', result['error'])
            self.assertFalse(result['settlement_committed'])
            self.assertEqual(self.vision.controller.post_click.call_count, clicks)

    def test_other_sarkaz_objectives_use_the_same_check_and_guard(self):
        for ending in ('双生加冕', '博取众议', '天使之死'):
            self.vision.reset_mock()
            frame = page(HEADER, word(ending, TITLE['box']), OBJECTIVE, roguelike_score={'box': [70, 220, 30, 30]})
            result = self.recover(frame, FRESH, goal='settlement')
            self.assertTrue(result['settlement_committed'])
            self.vision.controller.post_click.assert_called_once_with(640, 665)
        self.vision.reset_mock()
        with patch('maa_agent.accounts.guard.assert_clear', side_effect=InterventionRequired('currency_guard_stopped')):
            result = self.recover(page(HEADER, TITLE, OBJECTIVE), goal='settlement')
        self.assertEqual(result['error_code'], 'intervention_required')
        self.vision.controller.post_click.assert_not_called()

    def test_stale_credits_state_cannot_authorize_a_wake_tap_on_recruit_or_login(self):
        for label in (word('SKIP', (1200, 39, 46, 24)), word('鹰角网络', (54, 667, 74, 22))):
            frame = {**page(label), 'state': 'roguelike_ending_credits'}
            result = self.recover(frame, goal='settlement')
            self.assertIn('recovery_target_not_verified', result['error'])
            self.assertEqual(result['actions'], [])
        self.vision.controller.post_click.assert_not_called()
        self.vision.click_match.assert_not_called()

    @patch('maa_agent.device.recognition.prompts.startup_client', return_value='Bilibili')
    def test_bilibili_relogin_after_sync_waits_for_update_and_uses_each_control_once(self, client):
        sync = page(word('数据已更新，即将进行同步', (410, 260, 415, 40)), word('确定', (570, 470, 110, 42)))
        frames = [sync, sync, EXPIRED, EXPIRED, LOADING, TITLE_START, TITLE_START, page(word('正在下载热更新')),
                  *[{'state': 'home'}] * 5]
        self.assertEqual(EXPIRED['state'], 'login_expired')
        self.assertEqual(TITLE_START['state'], 'login_title')
        self.assertTrue(protected_uid_rois(EXPIRED))
        self.assertTrue(protected_uid_rois(TITLE_START))
        result = self.recover(*frames)
        self.assertEqual(result['after']['state'], 'home')
        self.assertTrue(result['recovered'], result)
        self.assertEqual(result['actions'], ['data_sync_prompt', 'login_expired', 'login_title'])
        self.assertEqual([c.args[0]['text'] for c in self.vision.click_match.call_args_list], ['确定', '确认', 'START'])
        self.vision.controller.post_click.assert_not_called()
        vision = Vision.__new__(Vision)
        vision.observe = Mock(side_effect=frames)
        vision.click_match = Mock()
        self.assertEqual(vision.home()['state'], 'home')
        self.assertEqual(vision.click_match.call_args_list, self.vision.click_match.call_args_list)

    @patch('maa_agent.device.recognition.prompts.startup_client', return_value='Bilibili')
    def test_login_requires_the_right_client_dialog_and_unambiguous_title(self, client):
        for frame in (TITLE_START, page(*EXPIRED['words'], word('确定', (802, 472, 74, 34))),
                      {**EXPIRED, 'words': [EXPIRED['words'][1]]}, page(*EXPIRED['words'], word('验证码'))):
            result = self.recover(frame)
            self.assertIn('recovery_target_not_verified', result['error'])
        for client_type in (None, 'Official'):
            client.return_value = client_type
            self.assertEqual(self.recover(EXPIRED)['executor'], 'error')
        self.vision.click_match.assert_not_called()
        self.assertNotEqual(page(word('闪断更新后登录认证已失效', (220, 30, 500, 40)))['state'], 'login_expired')
        client.return_value = 'Bilibili'
        result = self.recover(EXPIRED, page(*TITLE_START['words'], word('切换账号')))
        self.assertIn('recovery_target_not_verified', result['error'])
        self.assertEqual(result['actions'], ['login_expired'])
        result = self.recover(EXPIRED, *[page(word('START'))] * 8, timeout=3)
        self.assertIn('recovery_transition_timeout', result['error'])
        self.assertFalse(result['recovered'])
        self.assertEqual(result['actions'], ['login_expired'])

    def test_resume_rechecks_the_hall_after_login_and_cannot_start_fresh(self):
        with patch.object(roguelike_safety, 'capture', side_effect=[EXPIRED, FRESH]), \
                patch.object(roguelike_safety, 'recover', return_value={'executor': 'completed', 'after': {'state': 'home'}}), \
                patch.object(roguelike_safety, 'execute_core', return_value={'executor': 'completed'}) as core:
            with self.assertRaisesRegex(InterventionRequired, 'resume_not_verified'):
                roguelike_safety.prepare_entry(self.settings, roguelike.task_plan(resume=True), self.root / 'entry')
            self.assertEqual(core.call_args.args[1][0]['params']['starts_count'], 0)

    def test_calendar_retry_waits_for_same_signed_month_ignoring_countdown(self):
        sync = {'state': 'data_sync_prompt', 'words': [word('确认', (760, 480, 80, 30))]}
        times = []
        self.vision.click_match.side_effect = lambda target: times.append(self.clock)
        result = self.recover(sync, calendar(), *[calendar(countdown='23:53:32')] * 24, *[{'state': 'home'}] * 5)
        self.assertTrue(result['recovered'])
        self.assertEqual(times, [0, .5, 4.5])
        self.assertEqual(result['actions'], ['data_sync_prompt', 'monthly_sign_in', 'monthly_sign_in'])
        for action in self.vision.click_match.call_args_list[1:]:
            x, y, w, h = action.args[0]['box']
            self.assertEqual((x + w // 2, y + h // 2), (1215, 68))

    def test_calendar_retry_is_disarmed_by_loading_changed_title_or_missing_evidence(self):
        for other in (LOADING, calendar('一月签到'), {'state': 'monthly_sign_in', 'words': []}):
            self.vision.reset_mock()
            result = self.recover(calendar(), other, *[calendar()] * 12, *[{'state': 'home'}] * 5)
            self.assertEqual(result['actions'], ['monthly_sign_in'])
            self.vision.click_match.assert_called_once()

    def test_home_navigation_uses_the_same_delayed_calendar_retry(self):
        vision = Vision.__new__(Vision)
        vision.observe = Mock(side_effect=[*[calendar()] * 22, *[{'state': 'home'}] * 5])
        times = []
        vision.click_match = Mock(side_effect=lambda target: times.append(self.clock))
        self.assertEqual(vision.home()['state'], 'home')
        self.assertEqual(times, [0, 4])

    def test_cancel_on_retry_frame_precedes_input(self):
        for frame in (calendar(), page(HEADER, TITLE, OBJECTIVE)):
            cancel = self.root / frame['state']
            start = self.clock
            def observe(*, frame=frame, start=start, cancel=cancel, **kwargs):
                if self.clock - start >= 4:
                    cancel.touch()
                return frame
            self.vision.reset_mock()
            self.vision.observe.side_effect = observe
            result = recovery.recover(self.settings, 'resume', 'Sarkaz', owns_lock=True, vision=self.vision,
                                      folder=self.root / 'recovery', cancel_paths=(cancel,))
            self.assertEqual(result['executor'], 'cancelled')
            self.assertEqual(self.vision.click_match.call_count + self.vision.controller.post_click.call_count, 1)

    def test_retry_cannot_be_a_seventh_recovery_action(self):
        announcement = {'state': 'announcement', 'matches': {'announcement_close': {'box': [1175, 40, 58, 58]}}}
        for frame in (calendar(), page(HEADER, TITLE, OBJECTIVE)):
            self.vision.reset_mock()
            result = self.recover(*[announcement] * 5, *[frame] * 12)
            self.assertIn('recovery_limit', result['error'])
            self.assertEqual(len(result['actions']), 6)
            self.assertEqual(self.vision.click_match.call_count + self.vision.controller.post_click.call_count, 6)

    def test_retry_cannot_create_an_extra_reward_or_ending_action(self):
        announcement = {'state': 'announcement', 'matches': {'announcement_close': {'box': [1175, 40, 58, 58]}}}
        reward = page(word('获得物资', (585, 137, 108, 33)))
        ending = page(HEADER, TITLE, OBJECTIVE)
        for repeated, following in ((ending, reward), (calendar(), ending)):
            self.vision.reset_mock()
            result = self.recover(*[announcement] * 4, *[repeated] * 9, following)
            self.assertIn('recovery_limit', result['error'])
            self.assertEqual(len(result['actions']), 6)
            self.assertEqual(self.vision.click_match.call_count + self.vision.controller.post_click.call_count, 6)

    def assert_desktop_stop(self, result):
        self.assertEqual(result['executor'], 'error')
        self.assertEqual(result['status'], 'game_not_in_foreground')
        self.assertEqual(result['observed_state'], 'android_desktop')
        self.assertIn('restart', result['actionable_hint'])
        self.assertEqual(result_exit(result, 'roguelike'), 3)

    def test_launcher_is_a_read_only_stop_for_all_recovery_goals(self):
        probe = self.stack.enter_context(patch.object(recovery, 'game_running'))
        for goal in ('resume', 'settlement', 'home'):
            result = self.recover(page(*DESKTOP), goal=goal, finished_exploration=True)
            self.assert_desktop_stop(result)
            self.assertEqual(result['actions'], [])
            self.assertFalse(result['recovered'] or result['settlement_committed'])
        self.vision.controller.post_click.assert_not_called()
        self.vision.click_match.assert_not_called()
        self.vision.home.assert_not_called()
        probe.assert_not_called()

    def test_launcher_blocks_navigation_even_with_a_spurious_menu_match(self):
        vision = Vision.__new__(Vision)
        vision.observe = Mock(return_value=page(*DESKTOP, menu=MENU))
        vision.click_match = Mock()
        with self.assertRaisesRegex(InterventionRequired, 'game_not_in_foreground'):
            vision.home()
        vision.click_match.assert_not_called()

    def test_only_explicit_startup_can_use_the_existing_process_check(self):
        self.stack.enter_context(patch.object(recovery, 'recover', return_value=self.recover(page(*DESKTOP), goal='home')))
        probe = self.stack.enter_context(patch.object(recovery, 'game_running'))
        self.stack.enter_context(patch.object(roguelike, 'prepare_entry', return_value={'verified': True}))
        native = self.stack.enter_context(patch.object(roguelike, 'execute_core', return_value={'executor': 'completed'}))
        plan = roguelike.task_plan(startup=True, client_type='Bilibili')
        plan['recovery_attempts'] = 0
        for running in (True, None, False):
            probe.reset_mock()
            probe.return_value = running
            result = roguelike.run(self.settings, plan, folder=self.root / 'run', owns_lock=True)
            probe.assert_called_once_with(self.settings, 'Bilibili')
            if running is False:
                self.assertEqual(native.call_args_list[0].args[1][0]['type'], 'StartUp')
            else:
                self.assertIn('startup_page_not_verified', result['error'])
                native.assert_not_called()

    def test_resume_stops_before_native_control_for_non_map_screens(self):
        native = self.stack.enter_context(patch.object(roguelike, 'execute_core'))
        recover = self.stack.enter_context(patch.object(roguelike_safety, 'recover'))
        capture = self.stack.enter_context(patch.object(roguelike_safety, 'capture'))
        for frame in (page(*DESKTOP), page(*BAR, word('选择分队'), roguelike_back=BACK),
                      page(*DEEP, menu=MENU), page(word('SKIP', (1200, 39, 46, 24)))):
            capture.return_value = frame
            result = roguelike.run(self.settings, roguelike.task_plan(resume=True), folder=self.root / 'run', owns_lock=True)
            self.assertEqual(result['observed_state'], frame['state'])
            self.assertFalse(result['entry_checks'][-1]['verified'])
            if frame['state'] == 'android_desktop':
                self.assert_desktop_stop(result)
            else:
                self.assertIn('autonomously', result['actionable_hint'])
        native.assert_not_called()
        recover.assert_not_called()

    def test_resume_hands_roguelike_rewards_to_native_maa_first_and_falls_back_to_agent(self):
        reward_page = page(*BAR, word('已领取所有奖励'), roguelike_back=BACK)
        self.assertEqual(reward_page['state'], 'roguelike_rewards')
        capture = self.stack.enter_context(patch.object(roguelike_safety, 'capture', return_value=reward_page))
        self.stack.enter_context(patch.object(roguelike, 'resume_overlay', return_value=self.root / 'overlay'))
        native = self.stack.enter_context(patch.object(roguelike, 'execute_core', return_value={'executor': 'completed'}))
        recover = self.stack.enter_context(patch.object(
            recovery, 'recover', return_value={'executor': 'completed', 'recovered': False, 'after': reward_page}))
        plan = roguelike.task_plan(resume=True)
        plan['recovery_attempts'] = 1
        result = roguelike.run(self.settings, plan, folder=self.root / 'run', owns_lock=True)
        self.assertTrue(capture.called)
        native.assert_called_once()
        recover.assert_called_once()
        self.assertEqual(result['observed_state'], 'roguelike_rewards')
        self.assertEqual(result['next'], 'inspect_then_resume')
        self.assertIn('autonomously', result['actionable_hint'])

    def test_desktop_diagnosis_reaches_parent_when_native_stopped_before_count(self):
        self.stack.enter_context(patch.object(roguelike_safety, 'capture', return_value={'state': 'roguelike_hall_fresh'}))
        native = self.stack.enter_context(patch.object(roguelike, 'execute_core', return_value={'executor': 'completed'}))
        self.vision.observe.return_value = page(*DESKTOP)
        with patch('maa_agent.device.vision.Vision', return_value=self.vision):
            result = roguelike.run(self.settings, roguelike.task_plan(theme='Sarkaz', mode=7, times=3),
                                   folder=self.root / 'run', owns_lock=True)
        native.assert_called_once()
        self.assert_desktop_stop(result)
        self.assert_desktop_stop(result['recoveries'][0])
        self.assertEqual(result['settlements'], [])
        self.assertEqual(result['game_result'], 'unknown')
