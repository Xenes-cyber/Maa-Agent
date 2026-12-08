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

Maa-Agent 把明日方舟里的常用操作做成了一套返回 JSON 的命令行工具，还带了现成的 Agent Skills 接入包：

- AI 负责动脑子：看你的干员和练度、查地图和敌人情报、上网找作业，缺人就自己换干员调轴，翻车了看日志和截图继续改。
- 工具负责干活：按统一的流程校验作业、核对关卡和地图、控制模拟器、跳剧情、看真实结算画面确认是不是三星。
- 全程走 ADB、MaaFramework 和官方 MaaCore，在后台操作模拟器，不碰你的鼠标键盘；纯截图和 OCR 用关闭输入服务的只读连接，长任务跑着也能顺手看画面。

> 这个仓库基于 [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent) 修改维护，沿用 [AGPL-3.0-only](./LICENSE) 协议和原项目署名。
>
> 目前还是 **Alpha** 版本，主要在 **Windows + MuMu 模拟器（国服）** 下跑过（maa-cli 0.7.5 / MAA Core 6.20.1 / MaaFramework 5.14.3，CI 也同步测了最新版 Windows Core 6.23.3 / maa-cli 0.7.8 的离线接口兼容）。具体识图和原生任务效果还是得看你本机装的 Core、资源版本和游戏画面。

## 主要功能

### 找作业、看地图情报、改作业和推图

- **按自己 box 挑作业，还能加关键词**：从 PRTS 作业站按关卡、活动、难度和 `--keyword` 关键词一起搜作业（比如搜带“模组”的 4-3 方案）。工具能认出召唤物和装置不算缺人，并把结果按你的账号分成五档：`ready`（已满足）、`unchecked`（有待核对项）、`train`（已知练度差）、`borrow_candidate`（差一个位可考虑助战）和 `missing`，顺便标出练度、技能、专精和模组差距。
- **先查地图、敌人和射程，再改部署**：`intel sync` 从 `ArknightsGameData` 拉取或导入本地游戏表，`intel stage` 导出单关地块、路线检查点、波次、敌人属性与覆盖规则；`copilot lint --intel` 会检查站位地块合法性、朝向，并给出射程覆盖提示。
- **自由改作业，原稿不动**：下载完整作业后，AI 可以直接改 JSON，或者用 `copilot adapt` 换干员、改动作、改难度（支持 MAA v6 的 `MoveCamera` 镜头移动和屏幕点击/滑动），也可以用 `copilot strip` 另存一份去掉作者练度要求的副本先拿去演习试打。
- **先演习再实战，支持自定义编队复用**：推图默认先开演习，确认三星后再重新核对关卡号、难度和理智进实战。同一关演习三星后，可以顺手复用第 4 编队（支持自定义编队名），核对完人数和干员名直接开打；识别拿不准就老老实实重编。
- **连推整章、新活动和曲谱里的老活动**：写一份清单就能连推，里面可以混着放普通战斗关、教学零耗直进战斗关和纯剧情关。打曲谱/插曲/别传里的老活动，可以用 `navigate` 或 `--event` / `--route` / `--startup` 拆成“登录 → 停原生会话 → 按画面核对自导航 → 进关跑作业”。结算后会等加载页过去，顺手处理奖励弹窗和剧情跳过；碰到战前“视频资源下载”弹窗会自动点延后下载，把下不下载留给你自己定。

### 失败现场取证和战斗复盘

- **出错瞬间自动留图**：不管是推图、账号同步、代理刷本还是养成，只要 CLI 或原生 Core 碰到报错，会立刻抓一张当前画面（`shot_now`），并把同时段 MAA 自己存的原始截图（`maa_shots`）一起带回 JSON 结果和 `poll` 交接信息里，免得弹窗一闪而过事后查不到。
- **不碰模拟器也能查原因**：`why [RUN_ID]` 直接只读解析本地和 MAA 日志，把走过的步骤、找哪页失败、OCR 看到的字、卡加载多久、截屏失败记录按时间理出来，只报事实，让 AI 结合画面判断。
- **演习低频抽帧看翻车点**：推图或演习时加上 `--record-frames 5` 可以低频留图，打完用 `review-battle-frames RUN_ID` 按时间段均匀挑几帧出来，方便对着时间轴看漏怪、退场和开技能时机。

