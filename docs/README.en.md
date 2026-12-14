<div align="center">

<img src="../assets/logo.png" alt="Maa-Agent Logo" width="256" />

# Maa-Agent

A local Windows toolkit that lets your AI agent clear stages, host roguelike runs, collect dailies, farm materials, and train operators in Arknights.

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows-0078D4)
[![Windows CI](https://github.com/Xenes-cyber/Maa-Agent/actions/workflows/tests.yml/badge.svg)](https://github.com/Xenes-cyber/Maa-Agent/actions/workflows/tests.yml)
![Status](https://img.shields.io/badge/Status-Alpha-orange)
[![License](https://img.shields.io/badge/License-AGPL--3.0-blue)](../LICENSE)

[简体中文](../README.md) | **English**

[Getting Started](#getting-started) · [Main Features](#main-features) · [Source Map](#source-map) · [Docs](#docs) · [Agent Guide](../AGENTS.md)

</div>

## What It Is

Having a local AI agent like Codex or Claude Code click through Arknights screenshots by hand is slow and misses clicks constantly.

Maa-Agent wraps official MAA Core, MaaFramework, and `maa-cli` into tools and bundled skills your AI can call directly. The AI reads your roster, picks or edits strategies, and watches progress, while the tool drives the emulator in the background over ADB and official Core without touching your mouse or keyboard. Screen checks stay read-only even while long jobs run, and you can check or stop tasks anytime.

> Maintained as a fork of [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent) under [AGPL-3.0-only](../LICENSE).
>
> Still in **Alpha** and only live-tested on **Windows + MuMu Emulator (CN)**. Recognition and native task behavior depend on your local MAA Core, game resources, and screens.

## Getting Started

No terminal experience needed—you don't have to type any commands.

### 1. What you need ready

1. **A Windows PC with an emulator and Arknights logged in** (sitting on the homepage).
2. **A local AI client** like Codex or Claude Code (uses your existing client model; no extra API key needed here).

### 2. Send this prompt to your AI

Copy and paste the block below into your AI client. It will download the repo, set up the environment and emulator connection, install the bundled skills, test screen reading, and sync your account:

```text
Please install https://github.com/Xenes-cyber/Maa-Agent on this Windows PC so I can use it right away.
Read the guides in the repository, set up everything needed (runtime environment, emulator connection, dependencies, and bundled skills), test that you can read the game screen, and sync my Arknights account currently logged in on the homepage.
If anything is missing or needs me to download a file, open the emulator, or approve a permission, tell me in plain language. Wait for my instructions once everything works.
```

### 3. Just talk to your AI once it's set up

- **Find a strategy & clear a stage**: *"Clear stage xx-xx for me."*
- **Push an event**: *"Clear the normal stages of this event in order, including story and tutorial stages, and stop if any stage fails."*
- **Collect dailies**: *"Run my daily harvest (recruit, base, credit store, awards) without farming stages."*
- **Farm materials**: *"Auto-deploy PR-D-1 four times with no sanity potions or Originite Prime."*
- **Host roguelike in the background**: *"Continue my current JieGarden roguelike run in the background and stop after this exploration finishes."*
- **Train operators**: *"Level Shamare to 60, promote her to Elite 1, raise her skill to 7, and update my local account file."*

When the repo updates later, just ask your AI to *"update my local Maa-Agent and bundled skills while keeping my local data and config"*.

## Main Features

- **Strategy search, editing, and stage chains**: search PRTS strategies by stage, keywords, and your roster, inspect map/enemy intel before editing, and leave original files untouched. Runs practice to 3 stars before the real clear (with optional squad 4 reuse), pushes mixed battle/tutorial/story chains with resume-from-stage support, and navigates archived events.
- **Background roguelike hosting & cross-day recovery**: host long roguelike runs through Windows Task Scheduler so they keep going after closing the terminal or opening a new chat, with real-progress stall protection, "stop after current run" at settlement, and recovery for daily reset sync or announcement popups without abandoning the run.
- **One-step dailies & auto-deploy farming**: collect recruit, base (leaving the training room untouched), credit store, and awards in one go; farm auto-deploy chip/material stages via official MaaCore with run counts or drop targets and zero sanity potions or Originite Prime.
- **Account sync, UI inspection, currency guard, and training**: sync your roster and depot while keeping manually recorded skills/masteries/modules and refreshing new operator metadata; run batch or interactive UI inspections when checking details; level operators directly to a target level (or max), batch-run native promotions/skills/masteries, and guard against unexpected Originite Prime or Orundum drops.
- **Failure evidence & conflict safety**: errors capture the current screen and MAA screenshots automatically, with read-only log analysis and battle frame review that never touch the emulator. Any new session can discover or archive saved runs; local checkouts share one device lock, warn if desktop MAA holds the emulator, and trim old screenshots/logs automatically without touching saved data.

<details>
<summary>For terminal users / AI agents: manual setup & reference</summary>

With Python 3.11+, ADB, [maa-cli](https://github.com/MaaAssistantArknights/maa-cli), and MAA Core resources (plus a working `default` profile) ready on Windows:

```powershell
git clone https://github.com/Xenes-cyber/Maa-Agent.git
cd Maa-Agent
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .
.venv\Scripts\python.exe -m maa_agent doctor
.venv\Scripts\python.exe -m maa_agent observe --full
.venv\Scripts\python.exe -m maa_agent sync-account --account current

# Install the 5 bundled Agent Skills (use "$HOME/.claude/skills" for Claude Code; add --update to upgrade)
.venv\Scripts\python.exe scripts\install_skills.py --target "$HOME/.agents/skills"
```

- Run `python -m maa_agent --help` for the full CLI list, or see [AGENTS.md](../AGENTS.md) and the docs below.
- Copy [config/agent.example.toml](../config/agent.example.toml) to `config/agent.toml` to adjust paths, cache budgets, or watchdog settings (ignored by Git).
- Code, local data (`data/`), and temporary cache (`.runtime/`) stay separate; screenshots default to 1 GiB and logs to 256 MiB, trimmed oldest-first.
- Offline checks: `python -m unittest discover -s tests -v` and `python scripts/check_sdk.py`.

</details>

## Source Map

| Area | Start here |
| --- | --- |
| Entry points and command arguments | [app](../app/) · [command_groups](../command_groups/) |
| Battles, operator training and managed runs | [battle](../battle/) · [accounts](../accounts/) · [managed](../managed/) |
| Screen recognition, input and task execution | [device](../device/) · [execution](../execution/) |
| Logs, evidence and environment checks | [artifacts](../artifacts/) · [operations](../operations/) |
| Offline tests and tools | [tests](../tests/) · [scripts](../scripts/) |

## Docs

- [AGENTS.md](../AGENTS.md) — Agent operating guide
- [Architecture](./architecture.md) and [glossary](./GLOSSARY.md) — Source layout, [Python import migration](./architecture.md#python-导入迁移) and task outcomes (Chinese)
- [Examples](./examples/) — [Emulator connection](./examples/profile.json), [operator training](./examples/raising-plan.json) and [roguelike runs](./examples/roguelike-jiegarden.json)
- [docs/agent-integration.md](./agent-integration.md) — Skills install/upgrade, exit codes, and permission templates
- [docs/field-workflows.md](./field-workflows.md) — Background roguelike hosting, exact leveling, and currency guard
- [docs/long-run-and-ui.md](./long-run-and-ui.md) — Task discovery/archiving, dailies, stall watchdog, cross-day recovery, dynamic UI, and Boss overrides
- [docs/workflows.md](./workflows.md) — Strategy editing, progression chains, and cache cleanup
- [docs/battle-analysis.md](./battle-analysis.md) — Failure evidence, log review, battle frames, map intel, and old-event navigation
- [docs/farming-and-inspection.md](./farming-and-inspection.md) — Auto-deploy farming, batch inspection, and detail recording
- [docs/training.md](./training.md) — Operator training plans and screen steps
- [docs/configuration.md](./configuration.md) — Config files, env vars, and resource paths
- [docs/onboarding.md](./onboarding.md) — Account sync and legacy scan import
- [docs/local-update.md](./local-update.md) — Updating existing local checkouts
- [docs/lessons.md](./lessons.md) — Field notes on screen recognition
- [docs/battle-exit.md](./battle-exit.md) — Combat exit flow
- [docs/copilot-actions.md](./copilot-actions.md) — Strategy and screen action schema

## Credits & License

Simplified Chinese ([README.md](../README.md)) is the primary documentation.

Thanks to [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent), [MAA](https://github.com/MaaAssistantArknights/MaaAssistantArknights), [maa-cli](https://github.com/MaaAssistantArknights/maa-cli), [MaaFramework](https://github.com/MaaXYZ/MaaFramework), [PRTS Wiki](https://prts.wiki/), [PRTS Plus](https://prts.plus/), and [ArknightsGameData](https://github.com/Kengxxiao/ArknightsGameData) contributors. Battle review, intel, skills, and navigation designs also draw inspiration from [MaaPilot](https://github.com/mansicer/MaaPilot), [arknights-auto-try](https://github.com/github19155/arknights-auto-try), and [MAA-PRTS](https://github.com/OriginiumLab/MAA-PRTS). Licensed under [AGPL-3.0-only](../LICENSE); see [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).
