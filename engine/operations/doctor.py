"""Read-only deployment checks; never sends game input."""
import importlib.metadata
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

from ..config import ROOT, RUNS, RUNTIME, Settings
from .resources import metadata, missing_assets, summary


def _command(args, env=None):
    result = subprocess.run([str(arg) for arg in args], capture_output=True,
                            text=True, timeout=20, env=env)
    if result.returncode:
        raise ValueError((result.stderr or result.stdout).strip())
    return result.stdout.strip()


def _device_state(settings):
    state = _command([settings.adb, '-s', settings.device, 'get-state'])
    if state != 'device':
        raise ValueError(f'Device is {state}; connect and authorize ADB first')
    return state


def _resolution(settings):
    """Android reports the display's natural orientation, not necessarily the current frame."""
    result = {'name': 'resolution', 'ok': True, 'status': 'warning', 'detail': {},
              'fix': 'Use landscape 16:9 (e.g. 1280x720), then verify the live frame with doctor --observe.'}
    try:
        output = _command([settings.adb, '-s', settings.device, 'shell', 'wm', 'size'])
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        result['detail']['reason'] = str(error)
        return result
    sizes = {key.lower(): (int(w), int(h)) for key, w, h in
             re.findall(r'(?im)^\s*(physical|override) size:\s*(\d{1,6})x(\d{1,6})\s*$', output)}
    source = 'override' if 'override' in sizes else 'physical'
    if source not in sizes:
        result['detail']['reason'] = 'wm size unavailable'
        return result
    width, height = sizes[source]
    compatible = width > height > 0 and width * 9 == height * 16
    result['detail'] = {'width': width, 'height': height, 'source': source, 'landscape_16_9': compatible}
    if compatible:
        result['status'] = 'passed'
        result.pop('fix')
    return result


def _framework_version():
    from maa.library import Library
    return Library.version()


def _git_check():
    git = shutil.which('git')
    candidates = [Path('C:/Program Files/Git/cmd/git.exe'), Path('C:/Program Files/Git/bin/git.exe')]
    if local := os.environ.get('LOCALAPPDATA'):
        candidates.append(Path(local) / 'Programs/Git/cmd/git.exe')
    installed = git or next((str(path) for path in candidates if path.is_file()), None)
    return {'name': 'git', 'ok': True, 'status': 'passed' if git else 'warning',
            'detail': {'path': installed, 'on_path': bool(git), 'required_for_game_control': False},
            'fix': 'Reuse the existing executable path for repository commands; configure the user environment separately if desired.'}


def diagnose(observe=False, activity=None, *, check_device=True):
    if observe and not check_device:
        raise ValueError('Observation requires device access')
    checks = []
    resource_info = None

    def check(name, operation, fix):
        try:
            detail = operation()
            checks.append({'name': name, 'ok': True, 'status': 'passed', 'detail': detail})
            return detail
        except Exception as error:
            checks.append({'name': name, 'ok': False, 'status': 'failed', 'error': str(error), 'fix': fix})

    settings = check('configuration', Settings.load,
                     'Check the installed maa-cli, profile format, configured paths and ADB address; see docs/configuration.md.')
    # Keep the public result JSON serializable, including failures before settings.
    if settings is not None:
        checks[-1]['detail'] = {'cli': str(settings.cli), 'config': str(settings.config),
                                'data': str(settings.data), 'adb': str(settings.adb),
                                'device': settings.device, 'profile': settings.profile,
                                'runtime': str(RUNTIME), 'runs': str(RUNS)}
        check('maa_core', lambda: _command([settings.cli, 'version'], settings.cli_environment()),
              'Check that maa-cli can run and that MAA Core is installed in the configured data directory.')

        def resources():
            nonlocal resource_info
            root = settings.resource_root()
            resource_info = summary(settings)
            missing = missing_assets(root)
            if missing:
                raise ValueError(f'Missing MAA resources in {root}: {", ".join(missing)}; run maa install')
            detail = dict(resource_info)
            if activity and not any(m['stageId'].startswith(activity + '_') for m in metadata(settings)):
                raise ValueError(f'Activity {activity} is absent from {root}; sync updated resources before navigation')
            detail['requested_activity'] = activity
            return detail

        check('resources', resources, 'Repair MAA resources with maa install or correct MAA_AGENT_DATA_DIR.')
    if settings is not None and check_device:
        if check('adb_device', lambda: _device_state(settings), 'Start the emulator and check its ADB address and authorization.'):
            checks.append(_resolution(settings))
        from ..execution.ownership import adb_paths
        paths = adb_paths(settings.adb)
        checks.append({'name': 'adb_paths', 'ok': True,
                       'status': 'passed' if paths['status'] == 'aligned' else 'warning', 'detail': paths,
                       'fix': 'After game controllers stop, select one ADB executable for the CLI profile and desktop MAA; retain the active server during gameplay.'})

    check('maafw', _framework_version, 'Install the project dependencies in the active Python environment and check the native library architecture.')
    for name in ('Pillow', 'numpy'):
        check(name.lower(), lambda package=name: importlib.metadata.version(package),
              'Install the project dependencies in the active Python environment.')
    checks.append(_git_check())
    ok = all(item['ok'] for item in checks)
    if observe and ok:
        def observation():
            from ..device.vision import Vision
            return Vision(settings, readonly=True).observe()
        check('observation', observation, 'Check the emulator capture and recognition resources, then retry doctor --observe.')
        ok = all(item['ok'] for item in checks)
    elif observe:
        checks.append({'name': 'observation', 'ok': None, 'status': 'skipped',
                       'detail': 'Repair failed environment checks before capturing the game.'})
    result = {'ok': ok, 'system': platform.system(), 'architecture': platform.machine(),
              'python': sys.version.split()[0], 'python_executable': sys.executable,
              'project_root': str(ROOT), 'checks': checks, 'resource_info': resource_info}
    if not ok:
        result['error'] = 'Deployment checks failed; inspect checks for details'
    return result
