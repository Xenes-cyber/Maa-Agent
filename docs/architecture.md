# 按职责定位代码

追踪 `fight DS-8 --times 1 --from-current-stage` 时，先看 [app/command_groups/battle.py](../app/command_groups/battle.py) 如何解析参数，再看 [game/battle/farming.py](../game/battle/farming.py) 如何核对关卡和发起任务。[engine/execution/core.py](../engine/execution/core.py) 启动并监管子进程，[engine/execution/native.py](../engine/execution/native.py) 在子进程里调用 MaaCore 并接收回调。

## 目录与职责

从命令入口开始看 [app/](../app/)，改游戏流程看 [game/](../game/)，改设备连接、任务执行和日志看 [engine/](../engine/)。[scripts/](../scripts/) 存放启动和离线检查脚本，[tasks/](../tasks/) 存放通用任务模板，[skills/](../skills/) 存放操作指南，[tests/](../tests/) 存放离线测试。

| 目录 | 主要职责 |
| --- | --- |
| [app](../app/) | 进程入口、命令注册、配置、错误处理和退出码 |
| [app/command_groups](../app/command_groups/) | 战斗、账号、受管任务、运维、设备交互五组命令的参数定义与高阶命令分发 |
| [game/battle](../game/battle/) | 作业、地图情报、导航、编队、演习与实战、代理刷本、撤退 |
| [game/accounts](../game/accounts/) | 日常、账号与干员档案、养成、货币观察与消费保护 |
| [game/managed](../game/managed/) | 肉鸽、生息演算、任务托管、进度判定、跨日恢复 |
| [engine/device](../engine/device/) | 设备连接、观察、OCR 标签与页面识别、单次与会话输入 |
| [engine/execution](../engine/execution/) | 设备锁、任务启动、Core 会话、日志、取消、任务发现与归档 |
| [engine/artifacts](../engine/artifacts/) | 截图与配套记录、证据分类与回读、日志复盘、截图及日志配额 |
| [engine/operations](../engine/operations/) | 环境诊断、资源更新和宿主权限规则 |

## 常见改动从哪里开始

| 需要修改的行为 | 相关代码 |
| --- | --- |
| 后台任务和设备占用 | [engine/execution/ownership.py](../engine/execution/ownership.py) 负责设备锁与进程查询。[engine/execution/runner.py](../engine/execution/runner.py) 核对关卡、启动任务、记录结算和响应取消 |
| 连续推图、从某关继续、单关覆盖默认参数 | [game/battle/manifest.py](../game/battle/manifest.py) 校验选中范围并合并选项。[game/battle/workflow.py](../game/battle/workflow.py) 编排演习、实战、剧情和关间结算 |
| 导航、点击、滑动和文字目标 | [game/battle/navigation.py](../game/battle/navigation.py) 等待符合条件的页面。[engine/device/actions.py](../engine/device/actions.py) 统一校验坐标、定位按钮并提交操作 |
| 画面识别和弹窗优先级 | [engine/device/state.py](../engine/device/state.py) 决定判定顺序。[engine/device/recognition/](../engine/device/recognition/) 下的 `sanity.py`、`prompts.py`、`roguelike.py` 分别解释理智、弹窗和肉鸽画面 |
| OCR 模型和模板 | [engine/operations/resources.py](../engine/operations/resources.py) 定义诊断和加载共用的必需文件。[engine/device/templates.py](../engine/device/templates.py) 生成索引并准备模板，[engine/device/vision.py](../engine/device/vision.py) 管理 SDK 和设备连接 |
| 离线估算养成材料 | [planning.py](../game/accounts/planning.py) 核对账号快照和汇总缺口，[training_costs.py](../game/accounts/training_costs.py) 计算干员各目标费用，[materials.py](../game/accounts/materials.py) 按配方依赖顺序抵扣共享库存 |
| 适配作业和排障 | [edits.py](../game/battle/edits.py) 校验换人、技能槽和单步修改，[support.py](../engine/operations/support.py) 只导出审阅过的统计字段 |
| 干员升级或养成 | [game/accounts/leveling.py](../game/accounts/leveling.py) 处理等级选择、确认前复读和实际结果。[game/accounts/training.py](../game/accounts/training.py) 编排养成计划并收集回调事实 |
| 肉鸽启动、续局与交接 | [game/managed/roguelike.py](../game/managed/roguelike.py) 控制阶段和超时。[game/managed/overlays.py](../game/managed/overlays.py) 生成入口与续局配置。[game/managed/recovery.py](../game/managed/recovery.py) 在原执行器退出后处理现场 |
| 分析历史任务 | [engine/artifacts/log_reader.py](../engine/artifacts/log_reader.py) 先定位时间段，再按配额读取日志。[engine/artifacts/diagnostics.py](../engine/artifacts/diagnostics.py) 从有序记录提取事件和步骤 |

