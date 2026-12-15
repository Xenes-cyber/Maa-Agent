---
name: maa-agent-roguelike
description: 通过 Maa-Agent 托管明日方舟原生常规、月度小队和深入调查肉鸽，跨 Agent 会话查询和停止，保留现有对局并在本局结算后结束。适用于集成战略长挂、特殊玩法与会话交接。
license: AGPL-3.0-only
---

# 托管、接续与交接

按同目录 `project.json` 的 `project_root` 和 `python_executable` 定位环境。下文 `maa-agent` 可替换为该解释器加 `-m maa_agent`。先查是否已有任务，避免重复启动。

```powershell
maa-agent daemon list --active
maa-agent daemon status RUN_ID --wait 30
```

- 列表按已保存状态筛选。对照 `process_alive`、`executor` 和 `progress`。有活跃控制器时只查进度或按用户要求停下。
- `settlements.completed_runs` 是已结算次数。通关要看到 `game_pass`。委托、领奖、访谈收录各查对应证据。
- 深入调查模式 7 默认连续通关 3 次仍未确认条目推进时，`deep_exploration.warning` 为 `deep_exploration_progress_unconfirmed`。向用户报告 `consecutive_passes` 并核对特殊条件，任务继续运行。启动时可加 `--deep-warn-after N` 调整次数。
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

## 按用户要求停止

| 用户要求 | 命令和交接条件 |
| --- | --- |
| 立即停 | `daemon stop RUN_ID`，等待控制器退出，保留游戏对局 |
| 本局结束停 | `daemon stop RUN_ID --after-current`，等本局结算 |
| 当前战斗结束交还 | `daemon stop RUN_ID --after-battle`，还要确认 `battle_pause.verified` 为真 |

若 `battle_pause.requires_map_return=true`，报告“已停在编队，须先退回地图”。暂停期间只读。用户要求恢复且原控制器已退出时，使用 `recover --goal resume --theme THEME` 单独退回地图，或用原任务加 `--resume` 续跑。工具逐页核实，最多返回两次。核实失败时保留现场，禁止按固定坐标补点。

只收到停止请求回执时继续查状态。前台任务可用 `roguelike --run-id RUN_ID --stop-after-current` 或 `--stop-after-battle`。跨日恢复要先核实页面，终局用 `recover --goal settlement --from-run RUN_ID`。`settlement_committed` 确认回到大厅或首页，实际收录仍查 `collection_observation`。
