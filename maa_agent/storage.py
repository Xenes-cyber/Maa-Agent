"""Independent oldest-first quotas for screenshots and diagnostic logs."""
from contextlib import contextmanager
from pathlib import Path
import os
import re
import shutil
import threading
from .config import ROOT, DATA, RUNTIME, RUNS, option, write_json

_MIB = 1024 ** 2
_ACTIVE_LOGS = set()
_ACTIVE_LOCK = threading.RLock()
_IMAGES = {'.png', '.jpg', '.jpeg', '.bmp', '.webp'}
_LOG_NAME = re.compile(r'\.(?:log|jsonl)(?:\.\d+)?$', re.I)


def protect_log(path, active=True):
    with _ACTIVE_LOCK:
        if active:
            _ACTIVE_LOGS.add(Path(path).resolve())
        else:
            _ACTIVE_LOGS.discard(Path(path).resolve())


def limits(screenshot_mb=None, log_mb=None):
    photos = int(option('MAA_AGENT_SCREENSHOT_MB', 1024) if screenshot_mb is None else screenshot_mb)
    logs = int(option('MAA_AGENT_LOG_MB', option('MAA_AGENT_CACHE_MB', 256)) if log_mb is None else log_mb)
    if photos < 1 or logs < 1:
        raise ValueError('Screenshot and log limits require at least 1 MiB each')
    return photos, logs


def _files(root, exclude_assets=False):
    root = Path(root).resolve()
    if not root.is_dir():
        return
    for folder, directories, names in os.walk(root, followlinks=False):
        here = Path(folder)
        directories[:] = [name for name in directories
                          if not (here / name).is_symlink()
                          and (here / name).resolve().is_relative_to(root)
                          and name not in ('.git', '__pycache__')]
        for name in names:
            path = here / name
            if not path.is_symlink() and path.resolve().is_relative_to(root):
                yield path


def _busy(path):
    if path.name.lower() in ('maafw.log', 'asst.log'):
        finished = False
        for parent in path.parents:
            if parent in (RUNS.resolve(), RUNTIME.resolve()):
                break
            if (parent / 'native-result.json').is_file():
                finished = True
                break
            record = parent / 'result.json'
            if record.is_file():
                import json
                try:
                    finished = json.loads(record.read_text(encoding='utf-8-sig')).get('executor') in (
                        'completed', 'failed', 'cancelled', 'timed_out', 'error')
                except (OSError, ValueError):
                    finished = False
                break
        if not finished:
            return True
    with _ACTIVE_LOCK:
        if path.resolve() in _ACTIVE_LOGS:
            return True
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                      ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.CreateFileW(str(path), 0, 0, None, 3, 128, None)
        if handle == ctypes.c_void_p(-1).value:
            return True
        kernel.CloseHandle(handle)
    try:
        with path.open('r+b') as file:
            if os.name == 'nt':
                import msvcrt
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(file, fcntl.LOCK_UN)
    except (PermissionError, OSError):
        return True
    return False


def trim_cache(keep=None, max_mb=None, apply=True, protected=(), *,
               screenshot_mb=None, log_mb=None, maa_debug_dir=None):
    """Keep records/assets intact; max_mb is the legacy log-budget alias."""
    if keep is not None and keep < 0:
        raise ValueError('keep requires a nonnegative image count')
    if max_mb is not None:
        if log_mb is not None:
            raise ValueError('Choose log_mb or its legacy max_mb alias')
        log_mb = max_mb
    photo_limit, log_limit = limits(screenshot_mb, log_mb)
    protected = {Path(path).resolve() for path in protected}
    roots = [(RUNTIME, True, True), (RUNS, False, True),
             (ROOT / 'debug', False, True), (DATA / 'accounts', False, False)]
    if maa_debug_dir is not None:
        roots.append((Path(maa_debug_dir), False, True))
    seen = set()
    pictures, logs = [], []
    for root, exclude, include_images in roots:
        root = Path(root).resolve()
        for path in _files(root, exclude):
            resolved = path.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            try:
                stat = path.stat()
            except FileNotFoundError:
                continue
            if path.suffix.lower() in _IMAGES:
                if not include_images:
                    continue
                if exclude and any(part in ('vision', 'model', 'resource', 'copilots', 'paradox', 'tools')
                                   for part in path.relative_to(root).parts[:-1]):
                    continue
                pair = [path]
                if any(resolved.is_relative_to((RUNTIME / name).resolve()) for name in ('observations', 'shots')):
                    sidecar = path.with_suffix('.json')
                    if sidecar.is_file() and not sidecar.is_symlink():
                        pair.append(sidecar)
                try:
                    size = sum(p.stat().st_size for p in pair)
                except FileNotFoundError:
                    continue
                pictures.append((stat.st_mtime_ns, pair, size))
            elif _LOG_NAME.search(path.name):
                logs.append((stat.st_mtime_ns, [path], stat.st_size))
    removed, skipped = [], []
    reports = {}
    for kind, groups, budget in (('screenshots', pictures, photo_limit * _MIB),
                                 ('logs', logs, log_limit * _MIB)):
        groups.sort(key=lambda item: (item[0], str(item[1][0])))
        before = total = sum(row[2] for row in groups)
        count = len(groups)
        for _, paths, size in groups:
            excess_count = kind == 'screenshots' and keep is not None and count > keep
            if total <= budget and not excess_count:
                break
            if any(p.resolve() in protected for p in paths) or (kind == 'logs' and _busy(paths[0])):
                skipped.extend(str(p) for p in paths)
                continue
            freed = 0
            for path in paths:
                try:
                    actual = path.stat().st_size
                    if apply:
                        path.unlink()
                    removed.append(str(path))
                    freed += actual
                except FileNotFoundError:
                    freed += 0
                except PermissionError:
                    skipped.append(str(path))
            total = max(0, total - freed)
            if freed:
                count -= 1
        reports[kind] = {'before_bytes': before, 'after_bytes': total,
                         'limit_bytes': budget, 'over_budget': total > budget}
    return {'applied': apply, 'files': removed, 'skipped': skipped,
            'retained_observations': max(0, len(pictures) - sum(1 for _, paths, _ in pictures if str(paths[0]) in removed)),
            'screenshot_mb': photo_limit, 'log_mb': log_limit, 'cache_mb': log_limit,
            **reports, 'maa_debug_dir': str(maa_debug_dir) if maa_debug_dir is not None else None}


@contextmanager
def retention_scope(maa_debug_dir=None, interval=2):
    """Enforce quotas while a task produces logs, including native debug logs."""
    stop = threading.Event()

    def maintain():
        while not stop.wait(interval):
            trim_cache(maa_debug_dir=maa_debug_dir)

    trim_cache(maa_debug_dir=maa_debug_dir)
    thread = threading.Thread(target=maintain, name='maa-retention', daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()
        trim_cache(maa_debug_dir=maa_debug_dir)


def retain_observation(observation, folder, name):
    """Retain task facts even after the corresponding picture ages out."""
    result = dict(observation)
    source = result.get('screenshot')
    if source and Path(source).is_file():
        target = folder / f'{name}.png'
        target.parent.mkdir(parents=True, exist_ok=True)
        if Path(source).resolve() != target.resolve():
            shutil.copy2(source, target)
        result['screenshot'] = str(target)
    write_json(folder / f'{name}.json', result)
    trim_cache(protected=(Path(result['screenshot']),) if result.get('screenshot') else ())
    return result
