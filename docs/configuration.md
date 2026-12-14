# Configure once, reuse the same installation

If you already have `config/agent.toml`, keep using it. For a new setup, create
`config/` at the repository root and save [the example](./examples/agent.example.toml)
as `config/agent.toml`. Git ignores this local file. Point `cli`,
`data_dir`, and optionally `core_dir` at your existing installations. Keep the
resolved ADB path and device address in the maa-cli JSON/TOML connection profile.

```toml
cli = "maa"
profile = "default"
runtime_dir = ".runtime"
runs_dir = "data/runs"
account_data_dir = "data"
screenshot_mb = 1024
log_mb = 256
```

Source checkouts and editable installs keep settings, data and runtime files in
the checkout. Regular wheel installs use `%LOCALAPPDATA%\Maa-Agent` on Windows
and `$XDG_DATA_HOME/Maa-Agent` (default `~/.local/share/Maa-Agent`) elsewhere.
Set `MAA_AGENT_ROOT` in the environment before launching to choose another
private directory. Workers inherit its absolute path. `doctor` reports
`project_root` even if setup is incomplete.

If an older wheel stored local files in `site-packages`, stop active jobs and
back up your own configuration and data before upgrading. Copy only those
files to the chosen home. The tool leaves the old installation untouched.
Relative project settings resolve from this home. Existing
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
| MAA_AGENT_RESOURCE_DIR | Explicit resource tree override; otherwise the effective maa dir resource result |
| MAA_AGENT_RUNTIME_DIR | Temporary cache/log directory; default .runtime |
| MAA_AGENT_RUNS_DIR | Durable task directory; default data/runs |
| MAA_AGENT_ACCOUNT_DATA_DIR | Local account/catalog/copilot data root; default data |
| MAA_AGENT_SCREENSHOT_MB | Independent screenshot budget in MiB; default 1024 (1 GiB) |
| MAA_AGENT_LOG_MB | Independent diagnostic-log budget in MiB; default 256 |
| MAA_AGENT_MAX_OBSERVATIONS | Legacy value 0 still disables temporary image saving; positive automatic count caps are superseded by the screenshot budget |
| MAA_AGENT_CACHE_MB | Legacy alias for the log budget when LOG_MB is absent |

`gc --screenshot-mb N --log-mb N` selects independent one-time budgets.
`--max-mb` remains a legacy alias for the log budget. `--keep N` is an optional
manual image-count limit, separate from automatic capacity-based retention.
`gc` discovers the installed MAA debug directory from Settings; an explicit
`--maa-debug-dir PATH` also works. Configuration errors are reported alongside
the project-only cleanup scope so the actual coverage is visible.

## Profiles and ADB

For a new local profile, create `config/profiles/` at the repository root and
copy [the connection example](./examples/profile.json)
to `config/profiles/default.json` and replace `PATH_TO_ADB` and `PORT` with the
ADB executable path and emulator port. Keep an existing working profile in place.

JSON, YAML, YML, TOML format precedence matches maa-cli; convert a selected YAML
profile to JSON/TOML for this adapter. `connection.address` is preferred and legacy
`connection.device` remains accepted. ADB profiles are supported.

Use one installed ADB server for controllers sharing a device. `doctor` reports
the effective executable, profile, config/data directories, ADB, device, runtime
and durable run paths. Native `sync-account` / `raise-operator` also consume the
resolved profile's connection config and touch mode.

Controller ownership is shared across updated checkouts for the same OS user,
independently of runtime and account-data paths. The lock lives at `%LOCALAPPDATA%/Maa-Agent/locks/device.lock` on Windows. The no-argument
`device_lock()` API remains usable; each user runs one controller at a time.
Stop controllers from earlier versions before updating active copies.

The effective resource directory is resolved once per Settings instance. Vision,
map metadata, native Core and resource diagnostics use the same tree. Only a
missing primary overview index enables the legacy MaaResource index fallback.

`doctor --activity ID` displays resource_info (last_updated and activity) and
checks for the requested map prefix. It reports observable resource information
rather than guessing freshness from an arbitrary age threshold.
`sync-resources --from DIR` copies a previously updated local resource tree;
source and destination must be separate. Stop other device controllers first.

## Existing deployments

Keep existing local `config/profiles/default.json`, `.env`, `config/agent.toml`
and root launcher. The new tracked Windows launcher is `scripts/maa-agent.cmd`,
avoiding a collision with local root launchers when pulling this branch.
Original installation validation: maa-cli 0.7.5, MaaCore 6.20.1 (Windows),
MaaFramework 5.14.3. Native task support is decided by the installed
Core's parameter interface; it is separate from the CLI schema.

## Windows upstream compatibility check

CI targets the published Windows x64 combination maa-cli 0.7.8 / MaaCore 6.23.3.
It downloads upstream archives into the runner's temporary directory, checks
versions and resource discovery, loads the project's real Core API bindings,
and validates task parameters plus CLI `--dry-run` parsing. Device connection
and task execution remain disabled. CLI metadata refreshes use inert loopback
fixtures, independently of external hot-update availability.

This check keeps the external-runtime loading model: deployment versions still
come from the configured CLI executable and Core directory. It leaves installed
gameplay environments unchanged. Upstream licenses and README notices remain
applicable; original upstream binaries are retained only on the CI runner.
