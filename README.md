<div align="center">

<img src="./logo.png" alt="Maa-Agent Logo" width="256" />

# Maa-Agent

**让 Agent 看懂战局，用好你的干员。**

基于 maa-cli、MaaFramework 与官方 MaaCore API 的明日方舟 Agent 工具集

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows-0078D4)
![Status](https://img.shields.io/badge/Status-Alpha-orange)
[![License](https://img.shields.io/badge/License-AGPL--3.0-blue)](./LICENSE)

**简体中文** | [English](./README.en.md)

[快速开始](#快速开始) · [完整工作流](./docs/workflows.md) · [刷本与巡检](./docs/farming-and-inspection.md) · [账号与养成](./docs/training.md) · [配置说明](./docs/configuration.md) · [Agent 指南](./AGENTS.md)

</div>

## 项目介绍

Maa-Agent 为具备本地终端能力的 Agent 提供观察游戏、管理账号档案、自主适配作业、连续推图、代理刷本、执行养成与核验战果的标准化 CLI 工具集（统一输出 JSON）：

- **Agent 负责战术决策**：结合你的账号干员与练度，搜索社区作业、评估缺员与练度差距、自主替换干员、调整部署与技能时序，并根据演习结果持续迭代。
- **公共执行层负责可靠控制**：统一处理动作校验、跨副本用户级设备互斥锁、作业与目标地图绑定核对、理智/参数约束、剧情与提示处理、任务取消透传及结算证据判定。
- **后台无打扰交互**：纯走 ADB、MaaFramework 与官方 MaaCore C API，不碰桌面鼠键，不抢占窗口焦点。

> 本仓库是基于 [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent) 的持续改进分支，代码继续沿用 [AGPL-3.0-only](./LICENSE) 与原项目署名。
>
> 项目仍处于 **Alpha** 阶段：原有 Windows + MuMu 国服验证版本为 maa-cli 0.7.5 / MAA Core 6.20.1 / MaaFramework 5.14.3。本分支新增工作流与修复均已覆盖离线回归测试与 MaaFramework 5.14.3 离线 SDK 检查，实际游戏识别与原生执行表现仍需结合你本机安装的 Core、资源版本、账号与游戏画面核对。

## 核心特性与近期更新

相比上游基础版本，本分支结合多轮高强度实战与独立源码复核已完成以下重点增强（覆盖 [PR #1](https://github.com/Xenes-cyber/Maa-Agent/pull/1)–[PR #9](https://github.com/Xenes-cyber/Maa-Agent/pull/9)）：

### 1. 自主作业适配与严格关卡绑定
- 新增 `copilot search / fetch / lint / adapt` 命令链，支持完整下载动作、合法性检查与显式战术适配（干员替换、动作替换、难度调整、备注记录），动作白名单兼容 MAA v6 协议的 `MoveCamera`（支持负数与小数网格偏移）。
- 支持 `--activity` / `--stage-id` / `--difficulty` 精准定位关卡：同一地图变体自动归组，主线标准/险地与不同活动严格分离；准备页与 `--from-formation` 入口均校验作业文档内部关卡与目标地图绑定。
- 支持 `copilot search --account current --owned-only`，按账号已持有干员（含干员组及 `owned_without_details`）筛选作业，同时保留未知练度为未知并标注练度、技能、专精与模组差异供 Agent 决策。

### 2. 演习验星、实战衔接与活动连续推图
- 新增 `advance-stage` 与 `advance-chain`：默认先演习验证三星，再重新核对关卡编号、难度与理智进入实战；执行全程强制关闭理智药与源石。
- **动态结算、剧情与视频提示处理**：结算返回轮询等待真实页面，自动处理 `RHODES ISLAND` 加载页、战后剧情、LOG 对话页、奖励弹窗与战前视频资源下载提示（`video_resource_prompt` 自动选择左侧延后下载，将资源下载控制权保留给用户）；统一合并“跳过”按钮识别与官方勾选图标弹窗确认。
- **混合清单与教学/纯剧情关**：`advance-chain` 支持逐关独立配置，单份清单可混排普通战斗关、教学零耗直进战斗关（`zero_ap: true, formation: false`，补充费用小区域放大与二值化 OCR）以及纯剧情关（`type: story`，与战斗三星分开报告）。
- **自定义编队复用与同步执行**：支持 `--reuse-practice-formation`，第 4 编队支持自定义编队名（结合底部页签选中态、LV 模板卡片、空位加号与卡片姓名区 OCR 核对人数与完整名单，证据待确认时自动回退重新编队）；`run-copilot` 新增 `--sync`（适配 Windows 短生命周期终端）、`--from-formation`、`--skip-story`、`--activity`、`--stage-id` 与 `--difficulty`。

### 3. 原生代理刷本与批量巡检补录
- 新增 `fight`（别名 `farm`）：在共享设备锁下调用官方 MaaCore 原生 `Fight` 自动代理刷芯片与材料，支持 `--times`、`--series` 与可重复的 `--drops ITEM_ID=COUNT`；强制关闭全部理智药（含临期药）、源石与掉落上报，独立报告 `executor` 终态与 `progress.goal_status` / `completed_times`，支持 `poll` / `cancel`。
- 新增 `ui batch FILE [--full]`：多步屏幕操作（`shot` / `clickword` / `click` / `swipe`）共享一次 `Vision` 初始化与设备锁，支持 `expect_state` 与 `before`/`after` 精确文字核对及取消检查，单份 `step-N.png` 落盘。
- 新增 `record-operator`：将人工或巡检核对后的技能、专精与模组事实写回本地账号档案并刷新摘要（区分 `null` 保留旧值与 `0` 明确零专精）。

### 4. 一键账号同步与精准养成工作流
- 新增 `sync-account`：通过已安装官方 MaaCore 扫描 `OperBox`（干员）与 `Depot`（仓库），更新持有、精英阶段、等级与库存，同时保留人工确认的技能、专精与模组并刷新账号摘要 `README.md`；发布标准 `run_id` 并全程支持 `poll` / `cancel`。
- 新增 `raise-operator`：支持单个或批量养成计划，并发布标准 `run_id` 支持 `poll` / `cancel` 向下游原生进程透传。
  - 晋升、技能与专精优先调用官方 `OperProgress`：正确将 MAA 6.20.1 专精回调 `Completed` / `PrerequisiteTraining` 记为训练已启动（`pending`），仅 `AlreadySatisfied` 记为已达成；支持合并多技能分项回调；晋升确认后自动将等级重置为 1；多个纯原生计划复用同一前台 MaaCore 会话与 ADB 连接（逐名核对落盘，失败或取消即停）。
  - 等级与模组采用基于当前画面的步骤计划，每步精确核对完整干员名（含 L2D 噪点区补读）、模组代号与目标数值。
- **保护用户手写规划**：用户维护的 `raising-plan.md` 永远不会被覆盖；执行快照单独写入任务目录 `plan.json` 与 `last-training-plan.json`，且原生终态先落盘再刷新账号档案。

### 5. 运行时一致性、资源诊断与独立容量限额
- **配置与资源管理**：支持项目级 `config/agent.toml` 与 `.env`（环境变量始终优先）；统一以 `maa dir resource` 有效资源目录为准；新增 `doctor --activity ID`（含配置 ADB 与当前 `adb.exe` 进程路径只读告警）、`sync-resources --from DIR`、设备占用进程路径提示、`home` 基建退出弹窗处理与首页理智解析。
- **可靠性与 Windows 兼容**：跨本地副本共享单一操作系统用户级设备锁；高阶任务目标失败或执行器异常终止返回非零 CLI 退出码；结算、识别后与点击前全链路检查取消状态；本地 JSON 统一 `utf-8-sig` 兼容 UTF-8 BOM，Windows 原子写回遇短暂共享冲突自动限时重试；全面兼容 Windows 目录联接（Junction）路径。
- **轻量观察与独立双额度**：完整 `observe()` 保持默认，内部等待与心跳采用轻量状态/剧情观察，区域 OCR 复用同帧，里程碑截图直接落盘目标路径避免重复保存；嵌套任务共享单一进程内缓存维护器，**截图默认独立 1 GiB（1024 MiB）、日志默认独立 256 MiB**，按时间从旧到新自动清理并保护活跃文件。

## 快速开始

### 1. 准备环境

安装 Python 3.11+（已测试 3.13）、模拟器与游戏、ADB，以及官方 [maa-cli](https://github.com/MaaAssistantArknights/maa-cli) 和 MAA Core 资源。自行登录游戏并准备好 `maa-cli` 的 `default` JSON/TOML profile，确保可正常连接模拟器。

### 2. 安装与环境诊断

```powershell
git clone https://github.com/Xenes-cyber/Maa-Agent.git
cd Maa-Agent
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .
.venv\Scripts\python.exe -m maa_agent doctor
.venv\Scripts\python.exe -m maa_agent observe --full
```

- 已有部署可继续沿用原虚拟环境、根目录启动器与连接配置；新的受追踪 Windows 包装入口位于 [scripts/maa-agent.cmd](./scripts/maa-agent.cmd)。
- 如需自定义路径或容量限额，可复制 [config/agent.example.toml](./config/agent.example.toml) 为本地忽略的 `config/agent.toml`，详见 [配置说明](./docs/configuration.md)。
- 如果你从旧版本或带本地热修的目录升级，请先查阅 [本地更新说明](./docs/local-update.md)。

### 3. 同步你的账号档案

登录目标游戏账号后，从游戏首页运行一键同步：

```powershell
python -m maa_agent sync-account --account current
```

该命令会自动扫描全部持有干员与仓库材料并写入本地 `data/accounts/current/`；切换账号时可传入不同的 `--account KEY`。详见 [账号初始化](./docs/onboarding.md)。

### 4. 交给你的 Agent

Maa-Agent 本身不内置大模型也不需要 API Key，由你现有的 Agent 通过本地终端调用。让你的 Agent 阅读 [AGENTS.md](./AGENTS.md) 和 [完整工作流](./docs/workflows.md)，然后直接下达目标即可，例如：

> 先观察当前游戏并核对我的账号档案，然后为活动 `act56side` 的 `DS-1` 搜索我已持有干员能打的作业。必要时根据我的练度适配作业，先演习验证三星后再进实战，不要使用理智药和源石。

## 典型工作流示例

### 从搜作业、自主适配到演习验星通关

```powershell
# 按活动、难度与账号持有情况筛选作业（同时显示练度与技能差异）
python -m maa_agent copilot search DS-1 --activity act56side --account current --owned-only

# 下载完整作业并检查格式与要求
python -m maa_agent copilot fetch 91713 --output data/copilots/DS-1-original.json
python -m maa_agent copilot lint data/copilots/DS-1-original.json

# 自主替换干员或编辑 JSON 后留痕保存
python -m maa_agent copilot adapt data/copilots/DS-1-original.json `
  --output data/copilots/DS-1-adapted.json `
  --replace "克洛丝=能天使" `
  --note "依据账号练度调整后演习验证"

# 默认先演习验三星，核对关卡与理智后进实战（可选复用演习第 4 编队）
python -m maa_agent advance-stage DS-1 data/copilots/DS-1-adapted.json --activity act56side --reuse-practice-formation
```

> 上述作业 ID 与干员名仅为命令语法示例，具体选择与替换由 Agent 根据目标关卡和账号练度决定。

### 活动/主线连续推图（混排战斗、教学关与纯剧情关）

在本地创建清单文件（如 `data/plans/act56side.json`）：

```json
[
  {"stage": "DS-1", "file": "../copilots/act56side/DS-1.json", "activity": "act56side"},
  {"stage": "DS-TR-1", "file": "../copilots/act56side/DS-TR-1.json", "zero_ap": true, "formation": false},
  {"stage": "DS-ST-2", "type": "story"}
]
```

```powershell
python -m maa_agent advance-chain data/plans/act56side.json
```

整条链路复用同一识别实例与设备锁；遇到待确认状态时停在对应关卡，方便 Agent 修改作业后从剩余清单继续。更多选项见 [完整工作流](./docs/workflows.md)。

### 代理刷芯片/材料与批量巡检补录

```powershell
# 原生代理刷本（禁用全部理智药与源石，支持次数与掉落上限）
python -m maa_agent fight PR-D-1 --times 4
python -m maa_agent farm 1-7 --times 12 --series 0 --drops 30012=6

# 多步巡检共享一次 Vision 初始化
python -m maa_agent ui batch data/plans/inspect-steps.json --full

# 将巡检核对后的技能/专精/模组写回本地账号档案
python -m maa_agent record-operator "干员完整姓名" --facts data/plans/observed-details.json --evidence .runtime/observations/recent.json --account current
```

详见 [刷材料与批量巡检](./docs/farming-and-inspection.md)。

### 干员养成计划

参考 [examples/raising-plan.json](./examples/raising-plan.json) 编写本地计划（支持单个对象或批量数组），执行：

```powershell
python -m maa_agent raise-operator data/plans/fang.json --account current
```

晋升、技能与专精优先调用官方 MaaCore `OperProgress`（纯原生批量复用同一前台会话），等级与模组采用精确核对的屏幕步骤。详见 [养成计划](./docs/training.md)。

### 新活动资源诊断、本地同步与缓存清理

```powershell
# 检查有效资源目录、ADB 路径差异及指定活动地图
python -m maa_agent doctor --activity act56side

# 从本地已更新的桌面 MAA 资源目录同步
python -m maa_agent sync-resources --from "<你的MAA目录>\resource"

# 预览或执行独立额度的截图/日志清理
python -m maa_agent gc
python -m maa_agent gc --apply --screenshot-mb 1024 --log-mb 256
```

## 常用命令速查

运行 `python -m maa_agent --help` 查看完整参数。

| 命令 | 用途 |
| --- | --- |
| `doctor [--observe] [--activity ID]` | 检查配置、资源版本、活动地图、ADB 进程路径与依赖；`--observe` 额外验证截图与 OCR |
| `sync-resources --from DIR` | 从本地已更新 MAA 资源目录同步到有效资源目录 |
| `observe [--full] [--no-save]` / `verify` | 观察当前页面 / 核验战果与剿灭击杀数 |
| `home` / `stage CODE` | 返回首页（处理基建退出弹窗）/ 在当前章节导航关卡 |
| `annihilation --expected-stage NAME` | 进入并核对剿灭关卡 |
| `copilot search/fetch/lint/adapt` | 作业搜索（支持活动、难度与账号筛选）、完整下载、校验与显式适配 |
| `advance-stage CODE FILE` / `advance-chain FILE` | 演习三星后实战的单关或连续推图（支持教学零耗、纯剧情与自定义编队复用） |
| `run-copilot FILE --expected-stage CODE [--sync]` | 低阶作业入口；支持 `--sync`、`--from-formation`、`--skip-story`、`--activity`、`--stage-id`、`--difficulty` |
| `fight STAGE --times N` / `farm ...` | 原生代理刷芯片与材料（支持 `--series`、`--drops`；零药零石） |
| `poll RUN_ID [--observe]` / `cancel RUN_ID` | 查询任务状态与恢复证据 / 请求停止执行器（支持作业、刷本、同步与养成） |
| `exit-battle [--run-id RUN_ID] [--expected-stage CODE]` | 停止指定执行器、退出对局并核对返回关卡页 |
| `resume --parent RUN_ID --actions FILE` | 原执行已停止且仍在战斗时续接战斗动作 |
| `sync-account [--account KEY] [--refresh-catalog]` | 通过 MaaCore 同步干员、精二列表与仓库库存（可 `poll` / `cancel`） |
| `record-operator NAME --facts FILE --evidence PATH` | 将巡检核对的技能、专精、模组事实补录回账号档案 |
| `raise-operator PLAN [--account KEY]` | 执行单个或批量明确养成计划（纯原生批量复用会话，可 `poll` / `cancel`） |
| `ui shot\|clickword\|click\|swipe\|batch ...` | 使用公共设备锁的标准化坐标单步或批量游戏画面交互 |
| `gc [--apply] [--screenshot-mb N] [--log-mb N]` | 预览或清理独立额度的截图与日志缓存 |

> `run-copilot`、`advance-stage` 与 `fight` / `farm` 始终关闭全部理智药、助战与源石；正常理智与养成材料按本次任务目标消耗。所有更新后的本地副本共享同一用户级设备锁。

## 目录分层与存储策略

```text
maa_agent/             正式业务模块与 CLI 入口
.agents/rules/         长期演进的公共 Agent 规则
docs/                  使用说明、配置指南与泛化实战经验
config/                配置模板（本地 agent.toml / profiles/ 保持忽略）
tasks/                 通用 MAA 任务模板
scripts/               Windows 包装入口、干员目录与离线 SDK 检查脚本
data/accounts/         本地账号事实（roster / depot / raising-plan.md 等）
data/copilots/         本地下载及适配后的作业文件
data/runs/             任务请求、结果、关键完成回调与关键画面
.runtime/              纯临时观察截图、日志与模型缓存
```

- **截图独立额度（默认 1 GiB）**：覆盖 `.runtime/` 临时观察与对应识别 JSON、调试截图及 `data/runs/` 历史任务图片，超额时按修改时间从旧到新清理；里程碑截图直接写入目标命名文件避免同帧重复保存，过期后可通过 `screenshot_available` 查看状态。模型、模板、作业与账号档案始终保留。
- **日志独立额度（默认 256 MiB）**：覆盖 `.runtime/`、`data/runs/`、项目 `debug/`、账号扫描日志与已配置 MAA 数据目录下的调试日志。受管任务日志按最多 8 MiB 分段，嵌套任务共享单一进程内维护器定时整理并保护活跃文件；任务请求、结果与原生 `completion_events` 持久保留，日志裁剪时返回 `events_truncated`。
- **兼容与保护**：用户手写的 `raising-plan.md` 保持原样；本地 JSON 读取自动兼容 UTF-8 BOM；旧 `.runtime/runs/` 下的任务 ID 仍支持 `poll`、`cancel` 与 `resume`；账号、机器路径、截图、日志与社区作业均仅保存于本地，不会提交到仓库。

## 文档导航

| 文档 | 内容 |
| --- | --- |
| [AGENTS.md](./AGENTS.md) | 面向 Agent 的核心操作约束与执行规范 |
| [docs/workflows.md](./docs/workflows.md) | 搜作业、适配、演习到实战、活动连推与缓存管理完整说明 |
| [docs/farming-and-inspection.md](./docs/farming-and-inspection.md) | `fight`/`farm` 原生刷本、`ui batch` 批量巡检与 `record-operator` 补录说明 |
| [docs/configuration.md](./docs/configuration.md) | `agent.toml`、`.env`、环境变量优先级、Profile 与资源目录说明 |
| [docs/onboarding.md](./docs/onboarding.md) | `sync-account` 一键账号同步与原有手动扫描兼容方式 |
| [docs/training.md](./docs/training.md) | `raise-operator` 原生 `OperProgress` 批次会话与屏幕核对养成规范 |
| [docs/local-update.md](./docs/local-update.md) | 本地已有部署/热修接入正式版本更新的操作步骤 |
| [docs/lessons.md](./docs/lessons.md) | 从实战中沉淀的泛化页面识别与控制经验 |
| [docs/battle-exit.md](./docs/battle-exit.md) | 停止执行器并退出战斗、核验返回关卡页的流程说明 |
| [docs/copilot-actions.md](./docs/copilot-actions.md) | 作业与屏幕步骤支持的动作协议（含 `MoveCamera`） |

## 当前进展

- [x] 环境诊断、资源版本/活动地图检查、ADB 路径提示与本地资源同步
- [x] 任务恢复证据汇总、跨副本用户级设备锁、全链路取消与独立截图/日志容量限额
- [x] 游戏截图、OCR、页面/覆盖层/首页理智、剧情控件与战前视频提示处理
- [x] 一键账号干员与仓库同步、批量 UI 巡检与已核对详情补录（保留人工确认事实）
- [x] 作业搜索（活动/难度/账号持有筛选）、完整下载、校验（含 `MoveCamera`）与显式战术适配
- [x] 演习三星后实战、动态结算过渡、教学零耗关、纯剧情关、自定义编队复用与活动连续推图
- [x] 原生代理刷芯片/材料（`fight`/`farm`）、作业同步执行、取消、退出战斗与战斗续接
- [x] 干员单个/批量养成计划（原生 `OperProgress` 批次会话复用 + 身份与目标核对屏幕步骤）
- [ ] 作业按账号练度适配度自动排序与 `advance-chain --from CODE` 断点续推
- [ ] 定向巡检干员未知技能/专精/模组并自动串联补录
- [ ] 自动 UID 识别与多账号自动切换
- [ ] 轻量本地任务控制台（GUI）
- [ ] 肉鸽局势分析与自主决策
- [ ] 危机合约

## 开发与测试

```powershell
# 运行离线单元测试（标准库与模拟对象）
python -m unittest discover -s tests -v

# 运行 MaaFramework 离线 SDK 检查（需已安装依赖）
python scripts/check_sdk.py
```

当前离线回归测试共 **187 项**（在真实 Windows 目录联接 `TEMP` 下 185 项通过、2 项非 Windows 平台检查跳过），覆盖配置隔离、作业适配与 `MoveCamera`、推图过渡与视频提示、自定义编队识别、原生刷本与批量巡检、专精回调语义与批量原生会话、全链路取消及独立容量限额；真实模拟器与原生 Core 流程需在本地部署环境实机核对。

简体中文为主要文档语言，英文说明见 [README.en.md](./README.en.md)。

## 致谢与许可

感谢原项目 [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent) 以及 [MAA](https://github.com/MaaAssistantArknights/MaaAssistantArknights)、[maa-cli](https://github.com/MaaAssistantArknights/maa-cli)、[MaaFramework](https://github.com/MaaXYZ/MaaFramework)、[PRTS Wiki](https://prts.wiki/) 与 [PRTS 作业站](https://prts.plus/) 的所有贡献者。

本项目代码采用 [GNU AGPL v3.0（AGPL-3.0-only）](./LICENSE)。第三方依赖、数据、作业及游戏相关素材的权利归各自权利人所有，详见 [第三方说明](./THIRD_PARTY_NOTICES.md)。
