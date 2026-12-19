"""Bounded log segments and subprocess output capture."""
import re
import threading
import time
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path

from ..artifacts.retention import limits, protect_log

_TAIL_CHUNK = 8192
_TAIL_BUDGET = 64 * 1024
_TAIL_LINE = 4096
_OMITTED = '[oversized log line omitted]'


def recent_log_lines(folder: Path, limit: int = 12) -> list[str]:
    """Read only the newest complete records, sharing a byte budget across rotated logs."""
    segments = sorted((p for p in folder.glob('cli.[0-9]*.log') if p.stem[4:].isdigit()),
                      key=lambda p: int(p.stem[4:]), reverse=True)
    recent: list[str] = []
    budget = _TAIL_BUDGET
    for path in (folder / 'cli.log', *segments):
        needed = limit - len(recent)
        if not needed or not budget:
            break
        chunks = []
        newlines = 0
        try:
            with path.open('rb') as log:
                offset = log.seek(0, 2)
                # One extra delimiter distinguishes a whole record from a partial first line.
                while offset and budget and newlines <= needed:
                    size = min(offset, budget, _TAIL_CHUNK)
                    offset -= size
                    log.seek(offset)
                    chunk = log.read(size)
                    budget -= size
                    chunks.append(chunk)
                    newlines += chunk.count(b'\n')
        except FileNotFoundError:
            continue
        data = b''.join(reversed(chunks))
        if not offset:
            data = data.removeprefix(b'\xef\xbb\xbf')
        lines = data.splitlines()
        if offset and lines:
            # Never publish a partial UID from the leading edge of a capped read.
            lines[0] = _OMITTED.encode()
        recent = [line.decode('utf-8', errors='replace') if len(line) <= _TAIL_LINE else _OMITTED
                  for line in lines[-needed:]] + recent
    return recent


class BinaryLog:
    def __init__(self, path, max_bytes=None):
        self.path = Path(path)
        self.limit = max_bytes or min(8, limits()[1]) * 1024**2
        self.lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.file = None

    def __enter__(self):
        with self.path.open('wb'):
            pass
        self._open()
        return self

    def _open(self):
        # The CRT handle shares reads and writes while retaining delete protection.
        self.file = self.path.open('ab')
        protect_log(self.path)
        self.file.seek(0, 2)

    def _close(self, unprotect=True):
        if self.file is not None:
            self.file.close()
            self.file = None
        if unprotect:
            protect_log(self.path, False)

    def _stream(self):
        if self.file is None:
            raise ValueError('I/O operation on closed log')
        return self.file

    def write(self, data):
        with self.lock:
            if len(data) > self.limit:
                data = data[-self.limit:]
            if self._stream().tell() + len(data) > self.limit:
                self._close(unprotect=False)
                segment = self.path.with_name(f'{self.path.stem}.{time.time_ns()}{self.path.suffix}')
                try:
                    self.path.rename(segment)
                except FileNotFoundError:
                    pass
                except PermissionError:
                    with self.path.open('wb'):
                        pass
                self._open()
            stream = self._stream()
            stream.write(data)
            stream.flush()
        return len(data)

    def flush(self):
        with self.lock:
            self._stream().flush()

    def __exit__(self, *args):
        with self.lock:
            self._close()


class TextLog:
    encoding = 'utf-8'

    def __init__(self, writer):
        self.writer = writer

    def write(self, text):
        self.writer.write(text.encode('utf-8', errors='replace'))
        return len(text)

    def flush(self):
        self.writer.flush()

    def isatty(self):
        return False


@contextmanager
def text_log(path):
    with BinaryLog(path) as binary:
        yield TextLog(binary)


@contextmanager
def worker_log(path):
    with text_log(path) as output, redirect_stdout(output), redirect_stderr(output):
        yield


class ProcessLog:
    def __init__(self, path, drain_timeout=2, on_failure=None):
        self.writer = BinaryLog(path)
        self.thread = None
        self.error = None
        self.stop = threading.Event()
        self.drain_timeout = drain_timeout
        self.drain_incomplete = False
        self.failure_seen = threading.Event()
        self.pending_line = b''
        self.on_failure, self.failure_thread, self.failure_callback_error = on_failure, None, None

    def mark_failure(self):
        if self.failure_seen.is_set():
            return
        self.failure_seen.set()
        callback = self.on_failure
        if callback is not None:
            def capture():
                try:
                    callback()
                except Exception as error:
                    self.failure_callback_error = str(error)
            thread = threading.Thread(target=capture, name='maa-failure-capture', daemon=True)
            thread.start()
            self.failure_thread = thread

    def __enter__(self):
        self.writer.__enter__()
        return self

    def attach(self, pipe):
        def consume():
            try:
                with pipe:
                    read = getattr(pipe, 'read1', pipe.read)
                    while True:
                        data = read(65536)
                        if not data or self.stop.is_set():
                            if re.search(rb'\b(?:TaskChainError|SubTaskError|ERROR|ERR)\b', self.pending_line):
                                self.mark_failure()
                            break
                        lines = (self.pending_line + data).split(b'\n')
                        self.pending_line = lines.pop()[-65536:]
                        if any(re.search(rb'\b(?:TaskChainError|SubTaskError|ERROR|ERR)\b', line) for line in lines):
                            self.mark_failure()
                        try:
                            with self.writer.lock:
                                if self.stop.is_set():
                                    break
                                self.writer.write(data)
                        except OSError as error:
                            self.error = error
            except OSError as error:
                self.error = error
        thread = threading.Thread(target=consume, name='maa-log-output', daemon=True)
        thread.start()
        self.thread = thread

    def __exit__(self, *args):
        if self.thread is not None:
            self.thread.join(self.drain_timeout)
            if self.thread.is_alive():
                self.drain_incomplete = True
                self.stop.set()
        self.writer.__exit__(*args)
        if self.failure_thread is not None:
            self.failure_thread.join(2)
        if self.error is not None and args[0] is None:
            raise self.error
