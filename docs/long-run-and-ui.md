# 让长挂知道进度，让动态巡检复用连接

## 新会话先找到已有任务号

```powershell
python -m maa_agent runs --active
python -m maa_agent runs --active --alive-only
python -m maa_agent runs --kind fight --limit 10
python -m maa_agent daemon list --active
```

`runs --active` 按保存的执行状态和归档标记筛选，覆盖 `data/runs/` 和旧目录 `.runtime/runs/`。同步执行中的刷本、扫号和养成任务也能从这里取得 ID。

`runs --active` 和 `daemon list --active` 在分页前隐藏确认已退出或 PID 已复用的记录。`hidden_stale` 表示隐藏数量。进程信息缺失或权限不足时仍显示。加 `--include-stale` 查看遗留条目，或用 `runs --active --alive-only` 只看 PID 和创建时间均匹配的任务。查询不会改写历史。

只查活动任务时，会跳过已结束记录的请求和归档文件。若原控制器确认退出，`poll --wait` 和 `daemon status --wait` 立即返回 `stale=true`。控制器身份缺失时，`daemon status` 返回 `process_alive=null`，应先核实现场。`scheduler.state=unavailable` 表示计划任务查询失败，不能据此推断托管已结束。

普通进度查询用 `--wait`，只等托管进程退出用 `--wait-exit`。下面的命令最多等 240 秒，期间忽略商店、战斗、投资和结算事件。

```powershell
python -m maa_agent daemon status RUN_ID --wait-exit 240
```

`wait_reason=process_exited` 表示已核实该托管进程退出。`timeout` 表示查询时间用完，任务不会因此停止。`terminal_unverified` 表示任务已写入终态，但无法核实进程身份。接管前仍要确认当前控制权和画面。查询计划任务的耗时另计。 如果 `progress.status=progress_unavailable`，进度记录暂时不可读，请按 `executor`、`process_alive` 和已保存的结算证据分别判断。

若普通任务停在 `queued`、`starting` 或 `running`，且已确认执行进程退出，`cancel RUN_ID` 会将结果记为 `cancelled`。若执行进程在发出取消请求后、写回结果前退出，`poll` 也会显示 `cancelled`，磁盘记录保持原样。两种情况都要重新观察游戏画面；`game_stopped: false` 表示游戏可能仍在运行。

`poll`、`why`、`review-battle-frames` 和 `support-bundle` 支持 32 位任务号的唯一前缀，例如 `python -m maa_agent why a1b2c3`。前缀至少为 6 位小写十六进制字符。精确目录名优先；若前缀命中多个任务，请加长前缀或使用完整 ID。`cancel`、`runs archive`、`daemon stop` 和 `resume --parent` 请使用完整 ID。

确认属于历史遗留后，可显式归档：

```powershell
python -m maa_agent runs archive RUN_ID --reason "confirmed historical interruption"
```

归档仅新增 `archive.json`；原有 `executor`、请求、结果和日志保持原内容。默认历史列表标出 `archived`，`--active` 排除已归档记录；进程和游戏仍由当前控制者管理。记录年龄只提供时间信息，归档由操作者决定。

## 托管生息演算「重启锚点」RA-1

先完成 RA-1 教程并切到辅助建设模式。首次使用建议在 RA-1「开启建设」面板试跑一轮：

```powershell
python -m maa_agent reclamation tasks/reclamation-ra1.json --times 1
```

长挂用同一份任务文件，示例目标为 100 轮。将返回的任务号填入 `RUN_ID`：

```powershell
python -m maa_agent daemon start tasks/reclamation-ra1.json --times 100
python -m maa_agent daemon status RUN_ID
python -m maa_agent daemon stop RUN_ID
```

- 任务使用原生 `Reclamation`、`theme: RelaunchAnchor`、`mode: 16`。省略 `--times` 时循环至取消或超时，前台默认 86400 秒，后台默认 604800 秒；用 `--timeout` 指定总秒数。立即停止会保留游戏现场。肉鸽专用的 `--resume` 和边界暂停参数仅供肉鸽任务使用。
- 支持从首页、带“生息演算 / 重启锚点”卡片的终端、主题大厅及大地图进入。地图上优先定位 RA-1；镜头偏向 RA-2 且关卡编号缺失时，核对地图上下两组控件后选择实测地块。每次开启建设前核对右侧 RA-1 编号。未知页面保留现场，用 `poll RUN_ID` 查看 `entries` 中的截图和动作。
- `daemon status` 的 `settlements.completed_runs` 为任务累计完成轮数，`progress` 描述当前原生阶段。按“完成建设”的完成回调计轮；启动前遗留的 10/10 先收尾，单独记录。本任务结算中断后，恢复层完成收尾并确认回到地图时计入一轮。达到目标后原生流程直接停止。
- 常规阶段连续 90 秒、结算阶段连续 35 秒缺少新步骤时，先停止 Core，再识别当前页面。跨日同步沿用首页弹窗恢复；错误号 10000 需同时命中战斗记录同步失败和重试询问，单次恢复最多重试三次。每次恢复沿用剩余轮数和总时间，恢复次数沿用 `recovery_attempts`（默认 8）。

## 一条命令完成日常收菜

```powershell
python -m maa_agent daily
python -m maa_agent daily config/tasks/daily-no-fight.json --timeout 1800
```

