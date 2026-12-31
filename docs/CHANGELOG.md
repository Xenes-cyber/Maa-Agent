# 变更记录

## v0.5.4

### 傀影投资与结算

- 傀影投资模式每批最多新开 10 局。换批时重启 MaaCore 子进程，沿用原任务号、剩余局数、投资额度和总超时。其他主题的批次大小不变。
- 所有主题的投资模式按结算统计实际确认的存入增量。默认连续 5 局未确认进账时提醒，连续 10 局时暂停。可用 `--investment-warn-after N` 和 `--investment-stop-after N` 分别调整。
- 识别「凋零残响」文字页、计分动画和得分汇总页。每个阶段只按当前画面推进，确认底部勾选按钮后才提交。正常完成的最后一批和接续局也会核实已回到傀影空闲大厅。
- 批次交接时收到本局或战后停止请求会阻止下一批启动。战后交接仍需只读核验。最后一局的战斗失败不会掩盖需要核实的执行错误。

### 日切恢复与任务查询

- 首局或后续局的开局遇到日切同步时，先核对完整回调、已完成的结算和投资记录，再复查同步弹窗。回到已有探索时用零新开局的续跑流程。若投资额度无法核实，仍会暂停。
- 新增 `daemon status RUN_ID --wait-exit 240`。普通事件和进度更新不会提前结束退出等待，`--wait` 仍用于等待一次状态变化。进度文件损坏或日志轮转时，查询仍保留可用的进程状态和任务结果。
- 新增 `python -m maa_agent --version` 和 `maa-agent -V`，无需设备配置。

## v0.5.3

### 投资、续局与特殊模式

- `roguelike` 和 `daemon start` 支持原生投资模式 `--mode 1`。`poll` 和 `daemon status` 返回单次投入、任务累计投入和最近余额。恢复时只传递剩余投资额度。异常读数会暂停任务，保留最后可信的进度。
- `--resume` 可从已核实的选择分队、选择招募组合和初始招募页接管。接管已到结算页的探索时，`--stop-after-current` 生效后不会再开下一局。检测到目标分队的解锁条件时，保留当前探索并报告 `squad_locked`。
- 界园月度小队只对匹配已知资源的游览者列表缩小翻页点击范围。深入调查报告连续失败关卡，新增 `--deep-stop-after N`，可在连续 N 局未确认条目推进后暂停。默认仍只提醒。萨卡兹特殊条目会提示核对目标计数。

### 首页与账号记录

- 支持从博士名下方定位 UID，保留旧布局和自定义区域。两帧之间或同步前后位置冲突时停止写入。首页截图与文字记录覆盖两处 UID 区域。
- 顶栏货币识别排除过小的数字碎片和异常置信度。可信读数冲突时返回未知。旧首页读数只能补充同一取整区间内的仓库数量。

### 任务查询与界面操作

- `runs --active` 和 `daemon list --active` 在分页前隐藏已确认退出的任务。用 `--include-stale` 查遗留记录。进程身份未知时仍显示，查询不修改历史。
- `poll --wait` 和 `daemon status --wait` 在确认进程退出时立即返回。肉鸽结算、投资或深入调查进度变化也会唤醒等待。`poll` 保留原始 `settlements` 数组，增加 `settlement_summary` 汇总当前阶段和历史结算。
- `ui batch` 支持可取消的 `sleep` 步骤。`ui session` 支持多个允许状态。预期 `unknown` 但画面已识别时，普通会话跳过该次输入，严格会话仍会停止。

## v0.5.1

### 临期理智药与避坑名单

- 默认不喝药，源石用量始终为 0。即使同时显示药剂和源石标签，只要弹窗正文（1280×720 画面中 `y >= 160`）出现「源石」或「至纯」，就会停止确认。获准用药时，须核实最左默认槽位的完整期限，小时数须小于 24，分钟数须小于 60。右侧药剂的期限不能代替首瓶，找不到唯一确认按钮时不会按固定坐标点击。
- 未指定 `--allow-avoid` 时，连推预检和执行都会核对指定助战、固定干员和每组候选。整组都在避坑名单内时停止，仍有可用人选时先从执行副本的 `groups` 中移除避坑干员，再选择助战和编队。原作业文件保持不变。

### 战斗进度与失败诊断