## 入口和依赖方向

在仓库根目录运行 `python -m maa_agent` 时，[maa_agent.py](../maa_agent.py) 让 Python 从 `app/`、`game/` 和 `engine/` 加载模块，再进入 [app/__main__.py](../app/__main__.py)。安装时，[pyproject.toml](../pyproject.toml) 的 `[tool.setuptools.package-dir]` 直接把这些目录映射到同一个 `maa_agent` 包。例如，`game/battle/farming.py` 的导入路径是 `maa_agent.battle.farming`。现有目录和子目录保持不变。新模块放进负责该功能的现有目录，配套测试也放进对应目录。只有用户明确要求时才调整目录结构。

- [app/cli.py](../app/cli.py) 是进程入口，负责基础调用、内部 worker、输出与退出码。[app/commands.py](../app/commands.py) 固定注册顺序，保留 `add_commands` 和 `dispatch`。新增高阶命令时，在所属命令组定义参数和分发，再按帮助展示顺序接入注册函数。业务模块在选中命令后导入。
- 命令组调用业务流程。流程通过执行层取得设备控制权，使用设备层观察或输入。嵌套任务沿用父任务的锁和取消标记。游戏结果、执行器状态和命令结果各自表达独立事实，定义见[术语表](./GLOSSARY.md)。
- [engine/artifacts/observations.py](../engine/artifacts/observations.py) 处理观察结果的保存和精简输出。[engine/artifacts/evidence.py](../engine/artifacts/evidence.py) 在读取任务时处理延迟到达的截图，并按最终结果区分失败证据和诊断证据。[engine/artifacts/retention.py](../engine/artifacts/retention.py) 统一管理日志保护与配额。
- [app/config.py](../app/config.py) 负责项目根目录、用户配置与共同路径。增加子目录时沿用这里的根路径。新增需要安装的资源时，同时核对打包配置与离线验证入口。

## 共享逻辑与验证

- 本地 JSON 用 `config.read_json` 读取，兼容带 BOM 的 UTF-8。任务记录仍通过 `write_json` 原子替换。Core、UI 和托管进程通过 `worker_fields`、`restore_worker_paths` 传递配置。Core 允许延迟发现资源目录，UI 和托管进程在启动前确定资源路径。
- Windows 上，`config.file_lock` 让指向同一文件的常规路径和扩展路径共用进程内互斥锁。跨进程写入者先取得首字节锁，再初始化空锁文件。SDK 加载完资源包才释放文件锁。设备控制权由 `execution.ownership.device_lock` 单独管理。
- [game/battle/requirements.py](../game/battle/requirements.py) 负责作业练度评估。一次带账号的搜索共用一份持有索引，分组选择和结果汇总使用相同的练度差距与未知项计数规则。
- [engine/device/regions.py](../engine/device/regions.py) 计算二值图中四连通区域的位置、尺寸和面积。颜色定位与首页理智补读各自保留原有阈值。运行 `python scripts/check_sdk.py` 可用合成画面检查两条路径。
- [engine/execution/events.py](../engine/execution/events.py) 统一原生回调与日志回放的保留规则。`completion_events` 即使为空也优先于诊断日志，只有旧记录缺少该字段时才回退。结算边界由 Core 回调更新，主循环负责写入文件。

### 修改前核对这些约束

