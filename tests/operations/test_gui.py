"""Offline HTTP, CLI, privacy and agent approval checks for the local GUI."""
import base64
import io
import json
import secrets
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
from dataclasses import replace
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import MagicMock, Mock, call, patch
from uuid import UUID

from maa_agent.accounts import account
from maa_agent.errors import InterventionRequired
from maa_agent.execution import runner
from maa_agent.operations import gui, mcp, policy

from maa_agent import __version__, cli
from tests.regression_helpers import CliTest, IsolatedTest, word

_DIGITS = '1' * 9
_UID = 'UID: ' + _DIGITS
_PNG = b'\x89PNG\r\n\x1a\n'
_PREFIX = [sys.executable, '-m', 'maa_agent']


def _tool_call(name, **args):
    return {'id': 'call_' + name, 'type': 'function',
            'function': {'name': name, 'arguments': json.dumps(args)}}


def _answer(*calls, text=''):
    message = {'role': 'assistant', 'content': text, 'tool_calls': list(calls)}
    return io.BytesIO(json.dumps({'choices': [{'message': message}]}).encode())


class GuiCliTests(CliTest):
    def test_flags_and_policy(self):
        parser = cli._parser()
        defaults = parser.parse_args(['gui'])
        self.assertEqual((defaults.host, defaults.port, defaults.account), ('127.0.0.1', 0, 'current'))
        self.assertFalse(defaults.no_open or defaults.window)
        args = parser.parse_args(['gui', '--host', '::1', '--port', '12000', '--window', '--account', 'side'])
        self.assertEqual((args.host, args.port, args.account), ('::1', 12000, 'side'))
        self.assertTrue(args.window)
        self.assertIn(('gui',), policy.COMMANDS['prompt'])
        self.assertNotIn(('gui',), policy.COMMANDS['allow'])

    def test_loopback_and_account_validation_precede_binding(self):
        for host in ('example.org', '192.0.2.1', '127.0.0.2', '::', ''):
            with self.subTest(host=host), self.assertRaises(ValueError):
                gui.GuiServer(host)
        for port in (-1, 65536, True):
            with self.subTest(port=port), self.assertRaises(ValueError):
                gui.GuiServer(port=port)
        status, result = self.invoke('gui', '--account', '../outside', '--no-open')
        self.assertEqual((status, result['error_code']), (2, 'bad_arguments'))
        with gui.GuiServer('localhost') as server:
            self.assertEqual(server.server_address[0], '127.0.0.1')
            self.assertEqual(server.base_url, f'http://localhost:{server.server_port}')

    def test_startup_writes_one_line_and_closes_tools_on_the_owner_thread(self):
        threads = []

        class Tools:
            def __init__(self):
                threads.append(threading.get_ident())

            def close(self):
                threads.append(threading.get_ident())

        with patch.object(gui, 'ReadOnlyTools', Tools), patch.object(gui.webbrowser, 'open') as browser, \
                patch.object(gui.GuiServer, 'serve_forever', side_effect=KeyboardInterrupt):
            status, output = self.invoke_raw('gui', '--no-open', '--window')
            self.assertEqual(status, 0)
            self.assertEqual(len(output.splitlines()), 1)
            startup = json.loads(output)
            self.assertEqual(startup['mode'], 'headless')
            self.assertEqual(startup['base_url'], f"http://127.0.0.1:{startup['port']}")
            self.assertTrue(startup['url'].startswith(startup['base_url'] + '/?token='))
            browser.assert_not_called()
            self.assertEqual(len(threads), 2)
            self.assertEqual(threads[0], threads[1])
            self.assertNotEqual(threads[0], threading.get_ident())
            _, opened = self.invoke('gui')
            browser.assert_called_once_with(opened['url'])
            self.assertEqual(opened['mode'], 'browser')
            self.assertNotEqual(opened['url'].split('=')[-1], startup['url'].split('=')[-1])

    def test_webview_is_optional_and_uses_the_private_url(self):
        with patch.dict(sys.modules, {'webview': None}), redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(self.invoke_raw('gui', '--window'), (5, ''))
        self.assertIn('python -m pip install -e ".[gui]"', errors.getvalue())
        view = Mock()
        with patch.dict(sys.modules, {'webview': view}):
            status, startup = self.invoke('gui', '--window')
        self.assertEqual((status, startup['mode']), (0, 'webview'))
        view.create_window.assert_called_once_with('Maa-Agent', startup['url'])
        view.start.assert_called_once_with()


class GuiHttpTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.replace(gui, 'DATA', self.root / 'data')
        self.replace(account, 'DATA', gui.DATA)
        self.replace(gui, 'RUNTIME', self.root / 'runtime')
        self.replace(runner, 'RUNS', self.root / 'runs')
        self.replace(runner, 'RUNTIME', gui.RUNTIME)
        self.settings = replace(self.settings, resources=self.root / 'resources')
        self.stack.enter_context(patch.object(gui.Settings, 'load', return_value=self.settings))
        self.guard = self.stack.enter_context(patch.object(gui.guard, 'status', return_value={'status': 'clear'}))
        self.env = {'MAA_AGENT_ROOT': str(self.root)}
        self.stack.enter_context(patch.object(gui, 'child_environment', return_value=self.env))
        success = subprocess.CompletedProcess([], 0, json.dumps({'run_id': 'ab12', 'detail': _UID}))
        self.process = self.stack.enter_context(patch.object(subprocess, 'run', return_value=success))
        self.server = gui.GuiServer()
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)
        self.finished = threading.Event()
        finish = self.server.runner._finish

        def finish_and_signal(job, action):
            try:
                finish(job, action)
            finally:
                self.finished.set()

        self.replace(self.server.runner, '_finish', finish_and_signal)

    def close_server(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()

    def request(self, path, body=None, *, auth=True, headers=None):
        request_headers = {'X-MAA-Token': self.server.token} if auth else {}
        request_headers.update(headers or {})
        if body is not None and not isinstance(body, bytes):
            request_headers['Content-Type'] = 'application/json'
            body = json.dumps(body).encode()
        conn = HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        try:
            conn.request('GET' if body is None else 'POST', path, body, request_headers)
            response = conn.getresponse()
            return response.status, response.headers, response.read()
        finally:
            conn.close()

    def api(self, path, body=None, *, status=200, **kwargs):
        actual, headers, raw = self.request(path, body, **kwargs)
        self.assertEqual(actual, status, raw[:500])
        self.assertEqual(headers.get_content_type(), 'application/json')
        self.assertNotIn(_DIGITS, raw.decode())
        result = json.loads(raw)
        self.assertIs(result['ok'], status < 400)
        if status >= 400:
            self.assertEqual(set(result), {'ok', 'error', 'error_code'})
            return result
        return result['data']

    def assert_cli(self, args):
        invocation = self.process.call_args
        self.assertEqual(invocation.args[0], _PREFIX + args)
        self.assertIs(invocation.kwargs['shell'], False)
        self.assertIs(invocation.kwargs['env'], self.env)
        self.assertIs(invocation.kwargs['stdin'], subprocess.DEVNULL)

    def test_cookie_exchange_and_header_authentication(self):
        self.api('/', auth=False, status=401)
        self.api('/api/meta', auth=False, status=401)
        self.api('/api/meta?token=' + self.server.token, auth=False, status=401)
        self.api('/?token=wrong', auth=False, status=403)
        self.api('/api/actions/home', {}, auth=False, status=401)
        self.api('/api/meta', headers={'X-MAA-Token': secrets.token_urlsafe()}, status=401)
        status, headers, raw = self.request('/?token=' + self.server.token, auth=False)
        self.assertEqual((status, headers['Location'], raw), (302, '/', b''))
        session = headers['Set-Cookie']
        self.assertEqual(session, f'maa_gui_token={self.server.token}; HttpOnly; SameSite=Strict; Path=/')
        cookie = {'Cookie': session.split(';')[0]}
        status, headers, page = self.request('/', auth=False, headers=cookie)
        self.assertEqual(status, 200)
        self.assertEqual(headers['Content-Type'], 'text/html; charset=utf-8')
        self.assertIn(b'<html', page.lower())
        self.assertNotIn(self.server.token.encode(), page)
        self.assertEqual(self.api('/api/meta', auth=False, headers=cookie), self.api('/api/meta'))
        self.process.assert_not_called()

    def test_host_origin_fetch_site_size_and_security_headers(self):
        for field, value in [('Host', 'example.org:81'), ('Host', '127.0.0.1:1'),
                             ('Origin', 'https://example.org'), ('Origin', 'null'),
                             ('Sec-Fetch-Site', 'cross-site'), ('Sec-Fetch-Site', 'same-site')]:
            with self.subTest(field=field, value=value):
                self.api('/api/actions/home', {}, status=403, headers={field: value})
        self.api('/api/actions/home', {}, status=413, headers={'Content-Length': str(256 * 1024 + 1)})
        self.api('/api/actions/home', b'[]', status=400)
        self.api('/api/actions/home', b'{', status=400)
        self.process.assert_not_called()
        for path, auth in [('/api/meta', True), ('/api/jobs', False), ('/?token=invalid', False)]:
            _, headers, _ = self.request(path, auth=auth)
            self.assertEqual(headers['Cache-Control'], 'no-store')
            self.assertEqual(headers['X-Content-Type-Options'], 'nosniff')
            self.assertEqual(headers['X-Frame-Options'], 'DENY')
            self.assertEqual(headers['Content-Security-Policy'],
                             "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
                             "script-src 'self' 'unsafe-inline'; connect-src 'self'")
        self.api('/api/agent/config', {}, headers={'Origin': self.server.base_url, 'Sec-Fetch-Site': 'same-origin'})

    def test_meta_sorted_accounts_doctor_and_redacted_error(self):
        data = self.api('/api/meta')
        self.assertEqual(data['version'], __version__)
        self.assertEqual(data['accounts'], ['current'])
        self.assertEqual(data['default_account'], 'current')
        self.assertEqual(data['port'], self.server.server_port)
        self.assertEqual(data['mcp_snippet'], {'command': sys.executable, 'args': ['-m', 'maa_agent', 'mcp']})
        self.assertEqual(data['cli_command'], f'{sys.executable} -m maa_agent')
        for name in ('side', 'alpha'):
            (gui.DATA / 'accounts' / name).mkdir(parents=True)
        self.assertEqual(self.api('/api/meta')['accounts'], ['alpha', 'side'])
        with patch.object(gui.doctor, 'diagnose', return_value={'checks': [{'detail': [_UID]}]}) as diagnose:
            self.assertIn('****', self.api('/api/doctor?observe=1')['checks'][0]['detail'][0])
            diagnose.assert_called_once_with(observe=True)
            diagnose.side_effect = ValueError(_UID)
            self.assertEqual(self.api('/api/doctor', status=400)['error_code'], 'bad_arguments')
            self.api('/api/doctor?observe=yes', status=400)

    def test_observation_masks_home_pixels_before_png_encoding_and_redacts_full_ocr(self):
        source = {'state': 'home', 'recognized_text': _UID, 'words': [word(_UID, (25, 612, 115, 22))],
                  'stage_text': [_UID], 'detail': {'warning': _UID}}
        with patch('maa_agent.device.vision.Vision') as vision, patch.object(mcp, 'png_bytes', return_value=_PNG) as png:
            instance = vision.return_value
            instance.observe.return_value = source
            raw = instance.last_image = MagicMock()
            result = self.api('/api/observe?image=1&full=1&deduplicate=0')
            vision.assert_called_once_with(self.settings, readonly=True)
            instance.observe.assert_called_once_with(save=False, maintain_cache=False)
            raw.__setitem__.assert_not_called()
            masked = raw.copy.return_value
            masked.__setitem__.assert_any_call((slice(610, 662), slice(20, 300)), 0)
            png.assert_called_once_with(masked)
            self.assertEqual(base64.b64decode(result['image_base64']), _PNG)
            self.assertEqual(result['mime_type'], 'image/png')
            self.assertEqual(result['observation']['state'], 'home')
            self.assertIn('words', result['observation'])
            self.assertEqual(source['words'][0]['text'], _UID)
            self.api('/api/observe?image=1&roi=0,0,10,721', status=400)

    def test_observe_and_uid_check_share_one_read_only_worker(self):
        threads = []

        def observe(name, args):
            threads.append(threading.get_ident())
            return {'state': 'unknown', 'tip': _UID}, None

        def verify(settings, key):
            threads.append(threading.get_ident())
            return {'account': key, 'status': 'unbound', 'reason': _UID}

        with patch.object(self.server.tools, 'call', side_effect=observe) as read, \
                patch.object(gui, 'verify_account_uid', side_effect=verify) as check:
            data = self.api('/api/observe?image=1&max_width=960&deduplicate=1&approximate=0&full=0&roi=1,2,20,30')
            self.assertIsNone(data['image_base64'])
            read.assert_called_once_with('observe', {'image': True, 'max_width': 960, 'deduplicate': True,
                                                   'approximate': False, 'full': False, 'roi': [1, 2, 20, 30]})
            self.assertEqual(self.api('/api/verify-uid?account=alice')['status'], 'unbound')
            check.assert_called_once_with(self.settings, 'alice')
            self.assertEqual(threads[0], threads[1])
            self.api('/api/verify-uid?account=..%2Foutside', status=400)
            self.assertEqual(check.call_count, 1)

    def test_runs_queries_use_compact_read_only_contracts(self):
        payload = {'run_id': 'abc', 'words': [word(_UID)], 'recent_events': [_UID]}
        with patch.object(gui, 'list_runs', return_value={'runs': [payload]}) as runs, \
                patch.object(gui, 'poll', return_value=payload) as poll, \
                patch.object(gui, 'explain', return_value=payload) as why:
            data = self.api('/api/runs?active=1&managed=0&limit=8&kind=fight')
            self.assertEqual(data['runs'][0]['run_id'], 'abc')
            runs.assert_called_once_with(kind='fight', active=True, managed=False, limit=8)
            self.assertNotIn('words', self.api('/api/runs/abc/poll'))
            poll.assert_called_once_with('abc', wait=0)
            self.assertNotIn('words', self.api('/api/runs/abc/why?limit=18'))
            why.assert_called_once_with('abc', limit=18)
            for invalid in ('..', 'ABC', 'a' * 65, 'a%5Cother'):
                self.api(f'/api/runs/{invalid}/poll', status=400)
            self.assertEqual(poll.call_count, 1)
        self.process.assert_not_called()

    def test_account_details_and_global_currency_guard(self):
        self.guard.side_effect = [InterventionRequired('identity_not_verified'), {'status': 'clear'}]
        empty = self.api('/api/accounts/current')
        self.assertFalse(empty['exists'])
        self.assertEqual(empty['binding'], {'bound': False, 'uid_hash_prefix': None, 'verified_at': None})
        self.assertEqual(self.guard.call_args_list, [call('current'), call(None)])
        self.guard.side_effect = None
        folder = gui.DATA / 'accounts' / 'current'
        stamp = '2026-12-01T12:20:01+00:00'
        self.save(folder / 'roster.json', {'account': {'key': 'current', 'uid': _DIGITS}, 'observed_at': stamp,
                                           'operators': [{'name': '阿米娅', 'elite': 2}, {'name': '芬', 'elite': 1}]})
        self.save(folder / 'depot.json', {'items': {'4002': 12}, 'note': _UID})
        data = self.api('/api/accounts/current')
        self.assertTrue(data['exists'])
        self.assertEqual(data['operators'][0]['name'], '阿米娅')
        self.assertEqual(data['summary'], {'operator_count': 2, 'elite2_count': 1, 'depot_item_count': 1,
                                           'updated_at': stamp})
        self.assertEqual(data['depot']['items'], {'4002': 12})
        for path in ('/api/accounts/..', '/api/accounts/%2E%2E%5Cother'):
            self.api(path, status=400)
        self.api('/api/accounts/..%2Foutside', status=404)

    def test_frame_urls_are_limited_to_existing_png_files_in_the_run(self):
        folder = runner.RUNS / 'abc'
        (folder / 'battle-frames').mkdir(parents=True)
        names = ['home.png', 'battle-frames/shot-1.png']
        paths = [folder / name for name in names] + [self.root / 'outside.png', folder / 'log.txt']
        for path in paths:
            path.write_bytes(_PNG)
        frames = [{'path': str(path), 'url': 'unsafe'} for path in paths]
        with patch.object(gui, 'review_frames', return_value={'frames': frames}) as review:
            data = self.api('/api/runs/abc/frames?limit=6')
            review.assert_called_once_with('abc', limit=6)
        for name, item in zip(names, data['frames'][:2], strict=True):
            self.assertEqual(item['url'], '/api/runs/abc/frame/' + name)
            status, headers, content = self.request(item['url'])
            self.assertEqual((status, headers['Content-Type'], content), (200, 'image/png', _PNG))
            self.api(item['url'], auth=False, status=401)
        self.assertFalse(any('url' in frame for frame in data['frames'][2:]))
        for name in ('..%2Foutside.png', 'battle-frames/../home.png', 'nested/shot.png', 'log.txt', 'x%5Chome.png'):
            self.api('/api/runs/abc/frame/' + name, status=403)
        self.api('/api/runs/abc/frame/missing.png', status=404)
        self.api('/api/runs/../frame/home.png', status=400)

    def test_frame_symlink_is_never_followed(self):
        folder = runner.RUNS / 'abc'
        folder.mkdir(parents=True)
        other = self.root / 'outside.png'
        other.write_bytes(_PNG)
        try:
            (folder / 'link.png').symlink_to(other)
        except OSError:
            self.skipTest('Creating a symlink requires a local privilege')
        self.api('/api/runs/abc/frame/link.png', status=403)

    def test_immediate_and_managed_cancellation(self):
        folder = runner.RUNS / 'abc'
        self.save(folder / 'request.json', {'context': {'kind': 'fight'}})
        data = self.api('/api/actions/cancel', {'run_id': 'abc', 'managed': False})
        self.assertTrue((folder / 'cancel').is_file())
        self.assertEqual(data['result'], {'executor': 'cancellation_requested', 'game_stopped': False,
                                          'next': 'poll_then_observe'})
        self.process.assert_not_called()
        for option in ('after_current', 'after_battle'):
            self.api('/api/actions/cancel', {'run_id': 'abc', 'managed': True, option: True})
            self.assert_cli(['daemon', 'stop', 'abc', '--' + option.replace('_', '-')])

    def test_synchronous_actions_pass_only_the_expected_cli_arguments(self):
        preview = self.api('/api/actions/daily', {'dry_run': True, 'skip_infrast': True, 'timeout': 900})
        self.assertEqual(preview['result']['run_id'], 'ab12')
        self.assert_cli(['daily', '--dry-run', '--skip-infrast', '--timeout', '900'])
        self.api('/api/actions/support-bundle', {'run_id': 'deadbeef'})
        self.assert_cli(['support-bundle', 'deadbeef'])
        self.api('/api/actions/copilot-search', {'stage': '4-3', 'account': 'current', 'owned_only': True,
                                                 'difficulty': 'adverse', 'keyword': '低配 队'})
        self.assert_cli(['copilot', 'search', '4-3', '--account', 'current', '--difficulty', 'adverse',
                         '--owned-only', '--keyword', '低配 队'])
        self.api('/api/actions/copilot-search', {'stage': '4-3', 'keyword': '--help'})
        self.assert_cli(['copilot', 'search', '4-3', '--difficulty', 'standard', '--keyword=--help'])
        self.assertEqual(self.api('/api/jobs')['jobs'], [])

    def test_plan_is_private_to_the_cli_invocation_and_cleaned_on_failure(self):
        plan = [{'operator': '芬', 'level': 50}]
        paths = []

        def run(args, **kwargs):
            path = Path(args[4])
            paths.append(path)
            self.assertEqual(path.parent, gui.RUNTIME / 'gui-plans')
            self.assertEqual(json.loads(path.read_text(encoding='utf-8')), plan)
            if len(paths) == 2:
                raise OSError(_UID)
            return subprocess.CompletedProcess(args, 0, '{"cost": 42}')

        self.process.side_effect = run
        body = {'account': 'side', 'plan': plan}
        self.assertEqual(self.api('/api/actions/plan-training', body), {'result': {'cost': 42}})
        self.assert_cli(['plan-training', str(paths[0]), '--account', 'side'])
        self.api('/api/actions/plan-training', body, status=503)
        self.assertEqual(len(paths), 2)
        self.assertFalse(any(path.exists() for path in paths))

    def test_background_actions_return_jobs_and_keep_newest_first(self):
        approval = secrets.token_hex(16)
        cases = [
            ('daily', {'dry_run': False, 'skip_infrast': True, 'confirm': approval},
             ['daily', '--skip-infrast', '--confirm', approval, '--timeout', '1800']),
            ('fight', {'stage': 'PR-D-1', 'times': 4, 'series': 2, 'from_current_stage': True, 'background': True},
             ['fight', 'PR-D-1', '--times', '4', '--series', '2', '--from-current-stage', '--background',
              '--timeout', '7200']),
            ('sync-account', {'account': 'side', 'refresh_catalog': True, 'timeout': 60},
             ['sync-account', '--account', 'side', '--refresh-catalog', '--timeout', '60']),
            ('home', {}, ['home']),
        ]
        ids = []
        for action, body, args in cases:
            with self.subTest(action=action):
                self.finished.clear()
                job = self.api('/api/actions/' + action, body, status=202)['job']
                self.assertEqual((job['action'], job['status']), (action, 'running'))
                self.assertTrue(job['started_at'])
                self.assertIn(action, job['args_summary'])
                ids.insert(0, job['job_id'])
                self.assertTrue(self.finished.wait(5))
                self.assert_cli(args)
        jobs = self.api('/api/jobs')['jobs']
        self.assertEqual([j['job_id'] for j in jobs], ids)
        self.assertNotIn(approval, json.dumps(jobs))
        for job in jobs:
            self.assertEqual((job['status'], job['run_id'], job['exit_code']), ('completed', 'ab12', 0))
            self.assertTrue(job['finished_at'])

    def test_job_failure_is_distinct_from_query_success(self):
        self.process.return_value = subprocess.CompletedProcess([], 4, json.dumps({'error': _UID, 'error_code': 'device_busy'}))
        self.api('/api/actions/home', {}, status=202)
        self.assertTrue(self.finished.wait(5))
        job = self.api('/api/jobs')['jobs'][0]
        self.assertEqual((job['status'], job['exit_code']), ('failed', 4))
        self.assertIn('****', job['error'])
        error = self.api('/api/actions/support-bundle', {'run_id': 'abc'}, status=409)
        self.assertEqual(error['error_code'], 'device_busy')

    def test_allowlist_rejects_arbitrary_flags_paths_types_and_limits(self):
        invalid = [
            ('home', {'command': 'other'}), ('daily', {'dry_run': 0}), ('daily', {'timeout': 7201}),
            ('daily', {'dry_run': False, 'confirm': ' '}), ('daily', {'dry_run': True, 'confirm': 'value'}),
            ('daily', {'skip_infrast': 'false'}), ('daily', {'timeout': True}),
            ('fight', {'times': 1, 'stage': '4-3;cmd'}), ('fight', {'times': 1, 'stage': 'A' * 33}),
            ('fight', {'times': False, 'stage': '4-3'}), ('fight', {'times': 0, 'stage': '4-3'}),
            ('fight', {'times': 1000, 'stage': '4-3'}), ('fight', {'times': 1, 'stage': '4-3', 'series': 7}),
            ('fight', {'times': 1, 'stage': '4-3', 'timeout': 28801}),
            ('sync-account', {'account': '../other'}), ('sync-account', {'timeout': 59}),
            ('cancel', {'run_id': '../other'}), ('cancel', {'run_id': 'abc', 'managed': 'true'}),
            ('cancel', {'run_id': 'abc', 'managed': True, 'after_current': True, 'after_battle': True}),
            ('support-bundle', {'run_id': 'xyz'}), ('support-bundle', {'run_id': 'abc', 'output': 'elsewhere'}),
            ('copilot-search', {'stage': '-x'}), ('copilot-search', {'stage': '4-3', 'difficulty': 'both'}),
            ('copilot-search', {'stage': '4-3', 'keyword': 7}), ('plan-training', {'plan': []}),
            ('plan-training', {'plan': 'external.json'}), ('plan-training', {'plan': {}, 'account': '../x'})]
        for name, body in invalid:
            with self.subTest(action=name, body=body):
                self.api('/api/actions/' + name, body, status=400)
        self.api('/api/actions/other', {}, status=404)
        self.assertEqual(self.api('/api/jobs'), {'jobs': []})
        self.process.assert_not_called()

    def configure_agent(self):
        key = secrets.token_urlsafe(24)
        settings = {'base_url': 'https://provider.example/v1/', 'model': 'test-model', 'api_key': key}
        config = self.api('/api/agent/config', settings)
        self.assertEqual(config, {'provider': 'openai_compatible', 'configured': True, 'model': 'test-model',
                                  'has_api_key': True, 'base_url': 'https://provider.example/v1'})
        self.assertEqual(self.api('/api/agent/config'), config)
        self.assertEqual(self.api('/api/meta')['agent'], config)
        return key

    def test_bridge_is_optional_and_key_stays_private_to_the_selected_provider(self):
        body = {'messages': [{'role': 'user', 'content': '进度如何？'}]}
        self.assertEqual(self.api('/api/agent/chat', body, status=400)['error_code'], 'agent_not_configured')
        for url in ('file:///record', 'ftp://example.org', 'https://', 'http://user@example.org', 'http://host:99999'):
            self.api('/api/agent/config', {'base_url': url}, status=400)
        self.configure_agent()
        self.assertTrue(self.api('/api/agent/config', {'model': 'new-model', 'api_key': ''})['has_api_key'])
        local = self.api('/api/agent/config', {'base_url': 'http://localhost:8020/v1'})
        self.assertFalse(local['has_api_key'])
        self.assertTrue(local['configured'])
        self.configure_agent()
        self.assertFalse(self.api('/api/agent/config', {'clear_key': True})['has_api_key'])
        self.assertFalse(self.api('/api/agent/config', {'base_url': ''})['configured'])
        self.process.assert_not_called()

    def test_agent_auto_reads_redacted_facts_then_waits_for_a_one_shot_human_decision(self):
        key = self.configure_agent()
        chat = {'messages': [{'role': 'user', 'content': '查看画面，建议下一步。'}], 'account': 'current'}
        fight = {'stage': 'PR-D-1', 'times': 4}
        proposal = _tool_call('propose_action', action='fight', params=fight, reason='刷芯片 ' + _UID)
        reject = _tool_call('propose_action', action='home', params={}, reason='返回首页')
        reject['id'] = 'call_home'
        answers = [_answer(_tool_call('observe')), _answer(proposal, reject, text='等待审批 ' + _UID)]
        with patch.object(self.server.tools, 'call', return_value=({'state': 'home', 'message': _UID}, None)) as observe, \
                patch('urllib.request.urlopen', side_effect=answers) as provider:
            response = self.api('/api/agent/chat', chat)
        self.assertNotIn(key, json.dumps(response))
        self.assertEqual(provider.call_count, 2)
        request = provider.call_args.args[0]
        self.assertEqual(request.full_url, 'https://provider.example/v1/chat/completions')
        self.assertEqual(request.get_header('Authorization'), 'Bearer ' + key)
        self.assertEqual(provider.call_args.kwargs['timeout'], 60)
        payload = json.loads(request.data)
        self.assertNotIn(_DIGITS, str(payload))
        self.assertIn('****', payload['messages'][-1]['content'])
        self.assertEqual(payload['messages'][-1]['tool_call_id'], 'call_observe')
        self.assertEqual({tool['function']['name'] for tool in payload['tools']}, {
            'observe', 'verify_uid', 'list_runs', 'poll_run', 'why_run', 'doctor', 'account_summary',
            'copilot_search', 'plan_training', 'propose_action'})
        observe.assert_called_once_with('observe', {'full': False})
        self.assertEqual([event['tool'] for event in response['tool_events']], ['observe', 'propose_action', 'propose_action'])
        self.assertTrue(all(event['ok'] and event['summary'] for event in response['tool_events']))
        first, second = response['proposed_actions']
        self.assertEqual(first['params'], fight)
        self.assertEqual(UUID(first['proposal_id']).version, 4)
        self.process.assert_not_called()
        first_url = '/api/agent/proposals/' + first['proposal_id']
        second_url = '/api/agent/proposals/' + second['proposal_id']
        self.assertEqual(self.api(second_url + '/reject', {})['status'], 'rejected')
        self.api(second_url + '/approve', {}, status=404)
        self.api(second_url + '/reject', {}, status=404)
        self.api(first_url + '/approve', {'params': {'times': 99}}, status=400)
        self.process.assert_not_called()
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(lambda _: self.request(first_url + '/approve', {}), range(2)))
        self.assertEqual(sorted(status for status, _, _ in replies), [202, 404])
        approved = next(json.loads(raw)['data'] for status, _, raw in replies if status == 202)
        self.assertEqual(approved['status'], 'approved')
        self.assertEqual(approved['proposal_id'], first['proposal_id'])
        self.assertEqual(approved['job']['action'], 'fight')
        self.assertTrue(self.finished.wait(5))
        self.assert_cli(['fight', 'PR-D-1', '--times', '4', '--series', '0', '--timeout', '7200'])
        self.assertEqual(self.process.call_count, 1)
        self.api(first_url + '/reject', {}, status=404)

    def test_bridge_limits_tool_rounds_and_rejects_direct_writes_and_invalid_proposals(self):
        self.configure_agent()
        attempts = [_tool_call('home'), _tool_call('propose_action', action='fight', reason='invalid',
                                                   params={'stage': '4-3', 'times': 0})]
        chat = {'messages': [{'role': 'user', 'content': '建议行动'}]}
        with patch('urllib.request.urlopen', side_effect=lambda *a, **kw: _answer(*attempts)) as provider:
            result = self.api('/api/agent/chat', chat)
        self.assertEqual(provider.call_count, 4)
        self.assertEqual(result['proposed_actions'], [])
        self.assertFalse(any(event['ok'] for event in result['tool_events']))
        self.process.assert_not_called()

    def test_explicit_screen_and_read_only_tools_reuse_the_cli_queries(self):
        self.configure_agent()
        calls = [_tool_call('verify_uid'), _tool_call('doctor'), _tool_call('list_runs'),
                 _tool_call('poll_run', run_id='abc'), _tool_call('why_run', run_id='abc'),
                 _tool_call('account_summary'), _tool_call('copilot_search', stage='4-3'),
                 _tool_call('plan_training', plan={'operator': '芬', 'level': 20})]
        chat = {'messages': [{'role': 'user', 'content': '查看资料'}], 'include_screen': True, 'account': 'alice'}
        answers = [_answer(*calls), _answer(text='已查看资料')]
        with patch.object(gui, 'verify_account_uid', return_value={'status': 'matched'}) as verification, \
                patch.object(gui.doctor, 'diagnose', return_value={'detail': _UID}), \
                patch.object(gui, 'list_runs', return_value={'runs': []}), \
                patch.object(gui, 'poll', return_value={'run_id': 'abc'}), \
                patch.object(gui, 'explain', return_value={'facts': {'ocr': [_UID]}}), \
                patch.object(self.server.tools, 'call', return_value=({'state': 'home'}, _PNG)), \
                patch('urllib.request.urlopen', side_effect=answers) as provider:
            data = self.api('/api/agent/chat', chat)
        self.assertEqual(data['reply'], '已查看资料')
        self.assertTrue(all(event['ok'] for event in data['tool_events']))
        verification.assert_called_once_with(self.settings, 'alice')
        payload = json.loads(provider.call_args.args[0].data)
        self.assertNotIn(_DIGITS, str(payload))
        self.assertEqual(payload['messages'][1]['content'][1]['image_url']['url'],
                         'data:image/png;base64,' + base64.b64encode(_PNG).decode())
        self.assertEqual([c.args[0][3] for c in self.process.call_args_list], ['copilot', 'plan-training'])
        self.assertFalse(list((gui.RUNTIME / 'gui-plans').glob('*.json')))