- `--stall-timeout` 能跟踪启动后才创建、被截断或轮转的 `asst.log`，并拼接跨 512 KiB 读取边界的日志行。实际推进剧情时刷新计时，空轮询不会延长等待。
- 实时监控和复盘按日志中的 `rect` 区分顶部居中的击杀数与右上角的编队人数，敌人总数为 12 或 13 时也能计数。录帧识别可从带文字的读数中提取完整数字对，排除截断数字和击杀数超过总数的结果。
- `advance-stage` 和 `navigate` 从本次任务开始时筛选失败证据。演习失败或未满三星时，即使没有录帧，单关和连推的 `practice_diagnosis` 也会保留 `practice_result` 和 `recent_actions`。

### 退战、跨章导航与重登恢复

- 演习和沙盘推演没有理智返还说明时，仍可凭明确的放弃问句和右下方唯一的放弃按钮确认退战。返回地图后可核对 `PR-D-1`、`UR-EX-8` 等多段关卡号。
- 主线导航可切换「觉醒」「幻灭」「残阳」「尘世」，也兼容「裂变」标签。优先匹配完整章节编号，仅在明确的章节选择界面采用唯一匹配的裸数字。结算期间重登回到首页后，推图流程可重新进入目标章节或按原路线返回活动。

### 观察记录、后台任务与输入权限

- 任务留存会创建证据目录、校验文件名并拒绝写入符号链接。首页 UID 在观察记录、OCR 和截图中都会遮盖，图片已在目标路径时也会检查。账号同步、日常、刷本、保全派驻、演习和升级统一精简记录，`poll --full` 可恢复分离保存的 OCR 字段。
- 单次、批量和会话输入统一拦截模拟器桌面、理智恢复和代理保存弹窗上的直接操作。只读观察不会自动处理打断。重新运行 `policy export` 可获取允许 `ui wait-state` 的模板，其中已移除无效的 `ui tap` 规则。顶层 `tap` 和 `ui click` 仍需确认。
- 后台托管继承玩家策略、游戏数据路径、客户端和输出设置。`support-bundle` 可识别保全派驻和受控点按、滑动任务。

## v0.5.0

### 战斗排障自动化：对齐时间线与 MaaCore 静默坑标记

- `why`、`review-battle-frames` 和战斗失败摘要新增自动合并的对齐时间线（落盘 `timeline.json` 并附带 `aligned_timeline`），将 `asst.log` 动作事件、击杀读数与录帧 HUD（`kills`、`life_points`）统一到同一时间轴，直接给出首次掉血帧序号、时刻、击杀进度以及掉血前 10 秒内执行的动作列表。
- 自动扫描并高亮四类 MaaCore 静默坑：`oper_role_analyze_unknown_role`（如 PRTS 故障斜线遮挡最右侧 2 张牌）、`swipe_out_of_bounds`（顶排 `Up` 等方向拖拽终点越界导致静默取消部署）、`action_stalled`（单步 `Deploy`/`UseSkill` 长时间卡停）和 `kills_wait_blocks_auto_skill`（`SkillDaemon` 前等待击杀阈值阻塞已部署干员的 `skill_usage: 1` 自动技能）。

### 作业静态体检与账号练度/避坑匹配

- `copilot lint` 新增五项静态排雷：顶排朝上滑屏越界风险（`top_row_up_swipe_risk`）、`SkillDaemon` 前 `kills` 等待阻塞自动技能（`kills_wait_blocks_auto_skill`）、动作缺少目标（`missing_action_target`）、进入 `SkillDaemon` 前超长延迟/冷却阻塞（`pre_daemon_long_delay`）以及 11–12 人满编最右侧牌槽遮挡风险（`rightmost_card_prts_lock_risk`）。
- `copilot match` 新增 `--avoid 遥,望,W`（自动合并全局 `policy` 避坑名单）、`--allow-borrow` 与 `--pin-groups`：结合账号真实精英/等级/专精/模组练度打分排序，输出 `recommended_borrow`（需借哪 1 人）、`low_training_warnings`（低于高压图阈值的自有干员）与 `group_expansions`（推荐的 `groups` 展开方案，加 `--pin-groups` 直接展开写死至 `opers`）。

### 无进展看门狗与一键中断退战

