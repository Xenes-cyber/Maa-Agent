# 从找作业到验证通关

让 Agent 阅读 `AGENTS.md`，说明目标关卡、资源预算和练度，然后由它找作业、修改战术并验证结果。正式命令负责执行控制，战术选择仍交给 Agent。

## 按账号匹配作业

先同步自己的账号档案。第一次评估换人前，用 `python -m maa_agent intel sync` 准备游戏数据。已有本地表时可用 `--game-data DIR` 指向目录。匹配不会自动下载这些表。

```powershell
# 搜索这一关的作业，只把关卡和检索条件发给 PRTS
python -m maa_agent copilot match 4-3 --account current --limit 10

# 使用本地文件，全程离线。可以重复 --file 来比较多份作业
python -m maa_agent copilot match 4-3 --file plan-a.json --file plan-b.json --top 3

# 有地图数据时，额外检查部署格与攻击范围
python -m maa_agent copilot match 4-3 --file plan-a.json --intel stage.json --full
```

先看 `status` 和 `candidates`。`matched` 表示已生成候选，`inspection_needed` 表示缺少练度证据，`no_match` 表示当前没有合适方案。报告的 `report_file` 指向完整 JSON，每套作业都有独立的 `file`。默认在 `data/copilots/matches/` 下新建目录，用 `--output-dir DIR` 可改保存位置。`--top` 控制副本数，默认 3，范围 1 至 5。相同编队和动作只保留一套。

