# 肉鸽长挂、精确升级与账号对账

## 跨会话继续同一托管任务

首次切换时，先由原控制会话在适当节点结束直接启动的 `maa.exe`。下列命令从项目根目录运行，使用 [JieGarden 托管示例](./examples/roguelike-jiegarden.json) 继续已有对局。

```powershell
python -m maa_agent daemon start docs/examples/roguelike-jiegarden.json --resume
```

返回 `run_id` 后，可在任意新会话查询或停止：

```powershell
python -m maa_agent daemon status RUN_ID
python -m maa_agent daemon stop RUN_ID --after-current
python -m maa_agent daemon stop RUN_ID --after-battle
python -m maa_agent daemon stop RUN_ID
```

`start` 注册当前 Windows 用户的计划任务，使用项目 `pythonw.exe` 在后台执行。任务由 Windows Task Scheduler 托管，脱离原终端的 Job Object 生命周期。Windows 用户保持登录时，切换 Agent 会话和关闭启动命令均可继续运行；注销 Windows 的场景需另行安排模拟器与交互会话。

`daemon-state.json` 保存 `pid`、进程创建时间、`start_time` 与任务摘要；`status` 同时显示进程身份、计划任务状态和执行结果。状态按进程创建时间核对，避免将复用的 PID 当成原工作进程。`stop` 写入取消标记，等待原生执行器停止后移除对应计划任务；等待超时会保留取消请求并报告待处理状态。界园对局本身继续保留，撤退和放弃由用户另行决定。

启动参数中的路径与项目级环境配置随托管请求保留。默认托管期限为七天，可用 `--timeout SECONDS` 调整。受管命令继续使用用户级设备锁，既有外部 MAA 控制器需要先交出设备。

## 保留现有肉鸽对局与本局结束即停

前台执行可以直接使用：

```powershell
python -m maa_agent roguelike docs/examples/roguelike-jiegarden.json --resume --stop-after-current
python -m maa_agent roguelike --run-id RUN_ID --stop-after-current
```

