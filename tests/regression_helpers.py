from contextlib import ExitStack
from pathlib import Path
import io
import json
import sys
import tempfile
import unittest
from unittest.mock import patch

from maa_agent.config import Settings, write_json

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class IsolatedTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='maa-agent-regression-')
        self.root = Path(temp.name).resolve()
        self.addCleanup(temp.cleanup)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch('maa_agent.config.local_options', return_value={}))
        self.settings = Settings(self.root / 'maa.exe', self.root / 'maa-data', self.root / 'adb.exe', 'fixture')

    def replace(self, target, name, value):
        return self.stack.enter_context(patch.object(target, name, value))

    def save(self, path, value):
        write_json(path, value)
        return path


class CliTest(IsolatedTest):
    def invoke_raw(self, *args):
        from maa_agent import cli
        output = io.StringIO()
        with patch.object(sys, 'argv', ['maa-agent', *map(str, args)]), patch.object(sys, 'stdout', output):
            try:
                cli.main()
            except SystemExit as error:
                return error.code, output.getvalue()
        return 0, output.getvalue()

    def invoke(self, *args):
        status, output = self.invoke_raw(*args)
        return status, json.loads(output)


def chain_settings(root, codes):
    resources = root / 'resource'
    write_json(resources / 'Arknights-Tile-Pos/overview.json',
               {internal: {'code': code} for internal, code in codes.items()})
    return Settings(root / 'maa.exe', root / 'maa-data', root / 'adb.exe', 'fixture', resources=resources)


def word(text, box=(900, 300, 100, 30), score=.99, **fields):
    return {'text': text, 'box': list(box), 'score': score, **fields}


def settlement(index=1):
    return {'observed_at': f'2026-12-06T01:00:{index:02d}+00:00', 'message': 20003,
            'body': {'what': 'RoguelikeSettlement', 'details': {'game_pass': True, 'score': index}}}
