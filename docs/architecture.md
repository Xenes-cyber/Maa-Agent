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

## 旧调用与源码更新

新代码从职责目录导入。旧路径如 `maa_agent.runner` 和 `maa_agent.storage` 分别指向 `maa_agent.execution.runner` 与 `maa_agent.artifacts.retention`，二者各自与旧名称共享同一模块对象。详见[兼容决策](adr/0001-domain-imports.md)。

源码包更新需覆盖完整的 `maa_agent/` 目录树，包括各子包。原有命令、任务记录和本地作业沿用现有路径，操作步骤见[本地更新](local-update.md)。
