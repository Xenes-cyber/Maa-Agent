# 刷材料与批量巡检

## 核对首页账号

同步或巡检前，在游戏首页运行 `maa-agent verify-uid --account current`，把 `current` 换成目标档案名。核验只读画面，UID 只显示首尾各两位。第一阶段不会自动绑定、修改档案、登录或切号。

未配置 UID 区域时，工具会使用首页脱敏的 ID 标签，在博士名下方和旧版左下角定位。标签和数字被分成两个框时也能定位。两帧都要在同一区域读出完整且一致的 ID。发现冲突或位置移位时暂停。扫描前后区域变化会返回 `uid_location_changed_during_sync`，保留原档案。

龙门币、合成玉和源石均会排除高度不足 16 像素的碎片，合成玉还会排除越过数字区域的加号粘连框。详情见 `currency_observations` 中的 `excluded_readings`。正常大小的可信读数冲突时保留未知。

已绑定档案只有在 `matched` 且 `can_write=true` 时才通过身份检查。若退出码为 `3`，先检查首页遮挡、登录账号和档案绑定。隔离配置与档案的 UID 哈希冲突时停止写入。`unbound` 表示旧档案没有绑定，原流程仍可用，请先人工核对账号，避免把数据写到其他档案。

## 用正式命令刷芯片和材料

已解锁代理指挥的关卡可交给原生 MaaCore `Fight`：

```powershell
python -m maa_agent fight PR-D-1 --times 4
python -m maa_agent farm PR-D-1 --times 4 --series 0
python -m maa_agent fight 1-7 --times 12 --drops 30012=6
```

`--times` 是本次最多战斗次数；`--series 0` 由 Core 自动调整连续代理次数，也可指定 `1`–`10`，具体范围由已安装 Core 和关卡界面决定。
`--drops ITEM_ID=COUNT` 可重复给出，数量指本次任务累计掉落，沿用原生规则：任意一个掉落目标达到即结束。次数与掉落条件谁先达到，任务就先结束。
理智耗尽或代理条件欠缺也可能提前结束。`progress.goal_status` 区分 `reached`、`partial` 和 `unknown`；`completed_times` 来自明确回调，证据欠缺时为 `null`。
`settlement_stars` 保存已观察结算的星级；`executor=completed` 表示执行器结束，目标完成情况单独阅读 `progress`。

`--timeout` 使用正整数秒。普通模式和当前关卡模式都会核对每条 `StageDrops` 回执：出现其他关卡编号时，`progress.goal_status` 为 `unknown`，在 `progress.reason` 中查看冲突的关卡号。普通模式缺少回执时可依据 `FightTimes` 计数判断次数目标，当前关卡模式还须取得对应关卡的回执。

命令持有共享设备锁，固定 `medicine=0`、`medicine_expire_days=0`、旧字段 `expiring_medicine=0`、`stone=0`；掉落上报保持关闭。
普通模式进入原生任务前复用 `home`：处理已确认的基建退出弹窗，并等待加载页；游戏正在战斗时保留当前战斗。
结果、请求和原生完成回调写入 `data/runs/<run_id>/`。可用 `poll <run_id>` 查看记录，`cancel <run_id>` 请求结束原生任务。

