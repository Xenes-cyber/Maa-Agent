<div align="center">
<img src="./logo.png" alt="Maa-Agent Logo" width="256" />

# Maa-Agent

**让 Agent 看懂战局，用好你的干员。**

基于 maa-cli、MaaFramework 与官方 MaaCore API 的明日方舟 Agent 工具集

[简体中文](README.md) · [English](README.en.md) · [操作指南](AGENTS.md) · [完整工作流](docs/workflows.md)
</div>

## Agent 负责战术，公共执行层负责可靠操作

Agent 根据你的账号、练度与目标搜索作业，自主替换干员、调整站位和技能时序，并结合演习结果继续改进。
公共执行层统一处理动作格式、设备互斥、目标关卡核对、资源参数和结算判断。
游戏交互通过 ADB 与 MaaFramework 完成，桌面鼠键与窗口焦点保持原样。

这是基于 [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent) 的改进分支，代码沿用 AGPL-3.0-only。
项目仍处于 Alpha；原有 Windows + MuMu 国服验证版本为 maa-cli 0.7.5 / MAA Core 6.20.1 / MaaFramework 5.14.3。
新增工作流已有离线控制流程检查，真实游戏表现还需结合所用 Core、资源、账号和画面核对。

## 开始使用

准备 Python 3.11+、模拟器、游戏、ADB、官方 maa-cli 与 MAA 资源，自行登录游戏。

```powershell
git clone https://github.com/Xenes-cyber/Maa-Agent.git
cd Maa-Agent
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .
.venv\Scripts\python.exe -m maa_agent doctor
.venv\Scripts\python.exe -m maa_agent observe --full
```

已有部署可沿用原虚拟环境、根目录启动器与连接配置。新的 Windows 包装入口位于 `scripts/maa-agent.cmd`。
配置可写入本地 `config/agent.toml` 或 `.env`，环境变量继续优先；详见 [配置说明](docs/configuration.md)。
macOS Apple Silicon + MuMu 继续使用 [macOS 部署指南](docs/macos.md)。

## 从作业调整到验证通关

```powershell
python -m maa_agent copilot search 17-3
python -m maa_agent copilot fetch 91713 --output data/copilots/17-3-original.json
python -m maa_agent copilot lint data/copilots/17-3-original.json
python -m maa_agent copilot adapt data/copilots/17-3-original.json --output data/copilots/17-3-adapted.json --note "依据账号练度调整后演习验证"
python -m maa_agent advance-stage 17-3 data/copilots/17-3-adapted.json
```

Agent 在执行前创建适合你的 `17-3-adapted.json`；可直接编辑 JSON，或使用 `copilot adapt` 调整干员、动作和难度。
作者要求默认保留，已评估的调整可显式执行并记录。作业 ID 只是语法示例，具体作业由目标关卡与练度决定。

`advance-stage` 默认先演习验三星，再核对关卡和理智进入实战；`advance-chain` 用本地清单连续推进并复用识别实例。
零消耗关按关卡独立判断，也可用 `--zero-ap` 显式指定；已有适用演习结果时可用 `--no-practice-first`。
新增剧情处理只点击已识别的剧情控件；关卡导航覆盖当前章节，目标章节由你或 Agent 先进入。
完整参数和流程见 [工作流说明](docs/workflows.md)。

活动推图支持按 `--activity` / `--stage-id` 区分同名关卡；`copilot search --account current --owned-only` 可筛选已拥有的队伍并显示练度差异。
连续清单可混排普通战斗、教学零耗关和 `type: story` 的纯剧情项。结算返回等待真实页面，容纳加载、剧情和奖励。
同一关可选 `--reuse-practice-formation`，核对后复用演习编队。

## 账号同步与养成

```powershell
python -m maa_agent sync-account --account current
python -m maa_agent raise-operator data/plans/fang.json --account current
```

