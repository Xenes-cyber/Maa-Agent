# Synchronize the account you are using

Log into the intended game account and choose an account key. Keep `current` for
existing records, or supply a separate key after switching accounts. Use a local
alias such as `ops_202612` rather than the UID or a label containing it.

```powershell
python -m maa_agent sync-account --account current
```

The command starts from the homepage, scans `OperBox` and `Depot` through the
installed official MaaCore API, imports complete callback data, and returns home.
For a bound account, `sync-account` automatically checks the home UID before
scanning and again before publishing. Each read-only check uses the frame that
supplied the currency amounts and a second home frame. Both must match the
same binding. A failed check or OCR error stops publication with exit code `3`.
Inspect `uid_verification.before` and `uid_verification.after` in `result.json`.

For an unbound record, confirm the active account yourself. Binding, signing in
and switching accounts remain manual. To check a binding separately, run
`python -m maa_agent verify-uid --account current` on the home screen.

Operator scans update ownership, elite phase and level. Existing confirmed skills,
masteries, modules and account identity metadata are retained. Missing previously
observed operator IDs leave the previous roster in place even when the total count
is unchanged or larger. Owned operators with unknown details also retain coverage.

Each synchronization publishes a `run_id`, `request.json` and `result.json` under
`data/runs/`. Use `poll RUN_ID` or `cancel RUN_ID` from another terminal while it
is active. Cancellation reaches native scanning and homepage navigation; complete
account facts are published after both scans finish. Failed/incomplete scans
retain the existing account records.

Owned operators whose training details remain unknown are included in ownership
filtering through `owned_without_details`; missing training values remain unknown.

Records remain local under `data/accounts/KEY/`:

- `roster.json`: all observed owned operators and confirmed training facts.
- `elite2.json`: the Elite 2 subset.
- `scan.json`: the complete operator observation.
- `depot.json`: complete depot item IDs and quantities, with observation time.
- `raising-plan.md` and existing planning files: user-maintained priorities,
  preserved by execution and synchronization.
- `last-training-plan.json`: the most recent execution request; each task also
  keeps its own `data/runs/RUN_ID/plan.json`.
- `README.md`: regenerated roster/depot summary after synchronization or confirmed training.

`--refresh-catalog` refreshes public PRTS operator metadata. Missing catalog data
is fetched on first synchronization.

Ensure operator filters are clear before the scan. Return-to-home behavior gives
subsequent workflows a common entry page; agents should recognize current controls
rather than reuse coordinates from a previous list layout.

## Existing scan/import commands

Use the legacy log importer for an unbound roster. For a UID-bound roster,
run `sync-account` so the home screen can confirm the account before writing.

```powershell
maa run "$((Get-Location).Path)/tasks/scan-operators.json" --batch -vv --log-file=./debug/operators-new.log
.venv\Scripts\python.exe scripts/operator_roster.py refresh-catalog
.venv\Scripts\python.exe scripts/operator_roster.py import-scan debug/operators-new.log
.venv\Scripts\python.exe scripts/operator_roster.py query OPERATOR_NAME
```

Create `debug/` before directing the CLI log there. Task paths are absolute because
maa-cli resolves relative task paths under its own configuration directory.
Training and module goals are documented in [training](training.md).
