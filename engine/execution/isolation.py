"""Opt-in ownership verified from a live ADB serial and two current home frames."""
import ctypes
import hashlib
import json
import os
import re
import subprocess
from contextlib import contextmanager
from contextvars import ContextVar
from ctypes import wintypes
from dataclasses import dataclass

from .. import config
from ..errors import InterventionRequired

_active = ContextVar('verified_controller', default=None)


def _reject(reason):
    raise InterventionRequired(f'identity_not_verified: {reason}')


def _digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


@dataclass(frozen=True, repr=False)
class Binding:
    address: str
    serial: str
    account: str
    uid: str
    roi: tuple[int, int, int, int]

    @property
    def account_id(self):
        return _digest(self.uid)

    @property
    def keys(self):
        # Separate claims prevent aliases of one device or UID from overlapping.
        return {'address': _digest(self.address), 'serial': _digest(self.serial.casefold()),
                'account': _digest(self.account.casefold()), 'uid': self.account_id}

    @property
    def fingerprint(self):
        return _digest(json.dumps([self.keys, self.roi], sort_keys=True))


def configured():
    local = config.local_options()

    def value(name: str, default: str = '') -> str:
        key = 'MAA_AGENT_' + name
        return os.environ.get(key, local.get(key, default)).strip()

    mode = value('CONTROL_SCOPE', 'global')
    if mode == 'global':
        return None
    if mode != 'verified':
        _reject('control_scope requires global or verified')
    address, serial = value('VERIFIED_ADDRESS'), value('VERIFIED_SERIAL')
    account, uid = value('VERIFIED_ACCOUNT'), value('VERIFIED_UID')
    if (not re.fullmatch(r'127\.0\.0\.1:[1-9][0-9]{0,4}', address) or int(address.split(':')[1]) > 65535
            or not re.fullmatch(r'[a-zA-Z0-9._-]{4,128}', serial)
            or serial.casefold() in ('unknown', 'null', 'none', '0123456789abcdef') or not serial.strip('0')
            or not re.fullmatch(r'[\w-]{1,64}', account) or account.casefold() == 'current'
            or not re.fullmatch('[1-9][0-9]{5,15}', uid)):
        _reject('bind a loopback address, serial, named account and numeric UID')
    try:
        x, y, w, h = json.loads(value('VERIFIED_UID_ROI'))
        if (not all(type(n) is int for n in (x, y, w, h)) or not (0 < w <= 500 and 0 < h <= 110)
                or not (0 <= x <= 1280 - w and 0 <= y <= 720 - h)):
            raise ValueError
    except (TypeError, ValueError):
        _reject('verified_uid_roi must tightly enclose the UID label and digits on the home screen')
    return Binding(address, serial, account, uid, (x, y, w, h))


def check_pin(expected):
    if expected is not None:
        binding = configured()
        if binding is None or binding.fingerprint != expected:
            _reject('the verified binding changed after submission')


def _check_serial(settings, binding):
    result = subprocess.run([str(settings.adb), '-s', settings.device, 'shell', 'getprop', 'ro.serialno'],
                            capture_output=True, text=True, encoding='utf-8', timeout=5,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode or result.stdout.strip() != binding.serial:
        _reject('live ADB serial does not match the configured instance')


def _matches(words, binding):
    if not 1 <= len(words) <= 3:
        return False
    x, y, w, h = binding.roi
    for word in words:
        bx, by, bw, bh = word['box']
        if not (word['score'] >= .9 and x <= bx < bx + bw <= x + w and y <= by < by + bh <= y + h):
            return False
    label = ''.join(word['text'].strip() for word in sorted(words, key=lambda word: word['box'][0]))
    return bool(re.fullmatch(r'UID\s*[:：]?\s*' + binding.uid, label, re.IGNORECASE | re.ASCII))


def verify(settings, binding):
    from ..device.vision import Vision
    try:
        _check_serial(settings, binding)
        vision = Vision(settings, readonly=True)
        for _ in range(2):
            if vision.observe(save=False, detail='state', maintain_cache=False).get('state') != 'home' or not _matches(
                    vision.read_words(binding.roi, image=vision.last_image), binding):
                _reject('two matching live home UID observations are required')
        _check_serial(settings, binding)
    except InterventionRequired:
        raise
    except Exception:
        _reject('could not confirm the live device and account')


class _Overlapped(ctypes.Structure):
    _fields_ = [('Internal', ctypes.c_size_t), ('InternalHigh', ctypes.c_size_t),
                ('Offset', wintypes.DWORD), ('OffsetHigh', wintypes.DWORD), ('hEvent', wintypes.HANDLE)]


@contextmanager
def _shared_device_lock(path):
    """Share byte zero only with other verified leases. Legacy locks stay exclusive."""
    import msvcrt
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    signature = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(_Overlapped)]
    kernel.LockFileEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, *signature[1:]]
    kernel.UnlockFileEx.argtypes = signature
    offset = _Overlapped()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as file:
        handle = msvcrt.get_osfhandle(file.fileno())
        if not kernel.LockFileEx(handle, 1, 0, 1, 0, ctypes.byref(offset)):  # FAIL_IMMEDIATELY, shared
            if (code := ctypes.get_last_error()) == 33:  # ERROR_LOCK_VIOLATION
                raise TimeoutError('Device is exclusively locked')
            raise ctypes.WinError(code)
        try:
            yield
        finally:
            if not kernel.UnlockFileEx(handle, 0, 1, 0, ctypes.byref(offset)):
                raise ctypes.WinError(ctypes.get_last_error())


def acquire(stack, directory, binding):
    path = directory / 'device.lock'
    if binding is None:
        stack.enter_context(config.file_lock(path, timeout=0))
        return
    stack.enter_context(_shared_device_lock(path))
    for kind, digest in binding.keys.items():
        stack.enter_context(config.file_lock(directory / f'{kind}-{digest}.lock', timeout=0))


def active():
    return _active.get()


@contextmanager
def activate(binding):
    token = _active.set(binding)
    try:
        yield
    finally:
        _active.reset(token)
