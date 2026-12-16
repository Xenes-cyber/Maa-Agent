"""Read account bindings and verify the home UID without changing the roster."""
import importlib
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from .. import config
from ..errors import InterventionRequired, uid_verified
from ..execution import isolation
from . import account

UidRoi = tuple[int, int, int, int]
DEFAULT_HOME_UID_ROI: UidRoi = (20, 610, 280, 52)
UID_SHA256_RE = re.compile(r'^[a-f0-9]{64}$')
UID_MASKED_RE = re.compile(r'^[1-9][0-9]\*{4}[0-9]{2}$')
UID_DIGITS_RE = re.compile(r'^[1-9][0-9]{5,15}$')
_UID_IN_TEXT = re.compile(r'[0-9]{6,}')
_INVALID_METADATA = 'identity_not_verified: invalid account uid binding metadata'


@dataclass(frozen=True)
class AccountBinding:
    account: str
    uid_sha256: str
    uid_masked: str
    source: Literal['roster', 'verified_isolation']
    roi: UidRoi | None = None


def validate_uid_roi(roi: object) -> UidRoi:
    if not isinstance(roi, (list, tuple)) or len(roi) != 4 or not all(type(n) is int for n in roi):
        raise ValueError('UID ROI requires four integers')
    x, y, w, h = roi
    if not (0 < w <= 500 and 0 < h <= 110 and 0 <= x <= 1280 - w and 0 <= y <= 720 - h):
        raise ValueError('UID ROI must fit within 1280x720 and be at most 500x110')
    return x, y, w, h


def parse_uid_roi(text: str) -> UidRoi:
    if not isinstance(text, str):
        raise ValueError('UID ROI must be text')
    text = text.strip()
    try:
        values = json.loads(text if text.startswith('[') else f'[{text}]')
    except ValueError:
        raise ValueError('UID ROI requires X,Y,W,H or a JSON array') from None
    return validate_uid_roi(values)


def mask_uid(uid: str) -> str:
    if not isinstance(uid, str) or not UID_DIGITS_RE.fullmatch(uid):
        raise ValueError('Invalid UID format')
    return f'{uid[:2]}****{uid[-2:]}'


def configured_uid_roi() -> UidRoi | None:
    text = config.option('MAA_AGENT_VERIFIED_UID_ROI', '').strip()
    return parse_uid_roi(text) if text else None


def _roster_binding(key: str, roster: object) -> AccountBinding | None:
    metadata = roster.get('account', {}) if isinstance(roster, dict) else None
    if not isinstance(metadata, dict):
        raise InterventionRequired(_INVALID_METADATA)
    if metadata.get('key', key) != key:
        raise InterventionRequired('identity_not_verified: the roster belongs to another account')
    if 'uid' in metadata:
        raise InterventionRequired('identity_not_verified: plaintext uid is not allowed in account roster')
    if not {'uid_sha256', 'uid_masked', 'uid_roi'}.intersection(metadata):
        return None
    digest, masked = metadata.get('uid_sha256'), metadata.get('uid_masked')
    if (not isinstance(digest, str) or not UID_SHA256_RE.fullmatch(digest)
            or not isinstance(masked, str) or not UID_MASKED_RE.fullmatch(masked)):
        raise InterventionRequired(_INVALID_METADATA)
    try:
        roi = validate_uid_roi(metadata['uid_roi']) if 'uid_roi' in metadata else None
    except ValueError:
        raise InterventionRequired(_INVALID_METADATA) from None
    return AccountBinding(key, digest, masked, 'roster', roi)


def read_account_binding(key: str = 'current') -> AccountBinding | None:
    path = account.account_folder(key) / 'roster.json'
    selected = isolation.configured()
    verified = None
    if selected is not None:
        if selected.account != key:
            raise InterventionRequired('identity_not_verified: account differs from the selected binding')
        verified = AccountBinding(key, selected.account_id, mask_uid(selected.uid), 'verified_isolation', selected.roi)
    try:
        data = config.read_json(path)
    except FileNotFoundError:
        return verified
    except (OSError, ValueError):
        raise InterventionRequired(_INVALID_METADATA) from None
    roster = _roster_binding(key, data)
    if verified and roster and verified.uid_sha256 != roster.uid_sha256:
        raise InterventionRequired('identity_not_verified: account roster UID conflicts with verified binding')
    return verified or roster


def resolve_uid_roi(explicit_roi: UidRoi | None = None, binding: AccountBinding | None = None) -> UidRoi:
    if explicit_roi is not None:
        return validate_uid_roi(explicit_roi)
    if binding and binding.roi is not None:
        return validate_uid_roi(binding.roi)
    return configured_uid_roi() or DEFAULT_HOME_UID_ROI


def enforce_uid_verification(result: Mapping[str, Any], *, bound: bool) -> dict[str, Any]:
    if bound and not uid_verified(result):
        status, reason = result.get('status', 'unknown'), result.get('reason', 'unverified')
        message = f'identity_not_verified: uid verification {status} ({reason})'
        raise InterventionRequired(_UID_IN_TEXT.sub('****', message))
    return dict(result)


def _recognizer():
    return importlib.import_module('maa_agent.device.recognition.uid')


def verify_account_uid(settings: Any, key: str = 'current', *, roi: UidRoi | None = None,
                       observer: Callable[..., Any] | None = None,
                       evaluator: Callable[..., Any] | None = None) -> dict[str, Any]:
    binding = read_account_binding(key)
    target_roi = resolve_uid_roi(roi, binding)
    try:
        if observer is None:
            from ..device.vision import Vision
            frames = _recognizer().observe_uid_frames(Vision(settings, readonly=True), roi=target_roi)
        else:
            frames = observer(settings, roi=target_roi)
        evaluate = evaluator if evaluator is not None else _recognizer().verify_uid_frames
        result = dict(evaluate(frames, account=key, expected_uid_sha256=binding.uid_sha256 if binding else None,
                               expected_uid_masked=binding.uid_masked if binding else None, roi=target_roi,
                               binding_source=binding.source if binding else 'none'))
    except Exception as exc:
        if _UID_IN_TEXT.search(str(exc)):
            raise InterventionRequired('identity_not_verified: uid recognition failed') from None
        raise
    if result.get('status') == 'matched':
        if binding is None or not uid_verified(result):
            raise InterventionRequired('identity_not_verified: inconsistent uid verification result')
    else:
        result.update(can_write=False, error_code='intervention_required', next='inspect_home_and_account_binding')
    # Check even nested OCR diagnostics. A known local alias can contain a date.
    evidence = result.copy()
    if evidence.get('account') == key and not UID_DIGITS_RE.fullmatch(key):
        del evidence['account']
    if _UID_IN_TEXT.search(json.dumps(evidence, ensure_ascii=False)):
        raise InterventionRequired('identity_not_verified: unsafe uid verification result')
    return result


def guard_account_write(settings: Any, key: str = 'current', *, roi: UidRoi | None = None,
                        observer: Callable[..., Any] | None = None,
                        evaluator: Callable[..., Any] | None = None) -> dict[str, Any] | None:
    if read_account_binding(key) is None:
        return None
    result = verify_account_uid(settings, key, roi=roi, observer=observer, evaluator=evaluator)
    return enforce_uid_verification(result, bound=True)
