"""Offline wire checks using the real MCP client and synthetic, in-memory pixels."""
import asyncio
import base64
import io
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image


def synthetic_server():
    import numpy as np
    from maa_agent.cli import main
    from maa_agent.config import Settings

    class Capture:
        def __init__(self, settings, *, readonly):
            assert readonly
            self.count = 0

        def observe(self, save=True, *, maintain_cache=True):
            assert not save and not maintain_cache
            self.count += 1
            self.last_image = np.zeros((720, 1280, 3), dtype=np.uint8)
            self.last_image[0, 0] = (20, 30, self.count)
            self.last_image[100:460, 200:840] = (10, 50, 90)
            if self.count >= 11:
                self.last_image += min(self.count - 10, 2)
            if self.count >= 13:
                self.last_image[500:525, 401:426] = 255
            if self.count >= 15:
                digits = '1' * 10
                self.last_image[610:662, 20:300] = 123
                self.last_image[300:350, 400:600] = 200
                if self.count >= 17:
                    return {'state': 'unknown', 'observed_at': '2026-12-13T00:00:00Z',
                            'screenshot': None, 'words': [], 'recognized_text': ''}
                return {'state': 'home', 'observed_at': '2026-12-13T00:00:00Z', 'screenshot': None,
                        'recognized_text': 'ID:\n' + digits, 'words': [{'text': digits, 'box': [410, 310, 150, 25]}]}
            return {'observed_at': '2026-12-13T00:00:00Z', 'screenshot': None,
                    'state': 'settlement', 'stars': 3 if self.count < 14 else 2, 'words': [{'text': '中文测试'}], 'count': self.count}

    settings = Settings(Path('missing'), Path('.'), Path('missing'), 'offline', resources=Path('.'))
    with patch.object(Settings, 'load', return_value=settings), patch('maa_agent.device.vision.Vision', Capture):
        main()


