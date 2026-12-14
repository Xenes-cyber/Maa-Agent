"""Local installation discovery and creation of a fresh, explicit ADB profile."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from .. import config
from ..execution.ownership import _process_rows


def running_paths():
    if os.name != 'nt':
        return []
    paths = []
    for image in ('adb.exe', 'MuMuPlayer.exe', 'MuMuNxMain.exe', 'NemuPlayer.exe', 'maa.exe'):
        try:
            paths.extend(Path(r['ExecutablePath']) for r in _process_rows(image) if r.get('ExecutablePath'))
        except (OSError, ValueError, subprocess.SubprocessError):
            continue
    return paths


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
                                if name.startswith(('mumu', 'maa', '明日方舟助手')):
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


def _discover(args, warnings):
    running = running_paths()
    roots = {p.parent for p in running} | set(installed_roots())
    for path in running:
        if path.parent.name.lower() in ('nx_main', 'shell'):
            roots.add(path.parent.parent)
    directories = {d / part for d in roots for part in ('', 'shell', 'nx_main', 'nx_device/12.0/shell',
                                                          'nx_device/15.0/shell', 'EmulatorShell')}
    desktop = [args.maa_dir] if args.maa_dir else directories
    desktop = sorted({p.expanduser().resolve() for p in desktop if _desktop(p.expanduser())})
    if args.maa_dir and not desktop:
        raise ValueError('--maa-dir must contain MaaCore.dll and resource/')
    cli = args.cli or os.environ.get('MAA_AGENT_CLI') or shutil.which('maa')
    cli_paths = _paths([cli] if cli else [d / 'maa.exe' for d in roots])
    cli_paths = [p for p in cli_paths if not _desktop(p.parent)]
    active = _paths(p for p in running if p.name.lower() == 'adb.exe')
    adb_paths = (_paths([args.adb]) if args.adb else
                 active or _paths([shutil.which('adb'), *(d / 'adb.exe' for d in directories)]))
    managers = _paths(d / name for d in directories for name in ('MuMuManager.exe', 'mumu-cli.exe'))
    # Ask only a running ADB service. Do not launch a server, connect or send input.
    addresses = _addresses(managers, active, warnings)
    if args.address:
        if not re.fullmatch(r'[\w.][\w.:-]*', args.address):
            raise ValueError('--address requires an ADB serial or host:port')
        addresses = [args.address]
    return {'cli': list(map(str, cli_paths)), 'adb': list(map(str, adb_paths)), 'address': addresses,
            'desktop': list(map(str, desktop))}


def _write_files(settings, profile, selected, client):
    values = {'cli': selected['cli'], 'profile': 'default', 'config_dir': 'config', 'client_type': client}
    if selected['desktop']:
        values.update(core_dir=selected['desktop'], resource_dir=str(Path(selected['desktop']) / 'resource'))
    toml = ''.join(f'{key} = {json.dumps(value, ensure_ascii=False)}\n' for key, value in values.items())
    data = {'connection': {'preset': 'ADB', 'adb_path': selected['adb'], 'address': selected['address'],
                           'config': 'General'}, 'instance_options': {'touch_mode': 'MaaTouch'}}
    profile.parent.mkdir(parents=True, exist_ok=True)
    created = []
    try:
        for path, content in ((profile, json.dumps(data, ensure_ascii=False, indent=2) + '\n'), (settings, toml)):
            with path.open('x', encoding='utf-8', newline='\n') as stream:
                created.append(path)
                stream.write(content)
    except OSError:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    return list(map(str, created))


def setup(args):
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
        warnings.append('Install maa-cli separately or pass --cli. The desktop MAA executable is not maa-cli.')
    if 'address' in missing or 'address' in ambiguous:
        warnings.append('Select --address using the ADB serial in the intended emulator.')
    overrides = [k for k in ('MAA_CONFIG_DIR', 'MAA_AGENT_CONFIG_DIR', 'MAA_AGENT_SETTINGS', 'MAA_AGENT_PROFILE')
                 if os.environ.get(k)]
    ready = not (missing or ambiguous or existing or overrides)
    result = {'candidates': candidates, 'selected': selected, 'missing': missing, 'ambiguous': ambiguous,
              'existing': existing, 'overrides': overrides, 'warnings': warnings, 'can_write': ready,
              'targets': [str(settings), str(profile)], 'written': [], 'game_input': False}
    if args.write:
        if not ready:
            return {**result, 'valid': False, 'error_code': 'setup_incomplete', 'next': 'review_setup'}
        if not profile.resolve().is_relative_to(config.ROOT) or not settings.resolve().is_relative_to(config.ROOT):
            raise ValueError('Setup paths must remain inside the selected project home')
        result['written'] = _write_files(settings, profile, selected, args.client_type)
        result['next'] = 'doctor'
    return result
