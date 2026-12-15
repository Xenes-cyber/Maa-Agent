"""Local installation discovery and creation of a fresh, explicit ADB profile."""
import json
import os
import re
import shutil
import stat
import subprocess
from contextlib import ExitStack
from pathlib import Path

from .. import config
from ..execution.ownership import _process_rows
from .cli_install import cli_directory, install_cli
from .emulators import ADB_NAMES, PLAYERS, address_hints
from .reconfigure import reconfigure


def running_paths():
    if os.name != 'nt':
        return []
    try:
        rows = _process_rows(*ADB_NAMES, *PLAYERS, 'MuMuPlayer.exe', 'MuMuNxMain.exe', 'NemuPlayer.exe', 'maa.exe')
        return [Path(row['ExecutablePath']) for row in rows if row.get('ExecutablePath')]
    except (OSError, ValueError, subprocess.SubprocessError):
        return []


def installed_roots():
    """Only consider emulator/MAA installation paths, never a recursive disk search."""
    roots = []
    if local := os.environ.get('LOCALAPPDATA'):
        roots.append(Path(local) / 'Programs/maa-cli')
    if os.name != 'nt':
        return roots
    for name in ('ProgramFiles', 'ProgramFiles(x86)'):
        if base := os.environ.get(name):
            roots.extend(Path(base) / 'Netease' / app for app in ('MuMuPlayer-12.0', 'MuMuPlayer', 'Nemu'))
            roots.extend(Path(base) / app for app in ('BlueStacks_nxt', 'BlueStacks_nxt_cn', 'BlueStacks',
                                                       'LDPlayer/LDPlayer9', 'leidian/LDPlayer9'))
    import winreg
    uninstall = r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
            try:
                with winreg.OpenKey(hive, uninstall, 0, winreg.KEY_READ | view) as key:
                    for index in range(winreg.QueryInfoKey(key)[0]):
                        try:
                            with winreg.OpenKey(key, winreg.EnumKey(key, index)) as entry:
                                name = winreg.QueryValueEx(entry, 'DisplayName')[0].lower()
                                if name.startswith(('mumu', 'maa', '明日方舟助手', 'ldplayer', '雷电模拟器', 'bluestacks', '蓝叠')):
                                    location = winreg.QueryValueEx(entry, 'InstallLocation')[0]
                                    if location and Path(location).is_absolute():
                                        roots.append(Path(location))
                        except OSError:
                            continue
            except OSError:
                continue
    return roots


