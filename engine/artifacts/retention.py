"""Independent oldest-first quotas for screenshots and diagnostic logs."""
import os
import re
import shutil
import threading
import time
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

from ..config import DATA, ROOT, RUNS, RUNTIME, option, read_json, write_json
from ..execution import TERMINAL_EXECUTORS

_MIB = 1024 ** 2
_ACTIVE_LOGS = set()
_ACTIVE_LOCK = threading.RLock()
_IMAGES = {'.png', '.jpg', '.jpeg', '.bmp', '.webp'}
_LOG_NAME = re.compile(r'\.(?:log|jsonl)(?:\.\d+)?$', re.I)
_CLEANUP_LOCK = threading.RLock()
_RETENTION_LOCK = threading.RLock()
_RETENTION = None
_LAST_CHECKPOINT = float('-inf')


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


def _files(root):
    """Yield quota candidates inside a resolved root, retaining the original display path."""
    if not root.is_dir():
        return
    for folder, directories, names in os.walk(root, followlinks=False):
        here = Path(folder)
        directories[:] = [name for name in directories
                          if name not in ('.git', '__pycache__')
                          and not (here / name).is_symlink()
                          and (here / name).resolve().is_relative_to(root)]
        for name in names:
            path = here / name
            image = path.suffix.lower() in _IMAGES
            if not image and not _LOG_NAME.search(name):
                continue
            if path.is_symlink():
                continue
            resolved = path.resolve()
            if resolved.is_relative_to(root):
                yield path, resolved, image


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
                try:
                    result = read_json(record)
                    finished = isinstance(result, dict) and result.get('executor') in TERMINAL_EXECUTORS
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
        # Test the cleanup operation's DELETE access while sharing readers/writers.
        handle = kernel.CreateFileW(str(path), 0x10000, 7, None, 3, 128, None)
        if handle == ctypes.c_void_p(-1).value:
            return True
        kernel.CloseHandle(handle)
    try:
        with path.open('r+b') as file:
            import msvcrt
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
    except (PermissionError, OSError):
        return True
    return False


def trim_cache(keep=None, max_mb=None, apply=True, protected=(), *,
               screenshot_mb=None, log_mb=None, maa_debug_dir=None, maa_debug_dirs=()):
    with _CLEANUP_LOCK:
        return _trim_cache(keep, max_mb, apply, protected, screenshot_mb=screenshot_mb,
                           log_mb=log_mb, maa_debug_dir=maa_debug_dir, maa_debug_dirs=maa_debug_dirs)


def _trim_cache(keep=None, max_mb=None, apply=True, protected=(), *,
                screenshot_mb=None, log_mb=None, maa_debug_dir=None, maa_debug_dirs=()):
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
    roots.extend((Path(root), False, True) for root in maa_debug_dirs)
    seen = set()
    pictures, logs = [], []
    paired_dirs = tuple((RUNTIME / name).resolve() for name in ('observations', 'shots'))
    for root, exclude, include_images in roots:
        root = Path(root).resolve()
        for path, resolved, image in _files(root):
            if resolved in seen:
                continue
            seen.add(resolved)
            if image:
                if not include_images:
                    continue
                if exclude and any(part in ('vision', 'model', 'resource', 'copilots', 'paradox', 'tools')
                                   for part in path.relative_to(root).parts[:-1]):
                    continue
            try:
                stat = path.stat()
                if not image:
                    logs.append((stat.st_mtime_ns, [path], stat.st_size))
                    continue
                pair, size = [path], stat.st_size
                if any(resolved.is_relative_to(directory) for directory in paired_dirs):
                    for suffix in ('.json', '.ocr.json'):
                        sidecar = path.with_suffix(suffix)
                        if sidecar.is_file() and not sidecar.is_symlink():
                            size += sidecar.stat().st_size
                            pair.append(sidecar)
                pictures.append((stat.st_mtime_ns, pair, size))
            except FileNotFoundError:
                continue
    removed, skipped = [], []
    retained = len(pictures)
    reports = {}
    for kind, groups, budget in (('screenshots', pictures, photo_limit * _MIB),
                                 ('logs', logs, log_limit * _MIB)):
        groups.sort(key=lambda item: (item[0], str(item[1][0])))
        before = total = sum(row[2] for row in groups)
        count = len(groups)
        for _, paths, _ in groups:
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
                    if kind == 'screenshots' and path == paths[0]:
                        retained -= 1
                    freed += actual
                except FileNotFoundError:
                    continue
                except PermissionError:
                    skipped.append(str(path))
            total = max(0, total - freed)
            if freed:
                count -= 1
        reports[kind] = {'before_bytes': before, 'after_bytes': total,
                         'limit_bytes': budget, 'over_budget': total > budget}
    return {'applied': apply, 'files': removed, 'skipped': skipped,
            'retained_observations': retained,
            'screenshot_mb': photo_limit, 'log_mb': log_limit, 'cache_mb': log_limit,
            **reports, 'maa_debug_dir': str(maa_debug_dir) if maa_debug_dir is not None else None}