- `run-copilot`、`advance-stage` 和 `advance-chain` 新增 `--stall-timeout SECONDS`：当 `kills` 与 `CopilotAction` 连续指定秒数无任何推进时，自动截留现场失败帧并以 `executor: "stalled"` 退出，无需苦等总超时。
- `cancel RUN_ID` 新增 `--exit-battle [--expected-stage CODE]`：一步完成等待执行器停止、放弃当前战斗退回地图及可选重开目标关卡。

### 跨章节原生导航、断线/热更自动恢复与受控 tap/swipe

- `navigate` 支持位置参数或 `--stage CODE` 及 `--difficulty standard|adverse`：主线与绝境关卡可自动从首页/终端进入「主题曲」跳转目标章节，自动切换 EP 9–14 章节地图「磨难险地/标准环境」与 EP 15–17 抽屉「险地作战/标准作战」（兼容 `开始作战` 按钮）。
- 非战斗阶段（选关、导航、结算返回）内置自动恢复中间件，遇到 `登录认证已失效`、标题页 `START`、`数据已更新`、签到及公告弹窗时自动安全恢复。
- 新增受护栏约束的顶层 `tap X Y`、`swipe X1 Y1 X2 Y2 [MS]`，支持 `--expect-state`，并硬拦截模拟器桌面、理智恢复弹窗与代理保存弹窗上的裸坐标点击。

### 演习转实战诊断与临期理智药护栏

- `advance-stage` / `advance-chain` 在 `--practice-first` 演习未满三星时立即停止进入实战，并在顶层附带 `practice_diagnosis`（首次掉血帧、静默坑列表与 `timeline.json` 路径）。
- 新增 `--potion-max-expiry-days N`：源石永久硬锁为 `0`，默认不喝药；显式授权且未超出 `policy` 上限时，仅在 OCR 核实处于「使用药剂恢复」页且首瓶药剂剩余 `<= N` 天（或小时/分钟级临期）时饮用。

### 玩家级 `policy` 硬约束与默认日志瘦身

- `policy` 命令扩展 `show`、`set`、`check`（保留 `export`），支持通过 `config/policy.toml` 固化 `allow_originite_prime = false`（硬锁不可开启）、`auto_deploy_save = "deny"`（结算弹出代理覆盖提示时自动点 `×` 取消并拦截 `--save-auto-deploy`）、`max_potion_expiry_days`、`avoid_operators` 与高理智养成提醒（`sanity_reminder_threshold`）。
- `result.json`、`before.json` 与 `after.json` 默认仅写入精简结构化字段，原始 OCR `words`、`matches` 与 `recognized_text` 自动拆分至同目录 `ocr_raw.json`（`poll RUN_ID --full` 可按需拼回）。

## v0.4.7

### 助战替换自有低练干员与第 13 号助战位计数

- `run-copilot`、`advance-stage` 和 `advance-chain` 启用 `--borrow-missing` 时，自动在执行副本中为非召唤物补齐二、三技能解锁所需的精英阶段门槛（`skill: 2 -> elite: 1`、`skill: 3 -> elite: 2`，不改动原作业文件，同时保留一技能精一干员），避免账号内尚未解锁对应技能的低练干员抢占编队而不借助战。
- 新增 `--borrow-operator NAME`（以及可选 `--account KEY`，在清单与命令行均可用）：显式指定需强制借入助战的干员（切换 `support_unit_usage: 2`、`support_unit_name: NAME` 并将该干员要求抬高至高于自有练度），或在传入 `--account` 时自动识别唯一欠练的自有干员改走助战。
- 编队页新增第 13 号助战卡槽识别（`support_occupied`）：输出 `formation_own_count` 与 `formation_support_occupied`，`formation_count` 计入自备与助战总人数（如 7 自备 + 1 助战报告 `formation_count: 8`，并与顶栏 `7/12` 兼容），非借人编队复用在检测到残留助战时自动重建。

### EP 15/16/17 沙盘推演原生支持

- `advance-stage`、`advance-chain` 和 `run-copilot` 新增 `--sandbox`、`--sandbox-lv1 auto|left|right`、`--sandbox-lv2 auto|left|right` 和 `--[no-]sandbox-skip-scored`。
- 原生支持切入险地作战与沙盘推演、点开 `(1225, 200)` 假设选择页读取 `sandbox_assumptions` 与 LV.1/LV.2 `已得分` 状态（均已得分时默认以 `sandbox.status: "already_scored"` 直接跳过）、自动优先避开封禁部署位词条、执行副本剥离 `difficulty` 字段防止误关推演开关、识别无星级图标的 `累计推演得分` 结算为 `full_clear`，并将推演失败后直接退回地图（`after.state == "navigable_page"`）准确判定为 `failed`（非零退出码）。

