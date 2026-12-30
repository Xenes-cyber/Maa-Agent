"""Read account bindings and verify the home UID without changing the roster."""
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from .. import config
from ..device.recognition import uid as recognition
from ..errors import InterventionRequired, uid_verified
from ..execution import isolation
from . import account
from . import roster as roster_data

UidRoi = tuple[int, int, int, int]
DEFAULT_HOME_UID_ROI = recognition.DEFAULT_HOME_UID_ROI
UID_SHA256_RE = re.compile(r'^[a-f0-9]{64}$')
UID_MASKED_RE = recognition.UID_MASKED_RE
UID_DIGITS_RE = recognition.UID_DIGITS_RE
validate_uid_roi = recognition.validate_uid_roi
configured_uid_roi = recognition.configured_uid_roi
redact_uid_diagnostic = recognition.redact_uid_text
_INVALID_METADATA = 'identity_not_verified: invalid account uid binding metadata'


@dataclass(frozen=True)
class AccountBinding:
    account: str
    uid_sha256: str
    uid_masked: str
    source: Literal['roster', 'verified_isolation']
    roi: UidRoi | None = None


def parse_uid_roi(text: str) -> UidRoi:
    if not isinstance(text, str):
        raise ValueError('UID ROI must be text')
    return recognition.parse_uid_roi(text)


def mask_uid(uid: str) -> str:
    if not isinstance(uid, str) or not UID_DIGITS_RE.fullmatch(uid):
        raise ValueError('Invalid UID format')
    return recognition.mask_uid(uid)


def validate_account_alias(key: str) -> None:
    if recognition.UID_ALIAS_RE.search(key.strip()):
        raise InterventionRequired('identity_not_verified: choose an account alias separate from the UID')


def _roster_binding(key: str, roster: object) -> AccountBinding | None:
    metadata = roster.get('account', {}) if isinstance(roster, dict) else None
    if not isinstance(metadata, dict):
        raise InterventionRequired(_INVALID_METADATA)
    if metadata.get('key', key) != key:
        raise InterventionRequired('identity_not_verified: the roster belongs to another account')
    if any(name.casefold() in roster_data.PLAINTEXT_UID_KEYS for name in metadata):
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


def read_account_binding(key: str = 'current', *, settings: Any = None) -> AccountBinding | None:
    return read_roster_and_binding(key, settings=settings)[1]


def read_roster_and_binding(key: str, *, settings: Any = None) -> tuple[dict[str, Any] | None, AccountBinding | None]:
    """Validate the very same roster that the caller will merge under the account lock."""
    validate_account_alias(key)
    path = account.account_folder(key) / 'roster.json'
    selected = isolation.configured()
    verified = None
    if selected is not None:
        if getattr(settings, 'device', selected.address) != selected.address:
            raise InterventionRequired('identity_not_verified: device differs from the selected binding')
        if selected.account != key:
            raise InterventionRequired('identity_not_verified: account differs from the selected binding')
        verified = AccountBinding(key, selected.account_id, mask_uid(selected.uid), 'verified_isolation', selected.roi)
    try:
        data = config.read_json(path)
    except FileNotFoundError:
        return None, verified
    except (OSError, ValueError):
        raise InterventionRequired(_INVALID_METADATA) from None
    roster = _roster_binding(key, data)
    if verified and roster and (verified.uid_sha256 != roster.uid_sha256 or verified.uid_masked != roster.uid_masked):
        raise InterventionRequired('identity_not_verified: account roster UID conflicts with verified binding')
    return data, verified or roster


def resolve_uid_roi(explicit_roi: UidRoi | None = None, binding: AccountBinding | None = None) -> UidRoi:
    if explicit_roi is not None:
        return validate_uid_roi(explicit_roi)
    if binding and binding.roi is not None:
        return validate_uid_roi(binding.roi)
    return configured_uid_roi() or DEFAULT_HOME_UID_ROI


def _check_binding(settings, key, expected_binding, roi):
    current = read_account_binding(key, settings=settings)
    if expected_binding is None:
        return current
    if current != expected_binding or (roi is not None and roi != resolve_uid_roi(binding=expected_binding)):
        raise InterventionRequired('identity_not_verified: account binding changed during sync')
    return expected_binding


