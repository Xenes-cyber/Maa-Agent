"""Regression tests for post-v0.5.0 audit fixes #7 through #11."""
import io
import json
import os
import sys
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from maa_agent.accounts import daily
from maa_agent.artifacts.observations import restore_ocr_raw, write_compact_result
from maa_agent.battle import farming, sss, workflow
from maa_agent.config import read_json, write_json
from maa_agent.device import ui, ui_session, ui_worker
from maa_agent.device.recognition.prompts import ModalDismissals
from maa_agent.device.vision import Vision
from maa_agent.errors import InterventionRequired
from maa_agent.execution import runner
from maa_agent.managed import daemon
from maa_agent.operations import support

from tests.regression_helpers import CliTest, word


class Audit7To11RegressionTests(CliTest):
    def setUp(self):
        super().setUp()
        for mod in (workflow, runner, ui, ui_session, ui_worker, daemon, farming, sss, daily):
            if hasattr(mod, 'RUNS'):
                self.replace(mod, 'RUNS', self.root / 'runs')
        self.replace(runner, 'RUNTIME', self.root / 'runtime')

    def test_item7_dismiss_settlement_accepts_stable_home_after_relogin_and_reenters_chapter(self):
        vision = Vision.__new__(Vision)
        vision.readonly = False
        vision.controller = Mock()
        vision.click_match = Mock()
        sync_obs = {
            'state': 'data_sync_prompt',
            'words': [word('确定', (570, 470, 110, 42))],
        }
        expired_obs = {
            'state': 'login_expired',
            'words': [
                word('登录认证已失效，请重新登录', (376, 282, 496, 40)),
                word('确认', (562, 475, 98, 35)),
            ],
        }
        title_obs = {
            'state': 'login_title',
            'words': [word('明日方舟', (450, 164, 380, 80)), word('START', (539, 542, 194, 44))],
        }
        vision.observe = Mock(side_effect=[
            {'state': 'settlement', 'words': []},
            sync_obs,
            expired_obs,
            title_obs,
            {'state': 'home', 'words': []},
            {'state': 'home', 'words': []},
        ])
        with (
            patch('maa_agent.device.recognition.prompts.startup_client', return_value='Bilibili'),
            patch('maa_agent.device.vision.wait'),
            patch('maa_agent.device.vision.time.sleep'),
            patch.object(workflow.time, 'sleep'),
        ):
            returned = workflow.dismiss_settlement(vision, self.root / 'settlement-relogin', skip_story=True, timeout=15)
        self.assertEqual(returned['state'], 'home')
        self.assertTrue(returned.get('relogin_recovered'))

        # Main-story stage auto-reenters chapter when open_stage sees home (chapter_map_not_verified).
        stage_vis = Mock()
        ready_16 = {'state': 'stage_ready', 'stage_text': ['16-16'], 'stage_verified': True}
        stage_vis.open_stage.side_effect = [
            InterventionRequired('chapter_map_not_verified: stage searches the current chapter map'),
            ready_16,
        ]
        with patch('maa_agent.battle.navigation._select_main_chapter') as select_ch:
            reopened = workflow._open_stage_with_recovery(
                self.settings, stage_vis, self.root / 'reopen-main', '16-16', difficulty='adverse'
            )
        self.assertEqual(reopened, ready_16)
        select_ch.assert_called_once()
        self.assertEqual(select_ch.call_args.args[2], 16)

        # Activity stage with explicit --event re-runs navigate when dropped to home.
        event_vis = Mock()
        ready_ds = {'state': 'stage_ready', 'stage_text': ['DS-8'], 'stage_verified': True}
        event_vis.open_stage.side_effect = InterventionRequired('chapter_map_not_verified: home')
        with patch('maa_agent.battle.navigation.navigate', return_value={'executor': 'completed', 'after': ready_ds}) as nav:
            reopened_ev = workflow._open_stage_with_recovery(
                self.settings, event_vis, self.root / 'reopen-event', 'DS-8', event='某旧活动'
            )
        self.assertEqual(reopened_ev, ready_ds)
        nav.assert_called_once()

        # Unrouted activity stage without chapter number still raises chapter_map_not_verified.
        with self.assertRaisesRegex(InterventionRequired, 'chapter_map_not_verified'):
            workflow._open_stage_with_recovery(self.settings, event_vis, self.root / 'reopen-unrouted', 'DS-8')

    def test_item8_ui_single_batch_and_session_refuse_desktop_sanity_and_proxy_modals(self):
        # 1) Single ui_worker (click / swipe / clickword) blocks all 3 guarded states before input.
        fields = {
            'cli': str(self.settings.cli),
            'data': str(self.settings.data),
            'adb': str(self.settings.adb),
            'device': self.settings.device,
            'profile': self.settings.profile,
            'config': None,
            'resources': None,
        }
        for blocked_state in ('android_desktop', 'sanity_prompt', 'auto_deploy_save_prompt'):
            folder = self.root / f'worker-{blocked_state}'
            write_json(folder / 'request.json', {
                'context': {'kind': 'ui', 'action': 'click', 'recovery': False, 'theme': 'JieGarden'},
                'settings': fields,
                'values': [1090, 577],
                'delay': 0,
            })
            current = Mock()
            current.observe.return_value = {'state': blocked_state, 'words': []}
            current.tasker.post_stop.return_value = Mock(done=True, succeeded=True)
            with (
                patch.object(ui_worker.Settings, 'resource_root', return_value=self.root / 'resource'),
                patch.object(ui_worker.leases, 'inherit', return_value=nullcontext()),
                patch('maa_agent.device.vision.Vision', return_value=current),
                patch('maa_agent.device.ui_worker.screen_action') as send_input,
            ):
                ui_worker.worker(folder)
            saved = read_json(folder / 'result.json')
            self.assertEqual(saved['executor'], 'error')
            self.assertEqual(saved['input_status'], 'not_sent')
            self.assertIn('guarded_input_blocked', saved['error'])
            send_input.assert_not_called()

        # 2) Normal ui.batch allows read-only shot on sanity_prompt, but blocks click.
        batch_file = self.save(self.root / 'batch.json', [
            {'action': 'shot'},
            {'action': 'click', 'values': [1090, 577]},
        ])
        batch_vis = Mock()
        batch_vis.observe.return_value = {'state': 'sanity_prompt', 'words': []}
        with (
            patch.object(ui, 'device_lock', return_value=nullcontext()),
            patch.object(ui, 'retention_scope', return_value=nullcontext()),
            patch('maa_agent.device.vision.Vision', return_value=batch_vis),
            patch.object(ui, 'screen_action') as batch_input,
        ):
            batch_res = ui.batch(self.settings, batch_file)
        self.assertEqual(batch_res['executor'], 'error')
        self.assertEqual(batch_res['failed_step'], 1)
        self.assertIn('guarded_input_blocked', batch_res['error'])
        batch_input.assert_not_called()

        # 3) ui_session blocks click even if caller tries detail="pixels" on auto_deploy_save_prompt.
        sess_vis = Mock()
        sess_vis.observe.return_value = {'state': 'auto_deploy_save_prompt', 'words': []}
        sess_vis.pixels = Mock(return_value={'state': 'unknown', 'observation_detail': 'pixels'})
        stream_in = io.StringIO(
            json.dumps({'action': 'click', 'detail': 'pixels', 'values': [1170, 255], 'expect_state': 'auto_deploy_save_prompt'})
            + '\n'
        )
        stream_out = io.StringIO()
        with (
            patch.object(ui_session, 'device_lock', return_value=nullcontext()),
            patch.object(ui_session, 'retention_scope', return_value=nullcontext()),
            patch.object(ui_session, 'screen_action') as sess_input,
        ):
            sess_res = ui_session.session(
                self.settings, vision=sess_vis, input_stream=stream_in, output_stream=stream_out, stop_on_error=True
            )
        self.assertEqual(sess_res['executor'], 'error')
        self.assertIn('guarded_input_blocked', sess_res['error'])
        sess_vis.pixels.assert_not_called()
        sess_input.assert_not_called()

    def test_item9_daemon_forwards_normalized_policy_and_excludes_plaintext_verified_uid(self):
        fake_pythonw = self.root / 'pythonw.exe'
        fake_pythonw.touch()
        fake_python = self.root / 'python.exe'
        fake_python.touch()
        env_overrides = {
            'MAA_AGENT_POLICY_FILE': 'config/my-policy.toml',
            'MAA_AGENT_GAME_DATA_DIR': 'data/my-gamedata',
            'MAA_AGENT_CLIENT_TYPE': 'Bilibili',
            'MAA_AGENT_FULL_OUTPUT': '1',
            'MAA_AGENT_VERIFIED_UID': '123456789',
        }
        settings_with_res = daemon.Settings(
            self.settings.cli, self.settings.data, self.settings.adb, self.settings.device,
            resources=self.root / 'resources',
        )
        with (
            patch.dict(os.environ, env_overrides, clear=False),
            patch.object(sys, 'executable', str(fake_python)),
            patch('maa_agent.execution.ownership.device_lock', return_value=nullcontext()),
            patch.object(daemon, 'scheduler', return_value={}),
        ):
            queued = daemon.start(settings_with_res, {'kind': 'fight', 'stage': '1-7', 'times': 1})
        daemon_req = read_json(self.root / 'runs' / queued['run_id'] / 'daemon-request.json')
        forwarded = daemon_req['environment']
        self.assertTrue(Path(forwarded['MAA_AGENT_POLICY_FILE']).is_absolute())
        self.assertTrue(forwarded['MAA_AGENT_POLICY_FILE'].endswith('my-policy.toml'))
        self.assertTrue(Path(forwarded['MAA_AGENT_GAME_DATA_DIR']).is_absolute())
        self.assertEqual(forwarded['MAA_AGENT_CLIENT_TYPE'], 'Bilibili')
        self.assertEqual(forwarded['MAA_AGENT_FULL_OUTPUT'], '1')
        self.assertNotIn('MAA_AGENT_VERIFIED_UID', forwarded)
        self.assertNotIn('123456789', json.dumps(daemon_req))

    def test_item10_compact_result_and_practice_attempts_ocr_raw_restoration(self):
        # Verify fight & daily write compact result.json + ocr_raw.json and poll --full restores words.
        event = {
            'body': {
                'what': 'StageDrops',
                'details': {'stars': 3, 'cur_times': 1, 'stage': {'stageCode': '1-7'}, 'stats': []},
            }
        }
        with (
            patch.object(farming, 'device_lock', return_value=nullcontext()),
            patch.object(farming, 'retention_scope', return_value=nullcontext()),
            patch('maa_agent.artifacts.retention.retention_checkpoint'),
            patch('maa_agent.device.vision.Vision') as vis_cls,
            patch.object(farming, 'execute_core', return_value={'executor': 'completed', 'completion_events': [event]}),
        ):
            vis_cls.return_value.home.return_value = {
                'state': 'home',
                'words': [word('终端', (900, 160, 80, 30))],
                'matches': {'menu': {'box': [200, 20, 40, 30]}},
            }
            vis_cls.return_value.observe.return_value = {
                'state': 'stage_ready',
                'words': [word('1-7', (920, 95, 60, 28))],
                'matches': {},
            }
            fight_out = farming.fight(self.settings, '1-7', 1)

        fight_dir = Path(fight_out['evidence_dir'])
        saved_fight = read_json(fight_dir / 'result.json')
        self.assertNotIn('words', saved_fight['before'])
        self.assertNotIn('words', saved_fight['after'])
        self.assertTrue((fight_dir / 'ocr_raw.json').is_file())
        full_fight = runner.poll(fight_out['run_id'], full=True)
        self.assertEqual(full_fight['before']['words'][0]['text'], '终端')
        self.assertEqual(full_fight['after']['words'][0]['text'], '1-7')

        # Verify copilot-practice practice-1..N sub-attempt ocr_raw restoration.
        prac_id = 'c3' * 16
        prac_dir = self.root / 'runs' / prac_id
        att1_dir = prac_dir / 'practice-1'
        write_compact_result(att1_dir, {
            'executor': 'completed',
            'game_result': 'partial_clear',
            'after': {'state': 'settlement', 'stars': 2, 'words': [word('行动结束', (90, 240, 180, 40))]},
        })
        write_compact_result(prac_dir, {
            'run_id': prac_id,
            'executor': 'completed',
            'game_result': 'partial_clear',
            'practice': {
                'limit': 1,
                'attempts': [{
                    'file': 'cand-1.json',
                    'executor': 'completed',
                    'game_result': 'partial_clear',
                    'evidence_dir': str(att1_dir),
                    'after': {'state': 'settlement', 'stars': 2},
                }],
            },
        })
        restored = restore_ocr_raw(prac_dir, read_json(prac_dir / 'result.json'))
        self.assertEqual(restored['practice']['attempts'][0]['after']['words'][0]['text'], '行动结束')

    def test_item11_support_bundle_kinds_and_readonly_interrupt_guard(self):
        for kind in ('sss', 'guarded-tap', 'guarded-swipe'):
            run_id = uuid_for(kind)
            folder = self.root / 'runs' / run_id
            write_json(folder / 'request.json', {'context': {'kind': kind}})
            write_json(folder / 'result.json', {'run_id': run_id, 'executor': 'completed', 'context': {'kind': kind}})
            with patch.object(support, 'explain', return_value={
                'totals': {k: 0 for k in ('steps', 'tried', 'ocr', 'waits', 'screencap_failures', 'errors', 'taskchains')},
                'truncated': False,
                'evidence': [],
            }):
                summary = support._task(run_id)
            self.assertEqual(summary['kind'], kind)

        ro_vision = Vision.__new__(Vision)
        ro_vision.readonly = True
        ro_vision.click_match = Mock()
        sync_obs = {'state': 'data_sync_prompt', 'words': [word('确定', (570, 470, 110, 42))]}
        self.assertFalse(ro_vision.recover_non_battle_interrupt(sync_obs, ModalDismissals([])))
        ro_vision.click_match.assert_not_called()


def uuid_for(seed: str) -> str:
    return (seed.encode('utf-8').hex() * 8)[:32]