def query(tool, *args):
    return subprocess.run([str(tool), *args], capture_output=True, check=True, encoding='utf-8-sig',
                          errors='replace', timeout=6, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout


def _mumu_addresses(data):
    if isinstance(data, dict):
        data = [data] if 'adb_port' in data else data.values()
    for item in data:
        if not isinstance(item, dict) or item.get('is_android_started') is False:
            continue
        host, port = item.get('adb_host_ip', '127.0.0.1'), str(item.get('adb_port', ''))
        if host in ('127.0.0.1', 'localhost') and re.fullmatch(r'[0-9]{1,5}', port) and 0 < int(port) < 65536:
            yield f'127.0.0.1:{int(port)}'


def _addresses(managers, adb_tools, warnings):
    found, unavailable = set(), set()
    for manager in managers:
        try:
            found.update(_mumu_addresses(json.loads(query(manager, 'info', '-v', 'all'))))
        except (OSError, ValueError, TypeError, subprocess.SubprocessError):
            warnings.append('Cannot read MuMu instance information. Check the running emulator.')
    for adb in adb_tools:
        try:
            lines = query(adb, 'devices').splitlines()
        except (OSError, subprocess.SubprocessError):
            warnings.append('Cannot list devices on the running ADB service.')
            continue
        for line in lines:
            fields = line.split()
            if len(fields) < 2 or not re.fullmatch(r'[\w.][\w.:-]*', fields[0]):
                continue
            if fields[1] == 'device':
                found.add(fields[0])
            if fields[1] in ('offline', 'unauthorized'):
                unavailable.add(fields[0])
    if unavailable:
        warnings.append('Offline or unauthorized devices were excluded. Check the emulator and ADB permission.')
    return sorted(found - unavailable)


def _paths(paths):
    return sorted({Path(p).expanduser().resolve() for p in paths if p and Path(p).expanduser().is_file()})


def _desktop(root):
    return (root / 'MaaCore.dll').is_file() and (root / 'resource').is_dir()


_ADB_FOLDERS = ('shell', 'nx_main', 'nx_device/12.0/shell', 'nx_device/15.0/shell', 'EmulatorShell')


def _adb_installation(path):
    folder = path.parent
    if folder.match('nx_device/*/shell'):
        return folder.parents[2], 2
    for priority, name in enumerate(('shell', 'nx_main', 'nx_device', 'EmulatorShell')):
        if folder.match(name):
            return folder.parent, priority
    return folder, len(_ADB_FOLDERS)


def _distinct_adb(paths):
    choices = {}
    for path in _paths(paths):
        installation, priority = _adb_installation(path)
        if installation not in choices or priority < choices[installation][0]:
            choices[installation] = (priority, path)
    return sorted(path for _, path in choices.values())


def _discover(args, warnings):
    running = running_paths()
    roots = {p.parent for p in running} | set(installed_roots()) | {cli_directory()}
    roots.update(_adb_installation(path)[0] for path in running)
    cli = args.cli or os.environ.get('MAA_AGENT_CLI')
    if not cli and (on_path := shutil.which('maa')):
        folder = Path(on_path).resolve().parent
        if _desktop(folder):
            # Windows resolves MAA.exe and maa.exe to the same command name.
            roots.add(folder)
        else:
            cli = on_path
    directories = {d / part for d in roots for part in ('', *_ADB_FOLDERS)}
    desktop = [args.maa_dir] if args.maa_dir else ([] if args.no_maa_dir else directories)
    desktop = sorted({p.expanduser().resolve() for p in desktop if _desktop(p.expanduser())})
    if args.maa_dir and not desktop:
        raise ValueError('--maa-dir must contain MaaCore.dll and resource/')
    cli_paths = _paths([cli] if cli else [d / 'maa.exe' for d in roots])
    cli_paths = [p for p in cli_paths if not _desktop(p.parent)]
    active = _paths(p for p in running if p.name.lower() in ('adb.exe', 'hd-adb.exe'))
    adb_paths = (_paths([args.adb]) if args.adb else
                 _distinct_adb(active or [shutil.which('adb'), *(d / name for d in directories for name in ADB_NAMES)]))
    managers = _paths(d / name for d in directories for name in ('MuMuManager.exe', 'mumu-cli.exe'))
    # Ask only a running ADB service. Do not launch a server, connect or send input.
    addresses = _addresses(managers, active, warnings)
    if not active and not args.address:
        addresses = sorted(set(addresses).union(address_hints(running, warnings)))
    if args.address:
        if not re.fullmatch(r'[\w.][\w.:-]*', args.address):
            raise ValueError('--address requires an ADB serial or host:port')
        addresses = [args.address]
    return {'cli': list(map(str, cli_paths)), 'adb': list(map(str, adb_paths)), 'address': addresses,
            'desktop': list(map(str, desktop))}


def link_directory(path, target):
    """Use the same local directory junctions as the offline Windows runtime check."""
    if os.name != 'nt':
        path.symlink_to(target, target_is_directory=True)
        return
    # Pass paths as data, including non-ASCII characters and spaces.
    script = ('New-Item -ItemType Junction -Path $env:MAA_LINK_PATH -Target $env:MAA_LINK_TARGET '
              '-ErrorAction Stop | Out-Null')
    try:
        subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script], check=True,
                       env={**os.environ, 'MAA_LINK_PATH': str(path), 'MAA_LINK_TARGET': str(target)},
                       capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as error:
        raise OSError(f'Cannot create {path.name} junction. Use local NTFS folders or --no-maa-dir') from error


def _remove_link(path):
    # A Windows junction is a directory entry. Never traverse the target.
    if path.is_symlink():
        path.unlink()
    elif (os.name == 'nt' and os.path.lexists(path)
          and path.lstat().st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT):
        path.rmdir()


def _separate_data(data, desktop):
    return data.resolve() == data and not data.is_relative_to(desktop)


def _bridge(desktop, rollback, *, data=None):
    data = data or config.desktop_data_dir()
    if not _separate_data(data, desktop):
        raise ValueError('Choose separate local project and desktop directories or use --no-maa-dir')
    data.mkdir(parents=True, exist_ok=False)
    rollback.callback(data.rmdir)
    for name, target in (('lib', desktop), ('resource', desktop / 'resource')):
        link = data / name
        rollback.callback(_remove_link, link)
        link_directory(link, target)
        if not link.samefile(target):
            raise OSError(f'Could not verify the {name} link to the desktop installation')
    return data


def _write_files(settings, profile, selected, client, rollback):
    values = {'cli': selected['cli'], 'profile': 'default', 'config_dir': 'config', 'client_type': client}
    if selected['desktop']:
        desktop = Path(selected['desktop'])
        data_dir = _bridge(desktop, rollback)
        values.update(data_dir=str(data_dir), core_dir=str(desktop), resource_dir=str(desktop / 'resource'))
    toml = ''.join(f'{key} = {json.dumps(value, ensure_ascii=False)}\n' for key, value in values.items())
    data = {'connection': {'preset': 'ADB', 'adb_path': selected['adb'], 'address': selected['address'],
                           'config': 'General'}, 'instance_options': {'touch_mode': 'MaaTouch'}}
    profile.parent.mkdir(parents=True, exist_ok=True)
    for path, content in ((profile, json.dumps(data, ensure_ascii=False, indent=2) + '\n'), (settings, toml)):
        with path.open('x', encoding='utf-8', newline='\n') as stream:
            rollback.callback(path.unlink, missing_ok=True)
            stream.write(content)
    return [str(profile), str(settings)]