def _contains_uid(value: Any) -> bool:
    return recognition.has_uid_in_value(value)


class UidVerificationFailed(InterventionRequired):
    """Carry only the safe verdict for a stopped account sync."""

    def __init__(self, result: Mapping[str, Any] | None = None):
        if result is None:
            self.verdict = {'status': 'error', 'reason': 'uid_recognition_failed', 'can_write': False}
            super().__init__('identity_not_verified: uid recognition failed')
            return
        status = redact_uid_diagnostic(str(result.get('status', 'unknown')))
        reason = redact_uid_diagnostic(str(result.get('reason', 'unverified')))
        self.verdict = {'status': status, 'reason': reason, 'can_write': False}
        super().__init__(f'identity_not_verified: uid verification {status} ({reason})')


def enforce_uid_verification(result: Mapping[str, Any], *, bound: bool) -> dict[str, Any]:
    if bound and not uid_verified(result):
        raise UidVerificationFailed(result)
    return dict(result)


def verify_account_uid(settings: Any, key: str = 'current', *, roi: UidRoi | None = None,
                       expected_binding: AccountBinding | None = None,
                       vision: Any = None,
                       observer: Callable[..., Any] | None = None,
                       evaluator: Callable[..., Any] | None = None) -> dict[str, Any]:
    return _verify(settings, key, expected_binding, roi, vision, observer, evaluator, writing=False)


def _verify(settings, key, expected_binding, roi, vision, observer, evaluator, *, writing, first_frame=None):
    from ..device.recognition.uid import observe_uid_frames, verify_uid_frames
    binding = _check_binding(settings, key, expected_binding, roi)
    if writing and binding is None:
        return None
    target_roi = resolve_uid_roi(roi, binding)
    requested_roi = target_roi
    try:
        if observer is None:
            if vision is None:
                from ..device.vision import Vision
                vision = Vision(settings, readonly=True)
            auto_roi = roi is None and not (binding and binding.roi) and configured_uid_roi() is None
            if auto_roi:
                if first_frame is None:
                    first_frame = vision.observe(save=False, detail='state', maintain_cache=False)
                target_roi = recognition.home_label_roi(first_frame) or requested_roi
            if first_frame is None:
                frames = observe_uid_frames(vision, roi=target_roi)
            else:
                frames = observe_uid_frames(vision, roi=target_roi, first_state=first_frame['state'],
                                            check_location=auto_roi and first_frame['state'] == 'home')
        else:
            frames = observer(settings, roi=target_roi)
        evaluate = evaluator if evaluator is not None else verify_uid_frames
        result = dict(evaluate(frames, account=key, expected_uid_sha256=binding.uid_sha256 if binding else None,
                               expected_uid_masked=binding.uid_masked if binding else None, roi=target_roi,
                               binding_source=binding.source if binding else 'none'))
    except InterruptedError:
        raise
    except UidVerificationFailed:
        raise
    except InterventionRequired as error:
        raise InterventionRequired(redact_uid_diagnostic(str(error))) from None
    except Exception:
        raise UidVerificationFailed() from None
    if expected_binding is not None:
        _check_binding(settings, key, expected_binding, requested_roi)
    if result.get('status') == 'matched':
        if binding is None or not uid_verified(result):
            raise InterventionRequired('identity_not_verified: inconsistent uid verification result')
    else:
        result.update(can_write=False, next='inspect_home_and_account_binding')
        if not result.get('error_code'):
            result['error_code'] = 'intervention_required'
    # Check even nested OCR diagnostics. A known local alias can contain a date.
    evidence = result.copy()
    if evidence.get('account') == key:
        del evidence['account']
    if _contains_uid(evidence):
        raise InterventionRequired('identity_not_verified: unsafe uid verification result')
    return enforce_uid_verification(result, bound=True) if writing else result


def guard_account_write(settings: Any, key: str = 'current', *, roi: UidRoi | None = None,
                        expected_binding: AccountBinding | None = None,
                        vision: Any = None, first_frame: Mapping[str, Any] | None = None,
                        observer: Callable[..., Any] | None = None,
                        evaluator: Callable[..., Any] | None = None) -> dict[str, Any] | None:
    return _verify(settings, key, expected_binding, roi, vision, observer, evaluator, writing=True,
                   first_frame=first_frame)