### 战斗内台词跳过、进程清理与 CLI 参数对齐

- 修复 `16-17` 等关卡进入战斗后、部署 HUD 出现前弹出的无 `跳过`/`LOG` 按钮场内台词（如 `矿工A`）无法跳过的问题：将其识别为 `story_dialogue` 自动点击字幕，并在检测到连续对话点击时将剧情轮询间隔从 `3s` 自适应加速至 `0.35s`。
- 通过 Windows Job Object（`kill_on_close_job`）与跨 `.venv` 启动器的前台父进程链存活监测绑定子进程生命周期（异步 `_worker` 与 `_daemon-worker` 自动豁免），提前中止外层包装脚本时即时回收底层 `maa-cli\maa.exe` 并释放设备锁。
- `observe` 与 `verify` 统一支持互斥的 `--compact` / `--full` 输出模式参数。

## v0.4.6

### 集成战略无人值守续跑（默认 MAA 领取 + AI 自主兜底）

- `roguelike --resume` 在战后奖励/藏品/零件/招募券选择页（`roguelike_rewards`）和单场战报（`roguelike_battle_report`）默认直接交由受 `resume_overlay` 保护的原生 MAA 自动领取并续跑（依然严格禁止放弃探索与覆盖新开局）。
- 原生 MAA 未能处理该页面而停机（或停在选分队/初始招募 `roguelike_setup`、奖励确认、未知弹窗、模拟器桌面）时，返回 `observed_state` 与面向 Agent 自主接管的 `actionable_hint`，同步更新 `maa-agent-roguelike` Skill 与文档：通宵无人值守场景全程由 AI 观察截图后自主判断处理，不再停下等待玩家手动介入。

### 集成战略长战斗看门狗修复

- 修复长战斗中看门狗误停 MaaCore 的问题。`BattlePause` 和 `BattleCancelSelection` 的正常轮询不再触发 `repeated_task_cycle`。看门狗仍会拦截 `GamePass` ↔ `ClickToStartPoint` 结算循环和黑流树海反复匹配 `NextLevel` 的循环。

### 主线绝境关卡与跨日恢复

- H 关准备页可通过完整关卡号、“开始行动”和“首次通关”识别。第 15 至 17 章出现沙盘计分解锁提示时，停止重复选关并提示核对对应章节的推演计分。
- `copilot match` 和连推预检增加 H13-2 双炸弹、H14-3 凋亡治疗与轮流点灯等现场提示。H14-3 的改编方案仍需演习验证。`copilot match --practice` 支持 `--skip-story`，可配合 `--timeout 720` 安排长图演习。
- 编队被顶部闪断更新通知遮挡时等待重新识别。B 服恢复流程可在核实“登录认证已失效”后确认并点击同次恢复中核实的标题页 START，等待热更新和登录完成。不会自动切换账号或处理验证码。

## v0.4.5

### 集成战略恢复与边界识别加固

- 修复 `recover --goal settlement --theme Sarkaz` 在萨卡兹通关结局页「憧憬未来」超时的问题：固定瞄准底部白勾 `(640, 665)`，并在同一目标页停留超过 4 秒时允许安全补点一次（受原有操作上限约束）。
- 修复 04:00 跨日「月度签到 / 月卡配给」弹窗偶发关不掉导致的 `recovery_transition_timeout`：核实关闭按钮中心 `(1215, 68)`，同页持续 4 秒允许补点一次，同时保留被「今日配给」遮挡后的二次关闭逻辑。
- 收紧 `roguelike_ending_credits` 判定规则，排除断线重连页（左下角厂商标识）、肉鸽招募动画（独立右上角 `SKIP`）及登录唤醒暗屏的误判。
- 收紧 `roguelike_map` 判定规则，排除「选择分队」「初始招募→开始讲述」「已领取所有奖励」及深入探索选卡等非地图页，防止 `roguelike --resume` 误放行。
- 新增模拟器桌面识别（结合系统时钟与应用标签行），游戏闪退回桌面时 `recovery` 与托管任务明确返回 `game_not_in_foreground` 诊断提示，且严格禁止自动点击桌面图标。

