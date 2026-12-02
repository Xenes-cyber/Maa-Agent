# Maa-Agent

**Adapt tactics autonomously; execute through a shared control layer.**

[简体中文](README.md) · [Agent guide](AGENTS.md) · [Workflows](docs/workflows.md)

This fork builds on [TURLEing/Maa-Agent](https://github.com/TURLEing/Maa-Agent)
and retains its AGPL-3.0-only license. An external agent selects and edits
Arknights strategies; maa-cli, MaaFramework and the official MaaCore C API
provide local execution. ADB interactions leave desktop focus alone.

## Start with your installed tools

```powershell
git clone https://github.com/Xenes-cyber/Maa-Agent.git
cd Maa-Agent
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .
.venv\Scripts\python.exe -m maa_agent doctor
.venv\Scripts\python.exe -m maa_agent observe --full
```

Reuse existing Python, maa-cli, MAA resources and ADB installations. Keep local
profiles and launchers. Project settings can live in the ignored
`config/agent.toml` or `.env`; environment overrides retain priority.
See [configuration](docs/configuration.md) and [macOS deployment](docs/macos.md).

## Strategy workflows

- `copilot search CODE`: resolve installed map IDs and filter candidates.
- `copilot fetch ID --output FILE`: download full actions into a new local file.
- `copilot lint FILE`: validate actions and inspect requirements/timing warnings.
- `copilot adapt FILE --output NEW`: replace operators/actions or explicitly
  adjust requirements and difficulty, retaining an adaptation record.
- `advance-stage CODE FILE`: practice to three stars, recheck the stage and
  sanity, execute the real battle and verify settlement.
- `advance-chain MANIFEST`: run a local stage/file list with one vision session.
- Activity/stage-ID selectors distinguish reused display codes. Account ownership
  filtering retains requirement differences for agent-led adaptation.
- Chains accept story-only entries and direct-battle zero-cost tutorials. Settlement
  dismissal waits for loading, story and reward transitions.
- Optional practice formation reuse verifies squad 4, member count and names.
- `run-copilot FILE --expected-stage CODE --sync`: preserve the original entry
  point while keeping the worker in the foreground on short-lived Windows hosts.

Tactical adaptation stays autonomous within the user's goals. Execution validates
actions, uses a shared device lock and recognizes complete stage IDs.
Medicine and stone use remain disabled; normal sanity and training materials are
consumed according to the requested task. See [workflow options](docs/workflows.md).

## Account and training

`sync-account --account KEY` scans OperBox and Depot through installed MaaCore,
merges complete observations and preserves confirmed skills/masteries/modules.
`raise-operator PLAN --account KEY` executes single or batch explicit training
goals. Native promotion/skills/mastery use OperProgress; levels/modules use
identity-checked screen steps. Pending mastery is reported separately from a
verified target. See [account setup](docs/onboarding.md) and [training](docs/training.md).

## Storage and compatibility

- Source/rules/docs/templates are maintained in GitHub.
- Local machine settings remain ignored.
- Account facts and training plans live in `data/accounts/KEY`.
- Downloaded/adapted strategies live in `data/copilots`.
- Durable run results and completion facts live in `data/runs`; picture files participate in screenshot retention.
- Temporary images and rotated framework logs live in `.runtime`.

`observe --no-save` supports transient observation. Screenshots have a separate
1 GiB budget and logs have a 256 MiB budget, both trimmed oldest first.
Use `gc --apply --screenshot-mb 1024 --log-mb 256` to apply explicit budgets.
Task output is segmented at up to 8 MiB per file; active files are protected and
external native current logs retain their own rotation behavior. Completed task
records and essential callbacks survive diagnostic-log expiry. User-maintained
`raising-plan.md` stays intact; execution snapshots use `last-training-plan.json`.
Existing `poll`, `cancel`, `resume` and
legacy `.runtime/runs` remain supported. Keep legacy business scripts during
the transition to formal commands.

## Validation and license

The original Windows validation used maa-cli 0.7.5 / MaaCore 6.20.1 /
MaaFramework 5.14.3; original macOS Core validation used 6.21.1.
New workflows have offline control-flow checks; live behavior depends on the
installed Core, resources, account and recognized game page.

```powershell
python -m unittest discover -s tests -v
```

Thanks to the original project and MAA ecosystem contributors.
See [LICENSE](LICENSE) and [third-party notices](THIRD_PARTY_NOTICES.md).