默认优先读取项目的 `config/tasks/daily-no-fight.json`；该文件缺席时使用内置公招、基建、信用商店、奖励任务。自定义文件采用具体的原生结构，例如 `{"tasks":[{"type":"Award","params":{"award":true}}]}`。支持上述四类任务及布尔启用标记，动态条件和分支须先解析成具体计划。

默认基建采用模式 0 和明确设施列表，训练室由原控制者管理；信用商店的 `credit_fight` 固定关闭。默认 `shopping:true` 沿用现有收菜配置，会使用信用点购物；购物偏好可在计划中明确设置。该入口沿用零药零石约束。

结果包含首页前后的理智、货币与截图摘要、实际观察到的 `completed_taskchains` 和 `native_result_file`。执行中的任务可用 `runs --kind daily --active` 找到，再 `poll` 或取消。原生完成与首页归位结果分别保留；前端步骤失败时，先查已完成事实再选择后续操作。取消后保留当前游戏状态，后续首页输入交由操作者安排。

守护工作进程正常结束、异常、看门狗停机或结算停机后，自动注销自己的计划任务。任务结果和结束时间继续保留；清理失败会在 `scheduler_cleanup` 中给出原因。更新前遗留的已结束任务，可通过 `daemon stop RUN_ID` 清理对应注册。

`daemon status`、`daemon list` 和 `runs` 的退出码表示查询调用结果；历史任务的 `failed`、`cancelled`、`stalled` 继续保留在 `executor`。成功的 `daemon stop` 返回零，原任务终态仍单独报告。

### 保留自定义基建排班

只收菜、保留现有基建人员时使用：

```powershell
python -m maa_agent daily --skip-infrast
```

执行已经准备好的原生自定义排班时，明确指定班次：

```powershell
python -m maa_agent daily --infrast-file config/infrast/243.json --plan-index 1
```

`plan-index` 从零开始，0 为第一班、1 为第二班。该选项把启用的 Infrast 任务切为原生 `mode:10000`，保留其他收菜步骤、设施顺序、设备锁和零药零石约束。排班文件继续使用原生 `plans` / `rooms` 结构；文件内容保持原状，读取接受 UTF-8 BOM。

已有 `daily FILE` 也可直接提供 `mode:10000`、`filename` 和明确的 `plan_index`。训练室继续由其原控制者管理，`continue_training` 固定关闭。`--skip-infrast` 与自定义班次选项分别使用；仅提供 `--infrast-file` 时要求补齐索引。

结果的 `context.infrastructure` 记录选用的模式、文件和班次；实际完成情况读取 `completed_taskchains` 与原生结果。延迟送达的换班请求先核对已有完成记录，再决定是否执行该班次。

## 刷源石锭投资

确认可以新开投资局后，把以下内容保存为 `config/tasks/phantom-invest.json`，使用 `maa-agent daemon start config/tasks/phantom-invest.json` 托管。前台可用 `maa-agent roguelike --theme Phantom --mode 1 --times 3`。

```json
{"tasks":[{"type":"Roguelike","params":{"theme":"Phantom","mode":1,"starts_count":3,"investment_enabled":true,"investments_count":20,"stop_when_investment_full":true}}]}
```

模式 1 使用 MaaCore 投资路线，默认在首层投资后结束本局。这里只投资探索中的源石锭。`starts_count` 限制探索次数，`investments_count` 限制本任务累计存入量。默认开启投资和满额停止。若文件显式关闭投资，请先检查目标。需要额外刷分时可设置 `investment_with_more_score: true`。

在 MaaCore 6.23.3 下，黑流树海托管仅支持模式 0 和 1。傀影主题无法区分三层和五层的 Boss 图标，禁止配置 `stop_at_final_boss: true`。这些组合会在连接设备前被拒绝。

`poll` 和 `daemon status` 的 `investment.count` 是本次存入量，`total` 是任务累计存入量，`deposit` 是最近一次回调的余额，读不清时为 `null`。进入商店、探索结算和成功存入分别核对。设置了投资上限且进程异常中断时，先确认余额再决定剩余预算。已有对局只能按原目标 `--resume`，续局保护会阻止原生放弃，可能在投资后需要核对现场。

### 傀影分批与零进账保护

傀影模式 1 每个新 MaaCore 进程最多执行 10 局。任务号、总超时、剩余探索次数和剩余投资额度跨批保留。例如请求 23 局，会依次分成 10、10、3 局。存满、达到投资额度或收到停止请求会提前结束。其他主题沿用原生局数上限。

正常跑完每批后，控制器核对「凋零残响」文字页和计分页，按画面推进。只在当前画面上确认底部勾选按钮后提交，在 `roguelike_hall_fresh` 核对傀影大厅后才允许下一批。接管已有探索后正常结算，以及最后一批结束时也会尝试归位。`settlement_return` 保存归位结果。`settlement_not_verified` 表示未确认归位，请先查看现场。在批次交接期间收到本局停止或战后交接请求时，不再启动新局。战后交接应核对 `battle_pause.verified`。立即取消会保留现场。