### 自动代理刷芯片和材料

- 能代理指挥的关卡直接用 `fight`（别名 `farm`）交给官方 MaaCore 刷，支持填最多刷几次、连战次数和多种掉落目标，哪个先到就先停。
- 默认不开理智药（包括快过期的）、不碎源石、不上传掉落，把“执行器跑完了”和“实际刷够没有”分开写清楚。

### 同步账号、巡检细节、货币对账和干员养成

- **扫干员和仓库**：`sync-account` 调用本机装好的 MaaCore 扫干员列表和仓库，整理出干员表、精二名单、库存和摘要。后面再扫的时候，以前手填或核对过的技能、专精、模组记录还会留着。
- **批量翻页查细节**：想补查几个干员的技能、专精、模组，可以用 `ui batch` 在一次初始化里连着截屏、点按钮，查完用 `record-operator` 写回本地档案。
- **可选的源石 / 合成玉对账**：启用 `guard record` 后，每次完整账号同步都会自动核对仓库里的源石和合成玉；如果出现说不清的异常减少，会写入停止标记拦住后续设备操作，等你核对确认后跑 `guard acknowledge` 再放行。
- **单个或批量养成**：
  - 精英化、技能升级和专精走官方原生 `OperProgress`。一次练多个干员且都是原生步骤时，会共用同一个前台会话，练完一个确认完再练下一个，出错或取消马上停。
  - 专精刚进训练室会记成进行中，等真练完再算，免得提前记成专三；精英化成功后等级会自动归 1。
  - 升级和开模组走屏幕步骤，每步先看完整干员名和选中的目标数字，对不上就停在确认前面，免得点过头。
  - 你自己写的 `raising-plan.md` 不会动，每次实际跑的计划快照单独存在任务目录和 `last-training-plan.json` 里。

### 给 AI 客户端配好的接入方式与省心运维

- **按场景加载的 5 个 Skills + 权限模板**：自带 `maa-agent`、`maa-agent-battle`、`maa-agent-account`、`maa-agent-diagnostics`、`maa-agent-roguelike` 五个标准 Skill，一条命令装进 Codex 或 Claude Code；也能用 `policy export` 导出一份现成的 Claude / Codex 权限参考模板（查询和常规任务放行，改配置/养成/撤退/原始点屏询问确认），配合语义化退出码（`0`–`5`）让 AI 知道下一步该干嘛。
- **不打架、随时能停**：同一台电脑上不同目录里的 Maa-Agent 共用同一把设备锁；如果桌面版 MAA 正占着模拟器，会直接告诉你哪个进程占着、路径在哪。作业、刷本、同步、养成都有任务号，随时可以 `poll` 看进度、`cancel` 停掉，打到一半也能用 `exit-battle` 撤退回关卡页。
- **自动控空间**：截图默认最多留 **1 GiB**，日志默认最多留 **256 MiB**，满了按时间从旧的开始删，正在写的文件不动；账号档案、作业、游戏表、模型、任务请求和结果记录都会留着。
- **少折腾配置**：路径和限额都能写进 `config/agent.toml`，自动找当前有效的 MAA 资源目录。开新活动时用 `doctor --activity` 查地图，或者用 `sync-resources` 从桌面版 MAA 把资源拷过来；顺带兼容了 PowerShell 带 BOM 的 UTF-8 文件、Windows 文件短暂占用重试和目录联接（Junction）路径。

### 跨会话肉鸽与正式升级

- `daemon start FILE --resume` 通过 Windows 计划任务托管肉鸽；新会话用 `daemon status RUN_ID` 接续查看，`daemon stop RUN_ID --after-current` 在本局结算后停止。
- `roguelike FILE --resume --stop-after-current` 提供保局恢复与结算边界停止；启动和当前探索分别处理。
- `level-operator NAME --to max|N` 自动定位干员并核对目标等级，养成计划可组合晋升与顶层 `level`。
- `ui batch --compact` 精简中间 OCR，断言支持同行拼接和 `any_of`；账号同步补齐新干员静态元数据、特勤培训提醒与主页精确货币。

