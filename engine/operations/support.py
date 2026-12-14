"""Local diagnostic bundles contain only known categories, versions and counters."""

import json
import re
from pathlib import Path
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from .. import __version__, config
from ..artifacts.diagnostics import explain
from ..errors import NotFound
from ..execution.runner import run_folder
from .doctor import diagnose

_CHECKS = ('configuration', 'maa_core', 'resources', 'maafw', 'pillow', 'numpy', 'git')
_COUNTS = ('steps', 'tried', 'ocr', 'waits', 'screencap_failures', 'errors', 'taskchains')
_EXECUTORS = ('running', 'completed', 'failed', 'error', 'timed_out', 'cancelled', 'stalled', 'queued')
_OUTCOMES = ('full_clear', 'partial_clear', 'failed', 'unknown', 'unverified', 'cleared', 'success')


def _choice(value, allowed):
    return value if value in allowed else 'unknown'


def _version(value):
    return isinstance(value, str) and re.fullmatch(r'v?[0-9]{1,4}(?:\.[0-9]{1,4}){1,3}', value)


def _environment():
    result = diagnose(check_device=False)
    checks = {}
    for row in result['checks']:
        name = row['name']
        if name not in _CHECKS:
            continue
        checks[name] = {'status': _choice(row.get('status'), ('passed', 'failed', 'warning', 'skipped'))}
        if name in ('maafw', 'pillow', 'numpy') and _version(row.get('detail')):
            checks[name]['version'] = row['detail']
    return {'maa_agent': __version__, 'system': _choice(result['system'], ('Windows', 'Linux', 'Darwin')),
            'architecture': _choice(result['architecture'], ('AMD64', 'x86_64', 'ARM64', 'arm64', 'x86', 'aarch64')),
            'python': result['python'] if _version(result['python']) else 'unknown',
            'checks': checks, 'device_checks': 'skipped'}


def _task(run_id):
    folder = run_folder(run_id)
    if not folder.is_dir():
        raise NotFound('Unknown run')
    path = folder / 'result.json'
    result = config.read_json(path) if path.is_file() else {}
    facts = explain(run_id)
    return {'executor': _choice(result.get('executor'), _EXECUTORS),
            'game_result': _choice(result.get('game_result'), _OUTCOMES),
            'totals': {key: facts['totals'][key] for key in _COUNTS},
            'truncated': bool(facts['truncated']), 'has_evidence': bool(facts['evidence'] or result.get('evidence'))}


def bundle(run_id, output=None):
    target = Path(output).expanduser().absolute() if output else config.RUNTIME / f'maa-support-{uuid4().hex[:10]}.zip'
    if target.suffix.lower() != '.zip':
        raise ValueError('Choose a .zip file')
    reports = {'why.json': _task(run_id), 'doctor.json': _environment()}
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with ZipFile(target, mode='x') as archive:
            for name, report in reports.items():
                archive.writestr(ZipInfo(name), json.dumps(report, indent=2), compress_type=ZIP_DEFLATED)
    except FileExistsError as error:
        raise ValueError('Choose a fresh ZIP path to preserve the existing file') from error
    return {'file': str(target), 'members': sorted(reports), 'uploaded': False, 'device_access': False}
