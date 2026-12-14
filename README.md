<div align="center">

<img src="./assets/logo.png" alt="Maa-Agent Logo" width="256" />

# Maa-Agent

给 AI 用的明日方舟 Windows 本地工具：推图、长挂肉鸽、日常收菜、刷材料、练干员都能直接交给 AI 跑。

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows-0078D4)
[![Windows CI](https://github.com/Xenes-cyber/Maa-Agent/actions/workflows/tests.yml/badge.svg)](https://github.com/Xenes-cyber/Maa-Agent/actions/workflows/tests.yml)
![Status](https://img.shields.io/badge/Status-Alpha-orange)
[![License](https://img.shields.io/badge/License-AGPL--3.0-blue)](./LICENSE)

**简体中文** | [English](./docs/README.en.md)

[怎么用](#怎么用) · [主要功能](#主要功能) · [源码导航](#源码导航) · [更多文档](#更多文档) · [Agent 指南](./AGENTS.md)

</div>

## 这是什么

让 Codex、Claude Code 这类本地 AI 直接看截图点鼠标玩明日方舟，又慢又容易点歪。

Maa-Agent 基于官方 MAA Core、MaaFramework 和 maa-cli，把游戏里的常用操作做成了 AI 能直接调的工具和配套技能。AI 负责看你的干员、挑作业、改轴、盯进度；具体操作全在后台走 ADB 和官方 Core 完成，不抢你的鼠标键盘，长任务跑着也能随时看画面、随时停。

> 基于 [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent) 修改维护，沿用 [AGPL-3.0-only](./LICENSE) 协议。
>
> 目前还是 **Alpha**，只在 **Windows + MuMu 模拟器（国服）** 下实际跑过。具体识图和原生任务效果还是看你本机装的 MAA Core、资源版本和游戏画面。

## 怎么用

没碰过命令行也没关系，不用自己敲任何命令。

### 1. 准备两样东西

1. **Windows 电脑 + 模拟器 + 登录好的明日方舟**：把游戏开到首页就行。
2. **一个能在本地干活的 AI 客户端**：比如 Codex、Claude Code（直接用你客户端里现有的模型，这里不用另外填 API Key）。

### 2. 把下面这段话直接发给 AI

整段复制发给 AI，下载、装环境、连模拟器、装配套技能、测画面和同步账号全让它自己搞定：

```text
请帮我把 https://github.com/Xenes-cyber/Maa-Agent 这套明日方舟本地工具装到我这台 Windows 电脑上。
你自己看仓库里的说明，把需要的运行环境、模拟器连接、工具依赖和配套技能都配好；配完先测一下能不能正常看到游戏画面，再帮我同步一次已经登在首页的明日方舟账号。
中途哪里缺东西、需要我手动下载、点开模拟器或者确认权限，直接用大白话告诉我怎么做；全部跑通之后等待我的命令。
```

### 3. 配好之后，直接聊天提需求

- **找作业推图**：“帮我通关 xx-xx”
- **连推活动**：“帮我把这次活动普通关从头连推一遍，剧情和教学关一起过了，哪关翻车停在哪关告诉我。”
- **日常收菜**：“帮我收一下今天日常（公招、基建、信用商店、领奖励），不刷本。”
- **代理刷本**：“帮我代理刷 4 次 PR-D-1，不吃药不碎石。”
- **后台挂肉鸽**：“帮我在后台托管继续打刚才那局界园肉鸽，打完这一局就停。”
- **练干员**：“帮我把巫恋升到 60 级、精一、技能拉到 7 级，练完更新一下档案。”

以后仓库更新了，也可以直接跟 AI 说“帮我更新一下本地的 Maa-Agent 和技能，保留我本地数据和配置”。

## 主要功能

- **找作业、改作业和连推**：按你的干员和关键词在 PRTS 作业站筛作业，先查地图和敌人情报再换人改轴，原稿不动。推图默认先演习三星再进实战，支持复用第 4 编队；写份清单就能把普通关、教学关、剧情关一起连推，中途翻车改完能接着往后推，也支持打曲谱里的老活动。
- **后台长挂肉鸽和跨日恢复**：可以通过 Windows 计划任务在后台托管肉鸽，关终端、换新聊天窗口照样跑，随时能查进度，也能设成“打完当前这局就停”。挂机卡死没进展会自动停下来保住当前对局；碰到凌晨跨日同步或公告弹窗，支持清理后接回原局。
- **日常收菜和代理刷本**：一条指令收完公招、基建（不动训练室）、信用商店和奖励；能代理的关卡直接交给官方 MAA Core 刷芯片和材料，支持设次数和掉落目标，默认不吃理智药、不碎源石。
- **扫账号、查细节、对账和练干员**：一键扫干员和仓库，保留以前手填的技能/专精/模组，定期补齐新干员资料；想补查干员细节支持批量或交互式巡检并写回档案。干员升级可以直接指定目标等级（或满级），精英化、技能和专精走官方原生流程并支持批量连续练；还能开启源石/合成玉对账，异常减少会自动拦停。
- **翻车留证和防打架**：报错会自动抓当前画面和 MAA 截图，不碰模拟器就能查日志和抽战斗帧复盘；新聊天窗口随时能找回历史或进行中的任务号并按需归档。多个目录共用同一把设备锁，桌面版 MAA 占着模拟器会直接提示进程；截图和日志按额度自动清理，不删账号、作业和任务记录。

<details>
<summary>给熟悉终端的用户 / AI 看：手动安装与参考</summary>

Windows 上准备好 Python 3.11+、ADB、[maa-cli](https://github.com/MaaAssistantArknights/maa-cli) 和 MAA Core 资源（配好 `default` 连接文件）后：

```powershell
git clone https://github.com/Xenes-cyber/Maa-Agent.git
cd Maa-Agent
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .
.venv\Scripts\python.exe -m maa_agent doctor
.venv\Scripts\python.exe -m maa_agent observe --full
.venv\Scripts\python.exe -m maa_agent sync-account --account current

# 安装 5 个 Agent Skills（Claude Code 把目标改成 "$HOME/.claude/skills"，升级加 --update）
.venv\Scripts\python.exe scripts\install_skills.py --target "$HOME/.agents/skills"
```

- 完整命令列表用 `python -m maa_agent --help` 查看，详细参数和示例看 [AGENTS.md](./AGENTS.md) 与下方文档。
- 自定义路径、缓存额度或看门狗参数：把 [config/agent.example.toml](./config/agent.example.toml) 复制成 `config/agent.toml` 修改（不进 Git）。
- 本地代码、数据（`data/`）和临时缓存（`.runtime/`）分开存放；截图默认留 1 GiB、日志默认留 256 MiB，满额从旧到新清理。
- 离线单测与 SDK 检查：`python -m unittest discover -s tests -v`、`python scripts/check_sdk.py`。

</details>

## 源码导航

| 想看什么 | 从哪里开始 |
| --- | --- |
| 程序入口与命令参数 | [app](./app/) · [command_groups](./command_groups/) |
| 战斗、养成与托管 | [battle](./battle/) · [accounts](./accounts/) · [managed](./managed/) |
| 画面识别、设备输入与任务执行 | [device](./device/) · [execution](./execution/) |
| 日志、证据与环境检查 | [artifacts](./artifacts/) · [operations](./operations/) |
| 离线测试与工具脚本 | [tests](./tests/) · [scripts](./scripts/) |

## 更多文档

| 文档 | 内容 |
| --- | --- |
| [AGENTS.md](./AGENTS.md) | 给 AI 看的操作规范 |
| [维护指南](./docs/architecture.md) · [术语表](./docs/GLOSSARY.md) | 代码目录、入口、[Python 导入迁移](./docs/architecture.md#python-导入迁移)与任务结果含义 |
| [示例文件](./docs/examples/) | [模拟器连接](./docs/examples/profile.json) · [干员养成](./docs/examples/raising-plan.json) · [肉鸽托管](./docs/examples/roguelike-jiegarden.json) |
| [docs/agent-integration.md](./docs/agent-integration.md) | Skills 安装升级、退出码和权限模板 |
| [docs/field-workflows.md](./docs/field-workflows.md) | 后台肉鸽托管、保局停机、精确升级与货币对账 |
| [docs/long-run-and-ui.md](./docs/long-run-and-ui.md) | 任务发现归档、日常收菜、假活看门狗、跨日恢复、动态 UI 与 Boss 候选 |
| [docs/workflows.md](./docs/workflows.md) | 找作业、改作业、演习到实战、断点连推和清缓存 |
| [docs/battle-analysis.md](./docs/battle-analysis.md) | 失败取证、日志复盘、战斗帧、地图情报与老活动导航 |
| [docs/farming-and-inspection.md](./docs/farming-and-inspection.md) | 代理刷本、批量巡检和细节补录 |
| [docs/training.md](./docs/training.md) | 干员养成计划与屏幕步骤格式 |
| [docs/configuration.md](./docs/configuration.md) | 配置文件、环境变量与资源目录规则 |
| [docs/onboarding.md](./docs/onboarding.md) | 账号同步与旧扫描导入 |
| [docs/local-update.md](./docs/local-update.md) | 本地已有部署时的更新方式 |
| [docs/lessons.md](./docs/lessons.md) | 实战踩坑与页面识别经验 |
| [docs/battle-exit.md](./docs/battle-exit.md) | 停执行器并退出战斗说明 |
| [docs/copilot-actions.md](./docs/copilot-actions.md) | 作业和屏幕步骤动作格式 |

## 目前进度

- [x] 搜作业、地图情报校验、改轴、演习到实战、断点连推与老活动导航
- [x] 后台托管肉鸽、假活保局、跨日弹窗恢复与本局结束后停止
- [x] 一键日常收菜、原生代理刷本、任务发现与归档
- [x] 账号同步、动态 UI 巡检、精确升级、批量养成与货币对账
- [x] 翻车留证、日志与战斗帧复盘、5 个 Agent Skills 接入包与自动清缓存
- [ ] 自动巡检未知技能/专精/模组并写回档案
- [ ] 自动认 UID 和多账号切换
- [ ] 轻量本地图形界面（GUI）
- [ ] 危机合约

## 致谢与许可

文档以简体中文为主，英文版见 [README.en.md](./docs/README.en.md)。

感谢原项目 [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent)，以及 [MAA](https://github.com/MaaAssistantArknights/MaaAssistantArknights)、[maa-cli](https://github.com/MaaAssistantArknights/maa-cli)、[MaaFramework](https://github.com/MaaXYZ/MaaFramework)、[PRTS Wiki](https://prts.wiki/)、[PRTS 作业站](https://prts.plus/) 与 [ArknightsGameData](https://github.com/Kengxxiao/ArknightsGameData) 的各位贡献者。战斗复盘、地图情报、Skills 与导航思路也参考了 [MaaPilot](https://github.com/mansicer/MaaPilot)、[arknights-auto-try](https://github.com/github19155/arknights-auto-try) 和 [MAA-PRTS](https://github.com/OriginiumLab/MAA-PRTS)。

代码采用 [GNU AGPL v3.0（AGPL-3.0-only）](./LICENSE)。第三方依赖、数据、作业和游戏素材的权利归各自权利人，见 [第三方说明](./THIRD_PARTY_NOTICES.md)。
