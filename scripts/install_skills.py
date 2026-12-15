"""Install the repository's portable skill folders into an explicit client path."""
import argparse
import json
import sys
from pathlib import Path


def install(target, update=False):
    if __name__ == '__main__':
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from maa_agent.operations.skills import install as install_bundle
    return install_bundle(target, update)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target', required=True, type=Path)
    parser.add_argument('--update', action='store_true', help='Refresh bundled skill files in an existing installation')
    args = parser.parse_args()
    try:
        print(json.dumps(install(args.target, args.update), ensure_ascii=False, indent=2))
    except (OSError, ValueError) as error:
        print(json.dumps({'error': str(error)}, ensure_ascii=False))
        raise SystemExit(2) from error
