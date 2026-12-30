"""Validate published Windows Core/CLI runtimes without connecting a device."""
import argparse
import json
import os
import re
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def matched_copilot(root):
    """Pass a real output of the matcher to the released parsers, with disposable inputs."""
    from unittest.mock import patch

    from maa_agent.accounts import account
    from maa_agent.battle.copilot import copilot_request
    from maa_agent.battle.matching import match
    from maa_agent.config import write_json

    path = root / 'group-source.json'
    write_json(path, {'stage_name': 'main_01-07', 'opers': [{'name': '芬', 'skill': 1}],
                      'groups': [{'name': '医疗', 'opers': [{'name': '末药'}, {'name': '芙蓉', 'skill': 1}]}],
                      'actions': [{'type': 'Deploy', 'name': '医疗', 'location': [3, 2], 'direction': 'Right'},
                                  {'type': 'SkillDaemon'}]})
    with patch.object(account, 'DATA', root / 'test-account'):
        write_json(account.account_folder() / 'roster.json', {'scan_complete': True, 'operators': [
            {'name': name, 'elite': 1, 'level': 55} for name in ('芬', '芙蓉')]})
        report = match('1-7', files=[path], directory=root / 'tables', output=root / 'copies')
    plan = report['candidates'][0]
    if plan['operators'] != ['芬', '芙蓉'] or plan['practice_blockers']:
        raise RuntimeError('Unexpected matched practice squad')
    task, _ = copilot_request(plan['file'])
    return {**task['tasks'][0], 'name': 'MatchedPractice'}


