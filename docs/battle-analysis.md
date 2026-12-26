# 从失败现场到下一轮演习

演习失败后，先读任务号对应的日志事实和战斗帧，再决定换人、改站位或调轴。

```powershell
python -m maa_agent advance-stage 4-3 data/copilots/4-3.json --record-frames 5
python -m maa_agent why RUN_ID
python -m maa_agent review-battle-frames RUN_ID --since 30 --until 120 --limit 8
```

## 导出可分享的诊断摘要

用 `runs` 找到任务号，把下方 `RUN_ID` 换成该值。

```powershell
python -m maa_agent support-bundle RUN_ID
```

命令在本机临时目录创建一个 ZIP，返回 `file` 路径。也可用 `--output .runtime/report.zip` 指定新文件，已有文件会保留。压缩包只含两份摘要。

- `doctor.json` 包含操作系统、架构、Python 和依赖版本以及配置、资源等检查的状态。跳过 ADB 设备、进程和画面检查。
- `why.json` 包含任务类型 `kind`、执行状态、游戏结果、错误码 `error_code`、步骤与错误等类别的数量、是否截断和是否有证据。`core_version_source` 为 `task` 时，`core_version` 来自任务记录。标为 `doctor` 时仅表示导出时的本机版本。无法确认的字段显示 `unknown`。

导出使用固定字段和枚举值，省略任务号、账号、设备地址、绝对路径、原始日志、报错正文、截图和 OCR 文本。`file` 是本机路径，请勿把整段终端输出发到公开问题里。命令不会上传文件。请先解压检查，再决定是否分享。

## 自动保留错误出现时的画面

CLI 检测到错误日志时先留图，再进行后续识别。原生 Core 在错误回调后读取最近采集帧。结果的 `evidence` 包含：

- `shot_now`：检测时截图与记录时间；原生缓存帧标记 `source: maacore_cached_frame`。
- `maa_shots`：该时间窗内 MAA 自己保存的 `_raw.png` 路径和时间。
- `capture_error`：截图失败时的具体错误。

原生缓存帧和未知页面的截图都会遮盖默认 UID 区域与 `MAA_AGENT_VERIFIED_UID_ROI` 指定的区域。缓存图解码失败或尺寸偏离 1280×720 时，工具会跳过保存并记录 `capture_error`。MAA 自行生成的原始图片由 MAA 管理，分享前请单独检查。

`advance-stage` 和 `navigate` 按各自的开始时间筛选失败证据，包含本次执行期间较早生成的 MAA 截图，排除之前任务的图片。

子任务错误可能由 Core 自行重试，错误图表示当时发生的事件，最终结果仍看 `executor` 与结算。成功退出后出现的战斗失败也结合结算图判断。图片继续使用独立 1 GiB 限额，旧图可能已经清理。

## 演习结算显示 0 星

“行动结束”或“MISSION RESULTS”页面上三枚徽章都呈暗灰色时，`observe` 返回 `state=settlement`、`stars=0`、`outcome=failed`。结算流程 `settle()` 会短暂等待并重新识别，避免在点亮动画开始前判负。黑屏、缺少徽章或星级模板相互冲突时，星级保持未知。

`observe` 和 `verify` 查询成功时退出码为 0。同步执行的 `run-copilot --sync` 确认 `game_result=failed` 时退出码为 1，即使 JSON 里的原生执行器 `exit_code` 为 0。

## 失败时自动汇总战斗帧和动作

启用 `--stall-timeout` 后，看门狗从当前任务开始跟踪 `cli.log` 和 `asst.log`，包括稍后创建、截断或轮转的新日志。分块读取时会拼接跨块的行。作业动作、击杀增长以及实际执行的剧情操作会刷新计时，空轮询不会刷新。

实时监控与时间线都按日志里的 `rect` 区分顶部居中的击杀计数和右上角的编队人数。总数为 12 或 13 时必须有位置证据。录帧会在战斗 HUD 区域提取完整的数字对，忽略越界或击杀数大于总数的读数。