当前包装支持原生 `mode: 0 / 6 / 7`，对应常规探索、月度小队类目标与深入调查类目标。`--resume` 省略 `StartUp`，使用独立资源覆盖层优先识别继续探索、战斗后奖励和结算；放弃路径改为停止控制器，当前阶段的新开局次数设为零。已有一局处理完毕后，若目标次数尚有剩余且尚未请求结束，再用普通任务接续后续探索。任务文件中的模式、迭代条件和难度继续原样使用；`--mode 6` 或 `--mode 7` 可显式覆盖文件中的模式。各模式的边界事实与目标完成含义见 [长挂与动态巡检](long-run-and-ui.md#托管月度小队与深入调查)。

覆盖层保存在任务目录，正式 MAA 资源保持原内容。资源格式与预期有差异时先报告 `upstream_format`，保留当前游戏页面。需要从关闭的游戏开始新任务时显式加 `--startup`。

原生 `RoguelikeSettlement` 与 `RoguelikeSettlementTask` 完成回调触发结算边界停止，控制循环按约 50 毫秒检查，避开日志轮询与剧情 OCR 延迟。`stopped_after_current` 表示执行器按该请求结束；是否通关另看结算的 `game_pass`。`daemon stop --after-current` 与普通 `roguelike --run-id` 均可给运行中的受管任务追加请求。

新开局先核对画面，已有探索用同一目标文件加 `--resume`；战中接管先安排战后暂停。`--after-battle` 以单场战斗结束回调与只读画面核对交接点，`--after-current` 等整局探索结束。`armed` 为待执行请求，结合 `daemon status` 的进程与 `battle_pause.verified` 确认交接。若 `battle_pause.requires_map_return` 为真，先按[编队页交接步骤](long-run-and-ui.md#换班前暂停当前战斗后的窗口)核实返回地图。结算与访谈收录收尾使用 `recover --goal settlement --theme THEME`；跨日待收尾可提供 `--from-run RUN_ID`。详情见 [长挂与交接](long-run-and-ui.md)。

## 用目标等级代替坐标计划

```powershell
python -m maa_agent level-operator 巫恋 --to max --account current --dry-run
python -m maa_agent level-operator 巫恋 --to 60 --account current --dry-run
```

只预览一个目标。按[消耗确认流程](./training.md#执行前确认消耗)提交后，命令先借助原生 `OperProgress` 的定位能力打开完整干员名对应的详情页，再核对身份、当前阶段及等级面板。MAX 与目标等级由 OCR 定位；数字调整采用可识别的上一或下一等级点选，避开惯性滑动。左侧目标值和滚轮中心共同核对，连续三帧稳定后使用新帧确认“确定”，再以新帧核对“提升等级”与最终结果。超过当前阶段上限时，要求明确的晋升目标。

若页面已由调用方打开，可加 `--from-current`，仍核对完整身份。多职业同名角色可提供原生 `--role`。所需经验书和龙门币属于该明确养成目标的消耗；选中值或结果待确认时保留现场，已提交的升级会单独标记，后续依据观察结果接续。

晋升直接复用官方 Core 内含的“当前阶段升满 → 晋升”链；同时指定晋升后等级时使用：

```json
{
  "operator": "巫恋",
  "native": {"elite": 1},
  "level": 70
}
```

用 `raise-operator PLAN --dry-run` 预览，经用户同意并带令牌提交后，先完成原生晋升，再完成精一 Lv70。已有 `steps` 养成计划继续可用。账号事实依据已观察的等级与阶段回写；阶段仍待确认时提示重新同步，手写 `raising-plan.md` 保留。

## OCR 拆字断言与紧凑批量输出

```json
[
  {
    "action": "shot",
    "before": [{"any_of": ["巫恋", "Shamare", "溃败暗示"], "roi": [0, 380, 550, 300]}]
  }
]
```

同一 ROI 内相邻且同行的文字框可以组合成完整标签，重叠的重复框合并为一个目标。默认仍做精确比对；普通页面提示可显式使用 `"match": "contains"`。正式升级的身份核验继续使用完整姓名。

```powershell
python -m maa_agent ui batch data/plans/inspect.json --compact
```

`--compact` 中间步骤只输出页面、断言和图路径，完整 OCR 集中在 `last_observation`。既有 `--full` 继续返回完整历史，任务目录保留原始结果以便排查。多步操作仍复用一次 Vision/ADB 初始化。

## 新干员元数据与特勤培训提醒

`sync-account` 对受管 PRTS 目录按默认七天更新静态元数据；已拥有列表出现新 ID 时补读最新游戏角色表。职业、分支 ID、英文名、各阶段等级上限和来源按干员 ID 关联，已确认的技能、专精和模组继续保留。

可在 `agent.toml` 用 `metadata_max_age_days` 调整周期。外部元数据刷新失败会返回 `metadata_warnings`，已有目录和扫描事实继续保留；自定义目录按其现有来源使用。

电弧这类界园特勤角色返回 `special_training` 提醒和专属页面路径，常规 `OperProgress` 养成转为人工确认该入口。免费培训完成后，使用 `record-operator` 记录实机确认的值。

## 精确货币与取整库存分别保留

主页观察返回 `currencies` 与带时间、ROI、置信度和来源的 `currency_observations`。源石右侧加号允许作为按钮后缀解析；低置信度的合成玉尾部粘连读数转入局部复读。`sync-account` 将前后主页读数存入 `depot.json.currency_observations`，原生 `items` 数量保留。

对账优先选择精确主页读数。例如 Depot 为 94000、主页为 94208 时，以 94208 作为高精度记录。取整读数通过区间表达；精度较低的后续扫描保留较早的精确值，并报告 `precision_limited`，后续取得精确读数再核对几十或几百玉的变化。

`--home-observation` 按源石和合成玉分别核对时间。外部画面与币种读数都要晚于上次对账，并且至少与本次仓库及对应的扫描后读数一样新。比如仓库扫描后已读到 8 颗源石，旧截图里的 10 颗会被忽略。

```powershell
python -m maa_agent guard record --account current
python -m maa_agent guard check --account current --home-observation .runtime/observations/HOME.json
```

出现超出明确额度的减少后，正在执行的控制循环与后续输入都会响应停止标记。确认差异时保留较新的已核对记录，避免旧记录覆盖新读数。货币额度授权、含原始路线/动作的任务和托管启动在导出权限模板中均归入询问类。

接口与生命周期依据：[MaaCore 6.23.3 原生任务](https://github.com/MaaAssistantArknights/MaaAssistantArknights/blob/v6.23.3/docs/zh-cn/protocol/integration.md)、[原生晋升升满级流程](https://github.com/MaaAssistantArknights/MaaAssistantArknights/blob/v6.23.3/src/MaaCore/Task/OperProgress/OperProgressProcessTask.cpp)、[Windows Task Scheduler](https://learn.microsoft.com/en-us/powershell/module/scheduledtasks/register-scheduledtask)。

跨日保局恢复、真实推进看门狗、JSONL 动态 UI 与默认关闭的 Boss 候选见 [长挂与动态巡检](long-run-and-ui.md)。
