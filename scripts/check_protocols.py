"""Offline wire checks using the real MCP client and synthetic, in-memory pixels."""
import asyncio
import base64
import io
import json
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
            return {'state': 'settlement', 'stars': 3, 'words': [{'text': '中文测试'}], 'count': self.count}

    settings = Settings(Path('missing'), Path('.'), Path('missing'), 'offline', resources=Path('.'))
    with patch.object(Settings, 'load', return_value=settings), patch('maa_agent.device.vision.Vision', Capture):
        main()


async def check_server(root, *, synthetic):
    arguments = (['-c', 'from scripts.check_protocols import synthetic_server; synthetic_server()', 'mcp']
                 if synthetic else ['-m', 'maa_agent', 'mcp'])
    server = StdioServerParameters(command=sys.executable, args=arguments, env={'MAA_AGENT_ROOT': str(root)})
    async with stdio_client(server) as streams, ClientSession(*streams) as client:
        await client.initialize()
        advertised = (await client.list_tools()).tools
        assert {tool.name for tool in advertised} == {'observe', 'verify', 'poll', 'why'}
        assert all(tool.annotations.readOnlyHint for tool in advertised)
        if synthetic:
            observation = await client.call_tool('observe', {'image': True})
            assert not observation.isError, observation.content
            assert observation.structuredContent['count'] == 1 and 'words' not in observation.structuredContent
            image = observation.content[1]
            assert image.type == 'image' and image.mimeType == 'image/png'
            with Image.open(io.BytesIO(base64.b64decode(image.data))) as decoded:
                assert decoded.size == (1280, 720) and decoded.getpixel((0, 0)) == (1, 30, 20)
            checked = await client.call_tool('verify', {'full': True})
            assert checked.structuredContent['words'][0]['text'] == '中文测试'
            assert checked.structuredContent['outcome'] == 'full_clear' and checked.structuredContent['count'] == 2
        else:
            result = await client.call_tool('poll', {'run_id': 'abc', 'wait': 1})
            assert not result.isError and result.structuredContent['game_result'] == 'failed', result.content
            assert (await client.call_tool('poll', {'run_id': '../abc'})).isError
            assert (await client.call_tool('why', {'run_id': 'abc', 'log_dir': '.'})).isError
            assert (await client.call_tool('cancel', {'run_id': 'abc'})).isError
            assert not (root / 'data/runs/abc/cancel').exists()


async def check():
    with TemporaryDirectory(prefix='maa-protocols-') as base:
        root = Path(base) / '离线测试'
        run = root / 'data/runs/abc'
        run.mkdir(parents=True)
        (run / 'result.json').write_text(json.dumps({'executor': 'failed', 'game_result': 'failed',
                                                     'run_id': 'abc'}), encoding='utf-8')
        async with asyncio.timeout(60):
            await check_server(root, synthetic=False)
            await check_server(root, synthetic=True)
    print('MCP stdio, read-only tools, UTF-8, fresh PNGs and controller reuse passed')


if __name__ == '__main__':
    asyncio.run(check())