命令、条件与首次切换方式见 [长挂与精确养成](./docs/field-workflows.md)。

### 真实推进与动态巡检

- 守护看门狗按连续目标与实际推进事件判定假活，停机时保留当前探索；`daemon status` 同时显示进程、推进和当前日志入口。
- 跨日同步与公告在原生控制退出后按明确页面恢复；新任务启动前核对页面，保局恢复继续禁止新开局和放弃路径。
- `ui session` 提供单连接 JSONL 条件操作、ROI 文字/颜色目标；单步 `ui click --wait SECONDS` 与批次 `when` 条件可直接使用。
- 三位数理智、图标粘连的龙门币补读、独立线程错误留图、历史日志时间窗和已核对候选排序已增强。
- Boss 候选按本局精英/技能/射程生成，默认关闭，单独实机尝试后再决定使用。

详见 [长挂推进与动态 UI](./docs/long-run-and-ui.md)。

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
- 本地已经有旧版本或者改过代码的，更新前先看一眼 [本地更新说明](./docs/local-update.md)；仓库里也带了 Windows 包装脚本 [scripts/maa-agent.cmd](./scripts/maa-agent.cmd)。

### 3. 先同步一次账号

把游戏切回首页，跑一下：

```powershell
python -m maa_agent sync-account --account current
```

干员和仓库数据会存在本地 `data/accounts/current/`。有小号的话，把 `current` 换成别的名字就行，详情看 [账号初始化](./docs/onboarding.md)。

### 4. 装上 Skills，交给 AI 去跑

**模型连接沿用你现有的 AI 客户端**。使用 Codex、Claude Code 或其他支持 Agent Skills 的客户端时，可直接安装仓库提供的 5 个 Skill：

```powershell
# Codex 用户技能目录（Claude Code 可把目标改为 "$HOME/.claude/skills"）
.venv\Scripts\python.exe scripts\install_skills.py --target "$HOME/.agents/skills"
# 升级已有接入包时，在这条安装命令末尾加 --update

# 可选：导出 Claude / Codex 命令权限参考模板（先检查再按需合并）
.venv\Scripts\python.exe -m maa_agent policy export --output .runtime/harness-policy
```

不装 Skill 也可以，直接让 AI 读一遍 [AGENTS.md](./AGENTS.md)。之后像聊天一样提需求就行，比如：

> “用 maa-agent，按我的账号给 4-3 找个作业。需要的话帮我换人调轴，开着低频战斗留图，先演习三星再进实战，别吃理智药，别碎石。”

> “帮我代理刷 4 次 `PR-D-1` 芯片本，不吃理智药和源石，刷完告诉我实际刷了几次。”

> “按 `data/plans/fang.json` 把里面的干员练一下，练完更新本地档案。”

更多接入细节和退出码说明看 [Agent 接入说明](./docs/agent-integration.md)。

## 常用示例

这些命令平时都是 AI 自己调，你也可以在终端里手敲。

### 搜作业、看地图情报、改作业和演习复盘

```powershell
# 1. 拉取或导入游戏表，生成单关地块/敌人/射程情报
python -m maa_agent intel sync
python -m maa_agent intel stage 4-3

# 2. 按关卡、关键词和自己有的干员搜作业（会分档并标出练度差）
python -m maa_agent copilot search 4-3 --keyword "模组" --account current --owned-only

# 3. 下载作业并结合地图情报做站位/射程检查
python -m maa_agent copilot fetch 91713 --output data/copilots/4-3-original.json
python -m maa_agent copilot lint data/copilots/4-3-original.json --intel data/game-data/intel/main_04-03.json

# 4. 换干员改动作，或另存一份去掉作者练度要求的副本先演习试打
python -m maa_agent copilot adapt data/copilots/4-3-original.json `
  --output data/copilots/4-3-adapted.json `
  --replace "克洛丝=能天使" `
  --note "按现有练度替换后演习验证"
