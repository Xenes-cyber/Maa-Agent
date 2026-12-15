"""Conservative editing of a local ADB profile. Preserve recoverable originals."""
import json
import os
import re
import tomllib
from contextlib import ExitStack
from uuid import uuid4

from .. import config
from ..execution import ownership


def _settings_bytes(raw, values, changes):
    # Only edit simple top-level strings. Check the entire result, including
    # nested tables, so an unusual TOML layout cannot silently be rewritten.
    pending = changes.copy()
    lines = []
    original = raw.decode('utf-8-sig').splitlines(keepends=True)
    for line in original:
        if line.lstrip().startswith('['):
            break
        key = line.partition('=')[0].strip()
        if key in pending:
            match = re.fullmatch(r"""(\s*\w+\s*=\s*)(?:"(?:\\.|[^"\\])*"|'[^']*')([ \t]*(?:#[^\r\n]*)?\r?\n?)""", line)
            if not match:
                raise ValueError(f'Edit the nonstandard TOML value for {key} manually')
            value = pending.pop(key)
            line = (match[1] + json.dumps(value, ensure_ascii=False) if value is not None else '') + match[2]
        lines.append(line)
    header = [f'{key} = {json.dumps(value, ensure_ascii=False)}\n'
              for key, value in pending.items() if value is not None]
    text = ''.join(header + lines + original[len(lines):])
    if tomllib.loads(text) != {k: v for k, v in (values | changes).items() if v is not None}:
        raise ValueError('Cannot safely update this TOML layout. Edit the file manually')
    return text.encode('utf-8-sig' if raw.startswith(b'\xef\xbb\xbf') else 'utf-8')


def _read_local(settings, profile):
    if any(not p.is_file() or p.resolve() != p for p in (settings, profile)) or any(
            os.path.lexists(profile.with_suffix(suffix)) for suffix in ('.toml', '.yaml', '.yml')):
        raise ValueError('Reconfiguration requires a local agent.toml and a single profiles/default.json')
    originals = {path: path.read_bytes() for path in (settings, profile)}
    values = tomllib.loads(originals[settings].decode('utf-8-sig'))
    data = json.loads(originals[profile].decode('utf-8-sig'))
    connection = data.get('connection') if isinstance(data, dict) else None
    if (values.get('profile', 'default') != 'default'
            or config.project_path(values.get('config_dir', 'config')) != settings.parent
            or not isinstance(connection, dict) or data.get('version', 1) != 1
            or str(connection.get('preset', 'ADB')).lower() != 'adb'):
        raise ValueError('Reconfiguration only supports the local default ADB profile')
    return originals, values, data


def _changes(args, values, connection, bridge, rollback):
    updates = {}
    if args.address is not None:
        if not re.fullmatch(r'[\w.][\w.:-]*', args.address):
            raise ValueError('--address requires an ADB serial or host:port')
        connection.pop('device', None)
        connection['address'] = args.address
    if args.adb:
        connection['adb_path'] = str(config.executable(args.adb, 'ADB'))
    if args.client_type:
        updates['client_type'] = args.client_type
    if args.cli:
        cli = config.executable(args.cli, 'MAA CLI')
        if (cli.parent / 'MaaCore.dll').is_file() and (cli.parent / 'resource').is_dir():
            raise ValueError('Select maa-cli, not the desktop MAA executable')
        updates['cli'] = str(cli)
    if args.no_maa_dir:
        if values.get('data_dir'):
            path = config.project_path(values['data_dir'])
            if path.parent != config.ROOT / 'data' or not re.fullmatch(r'maa-desktop(?:-[a-f0-9]{12})?', path.name):
                raise ValueError('Review the custom data_dir manually before removing desktop settings')
        updates.update(data_dir=None, core_dir=None, resource_dir=None)
    elif args.maa_dir:
        desktop = args.maa_dir.expanduser().resolve()
        if not (desktop / 'MaaCore.dll').is_file() or not (desktop / 'resource').is_dir():
            raise ValueError('--maa-dir must contain MaaCore.dll and resource/')
        # Leave the previous bridge, logs and rollback paths entirely intact.
        data = config.ROOT / 'data' / f'maa-desktop-{uuid4().hex[:12]}'
        bridge(desktop, rollback, data=data)
        updates.update(data_dir=str(data), core_dir=str(desktop), resource_dir=str(desktop / 'resource'))
    return updates


def reconfigure(args, bridge):
    if not any((args.address, args.adb, args.cli, args.client_type, args.maa_dir, args.no_maa_dir)):
        raise ValueError('Choose at least one explicit setup option for --reconfigure')
    keys = ['MAA_AGENT_CONFIG_DIR', 'MAA_CONFIG_DIR', 'MAA_AGENT_PROFILE', 'MAA_AGENT_SETTINGS']
    if args.maa_dir or args.no_maa_dir:
        keys += ['MAA_DATA_DIR', 'MAA_AGENT_DATA_DIR', 'MAA_STATE_DIR', 'MAA_AGENT_CORE_DIR', 'MAA_AGENT_RESOURCE_DIR']
    if args.cli:
        keys.append('MAA_AGENT_CLI')
    if args.client_type:
        keys.append('MAA_AGENT_CLIENT_TYPE')
    if overrides := [key for key in keys if os.environ.get(key)]:
        raise ValueError('Remove conflicting overrides before reconfiguration: ' + ', '.join(overrides))
    root = config.ROOT / 'config'
    settings, profile = root / 'agent.toml', root / 'profiles/default.json'
    with ExitStack() as lease, ExitStack() as rollback:
        try:
            lease.enter_context(config.file_lock(ownership.LOCK_DIRECTORY / 'device.lock', timeout=0))
        except TimeoutError as error:
            raise ownership.DeviceBusy('device_busy: finish current operations before reconfiguring') from error
        originals, values, data = _read_local(settings, profile)
        updates = _changes(args, values, data['connection'], bridge, rollback)
        targets = {settings: _settings_bytes(originals[settings], values, updates),
                   profile: originals[profile]}
        if args.address or args.adb:
            targets[profile] = (json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
        backup = config.ROOT / 'data/setup-backups' / uuid4().hex
        if backup.resolve() != backup:
            raise ValueError('Backup directory must be local to the project')
        (backup / 'profiles').mkdir(parents=True, exist_ok=False)
        for path, content in originals.items():
            (backup / path.relative_to(root)).write_bytes(content)
        written = []
        for path, content in targets.items():
            if path.read_bytes() != originals[path]:
                raise ValueError('Configuration changed during reconfiguration. Review the local files')
            if content != originals[path]:
                config.write_bytes(path, content)
                rollback.callback(config.write_bytes, path, originals[path])
                written.append(str(path))
        rollback.pop_all()
    return {'written': written, 'backup': str(backup), 'game_input': False, 'next': 'doctor'}
