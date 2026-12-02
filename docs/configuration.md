# Configure once, reuse the same installation

Copy `config/agent.example.toml` to the ignored `config/agent.toml`. Point `cli`,
`data_dir`, and optionally `core_dir` at your existing installations. Keep the
resolved ADB path and device address in the maa-cli JSON/TOML connection profile.

```toml
cli = "maa"
profile = "default"
runtime_dir = ".runtime"
runs_dir = "data/runs"
account_data_dir = "data"
max_observations = 200
cache_mb = 256
```

Relative project settings resolve from the checkout root. Existing
`MAA_AGENT_CONFIG_DIR` and `MAA_AGENT_DATA_DIR` environment paths keep their original
interpretation. `MAA_AGENT_SETTINGS` selects another TOML settings file.
The ignored project `.env` also accepts `MAA_AGENT_*` entries as literal data.

## Precedence

1. Process `MAA_AGENT_*` environment overrides.
2. Native `MAA_CONFIG_DIR` / `MAA_DATA_DIR` environment values for CLI directories.
3. Project `config/agent.toml`, followed by `.env` entries.
4. Existing project `config/profiles/` for profiles; otherwise `maa dir config`.
   Data uses `maa dir data`. Executable discovery continues to use PATH and the
   existing Windows maa-cli installation location.

Agent config/data overrides reach child processes as native `MAA_CONFIG_DIR` and
`MAA_DATA_DIR`, so observation and execution share the same resources.

| Environment variable | Meaning |
| --- | --- |
| MAA_AGENT_CLI | Installed maa / maa.exe |
| MAA_AGENT_CONFIG_DIR | Directory containing profiles/PROFILE.json or .toml |
| MAA_AGENT_PROFILE | Profile name; default default |
| MAA_AGENT_DATA_DIR | MAA data directory containing resource/ |
| MAA_AGENT_CORE_DIR | Installed MaaCore library directory; default MAA data/lib |
| MAA_AGENT_RUNTIME_DIR | Temporary cache/log directory; default .runtime |
| MAA_AGENT_RUNS_DIR | Durable task directory; default data/runs |
| MAA_AGENT_ACCOUNT_DATA_DIR | Local account/catalog/copilot data root; default data |
| MAA_AGENT_MAX_OBSERVATIONS | Retained temporary image/JSON pairs; default 200 |
| MAA_AGENT_CACHE_MB | Observation and rotated framework log budget; default 256 |

## Profiles and ADB

JSON, YAML, YML, TOML format precedence matches maa-cli; convert a selected YAML
profile to JSON/TOML for this adapter. `connection.address` is preferred and legacy
`connection.device` remains accepted. ADB/MuMuPro presets are supported.

Use one installed ADB server for controllers sharing a device. `doctor` reports
the effective executable, profile, config/data directories, ADB, device, runtime
and durable run paths. Native `sync-account` / `raise-operator` also consume the
resolved profile's connection config and touch mode.

## Existing deployments

Keep existing local `config/profiles/default.json`, `.env`, `config/agent.toml`
and root launcher. The new tracked Windows launcher is `scripts/maa-agent.cmd`,
avoiding a collision with local root launchers when pulling this branch.
Original installation validation: maa-cli 0.7.5, MaaCore 6.20.1 (Windows) /
6.21.1 (macOS), MaaFramework 5.14.3. Native task support is decided by the installed
Core's parameter interface; it is separate from the CLI schema.