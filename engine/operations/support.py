"""Local diagnostic bundles contain only known categories, versions and counters."""

import json
import re
from pathlib import Path
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from .. import __version__, config
from ..artifacts.diagnostics import explain
from ..errors import NotFound, saved_error_code
from ..execution.runner import run_folder
from .doctor import diagnose

_CHECKS = ('configuration', 'maa_core', 'resources', 'maafw', 'pillow', 'numpy', 'git')
_COUNTS = ('steps', 'tried', 'ocr', 'waits', 'screencap_failures', 'errors', 'taskchains')
_EXECUTORS = ('queued', 'starting', 'running', 'completed', 'failed', 'error', 'timed_out', 'cancelled', 'stalled')
_OUTCOMES = ('full_clear', 'partial_clear', 'failed', 'unknown', 'unverified', 'cleared', 'success', 'not_applicable')
_KINDS = ('account-sync', 'advance-chain', 'advance-stage', 'copilot', 'copilot-practice', 'daily', 'fight',
          'guarded-swipe', 'guarded-tap', 'inspect-missing', 'inspect-operator',
          'level-operator', 'navigation', 'reclamation', 'recovery', 'resume', 'roguelike', 'save-auto-deploy',
          'sss', 'story', 'training', 'training-batch', 'ui', 'ui-batch', 'ui-session')
_ERRORS = ('bad_arguments', 'chain_preflight', 'currency_guard_stopped', 'device_busy', 'environment',
           'execution_failed', 'intervention_required', 'invalid_copilot', 'no_progress', 'not_found',
           'setup_incomplete', 'timeout', 'upstream_format')
_CORE_VERSION = re.compile(r'v?[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}')


def _choice(value, allowed):
    return value if isinstance(value, str) and value in allowed else 'unknown'


def _version(value):
    return isinstance(value, str) and re.fullmatch(r'v?[0-9]{1,4}(?:\.[0-9]{1,4}){1,2}', value)


def _installed_core(detail):
    if not isinstance(detail, str):
        return None
    versions = {line.removeprefix('MaaCore ') for line in detail.splitlines() if line.startswith('MaaCore ')}
    if len(versions) == 1:
        version = versions.pop()
        if _CORE_VERSION.fullmatch(version):
            return version
    return None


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
        if name == 'maa_core' and row.get('status') == 'passed':
            version = _installed_core(row.get('detail'))
            if version:
                checks[name]['version'] = version
    return {'maa_agent': __version__, 'system': _choice(result['system'], ('Windows', 'Linux', 'Darwin')),
            'architecture': _choice(result['architecture'], ('AMD64', 'x86_64', 'ARM64', 'arm64', 'x86', 'aarch64')),
            'python': result['python'] if _version(result['python']) else 'unknown',
            'checks': checks, 'device_checks': 'skipped'}


def _kind(result, folder):
    context = result.get('context')
    if not isinstance(context, dict) or 'kind' not in context:
        try:
            request = config.read_json(folder / 'request.json')
        except (OSError, ValueError):
            return 'unknown'
        context = request.get('context') if isinstance(request, dict) else None
    return _choice(context.get('kind'), _KINDS) if isinstance(context, dict) else 'unknown'


def _task(run_id):
    folder = run_folder(run_id, allow_prefix=True)
    if not folder.is_dir():
        raise NotFound('Unknown run')
    path = folder / 'result.json'
    result = config.read_json(path) if path.is_file() else {}
    facts = explain(folder.name)
    native = result.get('native')
    native = native if isinstance(native, dict) else {}
    version = result.get('core_version') or native.get('core_version')
    recorded = isinstance(version, str) and _CORE_VERSION.fullmatch(version)
    return {'kind': _kind(result, folder), 'executor': _choice(result.get('executor'), _EXECUTORS),
            'game_result': _choice(result.get('game_result'), _OUTCOMES),
            'error_code': _choice(saved_error_code(result), _ERRORS),
            'core_version': version if recorded else 'unknown',
            'core_version_source': 'task' if recorded else 'unknown',
            'totals': {key: facts['totals'][key] for key in _COUNTS},
            'truncated': bool(facts['truncated']), 'has_evidence': bool(facts['evidence'] or result.get('evidence'))}


def bundle(run_id, output=None):
    target = Path(output).expanduser().absolute() if output else config.RUNTIME / f'maa-support-{uuid4().hex[:10]}.zip'
    if target.suffix.lower() != '.zip':
        raise ValueError('Choose a .zip file')
    task = _task(run_id)
    environment = _environment()
    installed = environment['checks'].get('maa_core', {}).get('version')
    if task['core_version'] == 'unknown' and installed:
        task.update(core_version=installed, core_version_source='doctor')
    reports = {'why.json': task, 'doctor.json': environment}
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with ZipFile(target, mode='x') as archive:
            for name, report in reports.items():
                archive.writestr(ZipInfo(name), json.dumps(report, indent=2), compress_type=ZIP_DEFLATED)
    except FileExistsError as error:
        raise ValueError('Choose a fresh ZIP path to preserve the existing file') from error
    return {'file': str(target), 'members': sorted(reports), 'uploaded': False, 'device_access': False}
