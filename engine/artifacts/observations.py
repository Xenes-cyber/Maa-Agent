"""Store full observations and prepare their public, compact form."""
from collections.abc import Mapping, Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any, NamedTuple, cast, overload
from uuid import uuid4

from ..config import option, read_json, write_json
from ..contracts import Object, Observation
from ..device.recognition import uid
from . import retention

RAW_OCR_KEYS = ('words', 'matches', 'recognized_text')


def full_disk_output() -> bool:
    return str(option('MAA_AGENT_FULL_OUTPUT', '')).strip().lower() in ('1', 'true')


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


def record_ocr_raw(folder: Path, name: str, observation: Mapping[str, Any]) -> Path | None:
    """Persist raw OCR words/matches separately in ocr_raw.json to keep result/milestone JSON compact."""
    raw = {k: observation[k] for k in RAW_OCR_KEYS if k in observation}
    if not raw:
        return None
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / 'ocr_raw.json'
    existing: dict[str, Any] = {}
    if target.is_file():
        with suppress(OSError, ValueError):
            loaded = read_json(target)
            if isinstance(loaded, dict):
                existing = loaded
    existing[name] = raw
    write_json(target, existing)
    return target


def write_compact_result(folder: Path, result: Mapping[str, Any]) -> None:
    """Write structured task state to result.json while splitting nested before/after OCR to ocr_raw.json."""
    folder = Path(folder)
    redacted = uid.redact_diagnostics(dict(result))
    for phase_key in ('before', 'after'):
        frame = redacted.get(phase_key)
        if isinstance(frame, Mapping):
            record_ocr_raw(folder, phase_key, frame)
    payload = redacted if full_disk_output() else compact(redacted)
    write_json(folder / 'result.json', payload)


def restore_ocr_raw(folder: Path, payload: dict[str, Any]) -> dict[str, Any]:
    """Re-attach raw OCR fields from ocr_raw.json when --full inspection is requested."""
    folder = Path(folder)
    raw_file = folder / 'ocr_raw.json'
    if raw_file.is_file():
        with suppress(OSError, ValueError):
            saved = read_json(raw_file)
            if isinstance(saved, dict):
                for key in ('before', 'after'):
                    if isinstance(payload.get(key), dict) and isinstance(saved.get(key), dict):
                        payload[key] = {**payload[key], **saved[key]}
    for sub in ('practice', 'real'):
        sub_dir = folder / sub
        if isinstance(payload.get(sub), dict) and (sub_dir / 'ocr_raw.json').is_file():
            restore_ocr_raw(sub_dir, payload[sub])
    practice_info = payload.get('practice')
    if isinstance(practice_info, dict) and isinstance(practice_info.get('attempts'), list):
        for idx, attempt in enumerate(practice_info['attempts'], 1):
            if isinstance(attempt, dict):
                att_dir = Path(attempt['evidence_dir']) if attempt.get('evidence_dir') else folder / f'practice-{idx}'
                if (att_dir / 'ocr_raw.json').is_file():
                    restore_ocr_raw(att_dir, attempt)
    return payload


def save_observation(image, result, folder, debug_dir, *, name=None):
    public, image = protect_home(result, image)
    save_public_observation(image, public, folder, debug_dir, name=name, split_raw=False)
    result['screenshot'] = public['screenshot']
    return result


def save_public_observation(image, public, folder, debug_dir, *, name=None, split_raw=True):
    """Write already protected pixels and their matching public OCR."""
    from PIL import Image

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    stem = name or uuid4().hex
    path = folder / f'{stem}.png'
    Image.fromarray(image[:, :, ::-1]).save(path)
    public['screenshot'] = str(path)
    if not split_raw or full_disk_output():
        write_json(path.with_suffix('.json'), public)
    else:
        if name is not None:
            record_ocr_raw(folder, name, public)
        else:
            raw = {k: public[k] for k in RAW_OCR_KEYS if k in public}
            if raw:
                write_json(path.with_suffix('.ocr.json'), raw)
        write_json(path.with_suffix('.json'), compact(public))
    retention.retention_checkpoint(protected=(path,), maa_debug_dir=debug_dir)
    return public
