"""Store full observations and prepare their public, compact form."""
from collections.abc import Mapping, Sequence
from typing import Any, cast, overload
from uuid import uuid4

from ..config import write_json
from ..contracts import Object, Observation
from ..device.recognition import uid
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


def protect_home(
    result: Observation,
    image: Any = None,
    *,
    extra_masks: Sequence[tuple[int, int, int, int]] = (),
) -> tuple[Observation, Any]:
    """Publish only masked home evidence; keep Vision's OCR and pixels for recognition."""
    rois = uid.protected_uid_rois(result)
    if not rois and not extra_masks:
        return result, image
    mask_boxes = tuple(dict.fromkeys((*(uid.protected_mask_boxes(result, rois) if rois else ()), *extra_masks)))
    if image is not None:
        image = image.copy()
        for x, y, width, height in mask_boxes:
            image[y:y + height, x:x + width] = 0
    protected: Any = result
    for roi in rois:
        protected = uid.redact_home_observation(protected, roi)
    return cast(Observation, protected), image


def save_observation(image, result, folder, debug_dir, *, name=None):
    from PIL import Image

    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'{name or uuid4().hex}.png'
    public, image = protect_home(result, image)
    Image.fromarray(image[:, :, ::-1]).save(path)
    result['screenshot'] = str(path)
    public['screenshot'] = str(path)
    write_json(path.with_suffix('.json'), public)
    retention.retention_checkpoint(protected=(path,), maa_debug_dir=debug_dir)
    return result
