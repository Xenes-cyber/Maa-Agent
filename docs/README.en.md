<div align="center">

<img src="./assets/logo.png" alt="Maa-Agent Logo" width="160" />

# Maa-Agent

Tell your AI assistant what to do in Arknights on your Windows PC.

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows-0078D4)
[![Windows CI](https://github.com/Xenes-cyber/Maa-Agent/actions/workflows/tests.yml/badge.svg)](https://github.com/Xenes-cyber/Maa-Agent/actions/workflows/tests.yml)
![Status](https://img.shields.io/badge/Status-Alpha-orange)
[![License](https://img.shields.io/badge/License-AGPL--3.0-blue)](../LICENSE)

[简体中文](../README.md) | **English**

[Getting Started](#getting-started) · [Main Features](#main-features) · [Source Map](#source-map) · [Docs](#docs) · [Agent Guide](../AGENTS.md) · [v0.5.3 changes](./CHANGELOG.md)

</div>

## What It Is

> Run PR-D-1 four times with Auto Deploy. Don't use Sanity potions or Originite Prime. Tell me how many runs finished.

Once you've set up Maa-Agent, you can send that request to Codex or Claude Code. Your AI assistant chooses a strategy and checks progress. Maa-Agent controls the emulator in the background, so you can keep using your mouse and keyboard.

Maa-Agent uses MAA Core, MaaFramework and maa-cli. While a task is running, you can ask the assistant to check the screen, report progress or stop.

> **Alpha.** Live testing so far covers the Chinese game client on Windows with MuMu Emulator. Screen recognition and task results depend on your MAA Core version, game resources and current screen.

## Getting Started

### 1. What you need ready

- **A Windows PC with an Android emulator.** Open Arknights, sign in to the account you want to use and leave the game on the home screen.
- **An AI assistant that can run commands on this PC**, such as Codex or Claude Code. Maa-Agent uses your assistant's existing model. It needs no separate API key.

### 2. Send this prompt to your AI

Copy the entire block into your assistant's chat.

```text
Please install Maa-Agent on this Windows PC.
The repository is https://github.com/Xenes-cyber/Maa-Agent

Install the dependencies and bundled skills, then run setup --detect.
Keep my existing settings. On first use, check the emulator and use setup --write.
First check that you can read the Arknights home screen.
Then sync the current account's operators and depot.
If I need to download a file, open a program or approve a request,
tell me exactly what to do. Report the results and wait for my next instruction.
```

The sync opens your operator list and depot, scans them and returns to the home screen. If the assistant can't read the screen, ask it to check which emulator it's connected to. Confirm it's the right one before continuing.

### 3. Just talk to your AI once it's set up

Try asking, “What screen is the game on? Just look, don't tap anything.” When the answer matches your screen, specify **the goal, the resources the assistant can spend and when to stop**.

## Main Features

| Goal | What you can say |
| --- | --- |
| Clear a stage | Use my operators for 4-3. Practice first. Start the real run only after a three-star practice clear. Stop if practice fails. |
| Play an event | Clear the normal stages in order, including story and tutorial stages. Stop at the first failure and tell me why. |
| Collect dailies | Handle recruitment, the base, the credit store and rewards. Skip farming and leave the Training Room alone. |
| Farm materials | Run PR-D-1 with Auto Deploy up to four times. Stop if I run out of Sanity. |
| Continue a roguelike run | Resume my current JieGarden exploration in the background. Stop at settlement before starting another one. |
| [Invest Originium Ingots](./long-run-and-ui.md#傀影分批与零进账保护) | Check that no Phantom run is in progress. Start up to three investment runs and stop after depositing 20 Ingots or filling the balance. |
| Train an operator | Raise Shamare to Elite 1, level 60 and skill level 7. Check materials first, tell me what's missing and update my records when done. |

**Before spending materials**, have the agent run `--dry-run` and show you the account, targets and estimated costs. Training, leveling and high-risk custom recruitment require your approval. Only then may the agent repeat the command with `--confirm TOKEN`. The token is valid once for five minutes. Preview again if you change plans or accounts. [Ordinary daily tasks keep their existing behavior.](./cli-contract.md#消耗预览与旧脚本迁移)

**To take over**, say “Stop automation and leave the battle open for me.” Wait for confirmation before taking control. The battle may still be in progress. [Abandoning the battle](./battle-exit.md) is a separate request and may cost Sanity.

**To update**, ask “Update Maa-Agent and its skills. Keep my local account data, configuration and strategies.” See [the update guide](./local-update.md) if you have local changes.

<details>
<summary>How stages, farming, background runs and training work</summary>

- **Find strategies for your roster.** Run `maa-agent copilot match 4-3 --account current` to search PRTS or add `--file plan.json` to work offline. The matcher keeps the original operators whenever possible. If a slot is missing or undertrained, it compares owned operators in the same branch and saves separate copies. Review the proposed changes and risks in `report_file`.
- **Fill in missing records.** Preview `maa-agent inspect-missing --plan plan.json --dry-run`. After confirming the account and obtaining permission to navigate, remove `--dry-run` to inspect operators. Only readings confirmed in two frames are saved. Use `--limit 5` to work in batches and `--resume RUN_ID` to continue.
- **Practice only.** With explicit permission, open the intended stage and add `--practice` to the match command. The default is one attempt. With `--attempts 2` a verified defeat or two-star result permits one different candidate. The hard limit is three practices. This path never starts a real run or deploys reserves.
- **Stage chains.** [Check the list](./workflows.md#连续推进复用识别实例) for missing maps and strategies before starting. [Inspect mastery and module levels](./farming-and-inspection.md#按作业要求补查干员) as needed. Follow practice and real runs by stage, then resume at the failed stage after fixing the strategy.
- **Farming and dailies.** On stages with Auto Deploy unlocked, set a run count or drop target for chips and materials. Farming uses no Sanity potions or Originite Prime. Dailies cover recruitment, base management, the credit store and rewards while leaving the Training Room alone.
- **Background roguelike runs.** Windows Task Scheduler can keep a run going after you close the terminal or switch chats, as long as you stay signed in to Windows. The controller pauses when progress stalls to preserve the exploration. It can try to recover after a daily reset or announcement. Use `daemon status RUN_ID --wait-exit 240` to wait up to four minutes for the worker to exit. Phantom investment runs use batches of up to ten explorations and share the original investment limit.
- **Account records.** Sync operators and depot items while retaining confirmed skills, masteries and modules. [Plan training offline](./training.md#先在本地算材料) to see how far your stock goes and which materials you still need. Refresh operator data, inspect details individually or in batches, set a target level or maximum level, and batch promotions, skills and masteries. An optional check pauses automation if Originite Prime or Orundum drops unexpectedly.
- **Troubleshooting.** Find task IDs in a new chat, review past runs or [export a sanitized summary](./battle-analysis.md#导出可分享的诊断摘要) for a bug report. On failure, the tool tries to save the current screen and MAA screenshots. Enable [frame capture](./battle-analysis.md#低频战斗帧复盘) to review screenshots around a life loss alongside nearby strategy callbacks. Local copies share a device lock and report when desktop MAA holds the emulator.

</details>

<details>
<summary>Manual setup and checks in PowerShell</summary>

For machine-readable JSON contracts, run `maa-agent schema` to list names and `maa-agent schema poll` to get a self-contained Draft 2020-12 schema. [Contract reference](./cli-contract.md#机器可读契约).

For a local [read-only MCP connection](./agent-integration.md#可选的只读-mcp), install the `mcp` extra and configure your client to run `maa-agent mcp` over stdio. Tools include `observe`, `verify`, `poll` and `why`. Request `image: true` only if the client is allowed to receive screenshots.

On Windows, prepare Git, Python 3.11 or later, ADB, [maa-cli](https://github.com/MaaAssistantArknights/maa-cli) and MAA Core resources. You can reuse desktop MAA resources. If you need maa-cli, run `.venv\Scripts\python.exe -m maa_agent setup --install-cli` after installing this project to verify and install the Windows x64 binary.

Download the project and check the connection.

```powershell
git clone https://github.com/Xenes-cyber/Maa-Agent.git
cd Maa-Agent
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .
.venv\Scripts\python.exe -m maa_agent setup --detect
```

Keep an existing working profile. For a new installation, check the emulator address and tool paths in `selected`. If `can_write` is `true`, run `.venv\Scripts\python.exe -m maa_agent setup --write`. For multiple instances or missing paths, [select the tools explicitly](./configuration.md#first-run). Add `--client-type Bilibili` for the Bilibili client.

To [change a local profile](./configuration.md#change-a-local-profile), stop running tasks and run `setup --reconfigure --address SERIAL`. Setup backs up both files first.

Use `--maa-dir DIR` to [share desktop Core and resources](./configuration.md#share-desktop-resources), or `--no-maa-dir` to use an existing maa-cli installation. Select the emulator with `--adb PATH` and `--address SERIAL`. Repeat these choices when writing.

Check the connection and screen.

```powershell
.venv\Scripts\python.exe -m maa_agent doctor
.venv\Scripts\python.exe -m maa_agent observe --full
```

Check that the game is on the home screen and you're signed in to the intended account. Then sync the roster and depot. `current` names a local record. Use different names for different accounts.

```powershell
.venv\Scripts\python.exe -m maa_agent sync-account --account current
```

This command installs the five bundled skills for Codex. For Claude Code, use `--client claude`. Wheel, pipx and uv tool users can run `maa-agent install-skills --client codex` directly. Add `--update` to refresh existing skills.

```powershell
.venv\Scripts\python.exe -m maa_agent install-skills --client codex
```

- For the command list, run `.venv\Scripts\python.exe -m maa_agent --help`.
- To change paths, storage limits or stall detection, create `config/` at the repository root and save the [configuration example](./examples/agent.example.toml) as `config/agent.toml`. Edit an existing file in place. Git ignores this local file.
- Account and task records live in `data/` and temporary files in `.runtime/` by default. Screenshots have a 1 GiB budget and logs 256 MiB. The oldest files go first, preserving account records, strategies and task history.
- Run `.venv\Scripts\python.exe -m unittest discover -s tests -v` and `.venv\Scripts\python.exe scripts/check_sdk.py` for offline checks.

</details>

## Source Map

| Source directory | Jump to |
| --- | --- |
| [app/](../app/) | [Entry point](../app/cli.py) · [Commands](../app/command_groups/) · [Settings](../app/config.py) |
| [game/](../game/) | [Accounts and training](../game/accounts/) · [Battles and stages](../game/battle/) · [Managed runs](../game/managed/) |
| [engine/](../engine/) | [Recognition and device input](../engine/device/) · [Task execution](../engine/execution/) · [Logs and screenshots](../engine/artifacts/) · [Environment checks](../engine/operations/) |

You can also browse [scripts](../scripts/), [skills](../skills/), [task templates](../tasks/) and [offline tests](../tests/).

## Docs

[Changelog and first version anchor](./CHANGELOG.md) · [Verified parallel control](./configuration.md#verified-parallel-control)

The [Chinese README](../README.md) is the primary guide. Most detailed guides are in Chinese.

| I want to… | Read |
| --- | --- |
| Install or update | [Emulator connection](./configuration.md) · [Account sync](./onboarding.md) · [Skills and permissions](./agent-integration.md) · [Local updates](./local-update.md) |
| Start from a template | [All examples](./examples/) · [Local settings](./examples/agent.example.toml) · [Connection profile](./examples/profile.json) · [Training plan](./examples/raising-plan.json) · [Roguelike run](./examples/roguelike-jiegarden.json) |
| Clear stages or train operators | [Strategies and stage chains](./workflows.md) · [Farming and inspection](./farming-and-inspection.md) · [Training](./training.md) |
| Manage a running task | [Hosting and stopping at settlement](./field-workflows.md) · [Task history and recovery](./long-run-and-ui.md) · [Exiting a battle](./battle-exit.md) |
| Diagnose black screens | [Emulator compatibility and display checks](./compatibility.md) |
| Reduce screenshot size | [Read-only MCP crop, resize and deduplication](./agent-integration.md#只看关心的区域) |
| Contribute or report a problem | [Contributing](../.github/CONTRIBUTING.md) · [Security](../.github/SECURITY.md) · [PR template](../.github/pull_request_template.md) |
| Understand a failure | [Logs and battle frames](./battle-analysis.md) · [Screen recognition](./lessons.md) |
| Develop or integrate | [CLI results and migration](./cli-contract.md) · [Agent guide](../AGENTS.md) · [Architecture](./architecture.md) · [Python imports](./architecture.md#python-导入迁移) · [Glossary](./GLOSSARY.md) · [Action format](./copilot-actions.md) |

## Progress

- [x] [Inspect missing skills, masteries and modules](./farming-and-inspection.md#批量查缺补漏)
- [x] [Match and adapt strategies for the current roster](./workflows.md#按账号匹配作业)
- [x] [Phase 1: Read the home screen UID and verify it against a bound account](./onboarding.md)
- [ ] Switch accounts automatically
- [ ] A lightweight desktop interface
- [ ] Contingency Contract

## Credits & License

Maa-Agent is maintained as a fork of [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent) under [AGPL-3.0-only](../LICENSE).

Thanks to the contributors to [MAA](https://github.com/MaaAssistantArknights/MaaAssistantArknights), [maa-cli](https://github.com/MaaAssistantArknights/maa-cli), [MaaFramework](https://github.com/MaaXYZ/MaaFramework), [PRTS Wiki](https://prts.wiki/), [PRTS Plus](https://prts.plus/) and [ArknightsGameData](https://github.com/Kengxxiao/ArknightsGameData). Battle review, map intelligence, skills and navigation also draw on [MaaPilot](https://github.com/mansicer/MaaPilot), [arknights-auto-try](https://github.com/github19155/arknights-auto-try) and [MAA-PRTS](https://github.com/OriginiumLab/MAA-PRTS).

See [third-party notices](../THIRD_PARTY_NOTICES.md) for dependency, data, strategy and artwork credits.