async def check_server(root, *, synthetic):
    arguments = (['-c', 'from scripts.check_protocols import synthetic_server; synthetic_server()', 'mcp']
                 if synthetic else ['-m', 'maa_agent', 'mcp'])
    server = StdioServerParameters(command=sys.executable, args=arguments, env={
        'MAA_AGENT_ROOT': str(root), 'MAA_AGENT_VERIFIED_UID_ROI': '400,300,200,50'})
    async with stdio_client(server) as streams, ClientSession(*streams) as client:
        await client.initialize()
        advertised = (await client.list_tools()).tools
        assert {tool.name for tool in advertised} == {'observe', 'verify', 'poll', 'why'}
        assert all(tool.annotations.readOnlyHint for tool in advertised)
        if synthetic:
            observation = await client.call_tool('observe', {'image': True})
            assert not observation.isError, observation.content
            assert observation.structuredContent['count'] == 1 and 'words' not in observation.structuredContent
            from jsonschema import Draft202012Validator
            from maa_agent.schema import schema
            frame_schema = Draft202012Validator(schema('observe'))
            frame_schema.validate(observation.structuredContent)
            image = observation.content[1]
            assert image.type == 'image' and image.mimeType == 'image/png'
            with Image.open(io.BytesIO(base64.b64decode(image.data))) as decoded:
                assert decoded.size == (1280, 720) and decoded.getpixel((0, 0)) == (1, 30, 20)
            checked = await client.call_tool('verify', {'full': True})
            assert checked.structuredContent['words'][0]['text'] == '中文测试'
            assert checked.structuredContent['outcome'] == 'full_clear' and checked.structuredContent['count'] == 2
            request = {'image': True, 'roi': [200, 100, 640, 360], 'max_width': 320}
            crop = await client.call_tool('observe', request)
            assert not crop.isError, crop.content
            frame_schema.validate(crop.structuredContent)
            info = crop.structuredContent['image_info']
            assert info['roi'] == request['roi'] and info['size'] == [320, 180] and info['source_size'] == [1280, 720]
            for invalid in ({'roi': [1, 2]}, {'size': [0, 180]}, {'source_size': [1280]}, {'omitted': True},
                            {'sha256': '0' * 64}, {'sha256': 'not-a-digest', 'omitted': False},
                            {'sha256': 'a' * 64, 'omitted': False, 'omission_reason': 'similar'}):
                assert not frame_schema.is_valid({**crop.structuredContent, 'image_info': {**info, **invalid}}), invalid
            with Image.open(io.BytesIO(base64.b64decode(crop.content[1].data))) as decoded:
                assert decoded.size == (320, 180) and decoded.getpixel((0, 0)) == (90, 50, 10)
            request['deduplicate'] = True
            first = await client.call_tool('observe', request)
            assert not first.isError and len(first.content) == 2
            again = await client.call_tool('verify', request)
            assert not again.isError and len(again.content) == 1
            repeat = again.structuredContent
            frame_schema.validate(repeat)
            assert repeat['outcome'] == 'full_clear' and repeat['count'] == 5
            assert repeat['image_info']['omitted'] is True and repeat['image_info']['omission_reason'] == 'identical'
            assert repeat['image_info']['sha256'] == first.structuredContent['image_info']['sha256']
            resized = await client.call_tool('observe', {**request, 'max_width': 160})
            assert len(resized.content) == 2
            for count in (7, 8):
                changed = await client.call_tool('observe', {'image': True, 'deduplicate': True})
                assert changed.structuredContent['count'] == count and len(changed.content) == 2
                assert changed.structuredContent['image_info']['omitted'] is False
            approximate = {'image': True, 'deduplicate': True, 'approximate': True}
            # Tiny noise, slow cumulative drift, a small new button, then an outcome change.
            reference = None
            for count, omit in enumerate((False, True, True, False, False, False), 9):
                response = await client.call_tool('verify', approximate)
                assert not response.isError, response.content
                observed = response.structuredContent
                frame_schema.validate(observed)
                assert observed['count'] == count and observed['image_info']['omitted'] is omit, observed
                assert len(response.content) == (1 if omit else 2)
                if omit:
                    assert observed['image_info']['omission_reason'] == 'similar'
                    assert observed['image_info']['sha256'] != reference
                else:
                    reference = observed['image_info']['sha256']
            assert (await client.call_tool('observe', {'image': True, 'roi': [1, 1, 1280, 720]})).isError
            for name in ('observe', 'verify'):
                response = await client.call_tool(name, {'image': True, 'full': True})
                assert not response.isError and response.structuredContent['state'] == 'home'
                assert '1' * 10 not in json.dumps(response.structuredContent)
                with Image.open(io.BytesIO(base64.b64decode(response.content[1].data))) as decoded:
                    assert decoded.getpixel((20, 610)) == decoded.getpixel((599, 349)) == (0, 0, 0)
                    assert decoded.getpixel((54, 418)) == (0, 0, 0)
                    assert decoded.getpixel((399, 300)) == (92, 52, 12)
            for name, roi in (('observe', [20, 610, 280, 52]), ('verify', [400, 300, 200, 50])):
                response = await client.call_tool(name, {'image': True, 'full': True, 'roi': roi, 'max_width': roi[2] // 2})
                assert not response.isError and response.structuredContent['state'] == 'unknown'
                assert response.structuredContent['words'] == []
                with Image.open(io.BytesIO(base64.b64decode(response.content[1].data))) as decoded:
                    assert decoded.size == (roi[2] // 2, roi[3] // 2) and decoded.getbbox() is None
        else:
            result = await client.call_tool('poll', {'run_id': 'abc', 'wait': 1})
            assert not result.isError and result.structuredContent['game_result'] == 'failed', result.content
            assert (await client.call_tool('poll', {'run_id': '../abc'})).isError
            assert (await client.call_tool('why', {'run_id': 'abc', 'log_dir': '.'})).isError
            assert (await client.call_tool('cancel', {'run_id': 'abc'})).isError
            assert not (root / 'data/runs/abc/cancel').exists()


def check_home_evidence(root):
    import numpy as np
    from maa_agent.artifacts.observations import save_observation

    pixels = np.full((720, 1280, 3), (10, 50, 90), dtype=np.uint8)
    digits = '1' * 10
    with patch.dict(os.environ, MAA_AGENT_VERIFIED_UID_ROI='400,300,200,50'), \
            patch('maa_agent.artifacts.retention.retention_checkpoint'):
        for state in ('home', 'settlement'):
            observation = {'state': state, 'words': [{'text': digits, 'box': [410, 310, 150, 25]}]}
            returned = save_observation(pixels, observation, root, root, name=state)
            assert returned['words'][0]['text'] == digits and np.all(pixels == (10, 50, 90))
            assert (digits in (root / f'{state}.json').read_text(encoding='utf-8')) == (state == 'settlement')
            expected = pixels[:, :, ::-1].copy()
            if state == 'home':
                expected[610:662, 20:300] = expected[300:350, 400:600] = expected[414:450, 46:260] = 0
            with Image.open(root / f'{state}.png') as decoded:
                assert np.array_equal(decoded, expected)

    # Real numpy/PIL check: one frame supplies both OCR and the outgoing PNG.
    from types import SimpleNamespace
    from unittest.mock import Mock

    from maa_agent.artifacts.observations import public_frame
    from maa_agent.device.vision import Vision
    from maa_agent.operations.mcp import png_bytes

    vision = Vision.__new__(Vision)
    vision.settings, vision.templates = SimpleNamespace(data=root), {}
    vision.controller = Mock()
    vision.controller.post_screencap.return_value = Mock(done=True, succeeded=True, get=lambda: pixels)
    with patch.dict('sys.modules', {'maa.pipeline': SimpleNamespace(JOCR=dict)}), \
            patch.dict(os.environ, MAA_AGENT_VERIFIED_UID_ROI=''):
        for ocr_words, probe, expected_rgb in (
            ([{'text': '行动结束', 'box': [500, 100, 180, 30], 'score': 0.99},
              {'text': 'ID:12345678', 'box': [278, 620, 160, 22], 'score': 0.99}], (350, 630), (0, 0, 0)),
            ([{'text': '提示', 'box': [900, 605, 80, 22], 'score': 0.99},
              {'text': '5678', 'box': [301, 620, 50, 26], 'score': 0.99},
              {'text': '1234', 'box': [254, 620, 44, 22], 'score': 0.99}], (310, 630), (0, 0, 0)),
            ([{'text': '5678', 'box': [301, 620, 50, 26], 'score': 0.99},
              {'text': '1234', 'box': [254, 620, 44, 22], 'score': 0.99},
              {'text': '提示', 'box': [360, 632, 80, 22], 'score': 0.99},
              {'text': '其他', 'box': [300, 646, 44, 22], 'score': 0.99}], (310, 630), (0, 0, 0)),
            ([{'text': '2026-12-16-78', 'box': [254, 620, 140, 22], 'score': 0.99}], (350, 630), (0, 0, 0)),
            ([{'text': '12345', 'box': [250, 620, 55, 22], 'score': 0.99},
              {'text': '6', 'box': [301, 620, 10, 22], 'score': 0.99}], (305, 630), (0, 0, 0)),
            ([{'text': '2026-12-16', 'box': [190, 620, 108, 22], 'score': 0.99},
              {'text': '-', 'box': [301, 620, 10, 22], 'score': 0.99},
              {'text': '78', 'box': [312, 620, 29, 22], 'score': 0.99}], (325, 630), (0, 0, 0)),
            ([{'text': '1234', 'box': [254, 620, 44, 22], 'score': 0.99},
              {'text': '5678', 'box': [316, 620, 50, 22], 'score': 0.99},
              {'text': '下', 'box': [300, 635, 14, 22], 'score': 0.99}], (330, 630), (0, 0, 0)),
            ([{'text': '行动结束', 'box': [500, 100, 180, 30], 'score': 0.99},
              {'text': '12345678', 'box': [278, 620, 160, 22], 'score': 0.99}], (350, 630), (90, 50, 10)),
        ):
            vision.recognize = Mock(return_value=SimpleNamespace(raw_detail={'all': ocr_words}))
            observed = vision.observe(save=False, maintain_cache=False)
            _, frame = public_frame(vision, observed, include_image=True)
            with Image.open(io.BytesIO(png_bytes(frame))) as decoded:
                assert decoded.getpixel(probe) == expected_rgb
            assert np.all(pixels == (10, 50, 90))

    with patch.dict('sys.modules', {'maa.pipeline': SimpleNamespace(JOCR=dict)}), \
            patch.dict(os.environ, MAA_AGENT_VERIFIED_UID_ROI='400,300,200,50'), \
            patch('maa_agent.artifacts.retention.retention_checkpoint'):
        vision.recognize = Mock(return_value=SimpleNamespace(raw_detail={'all': []}))
        observed = vision.observe(evidence_dir=root, name='empty-ocr', maintain_cache=False)
        assert observed['state'] == 'unknown' and observed['words'] == []
        expected = pixels[:, :, ::-1].copy()
        expected[610:662, 20:300] = expected[300:350, 400:600] = expected[414:450, 46:260] = 0
        with Image.open(observed['screenshot']) as decoded:
            assert np.array_equal(decoded, expected)
        _, frame = public_frame(vision, observed, include_image=True)
        with Image.open(io.BytesIO(png_bytes(frame))) as decoded:
            assert np.array_equal(decoded, expected)
        assert vision.last_image is pixels and np.all(pixels == (10, 50, 90))


def check_native_capture(root):
    import ctypes
    from types import SimpleNamespace

    import numpy as np
    from maa_agent.execution.native import NativeSession

    def capture(name, data):
        folder = root / name
        folder.mkdir()
        session = NativeSession(SimpleNamespace(data=root), folder)

        def get_image(handle, buffer, size):
            assert len(data) <= size
            ctypes.memmove(buffer, data, len(data))
            return len(data)

        session.lib = SimpleNamespace(AsstGetImage=get_image)
        result = session._capture_failure(folder, '2026-12-17T00:00:00Z')
        return result, folder / 'failure.png'

    rgb = np.full((720, 1280, 3), (41, 83, 127), dtype=np.uint8)
    encoded = io.BytesIO()
    Image.fromarray(rgb).save(encoded, format='PNG')
    with patch.dict(os.environ, MAA_AGENT_VERIFIED_UID_ROI='400,300,200,50'):
        result, path = capture('native', encoded.getvalue())
    assert result['shot_now']['path'] == str(path.resolve()) and 'capture_error' not in result
    expected = rgb.copy()
    expected[610:662, 20:300] = expected[300:350, 400:600] = expected[414:450, 46:260] = 0
    with Image.open(path) as decoded:
        assert np.array_equal(decoded, expected)
    small = io.BytesIO()
    Image.new('RGB', (640, 360), 'white').save(small, format='PNG')
    for name, data in (('truncated', encoded.getvalue()[:24]), ('unnormalized', small.getvalue())):
        result, path = capture(name, data)
        assert result['shot_now'] is None and result['capture_error'] and not path.exists()


def check_schemas(root):
    from jsonschema import Draft202012Validator
    from maa_agent.command_groups.summaries import search_summary, stage_summary
    from maa_agent.config import write_json

    from maa_agent import config

    env = {k: v for k, v in os.environ.items() if not k.startswith('MAA_')}
    env.update(MAA_AGENT_ROOT=str(root), PYTHONUTF8='1')

    def cli(*args, status=0):
        proc = subprocess.run([sys.executable, '-m', 'maa_agent', *args], env=env, check=False,
                              capture_output=True, encoding='utf-8', timeout=20)
        assert proc.returncode == status, (args, proc.stdout, proc.stderr)
        return json.loads(proc.stdout)

    catalog = cli('schema')
    validators = {}
    for name in catalog['inputs'] + catalog['outputs']:
        document = cli('schema', name)
        Draft202012Validator.check_schema(document)
        validators[name] = Draft202012Validator(document)

    uid = validators['verify-uid']
    matched = {'account': 'current', 'status': 'matched', 'can_write': True, 'reason': 'uid_matches',
               'page_states': ['home', 'home'], 'observed_uid_masked': '12****78', 'expected_uid_masked': '12****78',
               'frames_checked': 2, 'roi': [20, 610, 280, 52], 'game_input': False, 'binding_source': 'roster'}
    uid.validate(matched)
    uid.validate({**matched, 'binding_source': 'verified_isolation'})
    uid.validate({**matched, 'account': 'ops_202612'})
    for field in ('binding_source', 'frames_checked', 'page_states'):
        assert not uid.is_valid({key: value for key, value in matched.items() if key != field}), field
    for state in ('mismatch', 'occluded', 'missing', 'wrong_page', 'unbound'):
        blocked = {**matched, 'status': state, 'reason': state, 'can_write': False,
                   'observed_uid_masked': '98****76' if state == 'mismatch' else None,
                   'error_code': 'intervention_required', 'next': 'inspect_home_and_account_binding'}
        if state == 'unbound':
            blocked.update(expected_uid_masked=None, binding_source='none')
        if state == 'wrong_page':
            blocked['page_states'] = ['battle']
        uid.validate(blocked)
        assert not uid.is_valid({**blocked, 'can_write': True}), state
    for invalid in ({'observed_uid_masked': '1' * 8}, {'expected_uid_masked': '1' * 8}, {'can_write': False},
                    {'frames_checked': 1}, {'page_states': ['home']}, {'page_states': ['home', 'battle']},
                    {'account': 'uid_' + '1' * 8}, {'account': 'ID_' + '1' * 8},
                    {'uid': '1' * 8}, {'account': '1' * 8}, {'reason': 'UID ' + '1' * 8}, {'page_states': ['1' * 8]},
                    {'error_code': 'environment'}, {'binding_source': 'none'}, {'roi': [False, 0, 1, 1]},
                    {'roi': [0, 0, '1', 1]}, {'roi': [0, 0, 501, 1]}, {'roi': [0, 0, 1, 111]},
                    {'observed_uid_masked': None}, {'expected_uid_masked': None}, {'game_input': True},
                    {'status': 'unknown'}, {'frames_checked': -1}, {'roi': [-1, 0, 1, 1]}, {'roi': [0, 0, 0, 1]}):
        assert not uid.is_valid({**matched, **invalid})

    write_json(root / 'data/accounts/current/roster.json', {
        'operators': [{'id': 'char_1', 'name': '甲', 'elite': 2, 'level': 60}], 'scan_complete': True})
    write_json(root / 'match.json', {'stage_name': 'main_01-07', 'opers': [{'name': '甲', 'requirements': {'elite': 2}}],
                                     'actions': [{'type': 'SkillDaemon'}]})
    for mode in ('--full', '--compact'):
        batch = cli('inspect-missing', '--dry-run', mode)
        validators['inspect-missing'].validate(batch)
        assert not validators['inspect-missing'].is_valid({**batch, 'pending': [{'name': '甲'}]})
        match = cli('copilot', 'match', '1-7', '--file', str(root / 'match.json'), mode)
        validators['copilot-match'].validate(match)
        assert len(match['candidates']) == 1 and Path(match['candidates'][0]['file']).is_file()
        assert not validators['copilot-match'].is_valid({**match, 'practice': {'attempts': [], 'limit': 4}})
    validators['error'].validate(cli('poll', 'invalid', status=2))
    result = cli('poll', 'abc')
    for name in ('result', 'poll'):
        validators[name].validate(result)
    validators['handoff'].validate(result['handoff'])
    from maa_agent.execution import runner
    from maa_agent.managed import daemon
    write_json(root / 'data/runs/abc/host.json', {'task_name': 'Maa-Agent-abc'})
    with patch.object(runner, 'RUNS', root / 'data/runs'), patch.object(daemon, 'scheduler', return_value={}):
        status = daemon.status('abc')
        validators['daemon-status'].validate(status)
    advisory = {'threshold': 3, 'consecutive_passes': 3, 'max_skipped_rewards': 0,
                'warning': 'deep_exploration_progress_unconfirmed'}
    for key, data in [('daemon-status', status), ('poll', result), ('result', result)]:
        validators[key].validate({**data, 'deep_exploration': advisory})
        for invalid in ({'threshold': 0}, {'consecutive_passes': -1}, {'warning': 'stalled'}):
            assert not validators[key].is_valid({**data, 'deep_exploration': {**advisory, **invalid}})
        invested = {'count': 2, 'total': 9, 'deposit': None}
        validators[key].validate({**data, 'investment': invested})
        for invalid in ({'count': -1}, {'total': False}, {'deposit': -1}, {'deposit': 1000}):
            assert not validators[key].is_valid({**data, 'investment': {**invested, **invalid}})
        progress = {'warn_after': 5, 'stop_after': 10, 'consecutive_empty_runs': 5,
                    'last_run_invested': 0, 'warning': 'investment_no_progress'}
        validators[key].validate({**data, 'investment_progress': progress})
        for invalid in ({'consecutive_empty_runs': -1}, {'warn_after': 0}, {'last_run_invested': -1}, {'warning': 'unknown'}):
            assert not validators[key].is_valid({**data, 'investment_progress': {**progress, **invalid}})
    validators['daemon-status'].validate({**status, 'wait_reason': 'process_exited'})
    assert not validators['daemon-status'].is_valid({**status, 'wait_reason': 'progressing'})
    validators['daemon-status'].validate({**status, 'process_alive': None})
    validators['poll'].validate({**result, 'settlement_summary': {'completed_runs': 2, 'last_settlement': None}})
    assert not validators['poll'].is_valid({**result, 'settlement_summary': {'completed_runs': -1}})
    assert not validators['poll'].is_valid({**result, 'executor': 'made_up'})
    assert not validators['poll'].is_valid({**result, 'handoff': {'next': 'poll'}})

    approval = validators['spending-preview']
    for args in (('daily',), ('level-operator', '测试', '--to', '25')):
        preview = cli(*args, '--dry-run')
        approval.validate(preview)
        if preview['confirmation_required']:
            assert not approval.is_valid({k: v for k, v in preview.items() if k != 'confirmation_token'})
        else:
            assert not approval.is_valid({**preview, 'confirmation_token': 'a' * 32})
    plan = Path('docs/examples/raising-plan.json')
    approval.validate(cli('raise-operator', str(plan), '--dry-run'))
    example = json.loads(plan.read_text(encoding='utf-8'))
    validators['raise-plan'].validate(example)
    validators['training-plan'].validate([example, {'operator': '乙', 'modules': {'HEX-X': 3}}])
    validators['manifest'].validate([{'stage': '1-7', 'file': 'plan.json'}, {'stage': '1-8', 'type': 'story'}])
    validators['route'].validate([{'action': 'clickword', 'expect_state': 'home', 'text': '终端'}])
    for name, invalid in [
            ('raise-plan', {'operator': '甲', 'modules': {'HEX-X': 1}}),
            ('training-plan', {'operator': '甲', 'native': {'skill_mastery': [1, 5, 0]}}),
            ('training-plan', {'operator': '甲', 'native': {'elite': True}}),
            ('training-plan', {'operator': '甲', 'modules': {' ': 1}}),
            ('training-plan', {'operator': '甲', 'steps': [{'kind': 'skill', 'target': 1}]}),
            ('manifest', [{'stage': '1-7'}]),
            ('manifest', [{'stage': '1-7', 'file': 'a', 'borrow_missing': True, 'save_auto_deploy': True}]),
            ('route', [{'action': 'click', 'values': [10, 20]}]),
            ('route', [{'action': 'click', 'values': [10], 'expect_state': 'home'}])]:
        assert not validators[name].is_valid(invalid), (name, invalid)

    account = root / 'data/accounts/current'
    write_json(account / 'roster.json', {'account': {'key': 'current'}, 'scan_complete': True, 'operators': []})
    write_json(account / 'depot.json', {'account': 'current', 'scan_complete': True, 'items': {}})
    tables = root / 'tables'
    for name in ('character_table', 'gamedata_const', 'building_data', 'item_table'):
        write_json(tables / f'{name}.json', {'items': {}, 'expItems': {}} if name == 'item_table' else {})
    estimate = cli('plan-training', str(plan), '--game-data', str(tables))
    validators['plan-training'].validate(estimate)
    assert estimate['status'] == 'incomplete'
    with patch.object(config, 'RUNTIME', root / 'cache'):
        validators['copilot-search'].validate(search_summary({'candidates': [], 'rejected': [], 'stage': '1-7'}))
    validators['intel-stage'].validate(stage_summary({
        'stage': {'code': '1-7'}, 'file': 'stage.json', 'tiles': {'width': 0, 'height': 0, 'cells': []},
        'enemies': [], 'routes': [], 'unavailable_routes': []}))
    print(f'Validated {len(validators)} JSON Schemas, actual CLI outputs and rejected fixtures')


async def check():
    with TemporaryDirectory(prefix='maa-protocols-') as base:
        root = Path(base) / '离线测试'
        run = root / 'data/runs/abc'
        run.mkdir(parents=True)
        (run / 'result.json').write_text(json.dumps({'executor': 'failed', 'game_result': 'failed',
                                                     'run_id': 'abc', 'settlements': [{'body': {}}]}), encoding='utf-8')
        check_schemas(root)
        check_home_evidence(root)
        check_native_capture(root)
        async with asyncio.timeout(60):
            await check_server(root, synthetic=False)
            await check_server(root, synthetic=True)
    print('MCP stdio, read-only tools, UTF-8, exact and approximate PNG deduplication, controller reuse passed')


if __name__ == '__main__':
    asyncio.run(check())
