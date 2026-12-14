"""Install the repository's portable skill folders into an explicit client path."""
import argparse
import json
from pathlib import Path
import shutil


def install(target, update=False):
    project = Path(__file__).resolve().parents[1]
    target = Path(target).expanduser().resolve()
    sources = sorted((project / 'skills').glob('maa-agent*'))
    if not update and any((target / source.name).exists() for source in sources):
        raise ValueError('Existing Maa-Agent skills found; --update replaces bundled files while keeping extra local files')
    if target.is_relative_to(project / 'skills'):
        raise ValueError('Choose the client skill directory as the installation target')
    installed, updated = [], []
    for source in sources:
        destination = target / source.name
        if destination.exists():
            updated.append(str(destination))
        shutil.copytree(source, destination, dirs_exist_ok=update)
        (destination / 'project.json').write_text(json.dumps({'project_root': str(project)}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        installed.append(str(destination))
    return {'project_root': str(project), 'installed': installed, 'updated': updated,
            'next': 'Reload skill discovery in the target client; use its existing terminal permissions'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target', required=True, type=Path)
    parser.add_argument('--update', action='store_true', help='Refresh bundled skill files in an existing installation')
    args = parser.parse_args()
    try:
        print(json.dumps(install(args.target, args.update), ensure_ascii=False, indent=2))
    except (OSError, ValueError) as error:
        print(json.dumps({'error': str(error)}, ensure_ascii=False))
        raise SystemExit(2) from error
