<div align="center">

<img src="./logo.png" alt="Maa-Agent Logo" width="256" />

# Maa-Agent

给 AI 用的明日方舟本地工具集，基于 maa-cli、MaaFramework 和官方 MaaCore。

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows-0078D4)
[![Windows CI](https://github.com/Xenes-cyber/Maa-Agent/actions/workflows/tests.yml/badge.svg)](https://github.com/Xenes-cyber/Maa-Agent/actions/workflows/tests.yml)
![Status](https://img.shields.io/badge/Status-Alpha-orange)
[![License](https://img.shields.io/badge/License-AGPL--3.0-blue)](./LICENSE)

**简体中文** | [English](./README.en.md)

[怎么用](#怎么用) · [主要功能](#主要功能) · [常用示例](#常用示例) · [命令一览](#命令一览) · [Agent 指南](./AGENTS.md)

</div>

## 简介

平时让 Codex、Claude Code 这类能跑命令行的 AI 帮你推图、刷材料或者练干员时，直接看图点鼠标既慢又容易点歪。

Maa-Agent 把明日方舟里的常用操作做成了一套返回 JSON 的命令行工具：

- AI 负责动脑子：看你的干员和练度、上网找作业，缺人就自己换干员、调轴，打不过继续改。
- 工具负责干活：按统一的流程校验作业、核对关卡和地图、控制模拟器、跳剧情、看真实结算画面确认是不是三星。
- 全程走 ADB、MaaFramework 和官方 MaaCore，在后台操作模拟器，不碰你的鼠标键盘，平时该干嘛干嘛。

> 这个仓库基于 [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent) 修改维护，沿用 [AGPL-3.0-only](./LICENSE) 协议和原项目署名。
>
> 目前还是 **Alpha** 版本，主要在 **Windows + MuMu 模拟器（国服）** 下跑过（maa-cli 0.7.5 / MAA Core 6.20.1 / MaaFramework 5.14.3）。具体识图和原生任务效果还是得看你本机装的 Core、资源版本和游戏画面。

## 主要功能

### 找作业、改作业和推图

- **按自己 box 挑作业**：直接从 PRTS 作业站按关卡、活动和难度搜作业，可以只看自己有人的方案（包括干员组），顺便把等级、技能、专精、模组差多少标出来，方便 AI 决定直接抄还是换人。
- **自己改作业**：下载完整作业后，AI 可以直接改 JSON 或者用命令换干员、改动作、改难度，也支持 MAA v6 的镜头移动（`MoveCamera`）和屏幕点击/滑动；改了什么会记下来，后面翻车好排查。
- **先演习再实战**：推图默认先开演习，确认打到三星后，再重新核对关卡号、难度和理智进实战。同一关演习三星后，可以顺手复用第 4 编队（支持自定义编队名），核对完人数和干员名直接开打，省得实战再选一遍人；要是识别拿不准，就老老实实重编。
- **连推整章或整期活动**：写一份清单就能一关接一关往下推，里面可以混着放普通战斗关、教学零耗直进战斗关和纯剧情关。打完结算会等加载页过去，顺手点掉奖励弹窗和剧情跳过；碰到战前“视频资源下载”弹窗会自动点延后下载，把下不下载留给你自己定，不会傻等超时。

### 自动代理刷芯片和材料

- 能代理指挥的关卡直接用 `fight`（或者别名 `farm`）交给官方 MaaCore 刷，支持填刷几次、连战次数和多种掉落目标，哪个先到就先停。
- 默认不开理智药（包括快过期的）、不碎源石、不上传掉落。工具也会把“执行器跑完了”和“实际刷够没有”分开写清楚。

### 同步账号、巡检细节和干员养成

- **扫干员和仓库**：`sync-account` 直接调用本机装好的 MaaCore 扫干员列表和仓库，整理出干员表、精二名单、库存和摘要。后面再扫的时候，以前手填或核对过的技能、专精、模组记录还会留着。
- **批量翻页查细节**：想补查几个干员的技能、专精、模组，可以用 `ui batch` 在一次初始化里连着截屏、点按钮，查完用 `record-operator` 写回本地档案。
- **单个或批量养成**：
  - 精英化、技能升级和专精走官方原生 `OperProgress`。一次练多个干员且都是原生步骤时，会共用同一个前台会话，不用每练一个重启一遍，练完一个确认完再练下一个，出错或取消马上停。
  - 专精刚进训练室会记成进行中，等真练完再算，免得提前记成专三；精英化成功后等级会自动归 1。
  - 升级和开模组走屏幕步骤，每步先看完整干员名和选中的目标数字，对不上就停在确认前面，免得点过头。
  - 你自己写的 `raising-plan.md` 不会动，每次实际跑的计划快照单独存在任务目录和 `last-training-plan.json` 里。

### 平时用着省心的地方

- **不乱花资源**：推图和刷本默认不吃理智药、不借助战、不碎源石，只花任务本身需要的正常理智和养成材料。
- **不打架、随时能停**：同一台电脑上不同目录里的 Maa-Agent 共用同一把设备锁，免得两个任务同时抢模拟器；如果桌面版 MAA 正占着，会直接告诉你哪个进程占着、路径在哪。作业、刷本、同步、养成都有任务号，随时可以 `poll` 看进度、`cancel` 停掉（识别完和点击前都会再看一眼是不是取消了），打到一半也能用 `exit-battle` 撤退回关卡页。
- **自动控空间**：截图默认最多留 **1 GiB**，日志默认最多留 **256 MiB**，满了按时间从旧的开始删，正在写的文件不动；账号档案、作业、模型、任务请求和结果记录都会留着。
- **少折腾配置**：路径和限额都能写进 `config/agent.toml`，自动找当前有效的 MAA 资源目录。开新活动时用 `doctor --activity` 就能查有没有新地图，也能直接 `sync-resources` 从桌面版 MAA 把资源拷过来；顺带兼容了 PowerShell 带 BOM 的 UTF-8 文件、Windows 文件短暂占用重试和目录联接（Junction）路径。

## 怎么用

### 1. 准备环境

Windows 上先准备好这些：
- **Python 3.11+**（3.11 / 3.12 / 3.13 都测过）
- **模拟器 + 明日方舟**（自己先登好账号）
- **ADB**、官方 **[maa-cli](https://github.com/MaaAssistantArknights/maa-cli)** 和 **MAA Core 资源**，配好 `maa-cli` 的 `default` 连接文件（JSON 或 TOML）

### 2. 安装并检查一下

```powershell
git clone https://github.com/Xenes-cyber/Maa-Agent.git
cd Maa-Agent
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .
.venv\Scripts\python.exe -m maa_agent doctor
.venv\Scripts\python.exe -m maa_agent observe --full
```

- `doctor` 会把配置、资源目录、活动地图、ADB 路径和设备连接全过一遍，哪里缺东西会直接给提示。
- 想改路径或清理额度的话，把 [config/agent.example.toml](./config/agent.example.toml) 复制成 `config/agent.toml` 改就行（本地忽略，不进 Git），细节见 [配置说明](./docs/configuration.md)。
- 如果本地已经有旧版本或者自己改过代码，更新前先看一眼 [本地更新说明](./docs/local-update.md)；仓库里也带了 Windows 包装脚本 [scripts/maa-agent.cmd](./scripts/maa-agent.cmd)。

### 3. 先同步一次账号

把游戏切回首页，跑一下：

```powershell
python -m maa_agent sync-account --account current
```

干员和仓库数据会存在本地 `data/accounts/current/`。有小号的话，把 `current` 换成别的名字就行，详情看 [账号初始化](./docs/onboarding.md)。

### 4. 交给 AI 去跑

**项目本身不带大模型，也不用填 API Key**。让你平时用的 AI 读一下 [AGENTS.md](./AGENTS.md)，直接提需求就行，比如：

> “先看下游戏现在在哪个界面，然后按我的干员档案，给活动 `act56side` 的 `DS-1` 找个能打的作业。缺人就帮我改改，先演习打到三星再进实战，别吃理智药，别碎石。”

> “帮我代理刷 4 次 `PR-D-1` 芯片本，不吃理智药和源石，刷完告诉我实际刷了几次。”

> “按 `data/plans/fang.json` 把里面的干员练一下，练完更新本地档案。”

## Agent 接入与失败复盘

已有本地终端能力的客户端，可安装按场景加载的 Skills：

```powershell
python scripts/install_skills.py --target "$HOME/.agents/skills"
```

Codex 使用上面的用户技能目录；Claude Code 可改为 `$HOME/.claude/skills`。安装后刷新技能发现，直接让 Agent 使用 `maa-agent`。细节见 [接入说明](./docs/agent-integration.md)。

这轮增加了失败即时留图、`why` 日志事实抽取、低频战斗帧、地图/敌人/射程情报、联合关键词检索、召唤物识别和账号差距分档。旧活动可拆分登录、停止原生会话、自导航与 Copilot；货币对账在完整账号观察边界启用。

```powershell
python -m maa_agent advance-stage 4-3 data/copilots/4-3.json --record-frames 5
python -m maa_agent why RUN_ID
python -m maa_agent review-battle-frames RUN_ID --limit 8
```

详见 [失败复盘与战术情报](./docs/battle-analysis.md)。截图/OCR 使用关闭输入服务的只读连接，可以在长期任务执行时查看当前画面。自主改作业、演习验星和现有独立容量限额继续沿用。

## 常用示例

这些命令平时都是 AI 自己调，你也可以在终端里手敲。

### 搜作业 → 改作业 → 演习三星后进实战

```powershell
# 1. 按活动和自己有的干员筛作业（顺便看练度和技能差多少）
python -m maa_agent copilot search DS-1 --activity act56side --account current --owned-only

# 2. 下作业并检查格式
python -m maa_agent copilot fetch 91713 --output data/copilots/DS-1-original.json
python -m maa_agent copilot lint data/copilots/DS-1-original.json

# 3. 换干员或者改动作（也可以直接手改 JSON）
python -m maa_agent copilot adapt data/copilots/DS-1-original.json `
  --output data/copilots/DS-1-adapted.json `
  --replace "克洛丝=能天使" `
  --note "按现有练度替换后演习验证"

# 4. 先演习三星再进实战（顺手复用演习第 4 编队）
python -m maa_agent advance-stage DS-1 data/copilots/DS-1-adapted.json --activity act56side --reuse-practice-formation
```

> 上面的作业 ID 和干员名只是拿来演示命令长什么样，实际怎么选由 AI 按你的账号定。

### 连续推图（战斗、教学零耗、纯剧情混排）

本地写一份清单，比如 `data/plans/act56side.json`：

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

哪一关翻车或结果拿不准，会停在那一关并留好截图和日志，AI 改完作业就能接着往后打。更多参数看 [完整工作流](./docs/workflows.md)。

### 刷芯片 / 刷材料、批量巡检和补录

```powershell
# 原生代理刷本（不吃理智药、不碎石）
python -m maa_agent fight PR-D-1 --times 4
python -m maa_agent farm 1-7 --times 12 --series 0 --drops 30012=6

# 一次初始化跑多步截图/点击巡检
python -m maa_agent ui batch data/plans/inspect-steps.json --full

# 把核对好的技能、专精、模组写回账号档案
python -m maa_agent record-operator "干员完整姓名" --facts data/plans/observed-details.json --evidence .runtime/observations/recent.json --account current
```

详情看 [刷材料与批量巡检](./docs/farming-and-inspection.md)。

### 干员养成

照着 [examples/raising-plan.json](./examples/raising-plan.json) 写好单个或批量计划后运行：

```powershell
python -m maa_agent raise-operator data/plans/fang.json --account current
```

详情看 [养成计划](./docs/training.md)。

### 新活动查资源、同步和清缓存

```powershell
# 看看资源里有没有新活动地图，顺便检查 ADB 路径一不一致
python -m maa_agent doctor --activity act56side

# 桌面版 MAA 更新过资源的话，直接同步过来
python -m maa_agent sync-resources --from "<你的MAA目录>\resource"

# 先看看会删哪些，确认没问题再执行清理（截图 1 GiB / 日志 256 MiB）
python -m maa_agent gc
python -m maa_agent gc --apply --screenshot-mb 1024 --log-mb 256
```

## 命令一览

完整参数可以用 `python -m maa_agent --help` 查看。

| 命令 | 干什么用 |
| --- | --- |
| `doctor [--observe] [--activity ID]` | 查配置、资源、活动地图、ADB 路径和设备连接；加 `--observe` 顺便测截图识字 |
| `sync-resources --from DIR` | 把本地更新过的 MAA 资源拷到当前工具用的资源目录 |
| `observe [--full] [--no-save]` / `verify` | 截屏看当前页面 / 看结算星数或剿灭击杀数 |
| `home` / `stage CODE` | 回首页（顺便处理基建退出弹窗）/ 在当前章节里点开指定关卡 |
| `annihilation --expected-stage NAME` | 进剿灭并核对关卡 |
| `copilot search/fetch/lint/adapt/strip` | 搜作业（支持活动、难度、账号筛选）、下载、检查和改作业 |
| `advance-stage CODE FILE` / `advance-chain FILE` | 单关或清单连推：先演习三星再实战，支持教学零耗、纯剧情和编队复用 |
| `run-copilot FILE --expected-stage CODE [--sync]` | 底层跑作业入口；支持 `--sync`、`--from-formation`、`--skip-story`、`--activity`、`--stage-id`、`--difficulty` |
| `fight STAGE --times N` / `farm ...` | 原生代理刷芯片和材料（支持 `--series`、`--drops`；不吃药不碎石） |
| `poll RUN_ID [--observe]` / `cancel RUN_ID` | 查任务进度和证据 / 停掉正在跑的任务（作业、刷本、同步、养成都能用） |
| `exit-battle [--run-id RUN_ID] [--expected-stage CODE]` | 停掉执行器、撤退并确认回到关卡页 |
| `resume --parent RUN_ID --actions FILE` | 执行器停了但人还在局内时，接着打后面的动作 |
| `sync-account [--account KEY] [--refresh-catalog]` | 用 MaaCore 扫干员、精二列表和仓库 |
| `record-operator NAME --facts FILE --evidence PATH` | 把核对过的技能、专精、模组写回本地档案 |
| `raise-operator PLAN [--account KEY]` | 跑单个或批量养成计划（纯原生批量共用会话） |
| `ui shot\|clickword\|click\|swipe\|batch ...` | 只读截图，或持共享锁进行点击、滑动与批量操作 |
| `why [RUN_ID]` / `review-battle-frames RUN_ID` | 只读抽取日志事实与选择现存战斗帧 |
| `intel sync` / `intel stage CODE` | 拉取游戏表、生成本地地图/敌人/射程情报 |
| `navigate CODE [--event NAME] [--route FILE] [--startup]` | 独立旧活动导航与关卡核对 |
| `guard record/check/status/acknowledge` | 在账号观察边界核对货币并处理停止状态 |
| `policy export --output DIR` | 从单一分类导出 Claude/Codex 权限模板 |
| `gc [--apply] [--screenshot-mb N] [--log-mb N]` | 预览或按独立额度清截图和日志缓存 |

## 目录结构

仓库把代码、本地数据和临时缓存分开放了：

```text
├── maa_agent/          代码和命令行入口（随仓库更新）
├── .agents/rules/      给 AI 看的公共规则（随仓库更新）
├── skills/             标准 Agent Skills 接入包（按场景加载）
├── docs/               详细说明和实战经验（随仓库更新）
├── config/             配置模板（你自己的 agent.toml 和 profiles/ 只放本地）
├── tasks/              通用 MAA 任务模板
├── scripts/            Windows 包装脚本、干员目录脚本、离线 SDK 检查
│
├── data/               本地数据（不进 Git）
│   ├── accounts/       干员表、仓库、你自己写的 raising-plan.md 等
│   ├── copilots/       下下来或改过的作业
│   └── runs/           任务请求、结果、关键回调和关键截图
│
└── .runtime/           临时缓存（平时自动清，任务全停后整删也没事）
    └── ...             临时观察图、运行日志、模型缓存
```

- 截图默认留 **1 GiB**（含临时观察、调试图和 `data/runs/` 里的旧图片），日志默认留 **256 MiB**（含任务日志、原生回调和已配置 MAA 调试日志，受管日志每 8 MiB 切一段），超了按时间从旧到新删，正在写的文件不动。
- 账号档案、手写 `raising-plan.md`、作业、模型、任务请求和结果记录不会跟着缓存一起清掉；老版本 `.runtime/runs/` 里的任务号还能照常 `poll`、`cancel`、`resume`。

## 更多文档

| 文档 | 内容 |
| --- | --- |
| [docs/agent-integration.md](./docs/agent-integration.md) | Skills 安装、JSON 结果与客户端权限模板 |
| [docs/battle-analysis.md](./docs/battle-analysis.md) | 失败取证、日志事实、战斗帧、地图情报和对账 |
| [AGENTS.md](./AGENTS.md) | 给 AI 看的操作规范 |
| [docs/workflows.md](./docs/workflows.md) | 找作业、改作业、演习到实战、连推和清缓存详解 |
| [docs/farming-and-inspection.md](./docs/farming-and-inspection.md) | 代理刷本（`fight`/`farm`）、批量巡检（`ui batch`）和补录（`record-operator`） |
| [docs/configuration.md](./docs/configuration.md) | `agent.toml`、`.env`、环境变量优先级和资源目录规则 |
| [docs/onboarding.md](./docs/onboarding.md) | 一键同步账号和老版手动扫描方式 |
| [docs/training.md](./docs/training.md) | 原生 `OperProgress` 养成、批量会话和屏幕步骤格式 |
| [docs/local-update.md](./docs/local-update.md) | 本地已有部署或带临时修改时的更新办法 |
| [docs/lessons.md](./docs/lessons.md) | 实战里踩过的坑和页面识别经验 |
| [docs/battle-exit.md](./docs/battle-exit.md) | 停执行器、退出战斗并回到关卡页的说明 |
| [docs/copilot-actions.md](./docs/copilot-actions.md) | 作业和屏幕步骤支持的动作格式（含 `MoveCamera`） |

## 目前进度

- [x] 环境检查、资源和活动地图核对、ADB 路径提示、本地资源同步
- [x] 跨目录设备锁、全链路取消、任务恢复证据、截图和日志独立限额清理
- [x] 游戏截图、OCR、页面和首页理智识别、剧情跳过和战前视频弹窗处理
- [x] 一键同步干员和仓库、批量巡检、手动补录技能/专精/模组
- [x] 按活动/难度/自己有的干员筛作业、下载、检查（含 `MoveCamera`）和改作业
- [x] 演习三星后进实战、等加载和结算、教学零耗关、纯剧情关、自定义编队复用、活动连推
- [x] 原生代理刷芯片/材料（`fight`/`farm`）、Windows 同步模式、退出战斗、局内续接
- [x] 单个和批量干员养成（原生批量共用会话 + 屏幕核对）
- [ ] 按账号练度给作业自动排序，以及 `advance-chain --from CODE` 断点接着推
- [ ] 自动巡检未知的技能/专精/模组并顺手写回档案
- [ ] 自动认 UID 和多账号切换
- [ ] 轻量本地图形界面（GUI）
- [ ] 肉鸽（集成战略）
- [ ] 危机合约

## 测试与许可

```powershell
# 跑离线单元测试（只用标准库和模拟数据，不动游戏）
python -m unittest discover -s tests -v

# 跑 MaaFramework 离线 SDK 检查（需要先装好依赖）
python scripts/check_sdk.py
```

- 仓库开着 Windows CI，每次提交都会在 Python 3.11 / 3.12 / 3.13 上跑 189 项离线测试，外加 MaaFramework 离线 SDK 检查和最新 Windows 版 Core 6.23.3 / maa-cli 0.7.8 兼容性检查，也可以在 Actions 页面手动点跑。真机模拟器流程还是得在自己电脑上实测。
- 文档以简体中文为主，英文版在 [README.en.md](./README.en.md)。

感谢原项目 [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent)，以及 [MAA](https://github.com/MaaAssistantArknights/MaaAssistantArknights)、[maa-cli](https://github.com/MaaAssistantArknights/maa-cli)、[MaaFramework](https://github.com/MaaXYZ/MaaFramework)、[PRTS Wiki](https://prts.wiki/) 和 [PRTS 作业站](https://prts.plus/) 的各位贡献者。

代码采用 [GNU AGPL v3.0（AGPL-3.0-only）](./LICENSE)。第三方依赖、数据、作业和游戏素材的权利归各自权利人，见 [第三方说明](./THIRD_PARTY_NOTICES.md)。