## v0.4.4

### 集成战略结算死循环与恢复

- 扩展肉鸽 `Progress` 监控以识别多步周期循环（覆盖 `GamePass` ↔ `ClickToStartPoint` 等 2–3 步交替循环），在达到阈值后拉起 `stalled: true` 并记录循环详情；遇到确认的结算出口死循环时优雅停止原生阶段并交由 `recovery` 精确收尾。
- 补齐萨卡兹结局结算页（「憧憬未来」底部白勾 `(640, 665)`）与通关后「获得物资」弹窗 `(640, 640)` 的识别与恢复。
- `roguelike --resume` 支持在 `home` / `terminal` 画面先通过安全 `entry_overlay` 进入主题大厅，再严格核验 `roguelike_hall_active`（无进行中探索仍硬报错，不自动新开）。
- `deep_exploration` 在保留 `consecutive_passes` 的同时新增 `consecutive_attempts`，通关与 5 层失败均累计连续无推进尝试次数，达到阈值即触发 `deep_exploration_progress_unconfirmed` 告警，并在肉鸽 Skill 中补充萨卡兹特殊机制提示。

### 作业匹配、演习提示与账号同步

- 修复 `copilot match` 在线匹配 100% 拒绝候选的问题：改为先校验 PRTS `/copilot/query` 摘要并按账号预筛，再对入围候选按需通过 `/copilot/get/{id}` 获取含完整 `actions` 的文档执行全量校验与 `lint`。
- `copilot lint` 新增非阻塞告警 `practice_top_row_banner`，对部署在顶排（`y <= 1`）且未显式设置 `skill_usage: 0` 的干员提示演习横幅遮挡风险，并同步更新战斗 Skill 文档。
- 改进 `sync-account` 干员覆盖率保护：当已有 50+ 干员且仅因 OCR 漏识 1–2 名（覆盖率 ≥ 98%）时，自动保留旧库中缺失干员原记录并输出 `retained_missing_operators` 与 `warnings`，不再阻塞整包更新；大范围缺失时仍硬拦截并明确列出缺失干员姓名与 ID。

### 战斗结算、血量识别与工具体验

- 补齐演习/常规关卡 **0★ 失败结算**（`行动结束 / MISSION RESULTS` 且三星全暗）识别：`stars: 0`、`outcome: "failed"`、`game_result: "failed"`，并在 `settle()` 与 `run-copilot` 战后观察中增加短时动画复核，避免亮星动画前误判。
- 修复 `battle_hud` 在漏怪变红及右侧出现 `x -1` / `x -2` 角标时的 `life_points: null` 与 `leak_time` 漏报：隔离防御点数字与损失角标区域，修复细数字 `1` 与塔标变红回退识别。
- 修复 `copilot lint` 对“带 `location` 的已声明干员/分组 `Skill`”误报装置充能警告的问题，仅对未声明干员/地图装置的坐标技能给出提醒。
- `run-copilot` 默认省略 `expected_kills`（仅在显式传入时写入 `context`，剿灭 `battle_report` 判定未传时仍默认按 `400` 兼容）。
- `copilot.request()` 对 PRTS 瞬态 SSL / 连接错误增加最多 2 次短退避重试（0.5s、1.5s）；新增只读零输入命令 `ui wait-state STATE [STATE ...] [--timeout N]` 越过战后黑屏过渡页。

### 运行态管理与设备锁

- `runs --active --alive-only` 严格仅保留 `process_alive: true` 的活动任务，过滤掉 `process_alive: null` 的历史僵尸记录。
- 异步 `run-copilot` 分离启动日志与独立进程组，且 `cancel` / `poll` 结合 `owner` 进程存活状态正确收口已退出的 `queued` / `starting` 任务。
- `device_lock` 的 `maa.exe` 占用检测增加 2.5 秒短退避重试窗口，减少连续 `ui click` 时的瞬态 `device_busy` 误报（仍不自动终止外部进程）。

## v0.4.3

### 集成战略通关结局恢复

