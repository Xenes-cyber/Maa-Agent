# 维护指南：按职责定位代码

以 `fight DS-8 --times 1 --from-current-stage` 为例：参数定义和分发在 [command_groups/battle.py](../maa_agent/command_groups/battle.py)，刷本流程在 [battle/farming.py](../maa_agent/battle/farming.py)，关卡核对在 [device/state.py](../maa_agent/device/state.py)，原生执行在 [execution/core.py](../maa_agent/execution/core.py)。修改其中一项时，先从对应职责入手。

## 目录与职责

| 目录 | 主要职责 |
| --- | --- |
| [command_groups](../maa_agent/command_groups/) | 战斗、账号、受管任务、运维、设备交互五组命令的参数定义与高阶命令分发 |
| [battle](../maa_agent/battle/) | 作业、地图情报、导航、编队、演习与实战、代理刷本、撤退 |
| [accounts](../maa_agent/accounts/) | 日常、账号与干员档案、养成、货币观察与消费保护 |
| [managed](../maa_agent/managed/) | 肉鸽、生息演算、任务托管、进度判定、跨日恢复 |
| [device](../maa_agent/device/) | 设备连接、观察、OCR 标签与页面识别、单次与会话输入 |
| [execution](../maa_agent/execution/) | 设备锁、任务启动、Core 会话、日志、取消、任务发现与归档 |
| [artifacts](../maa_agent/artifacts/) | 截图与配套记录、证据分类与回读、日志复盘、截图及日志配额 |
| [operations](../maa_agent/operations/) | 环境诊断、资源更新和宿主权限规则 |

## 入口和依赖方向

- [cli.py](../maa_agent/cli.py) 是进程入口，负责基础调用、内部 worker、输出与退出码。[commands.py](../maa_agent/commands.py) 固定注册顺序，保留 `add_commands` 和 `dispatch`。新增高阶命令时，在所属命令组定义参数和分发，再按帮助展示顺序接入注册函数。业务模块在选中命令后导入。
- 命令组调用业务流程。流程通过执行层取得设备控制权，使用设备层观察或输入。嵌套任务沿用父任务的锁和取消标记。游戏结果、执行器状态和命令结果各自表达独立事实，定义见[术语表](../GLOSSARY.md)。
- 观察结果由 `artifacts/observations.py` 保存；`artifacts/evidence.py` 在读取任务时处理延迟到达的截图，并按最终结果区分失败证据和诊断证据；`artifacts/retention.py` 统一管理日志保护与配额。
- [config.py](../maa_agent/config.py) 负责项目根目录、用户配置与共同路径。增加子目录时沿用这里的根路径。新增需要安装的资源时，同时核对打包配置与离线验证入口。

## 共享逻辑与验证

- 本地 JSON 用 `config.read_json` 读取，兼容带 BOM 的 UTF-8。任务记录仍通过 `write_json` 原子替换。Core、UI 和托管进程通过 `worker_fields`、`restore_worker_paths` 传递配置。Core 允许延迟发现资源目录，UI 和托管进程在启动前确定资源路径。
- [battle/requirements.py](../maa_agent/battle/requirements.py) 负责作业练度评估。一次带账号的搜索共用一份持有索引，分组选择和结果汇总使用相同的练度差距与未知项计数规则。
- [device/regions.py](../maa_agent/device/regions.py) 计算二值图中四连通区域的位置、尺寸和面积。颜色定位与首页理智补读各自保留原有阈值。运行 `python scripts/check_sdk.py` 可用合成画面检查两条路径。
- [execution/events.py](../maa_agent/execution/events.py) 统一原生回调与日志回放的保留规则。`completion_events` 即使为空也优先于诊断日志，只有旧记录缺少该字段时才回退。结算边界由 Core 回调更新，主循环负责写入文件。

## Python 导入迁移

从 `9056839` 更新时，只有直接导入旧模块的 Python 调用方需要改路径。命令行、已有脚本命令和任务数据的用法保持不变。移除旧名称映射的原因见 [ADR 0002](adr/0002-direct-imports.md)。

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

源码包更新需覆盖完整的 `maa_agent/` 目录树，包括各子包。原有命令、任务记录和本地作业沿用现有路径，操作步骤见[本地更新](local-update.md)。