执行器未正常完成，或结算结果未确认为 `full_clear` 或 `cleared` 时，先查 `poll RUN_ID`。`run-copilot` 的摘要在 `failure_frame_summary`，`advance-stage` 按阶段查看 `practice.failure_frame_summary` 或 `real.failure_frame_summary`。没有录制帧也没有动作回调时，结果省略该字段。

演习没有三星或执行出错时，单关和连推的 `practice_diagnosis` 都保留 `practice_result` 与 `recent_actions`。未录帧也能查看已有动作。没有回调时动作列表为空，缺少掉点证据时省略 `first_life_drop`。

- `frames_total` 是本阶段的帧数。`frames` 默认取最后 4 帧。检测到防御点下降时，优先取 `leak_window` 两端附近的画面并保留末帧。用 `screenshot_available` 核对图片是否还在。
- `battle_start`、`leak_time` 和各条记录的 `elapsed_seconds` 都从本阶段执行器启动算起，单位为秒。没有可靠的开战或掉点依据时，对应时间为 `null`。
- `recent_actions` 最多列出最近 6 条 `CopilotAction` 回调的时间、动作和目标。即使未录帧，也可能只看到动作。`actions_total` 是读到的动作总数，摘要省略较早动作或原始记录截断时 `actions_truncated` 为真。帧上的 `nearest_action` 只表示时间最接近的回调，技能是否生效仍需对照画面。

例如 UR-EX-8 突袭中，弹药消耗和随机效果会让演习与实战的残局出现差异。用 `--record-frames 5` 录制，按掉点时间展开复盘。核实部署格后，给 `Skill` 和 `Retreat` 指定 `location`，减少按名字定位带来的 1–2 秒偏差，并为下一波敌人留出时间余量。

## `why` 只读日志事实

CLI 与 MCP 的 `poll` 和 `why` 会对诊断文字中的 UID 脱敏，保留任务号、时间和计数。`poll` 的 `recent_events` 从当前和轮转日志末尾读取最近 12 行，共读取至多 64 KiB。超过 4 KiB 的单行使用省略提示。

`why RUN_ID` 读取该任务、子阶段以及记录的 MAA 调试目录。省略任务号时选择最近一个已记录失败的任务。也可完全脱离设备配置指定目录和时间：

```powershell
python -m maa_agent why --log-dir "<MAA日志目录>" --since 2026-12-03T12:00:00+08:00 --until 2026-12-03T12:03:00+08:00
```

`facts` 给出 `steps`、`tried`、`last_match`、`ocr`、`waits`、`screencap_failures`、错误与任务链事件，每项附来源。时间使用完整日期，跨午夜的等待仍按完整时间差计算。最多保留 16 MiB 待分析窗口内容；`truncated` 与 `logs[].tail_only` 表示保留覆盖范围。缺少时间标记的旧回调按所属任务文件呈现。

事实抽取保持原有文本含义，原因分析由 Agent 结合画面完成。例如，超时现场出现视频资源下载弹窗时，应按弹窗事实处理，而非仅凭 `wait_until_start` 推断为剧情卡住。

## 低频战斗帧复盘

`--record-frames SECONDS` 在执行期间低频截图，间隔至少两秒，适用于 `advance-stage`、`advance-chain` 和 `run-copilot`。默认保持关闭，按需要选择五至十秒。

连推时先用 `poll` 找到具体关卡的子任务号。以下示例中的 `RUN_ID` 是单关任务号。演习和实战分别计时，`run-copilot` 的单次录制使用 `--phase root`。

```powershell
# 从执行器启动开始计时，先找出要看的片段
python -m maa_agent review-battle-frames RUN_ID --phase practice --limit 8

# 从首次稳定看到战斗界面算起，查看前 30 秒
python -m maa_agent review-battle-frames RUN_ID --phase practice --time-base battle --until 30

# 查看第一次防御点下降前 6 秒到后 4 秒
python -m maa_agent review-battle-frames RUN_ID --phase practice --time-base leak --since -6 --until 4
```

默认时间从执行器启动算起，包含编队和剧情。所有时间都按实际过去的秒数计算，游戏加速和暂停会影响画面进度。查询只读本地记录，按窗口均匀抽样。`frames_total` 是窗口内的记录数，图片是否还在看 `screenshot_available`。

