<div align="center">

<img src="./docs/assets/logo.png" alt="Maa-Agent Logo" width="160" />

# Maa-Agent

在 Windows 上，直接跟 AI 说你想在《明日方舟》里做什么。

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows-0078D4)
[![Windows CI](https://github.com/Xenes-cyber/Maa-Agent/actions/workflows/tests.yml/badge.svg)](https://github.com/Xenes-cyber/Maa-Agent/actions/workflows/tests.yml)
![状态](https://img.shields.io/badge/Status-Alpha-orange)
[![License](https://img.shields.io/badge/License-AGPL--3.0-blue)](./LICENSE)

**简体中文** | [English](./docs/README.en.md)

[怎么用](#怎么用) · [主要功能](#主要功能) · [源码导航](#源码导航) · [更多文档](#更多文档) · [Agent 指南](./AGENTS.md) · [v0.5.3 变更记录](./docs/CHANGELOG.md)

</div>

## 这是什么

> 帮我通关最新活动。

装好 Maa-Agent 后，你就可以把这句话发给包括但不限于 Codex 、 Claude Code或者DeepSeek Harness。AI 负责理解你的要求、选择打法、查看进度。Maa-Agent 在后台通过Maa操作模拟器，不占用你的鼠标键盘。

游戏操作由 MAA Core、MaaFramework 和 maa-cli 配合完成。任务运行时，你可以随时让 AI 查看当前画面、查询进度或停止操作。

> 项目仍在 **Alpha** 阶段，目前只在 **Windows + MuMu 模拟器 + 国服** 上做过实机测试。识别效果会受本机 MAA Core、游戏资源版本和当前画面影响。

## 怎么用

### 1. 准备两样东西

- **一台 Windows 电脑**。打开模拟器，登录你要用的《明日方舟》账号，停在游戏首页。
- **能在这台电脑上运行命令的 AI 助手**，例如 Codex 或 Claude Code。Maa-Agent 使用助手已有的模型(需要模型有识图能力)，无需另外填写 API 密钥。

### 2. 把下面这段话直接发给 AI

第一次用，复制整段发到 AI 助手的聊天框里。

```text
请在我的 Windows 电脑上安装 Maa-Agent。
项目地址是 https://github.com/Xenes-cyber/Maa-Agent

请按仓库说明安装依赖和配套技能，用 setup --detect 检查本机环境。
已有配置请保留。首次安装时确认目标模拟器后再用 setup --write 创建配置。
先检查能否识别游戏首页，再同步当前账号的干员和仓库。
如果需要我下载文件、打开程序或确认权限，请告诉我具体怎么做。
完成后告诉我识别和同步的结果，等我下一步指令。
```

同步时，工具会打开干员列表和仓库，扫描完成后回到首页。如果 AI 读不到画面，可以先问它「请检查模拟器连接，告诉我现在连的是哪台设备」。确认连对了再继续。

### 3. 配好之后，直接聊天提需求

先试一句「只看一下现在游戏停在哪个页面，别点任何按钮」。确认画面正确后，告诉 AI **要做什么、能用哪些资源、什么时候停**。

## 主要功能

| 想做的事 | 可以直接发给 AI 的话 |
| --- | --- |
| 找适合我的作业 | 帮我看看 4-3 能用什么作业。原干员能用就保留，缺人或练度不够再考虑换。先给我看方案，别开打。 |
| 补练度档案 | 看看这份作业还缺哪些技能、专精和模组记录，先列名单给我。 |
| 推新关 | 帮我通关 4-3，先演习，拿到三星再实战。 |
| 连推活动 | 推这次活动的普通关，剧情和教学关也过掉。 |
| 收日常 | 帮我收下菜，领下奖励。 |
| 刷材料 | 刷 PR-D-1。 |
| 挂肉鸽 | 帮我通关XX肉鸽。 |
| [刷肉鸽投资](./docs/long-run-and-ui.md#傀影分批与零进账保护) | 先确认傀影主题没有进行中的探索，再用投资模式开最多三局，累计投入 20 源石锭或存满就停。 |
| 练干员 | 把巫恋练到精一 60 级、技能 7 级，练完更新档案。 |

**准备消耗材料时**，让 AI 先列出账号、目标和预计消耗。养成、单独升级和高风险自定义公招都要等你确认后才能提交。清单五分钟内有效，换账号或改计划要[重新预览](./docs/training.md#执行前确认消耗)。普通日常照常运行。

**想自己接手时**，可以说「停止操作」。等 AI 确认已经停止再操作。停止自动操作后，游戏里的战斗可能还在继续。[放弃当前战斗](./docs/battle-exit.md) 需要单独说明，可能消耗理智。

**以后要更新时**，可以说「帮我更新 Maa-Agent 项目」。已有本地修改时，先看[更新说明](./docs/local-update.md)。

<details>
<summary>展开查看推图、刷材料、后台托管和养成的具体用法与限制</summary>

- **按你的干员找作业**。玩家分享的自动作战方案通常叫“作业”。[按账号匹配](./docs/workflows.md#按账号匹配作业)会先保留原人，每组只选一人。比如作业缺一名单体医疗，AI 会从你已有的同分支干员里找人，说明费用、范围、技能和数值差异，另存副本。默认不会开打。
- **先试打法**。可以请 AI 只演习一局，或者失败后换一套再试。匹配命令最多试三局，三星就停。还可以手动[换人、指定技能或只改某一步](./docs/workflows.md#换人和微调动作)。要正式通关，请明确告诉 AI。
- **连续推图**。开打前先[检查整份清单](./docs/workflows.md#连续推进复用识别实例)，找出缺少的地图和作业。可以按需[核对干员专精和模组等级](./docs/farming-and-inspection.md#按作业要求补查干员)。途中能查到第几关、在演习还是实战，修好作业后可从失败的关卡继续。
- **刷材料和收日常**。已解锁代理指挥的关卡可以按次数或掉落目标刷取芯片和材料，不使用理智药和源石。日常任务可一次处理公招、基建、信用商店和领奖，保留训练室安排。
- **后台托管肉鸽**。通过 Windows 计划任务托管时，保持 Windows 登录，关闭终端或换个聊天窗口也能继续。长时间没有进展时会暂停，尽量保住当前对局。遇到跨日同步或公告弹窗时可尝试恢复。
- **同步账号和养成**。扫描干员与仓库时保留已确认的技能、专精和模组记录。先[离线算出还缺哪些材料](./docs/training.md#先在本地算材料)，再决定刷什么。可更新新干员资料，逐个或批量检查详情，指定目标等级或满级，也能批量晋升、升级技能和专精。开启源石与合成玉对账后，发现异常减少会暂停操作。
- **查进度和排错**。新开聊天也可以查找任务号、查看历史或归档。反馈问题时可[导出脱敏摘要](./docs/battle-analysis.md#导出可分享的诊断摘要)。出错时工具会尝试保存现场截图和 MAA 截图，提前打开[战斗截图](./docs/battle-analysis.md#低频战斗帧复盘)，还能回看防御点下降前后的画面和最近的作业动作。多个安装目录共用设备锁，桌面版 MAA 正在控制模拟器时会提示占用进程。

</details>

<details>
<summary>手动安装与检查（熟悉 PowerShell 的用户可展开）</summary>

先在 Windows 上准备 Git、Python 3.11 或更高版本、ADB、[maa-cli](https://github.com/MaaAssistantArknights/maa-cli) 和 MAA Core 资源。桌面版 MAA 能提供 Core 和资源。缺少 maa-cli 时，装好本项目后可运行 `.venv\Scripts\python.exe -m maa_agent setup --install-cli`，自动校验并安装 Windows x64 版。

打开 PowerShell，下载项目并检查环境。

```powershell
git clone https://github.com/Xenes-cyber/Maa-Agent.git
cd Maa-Agent
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .
.venv\Scripts\python.exe -m maa_agent setup --detect
```

`setup --detect` 只列出候选项。已有可用配置就跳过写入。首次安装时，核对 `selected` 里的模拟器地址和工具路径。若 `can_write` 为 `true`，运行 `.venv\Scripts\python.exe -m maa_agent setup --write`。有多个模拟器或缺少路径时，按[配置说明](./docs/configuration.md#first-run)指定目标。B 服用户可在写入时加 `--client-type Bilibili`。

默认每位 Windows 用户一次只控制一台设备。多开用户可以了解[按设备和账号核验的隔离模式](./docs/configuration.md#verified-parallel-control)，当前仅做过离线测试。

已有本地配置要换端口时，可用 `setup --reconfigure --address 127.0.0.1:16416`。[重配前会备份两份配置](./docs/configuration.md#change-a-local-profile)，请先停止任务并换成自己的地址。

想复用桌面版 MAA 时，用 `--maa-dir "D:\MAA"` 指定安装目录。工具会在本地创建目录联接，让识别和战斗共用一套资源。已有独立的 maa-cli 资源时可加 `--no-maa-dir`。有多套模拟器时用 `--adb` 指定程序，用 `--address` 指定实例。探测和写入时请传入相同的选项。

配置好后检查连接和画面。

```powershell
.venv\Scripts\python.exe -m maa_agent doctor
.venv\Scripts\python.exe -m maa_agent observe --full
```

确认画面是游戏首页，并核对自己登录的账号后，再同步干员和仓库。`current` 是本地档案名。使用多个账号时，请为每个账号指定不同的名字。

```powershell
.venv\Scripts\python.exe -m maa_agent sync-account --account current
```

下面的命令为 Codex 安装 5 个配套技能。使用 Claude Code 时，把 `codex` 换成 `claude`。通过 Wheel、pipx 或 uv tool 安装的用户可直接运行 `maa-agent install-skills --client codex`。更新已有技能时加上 `--update`。

```powershell
.venv\Scripts\python.exe -m maa_agent install-skills --client codex
```

- 运行 `.venv\Scripts\python.exe -m maa_agent --version` 查看当前版本。无需启动模拟器。
- 查看所有命令可运行 `.venv\Scripts\python.exe -m maa_agent --help`。
- 要调整路径、缓存额度或长时间无进展时的处理方式，在项目根目录创建 `config/`，把[配置示例](./docs/examples/agent.example.toml)另存为 `config/agent.toml`。已有配置可直接修改，Git 会忽略这份本机配置。
- 账号和任务记录默认保存在 `data/`，临时缓存放在 `.runtime/`。截图和日志默认分别保留 1 GiB 和 256 MiB。超出额度时从最旧的文件开始清理，保留账号、作业和任务记录。
- 离线检查可运行 `.venv\Scripts\python.exe -m unittest discover -s tests -v` 和 `.venv\Scripts\python.exe scripts/check_sdk.py`。

</details>

## 源码导航

| 源码目录 | 直接打开 |
| --- | --- |
| [app/](./app/) | [程序入口](./app/cli.py) · [命令参数](./app/command_groups/) · [配置读取](./app/config.py) |
| [game/](./game/) | [账号与养成](./game/accounts/) · [战斗与推图](./game/battle/) · [后台托管](./game/managed/) |
| [engine/](./engine/) | [识图与设备输入](./engine/device/) · [执行任务](./engine/execution/) · [日志与截图](./engine/artifacts/) · [环境检查](./engine/operations/) |

其他常用入口有[工具脚本](./scripts/)、[配套技能](./skills/)、[任务模板](./tasks/)和[离线测试](./tests/)。

## 更多文档

| 我想了解 | 对应说明 |
| --- | --- |
| 第一次安装或更新 | [连接模拟器](./docs/configuration.md) · [同步账号](./docs/onboarding.md) · [安装或更新技能](./docs/agent-integration.md) · [保留本地数据更新](./docs/local-update.md) |
| 找一份能直接改的模板 | [示例目录](./docs/examples/) · [本机设置](./docs/examples/agent.example.toml) · [连接配置](./docs/examples/profile.json) · [养成计划](./docs/examples/raising-plan.json) · [肉鸽托管](./docs/examples/roguelike-jiegarden.json) |
| 推图、刷材料和练干员 | [找作业和连续推图](./docs/workflows.md) · [代理刷本和干员检查](./docs/farming-and-inspection.md) · [养成计划](./docs/training.md) |
| 挂肉鸽或接手任务 | [托管和结算后停止](./docs/field-workflows.md) · [查找任务和跨日恢复](./docs/long-run-and-ui.md) · [退出战斗](./docs/battle-exit.md) |
| 排查模拟器连接或黑屏 | [兼容性与画面排查](./docs/compatibility.md) |
| 排查失败原因 | [看日志和战斗截图](./docs/battle-analysis.md) · [画面识别经验](./docs/lessons.md) |
| 让 AI 连续查看画面 | [可选的只读 MCP](./docs/agent-integration.md#可选的只读-mcp) 支持[局部截图、缩放和去重](./docs/agent-integration.md#只看关心的区域)，也能查看任务状态。 |
| 参与开发或反馈问题 | [贡献指南](./.github/CONTRIBUTING.md) · [安全说明](./.github/SECURITY.md) · [PR 模板](./.github/pull_request_template.md) |
| 修改代码或接入 AI | [CLI 返回值和旧脚本迁移](./docs/cli-contract.md) · [`maa-agent schema`](./docs/cli-contract.md#机器可读契约) · [操作规范](./AGENTS.md) · [维护指南](./docs/architecture.md) · [导入路径变更](./docs/architecture.md#python-导入迁移) · [术语表](./docs/GLOSSARY.md) · [作业动作格式](./docs/copilot-actions.md) |

## 目前进度

- [x] [自动检查并补录未知的技能、专精和模组](./docs/farming-and-inspection.md#批量查缺补漏)
- [x] [按账号匹配作业、评估干员替换和生成演习副本](./docs/workflows.md#按账号匹配作业)
- [x] [第一阶段：只读识别首页 UID，核对已绑定的账号档案](./docs/farming-and-inspection.md#核对首页账号)
- [ ] 多账号自动切换
- [ ] 轻量本地图形界面
- [ ] 危机合约

## 致谢与许可

本项目基于 [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent) 修改维护，代码沿用 [GNU AGPL v3.0（AGPL-3.0-only）](./LICENSE)。

感谢 [MAA](https://github.com/MaaAssistantArknights/MaaAssistantArknights)、[maa-cli](https://github.com/MaaAssistantArknights/maa-cli)、[MaaFramework](https://github.com/MaaXYZ/MaaFramework)、[PRTS Wiki](https://prts.wiki/)、[PRTS 作业站](https://prts.plus/) 和 [ArknightsGameData](https://github.com/Kengxxiao/ArknightsGameData) 的贡献者。战斗复盘、地图情报、技能和导航设计也参考了 [MaaPilot](https://github.com/mansicer/MaaPilot)、[arknights-auto-try](https://github.com/github19155/arknights-auto-try) 和 [MAA-PRTS](https://github.com/OriginiumLab/MAA-PRTS)。

第三方依赖、数据、作业和游戏素材的权利归各自权利人，详见[第三方说明](./THIRD_PARTY_NOTICES.md)。
