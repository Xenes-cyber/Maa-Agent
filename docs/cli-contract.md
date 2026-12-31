# CLI JSON 速查

使用 `maa-agent 命令` 或 `python -m maa_agent 命令`。普通命令在标准输出写一个 UTF-8 JSON 对象，`ui session` 按行读写 JSON。可用 `--help` 查看输入参数。下表列出判断结果常用的字段，字段可能随任务阶段和证据是否齐全而缺省。

`maa-agent --version`、`python -m maa_agent --version` 和 `-V` 直接输出 `maa-agent` 与当前版本号，退出码为 0，无需设备配置。与 `--help` 相同，输出为纯文本。

## 机器可读契约

运行 `maa-agent schema` 列出名称，`maa-agent schema poll` 等命令直接输出独立的 [JSON Schema Draft 2020-12](https://json-schema.org/draft/2020-12)，无需账号、模拟器和联网。普通命令的附加证据字段允许扩展。`schema` 不需要安装验证库。

| 用途 | 契约名称 |
| --- | --- |
| 养成预算、执行输入 | `training-plan`、`raise-plan`。预算可用顶层 `modules`，执行需要完整步骤 |
| 连推、导航输入 | `manifest`、`route` |
| 任务和观察输出 | `result`、`poll`、`daemon-status`、`handoff`、`observe`、`error`。`observe` 包含可选的 [MCP 图片信息](agent-integration.md#只看关心的区域) |
| 只读账号核验 | `verify-uid` 只接受契约列出的字段。`observed_uid_masked` 和 `expected_uid_masked` 只显示首尾各两位，未知时为 `null`。`game_input` 固定为 `false` |
| 巡检队列、整队匹配与可选演习 | `inspect-missing`、`copilot-match`，兼容完整记录与终端摘要 |
| 养成预算与默认战斗摘要 | `plan-training`、`intel-stage`、`copilot-search` |
| 消耗预览 | `spending-preview`。确认必需时返回 `confirmation_token` 和 `expires_in_seconds` |

以下示例使用可选的 `jsonschema` 校验已保存的查询结果。把 `poll.json` 换成实际文件。旧记录缺字段时应保留原文并重新核对。

```python
import json
import subprocess
from pathlib import Path
from jsonschema import Draft202012Validator

schema = json.loads(subprocess.check_output(["maa-agent", "schema", "poll"]))
result = json.loads(Path("poll.json").read_text(encoding="utf-8-sig"))
Draft202012Validator(schema).validate(result)
```

`poll` 的 `settlements` 是逐局记录数组。`daemon status` 的 `settlements` 是摘要对象，用 `completed_runs` 读结算次数，用 `last_settlement` 读最近一局。

结构校验通过后仍要用 `advance-chain --check-only` 核对地图和作业，按原流程核对屏幕文字、区域边界、账号与消耗授权。游戏胜负也要单独判断。排障时，真实异常优先使用业务错误类型，旧记录只按已知错误标识识别，路径或 OCR 中的同名词不会改变退出码。

## 消耗预览与旧脚本迁移

`raise-operator` 和 `level-operator` 必须先预览。普通 `daily` 继续接受原命令。使用自定义日常文件时，先运行 `maa-agent daily FILE --dry-run`，检查实际启用的任务。省略 `FILE` 时也会检查本机的 `config/tasks/daily-no-fight.json`。

| 结果 | Agent 接下来要做的事 |
| --- | --- |
| `game_input=false`、`confirmation_required=false` | 核对 `changes`，按用户授权执行普通日常。预览本身不会领取或采购 |
| `confirmation_required=true` | 展示账号、整批操作、`estimate` 的成本和未知项或 `risks` 的公招风险。收到用户对此清单的同意后，将 `--dry-run` 改为 `--confirm TOKEN`，其他参数保持一致 |
| 退出码 `3` 且 `next=preview_and_ask_user` | 停止执行，重新预览并询问。不要循环重试、自动代签或绕过审批 |

`TOKEN` 是这次 `confirmation_token` 的值。令牌有效五分钟，提交一次就失效，设备初始化失败也一样。计划、账号、可读取的连接档案或预算变化会使核对失败。详见[养成示例](training.md#执行前确认消耗)。

内置公招选取四星词条，自动确认三星和四星，次数上限为四，不加急。已启用的 `Recruit` 存在以下任一情况时要求确认。

- `select` 或 `confirm` 包含三星、四星以外的等级，或不是可明确核对的整数数组。
- 次数缺失、无效，或整份计划累计超过四次。
- 使用加急、关闭机械保留，或显式的 `preserve_tags` 未保留“支援机械”。

`risks[].task_index` 从 0 开始，对应 `changes` 的实际顺序。累计风险按整份计划报告。上游 [Recruit 参数](https://docs.maa.plus/zh-cn/protocol/integration.html) 中的 `confirm` 只配置自动确认的星级。离线预览无法知道当前槽位的词条，不能保证现场识别结果。日常采购也可能花信用点。

## 先判断调用，再判断任务

1. 保存退出码，解析整个 JSON。失败时先看 `error_code`、`error` 和 `next`。
2. 长任务保存 `run_id`。`executor` 为 `queued`、`starting` 或 `running` 时可继续 `poll`。看到 `completed` 仍要检查目标字段。
3. 核对下表里的游戏结果。`null`、缺字段或 `unknown` 都代表证据不足。涉及继续消耗资源的动作要先核对现场。

例如，`poll RUN_ID` 退出码为 `0`，返回值包含以下字段时，查询成功，但该场战斗失败。

```json
{"executor":"completed","game_result":"failed"}
```

`poll` 中的 `error_code` 描述所查询的任务。`poll` 和 `support-bundle` 优先使用任务或原生执行记录中已有的错误码。旧记录缺少错误码时，两者会根据 `timed_out` 或保存的错误文本推断类别，不改写 `result.json`。只有游戏失败、没有执行错误时，`poll` 不补错误码。排障包只输出已知类别，缺少依据时显示 `unknown`。遇到输入结果未确认的 `intervention_required` 时先重新观察现场。

| 命令与输入 | 重点字段 | 如何判断 |
| --- | --- | --- |
| `setup --detect` | `selected`、`missing`、`ambiguous`、`can_write` | 确认目标和路径后才用 `setup --write`，看 `written` |
| `doctor [--observe]` | `ok`、`checks[].status`、`checks[].fix` | 检查失败项，观察检查可能跳过 |
| `observe [--no-save] [--compact\|--full]` | `state`、`screenshot`、`observed_at` | 默认与 `--compact` 省略原始 OCR/模板明细，`--full` 取完整识别信息；观察不会移交设备控制权 |
| `verify-uid [--account KEY] [--uid-roi X,Y,W,H]` | `status`、`can_write`、`reason`、`binding_source` | 只读核对首页 UID。仅 `matched` 且 `can_write=true`、无错误时退出 `0`。`mismatch`、`occluded`、`missing`、`wrong_page`、`unbound` 和识别异常均退出 `3`，请[核对首页和档案绑定](farming-and-inspection.md#核对首页账号) |
| `sync-account [--account KEY]` | `executor`、`uid_verification.before`、`uid_verification.after` | 已绑定档案在扫描前和发布前核对同一绑定，核验包含读取货币的首页原帧。核验失败或识别异常时保留原档案，退出 `3`。未绑定旧档案省略 `uid_verification` |
| `runs --active`、`poll RUN_ID` | `runs[].run_id`、`hidden_stale`、`executor`、`handoff.next` | 活跃列表默认隐藏已确认退出的进程，`--include-stale` 可查遗留记录。历史截图先看 `handoff.last_observation.screenshot_available` |
| `copilot search CODE`、`intel stage CODE` | `file`、`truncated`、`candidate_count` 或 `wave_count` | 读取摘要后再按需取完整数据，见下方迁移方法 |
| `inspect-missing --dry-run` | `status`、`pending`、`deferred` | 按字段确认名单。实际执行后用 `run_id` 续跑，`incomplete` 表示仍有缺项 |
| `copilot match CODE` | `status`、`inspection_needed`、`candidates[].file`、`report_file` | 命令成功可能没有合适队伍。`matched` 只表示已生成独立副本，查看 `replacements` 和 `practice_blockers` |
| `copilot match CODE --practice` | `executor`、`game_result`、`practice.attempts`、`practice.successful_file` | 只有演习结算确认三星才返回成功文件，不代表实战通关 |
| `copilot lint FILE --account KEY` | `valid`、`account.band`、`account.inspection_needed` | 缺练度证据时按名单补查 |
| `copilot adapt FILE --output NEW` | `file`、`changes`、`valid` | 逐项检查换人和调轴结果，先演习 |
| `advance-chain FILE --check-only` | `valid`、`stages[].status`、`stages[].issues` | `blocked` 先修正，`needs_confirmation` 先消除关卡歧义 |
| `advance-stage CODE FILE` | `practice.game_result`、`real.game_result`、`game_result`、`sandbox` | 实战三星以实战结算 `full_clear` 为依据；`--sandbox` 支持沙盘推演选词条、`已得分` 跳过与直退地图失败判定；`--borrow-operator NAME` 强制助战替换已有低练干员 |
| `advance-chain FILE` | `progress.current`、`progress.stages`、`completed` | 从中途开始时仅指选中后缀。复盘要使用关卡子任务号 |
| 单关或连推在演习阶段未满三星 | `practice_diagnosis.practice_result`、`practice_diagnosis.recent_actions` | 即使未录帧也返回演习结果。缺少回调时动作列表为 `[]`，不会进入实战 |
| `fight CODE --times N` | `progress.goal_status`、`progress.completed_times`、`progress.drops` | `reached` 代表达到次数或任一掉落目标，逐项检查实际掉落 |
| `daemon status RUN_ID` | `process_alive`、`progress`、`settlements.completed_runs` | 分开看进程、推进和结算次数。肉鸽通关还要查结算的 `game_pass` |
| `plan-training PLAN --account KEY` | `status`、`shortages`、`crafts`、`experience`、`lmd` | [离线估算](./training.md#先在本地算材料)可用顶层 `modules`。`unresolved` 有待核对项，`precision_limited` 提示精度限制 |
| `raise-operator PLAN --confirm TOKEN` | `training_status`、`pending`、`verified` | `waiting_for_training` 仍在训练，批量读取 `operators[]` |
| `poll RUN_ID [--wait N] [--full\|--compact]` | `executor`、`game_result`、`handoff.evidence` | 默认读取精简 `result.json`，`--full` 自动拼回 `ocr_raw.json` 原始识别框体 |
| `cancel RUN_ID [--exit-battle] [--expected-stage CODE]` | `executor`、`exit_verified`、`stage.stage_verified` | 加 `--exit-battle` 可一步完成停任务、放弃当前战斗并可选重开目标关卡 |
| `policy [show\|set\|check\|export]` | `allow_originite_prime`、`auto_deploy_save`、`avoid_operators`、`max_potion_expiry_days` | 固化 0 源石硬锁、自动点 `×` 拒绝代理保存、全局避坑干员与临期药上限 |
| `tap X Y` / `swipe X1 Y1 X2 Y2 [MS]` | `before_state`、`state`、`input_status` | 受控底层坐标操作，支持 `--expect-state`，硬拦截桌面、理智恢复与代理保存弹窗 |
| `ui wait-state STATE [STATE ...]` | `matched`、`state`、`observation` | 只读等待任一指定状态，`--save-last` 可保留命中帧 |
| `why RUN_ID`、`review-battle-frames RUN_ID` | `aligned_timeline.first_life_drop`、`aligned_timeline.pitfalls`、`totals` | 自动输出 `timeline.json`，对齐首次掉血帧、前 10 秒动作及 MaaCore 四类静默坑 |
| `support-bundle RUN_ID` | `file`、`members`、`uploaded` | 本地诊断摘要，解压检查后再自行分享 |

### 首页观察与 UID 核验

`observe` 和 `verify` 的首页截图会遮住博士名下方、旧版左下角及自定义 UID 区域。未指定区域时，使用首页脱敏 ID 标签定位，在同一区域读取两帧原图核验。显式区域、账号绑定区域和设备配置优先。CLI 的 `--no-save --full` 和 MCP 的 `full=true` 同样返回脱敏后的首页文字。

任务留存先对观察记录、匹配结果和错误信息脱敏，再写入阶段 JSON 和 `ocr_raw.json`。开启完整输出也会脱敏。即使没有截图，仍会建立证据目录并保留可用的文字记录。首页图片即使已在留存路径，也会核对 UID 遮挡区域。

`verify-uid` 返回 `matched` 时，`binding_source` 为 `roster` 或 `verified_isolation`，`frames_checked` 至少为 2，`page_states` 至少包含两项且全部为 `home`。识别器或框架报错时，命令返回 `error` 契约，`error_code=intervention_required`，`error` 固定为 `identity_not_verified: uid recognition failed`。同步期间发生同类异常时，对应阶段记录 `status=error`、`reason=uid_recognition_failed` 和 `can_write=false`。两条命令均退出 `3`。命令行区域参数格式有误时退出 `2`。

## 后台提交

`fight`、`farm`、`advance-stage` 和 `advance-chain` 加 `--background` 可返回 `run_id`、`executor: queued`、`host`、`task_name` 和 `next`。完成后的目标字段与前台相同，用 `poll RUN_ID` 读取。后台连推若在提交时未通过预检，直接返回 `valid: false`，不会创建后台任务。详见[短命令终端中的长任务](./workflows.md#短命令终端中的长任务)。

## 等待一次更新

`poll RUN_ID --wait 30` 和 `daemon status RUN_ID --wait 30` 最多等待约 30 秒的状态变化。执行器进入终态、任务推进或结算变化会提前返回。纯时间计数变化不触发返回。省略 `--wait` 或传 `0` 则立即查询，负数和非有限值被拒绝。等待结束只返回当时的快照，查询成功仍为 `0`，不会取消任务或把它标为超时。设备观察和系统调度器查询各自在等待结束后按需执行一次，时间另计。

`daemon status RUN_ID --wait-exit 240` 只等托管进程退出。普通回调、投资和结算变化不提前唤醒。与 `--wait` 互斥，秒数必须为非负有限值。`wait_reason` 可为 `process_exited`、`timeout` 或 `terminal_unverified`。最后一种表示结果已进入终态但无法核实进程身份。查询时间用完时仍返回最新快照，任务不会被取消。

辅助进度记录格式异常时，`progress.status=progress_unavailable`。这不影响已保存的执行器状态和退出等待结果。日志轮转时只列出仍能读取的文件。前台肉鸽的最后一局即使是失败结算，仍按执行器的错误类别返回退出码，`intervention_required` 和 `no_progress` 均为 `3`。

`stale=true` 表示记录仍处于活动状态，但已确认原控制进程退出。此时立即返回 `next=observe_or_verify`，磁盘记录保持原样。`daemon status` 的 `process_alive` 现在可为 `null`，表示尚未取得进程身份或无法核实。若系统计划任务查询不可用，`scheduler.state` 返回 `unavailable`，已保存的执行状态、错误类别和下一步仍可读取。

肉鸽 `poll` 的 `settlements` 仍是已保存的原始结算数组。新字段 `settlement_summary` 与 `daemon status` 的 `settlements` 采用相同格式，包含 `completed_runs`、`last_settlement` 和可用时的 `requested_runs`。运行中已公布的结算也计入汇总。单局通关仍以该局的 `game_pass` 为准。

## 肉鸽战后交接与深入调查

- 模式 1 通过 `investment.count`、`investment.total` 和 `investment.deposit` 分别报告本次投入、任务累计投入和最近一次余额。没有回调时不推断投资成功。原生回调确认达到投资上限或存满时，`goal_status` 分别为 `investment_limit_reached` 和 `investment_full`。 余额无法识别时 `deposit` 为 `null`。预算无法核实时返回 `investment_budget_unverified`，先查实存入量再决定下一步。
- `investment_progress` 记录 `warn_after`、`stop_after`、`last_run_invested`、`consecutive_empty_runs` 和 `warning`。首次确认结算前，`last_run_invested` 为 `null`。连续未确认进账时，`warning` 为 `investment_no_progress`。达到停止阈值后，`executor=stalled`，`goal_status=investment_no_progress`。没有投资回调时不会虚构银行余额。
- `daemon status` 会返回当前 `active_phase`。处于 `sync_recovery` 时正在处理日切，`progress.status` 为 `sync_recovery`。傀影投资结算归位时，`active_phase` 为 `settlement`，`progress.status` 为 `returning_to_lobby`。只有实际核实空闲大厅才会结束归位。
- 傀影模式 1 的 `starts_count` 按任务总局数计算。每批最多新开 10 局，只有在确认空闲大厅后才进入下一批。开局日切中断与余额不确定的处理见[投资保护](./long-run-and-ui.md#傀影分批与零进账保护)。
- 模式 7 可加 `--deep-stop-after N`。达到连续未确认条目推进次数时在结算处停下，报告 `deep_progress_unconfirmed`。`last_failed_stage` 和 `same_stage_failures` 来自本局关卡回调与失败边界。

- `stopped_after_battle` 说明停止原因。`battle_pause.verified` 表示画面已核实。若 `battle_pause.requires_map_return=true`，`battle_pause.next` 为 `return_to_map_before_resume`。先核实原控制器已退出，再按[交接步骤](./long-run-and-ui.md#换班前暂停当前战斗后的窗口)显式恢复。
- 模式 7 的 `poll` 和 `daemon status` 可返回以下字段。计数或提醒变化会唤醒 `--wait`。`max_skipped_rewards` 是单次选择跳过已领奖条目的最高数。`warning` 平时为 `null`。提醒只要求核对调查条件，不会停止任务或改变通关结论。旧记录缺少本字段时无法判断。

```json
{"deep_exploration":{"threshold":3,"consecutive_passes":3,"max_skipped_rewards":4,"warning":"deep_exploration_progress_unconfirmed"}}
```

## 旧脚本迁移

- `intel stage CODE --full` 恢复逐格数据、路线、预设和刷怪波次。默认摘要的 `file` 指向完整地图文件。
- `copilot search CODE --full` 恢复完整备注、候选编队和练度评估。默认摘要的 `file` 会在下次摘要搜索时被替换。若缓存写入失败，`file` 为 `null`，请重试 `--full`。
- `copilot match` 和 `inspect-missing` 也支持 `--compact` 与 `--full`。摘要会限制列表，前者的 `report_file` 保留完整记录，后者的 `--dry-run` 不写文件。`copilot match --full` 每套候选的练度结论见 `account.band`，摘要见 `band`。
- 四个命令都按命令行选项、进程环境、`agent.toml`、`.env` 的顺序读取偏好。环境变量和 `.env` 使用 `MAA_AGENT_FULL_OUTPUT=1`，TOML 使用 `full_output = true`。显式 `--compact` 切回摘要。摘要里的文本可能缩短，`truncated` 主要表示列表省略，完整数据以文件或 `--full` 为准。
- `copilot adapt --replace "甲=乙"` 默认重置换下干员的技能和练度要求。需要旧行为的脚本加 `--keep-operator-settings`。指定二技能用 `甲=乙:2`，详见[换人和微调动作](./workflows.md#换人和微调动作)。

## 退出码

| 码 | 处理方式 |
| --- | --- |
| `0` | 命令或查询完成，结合上表字段判断目标 |
| `1` | 执行、目标或诊断失败，包括一般超时。查看证据 |
| `2` | 参数、作业格式或输入文件有误，检查 `bad_arguments`、`not_found` 等原因 |
| `3` | `intervention_required`，包括重名关卡和无法确认完成的操作。重新观察或明确选择 |
| `4` | `device_busy`，等待当前控制器交出设备 |
| `5` | 环境或上游格式问题，检查依赖、配置、资源和 `upstream_format` |

`poll`、`why`、`observe`、`verify` 和复盘类命令按查询是否成功返回。`cancel` 只请求停止执行器。放弃战斗需要明确授权并另用 `exit-battle`。