- 源码和可编辑安装从项目目录读取配置，普通安装使用用户数据目录。通过 `MAA_AGENT_ROOT` 传递绝对路径。原生、UI 和托管子进程继承同一配置与父任务控制权，短命令超时后保留模拟器和 ADB 服务。
- 同一系统用户的所有副本共用一个设备锁。只读观察关闭原生输入服务。错误截图使用独立的只读连接。每次识别结束和真正提交输入前都检查取消标记，结算与剧情处理也一样。输入结果不确定时先重新观察。
- 完整 `observe()` 保留全部识别能力。局部 OCR 复用原帧，剧情和状态查询只做必要识别。像素观测保持页面未知，命名截图只保存一次。单次 UI 由父进程持锁，长会话共用连接和 JSONL 条件。
- 关卡选择核对作业内的关卡 ID。合并同一地图变体时分开活动、普通和突袭难度。同等条件下优先选择练度已核实的组员。编队复用需确认队伍标签、人数和完整姓名。
- 养成批次按干员确认，每个原生任务的回调按任务号和结束事件隔离。纯原生批次复用前台进程和连接，含屏幕步骤的计划逐人执行。已确认的晋升重置等级至 1，未完成专精保留待确认状态，归档失败仍保留执行结果。
- 托管健康检查依赖语义进度。进程存活和日志修改时间各自报告。原生执行器退出后才能恢复现场。战后交接需核实只读截图，恢复覆盖保留原生放弃识别条件和主题顺序。
- 新记录写入 `data/runs`，旧 `.runtime/runs` 仍可查询。归档只影响任务列表可见性。账号手写计划与执行快照分开。精确货币观察与库存取整值并存，低精度记录保留 `precision_limited` 和上次精确值。
- 嵌套任务共用一次清理维护。截图和日志默认分别保留 1 GiB 和 256 MiB，先清最旧的记录。`screenshot_available` 指示图片是否仍在。成功任务的临时留图归入 `diagnostic_evidence`，失败才填主证据。诊断日志有上限，`events_truncated` 说明覆盖范围。`why` 先定位请求时段再限量读取。
- 保留现有命令、脚本入口和任务文件。执行失败与游戏目标失败分别检查，查询成功的 `poll`、`why`、`verify` 可以返回失败任务。修复归档或重建临时目录前，确认控制器已退出并保留长期记录。

### 托管进度的判据

投资模式按去重后的探索结算计算本局累计存入增量。MaaCore 子进程退出后才允许归位或处理日切。傀影每批最多新开 10 局，跨批传递累计存入量和未确认进账次数。`game/managed/investment.py` 核实先前的存入量与逐局结算，仅在回调完整且最近一次结算后的事件都属于开局阶段时允许复查日切弹窗。普通任务进度与投资目标进展独立报告。

原生 `exec_times` 可能跨节点累计。看门狗以同一目标持续无推进的区间为准，正常领取、楼层变化和结算会更新区间。黑流先识别楼层再选路，保留原生主题与放弃节点的识别条件。模式 0 以结算回调为边界，模式 1、6 和 7 依据终局页去重。投资回调和特殊模式条目完成回调独立记录。原生控制器退出后才允许执行恢复动作。战后交接还需只读画面确认。

## 执行后端迁移评估

保留现有分工。`fight` 和 `daily` 已经通过 `execute_core` 调用 MaaCore。若直接删除 maa-cli，配置解析、作业执行和部分导航都会受影响。

| 路径 | 当前实现 | 迁移前要对照的结果 |
| --- | --- | --- |
| [代理刷本](../game/battle/farming.py)、[日常](../game/accounts/daily.py)、[账号](../game/accounts/account.py)、养成、肉鸽、生息演算 | [Core 子进程](../engine/execution/core.py) 通过 [NativeSession](../engine/execution/native.py) 运行 | 保留进程隔离、取消、原生回调、结算与零药零石参数 |
| `run-copilot`、`resume`、[单关与连推](../game/battle/workflow.py) | [runner.execute](../engine/execution/runner.py) 用 `maa run` 执行作业、续战步骤，观察器并行取证 | 预检关卡、编队与助战、演习和实战切换、跳剧情时机、暂停续战、取消及失败证据 |
| [活动导航](../game/battle/navigation.py)、[剿灭入口](../app/cli.py) | 终端入口使用 CLI 的 `Custom`，游戏启动可走 Core | 对照任务名称、连接配置、执行顺序、页面后置条件和超时 |
| [配置解析](../app/config.py)、[环境检查](../engine/operations/doctor.py) | 依赖 `maa dir`、`maa version` 等能力 | 独立解析 profile、ADB、触控方式、资源版本、状态和日志路径，保留已有配置优先级 |

### 迁移验收顺序

1. 保留双后端。用无设备发行包检查核对 `Custom` 参数，同时保留现有 CLI 回退入口。
2. 取得可分享的录制证据后，对同一关卡回放两套后端的过程，比较选人、暂停、取消、结算和失败证据。任何差异都要先说明对玩家的影响。
3. 后续获得实机授权后，在 MuMu 12 演习验证。达到同等行为且回退验证通过后，另开 PR 决定是否切换默认。暂不承诺切换日期。

## 协议与控制权

