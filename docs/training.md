# 养成目标交给 Agent，执行交给明确计划

晋升、技能升级和专精优先采用已安装 MaaCore 的 `OperProgress`，绕开 maa-cli 对任务类型的覆盖差异。
等级可使用正式目标命令，模组继续使用当前画面生成的步骤；身份、选择值与结果均按实机证据核对。

## 先在本地算材料

已经有账号的干员和仓库记录时，先用 `plan-training` 看缺口。第一次准备游戏数据需要运行 `intel sync` 下载公开数据。也可用 `intel sync --from DIR` 导入 [ArknightsGameData](https://github.com/Kengxxiao/ArknightsGameData) 的本地副本。老版本的关卡数据包仍能导入，`skipped_tables` 列出需要另行补齐的养成表。

```powershell
python -m maa_agent intel sync
python -m maa_agent plan-training docs/examples/raising-plan.json --account current
```

第二条命令完全离线。它只读取本地计划、`roster.json`、`depot.json` 和游戏表，不启动模拟器、不写档案、不消耗材料。用 `--game-data DIR` 可选另一份含 `excel/` 或直接存放表文件的目录。需要 `character_table`、`gamedata_const`、`item_table` 和 `building_data`，计划涉及模组时还需 `uniequip_table`。

`plan-training` 可以直接读取 `raise-operator` 的计划。单人用一个对象，批量用数组，同一干员从上次预计达到的进度继续算。工具会计入晋升前升满级、晋升费用、晋升后从 1 级升级、技能、专精和指定模组各级消耗。

只想知道巫恋升到精二 60 级、二技能专三、模组三级需要多少材料，可以把下面的内容存成 `plan.json`，运行 `python -m maa_agent plan-training plan.json`。只算模组时保留 `operator` 和 `modules` 即可。

```json
{
  "operator": "巫恋",
  "native": {"elite": 2, "skill_level": 7, "skill_mastery": [0, 3, 0]},
  "level": 60,
  "modules": {"UMD-X": 3}
}
```

- 顶层 `modules` 只供离线估算，等级填整数 1 到 3。优先写完整代号。多个分支共用 `X` 等简称时，简称无法指定模组。执行前要移除顶层 `modules`，为模组操作编写经过现场核对的 `steps`。`raise-operator` 发现任一条计划含顶层 `modules` 会在开始前拒绝整批。
- 按**计划开始前**的记录判断。未精二或已知技能低于 7 级时，未记录的专精从 0 算。低于指定模组的解锁门槛时，该模组从 0 算。这些推断只用于预算，不写回账号。
- 如果已到门槛却没有等级记录，或缺少普通技能等级等必要信息，先看 `unresolved`。未列入目标的前置升级不会自动加入预算。
- 上例中，如果巫恋尚未精二且当前普通技能等级未知，目标 `"skill_level": 7` 已满足计划内的专精前置条件。预算会列出专精材料，普通技能升级费用要等核实当前等级后再算。在此之前 `status` 仍为 `incomplete`。

| 需要确认什么 | 读哪个字段 |
| --- | --- |
| 能否据此准备材料 | `status` 为 `incomplete` 时先看 `unresolved`。`shortage` 表示已知缺口，`estimate` 表示精度有限，`covered` 表示现有记录可覆盖材料 |
| 手上材料如何抵扣 | `materials` 按物品 ID 索引。`direct` 是养成本身所需，`required` 还包含合成所需。`credited` 只扣一次库存，`missing` 是合成前的差额 |
| 从哪一步开始加工 | `crafts` 按先原料后成品排序。`batches` 是计划批数，`craftable_now` 是保留直接消耗、按该顺序模拟后现有材料能支付的批数 |
| 最终还要获取什么 | `shortages` 列出按配方拆到底仍需获取的物品数量，`4001` 是龙门币。经验另看 `experience` |
| 需要多少经验和龙门币 | `experience` 将作战记录折成总经验，`lmd` 包含升级、晋升、模组和加工费用。`required` 与 `missing` 按整级预算，`minimum_required` 与 `minimum_missing` 给出对应下界 |

例如目标需要 4 个双芯片，库存有 1 个双芯片、3 个芯片组和 1 个助剂。只需再合成 3 个双芯片，扣除库存后还缺 3 个同职业芯片组和 2 个助剂。批量计划也只共用一份库存。

`precision_limited` 会指出当前等级内已有经验未知、库存取整或龙门币缺读等情况。金额优先采用同一份仓库记录内的精确首页读数。预算忽略副产物、芯片互换、作战记录溢出和基建设施条件，不能证明当前页面可以执行。检查 `roster_at`、`depot_at` 和 `unresolved`，根据最新画面确认账号、训练室、模组任务与资源授权。

## 执行前确认消耗

`plan-training` 只算账。准备真的升级或养成时，先对**可执行计划**加 `--dry-run`。它会检查全部条目，从本机档案和静态表估算费用。预览不连接设备，也不更新账号或创建游戏任务。需要确认时只在本机临时目录登记审批摘要。

1. 核对 `account` 和 `changes`，检查晋升、等级、技能、专精和模组目标。看 `estimate` 里的材料、经验、龙门币和缺口。`unavailable` 表示缺资料，`incomplete` 表示有未确认的事实，均不能按零消耗处理。游戏内的账号和页面仍要单独核实。
2. Agent 要向用户说明目标、预计消耗和不确定项，等用户同意**这份清单**后再执行。把 `--dry-run` 替换为 `--confirm TOKEN`，将 `TOKEN` 换成当前返回的 `confirmation_token`。不要把这两次调用串成自动执行的脚本。
3. 令牌五分钟内只能提交一次。工具在尝试连接设备前就会消费令牌，失败后先检查现场再申请。换本地账号、改目标、改配置档案或预算结果变化时，重新预览并征得同意。未确认时命令退出码为 `3`，`next` 为 `preview_and_ask_user`。

默认保护模式下，`current` 是本地档案名。若游戏中途换号，离线预览无法发现。需要核验设备与 UID 时参照[显式隔离模式](./configuration.md#verified-parallel-control)。令牌只能核对计划并防止重复提交，拿到令牌的终端仍有能力提交。请保留客户端对执行命令的审批。

## 晋升与技能

[养成计划示例](./examples/raising-plan.json) 的目标是将芬晋升到精一、技能提升到 7 级。把示例另存为 `data/plans/fang.json`，按实际目标和库存调整后，在项目根目录运行以下命令。

```powershell
python -m maa_agent raise-operator data/plans/fang.json --account current --dry-run
```

用户核对并批准上述预览后，执行 `python -m maa_agent raise-operator data/plans/fang.json --account current --confirm TOKEN`。这一步会消耗游戏材料。
批量养成可将多个计划对象放入同一 JSON 数组，仍使用相同命令；执行持有同一设备锁，遇到具体失败时停在对应干员。
多个纯原生计划复用同一个批次前台子进程、资源与 ADB 连接。每项结束后，父进程先解释回调与账号写回结果，再提交下一项；失败与取消都结束当前批次。
含等级目标或屏幕步骤的混合批次沿用逐项执行，保持原有页面核验。批次结果的 `native_session` 指向共享原生诊断目录；各项的 `events.jsonl` 与 `native-result.json` 继续保留独立回调和结果。
共享标准输出仍在采集时，单项 `log_capture_complete` 为 `null`；批次结束后的 `session_log_capture_complete` 报告共享日志采集是否完整。连接和空闲回调保留在共享目录的 `connection-events.jsonl`。
可用原生字段为 `elite`（1–2）、`skill_level`（2–7）、`skill_mastery`（三个 0–3 的专精目标）和可选 `role`。
具体支持情况由已安装 Core 的任务参数接口决定，拒绝参数时会提供本地事件路径，原有流程保持可用。
原生晋升链已包含当前阶段升满级。单独等级目标由包装层的 `level-operator` 或计划顶层 `level` 执行，模组继续使用下方步骤计划。

## 直接指定等级

在满级和指定等级中选一个目标。只运行对应的预览，按[消耗确认流程](#执行前确认消耗)获得同意后再提交。

```powershell
python -m maa_agent level-operator 巫恋 --to max --dry-run
python -m maa_agent level-operator 巫恋 --to 60 --dry-run
```

计划也可组合 `"native": {"elite": 1}` 与顶层 `"level": 70`：先由原生链升满并晋升，再确认精一 Lv70。数字目标通过滚轮相邻数字逐级点选；左侧目标值和滚轮中心存在时共同核对，连续三帧稳定后才确认。旧 `steps` 计划继续可用。

选级页的“确定”和扣费页的“提升等级”分别定位。两个确认点都使用新观察核对目标；第一处按钮待确认时保留现场。当前实际等级与面板预选等级分别解释，只有实际等级达标才返回 `already_satisfied`。执行后保留最新观察与已提交升级标记，供后续核对。

两处读数出现冲突时，工具会在同一帧分别复读目标等级和滚轮中心。只有两处复读都指向目标等级，才会继续确认；空白或单侧读数会暂停操作。

完整细节见 [长挂与精确养成](field-workflows.md)。

## 精确等级和模组

Agent 先用 `observe --full` 或 `ui shot` 查看当前干员详情和操作面板，再编写 `steps` 数组。
每个步骤包含：

- `kind`：`level`、`skill` 或 `module`。
- `target`：明确目标值，例如等级 60 或模组等级 3。
- `module`：模组步骤指定具体代号，例如 `X`、`Y` 或画面上的完整代码。
- `before`：操作前应出现的精确文字和区域。
- `action`：一次 `Click` 或 `Swipe`，坐标格式沿用 [作业动作协议](copilot-actions.md)。
- `selected`：确认消耗前应出现的文字和区域，必须含精确目标数值；模组步骤还须包含模组代号。
- `confirm`：页面核对通过后执行的确认动作。
- `after`：执行后的精确目标文字和区域。

每个文字条件格式为 `{"text": "60", "roi": [x, y, width, height]}`。目标数值与模组代号条件必须使用默认的 `match: exact`；`any_of` 只能包含同一目标值。等级目标为 1–90，技能为 1–7，模组为 0–3。区域和动作坐标由当前 1280×720 游戏截图确定。
顶层 `identity_roi` 可指定详情页干员名区域，默认 `[0, 380, 550, 300]`；每一步开始前都精确核对 `operator`。
全屏识别含 L2D 噪点时，会在该区域重新截图识别，并补充高对比识别；完整姓名优先作为身份依据。
同一行相邻的姓名片段按全名核对。例如“耀骑士”和“临光”连读时，仅能确认“耀骑士临光”。
姓名复核还会裁切放大、拉伸对比度、反色并增强细笔画。`level-operator` 本次原生定位成功后，若完整姓名仍待识别，可用详情页分支与该分支内独有的天赋名交叉确认；依据来自本地干员静态表与已同步目录，结果写入 `identity`。`--from-current` 和普通屏幕步骤继续核对完整姓名。
列表选卡、进入详情、选择具体模组可由 Agent 先通过共享设备锁的 `ui clickword` / `ui click` / `ui swipe` 完成。

选择值超过目标时会停在确认之前。例如目标 60，画面选到 61，条件检查即报告差异，由 Agent 调整选择。
页面未知或出现意外跳转时，检查具体失败条件和截图，再更新步骤。
使用当前画面生成计划，代替跨账号、跨布局复用历史固定坐标。

## 结果与账号事实

用户维护的 `raising-plan.md` 及既有规划文件保持原内容。实际执行计划写入任务目录的 `plan.json`，账号目录仅更新 `last-training-plan.json`。
执行结果和关键完成回调保存在 `data/runs/`；图片与诊断日志分别按独立容量额度保留。
原生回调明确确认的值、步骤前后核对通过的值才更新账号档案。执行中途失败时，已确认部分与剩余目标分别保留。
专精回调中的 `Completed` 与 `PrerequisiteTraining` 都按训练启动处理，返回 `pending` 与 `waiting_for_training`，账号专精事实继续保留已观察值。
MAA 6.20.1 在启动目标级专精时也会返回 `Completed`；实际等级在训练结束后再确认。重新执行同一目标，若返回 `AlreadySatisfied`，才将该次观察到的专精值写回档案。
多技能目标按逐技能回调合并。`mastery_progress` 中的 `verified` 表示已确认达标，`training` 表示本级正在训练，`deferred` 表示等待训练室释放后的后续目标；各项保留技能编号、目标值和本次启动等级。
`sync-account` 更新拥有、精英阶段、等级与库存，保留已有人工确认的技能、专精和模组字段。

模组的解锁等级与当前装备分别核对。解锁后检查编队卡片和分支面板，按本次目标将 `ORIG` 切换为所需模块（例如 `SOC X`），再确认实际上场配置。`modules` 记录已核验的模组等级；装备状态以当前画面为依据。

本地 JSON 读取统一接受 UTF-8 BOM，写入统一使用纯 UTF-8。游戏执行终态先写入 `result.json`，账号刷新单独返回 `account_update`。
账号刷新失败时保留 `executor`、`verified`、`confirmed_facts` 与步骤证据；修复账号文件后按已确认事实补录，已完成的游戏操作继续视为完成。
Windows 下短暂读取共享冲突会在原子替换阶段限时重试；持续权限问题仍明确返回错误，已有 JSON 内容保留。
`verified` 表示目标已满足。晋升和通用技能的 `AlreadySatisfied` 保留已有精确值；其 `Completed` 记录明确完成值。晋升成功时等级按游戏规则回到 1，后续已核对的等级操作可继续更新。
专精的 `AlreadySatisfied` 携带该技能当前观察值；专精的训练启动回调仅记录进行中状态。每个回调先独立解释，再汇总结果，因此计划字段顺序和后续失败都保留已确认的升级成果。
原生专精计划中的 `0` 表示该技能维持现状；回写时保留该位置原有值。实际巡检确认专精为零时，可通过补录入口记录精确的零。

巡检补录使用 `record-operator NAME --facts FILE --evidence PATH --account current`。事实文件可含 `skill_level`、三项 `masteries` 和模组代号映射 `modules`；专精数组中的 `null` 保留对应旧值。
具体命令、批量截图和部分字段合并示例见 [刷材料与批量巡检](farming-and-inspection.md)。
既有专精记录请结合近期详情页核对，再用该补录入口更新；`sync-account` 继续保留专精字段，手工养成清单也继续保留原内容。

## 查询与取消养成

单个和批量养成都创建 `request.json`、`result.json` 与 `run_id`。运行期间可从 `data/runs/` 对应任务的结果文件取得 ID，在另一个终端运行：

```powershell
python -m maa_agent poll RUN_ID
python -m maa_agent cancel RUN_ID
```

单个任务的取消传递到原生子进程；批量任务的取消同时结束当前执行器并停止后续干员。批次中的单个干员也有独立 ID，取消该项同样结束当前批次。
取消保留已确认的游戏操作和正在进行的专精；游戏内训练继续按游戏计时。`executor: cancelled` 表示控制器已结束，账号事实由已有完成证据更新。

接口依据：官方 [OperProgressTask](https://github.com/MaaAssistantArknights/MaaAssistantArknights/blob/dev-v2/src/MaaCore/Task/Interface/OperProgressTask.cpp)、[6.20.1 专精启动及回调](https://github.com/MaaAssistantArknights/MaaAssistantArknights/blob/v6.20.1/src/MaaCore/Task/OperProgress/OperProgressProcessTask.cpp#L609-L651) 和 [Python C API 绑定](https://github.com/MaaAssistantArknights/MaaAssistantArknights/blob/dev-v2/src/Python/asst/asst.py)。
本分支的离线检查覆盖参数与控制流程；真实游戏中的任务支持范围以所用 Core、资源和页面识别结果为准。

## 精二前先检查双芯片成品

库存双芯片为零且芯片组、助剂充足时，先按晋升目标计算合成数量，再到制造站合成双芯片。当前实跑观察为每个约一秒；以游戏完成提示和实际库存核对产物。四个双芯片对应八个芯片组及四份助剂，已有双芯片成品计入需求。

切换配方前记下该制造站原配方，领取双芯片后恢复原配方（例如中级作战记录），再执行晋升并同步账号。此流程由操作者或带视觉条件的 `ui session` 完成，`raise-operator` 继续执行明确的养成目标。
