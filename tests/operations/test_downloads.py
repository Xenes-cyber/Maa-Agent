"""Public table and operator refresh behavior against simulated HTTP responses."""
import gzip
import io
import os
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from maa_agent.accounts import roster
from maa_agent.battle import intel
from maa_agent.config import read_json

from tests.regression_helpers import CliTest


class Response(io.BytesIO):
    def __init__(self, data, **headers):
        super().__init__(gzip.compress(data))
        self.headers = {'Content-Encoding': 'gzip', **headers}


class DownloadTests(CliTest):
    def setUp(self):
        super().setUp()
        self.target = self.root / 'stage_table.json'
        self.stack.enter_context(patch.dict(os.environ, {'MAA_AGENT_MIRROR_PREFIX': ''}))
        self.stack.enter_context(patch('time.sleep'))

    def test_table_and_catalog_accept_gzip_and_retry_transient_failures(self):
        source = ''.join(f'<div data-char-id="char_{i}" data-zh="干员"></div>' for i in range(300))
        self.replace(roster, 'CATALOG', self.root / 'operators.json')
        with patch.dict(os.environ, {'MAA_AGENT_MIRROR_PREFIX': 'https://mirror.example/prefix/'}), \
                patch.object(intel, 'urlopen', side_effect=[TimeoutError(), Response(b'{"ok":1}')]) as table, \
                patch.object(roster, 'urlopen', side_effect=[
                    HTTPError(roster.SOURCE, 503, 'unavailable', {}, None), Response(source.encode())]) as catalog:
            self.assertEqual(intel.download('excel/stage_table.json', self.target), {'ok': 1})
            roster.refresh_catalog()
        self.assertEqual(read_json(roster.CATALOG)['operators']['char_0']['name'], '干员')
        for request, original in ((table, intel.BASE + 'excel/stage_table.json'), (catalog, roster.SOURCE)):
            self.assertEqual(request.call_count, 2)
            sent = request.call_args.args[0]
            self.assertEqual(sent.full_url, 'https://mirror.example/prefix/' + original)
            self.assertEqual(sent.get_header('Accept-encoding'), 'gzip')

    def test_etag_is_only_reused_for_intact_data_from_the_same_endpoint(self):
        def unchanged(request, **kwargs):
            self.assertEqual(request.get_header('If-none-match'), '"abc"')
            raise HTTPError(request.full_url, 304, 'not modified', {}, None)

        with patch.object(intel, 'urlopen', return_value=Response(b'{"n":1}', ETag='"abc"')):
            intel.download('test', self.target)
        with patch.object(intel, 'urlopen', side_effect=unchanged):
            self.assertEqual(intel.download('test', self.target), {'n': 1})
        self.target.write_text('{"n":9}', encoding='utf8')
        for endpoint in ('test', 'different'):
            with patch.object(intel, 'urlopen', return_value=Response(b'{"n":2}', ETag='"other"')) as opener:
                self.assertEqual(intel.download(endpoint, self.target), {'n': 2})
                self.assertIsNone(opener.call_args.args[0].get_header('If-none-match'))

    def test_sync_can_resume_after_failure_without_publishing_an_invalid_table(self):
        args = ('intel', 'sync', '--game-data', self.root)
        names = list(intel.TABLES)
        with patch.object(intel, 'urlopen', side_effect=[Response(b'{"saved":1}'), Response(b'[]')]):
            status, result = self.invoke(*args)
        self.assertEqual((status, result['error_code']), (5, 'upstream_format'))
        self.assertFalse((self.root / intel.TABLES[names[1]]).exists())
        with patch.object(intel, 'urlopen', side_effect=lambda *a, **kw: Response(b'{"new":1}')) as opener:
            status, result = self.invoke(*args, '--resume')
        self.assertEqual(status, 0, result)
        self.assertEqual(opener.call_count, len(names) - 1)
        self.assertEqual(result['tables'][0]['retrieval'], 'resumed')
        self.assertEqual(intel.table(names[0], self.root), {'saved': 1})
        self.assertEqual(intel.table(names[1], self.root), {'new': 1})

    def test_valid_prefix_of_short_response_is_not_published(self):
        short = Response(b'{"partial": true}', **{'Content-Length': '4096'})
        with patch.object(intel, 'urlopen', side_effect=[short, Response(b'{"complete": true}')]) as opener:
            self.assertEqual(intel.download('test', self.target), {'complete': True})
        self.assertEqual(opener.call_count, 2)

    def test_another_writer_cannot_inherit_a_downloads_etag(self):
        publish = Path.replace
        def replace(path, target):
            result = publish(path, target)
            if target == self.target:
                # An independent import wins between table and metadata publication.
                target.write_bytes(b'{"unrelated": true}')
            return result
        with patch.object(intel, 'urlopen', return_value=Response(b'{"one":1}', ETag='"one"')), \
                patch.object(Path, 'replace', replace):
            intel.download('test', self.target)
        with patch.object(intel, 'urlopen', return_value=Response(b'{"two":2}')) as remote:
            self.assertEqual(intel.download('test', self.target, resume=True), {'two': 2})
            self.assertIsNone(remote.call_args.args[0].get_header('If-none-match'))

    def test_transient_retries_are_limited_and_keep_good_data(self):
        self.save(self.target, {'good': True})
        for failure, count in ((ConnectionResetError(), 3), (HTTPError('source', 404, '', {}, None), 1)):
            with patch.object(intel, 'urlopen', side_effect=failure) as opener, self.assertRaises(OSError):
                intel.download('test', self.target)
            self.assertEqual(opener.call_count, count)
            self.assertEqual(read_json(self.target), {'good': True})
        with patch.dict(os.environ, {'MAA_AGENT_MIRROR_PREFIX': 'http://example.org'}), \
                patch.object(intel, 'urlopen') as opener, self.assertRaises(ValueError):
            intel.download('test', self.target)
        opener.assert_not_called()