- [契约类型](../app/contracts.py) 与 [Schema 导出](../app/schema.py) 共享字段定义。运行时校验仍由各业务模块负责。[完整类型检查](../scripts/check_types.py)按打包配置将 Python 文件投影到临时目录，覆盖启动入口、`app/`、`game/`、`engine/` 及其余打包的 Python 模块。诊断会指回仓库里的源码。直接运行 `python -m pyright` 只检查配置中列出的六个入口文件。
- [只读 MCP](../engine/operations/mcp.py) 用同一条工作线程顺序取帧，查询历史记录走独立线程。MCP 入口专用 stdio，不经过普通 CLI 的 JSON 输出。截图来自识别时的像素缓冲区。
- [控制权](../engine/execution/ownership.py) 默认跨副本独占。明确配置[并行模式](./configuration.md#verified-parallel-control)时，[身份核验](../engine/execution/isolation.py) 使用 [Windows 共享字节锁](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-lockfileex) 与旧版独占设备锁互斥，再独占地址、序列号、账号名和 UID。未核实的本机进程仍然阻止控制。后台运行前重新核对绑定，[原生子进程](../engine/execution/leases.py) 只继承存活的已验证控制器。
- 重配和同步资源仍要求取得全局独占锁。配置、数据目录和运行记录都只留在本机，不能把账号明文或本机路径写入仓库。

### 在 Windows 上离线验证

从项目根目录运行。模块测试按业务归入 `tests/` 下的同名目录。涉及多条工作流、CLI 退出码或历史数据时，先看 [tests/workflows/](../tests/workflows/)。

```powershell
python -m unittest tests.execution.test_cache_and_lock -v
python -m unittest discover -s tests -v
python -m pip install -e ".[mcp]" ruff==0.17.6 pyright==1.1.414 jsonschema==4.26.0
python -m ruff check .
python scripts/check_types.py
python -m scripts.check_protocols
python scripts/check_sdk.py
```

单测使用标准库和模拟输入。Ruff 启用 `SIM` 和部分 `S` 规则，检查动态执行、临时文件、反序列化和网络请求等风险。发行包检查会验证 SHA256，解压前逐项排除越界路径和符号链接。SDK 检查需要安装项目依赖。[Windows CI](../.github/workflows/tests.yml) 会在可编辑安装和普通安装后分别隔离源码搜索路径，核对模块内容和后台入口，还会加载官方 Core 资源并用 CLI 做离线演练。合成画面能核对识别逻辑与操作顺序，真实设备的 OCR 效果、加载时长和触控位置需要另行验证。

## Python 导入迁移

从 `9056839` 更新时，直接使用 Python 模块的脚本和测试需要同步调整导入和模拟路径。命令行、脚本命令和任务数据的用法保持不变。移除旧名称映射的原因见 [ADR 0002](adr/0002-direct-imports.md)。

| 原先直接放在 `maa_agent` 下的模块 | 现在的导入位置 |
| --- | --- |
| `account`、`currency`、`daily`、`guard`、`leveling`、`roster`、`training` | `maa_agent.accounts` 下的同名模块 |
| `diagnostics` | `maa_agent.artifacts.diagnostics` |
| `storage` | `maa_agent.artifacts.retention` |
| `battle_exit`、`copilot`、`farming`、`formation`、`intel`、`navigation`、`workflow` | `maa_agent.battle` 下的同名模块 |
| `labels`、`state`、`ui`、`ui_session`、`ui_worker`、`vision` | `maa_agent.device` 下的同名模块 |
| `cancellation`、`core`、`logio`、`runner`、`runs` | `maa_agent.execution` 下的同名模块 |
| `boss_override`、`daemon`、`progress`、`reclamation`、`recovery`、`roguelike`、`roguelike_safety` | `maa_agent.managed` 下的同名模块 |
| `doctor`、`policy`、`resources` | `maa_agent.operations` 下的同名模块 |

例如，任务脚本改用 `from maa_agent.execution import runner`。名单查询改用 `from maa_agent.accounts.roster import lookup`。`python -m maa_agent.roster` 和 `python scripts/operator_roster.py` 仍可执行，两者都调用同一份名单逻辑。

表格列出各模块的主要入口。部分函数随职责拆分迁移，例如 `home_sanity` 在 `maa_agent.device.recognition.sanity`，`modal_target` 在 `maa_agent.device.recognition.prompts`，`resume_overlay` 在 `maa_agent.managed.overlays`。调用方应直接从定义所在模块导入。

从 `6733a3f` 或 `809e590` 更新时，Python 导入路径保持不变。原有命令、任务记录和本地作业沿用现有路径，操作步骤见[本地更新](local-update.md)。
