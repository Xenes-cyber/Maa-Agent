<div align="center">

<img src="./logo.png" alt="Maa-Agent Logo" width="256" />

# Maa-Agent

A local Arknights CLI toolkit and Agent Skills pack for AI agents, built on maa-cli, MaaFramework, and the official MaaCore C API.

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows-0078D4)
[![Windows CI](https://github.com/Xenes-cyber/Maa-Agent/actions/workflows/tests.yml/badge.svg)](https://github.com/Xenes-cyber/Maa-Agent/actions/workflows/tests.yml)
![Status](https://img.shields.io/badge/Status-Alpha-orange)
[![License](https://img.shields.io/badge/License-AGPL--3.0-blue)](./LICENSE)

[简体中文](./README.md) | **English**

[Setup](#setup) · [Features](#what-it-does) · [Examples](#common-examples) · [Commands](#command-reference) · [Agent Guide](./AGENTS.md)

</div>

## About

When you ask a terminal-capable AI agent (like Codex or Claude Code) to clear Arknights stages, farm materials, or train operators, clicking the screen through screenshots is slow and error-prone.

Maa-Agent wraps common Arknights workflows into a JSON CLI with ready-to-install Agent Skills:

- Your agent decides the plan: check your roster, inspect stage/enemy intel, search strategies, swap operators, tweak timing, and review failure logs/frames when a run fails.
- The tool handles execution: validate strategy files, check the exact stage and map, drive the emulator, skip stories, and check real settlement screens for 3-star clears.
- Everything runs over ADB, MaaFramework, and MaaCore in the background without touching your mouse or keyboard; read-only screenshots/OCR disable input services so you can inspect the screen while long tasks run.

> This repo is a fork of [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent), keeping its [AGPL-3.0-only](./LICENSE) license and attribution.
>
> Still in **Alpha**. Live testing so far is on **Windows + MuMu (CN)** with maa-cli 0.7.5, MaaCore 6.20.1, and MaaFramework 5.14.3 (CI also validates offline compatibility with Windows Core 6.23.3 and maa-cli 0.7.8). Actual recognition and native task behavior depend on your installed Core, game resources, and screens.

## What It Does

### Search Strategies, Check Map Intel, Edit, and Clear Stages

- **Roster-aware & keyword search**: search PRTS strategies by stage, event (`--activity`), internal map ID (`--stage-id`), difficulty (`--difficulty`), and `--keyword` text. Summons and devices are recognized so they don't count as missing operators, and results are grouped into five account bands (`ready`, `unchecked`, `train`, `borrow_candidate`, `missing`) alongside training gaps.
- **Stage, enemy & range intel**: `intel sync` pulls or imports local `ArknightsGameData` tables, `intel stage` dumps tiles, route checkpoints, waves, and enemy stats/overrides, and `copilot lint --intel` checks tile legality, directions, and range-coverage hints.
- **Edit strategies freely**: download full JSONs, swap operators or actions with `copilot adapt` (supporting MAA v6 `MoveCamera` grid offsets and `Click`/`Swipe`), or create a copy without author training requirements via `copilot strip` for practice runs.
- **Practice first & reuse squad 4**: `advance-stage` runs practice until 3 stars are confirmed, then rechecks stage, difficulty, and sanity before the real run. With `--reuse-practice-formation`, it verifies squad 4 (including custom squad names) and skips rebuilding if everything matches, falling back to a fresh build when unsure.
- **Mixed chains & old-event navigation**: `advance-chain` handles regular battles, zero-cost direct-battle tutorials, and story-only entries in one list. For archived events in Terminal collections, `navigate` or `--event` / `--route` / `--startup` separates native `StartUp` login, stopping the native session, inspected navigation, and Copilot execution. Settlement waits out loading screens, reward popups, story skips, and defers pre-battle video download prompts.

### Failure Evidence & Battle Review

- **Instant capture on failure**: when CLI or native Core hits an error (across progression, account sync, farming, or training), it captures `shot_now` right away and bundles recent MAA `maa_shots` into `evidence` and `poll` handoffs.
- **Read-only log facts (`why`)**: `why [RUN_ID]` parses local and MAA logs without touching the emulator, extracting steps, failed page matches, OCR text, loading waits, and screencap failures as plain facts for the agent to analyze.
- **Low-frequency battle frames**: pass `--record-frames 5` to capture periodic screenshots during runs, then use `review-battle-frames RUN_ID` to pick evenly spaced frames across any time window for leak/timing review.

### Auto-Deploy Farming

- Use `fight` (alias `farm`) on auto-deploy stages via official MaaCore `Fight`, with max runs (`--times`), consecutive runs (`--series`), and drop targets (`--drops ITEM_ID=COUNT`, stopping as soon as any target hits).
- Sanity medicines (including expiring ones), Originite Prime, and drop uploads stay off. Executor status is reported separately from `progress.goal_status` and `completed_times`.

### Account Sync, Inspection, Currency Guard, and Training

- **Scan roster & depot**: `sync-account` scans operators and depot items via installed MaaCore while keeping previously confirmed skills, masteries, and modules.
- **Batch screen inspection**: `ui batch` runs multiple `shot` / `clickword` / `click` / `swipe` steps in one `Vision` session with page/text checks, and `record-operator` writes verified skills, masteries, and modules back to your account files.
- **Optional currency reconciliation (`guard`)**: after `guard record`, each full account sync checks Originite Prime and Orundum in the depot; an unexplained decrease sets a user-level stop marker until you inspect and run `guard acknowledge`.
- **Single or batch training**:
  - Promotion, skills, and masteries use official MaaCore `OperProgress`. Pure-native batches share one foreground MaaCore session, saving each operator before moving on and stopping immediately on error or cancel.
  - Starting a mastery training room (`Completed` / `PrerequisiteTraining`) is recorded as pending rather than already finished; confirmed promotions reset stored level to 1.
  - Levels and modules use screen steps that verify the exact operator name and target number before confirming.
  - Your hand-written `raising-plan.md` is left alone; run snapshots go to `data/runs/<run_id>/plan.json` and `last-training-plan.json`.

### Agent Integration & Day-to-Day Reliability

- **5 Agent Skills + permission templates + semantic exit codes**: install the 5 scenario-scoped Skills (`maa-agent`, `maa-agent-battle`, `maa-agent-account`, `maa-agent-diagnostics`, `maa-agent-roguelike`) into Codex or Claude Code, optionally export Claude/Codex command approval templates via `policy export`, and rely on consistent exit codes (`0`–`5`).
- **Shared lock & clean cancellation**: local checkouts share one user-level device lock, conflicts report competing MAA / `maa-cli` processes and paths, and long tasks support `poll`, `cancel`, and `exit-battle`.
- **Automatic cleanup & Windows ergonomics**: screenshots cap at **1 GiB** and logs at **256 MiB** by default (oldest deleted first, active files untouched); account files, strategies, game data, models, requests, and results stay intact. Supports `config/agent.toml`, `doctor --activity`, `sync-resources`, UTF-8 BOM JSON, transient Windows file-lock retries, and directory junctions.

### Cross-Session Roguelike and Exact Levels

- `daemon start FILE --resume` uses Windows Task Scheduler to host a run independently of the initiating terminal. New sessions use `daemon status RUN_ID` and `daemon stop RUN_ID --after-current`.
- `roguelike FILE --resume --stop-after-current` preserves an existing exploration and stops at its native settlement callback.
- `level-operator NAME --to max|N` selects the operator natively and checks target levels before spending; training plans can combine promotion with a top-level `level` goal.
- `ui batch --compact` keeps full OCR only in the final observation. Assertions join adjacent same-row words and support `any_of`. Account sync refreshes character metadata, reports special training routes, and retains precise home currency readings alongside rounded Depot values.

See [field workflows](./docs/field-workflows.md) for commands and first-time migration conditions.

### Semantic Progress and Dynamic Inspection

Managed runs detect repeated targets without semantic progress, preserve the current exploration on stalls, and report progress separately from process liveness. Known daily-sync and announcement pages have a stopped-controller recovery path.

`ui session` offers a single-connection JSONL interface with visual conditions, text/color ROI targets, and pixel-only requests. Single inputs accept `--wait SECONDS`; fixed batches accept `when` conditions. Three-digit sanity, LMD region recovery, asynchronous failure capture, historical log windows, and verified alternative selection are improved.

Boss candidates use current-exploration elite/skill/range facts and remain disabled by default. See [long runs and dynamic UI](./docs/long-run-and-ui.md).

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

- Copy [config/agent.example.toml](./config/agent.example.toml) to `config/agent.toml` for custom paths or cleanup quotas (see [configuration](./docs/configuration.md)).
- Updating an existing local folder with custom edits? See [local update guide](./docs/local-update.md). A Windows wrapper is at [scripts/maa-agent.cmd](./scripts/maa-agent.cmd).

### 3. Sync Your Account

From the Arknights homepage:

```powershell
python -m maa_agent sync-account --account current
```

### 4. Install Skills & Let Your AI Agent Run It

Maa-Agent has no built-in LLM and needs no API keys. Install the 5 standard Skills into your agent client:

```powershell
# Codex user skills directory (use "$HOME/.claude/skills" for Claude Code)
.venv\Scripts\python.exe scripts\install_skills.py --target "$HOME/.agents/skills"
# For an existing installation, add --update to this command.

# Optional: export Claude / Codex command permission templates (review before merging)
.venv\Scripts\python.exe -m maa_agent policy export --output .runtime/harness-policy
```

Or simply point your agent to [AGENTS.md](./AGENTS.md) and ask plainly, e.g.:

> "Use maa-agent to find a 4-3 strategy for my roster, adapt operators or timing if needed, record battle frames every 5 seconds, practice to 3 stars first, then run the real stage with zero sanity potions or Originite Prime."

See [agent integration](./docs/agent-integration.md) for Skills, exit codes, and permission templates.

## Common Examples

```powershell
# Sync game tables & generate single-stage map/enemy/range intel
python -m maa_agent intel sync
python -m maa_agent intel stage 4-3

# Search by keyword & roster, fetch, lint with intel, adapt or strip requirements
python -m maa_agent copilot search 4-3 --keyword "模组" --account current --owned-only
python -m maa_agent copilot fetch 91713 --output data/copilots/4-3-original.json
python -m maa_agent copilot lint data/copilots/4-3-original.json --intel data/game-data/intel/main_04-03.json
python -m maa_agent copilot adapt data/copilots/4-3-original.json --output data/copilots/4-3-adapted.json --replace "克洛丝=能天使" --note "Adapted for current roster"
python -m maa_agent copilot strip data/copilots/4-3-original.json --output data/copilots/4-3-practice.json

# Practice to 3 stars with 5s frame capture, then review logs & frames if needed
python -m maa_agent advance-stage 4-3 data/copilots/4-3-adapted.json --record-frames 5 --reuse-practice-formation
python -m maa_agent why RUN_ID
python -m maa_agent review-battle-frames RUN_ID --since 30 --until 120 --limit 8

# Mixed chain & archived event navigation
python -m maa_agent advance-chain data/plans/act56side.json
# Continue from a unique stage in the manifest
python -m maa_agent advance-chain data/plans/act56side.json --from CODE
python -m maa_agent navigate OF-1 --event "火蓝之心" --startup

# Native farming, batch UI inspection, detail recording & currency guard
python -m maa_agent fight PR-D-1 --times 4
python -m maa_agent farm 1-7 --times 12 --series 0 --drops 30012=6
python -m maa_agent ui batch data/plans/inspect-steps.json --full
python -m maa_agent record-operator "OperatorName" --facts data/plans/observed-details.json --evidence .runtime/observations/recent.json --account current
python -m maa_agent guard record --account current

# Single or batch operator training, resource sync & cache cleanup
python -m maa_agent raise-operator data/plans/fang.json --account current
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
| `observe [--full] [--no-save]` / `verify` | Read-only screenshot & recognition / check clear stars or annihilation kills |
| `home` / `stage CODE` / `navigate CODE` | Return home / open a stage in current chapter / navigate archived events |
| `annihilation --expected-stage NAME` | Navigate to and verify an annihilation stage |
| `copilot search/fetch/lint/adapt/strip` | Search (activity/difficulty/keyword/roster bands), fetch, intel-lint, edit, and strip requirements |
| `intel sync` / `intel stage CODE` | Sync game tables and build local map, route, enemy, and range intel |
| `advance-stage CODE FILE` / `advance-chain FILE [--from CODE]` | Single stage or manifest chain (practice-first, tutorials, story-only, squad reuse, frames, navigation) |
| `run-copilot FILE --expected-stage CODE [--sync]` | Low-level strategy runner (`--sync`, `--from-formation`, `--skip-story`, `--record-frames`, `--activity`, `--stage-id`, `--difficulty`) |
| `why [RUN_ID]` / `review-battle-frames RUN_ID` | Read-only log fact extraction / sample saved battle frames |
| `daily [FILE]` | Native daily harvest with home summaries and one device owner |
| `runs [--kind KIND] [--active] [--limit N]` | Discover saved task IDs for polling and cancellation |
| `runs archive RUN_ID` | Explicitly archive history while preserving executor records and logs |
| `daemon start/stop/status/list` / `roguelike` | Cross-session hosting, preserved-run resume, settlement-boundary stop |
| `level-operator NAME --to max\|N` | Select an operator and verify the exact level before spending |
| `fight STAGE --times N` / `farm ...` | Native auto-deploy farming (`--series`, `--drops`; no potions or stones) |
| `poll RUN_ID [--observe]` / `cancel RUN_ID` | Check task progress, failure evidence, and frames / cancel a running task |
| `exit-battle [--run-id RUN_ID] [--expected-stage CODE]` | Stop executor, retreat from combat, and verify return to the stage screen |
| `resume --parent RUN_ID --actions FILE` | Continue battle actions after an executor stop |
| `sync-account [--account KEY] [--refresh-catalog]` | Scan owned operators and depot via installed MaaCore |
| `record-operator NAME --facts FILE --evidence PATH` | Save verified skills, masteries, and modules into local account files |
| `raise-operator PLAN [--account KEY]` | Run single/batch `OperProgress` or screen-verified training plans |
| `guard record/check/status/acknowledge` | Reconcile Originite Prime / Orundum across full account scans |
| `policy export --output DIR` | Export Claude / Codex command permission templates |
| `ui shot\|clickword\|click\|swipe\|batch ...` | Read-only shot, or shared-lock single/batch UI actions in 1280×720 coordinates |
| `gc [--apply] [--screenshot-mb N] [--log-mb N]` | Preview or trim screenshots and logs under independent budgets |

## Folder Layout

```text
maa_agent/             Core Python package and CLI (tracked)
.agents/rules/         Shared agent rules (tracked)
skills/                5 scenario-scoped standard Agent Skills (tracked)
docs/                  Guides and field notes (tracked)
config/                Config templates (local agent.toml & profiles stay ignored)
tasks/                 Reusable MAA task templates (tracked)
scripts/               Windows wrapper, skill installer, roster helpers, and offline checks

data/                  Local data (ignored by Git)
  accounts/            Roster, depot, and your own raising-plan.md
  copilots/            Downloaded and edited strategies
  game-data/           Synced ArknightsGameData tables and stage intel
  runs/                Task requests, results, failure evidence, frames, and key captures

.runtime/              Temporary cache (trimmed automatically; safe to clear when idle)
```

Screenshots cap at **1 GiB** and logs at **256 MiB** by default (oldest removed first, active files untouched). Account files, strategies, game tables, models, task requests, and results stay intact. Old `.runtime/runs` IDs still work with `poll`, `cancel`, and `resume`.

## Docs

- [docs/agent-integration.md](./docs/agent-integration.md) — Skills setup, exit codes, and Claude / Codex permission templates
- [docs/battle-analysis.md](./docs/battle-analysis.md) — Failure evidence, `why` log facts, battle frames, map intel, navigation, and currency guard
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

Windows CI runs **294 offline unit tests** on Python 3.11 / 3.12 / 3.13, Ruff E9/F static checks, an offline MaaFramework SDK check, and a Windows Core 6.23.3 / maa-cli 0.7.8 compatibility check (also triggerable manually from Actions). Live emulator and native Core runs still need local testing. Simplified Chinese ([README.md](./README.md)) is the primary documentation.

Thanks to [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent), [MAA](https://github.com/MaaAssistantArknights/MaaAssistantArknights), [maa-cli](https://github.com/MaaAssistantArknights/maa-cli), [MaaFramework](https://github.com/MaaXYZ/MaaFramework), [PRTS Wiki](https://prts.wiki/), [PRTS Plus](https://prts.plus/), and [ArknightsGameData](https://github.com/Kengxxiao/ArknightsGameData) contributors. Battle review, intel, skills, and navigation designs also draw inspiration from [MaaPilot](https://github.com/mansicer/MaaPilot), [arknights-auto-try](https://github.com/github19155/arknights-auto-try), and [MAA-PRTS](https://github.com/OriginiumLab/MAA-PRTS). Licensed under [AGPL-3.0-only](./LICENSE); see [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md).
