<div align="center">

<img src="./logo.png" alt="Maa-Agent Logo" width="256" />

# Maa-Agent

A local Windows toolkit for AI agents to play Arknights—clearing stages, farming materials, hosting long roguelike runs, collecting dailies, and training operators.

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows-0078D4)
[![Windows CI](https://github.com/Xenes-cyber/Maa-Agent/actions/workflows/tests.yml/badge.svg)](https://github.com/Xenes-cyber/Maa-Agent/actions/workflows/tests.yml)
![Status](https://img.shields.io/badge/Status-Alpha-orange)
[![License](https://img.shields.io/badge/License-AGPL--3.0-blue)](./LICENSE)

[简体中文](./README.md) | **English**

[Getting Started](#getting-started) · [What It Does](#what-it-does) · [Advanced & Manual Reference](#advanced--manual-reference) · [Docs](#docs) · [Agent Guide](./AGENTS.md)

</div>

## About

Asking a local AI agent like Codex or Claude Code to play Arknights by clicking raw screenshots is slow and error-prone.

Maa-Agent wraps official MAA Core, MaaFramework, and `maa-cli` into a local JSON toolkit and ready-to-install Agent Skills:

- **Your AI makes the calls**: inspect your roster and depot, look up stage and enemy intel, pick and tweak strategies for your account, monitor long runs, and review failure screenshots and logs when something goes wrong.
- **The tool does the heavy lifting**: validate strategies, verify the exact stage, control the emulator in the background over ADB/MaaFramework/MaaCore, skip stories, and check real settlement screens without touching your mouse or keyboard.
- **Always inspectable, always stoppable**: screen checks run over a read-only connection even while long jobs are active, and every run is saved locally so a fresh chat session can check progress or wrap things up cleanly.

> Maintained as a fork of [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent) under [AGPL-3.0-only](./LICENSE) with original attribution preserved.
>
> Still in **Alpha**, focused on **Windows + MuMu Emulator (CN)** (tested live with maa-cli 0.7.5, MaaCore 6.20.1, and MaaFramework 5.14.3; CI also checks offline compatibility against Windows Core 6.23.3 and maa-cli 0.7.8). Actual recognition and native task behavior depend on your installed Core, game resources, and screens.

## Getting Started

No terminal experience needed—you don't have to type any commands yourself. Just hand one short prompt to your AI agent.

### 1. What you need ready

1. **A Windows PC with an emulator + Arknights logged in** (such as MuMu Emulator, sitting on the game homepage).
2. **A local AI client that can run tools on your machine** (such as Codex or Claude Code—it uses your existing client model and needs no extra API key).

### 2. Copy and send this prompt to your AI

Paste the block below directly into your AI client. It will download the repo, set up the runtime, connect to your emulator, install the bundled skills, verify screen reading, and run your first account sync:

```text
Please install https://github.com/Xenes-cyber/Maa-Agent on this Windows PC so I can use it right away.
Read the repository guides, check and set up everything needed (runtime environment, emulator connection, dependencies, and bundled skills), test that you can read the game screen, and sync my Arknights account currently logged in on the homepage.
If anything is missing or needs me to download a file, open the emulator, or approve a permission, explain it in plain language. Let me know once everything is ready to use.
```

### 3. Once it's ready, just talk to your AI

No need to memorize commands—just tell your AI what you want done:

- **Find a strategy and clear a stage**: *"Find a 4-3 strategy that fits my roster, swap operators or adjust timing if needed, record battle frames, practice to 3 stars first, then run the real stage without using sanity potions or Originite Prime."*
- **Push an event or chapter**: *"Clear the normal stages of this event in order, including story and tutorial stages, and stop to report if any stage fails."*
- **Collect dailies**: *"Run my daily harvest (recruit, base, credit store, and awards) without farming stages."*
- **Farm chips or materials**: *"Auto-deploy PR-D-1 four times with no sanity potions or Originite Prime, and tell me how many runs actually finished."*
- **Host a background roguelike run**: *"Continue my current JieGarden roguelike run in the background and stop right after this exploration finishes."*
- **Train operators**: *"Level Shamare to 60, promote her to Elite 1, raise her skill to 7, and update my local account record afterward."*

> When the repo gets updated later, just ask your AI to *"update my local Maa-Agent and bundled skills while keeping my local data and config"* following the [local update guide](./docs/local-update.md).

## What It Does

### Search Strategies, Check Map Intel, Adapt, and Push Chains

- **Roster-aware & keyword strategy search**: search PRTS strategies by stage, event, difficulty, and keywords. Summons and devices are recognized so they aren't counted as missing operators, and results are grouped into five account bands—ready, needs checking, needs training, borrow candidate, and missing—while operator groups prefer already-verified matches.
- **Stage, enemy, and range intel before editing**: sync local game tables to inspect tiles, routes, waves, and enemy stats, and lint tile placement, facing, and range coverage before running. Editing strategies (swapping operators, tuning actions, camera moves, or screen inputs) leaves originals untouched, rejects zero-match replacements instead of silently doing nothing, and can strip author training requirements into a separate practice copy.
- **Practice first, squad reuse, and resumable chains**:
  - Single-stage runs practice until 3 stars are confirmed, then recheck stage, difficulty, and sanity before the real clear; squad 4 (including custom squad names) can be reused right after a practice win when verified, falling back to a rebuild if unsure.
  - Mixed chain manifests combine regular battles, zero-cost tutorial battles, and story-only entries (with per-stage story timeouts) and can resume right from any specific stage after fixing a strategy.
  - Archived Terminal events separate login from screen-checked navigation; settlement waits out loading screens, clears reward popups, skips stories, and defers pre-battle video download prompts.

### Background Roguelike Hosting, Cross-Day Recovery, Dailies, and Farming

- **Cross-session roguelike hosting**: long roguelike runs can be hosted via Windows Task Scheduler so they keep running even after closing the terminal or switching to a new AI chat. Any new session can check process liveness, real in-game progress, settled run counts, and current logs; when you want to wrap up, request a stop right after the current run settles so you don't waste an exploration in progress. Finished, errored, or stalled tasks unregister themselves automatically.
- **Stall watchdog & cross-day recovery**: long runs track genuine native progress events rather than log timestamps. If the game stays stuck on the same target without real progress (default: 30 repeats over 90 seconds, configurable), the runner stops cleanly, saves evidence, and keeps the current exploration intact. When daily reset sync dialogs, event announcements, or daily supply popups appear, the recovery flow clears verified popups and resumes the saved run while blocking new runs and abandon paths.
- **Opt-in single-run Boss overrides (off by default)**: generate a temporary Boss override candidate from the actual Elite 2 operators, skills, and ranges in your current exploration without touching installed resources; only loaded when explicitly enabled for a single test run.
- **One-step daily harvest**: collect recruitment, base (leaving the training room alone), credit store (credit fight off), and awards in one run, preferring your local daily config with before/after homepage summaries and unified run archiving.
- **Native auto-deploy farming**: hand repeatable chip and material stages to official MaaCore with max runs, consecutive series, and multi-item drop targets (stop on first target met), keeping sanity potions, Originite Prime, and drop uploads off while reporting executor status and goal completion separately.

### Account Sync, Dynamic Screen Inspection, Currency Guard, and Training

- **Roster, depot, and fresh operator metadata**: scan owned operators and depot items via installed MaaCore while preserving manually verified skills, masteries, and modules. Static character metadata refreshes periodically (default 7 days), backfilling new operators' classes, branches, and level caps and flagging special free-training operators like JieGarden specials. Homepage sanity, LMD, Originite Prime, and Orundum readings include wide-box and local re-reads to handle clipped 3-digit numbers, icon overlaps, and plus buttons.
- **Batch & dynamic UI inspection**: run fixed multi-step screen checks in one session (with compact output that keeps full OCR only on the final frame, plus conditional steps and waits), or open a single-connection interactive JSONL session to inspect text/color regions (pixel-only color lookups skip OCR), join split same-row words, tolerate button punctuation, and write verified details back to your local account.
- **Precision currency reconciliation**: enable currency guard to keep exact homepage Originite Prime and Orundum readings alongside rounded depot numbers. Full account scans reconcile automatically, setting a stop marker on unexplained decreases until you review and acknowledge.
- **Exact leveling & batch training**:
  - Level a specific operator to max or an exact target level: locates the operator natively, verifies the full name, scrolls to the exact target level, and confirms before spending.
  - Promotions, skills, and masteries run through official native `OperProgress` (pure-native batches share one foreground session and halt on error or cancel), and plans can combine promotion with a top-level target level. Starting a mastery room records it as in-progress and confirmed promotions reset level to 1. Account sync, manual records, and training share an account-level lock while leaving your hand-written `raising-plan.md` untouched.

### Failure Evidence, Log Review, and Hands-Off Reliability

- **Instant capture & time-window log review**: errors across progression, dailies, roguelike, and training immediately capture a frame over a separate read-only connection alongside recent MAA screenshots. Transient captures on runs that still succeed are separated into diagnostic evidence while real failures go into primary evidence. Read-only log analysis inspects current and rotated logs by date/time window without touching the emulator, and low-frequency battle frame recording lets you sample frames across any interval.
- **Task discovery & explicit archiving**: any fresh session can list active and recent run IDs (including background daemons) to poll, cancel, exit combat, or resume actions, and explicitly archive confirmed old runs without deleting their original results or logs.
- **Bundled Skills & conflict safety**: includes 5 scenario-scoped Agent Skills (supporting in-place upgrades that keep extra local files), optional Claude/Codex permission templates, and semantic exit codes. Local checkouts share one device lock and report exact competing MAA process PIDs and paths; screenshots cap at **1 GiB** and logs at **256 MiB** by default (oldest trimmed first, active logs and saved account/strategy/run records untouched).

## Advanced & Manual Reference

If you let your AI handle everything, you can skip the collapsible sections below. Expand them whenever you want to troubleshoot manually, script workflows, or inspect the underlying CLI.

<details>
<summary>Manual setup, account sync, and Skills installation</summary>

1. On Windows, prepare **Python 3.11+** (tested on 3.11 / 3.12 / 3.13), **Emulator + logged-in Arknights**, **ADB**, official **[maa-cli](https://github.com/MaaAssistantArknights/maa-cli)**, and **MAA Core resources** with a working `default` profile (JSON or TOML).
2. Clone, install, and run diagnostics in PowerShell:

```powershell
git clone https://github.com/Xenes-cyber/Maa-Agent.git
cd Maa-Agent
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .
.venv\Scripts\python.exe -m maa_agent doctor
.venv\Scripts\python.exe -m maa_agent observe --full
```

3. From the Arknights homepage, run your first account sync:

```powershell
.venv\Scripts\python.exe -m maa_agent sync-account --account current
```

4. Install the 5 bundled Agent Skills (and optionally export permission templates):

```powershell
# Codex user skills directory (use "$HOME/.claude/skills" for Claude Code; append --update when upgrading)
.venv\Scripts\python.exe scripts\install_skills.py --target "$HOME/.agents/skills"

# Optional: export Claude / Codex command permission templates (review before merging)
.venv\Scripts\python.exe -m maa_agent policy export --output .runtime/harness-policy
```

- Copy [config/agent.example.toml](./config/agent.example.toml) to `config/agent.toml` to customize paths, cache caps, metadata refresh intervals, or watchdog thresholds (ignored by Git; see [configuration](./docs/configuration.md)).
- A Windows wrapper is at [scripts/maa-agent.cmd](./scripts/maa-agent.cmd); without Skills, simply point your AI to [AGENTS.md](./AGENTS.md).

</details>

<details>
<summary>Common CLI examples (progression, roguelike, dailies, farming, UI, training)</summary>

```powershell
# Sync game tables, inspect stage intel, search/adapt/lint strategies, and review battle frames
python -m maa_agent intel sync
python -m maa_agent intel stage 4-3
python -m maa_agent copilot search 4-3 --keyword "模组" --account current --owned-only
python -m maa_agent copilot fetch 91713 --output data/copilots/4-3-original.json
python -m maa_agent copilot lint data/copilots/4-3-original.json --intel data/game-data/intel/main_04-03.json
python -m maa_agent copilot adapt data/copilots/4-3-original.json --output data/copilots/4-3-adapted.json --replace "克洛丝=能天使" --note "Adapted for current roster"
python -m maa_agent copilot strip data/copilots/4-3-original.json --output data/copilots/4-3-practice.json
python -m maa_agent advance-stage 4-3 data/copilots/4-3-adapted.json --record-frames 5 --reuse-practice-formation
python -m maa_agent why RUN_ID
python -m maa_agent review-battle-frames RUN_ID --since 30 --until 120 --limit 8

# Mixed chains, resuming from a stage, and archived event navigation
python -m maa_agent advance-chain data/plans/act56side.json
python -m maa_agent advance-chain data/plans/act56side.json --from CODE
python -m maa_agent navigate OF-1 --event "火蓝之心" --startup

# Background roguelike hosting, status, settlement-boundary stop, recovery, and boss candidate
python -m maa_agent daemon start examples/roguelike-jiegarden.json --resume
python -m maa_agent daemon list --active
python -m maa_agent daemon status RUN_ID
python -m maa_agent daemon stop RUN_ID --after-current
python -m maa_agent recover --goal resume
python -m maa_agent boss-override prepare data/plans/current-boss-roster.json --output data/boss-candidates/current

# Daily harvest, native farming, task discovery, and explicit archiving
python -m maa_agent daily
python -m maa_agent fight PR-D-1 --times 4
python -m maa_agent farm 1-7 --times 12 --series 0 --drops 30012=6
python -m maa_agent runs --active
python -m maa_agent runs archive RUN_ID --reason "confirmed historical interruption"

# Batch/dynamic UI inspection, recording details, exact leveling, batch training, and currency guard
python -m maa_agent ui batch data/plans/inspect-steps.json --compact
python -u -m maa_agent ui session --stop-on-error
python -m maa_agent record-operator "OperatorName" --facts data/plans/observed-details.json --evidence .runtime/observations/recent.json --account current
python -m maa_agent level-operator 巫恋 --to 60 --account current
python -m maa_agent raise-operator data/plans/fang.json --account current
python -m maa_agent guard record --account current
python -m maa_agent guard status

# Event map check, local MAA resource sync, and cache cleanup
python -m maa_agent doctor --activity act56side
python -m maa_agent sync-resources --from "<path-to-MAA>\resource"
python -m maa_agent gc
python -m maa_agent gc --apply --screenshot-mb 1024 --log-mb 256
```

</details>

<details>
<summary>Command reference (run <code>python -m maa_agent --help</code> for full flags)</summary>

| Command | What it does |
| --- | --- |
| `doctor [--observe] [--activity ID]` | Check config, resources, event maps, ADB paths, and device connection |
| `sync-resources --from DIR` | Copy an updated local MAA resource directory into the active resource path |
| `observe [--full] [--no-save]` / `verify` | Read-only screenshot & recognition / check clear stars or annihilation kills |
| `home` / `stage CODE` / `navigate CODE` | Return home / open a stage in current chapter / navigate archived events |
| `annihilation --expected-stage NAME` | Navigate to and verify an annihilation stage |
| `copilot search/fetch/lint/adapt/strip` | Search (activity/difficulty/keyword/roster bands), fetch, intel-lint, edit, and strip requirements |
| `intel sync` / `intel stage CODE` | Sync game tables and build local map, route, enemy, and range intel |
| `advance-stage CODE FILE` / `advance-chain FILE [--from CODE]` | Single stage or manifest chain (practice-first, tutorials, story-only, squad reuse, resume from stage, frames, navigation) |
| `run-copilot FILE --expected-stage CODE [--sync]` | Low-level strategy runner (`--sync`, `--from-formation`, `--skip-story`, `--record-frames`, `--activity`, `--stage-id`, `--difficulty`) |
| `daemon start/stop/status/list` / `roguelike` | Cross-session Windows Task Scheduler hosting, stall watchdog, preserved-run resume, settlement-boundary stop |
| `recover --goal resume\|home` | Handle verified cross-day sync, announcement, daily supply, and finished-exploration recovery |
| `boss-override prepare FILE --output DIR` | Generate a disabled-by-default single-exploration Boss candidate from current run facts |
| `daily [FILE]` | Native daily harvest (recruit, base, credit store, awards) with home summaries and unified archiving |
| `fight STAGE --times N` / `farm ...` | Native auto-deploy farming (`--series`, `--drops`; no potions or stones) |
| `runs [--kind KIND] [--active] [--limit N]` / `runs archive RUN_ID` | Discover saved task IDs / explicitly archive old history while preserving original records and logs |
| `poll RUN_ID [--observe]` / `cancel RUN_ID` | Check task progress, failure evidence, and frames / cancel a running task |
| `exit-battle [--run-id RUN_ID] [--expected-stage CODE]` | Stop executor, retreat from combat, and verify return to the stage screen |
| `resume --parent RUN_ID --actions FILE` | Continue battle actions after an executor stop |
| `why [RUN_ID]` / `review-battle-frames RUN_ID` | Read-only current/rotated log fact extraction (with date/time window) / sample saved battle frames |
| `sync-account [--account KEY] [--refresh-catalog]` | Scan owned operators, depot, and refreshed static metadata with special-training reminders and precise home currency |
| `record-operator NAME --facts FILE --evidence PATH` | Save verified skills, masteries, and modules into local account files |
| `level-operator NAME --to max\|N` | Select an operator natively and verify the exact target level before spending |
| `raise-operator PLAN [--account KEY]` | Run single/batch `OperProgress` (with optional top-level `level`) or screen-verified training plans |
| `guard record/check/status/acknowledge` | Reconcile exact homepage Originite Prime / Orundum across full account scans |
| `ui shot\|clickword\|click\|swipe\|batch\|session` | Read-only shot, single input with `--wait`, `--compact`/`when` batches, and single-connection JSONL sessions |
| `policy export --output DIR` | Export Claude / Codex command permission templates |
| `gc [--apply] [--screenshot-mb N] [--log-mb N]` | Preview or trim screenshots and logs under independent budgets |

</details>

<details>
<summary>Folder layout and offline tests</summary>

```text
maa_agent/             Core Python package and CLI (tracked)
.agents/rules/         Shared agent rules (tracked)
skills/                5 scenario-scoped standard Agent Skills (tracked)
docs/                  Guides and field notes (tracked)
config/                Config templates (local agent.toml & profiles stay ignored)
tasks/                 Reusable MAA task templates (tracked)
examples/              Example config, training, and roguelike task files (tracked)
scripts/               Windows wrapper, skill installer, roster helpers, and offline checks

data/                  Local data (ignored by Git)
  accounts/            Roster, depot, and your own raising-plan.md
  copilots/            Downloaded and edited strategies
  game-data/           Synced ArknightsGameData tables and stage intel
  runs/                Task requests, results, failure evidence, frames, archives, and key captures

.runtime/              Temporary cache (trimmed automatically; safe to clear when idle)
```

Screenshots cap at **1 GiB** and logs at **256 MiB** by default (oldest removed first, active files untouched). Account files, strategies, game tables, models, task requests, and results stay intact. Legacy `.runtime/runs` IDs still work with `poll`, `cancel`, and `resume`.

Run offline unit tests and the SDK check (no emulator or game interaction):

```powershell
python -m unittest discover -s tests -v
python scripts/check_sdk.py
```

</details>

## Docs

- [AGENTS.md](./AGENTS.md) — Agent operating guide
- [docs/agent-integration.md](./docs/agent-integration.md) — Skills setup/upgrades, exit codes, and Claude / Codex permission templates
- [docs/field-workflows.md](./docs/field-workflows.md) — Cross-session roguelike hosting, exact leveling, compact batches, and precise currency guard
- [docs/long-run-and-ui.md](./docs/long-run-and-ui.md) — Task discovery/archiving, daily harvest, stall watchdog, cross-day recovery, JSONL UI, and Boss overrides
- [docs/workflows.md](./docs/workflows.md) — Strategy adaptation, resumable progression chains, and cache workflows
- [docs/battle-analysis.md](./docs/battle-analysis.md) — Failure evidence, `why` log facts, battle frames, map intel, navigation, and currency guard
- [docs/farming-and-inspection.md](./docs/farming-and-inspection.md) — Native farming, batch inspection, and detail recording
- [docs/training.md](./docs/training.md) — Native `OperProgress` batch sessions and screen-step training
- [docs/configuration.md](./docs/configuration.md) — Settings precedence, profiles, and resource resolution
- [docs/onboarding.md](./docs/onboarding.md) — Account sync and legacy scan import
- [docs/local-update.md](./docs/local-update.md) — Updating existing local checkouts with custom edits
- [docs/lessons.md](./docs/lessons.md) — Field notes on screen recognition and control
- [docs/battle-exit.md](./docs/battle-exit.md) — Combat exit flow
- [docs/copilot-actions.md](./docs/copilot-actions.md) — Supported action schema (including `MoveCamera`)

## Credits & License

Windows CI runs **294 offline unit tests** on Python 3.11 / 3.12 / 3.13, Ruff `E9/F` static checks, an offline MaaFramework SDK check, and a Windows Core 6.23.3 / maa-cli 0.7.8 compatibility check (also triggerable manually from Actions). Live emulator and native Core runs still need local testing. Simplified Chinese ([README.md](./README.md)) is the primary documentation.

Thanks to [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent), [MAA](https://github.com/MaaAssistantArknights/MaaAssistantArknights), [maa-cli](https://github.com/MaaAssistantArknights/maa-cli), [MaaFramework](https://github.com/MaaXYZ/MaaFramework), [PRTS Wiki](https://prts.wiki/), [PRTS Plus](https://prts.plus/), and [ArknightsGameData](https://github.com/Kengxxiao/ArknightsGameData) contributors. Battle review, intel, skills, and navigation designs also draw inspiration from [MaaPilot](https://github.com/mansicer/MaaPilot), [arknights-auto-try](https://github.com/github19155/arknights-auto-try), and [MAA-PRTS](https://github.com/OriginiumLab/MAA-PRTS). Licensed under [AGPL-3.0-only](./LICENSE); see [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md).