- `timelines.practice` 和 `timelines.real` 分别列出演习和实战的时间依据。连续两帧出现战斗界面，才把第一帧记为 `battle_start`。
- 防御点先要连续两帧读数一致。首次读到更低的值后，下一帧持平或继续下降才确认掉点。若第 6 秒仍为 3 点，第 8 秒首次看到 2 点，第 10 秒为 2 点或 1 点，`leak_window` 为 `[6, 8]`，查询以第 8 秒为零点。右侧的 `× -N` 表示损失量。具体原因要看截图。
- 每帧的 `nearest_action` 来自同一执行窗口内的作业动作回调。`delta_seconds` 为负表示回调早于截图。回调本身无法证明部署或技能生效。缺少回调时返回 `null`，记录不完整时查看 `actions_truncated`。

每帧的 `phase` 与 `timelines` 中的键一致。根目录录制用 `root`，读取旧版输出的脚本请把对 `.` 的判断改为 `root`。多层目录统一用 `/` 分隔。

旧记录或画面读不清时，仍可用默认时间查看。按开战或掉点时间查询时，`phases_without_anchor` 会列出缺少依据的阶段。全部缺失会返回退出码 2。也可对照截图手动指定时间，两项都用执行器启动后的秒数，只影响本次查询。多段录制需要同时选定 `--phase`。

```powershell
python -m maa_agent review-battle-frames RUN_ID --phase real --battle-start 21 --leak-at 84 --time-base leak --since -6 --until 4
```

## 先查地图、敌人与射程，再改部署

首次使用主动拉取数据，或导入已有 ArknightsGameData：

```powershell
python -m maa_agent intel sync
python -m maa_agent intel sync --resume
python -m maa_agent intel sync --from "<ArknightsGameData目录>"
python -m maa_agent intel stage 1-7 --stage-id main_01-07
python -m maa_agent copilot lint data/copilots/1-7.json --intel data/game-data/intel/main_01-07.json
```

首次联网直接同步。如果中途断网，追加 `--resume` 可跳过来源和 SHA-256 均与上次成功下载一致的表。需要最新数据时省略该参数，服务器提供 ETag 时会先询问文件是否改变。`--from` 从本地导入，不与 `--resume` 同用。`tables[].retrieval` 区分 `downloaded`、`resumed`、`not_modified` 和 `local`。

游戏表和 PRTS 干员目录请求支持 gzip，网络中断和临时服务错误最多尝试三次。直连受限时可给 `config/agent.toml` 设置 `mirror_prefix = "https://mirror.example/"`，替换为你信任的 HTTPS 代理。它会收到完整的公开源 URL，不会收到账号和本地文件。只在需要时设置，详见[配置说明](./configuration.md)。

