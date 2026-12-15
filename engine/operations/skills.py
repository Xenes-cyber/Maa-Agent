"""Install portable client guides from a checkout or an installed distribution."""
import os
import shutil
import sys
from pathlib import Path

from .. import config


def client_directory(client):
    if client == 'codex':
        return Path.home() / '.agents/skills'
    if client == 'claude':
        return Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude') / 'skills'
    raise ValueError('Select codex or claude, or specify --target')


def install(target, update=False):
    package = Path(config.__file__).resolve().parent
    assets = package.parent if package.name == 'app' else package
    target = Path(target).expanduser().resolve()
    sources = sorted((assets / 'skills').glob('maa-agent*/SKILL.md'))
    if len(sources) != 5 or not (assets / 'tasks/sync-account.json').is_file():
        raise FileNotFoundError('Incomplete Maa-Agent skill or task bundle')
    destinations = [target / f.parent.name for f in sources]
    for dest in destinations:
        if dest.resolve().is_relative_to(assets / 'skills') or dest.resolve().parent != target:
            raise ValueError('Choose the client skill directory as the installation target')
        if dest.exists() and not update:
            raise ValueError('Existing Maa-Agent skills found; --update refreshes the bundled files')
        if dest.exists() and not dest.is_dir():
            raise ValueError(f'Skill target must be a directory: {dest}')
        for name in ('SKILL.md', 'project.json'):
            if (dest / name).is_symlink():
                raise ValueError(f'Refusing to follow a linked {name}')
    info = {'project_root': str(config.ROOT), 'python_executable': str(Path(sys.executable).absolute()),
            'tasks_root': str(assets / 'tasks')}
    config.ROOT.mkdir(parents=True, exist_ok=True)
    updated = [str(dest) for dest in destinations if dest.exists()]
    for source, dest in zip(sources, destinations, strict=True):
        dest.mkdir(parents=True, exist_ok=update)
        shutil.copyfile(source, dest / 'SKILL.md')
        config.write_json(dest / 'project.json', info)
    return {**info, 'installed': list(map(str, destinations)), 'updated': updated,
            'next': 'Reload skill discovery in the target client; use its existing terminal permissions'}
