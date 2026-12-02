"""Bounded temporary evidence and durable task observations."""
from pathlib import Path
import shutil
from .config import RUNTIME, option, write_json


def trim_cache(keep=None, max_mb=None, apply=True, protected=()):
    keep = int(option('MAA_AGENT_MAX_OBSERVATIONS', 200) if keep is None else keep)
    max_mb = int(option('MAA_AGENT_CACHE_MB', 256) if max_mb is None else max_mb)
    if keep < 0 or max_mb < 1:
        raise ValueError('Cache limits require keep >= 0 and max_mb >= 1')
    groups = []
    protected = {Path(path).resolve() for path in protected}
    for folder in (RUNTIME / 'observations', RUNTIME / 'shots'):
        for path in folder.glob('*.png'):
            if path.is_symlink():
                continue
            try:
                pair = [p for p in (path, path.with_suffix('.json')) if p.is_file() and not p.is_symlink()]
                groups.append((path.stat().st_mtime, pair, sum(p.stat().st_size for p in pair)))
            except FileNotFoundError:
                continue
    groups.sort(reverse=True, key=lambda row: row[0])
    used = 0
    retained = 0
    removed = []
    skipped = []
    for index, (_, paths, size) in enumerate(groups):
        pinned = any(path.resolve() in protected for path in paths)
        if not pinned and (retained >= keep or used + size > max_mb * 1024**2):
            for path in paths:
                try:
                    if apply:
                        path.unlink()
                    removed.append(str(path))
                except (PermissionError, FileNotFoundError):
                    skipped.append(str(path))
        else:
            retained += 1
            used += size
    logs = sorted((RUNTIME / 'framework/debug').glob('maafw*.log'),
                  key=lambda p: p.stat().st_mtime, reverse=True)
    log_size = used
    for index, path in enumerate(logs):
        log_size += path.stat().st_size
        if index and path.name != 'maafw.log' and log_size > max_mb * 1024**2 and not path.is_symlink():
            try:
                if apply:
                    path.unlink()
                removed.append(str(path))
            except (PermissionError, FileNotFoundError):
                skipped.append(str(path))
    return {'applied': apply, 'files': removed, 'skipped': skipped,
            'retained_observations': retained, 'cache_mb': max_mb}


def retain_observation(observation, folder, name):
    """Pin a task milestone outside the rotating observation cache."""
    result = dict(observation)
    source = result.get('screenshot')
    if source and Path(source).is_file():
        target = folder / f'{name}.png'
        target.parent.mkdir(parents=True, exist_ok=True)
        if Path(source).resolve() != target.resolve():
            shutil.copy2(source, target)
        result['screenshot'] = str(target)
    write_json(folder / f'{name}.json', result)
    return result