数据源是 [Kengxxiao/ArknightsGameData](https://github.com/Kengxxiao/ArknightsGameData)，保存于本地 `data/game-data/`；可通过 `MAA_AGENT_GAME_DATA_DIR`、`config/agent.toml` 的 `game_data_dir` 或 `--game-data` 指定其他位置。`sources.json` 记录下载来源和时间。表数据覆盖干员、基础与技能射程、关卡、区域、敌人、物品、合成配方、升级费用与模组。养成表供[离线计算材料](./training.md#先在本地算材料)使用。

`intel stage` 的完整文件包含地块、路线检查点、原始波次、敌人数据库属性与关卡覆盖项、关卡规则和预设。敌人覆盖项单独保留，便于 Agent 核对当前关卡机制。重复代号通过 `--activity` / `--stage-id` 选择；读取已有单关缓存，更新时显式加 `--refresh`。

`intel stage` 默认输出尺寸、地面和高台格数、路线与波次数、敌人和特殊机制摘要。两用格计在 `tiles.deployable.both`，不会重复计入其他两类。`file` 指向完整地图 JSON，供后续 `lint --intel` 使用。要在终端查看完整地图，加 `--full`。

`copilot lint --intel` 校验关卡绑定、坐标范围、地面/高台/两用地块和朝向。干员组按候选逐一检查；候选站位各异时提示核对具体选择。角色类型明确的召唤物与装置单独标记。默认 `lint` 也会使用本地已生成的同关情报。

射程输出保留各阶段及所选技能的可能覆盖格。路线目前提供检查点，技能、天赋和时序还会改变覆盖，因此零交集作为演习前提示；确定的地块与坐标错误计入失败。仅校验旧格式的作业继续沿用原有入口。

## 搜索与账号差距分开表达

`copilot search` 用本地 `Arknights-Tile-Pos/overview.json` 核对关卡，再联网查询 PRTS。只要有地图索引，就无需启动模拟器或配置 ADB。可以把 `resource_dir` 指向含该索引的资源目录，或沿用 maa-cli 的资源配置。

```powershell
python -m maa_agent copilot search "能天使 模组 4-3" --account current
python -m maa_agent copilot search 4-3 --keyword "模组" --account current --owned-only
python -m maa_agent copilot lint data/copilots/4-3.json --account current
python -m maa_agent copilot strip data/copilots/original.json --output data/copilots/practice.json
```

`copilot search` 默认保留候选顺序、作业编号、备注预览和账号缺口。`doc_truncated` 标记缩短的备注。`truncated` 为真时还有候选或错误未展开。`file` 指向本机缓存 `last-copilot-search.json`，下一次摘要检索会替换它。需要长期保留某份作业时用 `copilot fetch ID`。

需要完整 JSON 的脚本可对这两条命令加 `--full`，或在 `config/agent.toml` 写入 `full_output = true`。环境变量和 `.env` 使用 `MAA_AGENT_FULL_OUTPUT=1`。显式传 `--compact` 可以恢复摘要。完整字段始终保留在本地文件或 `--full` 输出里。

联合检索把文字交给 PRTS `document` 过滤，关卡内部编号继续精确绑定。格式变化以 `upstream_format` 报告，零结果与读取失败分开呈现。

账号结果包含 `band`：`ready`（已核对满足）、`unchecked`（含待核对项或作者省略要求）、`train`（存在已知练度差距）、`borrow_candidate`（一个席位可评估助战）与 `missing`。同时返回缺员、差距、未知项和干员组优选候选。助战提示表示选项，实际执行继续沿用用户授权与默认关闭策略。

搜索和本地 `lint --account` 共用同一套核对规则。作业要求技能等级 8 到 10 时，按所选技能的专精判断。未指定技能序号或填 0 时保留未知。模组编号 1 到 5 对应 X、Y、A、D、B，短代号 `X` 和完整代号 `ABC-X` 都按 X 分支检查。作业另有 `requirements.module_level` 时，用它核对最低等级。缺少该分支的记录、短代号与完整代号读数冲突时，都需要[补查干员](farming-and-inspection.md#按作业要求补查干员)。检查只给出选择作业的依据，实际装备和通关情况仍需核实。

明确允许借助战时，Copilot 入口可加 `--borrow-missing`，例如：

```powershell
python -m maa_agent run-copilot data/copilots/clear.json --expected-stage DS-EX-8 --borrow-missing --sync
```

该选项使用 Core 的自动编队和“仅缺一名时补助战”模式，技能取自作业要求。`advance-stage`、`advance-chain` 及清单项同样支持 `borrow_missing`。多名缺员继续要求调整方案；已有手动助战与 `--no-formation --from-formation` 用法保持兼容。授权借助战与保存代理分别作为两种目标，录代理与信赖刷本选择自有干员方案。

## 保存代理是单独的覆盖选择

结算页出现保存代理问题时，默认保留页面并返回退出码 3，`next` 为 `save-auto-deploy`。三星结果仍按已识别星级保留。用户明确同意覆盖后，直接处理现有弹窗：

```powershell
python -m maa_agent save-auto-deploy
```

也可在本次 `run-copilot`、`advance-stage` 或 `advance-chain` 开始时加 `--save-auto-deploy`，授权处理该流程中实际出现的保存确认；清单字段名为 `save_auto_deploy`。确认点先核对正文与区域，点击后等待弹窗消失；授权仅针对保存选择，代理的实际可用性仍看关卡界面。借助战许可与该保存选项互斥，普通路径保持原行为。待选择的任务应处理已有结算页，再决定后续操作。

本地角色表将召唤物/装置识别为系统实体，持有筛选跳过这些实体的缺员计算。缺少角色表时继续按原有持有证据展示，运行 `intel sync` 后获得更完整分类。`strip` 生成独立副本并记录移除的作者要求，原作业保留，适配后的通过能力由演习确认。

## 老活动采用独立导航阶段

```powershell
python -m maa_agent navigate OF-1 --event "火蓝之心" --startup
python -m maa_agent advance-stage OF-1 data/copilots/OF-1.json --event "火蓝之心" --startup
python -m maa_agent advance-chain data/plans/old-event.json --navigation data/plans/event-route.json --startup
```

流程分为原生 `StartUp` → 原生会话 `AsstStop` / 关闭 → 自导航 → 当前关卡核对 → Copilot。旧活动常见入口走终端、曲谱、乐章收录、活动名与进入活动；UI 文字需逐步确认。入口布局各异时使用本地 route，连推首关使用全局 route，也可在某一清单项单独配置 `navigation` / `event`。

route 使用 JSON 数组，支持 `home`、`clickword`、`click`、`swipe`。坐标与 `ui batch` 一致。每个点击/滑动步骤提供 `expect_state` 或 `before` 文字/区域条件，工具先等待匹配画面，再执行一次输入。`timeout` 控制该步骤等待秒数。比如当前页已经确认后，使用如下单步作为完整本地路线的一部分：

```json
[
  {"action": "clickword", "text": "进入活动", "before": [{"text": "进入活动", "roi": [700, 400, 580, 320]}]}
]
```

当前关卡编号和内部地图仍由原有流程核对。已知入口的具体实机效果由后续使用验证；其他布局先观察再补充路线。

`stage CODE` 只在当前章节或活动地图内找关卡。从首页、活动普通图切 EX 图时，先观察入口并使用已有 `navigate CODE --route FILE` 或 `--navigation` 路线，再调用 `stage` 或刷本。路线描述当前布局，入口含义由调用者按实机确认。

## 在账号扫描边界核对货币

```powershell
python -m maa_agent sync-account --account current
python -m maa_agent guard record --account current
# 后续完整账号同步会自动核对已启用的账号
python -m maa_agent sync-account --account current
python -m maa_agent guard status
```

`guard record` 要求完整、新鲜的 Depot 源石/合成玉整数读数。`guard check` 与更晚的观察比较；超出明确额度的减少会写入用户级停止标记，后续控制任务在取设备锁时停止。纯观察、日志读取继续可用。

手动检查可提供 `--allow-originite N` / `--allow-orundum N` 一次性额度，使用前取得用户相应消费授权。库存读数缺项、时间相同或缩略读数需要补充实机证据。出现差异时先核对顶栏，用户认可后执行 `guard acknowledge --reason ...`。

对账点是完整库存观察，持续战斗期间的消耗约束仍由原生零药零石参数执行。需要更密集核对时，在阶段之间安排完整扫描。

## 设计来源与取舍

- [MaaPilot](https://github.com/mansicer/MaaPilot) 提供了错误取证、作业要求剥离、系统实体分类和[按需核对干员详情](https://github.com/mansicer/MaaPilot/pull/66)的思路。
- [arknights-auto-try](https://github.com/github19155/arknights-auto-try) 提供了地图、射程情报和[按战斗时间复盘](https://github.com/github19155/arknights-auto-try/blob/a02b51e048aa78846b4f7363861156f06df077b2/src/engine/battle_review.py#L151-L177)的思路。
- [MAA-PRTS](https://github.com/OriginiumLab/MAA-PRTS) 提供了联合查询、账号缺口分档、独立导航、[提前检查关卡](https://github.com/OriginiumLab/MAA-PRTS/pull/188)和[逐关报告进度](https://github.com/OriginiumLab/MAA-PRTS/pull/194)的思路。

代码按现有 JSON CLI 独立实现，共享既有锁、任务通道、取消和容量管理。父进程继续持锁，原生子进程通过既有任务通道工作；截图/OCR 连接关闭输入服务。新增 MCP 服务留待明确协议客户端场景。

独立截图线程、历史窗口定位、当前推进与动态 UI 的完整用法见 [长挂与动态巡检](long-run-and-ui.md)。
