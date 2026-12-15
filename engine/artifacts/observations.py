"""Store full observations and prepare their public, compact form."""
from collections.abc import Mapping
from typing import Any, overload
from uuid import uuid4

from ..config import write_json
from ..contracts import Object
from . import retention


@overload
def compact(value: Mapping[str, Any]) -> Object: ...


@overload
def compact(value: list[Any]) -> list[Any]: ...


@overload
def compact(value: object) -> object: ...


def compact(value: object) -> object:
    """Omit raw OCR and matches without changing retained task evidence."""
    if isinstance(value, Mapping):
        return {k: compact(v) for k, v in value.items() if k not in ('words', 'matches', 'recognized_text')}
    if isinstance(value, list):
        return [compact(v) for v in value]
    return value


def save_observation(image, result, folder, debug_dir, *, name=None):
    from PIL import Image

    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'{name or uuid4().hex}.png'
    Image.fromarray(image[:, :, ::-1]).save(path)
    result['screenshot'] = str(path)
    write_json(path.with_suffix('.json'), result)
    retention.retention_checkpoint(protected=(path,), maa_debug_dir=debug_dir)
    return result
