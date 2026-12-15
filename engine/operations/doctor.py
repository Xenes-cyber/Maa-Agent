"""Read-only deployment checks; never sends game input."""
import importlib.metadata
import os
import platform
import re
import shutil
import subprocess
import sys
import time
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
    short, long = sorted((width, height))
    compatible = short > 0 and long * 9 == short * 16
    result['detail'] = {'width': width, 'height': height, 'source': source,
                        'aspect_16_9': compatible, 'landscape_16_9': compatible and width > height}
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


def _observe(settings, checks):
    from ..device.vision import Vision

    observer = Vision(settings, readonly=True)
    observation = observer.observe()
    # A dark scene may have bright text. Only retry when even the brightest channel is near black.
    peaks = [int(observer.last_image.max())]
    status = 'passed'
    if peaks[0] <= 8:
        time.sleep(.4)
        observation = observer.observe()
        peaks.append(int(observer.last_image.max()))
        status = 'failed' if peaks[1] <= 8 else 'warning'
    quality = {'name': 'capture_quality', 'ok': status != 'failed', 'status': status,
               'detail': {'frames': len(peaks), 'peak_values': peaks, 'near_black': status == 'failed'}}
    if status != 'passed':
        quality['fix'] = ('A near-black frame can occur during transitions. Restore the emulator window, '
                          'wait for a visible stable screen and retry doctor --observe.')
    if status == 'failed':
        quality['error'] = 'Two consecutive near-black captures. Screen recognition is unreliable.'
    checks.append(quality)
    if status != 'failed' and observer.last_image.shape[:2] == (720, 1280):
        # Preserve Android's raw measurement for diagnosis, including a missing wm size.
        resolution = next((item for item in checks if item['name'] == 'resolution'), None)
        if resolution is not None:
            resolution.update(status='passed', detail={
                'source': 'capture', 'width': 1280, 'height': 720,
                'aspect_16_9': True, 'landscape_16_9': True, 'reported': resolution['detail'],
            })
            resolution.pop('fix', None)
    return observation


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
        check('observation', lambda: _observe(settings, checks), 'Check the emulator capture and recognition resources, then retry doctor --observe.')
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
