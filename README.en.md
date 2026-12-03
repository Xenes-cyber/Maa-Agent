<div align="center">

<img src="./logo.png" alt="Maa-Agent Logo" width="256" />

# Maa-Agent

**Let your AI agent understand Arknights and use your roster safely.**

A local Arknights toolkit for AI agents built on maa-cli, MaaFramework, and the official MaaCore C API

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows-0078D4)
[![Windows CI](https://github.com/Xenes-cyber/Maa-Agent/actions/workflows/tests.yml/badge.svg)](https://github.com/Xenes-cyber/Maa-Agent/actions/workflows/tests.yml)
![Status](https://img.shields.io/badge/Status-Alpha-orange)
[![License](https://img.shields.io/badge/License-AGPL--3.0-blue)](./LICENSE)

[简体中文](./README.md) | **English**

[Quick Start](#quick-start) · [Capabilities](#what-it-can-do) · [Examples](#common-workflows) · [Commands](#command-reference) · [Agent Guide](./AGENTS.md)

</div>

## What Is Maa-Agent?

If you want a local AI agent (such as Codex or Claude Code) to help clear stages, run event chains, farm materials, track your roster, or train operators, letting it click blindly on your desktop is slow and error-prone.

**Maa-Agent gives your agent reliable eyes, hands, and guardrails through a JSON CLI**:

- **Your agent handles tactics**: it reads your roster and training levels, searches community strategies, swaps operators, edits deployment/skill timing, and iterates based on practice runs.
- **Maa-Agent handles execution safely**: every action goes through a shared control layer that validates commands, verifies exact stage IDs and maps, enforces zero sanity medicine / zero Originite Prime rules, handles stories and popups, and judges clears from real settlement screens rather than process exit codes.
- **Quiet background control**: all interaction runs over ADB, MaaFramework, and the official MaaCore C API—no desktop mouse/keyboard hijacking and no stolen window focus.

> This repository is an actively improved fork of [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent), retaining its [AGPL-3.0-only](./LICENSE) license and upstream attribution.
>
> Status is **Alpha**. Baseline live validation used **Windows + MuMu (CN)** with maa-cli 0.7.5, MaaCore 6.20.1, and MaaFramework 5.14.3. Live recognition and native execution depend on your installed Core, game resources, and screen layout.

---

## What It Can Do

### 1. Find, Adapt, Practice, and Clear Stages
- **Roster-aware strategy search**: search PRTS community strategies by stage, event (`--activity`), internal map ID (`--stage-id`), and difficulty (`--difficulty`), filter by operators you actually own (including operator groups), and inspect level, skill, mastery, and module gaps at a glance.
- **Autonomous strategy editing**: download full strategy JSONs, validate actions (including MAA v6 `MoveCamera` grid offsets and `Click`/`Swipe` screen actions), swap operators, tweak timing, and keep an adaptation record.
- **Practice-first safety**: `advance-stage` practices until 3 stars are confirmed, rechecks the stage ID, difficulty, and sanity, and only then enters the real battle. Optional `--reuse-practice-formation` verifies squad 4 (including custom squad names) before skipping real-battle team rebuilding, falling back automatically if anything is uncertain.
- **Mixed event & story chains**: a single `advance-chain` manifest can mix normal battles, zero-cost direct-battle tutorials, and story-only entries. Between stages it waits for real return pages across loading screens, reward popups, story dialogs, and pre-battle video download prompts (deferring optional video downloads instead of stalling).

### 2. Native Auto-Deploy Farming
- Run `fight` (alias `farm`) on auto-deploy-ready stages using official MaaCore `Fight`, with max battle counts (`--times`), consecutive runs (`--series`), and multiple drop targets (`--drops ITEM_ID=COUNT`, stopping as soon as any goal is met).
- Keeps all sanity medicines (including expiring), Originite Prime, and drop uploads disabled, while reporting executor status separately from actual `progress.goal_status` and `completed_times`.

### 3. Account Sync, Batch Inspection, and Verified Training
- **One-command account sync**: `sync-account` scans your owned operators and depot via installed MaaCore, updating `roster.json`, `elite2.json`, `depot.json`, and a readable summary while preserving previously confirmed skills, masteries, and modules.
- **Fast inspection & fact recording**: use `ui batch` to run multi-step `shot` / `clickword` / `click` / `swipe` checks inside a single `Vision` session with state/text verification, then record confirmed skills, masteries, and modules back into your account with `record-operator`.
- **Single & batch operator training**:
  - Promotion, skill levels, and masteries use official MaaCore `OperProgress`. Pure-native multi-operator batches share one foreground MaaCore session for speed, verifying and saving each operator before starting the next.
  - Mastery start callbacks (`Completed` / `PrerequisiteTraining`) are tracked as `pending` rather than prematurely recorded as finished; confirmed promotions automatically reset level to 1.
  - Levels and modules use screen-step plans that verify the exact operator name and target number before confirming, stopping before overshooting.
  - Your hand-maintained `raising-plan.md` is never overwritten; run snapshots go to `data/runs/<run_id>/plan.json` and `last-training-plan.json`.

### 4. Guardrails, Control, and Automatic Disk Hygiene
- **Zero-waste defaults**: medicine, support units, and Originite Prime stay disabled; normal sanity and training materials are only spent for the requested task.
- **Safe locking & cancellation**: all local checkouts share one OS user-level device lock, and device-conflict errors identify competing MAA / `maa-cli` processes and executable paths. Strategy runs, farming, account sync, and training all publish run IDs for `poll`, `cancel` (checked right before inputs and transitions), and `exit-battle`.
- **Automatic storage budgets**: screenshots are capped at **1 GiB** and logs at **256 MiB** by default (oldest trimmed first, active files protected, managed logs segmented at 8 MiB), while account data, strategies, models, and durable task results are always preserved.
- **Low-friction Windows setup**: configure paths and quotas in `config/agent.toml`, diagnose new event maps or ADB path mismatches with `doctor --activity`, copy updated local MAA assets with `sync-resources`, and rely on UTF-8 BOM reading, transient Windows file-replace retries, and directory-junction compatibility.

---

## Quick Start

### 1. Prerequisites

On Windows, make sure you have:
- **Python 3.11+** (tested on 3.11 / 3.12 / 3.13)
- **An emulator running Arknights** (already logged in)
- **ADB**, official **[maa-cli](https://github.com/MaaAssistantArknights/maa-cli)**, and **MAA Core resources** with a working `default` JSON/TOML profile

### 2. Install and Run Diagnostics

```powershell
git clone https://github.com/Xenes-cyber/Maa-Agent.git
cd Maa-Agent
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .
.venv\Scripts\python.exe -m maa_agent doctor
.venv\Scripts\python.exe -m maa_agent observe --full
```

- Copy [config/agent.example.toml](./config/agent.example.toml) to ignored `config/agent.toml` to customize paths or retention quotas (see [configuration](./docs/configuration.md)).
- Upgrading an existing local deployment? See [local update guide](./docs/local-update.md). A tracked Windows launcher is provided at [scripts/maa-agent.cmd](./scripts/maa-agent.cmd).

### 3. Sync Your Account

From the Arknights homepage:

```powershell
python -m maa_agent sync-account --account current
```

### 4. Hand Off to Your AI Agent

Maa-Agent does not embed an LLM or require API keys. Point your agent to [AGENTS.md](./AGENTS.md) and give it natural goals such as:

> "Check the current game screen and my account roster, find an `act56side` `DS-1` strategy using operators I own, adapt it if needed, practice to 3 stars first, then clear the real stage without using sanity potions or Originite Prime."

---

## Common Workflows

```powershell
# Search, fetch, lint, adapt, and run practice-to-real
python -m maa_agent copilot search DS-1 --activity act56side --account current --owned-only
python -m maa_agent copilot fetch 91713 --output data/copilots/DS-1-original.json
python -m maa_agent copilot lint data/copilots/DS-1-original.json
python -m maa_agent copilot adapt data/copilots/DS-1-original.json --output data/copilots/DS-1-adapted.json --replace "克洛丝=能天使" --note "Adapted for current roster"
python -m maa_agent advance-stage DS-1 data/copilots/DS-1-adapted.json --activity act56side --reuse-practice-formation

# Mixed event chain (normal battles, zero-cost tutorials, story-only entries)
python -m maa_agent advance-chain data/plans/act56side.json

# Native auto-deploy farming & batch UI inspection
python -m maa_agent fight PR-D-1 --times 4
python -m maa_agent farm 1-7 --times 12 --series 0 --drops 30012=6
python -m maa_agent ui batch data/plans/inspect-steps.json --full
python -m maa_agent record-operator "OperatorName" --facts data/plans/observed-details.json --evidence .runtime/observations/recent.json --account current

# Single or batch operator training
python -m maa_agent raise-operator data/plans/fang.json --account current

# Event map check, local resource sync, and cache cleanup
python -m maa_agent doctor --activity act56side
python -m maa_agent sync-resources --from "<path-to-MAA>\resource"
python -m maa_agent gc --apply --screenshot-mb 1024 --log-mb 256
```

---

## Command Reference

Run `python -m maa_agent --help` for full flags.

| Command | Purpose |
| --- | --- |
| `doctor [--observe] [--activity ID]` | Check settings, resources, event maps, ADB paths, and connectivity |
| `sync-resources --from DIR` | Copy an updated local MAA resource directory into the active resource tree |
| `observe [--full] [--no-save]` / `verify` | Capture & recognize current screen / verify clear stars or annihilation kills |
| `home` / `stage CODE` | Return home (handling base exit prompts) / open a stage in the current chapter |
| `annihilation --expected-stage NAME` | Navigate to and verify an annihilation stage |
| `copilot search/fetch/lint/adapt` | Search (activity/difficulty/ownership filters), download, validate, and adapt strategies |
| `advance-stage CODE FILE` / `advance-chain FILE` | Single-stage or manifest progression (practice-first, tutorials, story-only, squad reuse) |
| `run-copilot FILE --expected-stage CODE [--sync]` | Low-level strategy runner (`--sync`, `--from-formation`, `--skip-story`, `--activity`, `--stage-id`, `--difficulty`) |
| `fight STAGE --times N` / `farm ...` | Native auto-deploy farming (`--series`, `--drops`; zero medicine/stones) |
| `poll RUN_ID [--observe]` / `cancel RUN_ID` | Check task progress & evidence / request cancellation |
| `exit-battle [--run-id RUN_ID] [--expected-stage CODE]` | Stop executor, abandon combat, and verify return to the stage screen |
| `resume --parent RUN_ID --actions FILE` | Continue battle actions after an executor stop |
| `sync-account [--account KEY] [--refresh-catalog]` | Scan owned operators and depot via installed MaaCore |
| `record-operator NAME --facts FILE --evidence PATH` | Write explicitly inspected skills, masteries, and modules into account records |
| `raise-operator PLAN [--account KEY]` | Execute single/batch `OperProgress` or screen-verified training plans |
| `ui shot\|clickword\|click\|swipe\|batch ...` | Shared-lock single or batch UI operations in 1280×720 coordinates |
| `gc [--apply] [--screenshot-mb N] [--log-mb N]` | Preview or apply independent screenshot and log retention budgets |

---

## Storage Layout

```text
maa_agent/             Core Python package and CLI (tracked)
.agents/rules/         Shared agent operating rules (tracked)
docs/                  Detailed guides and field lessons (tracked)
config/                Config templates (local agent.toml & profiles stay ignored)
tasks/                 Reusable MAA task templates (tracked)
scripts/               Windows wrapper, roster helpers, and offline SDK check

data/                  Local user data (never committed)
  accounts/            Account roster, depot, user-maintained raising-plan.md
  copilots/            Downloaded and adapted strategies
  runs/                Durable task requests, results, callbacks, and key captures

.runtime/              Disposable cache (safe to trim or rebuild when idle)
```

Screenshots default to a **1 GiB** budget and logs to a **256 MiB** budget (oldest trimmed first, active files protected), while account archives, strategies, models, requests, and task results remain intact. Legacy `.runtime/runs` IDs remain supported by `poll`, `cancel`, and `resume`.

---

## Documentation

- [AGENTS.md](./AGENTS.md) — Agent operating guide
- [docs/workflows.md](./docs/workflows.md) — Strategy adaptation, progression chains, and cache workflows
- [docs/farming-and-inspection.md](./docs/farming-and-inspection.md) — Native farming (`fight`/`farm`), `ui batch`, and `record-operator`
- [docs/configuration.md](./docs/configuration.md) — Settings precedence, profiles, and resource resolution
- [docs/onboarding.md](./docs/onboarding.md) — Account synchronization and legacy scan import
- [docs/training.md](./docs/training.md) — Native `OperProgress` batch sessions and screen-verified training plans
- [docs/local-update.md](./docs/local-update.md) — Updating existing local checkouts with hotfixes
- [docs/lessons.md](./docs/lessons.md) — Generalized field recognition and control lessons
- [docs/battle-exit.md](./docs/battle-exit.md) — Verified combat exit flow
- [docs/copilot-actions.md](./docs/copilot-actions.md) — Supported action schema (including `MoveCamera`)

---

## Testing & License

```powershell
# Offline unit tests (stdlib + mocks)
python -m unittest discover -s tests -v

# Offline MaaFramework SDK check (with dependencies installed)
python scripts/check_sdk.py
```

Windows CI runs 187 offline unit tests across Python 3.11 / 3.12 / 3.13 plus the Windows Python 3.13 offline MaaFramework SDK check (also runnable manually via Actions). Live emulator and native Core behavior should be verified in your local deployment. Primary documentation is maintained in Simplified Chinese ([README.md](./README.md)).

Thanks to [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent), [MAA](https://github.com/MaaAssistantArknights/MaaAssistantArknights), [maa-cli](https://github.com/MaaAssistantArknights/maa-cli), [MaaFramework](https://github.com/MaaXYZ/MaaFramework), [PRTS Wiki](https://prts.wiki/), and [PRTS Plus](https://prts.plus/) contributors. Licensed under [AGPL-3.0-only](./LICENSE); see [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md).
