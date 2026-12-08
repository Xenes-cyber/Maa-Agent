<div align="center">

<img src="./logo.png" alt="Maa-Agent Logo" width="256" />

# Maa-Agent

给 AI 用的明日方舟 Windows 本地工具，让 AI 帮你推图、刷本、长挂肉鸽、日常收菜和练干员。

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows-0078D4)
[![Windows CI](https://github.com/Xenes-cyber/Maa-Agent/actions/workflows/tests.yml/badge.svg)](https://github.com/Xenes-cyber/Maa-Agent/actions/workflows/tests.yml)
![Status](https://img.shields.io/badge/Status-Alpha-orange)
[![License](https://img.shields.io/badge/License-AGPL--3.0-blue)](./LICENSE)

**简体中文** | [English](./README.en.md)

[怎么用](#怎么用) · [能做什么](#能做什么) · [进阶与手动参考](#进阶与手动参考) · [更多文档](#更多文档) · [Agent 指南](./AGENTS.md)

</div>

## 简介

想让 Codex、Claude Code 这类本地 AI 帮你打明日方舟，如果只让它看截图点鼠标，既慢又容易点歪。

Maa-Agent 基于官方 MAA Core、MaaFramework 和 maa-cli，把明日方舟里的常见操作打包成了 AI 能直接调用的本地工具和配套技能：

- **AI 负责动脑子**：看你的干员和仓库、查关卡和敌人情报、按你的 box 挑作业改轴、盯长挂进度，翻车了翻截图和日志继续调。
- **工具负责稳稳干活**：校验作业、核对关卡、后台操作模拟器、跳剧情、看真实结算确认结果，全程不抢你的鼠标键盘。
- **随时能看、随时能停**：看画面走只读连接，长任务跑着也不受影响；所有长任务都有记录，换个新聊天窗口也能接着查进度或收尾。

> 本仓库基于 [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent) 维护，沿用 [AGPL-3.0-only](./LICENSE) 协议和原项目署名。
>
> 当前仍为 **Alpha** 阶段，专注 **Windows + MuMu 模拟器（国服）** 环境（本机实测为 maa-cli 0.7.5 / MAA Core 6.20.1 / MaaFramework 5.14.3，CI 同步校验 Windows Core 6.23.3 / maa-cli 0.7.8 的离线兼容）。实际识别和原生任务效果仍取决于本机安装的 Core、资源版本与游戏画面。

## 怎么用

完全没碰过命令行也没关系，你不需要自己敲任何命令，只要把下面那段话丢给 AI 就行。

### 1. 先准备好两样东西

1. **Windows 电脑上的模拟器 + 明日方舟**：先自己打开模拟器，把账号登到游戏首页。
2. **一个能在你电脑上干活的 AI 工具**：比如 Codex、Claude Code 或其他支持本地终端/技能的 AI 客户端（模型直接用你客户端里现有的，这里不需要另外填 API Key）。

### 2. 复制下面这段话发给 AI，让它自己把环境配好

直接整段复制发给你的 AI，剩下的下载、装环境、连模拟器、装技能、自检和首次同步账号全部交给它处理：

```text
请帮我把 https://github.com/Xenes-cyber/Maa-Agent 这套明日方舟本地工具装到我这台 Windows 电脑上。
你自己看仓库里的说明，把需要的运行环境、模拟器连接、工具依赖和配套技能全部配好；配好之后先测一下能不能正常看到游戏画面，再帮我同步一次已经登在首页的明日方舟账号。
过程中如果缺东西、需要我手动下载、点开模拟器或点一下权限确认，直接用大白话告诉我怎么做；全部跑通之后跟我说一声，我就可以直接让你干活了。
```

### 3. 配好之后，像聊天一样提需求就行

AI 回复说已经配通后，平时你完全不用记什么指令，直接说话就行，比如：

- **找作业推图**：“按我现在的干员帮我给 4-3 找个能打的作业，缺人就帮我换人调轴，顺便开着战斗留图，先演习三星再进实战，别吃理智药、别碎石。”
- **连推活动或主线**：“帮我把这次活动普通关从头连推一遍，中间的剧情关和教学关一起过了，哪关翻车停在哪关告诉我。”
- **日常收菜**：“帮我把今天的日常收一下（公招、基建、信用商店和奖励），不刷本。”
- **刷芯片 / 刷材料**：“帮我代理刷 4 次 PR-D-1，不吃理智药也不碎源石，刷完告诉我实际刷了几次。”
- **后台长挂肉鸽**：“帮我在后台托管继续打刚才那局界园肉鸽，打完当前这一局就停。”
- **练干员**：“帮我把巫恋升到 60 级，顺便把她精一、技能拉到 7 级，练完更新一下我的本地档案。”

> 如果之后仓库更新了，也可以直接跟 AI 说一句“帮我更新一下本地的 Maa-Agent 和配套技能，保留我本地的数据和配置”，让它照着 [本地更新说明](./docs/local-update.md) 处理。

## 能做什么

### 找作业、看地图情报、改轴和连推

- **按你的 box 挑作业，还能带关键词搜**：从 PRTS 作业站按关卡、活动、难度和关键词（比如带“模组”的打法）一起搜作业。工具认得出召唤物和装置不算缺人，会对照你的账号把作业分成五档——直接能打、还有项要核对、差练度、差一人可借助战、缺人太多——干员组也会优先挑已经核对满足的人选。
- **先看地图、敌人和射程，再动手改作业**：可以同步本地游戏表，导出单关地块、行进路线、波次和敌人属性，改作业前先查站位、朝向和射程覆盖；换干员、调轴、改镜头移动或屏幕动作时不动原稿，替换词没匹配到也会直接报错，避免静默改空；还能一键另存去掉作者练度要求的副本先拿去演习试打。
- **先演习再实战，支持编队复用与断点连推**：
  - 推图默认先演习拿到三星，再重新核对关卡、难度和理智进实战；同一关演习过关后可以直接复用第 4 编队（支持自定义编队名），识别拿不准就老老实实重编。
  - 写一份清单就能把普通战斗关、教学零耗直进关和纯剧情关（带独立限时和逐关覆盖）混在一起连推，中途改完作业也能从指定那一关接着往后推。
  - 打曲谱、插曲或别传里的老活动，会先完成登录再核对画面自己导航进关；打完会自动等加载页、清奖励弹窗、跳剧情，碰到战前“视频资源下载”弹窗会自动点延后下载，把下不下载留给你自己决定。

### 长挂肉鸽、跨日保局恢复、日常收菜与刷本

- **后台托管长挂肉鸽，换新聊天窗口也不断**：可以把肉鸽交由 Windows 计划任务在后台持续运行，关掉终端或者新开一个 AI 对话照样跑；换新会话也能随时查进程有没有活着、有没有真正在推进、已经结算了几局、当前日志在哪。想收尾时可以只让它打完当前这一局就在结算处停下，不浪费打了一半的对局；任务结束、出错或触发停机后会自动清掉自己的计划任务注册。
- **假活看门狗与凌晨跨日保局恢复**：长挂盯的是游戏里真实的推进事件，而不是只看日志文件有没有刷新；画面卡在同一个目标太久没进展（默认连续 30 次且满 90 秒，可调）就会自动停机留证并保住当前探索。凌晨碰到“数据已更新，即将进行同步”、活动公告或“今日配给”弹窗时，原生控制停下来后可以自动或按指令清理弹窗再接回原对局；保局续打模式禁止新开局并拦住放弃路径，避免把现成对局点没了。
- **单局 Boss 候选覆盖（默认关闭）**：可以按当前这一局实际拿到的精二干员、技能和射程，单独生成一份临时 Boss 覆盖方案，不动官方资源，只在你明确开启试验时单次试用。
- **一键日常收菜**：一条指令就能跑完公招、基建（不碰训练室）、信用商店（默认不开信用作战）和领奖励，优先沿用你本地的日常配置，自带执行前后首页理智、货币和截图摘要，并纳入统一任务记录。
- **自动代理刷芯片和材料**：能代理指挥的关卡直接交给官方 MaaCore 刷，支持设置次数、连战和多种掉落目标，先到先停；默认不吃理智药（包括快过期的）、不碎源石、不上传掉落，把“执行器跑完”和“目标刷够没”分开写明。

### 同步账号、动态巡检、货币对账和干员养成

- **扫干员、仓库与新干员信息**：调用本机 MaaCore 扫描干员和仓库，以前手工核对或补录过的技能、专精、模组都会保留；定期自动刷新角色静态资料（默认 7 天）并补全刚抽到的新干员职业、分支和等级上限，像界园特勤这类免费培训角色会单独给出培训提醒。首页的理智、龙门币、源石和合成玉读数对三位数切边、图标粘连和加号按钮都做了复读校准。
- **批量与动态画面巡检**：想补查几个干员的技能、专精或模组，既可以按固定清单一次初始化连着截屏点按（还能只保留最后一步完整识字省上下文），也可以开单连接长会话边看画面边决定下一步，支持文字和颜色区域查找（纯找颜色跳过 OCR 更快）、同类拆字拼接和按钮标点容错；核对完顺手写回本地档案。
- **源石与合成玉精确对账**：开启货币守护后，优先记住首页精确的源石和合成玉数量，同时兼容仓库的取整读数；以后每次完整扫号都会自动对账，一旦出现说不清的异常减少就写停机标记拦住后续设备操作，等你核对确认后再放行。
- **精确升级与批量干员养成**：
  - 可以直接指定某个干员升到满级或具体等级，工具会原生定位干员、核对完整姓名，再用滚轮调到目标等级后才确认消耗；
  - 精英化、技能升级和专精走官方原生流程，纯原生批量养成共用同一次前台会话，出错或取消立刻停，也能把“晋升 + 升到指定等级”写进同一份计划；专精刚进训练室会记成进行中，晋升成功后等级自动归 1。
  - 同步、补录和养成共用账号级文件锁防止并发写坏，你自己手写的养成笔记文件保持原样。

### 失败留证、日志复盘与省心运维

- **出错瞬间留图、只读查日志和抽帧复盘**：不管是推图、日常、肉鸽还是养成，报错瞬间会通过独立只读连接立刻抓图，并整理同时段 MAA 截图；最终成功任务顺手留的图单独归为诊断证据，真正失败才归进主证据，查询进度时一并带回。排查问题不碰模拟器就能只读解析当前和轮转日志（支持按完整日期时间段定位），推图开了低频留图后还能按时间段均匀抽帧看漏怪和开技能时机。
- **随时找回任务与手动归档**：新开聊天窗口可以直接列出本机当前和近期所有任务号（包括后台托管任务），随时查进度、取消、撤退回关卡页或接着补动作；确认属于旧残留的历史记录可以显式归档，保留原有结果和日志。
- **开箱即用的配套技能与防打架保护**：仓库自带 5 个按场景加载的标准 Agent Skills（支持原地升级且保留你额外放进去的本地文件），以及可选的 Claude / Codex 权限参考模板和统一退出码。同一台电脑不同目录共用一把设备锁，桌面版 MAA 占着模拟器时会直接指出具体进程和路径；截图默认最多留 **1 GiB**、日志默认最多留 **256 MiB**，满了从旧到新自动清，正在写的文件和账号、作业、游戏表、任务记录都不会误删。

## 进阶与手动参考

如果你平时都是直接交给 AI 操作，下面这几块折叠内容不用看；想手动排障、自己写脚本，或者想了解底层命令长什么样，可以按需点开。

<details>
<summary>手动安装、同步与 Skills 配置步骤</summary>

1. 先在 Windows 上准备好 **Python 3.11+**（3.11 / 3.12 / 3.13 均已测过）、**模拟器 + 已登录的明日方舟**、**ADB**、官方 **[maa-cli](https://github.com/MaaAssistantArknights/maa-cli)** 和 **MAA Core 资源**，并配好 `maa-cli` 的 `default` 连接文件（JSON 或 TOML）。
2. 在 PowerShell 中拉取、安装并自检：

```powershell
git clone https://github.com/Xenes-cyber/Maa-Agent.git
cd Maa-Agent
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .
.venv\Scripts\python.exe -m maa_agent doctor
.venv\Scripts\python.exe -m maa_agent observe --full
```

3. 把游戏切回首页，同步一次账号（小号把 `current` 换别的名字即可）：

```powershell
.venv\Scripts\python.exe -m maa_agent sync-account --account current
```

4. 安装仓库自带的 5 个标准 Agent Skills（以及可选的权限模板）：

```powershell
# Codex 技能目录（Claude Code 改为 "$HOME/.claude/skills"；升级已有版本末尾加 --update）
.venv\Scripts\python.exe scripts\install_skills.py --target "$HOME/.agents/skills"

# 可选：导出 Claude / Codex 命令权限参考模板（先核对再按需合并）
.venv\Scripts\python.exe -m maa_agent policy export --output .runtime/harness-policy
```

- 自定义路径、缓存限额、元数据周期或看门狗参数：把 [config/agent.example.toml](./config/agent.example.toml) 复制成 `config/agent.toml` 修改即可（本地忽略，不进 Git），详见 [配置说明](./docs/configuration.md)。
- 仓库里也提供了 Windows 包装脚本 [scripts/maa-agent.cmd](./scripts/maa-agent.cmd)；不装 Skills 时可直接让 AI 读 [AGENTS.md](./AGENTS.md)。

</details>

<details>
<summary>常用命令示例（推图 / 肉鸽 / 日常 / 刷本 / 巡检 / 养成）</summary>

```powershell
# 同步游戏表、查关卡情报、搜/下/改作业并演习复盘
python -m maa_agent intel sync
python -m maa_agent intel stage 4-3
python -m maa_agent copilot search 4-3 --keyword "模组" --account current --owned-only
python -m maa_agent copilot fetch 91713 --output data/copilots/4-3-original.json
python -m maa_agent copilot lint data/copilots/4-3-original.json --intel data/game-data/intel/main_04-03.json
python -m maa_agent copilot adapt data/copilots/4-3-original.json --output data/copilots/4-3-adapted.json --replace "克洛丝=能天使" --note "按现有练度替换"
python -m maa_agent copilot strip data/copilots/4-3-original.json --output data/copilots/4-3-practice.json
python -m maa_agent advance-stage 4-3 data/copilots/4-3-adapted.json --record-frames 5 --reuse-practice-formation
python -m maa_agent why RUN_ID
python -m maa_agent review-battle-frames RUN_ID --since 30 --until 120 --limit 8

# 清单连推、断点续推与老活动导航
python -m maa_agent advance-chain data/plans/act56side.json
python -m maa_agent advance-chain data/plans/act56side.json --from CODE
python -m maa_agent navigate OF-1 --event "火蓝之心" --startup

# 后台托管肉鸽、查进度、本局结束后停、跨日恢复与单局 Boss 候选
python -m maa_agent daemon start examples/roguelike-jiegarden.json --resume
python -m maa_agent daemon list --active
python -m maa_agent daemon status RUN_ID
python -m maa_agent daemon stop RUN_ID --after-current
python -m maa_agent recover --goal resume
python -m maa_agent boss-override prepare data/plans/current-boss-roster.json --output data/boss-candidates/current

# 日常收菜、代理刷本与任务发现/归档
python -m maa_agent daily
python -m maa_agent fight PR-D-1 --times 4
python -m maa_agent farm 1-7 --times 12 --series 0 --drops 30012=6
python -m maa_agent runs --active
python -m maa_agent runs archive RUN_ID --reason "confirmed historical interruption"

# 批量/动态巡检、补录细节、精确升级、批量养成与货币对账
python -m maa_agent ui batch data/plans/inspect-steps.json --compact
python -u -m maa_agent ui session --stop-on-error
python -m maa_agent record-operator "干员完整姓名" --facts data/plans/observed-details.json --evidence .runtime/observations/recent.json --account current
python -m maa_agent level-operator 巫恋 --to 60 --account current
python -m maa_agent raise-operator data/plans/fang.json --account current
python -m maa_agent guard record --account current
python -m maa_agent guard status

# 活动地图检查、同步本地 MAA 资源与清理缓存
python -m maa_agent doctor --activity act56side
python -m maa_agent sync-resources --from "<你的MAA目录>\resource"
python -m maa_agent gc
python -m maa_agent gc --apply --screenshot-mb 1024 --log-mb 256
```

</details>

<details>
<summary>完整命令一览表（完整参数可用 <code>python -m maa_agent --help</code> 查看）</summary>

| 命令 | 干什么用 |
| --- | --- |
| `doctor [--observe] [--activity ID]` | 查配置、资源、活动地图、ADB 路径和设备连接；加 `--observe` 顺便测截图识字 |
| `sync-resources --from DIR` | 把本地更新过的 MAA 资源拷到当前工具用的资源目录 |
| `observe [--full] [--no-save]` / `verify` | 只读截屏看当前页面 / 看结算星数或剿灭击杀数 |
| `home` / `stage CODE` / `navigate CODE` | 回首页（处理基建退出弹窗）/ 本章找关 / 老活动独立导航与登录 |
| `annihilation --expected-stage NAME` | 进剿灭并核对关卡 |
| `copilot search/fetch/lint/adapt/strip` | 搜作业（活动/难度/关键词/账号分档）、下载、情报校验、改作业和剥离练度要求 |
| `intel sync` / `intel stage CODE` | 拉取或导入游戏表，生成单关地块、路线、敌人和射程情报 |
| `advance-stage CODE FILE` / `advance-chain FILE [--from CODE]` | 单关或清单连推：先演习三星再实战，支持教学零耗、纯剧情、编队复用、断点续推、低频留图和老活动导航 |
| `run-copilot FILE --expected-stage CODE [--sync]` | 底层跑作业入口；支持 `--sync`、`--from-formation`、`--skip-story`、`--record-frames`、`--activity`、`--stage-id`、`--difficulty` |
| `daemon start/stop/status/list` / `roguelike` | Windows 计划任务跨会话肉鸽托管、假活看门狗、保局恢复与本局结束后停止 |
| `recover --goal resume\|home` | 原生控制停止后核对跨日同步、公告、今日配给及已完成探索的页面恢复 |
| `boss-override prepare FILE --output DIR` | 按本局干员/精英/技能/射程生成默认关闭的单局 Boss 候选覆盖 |
| `daily [FILE]` | 一条命令跑公招、基建、信用商店和奖励，带首页前后摘要与统一归档 |
| `fight STAGE --times N` / `farm ...` | 原生代理刷芯片和材料（支持 `--series`、`--drops`；不吃药不碎石） |
| `runs [--kind KIND] [--active] [--limit N]` / `runs archive RUN_ID` | 发现当前与近期任务号 / 显式归档历史记录（保留原状态与日志） |
| `poll RUN_ID [--observe]` / `cancel RUN_ID` | 查任务进度、失败证据和帧清单 / 停掉正在跑的任务 |
| `exit-battle [--run-id RUN_ID] [--expected-stage CODE]` | 停掉执行器、撤退并确认回到关卡页 |
| `resume --parent RUN_ID --actions FILE` | 执行器停了但人还在局内时，接着打后面的动作 |
| `why [RUN_ID]` / `review-battle-frames RUN_ID` | 只读抽取当前与轮转日志事实（支持日期时间窗）/ 按时间段抽取已保存的战斗帧 |
| `sync-account [--account KEY] [--refresh-catalog]` | 扫干员、精二列表、仓库与新干员静态元数据，输出特勤培训提醒与首页精确货币 |
| `record-operator NAME --facts FILE --evidence PATH` | 把核对过的技能、专精、模组写回本地档案 |
| `level-operator NAME --to max\|N` | 原生定位干员并核对目标等级后升级 |
| `raise-operator PLAN [--account KEY]` | 跑单个或批量养成计划（支持纯原生共享会话、晋升叠加顶层 `level` 目标与屏幕步骤） |
| `guard record/check/status/acknowledge` | 优先按首页精确读数核对源石/合成玉并管理停机标记 |
| `ui shot\|clickword\|click\|swipe\|batch\|session` | 只读截图、带等待的单步点击/滑动、支持 `--compact`/`when` 的批量巡检与单连接 JSONL 动态会话 |
| `policy export --output DIR` | 导出 Claude / Codex 命令权限参考模板 |
| `gc [--apply] [--screenshot-mb N] [--log-mb N]` | 预览或按独立额度清截图和日志缓存 |

</details>

<details>
<summary>目录结构与本地离线测试</summary>

仓库把代码、本地数据和临时缓存分开放了：

```text
├── maa_agent/          代码和命令行入口（随仓库更新）
├── .agents/rules/      给 AI 看的公共规则（随仓库更新）
├── skills/             5 个按场景加载的标准 Agent Skills
├── docs/               详细说明和实战经验（随仓库更新）
├── config/             配置模板（你自己的 agent.toml 和 profiles/ 只放本地）
├── tasks/              通用 MAA 任务模板
├── examples/           配置、养成与肉鸽任务示例
├── scripts/            Windows 包装脚本、Skill 安装脚本、干员目录与离线校验脚本
│
├── data/               本地数据（不进 Git）
│   ├── accounts/       干员表、仓库、你自己写的 raising-plan.md 等
│   ├── copilots/       下下来或改过的作业
│   ├── game-data/      本地拉取的游戏表和单关地图情报
│   └── runs/           任务请求、结果、失败取证、战斗帧清单、归档记录和关键截图
│
└── .runtime/           临时缓存（平时自动清，任务全停后整删也没事）
    └── ...             临时观察图、运行日志、权限模板输出、模型缓存
```

- 截图默认留 **1 GiB**（含临时观察、战斗帧、失败留图和旧任务图片），日志默认留 **256 MiB**（含任务日志、原生回调和 MAA 调试日志，受管日志每 8 MiB 切段），超额按时间从旧到新删，活动日志不删。
- 账号档案、手写 `raising-plan.md`、作业、游戏表、模型、任务请求和结果记录不会随缓存一起清掉；旧目录 `.runtime/runs/` 里的任务号仍支持查询与取消。

本地跑离线单测与 SDK 检查（不连模拟器、不动游戏）：

```powershell
python -m unittest discover -s tests -v
python scripts/check_sdk.py
```

</details>

## 更多文档

| 文档 | 内容 |
| --- | --- |
| [AGENTS.md](./AGENTS.md) | 给 AI 看的操作规范 |
| [docs/agent-integration.md](./docs/agent-integration.md) | Skills 安装/升级、JSON 退出码和 Claude / Codex 权限模板 |
| [docs/field-workflows.md](./docs/field-workflows.md) | 跨会话肉鸽托管、保局停机、精确升级、紧凑巡检与精确货币对账 |
| [docs/long-run-and-ui.md](./docs/long-run-and-ui.md) | 任务发现/归档、日常收菜、假活看门狗、跨日恢复、JSONL 动态 UI 与 Boss 候选 |
| [docs/workflows.md](./docs/workflows.md) | 找作业、改作业、演习到实战、断点连推和清缓存详解 |
| [docs/battle-analysis.md](./docs/battle-analysis.md) | 失败取证、`why` 日志复盘、战斗帧、地图情报、老活动导航与货币对账 |
| [docs/farming-and-inspection.md](./docs/farming-and-inspection.md) | 代理刷本、批量巡检和细节补录 |
| [docs/training.md](./docs/training.md) | 原生 `OperProgress` 养成、批量会话和屏幕步骤格式 |
| [docs/configuration.md](./docs/configuration.md) | `agent.toml`、`.env`、环境变量优先级和资源目录规则 |
| [docs/onboarding.md](./docs/onboarding.md) | 一键同步账号和老版手动扫描方式 |
| [docs/local-update.md](./docs/local-update.md) | 本地已有部署或带临时修改时的更新办法 |
| [docs/lessons.md](./docs/lessons.md) | 实战里踩过的坑和页面识别经验 |
| [docs/battle-exit.md](./docs/battle-exit.md) | 停执行器、退出战斗并回到关卡页的说明 |
| [docs/copilot-actions.md](./docs/copilot-actions.md) | 作业和屏幕步骤支持的动作格式（含 `MoveCamera`） |

## 目前进度

- [x] 环境自检、资源和活动地图核对、本地资源同步
- [x] 跨目录设备锁、外部进程占锁提示、全链路取消、语义退出码、截图和日志独立限额清理
- [x] 只读截屏、OCR、页面与首页理智/龙门币/源石/合成玉精准读数、剧情跳过和战前视频弹窗处理
- [x] 失败独立只读留图、成功/失败证据分离、轮转日志时间窗只读复盘、低频战斗帧抽帧复盘
- [x] 游戏表同步、单关地块/路线/敌人/射程情报及站位/射程校验
- [x] 关键词与关卡联合搜作业、召唤物识别、账号五档差距评估、作业剥离与改轴
- [x] 演习三星后进实战、教学零耗关、纯剧情关、自定义编队复用、断点连推与老活动独立导航
- [x] 跨会话肉鸽后台托管、假活看门狗、跨日弹窗保局恢复、本局结算后停机与默认关闭的单局 Boss 候选
- [x] 一键日常收菜、原生代理刷本、任务发现与显式历史归档
- [x] 一键同步干员/仓库与新干员元数据、批量与动态 JSONL 巡检、手动补录、精确升级、批量养成与精确货币对账
- [x] 5 个标准 Agent Skills 接入包（支持原地升级）与 Claude / Codex 权限模板导出
- [ ] 自动巡检未知的技能/专精/模组并顺手写回档案
- [ ] 自动认 UID 和多账号切换
- [ ] 轻量本地图形界面（GUI）
- [ ] 危机合约

## 致谢与许可

- 仓库开着 Windows CI，每次提交都会在 Python 3.11 / 3.12 / 3.13 上跑 **294 项离线测试**，外加 Ruff `E9/F` 静态检查、MaaFramework 离线 SDK 检查和 Windows 版 Core 6.23.3 / maa-cli 0.7.8 兼容性检查，也可以在 Actions 页面手动点跑。真机模拟器流程仍需在自己电脑上实测。
- 文档以简体中文为主，英文版见 [README.en.md](./README.en.md)。

感谢原项目 [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent)，以及 [MAA](https://github.com/MaaAssistantArknights/MaaAssistantArknights)、[maa-cli](https://github.com/MaaAssistantArknights/maa-cli)、[MaaFramework](https://github.com/MaaXYZ/MaaFramework)、[PRTS Wiki](https://prts.wiki/)、[PRTS 作业站](https://prts.plus/) 与 [ArknightsGameData](https://github.com/Kengxxiao/ArknightsGameData) 的各位贡献者。战斗复盘、地图情报、Skills 与导航思路也参考了 [MaaPilot](https://github.com/mansicer/MaaPilot)、[arknights-auto-try](https://github.com/github19155/arknights-auto-try) 和 [MAA-PRTS](https://github.com/OriginiumLab/MAA-PRTS)。

代码采用 [GNU AGPL v3.0（AGPL-3.0-only）](./LICENSE)。第三方依赖、数据、作业和游戏素材的权利归各自权利人，见 [第三方说明](./THIRD_PARTY_NOTICES.md)。
