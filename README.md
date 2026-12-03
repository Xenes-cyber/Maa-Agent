<div align="center">

<img src="./logo.png" alt="Maa-Agent Logo" width="256" />

# Maa-Agent

**让 AI 看懂明日方舟战局，安全地用好你的干员。**

面向 AI Agent 的明日方舟本地工具集（基于 maa-cli、MaaFramework 与官方 MaaCore）

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows-0078D4)
[![Windows CI](https://github.com/Xenes-cyber/Maa-Agent/actions/workflows/tests.yml/badge.svg)](https://github.com/Xenes-cyber/Maa-Agent/actions/workflows/tests.yml)
![Status](https://img.shields.io/badge/Status-Alpha-orange)
[![License](https://img.shields.io/badge/License-AGPL--3.0-blue)](./LICENSE)

**简体中文** | [English](./README.en.md)

[快速开始](#5-分钟上手) · [能做什么](#它能帮你做什么) · [常用示例](#常用操作示例) · [命令速查](#命令速查) · [Agent 指南](./AGENTS.md)

</div>

## 这是什么？

如果你想让本地 AI Agent（如 Codex、Claude Code 等能执行终端命令的工具）帮你推主线、打活动、刷材料、盘点干员或做养成，直接让 AI 看屏幕点鼠标往往既慢又容易误操作。

**Maa-Agent 是专门给 AI 配的一套“眼睛 + 双手 + 安全护栏”**：

- **AI 负责想办法**：看你的干员表和练度，上网搜作业、挑方案，缺人时自己换干员、调站位和技能轴，先演习试打，打不过就改到能过。
- **工具负责稳执行**：把所有游戏操作收口到统一的 JSON 命令里——进关前核对完整关卡号与地图、不乱吃药不碎石、处理剧情和弹窗、最后按真实结算画面确认有没有三星，而不是执行器一退出就报“通关”。
- **后台静默不抢焦点**：全程通过 ADB、MaaFramework 和官方 MaaCore 与模拟器通信，不碰你的鼠标键盘，你可以照常干别的事。

> 本项目基于 [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent) 持续演进，沿用 [AGPL-3.0-only](./LICENSE) 开源协议与原项目署名。
>
> 当前处于 **Alpha** 阶段，基线实机验证环境为 **Windows + MuMu 模拟器（国服）**（maa-cli 0.7.5 / MAA Core 6.20.1 / MaaFramework 5.14.3）。具体页面识别与原生执行效果会受你本机安装的 Core、资源版本与游戏画面影响。

---

## 它能帮你做什么？

### 1. 搜作业、改作业、演习三星后再进实战
- **按你的账号挑作业**：直接从 PRTS 作业站按关卡、活动和难度搜索作业，支持按你已拥有的干员（含干员组）筛选，并把等级、技能、专精、模组的差距标出来，方便 AI 判断能不能直接抄或需要怎么改。
- **支持自主改战术**：AI 可以下载完整作业后直接改干员、改动作、调难度，也支持 MAA v6 的镜头移动（`MoveCamera`）与屏幕点击/滑动；每次调整都会留痕，方便复盘。
- **先演习，再实战**：默认先用演习券验证三星，确认没问题后再重新核对关卡编号、难度与理智进入实战。同一关演习三星后，还可开启**编队复用**——核对第 4 编队（支持自定义编队名）的人数与干员名单无误后直接开打，省去实战重新选人；一旦识别存疑会自动退回重新编队。
- **一份清单连推整章或整期活动**：单份 JSON 清单可以混排**普通战斗关**、**教学零耗直进战斗关**和**纯剧情关**；结算后会自动等待加载页、处理奖励弹窗、跳过剧情，遇到战前“视频资源下载”提示会自动选延后下载，把下载控制权留给你，不会卡死。

### 2. 自动代理刷芯片和材料
- 已解锁代理指挥的关卡可直接调用官方 MaaCore 原生代理刷本（`fight` / `farm`），支持指定最多刷几次、连战次数以及多种材料掉落目标（次数和掉落谁先达标就停）。
- 全程锁死**不用理智药（含临期药）、不碎源石、不上传掉落**，并把“执行器结束了”和“实际刷够了没有”分开报告。

### 3. 账号盘点、批量巡检与精准养成
- **一键同步干员和仓库**：`sync-account` 直接用本机已安装的 MaaCore 扫描干员列表与仓库材料，生成干员表、精二名单、库存表和可读摘要；后续再同步不会冲掉你已经确认过的技能、专精与模组记录。
- **批量翻页巡检 & 补录细节**：需要查看具体技能、专精或模组时，`ui batch` 可以在一次初始化内连续执行多步截图和点击（每步支持页面状态与文字核对），核对完用 `record-operator` 写回本地账号档案。
- **单个或批量干员养成**：
  - 精英化、技能升级和专精优先走官方原生 `OperProgress`。多个纯原生养成计划会自动复用同一个前台 MaaCore 会话提速，逐名核对落盘，遇到失败或取消立即停止。
  - **准确区分“刚开练”和“已专精”**：专精训练室启动后会记为进行中，绝不提前写成已专三；精英化成功后会自动将干员等级重置为 1。
  - 升级和模组走“先核对完整干员名与精确目标值，再确认”的屏幕步骤，选过头就会在确认前停住。
  - **绝不覆盖你的手写规划**：你自己维护的 `raising-plan.md` 始终原样保留，每次运行的计划快照会单独存到任务目录和 `last-training-plan.json`。

### 4. 安全护栏与省心运维
- **硬性资源底线**：推图与刷本默认且强制关闭全部理智药、助战和源石，只按本次任务目标消耗正常理智或养成材料。
- **防冲突与随时可停**：同一台电脑上不同目录的 Maa-Agent 共享同一把用户级设备锁，避免两个任务同时操作模拟器；如果桌面版 MAA 占着模拟器，会直接提示进程名、PID 和路径。作业、刷本、同步、养成都有标准任务号，随时可以 `poll` 查进度、`cancel` 中途取消（识别后、点击前都会复查取消状态），或用 `exit-battle` 撤退并回到关卡页。
- **硬盘空间自动兜底**：截图默认最多保留 **1 GiB**，日志默认最多保留 **256 MiB**，超出后自动按时间从最旧的开始清理，正在写入的文件受保护；而你的账号档案、作业、模型、任务请求和结果记录都会长期保留。
- **少折腾、对 Windows 友好**：一份 `config/agent.toml` 即可管理路径与限额；自动识别有效 MAA 资源目录，新活动更新地图时可用 `doctor --activity` 检查，或用 `sync-resources` 从桌面版 MAA 直接同步；自动兼容 PowerShell 生成的 UTF-8 BOM JSON、短暂文件占用重试以及 Windows 目录联接（Junction）路径。

---

## 5 分钟上手

### 第 1 步：准备基础环境

在 Windows 上提前准备好：
- **Python 3.11+**（已在 Python 3.11 / 3.12 / 3.13 验证）
- **模拟器 + 明日方舟**（自行登录好游戏账号）
- **ADB**、官方 **[maa-cli](https://github.com/MaaAssistantArknights/maa-cli)** 与 **MAA Core 资源**，并配好 `maa-cli` 的 `default` 连接配置（JSON 或 TOML）

### 第 2 步：安装并跑一次自检

```powershell
git clone https://github.com/Xenes-cyber/Maa-Agent.git
cd Maa-Agent
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .
.venv\Scripts\python.exe -m maa_agent doctor
.venv\Scripts\python.exe -m maa_agent observe --full
```

- `doctor` 会逐项检查配置、资源目录、活动地图、ADB 路径差异和设备连通性，有问题会给出具体修复提示。
- 需要自定义路径或截图/日志限额时，复制 [config/agent.example.toml](./config/agent.example.toml) 为本地 `config/agent.toml` 即可（不会提交到 Git），详见 [配置说明](./docs/configuration.md)。
- 已有旧部署或本地改过源码的目录，更新前可看 [本地更新说明](./docs/local-update.md)；仓库自带的 Windows 包装启动脚本位于 [scripts/maa-agent.cmd](./scripts/maa-agent.cmd)。

### 第 3 步：同步一次你的干员和仓库

先把游戏停在首页，运行：

```powershell
python -m maa_agent sync-account --account current
```

扫描结果会保存在本地 `data/accounts/current/`。如果你有多个账号，把 `current` 换成自己的账号标识即可。详见 [账号初始化](./docs/onboarding.md)。

### 第 4 步：交给你的 AI Agent

**Maa-Agent 不内置大模型，也不需要填 API Key**——直接让你平时用的 AI Agent 读一遍 [AGENTS.md](./AGENTS.md)，然后像聊天一样提需求就行：

> “先看看游戏现在在哪个页面，然后按我的干员档案，给活动 `act56side` 的 `DS-1` 找个我能打的作业。如果需要换人就帮我改一下，先演习打到三星再进实战，别吃理智药，别碎石。”

> “帮我用代理指挥刷 4 次 `PR-D-1` 芯片本，不要吃理智药和源石，刷完告诉我实际完成了几次。”

> “按 `data/plans/fang.json` 里的计划帮我练一下干员，完成后更新我的本地档案。”

---

## 常用操作示例

平时这些命令由 AI Agent 自动调用，你也可以在终端里直接手动运行。

### 搜作业 → 改作业 → 演习三星后进实战

```powershell
# 1. 按活动与你已拥有的干员筛选作业（会标出练度/技能差距）
python -m maa_agent copilot search DS-1 --activity act56side --account current --owned-only

# 2. 下载完整作业并检查格式
python -m maa_agent copilot fetch 91713 --output data/copilots/DS-1-original.json
python -m maa_agent copilot lint data/copilots/DS-1-original.json

# 3. 替换干员或调整战术并记录原因（也可直接编辑 JSON）
python -m maa_agent copilot adapt data/copilots/DS-1-original.json `
  --output data/copilots/DS-1-adapted.json `
  --replace "克洛丝=能天使" `
  --note "按现有练度替换后演习验证"

# 4. 先演习验三星再进实战（可选复用演习第 4 编队）
python -m maa_agent advance-stage DS-1 data/copilots/DS-1-adapted.json --activity act56side --reuse-practice-formation
```

> 上面的作业 ID 和干员名仅用于演示语法，实际作业和替换方案由 AI 按你的账号决定。

### 连续推图（混排战斗关、教学零耗关、纯剧情关）

写一份本地清单，比如 `data/plans/act56side.json`：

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

某一关如果不稳，流程会停在那一关并给出截图和日志，AI 改完作业就能接着往后推。更多参数见 [完整工作流](./docs/workflows.md)。

### 刷芯片 / 刷材料 & 巡检补录干员详情

```powershell
# 原生代理刷本（零理智药、零源石）
python -m maa_agent fight PR-D-1 --times 4
python -m maa_agent farm 1-7 --times 12 --series 0 --drops 30012=6

# 一次初始化连续执行多步截图/点击巡检
python -m maa_agent ui batch data/plans/inspect-steps.json --full

# 把巡检核对好的技能、专精、模组写回账号档案
python -m maa_agent record-operator "干员完整姓名" --facts data/plans/observed-details.json --evidence .runtime/observations/recent.json --account current
```

详见 [刷材料与批量巡检](./docs/farming-and-inspection.md)。

### 干员养成

参考 [examples/raising-plan.json](./examples/raising-plan.json) 写好单个或批量计划后运行：

```powershell
python -m maa_agent raise-operator data/plans/fang.json --account current
```

详见 [养成计划](./docs/training.md)。

### 新活动检查、资源同步与缓存清理

```powershell
# 检查本机资源是否已包含新活动地图，以及 ADB 路径是否一致
python -m maa_agent doctor --activity act56side

# 如果桌面版 MAA 已经更新了资源，直接同步过来
python -m maa_agent sync-resources --from "<你的MAA目录>\resource"

# 先预览清理内容，再实际清理（截图 1 GiB / 日志 256 MiB）
python -m maa_agent gc
python -m maa_agent gc --apply --screenshot-mb 1024 --log-mb 256
```

---

## 命令速查

运行 `python -m maa_agent --help` 可查看全部子命令和参数。

| 命令 | 做什么用 |
| --- | --- |
| `doctor [--observe] [--activity ID]` | 检查配置、资源、活动地图、ADB 路径与设备连接；加 `--observe` 顺便测截图和识字 |
| `sync-resources --from DIR` | 把本机已更新的 MAA 资源目录同步到当前工具使用的资源目录 |
| `observe [--full] [--no-save]` / `verify` | 截屏识别当前页面 / 核验结算星数或剿灭击杀数 |
| `home` / `stage CODE` | 回首页（自动处理基建退出弹窗）/ 在当前章节里点开指定关卡 |
| `annihilation --expected-stage NAME` | 进入并核对剿灭关卡 |
| `copilot search/fetch/lint/adapt` | 搜作业（支持活动、难度和账号持有筛选）、下载、检查与修改作业 |
| `advance-stage CODE FILE` / `advance-chain FILE` | 单关或清单连推：默认先演习三星再实战，支持教学零耗、纯剧情和编队复用 |
| `run-copilot FILE --expected-stage CODE [--sync]` | 底层作业执行入口；支持 `--sync`、`--from-formation`、`--skip-story`、`--activity`、`--stage-id`、`--difficulty` |
| `fight STAGE --times N` / `farm ...` | 原生代理刷芯片与材料（支持 `--series`、`--drops`；零药零石） |
| `poll RUN_ID [--observe]` / `cancel RUN_ID` | 查看任务进度与证据 / 停止正在跑的任务（作业、刷本、同步、养成通用） |
| `exit-battle [--run-id RUN_ID] [--expected-stage CODE]` | 停止执行器、主动撤退并核对回到关卡页 |
| `resume --parent RUN_ID --actions FILE` | 原执行器停了但还在局内时，续接后续战斗动作 |
| `sync-account [--account KEY] [--refresh-catalog]` | 用 MaaCore 扫描干员、精二列表和仓库库存 |
| `record-operator NAME --facts FILE --evidence PATH` | 把核对过的技能、专精、模组写入本地账号档案 |
| `raise-operator PLAN [--account KEY]` | 执行单个或批量养成计划（纯原生批量自动复用会话） |
| `ui shot\|clickword\|click\|swipe\|batch ...` | 带设备锁的截图、点文字、点坐标、滑动或批量多步操作 |
| `gc [--apply] [--screenshot-mb N] [--log-mb N]` | 预览或按独立额度清理截图和日志缓存 |

---

## 目录放了什么？哪些可以删？

项目把**公共代码/文档**、**你的本地数据**和**临时缓存**彻底分开：

```text
├── maa_agent/          核心代码与 CLI（随仓库更新）
├── .agents/rules/      给 AI 的公共操作规则（随仓库更新）
├── docs/               详细使用文档与实战经验（随仓库更新）
├── config/             配置模板（你自己的 agent.toml 和 profiles/ 仅存本地）
├── tasks/              通用 MAA 任务模板
├── scripts/            Windows 包装脚本、干员目录脚本、离线 SDK 检查
│
├── data/               【你的本地数据，永远不提交到 Git】
│   ├── accounts/       账号干员表、仓库、你手写的 raising-plan.md 等
│   ├── copilots/       下载和改过的本地作业
│   └── runs/           任务请求、结果、关键完成回调与关键画面
│
└── .runtime/           【临时缓存，用完随时可清】
    └── ...             临时观察截图、运行日志与模型缓存
```

- **自动限额**：截图默认最多留 **1 GiB**（含临时观察、调试图和 `data/runs/` 里的历史图片），日志默认最多留 **256 MiB**（含任务日志、原生回调与已配置 MAA 调试日志，受管日志按 8 MiB 分段），超了按时间从旧到新清理，正在用的文件不会动。
- **长期保留**：你的账号档案、手写 `raising-plan.md`、作业、模型、任务请求与结果记录都不会被缓存清理删掉；旧版 `.runtime/runs/` 里的任务号仍兼容查询、取消与续接。

---

## 详细文档

| 文档 | 说明 |
| --- | --- |
| [AGENTS.md](./AGENTS.md) | 给 AI Agent 阅读的完整操作规范 |
| [docs/workflows.md](./docs/workflows.md) | 搜作业、改作业、演习到实战、活动连推与缓存管理详解 |
| [docs/farming-and-inspection.md](./docs/farming-and-inspection.md) | 代理刷本（`fight`/`farm`）、批量巡检（`ui batch`）与详情补录（`record-operator`） |
| [docs/configuration.md](./docs/configuration.md) | `agent.toml`、`.env`、环境变量优先级与资源目录规则 |
| [docs/onboarding.md](./docs/onboarding.md) | 一键同步账号与旧版手动扫描兼容方式 |
| [docs/training.md](./docs/training.md) | 原生 `OperProgress` 养成、批量会话与屏幕核对步骤格式 |
| [docs/local-update.md](./docs/local-update.md) | 已有本地部署或带临时热修时的平滑升级方法 |
| [docs/lessons.md](./docs/lessons.md) | 从实战中总结的页面识别与控制经验 |
| [docs/battle-exit.md](./docs/battle-exit.md) | 停止执行器、退出战斗并回到关卡页的详细说明 |
| [docs/copilot-actions.md](./docs/copilot-actions.md) | 作业与屏幕步骤支持的动作格式（含 `MoveCamera`） |

---

## 当前进展

- [x] 环境自检、资源与活动地图核对、ADB 路径提示、本地资源同步
- [x] 跨目录设备锁、全链路取消、任务恢复证据、截图/日志独立容量自动清理
- [x] 游戏截图、OCR、页面与首页理智识别、剧情跳过与战前视频提示处理
- [x] 一键同步干员与仓库、批量 UI 巡检与技能/专精/模组补录
- [x] 按活动/难度/账号持有筛选作业、下载、校验（含 `MoveCamera`）与显式改作业
- [x] 演习三星后进实战、动态结算过渡、教学零耗关、纯剧情关、自定义编队复用与活动连推
- [x] 原生代理刷芯片/材料（`fight`/`farm`）、Windows 同步模式、退出战斗与局内续接
- [x] 单个与批量干员养成（原生批量会话复用 + 屏幕精确核对）
- [ ] 作业按账号练度适配度自动排序，以及 `advance-chain --from CODE` 断点续推
- [ ] 自动定向巡检未知技能/专精/模组并串联写回
- [ ] 自动识别 UID 与多账号自动切换
- [ ] 轻量本地任务控制台（GUI）
- [ ] 集成战略（肉鸽）局势分析与自主决策
- [ ] 危机合约

---

## 开发、测试与许可

```powershell
# 运行离线单元测试（标准库 + 模拟对象，不操作游戏）
python -m unittest discover -s tests -v

# 运行 MaaFramework 离线 SDK 检查（需先安装项目依赖）
python scripts/check_sdk.py
```

- 仓库已启用 Windows CI（自动运行 Python 3.11 / 3.12 / 3.13 共 187 项离线测试，以及 Windows Python 3.13 的 MaaFramework 离线 SDK 检查，也支持在 Actions 页面手动触发）。真实模拟器与原生游戏流程需在本机部署环境中实机核对。
- 简体中文为主要文档语言，英文版见 [README.en.md](./README.en.md)。

感谢原项目 [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent)，以及 [MAA](https://github.com/MaaAssistantArknights/MaaAssistantArknights)、[maa-cli](https://github.com/MaaAssistantArknights/maa-cli)、[MaaFramework](https://github.com/MaaXYZ/MaaFramework)、[PRTS Wiki](https://prts.wiki/) 与 [PRTS 作业站](https://prts.plus/) 的所有贡献者。

本项目代码采用 [GNU AGPL v3.0（AGPL-3.0-only）](./LICENSE)。第三方依赖、数据、作业及游戏相关素材的权利归各自权利人所有，详见 [第三方说明](./THIRD_PARTY_NOTICES.md)。
