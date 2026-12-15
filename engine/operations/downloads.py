"""Bounded HTTP reads for public game tables and the operator catalog."""
import gzip
import io
import re
import time
import zlib
from http.client import IncompleteRead
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request

from .. import __version__
from ..config import option
from ..errors import UpstreamFormat

_MAX_BYTES = 128 * 1024 * 1024
_TRANSIENT = (408, 429, 500, 502, 503, 504)


def public_url(source):
    prefix = option('MAA_AGENT_MIRROR_PREFIX', '').strip()
    if not prefix:
        return source
    parts = urlsplit(prefix)
    if (parts.scheme != 'https' or not parts.hostname or parts.username is not None
            or parts.query or parts.fragment or any(c.isspace() for c in prefix)):
        raise ValueError('MAA_AGENT_MIRROR_PREFIX requires an HTTPS prefix without credentials, query or fragment')
    return prefix.rstrip('/') + '/' + source


def _read(stream):
    data = stream.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise UpstreamFormat('upstream_format: game data exceeds the per-file size limit')
    return data


def fetch_bytes(url, opener, *, etag=None):
    headers = {'User-Agent': f'Maa-Agent/{__version__}', 'Accept-Encoding': 'gzip'}
    if etag:
        headers['If-None-Match'] = etag
    attempt = 0
    while True:
        try:
            with opener(Request(url, headers=headers), timeout=45) as response:
                data = _read(response)
                size = response.headers.get('Content-Length')
                if isinstance(size, str) and (not re.fullmatch('[0-9]{1,20}', size) or int(size) != len(data)):
                    raise IncompleteRead(data)
                if response.headers.get('Content-Encoding', '').lower() == 'gzip':
                    with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
                        data = _read(stream)
                validator = response.headers.get('ETag')
                return data, validator if isinstance(validator, str) else None
        except HTTPError as error:
            error.close()
            if error.code == 304 and etag:
                return None, etag
            if error.code not in _TRANSIENT or attempt == 2:
                raise
        except (OSError, IncompleteRead, EOFError, zlib.error) as error:
            if attempt == 2:
                if isinstance(error, OSError):
                    raise
                raise OSError('Incomplete or corrupt game data response') from error
        time.sleep(.5 * 2**attempt)
        attempt += 1
