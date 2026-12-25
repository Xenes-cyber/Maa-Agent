"""Regression tests for v0.5.0 aligned battle timelines, MaaCore pitfall markers, player policy, and ocr_raw.json."""
import os
from datetime import datetime
from unittest.mock import Mock, patch

from maa_agent.artifacts import retention
from maa_agent.artifacts.observations import write_compact_result
from maa_agent.battle import workflow
from maa_agent.config import read_json, write_json
from maa_agent.errors import ConfigurationError
from maa_agent.execution import runner
from maa_agent.operations import policy

from tests.regression_helpers import CliTest, word


class AlignedTimelineAndPitfallTests(CliTest):
    def setUp(self):
        super().setUp()
        self.replace(runner, 'RUNS', self.root / 'runs')

    def test_aligned_timeline_merges_first_life_drop_and_four_maacore_pitfalls(self):
        run_id = 'a1' * 16
        folder = self.root / 'runs' / run_id
        debug_dir = self.root / 'maa-debug'
        debug_dir.mkdir(parents=True)
        folder.mkdir(parents=True)

        started_local = datetime(2026, 12, 25, 10, 0, 0).astimezone().isoformat()
        ended_local = datetime(2026, 12, 25, 10, 2, 0).astimezone().isoformat()
        write_json(folder / 'execution-window.json', {
            'started_at': started_local,
            'ended_at': ended_local,
            'debug_dir': str(debug_dir),
        })
        write_json(folder / 'copilot.json', {
            'stage_name': 'tough_16-15',
            'opers': [{'name': '年', 'skill': 2, 'skill_usage': 1}],
            'actions': [
                {'type': 'Deploy', 'name': '年', 'location': [8, 3], 'direction': 'Up'},
                {'type': 'Skill', 'name': '年', 'kills': 40},
                {'type': 'SkillDaemon'},
            ],
        })
        asst_lines = [
            '[2026-12-25 10:00:10.000][INF][Px1][Tx1] Assistant::append_callback | SubTaskExtraInfo '
            '{"class":"asst::BattleProcessTask","details":{"action":"Deploy","target":"年"},"what":"CopilotAction"}',
            '[2026-12-25 10:00:12.500][INF][Px1][Tx1] asst::BattleHelper::fix_swipe_out_of_limit swipe end_point '
            'out of limit, start: (601, 281) , end: (601, -119) , adjust: (0, 100)',
            '[2026-12-25 10:00:12.700][TRC][Px1][Tx1] maatouch swipe (601, 381) (601, -19) 150 None 1 1',
            '[2026-12-25 10:00:18.000][WRN][Px1][Tx1] asst::BattlefieldMatcher::oper_role_analyze unknown role',
            '[2026-12-25 10:00:19.000][WRN][Px1][Tx1] asst::BattlefieldMatcher::oper_role_analyze unknown role',
            '[2026-12-25 10:00:25.000][INF][Px1][Tx1] asst::BattlefieldClassifier::skill_ready_analyze prob: [0.05, 0.94, 0.01]',
            '[2026-12-25 10:00:34.000][INF][Px1][Tx1] Assistant::append_callback | SubTaskExtraInfo '
            '{"class":"asst::BattleProcessTask","details":{"action":"UseSkill","target":"年"},"what":"CopilotAction"}',
            '[2026-12-25 10:00:39.500][INF][Px1][Tx1] ocr result text: 64/75, rect: [420, 22, 80, 28]',
            '[2026-12-25 10:00:58.000][INF][Px1][Tx1] Assistant::append_callback | SubTaskExtraInfo '
            '{"class":"asst::BattleProcessTask","details":{"action":"SkillDaemon","target":""},"what":"CopilotAction"}',
        ]
        (debug_dir / 'asst.log').write_text('\n'.join(asst_lines) + '\n', encoding='utf-8')

        frames = [
            {'path': str(folder / 'frames/00000.png'), 'elapsed_seconds': 20.0,
             'battle_hud': {'source': 'hp_template', 'life_points': 3, 'kills': 15, 'total_kills': 75}},
            {'path': str(folder / 'frames/00001.png'), 'elapsed_seconds': 30.0,
             'battle_hud': {'source': 'hp_template', 'life_points': 3, 'kills': 42, 'total_kills': 75}},
            {'path': str(folder / 'frames/00002.png'), 'elapsed_seconds': 40.0,
             'battle_hud': {'source': 'hp_template', 'life_points': 2}},
            {'path': str(folder / 'frames/00003.png'), 'elapsed_seconds': 45.0,
             'battle_hud': {'source': 'hp_template', 'life_points': 2}},
        ]
        write_json(folder / 'frames.json', {'time_base': 'executor_wall_seconds', 'frames': frames})
        write_json(folder / 'result.json', {'run_id': run_id, 'executor': 'completed', 'game_result': 'partial_clear'})

        status, why_out = self.invoke('why', run_id)
        self.assertEqual(status, 0, why_out)
        aligned = why_out['aligned_timeline']
        self.assertTrue((folder / 'timeline.json').is_file())

        drop = aligned['first_life_drop']
        self.assertIsNotNone(drop)
        self.assertEqual(drop['frame_index'], 2)
        self.assertEqual((drop['life_before'], drop['life_after']), (3, 2))
        self.assertEqual((drop['kills'], drop['total_kills']), (64, 75))
        self.assertEqual(len(drop['preceding_actions_10s']), 1)
        self.assertEqual(drop['preceding_actions_10s'][0]['action'], 'UseSkill')
        self.assertIn('64/75', drop['summary'])
        self.assertIn('LP 3->2', drop['summary'])

        kinds = {item['kind'] for item in aligned['pitfalls']}
        self.assertEqual(kinds, {
            'oper_role_analyze_unknown_role',
            'swipe_out_of_bounds',
            'action_stalled',
            'kills_wait_blocks_auto_skill',
        })

        status, review_out = self.invoke('review-battle-frames', run_id, '--time-base', 'leak', '--since', '-5', '--until', '5')
        self.assertEqual(status, 0, review_out)
        self.assertEqual(review_out['aligned_timeline']['first_life_drop']['frame_index'], 2)