- **先保留作业原人。** 固定干员和候选组一起分配，组内只选一个人。例如第一组可选末药或苏苏洛，第二组只允许末药，工具会把苏苏洛分给第一组，留末药给第二组。副本保留原组名和动作，原文件不变。
- **先查证，再换人。** 未知练度不会被当成不足，未完成的扫描不能证明缺人。确认账号并获得翻页许可后，在同一条命令加 `--inspect`，最多检查 5 名干员，然后用更新后的档案重算。`--inspect-limit N` 可以调整人数。也可以[单独预览巡检名单](./farming-and-inspection.md#批量查缺补漏)。
- **只在确认缺人或未达要求时考虑替换。** 以游戏数据的职业和分支为准，在整个账号中比较同分支干员。通用单体医疗会与其他单体医疗比较。群体医疗、召唤型核心、特定模组或受限技能不能直接视为等价。固定干员换人会同步修改指向他的动作名，技能槽按替代者重新选择，原练度门槛继续检查。不会增加备用干员或在战斗中自动补位。
- **看清风险。** `sources[].slots[].substitutes` 列出比较结果，`candidate` 可以参与整队分配，`manual_review` 仅供参考。`comparison` 给出基础属性，`skill_check` 记录触发方式、初始技力、消耗、持续时间和技能效果。`reasons` 说明未入选原因，`warnings` 提醒费用或技能周期有差异。`replacements` 说明最终改了谁、原因和所选技能。

数值按作者要求与本地等级插值估算，没有明确门槛时优先按相同养成投入比较。比较项包括治疗或攻击的基础速率、近战生存、阻挡数和范围。关键数值低于参考值 80% 时交给人工判断。没有费用和时间约束、仅部署一次时，多 1 至 2 费可以作为低优先级候选并标注风险。天赋、信赖、潜能、模组、敌人抗性和真实波次可能改变结果。`ready` 只表示已核对作者声明的条件，`unchecked` 表示作者未给出足够条件。两者都不能证明可以通关。

有同名关卡时加 `--activity` 或 `--stage-id`。联网搜索需要本地关卡索引。离线文件优先使用游戏表或提供的地图，没有索引时可使用内部关卡 ID 或常规主线编号。缺少干员或技能表时仍可检查已知的原人门槛，无法证明等价的换人不会进入副本。

### 只演习并按结果切换

匹配默认不会操作设备。只有用户明确同意演习并指定次数后，才在对应关卡准备页使用下面的命令。示例最多演习两次。

```powershell
python -m maa_agent copilot match 4-3 --file plan-a.json --file plan-b.json --practice --attempts 2
```

`--practice` 单独使用时只演习一局。`--attempts` 是总局数，范围 1 至 3，还受可用副本数限制。巡检和演习需分开调用。确认账号、关卡与难度后，两帧都能分辨演习按钮和开始行动按钮，工具才会点击演习。自动编队使用第 4 队，练习时不借助战、不保存代理。

只有执行器正常结束，且画面复核确认失败或两星结算，才允许尝试不同的下一套。三星、画面不明、关卡发生变化、弹出理智提示、取消或超时都会停止。查看 `practice.attempts`、`game_result` 和 `practice.successful_file`。**本命令不会自动进入实战**。`advance-stage` 是另一个会进行实战的命令，不能用来代替只演习。

## 找到作业，保留自主调整能力

```powershell
python -m maa_agent copilot search 17-3
python -m maa_agent copilot fetch 91713 --output data/copilots/17-3-original.json
python -m maa_agent copilot lint data/copilots/17-3-original.json
```

搜索先从已安装 MAA 地图资料解析内部关卡 ID，再核对 PRTS 返回的 `stage_name`。
`fetch` 取得完整动作，输出路径已存在时请另选文件名，保留你已有的调整。
作业 ID 只是语法示例；实际选择还需结合作者说明、难度和账号练度。

活动代号重复时明确选择活动或内部 ID，例如：

```powershell
python -m maa_agent copilot search DS-1 --activity act56side --account current --owned-only
python -m maa_agent copilot search DS-1 --stage-id act56side_01
```

同一逻辑关卡、同一地图资源的变体可共同参与搜索；作业中的精确内部 ID 继续保留。主线的普通与险地模式分别筛选：默认普通，险地搜索使用 `copilot search CODE --difficulty adverse`。
跨活动重名或独立地图仍会列出候选 ID 与名称，等待明确选择；`--stage-id` 可绑定精确条目。
`--owned-only` 要求对应账号完成完整扫描，按必需干员与干员组的任一可用成员判断持有情况。
`owned_without_details` 中已确认持有的干员也参与筛选，其精英、等级等未知字段继续标为待确认。
练度、技能、专精及模组差异会单独标注，继续留给 Agent 评估与适配。

### 换人和微调动作

要换人并选定技能，可以把调整后的作业保存为单独的练习副本。

```powershell
python -m maa_agent copilot adapt data/copilots/17-3-original.json --output data/copilots/17-3-adapted.json --replace "克洛丝=能天使:3" --note "结合技能与射程调整，并以演习验证"
```

`--replace "甲=乙"` 修改干员及组内候选的定义和对应动作，清除被换下干员的技能槽与练度要求，保留其他干员的要求和原有自动释放策略。可用 `甲=乙:2` 指定乙的二技能。只调整技能时用 `甲=甲:2`，同一干员的原练度要求会保留。

**迁移旧脚本**时，如果原先需要把旧技能和练度要求带给新干员，请加 `--keep-operator-settings`。需要主动移除全队练度要求才用 `--relax-requirements`，这两个选项互斥。

只需改几处时，可以重复使用 `--patch-action`。下例将第一步部署移到地图格 `[4, 3]`，朝右，等到费用为 15，并把第二步的前置延迟改为 250 毫秒。

```powershell
python -m maa_agent copilot adapt data/copilots/17-3-adapted.json --output data/copilots/17-3-practice.json --patch-action '1.location=[4,3]' --patch-action '1.direction=Right' --patch-action '1.costs=15' --patch-action '2.pre_delay=250'
```

序号从 **1** 开始，按 `actions` 数组顺序计数。旧版 `lint` 警告的 `action` 索引从 0 开始，转成命令参数时加 1。支持非负整数 `pre_delay`、`post_delay`、`costs`、`kills`，部署方向 `direction` 和战场格坐标 `location`。同一步的同一字段只能改一次。`--actions FILE` 可替换整个动作数组，不能和单步修改一起用。`--difficulty N` 可调整作业难度。先检查 `changes`、`valid` 与地图核对结果，演习确认后再实战。
适配结果记录改动及原要求，方便下一次分析失败原因。上述干员替换仅展示命令语法，具体战术由当前作业决定。

## 演习三星后再实战

在目标章节地图或关卡准备页运行：

```powershell
python -m maa_agent advance-stage 17-3 data/copilots/17-3-adapted.json
```

流程会核对地图内部 ID、完整关卡编号、可识别的难度、当前理智与消耗。演习和实战各自用两帧确认目标按钮位置稳定，遇到按钮合并、重叠或难度读数冲突时停止。
结算星级变化时，须连续两帧一致才采信。演习三星后，重新核对地图内部 ID、关卡与理智再进入实战。
原生执行器固定关闭理智药和源石。剧情确认结合明确弹窗与官方勾选图标模板识别，战中 LOG 对话页按已识别的剧情控件或正文推进。
未知状态、执行失败或演习结果待确认时，流程停止并返回具体证据路径。

理智不足时默认停止。只有显式授权 `--potion-max-expiry-days N` 且符合玩家策略时，实战入口才会核对临期药。双标签可以同时可见，但正文（1280×720 画面中起始高度 `y >= 160`）出现「源石」或「至纯」会阻止确认。最左默认槽位须有唯一明确的天数、小时或分钟标签，且在期限内。右侧更早过期的药剂不能代替首瓶。未识别到唯一确认按钮时停止，不使用备用坐标。

`avoid_operators` 同时约束固定干员和指定助战。连推预检会阻止命中名单的借人请求、固定成员和全部候选都被排除的组。仍有可用候选时，工具先从执行副本的 `groups` 过滤避坑干员，再选助战和编队。原作业保持不变。只有玩家明确同意本次例外时才传 `--allow-avoid`。

- 默认逐关判断：消耗为 0 且当前页缺少演习按钮时直接执行；普通关继续演习。
- `--zero-ap`：显式要求零耗关；画面识别出的消耗还须为 0。
- 教学关费用单字符漏读时，系统补充费用小区域放大与二值化识别。显式 `--zero-ap`、教学编号或零费用地图数据、以及演习入口缺失可交叉确认零耗。
- `--no-formation --zero-ap` 支持教学关直接进入战斗的页面流程。
- `--no-practice-first`：本次授权包含直接实战、且已有适用演习结果时使用。
- `--difficulty adverse`：明确选择险地；作业难度字段由 Agent 另行核对和调整。
- `--no-formation`：沿用当前编队；默认自动编队使用第 4 编队。
- `--no-skip-story`：由你处理剧情。
- `--activity act56side` / `--stage-id act56side_01`：绑定本次活动或精确内部 ID。画面标题能唯一定位到另一关时停止；标题缺失时沿用指定的选择。
- `--reuse-practice-formation`：同一关演习三星后，核对第 4 编队、人数与完整干员名单（且无残留助战），再省去实战重复编队；证据待确认时重新编队，并在结果中说明原因。
- `--borrow-missing` / `--borrow-operator NAME [--account KEY]`：显式允许借助战。`--borrow-missing` 会自动为二、三技能干员补齐解锁所需的精一/精二门槛（避免账号内尚未解锁该技能的低练同名干员抢位，同时保留桃金娘等一技能精一干员）；若该干员已解锁对应技能但等级或专精仍偏低，可用 `--borrow-operator 凛御银灰` 指定强制借入助战（或配合 `--account current` 自动识别唯一欠练干员）。
- `--sandbox [--sandbox-lv1 auto|left|right] [--sandbox-lv2 auto|left|right] [--no-sandbox-skip-scored]`：原生支持 EP 15/16/17「沙盘推演」（同样适用于 `advance-chain` 清单项与 `run-copilot`）。流程会自动切入险地与沙盘推演、点开 `(1225, 200)` 假设栏检查 `已得分`（若 LV.1 与 LV.2 均已得分则默认以 `sandbox.status: already_scored` 直接跳过）、优先避开封禁部署位词条、核对 `累计推演得分` 结算为 `full_clear`，并将失败后直接退回章节地图（`after.state == navigable_page`）准确判定为 `failed`（非零退出码）。

H 关没有“险地作战”切换。先核对完整 H 编号，再区分“演习”和“开始行动”。H15 至 H17 各章的第 1 至 4 关要看对应章节的沙盘推演累计计分。遇到 `sandbox_score_required` 时先核实该章解锁要求。作业匹配与连推预检中的 `field_notes` 仅提供实测经验，不代表当前账号已解锁或已通关。

只演习时可用 `maa-agent copilot match H13-2 --file plan.json --practice --timeout 720 --skip-story`。超时按每次演习单独计算，默认仍为 2400 秒。H13-2 双炸弹和 H14-3 对波的实测差异见[作战指南](../skills/maa-agent-battle/SKILL.md)。

演习结算与关间衔接使用公共返回流程：等待加载结束，处理剧情和已识别的奖励弹窗，再进入已确认的地图或关卡页。
本版继续按场次启动 maa-cli；编队复用减少自动搜索和选人开销，长期 Core 会话留待后续单独优化。

编队页支持自定义队名：通过底部选中页签的位置确认编号，结合官方 LV 卡片标记和灰底加号空位统计 12 个自备位（`formation_own_count`），并同时检测最右侧第 13 张助战卡槽（`formation_support_occupied`），`formation_count` 计入自备与助战总人数（例如 7 自备 + 1 助战报告 `formation_count: 8`，且不会与顶栏 `7/12` 发生伪冲突）。
12 个自备卡槽中仍有待确认位置时，`formation_count` 保持未知，结果列出 `formation_unknown_slots`，继续重新编队。
视频资源热更新提示作为独立的 `video_resource_prompt` 识别；启用剧情处理时选择延后下载，资源下载仍由用户在设置中控制。无 `跳过` 与 `LOG` 按钮的战前场内台词（如 `16-17` 开场对话）也会识别为 `story_dialogue` 并自动加速点击推进。
该处理针对已有日志确认的战前阻断点，原生等待开战的超时规则保持原样；前台子进程通过 Windows Job Object 绑定生命周期，外层包装脚本中断时底层 `maa.exe` 会一并退出。

跨主线章节使用 `navigate --stage H13-4`。目标章节未直接显示时，工具按 0–3 章「觉醒」、4–8 章「幻灭」、9–14 章「残阳」、15 章起「尘世」切换篇章。后者也识别[关卡表](https://prts.wiki/w/关卡一览/主题曲)中的「裂变」。切换后重新观察，优先匹配完整的 EP 或 EPISODE 编号。裸数字须位于章节选择区，且同屏有明确的章节控件。最终仍核对完整关卡号。

返回 `game_result: full_clear` 表示结算证据确认通关，执行器结束和战斗通关分别报告。

### 保留原有代理阵容

结算时看到 `auto_deploy_save_prompt`，想保留原阵容就运行 `maa-agent save-auto-deploy --cancel`。命令只点一次左侧 ×，确认弹窗消失后返回 `auto_deploy_save: cancelled`。只有明确同意覆盖时才用 `maa-agent save-auto-deploy`。

核对 `after.state` 和截图：`settlement` 表示仍在结算页，`reward` 可能是首通奖励、蚀刻章或模组解锁提示。连推会逐层处理，看到关卡准备页或地图才继续。

## 运行保全派驻作业

按作业要求准备编队，停在对应保全派驻的开始界面。确认作业和次数后，用本地 [SSS 作业 JSON](https://docs.maa.plus/zh-cn/protocol/sss-schema.html) 启动：

```powershell
maa-agent sss data/copilots/sss.json --loop-times 2 --timeout 3600
```

默认运行 1 轮，整次执行限时 3600 秒，两个参数均为正整数。命令在前台运行，复用设备锁并保存开始和结束画面。另开终端用 `maa-agent runs --kind sss --active` 查任务号，再用 `poll RUN_ID` 查看结果、`why RUN_ID` 查看日志，或用 `cancel RUN_ID` 请求停止。

`executor: completed` 表示执行器结束。核对 `progress.cleared_runs` 和 `progress.requested_runs`，全部轮次都有通关回调时才会得到 `game_result: full_clear`。

## 连续推进，复用识别实例

先把要推的关卡写进本地文件 `data/plans/main.json`。

```json
[
  {"stage": "DS-1", "file": "../copilots/act56side/DS-1.json", "activity": "act56side"},
  {"stage": "DS-TR-1", "file": "../copilots/act56side/DS-TR-1.json", "zero_ap": true, "formation": false},
  {"stage": "DS-ST-2", "type": "story"}
]
```

### 先检查清单

```powershell
python -m maa_agent advance-chain data/plans/main.json --check-only
```

这一步只读本地文件，不连接设备、不下载资源，也不创建任务。没有配置模拟器时，可用 `MAA_AGENT_RESOURCE_DIR` 指向含 `Arknights-Tile-Pos/overview.json` 的资源目录。只查续推部分时，加 `--from DS-TR-1`，起点必须在清单中唯一。

| 每关的 `status` | 下一步 |
| --- | --- |
| `ready` | 作业和地图匹配，开打时仍要核对画面 |
| `story` | 剧情关无需作业文件 |
| `blocked` | 按 `issues` 检查文件、作业内容、地图、路线或难度 |
| `needs_confirmation` | 有多个同名关卡，可在清单里指定 `activity` 或 `stage_id`，也可在执行时核对关卡标题 |

有阻塞或待确认项时，预检返回退出码 2。正常连推也会在取得设备锁前检查所选关卡。遇到阻塞项会整条停下，修好后再执行。若只有同名关卡待确认，执行时仍可用画面区分。单独的预检命令不会开始推图。

### 开始连推并查进度

```powershell
python -m maa_agent advance-chain data/plans/main.json
```

保留执行窗口，在另一个终端查进度。第一行会列出连推任务号，用它替换第二行的 `RUN_ID`。

```powershell
python -m maa_agent runs --kind advance-chain --active
python -m maa_agent poll RUN_ID
```

`progress.current` 给出原清单中的序号、关卡、难度和当前阶段。例如 `practice_result` 为 `full_clear`、`phase` 为 `settlement`，说明演习已三星，正在等实战结算。用该关的 `run_id` [复盘战斗](battle-analysis.md#低频战斗帧复盘)，导航详情另看 `navigation_run_id`。

`poll` 会保留 `progress.stages` 中的各关结果。查询成功仍可能看到任务失败。超时为 `timed_out`，取消为 `cancelled`，后续未执行的关卡为 `skipped`。需要接手时用 `cancel RUN_ID` 取消整条连推，等执行器停止后再操作。游戏里的战斗可能仍在继续。

修好作业后，在执行命令后加 `--from DS-TR-1` 即可从这一关继续。`skipped_stages` 列出前面略过的关卡，`completed` 只表示所选部分是否完成。

文件路径相对于清单目录解析。整条链复用同一识别实例与设备锁；某关结果待确认时停在该关，Agent 可修改对应作业，再从剩余清单继续。
每项可独立设置 `zero_ap`、`practice_first`、`difficulty`、`formation`、`skip_story`、`timeout`、`activity`、`stage_id` 和 `reuse_practice_formation`，覆盖整条链的默认值。
纯剧情项只需 `stage` 和 `type: story`；流程核对剧情页、点击开始剧情并返回地图，使用 `story_result: completed` 报告流程完成，战斗星数为 `not_applicable`。

## Windows 短生命周期终端

### 短命令终端中的长任务

`fight`（含 `farm`）、`advance-stage` 和 `advance-chain` 默认仍在前台执行。如果终端有时间限制，加 `--background`（也可写 `--async`）。例如只选择下面的一项执行，之后把返回的 `run_id` 代入查询命令。

```powershell
maa-agent fight 1-7 --times 3 --background
maa-agent advance-stage 4-3 plan.json --background
maa-agent advance-chain chain.json --background
maa-agent poll RUN_ID --wait 30
```

需要 Windows 任务计划程序、同一用户保持登录和当前环境里的 `pythonw.exe`。`queued` 表示已提交。作业、清单和路线在提交时保存，任务启动时重新核对设备锁和货币保护。后台连推要求预检各项都可执行，有歧义时先选定关卡。`--check-only` 始终只读，不能与后台选项合用。

`runs --active` 可以找回任务号。用 `cancel RUN_ID` 取消，等 `poll` 确认执行器退出，再观察画面。`daemon status RUN_ID` 可额外检查宿主进程；刷图、推图的目标结论始终读 `poll`。由 Windows 托管时请保留任务目录和代码环境，执行完毕后自动注销。用户只要求停手时不要撤退。

已有入口继续支持后台 `run_id`。宿主会在命令结束时回收进程的环境，请使用同步模式：

```powershell
python -m maa_agent run-copilot data/copilots/17-3-adapted.json --expected-stage 17-3 --sync
```

`advance-stage`、`advance-chain`、`sync-account` 和 `raise-operator` 本身采用同步执行。运行期间保持终端存活。
低阶入口可额外指定 `--from-formation`，表示调用方已确认目标关卡且已进入编队页；默认入口仍核对关卡准备页。
两种入口都会将实际作业的 `stage_name` 与所选关卡资源关联；中文关卡标题继续可用于 `--expected-stage`。
关卡准备页按完整编号核对。例如当前标题为 `OPERATIONDS-8` 时，`fight DS-8 --times 1 --from-current-stage` 可通过编号核对，`fight S-8 --times 1 --from-current-stage` 会在启动战斗前返回 `current_stage_not_verified`。
`run-copilot` 也接受 `--activity`、`--stage-id` 和可选 `--difficulty`，用于活动重名、指定资源条目与明确模式。
`run-copilot --skip-story` 为运行期间及结算阶段接入相同剧情处理。
其他控制器应先结束其当前任务，再由同一套 ADB 接管。设备占用提示会列出命中的 MAA/maa-cli 进程名、PID 和可读取的执行路径，方便辨认空载桌面窗口。

共享控制锁位于当前用户的统一目录，所有更新后的仓库副本共用同一把锁，`device_lock()` 继续采用无参调用；每个用户同时由一个 Maa-Agent 控制器操作游戏。
参与控制的副本请统一更新。旧版本沿用各自的锁规则，更新前先结束其任务。

## 退出码与结果分别阅读

`advance-stage` 要求实战三星；失败、部分通关或结算待确认时返回非零退出码，保留 `executor` 和 `game_result` 的实际值。
任务命令的执行器失败、超时或取消也返回非零。`run-copilot --sync` 观察到失败或部分通关时返回非零；执行器结束后仍在战斗的交接状态继续通过 JSON 的 `next` 指引后续操作。
`poll` 和 `verify` 属于查询，成功读取结果时返回零，即使其读取的是历史失败结果。养成返回 `waiting_for_training` 表示训练已启动，后续完成情况按养成文档核对。
[`exit-battle`](./battle-exit.md) 按撤退和可选的目标关卡核对结果返回退出码；`executor` 描述原任务。

## 新活动资源诊断与本地同步

```powershell
python -m maa_agent doctor --activity act56side
python -m maa_agent sync-resources --from "E:\Game\Auto\Maa\resource"
```

资源目录以 `maa dir resource` 的实际结果为准，`doctor` 显示路径、更新时间和活动信息。指定活动 ID 后还会检查对应地图是否存在。
只有主索引缺失时，地图读取才使用旧 `MaaResource/resource`；两套索引分别使用，旧条目维持隔离。
同步命令从已更新的本地 MAA 资源目录复制到有效资源目录。先停止执行器并关闭占用设备的桌面 MAA；本命令保持工具安装与网络配置原样。

## 观察与缓存

```powershell
python -m maa_agent observe --no-save --compact
python -m maa_agent observe --full
python -m maa_agent observe --no-save --full
python -m maa_agent gc
python -m maa_agent gc --apply --screenshot-mb 1024 --log-mb 256
```

截图默认独立额度为 1024 MiB（1 GiB），按时间从旧到新清理。临时观察和对应识别 JSON、调试截图、`data/runs/` 中的历史任务图片参与该额度。
任务请求、结果、养成清单、账号数据、作业和模型模板保留原样；历史图片清理后，查询结果的 `screenshot_available` 显示当前可用性。
日志采用独立 256 MiB 额度，覆盖 `.runtime/`、`data/runs/`、项目 `debug/`、账号扫描日志和已配置 MAA 数据目录的 `debug/`。
CLI、worker、Core 输出和回调日志采用最多 8 MiB 分段，任务运行期间每两秒检查总额度，结束后再整理。
定时清理由任务统一维护，嵌套操作复用同一维护线程；连续观察复用该维护过程。独立 Python 截图按间隔检查额度，显式 `gc` 继续即时执行。
里程碑画面直接写入 `before.png`、`after.png` 或步骤图片，同一帧只保留一份图片及对应识别记录。
正在使用的文件受保护；外部原生当前日志继续采用其自身轮转，历史分段参与总额度。`gc` 报告保留文件及额度剩余情况。
原生 `completion_events` 保存于任务结果中；`events` 表示当前保留的诊断回调，历史日志裁剪时会返回 `events_truncated:true`。
`gc` 默认预览，显式 `--apply` 执行。`--keep N` 可额外手动限制截图数量；默认自动策略以容量为准。

Python 的 `observe()` 默认保持完整识别；`detail='state'` 用于等待状态，`detail='story'` 用于剧情和弹窗心跳。编队完整取证继续用于显式观察与编队复用核验。
区域补读复用同一张截图，`observed_at` 对应截帧时间。`name='before'` 配合 `evidence_dir` 可直接保存到既有里程碑路径。
CLI 的 `--full` 仍只控制 JSON 输出字段。取消标记会在识别之后、输入之前再次核对，并覆盖结算等待与剧情操作。
首页理智通过容量文字锚点定位其上方数字区，避开左侧闪电图标，并在同一帧补读数字。全屏读数与数字区有分歧时保持未知；合法溢出值经一致确认后保留原值。

## 离线 SDK 验证

安装项目依赖后，可在项目虚拟环境运行：

```powershell
.venv\Scripts\python.exe scripts/check_sdk.py
```

该命令通过虚拟控制器截取合成画面，并使用真实 MaaFramework 完成模板定位，全程保持游戏与桌面输入原样。原生库在前台子进程结束后释放日志句柄，临时验证素材随之清理。
CI 的标准库单测在 Windows 上覆盖 Python 3.11、3.12、3.13，另有 Windows 3.13 真实依赖验证。OCR 模型和 MaaCore 游戏操作仍在各自部署环境核对。
新增上游组合检查以 Core 6.23.3／CLI 0.7.8 的官方 Windows 发行包为目标，验证实际版本、资源加载、任务参数及 CLI dry-run；设备连接与任务启动保持关闭。

## 旧部署更新

从你的仓库拉取改进分支后，原有根目录启动器、机器配置、账号数据和 `.runtime/tools/` 继续保留。
新入口位于 `scripts/maa-agent.cmd`，已有启动器也可继续调用相同 Python 模块。
新任务写入 `data/runs/`；旧 `.runtime/runs/` 仍支持 `poll`、`cancel` 和 `resume`。
旧 `.runtime/` 中仍含业务脚本和作业时，清理请使用 `gc` 的明确范围。
将正在使用的旧脚本逐项替换为正式命令后，临时缓存才适合在任务全部停止后整体重建。

部署更新采用 GitHub 分支拉取，具体分支以交付链接为准。主分支合并后可继续沿用常规 `git pull`。
本地已有热修时，更新前参照 [本地源码更新](local-update.md)，对照正式版本处理对应源码文件，并保留账号、作业和清单。
