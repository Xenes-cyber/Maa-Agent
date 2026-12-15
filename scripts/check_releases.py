"""Verify pinned or latest Windows x64 release archives before an offline runtime check."""
import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path, PureWindowsPath
from urllib.request import urlopen
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

CORE = 'MaaAssistantArknights'
CLI = 'maa-cli'
ARCHIVES = {CORE: 'MAA-v{}-win-x64.zip', CLI: 'maa_cli-v{}-x86_64-pc-windows-msvc.zip'}


def _url(project, version):
    asset = ARCHIVES[project].format(version)
    return f'https://github.com/MaaAssistantArknights/{project}/releases/download/v{version}/{asset}'


def release_asset(project, release):
    tag = release.get('tag_name', '')
    if (release.get('draft') is not False or release.get('prerelease') is not False
            or not re.fullmatch(r'v[0-9]+\.[0-9]+\.[0-9]+', tag)):
        raise ValueError(f'Expected a stable release for {project}')
    version = tag[1:]
    name = ARCHIVES[project].format(version)
    matches = [row for row in release['assets'] if row['name'] == name]
    url = _url(project, version)
    if len(matches) != 1 or matches[0].get('browser_download_url') != url:
        raise ValueError(f'Expected a single official archive named {name}')
    digest = matches[0].get('digest') or ''
    if not re.fullmatch(r'sha256:[0-9a-f]{64}', digest):
        raise ValueError(f'No valid release digest for {name}')
    return version, url, digest.removeprefix('sha256:')


def extract(destination, url, expected_digest, executable):
    with tempfile.TemporaryFile(dir=destination) as archive:
        digest = hashlib.sha256()
        with urlopen(url, timeout=120) as stream:
            while chunk := stream.read(1024**2):
                digest.update(chunk)
                archive.write(chunk)
        if digest.hexdigest() != expected_digest:
            raise ValueError(f'SHA-256 mismatch for {url}')
        archive.seek(0)
        with ZipFile(archive) as package:
            # Validate every Windows path before extracting even the first file.
            for entry in package.infolist():
                path = PureWindowsPath(entry.filename)
                if (path.anchor or ':' in entry.filename or any(part.endswith(('.', ' ')) for part in path.parts)
                        or stat.S_ISLNK(entry.external_attr >> 16)):
                    raise ValueError(f'Unsafe archive member: {entry.filename!r}')
            package.extractall(destination)
    paths = [path for path in destination.rglob(executable) if path.is_file()]
    if len(paths) != 1:
        raise ValueError(f'Expected exactly one {executable} in {url}')
    return paths[0]


def resolve(project, latest):
    if latest:
        endpoint = f'https://api.github.com/repos/MaaAssistantArknights/{project}/releases/latest'
        with urlopen(endpoint, timeout=30) as response:
            return release_asset(project, json.load(response))
    if project == CORE:
        version, digest = '6.23.3', '6ca71bc60b54b09a4a6b59246ce71c2ae07bf40cf67f4e8bf78599192ad2643a'
    else:
        from maa_agent.operations.cli_install import ARCHIVE_SHA256, VERSION
        version, digest = VERSION, ARCHIVE_SHA256
    return version, _url(project, version), digest


def check(root, latest):
    from maa_agent.operations.setup import link_directory

    core, cli = resolve(CORE, latest), resolve(CLI, latest)
    print(f'Checking MaaCore {core[0]} and maa-cli {cli[0]} without a device', flush=True)
    for name in ('core', 'cli', 'work/data'):
        (root / name).mkdir(parents=True)
    library = extract(root / 'core', core[1], core[2], 'MaaCore.dll').parent
    program = extract(root / 'cli', cli[1], cli[2], 'maa.exe')
    with ExitStack() as links:
        for name, source in [('lib', library), ('resource', library / 'resource')]:
            target = root / 'work/data' / name
            link_directory(target, source)
            links.callback(target.rmdir)
            if not target.samefile(source):
                raise ValueError(f'Unverified {name} directory link')
        # Unload the DLL before cleaning up the isolated release directories.
        subprocess.run([sys.executable, str(Path(__file__).with_name('check_upstream.py')),
                        '--core-dir', str(library), '--resource-dir', str(library / 'resource'),
                        '--cli', str(program), '--work-dir', str(root / 'work'),
                        '--core-version', core[0], '--cli-version', cli[0], '--field-features'],
                       check=True, cwd=root, timeout=300)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--latest', action='store_true', help='Check the latest stable upstream releases')
    args = parser.parse_args()
    if os.name != 'nt':
        raise ValueError('Windows x64 runtime check')
    with tempfile.TemporaryDirectory(prefix='maa-releases-') as folder:
        root = Path(folder).resolve()
        for key in list(os.environ):
            if key.startswith('MAA_'):
                del os.environ[key]
        os.environ['MAA_AGENT_ROOT'] = str(root)
        check(root, args.latest)


if __name__ == '__main__':
    main()
