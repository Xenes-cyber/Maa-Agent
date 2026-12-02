<div align="center">

<img src="./logo.png" alt="Maa-Agent Logo" width="256" />

# Maa-Agent

**让 Agent 看懂战局，用好你的干员。**

基于 maa-cli、MaaFramework 与官方 MaaCore API 的明日方舟 Agent 工具集

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS-0078D4)
![Status](https://img.shields.io/badge/Status-Alpha-orange)
[![License](https://img.shields.io/badge/License-AGPL--3.0-blue)](./LICENSE)

**简体中文** | [English](./README.en.md)

[快速开始](#快速开始) · [完整工作流](./docs/workflows.md) · [账号与养成](./docs/training.md) · [配置说明](./docs/configuration.md) · [Agent 指南](./AGENTS.md)

</div>

## 项目介绍

Maa-Agent 为具备本地终端能力的 Agent 提供观察游戏、管理账号档案、自主适配作业、连续推图、执行养成与核验战果的标准化 CLI 工具集（统一输出 JSON）：

- **Agent 负责战术决策**：结合你的账号干员与练度，搜索社区作业、评估缺员与练度差距、自主替换干员、调整部署与技能时序，并根据演习结果持续迭代。
- **公共执行层负责可靠控制**：统一处理动作校验、设备互斥锁、完整关卡编号与难度核对、理智/参数约束、剧情跳过与结算证据判定。
- **后台无打扰交互**：纯走 ADB、MaaFramework 与官方 MaaCore C API，不碰桌面鼠键，不抢占窗口焦点。

> 本仓库是基于 [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent) 的持续改进分支，代码继续沿用 [AGPL-3.0-only](./LICENSE) 与原项目署名。
>
> 项目仍处于 **Alpha** 阶段：原有验证版本为 Windows（maa-cli 0.7.5 / MAA Core 6.20.1 / MaaFramework 5.14.3）与 macOS（maa-cli 0.7.5 / MAA Core 6.21.1 / MaaFramework 5.14.3）。本分支新增工作流与修复均已覆盖离线回归测试，实际游戏识别表现仍需结合你本机安装的 Core、资源版本、账号与游戏画面核对。

## 核心特性与近期更新

相比上游基础版本，本分支结合多轮高强度实战（主线/活动连推、演习验星、账号同步与干员养成）已完成以下重点增强（详见 [PR #1](https://github.com/Xenes-cyber/Maa-Agent/pull/1)、[PR #2](https://github.com/Xenes-cyber/Maa-Agent/pull/2)、[PR #3](https://github.com/Xenes-cyber/Maa-Agent/pull/3)）：

### 1. 自主作业适配与账号感知筛选
- 新增 `copilot search / fetch / lint / adapt` 命令链，支持完整下载动作、合法性检查与显式战术适配（干员替换、动作替换、难度调整、备注记录），作者要求默认保留，已评估调整可记录留痕。
- 支持 `--activity` / `--stage-id` 精准区分重名活动关卡；多个内部 ID 命中时列出候选，多义代号亦可结合画面中文标题唯一定位。
- 支持 `copilot search --account current --owned-only`，按账号已持有干员及干员组筛选作业，并单独标注练度、技能、专精与模组差异供 Agent 决策。

### 2. 演习验星、实战衔接与活动连续推图
- 新增 `advance-stage` 与 `advance-chain`：默认先演习验证三星，再重新核对关卡编号、难度与理智进入实战；执行全程强制关闭理智药与源石。
- **动态结算与剧情衔接**：结算返回改为轮询等待真实页面，自动处理 `RHODES ISLAND` 加载页、战后剧情、LOG 对话页与奖励弹窗；统一合并“跳过”按钮识别，剧情跳过确认结合明确弹窗与官方勾选图标模板。
- **混合清单与教学/纯剧情关**：`advance-chain` 支持逐关独立配置，单份清单可混排普通战斗关、教学零耗直进战斗关（`zero_ap: true, formation: false`，补充费用小区域放大与二值化 OCR）以及纯剧情关（`type: story`，与战斗三星分开报告）。
- **编队复用与短生命周期终端兼容**：支持 `--reuse-practice-formation`，在同一关演习三星后核对第 4 编队人数与完整名单以省去实战重复编队（证据待确认时自动回退重新编队）；`run-copilot` 新增 `--sync`（适配 Windows 短生命周期终端）、`--from-formation` 与 `--skip-story`。

### 3. 一键账号同步与精准养成工作流
- 新增 `sync-account`：通过已安装官方 MaaCore 在独立同步子进程中扫描 `OperBox`（干员）与 `Depot`（仓库），更新持有、精英阶段、等级与库存，同时保留人工确认的技能、专精与模组，并自动刷新账号摘要 `README.md`。
- 新增 `raise-operator`：支持单个或批量养成计划。晋升、技能升级、专精优先调用官方 `OperProgress`（区分已开练 `PrerequisiteTraining` 与目标达成）；等级与模组采用基于当前画面的步骤计划，每步精确核对完整干员名（含 L2D 噪点区补读）、模组代号与目标数值。
- **保护用户手写规划**：用户维护的 `raising-plan.md` 永远不会被覆盖；每次执行计划快照单独写入任务目录 `plan.json` 与 `last-training-plan.json`。

### 4. 配置统一、资源诊断与本地同步
- 支持项目级 `config/agent.toml` 与 `.env`（环境变量始终优先），见 [config/agent.example.toml](./config/agent.example.toml) 与 [配置说明](./docs/configuration.md)。
- 统一以 `maa dir resource` 有效资源目录为准，主索引缺失时才回退旧索引并保持两套数据隔离。
- 新增 `doctor --activity ID`（查看资源路径、更新时间、活动信息并校验指定活动地图）与 `sync-resources --from DIR`（从本地已更新 MAA 资源目录同步）；设备占用冲突提示输出命中的 MAA / `maa-cli` 进程名、PID 与可执行路径；首页补齐理智解析。

### 5. 数据分层与独立截图/日志容量限额
- 彻底拆分长期知识、账号事实、任务记录与临时缓存，避免 `.runtime/` 与业务数据混杂。
- **独立双额度自动清理**：截图默认 **1 GiB**（1024 MiB），日志默认 **256 MiB**，超额后按文件时间从旧到新清理；任务输出按最多 8 MiB 分段，运行期间定时整理并保护正在写入的活跃文件，保留任务请求、结果、关键完成回调、作业与账号档案。

## 快速开始

### 1. 准备环境

安装 Python 3.11+（已测试 3.13）、模拟器与游戏、ADB，以及官方 [maa-cli](https://github.com/MaaAssistantArknights/maa-cli) 和 MAA Core 资源。自行登录游戏并准备好 `maa-cli` 的 `default` JSON/TOML profile，确保可正常连接模拟器。

### 2. 安装与环境诊断

**Windows**：

```powershell
git clone https://github.com/Xenes-cyber/Maa-Agent.git
cd Maa-Agent
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .
.venv\Scripts\python.exe -m maa_agent doctor
.venv\Scripts\python.exe -m maa_agent observe --full
```

**macOS（Apple Silicon + MuMu）**：参照 [macOS 部署指南](./docs/macos.md) 运行：

```bash
bash scripts/setup_macos.sh
.venv/bin/python -m maa_agent doctor
.venv/bin/python -m maa_agent observe --full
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
# 按活动与账号持有情况筛选作业（同时显示练度与技能差异）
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

### 干员养成计划

参考 [examples/raising-plan.json](./examples/raising-plan.json) 编写本地计划（支持单个对象或批量数组），执行：

```powershell
python -m maa_agent raise-operator data/plans/fang.json --account current
```

晋升、技能与专精优先调用官方 MaaCore `OperProgress`，等级与模组采用精确核对的屏幕步骤。详见 [养成计划](./docs/training.md)。

### 新活动资源诊断、本地同步与缓存清理

```powershell
# 检查有效资源目录及指定活动地图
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
| `doctor [--observe] [--activity ID]` | 检查配置、资源版本、活动地图、ADB 与依赖；`--observe` 额外验证截图与 OCR |
| `sync-resources --from DIR` | 从本地已更新 MAA 资源目录同步到有效资源目录 |
| `setup-macos [--address ADDRESS]` | 发现 macOS MuMu 实例并创建连接配置（保留已有配置） |
| `observe [--full] [--no-save]` / `verify` | 观察当前页面 / 核验战果与剿灭击杀数 |
| `home` / `stage CODE` | 返回首页 / 在当前章节导航关卡（支持数字主线编号） |
| `annihilation --expected-stage NAME` | 进入并核对剿灭关卡 |
| `copilot search/fetch/lint/adapt` | 作业搜索（支持活动与账号筛选）、完整下载、校验与显式适配 |
| `advance-stage CODE FILE` / `advance-chain FILE` | 演习三星后实战的单关或连续推图（支持教学零耗、纯剧情与编队复用） |
| `run-copilot FILE --expected-stage CODE [--sync]` | 低阶作业入口；支持 `--sync`、`--from-formation`、`--skip-story`、`--no-formation` |
| `poll RUN_ID [--observe]` / `cancel RUN_ID` | 查询任务状态与恢复证据 / 请求停止执行器 |
| `exit-battle [--run-id RUN_ID] [--expected-stage CODE]` | 停止指定执行器、退出对局并核对返回关卡页 |
| `resume --parent RUN_ID --actions FILE` | 原执行已停止且仍在战斗时续接战斗动作 |
| `sync-account [--account KEY] [--refresh-catalog]` | 通过 MaaCore 同步干员、精二列表与仓库库存 |
| `raise-operator PLAN [--account KEY]` | 执行单个或批量明确养成计划 |
| `ui shot\|clickword\|click\|swipe ...` | 使用公共设备锁的标准化坐标游戏画面交互 |
| `gc [--apply] [--screenshot-mb N] [--log-mb N]` | 预览或清理独立额度的截图与日志缓存 |

> `run-copilot` 与 `advance-stage` 默认自动使用第 4 编队，且始终关闭理智药、助战与源石；正常理智与养成材料按本次任务目标消耗。

## 目录分层与存储策略

```text
maa_agent/             正式业务模块与 CLI 入口
.agents/rules/         长期演进的公共 Agent 规则
docs/                  使用说明、配置指南与泛化实战经验
config/                配置模板（本地 agent.toml / profiles/ 保持忽略）
tasks/                 通用 MAA 任务模板
scripts/               Windows/macOS 包装入口与干员目录脚本
data/accounts/         本地账号事实（roster / depot / raising-plan.md 等）
data/copilots/         本地下载及适配后的作业文件
data/runs/             任务请求、结果、关键完成回调与关键画面
.runtime/              纯临时观察截图、日志与模型缓存
```

- **截图独立额度（默认 1 GiB）**：覆盖 `.runtime/` 临时观察与对应识别 JSON、调试截图及 `data/runs/` 历史任务图片，超额时按修改时间从旧到新清理；历史图片过期后可通过 `screenshot_available` 查看状态。模型、模板、作业与账号档案始终保留。
- **日志独立额度（默认 256 MiB）**：覆盖 `.runtime/`、`data/runs/`、项目 `debug/`、账号扫描日志与已配置 MAA 数据目录下的调试日志。受管任务日志按最多 8 MiB 分段并在运行期间定时整理，活跃写入文件受保护；任务请求、结果与原生 `completion_events` 持久保留，日志裁剪时返回 `events_truncated`。
- **兼容与保护**：用户手写的 `raising-plan.md` 保持原样；旧 `.runtime/runs/` 下的任务 ID 仍支持 `poll`、`cancel` 与 `resume`；账号、机器路径、截图、日志与社区作业均仅保存于本地，不会提交到仓库。

## 文档导航

| 文档 | 内容 |
| --- | --- |
| [AGENTS.md](./AGENTS.md) | 面向 Agent 的核心操作约束与执行规范 |
| [docs/workflows.md](./docs/workflows.md) | 搜作业、适配、演习到实战、活动连推与缓存管理完整说明 |
| [docs/configuration.md](./docs/configuration.md) | `agent.toml`、`.env`、环境变量优先级、Profile 与资源目录说明 |
| [docs/onboarding.md](./docs/onboarding.md) | `sync-account` 一键账号同步与原有手动扫描兼容方式 |
| [docs/training.md](./docs/training.md) | `raise-operator` 原生 `OperProgress` 与屏幕核对养成计划规范 |
| [docs/local-update.md](./docs/local-update.md) | 本地已有部署/热修接入正式版本更新的操作步骤 |
| [docs/lessons.md](./docs/lessons.md) | 从实战中沉淀的泛化页面识别与控制经验 |
| [docs/battle-exit.md](./docs/battle-exit.md) | 停止执行器并退出战斗、核验返回关卡页的流程说明 |
| [docs/copilot-actions.md](./docs/copilot-actions.md) | 作业与屏幕步骤支持的动作协议 |
| [docs/macos.md](./docs/macos.md) | macOS Apple Silicon + MuMu 部署指南 |

## 当前进展

- [x] 环境诊断、资源版本/活动地图检查与本地资源同步
- [x] 任务恢复证据汇总、设备冲突进程定位与独立截图/日志容量限额
- [x] 游戏截图、OCR、页面/覆盖层/首页理智识别与剧情控件处理
- [x] 一键账号干员与仓库同步（保留人工确认的技能、专精与模组）
- [x] 作业搜索（活动/账号持有筛选）、完整下载、校验与显式战术适配
- [x] 演习三星后实战、动态结算过渡、教学零耗关、纯剧情关与活动连续推图
- [x] 作业执行（含 Windows 同步模式与编队复用）、取消、退出战斗与战斗续接
- [x] 干员单个/批量养成计划（原生 `OperProgress` + 身份与目标核对屏幕步骤）
- [ ] 自动 UID 识别与多账号自动切换
- [ ] 长期常驻 Core 会话复用与轻量本地任务控制台（GUI）
- [ ] 肉鸽局势分析与自主决策
- [ ] 危机合约

## 开发与测试

```powershell
python -m unittest discover -s tests -v
```

当前离线回归测试覆盖配置隔离、作业适配、推图过渡、合并剧情按钮、教学零耗与纯剧情清单、账号同步、养成计划保护与独立容量限额（Windows 下 115 项通过、2 项 POSIX 平台跳过）；单元测试使用标准库与模拟对象，真实模拟器流程需另行实机核对。

简体中文为主要文档语言，英文说明见 [README.en.md](./README.en.md)。

## 致谢与许可

感谢原项目 [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent) 以及 [MAA](https://github.com/MaaAssistantArknights/MaaAssistantArknights)、[maa-cli](https://github.com/MaaAssistantArknights/maa-cli)、[MaaFramework](https://github.com/MaaXYZ/MaaFramework)、[PRTS Wiki](https://prts.wiki/) 与 [PRTS 作业站](https://prts.plus/) 的所有贡献者。

本项目代码采用 [GNU AGPL v3.0（AGPL-3.0-only）](./LICENSE)。第三方依赖、数据、作业及游戏相关素材的权利归各自权利人所有，详见 [第三方说明](./THIRD_PARTY_NOTICES.md)。