def retention_checkpoint(maa_debug_dir=None, protected=(), interval=2):
    """Standalone captures check periodically; active tasks use their maintainer."""
    global _LAST_CHECKPOINT
    with _RETENTION_LOCK:
        if _RETENTION is not None:
            _register_debug(_RETENTION, maa_debug_dir)
            return
        if time.monotonic() - _LAST_CHECKPOINT < interval:
            return
        _LAST_CHECKPOINT = time.monotonic()
    trim_cache(maa_debug_dir=maa_debug_dir, protected=protected)


def _register_debug(scope, directory):
    if directory is not None:
        path = Path(directory).resolve()
        if path not in scope['dirs']:
            scope['dirs'].add(path)
            scope['wake'].set()


def _maintain_scope(scope):
    while not scope['stop'].is_set():
        with _RETENTION_LOCK:
            delay = min(scope['intervals'], default=2)
        scope['wake'].wait(delay)
        scope['wake'].clear()
        if scope['stop'].is_set():
            break
        with _RETENTION_LOCK:
            roots = tuple(scope['dirs'])
        trim_cache(maa_debug_dirs=roots)


@contextmanager
def retention_scope(maa_debug_dir=None, interval=2):
    """Nested operations share one process-local cleanup thread and quota scope."""
    global _RETENTION, _LAST_CHECKPOINT
    with _RETENTION_LOCK:
        scope = _RETENTION
        if scope is None:
            scope = {'users': 0, 'dirs': set(), 'intervals': Counter(),
                     'stop': threading.Event(), 'wake': threading.Event()}
            if maa_debug_dir is not None:
                scope['dirs'].add(Path(maa_debug_dir).resolve())
            trim_cache(maa_debug_dirs=tuple(scope['dirs']))
            scope['thread'] = threading.Thread(target=_maintain_scope, args=(scope,),
                                                name='maa-retention', daemon=True)
            _RETENTION = scope
        else:
            _register_debug(scope, maa_debug_dir)
        old_delay = min(scope['intervals'], default=interval)
        scope['users'] += 1
        scope['intervals'][interval] += 1
        if interval < old_delay:
            scope['wake'].set()
        if scope['users'] == 1:
            scope['thread'].start()
    try:
        yield
    finally:
        with _RETENTION_LOCK:
            scope['users'] -= 1
            scope['intervals'][interval] -= 1
            if not scope['intervals'][interval]:
                del scope['intervals'][interval]
            last = scope['users'] == 0
            if last:
                _RETENTION = None
                scope['stop'].set()
                scope['wake'].set()
        if last:
            scope['thread'].join()
            trim_cache(maa_debug_dirs=tuple(scope['dirs']))
            _LAST_CHECKPOINT = time.monotonic()


def _copy_masked_screenshot(source, target, boxes):
    """A retained copy must not expose pixels hidden by its OCR record."""
    from io import BytesIO

    from PIL.Image import open as open_image

    from ..config import write_bytes

    with open_image(source) as image:
        if image.size != (1280, 720):
            raise ValueError('Cannot apply UID masks outside a normalized capture')
        masked = image.convert('RGB')
    masked.info.clear()
    regions = [(x, y, x + width, y + height) for x, y, width, height in boxes]
    if source == target and not any(masked.crop(region).getbbox() for region in regions):
        return
    for region in regions:
        masked.paste((0, 0, 0), region)
    buffer = BytesIO()
    masked.save(buffer, format='PNG')
    write_bytes(target, buffer.getvalue())


def retain_observation(observation, folder, name):
    """Keep a protected milestone and its OCR in the supplied evidence directory."""
    from ..device.recognition.uid import redact_diagnostics
    from .observations import compact, full_disk_output, prepare_frame, record_ocr_raw

    if not re.fullmatch(r'[\w-]+', name) or name.casefold() in ('ocr_raw', 'request', 'result'):
        raise ValueError('Expected a local observation name')
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f'{name}.png'
    if any(path.is_symlink() for path in (target, target.with_suffix('.json'), folder / 'ocr_raw.json')):
        raise ValueError('Observation files must stay in the evidence directory')
    public, boxes = prepare_frame(observation)
    result = redact_diagnostics(public)
    source = result.get('screenshot')
    if source and Path(source).is_file():
        source = Path(source)
        try:
            if boxes:
                _copy_masked_screenshot(source, target, boxes)
            elif source.resolve() != target.resolve():
                shutil.copy2(source, target)
            result['screenshot'] = str(target)
        except (ImportError, OSError, ValueError):
            # A missing or unreadable image must not lose the record or trigger an unmasked copy.
            result['screenshot'] = None
            result['screenshot_available'] = False
    if full_disk_output():
        write_json(folder / f'{name}.json', result)
    else:
        record_ocr_raw(folder, name, result)
        write_json(folder / f'{name}.json', compact(result))
    retention_checkpoint(protected=(Path(result['screenshot']),) if result.get('screenshot') else ())
    return result
