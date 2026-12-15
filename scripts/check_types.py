"""Run Pyright against the same import tree as the wheel, with checkout diagnostics."""
import json
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


def project(directory):
    tools = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['tool']
    settings = tools['pyright']
    targets = {Path(path) for path in settings['include'] + tools['maa-agent']['typecheck']}
    sources = {}
    include = []
    matched = set()
    for package, source in tools['setuptools']['package-dir'].items():
        for path in (ROOT / source).rglob('*.py'):
            dest = directory.joinpath(*package.split('.'), path.relative_to(ROOT / source))
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, dest)
            relative = path.relative_to(ROOT)
            sources[dest] = relative
            coverage = {target for target in targets if relative.is_relative_to(target)}
            if coverage:
                include.append(dest.relative_to(directory).as_posix())
                matched.update(coverage)
    if targets != matched:
        raise ValueError(f'No packaged Python sources found for {targets - matched}')
    settings['include'] = sorted(include)
    (directory / 'pyrightconfig.json').write_text(json.dumps(settings), encoding='utf-8')
    return sources, len(include)


def main():
    with TemporaryDirectory(prefix='maa-agent-types-') as temp:
        directory = Path(temp).resolve()
        sources, expected = project(directory)
        result = subprocess.run([sys.executable, '-m', 'pyright', '--outputjson', '--pythonpath', sys.executable],
                                cwd=directory, text=True, encoding='utf-8', stdout=subprocess.PIPE, check=False)
        if not result.stdout:
            raise SystemExit(result.returncode or 1)
        report = json.loads(result.stdout)
        for row in report['generalDiagnostics']:
            file = Path(row['file'])
            start = row['range']['start']
            print(f"{sources.get(file, file)}:{start['line'] + 1}:{start['character'] + 1} "
                  f"{row['severity']} {row['message']} ({row.get('rule', 'pyright')})")
        counts = report['summary']
        print(f"Pyright checked {counts['filesAnalyzed']} files, {counts['errorCount']} errors, "
              f"{counts['warningCount']} warnings")
        if counts['filesAnalyzed'] != expected:
            raise RuntimeError(f'Expected Pyright to analyze {expected} files')
        return result.returncode


if __name__ == '__main__':
    sys.exit(main())