def _conflicting_overrides(cli, desktop):
    overrides = [k for k in ('MAA_CONFIG_DIR', 'MAA_AGENT_CONFIG_DIR', 'MAA_AGENT_SETTINGS', 'MAA_AGENT_PROFILE')
                 if os.environ.get(k)]
    if cli and os.environ.get('MAA_AGENT_CLI'):
        try:
            same_cli = config.cli_executable({}) == cli.expanduser().resolve()
        except ValueError:
            same_cli = False
        if not same_cli:
            overrides.append('MAA_AGENT_CLI')
    if desktop:
        data = config.desktop_data_dir()
        for key in ('MAA_DATA_DIR', 'MAA_AGENT_DATA_DIR', 'MAA_STATE_DIR'):
            if os.environ.get(key) and Path(os.environ[key]).expanduser().resolve() != data:
                overrides.append(key)
        for key, path in (('MAA_AGENT_CORE_DIR', desktop), ('MAA_AGENT_RESOURCE_DIR', desktop / 'resource')):
            if os.environ.get(key) and config.project_path(os.environ[key]) != path:
                overrides.append(key)
    return overrides


def setup(args):
    if args.install_cli:
        if args.cli or args.adb or args.address or args.maa_dir or args.no_maa_dir or args.client_type:
            raise ValueError('Install maa-cli separately, then select emulator options with --detect')
        return install_cli(args.cli_archive)
    if args.cli_archive:
        raise ValueError('--cli-archive requires --install-cli')
    if args.reconfigure:
        return reconfigure(args, _bridge)
    warnings = []
    candidates = _discover(args, warnings)
    selected = {k: values[0] if len(values) == 1 else None for k, values in candidates.items()}
    missing = [key for key in ('cli', 'adb', 'address') if not candidates[key]]
    ambiguous = [key for key, values in candidates.items() if len(values) > 1]
    root = config.ROOT / 'config'
    settings, profile = root / 'agent.toml', root / 'profiles/default.json'
    existing = [str(p) for p in (settings, profile, *(profile.with_suffix(s) for s in ('.toml', '.yaml', '.yml')))
                if p.exists() or p.is_symlink()]
    if 'cli' in missing:
        warnings.append('Use setup --install-cli or pass --cli. The desktop MAA executable is not maa-cli.')
    if 'cli' in ambiguous:
        warnings.append('Select the intended maa-cli executable with --cli PATH.')
    if 'adb' in missing or 'adb' in ambiguous:
        warnings.append('Select the ADB executable for this emulator with --adb PATH.')
    if 'desktop' in ambiguous:
        warnings.append('Choose --maa-dir DIR or use --no-maa-dir for a separate maa-cli installation.')
    if 'address' in missing or 'address' in ambiguous:
        warnings.append('Select --address using the ADB serial in the intended emulator.')
    desktop = Path(selected['desktop']) if selected['desktop'] else None
    overrides = _conflicting_overrides(args.cli, desktop)
    separate = True
    if desktop:
        data = config.desktop_data_dir()
        if os.path.lexists(data):
            existing.append(str(data))
            warnings.append('Desktop data already exists. Check the existing setup or use --no-maa-dir.')
        elif not _separate_data(data, desktop):
            separate = False
            warnings.append('Choose separate local project and desktop directories or use --no-maa-dir.')
    if overrides:
        warnings.append('Review conflicting environment variables before writing: ' + ', '.join(overrides))
    ready = separate and not (missing or ambiguous or existing or overrides)
    result = {'candidates': candidates, 'selected': selected, 'missing': missing, 'ambiguous': ambiguous,
              'existing': existing, 'overrides': overrides, 'warnings': warnings, 'can_write': ready,
              'targets': [str(settings), str(profile)], 'written': [], 'game_input': False}
    if args.write:
        if not ready:
            return {**result, 'valid': False, 'error_code': 'setup_incomplete', 'next': 'review_setup'}
        if not profile.resolve().is_relative_to(config.ROOT) or not settings.resolve().is_relative_to(config.ROOT):
            raise ValueError('Setup paths must remain inside the selected project home')
        with ExitStack() as rollback:
            result['written'] = _write_files(settings, profile, selected, args.client_type or 'Official', rollback)
            rollback.pop_all()
        result['next'] = 'doctor'
    return result