python -m maa_agent copilot strip data/copilots/4-3-original.json --output data/copilots/4-3-practice.json

# 5. 先演习三星再进实战（顺手开 5 秒低频留图，并复用演习第 4 编队）
python -m maa_agent advance-stage 4-3 data/copilots/4-3-adapted.json --record-frames 5 --reuse-practice-formation

# 6. 如果演习翻车了，只读抽日志事实 + 挑战斗帧复盘
python -m maa_agent why RUN_ID
python -m maa_agent review-battle-frames RUN_ID --since 30 --until 120 --limit 8
```

> 上面的作业 ID 和干员名只是拿来演示命令长什么样，实际怎么选由 AI 按你的账号定。

### 连续推图（混排战斗、教学零耗、纯剧情）和老活动导航

本地写一份清单，比如 `data/plans/act56side.json`：

```json
[
  {"stage": "DS-1", "file": "../copilots/act56side/DS-1.json", "activity": "act56side"},
  {"stage": "DS-TR-1", "file": "../copilots/act56side/DS-TR-1.json", "zero_ap": true, "formation": false},
  {"stage": "DS-ST-2", "type": "story"}
]
```

```powershell
# 连续推进当前活动或主线
python -m maa_agent advance-chain data/plans/act56side.json
# 从清单中的指定关卡继续执行
python -m maa_agent advance-chain data/plans/act56side.json --from CODE

# 打曲谱里的老活动：先登录再独立导航进去
python -m maa_agent navigate OF-1 --event "火蓝之心" --startup
python -m maa_agent advance-stage OF-1 data/copilots/OF-1.json --event "火蓝之心" --startup
```

哪一关翻车或结果拿不准，会停在那一关并留好截图和日志，AI 改完作业就能接着往后打。更多参数看 [完整工作流](./docs/workflows.md) 和 [失败复盘与战术情报](./docs/battle-analysis.md)。

### 刷芯片 / 刷材料、批量巡检、补录和货币对账

```powershell
# 原生代理刷本（不吃理智药、不碎石）
python -m maa_agent fight PR-D-1 --times 4
python -m maa_agent farm 1-7 --times 12 --series 0 --drops 30012=6

# 一次初始化跑多步截图/点击巡检，并把核对好的细节写回档案
python -m maa_agent ui batch data/plans/inspect-steps.json --full
python -m maa_agent record-operator "干员完整姓名" --facts data/plans/observed-details.json --evidence .runtime/observations/recent.json --account current

# 启用源石/合成玉对账（后续每次完整 sync-account 会自动核对）
python -m maa_agent guard record --account current
python -m maa_agent guard status
```

详情看 [刷材料与批量巡检](./docs/farming-and-inspection.md)。

### 干员养成、资源同步和清缓存

```powershell
# 跑单个或批量养成计划（参考 examples/raising-plan.json）
python -m maa_agent raise-operator data/plans/fang.json --account current

