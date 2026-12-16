# Configure once, reuse the same installation

## First run

Keep existing working settings. If maa-cli is missing on Windows x64, run
`maa-agent setup --install-cli`. To use a downloaded copy, pass
`--cli-archive PATH` with [the official v0.7.8 Windows x64 ZIP](https://github.com/MaaAssistantArknights/maa-cli/releases/tag/v0.7.8).
Both routes verify SHA-256 `46031656d7455f92a77396fe6119483c45d1f2472443b29f7cff89b29a720ceb`
before installing `maa.exe` and its license notices under `data/tools/maa-cli-0.7.8`.
This explicit step never overwrites an installation, runs the binary, edits PATH
or installs Core resources.

Once maa-cli is available, run
`maa-agent setup --detect`. It checks local Windows installation paths, running
ADB processes and supported MuMu instance metadata. It can list devices on a
running ADB service. It sends no game input and writes no configuration.

Check `selected`, `missing`, `ambiguous` and `warnings` even when the command
succeeds. Verify the target address in the emulator. If `can_write` is true,
`maa-agent setup --write` repeats discovery and creates `config/agent.toml` and
`config/profiles/default.json`. Pass the same explicit choices to both commands
to pin a specific instance. Replace these example paths and the address first.

```powershell
maa-agent setup --detect --cli "C:\Tools\maa.exe" --adb "D:\MuMu\adb.exe" --address 127.0.0.1:16384 --maa-dir "D:\MAA"
maa-agent setup --write --cli "C:\Tools\maa.exe" --adb "D:\MuMu\adb.exe" --address 127.0.0.1:16384 --maa-dir "D:\MAA"
maa-agent doctor
```

### Choose the installation

- Keep the desktop app's `MaaCore.dll` and `resource/` together. With one
  detected desktop installation, setup selects it automatically. Use
  `--maa-dir DIR` to choose one, or `--no-maa-dir` to keep using maa-cli's
  own installation. Both paths still require the separate maa-cli executable.
- If Windows finds the desktop application first on PATH, setup still checks
  known maa-cli installation folders. When selecting a CLI with `--cli`, make
  sure `MAA_AGENT_CLI` is unset or identifies the same program.
- An explicit `--adb PATH` wins. Otherwise setup prefers an active ADB service.
  Within one MuMu installation it prefers `shell`, then `nx_main`, a versioned
  `nx_device` shell, and `EmulatorShell`. Separate installations and emulator
  addresses remain separate choices. Use `--address SERIAL` for multiple devices.
- LDPlayer 9 and BlueStacks support is based on offline fixtures. Setup
  recognizes `dnplayer.exe` and `HD-Player.exe`, including `HD-Adb.exe`.
  If no ADB service is running, explicit local TCP forwarding in a running
  LDPlayer installation's `leidian*.vbox` or [BlueStacks instance port metadata](https://docs.maa.plus/en-us/manual/connection.html)
  can supply candidate addresses. These entries can be stale. Check the
  serial in the emulator and pass `--address`. There is no port scan,
  guessed default, or automatic connection.
- A missing tool, ambiguous choice, existing target or conflicting environment
  override blocks creation. Review `warnings`, `overrides` and `existing`.
  `setup --detect` leaves the filesystem untouched.

### Share desktop resources

On Windows, `setup --write` creates two directory junctions inside the local
`data/maa-desktop/` folder. `lib` points to the desktop installation and
`resource` points to its resource folder. The generated `data_dir` supplies
[maa-cli's library and resource directories](https://github.com/MaaAssistantArknights/maa-cli/blob/v0.7.8/crates/maa-dirs/src/lib.rs).
The CLI launched by Maa-Agent also uses this folder for `MAA_STATE_DIR`, so
its logs land in `data/maa-desktop/debug/`. Standalone shells keep their settings.

These links share the live files. Updating the desktop resources affects both
channels. Use local folders that support [junctions](https://learn.microsoft.com/en-us/windows/win32/fileio/hard-links-and-junctions)
and keep the project outside the desktop installation. Setup rolls back new
links and files on failure. It leaves existing settings and desktop files intact.

### Change a local profile

Stop outstanding tasks first. `setup --write` still refuses to overwrite files.
Use explicit changes for an existing `config/agent.toml` and a single local
`config/profiles/default.json` ADB profile. For example, to update just the
port, run `maa-agent setup --reconfigure --address 127.0.0.1:16416`. Options
`--adb`, `--cli`, `--client-type`, `--maa-dir` and `--no-maa-dir` can also be
set explicitly. There is no emulator discovery during this step.

Both files are saved byte-for-byte under `data/setup-backups/<id>/` before
replacement. A write failure rolls back replaced files. An active controller,
conflicting overrides, external profiles or unsupported settings layouts
block the update. Review custom profiles [manually](#profiles-and-adb).
Switching desktop versions creates a separate `data/maa-desktop-<id>`
and retains old junctions and logs. To roll back, stop tasks, restore
both files from `backup` to the same relative paths under `config/` and
run `maa-agent doctor`. Check `configuration`, `maa_core` and `resources`.

When ADB is connected, `doctor` reads `wm size` and prefers Android's override
size. Android may report dimensions before rotation. Both 720×1280 and
1280×720 pass the aspect check. Other ratios and unknown sizes produce a
warning. With permission to view the screen, use `doctor --observe`. A valid
1280×720 capture takes precedence and `resolution` keeps the original values
in `detail.reported`. A screenshot may be saved locally.
The `capture_quality` check retries a near-black frame once after 0.4 seconds.
A recovered frame raises a warning. Two near-black frames fail the check.
See the [compatibility matrix](compatibility.md) for troubleshooting.
The local support bundle skips both device checks.

`setup --client-type` accepts `Official`, `Bilibili`, `YoStarEN`, `YoStarJP`,
`YoStarKR` and `txwy`. This selects a startup client. OCR and stage data
remain oriented toward the mainland Chinese game.

For Bilibili, add `--client-type Bilibili` to `setup --write` or set
`client_type = "Bilibili"` in the TOML file. For a fresh Roguelike login,
`roguelike` and `daemon start` accept `--startup --client-type Bilibili`.
An explicit flag takes priority over the task's StartUp client, followed by
the configured default and finally `Official`. Use `--resume` alone for an
existing exploration.

## Manual configuration and storage

To configure a new installation manually, create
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

On Windows, Maa-Agent also points the CLI's state directory at the resolved
data directory. The same applies on other platforms with a custom `data_dir`,
`MAA_AGENT_DATA_DIR` or `MAA_DATA_DIR`. This keeps new CLI logs under
`<data_dir>/debug` for diagnostics and retention. A nonempty `MAA_STATE_DIR`
in the process environment takes precedence. If it points elsewhere, use
`why --log-dir` with that directory's `debug` subfolder. Existing logs stay
where they were, and commands run outside Maa-Agent keep their own settings.

| Environment variable | Meaning |
| --- | --- |
| MAA_AGENT_MIRROR_PREFIX | Optional HTTPS prefix for public game tables and the PRTS operator catalog. Appends the entire source URL to the prefix. Leave empty for direct requests. No credentials, query or fragment. |
| MAA_AGENT_CLI | Installed maa / maa.exe |
| MAA_AGENT_CLIENT_TYPE | Default client for startup tasks, such as Official or Bilibili |
| MAA_AGENT_FULL_OUTPUT | Use `1` or `true` in the environment or `.env`, or `full_output = true` in TOML, for complete `intel stage`, `copilot search`, `copilot match` and `inspect-missing` results. Explicit `--compact` and `--full` take precedence |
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
independently of runtime and account-data paths. The lock lives at `%LOCALAPPDATA%/Maa-Agent/locks/device.lock` on Windows. By default, each user runs one controller at a time. The no-argument `device_lock()` always requests exclusive ownership.
Stop controllers from earlier versions before updating active copies.

The effective resource directory is resolved once per Settings instance. Vision,
map metadata, native Core and resource diagnostics use the same tree. Only a
missing primary overview index enables the legacy MaaResource index fallback.

`doctor --activity ID` displays resource_info (last_updated and activity) and
checks for the requested map prefix. It reports observable resource information
rather than guessing freshness from an arbitrary age threshold.
`sync-resources --from DIR` copies a previously updated local resource tree;
source and destination must be separate. Stop other device controllers first.

## Verified parallel control

**Optional, tested with offline observations only.** Leave `control_scope`
unset for the usual global protection. To isolate two instances, use
separate project homes and distinct named account keys. First inspect a
read-only home frame and identify the bounding rectangle around the entire
UID label and digits. Confirm the emulator's real `ro.serialno` and ADB
address. Enter the measurements in each home's local `config/agent.toml`.
The values below are illustrative. Do not copy them into a live profile.

```toml
control_scope = "verified"
verified_address = "127.0.0.1:16384"
verified_serial = "REPLACE-WITH-DEVICE-SERIAL"
verified_account = "alpha"
verified_uid = "12345678"
verified_uid_roi = [20, 610, 280, 52]
```

- Start from the game home screen. The controller checks the ADB serial,
  matches the exact UID in the chosen 1280×720 region on two fresh read-only
  home frames, then checks the serial again. Use `--account alpha` on account
  commands. A missing, ambiguous or different identity blocks input. Do
  not switch accounts mid-task. Flows starting on an operator or battle
  page cannot prove identity in this mode.
- Every overlapping controller must have a different address, serial,
  named account and UID. A global controller, resource sync or unknown
  `maa.exe` blocks parallel use. A known maa-cli on another binding needs a
  matching live owner, process start time, executable and lock. No process
  is killed to free the device. Keep the binding in the local settings
  file so scheduled workers can recheck it.
- After a complete `sync-account --account alpha`, use
  `guard record --account alpha` for the first baseline. Only two matching
  verified local scans can produce a UID-specific stop. External or legacy
  evidence retains global protection. A global stop always takes priority.
  `guard status` reports any stop, `guard status --account alpha` checks
  this binding and the global stop. A scoped acknowledgement needs the
  original binding, `--account alpha` and an explicitly approved `--reason`.
  Stop all old copies before opting in. They cannot see new per-UID stop files.

## Existing deployments

Keep existing local `config/profiles/default.json`, `.env`, `config/agent.toml`
and root launcher. The new tracked Windows launcher is `scripts/maa-agent.cmd`,
avoiding a collision with local root launchers when pulling this branch.
Original installation validation: maa-cli 0.7.5, MaaCore 6.20.1 (Windows),
MaaFramework 5.14.3. Native task support is decided by the installed
Core's parameter interface; it is separate from the CLI schema.

## Windows upstream compatibility check

Run `python scripts/check_releases.py` on Windows x64 to repeat the CI check
for maa-cli 0.7.8 and MaaCore 6.23.3. It downloads official archives into a
temporary directory, verifies their pinned SHA-256 hashes, checks
versions and resource discovery, loads the project's real Core API bindings,
and validates task parameters plus CLI `--dry-run` parsing. Device connection
and task execution remain disabled. CLI metadata refreshes use inert loopback
fixtures, independently of external hot-update availability.

Use `--latest` to try the current stable Core and CLI with release asset
digests. On GitHub, select **Run workflow** in [Upstream compatibility](../.github/workflows/upstream.yml)
to also check the current stable MaaFramework with synthetic frames. This
manual workflow leaves the pins, local installation and game untouched.
[Upstream licenses](../THIRD_PARTY_NOTICES.md) still apply.