模式 1 每局结算时按累计投资的增量记账。未收到有效存入证据的局也计入连续零进账次数。`investment_progress.last_run_invested` 是上局确认的增量，`consecutive_empty_runs` 是当前连续未确认存入的局数。达到 5 局时 `warning` 为 `investment_no_progress`。达到 10 局时任务以 `executor=stalled` 停下，`next=check_deposit` 提醒核对余额。新存入得到确认后会清除连续计数。两个阈值都是正整数，可以单独调整，例如以下命令在 4 局时提醒、8 局时停下。

```powershell
python -m maa_agent daemon start config/tasks/phantom-invest.json --times 23 --investment-warn-after 4 --investment-stop-after 8
```

首局或后续局开局中断时，控制器先核对本进程的完整回调。前面每局的投资记录和结算必须可核实，最后一次结算后的操作必须只涉及开局。原生进程退出后重新观察，只有同步弹窗仍在才处理。同步后重新核对大厅，已有探索使用零新开局的保护流程接续，已结算局数和已确认投资额从剩余预算扣除。

若开局中断后未看到同步弹窗或恢复失败，查看 `investment_entry_interrupted` 和当前画面。如果回调截断、当前局已进入商店或进账记录异常，带投资上限的任务会保留 `investment_budget_unverified`，继续前请先核实余额。

## 托管月度小队与深入调查

将现有原生任务文件交给同一个托管入口即可，例如领奖优先的萨米计划：

```json
{"tasks":[{"type":"Roguelike","params":{"theme":"Sami","mode":6,"starts_count":150,"investment_enabled":false,"monthly_squad_auto_iterate":true,"monthly_squad_check_comms":false}}]}
```

保存为自己的 `config/tasks/sami-monthly.json` 后运行：

```powershell
python -m maa_agent daemon start config/tasks/sami-monthly.json
python -m maa_agent daemon stop RUN_ID --after-current
```

已有探索使用同一份目标文件并加 `--resume`。`--mode 6` / `--mode 7` 可显式覆盖文件的模式，其余参数原样保留。游戏当前条目与编队继续保留；原生开局专用优化在新局初始化，接管已有条目时先核对目标角色与所选技能。

模式 6 由原生月度小队逻辑决定如何完成部署、技能或到达楼层等目标。只取委托奖励时保持 `monthly_squad_check_comms:false`；明确补齐访谈/通信时选择 `true`，已领奖且访谈待补的条目仍会继续探索。游戏预设的开局干员与职业组由该模式控制。

深入调查使用现有原生文件中的 `mode:7`、`deep_exploration_auto_iterate`、分队及干员参数：

```powershell
python -m maa_agent daemon start config/tasks/jiegarden-deep.json --mode 7 --deep-warn-after 3
python -m maa_agent daemon status RUN_ID --wait 30
```

默认连续 3 次结算仍未看到条目推进证据时，`deep_exploration.warning` 返回 `deep_exploration_progress_unconfirmed`，失败也计入尝试。加 `--deep-stop-after 3` 可在第三次未确认进展的结算处停下，和提醒阈值独立。累计型目标即使尚未领奖也可能有进度，请核对游戏内计数。

`last_failed_stage` 记录失败结算前最后收到的关卡名，`same_stage_failures` 统计连续出现次数。界园反复停在「破岁阵祀」时，可在下一次任务的 `params` 中设置 `stop_at_final_boss: true`。收到第五层 Boss 停止信号后，`goal_status` 为 `stopped_before_final_boss`，核对地图和队伍后再决定如何接管。萨卡兹入口显示「机械降门」或「自闭」时，先看 `actionable_hint`，再核实条目特殊条件。

仅模式 7 接受 `--deep-warn-after N`，可在 `roguelike` 或 `daemon start` 启动时传入正整数。默认值可通过 `agent.toml` 的 `deep_exploration_warn_after` 或环境变量 `MAA_AGENT_DEEP_EXPLORATION_WARN_AFTER` 设置。重新接管同一任务的恢复阶段沿用计数。

