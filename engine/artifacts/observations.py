"""Store full observations and prepare their public, compact form."""
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple, cast, overload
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


def masked_frame(image, boxes):
    """Mask the outgoing copy, leaving the controller's recognition frame intact."""
    if image is None or not boxes:
        return image
    masked = image.copy()
    for x, y, width, height in boxes:
        masked[y:y + height, x:x + width] = 0
    return masked


class PublicFrame(NamedTuple):
    observation: Observation
    mask_boxes: tuple[tuple[int, int, int, int], ...]


def prepare_frame(result: Observation, explicit_roi=None) -> PublicFrame:
    public, boxes = uid.prepare_observation(result, explicit_roi)
    return PublicFrame(cast(Observation, public), boxes)


def public_frame(vision, result: Observation, *, include_image=False, explicit_roi=None) -> tuple[Observation, Any]:
    """Reuse only the exact observation returned by the latest capture on this controller."""
    frame = getattr(vision, '_public_frame', None)
    if not isinstance(frame, PublicFrame) or frame.observation is not result:
        frame = prepare_frame(result, explicit_roi)
    image = vision.last_image if include_image else None
    return frame.observation, masked_frame(image, frame.mask_boxes)


def protect_home(
    result: Observation,
    image: Any = None,
    *,
    extra_masks: Sequence[tuple[int, int, int, int]] = (),
) -> tuple[Observation, Any]:
    """Publish only masked home evidence; keep Vision's OCR and pixels for recognition."""
    public, boxes = prepare_frame(result)
    return public, masked_frame(image, tuple(dict.fromkeys((*boxes, *extra_masks))))


def save_observation(image, result, folder, debug_dir, *, name=None):
    public, image = protect_home(result, image)
    save_public_observation(image, public, folder, debug_dir, name=name)
    result['screenshot'] = public['screenshot']
    return result


def save_public_observation(image, public, folder, debug_dir, *, name=None):
    """Write already protected pixels and their matching public OCR."""
    from PIL import Image

    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'{name or uuid4().hex}.png'
    Image.fromarray(image[:, :, ::-1]).save(path)
    public['screenshot'] = str(path)
    write_json(path.with_suffix('.json'), public)
    retention.retention_checkpoint(protected=(path,), maa_debug_dir=debug_dir)
    return public
