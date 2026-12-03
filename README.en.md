<div align="center">

<img src="./logo.png" alt="Maa-Agent Logo" width="256" />

# Maa-Agent

**Adapt tactics autonomously; execute through a shared control layer.**

An Arknights agent toolkit built on maa-cli, MaaFramework, and the official MaaCore C API

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows-0078D4)
![Status](https://img.shields.io/badge/Status-Alpha-orange)
[![License](https://img.shields.io/badge/License-AGPL--3.0-blue)](./LICENSE)

[简体中文](./README.md) | **English**

[Quick Start](#quick-start) · [Workflows](./docs/workflows.md) · [Farming & Inspection](./docs/farming-and-inspection.md) · [Account & Training](./docs/training.md) · [Configuration](./docs/configuration.md) · [Agent Guide](./AGENTS.md)

</div>

## Overview

Maa-Agent gives any local terminal-capable agent a JSON CLI for observing Arknights, synchronizing account facts, adapting community strategies, running stage progressions, auto-deploy farming, executing operator training plans, and verifying real battle outcomes:

- **Autonomous tactical adaptation**: your agent searches community strategies, evaluates roster ownership and training gaps, swaps operators, edits deployment/skill timing, and iterates from practice results.
- **Shared execution control**: the common runner enforces action validation, a user-level shared device lock across checkouts, strategy-to-map binding checks, sanity/resource constraints, story/prompt handling, end-to-end cancellation, and settlement evidence checks.
- **Non-intrusive background control**: interactions go purely through ADB, MaaFramework, and the official MaaCore C API without touching desktop input or window focus.

> This fork builds on [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent) and retains its [AGPL-3.0-only](./LICENSE) license and upstream attribution.
>
> Status is **Alpha**. Original baseline validation on Windows + MuMu (CN) used maa-cli 0.7.5 / MaaCore 6.20.1 / MaaFramework 5.14.3. New workflows and fixes include offline regression coverage and an offline MaaFramework 5.14.3 SDK check; live recognition and native Core execution depend on your installed Core, resource version, account, and game screens.

## Key Enhancements in This Fork

Driven by field testing and independent code audits ([PR #1](https://github.com/Xenes-cyber/Maa-Agent/pull/1)–[PR #9](https://github.com/Xenes-cyber/Maa-Agent/pull/9)):

1. **Editable strategy pipeline & strict stage binding (`copilot search / fetch / lint / adapt`)**
   - Supports MAA v6 `MoveCamera` grid-offset vectors alongside validated screen actions (`Click` / `Swipe`).
   - Resolves internal stage IDs against installed MAA map resources with `--activity`, `--stage-id`, and `--difficulty`: groups same-map variants, separates standard/adverse modes and distinct activities, and verifies document-to-map binding at both stage-ready and `--from-formation` entry points.
   - `--account KEY --owned-only` filters by owned operators (including operator groups and `owned_without_details`) while keeping unknown training values unknown and surfacing level, skill, mastery, and module gaps.
2. **Practice-to-real & mixed activity chains (`advance-stage` / `advance-chain`)**
   - Practices to three stars first, rechecks stage ID, difficulty, and sanity, then runs the real battle with sanity medicine and Originite Prime disabled.
   - Settlement dismissal polls for real return states across loading screens, post-battle story/LOG dialogs, reward popups, and pre-battle video download prompts (`video_resource_prompt` selects the left-hand defer option, keeping downloads under user control), with unified merged "Skip" button detection and official checkmark-icon confirmation.
   - Manifests can mix standard battles, direct-battle zero-cost tutorials (`zero_ap: true, formation: false` with magnified binary OCR for single-digit costs), and story-only entries (`type: story`).
   - Supports `--reuse-practice-formation` including renamed squad 4 tabs (selected-tab check, official LV card template, empty-slot plus check, and card-name OCR, falling back to rebuilding when uncertain), plus `run-copilot --sync`, `--from-formation`, `--skip-story`, `--activity`, `--stage-id`, and `--difficulty`.
3. **Native auto-deploy farming & batch UI inspection (`fight` / `farm` / `ui batch` / `record-operator`)**
   - `fight` (alias `farm`) runs native MaaCore `Fight` under the shared device lock with `--times`, `--series`, and repeatable `--drops ITEM_ID=COUNT`, keeping all sanity medicines (including expiring), stones, and drop uploads disabled, with `poll` / `cancel` and separate `progress.goal_status` / `completed_times` reporting.
   - `ui batch FILE [--full]` shares a single `Vision` initialization and device lock across multi-step `shot` / `clickword` / `click` / `swipe` plans with `expect_state`, `before`/`after` checks, single-copy `step-N.png` captures, and cancellation checks.
   - `record-operator` writes explicitly inspected skill, mastery (`null` preserves existing; `0` records zero), and module facts back into local account archives.
4. **Account synchronization & verified training (`sync-account` / `raise-operator`)**
   - `sync-account` scans `OperBox` and `Depot` via installed MaaCore, preserves confirmed skills/masteries/modules, refreshes the account summary `README.md`, and publishes standard run IDs for `poll` / `cancel`.
   - `raise-operator` supports single or batch plans with `poll` / `cancel` propagation to native workers. Promotion/skills/mastery use official `OperProgress` with corrected MAA 6.20.1 mastery semantics (`Completed` and `PrerequisiteTraining` record training started as `pending`; `AlreadySatisfied` confirms effective mastery), per-skill callback merging, post-promotion level reset to 1, and shared foreground MaaCore session reuse across pure-native multi-operator batches. Levels and modules use identity/target-verified screen steps.
   - User-maintained `raising-plan.md` is never overwritten; execution snapshots write to `data/runs/<run_id>/plan.json` and `last-training-plan.json`, and terminal executor results are persisted before archive refresh.
5. **Runtime consistency, diagnostics & independent quotas**
   - Project-level `config/agent.toml` and `.env` (environment variables retain priority), unified `maa dir resource` resolution, `doctor --activity ID` (with read-only ADB process path mismatch warnings), `sync-resources --from DIR`, device-conflict process paths, `home` base-exit dialog handling, and homepage sanity parsing.
   - One OS user-level controller lock shared across updated checkouts; nonzero CLI exit codes on failed high-level stage goals or stopped executors; end-to-end cancellation checks before inputs; UTF-8 BOM (`utf-8-sig`) JSON reading; bounded Windows atomic-replace sharing-conflict retries; Windows directory-junction path support.
   - Full `observe()` remains the default while waits/heartbeats use lightweight state/story checks, regional OCR reuses the initial frame, milestones save directly to named files, and nested scopes share one retention maintainer with **1 GiB** screenshot and **256 MiB** log budgets.

## Quick Start

### 1. Prerequisites

Install Python 3.11+ (tested through 3.13), an emulator with Arknights logged in, ADB, official [maa-cli](https://github.com/MaaAssistantArknights/maa-cli), and MAA Core resources. Configure a `default` JSON/TOML connection profile for `maa-cli`.

### 2. Install and Diagnose

```powershell
git clone https://github.com/Xenes-cyber/Maa-Agent.git
cd Maa-Agent
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .
.venv\Scripts\python.exe -m maa_agent doctor
.venv\Scripts\python.exe -m maa_agent observe --full
```

- Existing installations can keep their virtual environment, local profiles, and root launchers; the tracked Windows wrapper is [scripts/maa-agent.cmd](./scripts/maa-agent.cmd).
- Copy [config/agent.example.toml](./config/agent.example.toml) to ignored `config/agent.toml` to customize paths or retention budgets (see [configuration](./docs/configuration.md)).
- Upgrading an existing local checkout with hotfixes? See [local update guide](./docs/local-update.md).

### 3. Synchronize Account Facts

From the game homepage:

```powershell
python -m maa_agent sync-account --account current
```

### 4. Hand Off to Your Agent

Maa-Agent does not embed an LLM or require model API keys. Point your agent to [AGENTS.md](./AGENTS.md) and [docs/workflows.md](./docs/workflows.md), then describe your goal, squad constraints, and resource budget.

## Workflow Examples

```powershell
# Search by activity & owned operators
python -m maa_agent copilot search DS-1 --activity act56side --account current --owned-only
python -m maa_agent copilot fetch 91713 --output data/copilots/DS-1-original.json
python -m maa_agent copilot lint data/copilots/DS-1-original.json
python -m maa_agent copilot adapt data/copilots/DS-1-original.json --output data/copilots/DS-1-adapted.json --replace "克洛丝=能天使" --note "Adapted for current roster and verified in practice"

# Practice to 3 stars, then execute the real battle (optionally reusing squad 4)
python -m maa_agent advance-stage DS-1 data/copilots/DS-1-adapted.json --activity act56side --reuse-practice-formation

# Run a mixed chain manifest (battle, zero-cost tutorial, story-only)
python -m maa_agent advance-chain data/plans/act56side.json

# Native auto-deploy farming (zero medicine/stones) & batch UI inspection
python -m maa_agent fight PR-D-1 --times 4
python -m maa_agent farm 1-7 --times 12 --series 0 --drops 30012=6
python -m maa_agent ui batch data/plans/inspect-steps.json --full
python -m maa_agent record-operator "OperatorName" --facts data/plans/observed-details.json --evidence .runtime/observations/recent.json --account current

# Execute single or batch operator training plan
python -m maa_agent raise-operator data/plans/fang.json --account current

# Diagnostics, local resource sync, and cache cleanup
python -m maa_agent doctor --activity act56side
python -m maa_agent sync-resources --from "<path-to-MAA>\resource"
python -m maa_agent gc --apply --screenshot-mb 1024 --log-mb 256
```

## Command Reference

Run `python -m maa_agent --help` for full options.

| Command | Purpose |
| --- | --- |
| `doctor [--observe] [--activity ID]` | Check settings, resources, activity maps, ADB paths, and dependencies |
| `sync-resources --from DIR` | Copy an updated local MAA resource tree into the effective CLI resource dir |
| `observe [--full] [--no-save]` / `verify` | Capture page state / verify settlement or annihilation kill counts |
| `home` / `stage CODE` | Return home (handling base exit prompts) / open a stage in the current chapter |
| `annihilation --expected-stage NAME` | Navigate to and verify an annihilation stage |
| `copilot search/fetch/lint/adapt` | Search (with activity, difficulty & ownership filters), fetch, lint, and adapt strategies |
| `advance-stage CODE FILE` / `advance-chain FILE` | Practice-to-real single stage or mixed manifest progression |
| `run-copilot FILE --expected-stage CODE [--sync]` | Low-level strategy runner with `--sync`, `--from-formation`, `--skip-story`, `--activity`, `--stage-id`, `--difficulty` |
| `fight STAGE --times N` / `farm ...` | Native auto-deploy chip/material farming (`--series`, `--drops`; zero medicine/stones) |
| `poll RUN_ID [--observe]` / `cancel RUN_ID` | Inspect run status & recovery evidence / request worker stop |
| `exit-battle [--run-id RUN_ID] [--expected-stage CODE]` | Stop executor, abandon combat, and verify stage return |
| `resume --parent RUN_ID --actions FILE` | Continue battle actions after an executor stop |
| `sync-account [--account KEY] [--refresh-catalog]` | Scan operators and depot via installed MaaCore (supports `poll` / `cancel`) |
| `record-operator NAME --facts FILE --evidence PATH` | Record explicitly inspected skill, mastery, and module facts |
| `raise-operator PLAN [--account KEY]` | Execute single/batch `OperProgress` (shared native session) or screen training plans |
| `ui shot\|clickword\|click\|swipe\|batch ...` | Shared-lock single or batch game UI actions in normalized 1280×720 coordinates |
| `gc [--apply] [--screenshot-mb N] [--log-mb N]` | Preview or apply independent screenshot and log retention budgets |

## Storage Layout & Compatibility

```text
maa_agent/             Core Python package and CLI
.agents/rules/         Long-lived shared agent rules
docs/                  User guides, configuration, and generalized field lessons
config/                Config templates (local agent.toml & profiles stay ignored)
tasks/                 Reusable MAA task templates
scripts/               Windows wrapper, roster helpers, and offline SDK check
data/accounts/         Local account facts (roster, depot, raising-plan.md, etc.)
data/copilots/         Downloaded and adapted strategies
data/runs/             Durable task requests, results, callbacks, and key captures
.runtime/              Disposable observations, logs, and model cache
```

- **Independent budgets**: screenshots default to **1 GiB** (1024 MiB) and logs default to **256 MiB**, trimmed oldest-first. Nested task scopes share one retention maintainer, managed logs segment at up to 8 MiB, active files are protected, milestones avoid duplicate frame copies, and `screenshot_available` / `events_truncated` report retention status.
- **Preservation & compatibility**: user-maintained `raising-plan.md`, account data, strategies, models, requests, results, and essential `completion_events` remain intact. Local JSON readers accept UTF-8 BOM (`utf-8-sig`). Legacy `.runtime/runs` IDs remain supported by `poll`, `cancel`, and `resume`.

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

## Validation & License

```powershell
# Run offline unit tests (stdlib + mocks)
python -m unittest discover -s tests -v

# Run offline MaaFramework SDK check (with dependencies installed)
python scripts/check_sdk.py
```

The offline regression suite includes **187 tests** (185 passing and 2 non-Windows platform checks skipped under a real Windows junction `TEMP`), plus an offline MaaFramework 5.14.3 SDK check. Live emulator and native Core behavior should be verified against your installed Core and resources. Primary documentation is maintained in Simplified Chinese ([README.md](./README.md)).

Thanks to [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent), [MAA](https://github.com/MaaAssistantArknights/MaaAssistantArknights), [maa-cli](https://github.com/MaaAssistantArknights/maa-cli), [MaaFramework](https://github.com/MaaXYZ/MaaFramework), [PRTS Wiki](https://prts.wiki/), and [PRTS Plus](https://prts.plus/) contributors. Licensed under [AGPL-3.0-only](./LICENSE); see [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md).
