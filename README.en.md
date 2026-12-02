<div align="center">

<img src="./logo.png" alt="Maa-Agent Logo" width="256" />

# Maa-Agent

**Adapt tactics autonomously; execute through a shared control layer.**

An Arknights agent toolkit built on maa-cli, MaaFramework, and the official MaaCore C API

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS-0078D4)
![Status](https://img.shields.io/badge/Status-Alpha-orange)
[![License](https://img.shields.io/badge/License-AGPL--3.0-blue)](./LICENSE)

[简体中文](./README.md) | **English**

[Quick Start](#quick-start) · [Workflows](./docs/workflows.md) · [Account & Training](./docs/training.md) · [Configuration](./docs/configuration.md) · [Agent Guide](./AGENTS.md)

</div>

## Overview

Maa-Agent gives any local terminal-capable agent a JSON CLI for observing Arknights, synchronizing account facts, adapting community strategies, running stage progressions, executing operator training plans, and verifying real battle outcomes:

- **Autonomous tactical adaptation**: your agent searches community strategies, evaluates roster ownership and training gaps, swaps operators, edits deployment/skill timing, and iterates from practice results.
- **Shared execution control**: the common runner enforces action validation, a shared device lock, full stage ID & difficulty verification, sanity/resource constraints, story handling, and settlement evidence checks.
- **Non-intrusive background control**: interactions go purely through ADB, MaaFramework, and the official MaaCore C API without touching desktop input or window focus.

> This fork builds on [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent) and retains its [AGPL-3.0-only](./LICENSE) license and upstream attribution.
>
> Status is **Alpha**. Original baseline validation used maa-cli 0.7.5 / MaaFramework 5.14.3 with MaaCore 6.20.1 (Windows) and 6.21.1 (macOS). New workflows and fixes include offline regression coverage; live recognition depends on your installed Core, resource version, account, and game screens.

## Key Enhancements in This Fork

Driven by security/usability review and field testing ([PR #1](https://github.com/Xenes-cyber/Maa-Agent/pull/1), [PR #2](https://github.com/Xenes-cyber/Maa-Agent/pull/2), [PR #3](https://github.com/Xenes-cyber/Maa-Agent/pull/3)):

1. **Editable strategy pipeline (`copilot search / fetch / lint / adapt`)**
   - Resolves internal stage IDs against installed MAA map resources, supports `--activity` / `--stage-id` to disambiguate reused event codes, and supports `--account KEY --owned-only` ownership filtering (including operator groups) while surfacing level, skill, mastery, and module gaps.
   - Keeps author requirements by default and records explicit adaptations when operators, actions, or difficulty are modified.
2. **Practice-to-real & mixed activity chains (`advance-stage` / `advance-chain`)**
   - Practices to three stars first, rechecks stage ID, difficulty, and sanity, then runs the real battle with sanity medicine and Originite Prime disabled.
   - Settlement dismissal polls for real return states across loading screens, post-battle story/LOG dialogs, and reward popups, with unified merged "Skip" button detection and official checkmark-icon confirmation.
   - Manifests can mix standard battles, direct-battle zero-cost tutorials (`zero_ap: true, formation: false` with magnified binary OCR for single-digit costs), and story-only entries (`type: story`).
   - Supports `--reuse-practice-formation` (verifies squad 4, member count, and complete names before skipping real-battle team rebuild), plus `run-copilot --sync`, `--from-formation`, and `--skip-story`.
3. **Account synchronization & verified training (`sync-account` / `raise-operator`)**
   - Scans `OperBox` and `Depot` through installed MaaCore in an isolated worker, preserving confirmed skills, masteries, and modules and refreshing the account summary `README.md`.
   - Executes single or batch training plans via official `OperProgress` for promotion/skills/mastery (distinguishing `PrerequisiteTraining` started vs. verified completion) and identity/target-verified screen steps for levels and modules.
   - Preserves user-maintained `raising-plan.md`; execution snapshots go to `data/runs/<run_id>/plan.json` and `last-training-plan.json`.
4. **Unified configuration, resource diagnostics & local sync**
   - Project-level `config/agent.toml` and `.env` (environment variables retain highest precedence).
   - Consistently uses the effective `maa dir resource` directory (falling back to legacy indices only when the primary index is missing).
   - Adds `doctor --activity ID`, `sync-resources --from DIR`, process path reporting on device-lock conflicts, and homepage sanity parsing.
5. **Clean storage layering & independent quotas**
   - Separates long-lived rules/docs, config/templates, account/strategy/run data (`data/`), and disposable caches (`.runtime/`).
   - Independent oldest-first quotas: **1 GiB** (1024 MiB) for screenshots and **256 MiB** for diagnostic logs, with 8 MiB segmented task logs, periodic maintenance, active-file protection, and durable retention of requests, results, and completion callbacks.

## Quick Start

### 1. Prerequisites

Install Python 3.11+, an emulator with Arknights logged in, ADB, official [maa-cli](https://github.com/MaaAssistantArknights/maa-cli), and MAA Core resources. Configure a `default` JSON/TOML connection profile for `maa-cli`.

### 2. Install and Diagnose

**Windows**:

```powershell
git clone https://github.com/Xenes-cyber/Maa-Agent.git
cd Maa-Agent
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .
.venv\Scripts\python.exe -m maa_agent doctor
.venv\Scripts\python.exe -m maa_agent observe --full
```

**macOS (Apple Silicon + MuMu)** — see [macOS deployment](./docs/macos.md):

```bash
bash scripts/setup_macos.sh
.venv/bin/python -m maa_agent doctor
.venv/bin/python -m maa_agent observe --full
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
| `doctor [--observe] [--activity ID]` | Check settings, resources, activity maps, ADB, and dependencies |
| `sync-resources --from DIR` | Copy an updated local MAA resource tree into the effective CLI resource dir |
| `setup-macos [--address ADDRESS]` | Discover macOS MuMu and create a profile without overwriting existing config |
| `observe [--full] [--no-save]` / `verify` | Capture page state / verify settlement or annihilation kill counts |
| `home` / `stage CODE` | Return home / open a stage in the current chapter |
| `annihilation --expected-stage NAME` | Navigate to and verify an annihilation stage |
| `copilot search/fetch/lint/adapt` | Search (with activity & ownership filters), fetch, lint, and adapt strategies |
| `advance-stage CODE FILE` / `advance-chain FILE` | Practice-to-real single stage or mixed manifest progression |
| `run-copilot FILE --expected-stage CODE [--sync]` | Low-level strategy runner with `--sync`, `--from-formation`, `--skip-story` |
| `poll RUN_ID [--observe]` / `cancel RUN_ID` | Inspect run status & recovery evidence / request worker stop |
| `exit-battle [--run-id RUN_ID] [--expected-stage CODE]` | Stop executor, abandon combat, and verify stage return |
| `resume --parent RUN_ID --actions FILE` | Continue battle actions after an executor stop |
| `sync-account [--account KEY] [--refresh-catalog]` | Scan operators and depot via installed MaaCore |
| `raise-operator PLAN [--account KEY]` | Execute native `OperProgress` or identity-verified screen training plans |
| `ui shot\|clickword\|click\|swipe ...` | Shared-lock game UI actions in normalized 1280×720 coordinates |
| `gc [--apply] [--screenshot-mb N] [--log-mb N]` | Preview or apply independent screenshot and log retention budgets |

## Storage Layout & Compatibility

```text
maa_agent/             Core Python package and CLI
.agents/rules/         Long-lived shared agent rules
docs/                  User guides, configuration, and generalized field lessons
config/                Config templates (local agent.toml & profiles stay ignored)
tasks/                 Reusable MAA task templates
scripts/               Windows/macOS wrappers and roster helper scripts
data/accounts/         Local account facts (roster, depot, raising-plan.md, etc.)
data/copilots/         Downloaded and adapted strategies
data/runs/             Durable task requests, results, callbacks, and key captures
.runtime/              Disposable observations, logs, and model cache
```

- **Independent budgets**: screenshots default to **1 GiB** (1024 MiB) and logs default to **256 MiB**, trimmed oldest-first. Managed logs segment at up to 8 MiB, active files are protected, and `screenshot_available` / `events_truncated` report retention status.
- **Preservation & legacy compatibility**: user-maintained `raising-plan.md`, account data, strategies, models, requests, results, and essential `completion_events` remain intact. Legacy `.runtime/runs` IDs remain supported by `poll`, `cancel`, and `resume`.

## Documentation

- [AGENTS.md](./AGENTS.md) — Agent operating guide
- [docs/workflows.md](./docs/workflows.md) — Strategy adaptation, progression chains, and cache workflows
- [docs/configuration.md](./docs/configuration.md) — Settings precedence, profiles, and resource resolution
- [docs/onboarding.md](./docs/onboarding.md) — Account synchronization and legacy scan import
- [docs/training.md](./docs/training.md) — Native and screen-verified operator training plans
- [docs/local-update.md](./docs/local-update.md) — Updating existing local checkouts with hotfixes
- [docs/lessons.md](./docs/lessons.md) — Generalized field recognition and control lessons
- [docs/battle-exit.md](./docs/battle-exit.md) — Verified combat exit flow
- [docs/copilot-actions.md](./docs/copilot-actions.md) — Supported action schema
- [docs/macos.md](./docs/macos.md) — macOS Apple Silicon + MuMu guide

## Validation & License

```powershell
python -m unittest discover -s tests -v
```

Offline unit tests use the Python standard library and mocks (115 passing, 2 POSIX-only skipped on Windows). Live emulator behavior should be verified against your installed Core and resources. Primary documentation is maintained in Simplified Chinese ([README.md](./README.md)).

Thanks to [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent), [MAA](https://github.com/MaaAssistantArknights/MaaAssistantArknights), [maa-cli](https://github.com/MaaAssistantArknights/maa-cli), [MaaFramework](https://github.com/MaaXYZ/MaaFramework), [PRTS Wiki](https://prts.wiki/), and [PRTS Plus](https://prts.plus/) contributors. Licensed under [AGPL-3.0-only](./LICENSE); see [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md).