def validate(args):
    from maa_agent.battle.copilot import copilot_request
    from maa_agent.config import Settings, write_json
    from maa_agent.execution.native import NativeSession

    root = args.work_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)
    data, configuration = root / 'data', root / 'config'
    for directory in (data, configuration, root / 'state', root / 'cache'):
        directory.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update(MAA_DATA_DIR=str(data), MAA_CONFIG_DIR=str(configuration), MAA_STATE_DIR=str(root / 'state'),
               MAA_CACHE_DIR=str(root / 'cache'), MAA_AGENT_CORE_DIR=str(args.core_dir.resolve()),
               MAA_AGENT_CLI=str(args.cli.resolve()), MAA_AGENT_CONFIG_DIR=str(configuration),
               MAA_AGENT_DATA_DIR=str(data))
    env['PATH'] = str(args.core_dir.resolve()) + os.pathsep + env.get('PATH', '')
    os.environ['MAA_AGENT_CORE_DIR'] = env['MAA_AGENT_CORE_DIR']
    write_json(configuration / 'profiles/default.json', {
        'version': 1, 'connection': {'preset': 'ADB', 'adb_path': str(root / 'disabled-adb.exe'),
                                    'address': '127.0.0.1:1', 'config': 'General'},
        'instance_options': {'touch_mode': 'MaaTouch', 'kill_adb_on_exit': False}})

    def command(*arguments):
        result = subprocess.run([str(args.cli.resolve()), *map(str, arguments)], env=env, cwd=root,
                                capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if result.returncode:
            raise RuntimeError(f'CLI {arguments}: {result.stdout}\n{result.stderr}')
        return result.stdout.strip()

    versions = command('version')
    found_cli = re.search(r'maa-cli\s+v?(\d+\.\d+\.\d+)', versions)
    found_core = re.search(r'MaaCore\s+v?(\d+\.\d+\.\d+)', versions)
    if not found_cli or found_cli[1] != args.cli_version or not found_core or found_core[1] != args.core_version:
        raise RuntimeError(f'Expected CLI {args.cli_version} and Core {args.core_version}; observed {versions}')
    resources = Path(command('dir', 'resource')).resolve()
    if resources != args.resource_dir.resolve():
        raise RuntimeError(f'CLI resource directory differs: {resources}')

    copilot_path = root / 'copilot.json'
    write_json(copilot_path, {'stage_name': 'main_01-07', 'opers': [], 'actions': [{'type': 'SkillDaemon'}]})
    copilot, _ = copilot_request(copilot_path, formation=False)
    tasks = [*copilot['tasks'], {'type': 'Fight', 'params': {
        'stage': '1-7', 'times': 1, 'series': 0, 'medicine': 0, 'medicine_expire_days': 0, 'stone': 0,
        'report_to_penguin': False, 'report_to_yituliu': False}},
        {'type': 'OperBox', 'params': {'enable': True}}, {'type': 'Depot', 'params': {'enable': True}},
        {'type': 'OperProgress', 'params': {'plans': [{'name': '芬', 'elite': 1, 'skill_level': 7}]}}]
    settings = Settings(args.cli.resolve(), data, root / 'disabled-adb.exe', '127.0.0.1:1',
                        config=configuration, resources=resources)
    with NativeSession(settings, root / 'native', connect=False) as native:
        from maa_agent.accounts.daily import task_plan
        daily_tasks = task_plan()
        schedule = root / 'offline-infrast.json'
        write_json(schedule, {'plans': [{'name': 'Offline shift', 'rooms': {}}]})
        custom_tasks = task_plan(infrast_file=schedule, plan_index=0)
        custom_infrast = next(task for task in custom_tasks if task['type'] == 'Infrast')
        core_version = native.lib.AsstGetVersion().decode('utf-8').removeprefix('v')
        if core_version != args.core_version:
            raise RuntimeError(f'Native Core version differs: {core_version}')
        for task in tasks:
            task_id = native.lib.AsstAppendTask(native.handle, task['type'].encode(),
                                                json.dumps(task['params'], ensure_ascii=False).encode('utf-8'))
            if task_id <= 0:
                raise RuntimeError(f'Core rejected project task parameters: {task["type"]}')
        for task in daily_tasks:
            if native.lib.AsstAppendTask(native.handle, task['type'].encode(),
                                         json.dumps(task['params'], ensure_ascii=False).encode()) <= 0:
                raise RuntimeError(f'Core rejected daily task parameters: {task["type"]}')
        if native.lib.AsstAppendTask(native.handle, b'Infrast', json.dumps(custom_infrast['params']).encode()) <= 0:
            raise RuntimeError('Core rejected custom infrastructure shift parameters')
        current_fight = {'type': 'Fight', 'params': {**tasks[1]['params'], 'stage': ''}}
        support_copilot = copilot_request(copilot_path, formation=True, borrow_missing=True)[0]['tasks'][0]
        matched = matched_copilot(root)
        for task in (current_fight, support_copilot, matched):
            if native.lib.AsstAppendTask(native.handle, task['type'].encode(),
                                         json.dumps(task['params'], ensure_ascii=False).encode()) <= 0:
                raise RuntimeError(f'Core rejected current-stage/support/match parameters: {task["type"]}')
        if native.lib.AsstRunning(native.handle):
            raise RuntimeError('Offline Core validation must remain idle')
        feature_tasks = []
        if getattr(args, 'field_features', False):
            from maa_agent.managed.overlays import (
                entry_overlay,
                monthly_overlay,
                resume_overlay,
            )
            from maa_agent.managed.reclamation import loop_overlay
            from maa_agent.managed.reclamation import task_plan as ra_plan
            source = Path(__file__).resolve().parents[1] / 'tasks/reclamation-ra1.json'
            ra = ra_plan(json.loads(source.read_text(encoding='utf-8-sig')), 2)
            overlay = loop_overlay(root / 'ra1', ra['requested_runs'])
            if not native.lib.AsstLoadResource(str(overlay).encode()):
                raise RuntimeError('Core rejected the RA-1 loop overlay')
            resume_themes = ['JieGarden', 'BlackFlow', 'Mizuki']
            for theme in resume_themes:
                overlay = resume_overlay(settings, root / theme, theme)
                if not native.lib.AsstLoadResource(str(overlay).encode()):
                    raise RuntimeError(f'Core rejected the {theme} preserved-run resource overlay')
            for theme, step in [('BlackFlow', 'recruit'), ('Sarkaz', 'squad'), ('JieGarden', 'roles')]:
                overlay = resume_overlay(settings, root / ('setup-' + theme), theme, setup=step)
                if not native.lib.AsstLoadResource(str(overlay).encode()):
                    raise RuntimeError(f'Core rejected the {theme} {step} resume overlay')
            monthly = monthly_overlay(settings, root / 'monthly')
            if monthly and not native.lib.AsstLoadResource(str(monthly).encode()):
                raise RuntimeError('Core rejected the JieGarden monthly reward overlay')
            entry_themes = ['Phantom', 'Mizuki', 'Sami', 'Sarkaz', 'JieGarden', 'BlackFlow']
            for theme in entry_themes:
                overlay = entry_overlay(settings, root / ('entry-' + theme), theme)
                if not native.lib.AsstLoadResource(str(overlay).encode()):
                    raise RuntimeError(f'Core rejected the {theme} guarded-entry resource overlay')
            extra = [{'type': 'OperProgress', 'params': {'plans': [{'name': '巫恋'}]}},
                     {'type': 'Roguelike', 'params': {'theme': 'JieGarden', 'mode': 0, 'starts_count': 0,
                                                     'investment_enabled': False}},
                     {'type': 'Roguelike', 'params': {'theme': 'BlackFlow', 'mode': 0, 'starts_count': 0,
                                                     'investment_enabled': False}},
                     {'type': 'StartUp', 'params': {'client_type': 'Official', 'start_game_enabled': True}}]
            managed_modes = [{'type': 'Roguelike', 'params': {'theme': theme, 'mode': mode, 'starts_count': 0,
                                                            'investment_enabled': False}}
                             for theme in ('JieGarden', 'Sarkaz', 'Sami', 'Mizuki') for mode in (0, 6, 7)]
            managed_modes.extend({'type': 'Roguelike', 'params': {'theme': theme, 'mode': 1, 'starts_count': 1,
                                                                  'investment_enabled': True, 'investments_count': 5,
                                                                  'stop_when_investment_full': True}}
                                 for theme in entry_themes)
            extra.extend(managed_modes)
            extra.append({'type': 'Reclamation', 'params': ra['params']})
            for task in extra:
                if native.lib.AsstAppendTask(native.handle, task['type'].encode(),
                                             json.dumps(task['params'], ensure_ascii=False).encode()) <= 0:
                    raise RuntimeError(f'Core rejected field workflow parameters: {task["type"]}')
                feature_tasks.append(task['type'])
            from maa_agent.managed.boss_override import prepare
            tables = root / 'boss-game-data/excel'
            write_json(tables / 'character_table.json', {'char_fixture': {'name': '能天使', 'position': 'RANGED', 'profession': 'SNIPER',
                       'phases': [{'rangeId': 'fixture'}] * 3, 'skills': [{'skillId': 'fixture'}] * 3}})
            write_json(tables / 'range_table.json', {'fixture': {'grids': [{'col': n, 'row': 0} for n in (1, 2, 3)]}})
            write_json(tables / 'skill_table.json', {'fixture': {'levels': [{'rangeId': 'fixture'}] * 10}})
            write_json(root / 'boss-frame.json', {'offline_fixture': True})
            write_json(root / 'boss-roster.json', {'scope': 'current_exploration', 'stage': '破岁阵祀', 'evidence': 'boss-frame.json',
                                                  'operators': [{'name': '能天使', 'elite': 2, 'skill': 3, 'skill_level': 7}]})
            prepare(settings, root / 'boss-roster.json', root / 'boss-overlay', root / 'boss-game-data')
            if not native.lib.AsstLoadResource(str(root / 'boss-overlay').encode()):
                raise RuntimeError('Core rejected the disabled experimental boss overlay format')

    # CLI dry-run refreshes metadata before parsing tasks. Serve only inert local
    # fixtures so the validation remains independent of external hot-update APIs.
    class Metadata(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == '/gui/StageActivityV2.json' or (self.path.startswith('/resource/') and self.path.endswith('/tasks.json')):
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', '2')
                self.end_headers()
                self.wfile.write(b'{}')
            else:
                self.send_error(404)

        def log_message(self, *arguments):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Metadata)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        (configuration / 'cli.toml').write_text(
            f'[hot_update]\napi_url = "http://127.0.0.1:{server.server_port}"\ncheck_interval = 0\n'
            '[resource]\nauto_update = false\n', encoding='utf-8')
        request = root / 'tasks.json'
        write_json(request, {'tasks': [*tasks, support_copilot, matched]})
        command('run', request, '--dry-run', '--batch', '--no-summary')
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
    print(json.dumps({'core_version': core_version, 'cli_version': found_cli[1],
                      'resource_loaded': True, 'tasks_accepted': [task['type'] for task in tasks],
                      'daily_tasks_accepted': [task['type'] for task in daily_tasks],
                      'custom_infrast_accepted': True, 'matched_copilot_accepted': True,
                      'current_stage_fight_accepted': True, 'borrow_missing_copilot_accepted': True,
                      'cli_dry_run': True, 'device_connected': False, 'tasks_started': False,
                      **({'field_tasks_accepted': feature_tasks, 'resume_overlay_loaded': True,
                          'resume_themes_loaded': resume_themes, 'entry_themes_loaded': entry_themes,
                          'boss_overlay_loaded': True, 'monthly_overlay_loaded': monthly is not None,
                          'managed_modes_accepted': [task['params'] for task in managed_modes]}
                         if getattr(args, 'field_features', False) else {})}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--core-dir', type=Path, required=True)
    parser.add_argument('--resource-dir', type=Path, required=True)
    parser.add_argument('--cli', type=Path, required=True)
    parser.add_argument('--work-dir', type=Path, required=True)
    parser.add_argument('--core-version', required=True)
    parser.add_argument('--cli-version', required=True)
    parser.add_argument('--field-features', action='store_true', help='Also parse safe-resume, operator-location and startup parameters')
    args = parser.parse_args()
    if os.name != 'nt':
        raise ValueError('This validation targets Windows runtimes')
    validate(args)


if __name__ == '__main__':
    main()