[上游条目选择逻辑](https://github.com/MaaAssistantArknights/MaaAssistantArknights/blob/v6.23.3/src/MaaCore/Task/Roguelike/RoguelikeIterateDeepExplorationPlugin.cpp)可能多次跳过同一批已领奖条目。单次选择跳过的数量超过此前最高值、单局失败或收到 `DeepExplorationCompleted` 时，连续通关计数清零。仅凭重复的 `DeepExplorationRewardMiss` 无法确认条目已经切换。

这些模式共同使用设备锁、独立计划任务、`runs` / `poll`、看门狗和已识别弹窗恢复。`mode` 与游戏难度分别保留。

模式 0 沿用原生 `RoguelikeSettlement` 回调。模式 1/6/7 保留去重后的 `GamePass` / `MissionFailedFlag2` 原生终局识别，`source:native_process_boundary`、`boundary.mode` 和 `boundary.game_pass` 说明来源。结算即停可停在终局首屏，领奖由后续归位流程或操作者确认。正常单场战斗结算继续留给原生处理。

`MonthlySquadCompleted` / `DeepExplorationCompleted` 单独保留为 `mode_completion`，对应 `goal_status:native_objectives_completed`，表示原生已核对全部条目。内部导航的 `RoguelikeControlTaskPlugin-Stop` 仍作为内部流程；单个终局、全部条目完成、委托领奖和访谈收录分别核对。

界园模式 6 自动迭代时，只有奖励任务完整匹配 6.23.3 已知定义，才会按[上游修复 #19567](https://github.com/MaaAssistantArknights/MaaAssistantArknights/pull/19567)缩小翻页点击范围。原生领奖判定保持不变，6.23.5 已修复的资源和不同定义不会被覆盖。`monthly_arrow_adjusted` 表示本次应用了兼容处理。若仍进入干员预览页，`monthly_operator_preview` 提示核实游览者列表。不能仅凭退出或一次预览推断全部完成。

## 新开局先确认现场，已有探索明确续接

`roguelike` 与 `daemon start` 在原生目标执行前观察当前画面。地图、战后奖励、战报或“继续探索”大厅会返回 `resume_required`，提示用同一模式与目标文件加 `--resume`；战中画面要求先由当前控制者完成战后交接。模式、难度与小队目标沿用用户参数。

从首页或终端启动时，先用独立的零新开局导航进入目标大厅。导航阶段的开始、继续、放弃和难度入口均保留识别条件并转为停止，再由画面确认新开局按钮。发现已有探索时保持现场。此导航阶段的内部模式 0 仅用于到达大厅，实际目标仍使用请求的模式 0/1/6/7。

接续探索时，地图工具栏（`roguelike_map`）、原主题大厅的“继续探索”（`roguelike_hall_active`）、战后奖励/招募页（`roguelike_rewards`）和单场战报（`roguelike_battle_report`）默认直接交由受 `resume_overlay` 保护的原生 MAA 自动领取并续跑（禁止放弃与新开局）。选择分队、初始招募和“开始讲述”属于 `roguelike_setup`。“已领取所有奖励”确认层归入 `roguelike_rewards`。若原生 MAA 未能自动处理而停下，结果返回 `observed_state` 与 `actionable_hint`，交由 Agent 观察画面后自主判断处理（不要求人工介入），核实回到地图后再用原任务加 `--resume`。

`--resume` 可直接接管已核实的「选择分队」「选择招募组合」和「初始招募」。页面顶部标题和肉鸽界面特征必须同时命中。只有“开始讲述”、模糊文字或其他招募页面时仍会保留现场。`squad_locked` 表示目标卡片下方有明确的解锁条件，`squad_not_found` 表示多次查找未果。核实可用分队后再用原主题和原模式续跑。 月度小队沿用原生固定编队。续接时若入口已经到达本局结算，`--stop-after-current` 会在确认结算后停止，即使目标局数尚未用完。

画面显示模拟器桌面时，`observed_state` 为 `android_desktop`，`status` 为 `game_not_in_foreground`。恢复和接续会停止并保留画面，不会点桌面图标。请将游戏切回前台，必要时重新启动，核对账号和现有探索后再接续。

### 将探索结算与收录确认一起收尾

当前已显示胜败结算时使用：

```powershell
python -m maa_agent recover --goal settlement --theme Sami
```

月度结算页的“查看数据回溯 + 终局标题”先通过右侧箭头进入收录页，再依据“通讯记录已收录”确认底部对勾。普通统计页使用实际资源定义的确认模板，兼容主题模板文件名与多种通关画面。等待回到新开局大厅或首页后才标记 `settlement_committed:true`；`collection_observation` 保留该次实际收录画面，`collection_record` 给出识别到的 collected/total，2/3 与 3/3 分开解读。

萨卡兹目标结算页使用底部对勾。首次确认后，如果同一目标结果连续显示 4 秒，最多再确认一次。从结局总览转到同一结局的目标页时，从目标页出现起计时。离开结算、画面不明或目标结果改变都会取消补点。片尾识别要看到横排的 `SKIP >>` 或居中的制作方署名。招募动画的单独 `SKIP` 和登录页角落的厂商标识不会触发结算。

跨日重登后，使用保存的终局上下文接回待收尾页面：

```powershell
python -m maa_agent recover --goal settlement --from-run RUN_ID
```

`--from-run` 读取该任务最后阶段的终局事实或已核对的战后终局画面，并绑定记录的主题。首页经过受保护导航抵达“继续探索”入口后，才打开这局已结束的探索完成确认。缺少终局上下文时，保留现有探索并要求核对。`recover --goal home` 同样可结合 `--from-run` 先收尾再回首页；受管跨日恢复会直接传递已观察到的结束状态。

已有探索已经到终局时，`--resume --times 1` 完成这一局的收尾即返回；接续多局时先提交收录确认，再启动后续目标。

### 换班前暂停当前战斗后的窗口

`--after-current` 等整局探索结算；`--after-battle` 等当前单场战斗结束：

```powershell
python -m maa_agent daemon stop RUN_ID --after-battle
python -m maa_agent roguelike --run-id RUN_ID --stop-after-battle
python -m maa_agent daemon status RUN_ID
```

返回 `stop_after_battle:armed` 表示请求已登记。原生 `RoguelikeCombatEnd` 到达后，主控制循环停止 Core，再用只读观察核对战报、掉落、地图、编队或终局页。`stopped_after_battle` 与 `battle_pause.verified` 分别说明停止来源和画面确认；确认控制器退出后再执行基建或其他任务。战报、掉落和地图页返回首页时仅使用已匹配的返回控件，继续保留当前探索；若已到整局终局页，先用 `recover --goal home --from-run RUN_ID` 完成收录确认再换班。画面待确认时返回干预提示，输入继续保持停止。

如果战后已进入下一战，先读 `battle_pause`。

| 观察结果 | 交接方式 |
| --- | --- |
| `verified=true` 且 `requires_map_return=true` | 已停在编队，须先退回地图。暂停核验不会点击任何控件。 |
| `verified=false` | 画面证据不足。保留现场，先请用户核对，避免将普通关卡的“快捷编队”误当成肉鸽。 |

需要返回地图时，确认原控制器已退出。以水月为例，`maa-agent recover --goal resume --theme Mizuki` 可以只退回地图。要直接续跑，可用原任务文件和原模式执行 `maa-agent daemon start FILE --resume` 或 `maa-agent roguelike FILE --resume`。每页须连续两帧确认肉鸽专有控件和左上返回键，最多返回两次。页面未按预期变化就停，核实地图后才能续跑。自动恢复、回首页和终局收尾都不会代替用户执行这段返回操作。

新任务也可带 `--stop-after-battle`。单场战后暂停与整局暂停选项分别使用；新登记的边界替换尚未触发的旧请求。直接 `execute_core` 调用继续保留原生能力，受管暂停请求通过正式 `roguelike` / `daemon` 入口使用。

启动和交接的只读观察复用有限时 SDK 子进程，继续保持免输入服务、免额外设备锁。聊天宿主的定时消息投递仍由宿主负责；换班命令通过上述交接方式接管设备。

## 假活时停止控制，保留当前探索

受管肉鸽默认跟踪原生推进事件，而非日志文件时间。`StageGuidance` 连续命中同一任务、目标框和模板，或黑流 `NextLevel` 连续识别同一楼层文字与区域，达到默认 **30 次且持续 90 秒**、期间缺少实际推进时，执行器返回 `stalled` / `no_progress`，停止原生输入并保留截图、回调和当前对局。

计数以该连续区间开始时的 `exec_times` 为起点，兼容跨局累加的原生计数。正常进入 `StageGuidanceEnter`、关卡信息或事件推进会重建区间；截图耗时等心跳事件仅更新“收到事件”时间。状态查询会计算报告本身的年龄；运行中的进度报告超过十秒时标记 progress_report_stale，提示检查原生工作进程。

```powershell
python -m maa_agent daemon status RUN_ID
python -m maa_agent why RUN_ID --since 2026-12-05T03:55:00+08:00 --until 2026-12-05T04:05:00+08:00
```

`status` 分别给出 `process_alive`、`executor` 与 `progress`，包含最后推进距今时间、连续目标、次数和匹配分数。灰显循环停止后，由操作者检查当前节点，再选择已有保局恢复入口。

`repeated_seconds` 仅统计当前连续目标区间。`repeated_step: null` 时为零。`settlements.completed_runs` 在模式 0 汇总各阶段的原生结算回调，在模式 1/6/7 汇总去重后的原生终局识别；续接已结束探索时，提交完成的现场结算还会标记 `source:observed_final_page` 并计入本次预算，保留原始画面。`last_settlement` 给出最近一次事实及其来源。统计范围为该任务，游戏胜负读取原生详情的 `game_pass` 或模式边界的 `boundary.game_pass`。

恢复阶段通过 `active_phase_dir` 和各阶段的 `directory` 区分。原生回调先保留内存结算事实，再由主循环最多每两秒发布实时计数，结束时补齐；写盘占用时重试该诊断发布，原生回调继续工作。持续写入错误记入 `settlement_progress_error`，最终结算事实仍保留在执行结果中。

每个原生阶段启动前重新发布顶层 `executor: running`，使恢复后的后续探索继续出现在活动列表中。原生选主题 `SelectTheme` 达限，或页面明确显示其他主题进行中时，返回 `theme_entry_blocked` 和退出码 3；操作者确认已有探索后再决定恢复或完成当前主题。其他原生正常停止条件沿用原有含义。

可在项目 `agent.toml` 调整：

```toml
watchdog_repeats = 30
watchdog_seconds = 90
recovery_attempts = 8
deep_exploration_warn_after = 3
```

看门狗阈值设为零可显式关闭。已有托管进程保留加载时的代码和配置；新启动的受管任务采用这些设置。

## 跨日弹窗按明确页面恢复

原生控制器退出后，包装层检查“数据已更新，即将进行同步”及公告页。确认消息与已知布局后清理同步确认、活动公告和随后的奖励层，再以零新开局的恢复资源接回当前探索。默认最多处理八次恢复事件。每次内置恢复最多 90 秒，任务剩余时间更短时以剩余时间为准。未知页面、战中上下文或控件待确认时保留现场并报告。

“今日配给”遮住签到页时优先处理配给层。配给消失后重新露出签到页，可以再关闭一次。若首次关闭后同一月份的已签到页连续显示 4 秒，`recover` 也可补点一次。每次恢复最多关闭两次签到页。签到和萨卡兹结算的补点都计入 6 次操作上限，并沿用原超时和取消条件。

原控制器停止后可手动恢复。三个目标均接受 `--timeout`，默认 40 秒。跨日加载较慢时，可给回首页流程 90 秒：

```powershell
python -m maa_agent recover --goal resume
python -m maa_agent recover --goal home --timeout 90
```

`resume` 保留当前探索，处理已确认的弹窗和战后页面。显式执行恢复时还可从[已核实的肉鸽编队页](#换班前暂停当前战斗后的窗口)逐页返回地图。`home` 可从确认完成的肉鸽结算页收尾，再回首页。新任务的 `--startup` 先做此类页面核对；游戏仍运行而当前页面待确认时要求检查或使用 `--resume`，游戏进程尚未启动时继续交给原生启动链。

放弃守卫仅覆盖动作与停止后继，原生模板、OCR、ROI 等识别条件继续生效。无关过渡帧会继续等待原生匹配，已确认的“今日配给”按上游识别区域和关闭位置处理。

`resume` 识别单局战后的“成功通过 + 目标生命值 + 指挥等级”组合，以已验证空白点继续一次，再将奖励页面交回原生控制器。`home` 收尾最终探索时，识别特勤经验上限页并使用左上背景关闭，训练入口继续由操作者决定；单局战斗结果页则明确要求使用保局恢复。

萨米与萨卡兹教学轮播使用左上“× 关闭”及对应主题正文组合识别；“队员访谈录已更新”“遐想交织录已更新”使用居中完整标题与已验证的下方关闭位置。访谈二级子页同时核对 FILE、PART、已收录与收录数量，再通过已验证的左上返回控件退回一级页。

遇到月签到页时，先核对月份签到标题、“月卡配给”和“已签到”，再关闭右上角控件。清理同步、月签到或公告后，连续观察两秒首页稳定区间；期间出现新公告则继续清理并重建区间。账号选择、异地登录、消费授权交由操作者明确处理。跨日恢复沿用零药零石约束。

## 黑流续局保留主题楼层识别顺序

从已有地图接管黑流时，提供自己的既有任务文件：

```powershell
.\.venv\Scripts\python.exe -m maa_agent roguelike config/tasks/roguelike-blackflow-clear.json --resume --times 1 --stop-after-current --timeout 3000
```

续局覆盖层读取实际资源中的主题 `Begin.next`，保留黑流 `MapPrepare-FloorEnterZoom → NextLevel → Stages#next` 顺序和原生任务表达式。界园沿用通用主题继承顺序。新开局、难度选择与放弃入口从续局候选中移除，放弃守卫继续沿用原生识别条件。

黑流战利品页可能保留顶部楼层名。若原生反复识别 `NextLevel` 而缺少领取、寻路等推进，看门狗按现有 30 次且 90 秒预算停止输入；结果保存楼层文字、识别区域和连续次数，供操作者检查奖励页面。正常领取或切换楼层会重建计时区间。奖励选择、招募和直接离开由当前目标决定。

实践者的“探索笔记已更新”弹窗在原生退出后由恢复层处理：核对居中完整标题与黑流主题，点击下方已验证的单一对勾，然后等待弹窗离开，再接回原生续局。恢复层和原生执行器串行持有同一控制权。手动恢复该弹窗时显式使用 `recover --goal resume --theme BlackFlow`。

单次完整五层示例采用 3000 秒（50 分钟）。`roguelike` 默认预算为 86400 秒（24 小时），`daemon start` 默认预算为 604800 秒（7 天）；`--timeout` 设置整项任务的总时长。

### 特殊玩法开局先核对委托目标

实践者、游览者属于游戏玩法，与 Core 的 `mode: 0` 分开记录。开局进入第一层后，核对委托要求的角色和技能，再检查当前编队实际选中的技能；例如杏仁“强力牵引”对应二技能。保留用户选择的难度和玩法。

希望归零时先核对招募卡片费用，“进阶”仍可能需要希望。目标允许精简阵容时，可由操作者选择放弃当前招募券。页面过渡依据下一页可见控件再推进，“由此进入”动画期间继续观察；固定 4.5 秒等待仅作为采样间隔。

需要演化算子时选择产出该资源的常规行动。实践者目标完成度和常规资源收益分别核对。知识树加点先处理可见节点，再切总览并逐页检查外围分支；投入范围由用户指定。

## 日志入口按任务号定位并兼容轮转

`daemon status` 的 `logs` 指向当前阶段的原生日志、回调和输出；例如 `data/runs/RUN_ID/roguelike/debug/asst.log`。直接启动的旧 `maa.exe` 仍使用其原有数据目录。

`why` 同时读取当前和轮转日志，先按完整日期定位所需时间段，再应用保留额度。`window_indexed` 表示已定位时间窗，`tail_only` / `truncated` 表示覆盖范围。输入使用 ISO 时间与时区，避免依赖固定行号或文件大小。

原生内存保留有限诊断窗口，关键完成事实独立保留；原始回调继续写入受容量约束的日志。失败截图由独立只读连接响应错误日志，剧情 OCR 回调期间也可留图。截图连接尚在初始化时会明确返回待完成记录。

活动中的 `events.jsonl` 支持共享读取。实时读取可遇到尚在写入的末行；读取端继续等待换行后再解析。轮转和容量清理继续保留活动日志。

瞬时留图先保留现场，再按最终结果分类：成功任务使用 `diagnostic_evidence`，执行或游戏目标失败时使用主要 `evidence`。已有 `failure.png` 路径继续兼容，文件名本身仅标识捕获来源；通过结果字段判断任务结论。`poll` 同样处理旧记录和异步完成的留图。

`why` 同时识别 `.log.1`、`.jsonl.2` 等数字后缀。`stalled` 为已结束的执行状态，其日志继续参与容量清理。观察资产初始化采用独立文件锁；同尺寸、同修改时间的模型和模板复用已有副本，原生模板索引按资源目录与版本文件的修改时间刷新。手工添加模板后可在控制器收尾后移除 `.runtime/vision/template-index.json`，下次初始化会重建索引。

框架目录先于资源对象初始化。冷启动的资产锁等待预算为 120 秒，资产通过临时文件替换发布，肉鸽结算模板按主题分别保留；损坏的派生模板索引会自动重建。账号写锁继续采用十秒预算。

## 结算或失败后，只读等待目标页面

离开结算页或失败页后，可能有 5～6 秒黑屏，画面状态为 `unknown`。导航或点击前，先等关卡页或地图页出现：

```powershell
maa-agent ui wait-state stage_ready navigable_page --timeout 15
```

`wait-state` 是独立命令，复用一个只读连接，免设备锁、零输入。指定一个或多个状态，命中任意一个即返回 `matched=true`、`state` 和 `observation`。默认总预算 15 秒，每次识别后等待 0.5 秒再取帧；用 `--interval` 调整间隔。加 `--save-last` 只保存命中帧，UID 经遮罩处理，路径见 `observation.screenshot`。

超时返回退出码 1、`matched=false` 和 `error_code=timeout`。`last_state` 是最后读到的状态，`seen_states` 按首次出现顺序列出各状态；`attempts` 和 `elapsed_seconds` 分别记录识别次数与耗时。先用 `observe --no-save` 核对现场，再决定下一步。`ui batch` 步骤里的 `wait` 仅表示固定延时。

普通 `ui batch` 支持独立等待步骤。`[{"action":"sleep","seconds":1.5},{"action":"shot"}]` 会等待 1.5 秒再截图。可用 `wait` 或单元素 `values` 代替 `seconds`，只能选一种。等待期间检查取消标记。等待本身不输入、不识图，末步加 `--save-last` 会在等待结束后截图。`--fast-clicks` 仍只接受同页点击。

仅有 `sleep` 且不要求留图的批次无需设备配置。只有截图和等待时使用只读连接，免设备控制锁。普通批量支持单个 `expect_state` 或非空状态列表，实际页面必须命中其中之一。格式错误会在批次开始前拒绝。

## 动态 UI 使用 JSONL 会话

`expect_state` 可传单个状态或多个允许状态，如 `{"action":"observe","detail":"state","expect_state":["home","navigable_page"]}`。`unknown` 表示页面尚未识别。单独要求 `"unknown"` 而页面已识别时，常规会话返回 `skipped: true`、`reason: "state_mismatch"` 和实际观察，跳过该次输入。`--stop-on-error` 仍严格检查。只想读当前状态时省略 `expect_state`。

单次 `ui click` 每次都要启动 SDK 和连接设备。固定多步操作选 `ui batch FILE --compact`。需要边看边决定下一步时选 `ui session --stop-on-error`，复用同一连接，首个请求出错就结束会话。每个输入仍需核对当前页面。只想看一眼可用 `observe` 或[只读 MCP](./agent-integration.md#可选的只读-mcp)。

```powershell
.\.venv\Scripts\python.exe -u -m maa_agent ui session --stop-on-error
```

首行返回会话任务号。随后每行输入一个 JSON 对象，每个请求返回一行 JSON；客户端可以读取结果后自行分支，始终复用同一个 Vision 和设备锁。例如：

```jsonl
{"request_id":"view","action":"observe","full":true}
{"request_id":"find","action":"targets","text":"解锁","roi":[700,250,500,400]}
{"request_id":"open","action":"clickword","text":"解锁","roi":[700,250,500,400],"index":0,"before":[{"text":"解锁","roi":[700,250,500,400]}],"wait":0.4}
{"request_id":"done","action":"close"}
```

坐标点击使用 `{"action":"click","values":[640,360],"expect_state":"navigable_page"}`，坐标放在 `values` 数组内。输入动作提供 `before`、`expect_state` 或 `when` 视觉条件。`when` 条件为假时返回 `skipped`；格式错误单独报告。错误响应携带最近观察。未加 `--stop-on-error` 时，客户端可在原会话里重新观察再决定动作。`close` 或标准输入结束时释放设备锁。

一次预先输入多行操作时，使用 `ui session --stop-on-error`，首个请求失败后即关闭会话并释放设备锁，后续行保持未执行。交互客户端沿用默认的逐行错误恢复。单个请求也可显式设置 `"stop_on_error":true`。失败响应的 `assertion.candidates` 提供同一帧相关文字的 `text`、`box` 和 `score`，包括目标 ROI 外的候选，便于直接调整区域。 会话级 `--stop-on-error` 生效后，单条请求不能用 `false` 关闭它。

文字断言默认保持 `exact`。控件标签可显式选用 `"match":"label"`，容纳尾部问号、叹号、冒号和句号；例如 `执行更改?` 匹配 `执行更改`。同行相邻框继续支持 `产` + `品` 拼接为 `产品`；低置信度片段由调用者明确选择 `min_score`。ROI 文字查询及点击也支持该匹配模式：

```json
{"action":"clickword","text":"执行更改","match":"label","roi":[700,400,500,250],"before":[{"text":"执行更改","match":"label","roi":[700,400,500,250]}],"stop_on_error":true}
```

文字目标优先用于蓝色解锁按钮。颜色识别明确提供页签或按钮栏 ROI，结合连通面积和形状，避开干员立绘：

```jsonl
{"action":"targets","color":"orange","roi":[1060,80,200,350],"shape":"diamond","min_area":6,"max_area":180}
{"action":"targets","color":"blue","roi":[700,250,500,400],"shape":"rectangle","min_area":600,"max_area":12000}
```

纯颜色查询默认只截取像素，省去文字和模板识别。请求可显式设置 `"detail":"pixels"`；此时页面状态为 `unknown`，条件使用当前像素事实。需要角色身份或标签条件时使用默认 `state` 或 `"full":true`。

需要步骤截图留档的固定流程使用 `ui batch FILE --compact`；同页连续坐标组可选择 `--fast-clicks`。普通批量步骤可添加 `when` 和 `wait`：

```json
[{"action":"clickword","text":"解锁","when":{"text":"解锁","roi":[700,250,500,400]},"wait":0.4}]
```

单步入口支持 `ui click X Y --wait SECONDS --timeout 60`。单步 shot/click/swipe/clickword 使用父进程持锁的 SDK 子进程，总预算默认 60 秒；SDK 已返回结果而析构滞留时，父进程给五秒收尾时间，再结束该次工作进程。只读 shot 保持免设备锁。ADB 服务、模拟器和其他控制器继续运行。

返回的 `phase` 与 `input_status` 区分初始化、输入和观察：`not_sent` 表示尚未提交输入，`uncertain` 表示输入结果待核对，`completed` 表示输入作业已完成。出现超时后先用只读 observe 查看当前画面，再决定下一步。批量和 JSONL 会话继续复用原有单连接生命周期。旧 `--full` 和 `--compact` 输出含义保留。

## 数值与身份识别保留完整证据

首页三位数采用较宽区域与原始数字框交叉确认，必要时依据前景笔画扩大区域。窄区 `98` 与完整区 `198` 分开保留；冲突仍返回待确认值，合法超容量读数继续可用。龙门币全图漏检或与图标粘连时也会局部复读，普通和高对比读数一致可作为补充证据。

两位数全图读数与窄区冲突时也启用完整区域复核，例如 `82` 与切边后的 `32`。完整区普通与高对比两次读数分别记录 `read_pass`；两次一致可恢复窄区遗漏的前导数字，例如 `74` → `174`。真实冲突与合法超容量值继续按原含义报告。

窄区同时出现 `0` 与 `90` 时也触发宽区复核。合成玉数字区采用 `[876,38,102,50]`，右缘止于加号圆钮之前，上缘避开日期；越界粘连框保留在 `excluded_readings` 并触发同帧区域复读。完整数字区域内的合法尾零继续保留，真实读数冲突仍作为待确认值。

同帧普通与高对比区域读数一致时，完全落在完整数字框内的较短全图残片按同一数字的切字处理；空间独立数字和完整数值冲突继续保留。例如完整 `94` 内的残片 `4` 采用区域复核值，独立的 `84` 仍要求进一步核对。

身份断言保持完整中文或英文，支持同 ROI 同行拼接与 `any_of`。已同步目录中的唯一完整英文名可关联其完整中文名；截断的 `hamare` 保持待核对，使用真实姓名 `Shamare`、`巫恋` 或明确的候选组。

## Boss 覆盖作为单独候选

```powershell
python -m maa_agent boss-override prepare data/plans/current-boss-roster.json --output data/boss-candidates/current
```

输入来自当前探索的截图或原生观察，包含 `scope: current_exploration`、`stage: 破岁阵祀`、观察时间、`evidence` 文件路径，以及 `operators` 中每位的完整姓名、当前精英阶段、所选技能；多职业角色同时提供当前 ID 或职业。使用当前局事实，区分账号账面练度。

生成器筛选精二且静态射程覆盖中央 Boss 格的输出，允许合适的普通输出进入 `[4,3]` 核心位；`[11,6]` 仅作为具有覆盖依据的次输出位，并提前其脚本优先级。前排脚本优先位按本局精英筛选。特殊全图机制由操作者在当前事实中明确标注 `global_range: true`；静态表用于核对范围，生存与机制仍由单独实机尝试确认。

输出目录包含候选作业、配套分组和 `report.json`，默认 `enabled: false`。原有安装资源保留；普通守护任务继续使用官方策略。单独尝试时明确指定：

```powershell
python -m maa_agent roguelike docs/examples/roguelike-jiegarden.json --resume --times 1 --boss-override data/boss-candidates/current --experimental-boss
```

仅对当前探索单次加载，结果另存结算缓存帧与结算事实供本次试验复盘。原生后备部署继续存在，候选调整的是脚本优先位。完成实机核对后再决定后续使用，代码合并本身保持默认策略。

## 终端与桌面控制器

设备冲突继续强锁保护，错误 JSON 的 `device_owners` 给出外部进程 PID 与路径；空闲与退出由操作者确认，工具保留外部进程。`doctor` 将 Git 作为可选环境信息，显示既有路径与 PATH 状态，游戏控制依赖保持原范围。

PowerShell 复杂 Python 示例使用脚本文件或 here-string，并明确 UTF-8：

```powershell
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
@'
import json
print(json.dumps({"mode": "observing"}))
'@ | .\.venv\Scripts\python.exe -
```