接口依据：官方 [FightTask](https://github.com/MaaAssistantArknights/MaaAssistantArknights/blob/dev-v2/src/MaaCore/Task/Interface/FightTask.cpp)、[FightTimesTaskPlugin](https://github.com/MaaAssistantArknights/MaaAssistantArknights/blob/dev-v2/src/MaaCore/Task/Fight/FightTimesTaskPlugin.cpp) 与 [StageDropsTaskPlugin](https://github.com/MaaAssistantArknights/MaaAssistantArknights/blob/dev-v2/src/MaaCore/Task/Fight/StageDropsTaskPlugin.cpp)。

### 活动关从当前准备页刷起

先打开目标活动关、核对已记录的代理，再运行：

```powershell
python -m maa_agent fight DS-8 --times 3 --series 3 --from-current-stage
```

此模式先核对准备页与显示代号，再把空 `stage` 交给 Core，从当前位置开始。关卡导航保持关闭，代理勾选和连战由原生 Fight 处理；掉落回调须属于请求关卡。普通 `fight CODE` 继续沿用首页导航流程。若原生拒绝关卡导航，错误结果会给出 `open_expected_stage_then_use_from_current_stage` 和对应命令；操作者打开目标准备页后再显式选择该路径。连战菜单会随当前倍数和理智变化，手工操作时应先观察该帧，尤其留意蓝色加号区域。

## 多步操作共享一次初始化

将当前画面上确定的步骤写入本地 JSON 数组，再执行：

```powershell
python -m maa_agent ui batch data/plans/inspect-steps.json --full
```

每步选择 `shot`、`clickword`、`click` 或 `swipe`。例如查看当前页、点击明确文字并保存下一帧：

```json
[
  {"action": "shot"},
  {"action": "clickword", "text": "技能"},
  {"action": "shot"}
]
```

仅在当前页面确有该文字入口时使用该示例。坐标操作格式为 `{"action":"click","values":[x,y]}`，滑动为 `{"action":"swipe","values":[x1,y1,x2,y2,500]}`，均使用 1280×720 坐标。
可添加 `expect_state` 检查动作前页面，以及 `before` / `after` 精确文字条件，格式为 `{"text":"目标文字","roi":[x,y,width,height]}`。条件失败即停在该步，结果提供 `failed_step` 与已完成观察。
整个批次仅初始化一个 `Vision`，持有同一设备锁；每步重新观察。`shot` 保存截图，其他步骤保留识别结果，输出位于任务目录。
识别结束后、输入动作前会再次检查取消，取消的最后一步保持停止状态。步骤图片直接使用 `step-N.png`，保留单份画面。

### 已核对同页坐标时使用快速组

```powershell
python -m maa_agent ui batch data/plans/same-page-clicks.json --fast-clicks --compact
```

快速组只接受坐标点击，第一步提供 `before` 或 `expect_state`，最后一步可提供 `after`；中间点击保持同一页面，跨页判断继续使用普通批次。下面展示格式，坐标和文字由当前实机帧确定：

```json
[
  {"action":"click","values":[250,300],"before":[{"text":"快捷编队"}]},
  {"action":"click","values":[450,300]},
  {"action":"click","values":[1150,650],"after":[{"text":"快捷编队"}]}
]
```

该模式统一做组前和组后识别，每次输入仍核对取消与全局停止标记，默认点击间隔 0.1 秒，可逐点用 `wait` 调整。中间的断言、条件或滑动应放回逐步模式；快速模式会明确拒绝这些组合，保留原条件含义。失败结果保留已发送点位和最后一次观察。

Python 接口使用 `device_lock()` 和 `Vision(settings).observe(save=False)`。`observe()` 本身返回完整识别对象；`--full` 属于 CLI 输出格式选项。
内部心跳可选 `observe(save=False, detail='story')`；页面等待可选 `detail='state'`。完整识别仍是默认行为，区域补读始终复用当前帧。
干员列表排序、职业栏与分支浮层的操作要点见 [实战经验](lessons.md)。

## 批量查缺补漏

先确认模拟器里登录的账号，完成 `sync-account`。`current` 只是本地档案名。`--dry-run` 只读档案和游戏表，不连接设备，也不写运行记录。

```powershell
# 只列出这份作业用得上的未知项，可以多次指定 --plan
python -m maa_agent inspect-missing --account current --plan plan.json --dry-run

# 预览所有缺项，展开完整名单
python -m maa_agent inspect-missing --scope all --dry-run --full

# 确认允许翻页后，按增量队列检查前五人
python -m maa_agent inspect-missing --scope incremental --max-age-days 30 --limit 5

# 用上一批返回的 run_id 接着检查。换账号、改名单时重新规划
python -m maa_agent inspect-missing --account current --resume RUN_ID --limit 5
```

默认增量模式包括新干员、未知项和有时间记录且已满 30 天的读数。`--scope all` 只检查缺失值。`--plan` 从作业要求提取字段，不能与 `--scope` 一起用。全员检查前请先 `intel sync`，或指定 `--game-data DIR`，以便按真实技能槽和模组解锁条件筛选。游戏表缺失、身份不唯一、详情待同步或需要手动开页的条目会写入 `deferred`。

有待办项且没有 `--dry-run` 时，工具会占用设备，依次打开干员详情。只有目标包含模组才尝试打开管理页。每名干员独立留证，双帧一致的读数才写回。核验完成后返回首页再继续。未读出的字段、冲突和未完成项保留供复核，不能把没有看到的徽章或模组记成零。只读取当前可见卡片，不解锁、不切换装备、不升级。

`pending` 是仍需核对的字段，`inspected` 是已尝试的干员，`deferred` 是暂不能检查的原因。`status=incomplete` 时先看原因，处理不明页面后再续跑。续跑核对档案名与待查干员 ID，并跳过已经补齐的字段。`--timeout` 限制每位干员的原生选人时间，默认 180 秒。用 `cancel RUN_ID` 请求停止，`poll RUN_ID` 查看结果。

## 按作业要求补查干员

先用本地作业和已有账号档案核对练度。这一步不会打开游戏。

```powershell
python -m maa_agent copilot lint data/copilots/4-3.json --account current
```

看 `account.inspection_needed`。例如 `masteries.3` 表示第三个技能的专精未知，`modules.X` 表示 X 分支还需要核对。已确认的练度差距单独列在 `differences` 里。作业格式通过时，账号仍可能缺人或练度不足。

先核对当前登录账号，确认这名干员在该账号的名单里。需要查看游戏时，选下面一条命令，把名称换成待查干员的完整姓名。

```powershell
# 自动打开指定干员，核对技能、专精和当前装备的模组
python -m maa_agent inspect-operator "干员完整姓名" --account current

# 已打开干员详情页时，直接读取当前页面
python -m maa_agent inspect-operator "干员完整姓名" --account current --from-current

# 还要核对其他分支时，打开模组管理页并尝试返回
python -m maa_agent inspect-operator "干员完整姓名" --account current --from-current --full
```

详情页核对两次完整身份，只回写两张截图一致的读数。`--full` 点击「管理」后给切页约 2.5 秒。如果中途丢失「基础数值」标题或无法识别卡片，会重新核对。只有连续两帧确认模组页后才按返回键，并再次核对干员身份。只读当前可见卡片，不滚动、不切换装备、不解锁或升级。超时或取消时可能需要手动返回。对特殊养成干员，请先打开正确页面并使用 `--from-current`。

`confirmed_facts` 列出实际写入的字段。识别不清、两次读数冲突或新等级低于已有记录时保留旧值，冲突记在 `conflicts`。即使模组页检查失败，详情页已经确认的字段仍可能写入。再次运行上面的 `lint`，就能看到还缺哪些信息。

## 把巡检确认的练度写回账号

先从近期截图或观察 JSON 核对完整干员名与技能、专精、模组值，再保存事实文件。例如只补充技能 7、第三技能专三与一个模组等级：

```json
{"skill_level":7,"masteries":[null,null,3],"modules":{"X":2}}
```

```powershell
python -m maa_agent record-operator "干员完整姓名" --facts data/plans/observed-details.json --evidence .runtime/observations/近期观察.json --account current
```

`--operator-id` 可进一步指定干员 ID；姓名与可选 ID 必须唯一命中当前账号。先运行 `sync-account` 建立完整名单，再补录详情。
支持直接传 `--facts-json` 对象，和原有 `--facts FILE` 二选一。Windows PowerShell 可通过标准输入保留 JSON 引号：

```powershell
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
@'
{"skill_level":7,"masteries":[null,null,3],"modules":{"X":2}}
'@ | python -m maa_agent record-operator "干员完整姓名" --facts-json - --evidence .runtime/observations/RECENT.json
```

具备原生参数数组的客户端可直接将 JSON 字符串作为一个参数传给 `--facts-json`。两种输入形式共用原有字段校验、账号写锁与图证要求。
显式给出的字段更新，其他字段保留；专精 `null` 保留旧值，数字 `0` 记录实际零专精；模组按代号合并。
更新同时刷新 `roster.json`、`elite2.json` 和账号 `README.md`，保留图证路径与观察时间。当前命令接收已核对事实，识别未知值继续保持未知。
养成执行后的明确完成值也走同一写回路径；手工 `raising-plan.md` 保持原内容。

## ADB 路径差异只作提示

`doctor` 展示配置的 ADB 路径与 Windows 当前 `adb.exe` 进程路径。路径差异作为 warning，设备可用性由单独的 `get-state` 结果判断。
当前游戏会话沿用现有服务。控制器全部结束后，再选择一份 ADB 并统一 CLI profile 与桌面 MAA 设置；本命令只读取路径信息。

本地 JSON，包括账号档案、计划、作业、资源索引与运行记录，统一采用 `utf-8-sig` 读取；PowerShell 生成的 UTF-8 BOM 文件可直接使用。写入继续采用纯 UTF-8。
