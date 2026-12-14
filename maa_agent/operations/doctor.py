"""Read-only deployment checks; never sends game input."""
import importlib.metadata
import platform
import subprocess
import sys
import os
from pathlib import Path
import shutil
from ..config import ROOT, Settings, RUNTIME, RUNS
from .resources import summary, metadata


def diagnose(observe=False, activity=None):
    checks = []
    resource_info = None

    def check(name, operation, fix):
        try:
            detail = operation()
            checks.append({'name': name, 'ok': True, 'status': 'passed', 'detail': detail})
            return detail
        except Exception as error:
            checks.append({'name': name, 'ok': False, 'status': 'failed', 'error': str(error), 'fix': fix})

    def command(args, env=None):
        result = subprocess.run([str(arg) for arg in args], capture_output=True,
                                text=True, timeout=20, env=env)
        if result.returncode:
            raise ValueError((result.stderr or result.stdout).strip())
        return result.stdout.strip()

    settings = check('configuration', Settings.load,
                     'Check the installed maa-cli, profile format, configured paths and ADB address; see docs/configuration.md.')
    # Keep the public result JSON serializable, including failures before settings.
    if settings is not None:
        checks[-1]['detail'] = {'cli': str(settings.cli), 'config': str(settings.config),
                                'data': str(settings.data), 'adb': str(settings.adb),
                                'device': settings.device, 'profile': settings.profile,
                                'runtime': str(RUNTIME), 'runs': str(RUNS)}
        check('maa_core', lambda: command([settings.cli, 'version'], settings.cli_environment()),
              'Check that maa-cli can run and that MAA Core is installed in the configured data directory.')

        def resources():
            nonlocal resource_info
            root = settings.resource_root()
            resource_info = summary(settings)
            required = ['PaddleOCR/det/inference.onnx', 'PaddleOCR/rec/inference.onnx',
                        'PaddleOCR/rec/keys.txt', 'template/QuickSwitch/Menu.png',
                        'template/QuickSwitch/Home.png',
                        'template/Battle/BattleFlag/BattleOfficiallyBegin.png',
                        'template/Battle/StageDrops/StageDrops-Stars-3.png',
                        'template/Battle/StageDrops/StageDrops-Stars-2.png']
            missing = [path for path in required if not (root / path).is_file()]
            if missing:
                raise ValueError(f'Missing MAA resources in {root}: {", ".join(missing)}; run maa install')
            detail = dict(resource_info)
            if activity and not any(m['stageId'].startswith(activity + '_') for m in metadata(settings)):
                raise ValueError(f'Activity {activity} is absent from {root}; sync updated resources before navigation')
            detail['requested_activity'] = activity
            return detail

        check('resources', resources, 'Repair MAA resources with maa install or correct MAA_AGENT_DATA_DIR.')

        def device():
            state = command([settings.adb, '-s', settings.device, 'get-state'])
            if state != 'device':
                raise ValueError(f'Device is {state}; connect and authorize ADB first')
            return state

        check('adb_device', device, 'Start the emulator and check its ADB address and authorization.')
        from ..execution.runner import adb_paths
        paths = adb_paths(settings.adb)
        checks.append({'name': 'adb_paths', 'ok': True,
                       'status': 'passed' if paths['status'] == 'aligned' else 'warning', 'detail': paths,
                       'fix': 'After game controllers stop, select one ADB executable for the CLI profile and desktop MAA; retain the active server during gameplay.'})

    def framework():
        from maa.library import Library
        return Library.version()

    check('maafw', framework, 'Install the project dependencies in the active Python environment and check the native library architecture.')
    check('pillow', lambda: importlib.metadata.version('Pillow'), 'Install the project dependencies in the active Python environment.')
    git = shutil.which('git')
    candidates = [Path('C:/Program Files/Git/cmd/git.exe'), Path('C:/Program Files/Git/bin/git.exe'),
                  Path(os.environ.get('LOCALAPPDATA', str(Path.home() / 'AppData/Local'))) / 'Programs/Git/cmd/git.exe']
    installed = git or next((str(path) for path in candidates if path.is_file()), None)
    checks.append({'name': 'git', 'ok': True, 'status': 'passed' if git else 'warning',
                   'detail': {'path': installed, 'on_path': bool(git), 'required_for_game_control': False},
                   'fix': 'Reuse the existing executable path for repository commands; configure the user environment separately if desired.'})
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
