---
name: maa-agent-roguelike
description: 通过 Maa-Agent 托管明日方舟原生常规、月度小队和深入调查肉鸽，跨 Agent 会话查询和停止，保留现有对局并在本局结算后结束。适用于集成战略长挂、特殊玩法与会话交接。
license: AGPL-3.0-only
---

# 托管、接续与交接

按同目录 `project.json` 的 `project_root` 和 `python_executable` 定位环境。下文 `maa-agent` 可替换为该解释器加 `-m maa_agent`。先查是否已有任务，避免重复启动。

```powershell
maa-agent runs --active
maa-agent daemon list --active
maa-agent daemon status RUN_ID --wait 30
```

- 列表按已保存状态筛选。对照 `process_alive`、`executor` 和 `progress`。有活跃控制器时只查进度或按用户要求停下。
- `settlements.completed_runs` 是已结算次数。通关要看到 `game_pass`。委托、领奖、访谈收录各查对应证据。
- 深入调查模式 7 默认连续尝试 3 局仍未确认条目推进时，`deep_exploration.warning` 为 `deep_exploration_progress_unconfirmed`。报告 `consecutive_attempts`（含第五层失败）和 `consecutive_passes`（连续通关）。提醒不会停止任务，可用 `--deep-warn-after N` 调整次数。
- 萨卡兹的特殊目标要核对条目原文。例如 `#1-2 机械降门` 要用「巫术」思绪击败 5 次「门」。原生 MAA 不会自动执行这个特殊操作。收到提醒时核对目标计数；无人值守期间若可由 AI 自主操作推进，先停下控制器观察后再处理，不要卡在原地等待人工介入。
- 长期无推进、遇到未知页面或登录异常时保留对局，先看 `why RUN_ID`，核实原控制器已退出。

## 启动前选择一种情形

将 `rogue.json` 的主题、模式和次数换成用户指定目标。模式 0 为常规，6 和 7 为特殊玩法，难度单独核对。示例只跑一局。

```json
{"tasks":[{"type":"Roguelike","params":{"theme":"JieGarden","mode":0,"starts_count":1,"investment_enabled":false}}]}
```

| 当前现场 | 命令 |
| --- | --- |
| 已有探索或返回 `resume_required` | `daemon start rogue.json --resume`，沿用原主题和模式 |
| 已核实是新开局大厅 | `daemon start rogue.json` |
| 确认要冷启动 B 服并新开局 | `daemon start rogue.json --startup --client-type Bilibili` |
| 用户要生息演算 RA-1 | 用 `project.json` 的 `tasks_root` 定位 `reclamation-ra1.json`，执行 `daemon start FILE --times 1` |

托管使用 Windows 计划任务，保持登录。记录 `run_id`。已有对局禁止重新开局、放弃或加 `--startup`。理智药、临期药和源石均为零。特殊模式先确认所需技能、希望和奖励目标。Boss 覆盖默认关闭。

## 前台运行

不希望或无权使用 Windows 计划任务（`daemon start`）时，直接用受支持的前台命令 `maa-agent roguelike`，保持终端开启。已核实是新开局大厅且用户要新开时，用 `maa-agent roguelike rogue.json`。已有探索只用原任务文件、原主题和原模式续跑，沿用用户指定的停止条件。

```powershell
maa-agent roguelike rogue.json --resume
```

从首页（`home`）或终端（`terminal`）执行 `roguelike --resume` 时，先安全导航到原主题大厅。入口阶段禁止继续、新开和放弃。核实“继续探索”后才接手。只看到“开始探索”、其他主题占用或页面不明时停下，不会新开局。

前台运行期间可在另一个终端用 `runs --active` 找到任务号，再用 `poll RUN_ID` 查进度。不要同时启动托管任务。

## 战后停在结算或战利品页（默认 MAA 领取，失败后 AI 接管）

战利品、收藏品、零件、招募券选择页（`roguelike_rewards`）和单场战报（`roguelike_battle_report`）在 `--resume` 时**默认先交给原生 MAA 自动领取并续跑**（受 `resume_overlay` 保护，禁止放弃与新开局）。

仅当原生 MAA 仍未能处理并返回 `resume_boundary_unverified` 和 `next=inspect_then_resume`（或停在选分队/初始招募 `roguelike_setup`、奖励确认页、未知弹窗、模拟器桌面）时，**由 AI 全程自主判断并推进，不要停下等待玩家手动介入**：

1. 记录 `run_id`，查看 `observed_state`、`actionable_hint` 和 `entry_checks`。确认原控制器已退出，用 `observe --full` 或 `ui shot` 核对最新画面。单场战斗结算不代表整局探索已结束。
2. 若停在已核实的弹窗或单场战报，优先执行下方恢复命令（将 `JieGarden` 换成原主题）。若 MAA 仍无法自动推进，AI 对照最新截图按当前挂机目标自主决策，通过 `ui click` / `ui batch` 完成战利品领取、收藏品/零件/招募券选择、选分队或确认弹窗，每步操作后先观察确认画面变化。
3. 严守底线：禁止点击“放弃本次探索”、禁止新开覆盖已有对局、禁止消耗理智药或源石、禁止不看图盲点或原地反复空重试 `--resume`。
4. 确认回到探索地图（`roguelike_map`）或显示“继续探索”的原主题大厅（`roguelike_hall_active`），再按原任务和模式加 `--resume` 续跑。若游戏闪退回模拟器桌面（`android_desktop`），由 AI 自主重启游戏并确认账号与已有对局后再 `--resume`。

```powershell
maa-agent recover --goal resume --theme JieGarden
```

## 黑流树海（BlackFlow）原生 MAA 无法推进时

先查 `why RUN_ID`，确认原控制器已退出。AI 用 `observe --full` 或 `ui shot` 核对画面，每步操作后重新观察，保留当前探索。

- MaaCore 在**第 0 行（Row 0）**识别不到 `YOU ARE HERE` 时，可能退回大厅。确认原主题大厅显示“继续探索”后，AI 进入原局，核实仍在起点，按图选择可达节点前进一格。确认已到第 1 行，再用原任务加 `--resume` 续跑。
- **第 4 层行动力归零**后，若 MaaCore 在“追猎/灭身”页反复匹配 `NextLevel`，看门狗会拦截循环。AI 核对当前画面和可选操作，按原挂机目标自主决定下一步。确认页面已推进且可续跑后再 `--resume`，避免原地重试。

## 按用户要求停止

| 用户要求 | 命令和交接条件 |
| --- | --- |
| 立即停 | `daemon stop RUN_ID`，等待控制器退出，保留游戏对局 |
| 本局结束停 | `daemon stop RUN_ID --after-current`，等本局结算 |
| 当前战斗结束交还 | `daemon stop RUN_ID --after-battle`，还要确认 `battle_pause.verified` 为真 |

若 `battle_pause.requires_map_return=true`，报告“已停在编队，须先退回地图”。暂停期间只读。用户要求恢复且原控制器已退出时，使用 `recover --goal resume --theme THEME` 单独退回地图，或用原任务加 `--resume` 续跑。工具逐页核实，最多返回两次。核实失败时保留现场，禁止按固定坐标补点。

只收到停止请求回执时继续查状态。前台任务可用 `roguelike --run-id RUN_ID --stop-after-current` 或 `--stop-after-battle`。跨日恢复要先核实页面，终局用 `recover --goal settlement --from-run RUN_ID`。`settlement_committed` 确认回到大厅或首页，实际收录仍查 `collection_observation`。