class PolicyAndCompactLogTests(CliTest):
    def setUp(self):
        super().setUp()
        self.policy_file = self.root / 'config/policy.toml'
        self.stack.enter_context(patch.dict(os.environ, {'MAA_AGENT_POLICY_FILE': str(self.policy_file)}))
        self.replace(runner, 'RUNS', self.root / 'runs')
        self.stack.enter_context(patch.object(retention, 'retention_checkpoint'))

    def test_originite_prime_cannot_be_enabled_in_policy_file(self):
        self.policy_file.parent.mkdir(parents=True, exist_ok=True)
        self.policy_file.write_text('allow_originite_prime = true\n', encoding='utf-8')
        with self.assertRaisesRegex(ConfigurationError, 'allow_originite_prime'):
            policy.load_policy()
        status, err = self.invoke('policy', 'show')
        self.assertEqual(status, 5)
        self.assertIn('allow_originite_prime', err['error'])

    def test_policy_cli_enforces_auto_deploy_deny_avoid_list_potion_cap_and_sanity_reminder(self):
        status, updated = self.invoke(
            'policy', 'set',
            '--auto-deploy-save', 'deny',
            '--max-potion-expiry-days', '2',
            '--avoid', '遥,望',
            '--avoid', 'W',
            '--sanity-reminder', '180',
        )
        self.assertEqual(status, 0, updated)
        self.assertFalse(updated['allow_originite_prime'])
        self.assertEqual(updated['auto_deploy_save'], 'deny')
        self.assertEqual(updated['max_potion_expiry_days'], 2)
        self.assertEqual(updated['avoid_operators'], ['遥', '望', 'W'])

        plan = self.save(self.root / 'plan.json', {
            'stage_name': 'main_01-07',
            'opers': [{'name': '望', 'skill': 3}],
            'actions': [{'type': 'SkillDaemon'}],
        })
        status, checked = self.invoke('policy', 'check', '--file', plan)
        self.assertEqual(status, 2, checked)
        self.assertFalse(checked['valid'])
        self.assertEqual(checked['strategy_check']['blocked_fixed_operators'], ['望'])

        # CLI blocks --save-auto-deploy, save-auto-deploy, avoided operator, and >2 day potion requests before device access.
        self.assertEqual(self.invoke('run-copilot', plan, '--expected-stage', '1-7')[0], 2)
        clean_plan = self.save(self.root / 'clean.json', {
            'stage_name': 'main_01-07',
            'opers': [{'name': '桃金娘', 'skill': 1}],
            'actions': [{'type': 'SkillDaemon'}],
        })
        self.assertEqual(self.invoke('run-copilot', clean_plan, '--expected-stage', '1-7', '--save-auto-deploy')[0], 2)
        self.assertEqual(self.invoke('save-auto-deploy')[0], 2)
        self.assertEqual(self.invoke('advance-stage', '1-7', clean_plan, '--potion-max-expiry-days', '5')[0], 2)

        # Auto-dismisses auto_deploy_save_prompt by clicking left X when auto_deploy_save == 'deny'.
        prompt_words = [
            word('行动结束', (90, 240, 180, 40)),
            word('是否将此阵容保存为代理指挥阵容', (920, 210, 280, 28)),
        ]
        prompt_obs = {'state': 'auto_deploy_save_prompt', 'stars': 3, 'words': prompt_words}
        vision = Mock()
        vision.observe.return_value = {'state': 'settlement', 'stars': 3, 'words': [word('行动结束', (90, 240, 180, 40))]}
        with patch.object(workflow.time, 'sleep'):
            closed = workflow.confirm_proxy_save(vision, prompt_obs, False)
        self.assertEqual(closed['auto_deploy_save'], 'denied_by_policy')
        vision.click_match.assert_called_once_with({'box': [966, 250, 25, 24], 'source': 'verified_proxy_cancel_layout'})

        # Attaches high-sanity training/farming reminder when sanity >= 180.
        home_obs = {'state': 'home', 'sanity': 185}
        policy.attach_policy_reminders(home_obs)
        self.assertEqual(home_obs['policy_reminders'][0]['kind'], 'high_sanity_training_or_farming')

    def test_result_and_milestone_jsons_split_raw_ocr_to_ocr_raw_json_and_restore_on_poll_full(self):
        run_id = 'b2' * 16
        folder = self.root / 'runs' / run_id
        before = {
            'state': 'stage_ready',
            'stage_text': ['1-7'],
            'words': [word('1-7', (920, 95, 80, 30))],
            'matches': {'menu': {'box': [210, 20, 60, 40]}},
            'recognized_text': '1-7',
            'screenshot': None,
        }
        after = {
            'state': 'settlement',
            'stars': 3,
            'words': [word('行动结束', (90, 240, 180, 40))],
            'matches': {'stars_3': {'box': [72, 293, 201, 55]}},
            'recognized_text': '行动结束',
            'screenshot': None,
        }
        retained_before = retention.retain_observation(before, folder, 'before')
        retained_after = retention.retain_observation(after, folder, 'after')
        # In-memory objects retain words for workflow validators, while disk JSONs stay compact.
        self.assertIn('words', retained_before)
        write_compact_result(folder, {
            'run_id': run_id,
            'executor': 'completed',
            'game_result': 'full_clear',
            'before': retained_before,
            'after': retained_after,
        })

        for filename in ('before.json', 'after.json', 'result.json'):
            disk_doc = read_json(folder / filename)
            self.assertNotIn('words', disk_doc)
            self.assertNotIn('matches', disk_doc)
            if filename == 'result.json':
                self.assertNotIn('words', disk_doc['before'])
                self.assertNotIn('words', disk_doc['after'])

        ocr_raw = read_json(folder / 'ocr_raw.json')
        self.assertEqual(ocr_raw['before']['words'][0]['text'], '1-7')
        self.assertEqual(ocr_raw['after']['words'][0]['text'], '行动结束')

        status, compact_poll = self.invoke('poll', run_id)
        self.assertEqual(status, 0)
        self.assertNotIn('words', compact_poll['after'])
        self.assertIn('ocr_raw.json', compact_poll['handoff']['evidence'])

        status, full_poll = self.invoke('poll', run_id, '--full')
        self.assertEqual(status, 0)
        self.assertEqual(full_poll['after']['words'][0]['text'], '行动结束')
