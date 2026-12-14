"""Persist an observed frame together with its recognized facts."""
from uuid import uuid4

from ..config import write_json
from . import retention


def save_observation(image, result, folder, debug_dir, *, name=None):
    from PIL import Image

    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'{name or uuid4().hex}.png'
    Image.fromarray(image[:, :, ::-1]).save(path)
    result['screenshot'] = str(path)
    write_json(path.with_suffix('.json'), result)
    retention.retention_checkpoint(protected=(path,), maa_debug_dir=debug_dir)
    return result
