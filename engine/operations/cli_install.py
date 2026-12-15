"""Explicit, checksum-pinned installation of the official maa-cli Windows archive."""
import hashlib
import io
import os
import platform
from contextlib import ExitStack
from urllib.request import urlopen
from zipfile import ZipFile

from .. import config
from ..errors import UpstreamFormat

VERSION = '0.7.8'
ARCHIVE_SHA256 = '46031656d7455f92a77396fe6119483c45d1f2472443b29f7cff89b29a720ceb'
URL = (f'https://github.com/MaaAssistantArknights/maa-cli/releases/download/v{VERSION}/'
       f'maa_cli-v{VERSION}-x86_64-pc-windows-msvc.zip')


def cli_directory():
    return config.ROOT / 'data/tools' / f'maa-cli-{VERSION}'


def install_cli(archive=None):
    if os.name != 'nt' or platform.machine().lower() not in ('amd64', 'x86_64'):
        raise ValueError('Automatic maa-cli installation requires Windows x64')
    target = cli_directory()
    if target.resolve() != target or os.path.lexists(target):
        raise ValueError(f'Choose an existing executable with --cli. Installation target must be new: {target}')
    with archive.open('rb') if archive else urlopen(URL, timeout=45) as source:
        content = source.read(16 * 1024 * 1024)
    if hashlib.sha256(content).hexdigest() != ARCHIVE_SHA256:
        raise UpstreamFormat('upstream_format: maa-cli archive SHA-256 mismatch. No files installed')
    with ZipFile(io.BytesIO(content)) as package, ExitStack() as rollback:
        target.mkdir(parents=True, exist_ok=False)
        rollback.callback(target.rmdir)
        for name in ('licenses.md', 'maa.exe'):
            path = target / name
            with path.open('xb') as stream:
                rollback.callback(path.unlink, missing_ok=True)
                stream.write(package.read(name))
        rollback.pop_all()
    return {'cli': str(target / 'maa.exe'), 'version': VERSION, 'sha256': ARCHIVE_SHA256,
            'source': str(archive or URL), 'game_input': False, 'next': 'setup --detect'}
