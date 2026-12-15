"""Locate a log window, then read its records within a shared byte budget."""
import json
import re
from datetime import UTC, datetime, timedelta

STAMP = re.compile(r'^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:\.\d+)?)\]')
_BEFORE = timedelta(seconds=3)
_AFTER = timedelta(seconds=5)
_BYTE_BUDGET = 16 * 1024**2


CALLBACK = re.compile(r'append_callback\s*\|\s*(\w+)\s+(\{.*)')


def decode_callback(line, parsed):
    callback = CALLBACK.search(line)
    if callback:
        try:
            body, _ = json.JSONDecoder().raw_decode(callback[2])
            return {'event': callback[1], 'body': body}
        except ValueError:
            pass
    return parsed


def timestamp(value):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError('Expected an ISO timestamp')
    value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    return value.astimezone(UTC)


def required_timestamp(value) -> datetime:
    parsed = timestamp(value)
    if parsed is None:
        raise ValueError('Expected an ISO timestamp')
    return parsed


def _parse_log_line(line):
    match = STAMP.match(line)
    if match:
        return timestamp(match[1]), None
    parsed = None
    if line.startswith('{'):
        try:
            parsed = json.loads(line)
            return timestamp(parsed.get('observed_at')), parsed
        except ValueError:
            # A usable callback may have a malformed timestamp.
            pass
    return None, parsed


def log_time(line):
    return _parse_log_line(line)[0]


def window_slice(path, start, end, budget):
    """Locate the requested time before applying the retained-byte budget."""
    size = path.stat().st_size
    indexed = False
    offset = max(0, size - budget)
    with path.open('rb') as file:
        if start is not None:
            low, high = 0, size
            indexed = True
            while high - low > 65536:
                middle = (low + high) // 2
                file.seek(middle)
                file.readline()
                found = None
                for _ in range(128):
                    line = file.readline(16384)
                    if not line:
                        break
                    found = log_time(line.decode('utf-8-sig', errors='replace'))
                    if found is not None:
                        break
                if found is None:
                    indexed = False
                    break
                if found < start - _BEFORE:
                    low = file.tell()
                else:
                    high = middle
            if indexed:
                offset = low
        file.seek(offset)
        if offset and not indexed:
            file.readline()
        offset = file.tell()
        data, used, cut = [], 0, False
        while True:
            line = file.readline(budget - used + 1)
            if not line:
                break
            at = log_time(line.decode('utf-8-sig', errors='replace'))
            if at is not None and start is not None and at < start - _BEFORE:
                continue
            if at is not None and end is not None and at > end + _AFTER:
                break
            if used + len(line) > budget:
                cut = True
                break
            data.append(line)
            used += len(line)
    return b''.join(data), offset, indexed, cut or (offset > 0 and not indexed)


def read_records(roots, start, end):
    files, seen, total_bytes, truncated = [], set(), 0, False
    records = []
    for root in roots:
        paths = sorted((p for p in root.rglob('*') if re.search(r'\.(?:log|jsonl)(?:\.\d+)?$', p.name, re.I) and p.is_file()),
                       key=lambda p: p.stat().st_mtime, reverse=True) if root.is_dir() else []
        for path in paths:
            if path.is_symlink():
                continue
            resolved = path.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            source_path = str(resolved)
            remaining = _BYTE_BUDGET - total_bytes
            if remaining <= 0:
                truncated = True
                break
            try:
                data, offset, indexed, cut = window_slice(path, start, end, remaining)
            except OSError as error:
                files.append({'path': source_path, 'error': str(error)})
                truncated = True
                continue
            total_bytes += len(data)
            truncated |= cut
            files.append({'path': source_path, 'bytes_read': len(data), 'tail_only': bool(offset and not indexed), 'window_indexed': indexed})
            for number, line in enumerate(data.decode('utf-8-sig', errors='replace').splitlines(), 1):
                at, parsed = _parse_log_line(line)
                if at and ((start and at < start - _BEFORE) or (end and at > end + _AFTER)):
                    continue
                source = {'path': source_path, 'line': number, 'tail_offset': offset}
                records.append((at, line, parsed, source))
    # Stable sorting retains file and line order for tied or absent timestamps.
    earliest = datetime.min.replace(tzinfo=UTC)
    records.sort(key=lambda record: record[0] or earliest)
    return records, files, total_bytes, truncated
