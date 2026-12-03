<div align="center">

<img src="./logo.png" alt="Maa-Agent Logo" width="256" />

# Maa-Agent

A local Arknights CLI toolkit for AI agents, built on maa-cli, MaaFramework, and the official MaaCore C API.

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows-0078D4)
[![Windows CI](https://github.com/Xenes-cyber/Maa-Agent/actions/workflows/tests.yml/badge.svg)](https://github.com/Xenes-cyber/Maa-Agent/actions/workflows/tests.yml)
![Status](https://img.shields.io/badge/Status-Alpha-orange)
[![License](https://img.shields.io/badge/License-AGPL--3.0-blue)](./LICENSE)

[简体中文](./README.md) | **English**

[Setup](#setup) · [Features](#what-it-does) · [Examples](#common-examples) · [Commands](#command-reference) · [Agent Guide](./AGENTS.md)

</div>

## About

When you ask a terminal-capable AI agent (like Codex or Claude Code) to help clear Arknights stages, farm materials, or train operators, clicking the screen by hand through screenshots is slow and easy to mess up.

Maa-Agent wraps common Arknights workflows into a JSON CLI:

- Your agent decides the plan: check your roster, pick community strategies, swap operators, tweak skill timing, and adjust if a run fails.
- The tool handles execution: validate strategy files, check the exact stage and map, drive the emulator, skip stories, and check real settlement screens for 3-star clears.
- Everything runs over ADB, MaaFramework, and MaaCore in the background, so your mouse, keyboard, and window focus stay untouched.

> This repo is a fork of [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent), keeping its [AGPL-3.0-only](./LICENSE) license and attribution.
>
> Still in **Alpha**. Live testing so far is on **Windows + MuMu (CN)** with maa-cli 0.7.5, MaaCore 6.20.1, and MaaFramework 5.14.3. Actual recognition and native task behavior depend on your installed Core, game resources, and screens.

## What It Does

### Search, Edit, and Clear Stages

- **Filter strategies by your roster**: search PRTS strategies by stage, event (`--activity`), internal map ID (`--stage-id`), and difficulty (`--difficulty`). Filter down to operators you own (including operator groups) while seeing where your levels, skills, masteries, or modules fall short.
- **Edit strategies freely**: download full JSONs, swap operators, change actions or difficulty, and use MAA v6 `MoveCamera` grid offsets plus `Click`/`Swipe` screen actions. Changes are saved with notes so you can see what was adjusted.
- **Practice before spending sanity**: `advance-stage` runs practice first until 3 stars are confirmed, then rechecks the stage, difficulty, and sanity before the real run. With `--reuse-practice-formation`, it checks squad 4 (including custom squad names) and skips rebuilding the team if everything matches, falling back to a fresh build whenever anything looks unsure.
- **Run full chapter or event chains**: `advance-chain` takes a JSON list that can mix regular battles, zero-cost direct-battle tutorials, and story-only entries. Between stages it waits out loading screens, clears reward popups, skips story dialogs, and defers pre-battle video download prompts so the run does not hang.

### Auto-Deploy Farming

- Use `fight` (alias `farm`) on auto-deploy stages via official MaaCore `Fight`, with max runs (`--times`), consecutive runs (`--series`), and drop targets (`--drops ITEM_ID=COUNT`, stopping as soon as any target hits).
- Sanity medicines (including expiring ones), Originite Prime, and drop uploads stay off. Executor status is reported separately from `progress.goal_status` and `completed_times`.

### Account Sync, Inspection, and Operator Training

- **Scan roster & depot**: `sync-account` uses your installed MaaCore to scan operators and depot items into local JSON files and a summary. Previously recorded skills, masteries, and modules are kept on later scans.
- **Batch screen inspection**: `ui batch` runs multiple `shot` / `clickword` / `click` / `swipe` steps in one `Vision` session with page/text checks, and `record-operator` writes verified skills, masteries, and modules back to your account files.
- **Single or batch training**:
  - Promotion, skills, and masteries use official MaaCore `OperProgress`. Pure-native batches share one foreground MaaCore session so it doesn't restart for every operator, saving each result before moving on and stopping right away on error or cancel.
  - Starting a mastery training room (`Completed` / `PrerequisiteTraining`) is recorded as pending rather than already finished; confirmed promotions reset the stored level to 1.
  - Levels and modules use screen steps that verify the exact operator name and target number before confirming, stopping early if the selected number doesn't match.
  - Your hand-written `raising-plan.md` is left alone; run snapshots go to `data/runs/<run_id>/plan.json` and `last-training-plan.json`.

### Day-to-Day Quality of Life

- **Resource defaults**: sanity potions, support units, and Originite Prime stay off by default; only normal sanity and training materials for the requested task are used.
- **Shared lock & clean cancellation**: local checkouts share one user-level device lock, and conflicts report the competing MAA / `maa-cli` process name, PID, and path. Strategy runs, farming, account sync, and training all have run IDs for `poll`, `cancel` (checked before clicks and transitions), and `exit-battle`.
- **Automatic cleanup**: screenshots cap at **1 GiB** and logs at **256 MiB** by default (oldest deleted first, active files left alone, managed logs split at 8 MiB), while account data, strategies, models, requests, and results stay intact.
- **Simple Windows config**: put custom paths and quotas in `config/agent.toml`, check new event maps or ADB path mismatches with `doctor --activity`, copy updated local MAA assets with `sync-resources`, and work smoothly with UTF-8 BOM JSON files, brief Windows file-lock retries, and directory junctions.

## Setup

### 1. Prerequisites

On Windows, install and set up:
- **Python 3.11+** (tested on 3.11 / 3.12 / 3.13)
- **Emulator + Arknights** (logged into your account)
- **ADB**, official **[maa-cli](https://github.com/MaaAssistantArknights/maa-cli)**, and **MAA Core resources**, with a working `default` JSON or TOML profile

### 2. Install & Check

```powershell
git clone https://github.com/Xenes-cyber/Maa-Agent.git
cd Maa-Agent
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .
.venv\Scripts\python.exe -m maa_agent doctor
.venv\Scripts\python.exe -m maa_agent observe --full
```

- Copy [config/agent.example.toml](./config/agent.example.toml) to `config/agent.toml` if you want custom paths or cleanup quotas (see [configuration](./docs/configuration.md)).
- Updating an existing local folder with custom edits? Check [local update guide](./docs/local-update.md). A Windows wrapper script is at [scripts/maa-agent.cmd](./scripts/maa-agent.cmd).

### 3. Sync Your Account

From the Arknights homepage:

```powershell
python -m maa_agent sync-account --account current
```

### 4. Let Your AI Agent Run It

Maa-Agent has no built-in LLM and needs no API keys. Point your agent to [AGENTS.md](./AGENTS.md) and ask it plainly, e.g.:

> "Check the current screen and my roster, find an `act56side` `DS-1` strategy using operators I own, swap operators if needed, practice to 3 stars first, then run the real stage with no sanity potions or Originite Prime."

## Agent Skills and Battle Review

Install the portable skill bundle into your client's existing skill directory:

```powershell
python scripts/install_skills.py --target "$HOME/.agents/skills"
```

Codex uses the user directory above; Claude Code can use `$HOME/.claude/skills`. Reload skill discovery and ask your agent to use `maa-agent`. Four focused skills cover routing, battle adaptation, account work, and diagnostics. See [integration](./docs/agent-integration.md).

Failure evidence, `why` log facts, optional low-frequency frames, local map/enemy/range intelligence, keyword-plus-stage search, system entity classification, and explicit training-gap bands support the practice feedback loop. Screenshot/OCR clients disable input services and can observe an active long-running task. Old activities support stopped-native-session navigation, and optional currency reconciliation runs at complete account-observation boundaries.

```powershell
python -m maa_agent advance-stage 4-3 data/copilots/4-3.json --record-frames 5
python -m maa_agent why RUN_ID
python -m maa_agent review-battle-frames RUN_ID --limit 8
```

Read [battle analysis](./docs/battle-analysis.md) for evidence semantics, static-check scope, navigation routes, currency checks, and design sources.

## Common Examples

```powershell
# Search, download, check, adapt, and run practice-to-real
python -m maa_agent copilot search DS-1 --activity act56side --account current --owned-only
python -m maa_agent copilot fetch 91713 --output data/copilots/DS-1-original.json
python -m maa_agent copilot lint data/copilots/DS-1-original.json
python -m maa_agent copilot adapt data/copilots/DS-1-original.json --output data/copilots/DS-1-adapted.json --replace "克洛丝=能天使" --note "Adapted for current roster"
python -m maa_agent advance-stage DS-1 data/copilots/DS-1-adapted.json --activity act56side --reuse-practice-formation

# Mixed event chain (regular stages, zero-cost tutorials, story-only entries)
python -m maa_agent advance-chain data/plans/act56side.json

# Native farming & batch UI inspection
python -m maa_agent fight PR-D-1 --times 4
python -m maa_agent farm 1-7 --times 12 --series 0 --drops 30012=6
python -m maa_agent ui batch data/plans/inspect-steps.json --full
python -m maa_agent record-operator "OperatorName" --facts data/plans/observed-details.json --evidence .runtime/observations/recent.json --account current

# Single or batch operator training
python -m maa_agent raise-operator data/plans/fang.json --account current

# Check event maps, sync local resources, and trim cache
python -m maa_agent doctor --activity act56side
python -m maa_agent sync-resources --from "<path-to-MAA>\resource"
python -m maa_agent gc --apply --screenshot-mb 1024 --log-mb 256
```

## Command Reference

Run `python -m maa_agent --help` for full flags.

| Command | What it does |
| --- | --- |
| `doctor [--observe] [--activity ID]` | Check config, resources, event maps, ADB paths, and device connection |
| `sync-resources --from DIR` | Copy an updated local MAA resource directory into the active resource path |
| `observe [--full] [--no-save]` / `verify` | Screenshot & recognize current page / check clear stars or annihilation kills |
| `home` / `stage CODE` | Return home (handling base exit prompts) / open a stage in the current chapter |
| `annihilation --expected-stage NAME` | Navigate to and verify an annihilation stage |
| `copilot search/fetch/lint/adapt/strip` | Search (activity/difficulty/ownership filters), download, check, and edit strategies |
| `advance-stage CODE FILE` / `advance-chain FILE` | Single stage or manifest chain (practice-first, tutorials, story-only, squad reuse) |
| `run-copilot FILE --expected-stage CODE [--sync]` | Low-level strategy runner (`--sync`, `--from-formation`, `--skip-story`, `--activity`, `--stage-id`, `--difficulty`) |
| `fight STAGE --times N` / `farm ...` | Native auto-deploy farming (`--series`, `--drops`; no potions or stones) |
| `poll RUN_ID [--observe]` / `cancel RUN_ID` | Check task progress & evidence / cancel a running task |
| `exit-battle [--run-id RUN_ID] [--expected-stage CODE]` | Stop executor, retreat from combat, and verify return to the stage screen |
| `resume --parent RUN_ID --actions FILE` | Continue battle actions after an executor stop |
| `sync-account [--account KEY] [--refresh-catalog]` | Scan owned operators and depot via installed MaaCore |
| `record-operator NAME --facts FILE --evidence PATH` | Save verified skills, masteries, and modules into local account files |
| `raise-operator PLAN [--account KEY]` | Run single/batch `OperProgress` or screen-verified training plans |
| `ui shot\|clickword\|click\|swipe\|batch ...` | Read-only captures; shared-lock input and batch actions in 1280×720 coordinates |
| `why [RUN_ID]` / `review-battle-frames RUN_ID` | Local log facts and saved battle frame selection |
| `intel sync` / `intel stage CODE` | Fetch game tables and generate stage intelligence |
| `navigate CODE [--event NAME] [--route FILE] [--startup]` | Separate old-event navigation from native execution |
| `guard record/check/status/acknowledge` | Reconcile observed premium currencies at account scan boundaries |
| `policy export --output DIR` | Export optional Claude/Codex command approval templates |
| `gc [--apply] [--screenshot-mb N] [--log-mb N]` | Preview or trim screenshots and logs under independent budgets |

## Folder Layout

```text
maa_agent/             Core Python package and CLI (tracked)
.agents/rules/         Shared agent rules (tracked)
skills/                Portable, progressively loaded Agent Skills
docs/                  Guides and field notes (tracked)
config/                Config templates (local agent.toml & profiles stay ignored)
tasks/                 Reusable MAA task templates (tracked)
scripts/               Windows wrapper, roster helpers, and offline SDK check

data/                  Local data (ignored by Git)
  accounts/            Roster, depot, and your own raising-plan.md
  copilots/            Downloaded and edited strategies
  runs/                Task requests, results, callbacks, and key captures

.runtime/              Temporary cache (trimmed automatically; safe to clear when idle)
```

Screenshots cap at **1 GiB** and logs at **256 MiB** by default (oldest removed first, active files untouched). Account files, strategies, models, task requests, and results stay intact. Old `.runtime/runs` IDs still work with `poll`, `cancel`, and `resume`.

## Docs

- [docs/agent-integration.md](./docs/agent-integration.md) — Skill installation, JSON results, and client permissions
- [docs/battle-analysis.md](./docs/battle-analysis.md) — Evidence, log facts, frames, intelligence, navigation, and reconciliation
- [AGENTS.md](./AGENTS.md) — Agent operating guide
- [docs/workflows.md](./docs/workflows.md) — Strategy adaptation, progression chains, and cache workflows
- [docs/farming-and-inspection.md](./docs/farming-and-inspection.md) — Native farming (`fight`/`farm`), `ui batch`, and `record-operator`
- [docs/configuration.md](./docs/configuration.md) — Settings precedence, profiles, and resource resolution
- [docs/onboarding.md](./docs/onboarding.md) — Account sync and legacy scan import
- [docs/training.md](./docs/training.md) — Native `OperProgress` batch sessions and screen-step training
- [docs/local-update.md](./docs/local-update.md) — Updating existing local checkouts with custom edits
- [docs/lessons.md](./docs/lessons.md) — Field notes on screen recognition and control
- [docs/battle-exit.md](./docs/battle-exit.md) — Combat exit flow
- [docs/copilot-actions.md](./docs/copilot-actions.md) — Supported action schema (including `MoveCamera`)

## Testing & License

```powershell
# Offline unit tests (stdlib + mocks)
python -m unittest discover -s tests -v

# Offline MaaFramework SDK check (requires installed dependencies)
python scripts/check_sdk.py
```

Windows CI runs 189 offline unit tests on Python 3.11 / 3.12 / 3.13, an offline MaaFramework SDK check, and a Windows Core 6.23.3 / maa-cli 0.7.8 compatibility check (also triggerable manually from Actions). Live emulator and native Core runs still need local testing. Simplified Chinese ([README.md](./README.md)) is the primary documentation.

Thanks to [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent), [MAA](https://github.com/MaaAssistantArknights/MaaAssistantArknights), [maa-cli](https://github.com/MaaAssistantArknights/maa-cli), [MaaFramework](https://github.com/MaaXYZ/MaaFramework), [PRTS Wiki](https://prts.wiki/), and [PRTS Plus](https://prts.plus/) contributors. Licensed under [AGPL-3.0-only](./LICENSE); see [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md).
