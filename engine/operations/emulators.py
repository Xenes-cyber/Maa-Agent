"""Passive, best-effort address hints for running emulators without an ADB server."""
import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path

ADB_NAMES = ('adb.exe', 'HD-Adb.exe')
PLAYERS = ('dnplayer.exe', 'ldplayer.exe', 'HD-Player.exe')


def _metadata(path):
    with path.open('rb') as stream:
        raw = stream.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024:
        raise ValueError('Emulator metadata too large')
    return raw.decode('utf-8-sig')


def _bluestacks(path):
    text = _metadata(path)
    if re.search(r'(?m)^bst\.enable_adb_access\s*=\s*"?0\b', text):
        return
    ports = {}
    for instance, status, value in re.findall(
            r'(?m)^bst\.instance\.([\w-]+)\.(status\.)?adb_port\s*=\s*"([0-9]+)"\s*$', text):
        if status or instance not in ports:
            ports[instance] = value
    yield from ports.values()


def _ldplayer(path):
    text = _metadata(path)
    if '<!DOCTYPE' in text:
        raise ValueError('Unexpected emulator metadata')
    for rule in ET.fromstring(text).iter():
        if (rule.tag.split('}')[-1] == 'Forwarding' and rule.get('proto') in ('1', 'tcp')
                and rule.get('hostip', '') in ('', '127.0.0.1', 'localhost') and rule.get('guestport') == '5555'):
            yield rule.get('hostport', '')


def _sources(player):
    if player.name.lower() == 'hd-player.exe':
        if base := os.environ.get('PROGRAMDATA'):
            for name in ('BlueStacks_nxt', 'BlueStacks', 'BlueStacks_nxt_cn'):
                conf = Path(base) / name / 'bluestacks.conf'
                if conf.is_file():
                    yield conf, _bluestacks
    elif player.name.lower() in ('dnplayer.exe', 'ldplayer.exe'):
        for path in (player.parent / 'vms').glob('leidian[0-9]*/leidian*.vbox'):
            yield path, _ldplayer


def address_hints(running, warnings):
    candidates = set()
    for player in set(running):
        for path, reader in _sources(player):
            try:
                for port in reader(path):
                    if re.fullmatch('[0-9]{1,5}', port) and 0 < int(port) < 65536:
                        candidates.add(f'127.0.0.1:{int(port)}')
            except (OSError, ValueError, ET.ParseError):
                warnings.append('Cannot read emulator metadata. Select the instance with --address.')
    if candidates:
        warnings.append('Emulator ports from local configuration may be stale. Verify --address before writing.')
    return sorted(candidates)