- 识别肉鸽通关结局滚动字幕右上角 `SKIP >>`（含字幕按钮淡出后的单次安全唤出）、居中 `探索结束` 确认页以及萨米等主题通关后的结局总结页（如 `短暂光芒` 及 `查看数据回溯` + `>>` 布局）。
- 补齐 `recover --goal settlement` 与 `recover --goal resume` 对结局过场 → `探索结束` → 结局总结页 → 归档/积分确认 → 返回大厅的全链路接管；`roguelike` 长挂在 `recovery` 提交结算后自动计入已完成局次并继续下一局，不再于 5 层 Boss 通关后停机。

### 界面批量参数提示

- `ui batch` 校验坐标步骤失败时，直接给出 `"values"` 整数数组字段与最小 JSON 示例（`{"action": "click", "values": [640, 360]}`），并在通用 Skill 中补充对应样例，避免与单条 CLI 参数格式混淆。

## v0.4.2

### 任务查询与排障

- `runs` 为后台与前台任务记录所属进程 PID 与创建时间，返回 `process_alive` 与 `stale` 状态；新增 `runs --active --alive-only` 过滤已退出进程的僵尸记录（保留原始执行状态与缺少进程身份的旧记录）。
- 只读查询命令 `poll`、`why`、`review-battle-frames` 和 `support-bundle` 支持至少 6 位十六进制唯一短前缀 `run_id`，跨新旧目录去重并在歧义时明确报错；修改类命令（`cancel`、`runs archive`、`daemon stop`、`resume`）继续要求完整 `run_id`。

### 界面批量操作与提示

- 新增 `ui batch FILE.json --save-last`，与 `--compact` 组合时自动保存最后一帧脱敏截图并写入 `last_observation.screenshot`（末步 `when` 未命中时保留判定跳过的那一帧）。
- `ui clickword` 及批量文本点击未命中或匹配多处时返回脱敏后的附近 OCR 候选词（`label_evidence.candidates`），并提示改用 `ui click` 坐标。
- 在通用 Skill 中补充 `--fast-clicks` 同页连点（如 20 人编队分组）、`--save-last` 留图及 PowerShell 5.1 中文参数避坑说明。

### 集成战略残局续跑

- `roguelike --resume` 在战后结算、战利品或收藏品选择页等非边界画面中止时，在结果中附带 `observed_state` 与 `actionable_hint`，引导手动领完战利品回地图后再续跑，不自动点击奖励。
- 在肉鸽 Skill 中补充不使用 Windows 计划任务时的前台 `maa-agent roguelike` 运行说明与战后残局恢复步骤。

## v0.4.1

### 账号与养成