# 查新活动地图、从桌面版 MAA 同步资源、预览并清理缓存
python -m maa_agent doctor --activity act56side
python -m maa_agent sync-resources --from "<你的MAA目录>\resource"
python -m maa_agent gc
python -m maa_agent gc --apply --screenshot-mb 1024 --log-mb 256
```

养成细节看 [养成计划](./docs/training.md)。

## 命令一览

完整参数可以用 `python -m maa_agent --help` 查看。

| 命令 | 干什么用 |
| --- | --- |
| `doctor [--observe] [--activity ID]` | 查配置、资源、活动地图、ADB 路径和设备连接；加 `--observe` 顺便测截图识字 |
| `sync-resources --from DIR` | 把本地更新过的 MAA 资源拷到当前工具用的资源目录 |
| `observe [--full] [--no-save]` / `verify` | 只读截屏看当前页面 / 看结算星数或剿灭击杀数 |
| `home` / `stage CODE` / `navigate CODE` | 回首页（处理基建退出弹窗）/ 本章找关 / 老活动独立导航与登录 |
| `annihilation --expected-stage NAME` | 进剿灭并核对关卡 |
| `copilot search/fetch/lint/adapt/strip` | 搜作业（支持活动、难度、关键词、账号分档）、下载、情报校验、改作业和剥离练度要求 |
| `intel sync` / `intel stage CODE` | 拉取或导入游戏表，生成单关地块、路线、敌人和射程情报 |
| `advance-stage CODE FILE` / `advance-chain FILE [--from CODE]` | 单关或清单连推：先演习三星再实战，支持教学零耗、纯剧情、编队复用、低频留图和老活动导航 |
| `run-copilot FILE --expected-stage CODE [--sync]` | 底层跑作业入口；支持 `--sync`、`--from-formation`、`--skip-story`、`--record-frames`、`--activity`、`--stage-id`、`--difficulty` |
| `why [RUN_ID]` / `review-battle-frames RUN_ID` | 只读抽取日志事实 / 按时间段抽取已保存的战斗帧 |
| `ui session` / `ui click ... --wait SECONDS` | 单连接动态 JSONL 巡检与带等待的输入 |
| `recover --goal resume\|home` | 核对同步/公告及已完成探索的页面恢复 |
| `boss-override prepare FILE --output DIR` | 默认关闭的单局 Boss 候选资源覆盖 |
| `daily [FILE]` | 公招、基建、信用商店和奖励；首页前后摘要与统一归档 |
| `runs [--kind KIND] [--active] [--limit N]` | 从本地记录发现当前与近期任务号，供查询和取消 |
| `runs archive RUN_ID` | 显式归档历史记录，保留原始执行状态与日志 |
| `daemon start/stop/status/list` / `roguelike` | 跨会话肉鸽托管、保留现有探索、结算后停止 |
| `level-operator NAME --to max\|N` | 自动选择干员并核对目标等级后升级 |
| `fight STAGE --times N` / `farm ...` | 原生代理刷芯片和材料（支持 `--series`、`--drops`；不吃药不碎石） |
| `poll RUN_ID [--observe]` / `cancel RUN_ID` | 查任务进度、失败证据和帧清单 / 停掉正在跑的任务 |
| `exit-battle [--run-id RUN_ID] [--expected-stage CODE]` | 停掉执行器、撤退并确认回到关卡页 |
| `resume --parent RUN_ID --actions FILE` | 执行器停了但人还在局内时，接着打后面的动作 |
| `sync-account [--account KEY] [--refresh-catalog]` | 用 MaaCore 扫干员、精二列表和仓库 |
| `record-operator NAME --facts FILE --evidence PATH` | 把核对过的技能、专精、模组写回本地档案 |
| `raise-operator PLAN [--account KEY]` | 跑单个或批量养成计划（纯原生批量共用会话） |
| `guard record/check/status/acknowledge` | 在完整账号观察边界核对源石/合成玉并处理停机标记 |
| `policy export --output DIR` | 导出 Claude / Codex 命令权限参考模板 |
| `ui shot\|clickword\|click\|swipe\|batch ...` | 只读截图，或持锁进行点击、滑动与批量多步操作 |
| `gc [--apply] [--screenshot-mb N] [--log-mb N]` | 预览或按独立额度清截图和日志缓存 |

## 目录结构

仓库把代码、本地数据和临时缓存分开放了：

```text
├── maa_agent/          代码和命令行入口（随仓库更新）
├── .agents/rules/      给 AI 看的公共规则（随仓库更新）
├── skills/             5 个按场景加载的标准 Agent Skills
├── docs/               详细说明和实战经验（随仓库更新）
├── config/             配置模板（你自己的 agent.toml 和 profiles/ 只放本地）
├── tasks/              通用 MAA 任务模板
├── scripts/            Windows 包装脚本、Skill 安装脚本、干员目录与离线校验脚本
│
├── data/               本地数据（不进 Git）
│   ├── accounts/       干员表、仓库、你自己写的 raising-plan.md 等
│   ├── copilots/       下下来或改过的作业
│   ├── game-data/      本地拉取的游戏表和单关地图情报
│   └── runs/           任务请求、结果、失败取证、战斗帧清单和关键截图
│
└── .runtime/           临时缓存（平时自动清，任务全停后整删也没事）
    └── ...             临时观察图、运行日志、权限模板输出、模型缓存
