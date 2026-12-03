"""Install the repository's portable skill folders into an explicit client path."""
import argparse
import json
from pathlib import Path
import shutil


def install(target):
    project = Path(__file__).resolve().parents[1]
    target = Path(target).expanduser().resolve()
    sources = sorted((project / 'skills').glob('maa-agent*'))
    if any((target / source.name).exists() for source in sources):
        raise ValueError('Select a target without existing Maa-Agent skills; preserve local skill customizations')
    if target.is_relative_to(project / 'skills'):
        raise ValueError('Choose the client skill directory as the installation target')
    installed = []
    for source in sources:
        destination = target / source.name
        shutil.copytree(source, destination)
        (destination / 'project.json').write_text(json.dumps({'project_root': str(project)}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        installed.append(str(destination))
    return {'project_root': str(project), 'installed': installed,
            'next': 'Reload skill discovery in the target client; use its existing terminal permissions'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target', required=True, type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(install(args.target), ensure_ascii=False, indent=2))
    except (OSError, ValueError) as error:
        print(json.dumps({'error': str(error)}, ensure_ascii=False))
        raise SystemExit(2)