- [升级确认](./training.md)遇到目标等级和滚轮读数冲突时，须在同一帧复读两处并取得一致结果。干员身份按同一行的完整姓名核对，避免把“耀骑士临光”认作“临光”。
- [货币对账](./field-workflows.md#精确货币与取整库存分别保留)逐币种比较仓库、扫描后首页和外部观察的时间。较新的读数显示超额减少时，仍会暂停操作。
- 旧版 `import-scan` 仅更新未绑定档案。已绑定档案请使用 `sync-account`，通过现场核验后再更新身份状态。

### 推图与刷材料

- [演习与实战](./workflows.md#演习三星后再实战)在点击前用两帧核对按钮位置，遇到合并或重叠的按钮即停。局部识别保留磨难标记，活动标题与所选地图冲突时停止；演习结束后再次核对关卡内部 ID。
- 结算星级变化时，等到连续两帧一致再判定结果。编队卡片上的姓名片段置信度偏低时，实战重新编队。
- `fight` 和 `farm` 在接触设备前校验超时秒数。掉落回执出现其他关卡时，目标状态为 `unknown`，保留原生计数和冲突原因。
- 新增[保全派驻 `sss`](./workflows.md)封装命令，复用统一设备锁、取消信号、任务记录与原生回调。新增 `save-auto-deploy --cancel` 显式取消代理覆盖弹窗；首通叠层识别蚀刻章与模组提示，无效 `ui` 子命令提示改用 `observe --no-save` 或 `ui shot`。
- [失败复盘](./battle-analysis.md)在 `run-copilot` 与 `advance-stage` 失败时自动附带脱敏的尾部/掉点关键帧与最近动作摘要；`copilot lint` 对缺少显式坐标的 `Skill`/`Retreat` 给出非阻塞提醒，并沉淀高难本实战排障规范至配套 Skill。

### 隐私与性能

- CLI 与 MCP 的 `poll`、`why` 对日志、回调和诊断证据中的 UID 脱敏。未知页面与原生失败截图遮盖默认及配置的 UID 区域，原生缓存图解码或遮盖失败时只记录原因。
- 单帧内复用 OCR 分行与遮盖区域。`poll` 从日志末尾分块读取最近 12 行，支持轮转日志与 UTF-8 跨块字符。修复中文版 README 的折叠标题。

## v0.4.0

基于 [v0.3.0](https://github.com/Xenes-cyber/Maa-Agent/tree/v0.3.0)。本轮通过合成画面和离线工作流验证。

### 第一阶段：只读 UID 核验

- 在首页运行 [`verify-uid`](./farming-and-inspection.md#核对首页账号)，默认核对 `current`，可用 `--account KEY` 选择档案、`--uid-roi X,Y,W,H` 指定区域。连续两帧的 `ID:` 或 `UID:` 读数一致且置信度均达到 0.9 时，才与本地绑定的 SHA-256 摘要比对。用 `schema verify-uid` 查看返回值契约。
- `sync-account` 在启动扫描前和写入档案前各核验一次已绑定账号。两次都匹配才更新干员和仓库，遇到遮挡、读数缺失、切页或账号冲突时停写并保留原档案。未绑定旧档案沿用原同步流程。
- 按 [ADR-0003](./adr/0003-uid-hash-and-redaction.md) 仅展示 UID 首尾各两位，完整读数只在内存中处理。绑定、登录和切号仍由用户手动完成。MCP 继续只提供 `observe`、`verify`、`poll` 和 `why` 四个只读工具。

### EP 09 / EP 10 实机反馈修复

- 修正绝境 H 关标题中难度、`OPERATION` 与关卡号粘连造成的 OCR 误判。关卡号缺失时，使用能唯一定位关卡的中文标题补判。补充顶栏快捷菜单（`quick_menu`）、干员选择页（`operator_select`）和磨难难度识别。
- `--reuse-practice-formation` 补读空槽和未知槽位。仅在队伍、人数和成员均核实且没有多余干员时复用，否则重新编队。
- 区分可持有的 `Mon3tr`、阿米娅与同名召唤物或关卡实体。`copilot lint` 会对动作引用未声明干员、作业缺少 `SkillDaemon` 给出告警。
- 独立 Copilot 执行结束后，若战斗画面仍在，短暂等待结算。两阶段演习结算保留首帧确认的失败结论，避免失败横幅消失后误判。

## v0.3.0

基于 [v0.2.0](https://github.com/Xenes-cyber/Maa-Agent/tree/v0.2.0)。沿用原有目录、档案和执行后端。更新后可以先用本地作业试算。

- [批量巡检](./farming-and-inspection.md#批量查缺补漏)支持按作业、全部缺项或增量筛选。`--dry-run` 预览名单，`--limit` 分批检查，`--resume` 从未完成项继续。双帧一致的技能、专精和模组记录才会写回。
- [作业匹配](./workflows.md#按账号匹配作业)优先保留原人，整队分配固定位置与候选组。确认缺人或练度不足后才评估同分支人选。每个方案独立保存，附换人理由、风险和复核结果。
- 修正同一人重复占位、同名关卡实体覆盖干员、默认值 `-1` 引起多余巡检的问题。`copilot search --owned-only` 会过滤无法组成完整无重复队伍的作业。
- `copilot match --practice` 仅接受明确授权的演习。默认一局，最多三局，只有确认失败或两星结算后才会尝试不同方案。不会自动实战、加备用干员或在战斗中补位。
- 新增 `schema inspect-missing` 和 `schema copilot-match`。MCP 保持只读。离线验证覆盖模拟账号、合成画面和真实依赖加载，未验证实机通关率。

## v0.2.0

本轮从 [`v0.1.0-alpha.1`](https://github.com/Xenes-cyber/Maa-Agent/tree/v0.1.0-alpha.1) 继续开发。保留原目录和已有本地档案，前台与后台的默认选择保持不变。

### 长时间托管

- [跨日恢复](./long-run-and-ui.md#跨日弹窗按明确页面恢复)每次最多 90 秒，受任务剩余时间限制。已签到页被今日配给遮住时，等配给消失并重新核实签到页后，允许再关一次。
- [战后暂停](./long-run-and-ui.md#换班前暂停当前战斗后的窗口)只读核实下一战的干员列表或编队页。看到 `battle_pause.requires_map_return` 时，显式恢复或续跑才会逐页返回，最多两次。证据不足就停。
- 深入调查默认连续通关 3 次仍未看到条目推进时，`poll` 和 `daemon status` 会[提醒核对条件](./cli-contract.md#肉鸽战后交接与深入调查)。用 `--deep-warn-after N` 调整。提醒不会停止任务。

### 观察与维护

- MuMu 报告 `720×1280` 自然尺寸时，`doctor` 接受旋转后的比例。`doctor --observe` 优先采用有效截图，保留系统报告供排查。
- [只读 MCP](./agent-integration.md#只看关心的区域) 新增可选的 `approximate` 图片去重，默认关闭。细小文字和计数变化建议保留原图。
- [本地更新](./local-update.md#刷新可编辑安装)补充可编辑安装缺少 setuptools 时的处理方法。[多步 UI](./long-run-and-ui.md#动态-ui-使用-jsonl-会话) 可复用同一连接。
- [离线检查](./architecture.md#在-windows-上离线验证)覆盖全部运行时模块，增加 Ruff 简化和安全规则，验证压缩包路径及水月主题的 Core 资源。仅做离线验收，未操作游戏。

### 从首个标签升级

- **需要迁移**。养成、单独升级和高风险自定义公招先 [`--dry-run` 预览](./cli-contract.md#消耗预览与旧脚本迁移)，用户同意后用五分钟内有效的单次令牌提交。普通日常继续使用原命令。已安装的 Skill 请加 `--update` 刷新。
- [只读 MCP](./agent-integration.md#只看关心的区域) 支持裁剪、等比缩小和相同图片去重。`doctor --observe` 会复查近黑画面。详见[兼容性矩阵](./compatibility.md)。
- 常规检查保留固定版本，维护者可手动检查上游稳定版。新增[贡献指南](../.github/CONTRIBUTING.md)和[安全说明](../.github/SECURITY.md)。

### 初次使用与更新

- [安装与重配](./configuration.md#first-run)支持校验官方 maa-cli 0.7.8 压缩包、选择全部已有区服、备份并修改本地配置。新增雷电和蓝叠路径及端口线索，均仅由离线样例验证。`doctor` 提前提示横屏比例问题。
- Wheel 随附五份 Skill 和任务模板。用 [`install-skills`](./agent-integration.md) 安装或更新，定位文件记录实际解释器。
- `intel sync` 和干员目录下载支持 gzip、临时失败重试和可选 HTTPS 镜像。表文件按来源和摘要验证缓存，`intel sync --resume` 可重用完整表。

### 长任务与接入

- [后台任务](./workflows.md#短命令终端中的长任务)支持 `fight`、`farm`、`advance-stage`、`advance-chain`。`poll` 和 `daemon status` 支持 `--wait`。
- [只读 MCP](./agent-integration.md#可选的只读-mcp) 可选安装。新增 [`schema`](./cli-contract.md#机器可读契约) 和协议检查。
- 更新审批模板时重新导出并审阅。`cancel`、`daemon stop` 和本地 `support-bundle` 进入允许列表，启动刷本、翻动设备和写入货币基线需要确认。内部进程不再出现在模板里。

### 保护与可靠性

- 修复 Windows 首字节加锁顺序。默认全局互斥，可显式配置[设备与账号双重核验](./configuration.md#verified-parallel-control)。身份不明、未知外部控制器或全局熔断继续阻止输入。
- 业务错误携带明确类别，兼容旧记录。文件名和 OCR 文本不再因包含错误关键词而改变退出码。
- [执行后端评估](./architecture.md#执行后端迁移评估)列出仍依赖 maa-cli 的工作流。暂未迁移执行器，未进行实机操作或录制。

## 首个版本锚点

`v0.1.0-alpha.1` 对应 [`1de286c`](https://github.com/Xenes-cyber/Maa-Agent/commit/1de286c145a97e0ffa8d310c66faf1ce1f908182)。需要和首轮试用环境对齐时使用该标签。更新前先看[数据保留与回退](./local-update.md#回退代码)。