`sync-account` 通过已安装 MaaCore 扫描干员与仓库，统一写入对应账号目录，并保留人工确认的技能、专精和模组。
`raise-operator` 接受单个或批量明确计划：晋升、技能、专精复用官方 `OperProgress`；等级和模组使用精确身份及目标值核对的屏幕步骤。
专精已开练与目标已完成分别报告。说明见 [账号初始化](docs/onboarding.md) 和 [养成计划](docs/training.md)。

## 常用入口

| 命令 | 用途 |
| --- | --- |
| `doctor [--observe]` | 配置、资源、设备与依赖检查 |
| `doctor --activity ID` / `sync-resources --from DIR` | 活动地图与资源版本诊断 / 从本地已更新资源同步 |
| `observe [--full] [--no-save]` / `verify` | 当前页面与战果观察 |
| `home` / `stage CODE` | 返回首页 / 当前章节导航，支持数字主线编号 |
| `copilot search/fetch/lint/adapt` | 作业搜索、完整下载、检查与自主调整 |
| `advance-stage CODE FILE` / `advance-chain FILE` | 演习到实战的统一执行流程 |
| `run-copilot FILE --expected-stage CODE [--sync]` | 保留原作业入口；同步模式适合短生命周期终端 |
| `poll RUN_ID [--observe]` / `cancel RUN_ID` | 查询结果 / 请求停止执行器 |
| `exit-battle [--run-id RUN_ID] [--expected-stage CODE]` | 停止指定执行器、退出对局并核对目标页 |
| `resume --parent RUN_ID --actions FILE` | 沿用原有战斗续接接口 |
| `sync-account` / `raise-operator FILE` | 账号事实同步 / 明确养成计划 |
| `ui shot/clickword/click/swipe` | 使用公共设备锁的游戏画面交互 |
| `gc [--apply] [--screenshot-mb N] [--log-mb N]` | 独立截图与日志额度的清理预览或执行 |

`run-copilot` 默认修改第 4 编队、关闭理智药和助战。正常理智及养成材料按本次任务目标消耗；源石使用维持关闭。
Agent 的权限与资源预算由你设定；项目自身只提供本地执行能力，模型服务由你现有 Agent 提供。

## 长期知识、账号事实与临时缓存分层

```text
maa_agent/             正式业务模块
.agents/rules/         长期规则
docs/                  使用说明与泛化实战经验
config/                配置模板；机器配置保持本地
tasks/                 通用任务模板
data/accounts/         账号事实与养成计划
data/copilots/         本地下载及调整后的作业
data/runs/             任务请求、结果、事件及关键画面
.runtime/              临时观察、日志与模型缓存
```

截图默认独立保留 **1 GiB**，日志默认独立保留 **256 MiB**，超额后按文件时间从旧到新清理。
截图范围包括临时观察、任务画面和调试截图；模型、模板、作业和账号资料继续保留。
日志范围包括任务、原生、旧临时脚本、账号扫描与已配置 MAA 数据目录下的调试日志。
任务期间定时整理，受管理的输出日志按最多 8 MiB 分段；正在使用的日志受保护，外部原生日志沿用其自身轮转。
`observe --no-save` 用于临时观察；任务请求、结果与关键完成回调保存在 `data/runs/`，历史图片到期后可通过 `screenshot_available` 查看可用情况。
`raising-plan.md` 和原有养成清单由用户维护，执行快照写入任务目录和 `last-training-plan.json`。
旧 `.runtime/runs/` 继续兼容查询与取消；旧业务脚本保留原样。过渡期使用 `gc` 的明确清理范围。
账号、机器路径、截图、日志与社区作业均保存在本地；公共知识见 [实战经验](docs/lessons.md)。
源码更新与本地临时热修的衔接方式见 [本地更新说明](docs/local-update.md)。

## 开发与许可

```powershell
python -m unittest discover -s tests -v
```

现有单元测试使用标准库与模拟对象，真实游戏流程另行核对。主要文档语言为简体中文。
感谢 MAA、maa-cli、MaaFramework、PRTS Wiki、PRTS 作业站及原项目贡献者。
代码采用 [AGPL-3.0-only](LICENSE)，第三方权利见 [说明](THIRD_PARTY_NOTICES.md)。