```

- 截图默认留 **1 GiB**（含临时观察、战斗帧、失败留图和 `data/runs/` 里的旧图片），日志默认留 **256 MiB**（含任务日志、原生回调和已配置 MAA 调试日志，受管日志每 8 MiB 切一段），超了按时间从旧到新删，正在写的文件不动。
- 账号档案、手写 `raising-plan.md`、作业、游戏表、模型、任务请求和结果记录不会跟着缓存一起清掉；老版本 `.runtime/runs/` 里的任务号还能照常 `poll`、`cancel`、`resume`。

## 更多文档

| 文档 | 内容 |
| --- | --- |
| [docs/agent-integration.md](./docs/agent-integration.md) | Skills 安装、JSON 退出码和 Claude / Codex 权限模板 |
| [docs/battle-analysis.md](./docs/battle-analysis.md) | 失败取证、`why` 日志复盘、战斗帧、地图情报、老活动导航与货币对账 |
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
- [x] 跨目录设备锁、全链路取消、语义退出码、货币对账、截图和日志独立限额清理
- [x] 只读截屏、OCR、页面和首页理智识别、剧情跳过和战前视频弹窗处理
- [x] 失败即时留图、`why` 只读日志事实抽取、低频战斗帧和抽帧复盘
- [x] 游戏表同步与单关地块/路线/敌人/射程情报，及站位/射程校验
- [x] 关键词与关卡联合搜作业、召唤物识别、账号五档差距评估、`copilot strip` 和改作业
- [x] 演习三星后进实战、动态结算过渡、教学零耗关、纯剧情关、自定义编队复用、活动连推与老活动独立导航
- [x] 一键同步干员和仓库、批量巡检、手动补录技能/专精/模组、原生代理刷本和批量干员养成
- [x] 5 个标准 Agent Skills 接入包与 Claude / Codex 权限模板导出
- [x] `advance-chain --from CODE` 断点接着推
- [ ] 自动巡检未知的技能/专精/模组并顺手写回档案
- [ ] 自动认 UID 和多账号切换
- [ ] 轻量本地图形界面（GUI）
- [x] 原生通关向肉鸽：跨会话托管、保局恢复与本局结束后停止
- [ ] 危机合约

## 测试与许可

```powershell
# 跑离线单元测试（只用标准库和模拟数据，不动游戏）
python -m unittest discover -s tests -v

# 跑 MaaFramework 离线 SDK 检查（需要先装好依赖）
python scripts/check_sdk.py
```

- 仓库开着 Windows CI，每次提交都会在 Python 3.11 / 3.12 / 3.13 上跑 **294 项离线测试**，外加 Ruff 完整 F 系列静态检查、MaaFramework 离线 SDK 检查和最新 Windows 版 Core 6.23.3 / maa-cli 0.7.8 兼容性检查，也可以在 Actions 页面手动点跑。真机模拟器流程还是得在自己电脑上实测。
- 文档以简体中文为主，英文版在 [README.en.md](./README.en.md)。

感谢原项目 [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent)，以及 [MAA](https://github.com/MaaAssistantArknights/MaaAssistantArknights)、[maa-cli](https://github.com/MaaAssistantArknights/maa-cli)、[MaaFramework](https://github.com/MaaXYZ/MaaFramework)、[PRTS Wiki](https://prts.wiki/)、[PRTS 作业站](https://prts.plus/) 与 [ArknightsGameData](https://github.com/Kengxxiao/ArknightsGameData) 的各位贡献者。战斗复盘、地图情报、Skills 与导航思路也参考了 [MaaPilot](https://github.com/mansicer/MaaPilot)、[arknights-auto-try](https://github.com/github19155/arknights-auto-try) 和 [MAA-PRTS](https://github.com/OriginiumLab/MAA-PRTS)。

代码采用 [GNU AGPL v3.0（AGPL-3.0-only）](./LICENSE)。第三方依赖、数据、作业和游戏素材的权利归各自权利人，见 [第三方说明](./THIRD_PARTY_NOTICES.md)。
